#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder — Script di Aggiornamento Rapido
# Uso:
#   ~/StarFinder/update.sh
# ==============================================================================

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PI_SERVER_DIR="${REPO_DIR}/pi-server"
VENV_DIR="${PI_SERVER_DIR}/venv"
DB_FILE_FOV30="${PI_SERVER_DIR}/data/starfinder_fov30.npz"
DB_FILE_FOV60="${PI_SERVER_DIR}/data/starfinder_fov60.npz"
DB_FILE_FOV77="${PI_SERVER_DIR}/data/starfinder_fov77.npz"
SWAP_FILE="/var/swap_build"
SWAP_CREATED=0
SERVICE_NAME="starfinder.service"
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
trap 'error "Aggiornamento interrotto alla riga ${LINENO}."' ERR

echo -e "\n${BOLD}${RED}★ StarFinder — Aggiornamento Rapido ★${NC}\n"

# ------------------------------------------------------------------------------
# 1. Verifica repository Git valido
# ------------------------------------------------------------------------------
info "1/4 — Verifica cartella progetto (${REPO_DIR})..."
if [[ ! -d "${REPO_DIR}/.git" ]]; then
  error "La directory ${REPO_DIR} non è un repository Git valido (.git non trovato)."
  exit 1
fi
ok "Repository Git rilevato: ${REPO_DIR}"

# ------------------------------------------------------------------------------
# 2. Download pulito degli aggiornamenti da GitHub (preserva file non tracciati)
# ------------------------------------------------------------------------------
info "2/4 — Download aggiornamenti da GitHub (origin/main)..."
read_repo_version() {
  local fallback="${1:-sconosciuta}"
  local ver=""
  if [[ -f "${REPO_DIR}/VERSION" ]]; then
    ver="$(tr -d '[:space:]' < "${REPO_DIR}/VERSION" 2>/dev/null || true)"
  fi
  if [[ -z "${ver}" ]]; then
    ver="$(git -C "${REPO_DIR}" describe --tags --abbrev=0 HEAD 2>/dev/null || true)"
  fi
  if [[ -z "${ver}" ]]; then
    ver="${fallback}"
  elif [[ "${ver}" != v* && "${ver}" =~ ^[0-9]+\.[0-9]+\.[0-9]+ ]]; then
    ver="v${ver}"
  fi
  echo "${ver}"
}

OLD_REV="$(git -C "${REPO_DIR}" rev-parse --short HEAD)"
OLD_VERSION="$(read_repo_version "${OLD_REV}")"
git -C "${REPO_DIR}" fetch origin
git -C "${REPO_DIR}" reset --hard origin/main >/dev/null
NEW_REV="$(git -C "${REPO_DIR}" rev-parse --short HEAD)"
NEW_VERSION="$(read_repo_version "${NEW_REV}")"

# Ripristina permessi di esecuzione sugli script principali
chmod +x "${REPO_DIR}/update.sh" "${REPO_DIR}/install.sh" 2>/dev/null || true
chmod +x "${PI_SERVER_DIR}/setup_pi.sh" 2>/dev/null || true

if [[ "${OLD_REV}" == "${NEW_REV}" ]]; then
  ok "StarFinder è già all'ultima versione (${NEW_VERSION})."
elif [[ "${OLD_VERSION}" != "${NEW_VERSION}" ]]; then
  ok "Codice aggiornato: ${OLD_VERSION} -> ${NEW_VERSION} (${OLD_REV} -> ${NEW_REV})"
else
  ok "Codice aggiornato: ${NEW_VERSION} (${OLD_REV} -> ${NEW_REV})"
fi

# ------------------------------------------------------------------------------
# 3. Aggiornamento dipendenze Python (solo se necessario) & Database Stellare
# ------------------------------------------------------------------------------
info "3/4 — Verifica dipendenze Python e database stellare..."
REQ_CHANGED=""
if [[ "${OLD_REV}" != "${NEW_REV}" ]]; then
  REQ_CHANGED="$(git -C "${REPO_DIR}" diff --name-only "${OLD_REV}" "${NEW_REV}" -- pi-server/requirements.txt || true)"
