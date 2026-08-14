# -*- coding: utf-8 -*-
"""
report/export_deepdive_data.py
==============================
Top Theme Deep Dive 데이터(차트 4개 분량)를 엑셀로 정리.
※ 그래프는 사용자가 엑셀에서 직접 작성. 본 모듈은 데이터만 산출.

리포트의 Deep Dive 4 차트 ↔ 엑셀 시트 매핑:
  ① 기관·외국인·개인 주간 수급 (W-4 … 이번주)  → 시트 `weekly_flow_5w`
  ② 테마 지수 3개월간 추이                        → 시트 `theme_index_3m`
  ③ Top5 종목의 Positioning (X=1W return, Y=거래대금 비중) → 시트 `top5_stocks`
  ④ Top5 종목의 거래대금 기여도 (share %)        → 시트 `top5_stocks` (같은 시트)

산출:
  output/weekly_report/{week_end}/theme_deepdive_data_{date}.xlsx
시트 목록:
  info, theme_summary, weekly_flow_5w, theme_index_3m, top5_stocks
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import numpy as np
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
# 날짜 헬퍼 (build_weekly_charts 와 동일 규칙, matplotlib 의존 피함)
# ---------------------------------------------------------------------------
def _to_date(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return pd.to_datetime(v).date()


def _find_default_week_end(conn) -> date:
    """config.resolve_week_end() 위임. 요일 제약 없음."""
    return config.resolve_week_end(conn=conn)


def _last_close_on_or_before(conn, target: date):
    r = conn.execute(
        "SELECT MAX(date) FROM stock_daily WHERE date <= ? AND close IS NOT NULL",
        [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


def _last_trading_on_or_before(conn, target: date):
    r = conn.execute("SELECT MAX(date) FROM stock_daily WHERE date <= ?",
                     [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


# ---------------------------------------------------------------------------
# ① 5주간 주간 수급 (기관/외국인/개인)
# ---------------------------------------------------------------------------
def compute_5week_flows(conn, cons: pd.DataFrame, theme_ids: list,
                        week_end: date, logger=None) -> pd.DataFrame:
    """
    이번주(week_end 기준일) + 직전 4주 = 총 5주 동안
    테마 구성종목들의 (기관, 외국인, 개인) 일별 순매수를 주간 합산.
    각 주는 정확히 7일(= 5거래일) 롤링 윈도우. week_end 요일 무관.
    Unit: 십억원 (Quantiwise 백만원 표기를 1000으로 나눈 환산)
    """
    if logger is None:
        logger = get_logger("deepdive")
    # 5주 윈도우: 각 주 끝 = week_end - 7*(4-i), 시작 = 끝 - 6일 (7일 포함)
    weeks = []
    for i in range(5):
        wend = week_end - timedelta(days=7 * (4 - i))
        wstart = wend - timedelta(days=6)
        label = "이번주" if i == 4 else f"W-{4 - i}"
        weeks.append({"label": label, "start": wstart, "end": wend})
    range_start = weeks[0]["start"]
    range_end = weeks[-1]["end"]
    logger.info(f"   [5w flows] {range_start} ~ {range_end} (5주)")

    conn.register("cons_df", cons[["theme_id", "stock_code"]])
    df = conn.execute("""
        SELECT date, stock_code,
               COALESCE(flow_institution, 0) AS flow_inst,
               COALESCE(flow_foreign,     0) AS flow_foreign,
               COALESCE(flow_individual,  0) AS flow_indiv
        FROM stock_daily
        WHERE stock_code IN (SELECT DISTINCT stock_code FROM cons_df)
          AND date BETWEEN ? AND ?
    """, [range_start, range_end]).df()
    conn.unregister("cons_df")
    df["date"] = pd.to_datetime(df["date"]).dt.date

    name_map = dict(zip(cons["theme_id"], cons["theme_name_kr"]))
    rows = []
    for tid in theme_ids:
        stocks = set(cons[cons["theme_id"] == tid]["stock_code"])
        tdf = df[df["stock_code"].isin(stocks)]
        for w in weeks:
            sub = tdf[(tdf["date"] >= w["start"]) & (tdf["date"] <= w["end"])]
            # 십억원 환산: raw / 1000 (Quantiwise 백만원 → 십억원)
            rows.append({
                "theme_id":       tid,
                "theme_name_kr":  name_map.get(tid, tid),
                "week_label":     w["label"],
                "week_start":     w["start"],
                "week_end":       w["end"],
                "기관_bn":         round(sub["flow_inst"].sum() / 1000, 2),
                "외국인_bn":       round(sub["flow_foreign"].sum() / 1000, 2),
                "개인_bn":         round(sub["flow_indiv"].sum() / 1000, 2),
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# ② 테마 지수 3개월간 추이
# ---------------------------------------------------------------------------
def compute_theme_index_3m(conn, theme_ids: list, week_end: date,
                           months: int = 3, logger=None) -> pd.DataFrame:
    if logger is None:
        logger = get_logger("deepdive")
    start = week_end - timedelta(days=30 * months)
    logger.info(f"   [index] {start} ~ {week_end} ({months}개월)")
    df = conn.execute("""
        SELECT date, theme_id, theme_name_kr, theme_index, theme_ret, n_constituents
        FROM theme_index_daily
        WHERE date BETWEEN ? AND ? AND weighting = 'equal'
        ORDER BY theme_id, date
    """, [start, week_end]).df()
    if theme_ids:
        df = df[df["theme_id"].isin(theme_ids)]
    df["date"] = pd.to_datetime(df["date"]).dt.date
    # 사용 편의: 기준일(=시리즈 첫 행) 100 기준 재기준화 컬럼 추가 → 엑셀 차트에서 비교 쉽게
    df["theme_index_rebased_100"] = (
        df.groupby("theme_id")["theme_index"]
          .transform(lambda s: s / s.iloc[0] * 100)
          .round(2)
    )
    df["theme_index"] = df["theme_index"].round(2)
    df["theme_ret"] = (df["theme_ret"] * 100).round(2)  # %p
    return df.reset_index(drop=True)


# ---------------------------------------------------------------------------
# ③④ Top 5 종목 — Positioning + 거래대금 기여도
# ---------------------------------------------------------------------------
def compute_top5_stocks(conn, cons: pd.DataFrame, theme_ids: list,
                        week_end: date, logger=None) -> pd.DataFrame:
    """
    각 테마별 주간 거래대금 상위 5개 종목:
      - rank, stock_code, stock_name
      - ret_1w_pct          (X축 ③ Positioning)
      - vt_week_bn          (주간 거래대금 십억원)
      - vt_share_pct        (Y축 ③ + ④ Top5 거래대금 기여도)
      - market_cap_bn       (버블 크기 등 보조)
    """
    if logger is None:
        logger = get_logger("deepdive")
    target_curr = week_end
    target_pw   = week_end - timedelta(days=7)
    d_curr      = _last_close_on_or_before(conn, target_curr)
    d_pw        = _last_close_on_or_before(conn, target_pw)
    # 주간 거래대금 합산 = (d_pw, d_curr] — 정확히 5거래일, 요일 무관
    wsa         = (d_pw + timedelta(days=1)) if d_pw else week_end - timedelta(days=6)
    logger.info(f"   [top5] curr={d_curr} prev_w={d_pw}, week sum {wsa}~{d_curr}")

    sm = conn.execute("SELECT stock_code, stock_name FROM stock_master").df()
    sm["stock_code"] = sm["stock_code"].astype(str).str.zfill(6)
    name_stock = dict(zip(sm["stock_code"], sm["stock_name"]))
    name_theme = dict(zip(cons["theme_id"], cons["theme_name_kr"]))

    conn.register("cons_df", cons[["theme_id", "stock_code"]])
    # market_cap 은 d_curr 가 NULL 일 수 있어 최신 non-null 값으로 별도 조회
    sql = """
    WITH px AS (
        SELECT date, stock_code, close, value_traded
        FROM stock_daily
        WHERE stock_code IN (SELECT DISTINCT stock_code FROM cons_df)
          AND date BETWEEN ? AND ?
    ),
    cw AS (SELECT stock_code, close FROM px WHERE date = ?),
    pw AS (SELECT stock_code, close FROM px WHERE date = ?),
    wk AS (SELECT stock_code, SUM(value_traded) AS vt_week FROM px
           WHERE date BETWEEN ? AND ? GROUP BY stock_code),
    mc_latest AS (
        SELECT stock_code, MAX(date) AS last_date
        FROM stock_daily
        WHERE stock_code IN (SELECT DISTINCT stock_code FROM cons_df)
          AND market_cap IS NOT NULL AND date <= ?
        GROUP BY stock_code
    ),
    mc AS (
        SELECT s.stock_code, s.market_cap
        FROM stock_daily s JOIN mc_latest l
          ON s.stock_code = l.stock_code AND s.date = l.last_date
    )
    SELECT c.theme_id, c.stock_code,
           cw.close       AS close_curr,
           pw.close       AS close_pw,
           mc.market_cap  AS market_cap_bn,
           wk.vt_week     AS vt_week_bn
    FROM cons_df c
    LEFT JOIN cw USING (stock_code)
    LEFT JOIN pw USING (stock_code)
    LEFT JOIN wk USING (stock_code)
    LEFT JOIN mc USING (stock_code)
    """
    df = conn.execute(sql, [d_pw, d_curr, d_curr, d_pw, wsa, d_curr, d_curr]).df()
    conn.unregister("cons_df")

    df["ret_1w_pct"] = ((df["close_curr"] / df["close_pw"]) - 1) * 100
    if theme_ids:
        df = df[df["theme_id"].isin(theme_ids)]

    rows = []
    for tid in theme_ids:
        g = df[df["theme_id"] == tid].dropna(subset=["vt_week_bn"])
        if g.empty:
            continue
        theme_total_vt = float(g["vt_week_bn"].sum())
        top5 = g.nlargest(5, "vt_week_bn")
        for rank, (_, r) in enumerate(top5.iterrows(), start=1):
            share = (r["vt_week_bn"] / theme_total_vt * 100) if theme_total_vt > 0 else None
            rows.append({
                "theme_id":      tid,
                "theme_name_kr": name_theme.get(tid, tid),
                "rank":          rank,
                "stock_code":    str(r["stock_code"]).zfill(6),
                "stock_name":    name_stock.get(str(r["stock_code"]).zfill(6), ""),
                "ret_1w_pct":    round(float(r["ret_1w_pct"]), 2)
                                  if pd.notna(r["ret_1w_pct"]) else None,
                "vt_week_bn":    round(float(r["vt_week_bn"]), 2),
                "vt_share_pct":  round(share, 2) if share is not None else None,
                "market_cap_bn": round(float(r["market_cap_bn"]), 2)
                                  if pd.notna(r["market_cap_bn"]) else None,
                "theme_vt_total_bn": round(theme_total_vt, 2),
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 테마 요약 (선정 근거)
# ---------------------------------------------------------------------------
def build_theme_summary(conn, cons: pd.DataFrame, theme_ids: list,
                        week_end: date) -> pd.DataFrame:
    """선정된 테마들에 대한 1W·1M·구성종목수 요약 — info 시트 보조."""
    target_curr = week_end
    target_pw   = week_end - timedelta(days=7)
    target_pm   = week_end - timedelta(days=28)
    d_curr = _last_close_on_or_before(conn, target_curr)
    d_pw   = _last_close_on_or_before(conn, target_pw)
    d_pm   = _last_close_on_or_before(conn, target_pm)

    conn.register("cons_df", cons[["theme_id", "stock_code"]])
    df = conn.execute("""
        WITH px AS (
            SELECT date, stock_code, close FROM stock_daily
            WHERE stock_code IN (SELECT DISTINCT stock_code FROM cons_df)
              AND date IN (?, ?, ?)
        ),
        cw AS (SELECT stock_code, close FROM px WHERE date = ?),
        pw AS (SELECT stock_code, close FROM px WHERE date = ?),
        pm AS (SELECT stock_code, close FROM px WHERE date = ?)
        SELECT c.theme_id, c.stock_code,
               cw.close AS close_curr, pw.close AS close_pw, pm.close AS close_pm
        FROM cons_df c
        LEFT JOIN cw USING (stock_code)
        LEFT JOIN pw USING (stock_code)
        LEFT JOIN pm USING (stock_code)
    """, [d_pm, d_pw, d_curr, d_curr, d_pw, d_pm]).df()
    conn.unregister("cons_df")

    df["ret_1w"] = df["close_curr"] / df["close_pw"] - 1
    df["ret_1m"] = df["close_curr"] / df["close_pm"] - 1

    name_map = dict(zip(cons["theme_id"], cons["theme_name_kr"]))
    rows = []
    for tid in theme_ids:
        g = df[df["theme_id"] == tid].dropna(subset=["ret_1w"])
        rows.append({
            "theme_id":      tid,
            "theme_name_kr": name_map.get(tid, tid),
            "n_constituents": int(len(g)),
            "ret_1w_pct":     round(float(g["ret_1w"].mean() * 100), 2)
                              if len(g) else None,
            "ret_1m_pct":     round(float(g.dropna(subset=["ret_1m"])["ret_1m"]
                                        .mean() * 100), 2)
                              if len(g.dropna(subset=["ret_1m"])) else None,
            "close_curr_date": d_curr,
            "close_prev_w_date": d_pw,
            "close_prev_m_date": d_pm,
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 엑셀 저장
# ---------------------------------------------------------------------------
def save_excel(week_end: date, theme_ids: list,
               theme_summary: pd.DataFrame,
               flow_5w: pd.DataFrame,
               index_3m: pd.DataFrame,
               top5: pd.DataFrame,
               out_dir: Path, logger=None) -> Path:
    if logger is None:
        logger = get_logger("deepdive")
    out_dir.mkdir(parents=True, exist_ok=True)
    save_path = out_dir / f"theme_deepdive_data_{week_end:%Y-%m-%d}.xlsx"

    info = pd.DataFrame([
        ("week_end (target Fri)", week_end),
        ("themes",                 ", ".join(theme_ids)),
        ("n_themes",               len(theme_ids)),
        ("rows: weekly_flow_5w",   len(flow_5w)),
        ("rows: theme_index_3m",   len(index_3m)),
        ("rows: top5_stocks",      len(top5)),
        ("generated_at",           datetime.now().replace(microsecond=0)),
        ("unit (flow, vt, mcap)",  "십억원 (krw bil)"),
        ("note",                   "엑셀 차트는 별도 작성 — 본 파일은 데이터만 제공"),
    ], columns=["key", "value"])

    # stock_code 는 6자리 텍스트로 강제(Excel 자동 숫자 변환 방지)
    if "stock_code" in top5.columns:
        top5 = top5.copy()
        top5["stock_code"] = top5["stock_code"].astype(str).str.zfill(6)

    with pd.ExcelWriter(save_path, engine="openpyxl") as w:
        info.to_excel(w, sheet_name="info", index=False)
        theme_summary.to_excel(w, sheet_name="theme_summary", index=False)
        flow_5w.to_excel(w, sheet_name="weekly_flow_5w", index=False)
        index_3m.to_excel(w, sheet_name="theme_index_3m", index=False)
        top5.to_excel(w, sheet_name="top5_stocks", index=False)

        # stock_code 열을 텍스트 포맷으로 — 앞자리 0 유지
        top5_ws = w.sheets["top5_stocks"]
        headers = [c.value for c in top5_ws[1]]
        if "stock_code" in headers:
            col_idx = headers.index("stock_code") + 1
            for row in top5_ws.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx):
                for cell in row:
                    cell.number_format = "@"
                    if cell.value is not None:
                        cell.value = str(cell.value).zfill(6)

        # 컬럼 너비
        for ws in w.sheets.values():
            for col_cells in ws.columns:
                max_len = max((len(str(c.value)) if c.value is not None else 0)
                              for c in col_cells)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 3, 38)

    logger.info(f"[deepdive] 저장: {save_path.relative_to(config.PROJECT_ROOT)}")
    return save_path


# ---------------------------------------------------------------------------
# 엔트리
# ---------------------------------------------------------------------------
def run(week_end: Optional[date] = None,
        top_n_themes: int = 5,
        theme_ids: Optional[list] = None,
        logger=None) -> dict:
    if logger is None:
        logger = get_logger("deepdive")

    # 늦은 import (matplotlib 의존성 피하기) — Top N 선정용으로 metrics 계산
    from report.build_weekly_charts import compute_metrics

    with get_conn(read_only=True) as conn:
        if week_end is None:
            week_end = _find_default_week_end(conn)
        logger.info("=" * 60)
        logger.info(f"[deepdive] week_end = {week_end:%Y-%m-%d}")

        # 시총·Top50 필터된 구성종목
        cons = load_theme_constituents(logger=logger)
        cons["stock_code"] = cons["stock_code"].astype(str).str.zfill(6)

        if not theme_ids:
            # Top N 테마 (1W 수익률 내림차순)
            metrics_df, _ = compute_metrics(week_end, conn, logger=logger)
            sel = metrics_df.nlargest(top_n_themes, "ret_1w_pct")
            theme_ids = sel["theme_id"].tolist()
        logger.info(f"[deepdive] 대상 테마: {theme_ids}")

        theme_summary = build_theme_summary(conn, cons, theme_ids, week_end)
        flow_5w       = compute_5week_flows(conn, cons, theme_ids, week_end, logger=logger)
        index_3m      = compute_theme_index_3m(conn, theme_ids, week_end, months=3, logger=logger)
        top5          = compute_top5_stocks(conn, cons, theme_ids, week_end, logger=logger)

    out_dir = OUTPUT_ROOT / week_end.isoformat()
    path = save_excel(week_end, theme_ids, theme_summary,
                      flow_5w, index_3m, top5, out_dir, logger=logger)
    logger.info("=" * 60)
    return {"week_end": week_end, "theme_ids": theme_ids,
            "path": path,
            "summary_rows":     len(theme_summary),
            "flow_5w_rows":     len(flow_5w),
            "index_3m_rows":    len(index_3m),
            "top5_rows":        len(top5)}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Top Theme Deep Dive — 데이터만 엑셀로 산출")
    p.add_argument("--week-end", default=None, help="기준 금요일 YYYY-MM-DD")
    p.add_argument("--top", type=int, default=5, help="대상 테마 수(1W 수익률 상위)")
    p.add_argument("--themes", nargs="*", default=None,
                   help="명시 테마 id 목록 (지정 시 --top 무시) 예: HBM OBESITY SMR")
    args = p.parse_args()
    we = (datetime.strptime(args.week_end, "%Y-%m-%d").date()
          if args.week_end else None)
    log = get_logger("deepdive")
    run(week_end=we, top_n_themes=args.top, theme_ids=args.themes, logger=log)
