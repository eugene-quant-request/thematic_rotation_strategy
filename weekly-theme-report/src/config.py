# -*- coding: utf-8 -*-
"""
config.py
=========
Weekly Theme Rotation Report - Theme Master 파이프라인 전역 설정.

- 모든 경로는 프로젝트 루트(=이 파일의 상위의 상위 폴더) 기준 상대경로로 계산한다.
- 표준 스키마, 마스터 스키마, 소스 목록, 테마 키워드 규칙 등 하드코딩 대신
  여기서 일괄 관리한다.
- Windows / PowerShell 환경을 고려해 pathlib만 사용한다.
"""
from __future__ import annotations

import os
from pathlib import Path

# --- .env 자동 로드 (자격증명·환경별 설정) ---
# 프로젝트 루트의 .env 파일을 일찍 로드해 둔다.
try:
    from dotenv import load_dotenv  # type: ignore
    _ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
    if _ENV_PATH.exists():
        load_dotenv(_ENV_PATH)
except Exception:
    pass  # python-dotenv 미설치 시에도 os.environ 만으로 동작

# ---------------------------------------------------------------------------
# 1. 경로 정의 (모두 PROJECT_ROOT 기준)
# ---------------------------------------------------------------------------
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
RAW_INPUT_DIR = DATA_DIR / "raw_input"          # 기존(legacy) 파일을 넣어두는 곳
PROCESSED_DIR = DATA_DIR / "processed"
NORMALIZED_DIR = PROCESSED_DIR / "normalized"
MASTER_DIR = PROCESSED_DIR / "master"
VALIDATION_DIR = PROCESSED_DIR / "validation"
MAPPING_DIR = DATA_DIR / "mapping"

SRC_DIR = PROJECT_ROOT / "src"
CRAWLER_DIR = PROJECT_ROOT / "crawler"
OUTPUT_DIR = PROJECT_ROOT / "output"
LOG_DIR = OUTPUT_DIR / "logs"

# 기존(legacy) 파일이 들어있을 수 있는 외부 폴더. 프로젝트 폴더의 형제 'assets' 폴더.
# (예: .../theme_rotation_report/assets) 존재하지 않으면 ingest 단계에서 무시된다.
EXTERNAL_ASSETS_DIR = PROJECT_ROOT.parent / "assets"

# 매핑 파일 경로
SOURCE_COLUMN_MAPPING_YAML = MAPPING_DIR / "source_column_mapping.yaml"
THEME_NAME_MAPPING_XLSX = MAPPING_DIR / "theme_name_mapping.xlsx"
STOCK_CODE_MAPPING_XLSX = MAPPING_DIR / "stock_code_mapping.xlsx"

# Finup 테마 누적 레지스트리(자동 관리 상태 파일).
# SSE에서 시간에 따라 회전 노출되는 테마(keywordIdx)를 매 실행마다 누적 저장하여
# 크롤 커버리지를 점진적으로 넓힌다. (theme_list_finup_*_raw.xlsx 패턴과 겹치지 않게 명명)
FINUP_THEME_REGISTRY = RAW_DIR / "finup" / "finup_theme_registry.xlsx"

# ---------------------------------------------------------------------------
# 2. 소스 정의
# ---------------------------------------------------------------------------
# 파이프라인이 처리하는 표준 소스 키(소문자)
SOURCES = ["finup", "alpha", "fnguide", "naver", "etf"]

# 자동 크롤링 대상(월간). crawler/crawl_{source}.py 가 실제 크롤러로 구현됨.
CRAWL_SOURCES = ["alpha", "finup", "naver"]

# 크롤 결과 자동검증 임계값(전회 대비 급감 등 이상 탐지)
CRAWL_DROP_WARN_RATIO = 0.30          # 테마/행 수가 전회 대비 30% 이상 감소하면 WARN
CRAWL_MISSING_NAME_WARN_RATIO = 0.10  # 종목명 누락 비율 10% 초과 시 WARN
CRAWL_BADCODE_WARN_RATIO = 0.05       # 종목코드 형식오류 비율 5% 초과 시 WARN
CRAWL_MIN_ROWS = 1                     # 이보다 적으면 FAIL(빈 결과)
# 수동 업데이트 대상(분기). 크롤링하지 않고 기존 raw/원본을 재사용한다.
#   - etf     : ETF holdings (수동 ingest)
#   - fnguide : 주요제품 매출분석 export -> classify_fnguide.py 로 분류
MANUAL_SOURCES = ["etf", "fnguide"]

