#!/usr/bin/env bash
set -uo pipefail

# ==============================================================================
# StarFinder CLI Diagnostic Runner
# Uso:
#   ./tests/run_all.sh
#   ./tests/run_all.sh --interactive   (include test_mpu_orientation.py)
# ==============================================================================

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${TESTS_DIR}/.." && pwd)"
VENV_PY="${REPO_ROOT}/pi-server/venv/bin/python"

if [[ -x "${VENV_PY}" ]]; then
  PYTHON_BIN="${VENV_PY}"
else
  PYTHON_BIN="$(command -v python3 || command -v python)"
fi

INTERACTIVE=0
for arg in "$@"; do
  case "${arg}" in
    --interactive|--orientation)
      INTERACTIVE=1
      ;;
  esac
done

declare -a NAMES=()
declare -a STATUSES=()

run_step() {
  local label="$1"
  shift
  echo ""
  echo "------------------------------------------------------------------"
  echo "Esecuzione: ${label}"
  echo "------------------------------------------------------------------"
  "${PYTHON_BIN}" "$@"
  local rc=$?
  NAMES+=("${label}")
  if [[ "${rc}" -eq 0 ]]; then
    STATUSES+=("PASS")
  elif [[ "${rc}" -eq 2 ]]; then
    STATUSES+=("SKIP")
  else
    STATUSES+=("FAIL")
  fi
}

run_step "PWA HTTP/HTTPS & WebSocket" "${TESTS_DIR}/test_pwa_connection.py"
run_step "MPU-6050 I2C (0x68)" "${TESTS_DIR}/test_mpu6050.py"
run_step "Camera CSI OV5647 (Scatto)" "${TESTS_DIR}/test_camera.py"

if [[ "${INTERACTIVE}" -eq 1 ]]; then
  run_step "MPU-6050 Orientamento Guidato" "${TESTS_DIR}/test_mpu_orientation.py"
fi

echo ""
echo "=================================================================="
echo "  RIEPILOGO TEST DIAGNOSTICI STARFINDER"
echo "=================================================================="
HAS_FAIL=0
for i in "${!NAMES[@]}"; do
  printf "  %-34s [%s]\n" "${NAMES[$i]}" "${STATUSES[$i]}"
  if [[ "${STATUSES[$i]}" == "FAIL" ]]; then
    HAS_FAIL=1
  fi
done
echo "=================================================================="

exit "${HAS_FAIL}"
