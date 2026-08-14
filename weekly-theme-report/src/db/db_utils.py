# -*- coding: utf-8 -*-
"""
db/db_utils.py
==============
DuckDB 단일 파일 DB 핸들러.

설계 요지:
- DB 파일 1개(db/market.duckdb) + 스키마 1개 = 백업/이동/공유 용이
- 컬럼형(Vectorized) 엔진이라 (날짜, 종목) 시계열 / GROUP BY 테마 같은
  분석성 질의에 매우 빠르다
- pandas DataFrame ↔ DuckDB 양방향 변환이 무비용에 가까움(`conn.register`)
- INSERT OR REPLACE 로 ‘증분 업데이트(같은 날짜 재로딩 시 덮어쓰기)’ 깔끔
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Optional

import duckdb
import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402

# DB 경로 — 프로젝트 루트의 db/ 폴더 (raw/processed/output 과 분리 관리)
DB_DIR = config.PROJECT_ROOT / "db"
DB_PATH = DB_DIR / "market.duckdb"
SCHEMA_PATH = DB_DIR / "schema.sql"


# ---------------------------------------------------------------------------
# 스키마 정의 (idempotent)
# ---------------------------------------------------------------------------
SCHEMA_SQL = """
-- 종목 마스터(이름 변경/신규 종목 추적)
CREATE TABLE IF NOT EXISTS stock_master (
    stock_code  VARCHAR PRIMARY KEY,
    stock_name  VARCHAR,
    first_seen  DATE,
    last_seen   DATE,
    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 일별 종목 지표 (Quantiwise 7개 시트를 통합한 wide 포맷)
-- 단위: close=원/주, 나머지 거래/순매수=십억원(KRW bil), short_balance_ratio=%
CREATE TABLE IF NOT EXISTS stock_daily (
    date                 DATE     NOT NULL,
    stock_code           VARCHAR  NOT NULL,
    close                DOUBLE,
    value_traded         DOUBLE,
    market_cap           DOUBLE,
    flow_foreign         DOUBLE,
    flow_institution     DOUBLE,
    flow_individual      DOUBLE,
    short_balance_ratio  DOUBLE,
    updated_at           TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (date, stock_code)
);

-- 시장지수 일별 종가 (KOSPI / KOSDAQ)
CREATE TABLE IF NOT EXISTS market_index_daily (
    date         DATE     NOT NULL,
    index_code   VARCHAR  NOT NULL,    -- 'KOSPI' / 'KOSDAQ' (표준화)
    index_name   VARCHAR,              -- '코스피' / '코스닥'
    close        DOUBLE,
    updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (date, index_code)
);

-- 테마 지수 (Theme Master × stock_daily.close 동일가중)
-- 2026-06 재설계: level 컬럼 추가 — 'sub'(52 sub-theme) / 'macro'(12 macro) 동시 적재
CREATE TABLE IF NOT EXISTS theme_index_daily (
    date            DATE NOT NULL,
    theme_id        VARCHAR NOT NULL,   -- sub_id 또는 macro_id (전역 unique)
    theme_name_kr   VARCHAR,
    level           VARCHAR DEFAULT 'sub',   -- 'sub' or 'macro'
    parent_id       VARCHAR,                  -- sub 의 경우 macro_id, macro 는 NULL
    theme_ret       DOUBLE,        -- 일간 수익률 (소수, 0.01 = 1%)
    theme_index     DOUBLE,        -- 누적지수 (기준일=100)
    n_constituents  INTEGER,       -- 유효 종목수
    weighting       VARCHAR DEFAULT 'equal',
    computed_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (date, theme_id, weighting)
);

-- 적재 로그 (모니터링/리포트용)
CREATE TABLE IF NOT EXISTS ingest_log (
    ingest_id    BIGINT,
    table_name   VARCHAR,
    source_file  VARCHAR,
    rows_added   INTEGER,
    rows_replaced INTEGER,
    min_date     DATE,
    max_date     DATE,
    note         VARCHAR,
    ingested_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ETF 마스터(이름·기준일·구성종목수)
CREATE TABLE IF NOT EXISTS etf_master (
    etf_code        VARCHAR PRIMARY KEY,    -- 6자리 (A 접두 제거)
    etf_name        VARCHAR,
    asof_date       DATE,                   -- PDF 기준일(최근 갱신본)
    n_constituents  INTEGER,
    updated_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ETF 구성종목 (PDF = Portfolio Deposit File)
CREATE TABLE IF NOT EXISTS etf_holdings (
    asof_date    DATE     NOT NULL,
    etf_code     VARCHAR  NOT NULL,
    stock_code   VARCHAR  NOT NULL,
    stock_name   VARCHAR,
    shares       DOUBLE,                    -- 주식수(계약수)
    amount       DOUBLE,                    -- 보유금액(원)
    weight_pct   DOUBLE,                    -- ETF 내 비중(%)
    updated_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (asof_date, etf_code, stock_code)
);

-- 테마↔ETF 매핑 (종목 중복 기반 산출)
-- 2026-06 재설계: level 컬럼 추가 — 'sub'/'macro' 두 레벨 동시 매핑
CREATE TABLE IF NOT EXISTS theme_etf_mapping (
    asof_date         DATE NOT NULL,
    theme_id          VARCHAR NOT NULL,     -- sub_id 또는 macro_id
    etf_code          VARCHAR NOT NULL,
    theme_name_kr     VARCHAR,
    level             VARCHAR DEFAULT 'sub',
    parent_id         VARCHAR,
    etf_name          VARCHAR,
    n_theme_stocks    INTEGER,              -- 테마 구성종목수
    n_etf_stocks      INTEGER,              -- ETF 구성종목수
    n_overlap         INTEGER,              -- 교집합 종목수
    jaccard           DOUBLE,               -- 자카드 (overlap / union)
    theme_coverage    DOUBLE,               -- (overlap / theme_n) × 100 — 테마 종목 중 ETF 포함 비율
    etf_theme_weight  DOUBLE,               -- ETF 내 테마-종목 비중 합(%) — ETF가 테마에 노출된 정도
    overlap_rank      INTEGER,              -- 테마별 etf_theme_weight 내림차순 순위
    is_representative BOOLEAN,              -- 테마 대표 ETF(top1, n_overlap >= 5)
    computed_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (asof_date, theme_id, etf_code)
);

-- 뉴스 기사 (네이버 뉴스 검색 API) -- 동일 기사 중복 제거
CREATE TABLE IF NOT EXISTS news_articles (
    url_hash       VARCHAR PRIMARY KEY,   -- md5(originallink or link)
    title          VARCHAR,               -- HTML 태그 제거 후 본문
    description    VARCHAR,               -- HTML 태그 제거 후 본문
    link           VARCHAR,               -- 네이버 뉴스 링크
    originallink   VARCHAR,               -- 언론사 원본 링크
    source_domain  VARCHAR,               -- originallink 도메인
    pub_date       DATE,                  -- 게재일(KST)
    pub_datetime   TIMESTAMP,             -- 게재시각(KST)
    crawled_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 테마별 Catalyst Score (일별 산출, 시계열 누적)
-- 산식: Σ_뉴스 decay(Δd/τ) × source_weight, 카테고리별 가산 점수 포함
-- 2026-06 재설계: level 컬럼 추가 — sub/macro 두 레벨 산출
CREATE TABLE IF NOT EXISTS theme_catalyst_daily (
    asof_date       DATE     NOT NULL,
    theme_id        VARCHAR  NOT NULL,         -- sub_id 또는 macro_id
    theme_name_kr   VARCHAR,
    level           VARCHAR DEFAULT 'sub',
    parent_id       VARCHAR,
    catalyst_score  DOUBLE,                -- 전체 합계
    n_news          INTEGER,               -- 윈도 내 뉴스 수
    score_policy    DOUBLE,                -- 정책/규제 완화/지원
    score_earnings  DOUBLE,                -- 실적
    score_order     DOUBLE,                -- 수주/계약
    score_supply    DOUBLE,                -- 공급망
    score_regul     DOUBLE,                -- 제재/규제
    score_ma        DOUBLE,                -- M&A/투자
    score_launch    DOUBLE,                -- 제품 출시
    top_headline    VARCHAR,               -- 대표 한 줄 근거
    top_url         VARCHAR,
    top_pub_date    DATE,
    window_days     INTEGER,               -- 최근 N일 윈도
    tau             DOUBLE,                -- 감쇠 상수
    computed_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (asof_date, theme_id)
);

-- 뉴스-테마 매핑 (한 기사가 여러 테마에 걸칠 수 있음)
CREATE TABLE IF NOT EXISTS theme_news (
    theme_id       VARCHAR NOT NULL,
    url_hash       VARCHAR NOT NULL,
    query_keyword  VARCHAR,               -- 실제 사용한 검색어
    rank_in_query  INTEGER,               -- 검색결과 내 순위
    matched_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (theme_id, url_hash)
);

-- 편의 뷰: 테마별 최근 N일 뉴스 카운트
CREATE OR REPLACE VIEW v_theme_news_7d AS
SELECT tn.theme_id,
       COUNT(*)                    AS n_articles_7d,
       COUNT(DISTINCT a.source_domain) AS n_sources_7d,
       MAX(a.pub_datetime)        AS last_pub
FROM theme_news tn
JOIN news_articles a USING (url_hash)
WHERE a.pub_date >= CURRENT_DATE - INTERVAL 7 DAY
GROUP BY tn.theme_id;

-- 편의 뷰: 최신 종가 / 직전 데이트
CREATE OR REPLACE VIEW v_stock_latest AS
SELECT s.* FROM stock_daily s
WHERE s.date = (SELECT MAX(date) FROM stock_daily);

CREATE OR REPLACE VIEW v_db_status AS
SELECT
  (SELECT COUNT(*) FROM stock_daily)                                AS stock_daily_rows,
  (SELECT MIN(date) FROM stock_daily)                                AS stock_daily_min_date,
  (SELECT MAX(date) FROM stock_daily)                                AS stock_daily_max_date,
  (SELECT COUNT(DISTINCT stock_code) FROM stock_daily)               AS n_stocks,
  (SELECT COUNT(*) FROM theme_index_daily)                           AS theme_index_rows,
  (SELECT COUNT(DISTINCT theme_id) FROM theme_index_daily)           AS n_themes_indexed,
  (SELECT MAX(date) FROM theme_index_daily)                          AS theme_index_max_date,
  (SELECT COUNT(*) FROM market_index_daily)                          AS market_index_rows,
  (SELECT MAX(date) FROM market_index_daily)                          AS market_index_max_date,
  (SELECT COUNT(*) FROM news_articles)                               AS news_articles_rows,
  (SELECT COUNT(*) FROM theme_news)                                  AS theme_news_rows,
  (SELECT MAX(pub_datetime) FROM news_articles)                     AS news_last_pub,
  (SELECT COUNT(*) FROM theme_catalyst_daily)                        AS catalyst_rows,
  (SELECT MAX(asof_date) FROM theme_catalyst_daily)                  AS catalyst_max_asof,
  (SELECT COUNT(*) FROM etf_master)                                  AS n_etfs,
  (SELECT COUNT(*) FROM etf_holdings)                                AS etf_holdings_rows,
  (SELECT COUNT(*) FROM theme_etf_mapping)                           AS theme_etf_rows;
"""


def ensure_dirs() -> None:
    DB_DIR.mkdir(parents=True, exist_ok=True)


def init_schema(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(SCHEMA_SQL)
    # 스키마 파일도 함께 보관(인수인계/리뷰용)
    try:
        SCHEMA_PATH.write_text(SCHEMA_SQL, encoding="utf-8")
    except Exception:
        pass


@contextmanager
def get_conn(read_only: bool = False):
    """`with get_conn() as conn:` 형태로 사용. 스키마 자동 보장."""
    ensure_dirs()
    conn = duckdb.connect(str(DB_PATH), read_only=read_only)
    try:
        if not read_only:
            init_schema(conn)
        yield conn
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# UPSERT (INSERT OR REPLACE) — 같은 PK가 들어오면 새로운 값으로 덮어쓴다
# 증분 업데이트: 새로 들어온 (date, stock_code) 만 적재, 기존은 그대로 보존
# 재적재(보정)도 안전: 같은 키면 새 값으로 교체, 신규 키면 추가
# ---------------------------------------------------------------------------
def upsert_df(conn: duckdb.DuckDBPyConnection, table: str, df: pd.DataFrame,
              pk: Iterable[str]) -> dict:
    """
    DataFrame을 table에 UPSERT 한다. PK 기준으로 기존 행 삭제 후 일괄 INSERT.
    Returns: {rows_added, rows_replaced, min_date?, max_date?}
    """
    if df is None or df.empty:
        return {"rows_added": 0, "rows_replaced": 0}

    pk = list(pk)
    conn.register("staging_df", df)

    # 기존 키와 교집합 = 교체될 행 수
    pk_join = " AND ".join([f"t.{c} = s.{c}" for c in pk])
    replaced = conn.execute(
        f"SELECT COUNT(*) FROM {table} t INNER JOIN staging_df s ON {pk_join}"
    ).fetchone()[0]

    # 기존 충돌 행 제거 후 일괄 적재
    conn.execute(f"DELETE FROM {table} WHERE ({','.join(pk)}) IN "
                 f"(SELECT {','.join(pk)} FROM staging_df)")
    conn.execute(f"INSERT INTO {table} BY NAME SELECT * FROM staging_df")

    added = len(df) - replaced
    res = {"rows_added": int(added), "rows_replaced": int(replaced)}
    # 날짜 컬럼이 있으면 범위도 반환
    if "date" in df.columns:
        res["min_date"] = str(pd.to_datetime(df["date"]).min().date())
        res["max_date"] = str(pd.to_datetime(df["date"]).max().date())
    conn.unregister("staging_df")
    return res


def log_ingest(conn: duckdb.DuckDBPyConnection, table_name: str, source_file: str,
               stats: dict, note: str = "") -> None:
    next_id = conn.execute("SELECT COALESCE(MAX(ingest_id), 0) + 1 FROM ingest_log").fetchone()[0]
    conn.execute(
        "INSERT INTO ingest_log "
        "(ingest_id, table_name, source_file, rows_added, rows_replaced, min_date, max_date, note) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [next_id, table_name, source_file,
         stats.get("rows_added", 0), stats.get("rows_replaced", 0),
         stats.get("min_date"), stats.get("max_date"), note],
    )


def existing_max_date(conn: duckdb.DuckDBPyConnection, table: str) -> Optional[str]:
    """해당 테이블의 max(date). 비어있으면 None."""
    row = conn.execute(f"SELECT MAX(date) FROM {table}").fetchone()
    return None if row is None or row[0] is None else str(row[0])


def db_status(conn: Optional[duckdb.DuckDBPyConnection] = None) -> pd.DataFrame:
    """현재 DB 상태 1행 요약(v_db_status)."""
    if conn is None:
        with get_conn(read_only=True) as c:
            return c.execute("SELECT * FROM v_db_status").df()
    return conn.execute("SELECT * FROM v_db_status").df()


if __name__ == "__main__":
    # 단독 실행 시: 초기화 + 상태 출력
    with get_conn() as conn:
        print(f"[db] DB_PATH = {DB_PATH}")
        print(db_status(conn).T)
