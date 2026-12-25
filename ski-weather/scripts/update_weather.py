#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
스키장 일정 기상 대시보드 - 데이터 갱신 스크립트 (schema v2)

- Open-Meteo Ensemble API: ECMWF IFS 025(51개 앙상블) · GFS(31개 앙상블) 일별 예보
  -> 웰리힐리 베이스(37.486, 128.248) / 웰리힐리 정상(37.480, 128.244) / 하이원 베이스(37.206, 128.836) / 하이원 정상(37.185, 128.836)
- Open-Meteo Forecast API: 12/27~30 구간 시간별 기온·풍속·돌풍·강수·적설 (ECMWF, GFS)
- 일정 탭: 첫 번째 dec-welli(12/27~30 웰리힐리파크 스위트B, 베이스 573m · 정상 896m) · 두 번째 jan-high1(1/10~13 하이원 힐콘도)
- 최근 10년(2016~2025) 1/10~13 실측 기후 통계(ERA5)는 아래 상수에 고정 보관
- `apple_weather` 블록은 건드리지 않고 기존 data/weather.json 값을 그대로 보존
- 표준 라이브러리만 사용 · GitHub Actions(6시간마다)에서 실행

실행:  python3 scripts/update_weather.py
"""
from __future__ import annotations

import json
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "weather.json"

KST = timezone(timedelta(hours=9))
USER_AGENT = "ski-weather-dashboard/2.0 (+https://guyster323.github.io/ski-weather/)"

ENSEMBLE_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

ENSEMBLE_VARS = [
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "snowfall_sum",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
]
HOURLY_VARS = [
    "temperature_2m",
    "wind_speed_10m",
    "wind_gusts_10m",
    "precipitation",
    "snowfall",
]

LOCATIONS = {
    # 12/27~30 웰리힐리파크 탭 (베이스는 브리프 좌표, 정상은 술이봉 정상광장 좌표 · 공식 해발 베이스 573m / 정상 896m)
    "welli_base": {"label": "웰리힐리 베이스", "short": "베이스", "resort": "웰리힐리", "lat": 37.486, "lon": 128.248, "elevation_m": 573},
    "welli_peak": {"label": "웰리힐리 정상", "short": "정상", "resort": "웰리힐리", "lat": 37.480, "lon": 128.244, "elevation_m": 896},
    "high1_base": {"label": "하이원 베이스", "short": "베이스", "resort": "하이원", "lat": 37.206, "lon": 128.836, "elevation_m": 793},
    "high1_peak": {"label": "하이원 정상", "short": "정상", "resort": "하이원", "lat": 37.185, "lon": 128.836, "elevation_m": 1132},
}

# ---- 🏂 X6+ 시즌권 6개 스키장 주간(09:00~17:00 KST) 비교 ----
# 26/27 NOL X6+ 시즌권 참여 6곳 (좌표는 브리프 기준)
X6_ORDER = ["high1", "yongpyong", "welli", "alpensia", "elysian", "jisan"]
X6_RESORTS = {
    "high1":     {"name": "하이원리조트",         "short": "하이원",        "region": "강원 정선", "lat": 37.206, "lon": 128.836},
    "yongpyong": {"name": "모나용평",             "short": "모나용평",      "region": "강원 평창", "lat": 37.643, "lon": 128.680},
    "welli":     {"name": "웰리힐리파크",         "short": "웰리힐리",      "region": "강원 횡성", "lat": 37.486, "lon": 128.248},
    "alpensia":  {"name": "알펜시아 리조트",      "short": "알펜시아",      "region": "강원 평창", "lat": 37.653, "lon": 128.672},
    "elysian":   {"name": "엘리시안 강촌",        "short": "엘리시안 강촌", "region": "강원 춘천", "lat": 37.817, "lon": 127.587},
    "jisan":     {"name": "지산 포레스트 리조트", "short": "지산",          "region": "경기 이천", "lat": 37.216, "lon": 127.345},
}
X6_HOUR_START, X6_HOUR_END = 9, 17   # 타는 시간 09:00~17:00 KST (양 끝 포함)
X6_HOURLY_VARS = [
    "temperature_2m",
    "apparent_temperature",
    "wind_speed_10m",
    "wind_gusts_10m",
    "precipitation",
    "snowfall",
    "rain",
    "weather_code",
    "cloud_cover",
]
X6_MODELS = [("ecmwf_ifs025", "ecmwf"), ("gfs_seamless", "gfs")]

# 종합 스키 적합도 신호등 기준 (09~17시 구간, ECMWF·GFS 중 나쁜 쪽 적용)
X6_DANGER_FEELS_C = -22.0   # 체감 -22°C 이하
X6_DANGER_GUST_MS = 20.0    # 돌풍 20 m/s 이상
X6_CAUTION_TMIN_C = -15.0   # 최저기온 -15°C 이하
X6_CAUTION_FEELS_C = -18.0  # 체감 -18°C 이하
X6_CAUTION_GUST_MS = 15.0   # 돌풍 15 m/s 이상 (운휴 변수)
X6_CAUTION_TMAX_C = 3.0     # 영상 3°C 이상
X6_CAUTION_PRECIP_MM = 1.0  # 09~17시 누적 강수 1mm 이상
X6_CAUTION_RAIN_MM = 0.5    # 09~17시 누적 비 0.5mm 이상

X6_WC_LABEL = {
    0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개",
    51: "이슬비", 53: "이슬비", 55: "이슬비", 56: "어는 이슬비", 57: "어는 이슬비",
    61: "비", 63: "비", 65: "강한 비", 66: "어는 비", 67: "어는 비",
    71: "눈", 73: "눈", 75: "많은 눈", 77: "눈발", 80: "소나기", 81: "소나기", 82: "강한 소나기",
    85: "소낙눈", 86: "소낙눈", 95: "뇌우", 96: "뇌우", 99: "뇌우",
}
X6_WC_PRIORITY = [99, 96, 95, 75, 86, 85, 82, 81, 80, 67, 66, 65, 63, 61, 57, 56, 55, 53, 51, 77, 73, 71, 48, 45, 3, 2, 1, 0]

# 숙소 최저가 (2026-12-20 KST 조회) — weather.json 의 x6_compare.lodging 에 보존된다.
# 개인정보·예약 계정 정보 없음. 가격은 OTA(NOL) 표시 총액(3박, 성인 4인, 세금·봉사료 포함 표시가).
X6_LODGING_DEFAULT = {
    "as_of_kst": "2026-12-20T12:10:00+09:00",
    "checkin": "2026-12-27",
    "checkout": "2026-12-30",
    "nights": 3,
    "guests": 4,
    "basis": "스키장 내(직영) 리조트·콘도·호텔 · 성인 4인 · 3박 · 세금·봉사료 포함 표시 총액 · 즉시 예매 가능한 곳 중 최저가 순 상위 3개 스키장만 가격 표시",
    "source_note": "NOL(야놀자) 2026-12-20 오전 조회(성인 4인, 12/27~30) + 지산리조트 공식 객실예약 달력 · 회원가/쿠폰할인 표시가 기준(비로그인 시 소액 차이 가능)",
    "top_n": 3,
    "ranked": [
        {
            "resort_key": "welli", "resort": "웰리힐리파크", "rank": 1, "status": "available", "show_price": True,
            "property": "리조트 웰리힐리파크", "room": "스탠다드 B (기준 3인 / 최대 5인)", "product": "룸온리",
            "price_total": 443580, "price_total_label": "443,580원",
            "price_sub": "객실 413,580원 + 추가 3만",
            "price_breakdown": "객실 413,580원 + 4인 추가요금 3박 30,000원(현장결제, 1인 1박 10,000원)",
            "per_night": 147860, "per_night_label": "147,860원",
            "cancel": "무료취소 12/21(월) 00:00 전까지",
            "source": "NOL(야놀자)", "url": "https://nol.yanolja.com/stay/domestic/3016118",
            "note": "표시가 413,580원 · 2개 남음 · 기준 5인 패밀리 룸온리 528,840원(1박 176,280원)도 선택 가능",
        },
        {
            "resort_key": "elysian", "resort": "엘리시안 강촌", "rank": 2, "status": "available", "show_price": True,
            "property": "엘리시안 강촌 (리조트 내 콘도)", "room": "패밀리형 (기준 4인 / 최대 6인)", "product": "라스트찬스★",
            "price_total": 749500, "price_total_label": "749,500원",
            "price_sub": "정상가 150만 → 50%",
            "price_breakdown": "정상가 1,500,000원 → 50% · 1박 평균 249,833원",
            "per_night": 249833, "per_night_label": "249,833원",
            "cancel": "무료취소 12/21(월) 00:00 전까지",
            "source": "NOL(야놀자)", "url": "https://nol.yanolja.com/stay/domestic/3015489",
            "note": "동계 룸온리 856,500원 · 체크인 시 객실 배정",
        },
        {
            "resort_key": "high1", "resort": "하이원리조트", "rank": 3, "status": "available", "show_price": True,
            "property": "하이원 그랜드 호텔 컨벤션타워", "room": "슈페리어 더블온돌 SDO (기준 4인 / 최대 4인)", "product": "라이브특가★",
            "price_total": 1538120, "price_total_label": "1,538,120원",
            "price_sub": "회원가 → 쿠폰할인(패키지)",
            "price_breakdown": "회원가 1,551,120원 → 쿠폰할인 · 포함: 리프트권 3시간권 2매 or 워터월드 이용권 2매 + 웰컴드링크 2인 + 할인권 6종",
            "per_night": 512706, "per_night_label": "512,706원",
            "cancel": "취소수수료 6.7% (12/21 00:00 전까지)",
            "source": "NOL(야놀자)", "url": "https://nol.yanolja.com/stay/domestic/10058021",
            "note": "2개 남음 · 하이원 공식 예약(12/27~30·성인 4)은 전 객실 예약 불가 응답 · 힐콘도 펫룸 HPR(기준 5인) 룸온리 1,555,950원",
        },
        {
            "resort_key": "alpensia", "resort": "알펜시아 리조트", "rank": 4, "status": "available", "show_price": False,
            "property": "홀리데이 인 스위트 알펜시아 평창", "room": "로얄스위트 B (기준 6인 / 최대 6인)", "product": "객실",
            "price_total": 2009970, "price_total_label": "2,009,970원",
            "price_sub": "정상가 300만 → 33%",
            "price_breakdown": "정상가 3,000,000원 → 33% · 1박 평균 669,990원",
            "per_night": 669990, "per_night_label": "669,990원",
            "cancel": "무료취소 12/21(월) 00:00 전까지",
            "source": "NOL(야놀자)", "url": "https://nol.yanolja.com/stay/domestic/3000904",
            "note": "예매 가능하나 최저가 4순위(가격 미표시) · 2개 남음 · 홀리데이 인 리조트 알펜시아는 예약마감",
        },
        {
            "resort_key": "yongpyong", "resort": "모나용평", "rank": None, "status": "waitlist", "show_price": False,
            "property": "모나 용평리조트 빌라콘도", "room": "빌라콘도 28평 더블 (기준 4인 / 최대 4인)", "product": "[대기예약] 룸온리 특가",
            "price_total": 791640, "price_total_label": "791,640원",
            "price_sub": "대기예약(확정 아님)",
            "price_breakdown": "회원가(정상가 797,640원) · 대기예약(확정 아님) · 1박 평균 263,880원",
            "per_night": 263880, "per_night_label": "263,880원",
            "cancel": "무료취소 12/20(일) 17:00 전까지",
            "source": "NOL(야놀자)", "url": "https://nol.yanolja.com/stay/domestic/10045138",
            "note": "즉시 확정 예약 가능한 객실 없음(전 객실 예약마감) · NOL 대기예약 1건만 남음(확정 아님)",
        },
        {
            "resort_key": "jisan", "resort": "지산 포레스트 리조트", "rank": None, "status": "soldout", "show_price": False,
            "property": "메이플콘도 (지산 리조트 내)", "room": "콘도형 17평 (정원 4인)", "product": "—",
            "price_total": None, "price_total_label": "—",
            "price_breakdown": "공식 요금표(스키시즌 비회원): 콘도형 주중 140,000원 / 주말 190,000원(1박)",
            "per_night": None, "per_night_label": "—",
            "cancel": "—",
            "source": "지산리조트 공식 객실예약 달력", "url": "https://www.jisanresort.co.kr/w/reservation/condo/condo.asp",
            "note": "공식 달력상 12/27은 '콘도형/호텔형 가능'이나 12/28~31 표시 없음(예약 불가) → 12/27~30 3박 불가 · 온라인 예약 없이 전화(031-638-5940) 접수",
        },
    ],
}

TRIP_DEC_DATES = ["2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30"]
TRIP_JAN_DATES = ["2027-01-10", "2027-01-11", "2027-01-12", "2027-01-13"]
JAN_CHART_START = "2027-01-01"
JAN_CHART_END = "2027-01-22"

# ---- 판정 기준 ----
COLD_TMIN_C = -15.0       # 한파: 최저 -15°C 이하
WARM_TMAX_C = 3.0         # 고온: 최고 3°C 이상
GUST_STRONG_KMH = 54.0    # 돌풍 15 m/s
GUST_SEVERE_KMH = 72.0    # 돌풍 20 m/s
WIND_STRONG_KMH = 36.0    # 풍속 10 m/s
PRECIP_MM = 1.0
RAIN_MIX_TMAX_C = 2.0
CAUTION_COLD_PCT = 50
CAUTION_GUST_PCT = 50
CAUTION_WARM_PCT = 30
CAUTION_RAIN_PCT = 20
CAUTION_CLIM_GUST_PCT = 50

WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]

# 최근 10년(2016~2025) 1월 10~13일 실측 기후 통계
# ERA5 재분석 (Open-Meteo Archive API) · 40일 표본 · 2026-12-19 기준 고정값
CLIMATOLOGY_10Y = {
    "period": "2016~2025년 1월 10~13일 · 40일",
    "source": "ERA5 재분석 (Open-Meteo Archive)",
    "as_of": "2026-12-19",
    "locations": [
        {
            "key": "high1_base", "label": "하이원 베이스", "resort": "하이원", "elevation_m": 793,
            "tmin_avg": -10.9, "tmin_min": -23.5, "tmax_avg": -2.4, "tmax_max": 10.1,
            "warm3_pct": 20, "warm3_days": 8, "cold15_pct": 22, "cold15_days": 9,
            "gust15_pct": 45, "gust15_days": 18, "gust_max_ms": 23.8, "snow_avg_cm": 0.14,
        },
        {
            "key": "high1_peak", "label": "하이원 정상", "resort": "하이원", "elevation_m": 1132,
            "tmin_avg": -13.5, "tmin_min": -25.4, "tmax_avg": -4.7, "tmax_max": 6.9,
            "warm3_pct": 5, "warm3_days": 2, "cold15_pct": 38, "cold15_days": 15,
            "gust15_pct": 35, "gust15_days": 14, "gust_max_ms": 23.1, "snow_avg_cm": 0.18,
        },
    ],
}

# 공식 웹캠/CCTV (2026-12-20 확인)
# - 웰리힐리파크: https://live.wellihillipark.com/wellihillipark/_definst_/camNN.stream/playlist.m3u8 → HTTP 200, Access-Control-Allow-Origin: * (직접 재생 가능)
#   공식 페이지(https://www.wellihillipark.com/home/customer/webcam)의 CAM 01~06 → 스트림 cam02~cam07
# - 하이원: http://59.30.12.195:1935/live/_definst_/chN.stream/playlist.m3u8 (HTTP 전용 · 1935 포트 → HTTPS 페이지 직접 임베드 불가) → 공식 웹캠 안내 카드
#   공식 페이지 https://www.high1.com/ski/slopeView.do?key=748&mode=p 는 지점별 팝업을 http://www.high1.com/webcam/pop_webcam.do?ch=N 로 연다(팝업이 HTTPS면 내부 HTTP 스트림이 차단되므로 팝업 링크도 http 유지)
CCTV = {
    "welli": {
        "name": "웰리힐리파크",
        "embeddable": True,
        "page_url": "https://www.wellihillipark.com/home/customer/webcam",
        "cams": [
            {"id": "CAM 01", "name": "A2/B1 슬로프", "url": "https://live.wellihillipark.com/wellihillipark/_definst_/cam02.stream/playlist.m3u8"},
            {"id": "CAM 02", "name": "광장 (베이스 광장)", "url": "https://live.wellihillipark.com/wellihillipark/_definst_/cam03.stream/playlist.m3u8"},
            {"id": "CAM 03", "name": "슬로프전경 (B2·D1)", "url": "https://live.wellihillipark.com/wellihillipark/_definst_/cam04.stream/playlist.m3u8"},
            {"id": "CAM 04", "name": "정상광장 (정상 광장)", "url": "https://live.wellihillipark.com/wellihillipark/_definst_/cam05.stream/playlist.m3u8"},
            {"id": "CAM 05", "name": "고카트 패밀리 (D+·S2)", "url": "https://live.wellihillipark.com/wellihillipark/_definst_/cam06.stream/playlist.m3u8"},
            {"id": "CAM 06", "name": "워터파크전경 (워터플래닛)", "url": "https://live.wellihillipark.com/wellihillipark/_definst_/cam07.stream/playlist.m3u8"},
        ],
    },
    "high1": {
        "name": "하이원",
        "embeddable": False,
        "page_url": "https://www.high1.com/ski/slopeView.do?key=748&mode=p",
        "link_text": "하이원 공식 웹캠 페이지 열기",
        "notice_title": "HTTPS 보안 정책상 외부 앱/공식 페이지에서만 재생 가능",
        "note": "하이원 공식 웹캠은 HTTP 전용 스트림(1935 포트)이라 HTTPS 대시보드에 직접 띄울 수 없어요. 아래 버튼으로 공식 웹캠 페이지나 지점별 웹캠 창을 열면 실시간 영상을 볼 수 있습니다.",
        "footnote": "6번 아테나2번 · 9번 빅토리아 상단은 공식 페이지에서 '확인 어려움' 안내 중 · 지점별 웹캠 창은 30초 후 자동으로 닫힙니다",
        "cams": [
            {"id": "1", "name": "제우스2번 슬로프 입구", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=1"},
            {"id": "2", "name": "헤라2번 슬로프 입구", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=2"},
            {"id": "3", "name": "하이원 탑", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=3"},
            {"id": "4", "name": "아테나1번 슬로프", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=4"},
            {"id": "5", "name": "마운틴 허브 베이스", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=5"},
            {"id": "6", "name": "아테나2번 슬로프", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=6", "warn": True},
            {"id": "7", "name": "마운틴 베이스", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=7"},
            {"id": "8", "name": "아테나2번 슬로프 하단", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=8"},
            {"id": "9", "name": "빅토리아 상단", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=9", "warn": True},
            {"id": "10", "name": "제우스 2번", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=10"},
            {"id": "11", "name": "밸리 허브 베이스", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=11"},
            {"id": "12", "name": "빅토리아1번 슬로프", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=12"},
            {"id": "13", "name": "제우스3번 슬로프", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=13"},
            {"id": "14", "name": "제우스3번 중단부", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=14"},
            {"id": "15", "name": "아폴로4번 중단부", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=15"},
            {"id": "16", "name": "아폴로 베이스", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=16"},
            {"id": "17", "name": "제우스3번 하단", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=17"},
            {"id": "18", "name": "밸리 베이스", "url": "http://www.high1.com/webcam/pop_webcam.do?ch=18"},
        ],
    },
}

# 1/10~13 (3박 · 성인 4인) 스키장 내 리조트 NOL 조회 (2026-12-20 밤 KST)
# 개인정보·예약 계정 정보 없음. 가격은 OTA(NOL) 표시 총액(3박, 성인 4인, 세금·봉사료 포함 표시가).
JAN_LODGING = {
    "as_of_kst": "2026-12-20T22:30:00+09:00",
    "checkin": "2027-01-10",
    "checkout": "2027-01-13",
    "nights": 3,
    "guests": 4,
    "basis": "스키장 내(직영) 리조트·콘도·호텔 · 성인 4인 · 3박 · 세금·봉사료 포함 표시 총액",
    "source_note": "NOL(야놀자) 2026-12-20 밤 조회(성인 4인, 1/10~13) · 회원가/쿠폰할인 표시가 기준(비로그인 시 소액 차이 가능)",
    "by_tab": {
        "jan-high1": {
            "resort_key": "high1", "resort": "하이원리조트",
            "items": [
                {
                    "property": "하이원 그랜드 호텔 컨벤션타워", "room": "슈페리어 더블온돌 SDO (기준 4인 / 최대 4인)", "product": "라이브특가★",
                    "status": "available",
                    "price_total": 1084680, "price_total_label": "1,084,680원",
                    "per_night": 361560, "per_night_label": "361,560원",
                    "cancel": "무료취소 01.03(일) 00:00 전까지",
                    "url": "https://nol.yanolja.com/stay/domestic/10058021",
                    "note": "리프트권 3시간권 2매 or 워터월드 2매 + 웰컴드링크 2인 + 할인권 6종 포함 · 워터월드 패키지 1,102,620원 · 리프트 패키지 1,225,440원",
                },
                {
                    "property": "하이원 리조트 힐콘도", "room": "힐콘도 슈페리어 HSR (기준 4인 / 최대 6인)", "product": "라이브특가★초강력특가",
                    "status": "available", "planned": True,
                    "price_total": 1106200, "price_total_label": "1,106,200원",
                    "per_night": 368733, "per_night_label": "368,733원",
                    "cancel": "무료취소 01.03(일) 00:00 전까지",
                    "url": "https://nol.yanolja.com/stay/domestic/10058019",
                    "note": "예정 숙소 · 4인 기준 예매 가능한 객실은 이 객실 1종",
                },
                {
                    "property": "하이원 리조트 마운틴 PLUS콘도", "room": "마운틴콘도 테라스 스위트 MTS (기준 6인 / 최대 8인)", "product": "Room only",
                    "status": "available",
                    "price_total": 1474875, "price_total_label": "1,474,875원",
                    "per_night": 491625, "per_night_label": "491,625원",
                    "cancel": "무료취소 01.03(일) 00:00 전까지",
                    "url": "https://nol.yanolja.com/stay/domestic/10058018",
                    "note": "단 1개 남음 · 워터월드 패키지 1,695,675원 · 리프트 패키지 1,839,195원",
                },
                {
                    "property": "하이원 리조트 밸리콘도", "room": "전 객실", "product": "—",
                    "status": "soldout",
                    "price_total": None, "price_total_label": "—",
                    "per_night": None, "per_night_label": "—",
                    "cancel": "—",
                    "url": "https://nol.yanolja.com/stay/domestic/10058020",
                    "note": "성인 4인 · 1/10~13 3박 예약마감",
                },
            ],
        },
    },
}

ATTR_APPLE = "[&#xF8FF; Weather](https://developer.apple.com/weatherkit/data-source-attribution/)"
# apple_weather 에 유지할 키 (일정 탭: high1 / X6+ 6개 스키장 비교: welli·alpensia·elysian·jisan)
APPLE_KEYS = ("high1", "welli", "alpensia", "elysian", "jisan")
KMA_OUTLOOK_URL = "https://www.weather.go.kr/w/climate/prediction.do"


# --------------------------------------------------------------------------
# 유틸
# --------------------------------------------------------------------------
def http_json(url: str, attempts: int = 3, timeout: int = 45):
    last = None
    for n in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            last = e
            if n < attempts - 1:
                time.sleep(1.5 * (n + 1))
    raise last


def dt_date(iso: str) -> datetime:
    return datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=KST)


def weekday_ko(iso: str) -> str:
    return WEEKDAY_KO[dt_date(iso).weekday()]


def short_date(iso: str) -> str:
    d = dt_date(iso)
    return f"{d.month}/{d.day}"


def date_label(iso: str) -> str:
    return f"{short_date(iso)}({weekday_ko(iso)})"


def group_dates(dates):
    """연속된 날짜를 '12/27~28' 형태로 묶는다."""
    ds = sorted(set(dates))
    if not ds:
        return ""
    groups, start, prev = [], ds[0], ds[0]
    for d in ds[1:]:
        if (dt_date(d) - dt_date(prev)).days == 1:
            prev = d
        else:
            groups.append((start, prev))
            start = prev = d
    groups.append((start, prev))
    parts = []
    for a, b in groups:
        if a == b:
            parts.append(short_date(a))
        elif dt_date(a).month == dt_date(b).month:
            parts.append(f"{short_date(a)}~{dt_date(b).day}")
        else:
            parts.append(f"{short_date(a)}~{short_date(b)}")
    return "·".join(parts)


def pct(n, total):
    if not total:
        return None
    return int(round(n * 100.0 / total))


def _vals(daily, key, i):
    out = []
    for k, arr in daily.items():
        if k == key or k.startswith(key + "_member"):
            if arr is not None and i < len(arr) and arr[i] is not None:
                out.append(arr[i])
    return out


def summarize_day(daily, i, date):
    tmin = _vals(daily, "temperature_2m_min", i)
    tmax = _vals(daily, "temperature_2m_max", i)
    prcp = _vals(daily, "precipitation_sum", i)
    snow = _vals(daily, "snowfall_sum", i)
    wind = _vals(daily, "wind_speed_10m_max", i)
    gust = _vals(daily, "wind_gusts_10m_max", i)
    n = max(len(tmin), len(tmax), len(gust))
    if n == 0:
        return None

    def med(a, nd=1):
        return round(statistics.median(a), nd) if a else None

    cold15 = pct(sum(1 for v in tmin if v <= COLD_TMIN_C), len(tmin))
    warm3 = pct(sum(1 for v in tmax if v >= WARM_TMAX_C), len(tmax))
    precip_pct = pct(sum(1 for v in prcp if v >= PRECIP_MM), len(prcp))
    rain_risk = pct(sum(1 for p, t in zip(prcp, tmax) if p >= PRECIP_MM and t >= RAIN_MIX_TMAX_C), min(len(prcp), len(tmax)))
    gust15 = pct(sum(1 for v in gust if v >= GUST_STRONG_KMH), len(gust))
    gust20 = pct(sum(1 for v in gust if v >= GUST_SEVERE_KMH), len(gust))
    wind10 = pct(sum(1 for v in wind if v >= WIND_STRONG_KMH), len(wind))

    flags = []
    if cold15 is not None and cold15 >= CAUTION_COLD_PCT:
        flags.append("cold")
    if gust15 is not None and gust15 >= CAUTION_GUST_PCT:
        flags.append("wind")
    if (warm3 or 0) >= CAUTION_WARM_PCT or (rain_risk or 0) >= CAUTION_RAIN_PCT:
        flags.append("warm")

    return {
        "date": date,
        "members": n,
        "tmin_med": med(tmin),
        "tmin_min": round(min(tmin), 1) if tmin else None,
        "tmin_max": round(max(tmin), 1) if tmin else None,
        "tmax_med": med(tmax),
        "tmax_min": round(min(tmax), 1) if tmax else None,
        "tmax_max": round(max(tmax), 1) if tmax else None,
        "cold15_pct": cold15,
        "warm3_pct": warm3,
        "precip_pct": precip_pct,
        "precip_med_mm": med(prcp),
        "precip_max_mm": round(max(prcp), 1) if prcp else None,
        "snow_med_cm": med(snow),
        "snow_max_cm": round(max(snow), 1) if snow else None,
        "gust15_pct": gust15,
        "gust20_pct": gust20,
        "gust_med_ms": round(statistics.median(gust) / 3.6, 1) if gust else None,
        "gust_max_ms": round(max(gust) / 3.6, 1) if gust else None,
        "wind10_pct": wind10,
        "rain_risk_pct": rain_risk,
        "flags": flags,
    }


def stats_for_dates(daily, dates):
    if not daily:
        return []
    times = daily.get("time", [])
    idx = {t: i for i, t in enumerate(times)}
    out = []
    for d in dates:
        if d in idx:
            s = summarize_day(daily, idx[d], d)
            if s:
                out.append(s)
    return out


# --------------------------------------------------------------------------
# API 호출
# --------------------------------------------------------------------------
def fetch_ensemble(loc_key: str, model: str, forecast_days: int):
    loc = LOCATIONS[loc_key]
    params = {
        "latitude": loc["lat"],
        "longitude": loc["lon"],
        "daily": ",".join(ENSEMBLE_VARS),
        "models": model,
        "timezone": "Asia/Seoul",
        "forecast_days": forecast_days,
    }
    url = ENSEMBLE_URL + "?" + urllib.parse.urlencode(params)
    return http_json(url)


def fetch_hourly(loc_key: str, model: str, start_date: str, end_date: str):
    loc = LOCATIONS[loc_key]
    params = {
        "latitude": loc["lat"],
        "longitude": loc["lon"],
        "hourly": ",".join(HOURLY_VARS),
        "models": model,
        "timezone": "Asia/Seoul",
        "start_date": start_date,
        "end_date": end_date,
    }
    url = FORECAST_URL + "?" + urllib.parse.urlencode(params)
    return http_json(url)


def hourly_series(resp):
    """API 응답 -> 차트용 압축 시계열 (기온 °C, 풍속·돌풍 m/s, 강수 mm, 적설 cm)"""
    h = (resp or {}).get("hourly") or {}
    times = h.get("time") or []
    if not times:
        return None

    def col(key, conv=lambda v: v, nd=1):
        arr = h.get(key) or []
        return [None if v is None else round(conv(v), nd) for v in arr]

    return {
        "times": times,
        "temp": col("temperature_2m", lambda v: v, 1),
        "wind": col("wind_speed_10m", lambda v: v / 3.6, 1),
        "gust": col("wind_gusts_10m", lambda v: v / 3.6, 1),
        "precip": col("precipitation", lambda v: v, 2),
        "snow": col("snowfall", lambda v: v, 2),
    }


def ensemble_payload_ok(resp) -> bool:
    """앙상블 응답에 실제 일별 값이 있는지 확인한다. 빈 daily 는 실패로 본다."""
    daily = (resp or {}).get("daily") or {}
    times = daily.get("time") or []
    if not times:
        return False
    for key in ENSEMBLE_VARS:
        vals = daily.get(key)
        if isinstance(vals, list) and any(v is not None for v in vals):
            return True
        for k, arr in daily.items():
            if k.startswith(key + "_member") and isinstance(arr, list) and any(v is not None for v in arr):
                return True
    return False


def hourly_payload_ok(resp) -> bool:
    h = (resp or {}).get("hourly") or {}
    return bool(h.get("time") or [])


def nodata_signal(text="예보 데이터를 불러오지 못했습니다"):
    return {
        "level": "nodata",
        "emoji": "⚪",
        "label": "데이터 없음",
        "text": text,
        "reasons": [],
    }


def prev_tab_by_id(prev, tab_id):
    for tab in (prev or {}).get("tabs") or []:
        if isinstance(tab, dict) and tab.get("id") == tab_id:
            return tab
    return None


def prev_ensemble_days(prev_tab, model_id, loc_key):
    ens = (prev_tab or {}).get("ensemble") or {}
    for model in ens.get("models") or []:
        if model.get("id") != model_id:
            continue
        for loc in model.get("locs") or []:
            if loc.get("key") == loc_key and loc.get("days"):
                return list(loc["days"])
    return []


def forecast_timestamp(prev_tab, prev):
    """이전 탭/파일에 남아 있는 원래 예보 시각을 고른다."""
    if isinstance(prev_tab, dict):
        for key in ("stale_from_kst", "updated_at_kst"):
            if prev_tab.get(key):
                return prev_tab[key]
    if isinstance(prev, dict) and prev.get("generated_at_kst"):
        return prev["generated_at_kst"]
    return None


def mark_tab_fresh(tab, now_kst):
    out = dict(tab or {})
    out["stale"] = False
    out["updated_at_kst"] = now_kst.isoformat() if hasattr(now_kst, "isoformat") else now_kst
    out.pop("stale_from_kst", None)
    return out


def mark_tab_stale(tab, prev_tab, prev):
    out = dict(tab or {})
    out["stale"] = True
    ts = forecast_timestamp(prev_tab, prev)
    if ts:
        out["stale_from_kst"] = ts
        out["updated_at_kst"] = ts
    return out


def prev_chart_series_by_id(prev_tab):
    chart = (prev_tab or {}).get("chart") or {}
    out = {}
    for series in chart.get("series") or []:
        if series.get("id"):
            out[series["id"]] = series
    return out


def series_from_prev_chart(prev_series):
    """이전 차트 시리즈에서 빌더가 기대하는 시계열 키만 꺼낸다."""
    if not prev_series or not prev_series.get("times"):
        return None
    return {
        "times": prev_series.get("times"),
        "temp": prev_series.get("temp"),
        "wind": prev_series.get("wind"),
        "gust": prev_series.get("gust"),
        "precip": prev_series.get("precip"),
        "snow": prev_series.get("snow"),
    }


# --------------------------------------------------------------------------
# 신호 계산
# --------------------------------------------------------------------------
def _max_of(days, key):
    vals = [d.get(key) for d in days if d.get(key) is not None]
    return max(vals) if vals else None


def _min_of(days, key):
    vals = [d.get(key) for d in days if d.get(key) is not None]
    return min(vals) if vals else None


def _argmax(days, key):
    cand = [d for d in days if d.get(key) is not None]
    return max(cand, key=lambda d: d[key]) if cand else None


def _argmin(days, key):
    cand = [d for d in days if d.get(key) is not None]
    return min(cand, key=lambda d: d[key]) if cand else None


def make_item(key, icon, label, level, headline, detail, reason):
    return {
        "key": key,
        "icon": icon,
        "label": label,
        "level": level,          # good | caution | danger | nodata
        "headline": headline,
        "detail": detail,
        "reason": reason,        # 한파 · 강풍 같은 짧은 사유
    }


def combine_signal(items):
    levels = [it["level"] for it in items]
    if "danger" in levels:
        level, emoji, label = "danger", "🔴", "위험"
    elif "caution" in levels:
        level, emoji, label = "caution", "🟡", "주의"
    elif not levels or "nodata" in levels:
        return nodata_signal()
    else:
        level, emoji, label = "good", "🟢", "양호"
    reasons = [it["reason"] for it in items if it["level"] not in ("good", "nodata") and it.get("reason")]
    text = " · ".join(reasons) if reasons else "위험 신호 낮음"
    return {"level": level, "emoji": emoji, "label": label, "text": text, "reasons": reasons}


def snow_item(base_days, note=""):
    if not base_days:
        return make_item("snow", "❄️", "설질", "nodata", "—", "데이터 없음", "비·고온")
    warm_max = _max_of(base_days, "warm3_pct") or 0
    rain_max = _max_of(base_days, "rain_risk_pct") or 0
    if warm_max >= 50 or rain_max >= 40:
        level, head = "danger", "비·고온 위험"
    elif warm_max >= 30 or rain_max >= 20:
        level, head = "caution", "비·고온 변수"
    else:
        level, head = "good", "최상"
    detail = f"영상 3°C↑ {warm_max}% · 비 섞임 {rain_max}%"
    if note:
        detail += f" {note}"
    return make_item("snow", "❄️", "설질", level, head, detail, "비·고온")


def temp_item(peak_days, site_label=""):
    """peak_days: 고도가 더 높은(추운) 지점 통계. 없으면 base 를 넘긴다."""
    if not peak_days:
        return make_item("temp", "🌡️", "기온", "nodata", "—", "데이터 없음", "한파")
    cold_max = _max_of(peak_days, "cold15_pct") or 0
    coldest = _argmin(peak_days, "tmin_med")
    min_med = coldest["tmin_med"] if coldest else None
    site = f"{site_label} " if site_label else ""
    if min_med is None:
        level, head, detail = "nodata", "—", "데이터 없음"
    else:
        if min_med <= -25 or cold_max >= 95:
            level = "danger"
        elif cold_max >= CAUTION_COLD_PCT or min_med <= COLD_TMIN_C:
            level = "caution"
        else:
            level = "good"
        if level == "good":
            head = f"양호 · 최저 {min_med:.1f}°C"
            detail = f"{site}최저 중앙값 · ≤-15°C {cold_max}%"
        else:
            head = f"한파 {min_med:.1f}°C"
            detail = f"{short_date(coldest['date'])} {site}최저 중앙값 · ≤-15°C {cold_max}%"
    return make_item("temp", "🌡️", "기온", level, head, detail, "한파")


def wind_item_forecast(days, label="돌풍"):
    if not days:
        return make_item("wind", "💨", "강풍·운휴", "nodata", "—", "데이터 없음", "강풍")
    w = _argmax(days, "gust15_pct")
    g15 = w["gust15_pct"] or 0
    gmed = w.get("gust_med_ms") or 0
    gmax = w.get("gust_max_ms") or 0
    if g15 >= 80 or gmed >= 20:
        level = "danger"
    elif g15 >= CAUTION_GUST_PCT or gmed >= 15:
        level = "caution"
    else:
        level = "good"
    if level == "good":
        head = "강풍 변수 낮음"
        detail = f"돌풍 15m/s↑ 최대 {g15}% · 최대 {gmax:.1f}m/s"
    else:
        head = f"{short_date(w['date'])} 돌풍 {gmed:.1f}m/s"
        detail = f"15m/s↑ {g15}% · 최대 {gmax:.1f}m/s"
    return make_item("wind", "💨", "강풍·운휴", level, head, detail, "강풍")


# --------------------------------------------------------------------------
# 🏂 X6+ 6개 스키장 주간(09~17시) 비교
# --------------------------------------------------------------------------
def fetch_x6_hourly(lat: float, lon: float, model: str, start_date: str, end_date: str):
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": ",".join(X6_HOURLY_VARS),
        "models": model,
        "timezone": "Asia/Seoul",
        "start_date": start_date,
        "end_date": end_date,
    }
    return http_json(FORECAST_URL + "?" + urllib.parse.urlencode(params))


def _x6_sky(codes):
    seen = []
    for c in codes:
        if c is not None and c not in seen:
            seen.append(c)
    seen.sort(key=lambda c: X6_WC_PRIORITY.index(c) if c in X6_WC_PRIORITY else 999)
    labels = []
    for c in seen:
        lab = X6_WC_LABEL.get(c, None)
        if lab and lab not in labels:
            labels.append(lab)
    return "·".join(labels[:2]) if labels else "—"


def x6_window_stats(resp, date):
    """09:00~17:00 KST 구간의 통계 (기온 °C, 풍속·돌풍 m/s, 강수 mm, 적설 cm)."""
    h = (resp or {}).get("hourly") or {}
    times = h.get("time") or []
    ix = [i for i, t in enumerate(times) if t.startswith(date) and X6_HOUR_START <= int(t[11:13]) <= X6_HOUR_END]
    if not ix:
        return None

    def col(key):
        arr = h.get(key) or []
        return [arr[i] for i in ix if i < len(arr)]

    T = [v for v in col("temperature_2m") if v is not None]
    A = [v for v in col("apparent_temperature") if v is not None]
    W = [v for v in col("wind_speed_10m") if v is not None]
    G = [v for v in col("wind_gusts_10m") if v is not None]
    P = [v for v in col("precipitation") if v is not None]
    S = [v for v in col("snowfall") if v is not None]
    R = [v for v in col("rain") if v is not None]
    C = [v for v in col("cloud_cover") if v is not None]
    WC = [v for v in col("weather_code") if v is not None]
    if not T:
        return None
    return {
        "hours": len(ix),
        "tmin": round(min(T), 1),
        "tmax": round(max(T), 1),
        "tavg": round(statistics.mean(T), 1),
        "feels_min": round(min(A), 1) if A else None,
        "wind_max": round(max(W) / 3.6, 1) if W else None,
        "gust_max": round(max(G) / 3.6, 1) if G else None,
        "precip_mm": round(sum(P), 1) if P else 0.0,
        "snow_cm": round(sum(S), 1) if S else 0.0,
        "rain_mm": round(sum(R), 1) if R else 0.0,
        "cloud_pct": int(round(statistics.mean(C))) if C else None,
        "weather_codes": sorted(set(WC)),
        "sky": _x6_sky(WC),
    }


def x6_day_signal(s):
    """일별(09~17시) 신호 및 사유 플래그."""
    if not s:
        return "nodata", []
    flags = []
    if s.get("feels_min") is not None and s["feels_min"] <= X6_DANGER_FEELS_C:
        flags.append("danger_cold")
    if s.get("gust_max") is not None and s["gust_max"] >= X6_DANGER_GUST_MS:
        flags.append("danger_wind")
    if s.get("tmin") is not None and s["tmin"] <= X6_CAUTION_TMIN_C:
        flags.append("cold")
    if s.get("feels_min") is not None and s["feels_min"] <= X6_CAUTION_FEELS_C:
        flags.append("chill")
    if s.get("gust_max") is not None and s["gust_max"] >= X6_CAUTION_GUST_MS:
        flags.append("wind")
    if s.get("tmax") is not None and s["tmax"] >= X6_CAUTION_TMAX_C:
        flags.append("warm")
    if (s.get("precip_mm") or 0) >= X6_CAUTION_PRECIP_MM:
        flags.append("precip")
    if (s.get("rain_mm") or 0) >= X6_CAUTION_RAIN_MM:
        flags.append("rain")
    if any(f.startswith("danger") for f in flags):
        lvl = "danger"
    elif flags:
        lvl = "caution"
    else:
        lvl = "good"
    return lvl, flags


def x6_signal_text(level, flags, s, s_gfs):
    """신호 사유 한 줄 (짧게). 값은 ECMWF·GFS 중 나쁜 쪽."""
    if level == "nodata":
        return "데이터 없음"
    if level == "good":
        return "한파·강풍·비 위험 낮음"
    fset = set(flags)
    p = s or {}
    g = s_gfs or {}

    def worst_min(key):
        vals = [v for v in (p.get(key), g.get(key)) if v is not None]
        return min(vals) if vals else None

    def worst_max(key):
        vals = [v for v in (p.get(key), g.get(key)) if v is not None]
        return max(vals) if vals else None

    parts = []
    if fset & {"danger_cold", "cold", "chill"}:
        tmin = worst_min("tmin")
        feels = worst_min("feels_min")
        if tmin is not None and tmin <= X6_CAUTION_TMIN_C:
            txt = f"한파 {tmin:.1f}°C"
            if feels is not None:
                txt += f"(체감 {feels:.1f}°C)"
        else:
            txt = f"체감 저온 {feels:.1f}°C" if feels is not None else "체감 저온"
        parts.append(txt)
    if fset & {"danger_wind", "wind"}:
        gust = worst_max("gust_max")
        parts.append(f"강풍 돌풍 {gust:.1f}m/s" if gust is not None else "강풍")
    if fset & {"warm", "rain", "precip"}:
        tmax = worst_max("tmax")
        precip = worst_max("precip_mm")
        rain = worst_max("rain_mm") or 0.0
        txt = "비·고온" if (fset & {"warm", "rain"}) else "강수"
        if tmax is not None and tmax >= X6_CAUTION_TMAX_C:
            txt += f" {tmax:.1f}°C"
        if rain >= X6_CAUTION_RAIN_MM:
            txt += f" 비 {rain:.1f}mm"
        elif (precip or 0) >= X6_CAUTION_PRECIP_MM:
            txt += f" {precip:.1f}mm"
        parts.append(txt)
    return " · ".join(parts) if parts else "주의"


def _prev_x6_resorts(prev_x6):
    out = {}
    if isinstance(prev_x6, dict):
        for resort in prev_x6.get("resorts") or []:
            if isinstance(resort, dict) and resort.get("key"):
                out[resort["key"]] = resort
    return out


def _prev_x6_day(prev_resort, date):
    for day in (prev_resort or {}).get("days") or []:
        if day.get("date") == date:
            return day
    return None


def _stale_x6_resort(prev_resort, key):
    meta = X6_RESORTS[key]
    if prev_resort:
        stale = dict(prev_resort)
        stale["stale"] = True
        stale["key"] = key
        return stale
    return {
        "key": key,
        "name": meta["name"],
        "short": meta["short"],
        "region": meta["region"],
        "lat": meta["lat"],
        "lon": meta["lon"],
        "elevation_m": 0,
        "stale": True,
        "signal": {**nodata_signal("이전 예보 없음"), "worst_date": None},
        "summary": {},
        "days": [],
    }


def build_x6_compare(om, prev_x6, now_kst, errors):
    """om: {resort_key: {'ecmwf': resp, 'gfs': resp}}. 숙소(lodging) 블록은 기존 값을 보존."""
    today = now_kst.date().isoformat()
    resorts = []
    prev_resorts = _prev_x6_resorts(prev_x6)
    level_rank = {"nodata": -1, "good": 0, "caution": 1, "danger": 2}
    signal_style = {
        "good": ("🟢", "양호"),
        "caution": ("🟡", "주의"),
        "danger": ("🔴", "위험"),
        "nodata": ("⚪", "데이터 없음"),
    }
    for key in X6_ORDER:
        meta = X6_RESORTS[key]
        models = om.get(key) or {}
        prev_resort = prev_resorts.get(key)
        days = []
        used_fallback = False
        for date in TRIP_DEC_DATES:
            if date < today:
                continue
            p = x6_window_stats(models.get("ecmwf"), date)
            g = x6_window_stats(models.get("gfs"), date)
            prev_day = _prev_x6_day(prev_resort, date)
            if p is None and prev_day and prev_day.get("primary"):
                p = prev_day.get("primary")
                used_fallback = True
            if g is None and prev_day and prev_day.get("gfs"):
                g = prev_day.get("gfs")
                used_fallback = True
            if p is None and g is None:
                continue
            lp, fp = x6_day_signal(p)
            lg, fg = x6_day_signal(g)
            if p is None:
                lvl, flags = lg, fg
            elif g is None:
                lvl, flags = lp, fp
            elif level_rank.get(lg, -1) > level_rank.get(lp, -1):
                lvl, flags = lg, fg
            else:
                lvl, flags = lp, fp
            flags = sorted(set(fp) | set(fg), key=lambda f: (0 if f.startswith("danger") else 1, f))
            days.append({
                "date": date,
                "weekday": weekday_ko(date),
                "primary": p,
                "gfs": g,
                "signal": lvl,
                "flags": flags,
                "reason": x6_signal_text(lvl, flags, p, g),
            })
        if not days:
            resorts.append(_stale_x6_resort(prev_resort, key))
            continue
        prim = [d["primary"] for d in days if d["primary"]]
        gfs = [d["gfs"] for d in days if d["gfs"]]
        worst = max(days, key=lambda d: level_rank.get(d["signal"], -1))
        overall = worst["signal"]
        if overall not in signal_style:
            overall = "nodata"
        emoji, label = signal_style[overall]
        primary_model = "ecmwf" if prim else "gfs"
        P = prim or gfs
        G = gfs or []
        summary = {
            "primary_model": "ECMWF IFS" if primary_model == "ecmwf" else "GFS",
            "tmin": min(x["tmin"] for x in P),
            "tmax": max(x["tmax"] for x in P),
            "tavg": round(statistics.mean(x["tavg"] for x in P), 1),
            "feels_min": min(x["feels_min"] for x in P if x.get("feels_min") is not None) if any(x.get("feels_min") is not None for x in P) else None,
            "wind_max": max(x["wind_max"] for x in P if x.get("wind_max") is not None),
            "gust_max": max(x["gust_max"] for x in P if x.get("gust_max") is not None),
            "precip_mm": round(sum(x["precip_mm"] for x in P), 1),
            "snow_cm": round(sum(x["snow_cm"] for x in P), 1),
            "rain_mm": round(sum(x["rain_mm"] for x in P), 1),
            "sky": "·".join(dict.fromkeys(tok for x in P if x.get("sky") and x["sky"] != "—" for tok in x["sky"].split("·"))),
            "gfs_tmin": min(x["tmin"] for x in G) if G else None,
            "gfs_tmax": max(x["tmax"] for x in G) if G else None,
            "gfs_feels_min": min(x["feels_min"] for x in G if x.get("feels_min") is not None) if any(x.get("feels_min") is not None for x in G) else None,
            "gfs_gust_max": max(x["gust_max"] for x in G if x.get("gust_max") is not None) if G else None,
            "gfs_precip_mm": round(sum(x["precip_mm"] for x in G), 1) if G else None,
            "gfs_snow_cm": round(sum(x["snow_cm"] for x in G), 1) if G else None,
            "gfs_rain_mm": round(sum(x["rain_mm"] for x in G), 1) if G else None,
        }
        resorts.append({
            "key": key,
            "name": meta["name"],
            "short": meta["short"],
            "region": meta["region"],
            "lat": meta["lat"],
            "lon": meta["lon"],
            "elevation_m": round(models.get("ecmwf", {}).get("elevation") or models.get("gfs", {}).get("elevation") or 0),
            "signal": {"level": overall, "emoji": emoji, "label": label, "text": f"{short_date(worst['date'])} {worst['reason']}", "worst_date": worst["date"]},
            "summary": summary,
            "days": days,
            "stale": bool(used_fallback),
        })

    lodging = None
    if isinstance(prev_x6, dict) and isinstance(prev_x6.get("lodging"), dict):
        lodging = prev_x6["lodging"]
    else:
        lodging = X6_LODGING_DEFAULT

    # 날씨 수집이 전부 실패했고 이전 데이터가 있으면 그대로 보존
    if not resorts and isinstance(prev_x6, dict) and prev_x6.get("resorts"):
        out = dict(prev_x6)
        out["lodging"] = lodging
        return out

    return {
        "title": "🏂 X6+ 시즌권 6곳 주간(09~17시) 날씨 · 숙소 비교",
        "subtitle": "12/27(일)~30(수) · 3박 4일 · 6개 스키장 12/27~30 주간(09~17시) 날씨 · 숙소 비교",
        "period": {"start": TRIP_DEC_DATES[0], "end": TRIP_DEC_DATES[-1], "hours": "09:00~17:00 KST"},
        "generated_at_kst": now_kst.isoformat(),
        "models": {"primary": "ECMWF IFS 025", "secondary": "GFS seamless"},
        "signal_rule": "09~17시 구간 · ECMWF·GFS 중 나쁜 쪽 · 체감 ≤-22°C 또는 돌풍 ≥20m/s = 🔴위험 · 최저 ≤-15°C·체감 ≤-18°C·돌풍 ≥15m/s·최고 ≥3°C·강수 ≥1mm·비 ≥0.5mm = 🟡주의",
        "resorts": resorts,
        "lodging": lodging,
        "footnote": "날씨: Open-Meteo 시간별 예보(ECMWF IFS 025·GFS seamless, 09:00~17:00 KST, 6시간마다 자동 갱신) · 강수·적설은 09~17시 누적 · 숙소: NOL(야놀자)·지산리조트 공식 조회값(2026-12-20 기준, 6시간 자동 갱신 대상 아님)",
    }


# --------------------------------------------------------------------------
# 본문 구성
# --------------------------------------------------------------------------
def build_dec_tab(ensemble, hourly, apple_exists, now_kst, errors, prev_tab=None):
    """첫 번째 탭: 12/27~30 웰리힐리파크 스위트B (베이스 37.486, 128.248 · 정상 37.480, 128.244)"""
    base_days = stats_for_dates(ensemble.get("welli_base", {}).get("daily"), TRIP_DEC_DATES)
    peak_days = stats_for_dates(ensemble.get("welli_peak", {}).get("daily"), TRIP_DEC_DATES)
    gfs_base = stats_for_dates(ensemble.get("welli_base_gfs", {}).get("daily"), TRIP_DEC_DATES)
    gfs_peak = stats_for_dates(ensemble.get("welli_peak_gfs", {}).get("daily"), TRIP_DEC_DATES)
    if not base_days:
        base_days = prev_ensemble_days(prev_tab, "ecmwf", "welli_base")
    if not peak_days:
        peak_days = prev_ensemble_days(prev_tab, "ecmwf", "welli_peak")
    if not gfs_base:
        gfs_base = prev_ensemble_days(prev_tab, "gfs", "welli_base")
    if not gfs_peak:
        gfs_peak = prev_ensemble_days(prev_tab, "gfs", "welli_peak")

    primary_base = base_days or gfs_base
    primary_peak = peak_days or gfs_peak
    primary_model = "ECMWF IFS" if base_days else "GFS"

    items = [
        snow_item(primary_base),
        temp_item(primary_peak, site_label="정상"),
        wind_item_forecast(primary_base),
    ]
    signal = combine_signal(items)

    # 짧은 하이라이트 (아이콘 + 수치)
    highlights = []
    warm_max = _max_of(primary_base, "warm3_pct") or 0
    rain_max = _max_of(primary_base, "rain_risk_pct") or 0
    if warm_max < CAUTION_WARM_PCT and rain_max < CAUTION_RAIN_PCT:
        highlights.append({"icon": "🚫", "text": f"비·고온 위험 없음 · 영상 3°C↑ {warm_max}% · 비 섞임 {rain_max}%"})
    else:
        highlights.append({"icon": "🌧️", "text": f"영상 3°C↑ 최대 {warm_max}% · 비 섞임 최대 {rain_max}%"})

    cold_days = [d for d in primary_peak if (d.get("cold15_pct") or 0) >= CAUTION_COLD_PCT]
    severe_days = [
        d for d in cold_days
        if (d.get("tmin_med") is not None and d["tmin_med"] <= -18) or (d.get("cold15_pct") or 0) >= 85
    ]
    if severe_days:
        meds = " → ".join(f"{d['tmin_med']:.1f}" for d in severe_days)
        pcts = " → ".join(str(d["cold15_pct"]) for d in severe_days)
        txt = f"{group_dates([d['date'] for d in severe_days])} 혹한 · 정상 최저 {meds}°C (≤-15°C {pcts}%)"
        rest = [d for d in cold_days if d not in severe_days]
        if rest:
            txt += f" · +{group_dates([d['date'] for d in rest])} 한파"
        highlights.append({"icon": "🥶", "text": txt})
    elif cold_days:
        meds = " → ".join(f"{d['tmin_med']:.1f}" for d in cold_days)
        pcts = " → ".join(str(d["cold15_pct"]) for d in cold_days)
        highlights.append({
            "icon": "🥶",
            "text": f"{group_dates([d['date'] for d in cold_days])} 한파 · 정상 최저 {meds}°C (≤-15°C {pcts}%)",
        })

    wind_days = [d for d in primary_base if (d.get("gust15_pct") or 0) >= CAUTION_GUST_PCT]
    if wind_days:
        w = max(wind_days, key=lambda d: d["gust15_pct"])
        txt = f"{short_date(w['date'])} 돌풍 {w['gust_med_ms']:.1f}m/s (최대 {w['gust_max_ms']:.1f} · 15m/s↑ {w['gust15_pct']}%)"
        if primary_model == "ECMWF IFS":
            g = next((x for x in gfs_base if x["date"] == w["date"]), None)
            if g and g.get("gust_med_ms") is not None:
                txt += f" ↔ GFS {g['gust_med_ms']:.1f}m/s"
        highlights.append({"icon": "💨", "text": txt})
    else:
        highlights.append({"icon": "💨", "text": "돌풍 15m/s↑ 확률 50% 미만"})

    snow_days = [d for d in primary_base if (d.get("snow_max_cm") or 0) >= 0.5]
    if snow_days:
        s = max(snow_days, key=lambda d: d["snow_max_cm"])
        highlights.append({
            "icon": "❄️",
            "text": f"{short_date(s['date'])} 적설 최대 {s['snow_max_cm']:.1f}cm (중앙값 {s['snow_med_cm']:.1f}cm)",
        })

    if primary_base and not cold_days and not wind_days and warm_max < CAUTION_WARM_PCT:
        highlights.insert(0, {"icon": "✅", "text": "예보상 위험 신호 낮음"})
    elif not primary_base and not primary_peak:
        highlights.insert(0, {"icon": "⚪", "text": "예보 데이터 없음"})

    # 앙상블 비교 표 데이터
    def model_block(model_id, name, members, base_stats, peak_stats):
        locs = []
        for loc_key, lbl, stats in (
            ("welli_base", "베이스", base_stats),
            ("welli_peak", "정상", peak_stats),
        ):
            locs.append({
                "key": loc_key,
                "label": lbl,
                "elevation_m": LOCATIONS[loc_key]["elevation_m"],
                "days": stats,
            })
        return {"id": model_id, "name": name, "members": members, "locs": locs}

    ensemble_table = {
        "title": "앙상블 비교",
        "models": [
            model_block("ecmwf", "ECMWF IFS", 51, base_days, peak_days),
            model_block("gfs", "GFS", 31, gfs_base, gfs_peak),
        ],
    }

    # 시간대별 차트 (ECMWF 베이스·정상 + GFS 베이스)
    series = []
    prev_series = prev_chart_series_by_id(prev_tab)
    hb = hourly.get("welli_base_ecmwf") or series_from_prev_chart(prev_series.get("base"))
    hp = hourly.get("welli_peak_ecmwf") or series_from_prev_chart(prev_series.get("peak"))
    hg = hourly.get("welli_base_gfs") or series_from_prev_chart(prev_series.get("base_gfs"))
    if hb:
        series.append({"id": "base", "label": "베이스 · ECMWF", "loc": "베이스 573m", **hb})
    if hp:
        series.append({"id": "peak", "label": "정상 · ECMWF", "loc": "정상 896m", **hp})
    if hg:
        series.append({"id": "base_gfs", "label": "베이스 · GFS", "loc": "베이스 573m", **hg})
    chart = None
    if series and series[0].get("times"):
        chart = {
            "type": "hourly",
            "title": "시간대별 기온 · 돌풍",
            "times": series[0]["times"],
            "series": series,
        }

    tab = {
        "id": "dec-welli",
        "tab_label": "12/27~30 웰리힐리",
        "tab_sub": "스위트B · 3박",
        "resort": "welli",
        "banner": "assets/banner-welli.jpg",
        "banner_alt": "눈 덮인 슬로프와 소나무 숲, 곤돌라와 정상 전망대가 보이는 웰리힐리파크 겨울 전경",
        "kicker": f"12/27(일) ~ 12/30(수) · 3박 4일",
        "title": "웰리힐리파크",
        "stay": "스위트B",
        "date_start": TRIP_DEC_DATES[0],
        "date_end": TRIP_DEC_DATES[-1],
        "signal": signal,
        "items": items,
        "highlights": highlights,
        "apple_key": "welli",
        "apple_place": "웰리힐리 베이스 (37.486, 128.248)",
        "chart": chart,
        "ensemble": ensemble_table,
        "footnote": "확률 = 앙상블 멤버 중 조건 충족 비율 · 중앙값 = 멤버 값 중앙값 · 돌풍 15m/s=54km/h · 20m/s=72km/h · 웰리힐리파크 베이스 573m(37.486, 128.248) · 정상 896m(37.480, 128.244)",
        "primary_model": primary_model,
    }
    return tab


def build_jan_shared(ensemble, prev=None):
    prev_tab = prev_tab_by_id(prev, "jan-high1")
    prev_shared = (prev or {}).get("jan_shared") or {}
    gfs_hi = stats_for_dates(ensemble.get("high1_base_gfs", {}).get("daily"), TRIP_JAN_DATES)
    gfs_peak = stats_for_dates(ensemble.get("high1_peak_gfs", {}).get("daily"), TRIP_JAN_DATES)
    if not gfs_hi:
        prev_locs = ((prev_shared.get("gfs_table") or {}).get("locs") or [])
        if prev_locs and prev_locs[0].get("days"):
            gfs_hi = list(prev_locs[0]["days"])
        elif prev_tab:
            gfs_hi = prev_ensemble_days(prev_tab, "gfs", "high1_base")
    if not gfs_peak:
        prev_chart = (prev_tab or {}).get("chart") or {}
        compare = prev_chart.get("compare") or {}
        if compare.get("dates") and compare.get("tmin_med"):
            gfs_peak = []
            for i, date in enumerate(compare.get("dates") or []):
                if date not in TRIP_JAN_DATES:
                    continue
                gfs_peak.append({
                    "date": date,
                    "tmin_med": (compare.get("tmin_med") or [None])[i] if i < len(compare.get("tmin_med") or []) else None,
                    "tmax_med": (compare.get("tmax_med") or [None])[i] if i < len(compare.get("tmax_med") or []) else None,
                    "cold15_pct": None,
                    "gust15_pct": None,
                })
            if not any(d.get("tmin_med") is not None for d in gfs_peak):
                gfs_peak = []
        if not gfs_peak and prev_tab:
            # 이전 탭 항목의 기온 신호가 있으면 최소한 이전 일별 표를 유지
            gfs_peak = list(gfs_hi)

    # 차트용 일별 시계열 (1/1 ~ 1/22 범위에서 API가 준 날짜 전부)
    def series_range(daily):
        if not daily:
            return []
        times = [t for t in daily.get("time", []) if JAN_CHART_START <= t <= JAN_CHART_END]
        return stats_for_dates(daily, times)

    hi_series = series_range(ensemble.get("high1_base_gfs", {}).get("daily"))
    hi_peak_series = series_range(ensemble.get("high1_peak_gfs", {}).get("daily"))
    if not hi_series and prev_tab and (prev_tab.get("chart") or {}).get("days"):
        hi_series = list(prev_tab["chart"]["days"])
    if not hi_peak_series and prev_tab:
        compare = ((prev_tab.get("chart") or {}).get("compare") or {})
        dates = compare.get("dates") or []
        tmins = compare.get("tmin_med") or []
        tmaxs = compare.get("tmax_med") or []
        hi_peak_series = [
            {"date": d, "tmin_med": tmins[i] if i < len(tmins) else None, "tmax_med": tmaxs[i] if i < len(tmaxs) else None}
            for i, d in enumerate(dates)
        ]

    # 하이라이트
    highlights = []
    if gfs_hi:
        tmins = [d["tmin_med"] for d in gfs_hi if d.get("tmin_med") is not None]
        tmaxs = [d["tmax_med"] for d in gfs_hi if d.get("tmax_med") is not None]
        if tmins and tmaxs:
            highlights.append({
                "icon": "❄️",
                "text": f"GFS 1/10~13 · 최저 중앙값 {min(tmins):.1f}~{max(tmins):.1f}°C · 최고 {min(tmaxs):.1f}~{max(tmaxs):.1f}°C",
            })
        prcp = [d["precip_pct"] for d in gfs_hi if d.get("precip_pct") is not None]
        rain = [d["rain_risk_pct"] for d in gfs_hi if d.get("rain_risk_pct") is not None]
        if prcp and rain:
            highlights.append({
                "icon": "🌧️",
                "text": f"강수 ≥1mm {min(prcp)}~{max(prcp)}% · 비 섞임 위험 {min(rain)}~{max(rain)}% → 1월 초 단기예보 확인",
            })

    clim = {c["key"]: c for c in CLIMATOLOGY_10Y["locations"]}
    hi_base = clim["high1_base"]
    hi_peak = clim["high1_peak"]
    hi_gust_loc = hi_peak if hi_peak["gust15_pct"] >= hi_base["gust15_pct"] else hi_base
    highlights.append({
        "icon": "💨",
        "text": f"10년 실측 돌풍 15m/s↑ · 하이원 정상 {hi_peak['gust15_pct']}% · 베이스 {hi_base['gust15_pct']}% (최대 {hi_gust_loc['gust_max_ms']}m/s)",
    })
    highlights.append({
        "icon": "🏔️",
        "text": f"10년 실측 영상 3°C↑ · 하이원 정상 {hi_peak['warm3_pct']}% · 베이스 {hi_base['warm3_pct']}%",
    })

    jan_shared = {
        "gfs_table": {
            "title": "GFS 31개 앙상블 · 35일 예보",
            "members": 31,
            "dates": TRIP_JAN_DATES,
            "locs": [
                {"key": "high1_base", "label": "하이원", "elevation_m": LOCATIONS["high1_base"]["elevation_m"], "days": gfs_hi},
            ],
        },
        "climatology": CLIMATOLOGY_10Y,
        "highlights": highlights,
        "kma_outlook_url": KMA_OUTLOOK_URL,
        "kma_note": "기상청 1개월 전망은 매주 목요일 발표",
        "next_update_note": "6시간마다 자동 갱신 · 1/10~13은 1월 1일 전후 단기·중기예보가 나오면 정확도가 크게 올라갑니다.",
    }
    return jan_shared, hi_series, hi_peak_series, gfs_hi, gfs_peak


def build_jan_tab(jan_shared, hi_series, hi_peak_series, gfs_hi, gfs_peak, prev_tab=None):
    """1/10~13 하이원 탭"""
    clim = {c["key"]: c for c in CLIMATOLOGY_10Y["locations"]}
    gfs_days = gfs_hi
    gfs_peak_days = gfs_peak
    series = hi_series
    other_series = hi_peak_series
    other_label = "하이원 정상"
    clim_locs = [clim["high1_base"], clim["high1_peak"]]
    tab_id, tab_label, tab_sub = "jan-high1", "1/10~13 하이원", "힐콘도·취소 ~1/2·3"
    stay, cancel = "힐콘도", "무료취소 ~1/2 · 1/3"
    banner, banner_alt = "assets/banner-high1.jpg", "눈 덮인 설산과 슬로프, 곤돌라가 보이는 겨울 스키장 전경"
    title = "하이원"

    # --- 항목별 신호 ---
    snow = snow_item(gfs_days)
    temp = temp_item(gfs_peak_days if gfs_peak_days else gfs_days, site_label="정상" if gfs_peak_days else "")

    if not gfs_days:
        wind = make_item("wind", "💨", "강풍·운휴", "nodata", "—", "데이터 없음", "강풍")
        items = [snow, temp, wind]
        signal = combine_signal(items)
        chart = None
        if prev_tab and prev_tab.get("chart"):
            chart = prev_tab.get("chart")
        tab = {
            "id": tab_id,
            "tab_label": tab_label,
            "tab_sub": tab_sub,
            "resort": "high1",
            "banner": banner,
            "banner_alt": banner_alt,
            "kicker": "1/10(일) ~ 1/13(수) · 3박 4일",
            "title": title,
            "stay": stay,
            "cancel": cancel,
            "date_start": TRIP_JAN_DATES[0],
            "date_end": TRIP_JAN_DATES[-1],
            "signal": signal,
            "items": items,
            "highlights": jan_shared["highlights"],
            "apple_key": "high1",
            "chart": chart,
            "ensemble": None,
            "footnote": "확률 = GFS 31앙상블 멤버 중 조건 충족 비율 · 실측 = 2016~2025년 1월 10~13일 ERA5 40일 표본",
        }
        return tab

    fc_g15 = _max_of(gfs_days, "gust15_pct") or 0
    fc_gmed = _max_of(gfs_days, "gust_med_ms") or 0
    clim_g = max(c["gust15_pct"] for c in clim_locs)
    clim_g_loc = max(clim_locs, key=lambda c: c["gust15_pct"])
    if fc_g15 >= 80 or clim_g >= 80:
        wlvl = "danger"
    elif fc_g15 >= CAUTION_GUST_PCT or clim_g >= CAUTION_CLIM_GUST_PCT:
        wlvl = "caution"
    else:
        wlvl = "good"
    if wlvl == "caution" and clim_g >= CAUTION_CLIM_GUST_PCT and fc_g15 < CAUTION_GUST_PCT:
        wind = make_item(
            "wind", "💨", "강풍·운휴", wlvl,
            f"실측 {clim_g}%",
            f"10년 돌풍 15m/s↑ {clim_g_loc['gust15_days']}/40일 · 최대 {clim_g_loc['gust_max_ms']}m/s",
            "강풍",
        )
    elif wlvl == "good":
        wind = make_item(
            "wind", "💨", "강풍·운휴", wlvl,
            "변수 낮음",
            f"GFS 돌풍 15m/s↑ 최대 {fc_g15}% · 10년 실측 {clim_g}%",
            "강풍",
        )
    else:
        wind = make_item(
            "wind", "💨", "강풍·운휴", wlvl,
            f"돌풍 {fc_gmed:.1f}m/s",
            f"GFS 15m/s↑ {fc_g15}% · 10년 실측 {clim_g}%",
            "강풍",
        )

    items = [snow, temp, wind]
    signal = combine_signal(items)

    # --- 일별 차트 (기온 범위 + 강풍 확률) ---
    chart = None
    trip_hi = next((d for d in series if d["date"] == TRIP_JAN_DATES[0]), None)
    if series and trip_hi:
        chart = {
            "type": "daily",
            "title": "일별 기온 범위 · 강풍 확률 (GFS 31앙상블)",
            "dates": [d["date"] for d in series],
            "days": series,
            "trip_start": TRIP_JAN_DATES[0],
            "trip_end": TRIP_JAN_DATES[-1],
            "compare": {
                "label": other_label,
                "dates": [d["date"] for d in other_series],
                "tmin_med": [d["tmin_med"] for d in other_series],
                "tmax_med": [d["tmax_med"] for d in other_series],
            },
            "resort_label": title,
        }

    tab = {
        "id": tab_id,
        "tab_label": tab_label,
        "tab_sub": tab_sub,
        "resort": "high1",
        "banner": banner,
        "banner_alt": banner_alt,
        "kicker": "1/10(일) ~ 1/13(수) · 3박 4일",
        "title": title,
        "stay": stay,
        "cancel": cancel,
        "date_start": TRIP_JAN_DATES[0],
        "date_end": TRIP_JAN_DATES[-1],
        "signal": signal,
        "items": items,
        "highlights": jan_shared["highlights"],
        "apple_key": "high1",
        "chart": chart,
        "ensemble": None,
        "footnote": "확률 = GFS 31앙상블 멤버 중 조건 충족 비율 · 실측 = 2016~2025년 1월 10~13일 ERA5 40일 표본",
    }
    return tab


# --------------------------------------------------------------------------
def main():
    now_utc = datetime.now(timezone.utc).replace(microsecond=0)
    now_kst = now_utc.astimezone(KST)

    prev = {}
    if DATA_PATH.exists():
        try:
            prev = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"[warn] could not parse existing {DATA_PATH}: {e}", file=sys.stderr)
    apple = prev.get("apple_weather")
    if isinstance(apple, dict):
        # 모나용평 탭 제거로 더 이상 쓰지 않는 키는 정리
        apple = {k: v for k, v in apple.items() if k in APPLE_KEYS}

    errors = []
    ensemble = {}
    ensemble_failures = 0
    # ECMWF: 14일까지, GFS: 35일까지 (12/27~30 첫 탭은 웰리힐리, 1/10~13 탭은 하이원 GFS)
    for loc_key, model, days, tag in (
        ("welli_base", "ecmwf_ifs025", 14, "welli_base"),
        ("welli_peak", "ecmwf_ifs025", 14, "welli_peak"),
        ("welli_base", "gfs_seamless", 35, "welli_base_gfs"),
        ("welli_peak", "gfs_seamless", 35, "welli_peak_gfs"),
        ("high1_base", "gfs_seamless", 35, "high1_base_gfs"),
        ("high1_peak", "gfs_seamless", 35, "high1_peak_gfs"),
    ):
        try:
            resp = fetch_ensemble(loc_key, model, days)
            if ensemble_payload_ok(resp):
                ensemble[tag] = resp
            else:
                ensemble_failures += 1
                msg = f"ensemble {loc_key}/{model}: empty payload"
                print(f"[warn] {msg}", file=sys.stderr)
                errors.append(msg)
        except Exception as e:  # noqa: BLE001
            ensemble_failures += 1
            msg = f"ensemble {loc_key}/{model}: {e}"
            print(f"[warn] {msg}", file=sys.stderr)
            errors.append(msg)

    # 12/27~30 시간별 (ECMWF 베이스·정상, GFS 베이스) — 웰리힐리파크
    hourly = {}
    today_kst = now_kst.date().isoformat()
    hourly_expected = today_kst <= TRIP_DEC_DATES[-1]
    if hourly_expected:
        start = max(TRIP_DEC_DATES[0], today_kst)
        for loc_key, model, tag in (
            ("welli_base", "ecmwf_ifs025", "welli_base_ecmwf"),
            ("welli_peak", "ecmwf_ifs025", "welli_peak_ecmwf"),
            ("welli_base", "gfs_seamless", "welli_base_gfs"),
        ):
            try:
                resp = fetch_hourly(loc_key, model, start, TRIP_DEC_DATES[-1])
                s = hourly_series(resp) if hourly_payload_ok(resp) else None
                if s:
                    hourly[tag] = s
                else:
                    msg = f"hourly {loc_key}/{model}: empty payload"
                    print(f"[warn] {msg}", file=sys.stderr)
                    errors.append(msg)
            except Exception as e:  # noqa: BLE001
                msg = f"hourly {loc_key}/{model}: {e}"
                print(f"[warn] {msg}", file=sys.stderr)
                errors.append(msg)

    # 🏂 X6+ 6개 스키장 09~17시 시간별 (ECMWF · GFS)
    x6_om = {}
    x6_expected = today_kst <= TRIP_DEC_DATES[-1]
    if x6_expected:
        x6_start = max(TRIP_DEC_DATES[0], today_kst)
        for key in X6_ORDER:
            meta = X6_RESORTS[key]
            got = {}
            for model, tag in X6_MODELS:
                try:
                    resp = fetch_x6_hourly(meta["lat"], meta["lon"], model, x6_start, TRIP_DEC_DATES[-1])
                    if hourly_payload_ok(resp):
                        got[tag] = resp
                    else:
                        msg = f"x6 hourly {key}/{model}: empty payload"
                        print(f"[warn] {msg}", file=sys.stderr)
                        errors.append(msg)
                except Exception as e:  # noqa: BLE001
                    msg = f"x6 hourly {key}/{model}: {e}"
                    print(f"[warn] {msg}", file=sys.stderr)
                    errors.append(msg)
            if got:
                x6_om[key] = got

    x6_any = any(x6_om.values())
    if not ensemble and not hourly and not x6_any:
        print("[error] all upstream requests failed; keeping existing data/weather.json", file=sys.stderr)
        return 1

    prev_dec = prev_tab_by_id(prev, "dec-welli")
    prev_jan = prev_tab_by_id(prev, "jan-high1")
    dec_tab = build_dec_tab(ensemble, hourly, bool(apple), now_kst, errors, prev_tab=prev_dec)
    jan_shared, hi_series, hi_peak_series, gfs_hi, gfs_peak = build_jan_shared(ensemble, prev=prev)
    jan_hi_tab = build_jan_tab(jan_shared, hi_series, hi_peak_series, gfs_hi, gfs_peak, prev_tab=prev_jan)
    x6_compare = build_x6_compare(x6_om, prev.get("x6_compare"), now_kst, errors)

    def _ensemble_day_count(tab):
        total = 0
        for model in ((tab or {}).get("ensemble") or {}).get("models") or []:
            for loc in model.get("locs") or []:
                total += len(loc.get("days") or [])
        return total

    # 앙상블이 비었는데 이전 탭이 있으면 탭 전체를 보존한다
    if _ensemble_day_count(dec_tab) == 0 and prev_dec and _ensemble_day_count(prev_dec) > 0:
        dec_tab = prev_dec
    jan_days = (((prev.get("jan_shared") or {}).get("gfs_table") or {}).get("locs") or [{}])
    new_jan_days = (((jan_shared.get("gfs_table") or {}).get("locs") or [{}])[0].get("days") or [])
    prev_jan_days = (jan_days[0].get("days") or []) if jan_days else []
    jan_sources_failed = ("high1_base_gfs" not in ensemble) or ("high1_peak_gfs" not in ensemble)
    jan_covers_trip = all(
        d in (((ensemble.get("high1_base_gfs") or {}).get("daily") or {}).get("time") or [])
        for d in TRIP_JAN_DATES
    )
    if (not new_jan_days or jan_sources_failed or not jan_covers_trip) and prev_jan_days:
        jan_shared = prev.get("jan_shared") or jan_shared
        if prev_jan:
            jan_hi_tab = prev_jan

    welli_keys = ("welli_base", "welli_peak", "welli_base_gfs", "welli_peak_gfs")
    hourly_keys = ("welli_base_ecmwf", "welli_peak_ecmwf", "welli_base_gfs")
    dec_fallback = any(k not in ensemble for k in welli_keys)
    if hourly_expected and any(k not in hourly for k in hourly_keys) and (prev_dec or {}).get("chart"):
        dec_fallback = True
    if dec_fallback and prev_dec:
        dec_tab = mark_tab_stale(dec_tab, prev_dec, prev)
    else:
        dec_tab = mark_tab_fresh(dec_tab, now_kst)

    def _covers_trip(resp, dates):
        times = ((resp or {}).get("daily") or {}).get("time") or []
        return all(d in times for d in dates)

    jan_fallback = (
        jan_sources_failed
        or not new_jan_days
        or not _covers_trip(ensemble.get("high1_base_gfs"), TRIP_JAN_DATES)
    )
    if jan_fallback and prev_jan:
        jan_hi_tab = mark_tab_stale(jan_hi_tab, prev_jan, prev)
    else:
        jan_hi_tab = mark_tab_fresh(jan_hi_tab, now_kst)

    data = {
        "schema_version": 2,
        "generated_at_kst": now_kst.isoformat(),
        "generated_at_utc": now_utc.isoformat().replace("+00:00", "Z"),
        "schedule": {"cron_utc": "25 0,6,12,18 * * *", "interval_hours": 6, "kst_times": ["03:25", "09:25", "15:25", "21:25"]},
        "sources": {
            "open_meteo_url": "https://open-meteo.com/",
            "apple_attribution": ATTR_APPLE,
            "kma_outlook_url": KMA_OUTLOOK_URL,
            "climatology": {"label": CLIMATOLOGY_10Y["period"], "source": CLIMATOLOGY_10Y["source"], "as_of": CLIMATOLOGY_10Y["as_of"]},
        },
        "errors": errors,
        "apple_weather": apple,
        "cctv": CCTV,
        "jan_lodging": JAN_LODGING,
        "tabs": [dec_tab, jan_hi_tab],
        "jan_shared": jan_shared,
        "x6_compare": x6_compare,
    }

    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(DATA_PATH)

    size = DATA_PATH.stat().st_size
    print(f"[ok] wrote {DATA_PATH} ({size:,} bytes) @ {now_kst.isoformat()}")
    print(f"[ok] errors: {len(errors)}")
    for t in data["tabs"]:
        print(f"  - {t['id']}: {t['signal']['emoji']} {t['signal']['label']} · {t['signal']['text']}")
    for r in x6_compare.get("resorts", []):
        s = r.get("summary") or {}
        stale = " · stale" if r.get("stale") else ""
        print(
            f"  - x6 {r['key']}: {r['signal']['emoji']} {r['signal']['label']} · "
            f"최저 {s.get('tmin')}°C · 체감 {s.get('feels_min')}°C · 돌풍 {s.get('gust_max')}m/s · "
            f"{r['signal']['text']}{stale}"
        )

    dec_days_ok = _ensemble_day_count(dec_tab) > 0
    jan_days_ok = bool((((jan_shared.get("gfs_table") or {}).get("locs") or [{}])[0].get("days") or []))
    x6_count_ok = len(x6_compare.get("resorts") or []) == len(X6_ORDER)
    critical_missing = (not ensemble) or (not dec_days_ok) or (not jan_days_ok) or (x6_expected and not x6_count_ok)
    if critical_missing:
        print("[error] critical forecast data missing after update", file=sys.stderr)
        return 1
    if ensemble_failures and not ensemble:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
