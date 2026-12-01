#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder v0.1.1 — One-Line Installer for Raspberry Pi OS (Bookworm / Trixie)
# Usage:
#   curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
# ==============================================================================

REPO_URL="https://github.com/debartoloa/StarFinder.git"
INSTALL_DIR="${HOME}/StarFinder"
PI_SERVER_DIR="${INSTALL_DIR}/pi-server"
VENV_DIR="${PI_SERVER_DIR}/venv"
SERVICE_NAME="starfinder.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"
CURRENT_USER="${USER:-$(id -un)}"

# Colori terminale
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

info()  { echo -e "${CYAN}[INFO]${NC} $*"; }
ok()    { echo -e "${GREEN}[OK]${NC}   $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERR]${NC}  $*" >&2; }

trap 'error "Installazione interrotta alla riga ${LINENO}."' ERR

if [[ "${EUID}" -eq 0 ]]; then
  warn "Esegui questo script come utente normale (con sudo disponibile), non direttamente come root."
  warn "Proseguo usando l'utente corrente: ${CURRENT_USER}"
fi

echo -e "\n${BOLD}${RED}★ StarFinder v0.1.1 — Installazione Automatica Raspberry Pi ★${NC}\n"

# ------------------------------------------------------------------------------
# 1. Dipendenze OS (Raspberry Pi OS Bookworm / Trixie 32-bit)
# ------------------------------------------------------------------------------
info "1/5 — Aggiornamento indice pacchetti e installazione dipendenze di sistema..."
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
  git \
  python3-pip \
  python3-venv \
  python3-opencv \
  python3-numpy \
  python3-scipy \
  python3-smbus \
  i2c-tools \
  libopenblas-dev

# Installa python3-picamera2 se disponibile nei repository di sistema
if apt-cache show python3-picamera2 >/dev/null 2>&1; then
  info "Installazione python3-picamera2 per supporto nativo camera CSI OV5647..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y python3-picamera2 || \
    warn "Impossibile installare python3-picamera2; il server userà il fallback OpenCV/simulazione."
else
  warn "python3-picamera2 non trovato nei repository APT; il server userà il fallback OpenCV/simulazione."
fi

# Abilitazione interfaccia I2C (per IMU MPU6050)
if command -v raspi-config >/dev/null 2>&1; then
  info "Abilitazione interfaccia I2C tramite raspi-config..."
  sudo raspi-config nonint do_i2c 0
  ok "Interfaccia I2C abilitata."
else
  warn "raspi-config non trovato: salto abilitazione automatica I2C."
fi

ok "Dipendenze di sistema installate."

# ------------------------------------------------------------------------------
# 2. Download o aggiornamento del repository StarFinder
# ------------------------------------------------------------------------------
info "2/5 — Download / aggiornamento codice in ${INSTALL_DIR}..."
if [[ -d "${INSTALL_DIR}/.git" ]]; then
  info "Repository già presente: eseguo git pull..."
  git -C "${INSTALL_DIR}" pull --ff-only
  ok "Repository aggiornato."
elif [[ -d "${INSTALL_DIR}" ]]; then
  error "La directory ${INSTALL_DIR} esiste ma non è un repository Git. Rimuovila o spostala e riprova."
  exit 1
else
  git clone "${REPO_URL}" "${INSTALL_DIR}"
  ok "Repository clonato in ${INSTALL_DIR}."
fi

# ------------------------------------------------------------------------------
# 3. Ambiente Virtuale Python (--system-site-packages) & Database Stellare
# ------------------------------------------------------------------------------
info "3/5 — Creazione ambiente virtuale Python in ${VENV_DIR}..."
if [[ ! -d "${VENV_DIR}" ]]; then
  python3 -m venv --system-site-packages "${VENV_DIR}"
fi

info "Aggiornamento pip e installazione dipendenze Python..."
"${VENV_DIR}/bin/pip" install --upgrade pip
"${VENV_DIR}/bin/pip" install aiohttp websockets
if [[ -f "${PI_SERVER_DIR}/requirements.txt" ]]; then
  "${VENV_DIR}/bin/pip" install -r "${PI_SERVER_DIR}/requirements.txt"
fi

# Genera il database stellare 60° FOV se non ancora presente
DB_FILE="${PI_SERVER_DIR}/data/starfinder_fov60_m6.npz"
if [[ ! -f "${DB_FILE}" ]]; then
  info "Generazione database stellare offline FOV 60° (${DB_FILE})..."
  "${VENV_DIR}/bin/python" "${PI_SERVER_DIR}/build_db.py"
fi

ok "Ambiente Python e database stellare pronti."

# ------------------------------------------------------------------------------
# 4. Configurazione e attivazione servizio systemd
# ------------------------------------------------------------------------------
info "4/5 — Configurazione servizio systemd (${SERVICE_PATH})..."
sudo tee "${SERVICE_PATH}" >/dev/null <<EOF
[Unit]
Description=StarFinder Push-To Plate-Solving Server (HTTP + WebSocket)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${CURRENT_USER}
WorkingDirectory=${PI_SERVER_DIR}
ExecStart=${VENV_DIR}/bin/python ${PI_SERVER_DIR}/ws_server.py --host 0.0.0.0 --port 8080
Restart=always
RestartSec=3
MemoryMax=450M
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}"
sudo systemctl restart "${SERVICE_NAME}"

ok "Servizio ${SERVICE_NAME} abilitato e avviato."

# ------------------------------------------------------------------------------
# 5. Riepilogo finale e indirizzo PWA
# ------------------------------------------------------------------------------
info "5/5 — Verifica stato servizio..."
sleep 2
if sudo systemctl is-active --quiet "${SERVICE_NAME}"; then
  ok "StarFinder è ATTIVO e in esecuzione!"
else
  warn "Il servizio ${SERVICE_NAME} non risulta attivo. Controlla i log con: journalctl -u ${SERVICE_NAME} -n 50 --no-pager"
fi

LOCAL_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
if [[ -z "${LOCAL_IP}" ]]; then
  LOCAL_IP="192.168.4.1"
fi

echo ""
echo -e "${GREEN}${BOLD}==============================================================${NC}"
echo -e "${GREEN}${BOLD}  Installazione StarFinder completata con successo!${NC}"
echo -e "${GREEN}${BOLD}==============================================================${NC}"
echo -e "  PWA Web UI : ${BOLD}http://${LOCAL_IP}:8080${NC}"
echo -e "  Stato      : sudo systemctl status ${SERVICE_NAME}"
echo -e "  Log live   : journalctl -u ${SERVICE_NAME} -f"
echo ""
