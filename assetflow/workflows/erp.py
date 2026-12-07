"""Reconcile fund fees payable to the management company's ERP receivables."""

from collections import defaultdict

import pandas as pd

from assetflow.core import InputError, Issue, Result, convert, integer, issues_frame, source_date, subset


INPUTS = {
    "fee_funds": "펀드 코드 연결표",
    "fund_fee_ledger": "펀드회계 미지급 명세",
    "erp_fee_ledger": "회사 ERP 미수 명세",
}
WORKBOOK = "erp_fee_reconciliation.xlsx"
FEE_TYPES = {"MANAGEMENT", "PERFORMANCE"}


def read_ledger(inputs, name, id_column):
    columns = f"{id_column} source_fund_code period_end fee_type settlement_ref amount_krw"
    return convert(inputs.table(name, columns, keys=id_column, optional_empty=True),
                   name, period_end=source_date, amount_krw=lambda value: integer(value, minimum=1))


def grouped_ledger(frame, lookup, kind, issues):
    grouped = defaultdict(list)
    mapped = []
    subset(frame.fee_type, FEE_TYPES, kind)
    for number, row in enumerate(frame.itertuples(index=False), 2):
        fund = lookup.get(row.source_fund_code)
        mapped.append(fund)
        if not fund or not row.settlement_ref:
            issues.append(Issue("BLOCKER", "ERP_SOURCE_KEY", f"{kind}/{number}",
                                "펀드 코드 매핑 또는 공통 정산번호 누락",
                                "원천 파일과 펀드 코드 연결표에서 대사할 키를 확인합니다."))
            continue
        grouped[(fund, row.period_end, row.fee_type, row.settlement_ref)].append(row)
    return grouped, frame.assign(fund_id=mapped, source_row=range(2, len(frame) + 2))


def reconcile_fees(inputs):
    funds = inputs.table("fee_funds", "fund_id fund_name accounting_fund_code erp_fund_code",
                         keys="fund_id accounting_fund_code erp_fund_code")
    for code in ("fund_id", "accounting_fund_code", "erp_fund_code"):
        if funds[code].duplicated().any():
            raise InputError(f"fee_funds: {code}는 펀드별로 고유해야 합니다.")
    issues = []
    booked, fund_rows = grouped_ledger(
        read_ledger(inputs, "fund_fee_ledger", "fund_entry_id"),
        dict(zip(funds.accounting_fund_code, funds.fund_id)), "펀드회계", issues)
    receivable, erp_rows = grouped_ledger(
        read_ledger(inputs, "erp_fee_ledger", "erp_entry_id"),
        dict(zip(funds.erp_fund_code, funds.fund_id)), "회사 ERP", issues)
    names = dict(zip(funds.fund_id, funds.fund_name))
    rows = []
    for key in sorted(booked.keys() | receivable.keys()):
        fund, period, fee_type, reference = key
        payables, receivables = booked.get(key, []), receivable.get(key, [])
        payable = sum(entry.amount_krw for entry in payables) if payables else None
        receivable_amount = sum(entry.amount_krw for entry in receivables) if receivables else None
        gap = (receivable_amount or 0) - (payable or 0)
        record = f"{fund}/{period}/{fee_type}/{reference}"
        status = "MATCHED"
        if not payables or not receivables:
            missing = "펀드회계 미지급" if not payables else "ERP 미수"
            issues.append(Issue("BLOCKER", "ERP_FEE_MISSING", record, f"{missing} 내역 없음",
                                "정산기간과 정산번호, 양쪽 마감 자료를 확인합니다."))
            status = "BLOCKER"
        elif gap:
            issues.append(Issue("BLOCKER", "ERP_FEE_AMOUNT", record,
                                f"ERP 미수와 펀드회계 미지급 차이 {gap:+,}원",
                                "보수 산정 기간, 세금 포함 여부와 정산 전표를 확인합니다."))
            status = "BLOCKER"
        rows.append((fund, names[fund], period, fee_type, reference, payable, receivable_amount, gap, status,
                     ", ".join(entry.fund_entry_id for entry in payables),
                     ", ".join(entry.erp_entry_id for entry in receivables)))
    return {
        "Fee_Reconciliation": pd.DataFrame(rows, dtype=object, columns=[
            "fund_id", "fund_name", "period_end", "fee_type", "settlement_ref", "fund_payable_krw",
            "erp_receivable_krw", "difference_krw", "status", "fund_entry_ids", "erp_entry_ids",
        ]),
        "Fund_Fee_Entries": fund_rows, "ERP_Fee_Entries": erp_rows, "Fee_Fund_Mapping": funds,
        "Issues": issues_frame(issues),
    }, issues


def run(inputs):
    sheets, issues = reconcile_fees(inputs)
    tied = sheets["Fee_Reconciliation"]
    return Result(
        "펀드회계·회사 ERP 보수 대사", {"settlement_count": len(tied), "finding_count": len(issues)}, issues,
        {WORKBOOK: sheets}, "erp_fee_summary.txt",
        f"보수 정산 {len(tied)}건, 검증 항목 {len(issues)}건. 원천 전표와 차이를 확인하세요.\n",
        "펀드회계와 회사 ERP의 보수 정산 대사",
        context={"stage": "erp_fee_reconciliation"},
    )
