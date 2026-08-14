# Weekly Theme Rotation Report — 데이터 스키마

매주 자동 업데이트되는 *Weekly Theme Rotation Report*의 각 섹션을 구성하는 데이터를
정의한다. 분석 대상 리포트:

- `Weekly_Theme_Rotation_Repor(수정).docx` (최신 본 — 섹션 0~7로 통합)
- `Weekly_Theme_Rotation_Report_Mock_v6.html` (목업 — 섹션 1~10 풀세트)

본 문서는 **데이터 스키마 정의서**이며 코드 변경을 동반하지 않는다.

---

## 1. 리포트 섹션 목록

| 섹션 | 이름 | 핵심 시각화 | 핵심 표 |
|:---:|---|---|---|
| 0 | Cover / Market KPI | 4-카드 (KOSPI/KOSDAQ 1W, 상승 테마 비율, 주도 Stage, 과열 경보) | – |
| 1 | Market Overview | 주간 테마 수익률 Top/Bottom 막대, Theme Heatmap | 진단 코멘트 4개 (Leadership/Crowded/Acceleration/Cooling) |
| 2 | Weekly Theme League Table | – | 테마랭크·테마·1W·1M·관련종목수·상승종목수·Top5 거래대금·Top5 상승률·Breadth(대장주집중도)·외국인+기관 수급·대표 테마·ETF |
| 3 | Theme Life Cycle Monitor | Classification Plane (Catalyst×Momentum 등 2D 분포) | – |
| 4 | News Flow Tracker | – | Catalyst Score 상위 10 테마: 카테고리별 점수 + 한 줄 근거 |
| 5 | Weekly Breadth & Flow Summary | 테마별 외국인+기관 수급, 테마별 Breadth & Diffusion | Flow Summary / Breadth Summary 코멘트 |
| 6 | Top Theme Deep Dive (테마별 6-N) | 기관/외국인/개인 주간 수급, 테마지수 3개월 추이, Top5 Positioning, Top5 거래대금 기여도 | Top5 종목 / 편입 사유 / 1W |
| 7 | Long Signal vs Short Signal | – | Long: 종목·테마수·핵심테마·1W (Top 15)<br>Short: 종목·테마·공매도 잔고변화·1W (Top 15) |

> HTML 목업의 "4. Life Cycle Reasoning Matrix" 는 수정본에서 §3 일부로 흡수됨(분류 로직·점수 정의 = 산출 시 그대로 사용).

---

## 2. 섹션별 필요 데이터 매트릭스

