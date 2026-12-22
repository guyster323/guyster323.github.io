#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$ROOT/.." && pwd)"
cd "$REPO"

python3 -m py_compile ski-weather/scripts/update_weather.py ski-weather/scripts/update_apple_weather.py
python3 - <<'PY'
from pathlib import Path
html = Path("ski-weather/index.html").read_text(encoding="utf-8")
start = html.find("<script>")
end = html.rfind("</script>")
Path("/tmp/ski-weather-inline.js").write_text(html[start + len("<script>"):end], encoding="utf-8")
PY
node --check /tmp/ski-weather-inline.js
TZ=America/Los_Angeles node ski-weather/tests/test_frontend.cjs
python3 ski-weather/tests/test_regression.py
