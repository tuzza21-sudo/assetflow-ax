"""Reconcile a broker snapshot against an immutable published passive-fund order batch."""

from dataclasses import asdict
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from zipfile import BadZipFile

from assetflow.core import (
    ROOT, RUN_ID_PATTERN, InputError, Inputs, Issue, Result, issues_frame, json_bytes, publish, verified_artifact,
)
from assetflow.workflows.broker_format import BrokerFormat, RECEIPT_COLUMNS, read_receipt
from assetflow.workflows.passive import process_fills


ORDER_BOOK = "broker_orders_draft.xlsx"
DEMO_CASE_ID = "krx-k200-2025-06"
LEGACY_GROUP_DEMO_ID = "registered-fund-krx-k200-2025-06"
ETF_DEMO_CASE_ID = "krx-etf-multi-2025-06"
GROUP_DEMO_CASE_ID = "registered-krx-etf-multi-2025-06"
DEMO_CASE_IDS = {DEMO_CASE_ID, LEGACY_GROUP_DEMO_ID, ETF_DEMO_CASE_ID, GROUP_DEMO_CASE_ID}
DEMO_RECEIPT = ROOT / "samples" / "broker_replies" / f"{DEMO_CASE_ID}.csv"


def load_original(bundle):
    source = Inputs(bundle.resolve())
    batch = source.directory.name
    manifest = json.load(source.read("review.json"))
    context = manifest.get("context", {})
    if (not RUN_ID_PATTERN.fullmatch(batch) or manifest.get("run_id") != batch
            or manifest.get("workflow") != "rebalance" or context.get("stage") != "order_plan"
            or context.get("order_batch_id") != batch):
        raise InputError("먼저 리밸런싱 주문을 생성하고 해당 원주문 배치를 선택해 주세요.")
    expected = manifest["artifact_sha256"][ORDER_BOOK]
    book = verified_artifact(source.directory, ORDER_BOOK, expected)
    source.hashes[ORDER_BOOK] = expected
    return source, manifest, book


def demo_receipt(bundle):
    _, manifest, book = load_original(bundle)
    case_id = manifest["context"].get("demo_case_id")
    if case_id in {ETF_DEMO_CASE_ID, GROUP_DEMO_CASE_ID, LEGACY_GROUP_DEMO_ID}:
        tables = frozen_tables(book)
        quotes = tables["Quotes"][["symbol", "close_price", "trade_date_volume"]]
        orders = tables["Orders"].merge(quotes, on="symbol", validate="one_to_one")
        frame = registered_demo_fills(orders, manifest["context"]["trade_date"], etf=case_id != LEGACY_GROUP_DEMO_ID)
    elif case_id == DEMO_CASE_ID:
        sample = ROOT / "samples" / "rebalance_passive"
        if any(sha256((sample / name).read_bytes()).hexdigest() != digest
               for name, digest in manifest["input_sha256"].items()):
            raise InputError("수정한 입력으로 생성한 배치에는 별도의 증권사 회신을 사용해 주세요.")
        frame = pd.read_csv(DEMO_RECEIPT, dtype=str, keep_default_na=False)
    else:
        raise InputError("모의 회신 예제는 기본 시연 자료로 만든 주문에서 사용할 수 있습니다.")
    frame.insert(0, "order_batch_id", manifest["run_id"])
    frame["reported_notional_krw"] = frame.quantity.astype(int) * frame.price.astype(int)
    return frame.to_csv(index=False, lineterminator="\n").encode("utf-8-sig")


