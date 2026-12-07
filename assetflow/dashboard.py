from dataclasses import dataclass
from datetime import date, datetime
from email.parser import BytesParser
from email.policy import default as email_policy
from html import escape
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from secrets import compare_digest, token_urlsafe
import socket
from string import Template
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, quote, urlencode, urlsplit
import webbrowser
from zipfile import BadZipFile

from openpyxl import load_workbook

from assetflow.cli import WORKFLOWS, execute, sample_directory
from assetflow.core import ROOT, RUN_ID_PATTERN, InputError, Inputs, iso_date, publish
from assetflow.fund_dashboard import render_funds, render_portfolio, render_template_guide
from assetflow.fund_templates import FIELDS, template_file
from assetflow.funds import FUND_REGISTRY, allocate_ipo, funds_from_form, load_funds, rebalance_funds, save_funds
from assetflow.portfolios import PORTFOLIO_REGISTRY, load_portfolios, save_portfolio
from assetflow.workflows import disclosures, erp
from assetflow.workflows.broker_format import (
    BrokerFormat, FIELD_LABELS, HEADERS, LINK_FIELDS, MAX_RECEIPT_BYTES, decode_broker_csv,
)
from assetflow.workflows.broker_receipt import DEMO_CASE_IDS, demo_receipt, reconcile_receipt


