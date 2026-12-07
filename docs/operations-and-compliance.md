# 운용지원·자금·회계·컴플라이언스

## 기존 시스템과 연동

펀드 회계 시스템이나 위탁 사무관리회사의 확정 원장·NAV를 기준으로 삼습니다. 운용사의 자동화는 OMS의 주문·체결, 수탁사의 결제·잔고, 판매사의 설정·환매, 내부 ERP의 승인·전표 사이에서 자료를 모으고 서로 대조하는 데 적용할 수 있습니다. 국내 일반사무관리회사도 펀드회계 시스템에서 평가, NAV 산출, 수량·원장 대사와 외부 데이터 연동을 제공하는 사례가 있습니다. [한국펀드파트너스 펀드회계 시스템](https://www.korfp.com/system_01)

| 업무 | 입력 | 자동화 결과 |
| --- | --- | --- |
| 펀드 자금 | 수탁 현금, 미결제 매매, 설정·환매, 배당·이자, 보수·세금 지급 예정 | 결제일별 입출금·예상 현금, 잔액 대사, 현금 부족 경고 |
| 펀드 회계 | 회계시스템 마감 원장·보유자산 평가액·확정 NAV, 미수·미지급·발생비용 | 확정 NAV와 보조 검산 대조, 평가·비용 누락 후보, 마감 검토표 |
| 운용사 자체 회계 | 비용전표, 계좌 명세, 청구서, ERP의 지급·승인 기록 | 중복 청구 후보, 비용·지급 전표 초안, 승인 후 결과와 계좌 명세 대사 |
| 운용보고 | 확정 NAV·수익률·보유 비중·거래·보수, 투자자별 양식 | 내부 일간·월간 운용보고 초안, 투자자별 보고서의 숫자와 문장 초안 |

첫 연동은 기존 시스템이 정식으로 제공하는 CSV·Excel 내보내기나 읽기 전용 인터페이스로 시작할 수 있습니다. 파일 기준일·펀드 코드·통화를 일치시킨 뒤, 매매일과 실제 결제일을 구분하여 결제 계획을 검증합니다. 차이가 있는 건은 원천 내역을 확인하고 수정본으로 다시 실행합니다. 전표 확정, 지급, 투자자 교부·감독보고 제출은 담당자의 승인 흐름을 거칩니다. 실제 연동 범위는 회사가 사용하는 시스템과 수탁·사무관리 계약에 따라 달라집니다.

## AssetFlow AX 시연

**운용보고·자금일보**를 실행한 뒤 **자금일보**의 수탁 잔고 대사와 결제일별 현금 예상을 확인합니다. MAND01은 12월 3일 장부 현금 120,000원과 수탁 잔고 119,000원 사이에 1,000원 차이가 있습니다. 12월 4일 환매 예정 80,000원을 반영하면 예상 현금은 39,000원이고, 내부 보유 하한 50,000원 대비 11,000원 부족합니다. **운용보고서 → 회계 NAV 대사**에는 현금·증권 평가액·미수금·기타 자산에서 미지급금·미지급 비용을 뺀 값과 회계 확정 NAV가 나옵니다.

| 추가 입력 | 필수 열 |
| --- | --- |
| [수탁 잔고](../samples/operations/cash_positions.csv) | `date,account_id,custodian_cash_krw,minimum_cash_krw` |
| [예정 입출금](../samples/operations/cash_schedule.csv) | `date,value_date,account_id,cash_event_id,category,amount_krw` |
| [회계 마감 명세](../samples/operations/accounting_balances.csv) | `date,account_id,official_nav_krw,receivables_krw,other_assets_krw,payables_krw,accrued_expenses_krw` |

수탁 잔고와 예정 입출금은 함께 사용합니다. 예정 입출금에는 수탁 잔고에 아직 반영되지 않은 항목을 넣습니다. `date`는 예정 내역을 파악한 날, `value_date`는 결제·입출금 예정일입니다. 기준일 이후에 파악했거나 기준일까지 결제 예정이던 건은 향후 현금 예상에 포함되지 않습니다. 유입은 양수, 유출은 음수입니다. 예시는 원화 단일 통화입니다.

### 펀드회계와 ERP 보수 대사

**운용보고·자금일보 → 펀드회계·ERP 파일 대사**를 펼칩니다. 세 파일을 넣고 **파일 가져와 검토**를 누르면 **보수 대사**와 원천 전표가 나옵니다. 화면에서 각 CSV 예시를 내려받을 수 있습니다. 업로드는 표준 헤더가 있는 UTF-8 CSV 또는 Excel 첫 시트를 사용합니다. 아래 예시는 두 시스템의 펀드 코드가 서로 다른 경우입니다.

| 파일 | 필수 열 |
| --- | --- |
| [펀드 코드 연결표](../samples/operations/fee_funds.csv) | `fund_id,fund_name,accounting_fund_code,erp_fund_code` |
| [펀드회계 미지급 명세](../samples/operations/fund_fee_ledger.csv) | `fund_entry_id,source_fund_code,period_end,fee_type,settlement_ref,amount_krw` |
| [회사 ERP 미수 명세](../samples/operations/erp_fee_ledger.csv) | `erp_entry_id,source_fund_code,period_end,fee_type,settlement_ref,amount_krw` |

두 명세에는 같은 기간 말일, 공통 정산번호, 같은 세금 기준의 원화 금액을 입력합니다. 보수 종류는 `MANAGEMENT`(운용보수), `PERFORMANCE`(성과보수) 중 선택합니다. 전표 ID는 명세 안에서 고유해야 하며, 같은 정산에 속한 여러 전표는 합산합니다. 예시에서 펀드회계 전표 두 건은 ERP 미수 12,500,000원 한 건과 일치합니다. 다른 정산은 50,000원 차이가 나고, 성과보수 정산 한 건은 ERP에 대응 원천이 없습니다.

실제 사무관리회사와 ERP의 조회 연동에는 계약상 제공 항목, 데이터 명세, 인증과 권한이 필요합니다. 두 시스템이 제공한 자료를 위 열로 매핑하면 같은 대사 계산을 사용할 수 있습니다. 시연 산출물로 담당자가 정산을 검토하고 시스템별 원천 전표를 확인합니다.

### 의무 공시 초안과 일정

**컴플라이언스 검증 → 의무 공시 자료 검토**에서 공시 대상 펀드와 사건·제출 이력 파일을 올립니다. **공시 일정·상태**는 법정 기준, 내부 관리일, 완료 일자와 접수 근거를 표시합니다. **공시 원고**에는 작성에 필요한 정보가 있는 미공시 사건의 검토용 문장이 나옵니다. 회사에서 공시하거나 제출한 뒤 공시 주소 또는 접수번호와 일자를 원천 파일에 기록해 다시 올릴 수 있습니다.

| 파일 | 필수 열 |
| --- | --- |
| [공시 대상 펀드](../samples/compliance/disclosure_funds.csv) | `fund_id,fund_name,fund_type`. 공모 투자신탁은 `PUBLIC_TRUST`로 입력합니다. |
| [공시 사건·제출 이력](../samples/compliance/disclosure_events.csv) | `event_id,fund_id,event_type,event_on,subject,detail,manager_history,writeoff_rate,internal_due_on,filed_on,filing_ref` |

- 수시공시는 `MANAGER_CHANGE`, `REDEMPTION_DELAY`, `REDEMPTION_RESUME`, `IMPAIRED_ASSET`, `HOLDERS_RESOLUTION`을 지원합니다. 사건이 발생한 날을 입력합니다. 운용인력 변경에는 성명, 변경 내용, 최근 3년 경력의 펀드명·규모·수익률을 입력합니다. 환매 연기·재개에는 사유, 부실자산에는 자산명·명세·상각률, 총회 결의에는 결의 내용을 입력합니다. 미완료 수시공시는 **즉시 검토**로 표시합니다. [자본시장법 제89조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1034140147) · [시행령 제93조](https://law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lspttninfSeq=62093)
- `QUARTERLY_REPORT`는 감독당국·협회에 제출하는 집합투자재산 분기 영업보고입니다. `event_on`에 분기 말일을 넣습니다. 업로드 화면에서 **분기 보고 일정 추가**를 선택하면, 올린 펀드 목록 중 해당 분기의 보고 이력이 없는 펀드에 검토 행을 자동으로 만듭니다. 펀드 목록에는 해당 분기 적용 대상을 넣습니다. `internal_due_on`에는 회사가 확정한 관리일을 입력합니다. 관리일 경과 표시와 법정 기준을 각각 확인할 수 있습니다. [자본시장법 제90조](https://law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1032342539)

공시 원고와 보고 체크 항목은 담당자 검토 후 회사 공식 채널에서 사용합니다. 점검 기준일을 비워 두면 한국 날짜를 적용합니다.

### 기존 감독보고 데이터 검증

**컴플라이언스 검증**을 실행하면 **검증표**에 기준일·양식 버전·내부 관리 기한, 전기 승인본 비교, 오류와 원천 행이 표시됩니다. MAND01은 기준일이 달라 차단되고, REG001은 전기 대비 NAV가 21.95% 증가해 설명이 필요한 경고로 표시됩니다. **보고 양식** 탭은 결과를 담는 시연용 Excel입니다. 금융당국 제출용 실제 서식은 회사에서 확인한 보고서 종류와 버전에 맞춰 연결합니다.

| 추가 입력 | 작성 기준 |
| --- | --- |
| [보고 설정](../samples/compliance/filing_config.json) | 보고서명, 양식 버전, 당기·전기 기준일, 회사가 입력한 관리 기한, 전기 대비 NAV 변화 경보 기준 |
| [당기 원천 잔고](../samples/compliance/source_balances.csv) | 기존 열에 `as_of`를 추가해 각 행의 기준일을 기록 |
| [전기 승인 수치](../samples/compliance/prior_report.csv) | `report_code,as_of,reported_nav_krw` |

```powershell
.\.venv\Scripts\python.exe -m assetflow run operations --inputs samples/operations
.\.venv\Scripts\python.exe -m assetflow run compliance --inputs samples/compliance
```

## 국내 자산운용사 컴플라이언스 업무

2026년 12월 7일 기준 공개 법령에서 확인한 예시입니다. 실제 적용 보고는 회사의 인가·등록 업무, 펀드 유형, 집합투자규약 및 계약에 따라 확인합니다.

| 업무 | 실무 예시와 근거 |
| --- | --- |
| 운용사 자체 업무보고 | 회사 재무, 영업, 운용 규모 등 회사 단위 업무보고와 공시를 관리합니다. [자본시장법 제33조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1032560461) · [금융투자협회 공시 안내](https://dis.kofia.or.kr/doc/dis_manual.pdf#page=10) |
| 펀드 영업·결산 | 적용 대상 펀드의 설정 현황, 운용 현황, 기준가격, 매매회전율·위탁매매 수수료 등을 집계하고 결산 시 관련 서류를 준비합니다. [자본시장법 제90조](https://law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1032342539) · [시행령 제94조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1032864807) |
| 투자자 보고 | 적용 대상 펀드의 자산운용보고서는 신탁업자 확인을 거쳐 투자자에게 교부합니다. 일반투자자와 체결한 일임계약에는 투자일임보고서가 적용됩니다. [자본시장법 제88조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1034140073) · [제99조](https://law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1034140577) |
| 수시 보고·공시 | 적용 대상에 해당하는 운용인력 변경, 환매 연기·재개, 일반 사모펀드 설정·설립·변경 등이 발생하면 사건과 기한을 관리합니다. 일반 사모집합투자업에는 파생상품 위험평가액·담보·차입 등 분기말 기준 보고도 있습니다. [자본시장법 제89조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1034140147) · [제249조의6](https://law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1030939459) · [제249조의7](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1033324695) |
| 일상 운용 점검 | 주문 전·후로 적용 법령과 펀드별 규약·일임 가이드라인에 따른 투자 한도, 제한 자산, 이해관계인 거래 등을 확인합니다. 규칙의 적용 대상·근거·시행일과 예외 검토 이력을 관리합니다. [자본시장법 제81조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1032434503) · [제84조](https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1030946789) |
| 내부통제·검사 대응 | 제출 수치의 원천과 규칙 버전, 작성·승인 이력, 제출본·접수증, 위반 및 시정 이력을 관리합니다. [금융사지배구조법 제24·25조](https://www.law.go.kr/lsLinkCommonInfo.do?lsJoLnkSeq=1010081843) · [자본시장법 제60조](https://www.law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1033685373) · [제419조](https://www.law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1032434951) |

채용 공고의 문구에서 명시된 구현 범위는 **감독당국 보고 데이터 작성과 검증**입니다. 보고 수치 계산과 승인 차단은 Python 규칙으로 처리하고, LLM은 검증 결과나 운용보고 문장의 초안을 작성하는 데 활용할 수 있습니다.
