import json
from pathlib import Path
import re
import tempfile
import unittest

from openpyxl import load_workbook

from assetflow.cli import execute
from assetflow.core import InputError, review_bundle
from assetflow.workflows.ipo import allocate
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
        result, bundle = execute("rebalance", None, self.output)
        orders = sheet_rows(bundle, "broker_orders_draft.xlsx", "Orders")
        self.assertEqual([(row["side"], row["quantity"]) for row in orders],
                         [("BUY", 10), ("SELL", 6), ("BUY", 10), ("SELL", 2)])
        fills = sheet_rows(bundle, "fill_reconciliation.xlsx", "Reconciliation")
        self.assertEqual([row["status"] for row in fills], ["WARNING", "BLOCKER", "MATCHED", "MATCHED"])
        self.assertEqual(fills[2]["average_fill_price"], 9970)
        self.assertCountEqual([issue.code for issue in result.issues], ["FILL_PENDING", "FILL_LIMIT"])
        with self.assertRaisesRegex(InputError, "차단"):
            review_bundle(bundle, "approve", "reviewer", "검토")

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
        self.assertCountEqual([issue.code for issue in result.issues], ["CASH_SOURCE", "CASH_CLOSE"])

    def test_compliance_workbook_preserves_invalid_rows_for_review(self):
        result, bundle = execute("compliance", None, self.output)
        report = sheet_rows(bundle, "regulatory_report_draft.xlsx", "Report")
        self.assertEqual(report[0]["report_code"], "REG001")
        self.assertIsNone(report[1]["cash_krw"])
        self.assertEqual(report[1]["gross_exposure_ratio"], "2.40")
        self.assertIsNone(report[3]["report_code"])
        self.assertCountEqual(
            [issue.code for issue in result.issues], ["REQUIRED", "INVALID_VALUE", "NAV_TIE_OUT", "UNMAPPED_ACCOUNT"],
        )
        manifest = json.loads((bundle / "review.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "BLOCKED")
        self.assertRegex(bundle.name, re.compile(r"^\d{8}T\d{12}Z-[a-f0-9]{12}$"))


if __name__ == "__main__":
    unittest.main()
