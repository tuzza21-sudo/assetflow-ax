"""Prepare a passive-fund order batch from a frozen market and holdings snapshot."""

from collections import defaultdict
from fractions import Fraction
from functools import partial
import json
from math import ceil, floor
import re

import pandas as pd

from assetflow.core import (
    InputError, Inputs, Issue, Result, convert, decimal, integer, iso_date, issues_frame, source_date, subset,
)
from assetflow.workflows.rebalance import cap_buys, reconcile


BPS = 10_000
DATES = ("announcement_date", "price_date", "trade_date", "effective_date", "settlement_date")
CASE_NUMBERS = (
    "opening_cash_krw", "minimum_cash_krw", "retained_basket_value_krw", "retained_basket_close_krw",
    "retained_basket_count", "expected_nav_krw", "commission_bps", "sell_charge_bps",
    "limit_buffer_bps", "liquidity_warning_bps",
)
EVENTS = {
    "ADD": "신규 편입", "REMOVE": "지수 편출", "UP": "잔류 비중 상향", "DOWN": "잔류 비중 하향",
    "SAME": "동일 비중",
}
POSITIVE = partial(integer, minimum=1)


def load_case(inputs):
    try:
        case = json.load(inputs.read("passive_case.json"))
        dates = [iso_date(case[key]) for key in DATES]
        if dates != sorted(set(dates)):
            raise ValueError("발표·호가 기준·거래·효력·결제일 순서를 확인합니다.")
        for key in CASE_NUMBERS:
            case[key] = integer(str(case[key]))
        if not 0 <= case["limit_buffer_bps"] <= 3_000:
            raise ValueError("모의 가격 허용폭은 0~3000bp 범위입니다.")
        if not all(isinstance(case[key], str) and case[key].strip()
                   for key in ("fund_name", "account_id", "benchmark", "announcement_url", "quote_source")):
            raise ValueError("펀드·계좌·벤치마크·원천 정보가 필요합니다.")
    except (ValueError, KeyError, TypeError) as exc:
        raise InputError(f"passive_case.json: {exc}") from exc
    return case


def tick_size(price):
    for upper, tick in [(2_000, 1), (5_000, 5), (20_000, 10), (50_000, 50),
                        (200_000, 100), (500_000, 500)]:
        if price < upper:
            return tick
    return 1_000


def limit_price(reference, side, buffer_bps, *, instrument_type=""):
    raw = Fraction(reference * (BPS + buffer_bps if side == "BUY" else BPS - buffer_bps), BPS)
    tick = (1 if raw < 2_000 else 5) if instrument_type == "ETF" else tick_size(raw)
    return (floor(raw / tick) if side == "BUY" else ceil(raw / tick)) * tick


def costs(amount, side, case):
    commission = ceil(Fraction(amount * case["commission_bps"], BPS))
    sell_charge = ceil(Fraction(amount * case["sell_charge_bps"], BPS)) if side == "SELL" else 0
    return commission, sell_charge


def cash_movement(amount, side, case):
    return (amount if side == "SELL" else -amount) - sum(costs(amount, side, case))


def target_event(before, after):
    if before == 0 and after > 0:
        return "ADD"
    if after == 0 and before > 0:
        return "REMOVE"
    return "UP" if after > before else "DOWN" if after < before else "SAME"


def instrument_reference(inputs, symbols):
    catalog = inputs.table("universe", "symbol asset_class exchange instrument_type product_url", keys="symbol")
    if set(catalog.symbol) != set(symbols) or not all(re.fullmatch(r"[0-9A-Z]{6}", code) for code in catalog.symbol):
        raise InputError("종목 목록에 가격표와 동일한 증권사 종목코드를 사용해 주세요.")
    subset(catalog.instrument_type, {"ETF", "STOCK"}, "상품 종류")
    subset(catalog.exchange, {"KRX"}, "시장")
    return catalog


def historical_correlation(inputs, case, symbols):
    prices = convert(inputs.table("history", "date " + " ".join(symbols), keys="date"), "history",
                     date=iso_date, **dict.fromkeys(symbols, POSITIVE)).sort_values("date")
    if len(prices) < 3 or max(prices.date) != iso_date(case["price_date"]):
        raise InputError("종가 이력에는 주문 산출일을 마지막으로 하는 공통 거래일이 필요합니다.")
    returns = prices.set_index("date").astype(float).pct_change().dropna()
    if returns.std().eq(0).any():
        raise InputError("수익률이 일정한 종목의 상관계수를 계산할 수 없습니다.")
    coefficients = returns.corr().rename_axis("symbol").reset_index()
    metadata = {
        "correlation_period": f"{min(prices.date)} ~ {max(prices.date)}",
        "correlation_observations": str(len(returns)),
    }
    return coefficients, metadata


