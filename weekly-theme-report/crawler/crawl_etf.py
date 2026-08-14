# -*- coding: utf-8 -*-
"""
crawl_etf.py
============
[수동 업데이트 대상 - 분기] ETF holdings 는 자동 크롤링하지 않는다.

ETF 구성종목/비중은 분기마다 수동으로 정리한 파일(theme_list_ETF.csv 등)을
assets/ 또는 data/raw_input/ 에 두면 ingest 단계에서 raw 로 반영된다.

원본(raw) 컬럼 예시:
    keyword(ETF명/테마), short_code(구성종목코드), stock_name2(구성종목명),
    Description(ETF 풀네임), weight(ETF 내 비중)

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

SOURCE = "etf"


def crawl_etf(crawl_date=None) -> pd.DataFrame:
    """
    ETF holdings / theme mapping raw data를 크롤링한다.
    반환 컬럼은 원본 그대로 유지한다(구성종목명은 stock_name2, 비중은 weight).

    TODO(실제 크롤링):
      - 운용사/거래소 ETF PDF(구성내역) 또는 데이터 API 호출
      - ETF별 보유 종목(holding)과 비중(weight) 파싱
      - keyword(ETF/테마)/short_code/stock_name2/Description/weight DataFrame 구성
    현재: sample raw data 반환 (weight 포함)
    """
    # TODO: 실제 크롤링 로직으로 교체
    return build_sample_raw(SOURCE, crawl_date, name_col="stock_name2")


def main(crawl_date=None) -> Path:
    df = crawl_etf(crawl_date)
    path = save_raw_data(df, SOURCE, crawl_date)
    print(f"[crawl_etf] raw 저장: {path} (rows={len(df)})")
    return path


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="ETF holdings raw 크롤(현재 샘플)")
    p.add_argument("--date", default=None, help="crawl_date(YYYY-MM-DD)")
    a = p.parse_args()
    main(a.date)
