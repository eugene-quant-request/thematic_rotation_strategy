# -*- coding: utf-8 -*-
"""
crawl_fnguide.py
================
[수동 업데이트 대상 - 분기] FnGuide 는 자동 크롤링하지 않는다.

실제 FnGuide 데이터는 '주요제품 매출분석' export(theme_list_fnguide.xlsx)를
분기마다 수동으로 내려받아 assets/ 또는 data/raw_input/ 에 두면,
classify_fnguide.py 가 주요제품군 -> 유사 테마로 분류해 raw 를 생성한다.

이 파일은 테스트용 sample 생성기만 남겨둔다(파이프라인 정규 흐름에서는 사용 안 함).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from crawl_base import build_sample_raw, save_raw_data  # noqa: E402

SOURCE = "fnguide"


def crawl_fnguide(crawl_date=None) -> pd.DataFrame:
    """
    FnGuide 테마/업종-종목 raw data를 크롤링한다.
    반환 컬럼은 원본 그대로 유지한다.

    TODO(실제 크롤링):
      - FnGuide(WiseReport/Company Guide) 페이지 또는 데이터 제공 채널 접근
      - 업종/테마(keyword)별 구성종목 파싱
      - keyword/short_code/stock_name/Description DataFrame 구성
      - 접근권한/라이선스 확인 필수
    현재: sample raw data 반환
    """
    # TODO: 실제 크롤링 로직으로 교체
    return build_sample_raw(SOURCE, crawl_date, name_col="stock_name")


def main(crawl_date=None) -> Path:
    df = crawl_fnguide(crawl_date)
    path = save_raw_data(df, SOURCE, crawl_date)
    print(f"[crawl_fnguide] raw 저장: {path} (rows={len(df)})")
    return path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="FnGuide 테마 raw 크롤(현재 샘플)")
    p.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    a = p.parse_args()
    main(a.date)