def process_fills(orders, fills, case, issues):
    matches = reconcile(orders, fills, issues)
    order_index = {row.order_id: row for row in orders.itertuples(index=False)}
    verified = defaultdict(list)
    detail = fills.copy()
    detail["notional_krw"] = [row.quantity * row.price for row in fills.itertuples(index=False)]
    amount_differences = []
    bad_fills = set()
    for row in detail.itertuples(index=False):
        reported = row.reported_notional_krw
        difference = reported - row.notional_krw if reported is not None else None
        amount_differences.append(difference)
        if difference:
            bad_fills.add(row.fill_id)
            issues.append(Issue("BLOCKER", "FILL_AMOUNT_MISMATCH", row.fill_id,
                                f"회신 체결금액 {reported:,}원 / 체결 수량×단가 {row.notional_krw:,}원",
                                "회신의 체결금액 열과 수량·단가, 수수료 포함 여부를 확인합니다."))
        order = order_index.get(row.order_id)
        if order and (row.account_id, row.symbol, row.side) == (order.account_id, order.symbol, order.side):
            verified[order.order_id].append(row)
    detail["reported_amount_difference_krw"] = pd.Series(amount_differences, index=detail.index, dtype=object)
    executions = []
    for order in orders.itertuples(index=False):
        matched = verified[order.order_id]
        filled = sum(row.quantity for row in matched)
        gross = sum(row.notional_krw for row in matched)
        reported = [row.reported_notional_krw for row in matched if row.reported_notional_krw is not None]
        reported_total = sum(reported) if matched and len(reported) == len(matched) else None
        if any(row.fill_id in bad_fills for row in matched):
            amount_status = "불일치"
        elif reported_total is not None:
            amount_status = "일치"
        elif reported:
            amount_status = "일부 제공"
        else:
            amount_status = "미제공" if matched else "체결 없음"
        commission, sell_charge = costs(gross, order.side, case)
        cash_delta = cash_movement(gross, order.side, case)
        difference = ((gross - filled * order.close_price) if order.side == "BUY"
                      else (filled * order.close_price - gross))
        remaining = order.quantity - filled
        outside = (order.close_price > order.limit_price if order.side == "BUY"
                   else order.close_price < order.limit_price)
        remainder_note = ""
        if remaining > 0:
            if outside:
                remainder_note = "종가가 지정가 범위 밖 · 잔량 확인"
            elif filled:
                remainder_note = "부분 체결 · 잔량 후속 지시 확인"
            else:
                remainder_note = "체결 내역 미수신. 잔량 확인"
        broker_ids = ", ".join(sorted({row.broker_order_id for row in matched}))
        executions.append((order.order_id, broker_ids, order.account_id, order.symbol, order.security_name, order.side,
                           order.quantity, filled, remaining, order.notional_krw, gross, reported_total,
                           reported_total - gross if reported_total is not None else None, amount_status,
                           remainder_note, order.limit_price, order.close_price, commission, sell_charge, cash_delta, difference,
                           case["settlement_date"]))
    outcomes = pd.DataFrame(executions, dtype=object, columns=[
        "order_id", "broker_order_ids", "account_id", "symbol", "security_name", "side", "order_qty", "filled_qty",
        "unfilled_qty", "planned_notional_krw", "filled_notional_krw", "reported_notional_krw",
        "reported_amount_difference_krw", "amount_check", "remainder_note",
        "limit_price", "close_price", "commission_krw", "sell_charge_krw",
        "settlement_cash_delta_krw", "slippage_vs_close_krw", "settlement_date",
    ])
    outcomes = outcomes.merge(matches[["order_id", "filled_qty", "average_fill_price", "status", "fill_ids"]],
                              on=["order_id", "filled_qty"], how="left")
    outcomes.loc[outcomes.amount_check.eq("불일치"), "status"] = "BLOCKER"
    unmatched = matches[matches.fill_ids.isin(
        [issue.record for issue in issues if issue.code == "FILL_IDENTITY"]
    )]
    return outcomes, detail, unmatched


