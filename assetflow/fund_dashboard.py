from decimal import Decimal
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import urlencode

from assetflow.cli import sample_directory
from assetflow.core import Inputs
from assetflow.fund_templates import FIELDS
from assetflow.funds import EOK, FUND_FIELDS
from assetflow.portfolios import PORTFOLIO_FIELDS, default_instruments


PAGE = Template(Path(__file__).with_name("web").joinpath("funds.html").read_text(encoding="utf-8"))
PORTFOLIO_PAGE = Template(Path(__file__).with_name("web").joinpath("portfolio.html").read_text(encoding="utf-8"))
TEMPLATE_PAGE = Template(Path(__file__).with_name("web").joinpath("fund_templates.html").read_text(encoding="utf-8"))
FUND_LABELS = ("펀드 코드", "펀드명", "순자산", "보유 현금", "최소 현금", "배분 한도", "매도 한도")
IPO_FIELDS = {
    "symbol": ("증권사 종목코드 (6자리)", "031210"),
    "issuer": ("발행사명", "서울보증보험"),
    "demand_ratio": ("수요예측 경쟁률 (배)", "420"),
    "offer_price": ("공모가 (원)", "26000"),
    "awarded_qty": ("운용사 총배정 수량 (주)", "1000"),
    "planned_sell_price": ("매도 한도 가격 (원)", "28000"),
}


def eok(value):
    return format((Decimal(value) / EOK).normalize(), "f")


def registry_values(fund):
    return (fund.account_id, fund.name, eok(fund.nav_krw), eok(fund.cash_krw),
            eok(fund.minimum_cash_krw), str(fund.ipo_cap), str(fund.sell_cap))


def registry_row(values, saved_accounts=()):
    cells = []
    for index, (name, label, value) in enumerate(zip(FUND_FIELDS, FUND_LABELS, values)):
        if index < 2:
            attributes = 'type="text" maxlength="40"' if index == 0 else 'type="text" maxlength="100"'
        else:
            step = 'any' if index < 5 else '1'
            attributes = f'type="number" min="0" step="{step}"'
        required = "" if name in {"cash_eok", "reserve_eok"} else " required"
        cells.append(f'<td><input {attributes} name="{name}" value="{escape(value, quote=True)}" '
                     f'aria-label="{label}"{required}></td>')
    link = ""
    if values[0] in saved_accounts:
        href = escape("/funds/portfolio?" + urlencode({"account": values[0]}), quote=True)
        link = f'<a class="button" href="{href}">포트폴리오 편집</a>'
    return ('<tr>' + "".join(cells) + '<td><div class="actions">' + link
            + '<button class="button" type="button" data-remove-fund>제외</button></div></td></tr>')


def fund_selection(funds, selected=None):
    options = []
    for fund in funds:
        checked = " checked" if selected is None or fund.account_id in selected else ""
        options.append(
            f'<label><input type="checkbox" name="accounts" value="{escape(fund.account_id, quote=True)}"{checked}>'
            f'<span>{escape(fund.name)}</span><small>{eok(fund.nav_krw)}억 원</small></label>'
        )
    return '<fieldset class="fund-selection"><legend>대상 펀드</legend><div class="fund-options">' + "".join(options) + '</div></fieldset>'


def offering_fields(values):
    fields = []
    for key, (label, example) in IPO_FIELDS.items():
        value = escape(values.get(key, example), quote=True)
        attr = 'type="text" maxlength="7" pattern="[Aa]?[0-9A-Za-z]{6}" placeholder="단축코드 6자리"' if key == "symbol" else (
            'type="text" maxlength="100"' if key == "issuer" else 'type="number" min="1" step="1"'
        )
        fields.append(f'<label>{label}<input {attr} name="{key}" value="{value}" required></label>')
    return "".join(fields)


def portfolio_targets():
    source = Inputs(sample_directory("rebalance"))
    targets = source.table("targets", "symbol security_name target_weight", keys="symbol")
    classes = source.table("universe", "symbol asset_class", keys="symbol")
    rows = targets.merge(classes, on="symbol", validate="one_to_one")
    chips = [
        f'<li><strong>{escape(row.symbol)}</strong><span>{escape(row.asset_class)}</span>'
        f'<small>{Decimal(row.target_weight):.0%}</small></li>'
        for row in rows.itertuples(index=False)
    ]
    return '<ul class="fund-universe" aria-label="기본 ETF 포트폴리오와 목표 비중">' + "".join(chips) + '</ul>'