fi

if [[ -n "${REQ_CHANGED}" ]]; then
  if [[ -x "${VENV_DIR}/bin/pip" ]]; then
    info "Rilevate modifiche in pi-server/requirements.txt: aggiorno dipendenze nel virtualenv..."
    "${VENV_DIR}/bin/pip" install -r "${PI_SERVER_DIR}/requirements.txt"
    ok "Dipendenze Python aggiornate."
  else
    warn "Virtualenv non trovato in ${VENV_DIR}: salto pip install."
  fi
else
  ok "Nessuna modifica a pi-server/requirements.txt: salto pip install."
fi

if [[ -f "${DB_FILE_FOV30}" && -f "${DB_FILE_FOV60}" && -f "${DB_FILE_FOV77}" ]]; then
  ok "Database stellari presenti (FOV 30° [15°–40°], FOV 60° [50°–65°] & FOV 77° [66°–88°])."
else
  warn "Database stellare mancante (FOV 30°, 60° o 77°): avvio rigenerazione..."
  TOTAL_RAM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo 2>/dev/null || echo 2048)"
  if [[ "${TOTAL_RAM_MB}" -lt 1536 ]]; then
    warn "RAM < 1.5 GB (${TOTAL_RAM_MB} MB): attivo temporaneamente 1 GB di swap (${SWAP_FILE}) anti-OOM..."
    if ! sudo fallocate -l 1G "${SWAP_FILE}" 2>/dev/null; then
      sudo dd if=/dev/zero of="${SWAP_FILE}" bs=1M count=1024 status=progress
    fi
    sudo chmod 600 "${SWAP_FILE}"
    sudo mkswap "${SWAP_FILE}" >/dev/null
    sudo swapon "${SWAP_FILE}"
    SWAP_CREATED=1
  fi

  PYTHON_BIN="${VENV_DIR}/bin/python"
  if [[ ! -x "${PYTHON_BIN}" ]]; then
    PYTHON_BIN="python3"
  fi
  if [[ ! -f "${DB_FILE_FOV30}" ]]; then
    "${PYTHON_BIN}" "${PI_SERVER_DIR}/build_db.py" --profile fov30
    ok "Database stellare FOV 30° (15°–40°) generato: ${DB_FILE_FOV30}"
  fi
  if [[ ! -f "${DB_FILE_FOV60}" ]]; then
    "${PYTHON_BIN}" "${PI_SERVER_DIR}/build_db.py" --profile fov60
    ok "Database stellare FOV 60° (50°–65°) generato: ${DB_FILE_FOV60}"
  fi
  if [[ ! -f "${DB_FILE_FOV77}" ]]; then
    "${PYTHON_BIN}" "${PI_SERVER_DIR}/build_db.py" --profile fov77
    ok "Database stellare FOV 77° (66°–88°) generato: ${DB_FILE_FOV77}"
  fi
  cleanup_temp_swap
fi

DB_STATUS_FOV30=$([[ -f "${DB_FILE_FOV30}" ]] && echo "fov30 OK" || echo "fov30 MANCANTE")
DB_STATUS_FOV60=$([[ -f "${DB_FILE_FOV60}" ]] && echo "fov60 OK" || echo "fov60 MANCANTE")
DB_STATUS_FOV77=$([[ -f "${DB_FILE_FOV77}" ]] && echo "fov77 OK" || echo "fov77 MANCANTE")

# ------------------------------------------------------------------------------
# 4. Certificato SSL idempotente, riavvio automatico systemd & riepilogo
# ------------------------------------------------------------------------------
NGINX_PROXY_ACTIVE=0
if [[ -f "/etc/nginx/sites-enabled/starfinder" && -f "/etc/ssl/starfinder/fullchain.pem" ]]; then
  NGINX_PROXY_ACTIVE=1
fi