WEB = Path(__file__).with_name("web")
PAGE = Template((WEB / "dashboard.html").read_text(encoding="utf-8"))
FILE_WORKFLOWS = {
    "operations": (erp, "펀드회계·ERP 파일 대사"),
    "compliance": (disclosures, "의무 공시 자료 검토"),
}
TITLES = {
    "rebalance": "리밸런싱 주문",
    "ipo": "공모주 배분",
    "operations": "운용보고·자금일보",
    "compliance": "컴플라이언스 검증",
}
DEFAULT_DOCUMENTS = {
    "rebalance": ("broker_orders_draft.xlsx", "Orders"),
    "ipo": ("ipo_allocation.xlsx", "Allocation"),
    "operations": ("operations_report.xlsx", "Daily"),
    "compliance": ("regulatory_report_draft.xlsx", "Report"),
}
FILE_LABELS = {
    "broker_orders_draft.xlsx": "주문지",
    "fill_reconciliation.xlsx": "체결 대조",
    "broker_reconciliation_summary.txt": "대조 요약",
    "broker_fills_received.csv": "회신 원본 CSV",
    "broker_fills_received.xlsx": "회신 원본 Excel",
    "broker_format_used.json": "회신 열 연결",
    "broker_order_links.csv": "주문 접수 연결표",
    "broker_order_links.xlsx": "주문 접수 연결표",
    "broker_email_draft.txt": "주문 이메일 초안",
    "ipo_allocation.xlsx": "계좌 배분표",
    "oms_sell_draft.xlsx": "OMS 매도 초안",
    "ipo_email_draft.txt": "배분 이메일 초안",
    "operations_report.xlsx": "운용보고서",
    "daily_cash_report.xlsx": "자금일보",
    "portfolio_commentary_draft.txt": "운용보고 문장",
    "regulatory_report_draft.xlsx": "보고 양식",
    "validation_report.xlsx": "검증표",
    "validation_commentary_draft.txt": "수정 안내",
    erp.WORKBOOK: "펀드회계·ERP 대사",
    disclosures.WORKBOOK: "의무 공시 관리",
    "erp_fee_summary.txt": "보수 대사 요약", "mandatory_disclosures_summary.txt": "의무 공시 요약",
}
SHEET_LABELS = {
    "Allocation": "계좌별 배분", "Collection": "수요예측·배정", "Summary": "배분 합계",
    "OMS_Draft": "매도 주문", "Orders": "주문 내역", "Weights": "종목 비중", "Cash": "잔여 현금",
    "Reconciliation": "대조 결과", "Issues": "검증 항목", "Daily": "일간", "Monthly": "월간",
    "Daily_History": "운용 이력", "Exposure": "보유 자산", "Trades": "거래 내역",
    "Daily_Cash": "당일 현금", "Period_Cash": "기간 대사", "Source_Tie_Out": "원천 대사",
    "Ledger": "원장", "Report": "보고 내역", "Field_Mapping": "항목 매핑", "Source_Rows": "원천 행",
    "Custody_Cash": "수탁 잔고 대사", "Cash_Forecast": "결제일별 현금 예상", "Scheduled_Cash": "예정 입출금",
    "Accounting_NAV": "회계 NAV 대사", "Filing_Checklist": "제출 전 체크리스트",
    "Prior_Comparison": "전기 승인본 비교",
    "Fee_Reconciliation": "보수 대사", "Fund_Fee_Entries": "펀드 원천 전표",
    "ERP_Fee_Entries": "ERP 원천 전표", "Fee_Fund_Mapping": "펀드 코드 연결",
    "Disclosure_Calendar": "공시 일정·상태", "Disclosure_Drafts": "공시 원고",
    "Disclosure_Source": "사건 원천 행", "Disclosure_Funds": "대상 펀드",
    "Positions": "보유·비중 비교", "Index_Changes": "리밸런싱 사유", "Quotes": "과거 시세",
    "Broker_Ticket": "브로커 주문 탭",
    "Cost_Lots": "과거 매입 장부", "Fills": "개별 체결", "Unmatched_Fills": "미연결 체결",
    "Post_Trade_Positions": "체결 후 보유", "Settlement": "예상 결제", "Funds": "대상 펀드",
    "Universe": "상품·코드", "Correlation": "상관계수",
}
LABELS = {
    "account_count": "계좌 수", "order_count": "주문 수", "fill_count": "체결 수",
    "offering_count": "공모 건수", "allocated_qty": "배분 수량", "awarded_qty": "배정 수량",
    "oms_order_count": "OMS 주문 수", "as_of": "보고 기준일", "daily_nav_krw": "합산 NAV",
    "period_trade_count": "기간 거래 수", "period_net_external_flow_krw": "기간 순입출금",
    "source_row_count": "원천 행 수", "report_row_count": "보고 행 수", "finding_count": "검증 항목 수",
    "account_id": "계좌", "account_type": "계좌 유형", "symbol": "증권사 종목코드", "order_id": "주문 번호",
    "side": "방향", "status": "상태", "quantity": "수량", "limit_price": "한도 가격",
    "weight": "배분 가중치", "cap_qty": "배분 한도", "sell_qty": "매도 가능", "restricted_qty": "매도 제외",
    "order_qty": "주문 수량", "filled_qty": "체결 수량", "average_fill_price": "평균 체결가",
    "date": "날짜", "nav_krw": "NAV", "cash_krw": "현금", "daily_return": "일간 수익률",
    "monthly_return": "월간 수익률", "difference_krw": "대사 차이", "severity": "심각도",
    "code": "검증 코드", "record": "대상", "detail": "설명", "next_step": "조치",
    "security_name": "종목명", "average_cost_krw": "평균 매입단가", "reference_price": "주문 산출 시세",
    "close_price": "당일 종가", "notional_krw": "주문금액", "commission_krw": "수수료",
    "sell_charge_krw": "매도 부대비용", "old_target_weight": "변경 전 목표 비중",
    "target_weight": "변경 후 목표 비중", "current_weight": "주문 전 실제 비중",
    "event": "리밸런싱 구분", "reason": "사유", "adv_participation_rate": "20일 거래규모 대비",
    "execution_instruction": "주문 조건", "trade_date": "리밸런싱일", "settlement_date": "결제일",
    "current_qty": "기존 수량", "planned_qty": "계획 수량", "post_trade_qty": "체결 후 수량",
    "post_trade_weight": "체결 후 비중", "post_trade_tracking_gap_weight": "목표 대비 비중 차이",
    "target_change_bp": "목표 변화(bp)", "lot_date": "매입일", "remaining_qty": "잔여 수량",
    "unit_cost": "매입단가", "fill_time": "체결 시각", "unfilled_qty": "미체결 수량",
    "remainder_note": "잔량 확인 사유",
    "order_batch_id": "주문 배치 ID", "broker_order_id": "증권사 주문번호",
    "broker_order_ids": "증권사 주문번호", "projected_cash_krw": "주문 반영 예상 현금",
    "client_order_ref": "고객 주문참조", "planned_notional_krw": "예상 주문금액",
    "filled_notional_krw": "계산 체결금액", "reported_notional_krw": "회신 체결금액",
    "reported_amount_difference_krw": "체결금액 차이", "amount_check": "금액 대조",
    "matched_notional_krw": "매칭 체결금액",
    "receipt_account_id": "회신 계좌",
    "fund_name": "펀드명", "fund_count": "대상 펀드 수", "nav_weight": "펀드 규모 비중",
    "sell_cap_qty": "매도 한도",
    "asset_class": "자산군", "exchange": "시장", "instrument_type": "상품 유형",
    "drift_weight": "목표 대비 비중 편차", "product_url": "상품 출처",
    "entered_cash_krw": "입력한 보유 현금", "rounding_cash_krw": "정수 수량 잔돈",
    "source_url": "시세 조회 출처", "avg_daily_value_krw": "20일 평균 거래 규모",
    "buy_notional_krw": "예상 매수대금", "sell_notional_krw": "예상 매도대금",
    "estimated_cost_krw": "예상 거래비용", "expected_settlement_cash_krw": "체결 반영 결제 현금",
    "unfilled_order_count": "미체결 잔량 주문",
    "opening_cash": "기초 현금", "reported_close_krw": "회계 마감 현금",
    "calculated_close_krw": "원장 계산 현금", "custodian_cash_krw": "수탁 잔고",
    "value_date": "결제·입출금 예정일", "cash_event_id": "예정 내역 ID", "amount_krw": "금액",
    "category": "구분", "scheduled_inflow_krw": "예정 유입", "scheduled_outflow_krw": "예정 유출",
    "forecast_cash_krw": "예상 마감 현금", "minimum_cash_krw": "최소 보유현금",
    "cash_shortfall_krw": "부족 예상액", "receivables_krw": "미수금", "other_assets_krw": "기타 자산",
    "payables_krw": "미지급금", "accrued_expenses_krw": "미지급 비용", "securities_krw": "증권 평가액",
    "calculated_nav_krw": "계산 NAV", "official_nav_krw": "회계 확정 NAV",
    "calculation_gap_krw": "계산값−회계 NAV", "reporting_gap_krw": "보고값−회계 NAV",
    "review_item": "검토 항목", "review_value": "확인 내용", "prior_as_of": "전기 기준일",
    "prior_nav_krw": "전기 NAV", "reported_nav_krw": "당기 보고 NAV", "nav_change_rate": "NAV 증감률",
    "report_code": "보고 코드",
    "fund_id": "펀드 코드", "period_end": "보수 기간 말일", "fee_type": "보수 종류",
    "settlement_ref": "정산번호", "fund_payable_krw": "펀드 미지급", "erp_receivable_krw": "ERP 미수",
    "fund_entry_ids": "펀드 전표", "erp_entry_ids": "ERP 전표", "settlement_count": "정산 건수",
    "event_count": "공시·제출 건수", "event_id": "사건 ID", "disclosure_type": "공시·보고 유형",
    "legal_basis": "자본시장법 근거", "event_on": "사건·분기말 기준일", "deadline_rule": "법정 기준",
    "internal_due_on": "내부 관리일", "workflow_state": "진행 상태", "filed_on": "완료 기록일",
    "filing_ref": "공시 주소·접수번호", "draft_text": "검토용 원고",
}
METRIC_UNITS = {
    "account_count": "개", "order_count": "건", "fill_count": "건", "offering_count": "건",
    "allocated_qty": "주", "awarded_qty": "주", "oms_order_count": "건", "daily_nav_krw": "원",
    "period_trade_count": "건", "period_net_external_flow_krw": "원",
    "source_row_count": "행", "report_row_count": "행", "finding_count": "건",
    "nav_krw": "원", "buy_notional_krw": "원", "sell_notional_krw": "원", "estimated_cost_krw": "원",
    "expected_settlement_cash_krw": "원", "unfilled_order_count": "건",
    "projected_cash_krw": "원",
    "matched_notional_krw": "원",
    "fund_count": "개",
}
STATUS = {"BLOCKED": ("승인 차단", "blocked"), "PENDING_REVIEW": ("검토 대기", "pending")}
MAX_PREVIEW_ROWS = 40


