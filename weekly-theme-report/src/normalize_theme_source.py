# -*- coding: utf-8 -*-
"""
normalize_theme_source.py
=========================
소스별 raw 파일을 공통 표준 스키마(21개 컬럼)로 변환한다.

핵심 단계:
 1. source_column_mapping.yaml 로 원본 컬럼 -> 표준 필드 자동 매핑
 2. 테마명 표준화 (exact -> keyword -> manual -> UNKNOWN)
 3. 종목코드 표준화 (6자리 zero-padding, 'A' 접두 제거, 공백 제거, 보정)
 4. 표준 컬럼 채우기 + note 기록

외부에서 주로 호출하는 함수:
    normalize_source(df_raw, source, crawl_date, ...)
    normalize_source_file(raw_path, source, crawl_date, ...)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                              # noqa: E402
from utils_date import normalize_date_str, now_iso        # noqa: E402
from utils_io import read_table, find_column, load_yaml, get_logger  # noqa: E402

# 표준 필드 -> source_column_mapping.yaml 내 키
MAPPING_FIELDS = ["theme_name", "stock_code", "stock_name", "description", "rank", "weight", "url"]


# ---------------------------------------------------------------------------
# 매핑 리소스 로딩
# ---------------------------------------------------------------------------
def load_column_mapping(path: Optional[Path] = None) -> dict:
    """source_column_mapping.yaml 로드. 없으면 빈 dict."""
    path = path or config.SOURCE_COLUMN_MAPPING_YAML
    try:
        data = load_yaml(path)
    except FileNotFoundError:
        return {}
    # '_common' 처럼 '_' 로 시작하는 템플릿 키는 제거
    return {k: v for k, v in data.items() if not str(k).startswith("_")}


def _norm_text(s: object) -> str:
    """비교용 텍스트 정규화: 좌우공백 제거 + 소문자 + 내부공백 제거."""
    return str(s).strip().lower().replace(" ", "")


def load_theme_mapping(path: Optional[Path] = None) -> Dict[Tuple[str, str], dict]:
    """
    theme_name_mapping.xlsx 를 exact-match 룩업으로 로드한다.
    key = (source_norm, source_theme_name_norm) -> row dict
    source 가 'ALL' 인 행은 (ALL, name) 으로도 등록된다.
    """
    path = path or config.THEME_NAME_MAPPING_XLSX
    lookup: Dict[Tuple[str, str], dict] = {}
    if not Path(path).exists():
        return lookup
    try:
        df = pd.read_excel(path, sheet_name="theme_name_mapping")
    except Exception:
        try:
            df = pd.read_excel(path)
        except Exception:
            return lookup
    for _, r in df.iterrows():
        src = _norm_text(r.get("source", "ALL")) or "all"
        name = _norm_text(r.get("source_theme_name", ""))
        if not name:
            continue
        # sub_theme_id 우선, 구 'standard_theme_id' 도 fallback 으로 받음
        sub_id = (str(r.get("sub_theme_id", "") or "").strip()
                  or str(r.get("standard_theme_id", "") or "").strip())
        sub_name = (str(r.get("sub_theme_name_kr", "") or "").strip()
                    or str(r.get("standard_theme_name_kr", "") or "").strip())
        lookup[(src, name)] = {
            "standard_theme_id": sub_id,                  # 내부적으로 sub 로 해석
            "standard_theme_name_kr": sub_name,
            "mapping_confidence": str(r.get("mapping_confidence", "") or "").strip(),
            "mapping_rule": str(r.get("mapping_rule", "") or "").strip(),
        }
    return lookup


def load_stock_code_mapping(path: Optional[Path] = None) -> Dict[str, dict]:
    """
    stock_code_mapping.xlsx 를 stock_name_norm -> {stock_code, market} 룩업으로 로드한다.
    """
    path = path or config.STOCK_CODE_MAPPING_XLSX
    lookup: Dict[str, dict] = {}
    if not Path(path).exists():
        return lookup
    try:
        df = pd.read_excel(path, sheet_name="stock_code_mapping")
    except Exception:
        try:
            df = pd.read_excel(path)
        except Exception:
            return lookup
    for _, r in df.iterrows():
        name = _norm_text(r.get("stock_name", ""))
        if not name:
            continue
        code, _note = standardize_stock_code(r.get("stock_code", ""))
        lookup[name] = {
            "stock_code": code,
            "market": str(r.get("market", "") or "").strip() or "UNKNOWN",
        }
    return lookup


# ---------------------------------------------------------------------------
# 종목코드 표준화
# ---------------------------------------------------------------------------
def standardize_stock_code(value: object) -> Tuple[str, str]:
    """
    종목코드를 6자리 문자열로 표준화한다.
      - NaN/빈값 -> ("", "")
      - 'A000660' -> '000660'  (선행 영문 1자 제거)
      - 660 / '660' -> '000660' (zero-padding)
      - 공백 제거
      - 숫자만 추출 후 6자리 미만이면 zero-pad, 6자리 초과면 그대로 두고 경고 note
    Returns: (code, note)
    """
    if value is None:
        return "", ""
    if isinstance(value, float) and pd.isna(value):
        return "", ""

    s = str(value).strip()
    if s == "" or s.lower() in ("nan", "none"):
        return "", ""

    # float로 읽혀 '660.0' 형태가 된 경우 정수부만
    if re.fullmatch(r"\d+\.0", s):
        s = s[:-2]

    # 선행 영문(예: A, K) 제거
    s = re.sub(r"^[A-Za-z]+", "", s)
    # 숫자만 추출
    digits = re.sub(r"\D", "", s)

    if digits == "":
        return "", "종목코드 형식 인식 불가"

    if len(digits) > 6:
        return digits, f"종목코드 6자리 초과({len(digits)}자리) - 확인 필요"

    code = digits.zfill(6)
    return code, ""


# ---------------------------------------------------------------------------
# 테마명 표준화
# ---------------------------------------------------------------------------
def _enrich_with_macro(sub_id: str, sub_name_kr: str) -> dict:
    """sub_id 에서 macro 정보 파생 (resolve_theme 내부용).

    legacy 17-테마 ID (예: 'BATTERY_CELL', 'SHIPBUILDING')도 자동 보정.
    """
    sub_id = config.normalize_sub_id(sub_id)
    macro_id = config.macro_for_sub(sub_id)
    # legacy ID 였다면 sub_name_kr 도 새 이름으로 교체
    final_name = sub_name_kr if sub_name_kr else config.sub_name_kr(sub_id)
    if sub_id != "UNKNOWN" and sub_id in config.SUB_THEMES:
        final_name = config.SUB_THEMES[sub_id]["name_kr"]
    return {
        "sub_theme_id":        sub_id,
        "sub_theme_name_kr":   final_name,
        "macro_theme_id":      macro_id,
        "macro_theme_name_kr": config.macro_name_kr(macro_id),
    }


def resolve_theme(source: str, source_theme_name: str,
                  theme_lookup: Dict[Tuple[str, str], dict]) -> dict:
    """
    원천 테마명을 sub-theme(52개 중 하나) + macro-theme(12개 중 하나) 로 매핑.
    우선순위: (1) source exact -> (2) ALL exact -> (3) keyword -> (4) UNKNOWN

    Returns dict:
      sub_theme_id, sub_theme_name_kr,
      macro_theme_id, macro_theme_name_kr,
      mapping_rule, mapping_confidence, note
    """
    name_norm = _norm_text(source_theme_name)
    src_norm = _norm_text(source)

    # (1)(2) exact match (theme_name_mapping.xlsx 의 standard_theme_id 컬럼은
    #       2단 재설계 후에도 그대로 sub_theme_id 로 해석됨 — 기존 17 ID 들도 모두 sub)
    for key in [(src_norm, name_norm), ("all", name_norm)]:
        row = theme_lookup.get(key)
        if row and row.get("standard_theme_id"):
            sub_id = row["standard_theme_id"]
            sub_name = row.get("standard_theme_name_kr") or config.sub_name_kr(sub_id)
            base = _enrich_with_macro(sub_id, sub_name)
            base.update({
                "mapping_rule": row.get("mapping_rule") or "exact",
                "mapping_confidence": row.get("mapping_confidence") or "High",
                "note": "",
            })
            return base

    # (3) keyword match — config.KEYWORD_THEME_RULES (이제는 SUB_THEMES 에서 파생됨)
    for keywords, sub_id, sub_name_kr in config.KEYWORD_THEME_RULES:
        for kw in keywords:
            if _norm_text(kw) and _norm_text(kw) in name_norm:
                base = _enrich_with_macro(sub_id, sub_name_kr)
                base.update({
                    "mapping_rule": "keyword",
                    "mapping_confidence": "Medium",
                    "note": "",
                })
                return base

    # (4) 미매핑
    base = _enrich_with_macro(config.UNKNOWN_SUB_ID, config.UNKNOWN_SUB_NAME_KR)
    base.update({
        "mapping_rule": "none",
        "mapping_confidence": "Low",
        "note": "테마명 매핑 필요",
    })
    return base


# ---------------------------------------------------------------------------
# 보조
# ---------------------------------------------------------------------------
def _is_blank(v: object) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and pd.isna(v):
        return True
    return str(v).strip() == "" or str(v).strip().lower() in ("nan", "none")


def _default_theme_role(source: str) -> str:
    return "ETF 구성종목" if source == "etf" else config.DEFAULT_THEME_ROLE


# ---------------------------------------------------------------------------
# 메인 normalize
# ---------------------------------------------------------------------------
def normalize_source(
    df_raw: pd.DataFrame,
    source: str,
    crawl_date: Optional[str] = None,
    column_mapping: Optional[dict] = None,
    theme_lookup: Optional[dict] = None,
    code_lookup: Optional[dict] = None,
    logger=None,
) -> pd.DataFrame:
    """
    한 소스의 raw DataFrame을 표준 스키마로 변환한다.
    오류가 나도 가능한 행까지 처리하고 warning을 남긴다.
    """
    if logger is None:
        logger = get_logger("normalize")

    crawl_date = normalize_date_str(crawl_date)
    column_mapping = column_mapping if column_mapping is not None else load_column_mapping()
    theme_lookup = theme_lookup if theme_lookup is not None else load_theme_mapping()
    code_lookup = code_lookup if code_lookup is not None else load_stock_code_mapping()

    src_map = column_mapping.get(source, {})
    if not src_map:
        logger.info(f"   [경고] '{source}' 컬럼 매핑 정의가 없습니다. 공통 후보만으로 시도합니다.")

    # 표준 필드 -> 실제 컬럼명 탐지
    resolved_cols: Dict[str, Optional[str]] = {}
    for field in MAPPING_FIELDS:
        candidates = src_map.get(field, []) if src_map else []
        resolved_cols[field] = find_column(df_raw, candidates) if candidates else None

    # 필수 컬럼 점검
    if resolved_cols.get("theme_name") is None:
        logger.info(f"   [경고] '{source}' 필수 컬럼(theme_name) 매핑 실패. 빈 결과 반환.")
        return pd.DataFrame(columns=config.STANDARD_COLUMNS)
    if resolved_cols.get("stock_name") is None:
        logger.info(f"   [경고] '{source}' stock_name 컬럼 매핑 실패. note에 기록하며 진행.")

    now = now_iso()
    out_rows = []

    col_theme = resolved_cols["theme_name"]
    col_code = resolved_cols.get("stock_code")
    col_name = resolved_cols.get("stock_name")
    col_desc = resolved_cols.get("description")
    col_rank = resolved_cols.get("rank")
    col_weight = resolved_cols.get("weight")
    col_url = resolved_cols.get("url")

    for _, r in df_raw.iterrows():
        notes = []

        source_theme_name = "" if _is_blank(r.get(col_theme)) else str(r.get(col_theme)).strip()
        if source_theme_name == "":
            notes.append("테마명 누락")

        # 원본 보존값
        source_stock_name = "" if (col_name is None or _is_blank(r.get(col_name))) else str(r.get(col_name)).strip()
        raw_code_val = None if col_code is None else r.get(col_code)
        source_stock_code = "" if _is_blank(raw_code_val) else str(raw_code_val).strip()

        # 테마 표준화
        theme = resolve_theme(source, source_theme_name, theme_lookup)
        if theme["note"]:
            notes.append(theme["note"])

        # 종목코드 표준화
        stock_code, code_note = standardize_stock_code(raw_code_val)
        if code_note:
            notes.append(code_note)

        stock_name = source_stock_name
        market = "UNKNOWN"

        # 종목코드 보정: 코드 없고 이름 있으면 stock_code_mapping 참조
        if stock_code == "" and stock_name:
            hit = code_lookup.get(_norm_text(stock_name))
            if hit and hit.get("stock_code"):
                stock_code = hit["stock_code"]
                market = hit.get("market", "UNKNOWN")
                notes.append("stock_code_mapping 보정")
            else:
                notes.append("종목코드 확인 필요")
        elif stock_code != "":
            # 코드가 있으면 mapping에서 market 보강 시도
            hit = code_lookup.get(_norm_text(stock_name)) if stock_name else None
            if hit and hit.get("market"):
                market = hit["market"]

        if stock_name == "":
            notes.append("종목명 누락")

        # inclusion_reason
        if col_desc is not None and not _is_blank(r.get(col_desc)):
            inclusion_reason = str(r.get(col_desc)).strip()
        else:
            base_theme = source_theme_name if source_theme_name else "미상"
            inclusion_reason = f"{source} 기준 {base_theme} 테마 구성종목"

        # rank / weight / url
        source_rank = "" if (col_rank is None or _is_blank(r.get(col_rank))) else str(r.get(col_rank)).strip()
        source_weight = "" if (col_weight is None or _is_blank(r.get(col_weight))) else str(r.get(col_weight)).strip()
        url = "" if (col_url is None or _is_blank(r.get(col_url))) else str(r.get(col_url)).strip()

        out_rows.append({
            "crawl_date": crawl_date,
            "source": source,
            "source_theme_name": source_theme_name,
            "sub_theme_id":         theme["sub_theme_id"],
            "sub_theme_name_kr":    theme["sub_theme_name_kr"],
            "macro_theme_id":       theme["macro_theme_id"],
            "macro_theme_name_kr":  theme["macro_theme_name_kr"],
            "stock_code": stock_code,
            "stock_name": stock_name,
            "market": market,
            "source_stock_name": source_stock_name,
            "source_stock_code": source_stock_code,
            "theme_role": _default_theme_role(source),
            "exposure_level": config.DEFAULT_EXPOSURE_LEVEL,
            "source_weight": source_weight,
            "source_rank": source_rank,
            "inclusion_reason": inclusion_reason,
            "url": url,
            "is_active": "TRUE",
            "note": "; ".join(notes),
            "created_at": now,
            "updated_at": now,
        })

    df_out = pd.DataFrame(out_rows, columns=config.STANDARD_COLUMNS)
    n_unknown = int((df_out["sub_theme_id"] == config.UNKNOWN_SUB_ID).sum())
    n_no_code = int((df_out["stock_code"] == "").sum())
    n_macros  = df_out.loc[df_out["macro_theme_id"] != config.UNKNOWN_MACRO_ID,
                            "macro_theme_id"].nunique()
    n_subs    = df_out.loc[df_out["sub_theme_id"] != config.UNKNOWN_SUB_ID,
                            "sub_theme_id"].nunique()
    logger.info(f"   normalize 완료: source={source}, rows={len(df_out)}, "
                f"UNKNOWN={n_unknown}, 코드누락={n_no_code}, "
                f"매핑된 macro={n_macros} / sub={n_subs}")
    return df_out


def normalize_source_file(
    raw_path: Path,
    source: str,
    crawl_date: Optional[str] = None,
    logger=None,
    **kwargs,
) -> pd.DataFrame:
    """raw 파일 경로를 받아 읽고 normalize한다."""
    if logger is None:
        logger = get_logger("normalize")
    df_raw = read_table(raw_path, logger=logger)
    return normalize_source(df_raw, source, crawl_date, logger=logger, **kwargs)


if __name__ == "__main__":
    # 간단 자가 점검: stock_code 표준화
    for v in [660, "A000490", "000660", " 5670 ", "39030.0", "", None, "12345678"]:
        print(repr(v), "->", standardize_stock_code(v))
