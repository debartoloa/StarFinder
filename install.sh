#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder v0.1.4 — One-Line Installer for Raspberry Pi OS (Bookworm / Trixie)
# Installa software, Tetra3, database stellare FOV 60°, servizio systemd (:80)
# e Hotspot Wi-Fi automatico StarFinder-AP (192.168.4.1 / starfinder.local).
#
# Usage:
#   curl -sSL https://raw.githubusercontent.com/debartoloa/StarFinder/main/install.sh | bash
# ==============================================================================

REPO_URL="https://github.com/debartoloa/StarFinder.git"
INSTALL_DIR="${HOME}/StarFinder"
PI_SERVER_DIR="${INSTALL_DIR}/pi-server"
VENV_DIR="${PI_SERVER_DIR}/venv"
DB_FILE="${PI_SERVER_DIR}/data/starfinder_fov60.npz"
SWAP_FILE="/var/swap_build"
SWAP_CREATED=0
SERVICE_NAME="starfinder.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"
CURRENT_USER="${USER:-$(id -un)}"

AP_SSID="StarFinder-AP"
AP_PSK="starfinder123"
AP_IP_CIDR="192.168.4.1/24"
AP_IP="192.168.4.1"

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

cleanup_temp_swap() {
  if [[ "${SWAP_CREATED}" -eq 1 ]]; then
    info "Disattivazione e rimozione swap temporaneo (${SWAP_FILE}) per preservare la microSD..."
    sudo swapoff "${SWAP_FILE}" 2>/dev/null || true
    sudo rm -f "${SWAP_FILE}" 2>/dev/null || true
    SWAP_CREATED=0
    ok "Swap temporaneo rimosso."
  fi
}

trap 'cleanup_temp_swap' EXIT
trap 'error "Installazione interrotta alla riga ${LINENO}."' ERR

if [[ "${EUID}" -eq 0 ]]; then
  warn "Esegui questo script come utente normale (con sudo disponibile), non direttamente come root."
  warn "Proseguo usando l'utente corrente: ${CURRENT_USER}"
fi

echo -e "\n${BOLD}${RED}★ StarFinder v0.1.4 — Installazione Completa One-Line Raspberry Pi ★${NC}\n"

# ------------------------------------------------------------------------------
# Installazione già presente? Delega direttamente a update.sh (zero duplicazioni)
# ------------------------------------------------------------------------------
if [[ -d "${INSTALL_DIR}/.git" ]]; then
  info "Installazione StarFinder esistente rilevata in ${INSTALL_DIR}."
  info "Aggiorno update.sh e delego l'aggiornamento completo..."
  git -C "${INSTALL_DIR}" fetch origin
  git -C "${INSTALL_DIR}" checkout origin/main -- update.sh
  chmod +x "${INSTALL_DIR}/update.sh"
  exec "${INSTALL_DIR}/update.sh"
fi

# ------------------------------------------------------------------------------
# 1. Dipendenze OS (Raspberry Pi OS Bookworm / Trixie 32-bit)
# ------------------------------------------------------------------------------
info "1/7 — Aggiornamento indice pacchetti e installazione dipendenze di sistema..."
sudo apt-get update -y
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
  git \
  python3-pip \
  python3-venv \
  python3-opencv \
  python3-numpy \
  python3-scipy \
  python3-smbus \
  python3-serial \
  i2c-tools \
  libopenblas-dev \
  network-manager \
  avahi-daemon

# Installa python3-picamera2 se disponibile nei repository di sistema
if apt-cache show python3-picamera2 >/dev/null 2>&1; then
  info "Installazione python3-picamera2 per supporto nativo camera CSI OV5647..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y python3-picamera2 || \
    warn "Impossibile installare python3-picamera2; il server userà il fallback OpenCV/simulazione."
else
  warn "python3-picamera2 non trovato nei repository APT; il server userà il fallback OpenCV/simulazione."
fi