| 섹션 | 표시 항목 | 필요 raw 데이터 | 계산 컬럼 (도출) | 산출(=리포트가 읽는) 컬럼 |
|---|---|---|---|---|
| **§0 KPI** | KOSPI/KOSDAQ 1W % | 지수 일별 종가 | 1W return | `kospi_1w_pct`, `kosdaq_1w_pct` |
| | 상승 테마 비율 | theme_index_daily (계산 산출) | 1W>0 테마 수 ÷ 전체 테마수 | `theme_up_ratio_1w` |
| | 주도 Stage | §3 분류 결과 | 점유율 1위 stage 이름 | `dominant_stage` (Leadership/Acceleration/Cooling/Crowded) |
| | 과열 경보 | §4 Catalyst Score + 개인 수급 + 변동성 | crowded 판정 1개 테마 | `overheat_theme` |
| **§1 Overview** | Top/Bottom 테마 수익률 | theme_index_daily | 1W return × 테마 정렬 | `theme_id, name, ret_1w` (상·하위 N) |
| | Heatmap | theme_index_daily | 카테고리 × stage 매트릭스 1W return | `theme_category, stage, ret_1w` |
| | 진단 코멘트 4개 | §2~§5 계산 결과 | 룰 기반 자동 문장 생성 | `bullet_leadership, bullet_crowded, bullet_acceleration, bullet_cooling` |
| **§2 League Table** | 테마랭크 | 1W 또는 종합 점수 | rank() | `rank` |
| | 테마(표시명) | Theme Master | `standard_theme_name_kr` | `theme_id, theme_name_kr` |
| | 1W / 1M | theme_index_daily | 기간 수익률 | `ret_1w, ret_1m` |
| | 관련종목수 | Theme Master | `n_stocks` (테마별 unique) | `n_stocks` |
| | 상승종목 수 | price_daily + Theme Master | 테마 구성종목 중 1W>0 개수 | `n_up_stocks_1w` |
| | Top5 거래대금 | price_daily + Theme Master | 거래대금 상위5 합 (단위:억원) | `top5_value_traded_1w` |
| | Top5 상승률 | price_daily + Theme Master | Top5 시총가중 1W 평균 | `top5_ret_1w` |
| | Breadth(대장주집중도) | price_daily + Theme Master | 1위 종목 수익률 비중 ÷ 테마 평균 등 | `breadth_concentration` |
| | 외국인+기관 수급 | flow_daily | 1W 합 (단위:억원, 양수=순매수) | `flow_foreign_inst_1w` |
| | 대표 테마 | Theme Master | 카테고리 내 1순위 | `is_representative` |
| | ETF | theme_etf_mapping (etf raw) | 테마 대표 ETF 티커 | `representative_etf` |
| **§3 Life Cycle** | 좌표 (x, y) | §2 산출 + Catalyst Score + Crowding | 점수 정규화 (Momentum / Catalyst) | `momentum_score, catalyst_score, crowding_score` |
| | Stage | 분류 룰 | 4사분면 매핑 | `stage` (Leadership/Acceleration/Cooling/Crowded) |
| **§4 News Flow** | Catalyst Score Top 10 | catalyst_news + 가격·정책·실적 이벤트 | 카테고리별 점수 합 | `theme_id, catalyst_score, score_by_category` |
| | 카테고리별 점수 | catalyst_news | 정책/실적/수주/공급망/규제 등 카테고리별 가중치 | `score_policy, score_earnings, score_order, score_supply, score_regul` |
| | 한 줄 근거 | catalyst_news | 최신 핵심 헤드라인 1개 | `headline_summary` |
| **§5 Breadth & Flow** | 외국인+기관 수급 차트 | flow_daily + Theme Master | 테마별 1W 합 | `theme_id, flow_foreign_inst_1w` |
| | Breadth & Diffusion 차트 | price_daily + Theme Master | 테마별 (상승비율 vs 평균확산도) | `theme_id, up_ratio, diffusion` |
| | Flow/Breadth Summary 코멘트 | §5 산출 + §3 stage | 룰 기반 문장 자동 생성 | `bullet_flow_*, bullet_breadth_*` |
| **§6 Top Theme Deep Dive (테마별)** | 헤더 (Stage, 1W/1M) | §2, §3 결과 | – | `theme_id, stage, ret_1w, ret_1m` |
| | 코멘트 3~4개 | 룰 기반 (수급·확산·다음주 체크포인트) | – | `bullets_text[]` |
| | 기관/외국인/개인 주간 수급 차트 | flow_daily | 테마 구성종목 합산 (1주간 일별) | `theme_id, date, flow_inst, flow_foreign, flow_indiv` |
| | 테마 지수 3개월 추이 | theme_index_daily | 3M timeseries | `theme_id, date, theme_index` |
| | Top5 Positioning | price_daily + flow_daily | 시총·수익률·수급 평면 | `stock_code, mkt_cap, ret_1w, flow_1w` |
| | Top5 거래대금 기여도 | price_daily + Theme Master | 테마 전체 대비 상위5 거래대금 비중 | `stock_code, value_traded_share` |
| | Top5 종목 / 편입 사유 / 1W | Theme Master + price_daily | 테마 내 top5 + `inclusion_reason` | `theme_id, rank, stock_code, stock_name, inclusion_reason, ret_1w` |
| **§7-Long** | Long Top 15 다중테마 노출 | Theme Master + price_daily | 종목당 테마수 = master를 stock_code로 group → distinct standard_theme_id 수 | `rank, stock_code, stock_name, n_themes, key_themes, ret_1w` |
| **§7-Short** | Short Top 15 공매도 잔고 급증 | short_balance_daily + Theme Master | 잔고 비중 w-w 변화 (%p) | `rank, stock_code, stock_name, theme_name_kr, sb_chg_1w_pp, ret_1w` |
| **Compliance** | 고정 문구 | – | – | `compliance_text` (정적) |

