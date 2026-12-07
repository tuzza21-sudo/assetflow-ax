# AssetFlow AX

운용사 면접에서 시연할 수 있는 Python 자산운용 업무 자동화 포트폴리오입니다. 네 업무는 각각 실행할 수 있고, 한 명령으로 전체 샘플을 재현할 수 있습니다. pandas로 파일을 읽고 계산하고, openpyxl로 엑셀을 작성합니다. 샘플의 종목, 계좌, 체결 및 보고 양식은 모두 가상입니다.

## 바로 실행

저장소 루트에서 Python 3.13과 PowerShell로 실행합니다. 기본 실행은 로컬에서 처리되며 API 키가 필요 없습니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m assetflow run all
```

각 결과는 `outputs/<업무>/<실행 ID>/`에 생성됩니다. Excel의 첫 시트 `검토표`에서 상태와 건수를, `review.json`에서 검증 상세와 파일 체크섬을 확인합니다. 아래 링크로 샘플 결과를 바로 열 수 있습니다.

| 업무 | 처리 흐름 | 시연 결과 |
| --- | --- | --- |
| `rebalance` | 가격·보유·목표 비중 → 계좌별 주문 → 증권사 이메일 초안 → 체결 대조 | 주문 4건과 체결 5건. 부분 체결 1건과 한도 가격 위반 1건. [주문지](demo/rebalance/20261207T032022258170Z-67d217197f19/broker_orders_draft.xlsx) · [대조표](demo/rebalance/20261207T032022258170Z-67d217197f19/fill_reconciliation.xlsx) · [이메일 초안](demo/rebalance/20261207T032022258170Z-67d217197f19/broker_email_draft.txt) |
| `ipo` | 수요예측·배정 결과 → 계좌별 비중·한도 배분 → OMS 매도 초안 | 25주 전량 배분, 매도 제한 3주 제외, OMS 초안 5건. [배분표](demo/ipo/20261207T032022426156Z-7fb1984aaae1/ipo_allocation.xlsx) · [OMS 초안](demo/ipo/20261207T032022426156Z-7fb1984aaae1/oms_sell_draft.xlsx) · [이메일 초안](demo/ipo/20261207T032022426156Z-7fb1984aaae1/ipo_email_draft.txt) |
| `operations` | NAV·거래·외부 입출금 → 일간·월간 수익률 및 비중 → 자금일보와 원장 대조 | 2개 계좌의 보고서 생성. 거래 참조 금액과 마감 현금 대사 차이 검출. [운용보고](demo/operations/20261207T032022554360Z-7dbd83ffe201/operations_report.xlsx) · [자금일보](demo/operations/20261207T032022554360Z-7dbd83ffe201/daily_cash_report.xlsx) · [보고 문장](demo/operations/20261207T032022554360Z-7dbd83ffe201/portfolio_commentary_draft.txt) |
| `compliance` | 원천 잔고·계좌 기준정보 → 가상 보고 양식 매핑 → 필수값·범위·정합성 검증 | 원천 4행 변환. 누락, 범위 초과, NAV 합계 불일치, 미등록 계좌 각 1건. [보고 초안](demo/compliance/20261207T032022696702Z-8609aaa51a0f/regulatory_report_draft.xlsx) · [검증표](demo/compliance/20261207T032022696702Z-8609aaa51a0f/validation_report.xlsx) · [수정 안내](demo/compliance/20261207T032022696702Z-8609aaa51a0f/validation_commentary_draft.txt) |

### 입력과 계산 기준

업무별 스크립트는 [assetflow/workflows](assetflow/workflows/)에 있습니다. [samples](samples/)의 업무별 폴더에 파일명과 열 이름 예제가 있습니다. 표 입력은 같은 이름의 UTF-8 CSV 또는 첫 시트가 데이터인 XLSX 중 하나를 사용합니다. 계좌·종목 코드는 텍스트, 가격과 금액은 원화 정수, 날짜는 `YYYY-MM-DD`로 입력합니다. 업무별 파일을 복제해 구성하고 `--inputs`로 지정할 수 있습니다.

```powershell
.\.venv\Scripts\python.exe -m assetflow run operations --inputs samples/operations --as-of 2026-12-03
```

- **리밸런싱.** 순자산은 평가금액과 현금의 합입니다. 목표 수량은 정수 주로 내림하고, 매도 후 가용 현금과 최소 보유 현금을 반영해 매수를 조정합니다. 시연 주문 ID는 계좌와 종목의 정렬 순서로 부여합니다. 체결 대조는 동일 실행의 주문 ID·계좌·종목·방향을 확인하며 분할 체결을 수량과 가중평균 가격으로 합산합니다. 개별 체결가도 확인합니다. 수수료, 세금, 결제 시차는 시연 모형에서 생략했습니다.
- **IPO.** 수요예측과 최종 배정은 파일에서 취합합니다. 비중이 0인 계좌는 배분에서 제외하고, 한도에 도달한 계좌의 잔여 수량을 다시 배분합니다. 최대 잔여 방식으로 정수 주를 배분하며 동률이면 계좌 코드 순서를 적용합니다. `sell_cap_qty`를 적용한 뒤 범용 OMS 검토 양식을 생성합니다.
- **운용보고와 자금일보.** 일간 수익률은 `(당일 NAV − 당일 외부 순입출금) ÷ 직전 NAV − 1`입니다. 외부 현금흐름은 일말 발생으로 가정합니다. 월간 수익률은 전월 마지막 관측일부터 일간 수익률을 연결합니다. 자금일보는 [별도 계산 모듈](assetflow/workflows/cash.py)에서 마감 현금과 거래·입출금 원천을 각각 대사합니다.
- **컴플라이언스.** 샘플에 포함된 가상 Excel 양식에 원천 필드를 매핑합니다. 검증 규칙은 누락·중복·미등록 계좌, 가상 익스포저 범위 0~200%, `NAV = 현금 + 증권`입니다. 검증표는 원천 행 번호와 조치 항목을 표시합니다.

## 담당자 검토

`BLOCKED`는 차단 항목이 있는 상태입니다. 원천을 정정한 뒤 새 산출물을 생성합니다. `PENDING_REVIEW`는 담당자가 확인할 수 있는 상태이며 경고를 포함할 수 있습니다. 리뷰 명령은 버전별 체크섬을 확인하고 기존 결정을 보존합니다. 승인 또는 기각은 `review_decision.json` 한 건으로 기록됩니다.

```powershell
$assetflowIpo = Get-ChildItem -Directory .\outputs\ipo | Sort-Object Name -Descending | Select-Object -First 1
.\.venv\Scripts\python.exe -m assetflow review $assetflowIpo.FullName approve --reviewer "운용 담당자" --comment "배분 합계 확인, 매도 제한 3주 제외 확인"
```

검토 기능은 로컬 승인 이력 시연용입니다. 검토자 이름은 직접 입력합니다. 외부 주문 발송, OMS 등록, 감독보고 제출, 지출에 해당하는 단계는 산출물과 검토 기록까지만 구현했습니다.

## 업무 효과 측정

Windows, Python 3.13에서 같은 샘플로 업무별 5회 실행했습니다. 아래 중앙값은 파일 읽기·계산·검증·Excel 및 텍스트 저장을 포함한 프로세스 내부 시간입니다. Python 시작, Claude 응답, 담당자 검토 시간은 별도입니다. [실측 원본](benchmarks/results.json) · [표본 정답표](samples/benchmark_expected.json)

| 업무 | 수동 Before | 자동 After 중앙값 | 표본 검출 | 검출 누락 |
| --- | --- | ---: | ---: | ---: |
| 리밸런싱 | 미측정 | 0.098초 | 2/2건 | 0건 |
| 공모주 | 미측정 | 0.086초 | 1/1건 | 0건 |
| 운용보고·자금 | 미측정 | 0.166초 | 2/2건 | 0건 |
| 컴플라이언스 | 미측정 | 0.072초 | 4/4건 | 0건 |

수동 Before는 원본 파일을 여는 순간부터 아래의 산출물을 저장할 때까지 잽니다. 정답표를 보지 않고 검토 목록을 작성한 뒤 코드·대상별로 누락을 셉니다. 같은 업무에서 적어도 3회 반복해 중앙값을 기록합니다. 절감 시간·절감률과 검증 누락 감소는 수동 실측을 입력하면 계산됩니다.

| 업무 | 수동 측정 완료 기준 |
| --- | --- |
| 리밸런싱 | 비중과 현금 계산, 주문지, 증권사 메일, 체결 대조표 저장 |
| 공모주 | 수요예측·배정 취합, 한도 배분, 매도 초안, 확인 메일 저장 |
| 운용보고·자금 | 일간·월간 보고서 및 자금일보 작성, 거래 및 현금 대조 결과 저장 |
| 컴플라이언스 | 가상 양식에 항목 매핑, 규칙 검증과 오류 수정 안내 저장 |

```powershell
.\.venv\Scripts\python.exe -m assetflow benchmark all --repeats 5
$assetflowBefore = Read-Host "직접 측정한 수동 중앙값(초)"
$assetflowMissed = Read-Host "직접 점검한 검출 누락 건수"
.\.venv\Scripts\python.exe -m assetflow benchmark rebalance --manual-seconds $assetflowBefore --manual-missed $assetflowMissed --record outputs/benchmark-rebalance.json
```

## Claude API와 Claude Code

추가 패키지를 설치하고 가상환경을 활성화한 상태에서 Claude Code를 시작합니다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-agent.txt
. .\.venv\Scripts\Activate.ps1
claude
```

