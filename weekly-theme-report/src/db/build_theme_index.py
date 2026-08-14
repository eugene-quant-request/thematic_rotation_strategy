# -*- coding: utf-8 -*-
"""
db/build_theme_index.py
=======================
Theme Master × stock_daily.close → 테마 일별 지수(동일가중) 계산·적재.
2026-06 재설계: 2단 계층(macro 12 / sub 52) 동시 산출.

산식:
  - 일간 종목 수익률  r_{i,t}     = close_{i,t} / close_{i,t-1} - 1
  - 테마 일간 수익률 r_{theme,t}  = mean(r_{i,t} for i in 테마 구성종목)  (동일가중)
  - 테마 지수      idx_{theme,t} = idx_{theme,t-1} × (1 + r_{theme,t}),  idx_0 = 100

구성종목 결정:
  - 최신 Theme Master(theme_master_normalized_*.csv) 사용
  - sub_theme_id ≠ UNKNOWN, is_active != FALSE 만 사용
  - 시총 필터: MIN_MARKET_CAP_BN (>= 100 십억원)
  - 캡: sub 당 MAX_STOCKS_PER_SUB (=30), macro 당 MAX_STOCKS_PER_MACRO (=50)
    └ macro 캡은 그 macro 안의 모든 sub 종목 합집합에 적용

적재:
  - theme_index_daily PK = (date, theme_id, weighting='equal')
  - level 컬럼: 'sub' or 'macro' — 두 레벨 모두 동일 테이블에 적재
  - 같은 키 들어오면 덮어쓰기(재계산 안전)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Tuple

import duckdb
import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
from utils_io import get_logger, latest_file  # noqa: E402
from db.db_utils import get_conn, upsert_df, log_ingest  # noqa: E402


# ---------------------------------------------------------------------------
# Theme Master 로딩 — 2단 계층 지원
# ---------------------------------------------------------------------------
def _load_master_raw(master_path: Optional[Path], logger) -> pd.DataFrame:
    """Theme Master 파일을 읽고 새 스키마(sub/macro)로 정규화."""
    if master_path is None:
        master_path = (latest_file(config.MASTER_DIR,
                                   "theme_master_normalized_*.csv")
                       or latest_file(config.MASTER_DIR,
                                      "theme_master_normalized_*.xlsx"))
    if master_path is None:
        raise FileNotFoundError(
            "Theme Master 파일을 찾을 수 없습니다. 먼저 파이프라인 실행 필요.")
    logger.info(f"[theme_index] Theme Master: {master_path.name}")

    if master_path.suffix.lower() == ".csv":
        m = pd.read_csv(master_path, dtype={"stock_code": str},
                        keep_default_na=False)
    else:
        m = pd.read_excel(master_path, dtype={"stock_code": str})

    # 구 스키마(standard_theme_id) 자동 보정 — backward compat
    if "sub_theme_id" not in m.columns and "standard_theme_id" in m.columns:
        m = m.rename(columns={
            "standard_theme_id":      "sub_theme_id",
            "standard_theme_name_kr": "sub_theme_name_kr",
        })
    if "macro_theme_id" not in m.columns:
        # legacy 파일이라 macro 컬럼이 없다면 sub_id 에서 자동 파생
        m["sub_theme_id"] = m["sub_theme_id"].astype(str).apply(
            config.normalize_sub_id)
        m["macro_theme_id"] = m["sub_theme_id"].apply(config.macro_for_sub)
        m["macro_theme_name_kr"] = m["macro_theme_id"].apply(config.macro_name_kr)
    if "sub_theme_name_kr" not in m.columns:
        m["sub_theme_name_kr"] = m["sub_theme_id"].apply(config.sub_name_kr)

    m["stock_code"] = m["stock_code"].astype(str).str.strip().str.zfill(6)
    m = m[(m["sub_theme_id"].astype(str) != config.UNKNOWN_SUB_ID)
          & (m["stock_code"].str.len() == 6)
          & (m["is_active"].astype(str).str.upper() != "FALSE")]
    return m


def _fetch_latest_market_cap() -> dict:
    """{stock_code: market_cap_bn} — 최신 non-null market_cap."""
    with get_conn(read_only=True) as conn:
        mc = conn.execute("""
            WITH latest AS (
                SELECT stock_code, MAX(date) AS last_date
                FROM stock_daily WHERE market_cap IS NOT NULL
                GROUP BY stock_code
            )
            SELECT s.stock_code, s.market_cap
            FROM stock_daily s
            JOIN latest l ON s.stock_code = l.stock_code AND s.date = l.last_date
        """).df()
    return dict(zip(mc["stock_code"].astype(str).str.zfill(6),
                    mc["market_cap"].astype(float)))


def load_theme_constituents(master_path: Optional[Path] = None,
                            level: str = "sub",
                            min_market_cap_bn: Optional[float] = None,
                            max_stocks: Optional[int] = None,
                            logger=None) -> pd.DataFrame:
    """
    Theme Master 에서 구성종목 로딩.

    Parameters
    ----------
    level : 'sub' (default) | 'macro'
        'sub'   → 52 sub 별로 각각 행, cap = MAX_STOCKS_PER_SUB(30)
        'macro' → 12 macro 별로 sub 종목 합집합 후 dedup, cap = MAX_STOCKS_PER_MACRO(50)
    min_market_cap_bn : float (십억원)
        None 이면 config.MIN_MARKET_CAP_BN(=100, 1000억) 사용.
    max_stocks : int
        해당 level cap 의 명시 오버라이드.
        None 이면 level 에 맞는 config 값.

    Returns
    -------
    DataFrame[theme_id, theme_name_kr, stock_code, macro_theme_id,
              macro_theme_name_kr, level]
        theme_id: level='sub' 일 땐 sub_id, level='macro' 일 땐 macro_id.
        구 코드 호환을 위해 컬럼명을 theme_id 로 유지.
    """
    if logger is None:
        logger = get_logger("theme_index")
    if level not in ("sub", "macro"):
        raise ValueError(f"level 은 'sub' 또는 'macro' — got {level!r}")

    m = _load_master_raw(master_path, logger)
    threshold = (min_market_cap_bn if min_market_cap_bn is not None
                 else config.MIN_MARKET_CAP_BN)
    if max_stocks is None:
        max_stocks = (config.MAX_STOCKS_PER_SUB if level == "sub"
                      else config.MAX_STOCKS_PER_MACRO)

    # ── 시총 정보 매핑 ──
    mc_map = _fetch_latest_market_cap()
    m["_mc_bn"] = m["stock_code"].map(mc_map)

    # ① 시총 필터
    n_before = len(m)
    if threshold and threshold > 0:
        eligible = m["_mc_bn"].fillna(0) >= threshold
        n_low = int((~eligible & m["_mc_bn"].notna()).sum())
        n_null = int(m["_mc_bn"].isna().sum())
        m = m[eligible].reset_index(drop=True)
        logger.info(f"[theme_index/{level}] 시총 필터(>= {threshold:.0f} 십억원): "
                    f"제외 {n_low + n_null}쌍 (미달 {n_low} + NULL {n_null})")

    if level == "sub":
        cons = (m[["sub_theme_id", "sub_theme_name_kr",
                   "macro_theme_id", "macro_theme_name_kr",
                   "stock_code", "_mc_bn"]]
                .drop_duplicates(subset=["sub_theme_id", "stock_code"])
                .reset_index(drop=True))
        cons = cons.rename(columns={
            "sub_theme_id":      "theme_id",
            "sub_theme_name_kr": "theme_name_kr",
        })
        # ② per-sub cap
        if max_stocks > 0:
            n_pre = len(cons)
            cons = (cons.sort_values(["theme_id", "_mc_bn"],
                                     ascending=[True, False],
                                     na_position="last")
                        .groupby("theme_id", as_index=False, group_keys=False)
                        .head(max_stocks)
                        .reset_index(drop=True))
            logger.info(f"[theme_index/sub] per-sub Top {max_stocks} 캡: "
                        f"제외 {n_pre - len(cons):,}쌍")
        cons["level"] = "sub"

    else:  # macro
        # macro 안에서 같은 종목이 여러 sub 에 있으면 중복 제거(macro 단일 노출로)
        cons = (m[["macro_theme_id", "macro_theme_name_kr",
                   "stock_code", "_mc_bn"]]
                .drop_duplicates(subset=["macro_theme_id", "stock_code"])
                .reset_index(drop=True))
        cons = cons.rename(columns={
            "macro_theme_id":      "theme_id",
            "macro_theme_name_kr": "theme_name_kr",
        })
        cons["macro_theme_id"]      = cons["theme_id"]
        cons["macro_theme_name_kr"] = cons["theme_name_kr"]
        # ② per-macro cap (50)
        if max_stocks > 0:
            n_pre = len(cons)
            cons = (cons.sort_values(["theme_id", "_mc_bn"],
                                     ascending=[True, False],
                                     na_position="last")
                        .groupby("theme_id", as_index=False, group_keys=False)
                        .head(max_stocks)
                        .reset_index(drop=True))
            logger.info(f"[theme_index/macro] per-macro Top {max_stocks} 캡: "
                        f"제외 {n_pre - len(cons):,}쌍")
        cons["level"] = "macro"

    cons = cons.drop(columns=["_mc_bn"])
    logger.info(f"[theme_index/{level}] 구성종목 최종: "
                f"테마 {cons['theme_id'].nunique()}개, "
                f"(테마-종목) {len(cons):,}쌍")
    return cons[["theme_id", "theme_name_kr", "stock_code",
                 "macro_theme_id", "macro_theme_name_kr", "level"]]


# ---------------------------------------------------------------------------
# 테마지수 계산 (level-agnostic)
# ---------------------------------------------------------------------------
def compute_equal_weighted(conn: duckdb.DuckDBPyConnection,
                           constituents: pd.DataFrame,
                           level: str,
                           logger=None) -> pd.DataFrame:
    """
    동일가중 일별 수익률 및 누적지수 산출. level 컬럼은 모든 행에 동일 값.
    """
    if logger is None:
        logger = get_logger("theme_index")
    if constituents.empty:
        return pd.DataFrame()

    conn.register("cons_df", constituents[["theme_id", "stock_code"]])
    sql = """
    WITH px AS (
        SELECT date, stock_code, close,
               close / NULLIF(LAG(close) OVER (PARTITION BY stock_code ORDER BY date), 0) - 1 AS ret
        FROM stock_daily
        WHERE stock_code IN (SELECT DISTINCT stock_code FROM cons_df)
    )
    SELECT c.theme_id, p.date, AVG(p.ret) AS theme_ret, COUNT(*) AS n_constituents
    FROM px p
    JOIN cons_df c USING (stock_code)
    WHERE p.ret IS NOT NULL
    GROUP BY c.theme_id, p.date
    ORDER BY c.theme_id, p.date
    """
    daily = conn.execute(sql).df()
    conn.unregister("cons_df")
    if daily.empty:
        return daily

    daily = daily.sort_values(["theme_id", "date"])
    daily["theme_index"] = (
        daily.groupby("theme_id")["theme_ret"]
             .transform(lambda s: 100.0 * (1.0 + s.fillna(0)).cumprod())
    )

    # 이름 / parent_id 부여
    name_map = (constituents[["theme_id", "theme_name_kr"]]
                .drop_duplicates("theme_id")
                .set_index("theme_id")["theme_name_kr"])
    parent_map = (constituents[["theme_id", "macro_theme_id"]]
                  .drop_duplicates("theme_id")
                  .set_index("theme_id")["macro_theme_id"])
    daily["theme_name_kr"] = daily["theme_id"].map(name_map)
    daily["level"] = level
    # macro 행에서는 parent_id NULL, sub 행에서는 macro_id
    daily["parent_id"] = (daily["theme_id"].map(parent_map)
                          if level == "sub" else None)
    daily["weighting"] = "equal"

    daily = daily[["date", "theme_id", "theme_name_kr",
                   "level", "parent_id",
                   "theme_ret", "theme_index", "n_constituents", "weighting"]]
    logger.info(f"[theme_index/{level}] 산출 행: {len(daily):,} / "
                f"테마 {daily['theme_id'].nunique()}개 / "
                f"날짜 {daily['date'].min()} ~ {daily['date'].max()}")
    return daily


# ---------------------------------------------------------------------------
# 엔트리
# ---------------------------------------------------------------------------
def build_and_save(master_path: Optional[Path] = None, logger=None) -> dict:
    if logger is None:
        logger = get_logger("theme_index")

    cons_sub   = load_theme_constituents(master_path, level="sub",   logger=logger)
    cons_macro = load_theme_constituents(master_path, level="macro", logger=logger)

    stats_all = {"rows_added": 0, "rows_replaced": 0}
    with get_conn() as conn:
        n_rows = conn.execute("SELECT COUNT(*) FROM stock_daily").fetchone()[0]
        if n_rows == 0:
            raise RuntimeError(
                "stock_daily 가 비어있습니다. 먼저 ingest_quantiwise 실행.")

        # sub level (52 시리즈)
        sub_daily = compute_equal_weighted(conn, cons_sub, level="sub",
                                            logger=logger)
        if not sub_daily.empty:
            sub_daily["date"] = pd.to_datetime(sub_daily["date"]).dt.date
            s = upsert_df(conn, "theme_index_daily", sub_daily,
                          pk=["date", "theme_id", "weighting"])
            stats_all["rows_added"]    += s["rows_added"]
            stats_all["rows_replaced"] += s["rows_replaced"]
            log_ingest(conn, "theme_index_daily", "(computed/sub)", s,
                       note=f"equal | level=sub | n_subs={sub_daily['theme_id'].nunique()}")

        # macro level (12 시리즈)
        macro_daily = compute_equal_weighted(conn, cons_macro, level="macro",
                                              logger=logger)
        if not macro_daily.empty:
            macro_daily["date"] = pd.to_datetime(macro_daily["date"]).dt.date
            s = upsert_df(conn, "theme_index_daily", macro_daily,
                          pk=["date", "theme_id", "weighting"])
            stats_all["rows_added"]    += s["rows_added"]
            stats_all["rows_replaced"] += s["rows_replaced"]
            log_ingest(conn, "theme_index_daily", "(computed/macro)", s,
                       note=f"equal | level=macro | n_macros={macro_daily['theme_id'].nunique()}")

    logger.info(f"[theme_index] 적재 완료(sub+macro): "
                f"신규 {stats_all['rows_added']:,} / 갱신 {stats_all['rows_replaced']:,}")
    return stats_all


if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description="Theme Master + stock_daily → theme_index_daily (sub + macro)")
    p.add_argument("--master", default=None,
                   help="Theme Master 파일(미지정 시 최신)")
    args = p.parse_args()
    log = get_logger("theme_index")
    build_and_save(Path(args.master) if args.master else None, logger=log)
