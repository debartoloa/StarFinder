#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder — Wrapper Retrocompatibile Configurazione Rete, Hotspot & Power
#
# NOTA: Questo script NON è più necessario per gli utenti finali.
# L'installer principale `install.sh` alla radice del repository configura già
# automaticamente dipendenze, Tetra3, database stellare, servizio systemd (:80),
# regole NetworkManager rtl8xxxu, USB power/control e Hotspot Wi-Fi `StarFinder-AP`.
#
# Uso manuale (solo per riconfigurare Hotspot / Wi-Fi / USB power):
#   sudo ./setup_pi.sh
# ==============================================================================

AP_SSID="${STARFINDER_AP_SSID:-StarFinder-AP}"
AP_IP="192.168.4.1"
AP_IP_CIDR="${AP_IP}/24"
SSL_DIR="/etc/starfinder/ssl"
SSL_CERT="${SSL_DIR}/cert.pem"
SSL_KEY="${SSL_DIR}/key.pem"
TARGET_USER="${SUDO_USER:-${USER:-pi}}"
PI_SERVER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="${PI_SERVER_DIR}/venv"
DB_FILE="${PI_SERVER_DIR}/data/starfinder_fov60.npz"
SERVICE_NAME="starfinder.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"

# Installazione leggera python3-picamera2 (se disponibile su Raspberry Pi OS)
if command -v apt-get >/dev/null 2>&1 && apt-cache show python3-picamera2 >/dev/null 2>&1; then
  echo "[INFO] Installazione python3-picamera2 (--no-install-recommends)..."
  sudo DEBIAN_FRONTEND=noninteractive apt-get update -y >/dev/null 2>&1 || true
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-picamera2 || \
    echo "[WARN] Impossibile installare python3-picamera2; il server userà il fallback OpenCV/simulazione."
fi

# Crea o aggiorna pi-server/venv con --system-site-packages affinché picamera2 sia importabile
if command -v python3 >/dev/null 2>&1; then
  if [[ ! -d "${VENV_DIR}" ]]; then
    echo "[INFO] Creazione ambiente virtuale Python (${VENV_DIR}) con --system-site-packages..."
    python3 -m venv --system-site-packages "${VENV_DIR}"
  elif [[ -f "${VENV_DIR}/pyvenv.cfg" ]] && grep -q "include-system-site-packages = false" "${VENV_DIR}/pyvenv.cfg"; then
    echo "[INFO] Aggiornamento ${VENV_DIR} per abilitare --system-site-packages..."
    python3 -m venv --system-site-packages --upgrade "${VENV_DIR}" 2>/dev/null || \
      sed -i 's/include-system-site-packages = false/include-system-site-packages = true/' "${VENV_DIR}/pyvenv.cfg"
  fi
  if [[ -x "${VENV_DIR}/bin/pip" && -f "${PI_SERVER_DIR}/requirements.txt" ]]; then
    "${VENV_DIR}/bin/pip" install -r "${PI_SERVER_DIR}/requirements.txt" >/dev/null 2>&1 || true
  fi
fi

# Generazione idempotente certificato SSL autofirmato (10 anni) con SAN
sudo mkdir -p "${SSL_DIR}"
if [[ ! -f "${SSL_CERT}" || ! -f "${SSL_KEY}" ]] && command -v openssl >/dev/null 2>&1; then
  LOCAL_IP_FOR_SAN="$(hostname -I 2>/dev/null | awk '{print $1}')"
  SAN_LIST="DNS:starfinder.local,DNS:localhost,IP:127.0.0.1,IP:${AP_IP}"
  if [[ -n "${LOCAL_IP_FOR_SAN}" && "${LOCAL_IP_FOR_SAN}" != "127.0.0.1" && "${LOCAL_IP_FOR_SAN}" != "${AP_IP}" ]]; then
    SAN_LIST="${SAN_LIST},IP:${LOCAL_IP_FOR_SAN}"
  fi
  echo "[INFO] Generazione certificato SSL autofirmato (${SAN_LIST})..."
  sudo openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "${SSL_KEY}" \
    -out "${SSL_CERT}" \
    -days 3650 \
    -subj "/CN=starfinder.local/O=StarFinder" \
    -addext "subjectAltName=${SAN_LIST}" >/dev/null 2>&1
fi
if [[ -f "${SSL_CERT}" && -f "${SSL_KEY}" ]]; then
  sudo chown -R "${TARGET_USER}:${TARGET_USER}" "${SSL_DIR}" 2>/dev/null || true
  sudo chmod 755 "${SSL_DIR}"
  sudo chmod 644 "${SSL_CERT}"
  sudo chmod 640 "${SSL_KEY}"
