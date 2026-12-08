# AssetFlow AX

AssetFlow AX는 자산운용사의 주문·공모주·자금·회계·공시 업무를 자동화하는 Python 프로젝트입니다. 네 업무는 각각 실행할 수 있고, 한 명령으로 전체 샘플을 재현할 수 있습니다. 상품 코드와 일부 과거 시세는 공개 자료를 사용하며, 운용 장부·계좌·체결·회계 및 보고 데이터는 시연용입니다. [핵심 기능과 실행 흐름](docs/PROJECT_SUMMARY.md)

## 시연 화면

1,000억 원 멀티에셋 ETF 모의 펀드의 체결 대조 화면입니다. KOFR ETF 주문 9,039주 중 4,389주가 체결됐고, 잔량 4,650주와 체결금액 485,577,015원을 대조표에서 확인할 수 있습니다.

[![리밸런싱 체결 대조 대시보드](docs/screenshots/rebalance.png)](docs/screenshots/rebalance.png)

[공모주 계좌별 배분 화면](docs/screenshots/ipo.png) · [펀드회계·ERP 보수 대사 화면](docs/screenshots/erp.png) · [의무 공시 관리 화면](docs/screenshots/disclosures.png)

## 브라우저에서 실행

저장소를 내려받아 Python 환경을 준비한 뒤 Windows에서 [start_dashboard.cmd](start_dashboard.cmd)를 더블클릭합니다. 실행한 PC의 [로컬 대시보드](http://127.0.0.1:8765/)에서 주문 생성, 업로드, 결과 대조를 직접 시험할 수 있습니다. [가상환경 설정](#터미널에서-실행)

- **전체 샘플 실행**으로 네 업무를 돌리거나, 원하는 업무를 선택하고 **이 업무 실행**을 누릅니다.
- 리밸런싱에서는 **주문 생성**으로 원주문 배치를 만들고, **증권사 체결 회신**에서 받은 CSV/XLSX를 올립니다. 대조표에서 원주문 수량, 분할 체결 합계, 미체결 잔량, 체결금액을 확인합니다. **증권사 양식 설정**에서 회신 파일의 열 이름, 시트, 헤더 행을 지정할 수 있습니다. **모의 회신 내려받기**로 시연할 수 있습니다. [리밸런싱 계산과 1,000억 원 펀드 예시](docs/PROJECT_SUMMARY.md#리밸런싱-자동화) · [회신 파일 양식](samples/rebalance_passive/README.md#증권사-회신-가져오기)
- **실행 이력**에서 앞서 저장한 결과를 고릅니다. 엑셀 표와 이메일 초안, 차단·경고 사유를 화면에서 보고 원본을 내려받을 수 있습니다.
- **운용보고·자금일보 → 펀드회계·ERP 파일 대사**와 **컴플라이언스 검증 → 의무 공시 자료 검토**에서 실제 형식에 맞춘 CSV·Excel 파일을 올릴 수 있습니다. 각 입력 옆에 CSV 예시가 있습니다. [입력 열과 국내 의무 공시 범위](docs/operations-and-compliance.md)
- 브라우저에서 실행한 결과는 터미널에서 실행한 결과와 같은 `outputs/`에 저장됩니다. 새로 복제한 저장소에서는 함께 제공하는 `demo/` 결과를 바로 볼 수 있습니다.

터미널에서 서버를 시작하려면 `.\.venv\Scripts\python.exe -m assetflow web`을 실행합니다.

### Playwright 브라우저 자동화

[리밸런싱 브라우저 테스트](tests/browser/test_rebalance_playwright.py)는 담당자가 화면에서 하는 **원주문 생성 → 모의 증권사 회신 다운로드 → 회신 파일 업로드 → 체결 대조**를 브라우저로 직접 재현합니다. 다운로드 파일과 화면 결과를 함께 확인하므로, 화면이나 파일 업로드 기능을 바꾼 뒤에도 같은 업무를 자동으로 다시 점검할 수 있습니다. [사용 흐름과 검증 수치](docs/PROJECT_SUMMARY.md#playwright로-확인하는-브라우저-사용-흐름)

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-browser.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m unittest discover -s tests/browser -v
```

이미 설치된 Microsoft Edge로 실행할 때는 첫 번째 명령으로 Python 의존성을 설치한 뒤 `$env:ASSETFLOW_BROWSER_CHANNEL = 'msedge'`를 설정하고 테스트를 실행합니다.

### 여러 펀드를 등록하고 실행하기

대시보드의 **[펀드 관리](http://127.0.0.1:8765/funds)**에서 코드·이름·순자산·현금·공모주 배분 및 매도 한도를 입력하고 **펀드 저장**을 누릅니다. 순자산과 현금은 억 원, 공모주 한도는 주 단위입니다. 보유·최소 현금을 생략하면 시연 설정으로 순자산의 1%와 최대 0.5%를 사용합니다. 등록 정보는 이 PC의 `private/funds.json`에 저장합니다.

- **펀드별 리밸런싱**에서 펀드를 여러 개 선택하면 펀드마다 별도 원주문 배치가 생성됩니다. **포트폴리오 편집**에서 종목 추가·변경·제외, 목표 비중과 입력 시세를 펀드별로 저장합니다. 제외 종목의 목표는 0%이며 보유량이 있으면 매도 대상입니다. 기본 시연은 미국 주식·국내 국채·금·원화 단기금리 ETF 네 종목과 2025년 6월 말 시세를 사용합니다. [기본 포트폴리오와 상관계수 산출 기준](samples/rebalance_etf/README.md)
- **공모주 계좌별 배분**에서 발행사·공모가·운용사 총배정 수량·매도 한도 가격을 입력합니다. 선택 펀드의 순자산 비율과 계좌별 배분 한도를 적용한 뒤, 매도 한도에 맞춘 OMS 초안을 만듭니다. 예시 1,000억 원·600억 원 펀드에 1,000주를 배정하면 625주·375주가 배분됩니다.
- **최근 산출물**에서 원주문, 증권사 회신 대조, 공모주 배분표를 다시 엽니다.

펀드별 리밸런싱 화면에서 **현재 보유 내역**과 **목표 포트폴리오**를 업로드한 뒤 **두 파일로 주문 생성**을 누릅니다. 입력은 UTF-8 CSV 또는 XLSX의 첫 시트입니다. **[파일 작성 안내](http://127.0.0.1:8765/funds/templates)**에는 빈 양식, 필드 설명, 작성 예시가 있습니다. 계좌·종목 코드는 문자로 저장하고, 사용자 종목은 대상 펀드의 포트폴리오에 먼저 저장합니다. **파일 없이 시연**은 저장한 목표 비중과 모의 보유 장부를 사용합니다.

| 파일 | 필수 열 |
| --- | --- |
| 거래 대상 매입 장부 | `account_id,lot_id,symbol,lot_date,remaining_qty,unit_cost` |
| 펀드별 목표 비중 | `account_id,symbol,old_target_weight,target_weight,reason` |

여러 등록 펀드의 자료를 한 파일로 첨부할 수 있습니다. 이번 실행에서 선택한 펀드의 행만 사용합니다. 매입 장부에는 보유 중인 수량을 기록합니다. 목표 비중 파일에는 대상 펀드마다 저장된 종목을 모두 유지하고, 제외 종목의 목표는 0%로 입력합니다. Excel에서는 `1.2%`, CSV에서는 `0.012`를 입력합니다. 매입 장부를 직접 첨부하면 기준일 평가금액과 보유 현금의 합계를 등록 순자산과 대조합니다. 목표 비중 파일은 이번 주문 생성에 적용됩니다.

## 터미널에서 실행

저장소 루트에서 Python 3.13과 PowerShell로 실행합니다. 기본 실행은 로컬에서 처리되며 API 키가 필요 없습니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m assetflow run all
```

각 결과는 `outputs/<업무>/<실행 ID>/`에 생성됩니다. Excel의 첫 시트 `검토표`에서 상태와 건수를, `review.json`에서 검증 상세와 파일 체크섬을 확인합니다. 아래 링크로 샘플 결과를 바로 열 수 있습니다.

| 업무 | 처리 흐름 | 시연 결과 |
| --- | --- | --- |
| `rebalance` | 1,000억 원 멀티에셋 ETF 모의 펀드 → 월말 원주문 → 증권사 회신 → 체결·결제 대조 | ETF 4종목 주문, 모의 체결 4행, 미체결 잔량 1건. [사례 및 입력](samples/rebalance_etf/README.md) · [원주문·상관계수](demo/rebalance/20261207T134729837301Z-e4c748d88624/broker_orders_draft.xlsx) · [체결 대조](demo/rebalance/20261207T134730016466Z-852a8643e7f4/fill_reconciliation.xlsx) |
| `ipo` | 수요예측·배정 결과 → 계좌별 비중·한도 배분 → OMS 매도 초안 | 서울보증보험 `031210`, 달바글로벌 `483650`의 단축코드를 사용합니다. 시연 배정 25주 중 매도 제한 3주를 제외하고 초안 5건을 생성합니다. [배분표](demo/ipo/20261207T074114619817Z-66f6f2b798b1/ipo_allocation.xlsx) · [OMS 초안](demo/ipo/20261207T074114619817Z-66f6f2b798b1/oms_sell_draft.xlsx) |
| `operations` | 운용보고·자금일보, 결제일별 현금 예상, 펀드회계와 ERP 보수 대사 | 모의 원장 간 보수 금액 차이와 전표 누락 검출. [운용보고](demo/operations/20261207T125242334922Z-7486d5b1d69d/operations_report.xlsx) · [자금일보](demo/operations/20261207T125242334922Z-7486d5b1d69d/daily_cash_report.xlsx) · [펀드회계·ERP 보수 대사](demo/operations/20261207T125242334922Z-7486d5b1d69d/erp_fee_reconciliation.xlsx) |
| `compliance` | 의무 공시 일정·원고·진행 상태, 감독보고 양식 매핑과 원천 검증 | 미공시 수시 사건 두 건, 한 건의 공시 필수정보 누락 및 분기 영업보고 관리일 경과를 검출. [의무 공시 관리](demo/compliance/20261207T125241671877Z-ace4e4e2d6e5/mandatory_disclosures.xlsx) · [보고 초안](demo/compliance/20261207T125241671877Z-ace4e4e2d6e5/regulatory_report_draft.xlsx) · [검증표](demo/compliance/20261207T125241671877Z-ace4e4e2d6e5/validation_report.xlsx) |

### 입력과 계산 기준

업무별 스크립트는 [assetflow/workflows](assetflow/workflows/)에 있습니다. [samples](samples/)의 업무별 폴더에 파일명과 열 이름 예제가 있습니다. 표 입력은 같은 이름의 UTF-8 CSV 또는 첫 시트가 데이터인 XLSX 중 하나를 사용합니다. 계좌·종목 코드는 텍스트, 가격과 금액은 원화 정수, 날짜는 `YYYY-MM-DD`로 입력합니다. 업무별 파일을 복제해 구성하고 `--inputs`로 지정할 수 있습니다.

```powershell
.\.venv\Scripts\python.exe -m assetflow run operations --inputs samples/operations --as-of 2026-12-03
```

- **리밸런싱.** 기본값은 [2025년 6월 말 1,000억 원 멀티에셋 ETF 시연](samples/rebalance_etf/README.md)입니다. 전일 원종가로 저장한 주문에 별도 체결 회신을 연결합니다. 주문지에는 종목코드, 자산군, 매입단가, 목표 대비 비중 편차가 표시됩니다. [KOSPI 200 정기변경 시연](samples/rebalance_passive/README.md)은 `run rebalance --inputs samples/rebalance_passive`로 실행할 수 있습니다.
- **IPO.** 수요예측과 최종 배정은 파일에서 취합합니다. 비중이 0인 계좌는 배분에서 제외하고, 한도에 도달한 계좌의 잔여 수량을 다시 배분합니다. 최대 잔여 방식으로 정수 주를 배분하며 동률이면 계좌 코드 순서를 적용합니다. `sell_cap_qty`를 적용한 뒤 범용 OMS 검토 양식을 생성합니다.
- **운용보고와 자금일보.** 일간 수익률은 `(당일 NAV − 당일 외부 순입출금) ÷ 직전 NAV − 1`입니다. 외부 현금흐름은 일말 발생으로 가정합니다. 월간 수익률은 전월 마지막 관측일부터 일간 수익률을 연결합니다. 마감 현금과 거래·입출금 원천을 대사하고, 수탁 잔고와 예정 입출금으로 향후 현금을 예상합니다. [자금 계산 모듈](assetflow/workflows/cash.py)
- **컴플라이언스.** 가상 Excel 양식에 매핑하고, 필수값·중복·미등록 계좌, 시연 익스포저 범위 0~200%, 시연 잔고 합계, 기준일을 확인합니다. 전기 승인 수치 대비 NAV 변동은 별도 경고로 표시됩니다. [컴플라이언스 계산 모듈](assetflow/workflows/compliance.py)

## 담당자 검토

`BLOCKED`는 차단 항목이 있는 상태입니다. 원천을 정정한 뒤 새 산출물을 생성합니다. `PENDING_REVIEW`는 담당자가 확인할 수 있는 상태이며 경고를 포함할 수 있습니다. 리뷰 명령은 버전별 체크섬을 확인하고 기존 결정을 보존합니다. 승인 또는 기각은 `review_decision.json` 한 건으로 기록됩니다.

```powershell
$assetflowIpo = Get-ChildItem -Directory .\outputs\ipo | Sort-Object Name -Descending | Select-Object -First 1
.\.venv\Scripts\python.exe -m assetflow review $assetflowIpo.FullName approve --reviewer "운용 담당자" --comment "배분 합계 확인, 매도 제한 3주 제외 확인"
```

검토 기능은 로컬 승인 이력 시연용입니다. 검토자 이름은 직접 입력합니다. 외부 주문 발송, OMS 등록, 감독보고 제출, 지출에 해당하는 단계는 산출물과 검토 기록까지만 구현했습니다.

## 업무 효과 측정

Windows, Python 3.13에서 같은 샘플로 업무별 5회 실행했습니다. 아래 중앙값은 파일 읽기·계산·검증·Excel 및 텍스트 저장을 포함한 프로세스 내부 시간입니다. 리밸런싱에는 모의 회신 파일에 대한 대조 시간도 포함했습니다. Python 시작, 실제 회신 대기, Claude 응답, 담당자 검토 시간은 별도입니다. [실측 원본](benchmarks/results.json) · [표본 정답표](samples/benchmark_expected.json)

| 업무 | 수동 Before | 자동 After 중앙값 | 표본 검출 | 검출 누락 |
| --- | --- | ---: | ---: | ---: |
| 리밸런싱 | 미측정 | 0.382초 | 1/1건 | 0건 |
| 공모주 | 미측정 | 0.081초 | 1/1건 | 0건 |
| 운용보고·자금 | 미측정 | 0.266초 | 6/6건 | 0건 |
| 컴플라이언스 | 미측정 | 0.158초 | 10/10건 | 0건 |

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

웹 대시보드와 기본 CLI는 Python으로 실행합니다. Claude Code는 프로젝트의 스킬과 로컬 MCP 서버로 같은 업무를 실행하고 결과를 조회할 수 있는 선택 경로입니다.

추가 패키지를 설치하고 가상환경을 활성화한 상태에서 Claude Code를 시작합니다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-agent.txt
. .\.venv\Scripts\Activate.ps1
claude
```

Claude Code에서 `/assetflow-demo ipo`를 입력합니다. [프로젝트 스킬](.claude/skills/assetflow-demo/SKILL.md)이 입력 목록 조회, Python 계산, 검토 결과 읽기 순서를 안내합니다. Claude Code는 [.mcp.json](.mcp.json)에 따라 직접 구현한 [FastMCP 서버](assetflow/mcp_server.py)를 로컬 프로세스로 실행합니다. 서버는 `sample_inputs`와 `review_summary` 두 조회 도구를 제공합니다. [MCP 도구와 공모주 실행 예시](docs/PROJECT_SUMMARY.md#claude-code와-mcp-사용-흐름)

Claude API 문장 생성은 CLI의 선택 옵션입니다. 현재 세션에 `ANTHROPIC_API_KEY`와 사용할 모델 ID인 `ASSETFLOW_CLAUDE_MODEL`을 설정해 실행합니다. API에는 업무별 건수·수량과 검증 유형 집계만 전달됩니다. 생성 문장은 계산 결과가 들어 있는 기본 초안에 검토용으로 덧붙입니다. [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python)

```powershell
python -m assetflow run compliance --llm claude
```

로컬 검증에서 MCP 클라이언트로 서버에 연결해 입력 파일과 검토 요약을 조회했습니다. Claude Code도 프로젝트 스킬을 인식했습니다. 이 환경의 Claude Code 조직 계정은 구독 접근을 차단하고 있어 Claude의 실제 모델 응답은 별도 자격 증명으로 확인해야 합니다.

핵심 회귀 검증은 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`로 실행합니다.