# 소스별 raw 폴더 매핑
def raw_dir_for(source: str) -> Path:
    """source 키에 해당하는 raw 폴더 경로를 반환한다."""
    return RAW_DIR / source


# 소스별 normalized 폴더 매핑 (data/processed/normalized/{source}/)
def normalized_dir_for(source: str) -> Path:
    """source 키에 해당하는 normalized 폴더 경로를 반환한다."""
    return NORMALIZED_DIR / source


# normalized 동일 소스·동일 날짜 병합 시 중복 판단 키(타임스탬프 제외한 식별 컬럼)
NORMALIZED_DEDUP_KEYS = [
    "source", "source_theme_name", "sub_theme_id", "stock_code", "stock_name",
]

# 파일을 읽을 때 시도할 인코딩 후보 (CSV용). xlsx/pkl은 인코딩 무관.
ENCODING_CANDIDATES = ["utf-8-sig", "utf-8", "cp949", "euc-kr"]

# raw로 저장할 때 표준 확장자
RAW_OUTPUT_EXT = "xlsx"

# ---------------------------------------------------------------------------
# 3. 표준 스키마 (normalized 단계 — sub-theme 단위로 한 행씩)
# ---------------------------------------------------------------------------
# 2026-06 재설계: standard_theme_* → sub_theme_*  + macro_theme_* 추가
STANDARD_COLUMNS = [
    "crawl_date",
    "source",
    "source_theme_name",
    "sub_theme_id",          # 신규(구 standard_theme_id 대체)
    "sub_theme_name_kr",     # 신규
    "macro_theme_id",        # 신규: sub 의 parent
    "macro_theme_name_kr",   # 신규
    "stock_code",
    "stock_name",
    "market",
    "source_stock_name",
    "source_stock_code",
    "theme_role",
    "exposure_level",
    "source_weight",
    "source_rank",
    "inclusion_reason",
    "url",
    "is_active",
    "note",
    "created_at",
    "updated_at",
]

# ---------------------------------------------------------------------------
# 4. 마스터 스키마 (merge 후 sub-theme × stock 단위 1행)
# ---------------------------------------------------------------------------
MASTER_COLUMNS = [
    "crawl_date",
    "sub_theme_id",
    "sub_theme_name_kr",
    "macro_theme_id",
    "macro_theme_name_kr",
    "stock_code",
    "stock_name",
    "market",
    "source_count",
    "source_list",
    "source_theme_name_list",
    "theme_role",
    "exposure_level",
    "source_weight_avg",
    "source_rank_min",
    "inclusion_reason",
    "is_active",
    "need_review",
    "note",
    "created_at",
    "updated_at",
]

# exposure_level 추정 임계값 (source_count 기준)
EXPOSURE_CORE_MIN_SOURCES = 3       # >= 3 -> Core 후보
EXPOSURE_RELATED_MIN_SOURCES = 2    # == 2 -> Related 후보
# 그 외(==1) -> Peripheral 후보

# 테마 구성종목 최소 시가총액 (단위: 십억원 = krw bil, 1000억 = 100)
# load_theme_constituents() 가 stock_daily 의 최신 market_cap 으로 자동 필터링.
# 상장폐지 종목은 시총 NULL 이라 자동 제외. 0 이면 필터 미적용.
MIN_MARKET_CAP_BN = 100.0

# 종목수 캡 — 2단 계층별 별도 적용 (시총 내림차순 Top N)
# 매크로 cap: 한 macro 안에서 모든 sub 구성종목 합집합을 시총 Top N 으로 자름
# 서브  cap: 각 sub 안에서 시총 Top N 으로 자름
MAX_STOCKS_PER_MACRO = 50
MAX_STOCKS_PER_SUB   = 30

# ---------------------------------------------------------------------------
# Weekly Report 기준일 (week_end) 설정
# ---------------------------------------------------------------------------
# WEEKLY_REPORT_WEEK_END:
#   None  → 자동 (DB stock_daily.close 의 최신 거래일)
#   "YYYY-MM-DD" 문자열 → 그 날짜로 고정 (요일 무관)
#
# 예) 토요일 6/7에 리포트 쓰는데 "이번주 마감 = 6/5(금)" 으로 못 박고 싶다면
#     WEEKLY_REPORT_WEEK_END = "2026-06-05"
#
# CLI `--week-end` 가 가장 우선 → config 값 → 자동 순서로 적용된다.
# 단위: 1W return·주간 합산 모두 "week_end 종가 vs 7일 전 종가" + "그 사이 거래일 합산"
# 으로 계산되므로, week_end 가 무슨 요일이든 5거래일 윈도우가 유지된다.
WEEKLY_REPORT_WEEK_END: str | None = None