@dataclass(frozen=True)
class Run:
    bundle: Path
    manifest: dict

    @property
    def run_id(self):
        return self.bundle.name

    def file(self, filename):
        allowed = self.manifest["artifact_sha256"]
        if filename != "review.json" and filename not in allowed:
            raise FileNotFoundError(filename)
        if Path(filename).name != filename:
            raise FileNotFoundError(filename)
        path = (self.bundle / filename).resolve()
        if path.parent != self.bundle or not path.is_file():
            raise FileNotFoundError(filename)
        return path


def runs_for(workflow, roots):
    runs = {}
    for root in roots:
        folder = root / workflow
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        for bundle in folder.iterdir():
            if not RUN_ID_PATTERN.fullmatch(bundle.name) or bundle.resolve() != bundle:
                continue
            manifest_path = bundle / "review.json"
            if not manifest_path.is_file() or manifest_path.resolve() != manifest_path:
                continue
            try:
                manifest = json.loads(manifest_path.read_bytes())
                if manifest["run_id"] == bundle.name and manifest["workflow"] == workflow:
                    runs.setdefault(bundle.name, Run(bundle, manifest))
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return sorted(runs.values(), key=lambda run: run.run_id, reverse=True)


def display(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value)


def metric_display(key, value):
    if key == "nav_krw" and isinstance(value, int) and value >= 100_000_000:
        return f"{value / 100_000_000:,.2f}".rstrip("0").rstrip(".") + "억 원"
    return display(value) + METRIC_UNITS.get(key, "")


def link(path="/", **query):
    return escape(f"{path}?{urlencode(query)}", quote=True)


def badge(status):
    label, css = STATUS.get(status, ("실행 기록 없음", ""))
    return f'<span class="badge {css}">{label}</span>'


def run_form(workflow, active, token, text, primary=False):
    css = "button primary" if primary else "button"
    return (
        '<form action="/run" method="post">'
        f'<input type="hidden" name="csrf" value="{escape(token)}">'
        f'<input type="hidden" name="workflow" value="{escape(workflow)}">'
        f'<input type="hidden" name="active" value="{escape(active)}">'
        f'<button class="{css}" type="submit">{text}</button></form>'
    )


def workflow_cards(active, runs):
    cards = []
    for name, title in TITLES.items():
        latest = runs[name][0].manifest if runs[name] else None
        status = latest["status"] if latest else None
        counts = latest["issue_counts"] if latest else None
        summary = (f"차단 {counts['BLOCKER']}건 · 경고 {counts['WARNING']}건" if counts else "샘플 실행 가능")
        current = ' aria-current="page"' if name == active else ""
        cards.append(f'<a class="workflow-card" href="{link(workflow=name)}"{current}>'
                     f'<strong>{title}</strong>{badge(status)}<small>{summary}</small></a>')
    return "".join(cards)


def history_form(workflow, runs, current):
    options = []
    for run in runs[:30]:
        timestamp = datetime.fromisoformat(run.manifest["created_at_utc"]).astimezone()
        label = timestamp.strftime("%Y-%m-%d %H:%M:%S")
        stage = run.manifest.get("context", {}).get("stage")
        if stage in {"order_plan", "broker_reconciliation"}:
            label += " · " + ("원주문" if stage == "order_plan" else "회신 대조")
        selected = " selected" if run.run_id == current.run_id else ""
        options.append(f'<option value="{run.run_id}"{selected}>{label} · {run.run_id[-5:]}</option>')
    return (
        '<form class="history" action="/" method="get">'
        f'<input type="hidden" name="workflow" value="{workflow}">'
        '<label for="run-history">실행 이력</label>'
        f'<select id="run-history" name="run">{"".join(options)}</select>'
        '<button class="button" type="submit">보기</button></form>'
    )


def tabs(items, active, css, label, query, key):
    links = []
    for item, name in items:
        selected = ' aria-current="page"' if item == active else ""
        url = link(**query, **{key: item})
        links.append(f'<a href="{url}#workspace"{selected}>{escape(name)}</a>')
    return f'<nav class="{css}" aria-label="{label}">{"".join(links)}</nav>'


def allocation_chart(headers, rows, truncated):
    required = {"allocated_qty", "sell_qty", "restricted_qty"}
    if truncated or not required.issubset(headers):
        return ""
    totals = {key: sum(row[headers.index(key)].value or 0 for row in rows) for key in required}
    if not totals["allocated_qty"]:
        return ""
    sell, restricted = totals["sell_qty"], totals["restricted_qty"]
    return (
        '<div class="allocation">'
        f'<progress class="allocation-bar" value="{sell}" max="{totals["allocated_qty"]}" '
        f'aria-label="매도 가능 {sell}주, 매도 제외 {restricted}주"></progress>'
        '<div class="legend">'
        f'<span class="sellable">매도 가능 {sell:,}주</span>'
        f'<span class="restricted">매도 제외 {restricted:,}주</span></div></div>'
    )


