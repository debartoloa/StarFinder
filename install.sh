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
DB_FILE_FOV30="${PI_SERVER_DIR}/data/starfinder_fov30.npz"
DB_FILE_FOV60="${PI_SERVER_DIR}/data/starfinder_fov60.npz"
DB_FILE_FOV77="${PI_SERVER_DIR}/data/starfinder_fov77.npz"
SWAP_FILE="/var/swap_build"
SWAP_CREATED=0
SERVICE_NAME="starfinder.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"
CURRENT_USER="${USER:-$(id -un)}"

AP_SSID="StarFinder-AP"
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
  python3-serial \
  i2c-tools \
  libopenblas-dev \
  network-manager \
  avahi-daemon \
  openssl

# Installa python3-picamera2 (--no-install-recommends) se disponibile nei repository di sistema
if apt-cache show python3-picamera2 >/dev/null 2>&1; then
  info "Installazione python3-picamera2 (--no-install-recommends) per supporto nativo camera CSI OV5647..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-picamera2 || \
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
sudo usermod -aG i2c,video "${CURRENT_USER}" 2>/dev/null || true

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
"${VENV_DIR}/bin/pip" install aiohttp Pillow tqdm
if [[ -f "${PI_SERVER_DIR}/requirements.txt" ]]; then
  "${VENV_DIR}/bin/pip" install -r "${PI_SERVER_DIR}/requirements.txt"
fi

info "Installazione ESA Tetra3 (plate solver) nel virtualenv..."
"${VENV_DIR}/bin/pip" install --no-deps "git+https://github.com/esa/tetra3.git" || \
  "${VENV_DIR}/bin/pip" install "git+https://github.com/esa/tetra3.git"

ok "Ambiente Python e Tetra3 installati."

# ------------------------------------------------------------------------------
# 4. Generazione Idempotente & Anti-OOM dei Database Stellari FOV 30°, 60° & 77°
# ------------------------------------------------------------------------------
info "4/7 — Verifica database stellari FOV 30° (15°–40°), 60° (50°–65°) & 77° (66°–88°)..."
if [[ -f "${DB_FILE_FOV30}" && -f "${DB_FILE_FOV60}" && -f "${DB_FILE_FOV77}" ]]; then
  ok "Database stellari già presenti (FOV 30°, FOV 60° & FOV 77°): salto rigenerazione."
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

  if [[ ! -f "${DB_FILE_FOV30}" ]]; then
    info "Generazione database stellare Medio Campo (FOV 28°, range 15°–40°, mag<=6.0)..."
    "${VENV_DIR}/bin/python" "${PI_SERVER_DIR}/build_db.py" --profile fov30
    ok "Database stellare FOV 30° generato: ${DB_FILE_FOV30}"
  fi
  if [[ ! -f "${DB_FILE_FOV60}" ]]; then
    info "Generazione database stellare OV5647 Standard (FOV 60°, range 50°–65°, mag<=6.0)..."
    "${VENV_DIR}/bin/python" "${PI_SERVER_DIR}/build_db.py" --profile fov60
    ok "Database stellare FOV 60° generato: ${DB_FILE_FOV60}"
  fi
  if [[ ! -f "${DB_FILE_FOV77}" ]]; then
    info "Generazione database stellare OV5647 Wide / LED IR (FOV 77°, range 66°–88°, mag<=6.0)..."
    "${VENV_DIR}/bin/python" "${PI_SERVER_DIR}/build_db.py" --profile fov77
    ok "Database stellare FOV 77° generato: ${DB_FILE_FOV77}"
  fi

  # Rimuove immediatamente lo swap temporaneo subito dopo la build
  cleanup_temp_swap
fi

DB_STATUS_FOV30=$([[ -f "${DB_FILE_FOV30}" ]] && echo "fov30 OK" || echo "fov30 MANCANTE")
DB_STATUS_FOV60=$([[ -f "${DB_FILE_FOV60}" ]] && echo "fov60 OK" || echo "fov60 MANCANTE")
DB_STATUS_FOV77=$([[ -f "${DB_FILE_FOV77}" ]] && echo "fov77 OK" || echo "fov77 MANCANTE")