SSL_DIR="/etc/starfinder/ssl"
SSL_CERT="${SSL_DIR}/cert.pem"
SSL_KEY="${SSL_DIR}/key.pem"
CURRENT_USER="${USER:-$(id -un)}"
if [[ "${NGINX_PROXY_ACTIVE}" -eq 0 && ( ! -f "${SSL_CERT}" || ! -f "${SSL_KEY}" ) ]] && command -v openssl >/dev/null 2>&1; then
  info "Generazione certificato SSL autofirmato mancante in ${SSL_DIR}..."
  sudo mkdir -p "${SSL_DIR}"
  LOCAL_IP_FOR_SAN="$(hostname -I 2>/dev/null | awk '{print $1}')"
  SAN_LIST="DNS:starfinder.local,DNS:localhost,IP:127.0.0.1,IP:${AP_IP}"
  if [[ -n "${LOCAL_IP_FOR_SAN}" && "${LOCAL_IP_FOR_SAN}" != "127.0.0.1" && "${LOCAL_IP_FOR_SAN}" != "${AP_IP}" ]]; then
    SAN_LIST="${SAN_LIST},IP:${LOCAL_IP_FOR_SAN}"
  fi
  sudo openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "${SSL_KEY}" \
    -out "${SSL_CERT}" \
    -days 3650 \
    -subj "/CN=starfinder.local/O=StarFinder" \
    -addext "subjectAltName=${SAN_LIST}" >/dev/null 2>&1 || true
  if [[ -f "${SSL_CERT}" && -f "${SSL_KEY}" ]]; then
    sudo chown -R "${CURRENT_USER}:${CURRENT_USER}" "${SSL_DIR}"
    sudo chmod 755 "${SSL_DIR}"
    sudo chmod 644 "${SSL_CERT}"
    sudo chmod 640 "${SSL_KEY}"
    ok "Certificato SSL creato in ${SSL_DIR}."
  fi
fi

# Permessi sudo mirati (senza password) per gestione Wi-Fi / OTA / Avahi dalla PWA
# Risolve sempre l'utente non-root del servizio (mai root, anche se eseguito con sudo)
SERVICE_USER=""
if [[ -f "/etc/systemd/system/${SERVICE_NAME}" ]]; then
  SERVICE_USER="$(awk -F= '/^User=/{print $2; exit}' "/etc/systemd/system/${SERVICE_NAME}" | tr -d '[:space:]' || true)"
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
    ok "Permessi PWA Wi-Fi/OTA verificati per '${SERVICE_USER}' in /etc/sudoers.d/starfinder-wifi (0440)."
  else
    warn "Validazione visudo fallita per /etc/sudoers.d/starfinder-wifi: salto."
  fi
  rm -f "${SUDOERS_TMP}"
else
  warn "Utente non-root del servizio non trovato: impossibile scrivere /etc/sudoers.d/starfinder-wifi."
fi

# Migrazione idempotente Hotspot StarFinder-AP a rete APERTA (nessuna password) + avvio sempre in Hotspot
if command -v nmcli >/dev/null 2>&1; then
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

  AP_SSID="StarFinder-AP"
  if nmcli -t -f NAME connection show 2>/dev/null | grep -qx "${AP_SSID}"; then
    sudo nmcli connection modify "${AP_SSID}" \
      802-11-wireless.mode ap \
      802-11-wireless.band bg \
      802-11-wireless.powersave 2 \
      802-11-wireless.mac-address "" \
      connection.interface-name "" \
      ipv4.method shared \
      ipv4.addresses "${AP_IP}/24" \
      ipv6.method disabled \
      connection.autoconnect yes \
      connection.autoconnect-priority 100 >/dev/null 2>&1 || true
    sudo nmcli connection modify "${AP_SSID}" remove 802-11-wireless-security >/dev/null 2>&1 || true
  else
    sudo nmcli connection add \
      type wifi \
      ifname '*' \
      con-name "${AP_SSID}" \
      autoconnect yes \
      ssid "${AP_SSID}" >/dev/null 2>&1 || true
    sudo nmcli connection modify "${AP_SSID}" \
      802-11-wireless.mode ap \
      802-11-wireless.band bg \
      802-11-wireless.powersave 2 \
      802-11-wireless.mac-address "" \
      connection.interface-name "" \
      ipv4.method shared \
      ipv4.addresses "${AP_IP}/24" \
      ipv6.method disabled \
      connection.autoconnect yes \
      connection.autoconnect-priority 100 >/dev/null 2>&1 || true
  fi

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
          connection.autoconnect-priority 0 >/dev/null 2>&1 || true
      fi
    fi
  done < <(nmcli -t -f UUID,TYPE,NAME connection show 2>/dev/null || true)
  ok "Profilo Hotspot '${AP_SSID}' aggiornato: rete aperta (nessuna password) e predefinita al boot."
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

