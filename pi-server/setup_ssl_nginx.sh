#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder — Configurazione ZeroSSL + dnsmasq (Offline DNS) + Avahi + Nginx
# Doppia Modalità ("Redirect Intelligente"):
#   - Hotspot (192.168.4.1:80)  -> 301 https://starfinder.accesscam.org$request_uri
#   - Rete esterna / Casa (:80) -> HTTP diretto via proxy_pass (incluso WebSocket)
#   - HTTPS (:443)              -> ZeroSSL TLS 1.2/1.3 per starfinder.accesscam.org
#
# Uso sul Raspberry Pi 2 (passando la cartella con i 3 file ZeroSSL, fuori da Git):
#   sudo bash ~/StarFinder/pi-server/setup_ssl_nginx.sh /tmp/starfinder-ssl
# oppure con percorsi espliciti:
#   sudo bash ~/StarFinder/pi-server/setup_ssl_nginx.sh \
#     --cert /tmp/certificate.crt \
#     --ca   /tmp/ca_bundle.crt \
#     --key  /tmp/private.key
# ==============================================================================

DOMAIN="starfinder.accesscam.org"
LOCAL_HOSTNAME="starfinder"
AP_IP="192.168.4.1"
SSL_DIR="/etc/ssl/starfinder"
FULLCHAIN_PATH="${SSL_DIR}/fullchain.pem"
PRIVKEY_PATH="${SSL_DIR}/privkey.pem"
SERVICE_NAME="starfinder.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"
DEFAULT_BACKEND_PORT="8080"

CERT_SRC=""
CA_SRC=""
KEY_SRC=""
CERT_DIR=""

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

if [[ "${EUID}" -ne 0 ]]; then
  error "Esegui questo script con sudo: sudo bash $0 <cartella_certificati>"
  exit 1
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --cert) CERT_SRC="$2"; shift 2 ;;
    --ca)   CA_SRC="$2"; shift 2 ;;
    --key)  KEY_SRC="$2"; shift 2 ;;
    -h|--help)
      echo "Uso: sudo bash $0 <cartella_con_certificate.crt_ca_bundle.crt_private.key>"
      echo "  oppure: sudo bash $0 --cert <certificate.crt> --ca <ca_bundle.crt> --key <private.key>"
      exit 0
      ;;
    *)
      if [[ -z "${CERT_DIR}" ]]; then
        CERT_DIR="$1"
        shift
      else
        error "Argomento non riconosciuto: $1"
        exit 1
      fi
      ;;
  esac
done

if [[ -n "${CERT_DIR}" ]]; then
  CERT_SRC="${CERT_SRC:-${CERT_DIR}/certificate.crt}"
  CA_SRC="${CA_SRC:-${CERT_DIR}/ca_bundle.crt}"
  KEY_SRC="${KEY_SRC:-${CERT_DIR}/private.key}"
fi

echo -e "\n${BOLD}${CYAN}★ StarFinder — Setup ZeroSSL (${DOMAIN}) + dnsmasq + Avahi + Nginx ★${NC}\n"

# ------------------------------------------------------------------------------
# 1. Installazione certificati ZeroSSL in /etc/ssl/starfinder/
# ------------------------------------------------------------------------------
info "1/5 — Installazione certificati ZeroSSL in ${SSL_DIR}..."
mkdir -p "${SSL_DIR}"
chmod 755 "${SSL_DIR}"

if [[ -n "${CERT_SRC}" || -n "${CA_SRC}" || -n "${KEY_SRC}" ]]; then
  for f in "${CERT_SRC}" "${CA_SRC}" "${KEY_SRC}"; do
    if [[ ! -f "${f}" ]]; then
      error "File certificato mancante: ${f}"
      exit 1
    fi
  done

  TMP_FULLCHAIN="$(mktemp)"
  cat "${CERT_SRC}" > "${TMP_FULLCHAIN}"
  printf '\n' >> "${TMP_FULLCHAIN}"
  cat "${CA_SRC}" >> "${TMP_FULLCHAIN}"

  install -o root -g root -m 644 "${TMP_FULLCHAIN}" "${FULLCHAIN_PATH}"
  install -o root -g root -m 600 "${KEY_SRC}" "${PRIVKEY_PATH}"
  rm -f "${TMP_FULLCHAIN}"
  ok "Certificati installati: ${FULLCHAIN_PATH} (644) e ${PRIVKEY_PATH} (600)."
