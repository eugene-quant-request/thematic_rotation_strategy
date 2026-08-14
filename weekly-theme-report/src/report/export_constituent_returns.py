# -*- coding: utf-8 -*-
"""
report/export_constituent_returns.py
====================================
테마별 구성종목 + 1주/한달 수익률을 엑셀로 정리.

산출: output/weekly_report/{week_end YYYY-MM-DD}/theme_constituents_returns_{date}.xlsx
시트:
  ① theme_summary    : 테마 단위 요약 (평균 1W/1M, 상승·하락 종목수, 베스트/워스트 종목)
  ② all_constituents : 전체 (테마, 종목) × 수익률 long 포맷
  ③ {테마명}         : 테마별 종목 상세 (17개 시트, ret_1w 내림차순)
  ④ info             : 기준일·총행수 등 메타

수익률 정의:
  - ret_1w = close(기준 금요일) / close(직전 금요일) - 1
  - ret_1m = close(기준 금요일) / close(28일 전) - 1
  - 휴장일 자동 백필: MAX(date) WHERE date ≤ target AND close IS NOT NULL
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
from utils_io import get_logger  # noqa: E402
from db.db_utils import get_conn  # noqa: E402
from db.build_theme_index import load_theme_constituents  # noqa: E402

OUTPUT_ROOT = config.OUTPUT_DIR / "weekly_report"


# ---------------------------------------------------------------------------
# 날짜 헬퍼 (build_weekly_charts 와 동일 규칙, matplotlib 의존 회피용 인라인)
# ---------------------------------------------------------------------------
def _to_date(v) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return pd.to_datetime(v).date()


def find_default_week_end(conn) -> date:
    """config.resolve_week_end() 위임. 요일 제약 없음."""
    return config.resolve_week_end(conn=conn)


def last_close_date_on_or_before(conn, target: date) -> Optional[date]:
    r = conn.execute(
        "SELECT MAX(date) FROM stock_daily WHERE date <= ? AND close IS NOT NULL",
        [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


def last_trading_day_on_or_before(conn, target: date) -> Optional[date]:
    r = conn.execute("SELECT MAX(date) FROM stock_daily WHERE date <= ?",
                     [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


# ---------------------------------------------------------------------------
# 시트명 규칙 (Excel: 31자 제한 + 특수문자 금지)
# ---------------------------------------------------------------------------
_INVALID_SHEET_CHARS = re.compile(r"[\[\]\:\*\?\/\\]")


def _sanitize_sheet_name(name: str, used: set) -> str:
    s = _INVALID_SHEET_CHARS.sub("_", str(name)).strip()
    s = s[:31] if s else "Sheet"
    # 중복 회피
    base = s
    i = 2
    while s in used:
        suffix = f"_{i}"
        s = base[:31 - len(suffix)] + suffix
        i += 1
    used.add(s)
    return s


# ---------------------------------------------------------------------------
# 데이터 계산
# ---------------------------------------------------------------------------
def compute_constituent_returns(week_end: date, conn, logger=None
                                ) -> Tuple[pd.DataFrame, dict]:
    """테마 × 종목 × {close 3시점, 1W/1M 수익률, 시총, 주간 거래대금}."""
    if logger is None:
        logger = get_logger("constituents")

    target_curr = week_end
    target_pw = week_end - timedelta(days=7)
    target_pm = week_end - timedelta(days=28)

    d_curr = last_close_date_on_or_before(conn, target_curr)
    d_pw = last_close_date_on_or_before(conn, target_pw)
    d_pm = last_close_date_on_or_before(conn, target_pm)
    # 주간 합산 윈도우 = (d_pw, d_curr] — 정확히 5거래일, 요일 무관
    week_start_actual = (d_pw + timedelta(days=1)) if d_pw else week_end - timedelta(days=6)

    logger.info(f"   close dates: prev_m={d_pm} | prev_w={d_pw} | curr={d_curr}")
    logger.info(f"   week sum range : {week_start_actual} ~ {d_curr}")

    # Theme Master 구성종목 + 종목명
    cons = load_theme_constituents(logger=logger)
    cons["stock_code"] = cons["stock_code"].astype(str).str.zfill(6)
    sm = conn.execute("SELECT stock_code, stock_name FROM stock_master").df()
    cons = cons.merge(sm, on="stock_code", how="left")

    conn.register("cons_df", cons[["theme_id", "stock_code"]])
    sql = """
    WITH px AS (
        SELECT date, stock_code, close, value_traded, market_cap
        FROM stock_daily
        WHERE stock_code IN (SELECT DISTINCT stock_code FROM cons_df)
          AND date BETWEEN ? AND ?
    ),
    cw AS (SELECT stock_code, close, value_traded, market_cap FROM px WHERE date = ?),
    pw AS (SELECT stock_code, close FROM px WHERE date = ?),
    pm AS (SELECT stock_code, close FROM px WHERE date = ?),
    week_sums AS (
        SELECT stock_code, SUM(value_traded) AS vt_week
        FROM px WHERE date BETWEEN ? AND ?
        GROUP BY stock_code
    )
    SELECT c.theme_id, c.stock_code,
           cw.close      AS close_curr,
           cw.market_cap AS market_cap_bn,
           pw.close      AS close_pw,
           pm.close      AS close_pm,
           ws.vt_week    AS value_traded_week_bn
    FROM cons_df c
    LEFT JOIN cw USING (stock_code)
    LEFT JOIN pw USING (stock_code)
    LEFT JOIN pm USING (stock_code)
    LEFT JOIN week_sums ws USING (stock_code)
    """
    df = conn.execute(sql, [
        d_pm, d_curr,
        d_curr, d_pw, d_pm,
        week_start_actual, d_curr,
    ]).df()
    conn.unregister("cons_df")

    # 종목명·테마명 부여
    df = df.merge(
        cons[["theme_id", "theme_name_kr", "stock_code", "stock_name"]],
        on=["theme_id", "stock_code"], how="left")

    # 수익률 (%)
    df["ret_1w_pct"] = (df["close_curr"] / df["close_pw"] - 1) * 100
    df["ret_1m_pct"] = (df["close_curr"] / df["close_pm"] - 1) * 100

    # 컬럼 순서 + 반올림
    df = df[[
        "theme_id", "theme_name_kr",
        "stock_code", "stock_name",
        "close_curr", "close_pw", "close_pm",
        "ret_1w_pct", "ret_1m_pct",
        "market_cap_bn", "value_traded_week_bn",
    ]].copy()
    for c in ("ret_1w_pct", "ret_1m_pct"):
        df[c] = df[c].round(2)
    for c in ("market_cap_bn", "value_traded_week_bn"):
        df[c] = df[c].round(1)

    # 정렬: 테마명 → 1W 내림차순
    df = df.sort_values(["theme_name_kr", "ret_1w_pct"],
                        ascending=[True, False], na_position="last").reset_index(drop=True)

    meta = {
        "week_end": week_end,
        "week_start": week_start_actual,
        "d_curr": d_curr, "d_pw": d_pw, "d_pm": d_pm,
        "week_start_actual": week_start_actual,
    }
    logger.info(f"   결과: {len(df):,} 행 | "
                f"테마 {df['theme_id'].nunique()}개 | "
                f"고유 종목 {df['stock_code'].nunique():,}개")
    return df, meta


def build_theme_summary(df: pd.DataFrame) -> pd.DataFrame:
    """테마 단위 요약 (베스트/워스트 종목 포함)."""
    rows = []
    for theme_id, g in df.groupby("theme_id"):
        valid_w = g.dropna(subset=["ret_1w_pct"])
        if len(valid_w) == 0:
            continue
        valid_m = g.dropna(subset=["ret_1m_pct"])
        top = valid_w.nlargest(1, "ret_1w_pct").iloc[0]
        bot = valid_w.nsmallest(1, "ret_1w_pct").iloc[0]
        rows.append({
            "theme_id":      theme_id,
            "theme_name_kr": g["theme_name_kr"].iloc[0],
            "n_total":       int(len(g)),
            "n_valid":       int(len(valid_w)),
            "n_up_1w":       int((valid_w["ret_1w_pct"] > 0).sum()),
            "n_down_1w":     int((valid_w["ret_1w_pct"] < 0).sum()),
            "ret_1w_avg":    round(float(valid_w["ret_1w_pct"].mean()), 2),
            "ret_1m_avg":    (round(float(valid_m["ret_1m_pct"].mean()), 2)
                              if len(valid_m) else None),
            "ret_1w_max":    round(float(valid_w["ret_1w_pct"].max()), 2),
            "ret_1w_min":    round(float(valid_w["ret_1w_pct"].min()), 2),
            "best_stock":    str(top["stock_name"]),
            "best_code":     str(top["stock_code"]),
            "best_ret_1w":   round(float(top["ret_1w_pct"]), 2),
            "worst_stock":   str(bot["stock_name"]),
            "worst_code":    str(bot["stock_code"]),
            "worst_ret_1w":  round(float(bot["ret_1w_pct"]), 2),
        })
    return (pd.DataFrame(rows)
            .sort_values("ret_1w_avg", ascending=False, na_position="last")
            .reset_index(drop=True))


# ---------------------------------------------------------------------------
# 엑셀 저장
# ---------------------------------------------------------------------------
def save_excel(df: pd.DataFrame, summary: pd.DataFrame, meta: dict,
               save_path: Path, logger=None) -> Path:
    if logger is None:
        logger = get_logger("constituents")

    info = pd.DataFrame([
        ("week_end (target Fri)",   meta["week_end"]),
        ("week_start (target Mon)", meta["week_start"]),
        ("close used: current",     meta["d_curr"]),
        ("close used: prev week",   meta["d_pw"]),
        ("close used: prev month",  meta["d_pm"]),
        ("week sum start (actual)", meta["week_start_actual"]),
        ("total rows",              len(df)),
        ("themes",                  int(df["theme_id"].nunique())),
        ("unique stocks",           int(df["stock_code"].nunique())),
        ("generated_at",            datetime.now().replace(microsecond=0)),
    ], columns=["key", "value"])

    used_names = set()
    with pd.ExcelWriter(save_path, engine="openpyxl") as w:
        # ① 테마 요약 (맨 앞)
        used_names.add("theme_summary")
        summary.to_excel(w, sheet_name="theme_summary", index=False)
        # ② 전체 long
        used_names.add("all_constituents")
        df.to_excel(w, sheet_name="all_constituents", index=False)
        # ③ 테마별 시트 (summary 의 정렬 순서대로 = 1W 내림차순)
        for _, srow in summary.iterrows():
            theme_id = srow["theme_id"]
            theme_name = srow["theme_name_kr"] or theme_id
            sheet = _sanitize_sheet_name(theme_name, used_names)
            g = (df[df["theme_id"] == theme_id]
                 .drop(columns=["theme_id", "theme_name_kr"])
                 .sort_values("ret_1w_pct", ascending=False, na_position="last")
                 .reset_index(drop=True))
            g.to_excel(w, sheet_name=sheet, index=False)
        # ④ 메타
        used_names.add("info")
        info.to_excel(w, sheet_name="info", index=False)

        # 컬럼 너비 자동 조정
        for ws in w.sheets.values():
            for col_cells in ws.columns:
                max_len = max(
                    (len(str(c.value)) if c.value is not None else 0)
                    for c in col_cells)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 3, 38)

    logger.info(f"[export] 저장: {save_path}")
    return save_path


# ---------------------------------------------------------------------------
# 엔트리
# ---------------------------------------------------------------------------
def run(week_end: Optional[date] = None, logger=None) -> dict:
    if logger is None:
        logger = get_logger("constituents")
    with get_conn(read_only=True) as conn:
        if week_end is None:
            week_end = find_default_week_end(conn)
        logger.info("=" * 60)
        logger.info(f"[constituents] week_end = {week_end:%Y-%m-%d} ({week_end:%a})")
        df, meta = compute_constituent_returns(week_end, conn, logger=logger)

    summary = build_theme_summary(df)
    out_dir = OUTPUT_ROOT / week_end.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"theme_constituents_returns_{week_end:%Y-%m-%d}.xlsx"
    save_excel(df, summary, meta, out_path, logger=logger)
    logger.info("=" * 60)
    return {"week_end": week_end, "n_rows": len(df), "path": out_path}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="테마별 구성종목 + 1W/1M 수익률 엑셀 export")
    p.add_argument("--week-end", default=None, help="기준 금요일 YYYY-MM-DD")
    args = p.parse_args()
    we = None
    if args.week_end:
        we = datetime.strptime(args.week_end, "%Y-%m-%d").date()
    log = get_logger("constituents")
    run(week_end=we, logger=log)