info "4/4 — Verifica e riavvio servizio systemd (${SERVICE_NAME})..."
SERVICE_STATUS="non installato"
PORTS_STATUS="non verificato"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"
if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]] && \
   { [[ -f "${SERVICE_PATH}" ]] || systemctl list-unit-files 2>/dev/null | grep -q "^${SERVICE_NAME}"; }; then
  # Assicura accesso I2C/Video, porta HTTPS 443 e permessi sudo nmcli (NoNewPrivileges=no, no CapabilityBoundingSet)
  if [[ -f "${SERVICE_PATH}" ]]; then
    if ! grep -q "SupplementaryGroups=i2c" "${SERVICE_PATH}"; then
      sudo sed -i '/^User=/a SupplementaryGroups=i2c video' "${SERVICE_PATH}" || true
    fi
    if [[ "${NGINX_PROXY_ACTIVE}" -eq 0 ]] && grep -q "ws_server.py" "${SERVICE_PATH}" && ! grep -q -- "--ssl-port" "${SERVICE_PATH}"; then
      sudo sed -i 's|--port 80|--port 80 --ssl-port 443|' "${SERVICE_PATH}" || true
    fi
    if grep -q '^CapabilityBoundingSet=' "${SERVICE_PATH}"; then
      sudo sed -i '/^CapabilityBoundingSet=/d' "${SERVICE_PATH}" || true
    fi
    if grep -q '^NoNewPrivileges=' "${SERVICE_PATH}"; then
      sudo sed -i 's|^NoNewPrivileges=.*|NoNewPrivileges=no|' "${SERVICE_PATH}" || true
    else
      sudo sed -i '/^\[Service\]/a NoNewPrivileges=no' "${SERVICE_PATH}" || true
    fi
  fi
  sudo usermod -aG i2c,video "${USER:-$(id -un)}" 2>/dev/null || true
  sudo systemctl daemon-reload
  sudo systemctl restart "${SERVICE_NAME}"
  sleep 2
  if sudo systemctl is-active --quiet "${SERVICE_NAME}"; then
    SERVICE_STATUS="active (in esecuzione)"
    ok "Servizio ${SERVICE_NAME} riavviato correttamente."

    # Verifica che entrambe le porte 80 (HTTP) e 443 (HTTPS) rispondano (retry fino a 20s per avvio Python/NumPy su Pi 2)
    info "Attesa avvio porte HTTP (:80) e HTTPS (:443)..."
    HTTP_OK=0
    HTTPS_OK=0
    for _try in $(seq 1 20); do
      if command -v curl >/dev/null 2>&1; then
        [[ "${HTTP_OK}" -eq 0 ]] && curl -fsS --max-time 2 "http://127.0.0.1/api/status" >/dev/null 2>&1 && HTTP_OK=1 || true
        [[ "${HTTPS_OK}" -eq 0 ]] && curl -kfsS --max-time 2 "https://127.0.0.1/api/status" >/dev/null 2>&1 && HTTPS_OK=1 || true
      elif command -v ss >/dev/null 2>&1; then
        [[ "${HTTP_OK}" -eq 0 ]] && ss -tln 2>/dev/null | grep -qE "[:.]80[[:space:]]" && HTTP_OK=1 || true
        [[ "${HTTPS_OK}" -eq 0 ]] && ss -tln 2>/dev/null | grep -qE "[:.]443[[:space:]]" && HTTPS_OK=1 || true
      fi
      if [[ "${HTTP_OK}" -eq 1 && "${HTTPS_OK}" -eq 1 ]]; then
        break
      fi
      sleep 1
    done

    if [[ "${HTTP_OK}" -eq 1 && "${HTTPS_OK}" -eq 1 ]]; then
      PORTS_STATUS="HTTP :80 OK · HTTPS :443 OK"
      ok "Porte verificate: HTTP (:80) e HTTPS (:443) entrambe attive!"
    elif [[ "${HTTP_OK}" -eq 1 ]]; then
      PORTS_STATUS="HTTP :80 OK · HTTPS :443 NON attiva"
      warn "HTTP (:80) attiva, ma HTTPS (:443) non risponde (verifica /etc/starfinder/ssl e journalctl -u ${SERVICE_NAME})."
    else
      PORTS_STATUS="HTTP :80 / HTTPS :443 non raggiungibili"
      warn "Il servizio è attivo ma le porte 80/443 non rispondono ancora."
    fi
  else
    SERVICE_STATUS="errore (controlla: journalctl -u ${SERVICE_NAME} -n 50 --no-pager)"
    warn "Il servizio ${SERVICE_NAME} non risulta attivo dopo il riavvio."
  fi
