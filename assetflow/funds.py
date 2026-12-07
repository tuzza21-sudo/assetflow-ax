"""Local fund registry and input preparation for the existing investment workflows."""

import csv
from dataclasses import asdict, dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
from math import gcd
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

import pandas as pd

from assetflow.cli import WORKFLOWS, sample_directory
from assetflow.core import (
    ROOT, InputError, Inputs, broker_symbol, convert, decimal, integer, json_bytes, parse_table, publish, save_json,
    subset,
)
from assetflow.portfolios import default_instruments
from assetflow.workflows.broker_receipt import GROUP_DEMO_CASE_ID
from assetflow.workflows.passive import POSITIVE, target_event


FUND_REGISTRY = ROOT / "private" / "funds.json"
EOK = 100_000_000
MAX_WON = 999_999_999_999_999
FUND_FIELDS = ("account_id", "name", "nav_eok", "cash_eok", "reserve_eok", "ipo_cap", "sell_cap")
LOT_COLUMNS = "lot_id symbol lot_date remaining_qty unit_cost"
TARGET_COLUMNS = "symbol security_name old_target_weight target_weight event_code reason"


@dataclass(frozen=True)
class Fund:
    account_id: str
    name: str
    nav_krw: int
    cash_krw: int
    minimum_cash_krw: int
    ipo_cap: int
    sell_cap: int


DEMO_FUNDS = (
    Fund("FUND-ETF-01", "멀티에셋 ETF 1호", 1000 * EOK, 10 * EOK, 5 * EOK, 700, 600),
    Fund("FUND-ETF-02", "멀티에셋 ETF 2호", 600 * EOK, 6 * EOK, 3 * EOK, 600, 300),
)


def won(value):
    amount = decimal(value, "0", str(MAX_WON)) * EOK
    if amount > MAX_WON or amount != amount.to_integral_value():
        raise ValueError("원 단위까지 입력해 주세요.")
    return int(amount)


def funds_from_form(fields):
    columns = [fields.get(field, []) for field in FUND_FIELDS]
    if not columns[0] or len({len(column) for column in columns}) != 1:
        raise InputError("저장할 펀드의 입력 항목을 확인해 주세요.")
    funds = []
    for row, values in enumerate(zip(*columns), 1):
        account, name, nav, cash, reserve, ipo_cap, sell_cap = [value.strip() for value in values]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", account):
            raise InputError(f"{row}번째 펀드 코드는 영문, 숫자, 하이픈, 밑줄로 입력해 주세요.")
        if not name or len(name) > 100:
            raise InputError(f"{row}번째 펀드명을 100자 이내로 입력해 주세요.")
        try:
            nav_krw = won(nav)
            cash_krw = won(cash) if cash else nav_krw // 100
            minimum_cash = won(reserve) if reserve else min(cash_krw, nav_krw // 200)
            fund = Fund(account.upper(), name, nav_krw, cash_krw, minimum_cash, integer(ipo_cap), integer(sell_cap))
        except ValueError as exc:
            raise InputError(f"{name}의 금액 또는 한도를 확인해 주세요. {exc}") from exc
        if not 0 <= fund.minimum_cash_krw <= fund.cash_krw <= fund.nav_krw or fund.nav_krw == 0:
            raise InputError(f"{name}의 순자산은 양수이며 최소 현금 ≤ 보유 현금 ≤ 순자산이어야 합니다.")
        funds.append(fund)
    if len({fund.account_id for fund in funds}) != len(funds):
        raise InputError("펀드 코드는 서로 달라야 합니다.")
    return funds


def load_funds(path):
    if not path.exists():
        return list(DEMO_FUNDS)
    return [Fund(**record) for record in json.loads(path.read_bytes())]


def save_funds(path, funds):
    save_json(path, [asdict(fund) for fund in funds])


def save_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns.split())
        writer.writerows(rows)


def scaled_lots(lots, investment_value, original_value):
    cumulative = {}
    for row in lots.itertuples(index=False):
        before = cumulative.get(row.symbol, 0)
        after = before + int(row.remaining_qty)
        cumulative[row.symbol] = after
        quantity = after * investment_value // original_value - before * investment_value // original_value
        if quantity:
            yield row.lot_id, row.symbol, row.lot_date, quantity, row.unit_cost