# ------------------------------------------------------------------------------
# 5. Certificato SSL autofirmato (/etc/starfinder/ssl) & servizio systemd (:80 + :443)
# ------------------------------------------------------------------------------
SSL_DIR="/etc/starfinder/ssl"
SSL_CERT="${SSL_DIR}/cert.pem"
SSL_KEY="${SSL_DIR}/key.pem"

info "5/7 — Verifica certificato SSL locale (${SSL_DIR}) e servizio systemd (:80 / :443)..."
sudo mkdir -p "${SSL_DIR}"
if [[ -f "${SSL_CERT}" && -f "${SSL_KEY}" ]]; then
  ok "Certificato SSL già presente in ${SSL_DIR}: salto rigenerazione."
elif command -v openssl >/dev/null 2>&1; then
  LOCAL_IP_FOR_SAN="$(hostname -I 2>/dev/null | awk '{print $1}')"
  SAN_LIST="DNS:starfinder.local,DNS:localhost,IP:127.0.0.1,IP:${AP_IP}"
  if [[ -n "${LOCAL_IP_FOR_SAN}" && "${LOCAL_IP_FOR_SAN}" != "127.0.0.1" && "${LOCAL_IP_FOR_SAN}" != "${AP_IP}" ]]; then
    SAN_LIST="${SAN_LIST},IP:${LOCAL_IP_FOR_SAN}"
  fi
  info "Generazione certificato X.509 autofirmato valido 10 anni (SAN: ${SAN_LIST})..."
  sudo openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "${SSL_KEY}" \
    -out "${SSL_CERT}" \
    -days 3650 \
    -subj "/CN=starfinder.local/O=StarFinder" \
    -addext "subjectAltName=${SAN_LIST}" >/dev/null 2>&1
  ok "Certificato SSL generato in ${SSL_DIR}."
else
  warn "openssl non trovato: salto generazione certificato SSL (HTTPS disabilitato)."
fi
if [[ -f "${SSL_CERT}" && -f "${SSL_KEY}" ]]; then
  sudo chown -R "${CURRENT_USER}:${CURRENT_USER}" "${SSL_DIR}"
  sudo chmod 755 "${SSL_DIR}"
  sudo chmod 644 "${SSL_CERT}"
  sudo chmod 640 "${SSL_KEY}"
fi

sudo tee "${SERVICE_PATH}" >/dev/null <<EOF
[Unit]
Description=StarFinder Push-To Plate-Solving Server (HTTP :80 + HTTPS :443 + WS/WSS)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${CURRENT_USER}
SupplementaryGroups=i2c video
WorkingDirectory=${PI_SERVER_DIR}
ExecStart=${VENV_DIR}/bin/python ${PI_SERVER_DIR}/ws_server.py --host 0.0.0.0 --port 80 --ssl-port 443 --db ${DB_FILE_FOV60}
AmbientCapabilities=CAP_NET_BIND_SERVICE
NoNewPrivileges=no
Restart=always
RestartSec=3
MemoryMax=450M
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
  sudo systemctl daemon-reload
  sudo systemctl enable "${SERVICE_NAME}"
  sudo systemctl restart "${SERVICE_NAME}"
  ok "Servizio ${SERVICE_NAME} abilitato e avviato su porta 80."
else
  warn "systemd non attivo in questo ambiente: file ${SERVICE_PATH} generato ma non avviato."
fi

# ------------------------------------------------------------------------------
# 6. Configurazione mDNS (starfinder.local), Wi-Fi rtl8xxxu & Hotspot StarFinder-AP
#    (Eseguito SOLO dopo il completamento di tutti i download da internet)
# ------------------------------------------------------------------------------
info "6/7 — Configurazione mDNS (starfinder.local), driver rtl8xxxu e Hotspot Wi-Fi (${AP_SSID})..."

