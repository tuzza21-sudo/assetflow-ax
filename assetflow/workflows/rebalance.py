from fractions import Fraction

import pandas as pd

from assetflow.core import InputError, Inputs, Issue, Result, convert, decimal, integer, issues_frame, subset


def cap_buys(requests: dict[str, int], prices: dict[str, int], budget: int) -> dict[str, int]:
    cost = sum(quantity * prices[symbol] for symbol, quantity in requests.items())
    if cost <= budget:
        return requests
    quotas = {symbol: Fraction(quantity * budget, cost) for symbol, quantity in requests.items()}
    buys = {symbol: int(quota) for symbol, quota in quotas.items()}
    remaining = budget - sum(quantity * prices[symbol] for symbol, quantity in buys.items())
    for symbol in sorted(requests, key=lambda symbol: (buys[symbol] - quotas[symbol], symbol)):
        if buys[symbol] < requests[symbol] and prices[symbol] <= remaining:
            buys[symbol] += 1
            remaining -= prices[symbol]
    return buys


def reconcile(orders: pd.DataFrame, fills: pd.DataFrame, issues: list[Issue]) -> pd.DataFrame:
    valid_fills: dict[str, list] = {ref: [] for ref in orders.order_id}
    index = {row.order_id: row for row in orders.itertuples(index=False)}
    rows = []
    for fill in fills.itertuples(index=False):
        order = index.get(fill.order_id)
        if order is None or (fill.account_id, fill.symbol, fill.side) != (
            order.account_id, order.symbol, order.side
        ):
            issues.append(Issue("BLOCKER", "FILL_IDENTITY", fill.fill_id,
                                f"{fill.order_id}의 주문번호/계좌/종목/방향이 일치하지 않습니다.",
                                "브로커 체결 원본의 식별자를 확인합니다."))
            rows.append((fill.order_id, fill.account_id, fill.symbol, fill.side,
                         None, fill.quantity, fill.price, "BLOCKER", fill.fill_id))
            continue
        valid_fills[order.order_id].append(fill)

    for order in orders.itertuples(index=False):
        matched = valid_fills[order.order_id]
        quantity = sum(fill.quantity for fill in matched)
        average = sum(fill.quantity * fill.price for fill in matched) / quantity if quantity else None
        breach = any(fill.price > order.limit_price if order.side == "BUY"
                     else fill.price < order.limit_price for fill in matched)
        status = "MATCHED"
        if breach:
            status = "BLOCKER"
            issues.append(Issue("BLOCKER", "FILL_LIMIT", order.order_id,
                                "한도 가격을 벗어난 개별 체결이 있습니다.", "브로커 체결가를 확인합니다."))
        if quantity > order.quantity:
            status = "BLOCKER"
            issues.append(Issue("BLOCKER", "FILL_OVER", order.order_id,
                                f"{quantity}주 체결 / {order.quantity}주 주문", "중복·초과 체결을 확인합니다."))
        elif quantity < order.quantity:
            if status != "BLOCKER":
                status = "WARNING"
            issues.append(Issue("WARNING", "FILL_PENDING", order.order_id,
                                f"{quantity}주 체결 / {order.quantity}주 주문", "미체결 잔량 상태를 확인합니다."))
        rows.append((order.order_id, order.account_id, order.symbol, order.side, order.quantity,
                     quantity, average, status, ", ".join(fill.fill_id for fill in matched)))
    return pd.DataFrame(rows, columns=[
        "order_id", "account_id", "symbol", "side", "order_qty", "filled_qty",
        "average_fill_price", "status", "fill_ids",
    ])


