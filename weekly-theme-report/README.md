# Weekly Theme Rotation Report — Theme Master 자동화

테마-종목 매핑을 여러 소스(Finup / AlphaSquare / FnGuide / Naver Finance / ETF)에서
수집·표준화·통합하여, **Weekly Theme Rotation Report**의 기반 데이터인
**Theme Master**를 자동 생성하는 파이프라인입니다.

---

## 1. 프로젝트 목적

- 소스마다 제각각인 테마-종목 매핑 파일을 **하나의 공통 스키마**로 표준화한다.
- 원본(raw)은 **날짜를 붙여 보존**하고, 표준화 결과와 통합 결과도 날짜 단위로 관리한다.
- 동일 테마-종목이 여러 소스에 등장하면 **source_count / source_list**로 신뢰도를 정량화한다.
- 결과물(Theme Master)을 주간 리포트의 League Table / Top5 편입사유 / 다중테마 노출
  종목 리스트에 **바로 연결**할 수 있게 한다.

## 2. Theme Master란?

`standard_theme_id + stock_code`를 기준으로 정리된 **테마-종목 마스터 테이블**입니다.
각 행은 "어떤 표준 테마에 어떤 종목이, 어떤 소스들에서, 어떤 비중/순위/사유로 포함되는가"를
담습니다. 핵심 부가 컬럼:

- `source_count` / `source_list` : 몇 개 소스가 이 테마-종목을 지지하는가
- `exposure_level` : Core / Related / Peripheral (소스 수 기반 추정)
- `need_review` : 미매핑/코드누락 등 검토 필요 플래그

## 3. 지원 소스

| source 키 | 출처 | 비고 |
|-----------|------|------|
| `finup`   | Finup | 테마-종목 |
| `alpha`   | AlphaSquare | 테마-종목 |
| `fnguide` | FnGuide | 종목별 주요제품군+매출비중 → 유사 테마로 분류([classify_fnguide.py](src/classify_fnguide.py)) |
| `naver`   | Naver Finance | 테마-종목 |
| `etf`     | ETF holdings / theme mapping | 비중(weight) 포함 |

> `legacy_total`(theme_list_total)은 보존용으로 raw에 저장되지만 normalize 대상은 아닙니다.

## 4. 폴더 구조

```
weekly-theme-report/
├─ data/
│  ├─ raw/                 # 소스별 원본 보존 (날짜 포함)
│  │  ├─ finup/ alpha/ fnguide/ naver/ etf/
│  ├─ raw_input/           # 기존(legacy) 파일을 넣어두면 자동 ingest
│  ├─ processed/
│  │  ├─ normalized/       # 소스별 표준화 결과 (소스별 하위폴더, CSV 단일 포맷)
│  │  │  ├─ finup/ alpha/ fnguide/ naver/ etf/   # 각 폴더에 theme_{source}_normalized_{date}.csv
│  │  ├─ master/           # 통합 Theme Master + coverage
│  │  └─ validation/       # 검증 리포트
│  └─ mapping/
│     ├─ source_column_mapping.yaml
│     ├─ theme_name_mapping.xlsx
│     └─ stock_code_mapping.xlsx
├─ src/                    # 파이프라인 코드
├─ crawler/                # 소스별 크롤러 skeleton
├─ output/logs/            # 실행 로그
└─ README.md
```

## 5. 파일명 규칙

모든 산출물에 크롤링 기준일(`YYYY-MM-DD`)이 들어갑니다. 생성 함수는
[utils_date.make_dated_filename](src/utils_date.py):

```python
make_dated_filename("theme_list_finup", "2026-05-20", suffix="raw", ext="xlsx")
# -> theme_list_finup_2026-05-20_raw.xlsx
make_dated_filename("theme_master_normalized", "2026-05-20", suffix=None, ext="csv")
# -> theme_master_normalized_2026-05-20.csv
```

