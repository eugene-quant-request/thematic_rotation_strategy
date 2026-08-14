# -*- coding: utf-8 -*-
"""
db/score_catalyst.py
====================
Theme Master × news_articles × theme_news → 테마별 Catalyst Score 계산.

산식:
  per news weight        = decay(Δd / τ) × source_weight
  decay(Δd/τ)            = exp(-Δd/τ)        (Δd = asof_date - pub_date, 일수)
  catalyst_score(theme)  = Σ_{news in theme} weight
  score_{category}(theme)= Σ_{news in theme AND category-hit} weight
                            (한 기사가 여러 카테고리에 해당하면 각각에 가산)

카테고리(7종): policy / earnings / order / supply / regul / ma / launch
  - 키워드 룰 기반(`CATEGORY_KEYWORDS`). title+description 텍스트에 키워드가
    하나라도 포함되면 그 카테고리에 가중치 가산.

매체 가중치(`SOURCE_WEIGHTS`):
  - 주요 매체(연합·매경·한경 등) 1.1~1.3 배. 기본 1.0.
  - 룰 외 매체는 default 1.0.

대표 헤드라인:
  - 가중치(weight)가 가장 큰 1건의 title/link/pub_date.

저장:
  theme_catalyst_daily (PK = asof_date, theme_id) — UPSERT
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
from utils_io import get_logger, latest_file  # noqa: E402
from db.db_utils import get_conn, upsert_df, log_ingest  # noqa: E402


# ---------------------------------------------------------------------------
# 카테고리 키워드 (룰 기반 분류; 향후 yaml 분리 가능)
# ---------------------------------------------------------------------------
CATEGORY_KEYWORDS = {
    "policy":   ["정책", "법안", "규제 완화", "규제완화", "지원책", "인허가", "허가",
                 "장관", "국회", "조세", "감세", "보조금", "정부", "공공"],
    "earnings": ["실적", "매출", "영업이익", "순이익", "어닝", "흑자전환", "흑자 전환",
                 "적자", "분기 실적", "분기실적", "컨센서스", "어닝서프라이즈"],
    "order":    ["수주", "계약 체결", "계약체결", "납품", "공급계약", "공급 계약",
                 "수출", "대형 수주", "프로젝트 수주", "프로젝트수주"],
    "supply":   ["공급망", "공급선", "벤더", "납품처", "공급차질", "쇼티지",
                 "원자재", "소재 부족"],
    "regul":    ["제재", "벌금", "과징금", "조사", "기소", "처벌", "압수수색",
                 "청문회", "제소", "고발"],
    "ma":       ["인수", "합병", "M&A", "지분 취득", "지분취득", "투자 유치",
                 "투자유치", "투자 받", "피인수", "지분 매각", "지분매각"],
    "launch":   ["출시", "공개", "런칭", "Launch", "launch", "신제품", "상장",
                 "베타 출시", "정식 출시"],
}

# 매체 도메인 → 가중치. 기본 1.0. 키 매칭은 endswith 로 수행(서브도메인 흡수).
SOURCE_WEIGHTS = {
    "yna.co.kr": 1.3, "yonhapnews.co.kr": 1.3, "yonhapnewstv.co.kr": 1.2,
    "mk.co.kr": 1.2, "hankyung.com": 1.2, "edaily.co.kr": 1.2,
    "etnews.com": 1.2, "fnnews.com": 1.1, "sedaily.com": 1.1,
    "chosun.com": 1.2, "biz.chosun.com": 1.2, "joongang.co.kr": 1.2,
    "donga.com": 1.1, "kbs.co.kr": 1.2, "ytn.co.kr": 1.2,
    "sbs.co.kr": 1.1, "imbc.com": 1.1, "mbc.co.kr": 1.1,
    "infomax.co.kr": 1.2, "thebell.co.kr": 1.2, "moneys.co.kr": 1.0,
}
DEFAULT_SOURCE_WEIGHT = 1.0

CATEGORIES = list(CATEGORY_KEYWORDS.keys())


# ---------------------------------------------------------------------------
# 보조 함수
# ---------------------------------------------------------------------------
def _source_weight(domain: str) -> float:
    if not domain:
        return DEFAULT_SOURCE_WEIGHT
    d = domain.lower().lstrip(".")
    # endswith 매칭 (예: news.einfomax.co.kr -> infomax.co.kr 1.2)
    for known, w in SOURCE_WEIGHTS.items():
        if d == known or d.endswith("." + known):
            return w
    return DEFAULT_SOURCE_WEIGHT


def _categorize(text: str) -> set:
    if not text:
        return set()
    cats = set()
    for cat, kws in CATEGORY_KEYWORDS.items():
        if any(k in text for k in kws):
            cats.add(cat)
    return cats


def _theme_name_map() -> dict:
    """최신 Theme Master에서 theme_id -> theme_name_kr 매핑. sub 단위."""
    p = latest_file(config.MASTER_DIR, "theme_master_normalized_*.csv") \
        or latest_file(config.MASTER_DIR, "theme_master_normalized_*.xlsx")
    if p is None:
        return {}
    df = (pd.read_csv(p, dtype=str, keep_default_na=False)
          if p.suffix.lower() == ".csv" else pd.read_excel(p, dtype=str))
    sub_col  = "sub_theme_id" if "sub_theme_id" in df.columns else "standard_theme_id"
    name_col = "sub_theme_name_kr" if "sub_theme_name_kr" in df.columns else "standard_theme_name_kr"
    m = df[[sub_col, name_col]].drop_duplicates(sub_col)
    return dict(zip(m[sub_col], m[name_col]))


# ---------------------------------------------------------------------------
# 메인 계산
# ---------------------------------------------------------------------------
def compute_catalyst(asof_date: Optional[date] = None,
                     window_days: int = 7,
                     tau: float = 3.0,
                     logger=None) -> pd.DataFrame:
    """
    asof_date 기준 최근 window_days 내 뉴스로 테마별 Catalyst Score 산출.
    반환 컬럼: theme_catalyst_daily 스키마와 동일.
    """
    if logger is None:
        logger = get_logger("catalyst")
    if asof_date is None:
        asof_date = date.today()
    cutoff = asof_date - timedelta(days=window_days)
    logger.info(f"[catalyst] asof={asof_date} window={window_days}일 (>={cutoff}) τ={tau}")

    # DB에서 윈도 내 (theme,news) join 로드
    with get_conn(read_only=True) as c:
        df = c.execute("""
            SELECT tn.theme_id, a.url_hash, a.title, a.description,
                   a.pub_date, a.pub_datetime, a.source_domain, a.link
            FROM theme_news tn JOIN news_articles a USING (url_hash)
            WHERE a.pub_date BETWEEN ? AND ?
        """, [cutoff, asof_date]).df()

    if df.empty:
        logger.info("[catalyst] 윈도 내 뉴스 없음. 산출 결과 0건.")
        return pd.DataFrame(columns=[
            "asof_date", "theme_id", "theme_name_kr", "catalyst_score", "n_news",
            *[f"score_{c}" for c in CATEGORIES],
            "top_headline", "top_url", "top_pub_date", "window_days", "tau",
        ])

    # 가중치 계산
    df["pub_date"] = pd.to_datetime(df["pub_date"]).dt.date
    df["days_old"] = df["pub_date"].apply(lambda d: max(0, (asof_date - d).days))
    df["decay"] = np.exp(-df["days_old"] / max(tau, 1e-6))
    df["src_w"] = df["source_domain"].fillna("").apply(_source_weight)
    df["weight"] = df["decay"] * df["src_w"]

    # 카테고리 표시 + 카테고리별 가중치
    df["text"] = (df["title"].fillna("") + " " + df["description"].fillna("")).astype(str)
    df["cats"] = df["text"].apply(_categorize)
    for cat in CATEGORIES:
        df[f"w_{cat}"] = df["weight"] * df["cats"].apply(lambda s: 1.0 if cat in s else 0.0)

    # 테마별 집계
    agg_spec = {"weight": "sum", "url_hash": "count"}
    agg_spec.update({f"w_{c}": "sum" for c in CATEGORIES})
    agg = (df.groupby("theme_id", as_index=False).agg(agg_spec)
             .rename(columns={"weight": "catalyst_score", "url_hash": "n_news"}))
    for cat in CATEGORIES:
        agg = agg.rename(columns={f"w_{cat}": f"score_{cat}"})

    # 테마별 대표 헤드라인(가중치 최대 1건)
    top = (df.sort_values(["theme_id", "weight"], ascending=[True, False])
             .drop_duplicates("theme_id")
             [["theme_id", "title", "link", "pub_date"]]
             .rename(columns={"title": "top_headline", "link": "top_url",
                              "pub_date": "top_pub_date"}))
    out = agg.merge(top, on="theme_id", how="left")

    # 테마명 부여
    name_map = _theme_name_map()
    out["theme_name_kr"] = out["theme_id"].map(name_map)

    # sub level 메타
    out["asof_date"]   = asof_date
    out["window_days"] = int(window_days)
    out["tau"]         = float(tau)
    out["level"]       = "sub"
    out["parent_id"]   = out["theme_id"].apply(config.macro_for_sub)

    # ── macro 집계 (sub 점수 합산) ──
    score_cols = ["catalyst_score"] + [f"score_{c}" for c in CATEGORIES]
    macro_agg = (out.assign(macro_id=out["parent_id"])
                    .groupby("macro_id", as_index=False)
                    [score_cols + ["n_news"]].sum())
    # macro 대표 헤드라인 = sub 들 중 catalyst_score 최고인 sub 의 top_headline
    macro_top = (out.sort_values(["parent_id", "catalyst_score"],
                                  ascending=[True, False])
                    .drop_duplicates("parent_id")
                    [["parent_id", "top_headline", "top_url", "top_pub_date"]]
                    .rename(columns={"parent_id": "macro_id"}))
    macro_agg = macro_agg.merge(macro_top, on="macro_id", how="left")
    macro_agg["theme_id"]      = macro_agg["macro_id"]
    macro_agg["theme_name_kr"] = macro_agg["macro_id"].apply(config.macro_name_kr)
    macro_agg["asof_date"]     = asof_date
    macro_agg["window_days"]   = int(window_days)
    macro_agg["tau"]           = float(tau)
    macro_agg["level"]         = "macro"
    macro_agg["parent_id"]     = None
    macro_agg = macro_agg.drop(columns=["macro_id"])

    # 합치기 — sub 다음 macro
    out_all = pd.concat([out, macro_agg], ignore_index=True)

    cols = ["asof_date", "theme_id", "theme_name_kr",
            "level", "parent_id",
            "catalyst_score", "n_news",
            *[f"score_{c}" for c in CATEGORIES],
            "top_headline", "top_url", "top_pub_date",
            "window_days", "tau"]
    out_all = (out_all[cols]
               .sort_values(["level", "catalyst_score"],
                            ascending=[True, False])
               .reset_index(drop=True))
    num_cols = ["catalyst_score"] + [f"score_{c}" for c in CATEGORIES]
    out_all[num_cols] = out_all[num_cols].round(4)

    logger.info(f"[catalyst] 산출 (sub {len(out)} + macro {len(macro_agg)}) | "
                f"총 뉴스 가중합 sub={out['catalyst_score'].sum():.2f}")
    return out_all


def save(df: pd.DataFrame, logger=None) -> dict:
    if df is None or df.empty:
        return {"rows_added": 0, "rows_replaced": 0}
    if logger is None:
        logger = get_logger("catalyst")
    with get_conn() as conn:
        stats = upsert_df(conn, "theme_catalyst_daily", df,
                          pk=["asof_date", "theme_id"])
        log_ingest(conn, "theme_catalyst_daily", "(computed)", stats,
                   note=f"window={int(df['window_days'].iloc[0])}d "
                        f"tau={float(df['tau'].iloc[0])} "
                        f"themes={len(df)}")
    logger.info(f"[catalyst] 저장: 신규 {stats['rows_added']} / 갱신 {stats['rows_replaced']}")
    return stats


def run(asof_date: Optional[date] = None, window_days: int = 7,
        tau: float = 3.0, logger=None) -> pd.DataFrame:
    if logger is None:
        logger = get_logger("catalyst")
    out = compute_catalyst(asof_date=asof_date, window_days=window_days,
                           tau=tau, logger=logger)
    save(out, logger=logger)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Catalyst Score 계산 + 저장")
    p.add_argument("--asof", default=None, help="기준일 YYYY-MM-DD (없으면 오늘)")
    p.add_argument("--window", type=int, default=7, help="최근 N일 윈도(기본 7)")
    p.add_argument("--tau", type=float, default=3.0, help="감쇠 상수 τ(기본 3.0)")
    p.add_argument("--top", type=int, default=10, help="실행 후 출력할 상위 테마 수")
    args = p.parse_args()

    log = get_logger("catalyst")
    asof = datetime.strptime(args.asof, "%Y-%m-%d").date() if args.asof else None
    df = run(asof_date=asof, window_days=args.window, tau=args.tau, logger=log)

    if not df.empty:
        pd.set_option("display.width", 240)
        pd.set_option("display.max_colwidth", 60)
        show = df.head(args.top)[[
            "theme_id", "theme_name_kr", "catalyst_score", "n_news",
            "score_policy", "score_earnings", "score_order",
            "top_headline", "top_pub_date"]]
        print(f"\n=== Catalyst Score Top {args.top} (asof={df['asof_date'].iloc[0]}) ===")
        print(show.to_string(index=False))
