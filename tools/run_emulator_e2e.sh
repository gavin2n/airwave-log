#!/usr/bin/env bash
set -euo pipefail

# Local helper to run Layer 2 Android Emulator instrumented E2E tests against
# the host's Virtual Dual RTL2832U (:1234/:1235) and FastAPI Web Hub (:8765).
#
# Prerequisites:
#   - Running Android Emulator visible in `adb devices`
#   - Python 3 with server/requirements.txt installed
#   - Gradle 8.10+ and Android SDK / NDK installed

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP_DATA="$(mktemp -d -t airwave_emu_e2e_XXXXXX)"
SERVER_PID=""
RTL_PID=""

cleanup() {
  if [[ -n "$SERVER_PID" ]]; then kill "$SERVER_PID" 2>/dev/null || true; fi
  if [[ -n "$RTL_PID" ]]; then kill "$RTL_PID" 2>/dev/null || true; fi
  rm -rf "$TMP_DATA"
}
trap cleanup EXIT

if ! command -v adb >/dev/null 2>&1; then
  echo "ERROR: adb not found on PATH." >&2
  exit 1
fi
if ! adb devices | awk 'NR>1 && $2=="device" {found=1} END {exit !found}'; then
  echo "ERROR: No online Android Emulator detected. Start an AVD in Android Studio first." >&2
  exit 1
fi

echo "[1/4] Starting isolated FastAPI server on 0.0.0.0:8765..."
AIRWAVE_DATA_DIR="$TMP_DATA" AIRWAVE_SEED_DEMO=0 PYTHONPATH="$REPO_ROOT/server" \
  python3 -m uvicorn airwave_server.main:app --host 0.0.0.0 --port 8765 --log-level warning >/tmp/airwave_server.log 2>&1 &
SERVER_PID=$!

echo "[2/4] Starting Virtual Dual RTL2832U on 0.0.0.0:1234/1235..."
python3 "$REPO_ROOT/tools/virtual_rtltcp.py" --host 0.0.0.0 --port1 1234 --port2 1235 --close-call-always >/tmp/virtual_rtl.log 2>&1 &
RTL_PID=$!

SERVER_READY=0
for _ in $(seq 1 40); do
  if curl -sf http://127.0.0.1:8765/api/v1/health >/dev/null 2>&1; then
    SERVER_READY=1
    break
  fi
  sleep 0.5
done
if [[ "$SERVER_READY" -ne 1 ]]; then
  echo "ERROR: FastAPI server failed to start on :8765" >&2
  cat /tmp/airwave_server.log >&2 || true
  if [[ "${GITHUB_ACTIONS:-}" == "true" ]]; then
    echo "::error::FastAPI server failed to start on :8765"
  fi
  exit 1
fi

echo "[3/4] Running Gradle :app:connectedDebugAndroidTest..."
if ! (
  cd "$REPO_ROOT/android"
  gradle :app:connectedDebugAndroidTest --no-daemon --stacktrace \
    -Pandroid.testInstrumentationRunnerArguments.airwave_live_e2e=true
) 2>&1 | tee /tmp/android_e2e.log; then
  if [[ "${GITHUB_ACTIONS:-}" == "true" ]]; then
    grep -E '^(e: |ERROR:|FAILURE:|> Task .* FAILED|Caused by:|CMake Error|INSTRUMENTATION_FAILED|FAILURES|java\.lang\.|org\.junit\.)' /tmp/android_e2e.log | head -n 25 | while IFS= read -r line; do
      echo "::error::$line"
    done || true
    python3 - "$REPO_ROOT/android/app/build/outputs/androidTest-results" <<'PY' || true
import sys, xml.etree.ElementTree as ET
from pathlib import Path
root = Path(sys.argv[1])
for xml_path in sorted(root.rglob("*.xml")):
    try:
        tree = ET.parse(xml_path)
    except Exception:
        continue
    for tc in tree.findall(".//testcase"):
        fail = tc.find("failure")
        if fail is None:
            fail = tc.find("error")
        if fail is not None:
            name = f"{tc.attrib.get('classname', '')}.{tc.attrib.get('name', '')}"
            msg = (fail.attrib.get("message") or fail.text or "").replace("\r", " ").replace("\n", " | ")[:450]
            print(f"::error::FAIL {name}: {msg}")
PY
    if [[ -f /tmp/airwave_server.log ]]; then
      echo "--- server log ---"
      tail -n 30 /tmp/airwave_server.log || true
    fi
    if [[ -f /tmp/virtual_rtl.log ]]; then
      echo "--- virtual_rtl log ---"
      tail -n 30 /tmp/virtual_rtl.log || true
    fi
  fi
  exit 1
fi

echo "[4/4] Verifying synced transmission on host server..."
STATUS_JSON="$(curl -sf http://127.0.0.1:8765/api/v1/sync/status)"
echo "Server status: $STATUS_JSON"
python3 -c 'import json,sys; d=json.loads(sys.argv[1]); assert d["counts"]["transmissions"] >= 1, d; assert d["counts"]["devices"] >= 1, d; print("PASS: Android Emulator synced", d["counts"]["transmissions"], "transmission(s)")' "$STATUS_JSON"
