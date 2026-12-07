import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import load_workbook

from assetflow.core import InputError
from assetflow.funds import DEMO_FUNDS, EOK, FUND_FIELDS, allocate_ipo, funds_from_form, load_funds, rebalance_funds, save_funds
from assetflow.workflows.broker_receipt import demo_receipt, reconcile_receipt


OFFER = {"symbol": "031210", "issuer": "서울보증보험", "demand_ratio": "420",
         "offer_price": "15000", "awarded_qty": "1000", "planned_sell_price": "16000"}


class FundTests(unittest.TestCase):
    def test_registered_fund_amounts_and_model_cash_round_trip(self):
        record = ["fund-003", "샘플 3호", "850.5", "", "", "1000", "900"]
        form = {key: [item] for key, item in zip(FUND_FIELDS, record)}
        funds = funds_from_form(form)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "registered.json"
            save_funds(path, funds)
            self.assertEqual(load_funds(path), funds)
        self.assertEqual(funds[0].account_id, "FUND-003")
        self.assertEqual(funds[0].nav_krw, 850 * EOK + EOK // 2)
        self.assertEqual(funds[0].cash_krw, funds[0].nav_krw // 100)
        with self.assertRaisesRegex(InputError, "서로 달라야"):
            funds_from_form({key: values * 2 for key, values in form.items()})

    def test_batch_rebalance_and_broker_are_fund_specific(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            bundles = rebalance_funds(DEMO_FUNDS, root)
            manifests = [json.loads((bundle / "review.json").read_bytes()) for bundle in bundles]
            self.assertEqual([item["metrics"]["nav_krw"] for item in manifests], [1000 * EOK, 600 * EOK])
            self.assertEqual([item["context"]["fund_name"] for item in manifests], [fund.name for fund in DEMO_FUNDS])
            self.assertTrue(all(item["metrics"]["order_count"] == 4 for item in manifests))
            self.assertTrue(all(item["context"]["correlation_observations"] == "60" for item in manifests))
            reply = demo_receipt(bundles[0])
            with self.assertRaisesRegex(InputError, "order_batch_id"):
                reconcile_receipt(bundles[1], "모의.csv", reply, root)

    def test_ipo_uses_nav_weight_subject_to_fund_caps(self):
        with TemporaryDirectory() as temp:
            result = allocate_ipo(DEMO_FUNDS, OFFER, Path(temp))
            workbook = load_workbook(result / "ipo_allocation.xlsx", read_only=True)
            try:
                keys, *rows = workbook["Allocation"].values
                allocations = [dict(zip(keys, row)) for row in rows]
            finally:
                workbook.close()
            self.assertEqual([(row["fund_name"], row["allocated_qty"], row["sell_qty"]) for row in allocations],
                             [(DEMO_FUNDS[0].name, 625, 600), (DEMO_FUNDS[1].name, 375, 300)])
            self.assertEqual({row["symbol"] for row in allocations}, {"031210"})
            oversized = allocate_ipo(DEMO_FUNDS, dict(OFFER, awarded_qty="1500"), Path(temp))
            manifest = json.loads((oversized / "review.json").read_bytes())
            self.assertEqual(manifest["status"], "BLOCKED")
            self.assertEqual(manifest["metrics"]["allocated_qty"], 1300)
