"""Excel intake templates with a machine-readable first sheet."""

from io import BytesIO

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from assetflow.cli import sample_directory
from assetflow.core import Inputs, write_sheet
from assetflow.funds import LOT_COLUMNS, TARGET_COLUMNS, portfolio_targets
from assetflow.portfolios import default_instruments


FIELDS = {
    "lots": {
        "account_id": ("펀드 코드", "펀드 관리에 저장한 코드와 동일하게 입력합니다."),
        "lot_id": ("매입 장부 번호", "같은 펀드 안에서 중복되지 않는 번호를 사용합니다."),
        "symbol": ("증권사 종목코드", "증권사 단축코드 6자리입니다. 앞의 0을 유지해 주세요."),
        "lot_date": ("매입일", "YYYY-MM-DD 형식이며 시연 기준일보다 늦을 수 없습니다."),
        "remaining_qty": ("잔여 보유 수량", "이 장부 행에서 현재 보유 중인 수량을 양의 정수로 입력합니다."),
        "unit_cost": ("주당 매입단가", "한 주의 장부 매입가를 원 단위 양의 정수로 입력합니다."),
    },
    "targets": {
        "account_id": ("펀드 코드", "펀드 관리에 저장한 코드와 동일하게 입력합니다."),
        "symbol": ("증권사 종목코드", "포트폴리오에 저장된 종목코드입니다. 새 종목은 먼저 포트폴리오에 등록합니다."),
        "old_target_weight": ("변경 전 목표 비중", "이전에 적용한 목표 비중입니다. 신규 편입은 0%를 입력합니다."),
        "target_weight": ("변경 후 목표 비중", "변경할 목표입니다. 제외 종목은 행을 남기고 0%로 입력합니다."),
        "reason": ("변경 사유", "감사 기록에 남길 간단한 사유입니다."),
    },
}


def example_tables(kind, funds, portfolios):
    if kind == "lots":
        rows = [(funds[0].account_id, "LOT-001", "379800", "2025-05-30", 100, 18950),
                (funds[0].account_id, "LOT-002", "411060", "2025-04-30", 80, 20100)]
        return pd.DataFrame(columns=FIELDS[kind]), pd.DataFrame(rows, columns=FIELDS[kind])
    source = Inputs(sample_directory("rebalance")).table("targets", TARGET_COLUMNS, keys="symbol")
    defaults = default_instruments()
    rows = []
    for fund in funds:
        items = portfolios.get(fund.account_id) or defaults
        targets = portfolio_targets(items, source)
        rows.extend((fund.account_id, row.symbol, float(row.old_target_weight), float(row.target_weight), row.reason)
                    for row in targets.itertuples(index=False))
    data = pd.DataFrame(rows, columns=FIELDS[kind])
    return data, data.head(4)


def input_style(sheet, headers):
    for number, key in enumerate(headers, 1):
        letter = get_column_letter(number)
        sheet.column_dimensions[letter].width = 48 if key == "reason" else 22
        for row in range(2, max(sheet.max_row + 1, 42)):
            cell = sheet.cell(row, number)
            if key.endswith("_weight"):
                cell.number_format = "0.00%"
            elif key in {"account_id", "symbol", "lot_id", "lot_date"}:
                cell.number_format = "@"
            if row % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="F2F7FB")
        if key in {"remaining_qty", "unit_cost"}:
            rule = DataValidation(type="whole", operator="between", formula1=1, formula2=999999999999999)
        elif key.endswith("_weight"):
            rule = DataValidation(type="decimal", operator="between", formula1=0, formula2=1)
        else:
            continue
        rule.error = "입력 범위를 확인하세요."
        rule.showErrorMessage = True
        sheet.add_data_validation(rule)
        rule.add(f"{letter}2:{letter}1000")


def template_file(kind, funds, portfolios):
    data, examples = example_tables(kind, funds, portfolios)
    book = Workbook()
    book.active.title = "입력"
    write_sheet(book.active, data)
    input_style(book.active, data.columns)
    guide = book.create_sheet("필드 안내")
    descriptions = pd.DataFrame([(key, name, note) for key, (name, note) in FIELDS[kind].items()],
                                columns=["필드명", "항목", "작성 방법"])
    write_sheet(guide, descriptions)
    guide.column_dimensions["C"].width = 75
    examples_sheet = book.create_sheet("작성 예시")
    write_sheet(examples_sheet, examples)
    for column, key in enumerate(examples.columns, 1):
        if key.endswith("_weight"):
            for row in range(2, len(examples) + 2):
                examples_sheet.cell(row, column).number_format = "0.00%"
    catalog = book.create_sheet("사용 가능한 코드")
    defaults = default_instruments()
    catalog_rows = [(fund.account_id, fund.name, item.symbol, item.security_name, "편입" if item.enabled else "제외")
                    for fund in funds for item in (portfolios.get(fund.account_id) or defaults)]
    write_sheet(catalog, pd.DataFrame(catalog_rows, columns=["펀드 코드", "펀드명", "종목코드", "종목명", "상태"]))
    notes = book.create_sheet("첨부 순서", 1)
    notes.column_dimensions["A"].width = 98
    steps = [
        "1. 첫 번째 시트 '입력'에만 데이터를 작성하고 1행 영문 열 이름을 유지하세요.",
        "2. '작성 예시'와 '필드 안내'는 참고용입니다. 펀드·종목코드는 '사용 가능한 코드'에서 확인하세요.",
        ("3. 매입 장부를 첨부할 때 기준일 평가액과 등록 현금의 합이 등록 순자산과 같아야 합니다."
         if kind == "lots" else "3. 해당 펀드의 종목 행을 모두 유지하세요. 제외 종목은 목표 0%, 비중 합계는 100% 이하입니다."),
        "4. 펀드 관리 → 거래 대상 펀드 선택 → 파일 첨부 → 선택 펀드 주문 생성을 누르세요.",
    ]
    notes["A1"] = "AssetFlow AX · 파일 작성 순서"
    notes["A1"].fill = PatternFill("solid", fgColor="17365D")
    notes["A1"].font = Font(color="FFFFFF", bold=True)
    notes.row_dimensions[1].height = 24
    for position, note in enumerate(steps, 3):
        cell = notes.cell(position, 1, note)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        notes.row_dimensions[position].height = 28
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()