def resolve_week_end(cli_value: "str | None" = None,
                     conn=None) -> "object":
    """week_end 우선순위 해석: CLI > config > 자동(DB latest close).

    Parameters
    ----------
    cli_value : "YYYY-MM-DD" or None
        CLI/함수 호출자가 명시한 값.
    conn : duckdb connection (선택)
        자동 모드일 때 stock_daily 최신 close 날짜를 조회하기 위해 필요.

    Returns
    -------
    datetime.date
    """
    from datetime import date, datetime  # 지연 import (순환 회피)
    def _parse(s: str):
        return datetime.strptime(s, "%Y-%m-%d").date()

    if cli_value:
        return _parse(cli_value)
    if WEEKLY_REPORT_WEEK_END:
        return _parse(WEEKLY_REPORT_WEEK_END)
    if conn is None:
        raise RuntimeError(
            "resolve_week_end: 자동 모드인데 conn 이 None — "
            "CLI 인자나 config.WEEKLY_REPORT_WEEK_END 를 지정하세요.")
    # 진짜 거래일만 선택: close + value_traded 둘 다 있는 최신 날짜.
    # (Quantiwise 가 휴장일에도 close 를 forward-fill 하는 경우 방지)
    r = conn.execute("""
        SELECT MAX(date) FROM stock_daily
        WHERE close IS NOT NULL AND value_traded IS NOT NULL
    """).fetchone()
    if not r or r[0] is None:
        # 폴백: value_traded 가 모두 NULL 인 시드 DB 라면 close 기준만
        r = conn.execute(
            "SELECT MAX(date) FROM stock_daily WHERE close IS NOT NULL"
        ).fetchone()
    if not r or r[0] is None:
        raise RuntimeError("stock_daily 가 비어 있어 week_end 자동 추정 불가.")
    v = r[0]
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return _parse(str(v)[:10])

VALID_EXPOSURE_LEVELS = ["Core", "Related", "Peripheral", "Unknown"]
VALID_MARKETS = ["KOSPI", "KOSDAQ", "KONEX", "ETF", "UNKNOWN"]

# ---------------------------------------------------------------------------
# 5. 기존(legacy) 파일명 -> source 추정 규칙
#    section 13. 기존 파일 처리
# ---------------------------------------------------------------------------
# 파일명(소문자, 확장자 제외)에 아래 키워드가 포함되면 해당 source로 추정한다.
# 위에서부터 순서대로 검사하며 처음 매칭되는 것을 사용한다.
LEGACY_FILENAME_SOURCE_RULES = [
    ("theme_list_alpha", "alpha"),
    ("theme_list_etf", "etf"),
    ("theme_list_finup", "finup"),
    ("theme_list_naver", "naver"),
    ("theme_list_fnguide", "fnguide"),
    ("all_portfolio_df", "etf"),       # 포트폴리오/ETF 구성 성격 -> etf
    ("theme_list_total", "legacy_total"),
    ("alpha", "alpha"),
    ("finup", "finup"),
    ("naver", "naver"),
    ("fnguide", "fnguide"),
    ("etf", "etf"),
]

# legacy_total / portfolio 처럼 표준 소스가 아닌 키는 normalize 대상에서 제외한다.
NON_STANDARD_SOURCES = ["legacy_total", "portfolio", "total"]

# 일반 ingest가 아니라 전용 처리기를 거치는 소스.
# fnguide: 원본이 '주요제품 매출분석' 양식이라 classify_fnguide.py가 별도로 파싱/분류한다.
SPECIAL_INGEST_SOURCES = ["fnguide"]

# ---------------------------------------------------------------------------
# 외부 서비스 자격증명 (.env 또는 환경변수)
# ---------------------------------------------------------------------------
def get_secret(name: str, default: str = "") -> str:
    """환경변수에서 값을 안전하게 읽는다(빈 값은 default)."""
    val = os.environ.get(name, "")
    return val if val else default