def table_preview(sheet, show_allocation):
    header, *rows = sheet.iter_rows(max_row=MAX_PREVIEW_ROWS + 1)
    headers = [str(cell.value or "") for cell in header]
    data = [row for row in rows if any(cell.value is not None for cell in row)]
    truncated = (sheet.max_row or 0) > MAX_PREVIEW_ROWS + 1
    chart = allocation_chart(headers, data, truncated) if show_allocation else ""
    if not data:
        return chart + '<p class="empty">이 시트에 표시할 행이 없습니다.</p>'
    columns = "".join(f'<th scope="col">{escape(LABELS.get(key, key))}</th>' for key in headers)
    lines = []
    for row in data:
        severity = next((cell.value for key, cell in zip(headers, row) if key in {"severity", "status"}), "")
        row_css = {"BLOCKER": "blocker", "WARNING": "warning"}.get(severity, "")
        cells = []
        for column, cell in enumerate(row):
            value = cell.value
            number = isinstance(value, (int, float))
            formatted = f"{value:.2%}" if number and "%" in (cell.number_format or "") else display(value)
            styles = ["numeric"] if number else []
            if sheet.title == "Correlation" and number:
                styles.append("corr-self" if headers[column] == row[0].value
                              else "corr-positive" if value >= 0 else "corr-negative")
            css = f' class="{" ".join(styles)}"' if styles else ""
            cells.append(f"<td{css}>{escape(formatted)}</td>")
        lines.append(f'<tr class="{row_css}">{"".join(cells)}</tr>')
    notes = []
    if sheet.title == "Correlation":
        notes.append("동일 거래일 원종가 수익률의 피어슨 상관계수입니다. 분배금은 반영하지 않았습니다.")
    if len(headers) > 8:
        notes.append("표를 가로로 이동하면 뒤쪽 열까지 볼 수 있습니다.")
    if truncated:
        notes.append("처음 40행입니다. 전체 데이터는 원본 파일에서 확인할 수 있습니다.")
    caption = f'<p class="caption">{" ".join(notes)}</p>' if notes else ""
    return (
        f'{chart}<div class="table-wrap" tabindex="0" aria-label="결과 데이터 표">'
        f'<table><thead><tr>{columns}</tr></thead><tbody>{"".join(lines)}</tbody></table></div>{caption}'
    )


def preview_panel(workflow, run, filename, sheet_name):
    files = run.manifest["artifact_sha256"]
    default_file, default_sheet = DEFAULT_DOCUMENTS[workflow]
    if run.manifest.get("context", {}).get("stage") == "broker_reconciliation":
        default_file, default_sheet = "fill_reconciliation.xlsx", "Reconciliation"
    if workflow == "compliance" and run.manifest.get("context", {}).get("report_name"):
        default_file, default_sheet = "validation_report.xlsx", "Filing_Checklist"
    if disclosures.WORKBOOK in files:
        default_file, default_sheet = disclosures.WORKBOOK, "Disclosure_Calendar"
    if run.manifest.get("context", {}).get("stage") == "erp_fee_reconciliation":
        default_file, default_sheet = erp.WORKBOOK, "Fee_Reconciliation"
    if filename not in files:
        filename = default_file if default_file in files else next(iter(files))
    query = {"workflow": workflow, "run": run.run_id}
    path = run.file(filename)
    download = link("/download", **query, file=filename)
    file_links = tabs([(file, FILE_LABELS.get(file, file)) for file in files], filename,
                      "file-tabs", "산출물", query, "file")
    if path.suffix == ".xlsx":
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            if sheet_name not in workbook.sheetnames:
                preferred = "Filing_Checklist" if filename == "validation_report.xlsx" else default_sheet
                sheet_name = preferred if preferred in workbook.sheetnames else next(
                    (sheet for sheet in workbook.sheetnames if sheet != "검토표"), workbook.sheetnames[0]
                )
            sheet_links = tabs([(sheet, SHEET_LABELS.get(sheet, sheet)) for sheet in workbook.sheetnames],
                               sheet_name, "sheet-tabs", "엑셀 시트", {**query, "file": filename}, "sheet")
            body = sheet_links + table_preview(workbook[sheet_name], workflow == "ipo" and sheet_name == "Allocation")
        finally:
            workbook.close()
    else:
        text = decode_broker_csv(path.read_bytes()) if path.suffix == ".csv" else path.read_text(encoding="utf-8")
        body = f'<pre class="text-preview">{escape(text)}</pre>'
    return (
        '<section class="panel" aria-label="결과 미리보기"><div class="panel-heading"><h3>결과 미리보기</h3>'
        f'<a class="button" href="{download}">원본 내려받기</a></div>{file_links}{body}</section>'
    )


def findings_panel(workflow, run):
    findings = []
    for issue in run.manifest["issues"]:
        label, css = ("차단", "blocked") if issue["severity"] == "BLOCKER" else ("경고", "warning")
        findings.append(
            f'<li class="finding"><span class="badge {css}">{label}</span>'
            f'<strong>{escape(issue["record"])} · {escape(issue["code"])}</strong>'
            f'<p>{escape(issue["detail"])}</p><p>{escape(issue["next_step"])}</p></li>'
        )
    count = len(findings)
    body = f'<ul>{"".join(findings)}</ul>' if findings else '<p class="empty">발견된 검증 항목이 없습니다.</p>'
    download = link("/download", workflow=workflow, run=run.run_id, file="review.json")
    return (
        '<section class="panel findings" aria-label="검증 항목">'
        f'<div class="panel-heading"><h3>검증 항목</h3><span class="badge">{count}건</span></div>{body}'
        f'<div class="findings-footer"><a href="{download}">검토 기록 내려받기</a></div></section>'
    )