---

## 3. 데이터 카테고리 정의

### 3-1. Theme Master (현재 파이프라인 산출) ✓

- 위치: `data/processed/master/theme_master_normalized_{date}.csv`
- 컬럼(19개): `crawl_date, standard_theme_id, standard_theme_name_kr, theme_category,
  stock_code, stock_name, market, source_count, source_list, source_theme_name_list,
  theme_role, exposure_level, source_weight_avg, source_rank_min, inclusion_reason,
  is_active, need_review, note, created_at, updated_at`
- 보조: `theme_source_coverage_{date}.xlsx` (테마×소스 종목수, 다중소스 카운트)
- 통합 포맷: `output/theme_list_total_{date}.xlsx` (원본 keyword 보존, 소스별 count)

→ §2 `관련종목수`, §6 `Top5 편입 사유`, §7-Long `다중테마 노출`의 **테마-종목 축**을 전부 책임진다.

### 3-2. price_daily — 종목 일별 시세 (신규) ✗

| 컬럼 | 타입 | 설명 |
|---|---|---|
| `date` | DATE | 거래일 |
| `stock_code` | STR(6) | 종목코드 |
| `close` | FLOAT | 종가 |
| `open`, `high`, `low` | FLOAT | (선택) |
| `volume` | INT | 거래량 |
| `value_traded` | FLOAT | 거래대금(원) |
| `market_cap` | FLOAT | 시가총액 |

PK: (date, stock_code). 활용 섹션: §2, §5, §6, §7.

### 3-3. flow_daily — 일별 투자자 순매수 (신규) ✗

| 컬럼 | 타입 | 설명 |
|---|---|---|
| `date` | DATE | 거래일 |
| `stock_code` | STR(6) | |
| `flow_foreign` | FLOAT | 외국인 순매수(원) |
| `flow_institution` | FLOAT | 기관 순매수 |
| `flow_individual` | FLOAT | 개인 순매수 |

PK: (date, stock_code). 활용: §2 `외국인+기관 수급`, §5 차트, §6 일별 수급.

### 3-4. short_balance_daily — 공매도 잔고 (신규) ✗

| 컬럼 | 타입 | 설명 |
|---|---|---|
| `date` | DATE | |
| `stock_code` | STR(6) | |
| `short_balance_ratio` | FLOAT | 공매도잔고/상장주식수 (%) |
| `short_balance_shares` | INT | (선택) |

활용: §7-Short.

### 3-5. theme_index_daily — 테마 지수 (계산 산출) ✗

테마별 일별 수익률·지수. 동등가중(equal-weight) 또는 시총가중(value-weight) 두 버전 가능.

| 컬럼 | 타입 | 설명 |
|---|---|---|
| `date` | DATE | |
| `theme_id` | STR | `standard_theme_id` |
| `theme_ret` | FLOAT | 일별 수익률(테마 구성종목 평균) |
| `theme_index` | FLOAT | 누적지수(기준일=100) |
| `n_constituents` | INT | 산정에 포함된 종목 수 |
| `weighting` | STR | "equal" / "value" |

활용: §0 상승테마비율, §1 Top/Bottom & Heatmap, §2 1W/1M, §6 3M 추이.
계산식: `theme_ret_t = mean( pct_change(close_{stock_code in theme_t}) )` (equal) 또는
`Σ w_i × r_i, w_i = market_cap_i / Σ market_cap` (value).

### 3-6. catalyst_news — 뉴스/이벤트 (신규) ✗

| 컬럼 | 타입 | 설명 |
|---|---|---|
| `date` | DATE | 게재일 |
| `theme_id` | STR | 매핑된 표준 테마 |
| `category` | STR | 정책/실적/수주/공급망/규제/M&A/제품출시 등 |
| `weight` | FLOAT | 카테고리·매체 가중치 |
| `headline` | TEXT | 헤드라인 |
| `url` | TEXT | (선택) |

