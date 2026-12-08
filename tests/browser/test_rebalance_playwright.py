"""Run the rebalance and broker receipt workflow through the browser."""

import csv
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from assetflow.dashboard import create_server


class RebalanceBrowserTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory(prefix="assetflow-browser-")))
        server = self.enterContext(create_server(
            port=0,
            output=self.directory / "outputs",
            demo=self.directory / "demo",
            registry=self.directory / "funds.json",
        ))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.shutdown)
        self.dashboard_url = f"http://127.0.0.1:{server.server_port}"

        playwright = self.enterContext(sync_playwright())
        browser = playwright.chromium.launch(channel=os.getenv("ASSETFLOW_BROWSER_CHANNEL") or None)
        self.addCleanup(browser.close)
        self.page = browser.new_page(accept_downloads=True)

    def test_create_order_download_and_reconcile_broker_receipt(self):
        page = self.page
        page.goto(f"{self.dashboard_url}/?workflow=rebalance")
        page.get_by_role("button", name="주문 생성", exact=True).click()
        sample_reply = page.get_by_role("link", name="모의 회신 내려받기", exact=True)
        expect(sample_reply).to_be_visible()
        batch = parse_qs(urlsplit(page.url).query)["run"][0]

        with page.expect_download() as event:
            sample_reply.click()
        download = event.value
        self.assertEqual(download.suggested_filename, "broker_reply_demo.csv")
        receipt = self.directory / "broker_reply_demo.csv"
        download.save_as(receipt)
        with receipt.open(encoding="utf-8-sig", newline="") as stream:
            received = list(csv.DictReader(stream))
        self.assertEqual({row["order_batch_id"] for row in received}, {batch})

        page.get_by_label("회신 CSV 또는 XLSX", exact=True).set_input_files(receipt)
        page.get_by_role("button", name="가져와 대조", exact=True).click()
        expect(page.get_by_role("heading", name="증권사 회신 대조 완료")).to_be_visible()
        expect(page.get_by_role("link", name="원주문 배치 보기")).to_have_attribute(
            "href", f"/?workflow=rebalance&run={batch}#workspace"
        )

        preview = page.get_by_role("region", name="결과 미리보기")
        table = preview.get_by_role("table")
        partial_fill = table.get_by_role("row").filter(
            has=page.get_by_role("cell", name="423160", exact=True)
        )
        expect(partial_fill).to_have_count(1)
        headings = table.get_by_role("columnheader").all_text_contents()
        cells = partial_fill.get_by_role("cell")
        for heading, value in {
            "주문 수량": "9,039",
            "체결 수량": "4,389",
            "미체결 수량": "4,650",
            "계산 체결금액": "485,577,015",
            "회신 체결금액": "485,577,015",
            "금액 대조": "일치",
        }.items():
            with self.subTest(column=heading):
                expect(cells.nth(headings.index(heading))).to_have_text(value)