def naver_news_credentials() -> tuple[str, str]:
    """(client_id, client_secret) 반환. 없으면 빈 문자열."""
    return get_secret("NAVER_CLIENT_ID"), get_secret("NAVER_CLIENT_SECRET")


# 네이버 뉴스 호출 옵션(기본값)
NAVER_NEWS_DISPLAY = int(get_secret("NAVER_NEWS_DISPLAY", "100"))
NAVER_NEWS_MAX_PAGES = int(get_secret("NAVER_NEWS_MAX_PAGES", "5"))
NAVER_NEWS_DAILY_LIMIT = int(get_secret("NAVER_NEWS_DAILY_LIMIT", "25000"))

# 읽을 수 있는 확장자 우선순위
SUPPORTED_INPUT_EXTS = [".xlsx", ".xls", ".csv", ".pkl"]

# ---------------------------------------------------------------------------
# 6. Macro 테마 정의 (12개 — 상위 분류, narrative 회전 단위)
# ---------------------------------------------------------------------------
# 각 macro 안에 여러 sub 가 모여 가치사슬을 형성한다.
MACRO_THEMES: dict = {
    "AI_INFRA":      {"name_kr": "AI 인프라",         "order": 1},
    "AI_APP":        {"name_kr": "AI 응용",           "order": 2},
    "ENERGY":        {"name_kr": "에너지 전환",       "order": 3},
    "BATTERY":       {"name_kr": "2차전지",           "order": 4},
    "DEFENSE":       {"name_kr": "방산·우주항공",     "order": 5},
    "HEALTHCARE":    {"name_kr": "헬스케어",          "order": 6},
    "EV_MOBILITY":   {"name_kr": "전기차·모빌리티",   "order": 7},
    "K_CONSUMER":    {"name_kr": "K-소비",            "order": 8},
    "SHIPBUILDING":  {"name_kr": "조선·중공업",       "order": 9},
    "POLICY":        {"name_kr": "정책·팩터",         "order": 10},
    "DIGITAL_ASSET": {"name_kr": "디지털자산",        "order": 11},
    "EMERGING":      {"name_kr": "신기술",            "order": 12},
    "UNKNOWN":       {"name_kr": "미분류",            "order": 99},
}

