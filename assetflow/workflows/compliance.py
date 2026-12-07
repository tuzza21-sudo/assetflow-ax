import pandas as pd
from openpyxl import load_workbook

from assetflow.core import InputError, Inputs, Issue, Result, decimal, integer, issues_frame


REPORT_COLUMNS = [
    "report_code", "account_type", "reported_nav_krw", "cash_krw", "securities_krw", "gross_exposure_ratio",
]
FIELD_MAP = {
    "nav": ("reported_nav_krw", integer),
    "cash": ("cash_krw", integer),
    "securities": ("securities_krw", integer),
    "gross_exposure": ("gross_exposure_ratio", lambda value: float(decimal(value, "0", "2"))),
}


def run(inputs: Inputs, _as_of=None) -> Result:
    source = inputs.table("source_balances", "account_id nav cash securities gross_exposure")
    master = inputs.table("account_master", "account_id report_code account_type",
                          keys="account_id")
    if master.report_code.eq("").any() or master.report_code.duplicated().any():
        raise InputError("account_master: 고유한 보고 계좌 코드가 필요합니다.")
    if not set(master.account_type) <= {"FUND", "MANDATE"}:
        raise InputError("account_master: 계좌 유형은 FUND 또는 MANDATE여야 합니다.")
    content = inputs.read("report_template.xlsx")
    try:
        template = load_workbook(content)
    except Exception as exc:
        raise InputError(f"report_template.xlsx 읽기 실패: {exc}") from exc
    if template.sheetnames != ["Report"] or [cell.value for cell in template["Report"][1]] != REPORT_COLUMNS:
        raise InputError("report_template.xlsx: Report 시트의 양식 열이 예상 스키마와 다릅니다.")
    if any(cell.value is not None for row in template["Report"].iter_rows(min_row=2) for cell in row):
        raise InputError("report_template.xlsx: 헤더 아래는 입력 전 빈 양식이어야 합니다.")
    lookup = {row.account_id: row for row in master.itertuples(index=False)}
    duplicates = set(source.loc[source.account_id.duplicated(keep=False), "account_id"])
    issues, rows = [], []
    for number, row in enumerate(source.itertuples(index=False), 2):
        record = f"{row.account_id or '미기재'} (원천 {number}행)"
        account = lookup.get(row.account_id)
        if not row.account_id:
            issues.append(Issue("BLOCKER", "REQUIRED", record, "account_id 누락",
                                "원천 파일에 계좌 식별자를 입력합니다."))
        elif account is None:
            issues.append(Issue("BLOCKER", "UNMAPPED_ACCOUNT", record, "보고 계좌 코드 매핑 없음",
                                "기준정보의 보고 코드를 확인합니다."))
        if row.account_id and row.account_id in duplicates:
            issues.append(Issue("BLOCKER", "DUPLICATE_ACCOUNT", record, "계좌가 여러 행에 존재",
                                "원천 파일에서 중복 잔고 행을 확인합니다."))
        values = {}
        for source_column, (target, parse) in FIELD_MAP.items():
            raw = getattr(row, source_column)
            try:
                if not raw:
                    raise ValueError("필수 값 누락")
                values[target] = parse(raw)
            except ValueError as exc:
                issues.append(Issue("BLOCKER", "INVALID_VALUE" if raw else "REQUIRED", record,
                                    f"{target}: {exc}", "원천 항목을 확인한 후 다시 실행합니다."))
                values[target] = raw or None
        balance = [values[name] for name in REPORT_COLUMNS[2:5]]
        if all(isinstance(value, int) for value in balance) and balance[0] != sum(balance[1:]):
            issues.append(Issue("BLOCKER", "NAV_TIE_OUT", record,
                                f"NAV와 현금·증권 합계 차이 {balance[0] - sum(balance[1:]):,}원",
                                "동일 기준일의 현금·증권 평가액과 NAV를 확인합니다."))
        rows.append({"report_code": account.report_code if account else None,
                     "account_type": account.account_type if account else None, **values})
    for account_id in sorted(set(lookup) - set(source.account_id)):
        issues.append(Issue("BLOCKER", "MISSING_ACCOUNT", account_id, "보고 대상 계좌의 원천 잔고 누락",
                            "기준정보와 잔고 추출 범위를 대조합니다."))
    report = pd.DataFrame(rows, columns=REPORT_COLUMNS, dtype=object)
    mapping = pd.DataFrame(
        [("account_master.report_code", "report_code"), ("account_master.account_type", "account_type"),
         *((source_name, target) for source_name, (target, _) in FIELD_MAP.items())],
        columns=["source_field", "report_field"],
    )
    raw_rows = source.assign(source_row=range(2, len(source) + 2))
    metrics = {"source_row_count": len(source), "report_row_count": len(report), "finding_count": len(issues)}
    return Result(
        "감독보고용 데이터 매핑 및 검증 (가상 양식)", metrics, issues,
        {"regulatory_report_draft.xlsx": {"Report": report},
         "validation_report.xlsx": {"Issues": issues_frame(issues), "Field_Mapping": mapping,
                                    "Source_Rows": raw_rows}},
        "validation_commentary_draft.txt",
        f"가상 보고 양식 검토 요약\n원천 {len(source)}행을 매핑했고 검증 항목 {len(issues)}건이 발견됐습니다.\n"
        + ("\n".join(f"- {issue.record}: {issue.detail} {issue.next_step}" for issue in issues)
           if issues else "표본 검증 규칙을 통과했습니다.") + "\n",
        "가상 감독보고의 검증 결과 유형과 담당자 수정 순서를 설명하는 한국어 문단 작성",
        {"regulatory_report_draft.xlsx": template},
    )
