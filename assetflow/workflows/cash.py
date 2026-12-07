from collections import defaultdict

import pandas as pd

from assetflow.core import InputError, Issue, convert, integer, source_date, subset


SCHEDULE_IN = {"SUBSCRIPTION", "SELL", "DIVIDEND", "INTEREST", "FX_IN"}
SCHEDULE_OUT = {"REDEMPTION", "BUY", "FEE", "TAX", "FX_OUT"}


def reconcile_cash(nav, flows, trades, ledger, report_date):
    """Tie ledger movements to source records and compare closing cash, in whole KRW."""
    issues = []
    expected = {}
    for row in flows.itertuples(index=False):
        category = "SUBSCRIPTION" if row.amount_krw > 0 else "REDEMPTION"
        expected[(row.date, row.account_id, category, row.flow_id)] = row.amount_krw
    for row in trades.itertuples(index=False):
        expected[(row.date, row.account_id, row.side, row.trade_id)] = (
            -row.quantity * row.price if row.side == "BUY" else row.quantity * row.price
        )
    observed = defaultdict(int)
    movements = defaultdict(int)
    for row in ledger.itertuples(index=False):
        movements[(row.date, row.account_id)] += row.amount_krw
        if row.category in {"BUY", "SELL", "SUBSCRIPTION", "REDEMPTION"}:
            observed[(row.date, row.account_id, row.category, row.reference_id)] += row.amount_krw
    source_rows = []
    bad_days = set()
    for key in sorted(expected.keys() | observed.keys()):
        before, after = expected.get(key), observed.get(key)
        status = "MATCHED" if before == after else "BLOCKER"
        source_rows.append((*key, before, after, status))
        if status == "BLOCKER":
            bad_days.add(key[:2])
            issues.append(Issue("BLOCKER", "CASH_SOURCE", "/".join(map(str, key)),
                                f"원천 금액 {before} / 원장 금액 {after}",
                                "거래·자금흐름의 참조번호와 원장 전표를 확인합니다."))

    cash_rows = []
    for row in nav.itertuples(index=False):
        calculated = row.opening_cash + movements[(row.date, row.account_id)]
        difference = row.cash_krw - calculated
        key = (row.date, row.account_id)
        if difference:
            issues.append(Issue("BLOCKER", "CASH_CLOSE", f"{row.date}/{row.account_id}",
                                f"보고 마감 현금과 원장 계산값의 차이 {difference:,}원",
                                "기초 잔액과 당일 거래·수수료·입출금을 재확인합니다."))
        cash_rows.append((*key, row.opening_cash, movements[key], calculated, row.cash_krw,
                          difference, "BLOCKER" if difference or key in bad_days else "MATCHED"))
    cash = pd.DataFrame(cash_rows, columns=[
        "date", "account_id", "opening_cash_krw", "net_movement_krw", "calculated_close_krw",
        "reported_close_krw", "difference_krw", "status",
    ])
    source = pd.DataFrame(source_rows, columns=[
        "date", "account_id", "category", "reference_id", "source_krw", "ledger_krw", "status",
    ])
    return {"Daily_Cash": cash[cash.date.eq(report_date)], "Period_Cash": cash,
            "Source_Tie_Out": source, "Ledger": ledger}, issues


def cash_outlook(inputs, daily, daily_cash, accounts, report_date):
    """Tie booked cash to external balances and roll pending items by value date."""
    if not any(inputs.has_table(name) for name in ("cash_positions", "cash_schedule")):
        return {}, []
    signed = lambda value: integer(value, minimum=-999_999_999_999_999)
    positions = convert(inputs.table(
        "cash_positions", "date account_id custodian_cash_krw minimum_cash_krw", keys="date account_id"),
        "cash_positions", date=source_date, custodian_cash_krw=signed, minimum_cash_krw=integer)
    schedule = convert(inputs.table(
        "cash_schedule", "date value_date account_id cash_event_id category amount_krw",
        keys="account_id cash_event_id", optional_empty=True),
        "cash_schedule", date=source_date, value_date=source_date, amount_krw=signed)
    subset(positions.account_id, accounts, "cash_positions 계좌")
    subset(schedule.account_id, accounts, "cash_schedule 계좌")
    subset(schedule.category, SCHEDULE_IN | SCHEDULE_OUT, "cash_schedule 분류")
    for row in schedule.itertuples(index=False):
        if row.date > row.value_date or row.amount_krw == 0 or (row.amount_krw > 0) != (row.category in SCHEDULE_IN):
            raise InputError(f"cash_schedule/{row.cash_event_id}: 예정일과 금액 부호를 확인합니다.")
    positions = positions[positions.date.eq(report_date)]
    pending = schedule[schedule.date.le(report_date) & schedule.value_date.gt(report_date)].sort_values(
        ["account_id", "value_date", "cash_event_id"])
    outstanding = {(account, day): items for (account, day), items in pending.groupby(["account_id", "value_date"])}
    closing = dict(zip(daily_cash.account_id, daily_cash.calculated_close_krw))
    snapshot = {row.account_id: row for row in positions.itertuples(index=False)}
    tie, forecast, issues = [], [], []
    for row in daily.itertuples(index=False):
        account = row.account_id
        record = f"{report_date}/{account}"
        custody = snapshot.get(account)
        cash = closing[account]
        if custody is None:
            issues.append(Issue("BLOCKER", "CUSTODY_MISSING", record, "수탁 잔고 미수신",
                                "동일 기준일의 수탁 잔고를 가져옵니다."))
            tie.append((report_date, account, cash, row.cash_krw, None, None, "BLOCKER"))
            continue
        actual = custody.custodian_cash_krw
        difference = actual - row.cash_krw
        if difference:
            issues.append(Issue("BLOCKER", "CUSTODY_CASH", record,
                                f"수탁 잔고와 회계 현금 차이 {difference:+,}원",
                                "기준 시각, 미결제, 입출금 및 마감 원장을 확인합니다."))
        tie.append((report_date, account, cash, row.cash_krw, actual, difference,
                    "BLOCKER" if difference or row.cash_krw != cash else "MATCHED"))
        balance = actual
        dates = [report_date, *sorted(day for (owner, day) in outstanding if owner == account)]
        for day in dates:
            items = outstanding.get((account, day))
            incoming = sum(amount for amount in items.amount_krw if amount > 0) if items is not None else 0
            outgoing = -sum(amount for amount in items.amount_krw if amount < 0) if items is not None else 0
            upcoming = balance + incoming - outgoing
            shortfall = max(0, custody.minimum_cash_krw - upcoming)
            forecast.append((day, account, balance, incoming, outgoing, upcoming,
                             custody.minimum_cash_krw, shortfall, "WARNING" if shortfall else "MATCHED"))
            if shortfall:
                issues.append(Issue("WARNING", "CASH_FORECAST_SHORTFALL", f"{day}/{account}",
                                    f"최소 보유현금 대비 {shortfall:,}원 부족 예상",
                                    "예정 입출금과 결제일을 검토하고 자금 조달 또는 지급 계획을 확인합니다."))
            balance = upcoming
    return {
        "Custody_Cash": pd.DataFrame(tie, dtype=object, columns=[
            "date", "account_id", "calculated_close_krw", "reported_close_krw", "custodian_cash_krw",
            "difference_krw", "status",
        ]),
        "Cash_Forecast": pd.DataFrame(forecast, columns=[
            "value_date", "account_id", "opening_cash", "scheduled_inflow_krw", "scheduled_outflow_krw",
            "forecast_cash_krw", "minimum_cash_krw", "cash_shortfall_krw", "status",
        ]),
        "Scheduled_Cash": pending,
    }, issues