# Abilitazione interfaccia I2C (per IMU MPU6050) e UART hardware /dev/serial0 (per LX200)
if command -v raspi-config >/dev/null 2>&1; then
  info "Abilitazione interfaccia I2C tramite raspi-config..."
  sudo raspi-config nonint do_i2c 0
  ok "Interfaccia I2C abilitata."

  info "Disabilitazione console seriale (serial-getty) e abilitazione UART hardware (/dev/serial0) per LX200..."
  sudo raspi-config nonint do_serial_cons 1 2>/dev/null || true
  sudo raspi-config nonint do_serial_hw 0 2>/dev/null || true
  ok "UART hardware (/dev/serial0) configurato senza console di boot."
else
  warn "raspi-config non trovato: salto abilitazione automatica I2C/UART."
fi
sudo systemctl disable --now serial-getty@ttyAMA0.service serial-getty@serial0.service 2>/dev/null || true

ok "Dipendenze di sistema installate."

# ------------------------------------------------------------------------------
# 2. Download del repository StarFinder
# ------------------------------------------------------------------------------
info "2/7 — Download codice in ${INSTALL_DIR}..."
if [[ -d "${INSTALL_DIR}" ]]; then
  error "La directory ${INSTALL_DIR} esiste ma non è un repository Git. Rimuovila o spostala e riprova."
  exit 1
else
  git clone "${REPO_URL}" "${INSTALL_DIR}"
  chmod +x "${INSTALL_DIR}/update.sh" "${INSTALL_DIR}/install.sh" 2>/dev/null || true
  ok "Repository clonato in ${INSTALL_DIR}."
fi

# ------------------------------------------------------------------------------
# 3. Ambiente Virtuale Python (--system-site-packages) & Tetra3
# ------------------------------------------------------------------------------
info "3/7 — Creazione ambiente virtuale Python in ${VENV_DIR}..."
if [[ ! -d "${VENV_DIR}" ]]; then
  python3 -m venv --system-site-packages "${VENV_DIR}"
fi

info "Aggiornamento pip e installazione dipendenze Python + Tetra3..."
"${VENV_DIR}/bin/pip" install --upgrade pip
"${VENV_DIR}/bin/pip" install aiohttp websockets Pillow tqdm
if [[ -f "${PI_SERVER_DIR}/requirements.txt" ]]; then
  "${VENV_DIR}/bin/pip" install -r "${PI_SERVER_DIR}/requirements.txt"
fi

info "Installazione ESA Tetra3 (plate solver) nel virtualenv..."
"${VENV_DIR}/bin/pip" install --no-deps "git+https://github.com/esa/tetra3.git" || \
  "${VENV_DIR}/bin/pip" install "git+https://github.com/esa/tetra3.git"

ok "Ambiente Python e Tetra3 installati."

# ------------------------------------------------------------------------------
# 4. Generazione Idempotente & Anti-OOM del Database Stellare FOV 60°
# ------------------------------------------------------------------------------
info "4/7 — Verifica database stellare FOV 60° (${DB_FILE})..."
if [[ -f "${DB_FILE}" ]]; then
  ok "Database stellare già presente (${DB_FILE}): salto rigenerazione."
else
  TOTAL_RAM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 2048)"
  info "RAM di sistema rilevata: ${TOTAL_RAM_MB} MB."

  if [[ "${TOTAL_RAM_MB}" -lt 1536 ]]; then
    warn "RAM < 1.5 GB (es. Raspberry Pi 2): attivo temporaneamente 1 GB di swap (${SWAP_FILE}) per evitare OOM..."
    if ! sudo fallocate -l 1G "${SWAP_FILE}" 2>/dev/null; then
      sudo dd if=/dev/zero of="${SWAP_FILE}" bs=1M count=1024 status=progress
    fi
    sudo chmod 600 "${SWAP_FILE}"
    sudo mkswap "${SWAP_FILE}" >/dev/null
    sudo swapon "${SWAP_FILE}"
    SWAP_CREATED=1
    ok "Swap temporaneo da 1 GB attivo."
  fi

  info "Generazione database stellare tarato su OV5647 (min_fov=50, max_fov=65, mag<=6.0)..."
  "${VENV_DIR}/bin/python" "${PI_SERVER_DIR}/build_db.py" --output "${DB_FILE}"

  # Rimuove immediatamente lo swap temporaneo subito dopo la build
  cleanup_temp_swap
  ok "Database stellare generato: ${DB_FILE}"
