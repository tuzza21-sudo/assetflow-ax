import json

import pandas as pd
from openpyxl import load_workbook

from assetflow.core import InputError, Inputs, Issue, Result, convert, decimal, integer, iso_date, issues_frame, source_date
from assetflow.workflows import disclosures


REPORT_COLUMNS = [
    "report_code", "account_type", "reported_nav_krw", "cash_krw", "securities_krw", "gross_exposure_ratio",
]
FIELD_MAP = {
    "nav": ("reported_nav_krw", integer),
    "cash": ("cash_krw", integer),
    "securities": ("securities_krw", integer),
    "gross_exposure": ("gross_exposure_ratio", lambda value: float(decimal(value, "0", "2"))),
}


def filing_config(inputs):
    if not (inputs.directory / "filing_config.json").is_file():
        if inputs.has_table("prior_report"):
            raise InputError("prior_report의 기준일을 확인하려면 filing_config.json이 필요합니다.")
        return None
    try:
        config = json.load(inputs.read("filing_config.json"))
        for name in ("report_name", "form_version"):
            if not isinstance(config[name], str) or not config[name].strip():
                raise ValueError(f"{name}은 비어 있지 않은 문자열이어야 합니다.")
        dates = [iso_date(config[name]) for name in ("prior_as_of", "as_of", "due_date")]
        if not dates[0] < dates[1] <= dates[2]:
            raise ValueError("전기 기준일, 당기 기준일, 관리 기한을 순서대로 입력합니다.")
        config["nav_change_threshold"] = decimal(str(config["nav_change_threshold"]), "0.0001", "10")
    except (KeyError, TypeError, ValueError) as exc:
        raise InputError(f"filing_config.json: {exc}") from exc
    return config


def filing_review(inputs, config, rows, issues):
    prior = convert(inputs.table("prior_report", "report_code as_of reported_nav_krw", keys="report_code",
                                 optional_empty=True), "prior_report", as_of=source_date,
                    reported_nav_krw=integer)
    if not prior.as_of.eq(iso_date(config["prior_as_of"])).all():
        raise InputError("prior_report 기준일이 filing_config.json의 전기 기준일과 다릅니다.")
    prior_values = dict(zip(prior.report_code, prior.reported_nav_krw))
    comparison = []
    for code, amount in rows.items():
        previous = prior_values.get(code)
        change = amount - previous if amount is not None and previous is not None else None
        rate = change / previous if change is not None and previous else None
        status = "MATCHED"
        if amount is None:
            status = "BLOCKER"
        elif previous is None:
            status = "WARNING"
            issues.append(Issue("WARNING", "REPORT_PRIOR_MISSING", code, "전기 승인본에 보고 코드 없음",
                                "신규 대상, 코드 변경 또는 전기 원천 범위를 확인합니다."))
        elif abs(change) > previous * config["nav_change_threshold"]:
            status = "WARNING"
            detail = f"전기 승인본 대비 NAV {rate:+.2%}" if rate is not None else f"전기 NAV 0원 → 당기 {amount:,}원"
            issues.append(Issue("WARNING", "REPORT_VARIANCE", code, detail,
                                "설정·환매, 평가 손익과 이번 보고 범위를 확인합니다."))
        comparison.append((code, config["prior_as_of"], config["as_of"], previous, amount, change, rate, status))
    for code in sorted(set(prior_values) - rows.keys()):
        issues.append(Issue("WARNING", "REPORT_CURRENT_MISSING", code, "당기 비교표에 유효한 보고 행 없음",
                            "해지·범위 변경인지, 원천 누락 또는 다른 검증에 걸린 행인지 확인합니다."))
        comparison.append((code, config["prior_as_of"], config["as_of"], prior_values[code],
                           None, None, None, "WARNING"))
    keys = ["report_code", "prior_as_of", "as_of", "prior_nav_krw", "reported_nav_krw",
            "difference_krw", "nav_change_rate", "status"]
    return pd.DataFrame(comparison, columns=keys, dtype=object)