def uploaded_table(upload, columns, keys, accounts, registered):
    if upload is None:
        return None
    name, payload = upload
    frame = parse_table(name, BytesIO(payload), columns, keys=keys, optional_empty=True)
    subset(frame.account_id, registered, name)
    return frame[frame.account_id.isin(accounts)].copy()


def target_rows(source, override, fund):
    if override is None:
        return source.itertuples(index=False, name=None)
    selected = override[override.account_id.eq(fund.account_id)].set_index("symbol")
    if set(selected.index) != set(source.symbol):
        missing = sorted(set(source.symbol) - set(selected.index))
        extra = sorted(set(selected.index) - set(source.symbol))
        raise InputError(f"{fund.name}: 목표 비중 파일의 종목을 확인해 주세요. "
                         f"누락 {', '.join(missing) or '없음'}, 미등록 {', '.join(extra) or '없음'}.")
    rows = []
    for row in source.itertuples(index=False):
        instruction = selected.loc[row.symbol]
        try:
            before = Fraction(decimal(instruction.old_target_weight, "0", "1"))
            after = Fraction(decimal(instruction.target_weight, "0", "1"))
        except ValueError as exc:
            raise InputError(f"{fund.name}의 {row.symbol} 목표 비중은 0~1이어야 합니다.") from exc
        if row.excluded and after:
            raise InputError(f"{fund.name}: 제외 종목 {row.symbol}의 목표 비중은 0이어야 합니다.")
        rows.append((row.symbol, row.security_name, instruction.old_target_weight, instruction.target_weight,
                     target_event(before, after), instruction.reason))
    return rows


def portfolio_targets(items, base_targets):
    old_weights = base_targets.set_index("symbol").old_target_weight.to_dict()
    descriptions = base_targets.set_index("symbol").reason.to_dict()
    rows = []
    for item in items:
        old = old_weights.get(item.symbol, "0")
        reason = ("포트폴리오 제외 · 목표 0%" if not item.enabled
                  else descriptions.get(item.symbol, "펀드 편입 목표로 조정"))
        rows.append((item.symbol, item.security_name, old, item.weight,
                     target_event(Fraction(old), Fraction(item.weight)), reason, not item.enabled))
    return pd.DataFrame(rows, columns=[*TARGET_COLUMNS.split(), "excluded"])


def portfolio_quotes(items, original):
    rows, manual = [], False
    for item in items:
        row = original.get(item.symbol)
        if (row and row["price"] == item.reference_price and row["close_price"] == item.close_price):
            rows.append(row)
        else:
            manual = True
            rows.append({
                "symbol": item.symbol, "price": item.reference_price, "close_price": item.close_price,
                "avg_daily_value_krw": 0, "trade_date_volume": 0, "adv_period_start": "",
                "source_url": "펀드 포트폴리오 입력 시세",
            })
    return pd.DataFrame(rows), manual