fi

# ------------------------------------------------------------------------------
# 5. Configurazione e attivazione servizio systemd sulla porta 80 (senza :8080)
# ------------------------------------------------------------------------------
info "5/7 — Configurazione servizio systemd (${SERVICE_PATH}) su porta 80..."
sudo tee "${SERVICE_PATH}" >/dev/null <<EOF
[Unit]
Description=StarFinder Push-To Plate-Solving Server (HTTP :80 + WebSocket)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${CURRENT_USER}
WorkingDirectory=${PI_SERVER_DIR}
ExecStart=${VENV_DIR}/bin/python ${PI_SERVER_DIR}/ws_server.py --host 0.0.0.0 --port 80 --db ${DB_FILE}
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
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

ok "Servizio ${SERVICE_NAME} abilitato e avviato su porta 80."

# ------------------------------------------------------------------------------
# 6. Configurazione mDNS (starfinder.local), Captive Portal & Hotspot StarFinder-AP
#    (Eseguito SOLO dopo il completamento di tutti i download da internet)
# ------------------------------------------------------------------------------
info "6/7 — Configurazione mDNS (starfinder.local) e Hotspot Wi-Fi (${AP_SSID})..."

# Abilita Avahi/mDNS e imposta hostname starfinder se ancora default
sudo systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
CURRENT_HOST="$(hostname 2>/dev/null || echo raspberrypi)"
if [[ "${CURRENT_HOST}" == "raspberrypi" ]] && command -v hostnamectl >/dev/null 2>&1; then
  sudo hostnamectl set-hostname starfinder || true
  if ! grep -q "starfinder" /etc/hosts; then
    echo "127.0.1.1 starfinder" | sudo tee -a /etc/hosts >/dev/null
  fi
  ok "Hostname impostato su 'starfinder' (starfinder.local)."
fi

# Configura dnsmasq integrato di NetworkManager (solo per l'Hotspot shared)
# per risolvere starfinder.local e abilitare il Captive Portal su smartphone
sudo mkdir -p /etc/NetworkManager/dnsmasq-shared.d
sudo tee /etc/NetworkManager/dnsmasq-shared.d/starfinder.conf >/dev/null <<EOF
# Risoluzione locale starfinder.local e Captive Portal su StarFinder-AP
address=/starfinder.local/${AP_IP}
address=/#/${AP_IP}
EOF

