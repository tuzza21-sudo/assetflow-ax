from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from uuid import uuid4

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


ROOT = Path(__file__).resolve().parents[1]
RUN_ID_PATTERN = re.compile(r"\d{8}T\d{12}Z-[a-f0-9]{12}")
ISSUE_COLUMNS = ["severity", "code", "record", "detail", "next_step"]


class InputError(ValueError):
    """A source file or requested workflow cannot be processed."""


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    record: str
    detail: str
    next_step: str


@dataclass
class Result:
    title: str
    metrics: dict[str, int | float | str]
    issues: list[Issue]
    workbooks: dict[str, dict[str, pd.DataFrame]]
    narrative_file: str
    narrative: str
    purpose: str
    templates: dict[str, Workbook] = field(default_factory=dict)
    context: dict[str, str] = field(default_factory=dict)
    attachments: dict[str, bytes] = field(default_factory=dict)


class Inputs:
    def __init__(self, directory: Path):
        self.directory = directory
        self.hashes: dict[str, str] = {}

    def read(self, name: str) -> BytesIO:
        path = self.directory / name
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise InputError(f"입력 파일 읽기 실패 ({path}): {exc}") from exc
        self.hashes[name] = sha256(data).hexdigest()
        return BytesIO(data)

    def has_table(self, name: str) -> bool:
        return any((self.directory / f"{name}.{suffix}").is_file() for suffix in ("csv", "xlsx"))

    def table(self, name: str, columns: str, *, keys: str = "", optional_empty=False):
        candidates = [f"{name}.csv", f"{name}.xlsx"]
        matches = [file for file in candidates if (self.directory / file).is_file()]
        if len(matches) != 1:
            raise InputError(f"{self.directory}: {name}.csv 또는 {name}.xlsx 중 하나가 필요합니다.")
        file = matches[0]
        return parse_table(file, self.read(file), columns, keys=keys, optional_empty=optional_empty)