활용: §4 Catalyst Score, §0 과열 경보.
Catalyst Score 산식 제안:
`catalyst_score_theme = Σ_news (weight × decay(now - date))` (7일 윈도, decay = exp(-Δd/τ))

### 3-7. theme_etf_mapping — 테마↔대표 ETF (현재 raw 활용) ◐

현재 `data/raw/etf/theme_list_etf_*_raw.xlsx`에 ETF명(keyword)별 구성종목이 들어있음.
이를 역으로 집계해 **테마 ↔ 대표 ETF(들)** 매핑 표를 추출하면 §2 `ETF` 컬럼을 채울 수 있다.

| 컬럼 | 타입 | 설명 |
|---|---|---|
| `theme_id` | STR | 표준 테마 |
| `etf_code` | STR(6) | ETF 종목코드 |
| `etf_name` | STR | 예: TIGER 2차전지 |
| `overlap_score` | FLOAT | 테마 구성종목 ↔ ETF 구성종목 자카드 등 유사도 |
| `is_representative` | BOOL | 대표 ETF 여부 (overlap_score Top1) |

### 3-8. theme_stage_weekly — 라이프사이클 분류 (계산 산출) ✗

§3 결과를 캐싱한 테이블.

| 컬럼 | 타입 | 설명 |
|---|---|---|
| `week_end` | DATE | 분류 기준 주차 종료일 |
| `theme_id` | STR | |
| `momentum_score` | FLOAT | 1W·1M 수익률 표준화 |
| `catalyst_score` | FLOAT | §3-6에서 가져옴 |
| `crowding_score` | FLOAT | 개인 비중·회전율·변동성 결합 |
| `stage` | STR | Leadership / Acceleration / Cooling / Crowded |

활용: §0 주도 Stage / 과열 경보, §6 헤더, §1 진단 코멘트.

---

## 4. 주간 산출 테이블 (리포트가 직접 읽는 표)

리포트 생성 코드가 한 번의 read로 각 섹션을 채우도록, 아래 7개 테이블을 매주 일괄 산출한다.
저장 위치 제안: `data/processed/report/{week_end}/`.

### 4-1. `weekly_kpi.csv` (§0)
컬럼: `week_end, kospi_1w_pct, kosdaq_1w_pct, theme_up_ratio_1w, dominant_stage, overheat_theme`

### 4-2. `theme_league_table.csv` (§2)
컬럼: `week_end, rank, theme_id, theme_name_kr, theme_category, ret_1w, ret_1m,
n_stocks, n_up_stocks_1w, top5_value_traded_1w, top5_ret_1w, breadth_concentration,
flow_foreign_inst_1w, is_representative, representative_etf`

### 4-3. `theme_lifecycle.csv` (§3, §6 헤더용)
컬럼: `week_end, theme_id, momentum_score, catalyst_score, crowding_score, stage`

### 4-4. `theme_catalyst_score.csv` (§4)
컬럼: `week_end, theme_id, theme_name_kr, catalyst_score,
score_policy, score_earnings, score_order, score_supply, score_regul, headline_summary`

### 4-5. `theme_breadth_flow.csv` (§5)
컬럼: `week_end, theme_id, theme_name_kr, ret_1w, up_ratio, diffusion,
flow_foreign_inst_1w, flow_foreign_1w, flow_inst_1w, flow_indiv_1w`

### 4-6. `theme_deepdive_top5.csv` (§6)
컬럼: `week_end, theme_id, rank_in_theme, stock_code, stock_name,
inclusion_reason, ret_1w, value_traded_share, flow_1w_foreign_inst, mkt_cap`
+ 보조 시계열 `theme_index_3m_{theme_id}.csv` (date, theme_index) — 3개월 추이용
+ 보조 시계열 `theme_flow_daily_{theme_id}.csv` (date, flow_inst, flow_foreign, flow_indiv) — 주간 수급 차트