# Abilita Avahi/mDNS e imposta hostname starfinder se ancora default
if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
  sudo systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
fi
CURRENT_HOST="$(hostname 2>/dev/null || echo raspberrypi)"
if [[ "${CURRENT_HOST}" == "raspberrypi" ]] && command -v hostnamectl >/dev/null 2>&1; then
  sudo hostnamectl set-hostname starfinder || true
  if ! grep -q "starfinder" /etc/hosts; then
    echo "127.0.1.1 starfinder" | sudo tee -a /etc/hosts >/dev/null
  fi
  ok "Hostname impostato su 'starfinder' (starfinder.local)."
fi

HOTSPOT_STATUS="configurato"
if command -v nmcli >/dev/null 2>&1 || [[ -d /etc/NetworkManager ]]; then
  # Configurazione NetworkManager dedicata per dongle USB rtl8xxxu (es. TP-Link TL-WN725N):
  # disattiva power-saving Wi-Fi e randomizzazione MAC in scansione
  sudo mkdir -p /etc/NetworkManager/conf.d
  sudo tee /etc/NetworkManager/conf.d/10-wifi-rtl8xxxu.conf >/dev/null <<EOF
[connection]
wifi.powersave = 2

[device]
wifi.scan-rand-mac-address = no
EOF
  ok "Configurazione NetworkManager /etc/NetworkManager/conf.d/10-wifi-rtl8xxxu.conf applicata."

  # Configura dnsmasq integrato di NetworkManager (solo per l'Hotspot shared)
  # per risolvere starfinder.local localmente senza hijack globale
  sudo mkdir -p /etc/NetworkManager/dnsmasq-shared.d
  sudo tee /etc/NetworkManager/dnsmasq-shared.d/starfinder.conf >/dev/null <<EOF
# Risoluzione DNS locale offline su StarFinder-AP (nessun captive portal hijack globale)
address=/starfinder.local/${AP_IP}
EOF
fi

if command -v nmcli >/dev/null 2>&1; then
  if [[ -d /run/systemd/system ]]; then
    sudo systemctl enable --now NetworkManager >/dev/null 2>&1 || true
    sudo systemctl reload NetworkManager >/dev/null 2>&1 || true
  fi

  # Rimuove eventuale profilo precedente per configurazione pulita e idempotente
  sudo nmcli con delete "${AP_SSID}" >/dev/null 2>&1 || true

  # Crea profilo Hotspot APERTO (nessuna password) compatibile anche con dongle USB inserito successivamente
  sudo nmcli con add \
    type wifi \
    ifname '*' \
    con-name "${AP_SSID}" \
    autoconnect yes \
    ssid "${AP_SSID}" >/dev/null

  sudo nmcli con modify "${AP_SSID}" \
    802-11-wireless.mode ap \
    802-11-wireless.band bg \
    802-11-wireless.powersave 2 \
    802-11-wireless.mac-address "" \
    connection.interface-name "" \
    ipv4.method shared \
    ipv4.addresses "${AP_IP_CIDR}" \
    ipv6.method disabled \
    connection.autoconnect yes \
    connection.autoconnect-priority 100
  sudo nmcli con modify "${AP_SSID}" remove 802-11-wireless-security >/dev/null 2>&1 || true

  # Disabilita autoconnect sui profili Wi-Fi client esterni (lo switch avviene solo manualmente dalla PWA)
  # e sui profili AP legacy duplicati, applicando impostazioni anti-power-saving
  while IFS=: read -r CON_UUID CON_TYPE CON_NAME; do
    if [[ "${CON_TYPE}" == "802-11-wireless" && -n "${CON_UUID}" ]]; then
      if [[ "${CON_NAME}" == "${AP_SSID}" ]]; then
        sudo nmcli connection modify "${CON_UUID}" \
          802-11-wireless.powersave 2 \
          802-11-wireless.mac-address "" \
          connection.interface-name "" \
          connection.autoconnect yes \
          connection.autoconnect-priority 100 >/dev/null 2>&1 || true
        sudo nmcli connection modify "${CON_UUID}" remove 802-11-wireless-security >/dev/null 2>&1 || true
      elif [[ "${CON_NAME}" == "StarFinder-Hotspot" || "${CON_NAME}" == "StarFinder" ]]; then
        sudo nmcli connection modify "${CON_UUID}" \
          802-11-wireless.powersave 2 \
          connection.autoconnect no \
          connection.autoconnect-priority 0 >/dev/null 2>&1 || true
        sudo nmcli connection modify "${CON_UUID}" remove 802-11-wireless-security >/dev/null 2>&1 || true
      else
        sudo nmcli connection modify "${CON_UUID}" \
          802-11-wireless.powersave 2 \
          connection.autoconnect no \
          connection.autoconnect-priority 0 \
          802-11-wireless.mac-address-randomization 1 >/dev/null 2>&1 || true
      fi
    fi
  done < <(nmcli -t -f UUID,TYPE,NAME connection show 2>/dev/null || true)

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

