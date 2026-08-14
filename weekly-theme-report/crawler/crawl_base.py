# -*- coding: utf-8 -*-
"""
crawl_base.py
=============
모든 크롤러가 공유하는 공통 인터페이스와 헬퍼.

설계 원칙:
 - 각 crawl_{source}.py 는 동일한 인터페이스를 가진다.
       crawl_{source}(crawl_date=None) -> pd.DataFrame   # 원본(raw) 컬럼 그대로
       save_raw_data(df, source, crawl_date)             # 표준 경로/파일명 저장
 - 실제 크롤링(requests/BeautifulSoup/Selenium/API)이 아직 없으므로
   현재는 sample raw data 를 생성한다. 실제 연결 지점에는 TODO 를 남긴다.
 - 반환 DataFrame 의 컬럼은 "그 소스의 원본 양식"을 모사한다.
   (예: alpha/finup/naver -> keyword, short_code, stock_name, Description
        etf -> keyword, short_code, stock_name2, Description)
   그래야 normalize 단계가 실데이터와 동일하게 처리한다.

주의: 실제 웹 크롤링은 각 사이트의 robots.txt / 이용약관 / 접근권한을
      반드시 확인한 뒤 수행해야 한다.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd

# src 모듈 import 가능하도록 경로 추가
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC = _PROJECT_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import config                                  # noqa: E402
from utils_date import normalize_date_str      # noqa: E402
from utils_io import save_raw_data as _save_raw_data, get_logger  # noqa: E402


def save_raw_data(df: pd.DataFrame, source: str, crawl_date: str) -> Path:
    """
    raw data를 data/raw/{source}/theme_list_{source}_{crawl_date}_raw.xlsx 로 저장.
    (utils_io.save_raw_data 래퍼 - 크롤러에서 동일 시그니처로 사용)
    """
    crawl_date = normalize_date_str(crawl_date)
    logger = get_logger("crawler")
    return _save_raw_data(df, source, crawl_date, logger=logger)


# ---------------------------------------------------------------------------
# 공통 샘플 시드: 표준테마 -> [(종목명, 종목코드), ...]
# 리포트의 로테이션 테마 위주. 여러 소스가 겹치도록 구성하여
# merge 단계에서 source_count/source_list 가 만들어지는지 확인 가능.
# ---------------------------------------------------------------------------
SAMPLE_THEME_STOCKS: Dict[str, List[Tuple[str, str]]] = {
    "HBM": [("SK하이닉스", "000660"), ("삼성전자", "005930"), ("한미반도체", "042700"),
            ("리노공업", "058470"), ("이오테크닉스", "039030")],
    "원전·SMR": [("두산에너빌리티", "034020"), ("한전기술", "052690"), ("비에이치아이", "083650")],
    "방산": [("한화에어로스페이스", "012450"), ("LIG넥스원", "079550"), ("현대로템", "064350")],
    "비만치료제": [("한미약품", "128940"), ("펩트론", "087010"), ("인벤티지랩", "389470")],
    "조선·해양": [("HD한국조선해양", "009540"), ("삼성중공업", "010140"), ("한화오션", "042660")],
    "2차전지 소재": [("에코프로비엠", "247540"), ("포스코퓨처엠", "003670"), ("엘앤에프", "066970")],
    "K-뷰티": [("아모레퍼시픽", "090430"), ("코스맥스", "192820"), ("실리콘투", "257720")],
}

# 소스별 테마명 변형(테마명 표준화가 동작하는지 확인용)
THEME_NAME_VARIANTS: Dict[str, Dict[str, str]] = {
    "finup": {"HBM": "고대역폭메모리", "원전·SMR": "원자력/SMR", "비만치료제": "GLP-1 비만"},
    "alpha": {"HBM": "AI 서버 메모리", "방산": "K-방산", "2차전지 소재": "양극재/음극재"},
    "fnguide": {"HBM": "HBM", "조선·해양": "조선/LNG선", "K-뷰티": "화장품"},
    "naver": {"HBM": "HBM", "비만치료제": "비만치료제", "방산": "방산"},
    "etf": {"HBM": "AI반도체", "2차전지 소재": "2차전지", "비만치료제": "비만"},
}


def build_sample_raw(source: str, crawl_date: str, name_col: str = "stock_name") -> pd.DataFrame:
    """
    한 소스의 raw 양식을 모사한 sample DataFrame 을 만든다.
    컬럼: keyword, short_code, {name_col}, Description (+ etf는 weight)
    """
    variants = THEME_NAME_VARIANTS.get(source, {})
    rows = []
    for std_theme, stocks in SAMPLE_THEME_STOCKS.items():
        kw = variants.get(std_theme, std_theme)
        for rank, (sname, scode) in enumerate(stocks, start=1):
            row = {
                "keyword": kw,
                "short_code": scode,
                name_col: sname,
                "Description": f"[SAMPLE/{source}] {kw} 관련 구성종목 (자동 생성 샘플)",
            }
            if source == "etf":
                # ETF는 비중(weight) 컬럼 보유 모사
                row["weight"] = round(20.0 - rank * 2.5, 2)
            rows.append(row)
    cols = ["keyword", "short_code", name_col, "Description"]
    if source == "etf":
        cols.append("weight")
    return pd.DataFrame(rows, columns=cols)


def crawl_and_save(source: str, crawl_date=None, crawl_fn=None) -> Path:
    """
    크롤(또는 샘플 생성) 후 raw 저장까지 한 번에 수행하는 공통 헬퍼.
    crawl_fn 이 주어지면 그것을 호출, 아니면 build_sample_raw 사용.
    """
    crawl_date = normalize_date_str(crawl_date)
    if crawl_fn is not None:
        df = crawl_fn(crawl_date)
    else:
        name_col = "stock_name2" if source == "etf" else "stock_name"
        df = build_sample_raw(source, crawl_date, name_col=name_col)
    return save_raw_data(df, source, crawl_date)