def run(inputs: Inputs) -> Result:
    case = load_case(inputs)
    krx_portfolio = case.get("portfolio_type") in {"multi_asset_etf", "custom_krx"}
    account = case["account_id"]
    quote_data = convert(inputs.table("prices",
                                      "symbol price close_price avg_daily_value_krw trade_date_volume adv_period_start source_url",
                                      keys="symbol"), "prices", price=POSITIVE, close_price=POSITIVE,
                         avg_daily_value_krw=integer, trade_date_volume=integer)
    event_data = convert(inputs.table("targets",
                                      "symbol security_name old_target_weight target_weight event_code reason",
                                      keys="symbol"), "targets",
                         old_target_weight=lambda v: Fraction(decimal(v, "0", "1")),
                         target_weight=lambda v: Fraction(decimal(v, "0", "1")))
    holdings = convert(inputs.table("holdings", "symbol current_qty", keys="symbol", optional_empty=True),
                       "holdings", current_qty=POSITIVE)
    lots = convert(inputs.table("cost_lots", "lot_id symbol lot_date remaining_qty unit_cost",
                                keys="lot_id", optional_empty=True),
                   "cost_lots", lot_date=source_date, remaining_qty=POSITIVE, unit_cost=POSITIVE)
    subset(holdings.symbol, event_data.symbol, "holdings.symbol")
    subset(lots.symbol, holdings.symbol, "cost_lots.symbol")
    subset(quote_data.symbol, event_data.symbol, "prices.symbol")
    subset(event_data.symbol, quote_data.symbol, "targets.symbol")
    subset(event_data.event_code, EVENTS, "targets.event_code")

    quotes = {row.symbol: row for row in quote_data.itertuples(index=False)}
    events = {row.symbol: row for row in event_data.sort_values("symbol").itertuples(index=False)}
    kinds = {}
    if krx_portfolio:
        catalog = instrument_reference(inputs, events)
        kinds = dict(zip(catalog.symbol, catalog.instrument_type))
    quantity_before = dict(zip(holdings.symbol, holdings.current_qty))
    lot_qty, lot_cost = defaultdict(int), defaultdict(int)
    for row in lots.itertuples(index=False):
        if row.lot_date > iso_date(case["price_date"]):
            raise InputError(f"cost_lots: {row.lot_id}의 매입일이 가격 기준일 이후입니다.")
        lot_qty[row.symbol] += row.remaining_qty
        lot_cost[row.symbol] += row.remaining_qty * row.unit_cost
    if quantity_before != dict(lot_qty):
        raise InputError("종목별 보유 수량과 매입 원가 장부의 잔고가 일치해야 합니다.")
    nav = (case["opening_cash_krw"] + case["retained_basket_value_krw"]
           + sum(quantity * quotes[symbol].price for symbol, quantity in quantity_before.items()))
    if nav != case["expected_nav_krw"] or not nav:
        raise InputError(f"합산 펀드 순자산 {nav:,}원이 케이스의 통제 금액과 일치하지 않습니다.")
    for weight in ("old_target_weight", "target_weight"):
        exposure = sum(getattr(event, weight) for event in events.values())
        if exposure * nav + case["retained_basket_value_krw"] > nav:
            raise InputError(f"targets: {weight}와 잔류 바스켓의 합계가 순자산을 초과합니다.")
    for event in events.values():
        old, new = event.old_target_weight, event.target_weight
        if event.event_code != target_event(old, new) or not event.security_name or not event.reason:
            raise InputError(f"targets: {event.symbol}의 종목명·비중 변화·사유를 확인합니다.")
    requested = {symbol: floor(event.target_weight * nav / quotes[symbol].price) - quantity_before.get(symbol, 0)
                 for symbol, event in events.items()}
    limits = {symbol: limit_price(quote.price, "BUY" if requested[symbol] > 0 else "SELL",
                                  case["limit_buffer_bps"], instrument_type=kinds.get(symbol, ""))
              for symbol, quote in quotes.items()}
    sells = {symbol: -quantity for symbol, quantity in requested.items() if quantity < 0}
    desired_buys = {symbol: quantity for symbol, quantity in requested.items() if quantity > 0}
    min_sell_cash = sum(cash_movement(quantity * limits[symbol], "SELL", case) for symbol, quantity in sells.items())
    max_buy_prices = {symbol: -cash_movement(limits[symbol], "BUY", case) for symbol in desired_buys}
    budget = max(0, case["opening_cash_krw"] + min_sell_cash - case["minimum_cash_krw"])
    buys = cap_buys(desired_buys, max_buy_prices, budget)
    issues = []
    if buys != desired_buys:
        issues.append(Issue("WARNING", "BUY_SCALED", account, "한도 가격과 예상 비용을 반영해 매수를 줄였습니다.",
                            "결제 현금과 조정 후 목표 비중을 확인합니다."))
    worst_case_cash = (case["opening_cash_krw"] + min_sell_cash
                       + sum(cash_movement(quantity * limits[symbol], "BUY", case) for symbol, quantity in buys.items()))
    if worst_case_cash < case["minimum_cash_krw"]:
        issues.append(Issue("BLOCKER", "CASH_RESERVE", account, "동일 결제일의 예상 마감 현금이 하한 미만입니다.",
                            "별도 환매 예정액과 결제 현금을 확인한 뒤 새로 산출합니다."))

    order_rows = []
    for side, quantities in (("SELL", sells), ("BUY", buys)):
        for symbol, quantity in quantities.items():
            if not quantity:
                continue
            event, quote = events[symbol], quotes[symbol]
            current_qty = quantity_before.get(symbol, 0)
            cost = float(Fraction(lot_cost[symbol], current_qty)) if current_qty else None
            amount = quantity * quote.price
            commission, sell_charge = costs(amount, side, case)
            participation = amount / quote.avg_daily_value_krw if quote.avg_daily_value_krw else None
            order_id = f"RB{len(order_rows) + 1:04}"
            if participation is None:
                issues.append(Issue("WARNING", "QUOTE_LIQUIDITY_UNAVAILABLE", order_id,
                                    f"{event.security_name}의 거래 규모 자료가 비어 있습니다.",
                                    "증권사 호가와 거래량으로 주문 가능 수량을 확인합니다."))
            elif participation > case["liquidity_warning_bps"] / BPS:
                issues.append(Issue("WARNING", "ORDER_LIQUIDITY", order_id,
                                    f"{event.security_name} 주문대금이 20일 평균 거래 규모의 {participation:.2%}입니다.",
                                    "동시호가 유동성과 허용 참여율을 확인합니다."))
            event_name = "월말 비중 복원" if krx_portfolio and event.event_code == "SAME" else EVENTS[event.event_code]
            order_rows.append((order_id, account, symbol, event.security_name, side, quantity, cost,
                               quote.price, limits[symbol], amount, commission, sell_charge,
                               float(event.old_target_weight), current_qty * quote.price / nav,
                               float(event.target_weight), event_name, event.reason,
                               participation, "종가 단일가 · 지정가", case["trade_date"], case["settlement_date"]))
    orders = pd.DataFrame(order_rows, columns=[
        "order_id", "account_id", "symbol", "security_name", "side", "quantity", "average_cost_krw",
        "reference_price", "limit_price", "notional_krw", "commission_krw", "sell_charge_krw",
        "old_target_weight", "current_weight", "target_weight", "event", "reason", "adv_participation_rate",
        "execution_instruction", "trade_date", "settlement_date",
    ])
    model_cash = case["opening_cash_krw"] + sum(
        cash_movement(row.notional_krw, row.side, case) for row in orders.itertuples(index=False)
    )
    position_rows = []
    for symbol, event in events.items():
        quote = quotes[symbol]
        before = quantity_before.get(symbol, 0)
        average = Fraction(lot_cost[symbol], before) if before else None
        event_name = "월말 비중 복원" if krx_portfolio and event.event_code == "SAME" else EVENTS[event.event_code]
        position_rows.append((symbol, event.security_name, before, float(average) if average is not None else None,
                              lot_cost[symbol], quote.price, before * quote.price,
                              before * quote.price - lot_cost[symbol], before * quote.price / nav,
                              float(event.old_target_weight), float(event.target_weight),
                              before + buys.get(symbol, 0) - sells.get(symbol, 0),
                              event_name, event.reason))
    positions = pd.DataFrame(position_rows, columns=[
        "symbol", "security_name", "current_qty", "average_cost_krw", "cost_basis_krw", "reference_price",
        "market_value_krw", "unrealized_pnl_krw", "current_weight", "old_target_weight",
        "target_weight", "planned_qty", "event", "reason",
    ])
    event_table = positions[["symbol", "security_name", "event", "old_target_weight", "target_weight", "reason"]].copy()
    event_table["target_change_bp"] = (event_table.target_weight - event_table.old_target_weight) * BPS
    estimated_cost = sum(orders.commission_krw) + sum(orders.sell_charge_krw)
    metrics = {
        "nav_krw": nav, "order_count": len(orders),
        "buy_notional_krw": sum(orders.loc[orders.side.eq("BUY"), "notional_krw"]),
        "sell_notional_krw": sum(orders.loc[orders.side.eq("SELL"), "notional_krw"]),
        "estimated_cost_krw": estimated_cost, "projected_cash_krw": model_cash,
    }
    cash = pd.DataFrame([{
        "opening_cash_krw": case["opening_cash_krw"], "minimum_cash_krw": case["minimum_cash_krw"],
        "projected_cash_krw": model_cash, "worst_limit_cash_krw": worst_case_cash,
        "retained_basket_value_krw": case["retained_basket_value_krw"],
        "retained_basket_close_krw": case["retained_basket_close_krw"],
        "retained_basket_count": case["retained_basket_count"],
        "commission_bps": case["commission_bps"], "sell_charge_bps": case["sell_charge_bps"],
        "settlement_date": case["settlement_date"],
    }])
    context = {key: case[key] for key in ("fund_name", "benchmark", *DATES, "quote_source", "announcement_url")}
    context["scenario"] = case.get(
        "scenario", "공개 정기변경·과거 시세 기반 모의 펀드. 보유·원가·목표비중·체결은 시연 가정.",
    )
    context["stage"] = "order_plan"
    context["account_id"] = account
    if case.get("fund_scope") == "registered":
        context.update(fund_scope="registered", positions_source=case["positions_source"],
                       targets_source=case["targets_source"])
        context["scenario"] = f"{case['positions_source']} · {case['targets_source']}. {context['scenario']}"
    if case.get("demo_case_id"):
        context["demo_case_id"] = case["demo_case_id"]
    ticket_columns = ["order_id", "account_id", "symbol", "security_name", "side", "quantity",
                      "limit_price", "execution_instruction", "trade_date", "settlement_date"]
    extra_sheets = {}
    if krx_portfolio:
        context.update(portfolio_type=case["portfolio_type"],
                       announcement_label=case["announcement_label"], source_label=case["source_label"])
        if "entered_cash_krw" in case:
            cash["entered_cash_krw"] = case["entered_cash_krw"]
            cash["rounding_cash_krw"] = case["rounding_cash_krw"]
        labels = catalog[["symbol", "asset_class", "exchange"]]
        orders = orders.merge(labels, on="symbol", validate="one_to_one")
        orders.insert(4, "asset_class", orders.pop("asset_class"))
        orders["drift_weight"] = orders.current_weight - orders.target_weight
        positions = positions.merge(labels[["symbol", "asset_class"]], on="symbol", validate="one_to_one")
        positions.insert(2, "asset_class", positions.pop("asset_class"))
        positions["drift_weight"] = positions.current_weight - positions.target_weight
        ticket_columns.insert(3, "exchange")
        extra_sheets["Universe"] = catalog.merge(event_data[["symbol", "security_name"]], on="symbol")
        if (inputs.directory / "history.csv").is_file():
            coefficients, correlation_metadata = historical_correlation(inputs, case, list(events))
            context.update(correlation_metadata)
            extra_sheets["Correlation"] = coefficients
    ticket = orders[ticket_columns]
    title = case.get("report_title", "1,000억 원 패시브 펀드 · KOSPI 200 정기변경")
    narrative = (
        f"제목: [모의 검토 요청] {title} 주문 초안\n\n"
        f"{case['fund_name']} ({account}), 산출 기준 NAV {nav:,}원\n"
        f"{case['trade_date']} 종가 단일가 모의 주문 {len(orders)}건, 결제일 {case['settlement_date']}\n"
        f"전일 종가 기준 매수 {metrics['buy_notional_krw']:,}원 / "
        f"매도 {metrics['sell_notional_krw']:,}원 / 예상 거래비용 {estimated_cost:,}원\n"
        "회신에는 주문 배치 ID, 고객 주문번호, 증권사 주문번호 및 체결번호를 함께 기재해 주세요.\n"
        "주문 첨부용: 주문지의 Broker_Ticket 시트를 별도 파일로 추출한 뒤 검토해 주세요.\n"
        "내부 확인 자료: Orders, Positions, Cash 시트\n"
    )
    return Result(
        title, metrics, issues,
        {"broker_orders_draft.xlsx": {"Orders": orders, "Broker_Ticket": ticket, "Positions": positions,
                                      "Index_Changes": event_table, "Cash": cash, "Quotes": quote_data,
                                      "Cost_Lots": lots, **extra_sheets, "Issues": issues_frame(issues)}},
        "broker_email_draft.txt", narrative, "모의 패시브 펀드 주문 초안의 검토 항목을 설명하는 한국어 문단 작성",
        context=context,
    )
