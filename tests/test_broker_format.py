import csv
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook, load_workbook

from assetflow.cli import execute
from assetflow.core import InputError, client_order_ref
from assetflow.dashboard import preview_panel, runs_for
from assetflow.workflows.broker_format import BrokerFormat
from assetflow.workflows.broker_receipt import reconcile_receipt


def sheet_rows(bundle, name):
    book = load_workbook(bundle / "fill_reconciliation.xlsx", read_only=True)
    try:
        keys, *rows = book[name].values
        return [dict(zip(keys, row)) for row in rows]
    finally:
        book.close()


def csv_bytes(rows, encoding="utf-8"):
    stream = StringIO()
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode(encoding)


class BrokerFormatTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name).resolve()
        _, self.plan = execute("rebalance", None, self.output)
        self.account = "FUND-ETF-01"

    def test_aliases_cp949_split_time_and_broker_amount_check(self):
        raw = csv_bytes([
            ["주문배치ID", "고객주문번호", "증권사주문번호", "체결번호", "계좌코드",
             "종목코드", "매매구분", "체결수량(주)", "체결단가(원)", "체결일자", "체결시각", "체결금액(원)"],
            [self.plan.name, "RB0001", "BR01", "F1", self.account,
             "A379800", "매도", "1,000", "19,170", "20250630", "153000", "19,170,001"],
            [self.plan.name, "RB0001", "BR01", "F2", self.account,
             "379800", "매도", "500", "19,170", "20250630", "153000", "9,585,000"],
        ], "cp949")
        result, bundle = reconcile_receipt(self.plan, "korean.csv", raw, self.output)
        self.assertIn("FILL_AMOUNT_MISMATCH", [issue.code for issue in result.issues])
        row = sheet_rows(bundle, "Reconciliation")[0]
        self.assertEqual((row["order_qty"], row["filled_qty"], row["unfilled_qty"]), (78452, 1500, 76952))
        self.assertEqual(row["planned_notional_krw"], 78452 * 19120)
        self.assertEqual((row["filled_notional_krw"], row["reported_notional_krw"]), (28755000, 28755001))
        self.assertEqual((row["reported_amount_difference_krw"], row["status"]), (1, "BLOCKER"))
        self.assertEqual((bundle / "broker_fills_received.csv").read_bytes(), raw)
        run = next(run for run in runs_for("rebalance", (self.output,)) if run.run_id == bundle.name)
        self.assertIn("체결금액(원)", preview_panel("rebalance", run, "broker_fills_received.csv", None))

    def test_custom_sheet_and_header_match_client_reference(self):
        book = Workbook()
        sheet = book.create_sheet("체결 통보")
        sheet.append(["보고서"])
        sheet.append(["Ref", "Exec", "Ticket", "Acct", "Cusip", "Dir", "Shares", "Px", "Time"])
        sheet.append([client_order_ref(self.plan.name, "RB0001"), "RF", "BR1", self.account, "379800",
                      "01", 100, 19170, "2025-06-30 15:30:00"])
        payload = BytesIO()
        book.save(payload)
        names = ("client_order_ref", "fill_id", "broker_order_id", "account_id", "symbol", "side",
                 "quantity", "price", "fill_time")
        layout = BrokerFormat(columns=dict(zip(names, ("Ref", "Exec", "Ticket", "Acct", "Cusip", "Dir",
                                                       "Shares", "Px", "Time"))),
                              sheet="체결 통보", header_row=2, buy_value="02", sell_value="01")
        _, bundle = reconcile_receipt(self.plan, "broker.xlsx", payload.getvalue(), self.output, layout=layout)
        row = sheet_rows(bundle, "Reconciliation")[0]
        self.assertEqual((row["order_id"], row["filled_qty"], row["filled_notional_krw"]), ("RB0001", 100, 1917000))
        self.assertEqual(row["amount_check"], "미제공")
        applied = json.loads((bundle / "broker_format_used.json").read_bytes())
        self.assertEqual(applied["applied_columns"]["quantity"], "Shares")

    def test_broker_order_only_requires_a_link_to_the_original(self):
        raw = csv_bytes([
            ["주문번호", "체결번호", "계좌번호", "종목코드", "매매구분", "체결수량", "체결가", "체결일시"],
            ["B001", "F1", "0000123456", "A379800", "매도", 1, 19170, "2025-06-30 15:30:00"],
        ])
        with self.assertRaisesRegex(InputError, "주문 접수 연결표"):
            reconcile_receipt(self.plan, "broker.csv", raw, self.output)
        links = csv_bytes([
            ["order_batch_id", "order_id", "account_id", "broker_order_id", "broker_account_id"],
            [self.plan.name, "RB0001", self.account, "B001", "0000123456"],
        ])
        result, bundle = reconcile_receipt(self.plan, "broker.csv", raw, self.output, links=("links.csv", links))
        self.assertEqual(result.metrics["matched_notional_krw"], 19170)
        fill = sheet_rows(bundle, "Fills")[0]
        self.assertEqual((fill["account_id"], fill["receipt_account_id"]), (self.account, "0000123456"))