Claude Code의 프로젝트 접근과 `assetflow` MCP 연결을 확인한 뒤 프롬프트에 `/assetflow-demo ipo`를 입력합니다. [프로젝트 스킬](.claude/skills/assetflow-demo/SKILL.md)이 MCP로 샘플 파일을 조회하고 Python 계산을 실행한 다음, 다시 MCP에서 검토 상태와 검증 항목을 가져와 설명합니다. MCP 서버는 로컬 stdio로 연결되며, 시연용 파일 목록과 요약만 조회합니다. [Skills 문서](https://code.claude.com/docs/en/skills) · [Claude Code MCP 문서](https://code.claude.com/docs/en/mcp)

Claude API 문장 생성은 CLI의 선택 옵션입니다. 현재 세션에 `ANTHROPIC_API_KEY`와 사용할 모델 ID인 `ASSETFLOW_CLAUDE_MODEL`을 설정해 실행합니다. API에는 업무별 건수·수량과 검증 유형 집계만 전달됩니다. 생성 문장은 계산 결과가 들어 있는 기본 초안에 검토용으로 덧붙입니다. [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python)

```powershell
python -m assetflow run compliance --llm claude
```

로컬 검증에서 MCP 클라이언트로 서버에 연결해 입력 파일과 검토 요약을 조회했습니다. Claude Code도 프로젝트 스킬을 인식했습니다. 이 환경의 Claude Code 조직 계정은 구독 접근을 차단하고 있어 Claude의 실제 모델 응답은 별도 자격 증명으로 확인해야 합니다.

## 면접 시연과 2~3시간 실습

1. **1분.** IPO 샘플에서 25주가 어떻게 배분되고 3주가 왜 매도 초안에서 제외되는지 보여줍니다.
2. **2분.** 리밸런싱의 부분 체결과 한도 위반, 자금일보의 원천 대사와 마감 차이를 검토표에서 설명합니다.
3. **1분.** 컴플라이언스의 오류 행과 수정 방법을 확인하고, 수정 원천으로 다시 실행하는 흐름을 설명합니다.
4. **사전과제 연습.** 20분 동안 새 입력의 열, 예외, 검토 기준을 정리합니다. 60~90분 동안 한 업무에서 입력·계산·Excel 저장을 재현합니다. 30분 동안 정상 및 예외 사례를 대사하고, 남은 시간에 측정 결과와 가정을 README에 적습니다. 리밸런싱의 체결가를 한도 이내로 수정해 검토 차단이 풀리는 과정을 연습할 수 있습니다.

핵심 회귀 검증은 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`로 실행합니다.