| 종류 | 예시 |
|------|------|
| raw | `data/raw/{source}/theme_list_{source}_2026-05-20_raw.xlsx` |
| normalized | `data/processed/normalized/{source}/theme_{source}_normalized_2026-05-20.csv` (CSV 단일 포맷) |
| master | `theme_master_normalized_2026-05-20.csv` / `.xlsx` |
| coverage | `theme_source_coverage_2026-05-20.xlsx` |
| validation | `theme_master_validation_report_2026-05-20.xlsx` |

> **normalized 소스별 폴더 + 동일 날짜 병합**: normalized 결과는 소스별 하위폴더에 저장되며,
> 같은 소스·같은 날짜로 다시 저장하면 기존 파일과 **병합 후 중복 제거**(식별키
> `source + source_theme_name + standard_theme_id + stock_code + stock_name` 기준, 최신 우선)되어
> 항상 날짜당 한 파일로 유지됩니다. 분기 재실행/부분 재크롤 시에도 누적이 깔끔합니다.

## 6. 표준 스키마

**normalized (21 컬럼)** — [config.STANDARD_COLUMNS](src/config.py):

`crawl_date, source, source_theme_name, standard_theme_id, standard_theme_name_kr,
theme_category, stock_code, stock_name, market, source_stock_name, source_stock_code,
theme_role, exposure_level, source_weight, source_rank, inclusion_reason, url,
is_active, note, created_at, updated_at`

**master (19 컬럼)** — [config.MASTER_COLUMNS](src/config.py):

`crawl_date, standard_theme_id, standard_theme_name_kr, theme_category, stock_code,
stock_name, market, source_count, source_list, source_theme_name_list, theme_role,
exposure_level, source_weight_avg, source_rank_min, inclusion_reason, is_active,
need_review, note, created_at, updated_at`

- `stock_code`는 항상 **6자리 문자열**(zero-padding, `A` 접두 제거).
- `is_active` / `need_review`는 `TRUE` / `FALSE`.

## 7. `source_column_mapping.yaml` 사용법

소스별로 "표준 필드 ← 후보 원본 컬럼명" 리스트를 정의합니다. normalize 단계가
후보를 위에서부터 검사해 **실제 존재하는 첫 컬럼**을 채택합니다(대소문자/공백 무시).

```yaml
finup:
  theme_name:  ["keyword", "테마", "테마명"]
  stock_code:  ["short_code", "종목코드", "code"]
  stock_name:  ["stock_name", "종목명"]
  description: ["Description", "설명", "편입사유"]
```

- 새 소스/새 컬럼명이 생기면 후보 리스트에 추가만 하면 됩니다(코드 수정 불필요).
- 필수 컬럼(theme_name) 매핑 실패 시 해당 소스는 건너뛰고 warning을 남깁니다.

## 8. `theme_name_mapping.xlsx` 사용법

소스별로 다른 테마명(예: `고대역폭메모리`, `AI 서버 메모리`)을 표준 테마로 모읍니다.
시트 `theme_name_mapping`, 컬럼:
`source, source_theme_name, standard_theme_id, standard_theme_name_kr, theme_category,
mapping_confidence, mapping_rule, note`

매핑 우선순위:
1. **exact** — (source 또는 `ALL`) + source_theme_name 정확 일치
2. **keyword** — [config.KEYWORD_THEME_RULES](src/config.py)의 키워드 포함 매칭
3. **manual** — 이 엑셀에 직접 추가한 행
4. 미매핑 → `standard_theme_id = UNKNOWN`, note = "테마명 매핑 필요"

> 운영 팁: 검증 리포트의 UNKNOWN 비중을 보고, 자주 등장하는 미매핑 테마명을 이
> 엑셀에 exact 행으로 추가하면 매핑률이 올라갑니다. 초기 파일은
> `python src/build_mapping_files.py --force`로 재생성할 수 있습니다.

## 8-2. FnGuide 분류 (`fnguide_product_theme_mapping.xlsx`)

FnGuide 원본은 테마-종목이 아니라 **종목별 주요제품군(주요제품1~5)과 매출비중**입니다.
제품군명은 테마명과 정확히 같지 않으므로, [classify_fnguide.py](src/classify_fnguide.py)가
**다른 소스들의 원본 테마명(keyword) 풀과 유사매칭**하여 분류합니다.

