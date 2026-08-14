# -*- coding: utf-8 -*-
"""
report/build_weekly_charts.py
=============================
주간 리포트용 차트(PNG) + 계산 데이터(Excel)를 한 번에 생성.

생성 차트:
  ① 주간 테마 수익률 Top/Bottom  (Top N + Bottom N, 기본 3개씩)
  ② Theme Heatmap Snapshot       (주간 수익률 상위 N개, 기본 10개)
  ③ Weekly Theme League Table    (주간 수익률 상위 N개, 기본 15개)
       컬럼: 랭크 / 테마 / 1W / 1M / 관련종목수 / 상승종목수 /
              Top5 거래대금 / Top5 상승률 / Breadth(대장주집중도) /
              외국인+기관 수급 / 대표 테마 ETF

주차 정의:
  - 월~금. 수익률 = curr_friday 종가 / prev_friday 종가 - 1
  - 휴장일이 껴 있으면 직전 영업일 종가로 대체
    (= MAX(date) FROM stock_daily WHERE date <= target)

지표:
  - ret_1w_pct, ret_1m_pct  : 동일가중(테마 구성종목 평균 수익률)
  - n_constituents          : 유효 구성종목 수(현재/이전 양쪽 종가 존재)
  - n_up_stocks             : 1W return > 0 인 구성종목 수
  - concentration(%)        : Top1 거래대금 / Top5 거래대금 × 100
                              ("대장주집중도" — 낮을수록 확산, 높을수록 집중)
  - flow_fi_1w              : (외국인+기관) 주간 순매수 합 (십억원)

산출물:
  output/weekly_report/{week_end YYYY-MM-DD}/
    theme_weekly_metrics_{date}.xlsx
    01_topbottom_top{N}_bottom{N}.png
    02_heatmap_top{N}.png
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional, Tuple

import matplotlib as mpl
mpl.use("Agg")  # 헤드리스(파일 저장 전용)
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
from db.build_theme_index import load_theme_constituents  # noqa: E402

# ---------------------------------------------------------------------------
# 한글 폰트 + 마이너스 부호
# ---------------------------------------------------------------------------
def _setup_font():
    for fam in ["Malgun Gothic", "NanumGothic", "AppleGothic"]:
        try:
            mpl.rcParams["font.family"] = fam
            break
        except Exception:
            continue
    mpl.rcParams["axes.unicode_minus"] = False


_setup_font()

OUTPUT_ROOT = config.OUTPUT_DIR / "weekly_report"

# 색상
BAR_POS = "#2E7DC8"   # 파랑
BAR_NEG = "#D14545"   # 빨강
TITLE_C = "#1F2937"


# ---------------------------------------------------------------------------
# 날짜 헬퍼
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
    """
    week_end 기본값 = config.resolve_week_end() 결과.
    우선순위: CLI(호출자가 직접 지정) > config.WEEKLY_REPORT_WEEK_END > stock_daily.close 최신 거래일.
    요일 제약 없음 — 토요일이든 화요일이든 "가장 최신 종가 날짜" 그대로 사용.
    """
    return config.resolve_week_end(conn=conn)


def last_trading_day_on_or_before(conn, target: date) -> Optional[date]:
    """target 이하의 (행이 존재하는) 가장 최근 날짜."""
    r = conn.execute("SELECT MAX(date) FROM stock_daily WHERE date <= ?", [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


def last_close_date_on_or_before(conn, target: date) -> Optional[date]:
    """target 이하의 (close 가 NOT NULL 인) 가장 최근 날짜 — 종가 비교용."""
    r = conn.execute(
        "SELECT MAX(date) FROM stock_daily WHERE date <= ? AND close IS NOT NULL",
        [target]).fetchone()
    return _to_date(r[0]) if r and r[0] is not None else None


# ---------------------------------------------------------------------------
# Breadth (수익률 기여도 기반 집중도)
# ---------------------------------------------------------------------------
#
# 동일가중 가정 하에:
#   stock_contribution = ret_i / N     (각 종목이 테마 수익률에 기여하는 %p)
#   theme_ret           = mean(ret_i)   = sum(contributions)
#
# Breadth = (테마 방향으로 정렬한 Top N 종목 기여도 합) / theme_ret × 100
#   - 클수록(예: 90%) 소수 대장주가 테마 수익률을 좌우 → 집중
#   - 작을수록(예: 25%) 여러 종목이 고르게 기여 → 분산
#   - 100% 초과 가능: Top N 이 다른 종목의 손실/이익을 상쇄하는 경우
#   - theme_ret 이 0 근처면 정의 불가 → None
#
BREADTH_TOP_N = 2


def compute_breadth_by_contribution(returns_pct: pd.Series,
                                    top_n: int = BREADTH_TOP_N,
                                    eps: float = 1e-9) -> Optional[float]:
    """수익률 기여도 기반 Breadth(대장주집중도) %. returns_pct 단위는 소수(0.05=5%)."""
    rets = returns_pct.dropna()
    n = len(rets)
    if n == 0:
        return None
    contributions = rets / n
    theme_ret = contributions.sum()  # = mean(rets)
    if abs(theme_ret) < eps:
        return None
    if theme_ret > 0:
        top = contributions.sort_values(ascending=False).iloc[:top_n]
    else:
        top = contributions.sort_values(ascending=True).iloc[:top_n]
    return float(top.sum() / theme_ret * 100)


# ---------------------------------------------------------------------------
# 메트릭 계산
# ---------------------------------------------------------------------------
def compute_metrics(week_end: date, conn, logger=None,
                    level: str = "sub",
                    ) -> Tuple[pd.DataFrame, dict]:
    """테마별 주간 지표 산출. (df, 계산 메타).

    level : 'sub' (default, 52→47개) | 'macro' (12개)
        - 'sub'   : 가치사슬 단위 회전 시그널
        - 'macro' : 매크로 narrative 단위 (헤드라인 뷰)
    """
    if logger is None:
        logger = get_logger("weekly_charts")

    target_curr = week_end                              # 이번주 종가 기준일
    target_prev_w = week_end - timedelta(days=7)        # 1주 전 비교 종가
    target_prev_m = week_end - timedelta(days=28)       # 4주 전 비교 종가

    # 종가 비교에는 close NOT NULL 인 날짜만 사용 (휴장/미입력 자동 백필)
    d_curr = last_close_date_on_or_before(conn, target_curr)
    d_prev_w = last_close_date_on_or_before(conn, target_prev_w)
    d_prev_m = last_close_date_on_or_before(conn, target_prev_m)
    # 주간 합산 윈도우: (d_prev_w, d_curr] = 1주 전 종가 다음날부터 이번주 종가까지
    # week_end 가 어떤 요일이든 항상 정확히 5거래일 합산이 보장된다.
    week_start_actual = d_prev_w + timedelta(days=1) if d_prev_w else week_end - timedelta(days=6)
    week_start = week_start_actual                       # 호환용 별칭
    logger.info(f"   close dates: prev_m={d_prev_m} | prev_w={d_prev_w} | curr={d_curr}")
    logger.info(f"   week sum range : {week_start_actual} ~ {d_curr} (=1주 전 종가 다음날 ~ 이번주 종가)")

    # 구성종목 — level 에 따라 sub 또는 macro
    constituents = load_theme_constituents(level=level, logger=logger)
    if constituents.empty:
        raise RuntimeError("Theme Master 구성종목이 비어있습니다.")
    conn.register("cons_df", constituents[["theme_id", "stock_code"]])

    sql = """
    WITH px AS (
        SELECT date, stock_code, close, value_traded, flow_foreign, flow_institution
        FROM stock_daily
        WHERE stock_code IN (SELECT DISTINCT stock_code FROM cons_df)
          AND date BETWEEN ? AND ?
    ),
    cw AS (SELECT stock_code, close FROM px WHERE date = ?),
    pw AS (SELECT stock_code, close FROM px WHERE date = ?),
    pm AS (SELECT stock_code, close FROM px WHERE date = ?),
    week_sums AS (
        SELECT stock_code,
               SUM(value_traded) AS vt_week,
               SUM(COALESCE(flow_foreign,0) + COALESCE(flow_institution,0)) AS fi_week
        FROM px
        WHERE date BETWEEN ? AND ?
        GROUP BY stock_code
    )
    SELECT c.theme_id, c.stock_code,
           cw.close AS close_curr,
           pw.close AS close_pw,
           pm.close AS close_pm,
           ws.vt_week, ws.fi_week
    FROM cons_df c
    LEFT JOIN cw USING (stock_code)
    LEFT JOIN pw USING (stock_code)
    LEFT JOIN pm USING (stock_code)
    LEFT JOIN week_sums ws USING (stock_code)
    """
    df = conn.execute(sql, [
        d_prev_m, d_curr,
        d_curr, d_prev_w, d_prev_m,
        week_start_actual, d_curr,
    ]).df()
    conn.unregister("cons_df")

    df["ret_1w"] = df["close_curr"] / df["close_pw"].where(df["close_pw"] > 0) - 1
    df["ret_1m"] = df["close_curr"] / df["close_pm"].where(df["close_pm"] > 0) - 1

    name_map = (constituents[["theme_id", "theme_name_kr"]]
                .drop_duplicates("theme_id").set_index("theme_id")["theme_name_kr"])
    # macro 매핑 (sub-level 호출 시 macro_theme_id/name 가 함께 들어옴)
    if "macro_theme_id" in constituents.columns:
        macro_id_map = (constituents[["theme_id", "macro_theme_id"]]
                        .drop_duplicates("theme_id")
                        .set_index("theme_id")["macro_theme_id"])
        macro_name_map = (constituents[["theme_id", "macro_theme_name_kr"]]
                          .drop_duplicates("theme_id")
                          .set_index("theme_id")["macro_theme_name_kr"])
    else:
        macro_id_map = pd.Series(dtype=str)
        macro_name_map = pd.Series(dtype=str)
    # 관련종목수: Theme Master 기준 전체(종가 결측 무관)
    total_stocks_map = (constituents.drop_duplicates(["theme_id", "stock_code"])
                        .groupby("theme_id").size().to_dict())

    rows = []
    for theme_id, g in df.groupby("theme_id"):
        valid_w = g.dropna(subset=["ret_1w"])
        if len(valid_w) == 0:
            continue
        valid_m = g.dropna(subset=["ret_1m"])

        # Top5 (주간 거래대금 기준) — Top5 거래대금/상승률 컬럼용
        vt_sub = g.dropna(subset=["vt_week"])
        top5_rows = vt_sub.nlargest(5, "vt_week") if len(vt_sub) else vt_sub
        top5_vt_sum = float(top5_rows["vt_week"].sum()) if len(top5_rows) else 0.0
        top5_rets = top5_rows["ret_1w"].dropna()
        top5_ret_pct = float(top5_rets.mean() * 100) if len(top5_rets) else None

        # Breadth(대장주집중도) — 수익률 기여도 기반
        #   동일가중에서 stock_contribution = ret_i / N
        #   theme_ret 방향(부호) 으로 정렬해 Top 2 기여도 합 / theme_ret × 100
        concentration = compute_breadth_by_contribution(
            valid_w["ret_1w"], top_n=BREADTH_TOP_N)

        # Quantiwise flow 시트는 실제 단위가 '백만원' (라벨은 'krw bil' 이지만 오기) →
        # 1000으로 나눠 '십억원'으로 환산해 리포트 단위와 맞춤
        fi_total_bn = float(g["fi_week"].sum(skipna=True)) / 1000.0

        rows.append({
            "theme_id": theme_id,
            "theme_name_kr": name_map.get(theme_id, theme_id),
            "macro_theme_id":      macro_id_map.get(theme_id, "UNKNOWN"),
            "macro_theme_name_kr": macro_name_map.get(theme_id, "미분류"),
            "ret_1w_pct": float(valid_w["ret_1w"].mean() * 100),
            "ret_1m_pct": float(valid_m["ret_1m"].mean() * 100) if len(valid_m) else None,
            "n_total_stocks": int(total_stocks_map.get(theme_id, 0)),   # 관련종목수
            "n_valid_stocks": int(len(valid_w)),                        # 종가 양쪽 존재
            "n_up_stocks": int((valid_w["ret_1w"] > 0).sum()),          # 상승종목수
            "top5_value_traded_bn": round(top5_vt_sum, 1),              # Top5 거래대금(십억원)
            "top5_ret_pct": round(top5_ret_pct, 2) if top5_ret_pct is not None else None,
            "concentration": concentration,
            "flow_fi_1w_bn": round(fi_total_bn, 1),                     # 십억원
        })

    result = (pd.DataFrame(rows)
              .sort_values("ret_1w_pct", ascending=False, na_position="last")
              .reset_index(drop=True))

    meta = {
        "week_end": week_end,
        "week_start": week_start,
        "d_curr": d_curr, "d_prev_w": d_prev_w, "d_prev_m": d_prev_m,
        "week_start_actual": week_start_actual,
    }
    logger.info(f"[metrics] 산출 테마: {len(result)} | "
                f"양수 {int((result['ret_1w_pct']>0).sum())} / "
                f"음수 {int((result['ret_1w_pct']<0).sum())}")
    return result, meta


# ---------------------------------------------------------------------------
# 차트 ①  Top/Bottom
# ---------------------------------------------------------------------------
def plot_topbottom(df: pd.DataFrame, n: int, save_path: Path, week_end: date) -> Path:
    top = df.nlargest(n, "ret_1w_pct").sort_values("ret_1w_pct", ascending=False)
    bot = df.nsmallest(n, "ret_1w_pct").sort_values("ret_1w_pct", ascending=False)
    combined = pd.concat([top, bot], ignore_index=True)
    plot_df = combined.iloc[::-1].reset_index(drop=True)  # barh 는 아래부터 그려짐

    vals = plot_df["ret_1w_pct"].astype(float).values
    names = plot_df["theme_name_kr"].astype(str).values

    fig, ax = plt.subplots(figsize=(10, max(5.5, 0.55 * len(plot_df) + 2.4)))
    colors = [BAR_POS if v >= 0 else BAR_NEG for v in vals]
    bars = ax.barh(np.arange(len(plot_df)), vals, color=colors, edgecolor="none", height=0.7)

    # 값 라벨
    x_max = float(np.nanmax(np.abs(vals))) if len(vals) else 1.0
    pad = x_max * 0.025 if x_max > 0 else 0.1
    for i, (bar, v) in enumerate(zip(bars, vals)):
        if v >= 0:
            ax.text(v + pad, bar.get_y() + bar.get_height() / 2, f"+{v:.1f}%",
                    va="center", ha="left", fontsize=10, color=BAR_POS, fontweight="bold")
        else:
            ax.text(v - pad, bar.get_y() + bar.get_height() / 2, f"{v:.1f}%",
                    va="center", ha="right", fontsize=10, color=BAR_NEG, fontweight="bold")

    ax.set_yticks(np.arange(len(plot_df)))
    ax.set_yticklabels(names, fontsize=11)
    ax.set_xlabel("1W Return (%)", fontsize=10)
    ax.axvline(0, color="#1F2937", linewidth=0.8)
    ax.grid(axis="x", color="#E5E7EB", linewidth=0.5)
    ax.set_axisbelow(True)
    ax.set_xlim(-x_max * 1.30, x_max * 1.30)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)

    # 제목 영역 — subplots_adjust 로 위쪽에 공간 확보 후 fig.text 배치(겹침 방지)
    plt.subplots_adjust(top=0.82, bottom=0.10, left=0.20, right=0.97)
    fig.text(0.02, 0.94, "주간 테마 수익률 Top / Bottom",
             fontsize=16, fontweight="bold", color=TITLE_C, ha="left")
    fig.text(0.02, 0.88, f"week_end {week_end:%Y-%m-%d}  (Top {n} / Bottom {n})",
             fontsize=10, color="#6B7280", ha="left")

    plt.savefig(save_path, dpi=160, facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# 차트 ②  Heatmap
# ---------------------------------------------------------------------------
def plot_heatmap(df: pd.DataFrame, n: int, save_path: Path, week_end: date) -> Path:
    top = df.nlargest(n, "ret_1w_pct").reset_index(drop=True)
    cols = ["ret_1w_pct", "ret_1m_pct", "n_up_stocks", "concentration", "flow_fi_1w_bn"]
    col_labels = ["1W (%)", "1M (%)", "상승종목수", "집중도", "Flow(십억)"]
    diverging = {"ret_1w_pct", "ret_1m_pct", "flow_fi_1w_bn"}

    data = top[cols].astype(float).values

    # 셀 컬러: 칼럼별 정규화
    cmap = plt.cm.RdYlGn
    cell_colors = np.empty(data.shape + (4,), dtype=float)
    for j, col in enumerate(cols):
        c = data[:, j]
        if col in diverging:
            absmax = np.nanmax(np.abs(c)) if np.isfinite(c).any() else 0
            if absmax > 0:
                norm = np.clip((c / absmax + 1) / 2, 0, 1)
            else:
                norm = np.full_like(c, 0.5)
        else:
            cmin, cmax = np.nanmin(c), np.nanmax(c)
            if cmax > cmin:
                norm = (c - cmin) / (cmax - cmin)
            else:
                norm = np.full_like(c, 0.5)
        norm = np.where(np.isnan(c), 0.5, norm)
        cell_colors[:, j] = cmap(norm)

    rows, ncols = data.shape
    fig, ax = plt.subplots(figsize=(9, max(5.0, 0.50 * rows + 2.2)))
    ax.imshow(cell_colors, aspect="auto", interpolation="nearest")

    for i in range(rows):
        for j, col in enumerate(cols):
            v = data[i, j]
            if not np.isfinite(v):
                txt = "-"
            elif col in ("ret_1w_pct", "ret_1m_pct"):
                txt = f"{v:+.1f}"
            elif col == "flow_fi_1w_bn":
                # 십억원 → 표시 단위 그대로 (예: +712)
                txt = f"{v:+.0f}"
            elif col == "concentration":
                txt = f"{v:.0f}"
            else:
                txt = f"{int(v)}"
            ax.text(j, i, txt, ha="center", va="center", fontsize=10.5,
                    color="#111827", fontweight="bold")

    ax.set_xticks(np.arange(ncols))
    ax.set_xticklabels(col_labels, fontsize=10.5)
    ax.set_yticks(np.arange(rows))
    ax.set_yticklabels(top["theme_name_kr"].astype(str), fontsize=10.5)
    ax.xaxis.set_label_position("top")
    ax.xaxis.tick_top()
    ax.tick_params(top=False, bottom=False, left=False, right=False)
    for s in ax.spines.values():
        s.set_visible(False)

    # 제목 영역 — subplots_adjust 로 명확히 분리
    plt.subplots_adjust(top=0.83, bottom=0.04, left=0.13, right=0.97)
    fig.text(0.02, 0.94, "Theme Heatmap Snapshot",
             fontsize=16, fontweight="bold", color=TITLE_C, ha="left")
    fig.text(0.02, 0.89, f"week_end {week_end:%Y-%m-%d}  (Top {n} by 1W)",
             fontsize=10, color="#6B7280", ha="left")

    plt.savefig(save_path, dpi=160, facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# 차트 ⑧ 외국인+기관 수급 (수평 막대, 수익률 Top N)
# ---------------------------------------------------------------------------
def plot_flow_summary(df: pd.DataFrame, n: int, save_path: Path,
                      week_end: date) -> Path:
    """
    1W 수익률 상위 N개 테마 → 외국인+기관 1주 순매수 (십억원) 수평 막대.
    막대 정렬은 flow 값 내림차순(큰 매수가 위, 큰 매도가 아래).
    """
    top = df.nlargest(n, "ret_1w_pct")
    top = top.sort_values("flow_fi_1w_bn", ascending=True).reset_index(drop=True)
    # 그래프에서 위(첫행)가 가장 아래에 그려지므로 ascending 으로 두면 최상단=최대값

    vals = top["flow_fi_1w_bn"].astype(float).values
    names = top["theme_name_kr"].astype(str).values

    fig, ax = plt.subplots(figsize=(8.5, max(4.0, 0.42 * len(top) + 1.4)))
    colors = [BAR_POS if v >= 0 else BAR_NEG for v in vals]
    bars = ax.barh(np.arange(len(top)), vals, color=colors, edgecolor="none", height=0.7)

    # 값 라벨
    if len(vals) > 0:
        x_abs = float(np.nanmax(np.abs(vals)))
    else:
        x_abs = 1.0
    pad = x_abs * 0.02 if x_abs > 0 else 0.5
    for i, (bar, v) in enumerate(zip(bars, vals)):
        if pd.isna(v):
            continue
        if v >= 0:
            ax.text(v + pad, bar.get_y() + bar.get_height() / 2,
                    f"+{v:,.0f}", va="center", ha="left",
                    fontsize=9, color=BAR_POS, fontweight="bold")
        else:
            ax.text(v - pad, bar.get_y() + bar.get_height() / 2,
                    f"{v:,.0f}", va="center", ha="right",
                    fontsize=9, color=BAR_NEG, fontweight="bold")

    ax.set_yticks(np.arange(len(top)))
    ax.set_yticklabels(names, fontsize=10.5)
    ax.set_xlabel("외국인+기관 1W 순매수 (십억원)", fontsize=10)
    ax.axvline(0, color="#1F2937", linewidth=0.7)
    ax.grid(axis="x", color="#E5E7EB", linewidth=0.5)
    ax.set_axisbelow(True)
    ax.set_xlim(-x_abs * 1.30, x_abs * 1.30)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)

    fig.suptitle("외국인+기관 수급", fontsize=14, fontweight="bold",
                 x=0.02, y=0.985, ha="left", color=TITLE_C)
    fig.text(0.02, 0.945, f"week_end {week_end:%Y-%m-%d}  ·  1W 수익률 상위 {n}개  ·  단위: 십억원",
             fontsize=9.5, color="#6B7280")

    plt.tight_layout(rect=(0, 0, 1, 0.93))
    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# 차트 ⑨ Breadth & Diffusion (산점도)
# ---------------------------------------------------------------------------
def plot_breadth_diffusion(df: pd.DataFrame, n: int, save_path: Path,
                           week_end: date) -> Path:
    """
    1W 수익률 상위 N개 테마 →
        X = 상승 종목 비율(%) = n_up_stocks / n_valid_stocks × 100
        Y = 1W Return(%)
    50% 기준 세로선.
    """
    top = df.nlargest(n, "ret_1w_pct").copy()
    # 상승 종목 비율 (%) — 유효 종목수(종가 양쪽 존재) 기준
    denom = top["n_valid_stocks"].replace(0, np.nan)
    top["up_ratio_pct"] = (top["n_up_stocks"] / denom * 100).fillna(0)

    x = top["up_ratio_pct"].astype(float).values
    y = top["ret_1w_pct"].astype(float).values
    names = top["theme_name_kr"].astype(str).values

    fig, ax = plt.subplots(figsize=(8.5, 6.0))
    dot_color = "#2EA39B"   # 청록색 (mock과 유사)
    ax.scatter(x, y, s=180, c=dot_color, edgecolors="white",
               linewidths=1.4, alpha=0.85, zorder=3)

    # 라벨 — 점의 살짝 우상단에 배치, 가까이 있는 점들은 자동 분산
    placed = []
    for xi, yi, nm in zip(x, y, names):
        offset = (8, 6)
        # 인접한 점 회피(간단한 휴리스틱)
        for px, py, _ in placed:
            if abs(xi - px) < 6 and abs(yi - py) < 0.6:
                offset = (8, -8)
                break
        ax.annotate(nm, (xi, yi),
                    xytext=offset, textcoords="offset points",
                    ha="left", va="center",
                    fontsize=9.5, color="#1F2937", fontweight="bold")
        placed.append((xi, yi, nm))

    # 50% 기준 세로선
    ax.axvline(50, color="#9CA3AF", linewidth=1.0, linestyle="--", alpha=0.7)
    ax.axhline(0, color="#1F2937", linewidth=0.6)
    ax.grid(True, color="#E5E7EB", linewidth=0.5, alpha=0.7)
    ax.set_axisbelow(True)
    ax.set_xlabel("상승 종목 비율 (%)", fontsize=10.5)
    ax.set_ylabel("1W Return (%)", fontsize=10.5)
    # X 범위는 0~100
    ax.set_xlim(0, 100)
    # Y 범위는 데이터에 맞춰 약간의 여백
    y_max = float(np.nanmax(np.abs(y))) if len(y) else 10
    pad = max(1.0, y_max * 0.20)
    ax.set_ylim(min(np.nanmin(y) - pad, -pad), max(np.nanmax(y) + pad, pad))
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)

    fig.suptitle("Breadth & Diffusion", fontsize=14, fontweight="bold",
                 x=0.02, y=0.985, ha="left", color=TITLE_C)
    fig.text(0.02, 0.945,
             f"week_end {week_end:%Y-%m-%d}  ·  1W 수익률 상위 {n}개  ·  "
             f"X=상승 종목 비율(%), 점선=50% 기준",
             fontsize=9.5, color="#6B7280")

    plt.tight_layout(rect=(0, 0, 1, 0.93))
    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# 차트 ⓪  Macro 오버뷰 — 12개 매크로 narrative 1주 수익률
# ---------------------------------------------------------------------------
def plot_macro_overview(macro_df: pd.DataFrame, save_path: Path,
                         week_end: date) -> Path:
    """
    12개 macro 테마의 1W 수익률을 수평 막대로 표시 (높은 순).
    매크로 narrative 회전 헤드라인 — 어떤 섹터가 강했나 한 눈에.
    """
    _setup_font()
    if macro_df is None or macro_df.empty:
        # 빈 자리표시 PNG
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.text(0.5, 0.5, "macro 데이터 없음", ha="center", va="center")
        ax.set_axis_off()
        plt.savefig(save_path, dpi=160, facecolor="white")
        plt.close(fig)
        return save_path
    df_ = macro_df.sort_values("ret_1w_pct", ascending=True).reset_index(drop=True)
    fig, ax = plt.subplots(figsize=(9, max(4.5, 0.5 * len(df_) + 1.2)))
    vals = df_["ret_1w_pct"].astype(float).values
    colors = [BAR_POS if v >= 0 else BAR_NEG for v in vals]
    ax.barh(np.arange(len(df_)), vals, color=colors, edgecolor="none", height=0.65)
    for i, v in enumerate(vals):
        if pd.isna(v):
            continue
        ax.text(v + (max(abs(vals)) * 0.015 if max(abs(vals)) else 0.5),
                i, f"{v:+.1f}%",
                va="center", ha="left" if v >= 0 else "right",
                fontsize=10, color="#1F2937")
    ax.set_yticks(np.arange(len(df_)))
    ax.set_yticklabels(df_["theme_name_kr"].astype(str), fontsize=10.5)
    ax.axvline(0, color="#9CA3AF", linewidth=0.7)
    ax.set_xlabel("1W 수익률 (%)", fontsize=9.5, color="#6B7280")
    ax.tick_params(left=False, right=False, top=False)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title("Macro 테마 1주 수익률 — 매크로 narrative 회전",
                 loc="left", fontsize=13.5, fontweight="bold",
                 color=TITLE_C, pad=10)
    fig.text(0.02, 0.94, f"week_end {week_end:%Y-%m-%d}  ·  12 macro",
             fontsize=9.5, color="#6B7280")
    plt.tight_layout()
    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# Excel 저장
# ---------------------------------------------------------------------------
def save_excel(df: pd.DataFrame, league: pd.DataFrame,
               meta: dict, save_path: Path,
               lifecycle_df: Optional[pd.DataFrame] = None,
               reasoning_matrix: Optional[pd.DataFrame] = None,
               news_flow_table: Optional[pd.DataFrame] = None,
               long_signal_df: Optional[pd.DataFrame] = None,
               short_signal_df: Optional[pd.DataFrame] = None,
               macro_metrics_df: Optional[pd.DataFrame] = None) -> Path:
    out = df.copy()
    # 사람이 보기 좋게 반올림
    for c in ["ret_1w_pct", "ret_1m_pct", "concentration", "top5_ret_pct"]:
        if c in out.columns:
            out[c] = out[c].round(2)
    info = pd.DataFrame([
        ("week_end (target Fri)",    meta["week_end"]),
        ("week_start (target Mon)",  meta["week_start"]),
        ("close used: current",      meta["d_curr"]),
        ("close used: prev week",    meta["d_prev_w"]),
        ("close used: prev month",   meta["d_prev_m"]),
        ("week sum start (actual)",  meta["week_start_actual"]),
        ("n_themes",                 len(out)),
        ("etf_mapping_asof",         meta.get("etf_asof")),
        ("generated_at",             datetime.now().replace(microsecond=0)),
    ], columns=["key", "value"])
    with pd.ExcelWriter(save_path, engine="openpyxl") as w:
        # ⓪ Macro 12 테마 헤드라인 (narrative 회전 한 줄 뷰)
        if macro_metrics_df is not None and not macro_metrics_df.empty:
            macro_metrics_df.round(2).to_excel(w, sheet_name="macro_metrics", index=False)
        # ① 리포트의 §2 League Table을 그대로 옮긴 정제본
        league.to_excel(w, sheet_name="league_table", index=False)
        # ② 전체 테마(랭킹 외 항목 포함, sub 47개) — 검증/분석용
        out.to_excel(w, sheet_name="sub_theme_metrics", index=False)
        # ③ Life Cycle 분류 결과(신호 점수 + stage + 자동 설명)
        if lifecycle_df is not None and not lifecycle_df.empty:
            lc_cols = ["theme_id", "theme_name_kr", "stage",
                       "mom_score", "catalyst_norm", "flow_score",
                       "breadth_score", "volume_score",
                       "x_momentum", "y_catalyst_flow",
                       "ret_1w_pct", "ret_1m_pct",
                       "concentration", "flow_fi_1w_bn",
                       "catalyst_score", "n_news",
                       "top5_value_traded_bn"]
            lc_cols = [c for c in lc_cols if c in lifecycle_df.columns]
            lc_view = lifecycle_df[lc_cols].round(2)
            lc_view.to_excel(w, sheet_name="lifecycle", index=False)
            # ③-2 단계별 테마 + 자동 설명 (리포트 카드용 raw)
            if "text" in lifecycle_df.columns:
                lc_text = (lifecycle_df[["stage", "theme_name_kr", "text"]]
                           .rename(columns={"text": "auto_description"})
                           .sort_values("stage").reset_index(drop=True))
                lc_text.to_excel(w, sheet_name="lifecycle_text", index=False)
        # ④ Reasoning Matrix (Top10 × 6 팩터)
        if reasoning_matrix is not None and not reasoning_matrix.empty:
            reasoning_matrix.to_excel(w, sheet_name="reasoning_matrix", index=False)
        # ⑤ News Flow Tracker (Top10 카드)
        if news_flow_table is not None and not news_flow_table.empty:
            news_flow_table.to_excel(w, sheet_name="news_flow", index=False)
        # ⑥ Long Signal — 다중 테마 노출 Top 15
        if long_signal_df is not None and not long_signal_df.empty:
            ls = long_signal_df.copy()
            if "stock_code" in ls.columns:
                ls["stock_code"] = ls["stock_code"].astype(str).str.zfill(6)
            ls.to_excel(w, sheet_name="long_signal", index=False)
        # ⑦ Short Signal — 공매도 잔고 급증 Top 15
        if short_signal_df is not None and not short_signal_df.empty:
            ss = short_signal_df.copy()
            if "stock_code" in ss.columns:
                ss["stock_code"] = ss["stock_code"].astype(str).str.zfill(6)
            ss.to_excel(w, sheet_name="short_signal", index=False)
        info.to_excel(w, sheet_name="info", index=False)

        # stock_code 열 텍스트 포맷 강제 (long_signal / short_signal)
        for sh_name in ("long_signal", "short_signal"):
            if sh_name in w.sheets:
                ws = w.sheets[sh_name]
                headers = [c.value for c in ws[1]]
                if "stock_code" in headers:
                    col_idx = headers.index("stock_code") + 1
                    for row in ws.iter_rows(min_row=2, min_col=col_idx, max_col=col_idx):
                        for cell in row:
                            cell.number_format = "@"
                            if cell.value is not None:
                                cell.value = str(cell.value).zfill(6)

        # 컬럼 너비 자동 조정
        for sh in w.sheets:
            ws = w.sheets[sh]
            for col_cells in ws.columns:
                max_len = max((len(str(c.value)) if c.value is not None else 0)
                              for c in col_cells)
                ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 3, 60)
    return save_path


# ---------------------------------------------------------------------------
# 대표 ETF 조회 (theme_etf_mapping)
# ---------------------------------------------------------------------------
def fetch_representative_etfs(conn) -> Tuple[dict, Optional[date]]:
    """{theme_id: (etf_code, etf_name)} + 매핑 기준일 반환. 없으면 빈 dict."""
    try:
        r = conn.execute("SELECT MAX(asof_date) FROM theme_etf_mapping").fetchone()
        asof = _to_date(r[0]) if r and r[0] is not None else None
        if asof is None:
            return {}, None
        df_ = conn.execute("""
            SELECT theme_id, etf_code, etf_name
            FROM theme_etf_mapping
            WHERE is_representative AND asof_date = ?
        """, [asof]).df()
        m = {row["theme_id"]: (row["etf_code"], row["etf_name"])
             for _, row in df_.iterrows()}
        return m, asof
    except Exception:
        return {}, None


# ---------------------------------------------------------------------------
# Weekly Theme League Table — 데이터 + PNG
# ---------------------------------------------------------------------------
LEAGUE_COLUMNS = [
    "rank", "macro_theme_name_kr", "theme_id", "theme_name_kr",
    "ret_1w_pct", "ret_1m_pct",
    "n_total_stocks", "n_up_stocks",
    "top5_value_traded_bn", "top5_ret_pct",
    "concentration", "flow_fi_1w_bn",
    "etf_code", "etf_name",
]
LEAGUE_HEADERS = [
    "랭크", "매크로", "ID", "Sub-Theme",
    "1W", "1M",
    "관련종목수", "상승종목수",
    "Top5 거래대금", "Top5 상승률",
    "Breadth", "외국인+기관 수급",
    "대표 ETF 코드", "대표 테마 ETF",
]


def make_league_table(df: pd.DataFrame, n: int, etf_map: dict) -> pd.DataFrame:
    """수익률 상위 N개 테마를 리그테이블 형태(컬럼 고정)로 정렬."""
    top = df.nlargest(n, "ret_1w_pct").reset_index(drop=True).copy()
    top.insert(0, "rank", range(1, len(top) + 1))
    # etf_code 는 6자리 문자열로 보존(앞자리 0 살리기)
    top["etf_code"] = top["theme_id"].map(
        lambda t: str(etf_map.get(t, ("", ""))[0]).zfill(6) if etf_map.get(t, ("", ""))[0] else "")
    top["etf_name"] = top["theme_id"].map(lambda t: etf_map.get(t, ("", ""))[1])
    # 반올림
    for c in ("ret_1w_pct", "ret_1m_pct", "top5_ret_pct", "concentration"):
        if c in top.columns:
            top[c] = top[c].round(2)
    out = top.reindex(columns=LEAGUE_COLUMNS)
    return out


def plot_league_table(league: pd.DataFrame, save_path: Path, week_end: date) -> Path:
    """리포트 §2 스타일로 League Table을 PNG로 렌더."""
    # 표시용 cell 텍스트 가공
    def fmt_pct(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "-"
        return f"+{v:.1f}%" if v >= 0 else f"{v:.1f}%"

    def fmt_int(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "-"
        return f"{int(v):,}"

    def fmt_num(v, dec=0):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "-"
        return f"{v:,.{dec}f}"

    def fmt_flow(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "-"
        return f"+{v:,.0f}" if v >= 0 else f"{v:,.0f}"

    headers = ["랭크", "매크로", "Sub-Theme", "1W", "1M",
               "관련\n종목수", "상승\n종목수",
               "Top5\n거래대금", "Top5\n상승률",
               "Breadth\n(대장주집중도)",
               "외국인+\n기관 수급", "대표 테마\nETF"]

    rows = []
    for _, r in league.iterrows():
        rank = f"{int(r['rank']):02d}"
        rows.append([
            rank,
            str(r.get("macro_theme_name_kr", "")),
            str(r["theme_name_kr"]),
            fmt_pct(r["ret_1w_pct"]),
            fmt_pct(r["ret_1m_pct"]),
            fmt_int(r["n_total_stocks"]),
            fmt_int(r["n_up_stocks"]),
            fmt_int(r["top5_value_traded_bn"]),
            fmt_pct(r["top5_ret_pct"]),
            (f"{r['concentration']:.0f}%" if pd.notna(r["concentration"]) else "-"),
            fmt_flow(r["flow_fi_1w_bn"]),
            str(r["etf_name"]) if r["etf_name"] else "-",
        ])

    n_rows = len(rows)
    n_cols = len(headers)

    # 폭 가중치 (총합 1.0) — 매크로 + sub-theme 두 텍스트 열을 위해 약간 좁힘
    col_widths = [0.045, 0.11, 0.11, 0.06, 0.06, 0.06, 0.06,
                  0.08, 0.07, 0.09, 0.09, 0.155]
    fig_w = 13.5
    fig_h = 1.4 + 0.45 * n_rows
    fig, ax = plt.subplots(figsize=(fig_w, fig_h))
    ax.axis("off")

    # 헤더 / 본문 색상
    HEADER_BG = "#1F3A8A"   # 진한 남색
    HEADER_FG = "#FFFFFF"
    ROW_ALT = "#F4F6FB"
    POS_FG = "#0A8754"
    NEG_FG = "#D14545"
    DEFAULT_FG = "#1F2937"
    LINE_COLOR = "#D1D5DB"

    # 표 좌상단 좌표 계산
    x0 = 0.005
    y0 = 0.92
    row_h = (y0 - 0.04) / (n_rows + 1.4)   # 헤더 1.4행 분량

    # 헤더 렌더
    x = x0
    header_h = row_h * 1.4
    for i, (w, h) in enumerate(zip(col_widths, [None] * n_cols)):
        ax.add_patch(plt.Rectangle((x, y0 - header_h), w, header_h,
                                   facecolor=HEADER_BG, edgecolor=LINE_COLOR,
                                   linewidth=0.6, transform=ax.transAxes))
        ax.text(x + w / 2, y0 - header_h / 2, headers[i],
                ha="center", va="center", color=HEADER_FG, fontsize=10.5,
                fontweight="bold", transform=ax.transAxes)
        x += w

    # 본문 렌더
    for ri, row in enumerate(rows):
        y = y0 - header_h - (ri + 1) * row_h
        row_bg = ROW_ALT if ri % 2 == 1 else "#FFFFFF"
        x = x0
        for ci, txt in enumerate(row):
            ax.add_patch(plt.Rectangle((x, y), col_widths[ci], row_h,
                                       facecolor=row_bg, edgecolor=LINE_COLOR,
                                       linewidth=0.4, transform=ax.transAxes))
            # 컬러 룰
            col_key = LEAGUE_COLUMNS[ci + 1] if ci + 1 < len(LEAGUE_COLUMNS) else ""
            # 표시상 ci에 해당하는 원본 컬럼 추정 (rank 제외)
            fg = DEFAULT_FG
            weight = "normal"
            # 1W(3) / 1M(4) / Top5 상승률(8) / 외국인+기관 수급(10) → 부호 색상
            if ci in (3, 4, 8, 10):
                if txt.startswith("+"):
                    fg = POS_FG; weight = "bold"
                elif txt.startswith("-"):
                    fg = NEG_FG; weight = "bold"
            # 랭크/매크로/Sub-Theme 굵게
            if ci in (0, 1, 2):
                weight = "bold"
            # 매크로(1) / sub-theme(2) / ETF명(11) 은 좌정렬
            ha = "left" if ci in (1, 2, 11) else "center"
            tx = x + (0.012 if ha == "left" else col_widths[ci] / 2)
            ax.text(tx, y + row_h / 2, txt, ha=ha, va="center",
                    color=fg, fontsize=10, fontweight=weight,
                    transform=ax.transAxes)
            x += col_widths[ci]

    # 타이틀
    fig.suptitle("2. Weekly Theme League Table", fontsize=15, fontweight="bold",
                 x=0.02, y=0.985, ha="left", color=TITLE_C)
    fig.text(0.02, 0.948,
             f"week_end {week_end:%Y-%m-%d}  (Top {n_rows})  · "
             f"단위: 거래대금/수급 = 십억원",
             fontsize=9.5, color="#6B7280")
    fig.text(0.02, 0.025,
             "Breadth(대장주집중도): 수익률 기여도 상위 2종목 합 ÷ 테마 수익률 × 100. "
             "수치가 낮을수록 종목 확산도가 높고, 높을수록 대장주 의존도가 높다. "
             "100% 초과 가능(상위 2종목이 다른 손익을 상쇄).",
             fontsize=8.5, color="#6B7280", style="italic")

    plt.savefig(save_path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return save_path


# ---------------------------------------------------------------------------
# 엔트리
# ---------------------------------------------------------------------------
def run(week_end: Optional[date] = None, top_n_tb: int = 3, top_n_hm: int = 10,
        top_n_lg: int = 15, logger=None) -> dict:
    if logger is None:
        logger = get_logger("weekly_charts")

    with get_conn(read_only=True) as conn:
        if week_end is None:
            week_end = find_default_week_end(conn)
        logger.info("=" * 60)
        logger.info(f"[weekly_charts] week_end = {week_end:%Y-%m-%d} ({week_end:%a})")
        # Sub level (47개) — 가치사슬 회전 메인 시그널
        df, meta = compute_metrics(week_end, conn, logger=logger, level="sub")
        # Macro level (12개) — narrative 회전 헤드라인
        macro_df, _macro_meta = compute_metrics(week_end, conn, logger=logger,
                                                 level="macro")
        etf_map, etf_asof = fetch_representative_etfs(conn)
        meta["etf_asof"] = etf_asof
        logger.info(f"   대표 ETF 매핑: {len(etf_map)}개 테마 (asof={etf_asof})")

    # League Table (수익률 상위 N) — sub 단위
    league = make_league_table(df, top_n_lg, etf_map)

    out_dir = OUTPUT_ROOT / week_end.isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)

    # Macro 오버뷰 (00 — 헤드라인 narrative 회전)
    macro_path = out_dir / "00_macro_overview.png"
    plot_macro_overview(macro_df, macro_path, week_end)
    logger.info(f"   chart : {macro_path.relative_to(config.PROJECT_ROOT)}")

    # Life Cycle Monitor — 분류 + 차트(④/⑤/⑥)
    from report.build_lifecycle_monitor import run_lifecycle
    lifecycle = run_lifecycle(df, week_end, out_dir, top_n_matrix=10, logger=logger)
    lifecycle_df = lifecycle["df"]
    reasoning_matrix = lifecycle["matrix_table"]
    lc_plane_path = lifecycle["paths"]["plane"]
    lc_cards_path = lifecycle["paths"]["cards"]
    lc_matrix_path = lifecycle["paths"]["matrix"]
    logger.info(f"   chart : {lc_plane_path.relative_to(config.PROJECT_ROOT)}")
    logger.info(f"   chart : {lc_cards_path.relative_to(config.PROJECT_ROOT)}")
    logger.info(f"   chart : {lc_matrix_path.relative_to(config.PROJECT_ROOT)}")

    # News Flow Tracker (⑦ — Catalyst Score Top 10 카드)
    from report.build_news_flow_tracker import run as run_news_flow
    nf_result = run_news_flow(asof_date=week_end, week_end=week_end,
                              window_days=7, tau=3.0, top_n=10, logger=logger)
    news_flow_table = nf_result.get("table")
    nf_path = nf_result.get("path")
    if nf_path:
        logger.info(f"   chart : {nf_path.relative_to(config.PROJECT_ROOT)}")

    # Weekly Breadth & Flow Summary (⑧ 외국인+기관 수급, ⑨ Breadth & Diffusion)
    flow_path = out_dir / "08_flow_summary_top10.png"
    plot_flow_summary(df, n=10, save_path=flow_path, week_end=week_end)
    logger.info(f"   chart : {flow_path.relative_to(config.PROJECT_ROOT)}")
    bd_path = out_dir / "09_breadth_diffusion_top10.png"
    plot_breadth_diffusion(df, n=10, save_path=bd_path, week_end=week_end)
    logger.info(f"   chart : {bd_path.relative_to(config.PROJECT_ROOT)}")

    # Long/Short Signal — 주목해야 할 종목 리스트 (⑩)
    from report.build_signal_lists import run as run_signals
    sig_result = run_signals(week_end=week_end, top_n=15,
                             out_dir=out_dir, logger=logger)
    long_signal_df = sig_result.get("long_df")
    short_signal_df = sig_result.get("short_df")
    sig_png_path = sig_result.get("png_path")

    excel_path = out_dir / f"theme_weekly_metrics_{week_end:%Y-%m-%d}.xlsx"
    save_excel(df, league, meta, excel_path,
               lifecycle_df=lifecycle_df, reasoning_matrix=reasoning_matrix,
               news_flow_table=news_flow_table,
               long_signal_df=long_signal_df,
               short_signal_df=short_signal_df,
               macro_metrics_df=macro_df)
    logger.info(f"   excel : {excel_path.relative_to(config.PROJECT_ROOT)} "
                f"(league_table + theme_metrics + lifecycle + lifecycle_text + "
                f"reasoning_matrix + news_flow + long_signal + short_signal + info)")

    tb_path = out_dir / f"01_topbottom_top{top_n_tb}_bottom{top_n_tb}.png"
    plot_topbottom(df, top_n_tb, tb_path, week_end)
    logger.info(f"   chart : {tb_path.relative_to(config.PROJECT_ROOT)}")

    hm_path = out_dir / f"02_heatmap_top{top_n_hm}.png"
    plot_heatmap(df, top_n_hm, hm_path, week_end)
    logger.info(f"   chart : {hm_path.relative_to(config.PROJECT_ROOT)}")

    lg_path = out_dir / f"03_league_table_top{top_n_lg}.png"
    plot_league_table(league, lg_path, week_end)
    logger.info(f"   chart : {lg_path.relative_to(config.PROJECT_ROOT)}")

    logger.info("=" * 60)
    return {"week_end": week_end, "out_dir": out_dir, "n_themes": len(df),
            "paths": {"excel": excel_path,
                      "topbottom": tb_path, "heatmap": hm_path,
                      "league": lg_path,
                      "lifecycle_plane": lc_plane_path,
                      "lifecycle_cards": lc_cards_path,
                      "reasoning_matrix": lc_matrix_path,
                      "news_flow": nf_path,
                      "flow_summary": flow_path,
                      "breadth_diffusion": bd_path,
                      "signal_lists": sig_png_path}}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="주간 테마 차트 + 데이터 산출")
    p.add_argument("--week-end", default=None,
                   help="기준 금요일 YYYY-MM-DD (없으면 stock_daily의 최신 금요일)")
    p.add_argument("--top-n-tb", type=int, default=3, help="Top/Bottom 표시 수 (기본 3)")
    p.add_argument("--top-n-hm", type=int, default=10, help="Heatmap 표시 테마 수 (기본 10)")
    p.add_argument("--top-n-lg", type=int, default=15, help="League Table 표시 테마 수 (기본 15)")
    args = p.parse_args()

    we = None
    if args.week_end:
        we = datetime.strptime(args.week_end, "%Y-%m-%d").date()
    log = get_logger("weekly_charts")
    run(week_end=we, top_n_tb=args.top_n_tb, top_n_hm=args.top_n_hm,
        top_n_lg=args.top_n_lg, logger=log)
