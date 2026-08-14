# -*- coding: utf-8 -*-
"""
db/build_theme_etf_mapping.py
=============================
Theme Master × etf_holdings → 테마↔ETF 매핑 산출 (종목 중복 기반).

산출 지표 (한 (asof_date, theme_id, etf_code) 당 1행):
  - n_theme_stocks   : 테마 구성종목 수
  - n_etf_stocks     : ETF 구성종목 수
  - n_overlap        : 교집합 종목수
  - jaccard          : overlap / (theme ∪ etf)
  - theme_coverage   : (overlap / theme_n) × 100   — 테마 종목 중 ETF가 포함하는 비율
  - etf_theme_weight : Σ weight_pct (overlap 종목들) — ETF 안에서 이 테마가 차지하는 비중(%)
  - overlap_rank     : 테마 내 etf_theme_weight 내림차순 순위
  - is_representative: 테마당 1개 — etf_theme_weight 최대(단, n_overlap ≥ MIN_OVERLAP)

저장:
  theme_etf_mapping (PK = asof_date, theme_id, etf_code) — UPSERT
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Optional

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
from utils_io import get_logger  # noqa: E402
from db.db_utils import get_conn, upsert_df, log_ingest  # noqa: E402
from db.build_theme_index import load_theme_constituents  # noqa: E402

MIN_OVERLAP_FOR_REP = 5     # 대표 ETF 선정 최소 교집합 크기 (우연 중복 차단)
MIN_OVERLAP_TO_STORE = 1    # 저장 최소 교집합 (0은 저장 안 함)


# ---------------------------------------------------------------------------
# 매핑 계산
# ---------------------------------------------------------------------------
def compute_mapping(asof_date: Optional[date] = None,
                    level: str = "sub", logger=None) -> pd.DataFrame:
    """level='sub' → 47 sub-themes, level='macro' → 12 macro-themes."""
    if logger is None:
        logger = get_logger("theme_etf")

    # ETF holdings (asof_date 최신)
    with get_conn(read_only=True) as conn:
        if asof_date is None:
            r = conn.execute("SELECT MAX(asof_date) FROM etf_holdings").fetchone()
            asof_date = r[0] if r else None
        if asof_date is None:
            raise RuntimeError("etf_holdings 에 데이터가 없습니다. 먼저 ingest_etf_holdings 실행.")
        logger.info(f"[theme_etf] asof_date = {asof_date}")

        holdings = conn.execute("""
            SELECT etf_code, stock_code, weight_pct
            FROM etf_holdings WHERE asof_date = ?
        """, [asof_date]).df()
        etf_master = conn.execute(
            "SELECT etf_code, etf_name FROM etf_master").df()

    if holdings.empty:
        raise RuntimeError(f"etf_holdings asof={asof_date} 데이터 0건.")

    holdings["weight_pct"] = pd.to_numeric(holdings["weight_pct"], errors="coerce").fillna(0)
    etf_name_map = dict(zip(etf_master["etf_code"], etf_master["etf_name"]))

    # 테마 구성종목 (sub 또는 macro)
    cons = load_theme_constituents(level=level, logger=logger)
    cons["stock_code"] = cons["stock_code"].astype(str).str.zfill(6)
    theme_name_map = dict(zip(cons["theme_id"], cons["theme_name_kr"]))
    # parent_id (sub 일 때만 macro_id, macro 일 때는 None)
    if level == "sub":
        parent_map = dict(zip(cons["theme_id"], cons["macro_theme_id"]))
    else:
        parent_map = {}
    theme_stocks = cons.groupby("theme_id")["stock_code"].apply(set).to_dict()

    # ETF 구성종목 + 비중 + ETF별 총합 (정규화용)
    # 일부 ETF(레버리지/복합포지션 등)의 weight_pct 합이 100%를 넘는 경우가 있어
    # 0~100 척도로 비교 가능하도록 'overlap 합 / ETF 총합' 으로 정규화한다.
    etf_sets = {}      # etf_code -> set(stock_code)
    etf_weights = {}   # etf_code -> {stock_code: weight_pct}
    etf_total_w = {}   # etf_code -> sum(weight_pct)
    for ec, g in holdings.groupby("etf_code"):
        codes = g["stock_code"].astype(str).str.zfill(6)
        etf_sets[ec] = set(codes)
        etf_weights[ec] = dict(zip(codes, g["weight_pct"]))
        etf_total_w[ec] = float(g["weight_pct"].sum())

    rows = []
    for theme_id, tset in theme_stocks.items():
        if not tset:
            continue
        for etf_code, eset in etf_sets.items():
            inter = tset & eset
            if len(inter) < MIN_OVERLAP_TO_STORE:
                continue
            union_n = len(tset | eset)
            n_overlap = len(inter)
            jaccard = n_overlap / union_n if union_n else 0.0
            theme_coverage = n_overlap / len(tset) * 100
            # 정규화: overlap weight 합 / ETF 총 weight 합 × 100 (0~100% 보장)
            overlap_w_raw = float(sum(etf_weights[etf_code].get(s, 0) for s in inter))
            tot = etf_total_w.get(etf_code, 0.0)
            etf_theme_weight = (overlap_w_raw / tot * 100) if tot > 0 else 0.0
            rows.append({
                "asof_date": asof_date,
                "theme_id": theme_id,
                "etf_code": etf_code,
                "theme_name_kr": theme_name_map.get(theme_id, theme_id),
                "level":     level,
                "parent_id": parent_map.get(theme_id) if level == "sub" else None,
                "etf_name": etf_name_map.get(etf_code, ""),
                "n_theme_stocks": int(len(tset)),
                "n_etf_stocks": int(len(eset)),
                "n_overlap": int(n_overlap),
                "jaccard": round(jaccard, 4),
                "theme_coverage": round(theme_coverage, 2),
                "etf_theme_weight": round(etf_theme_weight, 2),
            })

    if not rows:
        logger.info("[theme_etf] 산출 결과 0건.")
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    # 테마별 순위 + 대표 ETF
    df["overlap_rank"] = (df.groupby("theme_id")["etf_theme_weight"]
                            .rank(method="dense", ascending=False).astype(int))
    eligible = df[df["n_overlap"] >= MIN_OVERLAP_FOR_REP]
    rep_idx = (eligible.sort_values(["theme_id", "etf_theme_weight"],
                                    ascending=[True, False])
               .drop_duplicates("theme_id").index)
    df["is_representative"] = df.index.isin(rep_idx)

    logger.info(f"[theme_etf] 산출: {len(df):,} 행 | "
                f"테마 {df['theme_id'].nunique()} × ETF {df['etf_code'].nunique()} | "
                f"대표 ETF 매칭 {df['is_representative'].sum()} 테마")
    return df


# ---------------------------------------------------------------------------
# 저장
# ---------------------------------------------------------------------------
def save(df: pd.DataFrame, logger=None) -> dict:
    if df is None or df.empty:
        return {"rows_added": 0, "rows_replaced": 0}
    if logger is None:
        logger = get_logger("theme_etf")
    with get_conn() as conn:
        stats = upsert_df(conn, "theme_etf_mapping", df,
                          pk=["asof_date", "theme_id", "etf_code"])
        log_ingest(conn, "theme_etf_mapping", "(computed)", stats,
                   note=f"themes={df['theme_id'].nunique()} "
                        f"etfs={df['etf_code'].nunique()}")
    logger.info(f"[theme_etf] 저장: 신규 {stats['rows_added']} / 갱신 {stats['rows_replaced']}")
    return stats


def run(asof_date: Optional[date] = None, logger=None) -> pd.DataFrame:
    """sub + macro 두 레벨 매핑 모두 산출·저장."""
    if logger is None:
        logger = get_logger("theme_etf")
    df_sub   = compute_mapping(asof_date=asof_date, level="sub",   logger=logger)
    df_macro = compute_mapping(asof_date=asof_date, level="macro", logger=logger)
    combined = pd.concat([df_sub, df_macro], ignore_index=True) \
                  if (not df_sub.empty or not df_macro.empty) else pd.DataFrame()
    save(combined, logger=logger)
    return combined


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="테마↔ETF 매핑 산출 + 저장")
    p.add_argument("--asof", default=None, help="기준일 YYYY-MM-DD (없으면 etf_holdings 최신)")
    p.add_argument("--show-rep", action="store_true",
                   help="실행 후 테마별 대표 ETF 출력")
    args = p.parse_args()
    log = get_logger("theme_etf")
    asof = None
    if args.asof:
        from datetime import datetime
        asof = datetime.strptime(args.asof, "%Y-%m-%d").date()
    df = run(asof_date=asof, logger=log)
    if args.show_rep and not df.empty:
        rep = (df[df["is_representative"]]
               .sort_values("etf_theme_weight", ascending=False)
               [["theme_id", "theme_name_kr", "etf_code", "etf_name",
                 "n_theme_stocks", "n_etf_stocks", "n_overlap",
                 "theme_coverage", "etf_theme_weight"]])
        pd.set_option("display.width", 220)
        pd.set_option("display.max_colwidth", 30)
        print("\n=== 테마별 대표 ETF ===")
        print(rep.to_string(index=False))
