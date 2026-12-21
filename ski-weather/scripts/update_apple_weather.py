#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
data/weather.json 의 `apple_weather` 블록(Apple Weather 10일 예보)을 `weather` CLI 로 갱신한다.

- 이 스크립트는 Pickle 예약 작업/에이전트 쉘에서만 실행 가능 (`weather` 명령 필요)
- Open-Meteo 데이터 갱신(update_weather.py)과 독립적으로 동작하며, 실패해도 기존 apple_weather 를 보존한다.

실행: python3 ski-weather/scripts/update_apple_weather.py
"""
import json
import subprocess
import sys
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "weather.json"
KST = timezone(timedelta(hours=9))

PLACES = {
    # 1/10~13 하이원 탭용
    "high1": "37.206, 128.836",
    # 🏂 X6+ 시즌권 6개 스키장 비교용 (10일 일별 예보)
    "welli": "37.486, 128.248",
    "alpensia": "37.653, 128.672",
    "elysian": "37.817, 127.587",
    "jisan": "37.216, 127.345",
}


def trim_weather(payload, place):
    d = payload["data"]
    now = {
        k: d.get("now", {}).get(k)
        for k in ("time", "condition", "temperature_c", "feels_like_c", "humidity", "wind_kmh", "wind_direction", "uv_index")
    }
    days = []
    for x in d.get("days", []):
        days.append({
            "date": x.get("date"),
            "weekday": x.get("weekday"),
            "condition": x.get("condition"),
            "high_c": x.get("high_c"),
            "low_c": x.get("low_c"),
            "precipitation_chance": x.get("precipitation_chance"),
            "daytime": {k: (x.get("daytime") or {}).get(k) for k in ("condition", "precipitation_chance", "wind_kmh")},
            "overnight": {k: (x.get("overnight") or {}).get(k) for k in ("condition", "precipitation_chance", "wind_kmh")},
        })
    return {
        "place": place,
        "fetched_at_kst": str(now.get("time") or "") + ":00+09:00",
        "time_zone": d.get("time_zone", "Asia/Seoul"),
        "now": now,
        "days": days,
        "attribution": d.get("attribution"),
    }


def fetch(place):
    out = subprocess.run(["weather", place], capture_output=True, text=True, timeout=90)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout or "weather failed").strip()[:200])
    raw = json.loads(out.stdout)
    if not raw.get("ok"):
        raise RuntimeError(f"weather not ok: {raw.get('message')}")
    return trim_weather(raw, place)


def main():
    if not DATA.exists():
        print(f"[error] missing {DATA}", file=sys.stderr)
        return 1
    data = json.loads(DATA.read_text(encoding="utf-8"))
    aw = data.get("apple_weather") or {}
    changed = False
    # 더 이상 쓰지 않는 키(예: 제거된 탭의 yongpyong) 정리
    for stale_key in [k for k in aw if k not in PLACES]:
        aw.pop(stale_key, None)
        changed = True
    ok = 0
    for key, place in PLACES.items():
        try:
            block = fetch(place)
            ok += 1
            if aw.get(key) != block:
                aw[key] = block
                changed = True
        except Exception as e:  # noqa: BLE001
            print(f"[warn] apple {key}: {e}", file=sys.stderr)
    if ok == 0:
        return 1
    data["apple_weather"] = aw
    if changed:
        tmp = DATA.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        tmp.replace(DATA)
        print("[ok] apple_weather updated")
    else:
        print("[ok] apple_weather unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
