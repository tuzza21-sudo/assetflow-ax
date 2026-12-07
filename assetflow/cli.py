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


def sample_directory(workflow):
    return ROOT / "samples" / ("rebalance_etf" if workflow == "rebalance" else workflow)


def execute(workflow, input_dir, output, provider="template", as_of=None):
    inputs = Inputs(input_dir if input_dir is not None else sample_directory(workflow))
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
                result, bundle = execute(workflow, None, Path(temp))
                if workflow == "rebalance":
                    from assetflow.workflows.broker_receipt import demo_receipt, reconcile_receipt

                    result, _ = reconcile_receipt(bundle, "broker_reply_demo.csv", demo_receipt(bundle), Path(temp))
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
    receipt = commands.add_parser("reconcile", help="증권사 회신 파일을 원주문과 대조")
    receipt.add_argument("bundle", type=Path, help="체결 회신을 받을 리밸런싱 주문 배치")
    receipt.add_argument("--fills", type=Path, required=True, help="증권사 회신 CSV 또는 XLSX")
    receipt.add_argument("--layout", type=Path, help="증권사 열 연결·시트·헤더 행을 지정하는 JSON")
    receipt.add_argument("--order-links", type=Path, help="증권사 주문번호와 원주문을 연결하는 CSV 또는 XLSX")
    receipt.add_argument("--output-dir", type=Path, default=ROOT / "outputs")
    sample = commands.add_parser("broker-sample", help="해당 주문 배치의 모의 회신 CSV를 생성")
    sample.add_argument("bundle", type=Path)
    sample.add_argument("--output", type=Path, required=True)
    bench = commands.add_parser("benchmark", help="샘플 자동화 소요 시간과 검출 건수 측정")
    bench.add_argument("workflow", choices=["all", *WORKFLOWS])
    bench.add_argument("--repeats", type=int, default=5)
    bench.add_argument("--manual-seconds", type=float, help="같은 업무에서 직접 측정한 수동 작업 시간")
    bench.add_argument("--manual-missed", type=int, help="정답표 기준 수동 작업 누락 건수")
    bench.add_argument("--record", type=Path, help="JSON 측정 결과 경로")
    web = commands.add_parser("web", help="브라우저에서 로컬 대시보드 열기")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--no-browser", action="store_true", help="서버만 시작")
    args = parser.parse_args(argv)
    try:
        if args.command == "web":
            from assetflow.dashboard import serve

            if not 0 <= args.port <= 65535:
                raise InputError("--port는 0~65535 범위여야 합니다.")
            serve(args.port, open_browser=not args.no_browser)
        elif args.command == "review":
            print(review_bundle(args.bundle, args.decision, args.reviewer, args.comment))
        elif args.command == "reconcile":
            from assetflow.workflows.broker_format import BrokerFormat, MAX_RECEIPT_BYTES
            from assetflow.workflows.broker_receipt import reconcile_receipt

            for file in (args.fills, args.order_links):
                if file and file.stat().st_size > MAX_RECEIPT_BYTES:
                    raise InputError("회신과 연결표를 각각 4MB 이내로 저장해 주세요.")
            layout = BrokerFormat(**json.loads(args.layout.read_bytes())) if args.layout else None
            links = (args.order_links.name, args.order_links.read_bytes()) if args.order_links else None
            _, bundle = reconcile_receipt(args.bundle, args.fills.name, args.fills.read_bytes(), args.output_dir,
                                          layout=layout, links=links)
            print(bundle.resolve())
        elif args.command == "broker-sample":
            from assetflow.workflows.broker_receipt import demo_receipt

            data = demo_receipt(args.bundle)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("xb") as stream:
                stream.write(data)
            print(args.output.resolve())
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