elif [[ -f "${FULLCHAIN_PATH}" && -f "${PRIVKEY_PATH}" ]]; then
  chmod 644 "${FULLCHAIN_PATH}"
  chmod 600 "${PRIVKEY_PATH}"
  chown root:root "${FULLCHAIN_PATH}" "${PRIVKEY_PATH}"
  ok "Certificati già presenti in ${SSL_DIR} (permessi 644/600 verificati)."
else
  error "Nessun certificato trovato in ${SSL_DIR} e nessun percorso fornito."
  error "Passa la cartella contenente certificate.crt, ca_bundle.crt e private.key (es. /tmp/starfinder-ssl)."
  exit 1
fi

# Verifica corrispondenza certificato <-> chiave privata
if command -v openssl >/dev/null 2>&1; then
  CERT_PUB="$(openssl x509 -in "${FULLCHAIN_PATH}" -pubkey -noout 2>/dev/null || true)"
  KEY_PUB="$(openssl pkey -in "${PRIVKEY_PATH}" -pubout 2>/dev/null || true)"
  if [[ -z "${CERT_PUB}" || "${CERT_PUB}" != "${KEY_PUB}" ]]; then
    error "La chiave privata ${PRIVKEY_PATH} NON corrisponde al certificato ${FULLCHAIN_PATH}!"
    exit 1
  fi
  CERT_CN="$(openssl x509 -in "${FULLCHAIN_PATH}" -subject -noout 2>/dev/null || true)"
  CERT_END="$(openssl x509 -in "${FULLCHAIN_PATH}" -enddate -noout 2>/dev/null || true)"
  ok "Verifica OpenSSL superata (${CERT_CN} · ${CERT_END})."
fi

# ------------------------------------------------------------------------------
# 2. Pacchetti di sistema richiesti (nginx, dnsmasq, avahi-daemon)
# ------------------------------------------------------------------------------
info "2/5 — Verifica pacchetti nginx, dnsmasq e avahi-daemon..."
MISSING_PKGS=()
command -v nginx >/dev/null 2>&1 || MISSING_PKGS+=(nginx)
command -v dnsmasq >/dev/null 2>&1 || MISSING_PKGS+=(dnsmasq)
command -v avahi-daemon >/dev/null 2>&1 || MISSING_PKGS+=(avahi-daemon)
if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
  info "Installazione pacchetti mancanti: ${MISSING_PKGS[*]}..."
  apt-get update -y
  DEBIAN_FRONTEND=noninteractive apt-get install -y "${MISSING_PKGS[@]}"
fi
ok "nginx, dnsmasq e avahi-daemon disponibili."

# ------------------------------------------------------------------------------
# 3. DNS locale offline (dnsmasq) e mDNS (Avahi) senza hijack globale
# ------------------------------------------------------------------------------
info "3/5 — Configurazione dnsmasq offline (${DOMAIN} -> ${AP_IP}) e Avahi (${LOCAL_HOSTNAME}.local)..."

# Configurazione /etc/dnsmasq.d/starfinder.conf (SOLO domini StarFinder, nessun address=/#/)
mkdir -p /etc/dnsmasq.d
cat <<EOF > /etc/dnsmasq.d/starfinder.conf
# StarFinder — Risoluzione DNS locale offline (nessun captive portal hijack globale)
address=/${DOMAIN}/${AP_IP}
address=/${LOCAL_HOSTNAME}.local/${AP_IP}
EOF
chmod 644 /etc/dnsmasq.d/starfinder.conf
ok "Scritto /etc/dnsmasq.d/starfinder.conf (solo ${DOMAIN} e ${LOCAL_HOSTNAME}.local -> ${AP_IP})."

# Se NetworkManager gestisce l'hotspot (ipv4.method shared), aggiorna dnsmasq-shared.d
# rimuovendo eventuali vecchie regole address=/#/ e prevenendo conflitti sulla porta 53
NM_SHARED_HOTSPOT=0
if command -v nmcli >/dev/null 2>&1 || [[ -d /etc/NetworkManager ]]; then
  NM_SHARED_HOTSPOT=1
  mkdir -p /etc/NetworkManager/dnsmasq-shared.d
  cat <<EOF > /etc/NetworkManager/dnsmasq-shared.d/starfinder.conf
