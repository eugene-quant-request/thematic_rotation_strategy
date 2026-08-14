# -*- coding: utf-8 -*-
"""
utils_date.py
=============
날짜 처리 및 날짜 기반 파일명 생성 유틸.

핵심:
- make_dated_filename(base_name, date=None, suffix="raw", ext="xlsx")
- today_str() : 오늘 날짜를 YYYY-MM-DD 로 반환
- normalize_date_str() : 다양한 입력을 YYYY-MM-DD 로 정규화
- file_mtime_date() : 파일 수정일을 YYYY-MM-DD 로 반환 (파일명에 날짜가 없을 때 사용)
- now_iso() : created_at / updated_at 용 ISO 시각 문자열
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Optional, Union

DATE_FMT = "%Y-%m-%d"


def today_str() -> str:
    """오늘 날짜를 YYYY-MM-DD 문자열로 반환한다."""
    return _dt.date.today().strftime(DATE_FMT)


def now_iso() -> str:
    """현재 시각을 ISO 형식(초 단위) 문자열로 반환한다. created_at/updated_at용."""
    return _dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")


def normalize_date_str(date: Optional[Union[str, _dt.date, _dt.datetime]] = None) -> str:
    """
    입력 날짜를 YYYY-MM-DD 문자열로 정규화한다.

    - None        -> 오늘 날짜
    - date/datetime -> 해당 날짜
    - str         -> 여러 포맷(YYYY-MM-DD, YYYYMMDD, YYYY/MM/DD 등)을 파싱

    파싱 실패 시 오늘 날짜로 폴백하고 메시지를 출력한다.
    """
    if date is None:
        return today_str()
    if isinstance(date, _dt.datetime):
        return date.strftime(DATE_FMT)
    if isinstance(date, _dt.date):
        return date.strftime(DATE_FMT)

    s = str(date).strip()
    candidate_fmts = ["%Y-%m-%d", "%Y%m%d", "%Y/%m/%d", "%Y.%m.%d", "%y-%m-%d", "%y%m%d"]
    for fmt in candidate_fmts:
        try:
            return _dt.datetime.strptime(s, fmt).strftime(DATE_FMT)
        except ValueError:
            continue
    print(f"[utils_date] 경고: 날짜 형식을 인식하지 못했습니다 -> '{s}'. 오늘 날짜로 대체합니다.")
    return today_str()


def is_valid_date_str(s: str) -> bool:
    """문자열이 YYYY-MM-DD 형식의 유효한 날짜인지 확인한다."""
    try:
        _dt.datetime.strptime(str(s).strip(), DATE_FMT)
        return True
    except (ValueError, TypeError):
        return False


def file_mtime_date(path: Union[str, Path]) -> str:
    """
    파일 수정일을 YYYY-MM-DD 로 반환한다.
    파일명에 날짜가 없는 기존 파일을 raw로 옮길 때 사용한다.
    파일이 없으면 오늘 날짜를 반환한다.
    """
    p = Path(path)
    if not p.exists():
        return today_str()
    ts = p.stat().st_mtime
    return _dt.date.fromtimestamp(ts).strftime(DATE_FMT)


def make_dated_filename(
    base_name: str,
    date: Optional[Union[str, _dt.date, _dt.datetime]] = None,
    suffix: Optional[str] = "raw",
    ext: str = "xlsx",
) -> str:
    """
    날짜가 포함된 파일명을 생성한다.

    형식: {base_name}_{YYYY-MM-DD}[_{suffix}].{ext}

    예)
        make_dated_filename("theme_list_finup", "2026-05-20", "raw", "xlsx")
            -> "theme_list_finup_2026-05-20_raw.xlsx"
        make_dated_filename("theme_finup_normalized", "2026-05-20", None, "csv")
            -> "theme_finup_normalized_2026-05-20.csv"
        make_dated_filename("theme_master_normalized", "2026-05-20", suffix=None, ext="xlsx")
            -> "theme_master_normalized_2026-05-20.xlsx"

    Parameters
    ----------
    base_name : 날짜/접미사/확장자를 제외한 기본 이름
    date      : 날짜(None이면 오늘). normalize_date_str로 정규화
    suffix    : 'raw' 등 접미사. None 또는 "" 이면 생략
    ext       : 확장자(앞의 점은 자동 처리)
    """
    date_str = normalize_date_str(date)
    ext = ext.lstrip(".")
    parts = [base_name, date_str]
    if suffix:
        parts.append(suffix)
    return "_".join(parts) + f".{ext}"


if __name__ == "__main__":
    # 간단한 자가 점검
    print("today_str       :", today_str())
    print("now_iso         :", now_iso())
    print("raw filename    :", make_dated_filename("theme_list_finup", "2026-05-20", "raw", "xlsx"))
    print("normalized csv  :", make_dated_filename("theme_finup_normalized", "2026-05-20", None, "csv"))
    print("master xlsx     :", make_dated_filename("theme_master_normalized", "2026-05-20", suffix=None, ext="xlsx"))
    print("normalize 20260520:", normalize_date_str("20260520"))
    print("is_valid 2026-05-20:", is_valid_date_str("2026-05-20"))
