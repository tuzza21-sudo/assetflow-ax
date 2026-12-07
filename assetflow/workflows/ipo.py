from fractions import Fraction

import pandas as pd

from assetflow.core import InputError, Inputs, Issue, Result, convert, integer, issues_frame, subset


def allocate(total: int, weights: dict[str, int], caps: dict[str, int]) -> dict[str, int]:
    allocation = dict.fromkeys(weights, 0)
    remaining = min(total, sum(caps[key] for key in weights if weights[key] > 0))
    while remaining:
        active = [key for key, weight in weights.items() if weight > 0 and allocation[key] < caps[key]]
        weight_sum = sum(weights[key] for key in active)
        quotas = {key: Fraction(remaining * weights[key], weight_sum) for key in active}
        capped = [key for key in active if quotas[key] >= caps[key] - allocation[key]]
        if capped:
            for key in capped:
                remaining -= caps[key] - allocation[key]
                allocation[key] = caps[key]
            continue
        for key in active:
            allocation[key] += int(quotas[key])
            remaining -= int(quotas[key])
        ranked = sorted(active, key=lambda key: (int(quotas[key]) - quotas[key], key))
        for key in ranked[:remaining]:
            allocation[key] += 1
        break
    return allocation


def run(inputs: Inputs, _as_of=None) -> Result:
    positive = lambda value: integer(value, minimum=1)
    book = convert(inputs.table("bookbuilding", "symbol issuer demand_ratio offer_price", keys="symbol"),
                   "bookbuilding", demand_ratio=positive, offer_price=positive)
    awards = convert(inputs.table("awards", "symbol awarded_qty planned_sell_price", keys="symbol"),
                     "awards", awarded_qty=integer, planned_sell_price=positive)
    rules = convert(inputs.table("account_rules",
                                 "symbol account_id account_type weight cap_qty sell_cap_qty",
                                 keys="symbol account_id"),
                    "account_rules", weight=integer, cap_qty=integer, sell_cap_qty=integer)
    subset(awards.symbol, book.symbol, "awards.symbol")
    subset(rules.symbol, awards.symbol, "account_rules.symbol")
    subset(rules.account_type, {"FUND", "MANDATE"}, "account_rules.account_type")
    if rules.groupby("account_id").account_type.nunique().gt(1).any():
        raise InputError("account_rules: 같은 계좌의 유형이 일치하지 않습니다.")
    issues, summaries, rows, orders = [], [], [], []
    for award in awards.sort_values("symbol").itertuples(index=False):
        eligible = rules[rules.symbol.eq(award.symbol)].sort_values("account_id")
        allocation = allocate(award.awarded_qty, dict(zip(eligible.account_id, eligible.weight)),
                              dict(zip(eligible.account_id, eligible.cap_qty)))
        remaining = award.awarded_qty - sum(allocation.values())
        summaries.append((award.symbol, award.awarded_qty, award.awarded_qty - remaining, remaining,
                          "BLOCKER" if remaining else "MATCHED"))
        if remaining:
            issues.append(Issue("BLOCKER", "ALLOCATION_REMAINDER", award.symbol,
                                f"{remaining}주 미배분", "계좌별 참여 비중과 배분 한도를 확인합니다."))
        for rule in eligible.itertuples(index=False):
            quantity = allocation[rule.account_id]
            sell = min(quantity, rule.sell_cap_qty)
            rows.append((award.symbol, rule.account_id, rule.account_type, rule.weight, rule.cap_qty,
                         quantity, sell, quantity - sell))
            if sell < quantity:
                issues.append(Issue("WARNING", "SELL_RESTRICTED", f"{award.symbol}/{rule.account_id}",
                                    f"{quantity - sell}주 매도 초안 제외", "매도 제한과 해제 조건을 확인합니다."))
            if sell:
                orders.append((f"IPO{len(orders) + 1:04}", rule.account_id, award.symbol, "SELL",
                               sell, award.planned_sell_price, "DRAFT"))
    summary = pd.DataFrame(summaries, columns=["symbol", "awarded_qty", "allocated_qty", "unallocated_qty", "status"])
    allocations = pd.DataFrame(rows, columns=["symbol", "account_id", "account_type", "weight", "cap_qty",
                                             "allocated_qty", "sell_qty", "restricted_qty"])
    oms = pd.DataFrame(orders, columns=["order_id", "account_id", "symbol", "side", "quantity", "limit_price", "status"])
    # A demand ratio of 420 is a multiple, not a percentage.
    collection = book.rename(columns={"demand_ratio": "demand_multiple"}).merge(awards, on="symbol", how="left")
    metrics = {"offering_count": len(awards), "awarded_qty": sum(awards.awarded_qty),
               "allocated_qty": int(summary.allocated_qty.sum()), "oms_order_count": len(oms)}
    return Result(
        "공모주 배분 및 OMS 매도 초안", metrics, issues,
        {"ipo_allocation.xlsx": {"Collection": collection, "Allocation": allocations,
                                 "Summary": summary, "Issues": issues_frame(issues)},
         "oms_sell_draft.xlsx": {"OMS_Draft": oms}},
        "ipo_email_draft.txt",
        f"제목: [검토 요청] 공모주 배분 및 OMS 매도 초안\n\n"
        f"{len(awards)}건 공모의 배정 {metrics['awarded_qty']}주 중 {metrics['allocated_qty']}주를 계좌에 배분했습니다.\n"
        f"매도 가능 수량을 반영한 OMS 초안은 {len(oms)}건입니다.\n"
        "첨부 예정: ipo_allocation.xlsx, oms_sell_draft.xlsx\n"
        "계좌별 배분 한도, 배분 잔량 및 매도 제한을 확인해 주세요.\n",
        "공모주 배분 및 매도 주문 확인 이메일의 검토용 초안을 한국어로 작성",
    )