# ---------------------------------------------------------------------------
# 7. Sub 테마 정의 (52개 — 가치사슬·세분 narrative 단위)
# ---------------------------------------------------------------------------
# 각 sub 는 정확히 하나의 macro 에 속한다.
# `keywords` 는 source_theme_name 매칭 룰 — 키워드 중 하나라도 부분일치하면 그 sub.
# 우선순위: dict 순서가 곧 룰 적용 순서. 좀 더 구체적인 키워드를 앞에 둔다
# (예: '양극재' → BATT_CATHODE 가 '2차전지' → BATT_CELL 보다 먼저 검사됨).
SUB_THEMES: dict = {
    # ─── AI_INFRA (6) ────────────────────────────────────────────────────
    "HBM": {"macro": "AI_INFRA", "name_kr": "HBM 메모리",
            "keywords": ["HBM", "고대역폭", "AI메모리", "AI 메모리",
                         "AI 서버 메모리"]},
    "AI_SEMI": {"macro": "AI_INFRA", "name_kr": "AI 반도체",
                "keywords": ["AI반도체", "AI 반도체", "AI 가속기", "AI가속기",
                             "엔비디아", "NVIDIA", "GPU", "NPU",
                             "온디바이스AI", "온디바이스 AI", "시스템반도체",
                             "팹리스"]},
    "SEMI_EQUIPMENT": {"macro": "AI_INFRA", "name_kr": "반도체 장비",
                       "keywords": ["반도체 장비", "반도체장비", "전공정 장비",
                                    "전공정장비", "노광", "식각 장비",
                                    "CMP 장비", "증착 장비"]},
    "SEMI_MATERIAL": {"macro": "AI_INFRA", "name_kr": "반도체 재료",
                      "keywords": ["반도체 재료", "반도체재료", "포토레지스트",
                                   "CMP 슬러리", "식각액", "프리커서",
                                   "반도체 화학소재", "반도체 부품"]},
    "FOUNDRY_PKG": {"macro": "AI_INFRA", "name_kr": "파운드리·후공정",
                    "keywords": ["파운드리", "후공정", "패키징", "OSAT",
                                 "PCB", "FCBGA", "FC-BGA",
                                 "어드밴스드 패키징", "기판"]},
    "DATACENTER": {"macro": "AI_INFRA", "name_kr": "데이터센터·서버",
                   "keywords": ["데이터센터", "서버", "냉각", "수냉", "IDC"]},

    # ─── AI_APP (4) ──────────────────────────────────────────────────────
    "AI_AGENT": {"macro": "AI_APP", "name_kr": "AI Agent",
                 "keywords": ["AI에이전트", "AI Agent", "AI 에이전트",
                              "에이전트 AI", "LLM", "생성형AI", "생성형 AI",
                              "ChatGPT", "RAG", "AI 서비스", "AI 솔루션"]},
    "HUMANOID": {"macro": "AI_APP", "name_kr": "휴머노이드",
                 "keywords": ["휴머노이드", "humanoid", "Humanoid",
                              "협동로봇", "지능형로봇", "로봇"]},
    "AUTONOMOUS": {"macro": "AI_APP", "name_kr": "자율주행",
                   "keywords": ["자율주행", "자율 주행", "ADAS",
                                "자율주행차"]},
    "MEDICAL_AI": {"macro": "AI_APP", "name_kr": "의료 AI",
                   "keywords": ["의료AI", "의료 AI", "디지털 헬스케어",
                                "디지털헬스케어", "AI 진단", "AI 영상진단"]},

    # ─── ENERGY (6) ──────────────────────────────────────────────────────
    "SMR": {"macro": "ENERGY", "name_kr": "원전·SMR",
            "keywords": ["원전", "SMR", "소형모듈원전", "원자력",
                         "원전해체"]},
    "POWER_GRID": {"macro": "ENERGY", "name_kr": "전력기기·송배전",
                   "keywords": ["전력기기", "송배전", "변압기", "전선",
                                "전력인프라", "그리드", "초고압",
                                "전력 인프라"]},
    "SOLAR": {"macro": "ENERGY", "name_kr": "태양광",
             "keywords": ["태양광", "태양전지", "폴리실리콘", "PERC",
                          "TOPCon", "신재생에너지", "신재생", "재생에너지"]},
    "WIND": {"macro": "ENERGY", "name_kr": "풍력",
             "keywords": ["풍력", "해상풍력", "풍력발전"]},
    "HYDROGEN": {"macro": "ENERGY", "name_kr": "수소",
                 "keywords": ["수소", "수소에너지", "수소차", "연료전지",
                              "수전해", "그린수소"]},
    "ESS": {"macro": "ENERGY", "name_kr": "ESS·전력저장",
            "keywords": ["ESS", "전력저장", "전력저장장치"]},

    # ─── BATTERY (7) ─────────────────────────────────────────────────────
    "BATT_CATHODE": {"macro": "BATTERY", "name_kr": "양극재",
                     "keywords": ["양극재", "양극활물질", "NCM", "NCA",
                                  "LFP", "삼원계", "전구체"]},
    "BATT_ANODE": {"macro": "BATTERY", "name_kr": "음극재",
                   "keywords": ["음극재", "음극활물질", "흑연 음극",
                                "실리콘 음극"]},
    "BATT_ELECTROLYTE": {"macro": "BATTERY", "name_kr": "전해액",
                         "keywords": ["전해액", "LiPF6"]},
    "BATT_SEPARATOR": {"macro": "BATTERY", "name_kr": "분리막",
                       "keywords": ["분리막"]},
    "BATT_EQUIPMENT": {"macro": "BATTERY", "name_kr": "배터리 장비",
                       "keywords": ["배터리 장비", "2차전지 장비",
                                    "이차전지 장비", "배터리장비"]},
    "BATT_MINERAL": {"macro": "BATTERY", "name_kr": "광물·리튬",
                     "keywords": ["리튬", "니켈", "코발트", "광물자원",
                                  "광산"]},
    # 셀 제조는 가장 일반적이라 마지막 — 위에서 안 잡힌 '2차전지/배터리' 가 여기로
    "BATT_CELL": {"macro": "BATTERY", "name_kr": "셀 제조",
                  "keywords": ["배터리셀", "2차전지 셀", "2차전지셀", "전지셀",
                               "배터리 셀", "2차전지", "이차전지", "배터리",
                               "2차전지소재", "2차전지 소재", "배터리소재"]},

    # ─── DEFENSE (4) ─────────────────────────────────────────────────────
    "AEROSPACE": {"macro": "DEFENSE", "name_kr": "우주항공",
                  "keywords": ["우주항공", "우주", "위성", "발사체",
                               "항공우주", "도심항공", "UAM"]},
    "MIL_DRONE": {"macro": "DEFENSE", "name_kr": "군용 로봇·드론",
                  "keywords": ["군용 드론", "정찰드론", "공격드론",
                               "군용 로봇", "지상로봇", "K-드론", "드론"]},
    "DEFENSE_PARTS": {"macro": "DEFENSE", "name_kr": "방산 부품",
                      "keywords": ["방산 부품", "방산부품", "K-방산 부품"]},
    # 완성무기는 일반 매핑 — 마지막 순서로 두어 sub 들이 먼저 잡힘
    "DEFENSE_ARMS": {"macro": "DEFENSE", "name_kr": "완성무기",
                     "keywords": ["방산", "방위산업", "K방산", "K-방산",
                                  "무기체계", "미사일", "잠수함", "전차",
                                  "자주포", "무기", "국방"]},

    # ─── HEALTHCARE (5) ──────────────────────────────────────────────────
    "OBESITY": {"macro": "HEALTHCARE", "name_kr": "비만치료제",
                "keywords": ["비만", "GLP", "GLP-1", "다이어트치료제",
                             "비만치료", "비만치료제", "위고비"]},
    "BIOSIMILAR": {"macro": "HEALTHCARE", "name_kr": "바이오시밀러",
                   "keywords": ["바이오시밀러", "시밀러"]},
    "GENE_THERAPY": {"macro": "HEALTHCARE", "name_kr": "유전자 치료",
                     "keywords": ["유전자 치료", "유전자치료", "유전자 분석",
                                  "유전자분석", "CRISPR", "CAR-T",
                                  "세포치료", "면역항암제"]},
    "MEDICAL_DEVICE": {"macro": "HEALTHCARE", "name_kr": "의료기기",
                       "keywords": ["의료기기", "의료 기기", "임플란트",
                                    "치과", "보청기", "초음파"]},
    "VACCINE_DIAG": {"macro": "HEALTHCARE", "name_kr": "백신·진단",
                     "keywords": ["백신", "진단시약", "체외진단",
                                  "코로나19", "코로나", "진단키트"]},

    # ─── EV_MOBILITY (3) ─────────────────────────────────────────────────
    "EV_CHARGING": {"macro": "EV_MOBILITY", "name_kr": "충전 인프라",
                    "keywords": ["전기차 충전", "충전 인프라",
                                 "충전 스테이션", "급속충전"]},
    "EV_OEM": {"macro": "EV_MOBILITY", "name_kr": "완성차",
               "keywords": ["완성차", "자동차 OEM", "현대차"]},
    "EV_PARTS": {"macro": "EV_MOBILITY", "name_kr": "자동차 부품",
                 "keywords": ["자동차 부품", "자동차부품", "전기차 부품",
                              "전기차부품", "EV 부품", "차량 반도체",
                              "전기차"]},

    # ─── K_CONSUMER (4) ──────────────────────────────────────────────────
    "K_BEAUTY": {"macro": "K_CONSUMER", "name_kr": "K-뷰티",
                 "keywords": ["뷰티", "화장품", "K뷰티", "K-뷰티",
                              "코스메틱"]},
    "K_CONTENT": {"macro": "K_CONSUMER", "name_kr": "K-콘텐츠",
                  "keywords": ["콘텐츠", "엔터테인먼트", "엔터", "드라마",
                               "웹툰", "K콘텐츠", "K-콘텐츠", "K-팝",
                               "K팝", "음원"]},
    "K_FOOD": {"macro": "K_CONSUMER", "name_kr": "K-푸드",
               "keywords": ["K푸드", "K-푸드", "라면", "음식료",
                            "식품", "농심", "오리온"]},
    "DUTYFREE_TOURISM": {"macro": "K_CONSUMER", "name_kr": "면세·관광",
                         "keywords": ["면세", "관광", "여행", "카지노",
                                      "호텔"]},

    # ─── SHIPBUILDING (3) ────────────────────────────────────────────────
    "MARINE_EQUIP": {"macro": "SHIPBUILDING", "name_kr": "조선기자재",
                     "keywords": ["조선기자재", "조선 기자재", "선박부품",
                                  "선박엔진"]},
    "LNG_MARINE": {"macro": "SHIPBUILDING", "name_kr": "LNG·해양플랜트",
                   "keywords": ["LNG선", "LNG", "해양플랜트", "해양"]},
    "SHIPBUILD": {"macro": "SHIPBUILDING", "name_kr": "조선",
                  "keywords": ["조선", "조선소", "조선업"]},

    # ─── POLICY (5) ──────────────────────────────────────────────────────
    "VALUEUP": {"macro": "POLICY", "name_kr": "밸류업",
                "keywords": ["밸류업", "기업가치", "주주환원"]},
    "HOLDINGCO": {"macro": "POLICY", "name_kr": "지주사",
                  "keywords": ["지주사", "지주회사"]},
    "POLITICS": {"macro": "POLICY", "name_kr": "정치테마",
                 "keywords": ["정치테마", "대선", "이재명", "한동훈",
                              "안철수", "황교안", "이낙연", "윤석열"]},
    "LOWCARBON": {"macro": "POLICY", "name_kr": "저탄소·ESG",
                  "keywords": ["저탄소", "탄소중립", "ESG", "탄소배출권"]},
    "REITS": {"macro": "POLICY", "name_kr": "리츠·부동산",
              "keywords": ["리츠", "REITs", "REIT", "부동산"]},

    # ─── DIGITAL_ASSET (2) ───────────────────────────────────────────────
    "STABLECOIN": {"macro": "DIGITAL_ASSET", "name_kr": "스테이블코인",
                   "keywords": ["스테이블코인", "stablecoin", "USDC",
                                "USDT"]},
    "CRYPTO_PLATFORM": {"macro": "DIGITAL_ASSET", "name_kr": "가상자산 플랫폼",
                        "keywords": ["가상자산", "코인", "비트코인",
                                     "디지털자산", "블록체인", "암호화폐",
                                     "거래소"]},

    # ─── EMERGING (4) ────────────────────────────────────────────────────
    "QUANTUM": {"macro": "EMERGING", "name_kr": "양자컴퓨팅",
                "keywords": ["양자컴퓨팅", "양자 기술", "양자기술",
                             "양자컴퓨터"]},
    "OLED_DISPLAY": {"macro": "EMERGING", "name_kr": "OLED·디스플레이",
                     "keywords": ["OLED", "마이크로 LED", "마이크로LED",
                                  "디스플레이", "QD", "LCD"]},
    "TELECOM_5G": {"macro": "EMERGING", "name_kr": "5G·통신장비",
                   "keywords": ["5G", "5세대 이동통신", "6G", "통신장비"]},
    "CYBERSEC": {"macro": "EMERGING", "name_kr": "사이버 보안",
                 "keywords": ["사이버 보안", "정보 보안", "보안주",
                              "사이버 시큐리티"]},
}