# StarFinder — Risoluzione locale offline sull'Hotspot StarFinder-AP (nessun hijack globale)
address=/${DOMAIN}/${AP_IP}
address=/${LOCAL_HOSTNAME}.local/${AP_IP}
EOF
  chmod 644 /etc/NetworkManager/dnsmasq-shared.d/starfinder.conf
  ok "Aggiornato /etc/NetworkManager/dnsmasq-shared.d/starfinder.conf (rimosso hijack globale address=/#/)."

  # Evita conflitto porta 53 tra dnsmasq.service standalone e il dnsmasq interno di NetworkManager (192.168.4.1)
  cat <<EOF > /etc/dnsmasq.d/starfinder-nm-coexist.conf
# Coesistenza pulita con NetworkManager ipv4.method=shared (wlan0 192.168.4.1 gestito da NM)
bind-interfaces
interface=lo
listen-address=127.0.0.1
no-dhcp-interface=lo
EOF
  chmod 644 /etc/dnsmasq.d/starfinder-nm-coexist.conf
  ok "Configurata coesistenza porta 53 tra dnsmasq standalone (lo) e NetworkManager Hotspot (wlan0)."
fi

# Verifica sintassi dnsmasq, abilita e riavvia
dnsmasq --test
systemctl enable dnsmasq
systemctl restart dnsmasq
ok "Servizio dnsmasq verificato, abilitato al boot e riavviato."

if [[ "${NM_SHARED_HOTSPOT}" -eq 1 ]] && systemctl is-active --quiet NetworkManager 2>/dev/null; then
  systemctl reload NetworkManager 2>/dev/null || true
  # Se l'Hotspot StarFinder-AP è attivo ora, ricaricalo per applicare subito il nuovo dnsmasq-shared.d
  if nmcli -t -f NAME,DEVICE con show --active 2>/dev/null | grep -q '^StarFinder-AP:'; then
    info "Ricarico profilo Hotspot StarFinder-AP per applicare subito la risoluzione DNS..."
    nmcli con up StarFinder-AP >/dev/null 2>&1 || warn "Impossibile ricaricare StarFinder-AP ora (verrà applicato al prossimo avvio)."
  fi
fi

# Verifica hostname starfinder e avahi-daemon attivo per mDNS su reti Wi-Fi esterne
CURRENT_HOST="$(hostname 2>/dev/null || true)"
if [[ "${CURRENT_HOST}" != "${LOCAL_HOSTNAME}" ]]; then
  info "Imposto hostname di sistema su '${LOCAL_HOSTNAME}' (attuale: '${CURRENT_HOST}')..."
  if command -v hostnamectl >/dev/null 2>&1; then
    hostnamectl set-hostname "${LOCAL_HOSTNAME}"
  else
    echo "${LOCAL_HOSTNAME}" > /etc/hostname
    hostname "${LOCAL_HOSTNAME}" || true
  fi
fi
if ! grep -Eq "^[[:space:]]*127\.0\.1\.1[[:space:]].*\b${LOCAL_HOSTNAME}\b" /etc/hosts; then
  if grep -Eq "^[[:space:]]*127\.0\.1\.1[[:space:]]" /etc/hosts; then
    sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t${LOCAL_HOSTNAME}/" /etc/hosts
  else
    printf '127.0.1.1\t%s\n' "${LOCAL_HOSTNAME}" >> /etc/hosts
  fi
fi
systemctl enable avahi-daemon
systemctl restart avahi-daemon
ok "avahi-daemon attivo e abilitato al boot (hostname: $(hostname) -> ${LOCAL_HOSTNAME}.local)."

# ------------------------------------------------------------------------------
# 4. Rilevamento porta interna StarFinder & migrazione a 127.0.0.1:8080 se su :80/:443
# ------------------------------------------------------------------------------
info "4/5 — Controllo porta interna del servizio ${SERVICE_NAME}..."
BACKEND_PORT="${DEFAULT_BACKEND_PORT}"

if [[ -f "${SERVICE_PATH}" ]]; then
  CURRENT_PORT="$(grep -oE -- '--port[[:space:]]+[0-9]+' "${SERVICE_PATH}" | awk '{print $2}' | head -n1 || true)"
  if [[ -n "${CURRENT_PORT}" && "${CURRENT_PORT}" != "80" && "${CURRENT_PORT}" != "443" ]]; then
    BACKEND_PORT="${CURRENT_PORT}"
    ok "StarFinder gira già sulla porta interna ${BACKEND_PORT}."
  else
    info "StarFinder usava direttamente le porte 80/443: sposto il backend interno su 127.0.0.1:${BACKEND_PORT} (--ssl-port 0) dietro Nginx..."
    sed -i -E "s|--host[[:space:]]+[^[:space:]]+|--host 127.0.0.1|g" "${SERVICE_PATH}"
    sed -i -E "s|--port[[:space:]]+[0-9]+|--port ${BACKEND_PORT}|g" "${SERVICE_PATH}"
    if grep -q -- '--ssl-port' "${SERVICE_PATH}"; then
      sed -i -E "s|--ssl-port[[:space:]]+[0-9]+|--ssl-port 0|g" "${SERVICE_PATH}"
    else
      sed -i -E "s|--port ${BACKEND_PORT}|--port ${BACKEND_PORT} --ssl-port 0|" "${SERVICE_PATH}"
    fi
    systemctl daemon-reload
    systemctl restart "${SERVICE_NAME}"
    ok "${SERVICE_NAME} riconfigurato su 127.0.0.1:${BACKEND_PORT} (TLS delegato a Nginx)."
  fi
