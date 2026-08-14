# -*- coding: utf-8 -*-
"""
merge_theme_sources.py
======================
여러 소스의 normalized DataFrame을 합쳐 통합 Theme Master를 생성한다.

중복 기준:
  standard_theme_id + stock_code (코드가 없으면 stock_name으로 대체 키)
같은 테마-종목이 여러 소스에 있으면 1행으로 통합하고
  source_count / source_list / source_theme_name_list 를 만든다.

또한 theme_source_coverage(테마 x 소스 커버리지) 표를 함께 반환한다.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                       # noqa: E402
from utils_date import normalize_date_str, now_iso  # noqa: E402
from utils_io import get_logger                     # noqa: E402


def _to_float(v: object) -> Optional[float]:
    """문자열/숫자를 float로 변환. '12.3%','1,840' 등도 처리. 실패 시 None."""
    if v is None:
        return None
    s = str(v).strip()
    if s == "" or s.lower() in ("nan", "none"):
        return None
    s = s.replace("%", "").replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _first_nonempty(series: pd.Series, default: str = "") -> str:
    for v in series:
        if v is None:
            continue
        s = str(v).strip()
        if s and s.lower() not in ("nan", "none"):
            return s
    return default


def _pick_market(series: pd.Series) -> str:
    """UNKNOWN이 아닌 첫 시장값을 고른다."""
    for v in series:
        s = str(v).strip()
        if s and s.upper() != "UNKNOWN" and s.lower() not in ("nan", "none"):
            return s
    return "UNKNOWN"


def _pick_theme_role(series: pd.Series) -> str:
    """기본값('기타')이 아닌 첫 역할을 우선, 없으면 기본값."""
    vals = [str(v).strip() for v in series if str(v).strip()]
    for priority in ["대장주", "핵심 밸류체인", "플랫폼", "정책 수혜주", "장비", "소재", "ETF 구성종목"]:
        if priority in vals:
            return priority
    for v in vals:
        if v and v != config.DEFAULT_THEME_ROLE:
            return v
    return config.DEFAULT_THEME_ROLE


def _estimate_exposure(source_count: int, had_core: bool) -> str:
    """source_count 기반 exposure_level 추정. 기존 Core 표기는 유지."""
    if had_core:
        return "Core"
    if source_count >= config.EXPOSURE_CORE_MIN_SOURCES:
        return "Core"
    if source_count == config.EXPOSURE_RELATED_MIN_SOURCES:
        return "Related"
    return "Peripheral"


def _dedup_key(theme_id: str, stock_code: str, stock_name: str) -> str:
    code = str(stock_code).strip()
    if code:
        return f"{theme_id}||{code}"
    # 코드가 없으면 종목명으로 키 구성(서로 다른 무코드 종목이 합쳐지지 않도록)
    return f"{theme_id}||NAME::{str(stock_name).strip()}"


def merge_normalized(
    frames: List[pd.DataFrame],
    crawl_date: Optional[str] = None,
    logger=None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    normalized DataFrame 리스트를 받아 (master_df, coverage_df)를 반환한다.
    """
    if logger is None:
        logger = get_logger("merge")
    crawl_date = normalize_date_str(crawl_date)

    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        logger.info("[merge] 입력 normalized 데이터가 없습니다. 빈 master 반환.")
        return (pd.DataFrame(columns=config.MASTER_COLUMNS),
                pd.DataFrame())

    df = pd.concat(frames, ignore_index=True)
    # 표준 컬럼 보장
    for c in config.STANDARD_COLUMNS:
        if c not in df.columns:
            df[c] = ""
    df = df.fillna("")

    df["__key"] = [
        _dedup_key(t, c, n)
        for t, c, n in zip(df["sub_theme_id"], df["stock_code"], df["stock_name"])
    ]

    now = now_iso()
    master_rows = []

    for key, g in df.groupby("__key", sort=False):
        sub_id = _first_nonempty(g["sub_theme_id"], config.UNKNOWN_SUB_ID)
        stock_code = _first_nonempty(g["stock_code"], "")
        stock_name = _first_nonempty(g["stock_name"], "")

        sources = sorted({str(s).strip() for s in g["source"] if str(s).strip()})
        source_count = len(sources)

        src_theme_names = sorted({
            str(s).strip() for s in g["source_theme_name"] if str(s).strip()
        })

        weights = [w for w in (_to_float(x) for x in g["source_weight"]) if w is not None]
        ranks = [r for r in (_to_float(x) for x in g["source_rank"]) if r is not None]

        had_core = any(str(x).strip() == "Core" for x in g["exposure_level"])
        exposure_level = _estimate_exposure(source_count, had_core)

        need_review = (
            sub_id == config.UNKNOWN_SUB_ID
            or stock_code == ""
            or stock_name == ""
        )

        notes = sorted({str(x).strip() for x in g["note"] if str(x).strip()})

        is_active = "TRUE" if any(str(x).strip().upper() == "TRUE" for x in g["is_active"]) else "FALSE"

        # macro 정보 — group 안에 이미 있지만 sub_id 로부터 다시 파생해 일관성 보장
        macro_id = config.macro_for_sub(sub_id)
        macro_name = config.macro_name_kr(macro_id)

        master_rows.append({
            "crawl_date": crawl_date,
            "sub_theme_id":         sub_id,
            "sub_theme_name_kr":    _first_nonempty(g["sub_theme_name_kr"],
                                                    config.sub_name_kr(sub_id)),
            "macro_theme_id":       macro_id,
            "macro_theme_name_kr":  macro_name,
            "stock_code": stock_code,
            "stock_name": stock_name,
            "market": _pick_market(g["market"]),
            "source_count": source_count,
            "source_list": ",".join(sources),
            "source_theme_name_list": ",".join(src_theme_names),
            "theme_role": _pick_theme_role(g["theme_role"]),
            "exposure_level": exposure_level,
            "source_weight_avg": round(sum(weights) / len(weights), 4) if weights else "",
            "source_rank_min": int(min(ranks)) if ranks else "",
            "inclusion_reason": _first_nonempty(g["inclusion_reason"], ""),
            "is_active": is_active,
            "need_review": "TRUE" if need_review else "FALSE",
            "note": "; ".join(notes),
            "created_at": now,
            "updated_at": now,
        })

    master = pd.DataFrame(master_rows, columns=config.MASTER_COLUMNS)
    # 정렬: macro → sub → source_count 내림차순 → 종목코드
    master = master.sort_values(
        by=["macro_theme_id", "sub_theme_id", "source_count", "stock_code"],
        ascending=[True, True, False, True],
    ).reset_index(drop=True)

    coverage = build_coverage(master, df, logger=logger)

    logger.info(f"[merge] master 생성: rows={len(master)}, "
                f"subs={master['sub_theme_id'].nunique()}, "
                f"macros={master['macro_theme_id'].nunique()}, "
                f"multi_source={ (master['source_count']>=2).sum() }, "
                f"UNKNOWN={ (master['sub_theme_id']==config.UNKNOWN_SUB_ID).sum() }")
    return master, coverage


