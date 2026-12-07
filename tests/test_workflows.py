from datetime import date
import json
from io import BytesIO
from pathlib import Path
import re
import tempfile
import unittest

from openpyxl import Workbook, load_workbook

from assetflow.cli import execute
from assetflow.core import ROOT, InputError, Inputs, review_bundle
from assetflow.workflows.broker_receipt import demo_receipt, reconcile_receipt
from assetflow.workflows.disclosures import prepare_disclosures
from assetflow.workflows.ipo import allocate
from assetflow.workflows.passive import limit_price
from assetflow.workflows.rebalance import cap_buys


def sheet_rows(bundle, workbook, sheet):
    book = load_workbook(bundle / workbook, read_only=True, data_only=True)
    try:
        names, *rows = book[sheet].values
        return [dict(zip(names, values)) for values in rows]
    finally:
        book.close()


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name)

    def test_rebalance_quantities_and_individual_fill_limit(self):
        legacy = ROOT / "samples" / "rebalance"
        result, bundle = execute("rebalance", legacy, self.output)
        orders = sheet_rows(bundle, "broker_orders_draft.xlsx", "Orders")
        self.assertEqual([(row["side"], row["quantity"]) for row in orders],
                         [("BUY", 10), ("SELL", 6), ("BUY", 10), ("SELL", 2)])
        fills = sheet_rows(bundle, "fill_reconciliation.xlsx", "Reconciliation")
        self.assertEqual([row["status"] for row in fills], ["WARNING", "BLOCKER", "MATCHED", "MATCHED"])
        self.assertEqual(fills[2]["average_fill_price"], 9970)
        self.assertCountEqual([issue.code for issue in result.issues], ["FILL_PENDING", "FILL_LIMIT"])
        with self.assertRaisesRegex(InputError, "차단"):
            review_bundle(bundle, "approve", "reviewer", "검토")

    def test_passive_fund_uses_prior_close_for_size_and_carries_all_orders(self):
        result, bundle = execute("rebalance", ROOT / "samples" / "rebalance_passive", self.output)
        self.assertEqual(result.metrics["nav_krw"], 100_000_000_000)
        self.assertEqual(result.context["trade_date"], "2025-06-12")
        self.assertEqual(result.context["stage"], "order_plan")
        self.assertFalse((bundle / "fill_reconciliation.xlsx").exists())
        self.assertEqual(result.issues, [])
        tickets = sheet_rows(bundle, "broker_orders_draft.xlsx", "Broker_Ticket")
        orders = sheet_rows(bundle, "broker_orders_draft.xlsx", "Orders")
        self.assertEqual(len(tickets), 19)
        self.assertEqual(len(orders), 19)
        self.assertEqual({row["order_batch_id"] for row in tickets}, {bundle.name})
        self.assertNotIn("average_cost_krw", tickets[0])
        book = {row["symbol"]: row for row in orders}
        new = book["443060"]
        self.assertEqual((new["side"], new["reference_price"], new["quantity"]), ("BUY", 198600, 604))
        self.assertIsNone(new["average_cost_krw"])
        exit_order = book["001120"]
        self.assertEqual((exit_order["side"], exit_order["target_weight"]), ("SELL", 0))
        self.assertGreater(exit_order["average_cost_krw"], 0)

    def test_etf_portfolio_uses_broker_codes_and_its_own_tick_size(self):
        result, plan = execute("rebalance", None, self.output)
        self.assertEqual(result.metrics["nav_krw"], 100_000_000_000)
        self.assertEqual(result.context["correlation_observations"], "60")
        ticket = sheet_rows(plan, "broker_orders_draft.xlsx", "Broker_Ticket")
        self.assertEqual({row["symbol"] for row in ticket}, {"379800", "411060", "423160", "471230"})
        self.assertTrue(all(row["exchange"] == "KRX" and row["limit_price"] % 5 == 0 for row in ticket))
        self.assertEqual(next(row for row in ticket if row["symbol"] == "379800")["limit_price"], 18835)
        correlation = sheet_rows(plan, "broker_orders_draft.xlsx", "Correlation")
        equity = next(row for row in correlation if row["symbol"] == "379800")
        self.assertAlmostEqual(equity["471230"], -0.144, places=3)
        report, bundle = reconcile_receipt(plan, "sample.csv", demo_receipt(plan), self.output)
        self.assertEqual(report.metrics["unfilled_order_count"], 1)
        fills = sheet_rows(bundle, "fill_reconciliation.xlsx", "Reconciliation")
        ko_rate = next(row for row in fills if row["symbol"] == "423160")
        self.assertEqual((ko_rate["filled_qty"], ko_rate["unfilled_qty"]), (4389, 4650))

    def test_broker_receipt_uses_frozen_order_batch_and_keeps_original(self):
        _, plan = execute("rebalance", ROOT / "samples" / "rebalance_passive", self.output)
        receipt = demo_receipt(plan)
        result, bundle = reconcile_receipt(plan, "demo.csv", receipt, self.output)
        self.assertEqual(result.metrics["expected_settlement_cash_krw"], 1_062_348_933)
        self.assertEqual(result.metrics["fill_count"], 18)
        self.assertEqual(result.context["order_batch_id"], plan.name)
        self.assertEqual((bundle / "broker_fills_received.csv").read_bytes(), receipt)
        self.assertEqual((bundle / "broker_orders_draft.xlsx").read_bytes(),
                         (plan / "broker_orders_draft.xlsx").read_bytes())
        self.assertFalse((plan / "fill_reconciliation.xlsx").exists())
        reconciliation = sheet_rows(bundle, "fill_reconciliation.xlsx", "Reconciliation")
        after = {row["symbol"]: row for row in reconciliation}
        self.assertEqual(after["443060"]["unfilled_qty"], 104)
        self.assertEqual(after["443060"]["broker_order_ids"], "SIM-BROKER-RB0019")
        self.assertEqual(after["017960"]["filled_qty"], 0)
        self.assertEqual(after["017960"]["limit_price"], 22100)
        self.assertEqual(after["017960"]["close_price"], 22400)
        self.assertCountEqual([issue.code for issue in result.issues], ["FILL_PENDING"] * 3)

    def test_broker_rejects_wrong_batch_and_modified_order_book(self):
        _, plan = execute("rebalance", None, self.output)
        _, another = execute("rebalance", None, self.output)
        receipt = demo_receipt(plan)
        with self.assertRaisesRegex(InputError, "order_batch_id"):
            reconcile_receipt(another, "demo.csv", receipt, self.output)
        with (plan / "broker_orders_draft.xlsx").open("ab") as workbook:
            workbook.write(b"changed")
        with self.assertRaisesRegex(InputError, "원본"):
            reconcile_receipt(plan, "demo.csv", receipt, self.output)

    def test_broker_xlsx_preserves_codes_and_rejects_duplicate_fill_ids(self):
        _, plan = execute("rebalance", None, self.output)
        lines = demo_receipt(plan).decode("utf-8-sig").splitlines()
        workbook = Workbook()
        for line in lines:
            workbook.active.append(line.split(","))
        data = BytesIO()
        workbook.save(data)
        result, _ = reconcile_receipt(plan, "demo.xlsx", data.getvalue(), self.output)
        self.assertEqual(result.metrics["fill_count"], 4)
        workbook.active.append(lines[-1].split(","))
        duplicated = BytesIO()
        workbook.save(duplicated)
        with self.assertRaisesRegex(InputError, "중복 키"):
            reconcile_receipt(plan, "demo.xlsx", duplicated.getvalue(), self.output)

    def test_limit_rounding_honors_price_band_and_side(self):
        self.assertEqual(limit_price(198600, "BUY", 500), 208500)
        self.assertEqual(limit_price(201000, "SELL", 500), 191000)

    def test_buy_reserve_and_ipo_caps(self):
        self.assertEqual(cap_buys({"A": 10, "B": 4}, {"A": 90, "B": 250}, 430), {"A": 2, "B": 1})
        self.assertEqual(allocate(11, {"A": 6, "B": 3, "C": 1}, {"A": 2, "B": 4, "C": 3}),
                         {"A": 2, "B": 4, "C": 3})
        self.assertEqual(allocate(1, {"B": 1, "A": 1}, {"A": 1, "B": 1}), {"A": 1, "B": 0})

    def test_ipo_allocations_and_one_review_decision(self):
        result, bundle = execute("ipo", None, self.output)
        allocations = sheet_rows(bundle, "ipo_allocation.xlsx", "Allocation")
        self.assertEqual([row["allocated_qty"] for row in allocations], [6, 8, 3, 4, 4])
        self.assertEqual(sum(row["sell_qty"] for row in allocations), 22)
        self.assertEqual([issue.code for issue in result.issues], ["SELL_RESTRICTED"])
        decision = review_bundle(bundle, "approve", "reviewer", "3주 매도 제외 확인")
        self.assertEqual(json.loads(decision.read_text(encoding="utf-8"))["decision"], "approve")
        with self.assertRaisesRegex(InputError, "이미"):
            review_bundle(bundle, "reject", "reviewer", "다시 검토")

    def test_changed_artifact_cannot_be_approved(self):
        _, bundle = execute("ipo", None, self.output)
        (bundle / "ipo_email_draft.txt").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(InputError, "원본"):
            review_bundle(bundle, "approve", "reviewer", "검토")

    def test_operations_return_and_cash_reconciliation(self):
        result, bundle = execute("operations", None, self.output)
        self.assertEqual(result.metrics["daily_nav_krw"], 1_614_000)
        daily = sheet_rows(bundle, "operations_report.xlsx", "Daily")
        self.assertAlmostEqual(daily[1]["daily_return"], 519_000 / 510_000 - 1)
        monthly = sheet_rows(bundle, "operations_report.xlsx", "Monthly")
        self.assertAlmostEqual(monthly[0]["monthly_return"], 1.01 * 1_121_000 / 1_110_000
                               * 1_125_000 / 1_101_000 - 1)
        cash = sheet_rows(bundle, "daily_cash_report.xlsx", "Daily_Cash")
        self.assertEqual([row["difference_krw"] for row in cash], [1000, 0])
        custody = sheet_rows(bundle, "daily_cash_report.xlsx", "Custody_Cash")
        self.assertEqual([row["difference_krw"] for row in custody], [0, -1000])
        forecast = sheet_rows(bundle, "daily_cash_report.xlsx", "Cash_Forecast")
        mandate = [row for row in forecast if row["account_id"] == "MAND01"]
        self.assertEqual([row["forecast_cash_krw"] for row in mandate], [119000, 39000, 68000])
        self.assertEqual([row["cash_shortfall_krw"] for row in mandate], [0, 11000, 0])
        scheduled = sheet_rows(bundle, "daily_cash_report.xlsx", "Scheduled_Cash")
        self.assertNotIn("SC007", [row["cash_event_id"] for row in scheduled])
        accounting = sheet_rows(bundle, "operations_report.xlsx", "Accounting_NAV")
        self.assertEqual([row["calculated_nav_krw"] for row in accounting], [1_125_000, 489_000])
        self.assertCountEqual([issue.code for issue in result.issues],
                              ["CASH_SOURCE", "CASH_CLOSE", "CUSTODY_CASH", "CASH_FORECAST_SHORTFALL",
                               "ERP_FEE_AMOUNT", "ERP_FEE_MISSING"])
        fees = sheet_rows(bundle, "erp_fee_reconciliation.xlsx", "Fee_Reconciliation")
        self.assertEqual([row["difference_krw"] for row in fees], [0, -50000, -3500000])
        self.assertEqual(fees[0]["fund_entry_ids"], "FA8941, FA8942")
        self.assertIsNone(fees[-1]["erp_receivable_krw"])

    def test_compliance_workbook_preserves_invalid_rows_for_review(self):
        result, bundle = execute("compliance", None, self.output)
        report = sheet_rows(bundle, "regulatory_report_draft.xlsx", "Report")
        self.assertEqual(report[0]["report_code"], "REG001")
        self.assertIsNone(report[1]["cash_krw"])
        self.assertEqual(report[1]["gross_exposure_ratio"], "2.40")
        self.assertIsNone(report[3]["report_code"])
        self.assertCountEqual(
            [issue.code for issue in result.issues],
            ["REQUIRED", "INVALID_VALUE", "NAV_TIE_OUT", "UNMAPPED_ACCOUNT", "REPORT_DATE_MISMATCH",
             "REPORT_VARIANCE", "DISCLOSURE_IMMEDIATE", "DISCLOSURE_IMMEDIATE",
             "DISCLOSURE_REQUIRED", "DISCLOSURE_OVERDUE"],
        )
        comparison = sheet_rows(bundle, "validation_report.xlsx", "Prior_Comparison")
        self.assertEqual(comparison[0]["difference_krw"], 180_000)
        self.assertAlmostEqual(comparison[0]["nav_change_rate"], 180_000 / 820_000)
        self.assertEqual([row["status"] for row in comparison], ["WARNING", "BLOCKER", "BLOCKER"])
        checklist = {row["review_item"]: row["review_value"]
                     for row in sheet_rows(bundle, "validation_report.xlsx", "Filing_Checklist")}
        self.assertEqual(checklist["외부 제출 상태"], "미제출 · 내부 검토 초안")
        manifest = json.loads((bundle / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "BLOCKED")
        self.assertRegex(bundle.name, re.compile(r"^\d{8}T\d{12}Z-[a-f0-9]{12}$"))
        workbook = "mandatory_disclosures.xlsx"
        calendar = sheet_rows(bundle, workbook, "Disclosure_Calendar")
        self.assertEqual([row["status"] for row in calendar], ["WARNING", "MATCHED", "BLOCKER", "WARNING"])
        self.assertEqual([row["event_id"] for row in sheet_rows(bundle, workbook, "Disclosure_Drafts")],
                         ["DISC-001", "DISC-004"])

    def test_disclosure_plan_creates_missing_quarterly_review_only(self):
        inputs = Inputs(ROOT / "samples" / "compliance")
        sheets, issues = prepare_disclosures(inputs, date(2025, 12, 1), date(2025, 9, 30))
        planned = sheets["Disclosure_Calendar"].iloc[-1]
        self.assertEqual((planned.event_id, planned.fund_id, planned.status),
                         ("QUARTER:FUND02:2025-09-30", "FUND02", "BLOCKER"))
        self.assertIn(("DISCLOSURE_REQUIRED", planned.event_id), [(issue.code, issue.record) for issue in issues])
        with self.assertRaisesRegex(InputError, "분기 말일"):
            prepare_disclosures(inputs, date(2025, 12, 1), date(2025, 9, 29))


if __name__ == "__main__":
    unittest.main()
