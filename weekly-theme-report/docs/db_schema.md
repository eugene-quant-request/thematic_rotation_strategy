# Market DB (DuckDB) — 스키마·운영 매뉴얼

Quantiwise export(시세·거래대금·시총·수급·공매도)를 단일 DB 파일로 관리하고
Theme Master와 결합해 **테마지수(동일가중)** 까지 산출하는 데이터 레이어.

## 0. DB 선택 근거 — 왜 DuckDB?

| 후보 | 장점 | 단점 | 본 프로젝트 적합도 |
|---|---|---|---|
| **DuckDB** ✅ | 파일 1개(서버 X), **컬럼형/벡터 엔진**, pandas 직결, 표준 SQL, parquet/CSV 즉시 쿼리 | 동시 쓰기 제한(분석용) | ★★★★★ — 일별 시계열 × group by 테마에 최적 |
| SQLite | 어디서나 쓰임 | 행지향, 시계열 분석 느림, INSERT 위주 | ★★ |
| Parquet+pandas/polars | 의존성 없음 | SQL 없음, 인덱스/제약 없음, 증분 관리 직접 | ★★★ |
| Postgres/MySQL | 멀티유저·견고 | 서버·관리비용 | ★★ (개인 분석엔 과함) |

→ **DuckDB**가 "분석성 + zero-infra + pandas 친화"를 모두 만족. `pip install duckdb` 한 줄.

## 1. 폴더 구조

```
weekly-theme-report/
├─ .env.example                 ← 자격증명 템플릿 (.env 로 복사 후 채움)
├─ .env                         ← 실제 자격증명 (git 비추적 — .gitignore)
├─ db/                          ← DB 파일 전용 폴더(따로 관리)
│  ├─ market.duckdb             ← 단일 DB 파일 (백업/복사 1줄)
│  └─ schema.sql                ← 현재 적용 스키마 스냅샷
├─ crawler/
│  └─ crawl_naver_news.py       ← Naver 뉴스 검색 API 클라이언트
└─ src/db/
   ├─ db_utils.py               ← 연결 / 스키마 / UPSERT 헬퍼
   ├─ ingest_quantiwise.py      ← Excel → stock_daily + market_index_daily 증분 적재
   ├─ build_theme_index.py      ← Theme Master × close → theme_index_daily
   ├─ ingest_news.py            ← Theme Master × Naver 뉴스 API → news_articles/theme_news
   ├─ score_catalyst.py         ← theme_news + 카테고리 키워드 → theme_catalyst_daily
   ├─ ingest_etf_holdings.py    ← etf_pdf.xlsb → etf_master + etf_holdings
   └─ build_theme_etf_mapping.py ← Theme Master × etf_holdings → theme_etf_mapping
```

원본 입력:
- 시세/수급: `<프로젝트 상위>/rawdata/quantiwise_update.xlsx`
  (시트 7개: 종가, 거래대금, 시가총액, 외국인/기관/개인 순매수, 공매도잔고)
- 뉴스: Naver Open API (테마 키워드 기반 검색)

## 1-2. 자격증명 설정 (.env)

