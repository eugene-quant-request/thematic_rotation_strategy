# 테마 로테이션 전략 PPT — 목차 설계 & 생성 프롬프트

> 코드(`weekly-theme-report/`)와 기존 문서 4종(In-depth Report / Report Draft / TOC / Mock v6)을
> 분석해 도출한 **PPT 구성안**과, 이를 실제로 생성시킬 때 쓰는 **프롬프트 모음**.

---

## 0. 자료 분석 요약 — 무엇을 가진 덱인가

기존 문서 두 갈래가 서로 다른 이야기를 하고 있고, PPT는 이 둘을 **하나의 서사**로 합쳐야 한다.

| 소스 | 성격 | 강점 | 약점 |
|---|---|---|---|
| `Thematic_Rotation_InDepth_Report.md` (10장) | 이론·운용체계 | 틸팅 수식, TE 예산, Core–Satellite 거버넌스 | 자체 엔진 얘기가 추상적 |
| `Thematic_Rotation_Report_Draft_*.html` (Part I~VIII) | 엔진·산출물 | 6팩터·Life Cycle·Weekly Report 실물 | 왜 해야 하는지(Why)가 약함 |
| `Weekly_Theme_Rotation_Report_Mock_v6.html` | 주간 리포트 목업 | 실제 화면 §0~§10 | 전략 논리가 없음 |
| `weekly-theme-report/` 코드 | 구현체 | **주장 = 코드로 증명 가능** | 문서에 반영이 덜 됨 |

**PPT의 한 줄 주장:**
> "테마 로테이션의 경쟁우위는 좋은 테마를 고르는 감이 아니라,
> **테마를 재현 가능하게 정의하고 · 리스크 예산 안에서 규율 있게 틸팅하며 · 수명주기에 따라 규칙적으로 청산하는 체계**에 있다."

이 주장을 뒷받침하는 3개 증거를 코드에서 그대로 끌어온다.
1. **정의 인프라** — 5개 소스 통합, Macro 12 × Sub 52 taxonomy, `source_count` 신뢰도
2. **측정 체계** — 6팩터 백분위 스코어, Catalyst Score(시간감쇠), Life Cycle 6단계 룰
3. **자동 산출** — 8단계 오케스트레이터 → 주간 차트 10종 + Excel, 매주 재현

---

## 1. 최종 목차 (Full 32장)

### Opening (2장)

| # | 슬라이드 | 핵심 메시지 | 시각화 |
|:-:|---|---|---|
| 1 | 표지 | 테마 로테이션 전략 — 업종 틸팅에서 테마 틸팅으로 | 타이틀 |
| 2 | Executive Summary | 4개 메시지 카드: ①확장 ②통제된 알파 ③타이밍·동적비중 ④연속선 | 4-카드 |

### Part I. Why Thematic Rotation (4장)

| # | 슬라이드 | 핵심 메시지 | 시각화 |
|:-:|---|---|---|
| 3 | GICS 업종 분류의 구조적 한계 | 기업을 단일 업종에 배타적 귀속 → 멀티섹터 테마 포착 실패 | AI 밸류체인 × GICS 섹터 매트릭스 |
| 4 | 타깃팅 오차 | "IT 오버웨이트 = AI 베팅"의 착시. 의도한 노출 ≠ 획득한 노출 | 벤다이어그램 / 비교 바 |
| 5 | 시장 구조 변화 | 테마 ETF·룰베이스 테마 인덱스의 제도화, 패시브화에 따른 알파 압력 | 타임라인 |
| 6 | 자산배분에서의 위치 | 자산군–업종 사이의 중간 계층(meso-allocation) | 계층 다이어그램 |

### Part II. 전략 프레임워크 — 수리적 골격 (4장)

| # | 슬라이드 | 핵심 메시지 | 시각화 |
|:-:|---|---|---|
| 7 | 마스터 방정식 | `w_θ = w_θ^bench + λ·Score_θ` — 업종 집합 s를 테마 집합 θ로 치환 | 수식 + before/after |
| 8 | Passive 축: 통제된 알파 | TE 예산에서 λ 역산, 종목·테마 집중도·회전율 사전 제약 | TE↔λ 매핑 표 |
| 9 | Active 축: 타이밍과 동적 비중 | 신호 강도 → λ 매핑, 변동성 타겟팅, 진입/청산 규율 | 신호→비중 플로우 |
| 10 | 왜 테마가 유리한가 | `IR = IC·√BR` — 테마 축은 베팅 수(BR)를 늘린다 + Transfer Coefficient | 개념도 |

