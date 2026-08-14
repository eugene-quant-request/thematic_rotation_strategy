# -*- coding: utf-8 -*-
"""
classify_fnguide.py
===================
FnGuide '주요제품 매출분석' export(종목별 주요제품1~5 + 매출비중1~5)를
다른 소스들의 '원본 테마명(keyword) 풀'과 유사매칭하여 분류한다.

목적:
  - 주요제품군은 테마명과 정확히 같지 않으므로, 가장 비슷한 기존 테마명을 찾아
    fnguide 데이터를 "테마-종목" 형태로 변환한다.
  - 매칭 결과는 사람이 검토/수정할 수 있도록 매핑 엑셀로 저장한다.
    (테마 합치기/최종 확정은 사용자가 직접 → 자동 매칭은 '제안'일 뿐)

산출물:
  1) data/mapping/fnguide_product_theme_mapping.xlsx   (검토/수정용 제품→테마 매핑)
  2) data/raw/fnguide/theme_list_fnguide_{date}_raw.xlsx      (분류된 표준형 raw)
  3) data/raw/fnguide/theme_list_fnguide_{date}_original.xlsx (원본 export 보존)

표준형 raw 컬럼: keyword(=매칭된 기존 테마명), short_code(A+6자리),
                stock_name, Description, weight(매출비중), source_product, match_confidence
→ 이 파일은 build_theme_total / normalize 가 다른 소스와 동일하게 읽어
  최종 theme_list_total 의 FNGUIDE 컬럼에 반영된다.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                                  # noqa: E402
from utils_date import normalize_date_str, make_dated_filename, now_iso  # noqa: E402
from utils_io import read_table, find_column, get_logger, latest_file    # noqa: E402
from normalize_theme_source import load_column_mapping, standardize_stock_code  # noqa: E402

FNGUIDE_MAPPING_XLSX = config.MAPPING_DIR / "fnguide_product_theme_mapping.xlsx"
FNGUIDE_MAPPING_SHEET = "fnguide_product_theme_mapping"

# 매칭 제외 대상(테마성이 없는 일반 제품/회계 항목). 정규화 형태로 비교.
GENERIC_PRODUCTS = {
    "기타", "기타매출", "기타제품", "기타상품", "기타외", "상품", "제품", "용역",
    "용역매출", "상품매출", "제품매출", "연결조정", "내부거래제거", "내수", "수출",
    "로열티수익", "배당금수익", "임대료매출", "부산물", "반제품", "기타수익",
    "공통", "본사", "합계", "소계", "기타부문",
}

# 최종 raw 에 포함할 신뢰도(기본). 나머지(Low/None)는 매핑파일에만 남겨 사용자 검토.
DEFAULT_MIN_CONFIDENCE = {"High", "Medium"}


# ---------------------------------------------------------------------------
# 텍스트 정규화 / 보조
# ---------------------------------------------------------------------------
def _norm(s: object) -> str:
    return re.sub(r"\s+", "", str(s)).strip().lower()


def _is_ascii(s: str) -> bool:
    return bool(s) and all(ord(c) < 128 for c in s)


def _to_short_code_a(value: object) -> str:
    code, _ = standardize_stock_code(value)
    return ("A" + code) if code else ""


def _token_match(haystack: str, needle: str) -> bool:
    """ascii 짧은 키워드의 오탐 방지: 영숫자 경계에서만 매칭 인정."""
    pat = r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])"
    return re.search(pat, haystack) is not None


# ---------------------------------------------------------------------------
# 1) FnGuide export 파싱
# ---------------------------------------------------------------------------
def find_fnguide_source(crawl_date: str) -> Optional[Path]:
    """
    원본 fnguide export 파일을 찾는다.
    우선순위: 보존본(_original) -> data/raw_input -> 외부 assets.
    """
    folder = config.raw_dir_for("fnguide")
    orig = latest_file(folder, "theme_list_fnguide_*_original.xlsx")
    if orig:
        return orig
    for d in [config.RAW_INPUT_DIR, config.EXTERNAL_ASSETS_DIR]:
        cand = Path(d) / "theme_list_fnguide.xlsx"
        if cand.exists():
            return cand
        # 느슨 탐색
        hit = latest_file(d, "*fnguide*.xlsx")
        if hit:
            return hit
    return None


def _detect_header_row(path: Path) -> int:
    """Code/Name 헤더 행 인덱스를 찾는다(상단 메타데이터 스킵)."""
    probe = pd.read_excel(path, sheet_name=0, header=None, nrows=40)
    for i in range(len(probe)):
        c0 = _norm(probe.iat[i, 0]) if probe.shape[1] > 0 else ""
        c1 = _norm(probe.iat[i, 1]) if probe.shape[1] > 1 else ""
        if c0 == "code" and c1 == "name":
            return i
    return 12  # 폴백(관측된 기본값)


def parse_fnguide_export(path: Path, logger=None) -> pd.DataFrame:
    """
    원본 export를 long 포맷으로 변환:
        [short_code, stock_name, source_product, revenue_pct, slot]
    """
    if logger is None:
        logger = get_logger("fnguide")
    hdr = _detect_header_row(path)
    df = pd.read_excel(path, sheet_name=0, header=hdr)
    df = df.rename(columns={c: str(c).strip() for c in df.columns})

    code_col = find_column(df, ["Code", "code", "종목코드"])
    name_col = find_column(df, ["Name", "name", "종목명"])
    if code_col is None or name_col is None:
        raise ValueError("fnguide 파싱 실패: Code/Name 컬럼을 찾지 못했습니다.")

    prod_cols = [c for c in df.columns if str(c).startswith("주요제품") and "비중" not in str(c)]
    wt_cols = [c for c in df.columns if "비중" in str(c)]

    def _slot(colname: str) -> str:
        m = re.search(r"(\d+)\s*$", str(colname))
        return m.group(1) if m else ""

    prod_by_slot = {_slot(c): c for c in prod_cols}
    wt_by_slot = {_slot(c): c for c in wt_cols}

    rows = []
    for _, r in df.iterrows():
        code = _to_short_code_a(r.get(code_col))
        name = r.get(name_col)
        if code == "" or pd.isna(name):
            continue
        name = str(name).strip()
        for slot, pcol in prod_by_slot.items():
            prod = r.get(pcol)
            if pd.isna(prod) or str(prod).strip() == "":
                continue
            wcol = wt_by_slot.get(slot)
            pct = r.get(wcol) if wcol else None
            try:
                pct = float(pct)
            except (TypeError, ValueError):
                pct = None
            rows.append({
                "short_code": code,
                "stock_name": name,
                "source_product": str(prod).strip(),
                "revenue_pct": pct,
                "slot": slot,
            })
    long = pd.DataFrame(rows)
    logger.info(f"[fnguide] 파싱 완료: 종목={long['short_code'].nunique()}, "
                f"제품행={len(long)}, 고유제품={long['source_product'].nunique()}")
    return long


# ---------------------------------------------------------------------------
# 2) 키워드 풀 + 매처
# ---------------------------------------------------------------------------
def build_keyword_pool(crawl_date: str, logger=None) -> List[str]:
    """alpha/finup/naver/etf raw에서 원본 테마명(keyword) 풀을 만든다."""
    if logger is None:
        logger = get_logger("fnguide")
    col_map = load_column_mapping()
    pool = set()
    for s in ["alpha", "finup", "naver", "etf"]:
        folder = config.raw_dir_for(s)
        f = folder / make_dated_filename(f"theme_list_{s}", crawl_date, suffix="raw", ext="xlsx")
        if not f.exists():
            f = latest_file(folder, f"theme_list_{s}_*_raw.xlsx")
        if not f or not f.exists():
            continue
        df = read_table(f)
        kc = find_column(df, col_map.get(s, {}).get("theme_name", []))
        if kc:
            pool |= set(df[kc].dropna().astype(str).str.strip().unique())
    pool.discard("")
    logger.info(f"[fnguide] 테마명 풀 크기: {len(pool)}")
    return sorted(pool)


def _confidence_for(rule: str, core_len: int, ascii_core: bool) -> str:
    if rule == "exact":
        return "High"
    if rule == "product⊇keyword":
        # 2글자 한글/짧은 영문 부분일치는 오탐(예: '유가증권'⊃'유가') 위험 -> Low로 강등
        if ascii_core:
            return "Medium" if core_len >= 3 else "Low"
        if core_len >= 4:
            return "High"
        if core_len == 3:
            return "Medium"
        return "Low"
    # keyword⊇product
    if ascii_core:
        return "Low"
    return "Medium" if core_len >= 4 else "Low"


def match_product(product: str, pool_index: List[Tuple[str, str, bool]], topk: int = 4):
    """
    제품명 하나를 키워드 풀에 매칭. (keyword, score, rule, confidence) 리스트(점수순) 반환.
    pool_index: [(keyword, kn(normalized), is_ascii), ...]
    """
    pn = _norm(product)
    if len(pn) < 2 or pn in GENERIC_PRODUCTS:
        return []
    out = []
    for K, kn, kn_ascii in pool_index:
        if not kn:
            continue
        rule = None
        core_len = 0
        ascii_core = False
        if kn == pn:
            rule, core_len, ascii_core, score = "exact", len(kn), kn_ascii, 100
        elif kn in pn:
            if kn_ascii and len(kn) < 3:
                if not _token_match(pn, kn):
                    continue
            elif kn_ascii:
                if not _token_match(pn, kn):
                    continue
            rule, core_len, ascii_core = "product⊇keyword", len(kn), kn_ascii
            score = 60 + min(core_len, 14) * 2
        elif pn in kn and len(pn) >= 2:
            rule, core_len, ascii_core = "keyword⊇product", len(pn), _is_ascii(pn)
            score = 44 + min(core_len, 14) * 2
        else:
            continue
        conf = _confidence_for(rule, core_len, ascii_core)
        out.append((K, score, rule, conf))
    out.sort(key=lambda x: (-x[1], -len(_norm(x[0]))))
    return out[:topk]


# ---------------------------------------------------------------------------
# 3) 매핑 테이블 생성(+ 기존 사용자 편집 보존)
# ---------------------------------------------------------------------------
MAPPING_COLUMNS = [
    "source_product", "matched_keyword", "match_confidence", "match_rule",
    "match_score", "alt_keywords", "n_stocks", "note", "updated_at",
]


def load_existing_mapping() -> pd.DataFrame:
    if not FNGUIDE_MAPPING_XLSX.exists():
        return pd.DataFrame(columns=MAPPING_COLUMNS)
    try:
        return pd.read_excel(FNGUIDE_MAPPING_XLSX, sheet_name=FNGUIDE_MAPPING_SHEET)
    except Exception:
        try:
            return pd.read_excel(FNGUIDE_MAPPING_XLSX)
        except Exception:
            return pd.DataFrame(columns=MAPPING_COLUMNS)


def build_mapping(long: pd.DataFrame, pool: List[str], reuse_existing: bool = True,
                  logger=None) -> pd.DataFrame:
    """
    고유 제품군마다 최적 테마 후보를 계산해 매핑 테이블을 만든다.
    reuse_existing=True 이면 기존 매핑파일의 사용자 편집(matched_keyword 등)을 보존하고
    신규 제품만 자동 제안한다.
    """
    if logger is None:
        logger = get_logger("fnguide")

    pool_index = [(K, _norm(K), _is_ascii(_norm(K))) for K in pool if len(_norm(K)) >= 2]

    counts = long.groupby("source_product")["short_code"].nunique().to_dict()
    products = sorted(counts.keys())

    existing = load_existing_mapping() if reuse_existing else pd.DataFrame(columns=MAPPING_COLUMNS)
    existing_map = {}
    if not existing.empty and "source_product" in existing.columns:
        for _, r in existing.iterrows():
            existing_map[str(r["source_product"])] = r

    now = now_iso()
    rows = []
    auto_n = 0
    for p in products:
        if p in existing_map:
            er = existing_map[p]
            rows.append({
                "source_product": p,
                "matched_keyword": ("" if pd.isna(er.get("matched_keyword")) else str(er.get("matched_keyword")).strip()),
                "match_confidence": er.get("match_confidence", ""),
                "match_rule": er.get("match_rule", ""),
                "match_score": er.get("match_score", ""),
                "alt_keywords": er.get("alt_keywords", ""),
                "n_stocks": counts.get(p, 0),
                "note": er.get("note", "사용자 편집 보존"),
                "updated_at": er.get("updated_at", now),
            })
            continue
        cands = match_product(p, pool_index)
        auto_n += 1
        if cands:
            best = cands[0]
            rows.append({
                "source_product": p,
                "matched_keyword": best[0],
                "match_confidence": best[3],
                "match_rule": best[2],
                "match_score": best[1],
                "alt_keywords": " | ".join(c[0] for c in cands[1:]),
                "n_stocks": counts.get(p, 0),
                "note": "auto",
                "updated_at": now,
            })
        else:
            rows.append({
                "source_product": p, "matched_keyword": "", "match_confidence": "None",
                "match_rule": "", "match_score": "", "alt_keywords": "",
                "n_stocks": counts.get(p, 0), "note": "매칭 없음(검토 필요)", "updated_at": now,
            })

    mapping = pd.DataFrame(rows, columns=MAPPING_COLUMNS)
    # 매칭된 제품을 위로(검토 우선), 그 안에서 종목수 많은 순
    conf_rank = {"High": 0, "Medium": 1, "Low": 2, "None": 3, "": 3}
    mapping["_r"] = mapping["match_confidence"].map(lambda x: conf_rank.get(str(x), 3))
    mapping = mapping.sort_values(["_r", "n_stocks"], ascending=[True, False]).drop(columns="_r").reset_index(drop=True)
    logger.info(f"[fnguide] 매핑 생성: 제품 {len(mapping)}개 (신규 자동제안 {auto_n}개, 기존 보존 {len(mapping)-auto_n}개)")
    return mapping


def save_mapping(mapping: pd.DataFrame, logger=None) -> Path:
    config.MAPPING_DIR.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(FNGUIDE_MAPPING_XLSX, engine="openpyxl") as w:
        mapping.to_excel(w, sheet_name=FNGUIDE_MAPPING_SHEET, index=False)
    if logger:
        logger.info(f"[fnguide] 매핑 파일 저장: {FNGUIDE_MAPPING_XLSX}")
    return FNGUIDE_MAPPING_XLSX


# ---------------------------------------------------------------------------
# 4) 분류 적용 -> 표준형 raw 생성
# ---------------------------------------------------------------------------
def apply_mapping(long: pd.DataFrame, mapping: pd.DataFrame,
                  min_confidence=DEFAULT_MIN_CONFIDENCE, logger=None) -> pd.DataFrame:
    """
    매핑을 적용해 fnguide 표준형 raw(테마-종목)로 변환한다.
    min_confidence 에 드는 매칭만 포함한다.
    """
    if logger is None:
        logger = get_logger("fnguide")
    mp = mapping[mapping["matched_keyword"].astype(str).str.strip() != ""].copy()
    if min_confidence:
        mp = mp[mp["match_confidence"].isin(min_confidence)]
    key2kw = dict(zip(mp["source_product"].astype(str), mp["matched_keyword"].astype(str)))
    key2conf = dict(zip(mp["source_product"].astype(str), mp["match_confidence"].astype(str)))

    rows = []
    for _, r in long.iterrows():
        prod = str(r["source_product"])
        kw = key2kw.get(prod)
        if not kw:
            continue
        pct = r.get("revenue_pct")
        pct_txt = f" (매출비중 {pct}%)" if pct is not None and not pd.isna(pct) else ""
        rows.append({
            "keyword": kw,
            "short_code": r["short_code"],
            "stock_name": r["stock_name"],
            "Description": f"[FNGUIDE] {prod}{pct_txt}",
            "weight": "" if (pct is None or pd.isna(pct)) else pct,
            "source_product": prod,
            "match_confidence": key2conf.get(prod, ""),
        })
    out = pd.DataFrame(rows, columns=["keyword", "short_code", "stock_name", "Description",
                                      "weight", "source_product", "match_confidence"])
    # 같은 (keyword, short_code) 중복 시 매출비중 큰 행 우선 보존
    if not out.empty:
        out["_w"] = pd.to_numeric(out["weight"], errors="coerce").fillna(-1)
        out = out.sort_values("_w", ascending=False).drop_duplicates(
            subset=["keyword", "short_code"], keep="first").drop(columns="_w")
        out = out.sort_values(["keyword", "short_code"]).reset_index(drop=True)
    logger.info(f"[fnguide] 분류 적용: 테마-종목 행 {len(out)} "
                f"(테마 {out['keyword'].nunique() if not out.empty else 0}개, "
                f"종목 {out['short_code'].nunique() if not out.empty else 0}개)")
    return out


# ---------------------------------------------------------------------------
# 통합 엔트리
# ---------------------------------------------------------------------------
def classify_fnguide(crawl_date: Optional[str] = None,
                     reuse_existing_mapping: bool = True,
                     min_confidence=DEFAULT_MIN_CONFIDENCE,
                     logger=None) -> dict:
    """
    fnguide export -> 분류 -> 매핑파일/표준형 raw/원본 보존 저장.
    """
    if logger is None:
        logger = get_logger("fnguide")
    crawl_date = normalize_date_str(crawl_date)
    config.ensure_dirs()

    src = find_fnguide_source(crawl_date)
    if src is None:
        logger.info("[fnguide] 원본 export 파일을 찾지 못했습니다 (theme_list_fnguide.xlsx). 건너뜀.")
        return {"status": "no_source"}

    logger.info(f"[fnguide] 원본 사용: {src}")
    folder = config.raw_dir_for("fnguide")
    folder.mkdir(parents=True, exist_ok=True)

    # 원본 보존본 저장(_original)
    orig_dest = folder / make_dated_filename("theme_list_fnguide", crawl_date, suffix="original", ext="xlsx")
    try:
        if Path(src).resolve() != orig_dest.resolve():
            shutil.copy(src, orig_dest)
            logger.info(f"[fnguide] 원본 보존: {orig_dest.name}")
    except Exception as e:
        logger.info(f"[fnguide] 원본 보존 실패(무시): {e}")

    # 파싱 -> 풀 -> 매핑 -> 적용
    long = parse_fnguide_export(src, logger=logger)
    pool = build_keyword_pool(crawl_date, logger=logger)
    mapping = build_mapping(long, pool, reuse_existing=reuse_existing_mapping, logger=logger)
    save_mapping(mapping, logger=logger)
    classified = apply_mapping(long, mapping, min_confidence=min_confidence, logger=logger)

    # 표준형 raw 저장(다른 소스와 동일 인터페이스)
    raw_path = folder / make_dated_filename("theme_list_fnguide", crawl_date, suffix="raw", ext="xlsx")
    classified.to_excel(raw_path, index=False, engine="openpyxl")
    logger.info(f"[fnguide] 분류 raw 저장: {raw_path.name} (rows={len(classified)})")

    # 매칭 요약
    n_matched = int((mapping["matched_keyword"].astype(str).str.strip() != "").sum())
    summary = {
        "status": "ok",
        "crawl_date": crawl_date,
        "n_products": len(mapping),
        "n_products_matched": n_matched,
        "n_classified_rows": len(classified),
        "mapping_path": FNGUIDE_MAPPING_XLSX,
        "raw_path": raw_path,
        "original_path": orig_dest,
    }
    return summary


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="FnGuide 주요제품 -> 유사 테마 분류")
    p.add_argument("--date", default=None, help="기준일(YYYY-MM-DD). 없으면 오늘")
    p.add_argument("--refresh-mapping", action="store_true",
                   help="기존 매핑파일 무시하고 전부 자동 재제안(사용자 편집 덮어씀 주의)")
    p.add_argument("--min-confidence", nargs="*", default=None,
                   help="raw 포함 신뢰도(기본 High Medium). 예: High Medium Low")
    args = p.parse_args()

    log = get_logger("fnguide")
    minc = set(args.min_confidence) if args.min_confidence else DEFAULT_MIN_CONFIDENCE
    res = classify_fnguide(crawl_date=args.date,
                           reuse_existing_mapping=not args.refresh_mapping,
                           min_confidence=minc, logger=log)
    print("\n=== fnguide 분류 결과 ===")
    for k, v in res.items():
        print(f"  {k}: {v}")