def result_link(workflow, run, label):
    url = escape("/?" + urlencode({"workflow": workflow, "run": run.run_id}), quote=True)
    return f'<a class="button" href="{url}">{label}</a>'


def recent_results(funds, rebalance_runs, ipo_runs):
    plans, comparisons = {}, {}
    for run in rebalance_runs:
        context = run.manifest.get("context", {})
        if context.get("fund_scope") != "registered":
            continue
        if context.get("stage") == "order_plan":
            plans.setdefault(context.get("account_id"), run)
        elif context.get("stage") == "broker_reconciliation":
            comparisons.setdefault(context.get("order_batch_id"), run)
    lines = []
    for fund in funds:
        plan = plans.get(fund.account_id)
        if plan is None:
            continue
        actions = result_link("rebalance", plan, "원주문 보기")
        if plan.run_id in comparisons:
            actions += result_link("rebalance", comparisons[plan.run_id], "회신 대조 보기")
        context, metrics = plan.manifest["context"], plan.manifest["metrics"]
        lines.append(
            f'<tr><td>리밸런싱</td><td>{escape(context["fund_name"])}</td>'
            f'<td>{eok(metrics["nav_krw"])}억 원 · 주문 {metrics["order_count"]}건</td>'
            f'<td><div class="fund-result-links">{actions}</div></td></tr>'
        )
    recent_ipo = [run for run in ipo_runs if run.manifest.get("context", {}).get("fund_scope") == "registered"]
    for run in recent_ipo[:5]:
        context, metrics = run.manifest["context"], run.manifest["metrics"]
        lines.append(
            f'<tr><td>공모주</td><td>{escape(context["offering_name"])}</td>'
            f'<td>펀드 {metrics["fund_count"]}개 · {metrics["allocated_qty"]:,}/{metrics["awarded_qty"]:,}주 배분</td>'
            f'<td>{result_link("ipo", run, "배분표 보기")}</td></tr>'
        )
    if not lines:
        return '<p class="empty">펀드별 주문이나 공모주 배분을 실행하면 여기에 결과가 표시됩니다.</p>'
    return (
        '<div class="table-wrap" tabindex="0" aria-label="최근 산출물 표">'
        '<table><thead><tr><th scope="col">업무</th><th scope="col">펀드 또는 공모주</th>'
        '<th scope="col">운용 결과</th><th scope="col">산출물</th></tr></thead>'
        f'<tbody>{"".join(lines)}</tbody></table></div>'
    )


def render_funds(funds, token, rebalance_runs, ipo_runs, *, notice="", error="", form=None, task=""):
    alert = ""
    if error:
        alert = f'<p class="fund-message error" role="alert">{escape(error)}</p>'
    elif notice:
        alert = f'<p class="fund-message" role="status">{escape(notice)}</p>'
    rows = [registry_values(fund) for fund in funds]
    if task == "save" and form:
        submitted = list(zip(*(form.get(field, []) for field in FUND_FIELDS)))
        if submitted:
            rows = submitted
    selection = form.get("accounts", []) if form and task in {"rebalance", "ipo"} else None
    values = {key: contents[0] for key, contents in form.items() if contents} if form and task == "ipo" else {}
    headers = "".join(f'<th scope="col">{label}</th>' for label in (*FUND_LABELS, "편집"))
    return PAGE.substitute(
        count=len(funds), total_eok=eok(sum(fund.nav_krw for fund in funds)), message=alert, token=escape(token),
        headers=f"<tr>{headers}</tr>",
        rows="".join(registry_row(row, {fund.account_id for fund in funds}) for row in rows),
        blank_row=registry_row(("", "", "", "", "", "1000", "1000")),
        rebal_selection=fund_selection(funds, selection if task == "rebalance" else None),
        ipo_selection=fund_selection(funds, selection if task == "ipo" else None), ipo_fields=offering_fields(values),
        portfolio_targets=portfolio_targets(),
        results=recent_results(funds, rebalance_runs, ipo_runs),
    ).encode("utf-8")