def run(inputs: Inputs, _as_of=None) -> Result:
    config = filing_config(inputs)
    source_columns = "account_id nav cash securities gross_exposure" + (" as_of" if config else "")
    source = inputs.table("source_balances", source_columns)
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
    issues, rows, current = [], [], {}
    for number, row in enumerate(source.itertuples(index=False), 2):
        row_issues = len(issues)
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
        if config and row.as_of.removesuffix(" 00:00:00") != config["as_of"]:
            issues.append(Issue("BLOCKER", "REPORT_DATE_MISMATCH", record,
                                f"원천 기준일 {row.as_of or '누락'} / 보고 기준일 {config['as_of']}",
                                "같은 기준일로 잔고와 평가자료를 다시 추출합니다."))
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
        if config and account:
            current[account.report_code] = values["reported_nav_krw"] if len(issues) == row_issues else None
    for account_id in sorted(set(lookup) - set(source.account_id)):
        issues.append(Issue("BLOCKER", "MISSING_ACCOUNT", account_id, "보고 대상 계좌의 원천 잔고 누락",
                            "기준정보와 잔고 추출 범위를 대조합니다."))
    report = pd.DataFrame(rows, columns=REPORT_COLUMNS, dtype=object)
    mapping = pd.DataFrame(
        [("account_master.report_code", "report_code"), ("account_master.account_type", "account_type"),
         *((source_name, target) for source_name, (target, _) in FIELD_MAP.items())],
        columns=["source_field", "report_field"],
    )
    raw_rows = source.assign(source_row=range(2, len(source) + 2),
                             report_code=[row["report_code"] for row in rows])
    extra_sheets = {}
    context = {}
    if config:
        comparison = filing_review(inputs, config, current, issues)
        blockers = sum(issue.severity == "BLOCKER" for issue in issues)
        extra_sheets = {
            "Filing_Checklist": pd.DataFrame([
                ("보고서", config["report_name"]), ("양식 버전", config["form_version"]),
                ("보고 기준일", config["as_of"]), ("내부 관리 기한", config["due_date"]),
                ("이전 승인 기준일", config["prior_as_of"]), ("차단 건수", str(blockers)),
                ("경고 건수", str(len(issues) - blockers)),
                ("검토 상태", "차단 항목 수정 필요" if blockers else "담당자 검토 대기"),
                ("외부 제출 상태", "미제출 · 내부 검토 초안"),
            ], columns=["review_item", "review_value"]),
            "Prior_Comparison": comparison,
        }
        context = {key: config[key] for key in ("report_name", "form_version", "as_of", "due_date")}
    disclosure_workbooks = {}
    all_issues = issues
    if any(inputs.has_table(name) for name in disclosures.INPUTS):
        disclosure_sheets, disclosure_issues = disclosures.prepare_disclosures(inputs)
        disclosure_workbooks[disclosures.WORKBOOK] = disclosure_sheets
        all_issues = issues + disclosure_issues
    metrics = {"source_row_count": len(source), "report_row_count": len(report), "finding_count": len(all_issues)}
    return Result(
        "감독보고용 데이터 매핑 및 검증 (가상 양식)", metrics, all_issues,
        {"regulatory_report_draft.xlsx": {"Report": report},
         "validation_report.xlsx": {**extra_sheets, "Issues": issues_frame(issues), "Field_Mapping": mapping,
                                    "Source_Rows": raw_rows},
         **disclosure_workbooks},
        "validation_commentary_draft.txt",
        f"가상 보고 양식 검토 요약\n원천 {len(source)}행을 매핑했고 검증 항목 {len(issues)}건이 발견됐습니다.\n"
        + ("\n".join(f"- {issue.record}: {issue.detail} {issue.next_step}" for issue in issues)
           if issues else "표본 검증 규칙을 통과했습니다.") + "\n",
        "가상 감독보고의 검증 결과 유형과 담당자 수정 순서를 설명하는 한국어 문단 작성",
        {"regulatory_report_draft.xlsx": template},
        context=context,
    )