fi

echo "[INFO] Configurazione Hotspot Wi-Fi '${AP_SSID}' (${AP_IP_CIDR}) e driver rtl8xxxu..."

if ! command -v nmcli >/dev/null 2>&1; then
  echo "[ERR]  nmcli (NetworkManager) non trovato. Installa con: sudo apt-get install -y network-manager" >&2
  exit 1
fi

sudo mkdir -p /etc/NetworkManager/conf.d
sudo tee /etc/NetworkManager/conf.d/10-wifi-rtl8xxxu.conf >/dev/null <<EOF
[connection]
wifi.powersave = 2

[device]
wifi.scan-rand-mac-address = no
EOF

sudo mkdir -p /etc/NetworkManager/dnsmasq-shared.d
sudo tee /etc/NetworkManager/dnsmasq-shared.d/starfinder.conf >/dev/null <<EOF
# Risoluzione DNS locale offline su StarFinder-AP (nessun captive portal hijack globale)
address=/starfinder.local/${AP_IP}
EOF

if [[ -d /run/systemd/system ]]; then
  sudo systemctl reload NetworkManager >/dev/null 2>&1 || true
fi

sudo nmcli con delete "${AP_SSID}" >/dev/null 2>&1 || true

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

if [[ -e /sys/class/net/wlan0/device ]]; then
  WLAN_DEV_PATH="$(readlink -f /sys/class/net/wlan0/device 2>/dev/null || true)"
  for candidate in "${WLAN_DEV_PATH}/power/control" "${WLAN_DEV_PATH}/../power/control"; do
    if [[ -f "${candidate}" ]]; then
      echo "on" | sudo tee "${candidate}" >/dev/null 2>&1 || true
      break
    fi
  done
fi

ACTIVE_WIFI="$(nmcli -t -f TYPE,STATE,CONNECTION dev status 2>/dev/null | grep '^wifi:connected:' || true)"
if [[ -n "${ACTIVE_WIFI}" ]]; then
  echo "[WARN] Connessione Wi-Fi attiva rilevata: profilo '${AP_SSID}' salvato senza interrompere SSH (attivo al riavvio)."
else
  sudo nmcli con up "${AP_SSID}" || echo "[WARN] Profilo salvato; si attiverà automaticamente al riavvio o all'inserimento del dongle Wi-Fi."
fi

if command -v vcgencmd >/dev/null 2>&1; then
  THROTTLED_RAW="$(vcgencmd get_throttled 2>/dev/null || true)"
  THROTTLED_HEX="${THROTTLED_RAW#throttled=}"
  if [[ -n "${THROTTLED_HEX}" ]]; then
    THROTTLED_VAL=$((THROTTLED_HEX))
    if (( (THROTTLED_VAL & 0x10001) != 0 )); then
      echo "[WARN] Rilevato undervoltage Raspberry Pi (get_throttled=${THROTTLED_HEX}): usa un alimentatore 5V stabile (>= 2.5A) e un cavo corto."
    fi
  fi
fi

# Configurazione idempotente e riavvio automatico del servizio systemd (:80 + :443)
PYTHON_BIN="${VENV_DIR}/bin/python"
if [[ ! -x "${PYTHON_BIN}" ]]; then
  PYTHON_BIN="$(command -v python3 || echo /usr/bin/python3)"
fi

sudo tee "${SERVICE_PATH}" >/dev/null <<EOF
[Unit]
Description=StarFinder Push-To Plate-Solving Server (HTTP :80 + HTTPS :443 + WS/WSS)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${TARGET_USER}
SupplementaryGroups=i2c video
WorkingDirectory=${PI_SERVER_DIR}
ExecStart=${PYTHON_BIN} ${PI_SERVER_DIR}/ws_server.py --host 0.0.0.0 --port 80 --ssl-port 443 --db ${DB_FILE}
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
  if sudo systemctl is-active --quiet "${SERVICE_NAME}"; then
    sudo systemctl restart "${SERVICE_NAME}"
  else
    sudo systemctl enable --now "${SERVICE_NAME}"
  fi
  echo "[OK]   Servizio ${SERVICE_NAME} ricaricato e attivo su HTTP (:80) e HTTPS (:443)."
fi

echo "[OK]   Hotspot '${AP_SSID}' configurato (Rete aperta — nessuna password)."
echo "[OK]   Apri http://${AP_IP}/ oppure http://starfinder.local/ dal telefono."