# Permessi sudo mirati (senza password) per gestione Wi-Fi / OTA dalla PWA
# Risolve sempre l'utente non-root del servizio (mai root, anche se eseguito con sudo)
SERVICE_USER=""
if [[ -f "${SERVICE_PATH}" ]]; then
  SERVICE_USER="$(awk -F= '/^User=/{print $2; exit}' "${SERVICE_PATH}" | tr -d '[:space:]' || true)"
fi
if [[ -z "${SERVICE_USER}" || "${SERVICE_USER}" == "root" ]]; then
  if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
    SERVICE_USER="${SUDO_USER}"
  elif [[ -n "${CURRENT_USER:-}" && "${CURRENT_USER}" != "root" ]]; then
    SERVICE_USER="${CURRENT_USER}"
  elif id pi >/dev/null 2>&1; then
    SERVICE_USER="pi"
  fi
fi

NMCLI_BIN="$(command -v nmcli 2>/dev/null || echo /usr/bin/nmcli)"
IP_BIN="$(command -v ip 2>/dev/null || echo /usr/sbin/ip)"
SYSTEMCTL_BIN="$(command -v systemctl 2>/dev/null || echo /usr/bin/systemctl)"
if [[ -n "${SERVICE_USER}" && "${SERVICE_USER}" != "root" ]]; then
  SUDOERS_TMP="$(mktemp)"
  cat <<EOF > "${SUDOERS_TMP}"
${SERVICE_USER} ALL=(root) NOPASSWD: ${NMCLI_BIN} *, ${IP_BIN} addr flush dev *, ${IP_BIN} link set dev * mtu 1500, ${SYSTEMCTL_BIN} restart starfinder.service, ${SYSTEMCTL_BIN} restart avahi-daemon
EOF
  if ! command -v visudo >/dev/null 2>&1 || sudo visudo -cf "${SUDOERS_TMP}" >/dev/null 2>&1; then
    sudo install -m 0440 "${SUDOERS_TMP}" /etc/sudoers.d/starfinder-wifi
    sudo install -m 0440 "${SUDOERS_TMP}" /etc/sudoers.d/starfinder-net
    ok "Permessi PWA Wi-Fi/OTA configurati per '${SERVICE_USER}' in /etc/sudoers.d/starfinder-wifi (0440)."
  else
    warn "Validazione visudo fallita per /etc/sudoers.d/starfinder-wifi: salto."
  fi
  rm -f "${SUDOERS_TMP}"
else
  warn "Utente non-root del servizio non trovato: impossibile scrivere /etc/sudoers.d/starfinder-wifi."
fi