처리 흐름:
1. 원본 export 파싱(헤더 자동 탐지) → 종목 × 제품 long 변환(+매출비중)
2. 각 제품군을 keyword 풀과 매칭(exact / 부분일치) → 점수·신뢰도·대안 산출
3. **검토용 매핑 파일** `data/mapping/fnguide_product_theme_mapping.xlsx` 저장
   (컬럼: `source_product, matched_keyword, match_confidence, match_rule, match_score,
   alt_keywords, n_stocks, note`)
4. 신뢰도 **High/Medium** 매칭만 적용 → 표준형 raw(`theme_list_fnguide_{date}_raw.xlsx`) 생성
   → 최종 `theme_list_total`의 **FNGUIDE 컬럼**에 반영
5. 원본은 `theme_list_fnguide_{date}_original.xlsx`로 보존

> **테마 합치기는 사용자 몫**입니다. 자동 매칭은 '제안'일 뿐이며,
> 매핑 파일의 `matched_keyword`를 직접 고치면 다음 실행 때 **사용자 편집이 보존**됩니다
> (`note=사용자 편집 보존`). 전부 다시 자동 제안하려면 `--refresh-mapping`.
> 2글자 한글 부분일치(예: '유가증권'⊃'유가')는 오탐 위험이 커서 기본적으로 Low로 분류해
> 최종 파일에서 제외합니다(매핑 파일에는 남겨 검토 가능).

```powershell
python src/classify_fnguide.py --date 2026-05-20                 # 분류 실행/갱신
python src/classify_fnguide.py --date 2026-05-20 --refresh-mapping   # 자동 제안 전면 재계산
python src/classify_fnguide.py --date 2026-05-20 --min-confidence High Medium Low  # 포함 범위 조정
```

## 9. `stock_code_mapping.xlsx` 사용법

`stock_name`만 있고 `stock_code`가 없을 때 보정하는 표입니다. 시트
`stock_code_mapping`, 컬럼: `stock_name, stock_code, market, updated_at, note`.

- 코드가 없는 행은 종목명으로 이 표를 조회해 코드/시장을 채우고 note에 "stock_code_mapping 보정" 기록.
- 조회 실패 시 note에 "종목코드 확인 필요".

## 10. 파이프라인 실행 방법

```powershell
# (최초 1회) 기존 legacy 파일 ingest + 없는 소스 샘플 채움 + 전체 생성
python src/run_theme_master_pipeline.py --date 2026-05-20

# 기존 raw 파일만으로 normalized/master 재생성
python src/run_theme_master_pipeline.py --date 2026-05-20 --use-existing-raw

# 크롤러(현재 샘플) 실행 후 raw 저장 -> 전체 생성
python src/run_theme_master_pipeline.py --date 2026-05-20 --crawl

# 특정 소스만
python src/run_theme_master_pipeline.py --date 2026-05-20 --sources finup naver
```

옵션: `--date`, `--use-existing-raw`, `--crawl`, `--sources`, `--ingest`,
`--no-fill-sample`, `--no-validate`, `--no-crawl-validate`.

실행 순서: ① 날짜 결정 → ② 폴더/매핑 준비 → ③ raw 확보(크롤/ingest/샘플) →
③-2 **크롤 결과 자동검증** → ④ 소스별 normalize+저장 → ⑤ merge →
⑥ master/coverage 저장 → ⑦ master 검증 리포트 → ⑧ 경로 출력.

> Windows에서 한글 로그가 깨지면 `set PYTHONUTF8=1` 후 실행하세요.

## 11. raw data 업데이트 방법

### 11-1. 자동 크롤링 (월간) — alpha / finup / naver
실제 크롤러가 구현되어 있습니다([config.CRAWL_SOURCES](src/config.py)).

| source | 대상/방식 | 비고 |
|--------|-----------|------|
| `naver` | `finance.naver.com/sise/theme.naver` 서버렌더 HTML | 테마목록→상세→종목 |
| `finup` | `finance.finup.co.kr` 내부 API: **자동완성 테마 열거** + `relation-stocks` | 검색어 스윕으로 전체 테마 열거, 종목별 편입사유 포함 |
| `alpha` | `api.alphasquare.co.kr/theme/v2/...` (all-themes + themes/{id}/stocks) | 테마 설명 포함 |

