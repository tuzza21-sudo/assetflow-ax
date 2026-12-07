"""Prepare disclosure drafts and review a public investment trust's disclosure register."""

from calendar import monthrange
from datetime import datetime, timedelta, timezone

import pandas as pd

from assetflow.core import InputError, Issue, Result, decimal, issues_frame, source_date, subset


INPUTS = {"disclosure_funds": "공시 대상 펀드", "disclosure_events": "공시 사건·제출 이력"}
WORKBOOK = "mandatory_disclosures.xlsx"
KOREA = timezone(timedelta(hours=9))
RULES = {
    "MANAGER_CHANGE": ("투자운용인력 변경", "제89조 제1항 제1호", "subject detail manager_history"),
    "REDEMPTION_DELAY": ("환매 연기", "제89조 제1항 제2호", "detail"),
    "REDEMPTION_RESUME": ("환매 재개", "제89조 제1항 제2호", "detail"),
    "IMPAIRED_ASSET": ("부실자산 발생", "제89조 제1항 제3호", "subject detail writeoff_rate"),
    "HOLDERS_RESOLUTION": ("집합투자자총회 결의", "제89조 제1항 제4호", "detail"),
    "QUARTERLY_REPORT": ("집합투자재산 분기 영업보고", "제90조 제1항", "internal_due_on"),
}
EVENT_FIELDS = (
    "event_id fund_id event_type event_on subject detail manager_history writeoff_rate "
    "internal_due_on filed_on filing_ref"
)
FIELD_LABELS = {"subject": "대상", "detail": "공시 내용 또는 사유", "manager_history": "최근 3년 운용경력",
                "writeoff_rate": "상각률", "internal_due_on": "담당자가 정한 제출 관리일"}


def parse_entry(row, issues):
    dates = {}
    for key in ("event_on", "internal_due_on", "filed_on"):
        value = getattr(row, key)
        dates[key] = None
        if value or key == "event_on":
            try:
                dates[key] = source_date(value)
            except ValueError:
                issues.append(Issue("BLOCKER", "DISCLOSURE_DATE", row.event_id, f"{key} 일자 형식 오류",
                                    "YYYY-MM-DD 형식으로 입력합니다."))
    return dates["event_on"], dates["internal_due_on"], dates["filed_on"]


def is_quarter_end(day):
    return day.month % 3 == 0 and day.day == monthrange(day.year, day.month)[1]


