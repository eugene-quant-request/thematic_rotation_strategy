# -*- coding: utf-8 -*-
"""
db/export_theme_etf_excel.py
============================
theme_etf_mapping 결과를 엑셀(여러 시트)로 export.

시트 구성:
  ① representative   : 테마별 대표 ETF 1개 (17행 — 한눈에 확인용)
  ② top5_per_theme   : 테마별 상위 5개 ETF (검토/대안 비교용)
  ③ all_mappings     : 전체 매핑 행 (n_overlap >= 1, 모든 지표 포함)
  ④ info             : 기준일·총행수 등 메타

저장: output/theme_etf_mapping_{asof_date}.xlsx
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
from utils_io import get_logger  # noqa: E402
from db.db_utils import get_conn  # noqa: E402


COLS_REP = [
    "theme_id", "theme_name_kr", "etf_code", "etf_name",
    "n_theme_stocks", "n_etf_stocks", "n_overlap",
    "theme_coverage", "etf_theme_weight", "jaccard",
]
COLS_ALL = [
    "asof_date", "theme_id", "theme_name_kr", "etf_code", "etf_name",
    "n_theme_stocks", "n_etf_stocks", "n_overlap",
    "theme_coverage", "etf_theme_weight", "jaccard",
    "overlap_rank", "is_representative",
]


def fetch_all(asof_date=None) -> tuple[pd.DataFrame, str]:
    with get_conn(read_only=True) as c:
        if asof_date is None:
            asof_date = c.execute("SELECT MAX(asof_date) FROM theme_etf_mapping").fetchone()[0]
        df = c.execute("""
            SELECT asof_date, theme_id, theme_name_kr, etf_code, etf_name,
                   n_theme_stocks, n_etf_stocks, n_overlap,
                   jaccard, theme_coverage, etf_theme_weight,
                   overlap_rank, is_representative
            FROM theme_etf_mapping
            WHERE asof_date = ?
            ORDER BY theme_id, overlap_rank
        """, [asof_date]).df()
    return df, str(asof_date)


def export(asof_date=None, logger=None) -> Path:
    if logger is None:
        logger = get_logger("export_etf")

    df, asof_str = fetch_all(asof_date=asof_date)
    if df.empty:
        raise RuntimeError("theme_etf_mapping 데이터가 비어있습니다. 먼저 build_theme_etf_mapping 실행 필요.")
    logger.info(f"[export] asof={asof_str}, 전체 {len(df):,} 행, 테마 {df['theme_id'].nunique()}개")

    # ① 대표 ETF (테마당 1개)
    rep = (df[df["is_representative"]]
           .sort_values("etf_theme_weight", ascending=False)
           [COLS_REP].reset_index(drop=True))

    # ② 테마별 상위 5개
    top5 = (df[df["overlap_rank"] <= 5]
            .sort_values(["theme_id", "overlap_rank"])
            [COLS_ALL].reset_index(drop=True))

    # ③ 전체 매핑 (이미 정렬됨)
    all_df = df[COLS_ALL].reset_index(drop=True)

    # ④ 메타
    info = pd.DataFrame([
        ("asof_date", asof_str),
        ("총 매핑 행수", len(df)),
        ("테마 수(고유)", int(df["theme_id"].nunique())),
        ("매칭된 ETF 수(고유)", int(df["etf_code"].nunique())),
        ("대표 ETF 매칭 테마 수", int(df["is_representative"].sum())),
        ("export 시각", datetime.now().replace(microsecond=0)),
        ("export 소스", "DB: theme_etf_mapping"),
    ], columns=["key", "value"])

    out_dir = config.OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"theme_etf_mapping_{asof_str}.xlsx"

    with pd.ExcelWriter(out_path, engine="openpyxl") as w:
        rep.to_excel(w, sheet_name="representative", index=False)
        top5.to_excel(w, sheet_name="top5_per_theme", index=False)
        all_df.to_excel(w, sheet_name="all_mappings", index=False)
        info.to_excel(w, sheet_name="info", index=False)

        # 컬럼 너비 자동 조정(보기 좋게)
        for sheet_name in ("representative", "top5_per_theme", "all_mappings"):
            ws = w.sheets[sheet_name]
            for col_cells in ws.columns:
                max_len = max((len(str(c.value)) if c.value is not None else 0)
                              for c in col_cells)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 3, 38)

    logger.info(f"[export] 저장: {out_path}")
    return out_path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="theme_etf_mapping → 엑셀 export")
    p.add_argument("--asof", default=None, help="기준일 YYYY-MM-DD (없으면 최신)")
    args = p.parse_args()
    log = get_logger("export_etf")
    path = export(asof_date=args.asof, logger=log)
    print(f"\n저장됨: {path}")
