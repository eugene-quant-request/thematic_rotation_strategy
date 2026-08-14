# Quantiwise 자동 다운로드 세팅 가이드

목표: 매주 금요일 17:00 작업스케줄러가 Excel을 자동으로 띄워 Quantiwise 데이터를
받고 → DB 적재 → 리포트 산출까지 한 번에 완료.

## 1. 준비물

| 항목 | 상태 |
|---|---|
| Excel 설치 | 필수 |
| Quantiwise add-in 설치 + 로그인 | 필수 (자동 로그인 켜두기) |
| Python pywin32 | 이미 설치돼 있음 |
| 매크로 .xlsm 파일 | **사용자가 1회 만들기** |

## 2. quantiwise_template.xlsm 만들기 (1회만)

### 2-1. 새 통합문서 시작

1. Excel 새 통합문서 만들기
2. **다른 이름으로 저장** → `../rawdata/quantiwise_template.xlsm`
   (`weekly-theme-report` 와 같은 레벨의 `rawdata` 폴더)
   - 파일 형식은 **Excel 매크로 사용 통합 문서 (.xlsm)** 로 지정

### 2-2. 시트 8개 만들기

다음 이름으로 시트 8개 생성 (순서는 상관없음):
```
종가
거래대금
시가총액
외국인순매수
기관순매수
개인순매수
공매도잔고
KOSPI_KOSDAQ
```

### 2-3. 각 시트에 Quantiwise 함수 입력

`ingest_quantiwise.py` 가 기대하는 **고정 레이아웃**:

| 행 | A열 | B열~ | 비고 |
|---|---|---|---|
| 7 | `Code` | `A000020`, `A000040`, … | 종목코드 (한 행에 종목 나열) |
| 8 | `Name` | `동화약품`, `KR모터스`, … | 종목명 |
| 9 | (Item Code) | (선택) | 빈칸 가능 |
| 10 | (Unit) | (선택) | 빈칸 가능 |
| 13 | `DATE` | (빈칸) | 헤더 |
| 14~ | 날짜 (예: `2025-06-01`) | Quantiwise 함수 | 종목코드별 값 |

예시 — `종가` 시트의 B14 셀:
```
=QW_PRICE(B$7, $A14, "S")
```
(실제 Quantiwise 함수명·인자는 Quantiwise 매뉴얼에서 확인 — 위는 예시)

시트별로 어떤 함수를 써야 하는지:

| 시트 | 데이터 | Quantiwise 함수(예시) |
|---|---|---|
| 종가 | 수정주가 | `QW_PRICE` |
| 거래대금 | 일별 거래대금(십억원) | `QW_VOL_TRD` |
| 시가총액 | 일별 시가총액(십억원) | `QW_MCAP` |
| 외국인순매수 | 외인 순매수(십억원) | `QW_FRGN_NET_BUY` |
| 기관순매수 | 기관 순매수(십억원) | `QW_INSI_NET_BUY` |
| 개인순매수 | 개인 순매수(십억원) | `QW_INDI_NET_BUY` |
| 공매도잔고 | 공매도잔고비율(%) | `QW_SHORT_BAL_RATIO` |
| KOSPI_KOSDAQ | KOSPI/KOSDAQ 지수 종가 | `QW_INDEX_PRICE` |

> ⚠️ Quantiwise 함수명은 버전에 따라 다를 수 있습니다. Excel에서
> `=QW_` 를 입력하면 자동완성으로 사용 가능한 함수 목록이 떠요.
> 작동하는 함수명을 한 셀에서 검증한 뒤 나머지 시트에 동일 패턴으로
> 복사하세요.

### 2-4. 종목 리스트·날짜 범위

- **종목코드 (행 7)**: KOSPI + KOSDAQ 전 종목(약 2,540개)을 가로로 나열
  - 한 번 받아두고 그 후엔 자동 갱신될 필요 없음(상장폐지 종목도 NULL 값으로 들어와 무해)
  - 새로 상장된 종목만 가끔 추가