def case_header(context):
    if "fund_name" not in context:
        return ""
    phases = [
        (escape(context.get("announcement_label", "변경 발표")), "announcement_date"),
        ("주문 산출 시세", "price_date"),
        ("종가 리밸런싱", "trade_date"),
        ("비중 적용" if context.get("portfolio_type") in {"multi_asset_etf", "custom_krx"} else "지수 반영",
         "effective_date"),
        ("결제", "settlement_date"),
    ]
    timeline = "".join(
        f'<div><dt>{label}</dt><dd>{escape(context[key])}</dd></div>' for label, key in phases
    )
    source = escape(context["announcement_url"], quote=True)
    source_label = escape(context.get("source_label", "정기변경 공지"))
    announcement = f'<a href="{source}" target="_blank" rel="noreferrer">{source_label}</a>' if source.startswith("https://") else ""
    correlation = ""
    if context.get("correlation_period"):
        correlation = (f'<p>상관계수 표본 {escape(context["correlation_period"])} · '
                       f'{escape(context["correlation_observations"])}거래일 수익률</p>')
    return (
        '<section class="case-overview" aria-label="패시브 펀드 케이스">'
        f'<div class="case-heading"><strong>{escape(context["fund_name"])}</strong>{announcement}</div>'
        f'<dl class="case-timeline">{timeline}</dl>'
        f'<p>{escape(context["scenario"])} 시세 출처 {escape(context["quote_source"])}</p>{correlation}</section>'
    )


def broker_layout_fields():
    controls = "".join(
        f'<label>{escape(label)}<input name="column_{key}" placeholder="예: {escape(HEADERS[key][0])}"></label>'
        for key, label in FIELD_LABELS.items() if key != "broker_account_id"
    )
    return (
        '<details class="broker-layout"><summary>증권사 양식 설정</summary>'
        '<p>알려진 열 이름은 자동으로 연결합니다. 다른 이름을 쓰는 열만 실제 이름을 적어 주세요.</p>'
        '<div class="broker-layout-fields">'
        '<label>Excel 시트명<input name="broker_sheet" placeholder="기본 첫 시트"></label>'
        '<label>헤더 행 번호<input type="number" name="broker_header" min="1" value="1"></label>'
        '<label>매수 코드<input name="broker_buy" placeholder="예: 02"></label>'
        '<label>매도 코드<input name="broker_sell" placeholder="예: 01"></label>'
        f'{controls}</div>'
        '<label class="broker-link-input">주문 접수 연결표 (선택)'
        '<input type="file" name="broker_links" accept=".csv,.xlsx"></label>'
        '<p>회신에 증권사 주문번호만 있다면 아래 열로 접수 연결표를 작성해 첨부하세요. '
        '회신 계좌번호가 내부 계좌 코드와 다르면 <code>broker_account_id</code>를 추가합니다.</p>'
        f'<p><code>{", ".join(LINK_FIELDS)}</code></p>'
        '</details>'
    )


def broker_panel(run, token):
    context = run.manifest.get("context", {})
    if context.get("stage") == "broker_reconciliation":
        original = link(workflow="rebalance", run=context["order_batch_id"])
        return (
            '<section class="broker-panel" aria-label="증권사 체결 대조">'
            '<div><h3>증권사 회신 대조 완료</h3>'
            f'<p>회신 파일 {escape(context["receipt_filename"])}</p></div>'
            f'<a class="button" href="{original}#workspace">원주문 배치 보기</a></section>'
        )
    if context.get("stage") != "order_plan":
        return ""
    sample = ""
    if context.get("demo_case_id") in DEMO_CASE_IDS:
        url = link("/broker-sample", workflow="rebalance", run=run.run_id)
        sample = f'<a class="button" href="{url}">모의 회신 내려받기</a>'
    return (
        '<section class="broker-panel" aria-label="증권사 체결 회신">'
        '<div><h3>증권사 체결 회신</h3><p>담당자 발송 후 받은 누적 체결 파일을 선택해 원주문과 대조합니다.</p></div>'
        '<form class="broker-form" action="/broker-receipt" method="post" enctype="multipart/form-data">'
        f'<input type="hidden" name="csrf" value="{escape(token)}">'
        f'<input type="hidden" name="batch" value="{run.run_id}">'
        '<label for="broker-file">회신 CSV 또는 XLSX</label>'
        '<input type="file" id="broker-file" name="broker_file" accept=".csv,.xlsx" required>'
        f'{broker_layout_fields()}'
        f'<button class="button primary" type="submit">가져와 대조</button>{sample}</form></section>'
    )


def business_upload_panel(workflow, token):
    if workflow not in FILE_WORKFLOWS:
        return ""
    module, title = FILE_WORKFLOWS[workflow]
    fields = []
    for name, label in module.INPUTS.items():
        sample = link("/workflow-template", workflow=workflow, name=name)
        fields.append(
            f'<div><label>{escape(label)}<input type="file" name="{name}" accept=".csv,.xlsx" required></label>'
            f'<a href="{sample}" aria-label="{escape(label)} CSV 예시 내려받기">CSV 예시 내려받기</a></div>'
        )
    if workflow == "compliance":
        fields.append('<label>점검 기준일<input type="date" name="review_on"></label>')
        fields.append('<label>분기 보고 일정 추가 (선택)<input type="date" name="quarter_end"></label>')
    caption = ("펀드 미지급과 ERP 미수를 같은 기간·보수 종류·정산번호로 대조합니다." if workflow == "operations"
               else "공모 투자신탁의 사건과 완료 기록으로 공시 상태와 검토 원고를 만듭니다.")
    return (
        f'<details class="broker-layout workspace-upload"><summary>{escape(title)}</summary>'
        f'<p>{caption} CSV 또는 Excel 첫 시트를 사용할 수 있습니다.</p>'
        '<form class="broker-form" action="/workflow-upload" method="post" enctype="multipart/form-data">'
        f'<input type="hidden" name="csrf" value="{escape(token)}">'
        f'<input type="hidden" name="workflow" value="{workflow}">'
        f'<div class="broker-layout-fields workspace-upload-fields">{"".join(fields)}</div>'
        '<button class="button primary" type="submit">파일 가져와 검토</button></form></details>'
    )


