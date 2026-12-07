from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from assetflow.cli import WORKFLOWS, execute
from assetflow.dashboard import dashboard, runs_for
from assetflow.workflows.broker_receipt import demo_receipt, reconcile_receipt


class DashboardTests(unittest.TestCase):
    def test_passive_case_shows_fund_size_trade_dates_and_order_basis(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _, bundle = execute("rebalance", None, root)
            runs = {workflow: runs_for(workflow, (root,)) for workflow in WORKFLOWS}
            page = dashboard("rebalance", runs, bundle.name, None, None, "test-token").decode("utf-8")
            self.assertIn("1,000억 원", page)
            self.assertIn("2025-06-30", page)
            self.assertIn("평균 매입단가", page)
            self.assertIn("리밸런싱 사유", page)
            self.assertIn("월말 비중 복원", page)
            self.assertIn("379800", page)
            corr = dashboard("rebalance", runs, bundle.name, "broker_orders_draft.xlsx", "Correlation",
                             "test-token").decode("utf-8")
            self.assertIn("corr-negative", corr)
            self.assertIn("60거래일 수익률", corr)
            self.assertIn('action="/broker-receipt"', page)
            self.assertIn("모의 회신 내려받기", page)
            _, received = reconcile_receipt(bundle, "demo.csv", demo_receipt(bundle), root)
            runs = {workflow: runs_for(workflow, (root,)) for workflow in WORKFLOWS}
            page = dashboard("rebalance", runs, received.name, None, None, "test-token").decode("utf-8")
            self.assertIn("원주문 배치 보기", page)
            self.assertIn("증권사 주문번호", page)
            self.assertIn("SIM-BROKER-RB0003", page)

    def test_existing_run_shows_allocation_chart_preview_and_findings(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            _, bundle = execute("ipo", None, root)
            runs = {workflow: runs_for(workflow, (root,)) for workflow in WORKFLOWS}
            page = dashboard("ipo", runs, bundle.name, None, None, "test-token").decode("utf-8")
            self.assertIn('value="22" max="25"', page)
            self.assertIn("매도 제외 3주", page)
            self.assertIn("031210/FUND02", page)
            self.assertIn("ipo_allocation.xlsx", page)
            self.assertIn("test-token", page)
            with self.assertRaises(FileNotFoundError):
                runs["ipo"][0].file("../../../requirements.txt")
