"""Convert a broker's CSV or worksheet into an auditable fill schema."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from io import BytesIO, StringIO
from pathlib import Path
import re
from unicodedata import normalize

import pandas as pd

from assetflow.core import InputError, broker_symbol, client_order_ref, integer


RECEIPT_COLUMNS = "order_batch_id fill_id order_id broker_order_id account_id symbol side quantity price fill_time"
MAX_RECEIPT_BYTES = 4 * 1024 * 1024
KST = timezone(timedelta(hours=9))
HEADERS = {
    "order_batch_id": ("주문배치ID", "배치번호"),
    "order_id": ("고객주문번호", "내부주문번호", "원주문ID"),
    "client_order_ref": ("고객주문참조", "고객참조번호", "clientOrderId"),
    "broker_order_id": ("증권사주문번호", "브로커주문번호", "접수번호", "주문번호"),
    "fill_id": ("체결번호", "체결ID", "executionId"),
    "account_id": ("펀드코드", "계좌코드", "계좌번호"),
    "broker_account_id": ("증권사계좌번호", "회신계좌번호"),
    "symbol": ("종목코드", "증권사종목코드", "단축코드"),
    "side": ("매매구분", "매수매도구분", "매수/매도"),
    "quantity": ("체결수량", "체결수량(주)", "fill_qty"),
    "price": ("체결단가", "체결가", "체결단가(원)", "체결가격", "fill_price"),
    "fill_time": ("체결일시", "체결시각", "체결시간", "executionTime"),
    "trade_date": ("체결일자", "거래일자", "거래일"),
    "reported_notional_krw": ("체결금액", "체결금액(원)", "fill_amount"),
}
FIELD_LABELS = {
    "order_batch_id": "주문 배치 ID", "order_id": "고객 주문번호", "client_order_ref": "고객 주문참조",
    "broker_order_id": "증권사 주문번호", "fill_id": "체결번호", "account_id": "계좌",
    "broker_account_id": "증권사 계좌번호",
    "symbol": "종목코드", "side": "매수·매도 구분", "quantity": "체결 수량", "price": "체결 단가",
    "fill_time": "체결 일시 또는 시각", "trade_date": "체결일", "reported_notional_krw": "회신 체결금액",
}
DETAIL_FIELDS = ("broker_order_id", "fill_id", "account_id", "symbol", "side", "quantity", "price", "fill_time")
LINK_FIELDS = ("order_batch_id", "order_id", "account_id", "broker_order_id")


@dataclass(frozen=True)
class BrokerFormat:
    columns: dict[str, str] = field(default_factory=dict)
    sheet: str = ""
    header_row: int = 1
    buy_value: str = ""
    sell_value: str = ""

    def __post_init__(self):
        if (not isinstance(self.columns, dict) or any(
            key not in HEADERS or not isinstance(value, str) or not value.strip()
            for key, value in self.columns.items()
        )):
            raise InputError("회신 양식 설정에는 지원하는 항목과 실제 열 이름을 지정해 주세요.")
        if not isinstance(self.header_row, int) or not 1 <= self.header_row <= 1_048_576:
            raise InputError("헤더 행에는 1 이상의 Excel 행 번호를 입력해 주세요.")
        if any(not isinstance(value, str) for value in (self.sheet, self.buy_value, self.sell_value)):
            raise InputError("시트명과 매수·매도 코드는 문자로 지정해 주세요.")
        if bool(self.buy_value) != bool(self.sell_value) or (
                self.buy_value and header_key(self.buy_value) == header_key(self.sell_value)):
            raise InputError("매수 코드와 매도 코드를 서로 다른 값으로 함께 입력해 주세요.")


def header_key(label):
    return re.sub(r"[\s_-]+", "", normalize("NFKC", str(label)).strip()).casefold()


def decode_broker_csv(payload):
    try:
        return payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        return payload.decode("cp949")


def raw_table(filename, payload, layout):
    if len(payload) > MAX_RECEIPT_BYTES:
        raise InputError("회신 파일을 4MB 이내로 저장해 주세요.")
    try:
        suffix = Path(filename).suffix.lower()
        options = {"skiprows": layout.header_row - 1, "header": None, "dtype": str, "keep_default_na": False}
        if suffix == ".csv":
            data = pd.read_csv(StringIO(decode_broker_csv(payload)), **options)
        elif suffix == ".xlsx":
            data = pd.read_excel(BytesIO(payload), sheet_name=layout.sheet or 0, engine="openpyxl", **options)
        else:
            raise InputError("회신은 CSV 또는 XLSX 파일을 사용해 주세요.")
        if len(data) == 0:
            raise InputError("헤더 행에서 열 이름을 찾을 수 없습니다.")
        labels = [str(value).strip() for value in data.iloc[0]]
        present = [header_key(label) for label in labels if label]
        if len(set(present)) != len(present):
            raise InputError("회신 파일에 같은 열 이름이 반복됩니다.")
        frame = data.iloc[1:].copy()
        frame.columns = labels
        frame = frame.loc[:, [bool(label) for label in labels]]
        return frame.apply(lambda series: series.str.strip()).reset_index(drop=True)
    except InputError:
        raise
    except Exception as exc:
        raise InputError(f"{Path(filename).name}에서 시트와 헤더 행을 읽을 수 없습니다. {exc}") from exc


def mapped_table(raw, layout, required, optional):
    lookup = {header_key(column): column for column in raw.columns}
    used = {}
    for key in (*required, *optional):
        override = layout.columns.get(key)
        options = [override] if override else [key, *HEADERS[key]]
        matches = {lookup[header_key(label)] for label in options if header_key(label) in lookup}
        if len(matches) > 1:
            raise InputError(f"{FIELD_LABELS[key]}에 해당하는 열이 여러 개입니다. 양식 설정에서 열을 지정해 주세요.")
        if matches:
            used[key] = matches.pop()
        elif override or key in required:
            raise InputError(f"{FIELD_LABELS[key]} 열을 찾을 수 없습니다. 양식 설정에서 실제 열 이름을 지정해 주세요.")
    if len(set(used.values())) != len(used):
        raise InputError("한 열을 두 항목에 연결했습니다. 열 연결 설정을 확인해 주세요.")
    return pd.DataFrame({key: raw[column] for key, column in used.items()}, index=raw.index), used


def order_links(upload, batch, orders):
    if upload is None:
        return {}
    filename, content = upload
    standard = BrokerFormat()
    frame, _ = mapped_table(raw_table(filename, content, standard), standard, LINK_FIELDS, ("broker_account_id",))
    if frame.empty or frame.eq("").any(axis=None) or not frame.order_batch_id.eq(batch).all():
        raise InputError("주문 접수 연결표의 식별자와 배치 ID를 확인해 주세요.")
    if "broker_account_id" not in frame:
        frame["broker_account_id"] = frame.account_id
    if frame.duplicated(["broker_account_id", "broker_order_id"]).any():
        raise InputError("주문 접수 연결표에 같은 계좌·증권사 주문번호가 반복됩니다.")
    originals = set(zip(orders.account_id, orders.order_id))
    if any((row.account_id, row.order_id) not in originals for row in frame.itertuples(index=False)):
        raise InputError("주문 접수 연결표에 선택한 배치의 원주문과 일치하지 않는 항목이 있습니다.")
    return {(row.broker_account_id, row.broker_order_id): (row.account_id, row.order_id)
            for row in frame.itertuples(index=False)}


def number(value, minimum=0):
    if re.fullmatch(r"[0-9]{1,3}(,[0-9]{3})+", value):
        value = value.replace(",", "")
    return integer(value, minimum=minimum)


def fill_timestamp(value, day, expected):
    day = day.replace("/", "-").replace(".", "-").removesuffix(" 00:00:00")
    if re.fullmatch(r"[0-9]{8}", day):
        day = datetime.strptime(day, "%Y%m%d").date().isoformat()
    if re.fullmatch(r"[0-9]{6}|[0-9]{2}:[0-9]{2}(:[0-9]{2})?", value):
        if not day:
            raise ValueError("시각만 들어 있는 파일에는 별도의 체결일 열이 필요합니다.")
        stamp = f"{day}T{value}"
    else:
        stamp = value.replace("/", "-")
        if re.fullmatch(r"[0-9]{8} [0-9]{6}", stamp):
            stamp = datetime.strptime(stamp, "%Y%m%d %H%M%S").isoformat()
    if "T" not in stamp and " " not in stamp:
        raise ValueError("체결일과 체결 시각을 함께 입력해 주세요.")
    timestamp = datetime.fromisoformat(stamp)
    local = timestamp.astimezone(KST) if timestamp.tzinfo is not None else timestamp.replace(tzinfo=KST)
    if local.date().isoformat() != expected or (day and local.date().isoformat() != day):
        raise ValueError("한국 시간 기준 체결일이 원주문 거래일과 다릅니다.")
    return local.isoformat()


def read_receipt(filename, payload, batch, trade_date, orders, *, layout=None, links=None, domestic_codes=False):
    layout = layout or BrokerFormat()
    optional = ("order_batch_id", "order_id", "client_order_ref", "trade_date", "reported_notional_krw")
    frame, used = mapped_table(raw_table(filename, payload, layout), layout, DETAIL_FIELDS, optional)
    if not frame.empty and not (
        {"order_id", "order_batch_id"}.issubset(used) or "client_order_ref" in used or links
    ):
        raise InputError("고객 주문참조, 배치 ID와 원주문 번호, 또는 주문 접수 연결표가 필요합니다.")
    if frame.fill_id.eq("").any() or frame.fill_id.duplicated().any():
        raise InputError("회신: 체결번호(fill_id)가 비어 있거나 중복 키가 있습니다.")
    reference_index = {client_order_ref(batch, order): order for order in orders.order_id}
    link_index = order_links(links, batch, orders)
    sides = {"buy": "BUY", "sell": "SELL", "매수": "BUY", "매도": "SELL"}
    if layout.buy_value:
        sides.update({header_key(layout.buy_value): "BUY", header_key(layout.sell_value): "SELL"})

    rows = []
    for item in frame.to_dict("records"):
        try:
            if any(not item[key] for key in ("account_id", "broker_order_id", "symbol", "fill_time")):
                raise ValueError("계좌·증권사 주문번호·종목·체결 시각을 확인해 주세요.")
            reported_batch = item.get("order_batch_id", "")
            if reported_batch and reported_batch != batch:
                raise ValueError("회신 파일의 order_batch_id가 선택한 원주문 배치와 다릅니다.")
            client_ref = item.get("client_order_ref", "")
            if client_ref and client_ref not in reference_index:
                raise ValueError("고객 주문참조가 선택한 원주문 배치에 없습니다.")
            original_order = item.get("order_id", "")
            linked = link_index.get((item["account_id"], item["broker_order_id"]))
            account, linked_order = linked if linked else (item["account_id"], "")
            candidates = {value for value in (
                original_order, reference_index.get(client_ref), linked_order,
            ) if value}
            if len(candidates) != 1 or not (reported_batch or client_ref or linked):
                raise ValueError("회신의 주문 식별자를 원주문과 연결할 수 없습니다.")
            side = sides.get(header_key(item["side"]))
            if side is None:
                raise ValueError("매수·매도 구분을 확인해 주세요. 숫자 코드는 양식 설정에서 지정합니다.")
            reported = item.get("reported_notional_krw", "")
            rows.append((
                batch, item["fill_id"], candidates.pop(), item["broker_order_id"], account,
                broker_symbol(item["symbol"]) if domestic_codes else item["symbol"], side,
                number(item["quantity"], 1), number(item["price"], 1),
                fill_timestamp(item["fill_time"], item.get("trade_date", ""), trade_date),
                number(reported) if reported else None, item["account_id"],
            ))
        except ValueError as exc:
            raise InputError(f"회신 {item['fill_id']}: {exc}") from exc
    fills = pd.DataFrame(rows, columns=[*RECEIPT_COLUMNS.split(), "reported_notional_krw", "receipt_account_id"],
                         dtype=object)
    if fills.groupby(["account_id", "broker_order_id"]).order_id.nunique().gt(1).any():
        raise InputError("같은 증권사 주문번호에 여러 고객 주문번호가 연결돼 있습니다.")
    return fills, used