def parse_table(file, content, columns, *, keys="", optional_empty=False):
    try:
        if file.lower().endswith(".csv"):
            frame = pd.read_csv(content, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        elif file.lower().endswith(".xlsx"):
            frame = pd.read_excel(content, dtype=str, keep_default_na=False, engine="openpyxl")
        else:
            raise InputError("CSV 또는 XLSX 파일이 필요합니다.")
    except Exception as exc:
        raise InputError(f"{file} 읽기 실패: {exc}") from exc
    expected = columns.split()
    missing = [column for column in expected if column not in frame.columns]
    if missing:
        raise InputError(f"{file}: 필수 열 누락 {', '.join(missing)}")
    frame = frame[expected].apply(lambda column: column.str.strip())
    if frame.empty and not optional_empty:
        raise InputError(f"{file}: 데이터 행이 필요합니다.")
    if keys:
        key_columns = keys.split()
        if frame[key_columns].eq("").any(axis=None):
            raise InputError(f"{file}: 키 값이 비었습니다 ({keys}).")
        if frame.duplicated(key_columns).any():
            raise InputError(f"{file}: 중복 키가 있습니다 ({keys}).")
    return frame


def integer(value: str, *, minimum=0, maximum=999_999_999_999_999) -> int:
    if not re.fullmatch(r"[+-]?[0-9]{1,15}", value):
        raise ValueError("15자리 이내 정수 필요")
    number = int(value)
    if not minimum <= number <= maximum:
        raise ValueError(f"허용 범위 {minimum:,} ~ {maximum:,}")
    return number


def decimal(value: str, minimum: str, maximum: str) -> Decimal:
    try:
        if len(value) > 32:
            raise ValueError("숫자 길이 초과")
        number = Decimal(value)
        if not number.is_finite() or not Decimal(minimum) <= number <= Decimal(maximum):
            raise ValueError(f"허용 범위 {minimum} ~ {maximum}")
        if number and number.adjusted() < -12:
            raise ValueError("유효 정밀도를 초과했습니다.")
        return number
    except InvalidOperation as exc:
        raise ValueError("유효한 숫자 필요") from exc


def iso_date(value: str) -> date:
    parsed = date.fromisoformat(value)
    if value != parsed.isoformat():
        raise ValueError("YYYY-MM-DD 형식 필요")
    return parsed


def source_date(value: str) -> date:
    return iso_date(value.removesuffix(" 00:00:00"))


def broker_symbol(value: str) -> str:
    code = value.strip().upper()
    if re.fullmatch(r"A[0-9A-Z]{6}", code):
        code = code[1:]
    if not re.fullmatch(r"[0-9A-Z]{6}", code):
        raise ValueError("국내 증권사 단축코드 6자리가 필요합니다.")
    return code


def convert(frame: pd.DataFrame, table: str, **parsers):
    for column, parse in parsers.items():
        values = []
        for row_number, value in enumerate(frame[column], 2):
            try:
                values.append(parse(value))
            except ValueError as exc:
                raise InputError(f"{table} {row_number}행 {column}={value!r}: {exc}") from exc
        frame[column] = pd.Series(values, index=frame.index, dtype=object)
    return frame


def subset(values, allowed, name: str):
    unknown = sorted(set(values).difference(allowed))
    if unknown:
        raise InputError(f"{name}: 미등록 값 {', '.join(map(str, unknown))}")


def issues_frame(issues: list[Issue]) -> pd.DataFrame:
    return pd.DataFrame([asdict(issue) for issue in issues], columns=ISSUE_COLUMNS)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def json_bytes(payload) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def client_order_ref(batch, order):
    return f"{batch.rsplit('-', 1)[-1]}-{order}"


def save_json(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        with pending.open("xb") as stream:
            stream.write(json_bytes(payload))
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def write_sheet(sheet, frame: pd.DataFrame):
    for col, label in enumerate(frame.columns, 1):
        header = sheet.cell(1, col, label)
        header.font = Font(color="FFFFFF", bold=True)
        header.fill = PatternFill("solid", fgColor="17365D")
    widths = [len(str(label)) + 3 for label in frame.columns]
    labels = list(frame.columns)
    emphasis = next((label for label in ("severity", "status") if label in labels), None)
    status_column = labels.index(emphasis) if emphasis else None
    for row, values in enumerate(frame.itertuples(index=False, name=None), 2):
        status = values[status_column] if status_column is not None else None
        color = {"BLOCKER": "FCE8E6", "WARNING": "FFF2CC"}.get(status)
        for col, value in enumerate(values, 1):
            cell = sheet.cell(row, col)
            if pd.isna(value):
                continue
            if isinstance(value, int) and abs(value) >= 10**15:
                value = str(value)
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"
            elif isinstance(value, date):
                cell.number_format = "yyyy-mm-dd"
            elif labels[col - 1].endswith(("_weight", "_return", "_ratio", "_rate")):
                cell.number_format = "0.00%"
            elif isinstance(value, (int, float)):
                cell.number_format = "#,##0.00" if isinstance(value, float) else "#,##0"
            if color:
                cell.fill = PatternFill("solid", fgColor=color)
            if isinstance(value, str) and len(value) > 46:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                sheet.row_dimensions[row].height = 34
            widths[col - 1] = max(widths[col - 1], len(str(value)) + 2)
    for col, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(col)].width = min(max(width, 12), 56)
    if len(frame.columns):
        sheet.auto_filter.ref = sheet.dimensions
    sheet.freeze_panes = "A2"


def publish(result: Result, inputs: Inputs, workflow: str, output: Path, body: str, source: str) -> Path:
    base = output / workflow
    base.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ-") + uuid4().hex[:12]
    context = result.context.copy()
    if context.get("stage") == "order_plan":
        context["order_batch_id"] = run_id
    counts = {level: sum(issue.severity == level for issue in result.issues)
              for level in ("BLOCKER", "WARNING")}
    state = "BLOCKED" if counts["BLOCKER"] else "PENDING_REVIEW"
    draft = pd.DataFrame(
        [("문서 상태", state), ("업무", result.title), ("실행 ID", run_id),
         ("용도", "시연용 초안. 담당자 검토용"), *context.items(), *result.metrics.items(), *counts.items()],
        columns=["item", "value"],
    )
    stage = base / f".{run_id}.staging"
    target = base / run_id
    stage.mkdir()
    try:
        for filename, sheets in result.workbooks.items():
            workbook = result.templates.get(filename)
            if workbook is None:
                workbook = Workbook()
                workbook.remove(workbook.active)
            write_sheet(workbook.create_sheet("검토표", 0), draft)
            for name, frame in sheets.items():
                sheet = workbook[name] if name in workbook.sheetnames else workbook.create_sheet(name)
                if context.get("stage") == "order_plan" and name in {"Orders", "Broker_Ticket"}:
                    frame = frame.assign(order_batch_id=run_id,
                                         client_order_ref=[client_order_ref(run_id, order) for order in frame.order_id])
                write_sheet(sheet, frame)
            workbook.save(stage / filename)
        narrative = f"[시연용 초안 | {state}]\n실행 ID {run_id}\n\n{body.strip()}\n"
        (stage / result.narrative_file).write_bytes(narrative.encode("utf-8"))
        for filename, data in result.attachments.items():
            attachment = stage / filename
            if attachment.name != filename or filename == "review.json":
                raise InputError(f"산출물의 파일 이름을 확인합니다 ({filename}).")
            with attachment.open("xb") as stream:
                stream.write(data)
        artifacts = {file.name: sha256(file.read_bytes()).hexdigest() for file in sorted(stage.iterdir())}
        manifest = {
            "schema_version": 1, "workflow": workflow, "run_id": run_id, "created_at_utc": stamp(),
            "status": state, "metrics": result.metrics, "issue_counts": counts,
            "context": context,
            "issues": [asdict(issue) for issue in result.issues], "narrative_source": source,
            "input_sha256": inputs.hashes, "artifact_sha256": artifacts,
        }
        (stage / "review.json").write_bytes(json_bytes(manifest))
        stage.rename(target)
    except BaseException:
        for file in stage.iterdir():
            file.unlink()
        stage.rmdir()
        raise
    return target


def verified_artifact(bundle: Path, filename: str, expected: str) -> bytes:
    path = (bundle / filename).resolve()
    if Path(filename).name != filename or path.parent != bundle:
        raise InputError(f"검토 파일 경로가 유효하지 않습니다 ({filename}).")
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise InputError(f"검토 파일이 원본과 일치하지 않습니다 ({filename}).")
    return data


def review_bundle(bundle: Path, decision: str, reviewer: str, comment: str) -> Path:
    bundle = bundle.resolve()
    manifest_bytes = (bundle / "review.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    if manifest["run_id"] != bundle.name:
        raise InputError("폴더와 검토본의 실행 ID가 다릅니다.")
    if decision == "approve" and (manifest["status"] != "PENDING_REVIEW"
                                  or manifest["issue_counts"]["BLOCKER"]):
        raise InputError("차단 항목을 수정한 뒤 새 검토본을 생성해 주세요.")
    if not reviewer.strip() or not comment.strip():
        raise InputError("검토자와 검토 의견을 입력해 주세요.")
    for filename, expected in manifest["artifact_sha256"].items():
        verified_artifact(bundle, filename, expected)
    target = bundle / "review_decision.json"
    payload = {
        "run_id": manifest["run_id"], "decision": decision, "reviewer": reviewer.strip(),
        "comment": comment.strip(), "recorded_at_utc": stamp(),
        "review_sha256": sha256(manifest_bytes).hexdigest(),
    }
    pending = bundle / f".review-{uuid4().hex}.tmp"
    stream = pending.open("xb")
    try:
        with stream:
            stream.write(json_bytes(payload))
        os.link(pending, target)
    except FileExistsError as exc:
        raise InputError("이 실행에는 이미 검토 결정이 기록되어 있습니다.") from exc
    finally:
        pending.unlink()
    return target