> **Finup 자동완성 열거 방식**: Finup은 전체 테마 목록 API가 없어, 검색창 자동완성
> (`/api/finance/search/auto-complete?searchText=...`)에 한글 음절·숫자·영문을 두루 넣어
> **부분일치로 테마(type=30)를 누적 열거**한 뒤, 각 테마의 `relation-stocks`로 종목+편입사유를
> 수집합니다. (이전 SSE 방식은 인기 30개만 회전 노출하는 한계가 있어 자동완성 방식으로 대체)
> 발견한 테마는 `data/raw/finup/finup_theme_registry.xlsx`에 역대 기록으로 누적됩니다.
> CORS 때문에 Origin 헤더 없이 호출합니다.

```powershell
# 개별 크롤(테스트는 옵션으로 범위 제한)
python crawler/crawl_naver.py  --date 2026-05-20                 # 전체(약 280테마)
python crawler/crawl_naver.py  --date 2026-05-20 --max-themes 5  # 테스트
python crawler/crawl_alpha.py  --date 2026-05-20                 # 전체(약 451테마)
python crawler/crawl_finup.py  --date 2026-05-20                 # 자동완성 전체 스윕
python crawler/crawl_finup.py  --date 2026-05-20 --max-themes 5  # 테스트

# 파이프라인 일괄 크롤(alpha/finup/naver만 크롤, fnguide/etf는 기존 재사용)
python src/run_theme_master_pipeline.py --date 2026-05-20 --crawl
```
> 크롤러는 요청 간 sleep을 두며, 상업적 재배포는 금지입니다(개인 분석용).

### 11-2. 수동 업데이트 (분기) — fnguide / etf
[config.MANUAL_SOURCES](src/config.py). 크롤링하지 않습니다.
- **fnguide**: `theme_list_fnguide.xlsx`(주요제품 매출분석 export)를 `assets/`에 두면
  [classify_fnguide.py](src/classify_fnguide.py)가 제품군→테마로 분류(8-2 참고).
- **etf**: `theme_list_ETF.csv` 등을 `assets/`/`data/raw_input/`에 두면 ingest가 raw로 반영.

### 11-3. 기존 파일 반입(ingest) 공통
- `theme_list_*` 파일을 `data/raw_input/` 또는 형제 `assets/` 폴더에 두면 기본 모드 실행 시
  파일명으로 source를 추정해 `data/raw/{source}/`에 날짜를 붙여 저장합니다.
- 파일명에 날짜가 없으면 `--date`(없으면 오늘, `--use-mtime` 시 파일 수정일)를 붙입니다.
- `.xlsx / .xls / .csv / .pkl` 자동 인식, CSV는 `utf-8 / cp949 / euc-kr` 자동 탐지.

## 12. validation report 확인 방법

`data/processed/validation/theme_master_validation_report_{date}.xlsx`, 시트:

- `summary` : 핵심 요약
- `raw_file_check` : 파일 존재/빈 파일/필수 컬럼 매핑 가능 여부/누락 수
- `normalized_check` : UNKNOWN 수, 코드 6자리 오류, 종목명 누락, 중복, is_active 유효성
- `master_check` : 단일/다중 소스 비중, UNKNOWN 비중, 코드 누락 비중, need_review 비중
- `theme_coverage` : 테마별 종목수/다중소스수/평균 source_count
- `review_required_rows` : need_review=TRUE 행

## 12-2. 크롤 결과 자동검증

크롤(또는 raw 확보) 직후 [validate_crawl.py](src/validate_crawl.py)가 자동 실행되어
`data/processed/validation/crawl_validation_report_{date}.xlsx`를 생성합니다.
(파이프라인 ③-2 단계, `--no-crawl-validate`로 생략 가능. 단독 실행:
`python src/validate_crawl.py --date 2026-05-20`)