else
  warn "${SERVICE_PATH} non trovato: uso porta backend predefinita 127.0.0.1:${BACKEND_PORT}."
fi

# ------------------------------------------------------------------------------
# 5. Configurazione Nginx Reverse Proxy "Redirect Intelligente" (Doppia Modalità)
# ------------------------------------------------------------------------------
info "5/5 — Configurazione Nginx Reverse Proxy (Hotspot :80 -> HTTPS 301 | LAN :80 -> HTTP diretto | :443 -> ZeroSSL)..."

# Rileva versione Nginx per direttiva HTTP/2 senza deprecation warning (>= 1.25.1 usa 'http2 on;')
NGINX_VER="$(nginx -v 2>&1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -n1 || echo '1.22.0')"
LISTEN_443_LINES="    listen 443 ssl http2 default_server;\n    listen [::]:443 ssl http2 default_server;"
if [[ "$(printf '%s\n' "1.25.1" "${NGINX_VER}" | sort -V | head -n1)" == "1.25.1" ]]; then
  LISTEN_443_LINES="    listen 443 ssl default_server;\n    listen [::]:443 ssl default_server;\n    http2 on;"
fi

NGINX_SITE="/etc/nginx/sites-available/starfinder"
cat <<EOF > "${NGINX_SITE}"
# StarFinder — Reverse Proxy Nginx con "Redirect Intelligente" (Doppia Modalità)
# Generato da pi-server/setup_ssl_nginx.sh

map \$http_upgrade \$connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;

    # 1) Modalità Hotspot (richiesta arrivata sull'IP ${AP_IP}):
    #    Redirect 301 automatico verso HTTPS su ${DOMAIN}, indipendentemente dall'Host digitato
    #    (${LOCAL_HOSTNAME}.local, ${AP_IP}, ${DOMAIN}, ecc.).
    #    L'uso di \$server_addr evita errori di bind all'avvio quando l'Hotspot non è attivo.
    if (\$server_addr = "${AP_IP}") {
        return 301 https://${DOMAIN}\$request_uri;
    }

    # 2) Modalità Rete Esterna / Casa / LAN (qualsiasi altro IP locale):
    #    Nessun redirect verso HTTPS; servi direttamente la PWA StarFinder + WebSocket.
    client_max_body_size 20M;

    location /ws {
        proxy_pass http://127.0.0.1:${BACKEND_PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
    }

    location / {
        proxy_pass http://127.0.0.1:${BACKEND_PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_buffering off;
    }
}

server {
$(echo -e "${LISTEN_443_LINES}")
    server_name ${DOMAIN} _;

    ssl_certificate     ${FULLCHAIN_PATH};
    ssl_certificate_key ${PRIVKEY_PATH};
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_ciphers         HIGH:!aNULL:!MD5;
    ssl_prefer_server_ciphers on;
    ssl_session_cache   shared:SSL:10m;
    ssl_session_timeout 10m;

    client_max_body_size 20M;

    location /ws {
        proxy_pass http://127.0.0.1:${BACKEND_PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
    }

    location / {
        proxy_pass http://127.0.0.1:${BACKEND_PORT};
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$connection_upgrade;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_buffering off;
    }
}
EOF

ln -sf "${NGINX_SITE}" /etc/nginx/sites-enabled/starfinder
rm -f /etc/nginx/sites-enabled/default

nginx -t
systemctl enable nginx
systemctl restart nginx
ok "Nginx validato (nginx -t OK), abilitato al boot e avviato!"

# ------------------------------------------------------------------------------
# Verifiche automatiche finali
# ------------------------------------------------------------------------------
echo ""
info "Esecuzione verifiche finali (DNS, HTTP diretto LAN, Redirect Hotspot, HTTPS ZeroSSL)..."

