#!/usr/bin/env bash
set -uo pipefail

# ==============================================================================
# StarFinder CLI Diagnostic Runner (Orchestrazione automatica starfinder.service)
# Uso:
#   ./tests/run_all.sh
#   ./tests/run_all.sh --interactive   (include test_mpu_orientation.py)
#   ./tests/run_all.sh --axes          (include test_imu_axes.py — verifica fisica assi Dobson)
# ==============================================================================

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${TESTS_DIR}/.." && pwd)"
VENV_PY="${REPO_ROOT}/pi-server/venv/bin/python"
SERVICE_NAME="starfinder.service"

if [[ -x "${VENV_PY}" ]]; then
  PYTHON_BIN="${VENV_PY}"
else
  PYTHON_BIN="$(command -v python3 || command -v python)"
fi

INTERACTIVE=0
AXES=0
for arg in "$@"; do
  case "${arg}" in
    --interactive|--orientation)
      INTERACTIVE=1
      ;;
    --axes)
      AXES=1
      ;;
  esac
done

HAS_SERVICE=0
WAS_ACTIVE="not-installed"
SERVICE_RESTORED=0
if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]] && \
   { [[ -f "/etc/systemd/system/${SERVICE_NAME}" ]] || systemctl list-unit-files 2>/dev/null | grep -q "^${SERVICE_NAME}"; }; then
  HAS_SERVICE=1
  WAS_ACTIVE="$(systemctl is-active "${SERVICE_NAME}" 2>/dev/null || echo inactive)"
fi

restore_service() {
  if [[ "${HAS_SERVICE}" -eq 1 && "${SERVICE_RESTORED}" -eq 0 ]]; then
    SERVICE_RESTORED=1
    if [[ "${WAS_ACTIVE}" == "active" ]]; then
      echo ""
      echo "[INFO] Ripristino stato iniziale: riavvio ${SERVICE_NAME}..."
      sudo systemctl start "${SERVICE_NAME}" >/dev/null 2>&1 || true
    else
      sudo systemctl stop "${SERVICE_NAME}" >/dev/null 2>&1 || true
    fi
  fi
}

trap restore_service EXIT

wait_for_ports() {
  local max_wait=10
  local i=0
  while [[ "${i}" -lt "${max_wait}" ]]; do
    local p80=0
    local p443=0
    if command -v curl >/dev/null 2>&1; then
      curl -fsS --max-time 1 "http://127.0.0.1/api/status" >/dev/null 2>&1 && p80=1 || true
      curl -kfsS --max-time 1 "https://127.0.0.1/api/status" >/dev/null 2>&1 && p443=1 || true
    elif command -v ss >/dev/null 2>&1; then
      ss -tln 2>/dev/null | grep -q ":80 " && p80=1 || true
      ss -tln 2>/dev/null | grep -q ":443 " && p443=1 || true
    fi
    if [[ "${p80}" -eq 1 && "${p443}" -eq 1 ]]; then
      return 0
    fi
    sleep 1
    i=$((i + 1))
  done
  return 1
}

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

# ------------------------------------------------------------------------------
# Fase 1: Test di rete / PWA (richiede starfinder.service attivo su :80 e :443)
# ------------------------------------------------------------------------------
if [[ "${HAS_SERVICE}" -eq 1 ]]; then
  echo "[INFO] Stato iniziale ${SERVICE_NAME}: ${WAS_ACTIVE}"
  if [[ "${WAS_ACTIVE}" != "active" ]]; then
    echo "[INFO] Fase 1 (PWA): avvio temporaneo di ${SERVICE_NAME}..."
    sudo systemctl start "${SERVICE_NAME}" || true
  fi
  echo "[INFO] Attesa disponibilità porte 80 e 443 (max 10s)..."
  if wait_for_ports; then
    echo "[OK]   Porte 80 e 443 pronte."
  else
    echo "[WARN] Timeout attesa porte 80/443: proseguo comunque con test_pwa_connection.py."
  fi
fi

run_step "PWA HTTP/HTTPS & WebSocket" "${TESTS_DIR}/test_pwa_connection.py"
run_step "Bootstrap Venv & Asset PWA" "${TESTS_DIR}/test_pwa_assets_and_bootstrap.py"
run_step "Gestore Rete (10 Wi-Fi & Hotspot)" "${TESTS_DIR}/test_network_manager.py"
run_step "Doppio Loop Notturno & Anti-Mosso" "${TESTS_DIR}/test_dual_loop.py"
run_step "Live Preview & Solver Debug (WS)" "${TESTS_DIR}/test_live_preview.py" --port 80
run_step "StarDrive Closed-Loop GoTo (Mock)" "${TESTS_DIR}/test_goto_closed_loop.py"
run_step "Plate Solve Immagini Statiche" "${TESTS_DIR}/test_plate_solve_images.py" --skip-api

# ------------------------------------------------------------------------------
# Fase 2: Test hardware esclusivi (ferma starfinder.service per liberare I2C/CSI)
# ------------------------------------------------------------------------------
if [[ "${HAS_SERVICE}" -eq 1 ]]; then
  echo ""
  echo "[INFO] Fase 2 (Hardware): arresto ${SERVICE_NAME} per liberare bus I2C e camera CSI..."
  sudo systemctl stop "${SERVICE_NAME}" || true
  sleep 1
fi

run_step "MPU-6050 I2C (0x68)" "${TESTS_DIR}/test_mpu6050.py"
run_step "Camera CSI OV5647 (Scatto)" "${TESTS_DIR}/test_camera.py"

if [[ "${INTERACTIVE}" -eq 1 ]]; then
  run_step "MPU-6050 Orientamento Guidato" "${TESTS_DIR}/test_mpu_orientation.py"
fi

if [[ "${AXES}" -eq 1 ]]; then
  run_step "MPU-6050 Verifica Assi (Dobson)" "${TESTS_DIR}/test_imu_axes.py"
fi

# Ripristina subito lo stato iniziale prima di stampare la tabella finale
restore_service
FINAL_SERVICE_STATE="not-installed"
if [[ "${HAS_SERVICE}" -eq 1 ]]; then
  FINAL_SERVICE_STATE="$(systemctl is-active "${SERVICE_NAME}" 2>/dev/null || echo inactive)"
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
echo "------------------------------------------------------------------"
echo "  Stato finale ${SERVICE_NAME}: ${FINAL_SERVICE_STATE} (iniziale: ${WAS_ACTIVE})"
echo "=================================================================="

exit "${HAS_FAIL}"