### 4-7. `long_short_signal.csv` (§7)
- Long(Top 15): `week_end, side=long, rank, stock_code, stock_name, n_themes, key_themes, ret_1w`
- Short(Top 15): `week_end, side=short, rank, stock_code, stock_name, theme_name_kr, sb_chg_1w_pp, ret_1w`
(한 파일 + side 컬럼, 또는 두 파일로 분리 모두 가능)

---

## 5. 파이프라인 제공 ✓ vs 부족 ✗ 매트릭스

리포트 컬럼/지표 단위 비교. **현재 파이프라인** = `weekly-theme-report` 가 산출 가능.

| 리포트 항목 | 단위 | 파이프라인 제공? | 보충 필요 데이터 | 비고 |
|---|---|:-:|---|---|
| 표준 테마 ID·한글명·카테고리 | 테마 | ✓ | – | `standard_theme_id` 등 |
| 테마별 구성종목 + 편입사유 | 테마-종목 | ✓ | – | `inclusion_reason` (finup·alpha 풍부) |
| 테마별 종목수 (관련종목수) | 테마 | ✓ | – | coverage `n_stocks` |
| 다중테마 노출 종목 (Long Signal) | 종목 | ✓ | – | master를 stock_code로 group |
| 종목별 대표 시장(KOSPI/KOSDAQ) | 종목 | ◐ | 보강 mapping | normalize 시 `market` 일부 채움 (raw에 없으면 UNKNOWN) |
| 테마 대표 ETF | 테마 | ◐ | etf raw 가공 | 현재 etf raw 보유 → §3-7 매핑 산출 필요 |
| 1W / 1M 수익률 (테마/종목/지수) | 테마/종목 | ✗ | **price_daily** | |
| 상승종목 수 | 테마 | ✗ | **price_daily** + Theme Master | |
| Top5 거래대금 / 상승률 | 테마 | ✗ | **price_daily** + Theme Master | |
| Breadth(대장주집중도) / Diffusion / 상승비율 | 테마 | ✗ | **price_daily** + Theme Master | |
| 외국인 / 기관 / 개인 수급 | 종목→테마 | ✗ | **flow_daily** | |
| 공매도 잔고 / 잔고변화 | 종목 | ✗ | **short_balance_daily** | §7-Short |
| 테마 지수 (1W/1M/3M) | 테마 | ✗ | price_daily에서 계산 | §3-5 |
| Catalyst Score / 카테고리별 점수 / 헤드라인 | 테마 | ✗ | **catalyst_news** | §4 |
| Stage 분류 (Leadership 등) | 테마 | ✗ | momentum + catalyst + crowding 결합 | §3-8 |
| 진단 코멘트 자동 문장 | 텍스트 | ✗ | 룰 기반 생성기 | §1, §5, §6 |
| KOSPI / KOSDAQ 1W | 지수 | ✗ | 지수 일별 종가 | §0 |
| 상승 테마 비율 | KPI | ✗ | theme_index_daily | §0 |
| 과열 경보 / 주도 Stage | KPI | ✗ | theme_stage_weekly | §0 |

요약:
- **테마-종목 매핑 축은 파이프라인이 완전 제공** (✓).
- **시세·수급·공매도·뉴스 축은 전부 부족** (✗) — 외부 데이터 도입이 다음 단계.
- **분류·점수·코멘트는 계산 산출** — 외부 데이터가 들어오면 본 파이프라인의 표준 테마 ID로
  join 하여 매주 산출하면 됨.

---

## 6. 권장 디렉터리/모듈 추가 (제안만, 코드 변경 없음)