[Naver Developers](https://developers.naver.com/apps/) 에서 애플리케이션 등록 후
**Client ID / Client Secret** 발급. 두 가지 방법 중 선택:

**방법 A — .env 파일 (권장, 프로젝트 단위)**
```powershell
Copy-Item .env.example .env   # 템플릿 복사
# .env 를 편집해 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 채움
```
config.py 가 자동으로 로드(python-dotenv 사용). `.gitignore` 에 등록되어 git 커밋 X.

**방법 B — 시스템 환경변수**
```powershell
setx NAVER_CLIENT_ID "your_id_here"
setx NAVER_CLIENT_SECRET "your_secret_here"
```

확인:
```powershell
python -c "import sys; sys.path.insert(0,'src'); import config; print(config.naver_news_credentials()[0][:6]+'***')"
```

## 2. 테이블 스키마

### 2-1. `stock_daily` — 일별 종목 지표 (wide)
| 컬럼 | 타입 | 단위 | 출처 시트 |
|---|---|---|---|
| `date` | DATE | – | (PK) |
| `stock_code` | VARCHAR | 6자리 zero-pad | (PK, 'A' 접두 제거) |
| `close` | DOUBLE | 원/주 | 종가 |
| `value_traded` | DOUBLE | **십억원** | 거래대금 |
| `market_cap` | DOUBLE | **십억원** | 시가총액 |
| `flow_foreign` | DOUBLE | 십억원(양수=순매수) | 외국인순매수 |
| `flow_institution` | DOUBLE | 십억원 | 기관순매수 |
| `flow_individual` | DOUBLE | 십억원 | 개인순매수 |
| `short_balance_ratio` | DOUBLE | **%** (잔고/상장주식수) | 공매도잔고 |
| `updated_at` | TIMESTAMP | – | 자동 |
PK = (date, stock_code)

### 2-2. `stock_master` — 종목 메타
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `stock_code` | VARCHAR | PK |
| `stock_name` | VARCHAR | 최신 등장 이름 |
| `first_seen`, `last_seen` | DATE | DB 내 등장 범위 |
| `updated_at` | TIMESTAMP | |

### 2-2-B. `market_index_daily` — 시장지수(KOSPI / KOSDAQ) 일별 종가
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `date` | DATE | (PK) |
| `index_code` | VARCHAR | (PK) `KOSPI` / `KOSDAQ` (표준화) |
| `index_name` | VARCHAR | `코스피` / `코스닥` |
| `close` | DOUBLE | 종가 |
| `updated_at` | TIMESTAMP | – |

원본: Quantiwise 시트 `KOSPI_KOSDAQ` (Code IKS900→KOSPI, IKQ001→KOSDAQ).
ingest_quantiwise.py 가 같은 파일의 stock 시트들과 함께 처리(증분 적재).

### 2-3. `theme_index_daily` — 테마 지수 (동일가중)
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `date` | DATE | (PK) |
| `theme_id` | VARCHAR | `standard_theme_id` (PK) |
| `theme_name_kr` | VARCHAR | 한글명 |
| `theme_ret` | DOUBLE | 일간 수익률 (소수, 0.01=1%) |
| `theme_index` | DOUBLE | 누적 (기준=100) |
| `n_constituents` | INTEGER | 그 날 산정에 들어간 종목수 |
| `weighting` | VARCHAR | `'equal'` (향후 'value' 추가 가능, PK) |
| `computed_at` | TIMESTAMP | |
PK = (date, theme_id, weighting)

산식: `r_{i,t} = close/lag(close) - 1` → `r_theme,t = mean(r_i,t)` → `idx_t = idx_{t-1}*(1+r_t)`, `idx_0=100`

### 2-4. `ingest_log` — 적재 이력
| ingest_id | table_name | source_file | rows_added | rows_replaced | min_date | max_date | note | ingested_at |
|---|---|---|---|---|---|---|---|---|

### 2-5. `news_articles` — 뉴스 기사(Naver API)
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `url_hash` | VARCHAR | **PK**, md5(originallink ∥ link) |
| `title` | VARCHAR | HTML 태그 제거 + 엔티티 디코딩 |
| `description` | VARCHAR | 동일 |
| `link` | VARCHAR | 네이버 뉴스 링크 |
| `originallink` | VARCHAR | 언론사 원본 |
| `source_domain` | VARCHAR | 도메인 (예: chosun.com) |
| `pub_date` | DATE | 게재일(KST) |
| `pub_datetime` | TIMESTAMP | 게재시각 |
| `crawled_at` | TIMESTAMP | – |

### 2-5-B. `theme_catalyst_daily` — 테마별 Catalyst Score (일별 산출, 시계열 누적)
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `asof_date` | DATE | (PK) 계산 기준일 |
| `theme_id` | VARCHAR | (PK) standard_theme_id |
| `theme_name_kr` | VARCHAR | – |
| `catalyst_score` | DOUBLE | 전체 가중합 |
| `n_news` | INTEGER | 윈도 내 뉴스 수 |
| `score_policy` / `score_earnings` / `score_order` / `score_supply` / `score_regul` / `score_ma` / `score_launch` | DOUBLE | 카테고리별 가중합 |
| `top_headline` | VARCHAR | 가중치 최대 1건 |
| `top_url` / `top_pub_date` | VARCHAR / DATE | – |
| `window_days` / `tau` | INTEGER / DOUBLE | 계산 파라미터 (재현성) |
| `computed_at` | TIMESTAMP | – |

산출: [`src/db/score_catalyst.py`](../src/db/score_catalyst.py).
```powershell
python src/db/score_catalyst.py                       # 오늘자, 7일 윈도, τ=3
python src/db/score_catalyst.py --asof 2026-05-29 --window 7 --tau 3 --top 10
```
산식 요약:
- `weight = exp(-Δd/τ) × source_weight` (Δd = asof - pub_date, 일수)
- `catalyst_score = Σ weight`, `score_{cat} = Σ weight × is_{cat}`
- 카테고리(7종): policy/earnings/order/supply/regul/ma/launch — 키워드 룰 기반
- 매체 가중치: 주요 매체(연합·매경·한경 등) 1.1~1.3, 기본 1.0
- 대표 헤드라인: 가중치 최대 1건

### 2-5-C. `etf_master` — ETF 메타
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `etf_code` | VARCHAR | (PK) 6자리 (`A` 접두 제거) |
| `etf_name` | VARCHAR | 예: `TIGER 2차전지테마` |
| `asof_date` | DATE | PDF 기준일 |
| `n_constituents` | INTEGER | 구성종목 수 |
| `updated_at` | TIMESTAMP | – |

### 2-5-D. `etf_holdings` — ETF 구성종목(PDF)
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `asof_date` | DATE | (PK) |
| `etf_code` | VARCHAR | (PK) |
| `stock_code` | VARCHAR | (PK) 6자리 |
| `stock_name` | VARCHAR | – |
| `shares` | DOUBLE | 주식수(계약수) |
| `amount` | DOUBLE | 보유금액(원) |
| `weight_pct` | DOUBLE | ETF 내 비중(%) — **레버리지/복합 ETF는 합이 100%를 넘을 수 있음** |

원본: `rawdata/etf_pdf.xlsb` (시트 1개 = ETF 1종, 헤더 r07~r09).
파싱: [`src/db/ingest_etf_holdings.py`](../src/db/ingest_etf_holdings.py).
```powershell
python src/db/ingest_etf_holdings.py
```

### 2-5-E. `theme_etf_mapping` — 테마↔ETF 매핑 (종목 중복 기반)
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `asof_date` | DATE | (PK) |
| `theme_id` | VARCHAR | (PK) |
| `etf_code` | VARCHAR | (PK) |
| `theme_name_kr`, `etf_name` | VARCHAR | 표시용 |
| `n_theme_stocks` | INTEGER | 테마 구성종목 수 |
| `n_etf_stocks` | INTEGER | ETF 구성종목 수 |
| `n_overlap` | INTEGER | 교집합 종목 수 |
| `jaccard` | DOUBLE | overlap / (theme ∪ etf) |
| `theme_coverage` | DOUBLE | (overlap / theme_n) × 100  — 테마 종목 중 ETF 포함 비율 |
| `etf_theme_weight` | DOUBLE | **정규화**: Σ overlap weight ÷ Σ ETF weight × 100 — ETF가 테마에 노출된 비율 (0~100%) |
| `overlap_rank` | INTEGER | 테마별 etf_theme_weight 내림차순 순위 |
| `is_representative` | BOOLEAN | 테마당 1개 (top1 by etf_theme_weight, n_overlap ≥ 5) |

산출: [`src/db/build_theme_etf_mapping.py`](../src/db/build_theme_etf_mapping.py).
```powershell
python src/db/build_theme_etf_mapping.py --show-rep
python src/db/build_theme_etf_mapping.py --asof 2026-05-29
```

산식:
- `weight_pct` 합이 ETF마다 다를 수 있어(레버리지·복합 포지션 포함 등) **ETF 총합으로 정규화**한 비율 사용
- `is_representative` 는 `n_overlap ≥ 5` 인 ETF 중 정규화 `etf_theme_weight` 최대 1개

### 2-6. `theme_news` — 뉴스↔테마 매핑(다대다)
| 컬럼 | 타입 | 비고 |
|---|---|---|
| `theme_id` | VARCHAR | (PK) standard_theme_id |
| `url_hash` | VARCHAR | (PK) news_articles 참조 |
| `query_keyword` | VARCHAR | 실제 사용한 검색어(`theme_name_kr`) |
| `rank_in_query` | INTEGER | 검색결과 순위(1=최상위) |
| `matched_at` | TIMESTAMP | – |

같은 기사가 여러 테마 검색결과에 잡히면 같은 url_hash에 여러 (theme_id) 행이 생긴다.
한 기사 = 한 news_articles 행 + N개 theme_news 행.

### 2-7. 편의 뷰
- `v_stock_latest` — 가장 최신 날짜의 종목별 행
- `v_db_status` — 1행 요약(행수, 날짜 범위, 종목수, 테마수, 뉴스건수)
- `v_theme_news_7d` — 테마별 최근 7일 뉴스 카운트/매체 수/최종 게재시각

## 3. 증분 업데이트 흐름

```
quantiwise_update.xlsx 갱신  →  python src/db/ingest_quantiwise.py
                                ① DB의 max(date) 조회
                                ② 그 날짜 '초과' 행만 파싱
                                ③ UPSERT (date,stock_code) PK
                                   - 동일 PK 들어오면 새 값으로 교체
                                   - 신규 PK는 INSERT
                                ④ ingest_log 기록
```

**핵심 보장**: 같은 파일을 두 번 실행해도 중복 X, 같은 날짜를 보정 적재해도 안전(덮어쓰기).
또한 `--full` 옵션으로 전체 재적재 가능.

### 명령
```powershell
# (시세) 증분 적재 — 기본 모드
python src/db/ingest_quantiwise.py

# (시세) 전체 재로딩(같은 PK 덮어쓰기)
python src/db/ingest_quantiwise.py --full

# (테마지수) Theme Master + close 가 바뀌면 전체 재계산이 안전
python src/db/build_theme_index.py

# (뉴스) Theme Master 전체 테마 × 최신 N일 기사 수집
python src/db/ingest_news.py --pages 5         # 테마당 500건(=display 100 × 5페이지)
python src/db/ingest_news.py --days 7          # 최근 7일 기사만
python src/db/ingest_news.py --themes HBM OBESITY --pages 1  # 부분 갱신/테스트

# (Catalyst Score) 테마별 점수 산출 + 카테고리 + 대표 헤드라인
python src/db/score_catalyst.py                # 오늘자, 7일 윈도, τ=3
python src/db/score_catalyst.py --window 14 --tau 5 --top 10  # 파라미터 조정

# (주간 차트) 리포트용 PNG + 데이터(Excel) 한 번에 생성
python src/report/build_weekly_charts.py                       # 자동: stock_daily 최신 금요일
python src/report/build_weekly_charts.py --week-end 2026-05-29 # 명시
python src/report/build_weekly_charts.py --week-end 2026-05-29 --top-n-tb 3 --top-n-hm 10
```

### 주간 차트 산출 — `src/report/build_weekly_charts.py`
주차 정의: 월~금. 수익률 = curr_friday 종가 ÷ prev_friday 종가 - 1.
휴장일이면 직전 영업일 close 로 자동 대체(`MAX(date) WHERE close IS NOT NULL`).

산출:
- `output/weekly_report/{week_end}/theme_weekly_metrics_{date}.xlsx`
  (시트: `theme_metrics` + `info` — 사용된 close 날짜 등 메타)
- `output/weekly_report/{week_end}/01_topbottom_top3_bottom3.png`
- `output/weekly_report/{week_end}/02_heatmap_top10.png`

산출 컬럼:
| | 정의 |
|---|---|
| `ret_1w_pct`, `ret_1m_pct` | 구성종목 동일가중 평균 수익률 (%) |
| `n_constituents` | 양쪽 종가가 있는 유효 구성종목 수 |
| `n_up_stocks` | 1W return > 0 인 종목 수 |
| `concentration` (%) | Top1 거래대금 ÷ Top5 거래대금 (대장주집중도) |
| `flow_fi_1w_bn` | (외국인+기관) 주간 순매수 합 (십억원) |

> **단위 주의**: Quantiwise 의 flow 시트(외국인/기관/개인)는 라벨이 "krw bil"
> 이지만 **실제 단위는 백만원**입니다. 본 모듈은 십억원으로 변환(÷1000)해 표시합니다.
> (거래대금/시가총액은 라벨대로 10억원 단위 = 그대로 사용)

### Naver 뉴스 API 호출량 가이드
- 무료 한도: 25,000 호출/일 (app 기준, `NAVER_NEWS_DAILY_LIMIT` 로 보호)
- 테마당 호출 수 = `--pages` (페이지당 1콜, display=100 → 100건)
- 표준 테마 17개 × 5페이지 = **85회/주간 1회 갱신** → 한도 대비 매우 여유
- `sort=date` 최신순 고정. 같은 url_hash는 url_hash PK로 자연 dedup.

### DB 상태/로그 확인
```powershell
python -c "import sys; sys.path.insert(0,'src'); from db.db_utils import db_status; print(db_status().T)"
```

## 4. 자주 쓰는 쿼리 예시

```sql
-- ① 종목 1주 수익률 (영업일 5거래일)
WITH p AS (
  SELECT stock_code, date, close,
         LAG(close, 5) OVER (PARTITION BY stock_code ORDER BY date) AS close_5b
  FROM stock_daily
)
SELECT stock_code, date, close/close_5b - 1 AS ret_1w
FROM p WHERE date = (SELECT MAX(date) FROM stock_daily);

-- ② 테마별 최신 누적지수 + 1W/1M 수익률
WITH cur AS (
  SELECT theme_id, theme_name_kr, theme_index AS idx_cur
  FROM theme_index_daily
  WHERE date = (SELECT MAX(date) FROM theme_index_daily) AND weighting='equal'
),
hist AS (
  SELECT theme_id, date, theme_index,
         ROW_NUMBER() OVER (PARTITION BY theme_id ORDER BY date DESC) rn
  FROM theme_index_daily WHERE weighting='equal'
)
SELECT cur.theme_id, cur.theme_name_kr, cur.idx_cur,
       cur.idx_cur / w.theme_index - 1 AS ret_1w,
       cur.idx_cur / m.theme_index - 1 AS ret_1m
FROM cur
LEFT JOIN hist w ON w.theme_id=cur.theme_id AND w.rn=6   -- 5거래일 전
LEFT JOIN hist m ON m.theme_id=cur.theme_id AND m.rn=22; -- 약 1개월 전

-- ③ 테마별 1주 외국인+기관 순매수 합 (Theme Master 조인)
-- (Theme Master는 csv이므로 read_csv로 즉석 join 가능)
WITH tm AS (
  SELECT standard_theme_id AS theme_id, stock_code
  FROM read_csv_auto('data/processed/master/theme_master_normalized_2026-05-21.csv',
                     header=true)
  WHERE standard_theme_id <> 'UNKNOWN'
),
flow AS (
  SELECT stock_code, SUM(flow_foreign + flow_institution) AS fi_5d
  FROM stock_daily
  WHERE date >= (SELECT MAX(date) FROM stock_daily) - INTERVAL 7 DAY
  GROUP BY stock_code
)
SELECT theme_id, ROUND(SUM(fi_5d),1) AS flow_foreign_inst_1w_bn
FROM tm JOIN flow USING (stock_code)
GROUP BY theme_id ORDER BY flow_foreign_inst_1w_bn DESC;
```

## 5. 백업·이동·인수인계
- DB 전체 백업: `db/market.duckdb` 파일 1개 복사 (수십 MB).
- 스키마 점검: `db/schema.sql` 열람 (자동 동기화).
- 충돌 없이 다른 PC로 옮길 수 있음(파일 기반).

## 6. 리포트 섹션 커버리지 (현재 데이터로 어디까지?)

`docs/report_data_schema.md` 의 데이터셋과 매핑:

| 리포트 섹션 | 필요 데이터 | 현재 가능? | 비고 |
|---|---|:-:|---|
| **§0 KPI – KOSPI/KOSDAQ 1W** | 지수 일별 종가 | ✅ | `market_index_daily` 적재 완료 |
| **§0 – 상승 테마 비율** | theme_index_daily | ✅ | `WHERE ret_1w>0 ÷ 전체` |
| **§0 – 주도 Stage / 과열 경보** | catalyst + momentum + crowding | ✅ | momentum/crowding(stock_daily) + catalyst(news_articles+theme_news) 모두 본 DB로 산출 가능 |
| **§1 Top/Bottom 테마 수익률** | theme_index_daily | ✅ | 최신 1W 정렬 |
| **§1 Theme Heatmap** | theme_index + 카테고리 | ✅ | Theme Master `theme_category` 활용 |
| **§2 League Table 1W/1M** | theme_index_daily | ✅ | |
| **§2 관련종목수** | Theme Master | ✅ | coverage `n_stocks` |
| **§2 상승종목 수** | stock_daily.close | ✅ | 테마 구성종목 중 1W>0 카운트 |
| **§2 Top5 거래대금** | stock_daily.value_traded | ✅ | 테마별 상위5 합 |
| **§2 Top5 상승률** | stock_daily.close | ✅ | 테마별 상위5 1W 평균 |
| **§2 Breadth(대장주집중도)** | close + market_cap | ✅ | 1위 종목 비중 |
| **§2 외국인+기관 수급** | flow_foreign + flow_institution | ✅ | 테마 구성종목 1W 합 |
| **§2 대표 ETF** | etf_holdings + Theme Master | ✅ | `theme_etf_mapping.is_representative` 즉시 사용 |
| **§3 Life Cycle Stage** | momentum + crowding + catalyst | ✅ | 3축 모두 본 DB 안에서 산출 가능 |
| **§4 News Flow / Catalyst** | news_articles + theme_news | ✅ | **Naver News API 연동 완료** (catalyst score 산식은 §4-2 참고) |
| **§5 Breadth & Diffusion** | close + flow | ✅ | 본 DB로 완전 가능 |
| **§5 Flow Summary 코멘트** | 룰 기반 자동 생성 | ✅ | DB 산출치를 입력으로 |
| **§6 Top Theme Deep Dive** | close + flow + theme_index 3M | ✅ | 모두 본 DB로 |
| **§6 Top5 종목/편입 사유** | Theme Master + close | ✅ | 1W는 close, 사유는 master |
| **§7-Long 다중테마 노출 Top15** | Theme Master + close | ✅ | master group by stock_code |
| **§7-Short 공매도잔고 급증 Top15** | short_balance_ratio | ✅ | 본 DB의 잔고비율 변화 (wow %p) |

요약:
- **§0 ~ §7 전 섹션 자동화 가능** (현재 DB + Theme Master).
- 시세·시총·수급·공매도·시장지수·뉴스 모두 본 DB 안에서 join 한 번에 산출.

### 4-2. Catalyst Score 산식 (예시)
```sql
-- 시간 감쇠(7일 윈도, τ=3일) 기반 테마별 catalyst score
WITH params AS (SELECT 3.0 AS tau, 7 AS win),
news AS (
  SELECT tn.theme_id, a.pub_date,
         EXP( -((CURRENT_DATE - a.pub_date)::INTEGER) / params.tau ) AS w
  FROM theme_news tn JOIN news_articles a USING (url_hash), params
  WHERE a.pub_date >= CURRENT_DATE - INTERVAL (params.win) DAY
)
SELECT theme_id, ROUND(SUM(w), 3) AS catalyst_score, COUNT(*) AS n_news
FROM news GROUP BY theme_id ORDER BY catalyst_score DESC;
```
이후 매체 가중치(major media boost) 와 카테고리(정책/실적/수주 등) 가중치를
`news_articles` 보조 컬럼/룰로 부여하면 §4 의 카테고리별 점수까지 산출 가능.

## 7. 추가로 권장하는 raw 데이터

| 우선순위 | 데이터 | 효과 | 가능 출처 | 상태 |
|:-:|---|---|---|:-:|
| ~~1~~ | KOSPI / KOSDAQ 일별 지수 종가 | §0 KPI | Quantiwise `KOSPI_KOSDAQ` 시트 | ✅ 완료 |
| ~~2~~ | 뉴스(헤드라인+날짜+매체) | §4 Catalyst Score, §0 과열 경보 | **Naver News API** | ✅ 완료 |
| 3 | 뉴스 카테고리 태깅 | §4 카테고리별 점수(정책/실적/수주 등) | 키워드 룰/LLM 분류 | 룰 기반은 즉시 가능 |
| 4 | 거래량(주식수) | turnover ratio | Quantiwise | (근사 가능) |
| 5 | 신용잔고/대차잔고 | Crowding 정밀화 | Quantiwise | – |
| 6 | ETF 일별 NAV/거래대금 | 테마 ETF 대표성 강화 | KRX/Quantiwise | – |

## 8. 다음 단계 (제안)

1. ~~**`build_etf_mapping.py`**~~ ✅ 완료 (`ingest_etf_holdings.py` + `build_theme_etf_mapping.py`)
2. **`build_market_index.py`** — KOSPI/KOSDAQ 지수 시트 추가 시 DB `market_index_daily`
3. **`weekly_report_tables.py`** — `docs/report_data_schema.md` §4의 7개 산출 테이블을 매주 1회 일괄 산출 → `data/processed/report/{week_end}/`
4. **`ingest_news.py`** — 뉴스 데이터 도입 후 `catalyst_news` 테이블

## 9. 현재 DB 스냅샷 (참고)

```
stock_daily_rows           375,264
stock_daily_min_date    2026-01-01
stock_daily_max_date    2026-05-28
n_stocks                     2,543
theme_index_rows             2,482
n_themes_indexed                17
theme_index_max_date    2026-05-27
market_index_rows              298   (KOSPI + KOSDAQ × 149일)
market_index_max_date   2026-05-29
news_articles_rows           1,409   (17테마 × 100건 - 중복제거)
theme_news_rows              1,537
news_last_pub          2026-05-30
catalyst_rows                   17
catalyst_max_asof       2026-05-30
n_etfs                         282
etf_holdings_rows           12,839
theme_etf_rows               2,542
```

## 부록 — Naver 뉴스 API 명세 (요약)

| 항목 | 값 |
|---|---|
| 엔드포인트 | `GET https://openapi.naver.com/v1/search/news.json` |
| 인증 헤더 | `X-Naver-Client-Id`, `X-Naver-Client-Secret` |
| query | (필수) URL 인코딩된 검색어 |
| display | 1~100, 기본 10 (본 프로젝트 기본 100) |
| start | 1~1000 (페이지네이션 시작 위치) |
| sort | `sim`(정확도) / `date`(날짜) — 본 프로젝트 기본 `date` |
| 응답 | `lastBuildDate, total, start, display, items[]` |
| items[] | `title, originallink, link, description, pubDate(RFC 822)` |
| 한도 | 무료 25,000회/일 (app 단위) |
| 비고 | title/description 에 `<b>...</b>` 등 HTML 태그 포함 — 본 코드에서 자동 제거 |
