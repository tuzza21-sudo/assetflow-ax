from collections import defaultdict
from fractions import Fraction
from math import prod

import pandas as pd

from assetflow.core import InputError, Inputs, Issue, Result, convert, integer, issues_frame, source_date, subset
from assetflow.workflows.cash import reconcile_cash


def run(inputs: Inputs, as_of=None) -> Result:
    positive = lambda value: integer(value, minimum=1)
    signed = lambda value: integer(value, minimum=-999_999_999_999_999)
    nav = convert(inputs.table("nav", "date account_id nav_krw cash_krw", keys="date account_id"),
                  "nav", date=source_date, nav_krw=positive, cash_krw=signed)
    flows = convert(inputs.table("cash_flows", "date account_id flow_id amount_krw", keys="flow_id",
                                 optional_empty=True), "cash_flows", date=source_date, amount_krw=signed)
    trades = convert(inputs.table("trades", "date account_id trade_id symbol side quantity price",
                                  keys="trade_id", optional_empty=True),
                     "trades", date=source_date, quantity=positive, price=positive)
    ledger = convert(inputs.table("ledger", "date account_id movement_id category reference_id amount_krw",
                                  keys="movement_id", optional_empty=True), "ledger", date=source_date, amount_krw=signed)
    holdings = convert(inputs.table("holdings", "date account_id symbol market_value_krw",
                                    keys="date account_id symbol", optional_empty=True),
                       "holdings", date=source_date, market_value_krw=integer)
    subset(trades.side, {"BUY", "SELL"}, "trades.side")
    inflows = {"SUBSCRIPTION", "SELL", "INCOME"}
    outflows = {"REDEMPTION", "BUY", "FEE"}
    subset(ledger.category, inflows | outflows, "ledger.category")
    if any(row.amount_krw == 0 or (row.amount_krw > 0) != (row.category in inflows)
           for row in ledger.itertuples(index=False)):
        raise InputError("ledger: 자금 이동 분류와 금액의 부호를 확인합니다.")
    if flows.amount_krw.eq(0).any():
        raise InputError("cash_flows: 입출금 금액이 0원입니다.")
    for frame, name in [(flows, "cash_flows"), (trades, "trades"), (ledger, "ledger"), (holdings, "holdings")]:
        subset(zip(frame.date, frame.account_id), set(zip(nav.date, nav.account_id)), f"{name}의 날짜/계좌")
    report_date = as_of or max(nav.date)
    dates = sorted(set(nav.date))
    if report_date not in dates:
        raise InputError(f"nav: 보고 기준일 {report_date}의 자료가 없습니다.")
    month_start = report_date.replace(day=1)
    prior_dates = [day for day in dates if day < month_start]
    if not prior_dates:
        raise InputError("nav: 월간 수익률 계산에 전월 마지막 관측 NAV가 필요합니다.")
    opening_date = prior_dates[-1]
    window = nav[nav.date.between(opening_date, report_date)].sort_values(["account_id", "date"])
    accounts = set(window.account_id)
    if any(set(daily.account_id) != accounts for _, daily in window.groupby("date")):
        raise InputError("nav: 보고 기간 중 일부 관측일의 계좌 NAV가 누락되었습니다.")
    flows = flows[flows.date.between(month_start, report_date)]
    ledger = ledger[ledger.date.between(month_start, report_date)]
    trades = trades[trades.date.between(month_start, report_date)]
    holdings = holdings[holdings.date.eq(report_date)].copy()
    net_flows = defaultdict(int)
    for row in flows.itertuples(index=False):
        net_flows[row.date, row.account_id] += row.amount_krw
    period_rows, month_rows, issues = [], [], []
    for account, rows in window.groupby("account_id", sort=True):
        opening, *days = rows.itertuples(index=False)
        previous_nav, previous_cash = opening.nav_krw, opening.cash_krw
        returns, account_flows = [], []
        for row in days:
            flow = net_flows[row.date, account]
            adjusted_nav = row.nav_krw - flow
            if adjusted_nav <= 0:
                raise InputError(f"{row.date}/{account}: 외부 현금흐름 차감 후 NAV가 0원 이하입니다.")
            daily_return = Fraction(adjusted_nav, previous_nav) - 1
            returns.append(daily_return)
            account_flows.append(flow)
            period_rows.append((row.date, account, previous_nav, row.nav_krw, flow, float(daily_return),
                                previous_cash, row.cash_krw))
            previous_nav, previous_cash = row.nav_krw, row.cash_krw
        month_rows.append((account, opening_date, report_date, len(returns), opening.nav_krw,
                           previous_nav, sum(account_flows), float(prod(1 + value for value in returns) - 1)))
    period = pd.DataFrame(period_rows, columns=[
        "date", "account_id", "opening_nav_krw", "nav_krw", "net_external_flow_krw",
        "daily_return", "opening_cash", "cash_krw",
    ])
    monthly = pd.DataFrame(month_rows, columns=[
        "account_id", "opening_date", "as_of", "observations", "opening_nav_krw", "closing_nav_krw",
        "net_external_flow_krw", "monthly_return",
    ])
    daily = period[period.date.eq(report_date)].copy()
    closing_nav = dict(zip(daily.account_id, daily.nav_krw))
    holdings["portfolio_weight"] = [
        row.market_value_krw / closing_nav[row.account_id] for row in holdings.itertuples(index=False)
    ]
    daily["cash_weight"] = daily.cash_krw / daily.nav_krw
    values = defaultdict(int)
    for row in holdings.itertuples(index=False):
        values[row.account_id] += row.market_value_krw
    for row in daily.itertuples(index=False):
        difference = row.nav_krw - row.cash_krw - values[row.account_id]
        if difference:
            issues.append(Issue("BLOCKER", "NAV_COMPONENTS", row.account_id,
                                f"NAV와 증권 평가액·현금의 합계 차이 {difference:,}원",
                                "평가 시점과 보유 종목 누락 여부를 확인합니다."))
    cash_sheets, cash_issues = reconcile_cash(period, flows, trades, ledger, report_date)
    issues.extend(cash_issues)
    cash_sheets["Issues"] = issues_frame(cash_issues)
    metrics = {"as_of": report_date.isoformat(), "account_count": len(accounts),
               "daily_nav_krw": sum(daily.nav_krw), "period_trade_count": len(trades),
               "period_net_external_flow_krw": sum(flows.amount_krw)}
    daily_summary = "\n".join(
        f"- {row.account_id}: NAV {row.nav_krw:,}원, 일간 수익률 {row.daily_return:+.2%}, "
        f"월 누적 {monthly.loc[monthly.account_id.eq(row.account_id), 'monthly_return'].iloc[0]:+.2%}"
        for row in daily.itertuples(index=False)
    )
    return Result(
        "일일·월간 운용보고 및 자금일보", metrics, issues,
        {"operations_report.xlsx": {"Daily": daily, "Monthly": monthly, "Daily_History": period,
                                    "Exposure": holdings, "Trades": trades, "Issues": issues_frame(issues)},
         "daily_cash_report.xlsx": cash_sheets},
        "portfolio_commentary_draft.txt",
        f"{report_date} 운용보고 초안\n"
        f"{len(accounts)}개 계좌의 합산 NAV는 {metrics['daily_nav_krw']:,}원입니다.\n{daily_summary}\n"
        "수익률은 외부 입출금이 일말에 발생한 것으로 가정해 조정했습니다.\n"
        "자금일보의 원천 대조 결과와 마감 현금 차이를 확인해 주세요.\n",
        "운용 현황 및 자금일보 확인 사항을 설명하는 한국어 보고서 문단 작성",
    )