### Part III. Theme Definition Engine — 자체 인프라 (6장) ★차별화 구간

| # | 슬라이드 | 핵심 메시지 | 시각화 |
|:-:|---|---|---|
| 11 | 문제 정의 | 소스마다 테마명이 다르다(`고대역폭메모리`/`AI 서버 메모리`) → 정의 없이는 투자 불가 | 소스별 테마명 충돌 예시 |
| 12 | 5-소스 통합 파이프라인 | Finup·AlphaSquare·FnGuide·Naver·ETF → 표준화(21컬럼) → Theme Master(19컬럼) | 파이프라인 다이어그램 |
| 13 | 2단 계층 taxonomy | **Macro 12 × Sub 52** — Macro=내러티브 회전 단위, Sub=가치사슬 위치 | 계층 트리 (BATTERY 예시) |
| 14 | 신뢰도의 정량화 | `source_count`/`source_list` → `exposure_level` = Core / Related / Peripheral | 소스 수 분포 + 3단 분류 |
| 15 | 데이터 레이어 (DuckDB) | 시세·수급·공매도·지수·뉴스·ETF를 단일 파일 DB로, 증분 UPSERT | ERD 한 장 |
| 16 | 데이터 거버넌스 | 검증 게이트(crawl/master validation), point-in-time, 단위-as-type | 3단 방어선 도식 |

### Part IV. 로테이션 지표와 Life Cycle (6장) ★차별화 구간

| # | 슬라이드 | 핵심 메시지 | 시각화 |
|:-:|---|---|---|
| 17 | 테마지수 산출 | 동일가중 일간수익률 → 누적지수(기준100), 시총 1,000억 필터 + Macro 50/Sub 30 cap | 산식 + 지수 추이 |
| 18 | 6팩터 스코어 체계 | Price · Volume · Breadth · Flow · Catalyst · Risk (모두 0~100 백분위) | 6팩터 정의 카드 |
| 19 | Catalyst Score 산식 | `Σ exp(-Δd/τ) × 매체가중` · 7카테고리(정책/실적/수주/공급망/규제/M&A/출시) | 감쇠 곡선 + 카테고리 |
| 20 | Classification Plane | X=(모멘텀+거래대금), Y=(Catalyst+Flow) 2D 평면에 전 테마 배치 | 산점도 (실물 PNG) |
| 21 | Life Cycle 6단계 | Emerging→Acceleration→Leadership→Crowded→Cooling→Reversal | 사이클 원형도 |
| 22 | Reasoning Matrix | "왜 이 단계인가"를 6팩터 히트맵으로 설명 — 블랙박스 아님 | 히트맵 (실물 PNG) |

### Part V. 운용 적용 (5장)

| # | 슬라이드 | 핵심 메시지 | 시각화 |
|:-:|---|---|---|
| 23 | Long Signal | 서로 다른 **Macro 내러티브**에 동시 노출된 종목 = 구조적 수혜 | Top 15 표 |
| 24 | Short / Underweight Signal | 공매도 잔고비율의 **주간 변화(%p)** — 수준이 아닌 변화 | Top 15 표 |
| 25 | 단계 전환의 매매 규율 | Emerging→Acceleration 편입 / Leadership→Crowded 차익 / Cooling 청산 | 전환 매트릭스 |
| 26 | Passive vs Active 적용 | 같은 스코어, 다른 λ와 리밸런싱 주기 | 2열 비교표 |
| 27 | 멀티테마 포트폴리오 관리 | 테마 간 상관·중복종목·HHI 집중도 → 클러스터 cap | 상관 히트맵 |

### Part VI. 검증과 운영 (5장)

| # | 슬라이드 | 핵심 메시지 | 시각화 |
|:-:|---|---|---|
| 28 | 백테스트 설계 원칙 | look-ahead·생존편향 제거, point-in-time 테마 구성, 거래비용 반영 | 타임라인 도식 |
| 29 | 성과·리스크 지표 | IR·TE·MDD·회전율 + 테마별 기여도 분해 | 성과 표 + 누적곡선 |
| 30 | 강건성 점검 | 파라미터 민감도, 리짐별 성과, 워크포워드 | 민감도 히트맵 |
| 31 | 주간 리포트 실물 | 매주 자동 산출: 차트 10종 + 통합 Excel + Deep Dive | 실물 화면 콜라주 |
| 32 | 자동화·한계·로드맵 | 8단계 오케스트레이터 / 4대 리스크 / Pilot→Build→Scale-up | 파이프라인 + 로드맵 |