```
weekly-theme-report/
├─ data/
│  ├─ ext/                       # 외부 raw (시장계 데이터)
│  │  ├─ price/                  # data vendor → price_daily_{date}.parquet
│  │  ├─ flow/                   # flow_daily_{date}.parquet
│  │  ├─ short/                  # short_balance_daily_{date}.parquet
│  │  ├─ index/                  # KOSPI/KOSDAQ index
│  │  └─ news/                   # catalyst_news_{date}.parquet
│  └─ processed/
│     ├─ master/                 # (현재) Theme Master
│     ├─ derived/                # theme_index_daily, theme_etf_mapping
│     └─ report/{week_end}/      # 4장에서 정의한 7개 산출 테이블
└─ src/
   └─ report/
      ├─ build_theme_index.py    # price_daily → theme_index_daily
      ├─ build_etf_mapping.py    # etf raw → theme_etf_mapping
      ├─ build_league_table.py   # §2
      ├─ classify_stage.py       # §3 / §3-8
      ├─ score_catalyst.py       # §4
      ├─ build_breadth_flow.py   # §5
      ├─ build_deepdive.py       # §6 (테마별)
      ├─ build_signals.py        # §7 Long/Short
      └─ run_weekly.py           # 주간 일괄 실행 + 검증
```

---

## 7. 주간 실행 흐름 (개념)

```
[월간/분기 단위]                    [주간 단위]
crawl_finup/alpha/naver  ─┐       ┌─ price_daily ──┐
classify_fnguide          ├─→ Theme ├─ flow_daily ──┤
ingest etf                ┘  Master ├─ short_balance┤
                                     ├─ catalyst_news┘
                                     │
                          ┌──────────┴──────────┐
                          │  src/report/* (weekly)
                          │  → data/processed/report/{week_end}/*
                          └──────────┬──────────┘
                                     ↓
                       DOCX/HTML 리포트 자동 생성
```

매주 산출은 `week_end` 기준(주 마지막 영업일). 모든 테이블에 `week_end` 컬럼을 두어
주간 스냅샷이 누적 보관되도록 한다.

---

## 8. 식별자 규칙 (Join Keys)

- **종목**: `stock_code` 6자리 문자열 (Theme Master 표준 — A 접두 제거, zero-pad).
- **테마**: `theme_id` = `standard_theme_id` (`HBM`, `OBESITY` 등 영문대문자).
  표시는 `standard_theme_name_kr` (`HBM`, `비만치료제` 등).
- **주차**: `week_end` = ISO 주의 마지막 영업일 (KRX 캘린더 기준, YYYY-MM-DD).
- 외부 시계열 join: `(date, stock_code)`, 테마 집계는 Theme Master로 종목→테마 attach 후 group.

---

## 9. 검증 항목 (주간 산출 후)

- 테마 수 / 종목 수 / 주차 = 직전 주 ±X% 이내 (이상치 자동 경고).
- League Table 상위/하위 진입·이탈 diff.
- Master 미매핑(UNKNOWN) 테마 비중.
- §6 Top5 종목이 모두 살아있는지(`is_active`), `inclusion_reason` 누락 여부.
- §7-Long의 `n_themes >= 3` 조건 등 임계값 충족 여부.

(기존 `validate_theme_master.py` / `validate_crawl.py` 와 동일 패턴으로 weekly 검증 모듈 추가
권장 — 본 문서 범위 외.)

---

## 부록 A — 섹션-컬럼-소스 단일 매트릭스 (요약)

| 섹션 | 소스 1: Theme Master | 소스 2: price_daily | 소스 3: flow_daily | 소스 4: short_balance | 소스 5: catalyst_news | 산출 캐시 |
|---|:-:|:-:|:-:|:-:|:-:|:-:|
| §0 KPI | – | ● (지수/테마) | – | – | ● (과열 경보) | theme_stage_weekly |
| §1 Overview | – | ● | – | – | – | theme_index_daily |
| §2 League | ● | ● | ● | – | – | theme_etf_mapping |
| §3 Lifecycle | – | ● | ● | – | ● | theme_stage_weekly |
| §4 News Flow | ● (테마ID) | – | – | – | ● | theme_catalyst_score |
| §5 Breadth/Flow | ● | ● | ● | – | – | – |
| §6 Deep Dive | ● | ● | ● | – | – | theme_index_daily |
| §7-Long | ● | ● | – | – | – | – |
| §7-Short | ● | ● | – | ● | – | – |

● = 해당 섹션에 필요한 데이터 소스.