- **날짜 (A14 ~ )**: A14에 `=TODAY()-365`, A15에 `=A14+1` 같은 식으로 1년치 영업일
  - 또는 고정 시작일 (예: `2025-01-01`) ~ `=TODAY()` 사이 1일 단위
  - **휴장일은 함수가 NULL을 반환하므로 그대로 둬도 됨** (`ingest_quantiwise` 가 NULL 제거)

### 2-5. VBA 매크로 import

1. Excel 에서 **Alt+F11** → VBA Editor 열기
2. **파일 → 파일 가져오기** → `scripts/quantiwise_macro.bas` 선택
3. 좌측 트리에 `QuantiwiseAutomation` 모듈이 추가됨

### 2-6. 1회 수동 테스트

VBA Editor에서:
1. `QuantiwiseAutomation` 모듈 열기
2. `RefreshAndExport` 위에 커서 놓고 **F5** (실행)
3. 같은 폴더에 `quantiwise_update.xlsx` 파일이 생성되면 성공

확인:
```powershell
ls "..\rawdata\quantiwise_update.xlsx"
```

문제 시:
- 함수가 `#NAME?` → Quantiwise add-in 로드 안 됨 (Excel 재시작)
- 함수가 `#REF!` → 종목코드·날짜 위치 확인
- 매크로 자체 에러 → VBA Editor 직접 디버그(F8 한 줄씩)

## 3. Python 자동화 검증

CLI에서 한번 호출:
```powershell
cd "C:\Users\anjs9\OneDrive\바탕 화면\eugene_research\theme_rotation_report\weekly-theme-report"
python scripts\download_quantiwise.py --visible
```

`--visible` 플래그로 Excel이 떠 있는 모습을 직접 보고 검증.
정상이면 다음 출력:
```
[download_quantiwise] 시작
[download_quantiwise] 완료 (XX.Xs)
   export      : ...\rawdata\quantiwise_update.xlsx
   파일 크기   : ~16 MB
```

자동 실행(보이지 않음) 검증:
```powershell
python scripts\download_quantiwise.py
```

## 4. orchestrator 통합 — 자동

`run_weekly_update.py` 가 이미 Step 0 으로 통합돼 있어서, 템플릿 파일만
존재하면 자동 호출됩니다:

```powershell
python -m src.run_weekly_update
```

8개 단계가 다음 순서로 실행:
```
0) download_quantiwise   ← 신규 ★
1) ingest_quantiwise
2) ingest_news
3) build_theme_index
4) build_theme_etf_mapping
5) score_catalyst
6) build_weekly_charts
7) export_constituent_returns
8) export_deepdive_data
```

## 5. 작업스케줄러 자동 실행 — 이미 설정됨

기존 WeeklyThemeReport 작업이 17:00에 발동되면 Step 0부터 8까지 전부 자동.

체크리스트 (금요일 17:00 전까지):
- ☑ Quantiwise add-in 자동 로그인 상태
- ☑ Excel이 닫혀 있어야 함 (다른 작업으로 Excel 점유 중이면 충돌)
- ☑ 노트북이라면 잠자기 모드에서 깨우기 옵션 켜두기 (이미 설정됨)
- ☑ Quantiwise add-in 인증 만료 안 됨

## 6. 트러블슈팅

| 증상 | 원인·해결 |
|---|---|
| Step 0 SKIP | 템플릿 파일 없음 → `quantiwise_template.xlsm` 만들기 |
| Excel.exe 좀비 프로세스 | 매크로 중간 에러 → Task Manager에서 종료 후 재실행 |
| `pywin32` import 실패 | `pip install pywin32` |
| 매크로 호출 시 hang | 자동 로그인 풀렸을 가능성 — Excel 수동으로 열어 add-in 점검 |
| export 파일 mtime 갱신 안 됨 | 함수 재계산이 끝나기 전에 매크로 종료 — `POST_CALC_SLEEP_SEC` 늘리기 |

## 7. 한 줄 요약

1) 사용자: `quantiwise_template.xlsm` 1회 만들고 매크로 import
2) Python: 매주 금 17:00 자동으로 매크로 호출 → 데이터 받아옴
3) 그 뒤 ingest → 리포트 산출 자동
