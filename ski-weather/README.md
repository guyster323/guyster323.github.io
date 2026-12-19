# ⛷️ 스키장 일정 기상 대시보드 (`ski-weather`)

하이원 · 모나용평 스키 여행 일정을 위한 정적 날씨 대시보드입니다.

- 주소: <https://guyster323.github.io/ski-weather/>
- 데이터: `data/weather.json` — Open-Meteo(ECMWF IFS 51앙상블 · GFS 31앙상블 · 시간별 예보), 최근 10년 ERA5 실측 기후, Apple Weather 10일 예보
- 갱신: `python3 ski-weather/scripts/update_weather.py` (표준 라이브러리만 사용, `apple_weather` 블록은 보존)
- 자동 갱신(6시간마다): `workflows/ski-weather-update.yml` → 이 파일을 저장소 루트의 `.github/workflows/` 로 옮기면 GitHub Actions가 6시간마다 `data/weather.json`을 갱신합니다. (`.github/workflows` 파일 푸시에는 `workflows` 쓰기 권한이 필요합니다.)

이 페이지에는 일정 날짜 · 숙소명 · 무료취소 마감일 · 날씨 정보만 담습니다.