+ Appendix: 데이터 명세 · Macro/Sub 52 전체 목록 · 산식 정의 · Compliance 문구

---

## 2. 축약판 (20장) — 발표 30분용

Part I을 2장(3,4)으로, Part II를 2장(7,9)으로 줄이고, Part VI를 3장(29,31,32)으로 압축.
**Part III·IV(자체 엔진 12장)는 줄이지 않는다** — 여기가 유일한 차별화 구간이기 때문.

`1,2 / 3,4 / 7,9,10 / 11,12,13,14,15 / 17,18,19,20,21,22 / 23,25 / 29,31,32`

---

## 3. 생성 프롬프트

### 프롬프트 A — 마스터 (덱 전체 골격 생성)

```
당신은 증권사 리서치센터의 퀀트 전략가이자 IR 덱 디자이너입니다.
"테마 로테이션(Thematic Rotation) 전략" 발표자료를 HTML 슬라이드 덱으로 만들어 주세요.

[청중]
연기금·기관 운용역 및 자산배분위원회. 퀀트 지식은 있으나 우리 엔진은 처음 봅니다.
따라서 (1) 왜 업종이 아니라 테마인가 → (2) 어떻게 재현 가능하게 정의하는가 →
(3) 무엇으로 측정·매매하는가 순서로 설득해야 합니다.

[핵심 주장 — 모든 슬라이드가 이걸 향한다]
경쟁우위는 "좋은 테마를 고르는 감"이 아니라,
테마를 재현 가능하게 정의하고 · 리스크 예산 안에서 규율 있게 틸팅하며 ·
수명주기에 따라 규칙적으로 청산하는 "운용 체계"에 있다.

[구성] 총 32장, 6개 파트 (아래 목차 그대로, 순서 변경 금지)
<여기에 위 "1. 최종 목차" 표를 그대로 붙여넣기>

[반드시 반영할 사실 — 우리 실제 구현체 기준. 임의로 바꾸지 말 것]
· 소스 5종: Finup / AlphaSquare / FnGuide / Naver Finance / ETF holdings
· taxonomy 2단: Macro 12개 × Sub 52개
  - Macro: AI인프라, AI응용, 에너지전환, 2차전지, 방산·우주항공, 헬스케어,
           전기차·모빌리티, K-소비, 조선·중공업, 정책·팩터, 디지털자산, 신기술
· 신뢰도: source_count → exposure_level = Core / Related / Peripheral
· 구성종목 필터: 시가총액 1,000억원 이상, Macro당 최대 50종목 / Sub당 최대 30종목
· 테마지수: 동일가중 일간수익률 평균 → 누적지수(기준=100)
· 6팩터(모두 0~100 백분위): Price(모멘텀) / Volume(거래대금) /
  Breadth(100 - 대장주집중도) / Flow(외국인+기관 순매수) /
  Catalyst(뉴스) / Risk(집중도 0.4 + 공매도 0.3 + 과열보너스 0.3)
· Classification Plane: X=(Price+Volume)/2, Y=(Catalyst+Flow)/2
· Life Cycle 6단계와 정의:
  Leadership   가격·거래대금·Breadth 동시 상위 + 외국인/기관 수급 확인
  Acceleration 가격 상승 + 거래대금 증가 + 뉴스 촉매 지속
  Emerging     뉴스·이벤트는 증가하나 가격·수급 확산은 초기
  Crowded      성과·뉴스 최상위이나 공매도/개인 쏠림/거래대금 과열 동반
  Cooling      가격 하락 + 거래대금 둔화 + Breadth 약화 + 수급 이탈
  Reversal     가격은 부진하나 단기 반등 + 카탈리스트 재유입
· Catalyst Score = Σ [ exp(-Δd/τ) × 매체가중 ], 기본 7일 윈도 · τ=3
  카테고리 7종: 정책/실적/수주/공급망/규제/M&A/제품출시
· Long Signal  = 서로 다른 Macro 내러티브에 동시 노출된 종목 Top 15
· Short Signal = 공매도 잔고비율의 1주 변화(%p) 상위 Top 15 (수준이 아니라 변화)
· 자동화: 8단계 오케스트레이터 1회 실행 → 차트 10종 PNG + 통합 Excel
  (적재 → 테마지수 → ETF매핑 → Catalyst → 차트 → 종목수익률 → Deep Dive)
· 틸팅 마스터 방정식: w_θ = w_θ^bench + λ · Score_θ  (λ는 TE 예산에서 역산)

[하지 말 것]
· 백테스트 수치, 자금유입 규모, 특정 종목 목표주가를 지어내지 말 것.
  숫자가 필요한데 근거가 없으면 "[데이터 삽입]" 플레이스홀더 + 필요 데이터 명시.
· "혁신적", "게임체인저" 같은 수식어 금지. 주장 → 근거 → 함의 순으로만 서술.
· 슬라이드당 텍스트 6줄 이내. 문장이 아니라 구(句)로 쓰되, 발표자 노트는 문장으로.

[출력 형식]
· 단일 HTML 파일. 16:9 (1280×720) 슬라이드를 세로로 나열, 인쇄 시 1장=1페이지.
· 외부 CDN·폰트·이미지 금지. CSS·JS 전부 인라인.
· 디자인: 화이트 배경 / 본문 #1F2937 / 보조텍스트 #6B7280 / 포인트 남색 #1F4D8A.
  Life Cycle 단계 색은 아래 고정값 사용 —
  Leadership #1F4D8A, Acceleration #2E8B6B, Emerging #7B6FE0,
  Crowded #9B3A47, Cooling #C9622B, Reversal #3F9A56, Neutral #9CA3AF
· 한글 폰트: 'Malgun Gothic', 'Pretendard', sans-serif 순 fallback.
· 각 슬라이드 하단에 발표자 노트를 <aside class="notes">로 포함 (인쇄 시 숨김).
· 좌상단 파트명 + 우하단 페이지 번호 고정.

먼저 32장의 슬라이드 제목 + 각 장의 헤드라인 메시지 한 줄만 리스트로 출력하고,
내 확인을 받은 뒤 HTML을 생성하세요.
```

