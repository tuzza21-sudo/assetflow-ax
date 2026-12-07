---
name: assetflow-demo
description: Run a synthetic asset management workflow and explain its local review evidence through MCP.
disable-model-invocation: true
argument-hint: "[rebalance|ipo|operations|compliance|all]"
---

입력은 `$ARGUMENTS`다. 비어 있으면 `rebalance`로 실행한다. 지원 업무인 `rebalance`, `ipo`, `operations`, `compliance`, `all` 중 하나인지 확인한다. `all`이면 아래 절차를 네 업무에 두루 적용한다.

1. `mcp__assetflow__sample_inputs`로 업무별 입력 파일을 조회한다.
2. 저장소 루트에서 `python -m assetflow run <업무> --output-dir outputs/claude`를 실행한다. 업무 인수는 위 허용 목록에 있는 값만 사용한다.
3. CLI가 출력한 각 폴더의 마지막 경로 구성요소가 실행 ID다. 업무명과 실행 ID를 `mcp__assetflow__review_summary`에 전달한다.
4. 한국어로 산출물 경로와 상태, 위험 항목 코드, 담당자가 확인할 항목을 설명한다. 이 시연에서 승인·기각 기록, 주문 발송, OMS 등록, 보고 제출, 지출은 수행하지 않는다. MCP가 사용 불가능하면 연결 상태를 설명하고 CLI의 `review.json`으로 결과를 확인한다.