# Attesa breve avvio backend
for _i in $(seq 1 15); do
  if curl -fsS --max-time 2 "http://127.0.0.1:${BACKEND_PORT}/api/status" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

# 1. DNS locale offline
if command -v dig >/dev/null 2>&1; then
  DNS_RES="$(dig +short @127.0.0.1 "${DOMAIN}" A | head -n1 || true)"
  if [[ "${DNS_RES}" == "${AP_IP}" ]]; then
    ok "DNS locale (dnsmasq @127.0.0.1): ${DOMAIN} -> ${DNS_RES}"
  else
    warn "dig @127.0.0.1 ${DOMAIN} ha restituito '${DNS_RES}' (atteso ${AP_IP})"
  fi
elif command -v getent >/dev/null 2>&1; then
  info "Verifica DNS (dig non installato): $(getent ahostsv4 "${DOMAIN}" | head -n1 || true)"
fi

# 2. HTTP diretto su IP non-hotspot (es. 127.0.0.1 / IP LAN)
HTTP_CODE="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 4 "http://127.0.0.1/" || echo '000')"
if [[ "${HTTP_CODE}" == "200" ]]; then
  ok "Nginx HTTP diretto (IP non-hotspot 127.0.0.1:80): HTTP ${HTTP_CODE} (nessun redirect a HTTPS)."
else
  warn "Nginx HTTP 127.0.0.1:80 ha restituito HTTP ${HTTP_CODE} (atteso 200)."
fi

# 3. Redirect 301 sull'IP dell'Hotspot 192.168.4.1 (se l'interfaccia ha 192.168.4.1 attivo)
if ip -4 addr show | grep -q "${AP_IP}"; then
  HS_HEADERS="$(curl -sS -I --max-time 4 "http://${AP_IP}/" || true)"
  if echo "${HS_HEADERS}" | grep -qiE '^HTTP/[0-9.]+ 301' && echo "${HS_HEADERS}" | grep -qi "location: https://${DOMAIN}/"; then
    ok "Nginx Hotspot (${AP_IP}:80): 301 -> https://${DOMAIN}/ verificato!"
  else
    warn "Risposta inattesa su http://${AP_IP}/: ${HS_HEADERS}"
  fi
else
  info "IP Hotspot ${AP_IP} non attualmente assegnato (Pi su rete esterna): la regola 301 su \$server_addr=${AP_IP} si attiverà automaticamente in Modalità Hotspot."
fi

# 4. HTTPS ZeroSSL su porta 443 (senza -k, verifica catena TLS completa!)
HTTPS_CODE="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 --resolve "${DOMAIN}:443:127.0.0.1" "https://${DOMAIN}/api/status" || echo '000')"
if [[ "${HTTPS_CODE}" == "200" ]]; then
  ok "Nginx HTTPS (${DOMAIN}:443 ZeroSSL validato senza -k): HTTP ${HTTPS_CODE}!"
else
  warn "Verifica HTTPS ${DOMAIN}:443 ha restituito HTTP ${HTTPS_CODE} (controlla /etc/ssl/starfinder e /var/log/nginx/error.log)."
fi

# 5. Verifica Git pulito (zero file .crt/.key/.pem tracciati)
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -d "${REPO_DIR}/.git" ]]; then
  LEAKED="$(git -C "${REPO_DIR}" status --porcelain | grep -iE '\.(crt|key|pem)$' || true)"
  if [[ -z "${LEAKED}" ]]; then
    ok "Repository Git pulito: nessun file .crt, .key o .pem tracciato."
  else
    error "ATTENZIONE: rilevati file certificato nel repository Git:\n${LEAKED}"
    exit 1
  fi
fi

echo -e "\n${GREEN}${BOLD}==================================================================${NC}"
echo -e "${GREEN}${BOLD}  Configurazione ZeroSSL + dnsmasq + Avahi + Nginx COMPLETATA!${NC}"
echo -e "${GREEN}${BOLD}==================================================================${NC}"
echo -e "  Backend interno : ${BOLD}http://127.0.0.1:${BACKEND_PORT}${NC}"
echo -e "  Hotspot (Campo) : ${BOLD}https://${DOMAIN}/${NC}  (http://${AP_IP} -> 301 HTTPS)"
echo -e "  Wi-Fi Esterno   : ${BOLD}http://${LOCAL_HOSTNAME}.local/${NC}  (HTTP diretto, nessun redirect)"
echo ""