def dashboard(active, runs, requested_run, filename, sheet, token):
    choices = runs[active]
    selected = next((run for run in choices if run.run_id == requested_run), choices[0] if choices else None)
    history = ""
    workspace = '<div class="panel empty">샘플을 실행하면 여기에 산출물이 표시됩니다.</div>'
    if selected:
        history = history_form(active, choices, selected)
        metrics = "".join(
            f'<div><dt>{escape(LABELS.get(key, key))}</dt>'
            f'<dd>{escape(metric_display(key, value))}</dd></div>'
            for key, value in selected.manifest["metrics"].items()
        )
        overview = case_header(selected.manifest.get("context", {}))
        workspace = (f'{overview}{broker_panel(selected, token)}'
                     f'<dl class="metric-grid">{metrics}</dl><div class="details">'
                     f'{preview_panel(active, selected, filename, sheet)}{findings_panel(active, selected)}</div>')
    return PAGE.substitute(
        run_all=run_form("all", active, token, "전체 샘플 실행", primary=True),
        workflows=workflow_cards(active, runs), title=TITLES[active],
        status=badge(selected.manifest["status"]) if selected else "",
        history=history, run_one=run_form(active, active, token, "주문 생성" if active == "rebalance" else "이 업무 실행"),
        workspace=business_upload_panel(active, token) + workspace,
    ).encode("utf-8")


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "AssetFlow"

    def respond(self, status, body, content_type="text/plain; charset=utf-8", **headers):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'self'; script-src 'self'; form-action 'self'; frame-ancestors 'none'")
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def error(self, status, message):
        self.respond(status, message.encode("utf-8"))

    def valid_host(self):
        port = self.server.server_port
        suffix = "" if port == 80 else f":{port}"
        return self.headers.get("Host") in {f"127.0.0.1{suffix}", f"localhost{suffix}"}

    def do_GET(self):
        if not self.valid_host():
            return self.error(403, "로컬 주소로 접속해 주세요.")
        url = urlsplit(self.path)
        params = {key: values[0] for key, values in parse_qs(url.query).items()}
        workflow = params.get("workflow", "ipo")
        if workflow not in WORKFLOWS:
            return self.error(404, "업무를 찾을 수 없습니다.")
        try:
            if url.path == "/dashboard.css":
                self.respond(200, (WEB / "dashboard.css").read_bytes(), "text/css; charset=utf-8")
            elif url.path in {"/funds.js", "/portfolio.js"}:
                self.respond(200, (WEB / url.path[1:]).read_bytes(), "text/javascript; charset=utf-8")
            elif url.path == "/funds":
                notices = {"saved": "펀드 정보를 저장했습니다.", "rebalance": "선택한 펀드의 원주문을 생성했습니다.",
                           "rebalance-files": "업로드한 현재 보유 내역과 목표 포트폴리오로 원주문을 생성했습니다.",
                           "ipo": "공모주 배분표와 OMS 매도 초안을 생성했습니다."}
                self.fund_page(notice=notices.get(params.get("done"), ""))
            elif url.path == "/funds/portfolio":
                fund = self.portfolio_fund(params.get("account", ""))
                self.portfolio_page(fund, saved=params.get("saved") == "1")
            elif url.path == "/funds/templates":
                fund = self.portfolio_fund(params["account"]) if "account" in params else None
                self.respond(200, render_template_guide(fund), "text/html; charset=utf-8")
            elif url.path == "/funds/template":
                kind = params.get("kind")
                if kind not in FIELDS:
                    raise InputError("내려받을 양식 종류를 선택해 주세요.")
                funds = ([self.portfolio_fund(params["account"])] if "account" in params
                         else load_funds(self.server.registry))
                data = template_file(kind, funds, load_portfolios(self.server.portfolios))
                filename = "fund_cost_lots.xlsx" if kind == "lots" else "fund_target_weights.xlsx"
                self.respond(200, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             Content_Disposition=f'attachment; filename="{filename}"')
            elif url.path == "/":
                runs = {name: runs_for(name, self.server.roots) for name in WORKFLOWS}
                body = dashboard(workflow, runs, params.get("run"), params.get("file"),
                                 params.get("sheet"), self.server.csrf)
                self.respond(200, body, "text/html; charset=utf-8")
            elif url.path == "/download":
                runs = runs_for(workflow, self.server.roots)
                run = next((item for item in runs if item.run_id == params.get("run")), None)
                if run is None:
                    raise FileNotFoundError
                path = run.file(params.get("file", ""))
                self.respond(200, path.read_bytes(), "application/octet-stream",
                             Content_Disposition=f"attachment; filename*=UTF-8''{quote(path.name)}")
            elif url.path == "/broker-sample":
                run = self.find_rebalance(params.get("run"))
                payload = demo_receipt(run.bundle)
                self.respond(200, payload, "text/csv; charset=utf-8",
                             Content_Disposition='attachment; filename="broker_reply_demo.csv"')
            elif url.path == "/workflow-template":
                name = params.get("name", "")
                if workflow not in FILE_WORKFLOWS or name not in FILE_WORKFLOWS[workflow][0].INPUTS:
                    raise FileNotFoundError
                data = (sample_directory(workflow) / f"{name}.csv").read_text(encoding="utf-8-sig")
                self.respond(200, data.encode("utf-8-sig"), "text/csv; charset=utf-8",
                             Content_Disposition=f'attachment; filename="{name}.csv"')
            else:
                self.error(404, "페이지를 찾을 수 없습니다.")
        except FileNotFoundError:
            self.error(404, "산출물을 찾을 수 없습니다.")
        except InputError as exc:
            self.error(400, str(exc))
        except (OSError, ValueError, KeyError, TypeError, BadZipFile) as exc:
            self.log_error("결과 읽기 실패: %s", exc)
            self.error(500, "산출물을 읽지 못했습니다. 새 샘플 실행을 시도해 주세요.")

    def find_rebalance(self, batch):
        run = next((item for item in runs_for("rebalance", self.server.roots) if item.run_id == batch), None)
        if run is None:
            raise FileNotFoundError
        return run

    def read_multipart(self, maximum):
        content_type = self.headers.get("Content-Type", "")
        size = int(self.headers.get("Content-Length", "0"))
        if self.headers.get_content_type() != "multipart/form-data" or not 0 < size <= maximum:
            raise InputError("폼과 첨부 파일 크기를 확인해 주세요.")
        message = BytesParser(policy=email_policy).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii")
            + self.rfile.read(size)
        )
        if not message.is_multipart():
            raise InputError("파일 선택 후 폼을 다시 제출해 주세요.")
        fields, uploads = {}, {}
        for part in message.iter_parts():
            name = part.get_param("name", header="content-disposition")
            payload = part.get_payload(decode=True)
            if name is None or payload is None:
                raise InputError("폼의 입력 항목을 읽을 수 없습니다.")
            filename = part.get_filename()
            if filename is not None:
                if filename:
                    if name in uploads or len(payload) > MAX_RECEIPT_BYTES:
                        raise InputError("항목별로 4MB 이내의 파일 하나를 선택해 주세요.")
                    uploads[name] = (Path(filename).name, payload)
            else:
                fields.setdefault(name, []).append(payload.decode("utf-8"))
        return fields, uploads

    def valid_csrf(self, fields):
        tokens = fields.get("csrf", [])
        return len(tokens) == 1 and compare_digest(tokens[0].encode(), self.server.csrf.encode())

    def receive_business_files(self):
        fields, uploads = self.read_multipart(3 * MAX_RECEIPT_BYTES + 16384)
        if not self.valid_csrf(fields):
            return self.error(403, "대시보드를 새로고침한 뒤 실행해 주세요.")
        choices = fields.get("workflow", [])
        if len(choices) != 1 or choices[0] not in FILE_WORKFLOWS:
            raise InputError("대사 또는 공시 검토 업무를 선택합니다.")
        workflow = choices[0]
        module, _ = FILE_WORKFLOWS[workflow]
        if set(uploads) != set(module.INPUTS):
            raise InputError("화면에 표시된 입력 파일을 모두 선택합니다.")
        with TemporaryDirectory(prefix="assetflow-inputs-") as directory:
            inputs = Inputs(Path(directory))
            for key, (name, payload) in uploads.items():
                suffix = Path(name).suffix.lower()
                if suffix not in {".csv", ".xlsx"}:
                    raise InputError("CSV 또는 XLSX 파일을 선택합니다.")
                (inputs.directory / f"{key}{suffix}").write_bytes(payload)
            if workflow == "compliance":
                try:
                    review_on, quarter_end = (
                        iso_date(value) if (value := fields.get(key, [""])[0]) else None
                        for key in ("review_on", "quarter_end")
                    )
                except ValueError as exc:
                    raise InputError("점검 기준일과 분기 말일을 확인합니다.") from exc
                result = module.run(inputs, review_on, quarter_end)
            else:
                result = module.run(inputs)
            output = publish(result, inputs, workflow, self.server.roots[0], result.narrative, "template")
        query = urlencode({"workflow": workflow, "run": output.name})
        self.respond(303, b"", Location=f"/?{query}#workspace")

    def receive_broker_file(self):
        fields, uploads = self.read_multipart(2 * MAX_RECEIPT_BYTES + 16384)
        if not self.valid_csrf(fields):
            return self.error(403, "대시보드를 새로고침한 뒤 실행해 주세요.")
        batches, file = fields.get("batch", []), uploads.get("broker_file")
        if len(batches) != 1 or file is None:
            return self.error(400, "주문 배치와 회신 파일을 선택해 주세요.")
        columns = {key: values[0].strip() for key in HEADERS
                   if (values := fields.get(f"column_{key}")) and values[0].strip()}
        try:
            header_row = int(fields.get("broker_header", ["1"])[0] or "1")
        except ValueError as exc:
            raise InputError("헤더 행 번호에는 정수를 입력해 주세요.") from exc
        layout = BrokerFormat(columns=columns, header_row=header_row,
                              sheet=fields.get("broker_sheet", [""])[0].strip(),
                              buy_value=fields.get("broker_buy", [""])[0].strip(),
                              sell_value=fields.get("broker_sell", [""])[0].strip())
        run = self.find_rebalance(batches[0])
        _, output = reconcile_receipt(run.bundle, *file, self.server.roots[0],
                                      layout=layout, links=uploads.get("broker_links"))
        query = urlencode({"workflow": "rebalance", "run": output.name})
        self.respond(303, b"", Location=f"/?{query}#workspace")

    def fund_page(self, status=200, **messages):
        body = render_funds(load_funds(self.server.registry), self.server.csrf,
                            runs_for("rebalance", self.server.roots), runs_for("ipo", self.server.roots), **messages)
        self.respond(status, body, "text/html; charset=utf-8")

    def portfolio_fund(self, account):
        fund = next((fund for fund in load_funds(self.server.registry) if fund.account_id == account), None)
        if fund is None:
            raise InputError("펀드 관리에서 펀드를 저장한 뒤 다시 열어 주세요.")
        return fund

    def portfolio_page(self, fund, status=200, **messages):
        items = load_portfolios(self.server.portfolios).get(fund.account_id)
        body = render_portfolio(fund, items, self.server.csrf, **messages)
        self.respond(status, body, "text/html; charset=utf-8")

    def fund_action(self, task):
        form = {}
        fund = None
        try:
            if task == "rebalance":
                form, uploads = self.read_multipart(2 * MAX_RECEIPT_BYTES + 65536)
            else:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 65536:
                    raise InputError("폼의 입력 항목을 확인해 주세요.")
                form = parse_qs(self.rfile.read(size).decode(), keep_blank_values=True)
                uploads = {}
            if not self.valid_csrf(form):
                return self.error(403, "펀드 관리 화면을 새로고침한 뒤 실행해 주세요.")
            if task == "save":
                save_funds(self.server.registry, funds_from_form(form))
                return self.respond(303, b"", Location="/funds?done=saved")
            if task == "portfolio":
                fund = self.portfolio_fund(form.get("account", [""])[0])
                save_portfolio(self.server.portfolios, fund.account_id, form)
                query = urlencode({"account": fund.account_id, "saved": "1"})
                return self.respond(303, b"", Location=f"/funds/portfolio?{query}")
            registered = {fund.account_id: fund for fund in load_funds(self.server.registry)}
            requested = list(dict.fromkeys(form.get("accounts", [])))
            if not requested or any(account not in registered for account in requested):
                raise InputError("등록된 펀드를 하나 이상 선택해 주세요.")
            funds = [registered[account] for account in requested]
            done = task
            if task == "rebalance":
                mode = form.get("rebalance_mode", [""])[0]
                if mode == "files" and not {"lots", "targets"}.issubset(uploads):
                    raise InputError("현재 보유 내역과 목표 포트폴리오 파일을 모두 선택해 주세요.")
                if mode == "demo":
                    uploads = {}
                rebalance_funds(funds, self.server.roots[0], uploads.get("lots"), uploads.get("targets"),
                                portfolios=load_portfolios(self.server.portfolios), registered=registered)
                if mode == "files":
                    done = "rebalance-files"
            else:
                values = {key: contents[0] for key, contents in form.items()}
                allocate_ipo(funds, values, self.server.roots[0])
            self.respond(303, b"", Location=f"/funds?done={done}#fund-results")
        except InputError as exc:
            if task == "portfolio" and fund:
                self.portfolio_page(fund, 400, error=str(exc), form=form)
            else:
                self.fund_page(400, error=str(exc), task=task, form=form)

    def do_POST(self):
        tasks = {"/funds/save": "save", "/funds/rebalance": "rebalance", "/funds/ipo": "ipo",
                 "/funds/portfolio": "portfolio"}
        if not self.valid_host() or self.path not in {"/run", "/broker-receipt", "/workflow-upload", *tasks}:
            return self.error(403, "로컬 대시보드에서 실행해 주세요.")
        try:
            if self.path == "/broker-receipt":
                return self.receive_broker_file()
            if self.path == "/workflow-upload":
                return self.receive_business_files()
            if self.path in tasks:
                return self.fund_action(tasks[self.path])
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2048:
                return self.error(400, "실행 요청을 확인해 주세요.")
            form = parse_qs(self.rfile.read(size).decode())
            if not self.valid_csrf(form):
                return self.error(403, "대시보드를 새로고침한 뒤 실행해 주세요.")
            params = {key: values[0] for key, values in form.items()}
            workflow = params.get("workflow")
            active = params.get("active")
            if active not in WORKFLOWS or workflow not in {*WORKFLOWS, "all"}:
                return self.error(400, "업무를 선택해 주세요.")
            selected = {}
            for name in WORKFLOWS if workflow == "all" else [workflow]:
                _, bundle = execute(name, None, self.server.roots[0])
                selected[name] = bundle.name
            target = active if workflow == "all" else workflow
            query = urlencode({"workflow": target, "run": selected[target]})
            self.respond(303, b"", Location=f"/?{query}#workspace")
        except FileNotFoundError:
            self.error(404, "원주문 배치를 찾을 수 없습니다.")
        except InputError as exc:
            self.error(400, str(exc))
        except (OSError, ValueError) as exc:
            self.log_error("샘플 실행 실패: %s", exc)
            self.error(500, "샘플 실행에 실패했습니다. 터미널의 오류 내용을 확인해 주세요.")


class LocalDashboardServer(ThreadingHTTPServer):
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def create_server(port=8765, output=ROOT / "outputs", demo=ROOT / "demo", registry=FUND_REGISTRY):
    server = LocalDashboardServer(("127.0.0.1", port), DashboardHandler)
    server.roots = (output.resolve(), demo.resolve())
    server.csrf = token_urlsafe(32)
    server.registry = registry.resolve()
    server.portfolios = server.registry.with_name(PORTFOLIO_REGISTRY.name)
    return server


def serve(port, *, open_browser=True):
    try:
        server = create_server(port)
    except OSError as error:
        if not open_browser:
            raise
        connection = HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            connection.request("GET", "/")
            response = connection.getresponse()
            is_dashboard = response.status == 200 and response.getheader("Server", "").startswith("AssetFlow ")
        except (OSError, HTTPException):
            raise error from None
        finally:
            connection.close()
        if not is_dashboard:
            raise
        webbrowser.open(f"http://127.0.0.1:{port}/")
        return
    with server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"AssetFlow AX 대시보드 {url}", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