### 프롬프트 B — 파트 단위 상세화 (A 승인 후 반복)

```
위 골격 중 [Part III. Theme Definition Engine, 11~16장]만 완성해 주세요.

각 슬라이드는 다음 4요소를 갖춥니다.
1) 헤드라인 — 주장 한 문장 (제목이 아니라 결론)
2) 본문 — 근거 3~4개, 각 1줄
3) 비주얼 — 아래 명세대로 인라인 SVG 또는 HTML/CSS 표로 직접 구현 (이미지 링크 금지)
4) 발표자 노트 — 그 슬라이드를 말로 어떻게 푸는지 3~5문장

[슬라이드별 비주얼 명세]
11장: 같은 개념을 소스마다 다르게 부르는 예시 3행 표
      (예: HBM ← "고대역폭메모리"(A) / "AI 서버 메모리"(B) / "HBM"(C))
12장: 좌→우 파이프라인. [5개 소스] → [normalize 21컬럼] → [merge] →
      [Theme Master 19컬럼] → [주간 리포트]. 각 단계 아래 실제 모듈명 표기.
13장: 계층 트리. BATTERY(2차전지) 아래 양극재·음극재·전해액·분리막·배터리장비·
      광물리튬·셀제조 7개 Sub. "Macro=회전 단위, Sub=가치사슬 위치"를 강조.
14장: source_count 1~5 분포 막대 + Core(≥3)/Related(2)/Peripheral(1) 3단 배지.
15장: ERD. stock_daily · market_index_daily · theme_index_daily ·
      news_articles · theme_news · theme_catalyst_daily ·
      etf_holdings · theme_etf_mapping 과 조인키(date, stock_code, theme_id).
16장: 3단 방어선 — ①단위를 타입으로 ②스키마 검증 게이트(깨지면 발간 중단)
      ③실측 vs 계산 provenance 태깅.

톤은 프롬프트 A의 규칙을 그대로 유지하고, 없는 숫자는 만들지 마세요.
```

### 프롬프트 C — 차트/도표 생성 (matplotlib)

