# -*- coding: utf-8 -*-
"""
report/build_news_flow_tracker.py
=================================
News Flow Tracker — Catalyst Score 상위 10개 테마 카드 (mock_v6 5페이지 디자인).

카드 구성:
  ┌──────────────────────────────────────────────────────────┐
  │ 테마명  +1W%(배지)               카테고리 타입 (Top2 자동) │
  │ Catalyst Score: X / 35                                    │
  │ [■■■■■■■░░░░░░░░░░] 프로그레스바                          │
  │                                                            │
  │ 실적발표    1   한미약품 2분기 실적 발표                   │
  │ 정책       3   한·미 SMR 협력 MOU 갱신                    │
  │ 수주/계약   5   체코 원전 본계약 임박 보도                 │
  │ ...                                                        │
  └──────────────────────────────────────────────────────────┘

산출:
  output/weekly_report/{week_end}/07_news_flow_tracker.png
  엑셀 시트 'news_flow'
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
SRC_DIR = _THIS_DIR.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import config  # noqa: E402
from utils_io import get_logger  # noqa: E402
from db.db_utils import get_conn  # noqa: E402
from db.score_catalyst import (  # noqa: E402
    CATEGORIES, _categorize, _source_weight,
)
from db.build_theme_index import load_theme_constituents  # noqa: E402

# 한글 폰트
for _fam in ["Malgun Gothic", "NanumGothic", "AppleGothic"]:
    try:
        mpl.rcParams["font.family"] = _fam
        break
    except Exception:
        continue
mpl.rcParams["axes.unicode_minus"] = False


# ---------------------------------------------------------------------------
# 카테고리 표시
# ---------------------------------------------------------------------------
CATEGORY_DISPLAY = {
    "earnings": "실적발표",
    "policy":   "정책",
    "order":    "수주/계약",
    "supply":   "공급망",
    "regul":    "규제/제재",
    "ma":       "M&A",
    "launch":   "제품출시",
}
DISPLAY_ORDER = ["earnings", "policy", "order", "supply", "regul", "ma", "launch"]
MAX_SCORE_PER_CAT = 5
MAX_TOTAL = MAX_SCORE_PER_CAT * len(DISPLAY_ORDER)  # 35


# ---------------------------------------------------------------------------
# 데이터 산출
# ---------------------------------------------------------------------------
def compute_news_flow(asof_date: date, window_days: int = 7, tau: float = 3.0,
                      logger=None) -> tuple[pd.DataFrame, dict]:
    """
    Returns:
      agg : DataFrame (theme_id, category, score_raw, score_5, n_news,
                       title, link, pub_date, theme_name_kr)
      name_map : {theme_id: theme_name_kr}
    """
    if logger is None:
        logger = get_logger("news_flow")
    cutoff = asof_date - timedelta(days=window_days)

    # 테마명 매핑
    cons = load_theme_constituents(logger=logger)
    cons["stock_code"] = cons["stock_code"].astype(str)
    name_map = dict(zip(cons["theme_id"], cons["theme_name_kr"]))

    with get_conn(read_only=True) as conn:
        df = conn.execute("""
            SELECT tn.theme_id, a.url_hash, a.title, a.description,
                   a.pub_date, a.source_domain, a.link
            FROM theme_news tn JOIN news_articles a USING (url_hash)
            WHERE a.pub_date BETWEEN ? AND ?
        """, [cutoff, asof_date]).df()

    if df.empty:
        logger.info("[news_flow] 윈도 내 뉴스 없음")
        return pd.DataFrame(), name_map

    # 가중치
    df["pub_date"] = pd.to_datetime(df["pub_date"]).dt.date
    df["days_old"] = df["pub_date"].apply(lambda d: max(0, (asof_date - d).days))
    df["decay"]    = np.exp(-df["days_old"] / max(tau, 1e-6))
    df["src_w"]    = df["source_domain"].fillna("").apply(_source_weight)
    df["weight"]   = df["decay"] * df["src_w"]

    # 분류 (한 뉴스가 여러 카테고리에 속할 수 있음)
    df["text"] = (df["title"].fillna("") + " " +
                  df["description"].fillna("")).astype(str)
    df["cats"] = df["text"].apply(_categorize)

    # (theme, category, news) 행으로 펼치기
    rows = []
    for r in df.itertuples():
        if not r.cats:
            continue
        for cat in r.cats:
            rows.append({
                "theme_id": r.theme_id, "category": cat,
                "weight":   r.weight,    "title":    r.title,
                "link":     r.link,      "pub_date": r.pub_date,
            })
    if not rows:
        logger.info("[news_flow] 카테고리 매칭된 뉴스 없음")
        return pd.DataFrame(), name_map
    expanded = pd.DataFrame(rows)

    # (theme, category): score_raw 합, top headline
    grp = expanded.groupby(["theme_id", "category"])
    agg = grp.agg(score_raw=("weight", "sum"),
                  n_news=("weight", "count")).reset_index()
    top_hdl = (expanded.sort_values(["theme_id", "category", "weight"],
                                    ascending=[True, True, False])
                       .drop_duplicates(["theme_id", "category"])
                       [["theme_id", "category", "title", "link", "pub_date"]])
    agg = agg.merge(top_hdl, on=["theme_id", "category"])

    # 카테고리별 1~5 스케일 정규화 (mock 의 /5 표기 맞추기)
    def _to_5(s: pd.Series) -> pd.Series:
        m = s.max()
        if not m or m <= 0:
            return s * 0
        scaled = (s / m * MAX_SCORE_PER_CAT).round().clip(1, MAX_SCORE_PER_CAT)
        return scaled.astype(int)
    agg["score_5"] = (agg.groupby("category")["score_raw"]
                         .transform(_to_5))
    agg["theme_name_kr"] = agg["theme_id"].map(name_map)
    return agg, name_map


def _fetch_ret_1w(theme_ids: list[str]) -> dict:
    """theme_index_daily 에서 1W 수익률 추출 (배지용)."""
    if not theme_ids:
        return {}
    with get_conn(read_only=True) as conn:
        df = conn.execute("""
            WITH ranked AS (
                SELECT theme_id, date, theme_index,
                       ROW_NUMBER() OVER (PARTITION BY theme_id ORDER BY date DESC) rn
                FROM theme_index_daily WHERE weighting='equal'
            )
            SELECT cur.theme_id,
                   (cur.theme_index / w.theme_index - 1) * 100 AS ret_1w_pct
            FROM ranked cur JOIN ranked w USING (theme_id)
            WHERE cur.rn = 1 AND w.rn = 6
        """).df()
    return dict(zip(df["theme_id"], df["ret_1w_pct"]))


def make_cards(agg: pd.DataFrame, top_n: int = 10) -> list[dict]:
    """카드 데이터 빌드 — Catalyst Score 총합 내림차순 Top N."""
    if agg.empty:
        return []
    totals = (agg.groupby(["theme_id", "theme_name_kr"])
                 .agg(total_score=("score_5", "sum"))
                 .reset_index()
                 .sort_values("total_score", ascending=False))
    top_themes = totals.head(top_n)
    ret_map = _fetch_ret_1w(top_themes["theme_id"].tolist())

    cards = []
    for _, row in top_themes.iterrows():
        tid = row["theme_id"]
        tdata = agg[agg["theme_id"] == tid]

        cat_rows = []
        for cat in DISPLAY_ORDER:
            r = tdata[tdata["category"] == cat]
            if len(r) == 0:
                continue
            headline = str(r["title"].iloc[0])
            if len(headline) > 55:
                headline = headline[:54] + "…"
            cat_rows.append({
                "category":    cat,
                "category_kr": CATEGORY_DISPLAY[cat],
                "score":       int(r["score_5"].iloc[0]),
                "headline":    headline,
                "link":        str(r["link"].iloc[0]),
            })
        # Type tag = Top2 카테고리
        top2 = sorted(cat_rows, key=lambda x: -x["score"])[:2]
        type_tag = " · ".join(c["category_kr"].split("/")[0] for c in top2)

        cards.append({
            "theme_id":      tid,
            "theme_name_kr": row["theme_name_kr"],
            "total_score":   int(row["total_score"]),
            "ret_1w_pct":    ret_map.get(tid),
            "type_tag":      type_tag,
            "categories":    cat_rows,
        })
    return cards


# ---------------------------------------------------------------------------
# 차트
# ---------------------------------------------------------------------------
def _draw_card(ax, card: dict):
    """단일 카드 렌더."""
    ax.axis("off")
    ax.set_xlim(0, 1); ax.set_ylim(0, 1)

    # 외곽
    ax.add_patch(plt.Rectangle((0.01, 0.01), 0.98, 0.98,
                               facecolor="white", edgecolor="#D1D5DB",
                               linewidth=1.0, transform=ax.transAxes))

    # 헤더: 테마명
    ax.text(0.035, 0.92, card["theme_name_kr"],
            fontsize=13, fontweight="bold", color="#1F2937",
            va="center", transform=ax.transAxes)

    # 1W 수익률 배지 (테마명 옆)
    if card["ret_1w_pct"] is not None:
        ret = card["ret_1w_pct"]
        badge_color = "#2E7DC8" if ret >= 0 else "#D14545"
        sign = "+" if ret >= 0 else ""
        badge_x = 0.04 + 0.022 * len(card["theme_name_kr"])
        # 배경 박스
        ax.add_patch(plt.Rectangle((badge_x, 0.895), 0.10, 0.055,
                                   facecolor=badge_color, edgecolor="none",
                                   transform=ax.transAxes))
        ax.text(badge_x + 0.05, 0.923, f"{sign}{ret:.2f}%",
                fontsize=9.5, color="white", fontweight="bold",
                va="center", ha="center", transform=ax.transAxes)

    # 타입 태그 (우상단)
    ax.text(0.965, 0.92, card["type_tag"],
            fontsize=9.5, color="#6B7280", va="center", ha="right",
            style="italic", transform=ax.transAxes)

    # Catalyst Score 텍스트
    ax.text(0.035, 0.835, f"Catalyst Score: {card['total_score']} / {MAX_TOTAL}",
            fontsize=9.5, color="#6B7280", va="center",
            transform=ax.transAxes)

    # 프로그레스 바
    ratio = max(0.0, min(1.0, card["total_score"] / MAX_TOTAL))
    bar_y, bar_h = 0.805, 0.022
    ax.add_patch(plt.Rectangle((0.035, bar_y), 0.93, bar_h,
                               facecolor="#E5E7EB", edgecolor="none",
                               transform=ax.transAxes))
    ax.add_patch(plt.Rectangle((0.035, bar_y), 0.93 * ratio, bar_h,
                               facecolor="#3B82F6", edgecolor="none",
                               transform=ax.transAxes))

    # 카테고리 표 (행 간격)
    y = 0.73
    row_h = 0.095
    for c in card["categories"]:
        # 카테고리명
        ax.text(0.035, y, c["category_kr"],
                fontsize=10, color="#374151", va="center",
                transform=ax.transAxes)
        # 점수 (가운데, 작은 배경)
        ax.text(0.225, y, str(c["score"]),
                fontsize=10, color="#1F2937", fontweight="bold",
                va="center", ha="center", transform=ax.transAxes)
        # 헤드라인 (한 줄 근거)
        ax.text(0.25, y, c["headline"],
                fontsize=9.5, color="#1F2937", va="center",
                transform=ax.transAxes)
        y -= row_h
        if y < 0.05:
            break


def plot_news_flow(cards: list[dict], save_path: Path, week_end: date,
                   top_n: int = 10) -> Path:
    if not cards:
        return save_path
    n = min(len(cards), top_n)
    n_cols = 2
    n_rows = (n + n_cols - 1) // n_cols

    fig, axes = plt.subplots(n_rows, n_cols, figsize=(15.5, 3.6 * n_rows))
    axes = np.array(axes).flatten()

    for i in range(n):
        _draw_card(axes[i], cards[i])
    for j in range(n, len(axes)):
        axes[j].axis("off")

    fig.suptitle("News Flow Tracker", fontsize=15, fontweight="bold",
                 x=0.02, y=0.985, ha="left", color="#1F2937")
    fig.text(0.02, 0.957,
             f"week_end {week_end:%Y-%m-%d}  ·  "
             f"Catalyst Score 상위 {top_n}개 테마. "
             f"카테고리별 점수와 한 줄 근거를 함께 표기.",
             fontsize=9.5, color="#6B7280")

    plt.tight_layout(rect=(0, 0, 1, 0.945))
    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


def make_excel_table(cards: list[dict]) -> pd.DataFrame:
    """엑셀 시트용 — 카드를 long 포맷으로 펼침."""
    rows = []
    for rank, c in enumerate(cards, start=1):
        for cat in c["categories"]:
            rows.append({
                "rank":          rank,
                "theme_id":      c["theme_id"],
                "theme_name_kr": c["theme_name_kr"],
                "total_score":   c["total_score"],
                "ret_1w_pct":    round(c["ret_1w_pct"], 2) if c["ret_1w_pct"] is not None else None,
                "type_tag":      c["type_tag"],
                "category":      cat["category_kr"],
                "score":         cat["score"],
                "headline":      cat["headline"],
                "url":           cat["link"],
            })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 엔트리
# ---------------------------------------------------------------------------
def run(asof_date: Optional[date] = None, week_end: Optional[date] = None,
        window_days: int = 7, tau: float = 3.0, top_n: int = 10,
        logger=None) -> dict:
    if logger is None:
        logger = get_logger("news_flow")
    if asof_date is None:
        asof_date = date.today()
    if week_end is None:
        week_end = asof_date

    logger.info(f"[news_flow] asof={asof_date} window={window_days}d tau={tau} top={top_n}")
    agg, _name_map = compute_news_flow(asof_date, window_days, tau, logger=logger)
    cards = make_cards(agg, top_n=top_n)
    logger.info(f"[news_flow] Top {len(cards)} 테마 카드 생성: "
                f"{[(c['theme_name_kr'], c['total_score']) for c in cards]}")

    out_dir = config.OUTPUT_DIR / "weekly_report" / week_end.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / f"07_news_flow_tracker_top{top_n}.png"
    plot_news_flow(cards, png_path, week_end, top_n=top_n)

    table = make_excel_table(cards)
    return {"cards": cards, "table": table, "path": png_path}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="News Flow Tracker PNG 생성")
    p.add_argument("--asof", default=None, help="기준일 YYYY-MM-DD (없으면 오늘)")
    p.add_argument("--week-end", default=None, help="output 폴더용 week_end")
    p.add_argument("--window", type=int, default=7)
    p.add_argument("--tau", type=float, default=3.0)
    p.add_argument("--top", type=int, default=10)
    args = p.parse_args()
    asof = datetime.strptime(args.asof, "%Y-%m-%d").date() if args.asof else None
    we = datetime.strptime(args.week_end, "%Y-%m-%d").date() if args.week_end else None
    log = get_logger("news_flow")
    run(asof_date=asof, week_end=we, window_days=args.window, tau=args.tau,
        top_n=args.top, logger=log)