def build_coverage(master: pd.DataFrame, normalized_all: pd.DataFrame, logger=None) -> pd.DataFrame:
    """
    테마별 소스 커버리지 표.
    각 standard_theme_id 에 대해:
      - 종목수(master 기준 unique 종목)
      - 소스별 종목수(normalized 기준)
      - 다중소스 종목수(source_count>=2)
    """
    if master.empty:
        return pd.DataFrame()

    # 소스별 (sub, stock) 고유 카운트
    src_pivot = (
        normalized_all
        .assign(_stock=lambda d: d["stock_code"].where(d["stock_code"] != "",
                                                        "NAME::" + d["stock_name"].astype(str)))
        .drop_duplicates(subset=["sub_theme_id", "_stock", "source"])
        .groupby(["sub_theme_id", "source"]).size()
        .unstack(fill_value=0)
    )
    for s in config.SOURCES:
        if s not in src_pivot.columns:
            src_pivot[s] = 0
    src_pivot = src_pivot[[s for s in config.SOURCES if s in src_pivot.columns]]

    base = (
        master.groupby("sub_theme_id")
        .agg(
            sub_theme_name_kr=("sub_theme_name_kr", lambda s: _first_nonempty(s)),
            macro_theme_id=("macro_theme_id", lambda s: _first_nonempty(s)),
            macro_theme_name_kr=("macro_theme_name_kr", lambda s: _first_nonempty(s)),
            n_stocks=("stock_code", "size"),
            n_multi_source=("source_count", lambda s: int((s >= 2).sum())),
        )
    )
    coverage = base.join(src_pivot, how="left").fillna(0).reset_index()

    # 정수형 정리
    for s in config.SOURCES:
        if s in coverage.columns:
            coverage[s] = coverage[s].astype(int)
    coverage["n_stocks"] = coverage["n_stocks"].astype(int)
    coverage["n_multi_source"] = coverage["n_multi_source"].astype(int)

    # 컬럼 순서: macro → sub → stats → sources
    front = ["macro_theme_id", "macro_theme_name_kr",
             "sub_theme_id", "sub_theme_name_kr",
             "n_stocks", "n_multi_source"]
    coverage = coverage[front + [s for s in config.SOURCES if s in coverage.columns]]
    coverage = coverage.sort_values(
        by=["macro_theme_id", "n_stocks"],
        ascending=[True, False]).reset_index(drop=True)
    return coverage


if __name__ == "__main__":
    # 더미 테스트
    import pandas as pd
    log = get_logger("merge_test")
    d1 = pd.DataFrame([{
        **{c: "" for c in config.STANDARD_COLUMNS},
        "crawl_date": "2026-05-20", "source": "finup", "source_theme_name": "HBM",
        "sub_theme_id": "HBM", "sub_theme_name_kr": "HBM 메모리",
        "macro_theme_id": "AI_INFRA", "macro_theme_name_kr": "AI 인프라",
        "stock_code": "000660", "stock_name": "SK하이닉스", "is_active": "TRUE",
    }])
    d2 = d1.copy(); d2["source"] = "naver"; d2["source_theme_name"] = "고대역폭메모리"
    master, cov = merge_normalized([d1, d2], "2026-05-20", logger=log)
    print(master[["macro_theme_id", "sub_theme_id", "stock_name",
                  "source_count", "source_list",
                  "source_theme_name_list", "exposure_level"]].to_string(index=False))
    print(cov.to_string(index=False))