# Stabilizzazione mDNS / Avahi: rimuove eventuali deny-interfaces=wlan0 residui per mantenere starfinder.local su Hotspot
AVAHI_CONF="/etc/avahi/avahi-daemon.conf"
if [[ -f "${AVAHI_CONF}" ]]; then
  if grep -qE '^[[:space:]]*deny-interfaces=.*\bwlan0\b' "${AVAHI_CONF}"; then
    sudo sed -i '/^[[:space:]]*deny-interfaces=.*wlan0/d' "${AVAHI_CONF}" || true
    ok "Avahi mDNS: rimosso deny-interfaces=wlan0 residuo da ${AVAHI_CONF}."
  fi
  if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
    sudo systemctl restart avahi-daemon >/dev/null 2>&1 || true
  fi
fi

# Disattiva USB autosuspend sul dispositivo USB associato a wlan0 (se presente e scrivibile)
if [[ -e /sys/class/net/wlan0/device ]]; then
  WLAN_DEV_PATH="$(readlink -f /sys/class/net/wlan0/device 2>/dev/null || true)"
  for candidate in "${WLAN_DEV_PATH}/power/control" "${WLAN_DEV_PATH}/../power/control"; do
    if [[ -w "${candidate}" ]]; then
      echo "on" | sudo tee "${candidate}" >/dev/null 2>&1 || true
      ok "USB power/control impostato su 'on' (${candidate})."
      break
    elif [[ -f "${candidate}" ]]; then
      echo "on" | sudo tee "${candidate}" >/dev/null 2>&1 && \
        ok "USB power/control impostato su 'on' (${candidate})." || true
      break
    fi
  done
fi

# ------------------------------------------------------------------------------
# 7. Verifica stato servizio, diagnostica alimentazione & riepilogo
# ------------------------------------------------------------------------------
info "7/7 — Verifica stato servizio e diagnostica alimentazione..."
if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
  sleep 2
  if sudo systemctl is-active --quiet "${SERVICE_NAME}"; then
    ok "StarFinder è ATTIVO e in ascolto sulla porta 80!"
  else
    warn "Il servizio ${SERVICE_NAME} non risulta attivo. Controlla i log con: journalctl -u ${SERVICE_NAME} -n 50 --no-pager"
  fi
fi

# Controllo undervoltage Raspberry Pi tramite vcgencmd
if command -v vcgencmd >/dev/null 2>&1; then
  THROTTLED_RAW="$(vcgencmd get_throttled 2>/dev/null || true)"
  THROTTLED_HEX="${THROTTLED_RAW#throttled=}"
  if [[ -n "${THROTTLED_HEX}" ]]; then
    THROTTLED_VAL=$((THROTTLED_HEX))
    # Bit 0 (0x1): undervoltage attivo ora; Bit 16 (0x10000): undervoltage rilevato dal boot (es. 0x50000)
    if (( (THROTTLED_VAL & 0x10001) != 0 )); then
      warn "Rilevato undervoltage Raspberry Pi (get_throttled=${THROTTLED_HEX})!"
      warn "Un calo di tensione può causare disconnessioni del dongle Wi-Fi USB o freeze della camera."
      warn "Usa un alimentatore/power bank 5V stabile (>= 2.5A) e un cavo Micro-USB corto e di buona qualità."
    else
      ok "Alimentazione Raspberry Pi stabile (get_throttled=${THROTTLED_HEX})."
    fi
  fi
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
echo -e "  Hotspot Wi-Fi : ${BOLD}${AP_SSID}${NC}  (Rete aperta — nessuna password) — ${HOTSPOT_STATUS}"
echo -e "  PWA (Hotspot) : ${BOLD}http://${AP_IP}${NC}  oppure  ${BOLD}http://starfinder.local${NC}"
echo -e "  PWA (LAN)     : ${BOLD}http://${LOCAL_IP}${NC}"
echo -e "  Database      : ${BOLD}${DB_STATUS_FOV30} · ${DB_STATUS_FOV60} · ${DB_STATUS_FOV77}${NC}"
echo -e "  Aggiornamento : ${BOLD}~/StarFinder/update.sh${NC}"
echo -e "  Stato / Log   : sudo systemctl status ${SERVICE_NAME} | journalctl -u ${SERVICE_NAME} -f"
echo ""