# 미매핑 ID
UNKNOWN_SUB_ID = "UNKNOWN"
UNKNOWN_SUB_NAME_KR = "미분류"
UNKNOWN_MACRO_ID = "UNKNOWN"
UNKNOWN_MACRO_NAME_KR = "미분류"

# 하위호환 — 기존 코드가 'UNKNOWN_THEME_ID' 같이 참조하는 경우
UNKNOWN_THEME_ID = UNKNOWN_SUB_ID
UNKNOWN_THEME_NAME_KR = UNKNOWN_SUB_NAME_KR


# ---------------------------------------------------------------------------
# 7-1. 헬퍼 — sub_id / macro_id 변환·키워드 매칭
# ---------------------------------------------------------------------------
# 구 17 테마 ID → 신규 sub_id 매핑 (legacy theme_name_mapping.xlsx 호환)
LEGACY_SUB_ID_RENAME = {
    "BATTERY_CELL":     "BATT_CELL",
    "BATTERY_MATERIAL": "BATT_CATHODE",   # 가장 흔한 양극재로 흡수, 음극재 매핑은 키워드로
    "SHIPBUILDING":     "SHIPBUILD",
    "DEFENSE":          "DEFENSE_ARMS",
    # 나머지는 ID 동일 (HBM, AI_SEMI, AI_AGENT, HUMANOID, POWER_GRID, SMR,
    #                    SOLAR, OBESITY, BIOSIMILAR, K_BEAUTY, K_CONTENT,
    #                    DUTYFREE_TOURISM, STABLECOIN)
}