HOTSPOT_STATUS="configurato"
if command -v nmcli >/dev/null 2>&1; then
  sudo systemctl enable --now NetworkManager >/dev/null 2>&1 || true

  # Rimuove eventuale profilo precedente per configurazione pulita e idempotente
  sudo nmcli con delete "${AP_SSID}" >/dev/null 2>&1 || true

  # Crea profilo Hotspot compatibile anche con dongle USB inserito successivamente (ifname '*')
  sudo nmcli con add \
    type wifi \
    ifname '*' \
    con-name "${AP_SSID}" \
    autoconnect yes \
    ssid "${AP_SSID}" >/dev/null

  sudo nmcli con modify "${AP_SSID}" \
    802-11-wireless.mode ap \
    802-11-wireless.band bg \
    ipv4.method shared \
    ipv4.addresses "${AP_IP_CIDR}" \
    ipv6.method disabled \
    wifi-sec.key-mgmt wpa-psk \
    wifi-sec.psk "${AP_PSK}" \
    connection.autoconnect yes \
    connection.autoconnect-priority 10

  # Rileva se esiste già una connessione Wi-Fi domestica attiva (per non tagliare SSH)
  ACTIVE_WIFI="$(nmcli -t -f TYPE,STATE,CONNECTION dev status 2>/dev/null | grep '^wifi:connected:' || true)"
  HAS_WIFI_DEV="$(nmcli -t -f TYPE dev status 2>/dev/null | grep '^wifi$' || true)"

  if [[ -n "${ACTIVE_WIFI}" ]]; then
    warn "Connessione Wi-Fi attiva rilevata (${ACTIVE_WIFI#wifi:connected:}): non interrompo la sessione SSH corrente."
    info "L'Hotspot '${AP_SSID}' è pronto e si attiverà automaticamente al riavvio o fuori casa."
    HOTSPOT_STATUS="pronto (attivo al riavvio/sul campo)"
  elif [[ -n "${HAS_WIFI_DEV}" ]]; then
    info "Installazione via Ethernet rilevata con interfaccia Wi-Fi presente: attivo subito '${AP_SSID}'..."
    if sudo nmcli con up "${AP_SSID}" >/dev/null 2>&1; then
      ok "Hotspot '${AP_SSID}' ATTIVO ora su ${AP_IP}!"
      HOTSPOT_STATUS="ATTIVO ora"
    else
      warn "Impossibile attivare subito '${AP_SSID}'; verrà attivato automaticamente al riavvio."
      HOTSPOT_STATUS="pronto (attivo al riavvio)"
    fi
  else
    warn "Nessun dongle Wi-Fi USB attualmente collegato: il profilo '${AP_SSID}' si attiverà automaticamente appena inserisci il dongle."
    HOTSPOT_STATUS="pronto (attivo all'inserimento del dongle Wi-Fi)"
  fi
else
  warn "nmcli (NetworkManager) non disponibile: configura l'hotspot manualmente o esegui pi-server/setup_pi.sh."
  HOTSPOT_STATUS="non configurato (nmcli assente)"
fi

# ------------------------------------------------------------------------------
# 7. Riepilogo finale e istruzioni d'uso
# ------------------------------------------------------------------------------
info "7/7 — Verifica stato servizio..."
sleep 2
if sudo systemctl is-active --quiet "${SERVICE_NAME}"; then
  ok "StarFinder è ATTIVO e in ascolto sulla porta 80!"
else
  warn "Il servizio ${SERVICE_NAME} non risulta attivo. Controlla i log con: journalctl -u ${SERVICE_NAME} -n 50 --no-pager"
fi

LOCAL_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
if [[ -z "${LOCAL_IP}" ]]; then
  LOCAL_IP="${AP_IP}"
fi

# Garantisce i permessi di esecuzione su update.sh al termine dell'installazione
chmod +x "${INSTALL_DIR}/update.sh" 2>/dev/null || true

echo ""
echo -e "${GREEN}${BOLD}==============================================================${NC}"
echo -e "${GREEN}${BOLD}  Installazione StarFinder v0.1.4 completata con successo!${NC}"
echo -e "${GREEN}${BOLD}==============================================================${NC}"
echo -e "  Hotspot Wi-Fi : ${BOLD}${AP_SSID}${NC}  (Password: ${BOLD}${AP_PSK}${NC}) — ${HOTSPOT_STATUS}"
echo -e "  PWA (Hotspot) : ${BOLD}http://${AP_IP}${NC}  oppure  ${BOLD}http://starfinder.local${NC}"
echo -e "  PWA (LAN)     : ${BOLD}http://${LOCAL_IP}${NC}"
echo -e "  Database      : ${DB_FILE}"
echo -e "  Aggiornamento : ${BOLD}~/StarFinder/update.sh${NC}"
echo -e "  Stato / Log   : sudo systemctl status ${SERVICE_NAME} | journalctl -u ${SERVICE_NAME} -f"
echo ""
