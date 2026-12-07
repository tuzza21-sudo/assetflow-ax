from collections import defaultdict

import pandas as pd

from assetflow.core import Issue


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