def editor_values(item):
    weight_pct = format((Decimal(item.weight) * 100).normalize(), "f")
    return (item.symbol, item.security_name, item.asset_class, item.instrument_type,
            weight_pct, str(item.reference_price), str(item.close_price), "1" if item.enabled else "0")


def editor_row(values, *, new=False):
    labels = ("증권사 코드", "종목명", "자산군", "상품 종류", "목표 비중", "주문 기준가", "평가 시세", "상태")
    cells = []
    selections = {"instrument_type": (("ETF", "ETF"), ("STOCK", "국내주식")),
                  "enabled": (("1", "편입"), ("0", "제외"))}
    for key, label, value in zip(PORTFOLIO_FIELDS, labels, values):
        if key in selections:
            options = "".join(
                f'<option value="{code}"{" selected" if code == value else ""}>{text}</option>'
                for code, text in selections[key]
            )
            control = f'<select name="{key}" aria-label="{label}">{options}</select>'
        else:
            if key in {"weight_pct", "reference_price", "close_price"}:
                bounds = 'min="0" max="100" step="any"' if key == "weight_pct" else 'min="1" step="1"'
                attributes = f'type="number" {bounds}'
            else:
                length = {"symbol": 7, "security_name": 100, "asset_class": 40}[key]
                attributes = f'type="text" maxlength="{length}"'
            required = "" if key == "close_price" else " required"
            control = (f'<input {attributes} name="{key}" value="{escape(value, quote=True)}" '
                       f'aria-label="{label}"{required}>')
        cells.append(f"<td>{control}</td>")
    button = "삭제" if new else "제외" if values[-1] == "1" else "복원"
    flag = ' data-new="1"' if new else ""
    return (f"<tr{flag}>" + "".join(cells)
            + f'<td><button class="button" type="button" data-exclude>{button}</button></td></tr>')


def template_urls(account):
    query = {"account": account} if account else {}
    return {
        "guide_url": escape("/funds/templates" + ("?" + urlencode(query) if query else ""), quote=True),
        "lots_url": escape("/funds/template?" + urlencode({"kind": "lots", **query}), quote=True),
        "targets_url": escape("/funds/template?" + urlencode({"kind": "targets", **query}), quote=True),
    }


def render_portfolio(fund, items, token, *, saved=False, error="", form=None):
    original = items or default_instruments()
    total = sum(Decimal(item.weight) * 100 for item in original)
    if error:
        message = f'<p class="fund-message error" role="alert">{escape(error)}</p>'
    else:
        message = '<p class="fund-message" role="status">포트폴리오를 저장했습니다.</p>' if saved else ""
    rows = [editor_values(item) for item in original]
    if form:
        rows = list(zip(*(form.get(name, []) for name in PORTFOLIO_FIELDS))) or rows
    return PORTFOLIO_PAGE.substitute(
        fund_name=escape(fund.name), account=escape(fund.account_id, quote=True), nav_eok=eok(fund.nav_krw),
        invested=f"{total:.2f}", cash=f"{100 - total:.2f}", message=message, token=escape(token),
        rows="".join(editor_row(row) for row in rows),
        blank_row=editor_row(("", "", "", "ETF", "0", "", "", "1"), new=True),
        **template_urls(fund.account_id),
    ).encode("utf-8")


def render_template_guide(fund=None):
    def field_list(kind):
        notes = [
            f'<div><dt><code>{name}</code><span>{escape(label)}</span></dt>'
            f'<dd>{escape(guide)}</dd></div>'
            for name, (label, guide) in FIELDS[kind].items()
        ]
        return '<dl class="template-field-list">' + "".join(notes) + "</dl>"

    account = fund.account_id if fund else None
    return TEMPLATE_PAGE.substitute(
        scope=escape(f"{fund.name} ({account})" if fund else "등록 펀드 전체"),
        return_url=escape("/funds/portfolio?" + urlencode({"account": account}) if account else "/funds", quote=True),
        lots_fields=field_list("lots"), target_fields=field_list("targets"), **template_urls(account),
    ).encode("utf-8")