def normalize_sub_id(sub_id: str) -> str:
    """legacy ID 자동 보정 후 sub_id 반환. 알 수 없는 ID 는 그대로."""
    if not sub_id:
        return UNKNOWN_SUB_ID
    return LEGACY_SUB_ID_RENAME.get(sub_id, sub_id)


def macro_for_sub(sub_id: str) -> str:
    """sub_id → 부모 macro_id. 알 수 없는 ID 는 UNKNOWN 반환(예외 안 발생)."""
    sub_id = normalize_sub_id(sub_id)
    if sub_id == UNKNOWN_SUB_ID:
        return UNKNOWN_MACRO_ID
    meta = SUB_THEMES.get(sub_id)
    if meta is None:
        return UNKNOWN_MACRO_ID
    return meta["macro"]


def macro_name_kr(macro_id: str) -> str:
    return MACRO_THEMES.get(macro_id, {}).get("name_kr", macro_id)


def sub_name_kr(sub_id: str) -> str:
    sub_id = normalize_sub_id(sub_id)
    if sub_id == UNKNOWN_SUB_ID:
        return UNKNOWN_SUB_NAME_KR
    return SUB_THEMES.get(sub_id, {}).get("name_kr", sub_id)


def subs_of_macro(macro_id: str) -> list:
    """주어진 macro 에 속한 sub_id 목록 (정의 순서 유지)."""
    return [sid for sid, v in SUB_THEMES.items() if v["macro"] == macro_id]


