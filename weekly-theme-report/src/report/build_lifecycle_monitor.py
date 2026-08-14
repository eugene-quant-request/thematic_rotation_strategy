# -*- coding: utf-8 -*-
"""
report/build_lifecycle_monitor.py
=================================
Theme Life Cycle Monitor — 6단계 분류 + Classification Plane (2D) + 테마별 자동 설명.

6단계 (mock_v6 기준):
  Leadership   : 가격·거래대금·Breadth 동시 상위, 외국인/기관 수급 확인
  Acceleration : 우상향 초기/중기. 가격 상승 + 거래대금 증가 + 뉴스 촉매 지속
  Emerging     : 뉴스/이벤트는 증가하나 가격·수급 확산은 초기 단계
  Crowded      : 성과·뉴스는 최상위이나 공매도/개인 쏠림/거래대금 과열 동반
  Cooling      : 가격 하락 + 거래대금 둔화 + Breadth 약화 + 수급 이탈
  Reversal     : 가격은 부진하지만 단기 반등 + 카탈리스트 재유입, 하방 압력 제한

산출:
  04_lifecycle_plane.png   — Classification Plane (테마 산점도)
  05_lifecycle_stages.png  — 6단계 카드 (테마 + 자동 설명)
  엑셀에 추가 시트 : lifecycle / lifecycle_text
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path
from typing import Optional

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.patches as mpatches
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

# 한글 폰트
for _fam in ["Malgun Gothic", "NanumGothic", "AppleGothic"]:
    try:
        mpl.rcParams["font.family"] = _fam
        break
    except Exception:
        continue
mpl.rcParams["axes.unicode_minus"] = False

# ---------------------------------------------------------------------------
# 단계 정의
# ---------------------------------------------------------------------------
STAGES = ["Leadership", "Acceleration", "Emerging",
          "Crowded", "Cooling", "Reversal", "Neutral"]

STAGE_COLORS = {
    "Leadership":   "#1F4D8A",   # 진한 남색
    "Acceleration": "#2E8B6B",   # 짙은 녹색
    "Emerging":     "#7B6FE0",   # 보라
    "Crowded":      "#9B3A47",   # 짙은 적
    "Cooling":      "#C9622B",   # 주황
    "Reversal":     "#3F9A56",   # 옅은 녹색
    "Neutral":      "#9CA3AF",   # 회색
}

STAGE_DEFINITIONS = {
    "Leadership":   "가격·거래대금·Breadth 동시 상위, 외국인/기관 수급 확인",
    "Acceleration": "우상향 초기/중기. 가격 상승 + 거래대금 증가 + 뉴스 촉매 지속",
    "Emerging":     "뉴스/이벤트는 증가하나 가격·수급 확산은 초기 단계",
    "Crowded":      "성과·뉴스는 최상위이나 공매도/개인 쏠림/거래대금 과열 동반",
    "Cooling":      "가격 하락 + 거래대금 둔화 + Breadth 약화 + 수급 이탈",
    "Reversal":     "가격은 부진하지만 단기 반등 + 카탈리스트 재유입, 하방 압력 제한",
}


# ---------------------------------------------------------------------------
# 보조
# ---------------------------------------------------------------------------
def _pctile(s: pd.Series) -> pd.Series:
    """0~100 백분위 점수."""
    return (s.rank(pct=True) * 100).astype(float)


def _fetch_catalyst(conn) -> pd.DataFrame:
    r = conn.execute("SELECT MAX(asof_date) FROM theme_catalyst_daily").fetchone()
    if not r or r[0] is None:
        return pd.DataFrame(columns=["theme_id", "catalyst_score", "n_news"])
    return conn.execute("""
        SELECT theme_id, catalyst_score, n_news
        FROM theme_catalyst_daily WHERE asof_date = ?
    """, [r[0]]).df()


def _fetch_theme_short_avg(conn) -> dict:
    """테마별 평균 공매도잔고비율 (최신 일자, 구성종목 평균). Risk 산출용."""
    from db.build_theme_index import load_theme_constituents
    try:
        cons = load_theme_constituents()
    except Exception:
        return {}
    cons["stock_code"] = cons["stock_code"].astype(str).str.zfill(6)
    short_df = conn.execute("""
        WITH latest AS (
            SELECT stock_code, MAX(date) AS d
            FROM stock_daily WHERE short_balance_ratio IS NOT NULL
            GROUP BY stock_code
        )
        SELECT s.stock_code, s.short_balance_ratio
        FROM stock_daily s JOIN latest l
          ON s.stock_code = l.stock_code AND s.date = l.d
    """).df()
    short_map = dict(zip(short_df["stock_code"].astype(str).str.zfill(6),
                         short_df["short_balance_ratio"].astype(float)))
    cons["_sh"] = cons["stock_code"].map(short_map)
    return cons.groupby("theme_id")["_sh"].mean().to_dict()


# ---------------------------------------------------------------------------
# 분류
# ---------------------------------------------------------------------------
def classify_lifecycle(metrics_df: pd.DataFrame,
                       catalyst_df: pd.DataFrame,
                       theme_short_map: Optional[dict] = None) -> pd.DataFrame:
    """
    metrics_df : compute_metrics 의 산출(theme_id, ret_1w_pct, ret_1m_pct,
                 concentration, flow_fi_1w_bn, top5_value_traded_bn 등)
    catalyst_df: theme_id, catalyst_score, n_news (없으면 0)
    theme_short_map: {theme_id: 평균 공매도잔고비율} — Risk 점수 산출용

    Returns: 입력 + 6팩터 점수(Price/Volume/Breadth/News·Event/Flow/Risk) + stage
    """
    df = metrics_df.copy()
    df = df.merge(catalyst_df, on="theme_id", how="left")
    df["catalyst_score"] = df["catalyst_score"].fillna(0.0)
    df["n_news"] = df["n_news"].fillna(0).astype(int)

    # 6개 신호 → 0~100 백분위
    df["mom_score"]     = _pctile((df["ret_1w_pct"].fillna(0) + df["ret_1m_pct"].fillna(0)) / 2)
    df["catalyst_norm"] = _pctile(df["catalyst_score"])
    df["flow_score"]    = _pctile(df["flow_fi_1w_bn"].fillna(0))
    df["breadth_score"] = 100 - _pctile(df["concentration"].fillna(50))   # 낮은 집중도 = 높은 breadth
    df["volume_score"]  = _pctile(df["top5_value_traded_bn"].fillna(0))

    # Risk 점수 (과열·집중 지표 합성)
    #   - 집중도(concentration_pct): 높을수록 위험 (40%)
    #   - 공매도잔고 백분위(short_pct): 높을수록 위험 (30%)
    #   - 과열 보너스(crowd_bonus): mom·catalyst 모두 ≥ 50일 때 가산 (30%)
    df["short_balance_avg"] = df["theme_id"].map(theme_short_map or {})
    short_pct = _pctile(df["short_balance_avg"].fillna(df["short_balance_avg"].median()))
    concentration_pct = _pctile(df["concentration"].fillna(50))
    crowd_bonus = (((df["mom_score"] + df["catalyst_norm"]) / 2 - 50)
                   .clip(lower=0) * 2).clip(0, 100)
    df["risk_score"] = (0.4 * concentration_pct
                        + 0.3 * short_pct
                        + 0.3 * crowd_bonus).clip(0, 100)

    # Classification Plane 좌표
    df["x_momentum"]      = (df["mom_score"] + df["volume_score"]) / 2
    df["y_catalyst_flow"] = (df["catalyst_norm"] + df["flow_score"]) / 2

    def _classify(r):
        m, c, f = r["mom_score"], r["catalyst_norm"], r["flow_score"]
        b, v    = r["breadth_score"], r["volume_score"]
        r1w     = r["ret_1w_pct"] if pd.notna(r["ret_1w_pct"]) else 0.0
        r1m     = r["ret_1m_pct"] if pd.notna(r["ret_1m_pct"]) else 0.0
        # 우선순위: 더 구체적인 것부터
        # Crowded : 모멘텀·카탈리스트 최상위지만 breadth 약함 또는 거래량 과열
        if m >= 75 and c >= 65 and (b <= 35 or v >= 85):
            return "Crowded"
        # Leadership: 모멘텀·수급·breadth 모두 양호
        if m >= 65 and f >= 50 and b >= 50:
            return "Leadership"
        # Acceleration: 가격 상승 + 거래대금/카탈리스트 우상향
        if r1m > 0 and m >= 50 and (c >= 50 or v >= 50):
            return "Acceleration"
        # Emerging: 카탈리스트는 뜨겁지만 가격 확산 아직
        if c >= 60 and m <= 55:
            return "Emerging"
        # Reversal: 단기 반등 (1W > 1M, 1M 부진)
        if r1w > r1m + 2.0 and r1m < 0:
            return "Reversal"
        # Cooling: 모멘텀·수급·breadth 동반 약화
        if m <= 35 and f <= 50 and b <= 50:
            return "Cooling"
        return "Neutral"

    df["stage"] = df.apply(_classify, axis=1)
    return df


def generate_stage_text(row) -> str:
    """테마별 자동 한 줄 설명 (단계별 템플릿 + 핵심 수치)."""
    s = row["stage"]
    n = row["theme_name_kr"]
    r1w = row.get("ret_1w_pct", float("nan"))
    r1m = row.get("ret_1m_pct", float("nan"))
    b = row.get("breadth_score", float("nan"))
    flow_word = ("양호" if row["flow_score"] >= 60
                 else ("약화" if row["flow_score"] < 40 else "중립"))
    catalyst_word = ("강함" if row["catalyst_norm"] >= 70
                     else ("보통" if row["catalyst_norm"] >= 40 else "약함"))
    n_news = int(row.get("n_news", 0))

    if s == "Leadership":
        return (f"{n}: 1W {r1w:+.1f}% / Breadth {b:.0f} / 외기관 수급 {flow_word}")
    if s == "Acceleration":
        return (f"{n}: 1M {r1m:+.1f}% 우상향, 카탈리스트 {catalyst_word}, 거래대금 활발")
    if s == "Emerging":
        return (f"{n}: 뉴스 {n_news}건 활발하나 가격 확산 초기 (1W {r1w:+.1f}%)")
    if s == "Crowded":
        return (f"{n}: 성과·뉴스 최상위지만 Breadth {b:.0f} 쏠림 동반")
    if s == "Cooling":
        return (f"{n}: 1W {r1w:+.1f}% / 1M {r1m:+.1f}% / 수급 {flow_word}")
    if s == "Reversal":
        return (f"{n}: 1M {r1m:+.1f}% 부진하나 1W {r1w:+.1f}% 단기 반등")
    return f"{n}: 뚜렷한 시그널 없음"


# ---------------------------------------------------------------------------
# 차트 ④ Classification Plane
# ---------------------------------------------------------------------------
def plot_classification_plane(df: pd.DataFrame, save_path: Path, week_end: date) -> Path:
    fig, ax = plt.subplots(figsize=(11, 7.5))

    # 4분면 가이드
    ax.axhline(50, color="#D1D5DB", linewidth=0.7, zorder=0)
    ax.axvline(50, color="#D1D5DB", linewidth=0.7, zorder=0)
    # 분면 라벨
    ax.text(76, 96, "Leadership / Crowded", ha="center", fontsize=10.5,
            color="#9CA3AF", style="italic")
    ax.text(24, 96, "Emerging", ha="center", fontsize=10.5,
            color="#9CA3AF", style="italic")
    ax.text(76, 4, "Acceleration", ha="center", fontsize=10.5,
            color="#9CA3AF", style="italic")
    ax.text(24, 4, "Cooling / Reversal", ha="center", fontsize=10.5,
            color="#9CA3AF", style="italic")

    # 점 + 라벨 (살짝 어긋난 위치 라벨 충돌 방지)
    for _, r in df.iterrows():
        c = STAGE_COLORS.get(r["stage"], STAGE_COLORS["Neutral"])
        ax.scatter(r["x_momentum"], r["y_catalyst_flow"],
                   s=180, c=c, edgecolors="white", linewidths=1.6, zorder=3)
        ax.annotate(r["theme_name_kr"],
                    (r["x_momentum"], r["y_catalyst_flow"]),
                    xytext=(0, 7), textcoords="offset points",
                    ha="center", fontsize=9.5, color="#1F2937", fontweight="bold")

    ax.set_xlabel("Momentum Score  (수익률 + 거래대금)", fontsize=10.5)
    ax.set_ylabel("Catalyst & Flow Score  (뉴스 + 외/기 수급)", fontsize=10.5)
    ax.set_xlim(-3, 103); ax.set_ylim(-3, 103)
    ax.set_xticks([0, 25, 50, 75, 100]); ax.set_yticks([0, 25, 50, 75, 100])
    ax.grid(True, alpha=0.25)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)

    # 범례
    used_stages = list(df["stage"].unique())
    patches = [mpatches.Patch(color=STAGE_COLORS[s], label=s)
               for s in STAGES if s in used_stages]
    ax.legend(handles=patches, loc="upper left", bbox_to_anchor=(1.02, 1.0),
              frameon=False, fontsize=10)

    fig.suptitle("Theme Life Cycle Monitor — Classification Plane",
                 fontsize=15, fontweight="bold", x=0.02, y=0.985, ha="left",
                 color="#1F2937")
    fig.text(0.02, 0.947,
             f"week_end {week_end:%Y-%m-%d}   ·   "
             f"X = (모멘텀+거래대금) 백분위 평균   ·   Y = (Catalyst+Flow) 백분위 평균",
             fontsize=9.5, color="#6B7280")

    plt.tight_layout(rect=(0, 0, 1, 0.93))
    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# 차트 ⑤ 6단계 카드
# ---------------------------------------------------------------------------
def plot_stage_cards(df: pd.DataFrame, save_path: Path, week_end: date) -> Path:
    """6 stage boxes (2x3 grid): badge + 각 테마 한 줄 설명."""
    if "text" not in df.columns:
        df = df.copy()
        df["text"] = df.apply(generate_stage_text, axis=1)

    shown_stages = ["Leadership", "Acceleration", "Emerging",
                    "Crowded", "Cooling", "Reversal"]

    fig, axes = plt.subplots(2, 3, figsize=(18, 9.5))
    axes = axes.flatten()

    for i, stage in enumerate(shown_stages):
        ax = axes[i]
        ax.axis("off")
        c = STAGE_COLORS[stage]
        ax.add_patch(plt.Rectangle((0.02, 0.02), 0.96, 0.96,
                                   facecolor="white", edgecolor=c,
                                   linewidth=1.6, transform=ax.transAxes))

        # 단계 배지
        badge_h = 0.10
        ax.add_patch(plt.Rectangle((0.04, 0.88), 0.22, badge_h,
                                   facecolor=c, edgecolor="none",
                                   transform=ax.transAxes))
        ax.text(0.15, 0.93, stage, ha="center", va="center",
                color="white", fontsize=12, fontweight="bold",
                transform=ax.transAxes)
        # 단계 정의(아래 작은 글씨)
        ax.text(0.04, 0.85, STAGE_DEFINITIONS[stage], ha="left", va="top",
                color="#6B7280", fontsize=8.8, style="italic",
                transform=ax.transAxes, wrap=True)

        # 테마 리스트
        in_stage = df[df["stage"] == stage]
        if len(in_stage) == 0:
            ax.text(0.5, 0.45, "(해당 테마 없음)", ha="center", va="center",
                    color="#9CA3AF", fontsize=11, style="italic",
                    transform=ax.transAxes)
        else:
            y = 0.72
            for _, r in in_stage.iterrows():
                ax.text(0.05, y, "• " + r["text"], ha="left", va="top",
                        color="#1F2937", fontsize=10,
                        transform=ax.transAxes)
                y -= 0.11
                if y < 0.06:
                    break

    fig.suptitle("Theme Life Cycle Monitor — Stage Classification",
                 fontsize=15, fontweight="bold", x=0.02, y=0.985, ha="left",
                 color="#1F2937")
    fig.text(0.02, 0.948, f"week_end {week_end:%Y-%m-%d}",
             fontsize=9.5, color="#6B7280")

    plt.tight_layout(rect=(0, 0, 1, 0.93))
    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# 차트 ⑥ Life Cycle Reasoning Matrix — 팩터 점수 히트맵
# ---------------------------------------------------------------------------
MATRIX_FACTORS = ["Price", "Volume", "Breadth", "News/Event", "Flow", "Risk"]
MATRIX_FIELD_MAP = {
    "Price":      "mom_score",
    "Volume":     "volume_score",
    "Breadth":    "breadth_score",
    "News/Event": "catalyst_norm",
    "Flow":       "flow_score",
    "Risk":       "risk_score",
}


def plot_reasoning_matrix(df: pd.DataFrame, save_path: Path, week_end: date,
                          top_n: int = 10) -> Path:
    """
    6 팩터 × Top N 테마 히트맵.
    df: classify_lifecycle 의 산출 (mom_score 등 6개 점수 포함)
    Top N 은 1W 수익률 내림차순.
    셀 컬러: 칼럼별 0~100 고정 스케일의 발산형(RdBu_r) — 높은값 빨강, 낮은값 파랑.
    """
    top = df.nlargest(top_n, "ret_1w_pct").reset_index(drop=True)
    data = top[[MATRIX_FIELD_MAP[f] for f in MATRIX_FACTORS]].astype(float).values

    n_rows = data.shape[0]
    n_cols = data.shape[1]

    fig, ax = plt.subplots(figsize=(10.5, max(4.0, 0.55 * n_rows + 1.5)))
    cmap = plt.cm.RdBu_r
    im = ax.imshow(data, cmap=cmap, vmin=0, vmax=100, aspect="auto")

    # 셀 텍스트
    for i in range(n_rows):
        for j in range(n_cols):
            v = data[i, j]
            if np.isnan(v):
                txt = "-"
                color = "#6B7280"
            else:
                txt = f"{v:.0f}"
                # 진한 셀(매우 빨강/매우 파랑) 위엔 흰 글씨
                color = "white" if (v < 30 or v > 70) else "#1F2937"
            ax.text(j, i, txt, ha="center", va="center",
                    fontsize=11, color=color, fontweight="bold")

    ax.set_xticks(range(n_cols))
    ax.set_xticklabels(MATRIX_FACTORS, fontsize=11)
    ax.set_yticks(range(n_rows))
    ax.set_yticklabels(top["theme_name_kr"].astype(str), fontsize=11)
    ax.xaxis.set_label_position("top")
    ax.xaxis.tick_top()
    ax.tick_params(top=False, bottom=False, left=False, right=False)
    for sp in ax.spines.values():
        sp.set_visible(False)

    fig.suptitle("Life Cycle Reasoning Matrix: Factor Scores",
                 fontsize=15, fontweight="bold", x=0.02, y=0.985, ha="left",
                 color="#1F2937")
    fig.text(0.02, 0.945,
             f"week_end {week_end:%Y-%m-%d}  ·  Top {top_n} (by 1W return)  "
             f"·  각 셀=0~100 백분위 (Risk: 집중도+공매도+과열 합성)",
             fontsize=9.5, color="#6B7280")

    plt.tight_layout(rect=(0, 0, 1, 0.93))
    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


def make_reasoning_matrix_table(df: pd.DataFrame, top_n: int = 10) -> pd.DataFrame:
    """엑셀 시트용 — Top N 테마 × 6 팩터 (rank + 1W·1M 참조 컬럼 포함)."""
    top = df.nlargest(top_n, "ret_1w_pct").reset_index(drop=True).copy()
    top.insert(0, "rank", range(1, len(top) + 1))
    out_cols = ["rank", "theme_id", "theme_name_kr",
                "ret_1w_pct", "ret_1m_pct"] \
              + [MATRIX_FIELD_MAP[f] for f in MATRIX_FACTORS]
    out = top[out_cols].copy()
    # 6 팩터 컬럼명을 한글/표시명으로 변경
    rename = {MATRIX_FIELD_MAP[f]: f for f in MATRIX_FACTORS}
    out = out.rename(columns=rename)
    for f in MATRIX_FACTORS:
        out[f] = out[f].round(0).astype("Int64")
    return out


# ---------------------------------------------------------------------------
# 단독/연계 엔트리
# ---------------------------------------------------------------------------
def run_lifecycle(metrics_df: pd.DataFrame, week_end: date, out_dir: Path,
                  top_n_matrix: int = 10, logger=None) -> dict:
    if logger is None:
        logger = get_logger("lifecycle")
    with get_conn(read_only=True) as conn:
        catalyst_df = _fetch_catalyst(conn)
        short_map = _fetch_theme_short_avg(conn)
    if catalyst_df.empty:
        logger.info("[lifecycle] theme_catalyst_daily 가 비어 있음 → 카탈리스트 0 처리")
    df = classify_lifecycle(metrics_df, catalyst_df, theme_short_map=short_map)
    df["text"] = df.apply(generate_stage_text, axis=1)

    plane_path = out_dir / "04_lifecycle_plane.png"
    cards_path = out_dir / "05_lifecycle_stages.png"
    matrix_path = out_dir / f"06_reasoning_matrix_top{top_n_matrix}.png"
    plot_classification_plane(df, plane_path, week_end)
    plot_stage_cards(df, cards_path, week_end)
    plot_reasoning_matrix(df, matrix_path, week_end, top_n=top_n_matrix)
    matrix_table = make_reasoning_matrix_table(df, top_n=top_n_matrix)

    logger.info(f"[lifecycle] 단계 분포: "
                f"{df['stage'].value_counts().to_dict()}")
    return {"df": df, "matrix_table": matrix_table,
            "paths": {"plane": plane_path, "cards": cards_path,
                      "matrix": matrix_path}}


if __name__ == "__main__":
    # 단독 실행: build_weekly_charts.compute_metrics 를 import 해서 사용
    import argparse
    from datetime import datetime, timedelta
    from report.build_weekly_charts import (compute_metrics,
                                            find_default_week_end,
                                            fetch_representative_etfs)

    p = argparse.ArgumentParser(description="Theme Life Cycle Monitor 단독 실행")
    p.add_argument("--week-end", default=None, help="기준 금요일 YYYY-MM-DD")
    a = p.parse_args()
    log = get_logger("lifecycle")
    we = (datetime.strptime(a.week_end, "%Y-%m-%d").date()
          if a.week_end else None)

    with get_conn(read_only=True) as conn:
        if we is None:
            we = find_default_week_end(conn)
        log.info(f"[lifecycle] week_end = {we:%Y-%m-%d}")
        m, _ = compute_metrics(we, conn, logger=log)

    out_dir = config.OUTPUT_DIR / "weekly_report" / we.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    res = run_lifecycle(m, we, out_dir, logger=log)
    log.info(f"   → {res['paths']['plane']}")
    log.info(f"   → {res['paths']['cards']}")
