#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ski-weather 회귀 테스트: 실패 주입, 워크플로 위치, 프런트엔드 안전장치."""
from __future__ import annotations

import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
SCRIPTS = ROOT / "scripts"
DATA_PATH = ROOT / "data" / "weather.json"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPTS))

import update_weather as uw  # noqa: E402


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


ENSEMBLE_OK = _load("ensemble_welli_base_ecmwf.json")
HOURLY_OK = _load("hourly_welli_base_ecmwf.json")
X6_OK = _load("x6_jisan_ecmwf.json")
EMPTY_ENSEMBLE = {"daily": {"time": []}}
EMPTY_HOURLY = {"hourly": {"time": []}}


def _ensemble_day_counts(tab):
    counts = []
    for model in ((tab or {}).get("ensemble") or {}).get("models") or []:
        for loc in model.get("locs") or []:
            counts.append(len(loc.get("days") or []))
    return counts


class WeatherUpdateRegressionTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.data_path = Path(self._tmpdir.name) / "weather.json"
        shutil.copy2(DATA_PATH, self.data_path)
        self.prev = json.loads(self.data_path.read_text(encoding="utf-8"))
        self._orig_data_path = uw.DATA_PATH
        uw.DATA_PATH = self.data_path

    def tearDown(self):
        uw.DATA_PATH = self._orig_data_path
        self._tmpdir.cleanup()

    def _read(self):
        return json.loads(self.data_path.read_text(encoding="utf-8"))

    def _ok_fetchers(self):
        return (
            patch.object(uw, "fetch_ensemble", return_value=ENSEMBLE_OK),
            patch.object(uw, "fetch_hourly", return_value=HOURLY_OK),
            patch.object(uw, "fetch_x6_hourly", return_value=X6_OK),
        )

    def test_python_compiles(self):
        py_compile.compile(str(SCRIPTS / "update_weather.py"), doraise=True)
        py_compile.compile(str(SCRIPTS / "update_apple_weather.py"), doraise=True)

    def test_full_api_failure_preserves_forecast_and_exits_nonzero(self):
        def boom(*_a, **_k):
            raise RuntimeError("injected full API failure")

        with patch.object(uw, "fetch_ensemble", side_effect=boom), patch.object(
            uw, "fetch_hourly", side_effect=boom
        ), patch.object(uw, "fetch_x6_hourly", side_effect=boom):
            rc = uw.main()

        after = self._read()
        self.assertNotEqual(rc, 0)
        self.assertEqual(after["generated_at_kst"], self.prev["generated_at_kst"])
        self.assertEqual(after["tabs"][0]["signal"]["level"], "danger")
        self.assertNotEqual(after["tabs"][0]["signal"]["label"], "양호")
        self.assertEqual(_ensemble_day_counts(after["tabs"][0]), _ensemble_day_counts(self.prev["tabs"][0]))
        self.assertTrue(all(n > 0 for n in _ensemble_day_counts(after["tabs"][0])))
        self.assertEqual(len(after["x6_compare"]["resorts"]), 6)
        self.assertEqual(
            len(after["jan_shared"]["gfs_table"]["locs"][0]["days"]),
            len(self.prev["jan_shared"]["gfs_table"]["locs"][0]["days"]),
        )

    def test_empty_ensemble_preserves_forecast_and_exits_nonzero(self):
        with patch.object(uw, "fetch_ensemble", return_value=EMPTY_ENSEMBLE), patch.object(
            uw, "fetch_hourly", return_value=HOURLY_OK
        ), patch.object(uw, "fetch_x6_hourly", return_value=X6_OK):
            rc = uw.main()

        after = self._read()
        self.assertNotEqual(rc, 0)
        self.assertEqual(after["tabs"][0]["signal"]["level"], self.prev["tabs"][0]["signal"]["level"])
        self.assertEqual(after["tabs"][0]["signal"]["level"], "danger")
        self.assertNotEqual(after["tabs"][0]["signal"].get("label"), "양호")
        self.assertEqual(_ensemble_day_counts(after["tabs"][0]), [4, 4, 4, 4])
        self.assertEqual(len(after["jan_shared"]["gfs_table"]["locs"][0]["days"]), 4)
        self.assertEqual(after["tabs"][0]["items"][1]["level"], "danger")

    def test_empty_payload_helpers_and_nodata_signal(self):
        self.assertFalse(uw.ensemble_payload_ok(EMPTY_ENSEMBLE))
        self.assertFalse(uw.hourly_payload_ok(EMPTY_HOURLY))
        self.assertTrue(uw.ensemble_payload_ok(ENSEMBLE_OK))
        self.assertTrue(uw.hourly_payload_ok(HOURLY_OK))
        snow = uw.snow_item([])
        temp = uw.temp_item([])
        wind = uw.wind_item_forecast([])
        signal = uw.combine_signal([snow, temp, wind])
        self.assertEqual(snow["level"], "nodata")
        self.assertEqual(temp["level"], "nodata")
        self.assertEqual(wind["level"], "nodata")
        self.assertEqual(signal["level"], "nodata")
        self.assertNotEqual(signal["label"], "양호")
        self.assertEqual(uw.x6_day_signal(None)[0], "nodata")

    def test_partial_station_failure_keeps_previous_values(self):
        def fetch_ensemble(loc_key, model, forecast_days):
            if loc_key == "welli_base":
                raise RuntimeError("injected welli_base failure")
            return ENSEMBLE_OK

        with patch.object(uw, "fetch_ensemble", side_effect=fetch_ensemble), patch.object(
            uw, "fetch_hourly", return_value=HOURLY_OK
        ), patch.object(uw, "fetch_x6_hourly", return_value=X6_OK):
            rc = uw.main()

        after = self._read()
        self.assertEqual(rc, 0)
        self.assertEqual(_ensemble_day_counts(after["tabs"][0]), [4, 4, 4, 4])
        items = {it["key"]: it for it in after["tabs"][0]["items"]}
        self.assertNotEqual(items["wind"]["detail"], "데이터 없음")
        self.assertEqual(items["wind"]["level"], self.prev["tabs"][0]["items"][2]["level"])
        self.assertEqual(after["tabs"][0]["signal"]["level"], "danger")
        self.assertIn("강풍", after["tabs"][0]["signal"]["text"])
        self.assertTrue(after["tabs"][0].get("stale"))
        self.assertEqual(after["tabs"][0].get("stale_from_kst"), self.prev["generated_at_kst"])
        self.assertEqual(after["tabs"][0].get("updated_at_kst"), self.prev["generated_at_kst"])

        # 하이원 GFS 실패 시 1월 탭 이전 값 보존
        shutil.copy2(DATA_PATH, self.data_path)
        self.prev = json.loads(self.data_path.read_text(encoding="utf-8"))

        def fetch_high1(loc_key, model, forecast_days):
            if loc_key.startswith("high1"):
                raise RuntimeError("injected high1 failure")
            return ENSEMBLE_OK

        with patch.object(uw, "fetch_ensemble", side_effect=fetch_high1), patch.object(
            uw, "fetch_hourly", return_value=HOURLY_OK
        ), patch.object(uw, "fetch_x6_hourly", return_value=X6_OK):
            rc = uw.main()

        after = self._read()
        self.assertEqual(rc, 0)
        self.assertEqual(len(after["jan_shared"]["gfs_table"]["locs"][0]["days"]), 4)
        self.assertIsNotNone(after["tabs"][1].get("chart"))
        self.assertEqual(after["tabs"][1]["signal"]["level"], self.prev["tabs"][1]["signal"]["level"])
        jan_items = {it["key"]: it for it in after["tabs"][1]["items"]}
        self.assertNotEqual(jan_items["temp"]["detail"], "데이터 없음")
        self.assertTrue(after["tabs"][1].get("stale"))
        self.assertEqual(after["tabs"][1].get("stale_from_kst"), self.prev["generated_at_kst"])
        self.assertEqual(after["tabs"][1].get("updated_at_kst"), self.prev["generated_at_kst"])
        self.assertFalse(after["tabs"][0].get("stale"))

    def test_single_resort_failure_keeps_six_resorts_with_stale(self):
        def fetch_x6(lat, lon, model, start_date, end_date):
            if abs(lat - 37.216) < 1e-6 and abs(lon - 127.345) < 1e-6:
                raise RuntimeError("injected jisan failure")
            return X6_OK

        with patch.object(uw, "fetch_ensemble", return_value=ENSEMBLE_OK), patch.object(
            uw, "fetch_hourly", return_value=HOURLY_OK
        ), patch.object(uw, "fetch_x6_hourly", side_effect=fetch_x6):
            rc = uw.main()

        after = self._read()
        resorts = after["x6_compare"]["resorts"]
        self.assertEqual(rc, 0)
        self.assertEqual(len(resorts), 6)
        self.assertEqual([r["key"] for r in resorts], uw.X6_ORDER)
        jisan = next(r for r in resorts if r["key"] == "jisan")
        self.assertTrue(jisan.get("stale"))
        prev_jisan = next(r for r in self.prev["x6_compare"]["resorts"] if r["key"] == "jisan")
        self.assertEqual(jisan["signal"]["level"], prev_jisan["signal"]["level"])
        self.assertEqual(len(jisan.get("days") or []), len(prev_jisan.get("days") or []))

    def test_fresh_success_clears_tab_stale_flag(self):
        with patch.object(uw, "fetch_ensemble", return_value=ENSEMBLE_OK), patch.object(
            uw, "fetch_hourly", return_value=HOURLY_OK
        ), patch.object(uw, "fetch_x6_hourly", return_value=X6_OK):
            rc = uw.main()
        after = self._read()
        self.assertEqual(rc, 0)
        # 14일 ECMWF fixture 는 1월 여행일을 담지 않으므로 하이원 탭은 이전 값으로 남을 수 있다.
        self.assertIn("stale", after["tabs"][0])
        if all(
            d in (((ENSEMBLE_OK.get("daily") or {}).get("time") or []))
            for d in uw.TRIP_DEC_DATES
        ):
            self.assertFalse(after["tabs"][0].get("stale"))
            self.assertTrue(after["tabs"][0].get("updated_at_kst"))
            self.assertNotEqual(after["tabs"][0].get("updated_at_kst"), self.prev["generated_at_kst"])