def rebalance_funds(funds, output, lots_upload=None, targets_upload=None, *, portfolios=None, registered=None):
    base = sample_directory("rebalance")
    templates = Inputs(base)
    case = json.load(templates.read("passive_case.json"))
    quote_columns = "symbol price close_price avg_daily_value_krw trade_date_volume adv_period_start source_url"
    base_quotes = convert(
        templates.table("prices", quote_columns, keys="symbol"), "prices", price=POSITIVE, close_price=POSITIVE,
    )
    original = {row["symbol"]: row for row in base_quotes.to_dict("records")}
    catalog = templates.table("universe", "symbol product_url", keys="symbol")
    product_urls = dict(zip(catalog.symbol, catalog.product_url))
    lots = templates.table("cost_lots", LOT_COLUMNS, keys="lot_id")
    targets = templates.table("targets", TARGET_COLUMNS, keys="symbol")
    controls = portfolios or {}
    default_items = default_instruments()
    accounts = [fund.account_id for fund in funds]
    registered = registered or accounts
    provided_lots = uploaded_table(lots_upload, "account_id " + LOT_COLUMNS, "account_id lot_id", accounts, registered)
    provided_targets = uploaded_table(
        targets_upload, "account_id symbol old_target_weight target_weight reason", "account_id symbol", accounts, registered,
    )
    if provided_lots is not None:
        convert(provided_lots, lots_upload[0], symbol=broker_symbol, remaining_qty=POSITIVE, unit_cost=POSITIVE)
    if provided_targets is not None:
        convert(provided_targets, targets_upload[0], symbol=broker_symbol)
        if provided_targets.duplicated(["account_id", "symbol"]).any():
            raise InputError("같은 펀드의 목표 비중에 동일한 증권사 종목코드가 반복됩니다.")
    prepared = []
    with TemporaryDirectory(prefix=".fund-rebalance-", dir=ROOT) as scratch:
        for fund in funds:
            folder = Path(scratch) / fund.account_id
            folder.mkdir()
            configured = controls.get(fund.account_id)
            items = configured or default_items
            quotes, manual_quotes = portfolio_quotes(items, original)
            prices = dict(zip(quotes.symbol, quotes.price))
            reference_total = sum(int(row.remaining_qty) * prices[row.symbol] for row in lots.itertuples(index=False))
            invested = fund.nav_krw - fund.cash_krw
            generated = (list(scaled_lots(lots, invested, reference_total)) if provided_lots is None
                         else list(provided_lots.loc[provided_lots.account_id.eq(fund.account_id),
                                                    LOT_COLUMNS.split()].itertuples(index=False, name=None)))
            holdings = {}
            for _, symbol, _, quantity, _ in generated:
                holdings[symbol] = holdings.get(symbol, 0) + quantity
            subset(holdings, prices, f"{fund.name} 보유 종목. 포트폴리오에 먼저 등록해 주세요")
            residual = fund.nav_krw - fund.cash_krw - sum(prices[code] * qty for code, qty in holdings.items())
            if residual < 0:
                raise InputError(f"{fund.name}: 거래 대상 평가금액과 현금의 합이 입력 순자산을 초과합니다.")
            if provided_lots is not None and residual:
                raise InputError(f"{fund.name}: 입력 종목의 기준일 평가금액과 보유 현금의 합이 순자산과 "
                                 f"{residual:,}원 차이 납니다. 매입 장부 또는 등록 금액을 확인해 주세요.")
            derived = {
                **case, "fund_name": fund.name, "account_id": fund.account_id, "expected_nav_krw": fund.nav_krw,
                "opening_cash_krw": fund.cash_krw + residual, "minimum_cash_krw": fund.minimum_cash_krw,
                "entered_cash_krw": fund.cash_krw, "rounding_cash_krw": residual,
                "fund_scope": "registered", "positions_source": "등록 펀드 규모로 환산한 모의 장부" if provided_lots is None
                else "업로드한 거래 대상 매입 장부",
                "targets_source": ("펀드별로 저장한 목표 비중" if configured else "멀티에셋 ETF 정책 비중")
                if provided_targets is None else "업로드한 펀드별 운용지시",
            }
            if configured:
                derived.update(portfolio_type="custom_krx", report_title=f"{fund.name} · 펀드별 리밸런싱",
                               benchmark="펀드별 정책 비중",
                               scenario="저장한 국내 종목과 목표 비중을 기준으로 주문을 산출합니다.")
            if manual_quotes:
                derived["quote_source"] = "시연 기준 시세 및 펀드별 입력 시세"
            derived.pop("demo_case_id", None)
            if provided_lots is None and not manual_quotes:
                derived["demo_case_id"] = GROUP_DEMO_CASE_ID
            (folder / "passive_case.json").write_bytes(json_bytes(derived))
            quotes.to_csv(folder / "prices.csv", index=False, lineterminator="\n")
            save_csv(folder / "universe.csv", "symbol asset_class exchange instrument_type product_url",
                     [(item.symbol, item.asset_class, "KRX", item.instrument_type, product_urls.get(item.symbol, ""))
                      for item in items])
            if not manual_quotes and set(prices) == set(original):
                copyfile(base / "history.csv", folder / "history.csv")
            save_csv(folder / "holdings.csv", "symbol current_qty", holdings.items())
            save_csv(folder / "cost_lots.csv", LOT_COLUMNS, generated)
            fund_targets = portfolio_targets(items, targets)
            source_rows = (fund_targets[TARGET_COLUMNS.split()].itertuples(index=False, name=None)
                           if provided_targets is None else target_rows(fund_targets, provided_targets, fund))
            save_csv(folder / "targets.csv", TARGET_COLUMNS, source_rows)
            inputs = Inputs(folder)
            try:
                result = WORKFLOWS["rebalance"](inputs)
            except InputError as exc:
                raise InputError(f"{fund.name}: {exc}") from exc
            for key, item in (("uploaded_cost_lots", lots_upload), ("uploaded_targets", targets_upload)):
                if item is not None:
                    inputs.hashes[key] = sha256(item[1]).hexdigest()
            prepared.append((result, inputs))
        return [publish(result, inputs, "rebalance", output, result.narrative, "template")
                for result, inputs in prepared]


