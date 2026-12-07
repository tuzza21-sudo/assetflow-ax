"""Fund-specific target universes with retained records for excluded holdings."""

from dataclasses import asdict, dataclass, replace
from decimal import Decimal
import json
from threading import Lock

from assetflow.cli import sample_directory
from assetflow.core import ROOT, InputError, Inputs, broker_symbol, decimal, integer, save_json


PORTFOLIO_REGISTRY = ROOT / "private" / "fund_portfolios.json"
PORTFOLIO_FIELDS = (
    "symbol", "security_name", "asset_class", "instrument_type",
    "weight_pct", "reference_price", "close_price", "enabled",
)
_registry_lock = Lock()


@dataclass(frozen=True)
class Instrument:
    symbol: str
    security_name: str
    asset_class: str
    instrument_type: str
    weight: str
    reference_price: int
    close_price: int
    enabled: bool = True


def default_instruments():
    inputs = Inputs(sample_directory("rebalance"))
    targets = inputs.table("targets", "symbol security_name target_weight", keys="symbol")
    assets = inputs.table("universe", "symbol asset_class instrument_type", keys="symbol")
    prices = inputs.table("prices", "symbol price close_price", keys="symbol")
    rows = targets.merge(assets, on="symbol", validate="one_to_one").merge(prices, on="symbol", validate="one_to_one")
    return [Instrument(row.symbol, row.security_name, row.asset_class, row.instrument_type,
                       row.target_weight, int(row.price), int(row.close_price))
            for row in rows.itertuples(index=False)]


def load_portfolios(path):
    if not path.exists():
        return {}
    return {account: [Instrument(**record) for record in rows]
            for account, rows in json.loads(path.read_bytes()).items()}


def from_form(fields, previous):
    columns = [fields.get(field, []) for field in PORTFOLIO_FIELDS]
    if not columns[0] or len({len(column) for column in columns}) != 1:
        raise InputError("종목을 한 개 이상 입력해 주세요.")
    entries = {}
    for number, row in enumerate(zip(*columns), 1):
        code, name, group, kind, percent_value, reference, closing, enabled_value = [value.strip() for value in row]
        try:
            symbol = broker_symbol(code)
            if symbol in entries:
                raise ValueError("같은 종목코드가 반복됐습니다.")
            if not name or not group or len(name) > 100 or len(group) > 40:
                raise ValueError("종목명은 100자, 자산군은 40자 이내로 입력해 주세요.")
            if kind not in {"ETF", "STOCK"} or enabled_value not in {"1", "0"}:
                raise ValueError("상품 종류와 편입 상태를 확인해 주세요.")
            enabled = enabled_value == "1"
            weight = decimal(percent_value or "0", "0", "100") / 100 if enabled else Decimal(0)
            price = integer(reference, minimum=1)
            close_price = integer(closing, minimum=1) if closing else price
        except ValueError as exc:
            raise InputError(f"{number}번째 종목의 입력을 확인해 주세요. {exc}") from exc
        entries[symbol] = Instrument(symbol, name, group, kind, format(weight, "f"), price, close_price, enabled)
    if sum(Decimal(entry.weight) for entry in entries.values()) > 1:
        raise InputError("편입 종목의 목표 비중 합계는 100% 이하여야 합니다.")
    for old in previous:
        if old.symbol not in entries:
            entries[old.symbol] = replace(old, weight="0", enabled=False)
    return list(entries.values())


def save_portfolio(path, account, fields):
    with _registry_lock:
        portfolios = load_portfolios(path)
        previous = portfolios.get(account) or default_instruments()
        updated = from_form(fields, previous)
        serialized = {key: [asdict(item) for item in items] for key, items in portfolios.items()}
        serialized[account] = [asdict(item) for item in updated]
        save_json(path, serialized)
