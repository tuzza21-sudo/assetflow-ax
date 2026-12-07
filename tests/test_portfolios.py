from io import BytesIO
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from openpyxl import load_workbook

from assetflow.core import InputError
from assetflow.fund_templates import FIELDS, template_file
from assetflow.funds import DEMO_FUNDS, rebalance_funds
from assetflow.portfolios import PORTFOLIO_FIELDS, default_instruments, from_form, load_portfolios, save_portfolio


def form_data(rows):
    return {name: list(values) for name, values in zip(PORTFOLIO_FIELDS, zip(*rows))}


def form_row(item):
    return (item.symbol, item.security_name, item.asset_class, item.instrument_type,
            str(float(item.weight) * 100), str(item.reference_price), str(item.close_price), "1")


class PortfolioTests(unittest.TestCase):
    def test_excluded_security_is_sold_and_excel_template_round_trips(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            registry = root / "portfolios.json"
            fund, other = DEMO_FUNDS
            original = default_instruments()
            edits = [form_row(item) for item in original if item.symbol != "411060"]
            edits.append(("A005930", "국내 주식 예시", "국내 주식", "STOCK", "15", "59500", "59600", "1"))
            save_portfolio(registry, fund.account_id, form_data(edits))
            portfolios = load_portfolios(registry)
            removed = next(item for item in portfolios[fund.account_id] if item.symbol == "411060")
            self.assertEqual((removed.enabled, removed.weight), (False, "0"))
            self.assertNotIn(other.account_id, portfolios)
            payload = template_file("targets", DEMO_FUNDS, portfolios)
            template = load_workbook(BytesIO(payload))
            try:
                self.assertEqual(template.sheetnames[0], "입력")
                first = template.active
                self.assertEqual(list(next(first.values)), list(FIELDS["targets"]))
                self.assertEqual(first["D2"].number_format, "0.00%")
                self.assertEqual(first["B2"].number_format, "@")
            finally:
                template.close()
            plan, = rebalance_funds([fund], root, targets_upload=("목표.xlsx", payload), portfolios=portfolios,
                                    registered=[fund.account_id, other.account_id])
            result = load_workbook(plan / "broker_orders_draft.xlsx", read_only=True)
            try:
                headings, *rows = result["Orders"].values
                orders = {row["symbol"]: row for row in (dict(zip(headings, values)) for values in rows)}
                self.assertEqual((orders["005930"]["side"], orders["411060"]["side"]), ("BUY", "SELL"))
                self.assertEqual(orders["411060"]["target_weight"], 0)
            finally:
                result.close()

    def test_total_weight_is_checked(self):
        original = default_instruments()
        form = form_data([form_row(item) for item in original])
        form["weight_pct"][0] = "100"
        with self.assertRaisesRegex(InputError, "100%"):
            from_form(form, original)

    def test_two_uploaded_files_drive_actual_order_quantities(self):
        fund = replace(DEMO_FUNDS[0], nav_krw=3_824_000, cash_krw=1_912_000, minimum_cash_krw=0)
        account = fund.account_id
        lots = ("account_id,lot_id,symbol,lot_date,remaining_qty,unit_cost\n"
                f"{account},LOT-1,379800,2025-05-30,100,18000\n").encode()
        targets = ("account_id,symbol,old_target_weight,target_weight,reason\n"
                   f"{account},379800,0.45,0.25,reduce\n"
                   f"{account},411060,0.15,0.25,increase\n"
                   f"{account},423160,0.13,0,hold_cash\n"
                   f"{account},471230,0.25,0,hold_cash\n").encode()
        with TemporaryDirectory() as temp:
            bundle, = rebalance_funds([fund], Path(temp), ("current.csv", lots), ("target.csv", targets))
            book = load_workbook(bundle / "broker_orders_draft.xlsx", read_only=True)
            try:
                fields, *rows = book["Orders"].values
                orders = [dict(zip(fields, row)) for row in rows]
                self.assertEqual([(row["symbol"], row["side"], row["quantity"]) for row in orders],
                                 [("379800", "SELL", 50), ("411060", "BUY", 47)])
            finally:
                book.close()
