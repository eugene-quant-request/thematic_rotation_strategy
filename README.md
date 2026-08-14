# 주간 테마 로테이션 (Weekly Theme Rotation)

테마 로테이션 전략의 **리서치 문서**와, 그 전략을 매주 자동 산출하는 **데이터 파이프라인**을
한 폴더에 모아둔 작업 공간이다.

```
theme_rotation_report/
├─ Theme_Rotation_Deck_2026-08-14.html      # ★ 발표용 덱 32장 (완성본, 인쇄 시 1장=1페이지)
├─ 테마로테이션_발표스크립트_60분.pdf       # ★ 발표 당일 손에 드는 스크립트 (A4 37p)
├─ 발표스크립트_60분.md                     # 위 PDF 의 원본 (수정은 여기서)
├─ tools/md2script.py                       # 위 md → 인쇄용 HTML 변환기
├─ PPT_기획_목차_및_프롬프트.md             # 위 덱의 목차 설계 + 생성 프롬프트 5종
├─ Thematic_Rotation_InDepth_Report.md      # 전략 In-depth 리서치 (10장) — 이론·프레임워크
├─ Thematic_Rotation_TOC_2026-06-28.html    # 위 리서치의 목차 슬라이드
├─ Thematic_Rotation_Deck_2026-06-27.html   # 발표용 덱 (초안)
├─ Thematic_Rotation_Deck_charts_2026-06-27.html
├─ Thematic_Rotation_Report_Draft_2026-06-28.html  # 엔진 중심 리포트 초안 (Part I~VIII)
├─ Weekly_Theme_Rotation_Report_Mock_v6.html      # 주간 리포트 목업 (§0~§10 풀세트)
├─ AI_교차검증_해결책_제안.md               # 데이터 신뢰성/거버넌스 개선안
└─ weekly-theme-report/                     # ★ 파이프라인 본체 (아래 참조)
```

## 발표 덱 사용법

`Theme_Rotation_Deck_2026-08-14.html` 은 외부 의존성이 없는 단일 파일이다. 브라우저로 열면 된다.

| 버튼 | 하는 일 |
|---|---|
| **발표자 노트** | 슬라이드마다 붙은 발표 스크립트를 펼친다 (인쇄에는 안 나온다) |
| **화면 맞춤** | 창 너비에 맞춰 축소 / 원본 100% 를 토글한다 |
| **인쇄 / PDF** | 1슬라이드 = 1페이지(1280×720px)로 출력. 대상을 "PDF로 저장", 여백 "없음", **배경 그래픽 켜기** |

PPTX 가 필요하면 위 PDF 를 PowerPoint 에서 열거나 변환 도구를 쓴다.

### 발표 스크립트 PDF 재생성

스크립트를 고칠 때는 `발표스크립트_60분.md` 를 수정하고 아래를 실행한다.

```powershell
python tools\md2script.py 발표스크립트_60분.md $env:TEMP\script.html
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --headless --disable-gpu `
  --no-pdf-header-footer --print-to-pdf="테마로테이션_발표스크립트_60분.pdf" "file:///$env:TEMP/script.html"
```
슬라이드에 `[데이터 삽입]` 로 비워둔 자리는 백테스트 성과·TE↔λ 매핑·상관 히트맵 등
**검증 조건을 충족하는 실측치가 나오기 전까지 의도적으로 비워둔 칸**이다.

## weekly-theme-report — 파이프라인 3계층

| 계층 | 하는 일 | 핵심 모듈 |
|---|---|---|
| **① 테마 정의** | 5개 소스(Finup·AlphaSquare·FnGuide·Naver·ETF) 크롤 → 표준화 → **Theme Master** 생성 (Macro 12 × Sub 52) | `crawler/`, `src/normalize_theme_source.py`, `src/merge_theme_sources.py`, `src/run_theme_master_pipeline.py` |
| **② 시장 데이터** | Quantiwise 시세·수급·공매도 + Naver 뉴스 API → **DuckDB(`market.duckdb`)** 증분 적재, 테마지수·ETF매핑·Catalyst Score 산출 | `src/db/*.py` |
| **③ 리포트 산출** | 주간 지표 계산 → 10종 차트 PNG + 통합 Excel (League Table / Life Cycle / News Flow / Long·Short Signal) | `src/report/*.py` |

전체 실행은 오케스트레이터 한 줄:

```powershell
python -m src.run_weekly_update                    # week_end 자동 (DB 최신 종가)
python -m src.run_weekly_update --week-end 2026-05-29
```

자세한 사용법은 [weekly-theme-report/README.md](weekly-theme-report/README.md),
데이터 스키마는 [docs/db_schema.md](weekly-theme-report/docs/db_schema.md) ·
[docs/report_data_schema.md](weekly-theme-report/docs/report_data_schema.md) 참조.

## 시작하기

```powershell
cd weekly-theme-report
python -m pip install -r requirements.txt
Copy-Item .env.example .env     # NAVER_CLIENT_ID / SECRET 채우기
```

## git 추적 정책

이 저장소는 **코드와 문서만** 추적한다. 아래는 `.gitignore` 로 제외된다.

| 제외 대상 | 이유 | 복구 방법 |
|---|---|---|
| `.env` | 자격증명 | `.env.example` 복사 후 재기입 |
| `assets/`, `rawdata/` | 원천 데이터 (수백 MB) | 로컬/OneDrive 보관 |
| `weekly-theme-report/db/*.duckdb` | DB 파일 (~130MB) | `run_weekly_update` 재적재 |
| `weekly-theme-report/data/raw`·`processed/` | 크롤 원본·중간 산출물 | 파이프라인 재실행 |
| `weekly-theme-report/output/` | 주간 차트·Excel·로그 | 파이프라인 재실행 |
| `*.docx`, `*.pdf`, `*.xlsm/xlsb` | 대용량 바이너리 | OneDrive 원본 |

> 손으로 큐레이션한 `data/mapping/*` (테마명·종목코드 매핑)는 **예외적으로 추적**한다.
> 이 파일들이 없으면 표준 테마 매핑을 처음부터 다시 만들어야 하기 때문이다.