else
  warn "Servizio ${SERVICE_NAME} non installato su questo sistema: salto il riavvio systemd."
fi

ETH0_IP_SHOW="$(ip -4 -o addr show dev eth0 scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1 || echo "--")"
WLAN0_IP_SHOW="$(ip -4 -o addr show dev wlan0 scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1 || echo "--")"
AVAHI_RES="$(command -v avahi-resolve >/dev/null 2>&1 && avahi-resolve -4 -n starfinder.local 2>/dev/null | awk '{print $2}' || echo "--")"
LOCAL_IP="${ETH0_IP_SHOW}"
if [[ -z "${LOCAL_IP}" || "${LOCAL_IP}" == "--" ]]; then
  LOCAL_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
fi
if [[ -z "${LOCAL_IP}" ]]; then
  LOCAL_IP="${AP_IP}"
fi

if [[ "${OLD_REV}" == "${NEW_REV}" ]]; then
  VERSION_SUMMARY="${NEW_VERSION} (nessuna modifica)"
elif [[ "${OLD_VERSION}" != "${NEW_VERSION}" ]]; then
  VERSION_SUMMARY="${OLD_VERSION} -> ${NEW_VERSION}"
else
  VERSION_SUMMARY="${OLD_VERSION} -> ${NEW_VERSION} (${OLD_REV} -> ${NEW_REV})"
fi

echo ""
echo -e "${GREEN}${BOLD}==============================================================${NC}"
echo -e "${GREEN}${BOLD}  Aggiornamento StarFinder completato!${NC}"
echo -e "${GREEN}${BOLD}==============================================================${NC}"
echo -e "  Versione      : ${BOLD}${VERSION_SUMMARY}${NC}"
echo -e "  Database      : ${BOLD}${DB_STATUS_FOV30} · ${DB_STATUS_FOV60} · ${DB_STATUS_FOV77}${NC}"
echo -e "  Servizio      : ${BOLD}${SERVICE_STATUS}${NC}"
echo -e "  Porte         : ${BOLD}${PORTS_STATUS}${NC}"
echo -e "  Interfacce    : ${BOLD}eth0=${ETH0_IP_SHOW} · wlan0=${WLAN0_IP_SHOW} · mDNS=${AVAHI_RES}${NC}"
if [[ "${NGINX_PROXY_ACTIVE}" -eq 1 ]]; then
  echo -e "  PWA (Hotspot) : ${BOLD}https://starfinder.local/${NC}  oppure  ${BOLD}https://${AP_IP}/${NC}  (CA: /cert)"
  echo -e "  PWA (LAN)     : ${BOLD}https://starfinder.local/${NC}  oppure  ${BOLD}http://${LOCAL_IP}/${NC}"
else
  echo -e "  PWA (Hotspot) : ${BOLD}https://${AP_IP}/${NC}  oppure  ${BOLD}https://starfinder.local/${NC}"
  echo -e "  PWA (LAN)     : ${BOLD}https://${LOCAL_IP}/${NC}  (HTTP :80 attivo)"
fi
echo ""