def registered_demo_fills(orders, trade_date, *, etf):
    rows = []
    for order in orders.itertuples(index=False):
        outside = (order.close_price > order.limit_price if order.side == "BUY"
                   else order.close_price < order.limit_price)
        if outside:
            continue
        if etf:
            filled = min(order.quantity, order.trade_date_volume // 10)
        else:
            filled = order.quantity * 4 // 5 if order.symbol == "443060" and order.quantity > 1 else order.quantity
        if not filled:
            continue
        rows.append((f"RF{len(rows) + 1:04}", order.order_id, f"SIM-BROKER-{order.order_id}",
                     order.account_id, order.symbol, order.side, filled, order.close_price,
                     f"{trade_date}T15:30:00+09:00"))
    return pd.DataFrame(rows, columns=RECEIPT_COLUMNS.split()[1:])


def frozen_tables(content):
    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        try:
            tables = {}
            for name in ("Orders", "Positions", "Cash", "Quotes"):
                headers, *rows = workbook[name].values
                tables[name] = pd.DataFrame(rows, columns=headers, dtype=object)
            return tables
        finally:
            workbook.close()
    except (ValueError, KeyError, BadZipFile) as exc:
        raise InputError("원주문 엑셀의 대조용 시트를 읽을 수 없습니다.") from exc


def settlement(positions, executions, case, issues):
    expected_cash = case["opening_cash_krw"] + sum(executions.settlement_cash_delta_krw)
    if expected_cash < case["minimum_cash_krw"]:
        issues.append(Issue("BLOCKER", "SETTLEMENT_CASH", "결제 현금",
                            "회신 수량과 체결가로 재계산한 예상 결제 현금이 하한 미만입니다.",
                            "매도 미체결분과 증권사 결제 예정 금액을 확인합니다."))
    matched = {row.symbol: row for row in executions.itertuples(index=False)}
    rows = []
    for position in positions.itertuples(index=False):
        fill = matched.get(position.symbol)
        before, after = position.current_qty, position.current_qty
        realized = None
        if fill and fill.filled_qty:
            if fill.side == "BUY":
                after += fill.filled_qty
            else:
                after -= fill.filled_qty
                if before:
                    average = Fraction(position.cost_basis_krw, before)
                    realized = float(fill.settlement_cash_delta_krw - fill.filled_qty * average)
        rows.append((position.symbol, position.security_name, before, position.planned_qty, after,
                     position.close_price, after * position.close_price, realized, position.target_weight))
    holdings = pd.DataFrame(rows, columns=[
        "symbol", "security_name", "current_qty", "planned_qty", "post_trade_qty", "close_price",
        "post_trade_market_value_krw", "estimated_realized_pnl_krw", "target_weight",
    ])
    closing_nav = (sum(holdings.post_trade_market_value_krw) + case["retained_basket_close_krw"] + expected_cash)
    if closing_nav > 0:
        holdings["post_trade_weight"] = holdings.post_trade_market_value_krw / closing_nav
        holdings["post_trade_tracking_gap_weight"] = holdings.post_trade_weight - holdings.target_weight
    else:
        issues.append(Issue("BLOCKER", "CLOSING_NAV", "결제 검토", "마감 순자산이 0원 이하입니다.",
                            "초과 체결과 결제 예정 금액을 확인합니다."))
    cash = pd.DataFrame([{
        "settlement_date": case["settlement_date"], "opening_cash_krw": case["opening_cash_krw"],
        "projected_cash_krw": case["projected_cash_krw"], "minimum_cash_krw": case["minimum_cash_krw"],
        "expected_settlement_cash_krw": expected_cash, "closing_nav_krw": closing_nav,
        "commission_bps": case["commission_bps"], "sell_charge_bps": case["sell_charge_bps"],
    }])
    return expected_cash, holdings, cash


def reconcile_receipt(bundle: Path, filename: str, payload: bytes, output: Path, *, layout=None, links=None):
    source, manifest, original_book = load_original(bundle)
    context = manifest["context"].copy()
    batch = manifest["run_id"]
    books = frozen_tables(original_book)
    if not books["Orders"].order_batch_id.eq(batch).all():
        raise InputError("원주문 엑셀의 주문 배치 ID가 검토 기록과 다릅니다.")
    closes = books["Quotes"][["symbol", "close_price"]]
    orders = books["Orders"].merge(closes, on="symbol", validate="one_to_one")
    layout = layout or BrokerFormat()
    fills, applied = read_receipt(filename, payload, batch, context["trade_date"], orders, layout=layout, links=links,
                                  domestic_codes=context.get("portfolio_type") in {"multi_asset_etf", "custom_krx"})
    positions = books["Positions"].merge(closes, on="symbol", validate="one_to_one")
    case = books["Cash"].iloc[0].to_dict()
    issues = []
    if manifest["status"] == "BLOCKED":
        issues.append(Issue("BLOCKER", "ORDER_PLAN_BLOCKED", batch, "원주문은 승인 차단 상태였습니다.",
                            "발송 이력과 담당자 승인 여부를 별도로 확인합니다."))
    executions, fill_detail, unmatched = process_fills(orders, fills, case, issues)
    expected_cash, holdings, cash = settlement(positions, executions, case, issues)
    metrics = {
        "nav_krw": manifest["metrics"]["nav_krw"], "order_count": len(orders),
        "fill_count": len(fills), "unfilled_order_count": int(executions.unfilled_qty.gt(0).sum()),
        "expected_settlement_cash_krw": expected_cash,
        "matched_notional_krw": sum(executions.filled_notional_krw),
    }
    receipt_file = f"broker_fills_received{Path(filename).suffix.lower()}"
    source.hashes[receipt_file] = sha256(payload).hexdigest()
    format_report = {**asdict(layout), "applied_columns": applied}
    attachments = {ORDER_BOOK: original_book, receipt_file: payload,
                   "broker_format_used.json": json_bytes(format_report)}
    if links:
        name, data = links
        link_file = f"broker_order_links{Path(name).suffix.lower()}"
        attachments[link_file] = data
        source.hashes[link_file] = sha256(data).hexdigest()
    context.update(stage="broker_reconciliation", order_batch_id=batch, receipt_filename=Path(filename).name)
    narrative = (
        f"원주문 배치 {batch}\n"
        f"회신 파일 {Path(filename).name}\n"
        f"원주문 {len(orders)}건, 회신 체결 {len(fills)}행, 잔량 주문 {metrics['unfilled_order_count']}건\n"
        f"매칭 체결금액(수량×단가) {metrics['matched_notional_krw']:,}원\n"
        f"회신의 수량·가격과 모형 비용으로 계산한 예상 결제 현금 {expected_cash:,}원\n"
    )
    result = Result(
        "증권사 체결 회신 대조", metrics, issues,
        {"fill_reconciliation.xlsx": {"Reconciliation": executions, "Fills": fill_detail,
                                     "Post_Trade_Positions": holdings, "Settlement": cash,
                                     "Issues": issues_frame(issues), "Unmatched_Fills": unmatched}},
        "broker_reconciliation_summary.txt", narrative, "증권사 회신 기반 체결 대조 결과 설명",
        context=context, attachments=attachments,
    )
    return result, publish(result, source, "rebalance", output, narrative, "broker-file")