def allocate_ipo(funds, values, output):
    if not funds:
        raise InputError("배분할 펀드를 선택해 주세요.")
    issuer = values.get("issuer", "").strip()
    if not issuer or len(issuer) > 100:
        raise InputError("발행사명을 확인해 주세요.")
    try:
        symbol = broker_symbol(values.get("symbol", ""))
    except ValueError as exc:
        raise InputError(str(exc)) from exc
    try:
        multiple = POSITIVE(values.get("demand_ratio", ""))
        offer_price = POSITIVE(values.get("offer_price", ""))
        award = POSITIVE(values.get("awarded_qty", ""))
        sell_price = POSITIVE(values.get("planned_sell_price", ""))
    except ValueError as exc:
        raise InputError(f"공모주 경쟁률·가격·배정 수량을 확인해 주세요. {exc}") from exc
    divisor = gcd(*(fund.nav_krw for fund in funds))
    total_nav = sum(fund.nav_krw for fund in funds)
    with TemporaryDirectory(prefix=".fund-ipo-", dir=ROOT) as scratch:
        folder = Path(scratch)
        save_csv(folder / "bookbuilding.csv", "symbol issuer demand_ratio offer_price",
                 [(symbol, issuer, multiple, offer_price)])
        save_csv(folder / "awards.csv", "symbol awarded_qty planned_sell_price", [(symbol, award, sell_price)])
        rules = [(symbol, fund.account_id, "FUND", fund.nav_krw // divisor, fund.ipo_cap, fund.sell_cap)
                 for fund in funds]
        save_csv(folder / "account_rules.csv", "symbol account_id account_type weight cap_qty sell_cap_qty", rules)
        inputs = Inputs(folder)
        result = WORKFLOWS["ipo"](inputs)
        labels = pd.DataFrame(
            [(fund.account_id, fund.name, fund.nav_krw, fund.nav_krw / total_nav, fund.ipo_cap, fund.sell_cap)
             for fund in funds],
            columns=["account_id", "fund_name", "nav_krw", "nav_weight", "cap_qty", "sell_cap_qty"],
        )
        workbook = result.workbooks["ipo_allocation.xlsx"]
        workbook["Funds"] = labels
        allocation = workbook["Allocation"].merge(
            labels[["account_id", "fund_name", "nav_krw", "nav_weight"]], on="account_id", validate="many_to_one",
        )
        workbook["Allocation"] = allocation[[
            "symbol", "account_id", "fund_name", "nav_krw", "nav_weight", "allocated_qty",
            "sell_qty", "restricted_qty", "cap_qty", "weight", "account_type",
        ]]
        tickets = result.workbooks["oms_sell_draft.xlsx"]
        tickets["OMS_Draft"] = tickets["OMS_Draft"].merge(
            labels[["account_id", "fund_name"]], on="account_id", validate="many_to_one",
        )
        result.metrics["fund_count"] = len(funds)
        result.context.update(fund_scope="registered", offering_name=issuer, offering_code=symbol,
                              allocation_basis="선택 펀드 순자산 비율과 입력 배분·매도 한도")
        inputs.hashes["fund_selection.json"] = sha256(json_bytes([asdict(fund) for fund in funds])).hexdigest()
        return publish(result, inputs, "ipo", output, result.narrative, "template")