def run(inputs: Inputs, _as_of=None) -> Result:
    if (inputs.directory / "passive_case.json").is_file():
        from assetflow.workflows.passive import run as run_passive

        return run_passive(inputs)

    positive = lambda value: integer(value, minimum=1)
    accounts = convert(inputs.table("accounts", "account_id account_type cash minimum_cash", keys="account_id"),
                       "accounts", cash=integer, minimum_cash=integer)
    price_table = convert(inputs.table("prices", "symbol price", keys="symbol"), "prices", price=positive)
    positions = convert(inputs.table("holdings", "account_id symbol quantity", keys="account_id symbol",
                                     optional_empty=True), "holdings", quantity=integer)
    targets = convert(inputs.table("targets", "account_id symbol target_weight", keys="account_id symbol"),
                      "targets", target_weight=lambda value: decimal(value, "0", "1"))
    fills = convert(inputs.table("fills", "fill_id order_id account_id symbol side quantity price",
                                 keys="fill_id", optional_empty=True), "fills", quantity=positive, price=positive)
    prices = dict(zip(price_table.symbol, price_table.price))
    subset(accounts.account_type, {"FUND", "MANDATE"}, "accounts.account_type")
    for frame, name in [(positions, "holdings"), (targets, "targets")]:
        subset(frame.account_id, accounts.account_id, f"{name}.account_id")
        subset(frame.symbol, prices, f"{name}.symbol")
    subset(accounts.account_id, targets.account_id, "목표 비중이 누락된 계좌")
    subset(fills.side, {"BUY", "SELL"}, "fills.side")
    issues, order_rows, exposure_rows, cash_rows = [], [], [], []
    for account in accounts.sort_values("account_id").itertuples(index=False):
        holdings = positions[positions.account_id.eq(account.account_id)]
        weights = targets[targets.account_id.eq(account.account_id)]
        quantities = dict(zip(holdings.symbol, holdings.quantity))
        goals = {row.symbol: Fraction(row.target_weight) for row in weights.itertuples(index=False)}
        if sum(goals.values()) > 1:
            raise InputError(f"{account.account_id}: 목표 비중 합계가 100%를 초과합니다.")
        symbols = sorted(quantities.keys() | goals.keys())
        nav = account.cash + sum(quantity * prices[symbol] for symbol, quantity in quantities.items())
        if nav <= 0:
            raise InputError(f"{account.account_id}: 평가 자산이 0원입니다.")
        desired = {symbol: int(goals.get(symbol, 0) * nav / prices[symbol]) - quantities.get(symbol, 0)
                   for symbol in symbols}
        sells = {symbol: -quantity for symbol, quantity in desired.items() if quantity < 0}
        requested_buys = {symbol: quantity for symbol, quantity in desired.items() if quantity > 0}
        available = account.cash + sum(quantity * prices[symbol] for symbol, quantity in sells.items())
        buys = cap_buys(requested_buys, prices, max(0, available - account.minimum_cash))
        projected_cash = available - sum(quantity * prices[symbol] for symbol, quantity in buys.items())
        cash_rows.append((account.account_id, account.account_type, nav, account.cash,
                          account.minimum_cash, projected_cash, projected_cash / nav))
        if projected_cash < account.minimum_cash:
            issues.append(Issue("BLOCKER", "CASH_RESERVE", account.account_id,
                                f"예상 현금 {projected_cash:,}원 / 최소 {account.minimum_cash:,}원",
                                "운용 지시와 현금 유입 일정을 확인합니다."))
        if buys != requested_buys:
            issues.append(Issue("WARNING", "BUY_SCALED", account.account_id,
                                "최소 현금을 반영해 매수 요청 수량을 조정했습니다.",
                                "조정 후 종목 비중을 확인합니다."))
        for symbol in symbols:
            price = prices[symbol]
            current = quantities.get(symbol, 0)
            delta = buys.get(symbol, 0) - sells.get(symbol, 0)
            exposure_rows.append((account.account_id, symbol, current, current * price / nav,
                                  float(goals.get(symbol, 0)), current + delta, (current + delta) * price / nav))
            if delta:
                order_rows.append((f"RB{len(order_rows) + 1:04}", account.account_id, symbol,
                                   "BUY" if delta > 0 else "SELL", abs(delta), price, abs(delta) * price))
    orders = pd.DataFrame(order_rows, columns=[
        "order_id", "account_id", "symbol", "side", "quantity", "limit_price", "notional_krw",
    ])
    matches = reconcile(orders, fills, issues)
    exposures = pd.DataFrame(exposure_rows, columns=[
        "account_id", "symbol", "current_qty", "current_weight", "target_weight",
        "projected_qty", "projected_weight",
    ])
    cash = pd.DataFrame(cash_rows, columns=[
        "account_id", "account_type", "nav_krw", "cash_krw", "minimum_cash_krw",
        "projected_cash_krw", "projected_cash_weight",
    ])
    metrics = {"account_count": len(accounts), "order_count": len(orders), "fill_count": len(fills)}
    return Result(
        "리밸런싱 주문 및 체결 대조", metrics, issues,
        {"broker_orders_draft.xlsx": {"Orders": orders, "Weights": exposures, "Cash": cash},
         "fill_reconciliation.xlsx": {"Reconciliation": matches, "Issues": issues_frame(issues)}},
        "broker_email_draft.txt",
        f"제목: [검토 요청] 리밸런싱 주문지 초안\n\n안녕하세요.\n"
        f"{len(accounts)}개 계좌의 목표 비중과 예상 현금을 반영한 주문 {len(orders)}건을 작성했습니다.\n"
        "첨부 예정: broker_orders_draft.xlsx\n"
        "계좌, 종목, 방향, 수량 및 한도 가격을 확인해 주세요.\n"
        "내부 확인 자료: fill_reconciliation.xlsx\n",
        "증권사 주문 이메일의 검토용 초안을 한국어로 작성",
    )
