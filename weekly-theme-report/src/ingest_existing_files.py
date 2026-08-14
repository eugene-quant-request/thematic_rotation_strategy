# -*- coding: utf-8 -*-
"""
ingest_existing_files.py
========================
section 13. 기존(legacy) 파일 처리

기존에 정리해 둔 소스별 파일들(theme_list_alpha, theme_list_ETF, theme_list_finup,
theme_list_naver, theme_list_total, all_portfolio_df ...)을 자동 탐색하여
표준 raw 파일명으로 data/raw/{source}/ 에 저장한다.

처리 규칙:
 1. 탐색 경로: data/raw_input, 프로젝트 루트, 외부 assets 폴더(config.EXTERNAL_ASSETS_DIR)
 2. 파일명으로 source 추정(config.LEGACY_FILENAME_SOURCE_RULES)
 3. 확장자(.xlsx/.xls/.csv/.pkl) 자동 인식 + 인코딩 자동탐지(read_table)
 4. raw DataFrame 으로 로드(원본 컬럼 보존)
 5. 표준 raw 파일명으로 저장
        data/raw/{source}/theme_list_{source}_{YYYY-MM-DD}_raw.xlsx
 6. 날짜: --date 가 주어지면 그 날짜, 아니면 (use_mtime=True면 파일수정일, 아니면 오늘)
 7. 처리 결과를 로그로 남김
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

import pandas as pd

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config                                   # noqa: E402
from utils_date import normalize_date_str, file_mtime_date  # noqa: E402
from utils_io import read_table, save_raw_data, get_logger  # noqa: E402


def guess_source_from_filename(path: Path) -> Optional[str]:
    """파일명(소문자, 확장자 제외)으로 source 키를 추정한다. 매칭 없으면 None."""
    stem = path.stem.lower()
    for keyword, source in config.LEGACY_FILENAME_SOURCE_RULES:
        if keyword in stem:
            return source
    return None


def discover_legacy_files(search_dirs: Optional[List[Path]] = None) -> List[Path]:
    """
    탐색 경로에서 지원 확장자를 가진 파일을 수집한다.
    이미 표준 raw 폴더(data/raw)에 저장된 파일은 제외한다(중복 방지).
    """
    if search_dirs is None:
        search_dirs = [config.RAW_INPUT_DIR, config.PROJECT_ROOT, config.EXTERNAL_ASSETS_DIR]

    found: List[Path] = []
    seen = set()
    for d in search_dirs:
        d = Path(d)
        if not d.exists():
            continue
        for ext in config.SUPPORTED_INPUT_EXTS:
            for p in d.glob(f"*{ext}"):
                # Excel 임시 잠금파일(~$...) 및 숨김 임시파일 제외
                if p.name.startswith("~$") or p.name.startswith("."):
                    continue
                # data/raw 하위(이미 표준화된 raw)는 제외
                try:
                    if config.RAW_DIR in p.resolve().parents:
                        continue
                except Exception:
                    pass
                rp = p.resolve()
                if rp in seen:
                    continue
                seen.add(rp)
                found.append(p)
    return found


def ingest_existing_files(
    date: Optional[str] = None,
    use_mtime: bool = False,
    search_dirs: Optional[List[Path]] = None,
    logger=None,
) -> pd.DataFrame:
    """
    기존 파일을 탐색해 source별 raw 폴더로 정리 저장한다.

    Parameters
    ----------
    date      : 저장 파일명에 붙일 날짜. None이면 use_mtime/오늘 규칙 적용.
    use_mtime : date가 None일 때 파일 수정일을 사용할지 여부(False면 오늘 날짜).
    search_dirs : 탐색 경로 목록(기본: raw_input, 루트, 외부 assets)

    Returns
    -------
    처리 결과 요약 DataFrame
        [source_file, guessed_source, status, rows, saved_path, note]
    """
    if logger is None:
        logger = get_logger("ingest")

    config.ensure_dirs()
    files = discover_legacy_files(search_dirs)

    logger.info(f"[ingest] 기존 파일 탐색 결과: {len(files)}건")
    results = []

    for p in files:
        source = guess_source_from_filename(p)
        rec = {
            "source_file": str(p),
            "guessed_source": source or "",
            "status": "",
            "rows": 0,
            "saved_path": "",
            "note": "",
        }

        if source is None:
            rec["status"] = "skipped"
            rec["note"] = "source 추정 실패(파일명 규칙 미일치)"
            logger.info(f"   - 건너뜀(소스 미추정): {p.name}")
            results.append(rec)
            continue

        if source in config.SPECIAL_INGEST_SOURCES:
            rec["status"] = "skipped"
            rec["note"] = f"{source}는 전용 처리기(classify_{source}.py)에서 별도 분류"
            logger.info(f"   - 건너뜀(전용 처리기 사용): {p.name} -> {source}")
            results.append(rec)
            continue

        # 날짜 결정
        if date is not None:
            crawl_date = normalize_date_str(date)
        elif use_mtime:
            crawl_date = file_mtime_date(p)
        else:
            crawl_date = normalize_date_str(None)

        # 로드
        try:
            df = read_table(p, logger=logger)
        except Exception as e:
            rec["status"] = "error"
            rec["note"] = f"읽기 실패: {e}"
            logger.info(f"   - 읽기 실패: {p.name} -> {e}")
            results.append(rec)
            continue

        if df is None or df.empty:
            rec["status"] = "empty"
            rec["note"] = "빈 파일"
            logger.info(f"   - 빈 파일: {p.name}")
            results.append(rec)
            continue

        # 저장 (표준 소스만 raw로 저장 대상; 비표준(legacy_total 등)도 보존 차원에서 저장)
        try:
            saved = save_raw_data(df, source, crawl_date, logger=logger)
            rec["status"] = "ok"
            rec["rows"] = len(df)
            rec["saved_path"] = str(saved.relative_to(config.PROJECT_ROOT))
            if source in config.NON_STANDARD_SOURCES:
                rec["note"] = "비표준 소스(normalize 대상 아님, 보존용 저장)"
        except Exception as e:
            rec["status"] = "error"
            rec["note"] = f"저장 실패: {e}"
            logger.info(f"   - 저장 실패: {p.name} -> {e}")

        results.append(rec)

    summary = pd.DataFrame(results, columns=[
        "source_file", "guessed_source", "status", "rows", "saved_path", "note"
    ])
    ok = (summary["status"] == "ok").sum()
    logger.info(f"[ingest] 완료: 성공 {ok}건 / 전체 {len(summary)}건")
    return summary


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="기존 파일을 source별 raw 폴더로 정리")
    parser.add_argument("--date", default=None, help="저장 파일명 날짜(YYYY-MM-DD). 없으면 오늘")
    parser.add_argument("--use-mtime", action="store_true", help="date 미지정 시 파일 수정일 사용")
    args = parser.parse_args()

    log = get_logger("ingest")
    res = ingest_existing_files(date=args.date, use_mtime=args.use_mtime, logger=log)
    print("\n=== 처리 결과 ===")
    with pd.option_context("display.max_colwidth", 60, "display.width", 200):
        print(res.to_string(index=False))
