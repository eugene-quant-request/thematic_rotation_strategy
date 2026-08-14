# -*- coding: utf-8 -*-
"""
utils_io.py
===========
파일 입출력 / 인코딩 자동탐지 / 로깅 / 컬럼 매칭 유틸.

- read_table()   : .xlsx/.xls/.csv/.pkl 자동 인식 + CSV 인코딩 자동탐지
- write_table()  : 확장자에 따라 csv/xlsx 저장 (한글 깨짐 방지 utf-8-sig)
- save_raw_data(): raw data를 표준 파일명으로 data/raw/{source}/ 에 저장
- load_yaml()    : YAML 로드
- find_column()  : 후보 리스트 중 실제 존재하는 컬럼을 찾아 반환
- get_logger()   : output/logs 에 파일+콘솔 로그 기록
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Union

import pandas as pd

# src 디렉터리를 path에 추가 (스크립트 직접 실행 시 안전하게 import)
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import config  # noqa: E402

try:
    import yaml  # PyYAML
except ImportError:  # pragma: no cover
    yaml = None


# ---------------------------------------------------------------------------
# 로깅
# ---------------------------------------------------------------------------
def get_logger(name: str = "theme_master", logfile: Optional[Union[str, Path]] = None) -> logging.Logger:
    """
    콘솔 + 파일(output/logs) 동시 출력 로거를 반환한다.
    동일 name 재호출 시 핸들러 중복을 방지한다.
    """
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")

    # 콘솔 핸들러
    ch = logging.StreamHandler(stream=sys.stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    # 파일 핸들러
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    if logfile is None:
        logfile = config.LOG_DIR / f"{name}.log"
    fh = logging.FileHandler(logfile, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    return logger


# ---------------------------------------------------------------------------
# YAML
# ---------------------------------------------------------------------------
def load_yaml(path: Union[str, Path]) -> dict:
    """YAML 파일을 dict로 로드한다. PyYAML 미설치/파일 없음 시 친절히 안내."""
    if yaml is None:
        raise ImportError("PyYAML이 설치되어 있지 않습니다. 'python -m pip install pyyaml' 실행 필요.")
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"매핑 YAML 파일을 찾을 수 없습니다: {p}")
    with open(p, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# ---------------------------------------------------------------------------
# 테이블 읽기 (확장자 + 인코딩 자동탐지)
# ---------------------------------------------------------------------------
def read_table(path: Union[str, Path], logger: Optional[logging.Logger] = None) -> pd.DataFrame:
    """
    파일 확장자를 보고 적절한 reader로 DataFrame을 읽는다.
    - .xlsx/.xls : pandas.read_excel
    - .csv       : config.ENCODING_CANDIDATES 순서로 인코딩 자동탐지
    - .pkl       : pandas.read_pickle
    실패 시 명확한 한국어 예외를 던진다.
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"파일을 찾을 수 없습니다: {p}")

    ext = p.suffix.lower()
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(p)

    if ext == ".pkl":
        obj = pd.read_pickle(p)
        if isinstance(obj, pd.DataFrame):
            return obj
        return pd.DataFrame(obj)

    if ext == ".csv":
        last_err: Optional[Exception] = None
        for enc in config.ENCODING_CANDIDATES:
            try:
                df = pd.read_csv(p, encoding=enc)
                if logger:
                    logger.info(f"   CSV 인코딩 자동탐지 성공: {p.name} (encoding={enc})")
                return df
            except (UnicodeDecodeError, UnicodeError) as e:
                last_err = e
                continue
            except Exception as e:  # 파싱 오류 등은 인코딩과 무관할 수 있음 -> 다음 후보 시도
                last_err = e
                continue
        raise ValueError(f"CSV 인코딩 자동탐지 실패: {p.name} (마지막 오류: {last_err})")

    raise ValueError(f"지원하지 않는 확장자입니다: {ext} ({p.name})")


# ---------------------------------------------------------------------------
# 테이블 쓰기
# ---------------------------------------------------------------------------
def write_table(df: pd.DataFrame, path: Union[str, Path]) -> Path:
    """
    확장자에 따라 DataFrame을 저장한다.
    - .xlsx : openpyxl 엔진
    - .csv  : utf-8-sig (Excel 한글 깨짐 방지)
    부모 폴더가 없으면 생성한다.
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ext = p.suffix.lower()
    if ext == ".xlsx":
        df.to_excel(p, index=False, engine="openpyxl")
    elif ext == ".csv":
        df.to_csv(p, index=False, encoding="utf-8-sig")
    else:
        raise ValueError(f"지원하지 않는 저장 확장자입니다: {ext}")
    return p


def write_excel_sheets(sheets: dict, path: Union[str, Path]) -> Path:
    """
    {시트명: DataFrame} dict를 받아 하나의 xlsx로 저장한다(검증 리포트 등).
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(p, engine="openpyxl") as writer:
        for sheet_name, sdf in sheets.items():
            safe_name = str(sheet_name)[:31]  # 엑셀 시트명 31자 제한
            if not isinstance(sdf, pd.DataFrame):
                sdf = pd.DataFrame(sdf)
            sdf.to_excel(writer, sheet_name=safe_name, index=False)
    return p


# ---------------------------------------------------------------------------
# raw data 저장
# ---------------------------------------------------------------------------
def save_raw_data(df: pd.DataFrame, source: str, crawl_date: str,
                  logger: Optional[logging.Logger] = None) -> Path:
    """
    raw data를 표준 경로/파일명으로 저장한다.
        data/raw/{source}/theme_list_{source}_{crawl_date}_raw.xlsx
    원본 컬럼은 그대로 보존한다(표준화 X).
    """
    from utils_date import make_dated_filename  # 지연 import (순환 방지)

    out_dir = config.raw_dir_for(source)
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = make_dated_filename(f"theme_list_{source}", crawl_date, suffix="raw", ext=config.RAW_OUTPUT_EXT)
    out_path = out_dir / fname
    df.to_excel(out_path, index=False, engine="openpyxl")
    if logger:
        logger.info(f"   raw 저장: {out_path.relative_to(config.PROJECT_ROOT)} (rows={len(df)})")
    return out_path


# ---------------------------------------------------------------------------
# 컬럼 매칭
# ---------------------------------------------------------------------------
def _norm_colname(name: object) -> str:
    """컬럼명을 비교용으로 정규화: 소문자 + 공백 제거."""
    return str(name).strip().lower().replace(" ", "")


def find_column(df: pd.DataFrame, candidates: Iterable[str]) -> Optional[str]:
    """
    후보 컬럼명 리스트 중에서 df에 실제 존재하는 첫 컬럼명을 반환한다.
    대소문자/공백 무시 매칭. 없으면 None.
    """
    norm_map = {_norm_colname(c): c for c in df.columns}
    for cand in candidates:
        key = _norm_colname(cand)
        if key in norm_map:
            return norm_map[key]
    return None


def latest_file(folder: Union[str, Path], pattern: str) -> Optional[Path]:
    """
    folder 안에서 glob pattern에 맞는 가장 최근(수정일 기준) 파일을 반환한다.
    없으면 None.
    """
    folder = Path(folder)
    if not folder.exists():
        return None
    files = sorted(folder.glob(pattern), key=lambda x: x.stat().st_mtime, reverse=True)
    return files[0] if files else None


if __name__ == "__main__":
    log = get_logger("utils_io_test")
    log.info("utils_io 자가 점검 시작")
    log.info(f"PROJECT_ROOT = {config.PROJECT_ROOT}")
    log.info(f"인코딩 후보 = {config.ENCODING_CANDIDATES}")
