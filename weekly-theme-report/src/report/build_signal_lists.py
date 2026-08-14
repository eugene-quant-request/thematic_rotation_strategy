# -*- coding: utf-8 -*-
"""
report/build_signal_lists.py
============================
주목해야 할 종목 리스트 — Long Signal vs Short Signal
  • Long Signal  : 다중 테마 노출 Top 15
                    (한 종목이 여러 테마에 동시 편입되어 있을수록 강한 시그널)
  • Short Signal : 공매도 잔고 급증 Top 15
                    (단순 SBR 수준이 아닌 1주간 SBR 변화량 %p 기준)

산출:
  output/weekly_report/{week_end}/10_signal_lists_top15.png
  + Excel sheets (build_weekly_charts.save_excel 에 long_signal/short_signal 시트 추가)
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import matplotlib.pyplot as plt
import matplotlib as mpl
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


# ---------------------------------------------------------------------------
# Font (한글)
# ---------------------------------------------------------------------------
def _setup_font():
    try:
        plt.rcParams["font.family"] = "Malgun Gothic"
        plt.rcParams["axes.unicode_minus"] = False
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 날짜 유틸
# ---------------------------------------------------------------------------
def _to_date(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return pd.to_datetime(v).date()


def _last_close_on_or_before(conn, target: date):
    r = conn.execute(
        "SELECT MAX(date) FROM stock_daily WHERE date <= ? AND close IS NOT NULL",
        [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


def _last_sbr_on_or_before(conn, target: date):
    r = conn.execute(
        "SELECT MAX(date) FROM stock_daily "
        "WHERE date <= ? AND short_balance_ratio IS NOT NULL",
        [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


# ---------------------------------------------------------------------------
# Long Signal — 다중 테마 노출 Top 15
# ---------------------------------------------------------------------------
def compute_long_signal(conn, cons: pd.DataFrame, week_end: date,
                        top_n: int = 15, min_themes: int = 2,
                        logger=None) -> pd.DataFrame:
    if logger is None:
        logger = get_logger("signals")
    cons2 = cons.copy()
    cons2["stock_code"] = cons2["stock_code"].astype(str).str.zfill(6)

    # 다중테마 노출 측정 = 서로 다른 MACRO narrative 에 동시 편입된 종목.
    # 같은 BATTERY 안의 셀+양극+음극에 다 들어간 종목은 narrative 1 개 노출로 카운트.
    # 단, 어떤 sub 에 노출됐는지는 핵심테마 칼럼에 sub 이름들로 보여준다.
    has_macro = "macro_theme_id" in cons2.columns
    if has_macro:
        grp = (cons2.groupby("stock_code")
                    .agg(macro_count=("macro_theme_id", "nunique"),
                         sub_count=("theme_id", "nunique"),
                         macro_names=("macro_theme_name_kr",
                                      lambda s: " / ".join(sorted(set(s)))),
                         sub_names=("theme_name_kr",
                                    lambda s: " / ".join(sorted(set(s)))))
                    .reset_index())
        grp = grp.rename(columns={"macro_count": "테마수",
                                   "sub_count":   "_sub_count"})
        # 표시 — '매크로 narrative 갯수' 가 테마수, 핵심테마는 sub 이름들 (가치사슬 위치)
        grp["핵심테마"] = grp["sub_names"]
    else:
        grp = (cons2.groupby("stock_code")
                    .agg(테마수=("theme_id", "nunique"),
                         핵심테마=("theme_name_kr",
                                  lambda s: " / ".join(sorted(set(s)))))
                    .reset_index())

    multi = grp[grp["테마수"] >= min_themes].copy()
    if multi.empty:
        logger.info("[signals] Long Signal: 다중 매크로 노출 종목 없음")
        return pd.DataFrame(columns=["rank", "stock_code", "종목", "테마수",
                                     "핵심테마", "1W_pct"])

    d_curr = _last_close_on_or_before(conn, week_end)
    d_pw   = _last_close_on_or_before(conn, week_end - timedelta(days=7))

    stocks = multi["stock_code"].tolist()
    conn.register("ss_df", pd.DataFrame({"stock_code": stocks}))
    px = conn.execute("""
        SELECT date, stock_code, close FROM stock_daily
        WHERE date IN (?, ?) AND stock_code IN (SELECT stock_code FROM ss_df)
    """, [d_pw, d_curr]).df()
    conn.unregister("ss_df")
    px["stock_code"] = px["stock_code"].astype(str).str.zfill(6)
    px["date"] = pd.to_datetime(px["date"]).dt.date
    cur = px[px["date"] == d_curr][["stock_code", "close"]].rename(columns={"close": "close_curr"})
    pw  = px[px["date"] == d_pw][["stock_code", "close"]].rename(columns={"close": "close_pw"})
    multi = multi.merge(cur, on="stock_code", how="left").merge(pw, on="stock_code", how="left")
    multi["ret_1w_pct"] = ((multi["close_curr"] / multi["close_pw"]) - 1) * 100

    sm = conn.execute("SELECT stock_code, stock_name FROM stock_master").df()
    sm["stock_code"] = sm["stock_code"].astype(str).str.zfill(6)
    multi = multi.merge(sm, on="stock_code", how="left")

    multi = multi.sort_values(["테마수", "ret_1w_pct"],
                              ascending=[False, False]).reset_index(drop=True)
    multi["rank"] = range(1, len(multi) + 1)
    out = (multi.head(top_n)
                .rename(columns={"stock_name": "종목",
                                 "ret_1w_pct": "1W_pct"})
                [["rank", "stock_code", "종목", "테마수", "핵심테마", "1W_pct"]])
    out["1W_pct"] = out["1W_pct"].round(1)
    logger.info(f"[signals] Long Signal Top {top_n}: 대상 다중 매크로 종목 "
                f"{len(multi)}개 중 상위 {len(out)}")
    return out


# ---------------------------------------------------------------------------
# Short Signal — 공매도 잔고 급증 Top 15
# ---------------------------------------------------------------------------
def compute_short_signal(conn, cons: pd.DataFrame, week_end: date,
                         top_n: int = 15, lookback_days: int = 7,
                         logger=None) -> pd.DataFrame:
    if logger is None:
        logger = get_logger("signals")
    cons2 = cons.copy()
    cons2["stock_code"] = cons2["stock_code"].astype(str).str.zfill(6)

    d_curr_sbr = _last_sbr_on_or_before(conn, week_end)
    if d_curr_sbr is None:
        logger.warning("[signals] Short Signal: SBR 데이터 없음")
        return pd.DataFrame()
    d_pw_sbr   = _last_sbr_on_or_before(conn, d_curr_sbr - timedelta(days=lookback_days))
    d_curr_px  = _last_close_on_or_before(conn, week_end)
    d_pw_px    = _last_close_on_or_before(conn, week_end - timedelta(days=7))
    logger.info(f"[signals] SBR delta: {d_pw_sbr} → {d_curr_sbr} "
                f"(1W return: {d_pw_px} → {d_curr_px})")

    stocks = sorted(set(cons2["stock_code"].tolist()))
    conn.register("ss_df", pd.DataFrame({"stock_code": stocks}))
    sbr = conn.execute("""
        SELECT date, stock_code, short_balance_ratio
        FROM stock_daily
        WHERE date IN (?, ?)
          AND stock_code IN (SELECT stock_code FROM ss_df)
          AND short_balance_ratio IS NOT NULL
    """, [d_pw_sbr, d_curr_sbr]).df()
    px = conn.execute("""
        SELECT date, stock_code, close FROM stock_daily
        WHERE date IN (?, ?)
          AND stock_code IN (SELECT stock_code FROM ss_df)
    """, [d_pw_px, d_curr_px]).df()
    conn.unregister("ss_df")
    sbr["stock_code"] = sbr["stock_code"].astype(str).str.zfill(6)
    px["stock_code"]  = px["stock_code"].astype(str).str.zfill(6)
    sbr["date"] = pd.to_datetime(sbr["date"]).dt.date
    px["date"]  = pd.to_datetime(px["date"]).dt.date

    s_c = sbr[sbr["date"] == d_curr_sbr][["stock_code", "short_balance_ratio"]].rename(
        columns={"short_balance_ratio": "sbr_curr"})
    s_p = sbr[sbr["date"] == d_pw_sbr][["stock_code", "short_balance_ratio"]].rename(
        columns={"short_balance_ratio": "sbr_pw"})
    df = s_c.merge(s_p, on="stock_code", how="inner")
    if df.empty:
        return pd.DataFrame()
    df["sbr_delta_pp"] = df["sbr_curr"] - df["sbr_pw"]

    p_c = px[px["date"] == d_curr_px][["stock_code", "close"]].rename(columns={"close": "close_curr"})
    p_p = px[px["date"] == d_pw_px][["stock_code", "close"]].rename(columns={"close": "close_pw"})
    df = df.merge(p_c, on="stock_code", how="left").merge(p_p, on="stock_code", how="left")
    df["ret_1w_pct"] = ((df["close_curr"] / df["close_pw"]) - 1) * 100

    theme_map = (cons2.groupby("stock_code")["theme_name_kr"]
                       .apply(lambda s: " / ".join(sorted(set(s)))))
    df["테마"] = df["stock_code"].map(theme_map)

    sm = conn.execute("SELECT stock_code, stock_name FROM stock_master").df()
    sm["stock_code"] = sm["stock_code"].astype(str).str.zfill(6)
    df = df.merge(sm, on="stock_code", how="left")

    df = df.sort_values("sbr_delta_pp", ascending=False).reset_index(drop=True)
    df["rank"] = range(1, len(df) + 1)
    out = (df.head(top_n)
             .rename(columns={"stock_name": "종목",
                              "sbr_delta_pp": "잔고변화_pp",
                              "ret_1w_pct": "1W_pct"})
             [["rank", "stock_code", "종목", "테마", "잔고변화_pp", "1W_pct",
               "sbr_curr", "sbr_pw"]])
    out["잔고변화_pp"] = out["잔고변화_pp"].round(2)
    out["1W_pct"]    = out["1W_pct"].round(1)
    out["sbr_curr"]  = out["sbr_curr"].round(2)
    out["sbr_pw"]    = out["sbr_pw"].round(2)
    logger.info(f"[signals] Short Signal Top {top_n}: {len(df)} 종목 중 상위 {len(out)}")
    return out


# ---------------------------------------------------------------------------
# PNG (Long + Short 한 장)
# ---------------------------------------------------------------------------
def _fmt_pct(v, with_pp=False):
    if pd.isna(v):
        return "-"
    sign = "+" if v >= 0 else ""
    suffix = "%p" if with_pp else "%"
    return f"{sign}{v:.1f}{suffix}" if not with_pp else f"{sign}{v:.2f}{suffix}"


def _color_for_pct(v):
    if pd.isna(v):
        return "#888888"
    return "#1A7F3F" if v >= 0 else "#C7382E"


def plot_signal_tables(long_df: pd.DataFrame, short_df: pd.DataFrame,
                       save_path: Path, week_end: date):
    _setup_font()
    fig = plt.figure(figsize=(13.5, 13.5))
    fig.suptitle(f"[주목해야 할 종목 리스트] Long Signal vs Short Signal "
                 f"(week ending {week_end:%Y-%m-%d})",
                 fontsize=15, fontweight="bold", y=0.98)

    gs = fig.add_gridspec(2, 1, hspace=0.18, top=0.94, bottom=0.03,
                          left=0.03, right=0.97)

    def _draw_table(ax, df, title, cols, col_widths, pct_col, pp_col=None):
        ax.set_axis_off()
        ax.set_title(title, fontsize=13, fontweight="bold",
                     loc="left", pad=10, color="#1F4E79")
        if df is None or df.empty:
            ax.text(0.5, 0.5, "데이터 없음", ha="center", va="center", fontsize=12)
            return
        data = df[cols].copy()
        # 표 셀 값 문자열화
        cell_text = []
        for _, r in data.iterrows():
            row = []
            for c in cols:
                v = r[c]
                if c == pct_col:
                    row.append(_fmt_pct(v))
                elif pp_col and c == pp_col:
                    row.append(_fmt_pct(v, with_pp=True))
                elif isinstance(v, float):
                    row.append(f"{v:.1f}" if not pd.isna(v) else "-")
                else:
                    row.append(str(v) if not pd.isna(v) else "-")
            cell_text.append(row)
        table = ax.table(cellText=cell_text, colLabels=cols,
                         loc="center", cellLoc="center",
                         colWidths=col_widths)
        table.auto_set_font_size(False)
        table.set_fontsize(10)
        table.scale(1, 1.55)
        # 헤더 스타일
        for j in range(len(cols)):
            cell = table[(0, j)]
            cell.set_facecolor("#D9E1F2")
            cell.set_text_props(weight="bold", color="#1F4E79")
        # 핵심테마/테마 컬럼 좌측정렬, 종목명 좌측정렬
        try:
            theme_col_idx = cols.index("핵심테마") if "핵심테마" in cols else cols.index("테마")
        except ValueError:
            theme_col_idx = None
        stock_col_idx = cols.index("종목")
        rank_col_idx = cols.index("Rank")
        for i in range(1, len(cell_text) + 1):
            for j in range(len(cols)):
                cell = table[(i, j)]
                cell.set_edgecolor("#BFBFBF")
                if j == stock_col_idx or (theme_col_idx is not None and j == theme_col_idx):
                    cell.set_text_props(ha="left")
                    cell._loc = "left"
                if j == rank_col_idx:
                    cell.set_text_props(weight="bold")
                # 색상: 1W / 잔고변화
                col_name = cols[j]
                if col_name == pct_col:
                    val = data.iloc[i - 1][col_name]
                    cell.set_text_props(color=_color_for_pct(val), weight="bold")
                if pp_col and col_name == pp_col:
                    val = data.iloc[i - 1][col_name]
                    cell.set_text_props(color="#C7382E", weight="bold")
                # 줄무늬
                if i % 2 == 0:
                    cell.set_facecolor("#F7F7F7")

    # Long
    ax1 = fig.add_subplot(gs[0, 0])
    long_view = long_df.rename(columns={"rank": "Rank", "1W_pct": "1W"})
    _draw_table(ax1, long_view,
                title="Long Signal — 다중테마 노출 Top 15",
                cols=["Rank", "종목", "테마수", "핵심테마", "1W"],
                col_widths=[0.05, 0.18, 0.07, 0.55, 0.10],
                pct_col="1W")

    # Short
    ax2 = fig.add_subplot(gs[1, 0])
    short_view = short_df.rename(columns={"rank": "Rank",
                                          "잔고변화_pp": "잔고변화",
                                          "1W_pct": "1W"})
    _draw_table(ax2, short_view,
                title="Short Signal — 공매도 잔고 급증 Top 15",
                cols=["Rank", "종목", "테마", "잔고변화", "1W"],
                col_widths=[0.05, 0.18, 0.50, 0.13, 0.10],
                pct_col="1W", pp_col="잔고변화")

    fig.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 엔트리
# ---------------------------------------------------------------------------
def run(week_end: Optional[date] = None, top_n: int = 15,
        out_dir: Optional[Path] = None, logger=None) -> dict:
    if logger is None:
        logger = get_logger("signals")

    with get_conn(read_only=True) as conn:
        if week_end is None:
            # config.resolve_week_end: CLI > config.WEEKLY_REPORT_WEEK_END > 자동(최신 close)
            week_end = config.resolve_week_end(conn=conn)
        cons = load_theme_constituents(logger=logger)
        long_df  = compute_long_signal(conn, cons, week_end,
                                       top_n=top_n, logger=logger)
        short_df = compute_short_signal(conn, cons, week_end,
                                        top_n=top_n, logger=logger)

    if out_dir is None:
        out_dir = config.OUTPUT_DIR / "weekly_report" / week_end.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)

    png_path = out_dir / "10_signal_lists_top15.png"
    plot_signal_tables(long_df, short_df, png_path, week_end)
    logger.info(f"   chart : {png_path.relative_to(config.PROJECT_ROOT)}")

    return {"week_end": week_end, "long_df": long_df, "short_df": short_df,
            "png_path": png_path}


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Long/Short Signal 종목 리스트")
    p.add_argument("--week-end", default=None, help="기준 금요일 YYYY-MM-DD")
    p.add_argument("--top", type=int, default=15)
    args = p.parse_args()
    we = (datetime.strptime(args.week_end, "%Y-%m-%d").date()
          if args.week_end else None)
    log = get_logger("signals")
    run(week_end=we, top_n=args.top, logger=log)