검사 항목:
- **품질(quality_check)**: 파일 존재/비어있음, 스키마(keyword/short_code/stock_name),
  행수·테마수·종목수, 종목명 누락·종목코드 형식오류·(테마,종목) 중복
- **전회 대비 diff(diff_summary / diff_detail)**: 직전 수집본과 비교한 테마/종목 증감,
  **신규·이탈 테마 목록**, 행수 변화율
- **이상 탐지(anomalies)**: 빈 결과/스키마 누락 → `FAIL`,
  전회 대비 급감(테마·행수 30%↑ 감소)·누락 과다 → `WARN`

시트: `summary`(전체 상태 OK/WARN/FAIL) · `quality_check` · `diff_summary` · `diff_detail` · `anomalies`.
임계값은 [config.py](src/config.py)의 `CRAWL_DROP_WARN_RATIO` 등에서 조정합니다.

> 활용: 매월 크롤 후 `summary`의 OVERALL이 `WARN/FAIL`이면 크롤 실패/사이트 변경을 의심하고
> `anomalies`·`diff_detail`로 어떤 소스에서 무엇이 사라졌는지 즉시 확인합니다.

## 13. Weekly Theme Rotation Report와의 연결

Theme Master는 리포트의 다음 항목에 직접 연결됩니다:

- **2. Weekly Theme League Table**의 `관련종목수` → 테마별 행 수(`theme_coverage`).
- **7. Top Theme Deep Dive**의 `Top5 종목 / 편입 사유` → `stock_name` + `inclusion_reason`
  (테마별 `source_rank_min`/`source_weight_avg`로 상위 종목 선별).
- **10. Long Signal — 다중테마 노출 Top 15** → 한 종목이 속한 표준테마 수
  (master를 `stock_code`로 그룹핑해 `standard_theme_id` 개수 집계).

즉, `theme_master_normalized_{date}.csv`를 리포트 생성 스크립트에서 읽어
테마/종목 단위로 집계하면 됩니다.

## 14. 주의사항

- 실제 웹 크롤링은 각 사이트의 **robots.txt / 이용약관 / 접근권한**을 반드시 확인 후 수행.
- 하드코딩을 피하고 매핑은 `config.py`와 `data/mapping/*` 파일로 관리.
- 소스별 `try/except`로 한 소스 실패가 전체를 막지 않습니다(로그 확인).
- `--crawl`은 같은 날짜의 기존 raw를 덮어씁니다(샘플로 교체될 수 있으니 주의).
- UNKNOWN 비중이 높은 것은 정상입니다(소스에 표준 로테이션 테마 외 수백 개 테마가 섞여 있음).
  리포트용으로는 `standard_theme_id != UNKNOWN` 필터를 사용하세요.

## 15. 향후 개선 과제

- 각 `crawler/crawl_*.py`의 실제 크롤링/ API 연동 구현.
- `market`(KOSPI/KOSDAQ) 자동 판별: 종목 마스터(거래소 코드표) 연계.
- 테마명 매핑 자동 제안(임베딩 기반 유사도) + `mapping_confidence` 고도화.
- `theme_role`(대장주/장비/소재) 자동 분류(거래대금·시총·키워드 기반).
- 주차 간 비교(테마 신규편입/이탈, 종목 회전) 스냅샷 diff.
- 단위 테스트 및 스케줄러(주 1회 자동 실행) 연결.

---

## 빠른 시작

```powershell
python -m pip install pandas openpyxl pyyaml      # 의존성
python src/run_theme_master_pipeline.py --date 2026-05-20
```

주요 결과:
- `output/theme_list_total_2026-05-20.xlsx` — **테마명 원본 보존** 통합본
  (컬럼: `keyword, short_code, stock_name, Description, ALP, NAVER, FINUP, ETF, FNGUIDE`,
  소스 컬럼 = 출현 횟수). 테마 합치기는 이 파일을 받아 직접 수행.
- `data/processed/master/theme_master_normalized_2026-05-20.csv` — 표준테마ID 부여 버전(참고용)
- `data/mapping/fnguide_product_theme_mapping.xlsx` — FnGuide 제품→테마 분류(검토/수정)