def prepare_disclosures(inputs, as_of=None, quarter_end=None):
    as_of = as_of or datetime.now(KOREA).date()
    funds = inputs.table("disclosure_funds", "fund_id fund_name fund_type", keys="fund_id")
    subset(funds.fund_type, {"PUBLIC_TRUST"}, "공시 대상 유형")
    if funds.fund_name.eq("").any():
        raise InputError("disclosure_funds: 펀드명을 입력합니다.")
    names = dict(zip(funds.fund_id, funds.fund_name))
    events = inputs.table("disclosure_events", EVENT_FIELDS, keys="event_id", optional_empty=True)
    events["source_row"] = range(2, len(events) + 2)
    if quarter_end:
        if not is_quarter_end(quarter_end) or quarter_end > as_of:
            raise InputError("점검 기준일 이전 또는 당일의 분기 말일을 선택합니다.")
        quarter = quarter_end.isoformat()
        existing = events[events.event_type.eq("QUARTERLY_REPORT") &
                          events.event_on.str.removesuffix(" 00:00:00").eq(quarter)]
        new_rows = []
        for fund in sorted(set(names) - set(existing.fund_id)):
            entry = dict.fromkeys(EVENT_FIELDS.split(), "")
            entry.update(event_id=f"QUARTER:{fund}:{quarter}", fund_id=fund, event_type="QUARTERLY_REPORT",
                         event_on=quarter, source_row="분기 계획 생성")
            new_rows.append(entry)
        if new_rows:
            events = pd.concat([events, pd.DataFrame(new_rows)], ignore_index=True)
            if events.event_id.duplicated().any():
                raise InputError("자동 생성한 분기 보고 ID가 입력의 사건 ID와 겹칩니다.")
    issues, calendar, drafts = [], [], []
    quarterly = events[events.event_type.eq("QUARTERLY_REPORT")]
    normalized = quarterly.assign(event_on=quarterly.event_on.str.removesuffix(" 00:00:00"))
    duplicate_periods = set(normalized.loc[normalized.duplicated(["fund_id", "event_on"], keep=False), "event_id"])
    for row in events.itertuples(index=False):
        kind = RULES.get(row.event_type)
        if row.fund_id not in names or kind is None:
            issues.append(Issue("BLOCKER", "DISCLOSURE_SCOPE", row.event_id, "미등록 펀드 또는 지원 공시 유형 아님",
                                "공시 대상 펀드와 사건 유형을 확인합니다."))
            continue
        title, article, required = kind
        is_quarterly = row.event_type == "QUARTERLY_REPORT"
        rule = "분기 종료 후 2개월 이내" if is_quarterly else "지체 없이"
        issue_count = len(issues)
        event_on, due_on, filed_on = parse_entry(row, issues)
        if event_on and (event_on > as_of or (due_on and due_on < event_on)
                         or (filed_on and not event_on <= filed_on <= as_of)):
            issues.append(Issue("BLOCKER", "DISCLOSURE_DATE", row.event_id, "사건일·관리일·공시일 순서 오류",
                                "점검 기준일과 일자 입력을 확인합니다."))
        if is_quarterly and event_on and not is_quarter_end(event_on):
            issues.append(Issue("BLOCKER", "DISCLOSURE_PERIOD", row.event_id, "영업보고 기준일이 분기 말일과 다름",
                                "해당 보고 분기의 마지막 날짜를 입력합니다."))
        if row.event_id in duplicate_periods:
            issues.append(Issue("BLOCKER", "DISCLOSURE_DUPLICATE_PERIOD", row.event_id, "동일 펀드·분기 영업보고 중복",
                                "분기별로 하나의 제출 이력을 유지합니다."))
        blanks = [FIELD_LABELS[key] for key in required.split() if not getattr(row, key)]
        if blanks:
            issues.append(Issue("BLOCKER", "DISCLOSURE_REQUIRED", row.event_id, f"누락 항목 {', '.join(blanks)}",
                                "공시 원천 자료를 확인하고 누락 항목을 채웁니다."))
        rate = None
        if row.event_type == "IMPAIRED_ASSET" and row.writeoff_rate:
            try:
                rate = decimal(row.writeoff_rate, "0", "1")
            except ValueError:
                issues.append(Issue("BLOCKER", "DISCLOSURE_RATE", row.event_id, "상각률 형식 오류",
                                    "0~1 사이 값으로 입력합니다. 25%는 0.25입니다."))
        if bool(row.filed_on) != bool(row.filing_ref):
            issues.append(Issue("BLOCKER", "DISCLOSURE_EVIDENCE", row.event_id, "공시·제출일과 접수 근거를 함께 기록해야 함",
                                "공시 주소 또는 제출 접수번호를 확인합니다."))
        incomplete = len(issues) > issue_count
        complete = bool(filed_on and row.filing_ref and event_on and event_on <= filed_on <= as_of)
        state = "완료 기록" if complete else "작성 검토"
        severity = "MATCHED"
        if event_on and due_on and event_on <= due_on < (filed_on if complete else as_of):
            state, severity = ("관리일 후 완료 기록" if complete else "관리일 경과 · 미완료"), "WARNING"
            issues.append(Issue("WARNING", "DISCLOSURE_OVERDUE", row.event_id, state,
                                "공시·제출 이력과 지연 사유를 담당자가 확인합니다."))
        elif event_on and event_on <= as_of and not complete and not is_quarterly:
            state, severity = "즉시 검토 · 미공시", "WARNING"
            issues.append(Issue("WARNING", "DISCLOSURE_IMMEDIATE", row.event_id, "지체 없이 공시할 사건의 완료 이력 없음",
                                "담당자에게 전달하고 공시 근거를 기록합니다."))
        if incomplete:
            state = "자료 보완" if severity == "MATCHED" else f"자료 보완 · {state}"
            severity = "BLOCKER"
        fund = names[row.fund_id]
        calendar.append((row.event_id, row.fund_id, fund, title, article, event_on, rule, due_on,
                         state, filed_on, row.filing_ref, severity))
        if severity != "BLOCKER" and not filed_on:
            text = [f"대상 펀드 {fund}", f"기준일 {event_on}"]
            text.extend(value for value in (row.subject, row.detail) if value)
            if row.manager_history:
                text.append(f"최근 3년 운용경력 {row.manager_history}")
            if rate is not None:
                text.append(f"상각률 {rate:.2%}")
            if is_quarterly:
                text.append("공식 서식과 집합투자재산 운용 현황·결산 자료를 별도로 확인합니다.")
            drafts.append((row.event_id, title, "\n".join(text)))
    columns = "event_id fund_id fund_name disclosure_type legal_basis event_on deadline_rule internal_due_on workflow_state filed_on filing_ref status"
    return {
        "Disclosure_Calendar": pd.DataFrame(calendar, columns=columns.split(), dtype=object),
        "Disclosure_Drafts": pd.DataFrame(drafts, columns=["event_id", "disclosure_type", "draft_text"]),
        "Disclosure_Source": events,
        "Disclosure_Funds": funds, "Issues": issues_frame(issues),
    }, issues


def run(inputs, as_of=None, quarter_end=None):
    as_of = as_of or datetime.now(KOREA).date()
    sheets, issues = prepare_disclosures(inputs, as_of, quarter_end)
    count = len(sheets["Disclosure_Source"])
    return Result(
        "의무 공시 검토와 원고 작성", {"as_of": as_of.isoformat(), "event_count": count, "finding_count": len(issues)},
        issues, {WORKBOOK: sheets}, "mandatory_disclosures_summary.txt",
        f"{as_of} 기준 공시·제출 검토 {count}건. 공시 원고와 완료 근거를 검토합니다.\n",
        "공모 투자신탁의 공시·제출 상태 검토", context={"stage": "mandatory_disclosures"},
    )