class StaticAndFrontendTest(unittest.TestCase):
    def test_workflow_yaml_lives_only_under_github_workflows(self):
        allowed = REPO / ".github" / "workflows"
        self.assertTrue((allowed / "ski-weather-update.yml").is_file())
        leftovers = []
        for path in REPO.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in {".yml", ".yaml"}:
                continue
            if "node_modules" in path.parts or ".git" in path.parts:
                continue
            if allowed in path.parents or path.parent == allowed:
                continue
            leftovers.append(str(path.relative_to(REPO)))
        self.assertEqual(leftovers, [], f"workflow YAML outside .github/workflows: {leftovers}")
        text = (allowed / "ski-weather-update.yml").read_text(encoding="utf-8")
        self.assertIn("python3 ski-weather/scripts/update_weather.py", text)
        self.assertIn("25 0,6,12,18 * * *", text)
        self.assertIn("concurrency:", text)
        self.assertIn("git fetch origin main", text)
        self.assertIn("git push origin HEAD:main", text)
        self.assertNotIn("force", text.lower())
        self.assertNotIn("--force", text)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(".github/workflows/ski-weather-update.yml", readme)
        self.assertNotIn("이 파일을 저장소 루트의 `.github/workflows/` 로 옮기면", readme)

    def test_inline_js_syntax(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        start = html.find("<script>")
        end = html.rfind("</script>")
        self.assertGreater(start, 0)
        script = html[start + len("<script>") : end]
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tmp:
            tmp.write(script)
            tmp_path = tmp.name
        try:
            proc = subprocess.run(["node", "--check", tmp_path], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        finally:
            os.unlink(tmp_path)

    def test_weekday_uses_utc_in_los_angeles(self):
        env = os.environ.copy()
        env["TZ"] = "America/Los_Angeles"
        proc = subprocess.run(
            ["node", str(Path(__file__).resolve().parent / "test_frontend.cjs")],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("2026-12-27 is Sunday", proc.stdout)

    def test_javascript_urls_are_neutralized(self):
        proc = subprocess.run(
            ["node", str(Path(__file__).resolve().parent / "test_frontend.cjs")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("mdLink neutralizes javascript: URL", proc.stdout)
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn("getUTCDay()", html)
        self.assertNotIn("isoToDate(iso).getDay()", html)
        self.assertIn("function safeUrl(", html)
        self.assertIn("function staleBadgeText(", html)
        self.assertIn("이전 값", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