```
아래 슬라이드용 차트를 matplotlib로 그리는 파이썬 코드를 작성해 주세요.
기존 파이프라인(weekly-theme-report)과 시각 스타일을 맞춰야 합니다.

[공통 스타일]
· 한글 폰트 'Malgun Gothic', axes.unicode_minus=False
· 배경 흰색, 상·우 spine 제거, grid alpha 0.25
· dpi=160, bbox_inches='tight', facecolor='white'
· 제목은 fig.suptitle(x=0.02, ha='left', fontweight='bold'),
  부제는 fig.text(0.02, ...) 회색(#6B7280) 한 줄
· 단계 색상은 STAGE_COLORS 고정값 사용

[요청 차트]
1. Life Cycle 6단계 원형 다이어그램 — 6단계를 시계방향 원으로 배치,
   단계 간 화살표에 전환 트리거 라벨(예: Leadership→Crowded: "Breadth 약화 + 개인 쏠림")
2. Catalyst 시간감쇠 곡선 — τ=1,3,5,7 네 곡선, x=경과일 0~14, y=weight
   τ=3일 때 7일 뒤 가중치가 약 0.10임을 주석
3. IR = IC·√BR 개념도 — x=베팅 수(BR), y=IR, IC=0.02/0.05/0.08 세 곡선.
   업종(11개)과 테마(52개) 지점을 수직선으로 표시
4. TE → λ 매핑 표 — TE 예산 1/2/3/5%에 대응하는 λ와 최대 테마 오버웨이트

데이터가 필요한 차트는 입력 DataFrame 스키마를 함수 시그니처에 명시하고,
없으면 형태를 보여주는 더미 데이터를 코드 안에 명시적으로 표시(# DUMMY)해 주세요.
```

### 프롬프트 D — 실물 산출물 삽입

```
weekly-theme-report/output/weekly_report/{week_end}/ 아래 실제 산출 PNG를
덱의 해당 슬라이드에 배치하는 방법을 정리해 주세요.

파일 → 슬라이드 매핑:
  04_lifecycle_plane.png        → 20장 Classification Plane
  05_lifecycle_stages.png       → 21장 Life Cycle 6단계
  06_reasoning_matrix_top10.png → 22장 Reasoning Matrix
  03_league_table_top15.png     → 31장 주간 리포트 실물
  07_news_flow_tracker_top10.png→ 19장 Catalyst Score
  09_breadth_diffusion_top10.png→ 18장 6팩터 (Breadth 예시)
  10_signal_lists_top15.png     → 23·24장 Long/Short Signal

요구사항:
· 덱은 외부 파일 참조가 불가하므로 PNG를 base64 data URI로 인라인하는
  파이썬 스크립트를 작성 (파일 크기 합계 16MB 이하 유지, 필요 시 리사이즈)
· 각 이미지에 "출처: 자체 파이프라인, week_end YYYY-MM-DD" 캡션 자동 삽입
· 종목명이 노출되는 이미지는 마스킹 옵션(--mask-names)을 둘 것
```

### 프롬프트 E — 팩트체크 (덱 완성 후 필수)

```
아래 HTML 덱을 검토해 주세요. 디자인이 아니라 사실관계만 봅니다.

체크리스트:
1. 코드 근거 대조 — Macro/Sub 개수, 6팩터 이름과 가중치, Life Cycle 6단계 분류 조건,
   Catalyst 산식(윈도·τ·카테고리 수), 시총 필터·종목수 cap이
   weekly-theme-report/src/config.py 및 src/report/build_lifecycle_monitor.py 와 일치하는가
2. 근거 없는 수치 — 백테스트 성과, 자금유입 규모, 시장 점유율 등
   출처 없이 등장한 숫자를 전부 열거하고 [데이터 삽입]으로 바꿀 것을 제안
3. 단위 오류 — 십억원/억원/백만원 혼용, %와 %p 혼용
   (특히 공매도는 %p 변화, 수급은 십억원)
4. 과장 표현 — "최고", "혁신적", "확실한" 등 단정 어구
5. 컴플라이언스 — 특정 종목 매수 권유로 읽히는 문장, 면책 문구 존재 여부

발견 항목을 [슬라이드 번호 / 문제 / 근거 / 수정안] 4열 표로 출력하세요.
```

---

## 4. 사용 순서

```
A(골격 확인) → B(파트별 6회 반복) → C(차트 코드) → D(실물 PNG 삽입) → E(팩트체크)
```

A에서 32장 제목·헤드라인만 먼저 받아 확정한 뒤 B로 넘어가는 것이 재작업을 가장 줄인다.
