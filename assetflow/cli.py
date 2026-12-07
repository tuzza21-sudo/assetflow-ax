import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from assetflow.core import ROOT, InputError, Inputs, iso_date, json_bytes, publish, review_bundle
from assetflow.narrative import render
from assetflow.workflows import compliance, ipo, operations, rebalance


WORKFLOWS = {
    "rebalance": rebalance.run, "ipo": ipo.run, "operations": operations.run, "compliance": compliance.run,
}


def execute(workflow, input_dir, output, provider="template", as_of=None):
    inputs = Inputs(input_dir if input_dir is not None else ROOT / "samples" / workflow)
    result = WORKFLOWS[workflow](inputs, as_of)
    body, source = render(result, provider)
    path = publish(result, inputs, workflow, output, body, source)
    return result, path


def benchmark(args):
    workflows = list(WORKFLOWS) if args.workflow == "all" else [args.workflow]
    if args.repeats < 1:
        raise InputError("--repeats에는 1 이상의 정수가 필요합니다.")
    if args.manual_seconds is not None:
        if len(workflows) != 1 or not math.isfinite(args.manual_seconds) or args.manual_seconds <= 0:
            raise InputError("--manual-seconds에는 단일 업무와 양수 시간이 필요합니다.")
    if args.manual_missed is not None and args.manual_missed < 0:
        raise InputError("--manual-missed에는 0 이상의 정수가 필요합니다.")
    expected = json.loads((ROOT / "samples" / "benchmark_expected.json").read_text(encoding="utf-8"))
    summaries = {}
    with TemporaryDirectory(prefix=".benchmark-", dir=ROOT) as temp:
        for workflow in workflows:
            times = []
            for _ in range(args.repeats):
                start = perf_counter()
                result, _ = execute(workflow, None, Path(temp))
                times.append(perf_counter() - start)
            seconds = median(times)
            findings = Counter((issue.code, issue.record) for issue in result.issues)
            answer = Counter(tuple(pair) for pair in expected[workflow])
            missed = sum((answer - findings).values())
            row = {
                "automated_seconds_median": round(seconds, 4),
                "automated_seconds_samples": [round(elapsed, 4) for elapsed in times],
                "detected_issue_codes": dict(Counter(issue.code for issue in result.issues)),
                "blockers": sum(issue.severity == "BLOCKER" for issue in result.issues),
                "warnings": sum(issue.severity == "WARNING" for issue in result.issues),
                "expected_findings": sum(answer.values()),
                "automated_missed": missed,
                "automated_unexpected": sum((findings - answer).values()),
                "manual_seconds": args.manual_seconds,
                "manual_missed": args.manual_missed,
            }
            if args.manual_seconds is not None:
                row["seconds_saved"] = round(args.manual_seconds - seconds, 4)
                row["time_reduction_percent"] = round((1 - seconds / args.manual_seconds) * 100, 2)
            if args.manual_missed is not None:
                if args.manual_missed > sum(answer.values()):
                    raise InputError("--manual-missed가 정답표의 전체 항목 수보다 큽니다.")
                row["missed_findings_reduced"] = args.manual_missed - missed
            summaries[workflow] = row
    report = json_bytes({"repeat_count": args.repeats, "workflow_results": summaries})
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_bytes(report)
    print(report.decode("utf-8").strip())


def main(argv=None):
    parser = argparse.ArgumentParser(prog="assetflow", description="자산운용 AX 포트폴리오")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="샘플 또는 사용자 입력으로 검토 산출물 생성")
    run.add_argument("workflow", choices=["all", *WORKFLOWS])
    run.add_argument("--inputs", type=Path, help="단일 업무에 사용할 CSV/XLSX 폴더")
    run.add_argument("--output-dir", type=Path, default=ROOT / "outputs")
    run.add_argument("--as-of", type=iso_date, help="운용보고 기준일 (YYYY-MM-DD)")
    run.add_argument("--llm", choices=["template", "claude"], default="template")
    review = commands.add_parser("review", help="담당자의 검토 결정을 현재 파일 버전에 기록")
    review.add_argument("bundle", type=Path)
    review.add_argument("decision", choices=["approve", "reject"])
    review.add_argument("--reviewer", required=True)
    review.add_argument("--comment", required=True)
    bench = commands.add_parser("benchmark", help="샘플 자동화 소요 시간과 검출 건수 측정")
    bench.add_argument("workflow", choices=["all", *WORKFLOWS])
    bench.add_argument("--repeats", type=int, default=5)
    bench.add_argument("--manual-seconds", type=float, help="같은 업무에서 직접 측정한 수동 작업 시간")
    bench.add_argument("--manual-missed", type=int, help="정답표 기준 수동 작업 누락 건수")
    bench.add_argument("--record", type=Path, help="JSON 측정 결과 경로")
    args = parser.parse_args(argv)
    try:
        if args.command == "review":
            print(review_bundle(args.bundle, args.decision, args.reviewer, args.comment))
        elif args.command == "benchmark":
            if args.workflow == "all" and args.manual_missed is not None:
                raise InputError("수동 누락 건수는 단일 업무에서 기록해 주세요.")
            benchmark(args)
        else:
            if args.workflow == "all" and args.inputs is not None:
                raise InputError("--inputs는 단일 업무에서 사용할 수 있습니다.")
            if args.as_of and args.workflow not in {"all", "operations"}:
                raise InputError("--as-of는 운용보고 기준일입니다.")
            workflows = list(WORKFLOWS) if args.workflow == "all" else [args.workflow]
            failures = False
            for workflow in workflows:
                try:
                    result, output = execute(workflow, args.inputs, args.output_dir, args.llm, args.as_of)
                    counts = Counter(issue.severity for issue in result.issues)
                    status = "BLOCKED" if counts["BLOCKER"] else "PENDING_REVIEW"
                    print(f"{workflow} {status} (BLOCKER {counts['BLOCKER']}, WARNING {counts['WARNING']})")
                    print(output.resolve())
                except (ValueError, OSError) as exc:
                    print(f"{workflow}: {exc}", file=sys.stderr)
                    failures = True
            return int(failures)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0
