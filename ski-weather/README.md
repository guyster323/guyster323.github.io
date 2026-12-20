# ⛷️ 스키장 일정 기상 대시보드 (`ski-weather`)

하이원 · 모나용평 · 웰리힐리파크 스키 여행 일정을 위한 정적 날씨 대시보드입니다.

- 첫 번째 탭(`dec-welli`): **12/27~30 웰리힐리파크 · 스위트B(3박)** — 웰리힐리 베이스(37.486, 128.248, 해발 573m) / 정상(37.480, 128.244, 해발 896m) 기준
- 두 번째·세 번째 탭(`jan-high1`, `jan-yongpyong`): 1/10~13 하이원 · 모나용평
- 배너: `assets/banner-welli.jpg` (웰리힐리), `assets/banner-high1.jpg`, `assets/banner-yongpyong.jpg`
- 실시간 CCTV(탭별로 해당 스키장만 표시): 웰리힐리파크 탭 `dec-welli` → 공식 HLS 웹캠 6대(직접 재생) · 하이원 탭 `jan-high1` → HTTPS 보안 정책상 직접 재생 불가(HTTP·1935 포트 전용) → 공식 웹캠 페이지·지점별 창 바로가기 카드 · 모나용평 탭 `jan-yongpyong` → 공식 HLS 웹캠 7대(직접 재생)

- 숙박(탭별): `dec-welli` → 예정 숙소(웰리힐리파크 스위트B) + 「X6+ 시즌권 6곳 주간(09~17시) 날씨 · 숙소 비교」 블록(`x6_compare`, 12/27~30 전용, 이 탭에만 표시) · `jan-high1` → 예정 숙소(하이원 힐콘도) + 1/10~13(3박 · 성인 4인) 하이원리조트 숙소 NOL 현재 예매 가능 여부·최저가 표(`jan_lodging`) · `jan-yongpyong` → 예정 숙소(모나용평 그린피아) + 1/10~13 모나용평 숙소 NOL 현재 예매 가능 여부·최저가 표. 예정 숙소 카드에는 예약 사이트명·결제 금액·결제일을 담지 않습니다.

- 주소: <https://guyster323.github.io/ski-weather/>
- 데이터: `data/weather.json` — Open-Meteo(ECMWF IFS 51앙상블 · GFS 31앙상블 · 시간별 예보), 최근 10년 ERA5 실측 기후, Apple Weather 10일 예보
- 갱신: `python3 ski-weather/scripts/update_weather.py` (표준 라이브러리만 사용, `apple_weather` 블록은 보존)
- 자동 갱신(6시간마다): `workflows/ski-weather-update.yml` → 이 파일을 저장소 루트의 `.github/workflows/` 로 옮기면 GitHub Actions가 6시간마다 `data/weather.json`을 갱신합니다. (`.github/workflows` 파일 푸시에는 `workflows` 쓰기 권한이 필요합니다.)

이 페이지에는 일정 날짜 · 숙소명 · 무료취소 마감일 · 날씨 정보만 담습니다.

## 🏂 X6+ 시즌권 6개 스키장 비교 (`x6_compare`)

12/27~30 첫 번째 탭에 「🏂 X6+ 시즌권 6곳 주간(09~17시) 날씨 · 숙소 비교」 블록을 표시합니다.

- 대상: 하이원리조트 · 모나용평 · 웰리힐리파크 · 알펜시아 리조트 · 엘리시안 강촌 · 지산 포레스트 리조트
- 날씨: `update_weather.py`가 6시간마다 Open-Meteo 시간별 예보(ECMWF IFS 025 · GFS seamless)로 12/27~30 09:00~17:00 KST 구간을 갱신 (최저·최고·평균기온, 최저 체감, 최대 풍속·돌풍, 강수·적설, 하늘, 신호등)
- 숙소: `weather.json`의 `x6_compare.lodging`에 보존되는 기준 시점 스냅샷 (성인 4인 · 12/27~30 3박 · 스키장 내 리조트만 · 즉시 예매 가능 최저가 상위 3곳 가격 표시, 나머지는 `—`). 개인정보·예약 계정 정보 없음, 자동 갱신 대상 아님
- Apple Weather: `update_apple_weather.py`가 6개 스키장 10일 일별 예보도 함께 갱신 (`apple_weather`의 `welli` · `alpensia` · `elysian` · `jisan` 키 추가)