def match_sub_by_keyword(source_theme_name: str) -> "str | None":
    """
    source_theme_name (원천 테마명) 안에 SUB_THEMES.keywords 중 하나라도
    부분일치하는 첫 sub_id 반환. 없으면 None.
    SUB_THEMES dict 순서가 곧 우선순위.
    """
    if not source_theme_name:
        return None
    name = str(source_theme_name)
    for sub_id, meta in SUB_THEMES.items():
        for kw in meta["keywords"]:
            if kw and kw in name:
                return sub_id
    return None


# ---------------------------------------------------------------------------
# 7-2. 하위호환 alias — 구 코드가 KEYWORD_THEME_RULES / THEME_CATEGORY_BY_ID
#      를 참조하면 새 구조에서 자동 파생해서 채워준다.
# ---------------------------------------------------------------------------
# (keywords, sub_id, sub_name_kr) tuple 리스트 — 구 KEYWORD_THEME_RULES 형식
KEYWORD_THEME_RULES = [
    (meta["keywords"], sub_id, meta["name_kr"])
    for sub_id, meta in SUB_THEMES.items()
]

# 구 THEME_CATEGORY_BY_ID = {sub_id: macro_name_kr}
THEME_CATEGORY_BY_ID = {
    sub_id: MACRO_THEMES[meta["macro"]]["name_kr"]
    for sub_id, meta in SUB_THEMES.items()
}
THEME_CATEGORY_BY_ID[UNKNOWN_SUB_ID] = UNKNOWN_MACRO_NAME_KR

# ---------------------------------------------------------------------------
# 8. theme_role / exposure_level 기본값
# ---------------------------------------------------------------------------
DEFAULT_THEME_ROLE = "기타"
DEFAULT_EXPOSURE_LEVEL = "Unknown"

VALID_THEME_ROLES = [
    "대장주", "핵심 밸류체인", "장비", "소재", "플랫폼",
    "정책 수혜주", "ETF 구성종목", "기타",
]

# ---------------------------------------------------------------------------
# 9. 디렉터리 보장
# ---------------------------------------------------------------------------
ALL_DIRS = [
    DATA_DIR, RAW_DIR, RAW_INPUT_DIR, PROCESSED_DIR, NORMALIZED_DIR,
    MASTER_DIR, VALIDATION_DIR, MAPPING_DIR, OUTPUT_DIR, LOG_DIR,
] + [raw_dir_for(s) for s in SOURCES] + [normalized_dir_for(s) for s in SOURCES]


def ensure_dirs() -> None:
    """파이프라인에 필요한 모든 폴더를 생성한다(이미 있으면 무시)."""
    for d in ALL_DIRS:
        d.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    ensure_dirs()
    print("[config] PROJECT_ROOT =", PROJECT_ROOT)
    print("[config] 폴더 생성 완료")
    for d in ALL_DIRS:
        print("   -", d.relative_to(PROJECT_ROOT))
