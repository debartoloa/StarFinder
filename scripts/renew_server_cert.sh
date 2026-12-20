#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder — Rinnovo Automatico Certificato SSL Server (180 giorni)
# Mantiene invariata la Root CA decennale (`StarFinder Root CA`) così gli utenti
# non devono reinstallarla, emettendo/rinnovando solo il certificato foglia
# (leaf) con validità conforme al limite browser (<= 199 giorni, default 180).
#
# Variabili d'ambiente configurabili:
#   SERVER_CERT_DAYS=180      Durata certificato server (leaf) in giorni
#   CA_CERT_DAYS=3650         Durata Root CA se creata ex-novo (10 anni)
#   MAX_ALLOWED_DAYS=199      Soglia massima validità totale prima del rinnovo
#   RENEW_BEFORE_DAYS=120     Soglia giorni residui prima del rinnovo (4 mesi)
#   CA_DIR=/etc/ssl/starfinder-ca
#   NGINX_SITE=/etc/nginx/sites-enabled/starfinder
#   AP_IP=192.168.4.1
#   CA_CERT / CA_KEY          Override esplicito percorso Root CA
#   SERVER_CERT / SERVER_KEY  Override esplicito percorso cert/key server
#   SERVICE_USER              Utente non-root proprietario dei file SSL server
#
# Flag CLI:
#   --force          Forza la rigenerazione del certificato server (CA intatta)
#   --check          Sola lettura: exit 0 se valido, exit 1 se va rinnovato
#   --no-reload      Non ricarica nginx né riavvia starfinder.service
#   --install-timer  Installa/abilita timer systemd settimanale ed esce
#   -h, --help       Mostra questo aiuto
# ==============================================================================

SERVER_CERT_DAYS="${SERVER_CERT_DAYS:-180}"
CA_CERT_DAYS="${CA_CERT_DAYS:-3650}"
MAX_ALLOWED_DAYS="${MAX_ALLOWED_DAYS:-199}"
RENEW_BEFORE_DAYS="${RENEW_BEFORE_DAYS:-120}"
CA_DIR="${CA_DIR:-/etc/ssl/starfinder-ca}"
NGINX_SITE="${NGINX_SITE:-/etc/nginx/sites-enabled/starfinder}"
AP_IP="${AP_IP:-192.168.4.1}"
SERVICE_NAME="starfinder.service"
SERVICE_PATH="/etc/systemd/system/${SERVICE_NAME}"

FORCE=0
CHECK_ONLY=0
NO_RELOAD=0
INSTALL_TIMER=0

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_PATH="${SCRIPT_DIR}/$(basename "${BASH_SOURCE[0]}")"

# Colori terminale (solo su TTY)
if [[ -t 1 ]]; then
  RED='\033[0;31m'
  GREEN='\033[0;32m'
  YELLOW='\033[1;33m'
  CYAN='\033[0;36m'
  NC='\033[0m'
else
  RED='' GREEN='' YELLOW='' CYAN='' NC=''
fi

info()  { echo -e "${CYAN}[INFO]${NC} $*"; }
ok()    { echo -e "${GREEN}[OK]${NC}   $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERR]${NC}  $*" >&2; }

usage() {
  sed -n '4,28p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --force)         FORCE=1 ;;
    --check)         CHECK_ONLY=1 ;;
    --no-reload)     NO_RELOAD=1 ;;
    --install-timer) INSTALL_TIMER=1 ;;
    -h|--help)       usage; exit 0 ;;
    *)
      error "Opzione sconosciuta: $1"
      usage
      exit 2
      ;;
  esac
  shift
done

# ------------------------------------------------------------------------------
# Installazione timer systemd settimanale (--install-timer)
# ------------------------------------------------------------------------------
install_systemd_timer() {
  if ! command -v systemctl >/dev/null 2>&1 || [[ ! -d /run/systemd/system ]]; then
    warn "systemd non attivo in questo ambiente: impossibile installare starfinder-cert-renew.timer."
    return 0
  fi

  local timer_svc="/etc/systemd/system/starfinder-cert-renew.service"
  local timer_unit="/etc/systemd/system/starfinder-cert-renew.timer"

  cat <<EOF > "${timer_svc}"
[Unit]
Description=StarFinder SSL Server Certificate Auto-Renewal (180-day leaf)
After=network.target

[Service]
Type=oneshot
Environment=SERVER_CERT_DAYS=${SERVER_CERT_DAYS}
Environment=MAX_ALLOWED_DAYS=${MAX_ALLOWED_DAYS}
Environment=RENEW_BEFORE_DAYS=${RENEW_BEFORE_DAYS}
ExecStart=/bin/bash ${SCRIPT_PATH}
EOF

  cat <<EOF > "${timer_unit}"
[Unit]
Description=Check and renew StarFinder SSL server certificate weekly

[Timer]
OnCalendar=weekly
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
EOF

  systemctl daemon-reload
  systemctl enable --now starfinder-cert-renew.timer
  ok "Timer systemd starfinder-cert-renew.timer installato e attivo (controllo settimanale)."
}

if [[ "${INSTALL_TIMER}" -eq 1 ]]; then
  if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    error "L'opzione --install-timer richiede privilegi root (esegui con sudo)."
    exit 1
  fi
  install_systemd_timer
  exit 0
fi

# ------------------------------------------------------------------------------
# Helper: parsing date certificato (date -d con fallback python3)
# ------------------------------------------------------------------------------
date_to_epoch() {
  local raw="$1"
  local epoch=""
  if epoch="$(date -u -d "${raw}" +%s 2>/dev/null)" && [[ "${epoch}" =~ ^[0-9]+$ ]]; then
    printf '%s' "${epoch}"
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    python3 - "${raw}" <<'PYEOF'
import sys
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

s = sys.argv[1].strip()
# OpenSSL format: "Dec 20 09:00:00 2026 GMT"
for fmt in ("%b %d %H:%M:%S %Y %Z", "%b %d %H:%M:%S %Y"):
    try:
        dt = datetime.strptime(s, fmt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        print(int(dt.timestamp()))
        sys.exit(0)
    except ValueError:
        pass
try:
    dt = parsedate_to_datetime(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    print(int(dt.timestamp()))
    sys.exit(0)
except Exception:
    sys.exit(1)
PYEOF
    return $?
  fi
  return 1
}

# ------------------------------------------------------------------------------
# Helper: risoluzione utente non-root del servizio (mai root)
# ------------------------------------------------------------------------------
resolve_service_user() {
  if [[ -n "${SERVICE_USER:-}" && "${SERVICE_USER}" != "root" ]]; then
    printf '%s' "${SERVICE_USER}"
    return 0
  fi
  local u=""
  if [[ -f "${SERVICE_PATH}" ]]; then
    u="$(awk -F= '/^User=/{print $2; exit}' "${SERVICE_PATH}" | tr -d '[:space:]' || true)"
  fi
  if [[ -z "${u}" || "${u}" == "root" ]]; then
    if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
      u="${SUDO_USER}"
    else
      local cur="${USER:-$(id -un 2>/dev/null || true)}"
      if [[ -n "${cur}" && "${cur}" != "root" ]]; then
        u="${cur}"
      elif id pi >/dev/null 2>&1; then
        u="pi"
      fi
    fi
  fi
  printf '%s' "${u}"
}

# ------------------------------------------------------------------------------
# Helper: individuazione e preservazione rigorosa della Root CA
# ------------------------------------------------------------------------------
CA_CERT="${CA_CERT:-}"
CA_KEY="${CA_KEY:-}"

verify_ca_key_match() {
  local cert_path="$1"
  local key_path="$2"
  local cert_mod key_mod
  cert_mod="$(openssl x509 -in "${cert_path}" -noout -modulus 2>/dev/null || true)"
  key_mod="$(openssl rsa -in "${key_path}" -noout -modulus 2>/dev/null || true)"
  [[ -n "${cert_mod}" && -n "${key_mod}" && "${cert_mod}" == "${key_mod}" ]]
}

discover_root_ca() {
  if [[ -n "${CA_CERT}" || -n "${CA_KEY}" ]]; then
    return 0
  fi
  local pairs=(
    "StarFinderCA.crt:StarFinderCA.key"
    "StarFinderCA.crt:rootCA.key"
    "ca.crt:ca.key"
    "ca.pem:ca.key"
    "rootCA.crt:rootCA.key"
    "rootCA.pem:rootCA.key"
  )
  local entry c_name k_name
  # 1. Cerca una coppia completa con certificato e chiave presenti (preferendo match modulo)
  for entry in "${pairs[@]}"; do
    c_name="${entry%%:*}"
    k_name="${entry#*:}"
    if [[ -f "${CA_DIR}/${c_name}" && -f "${CA_DIR}/${k_name}" ]]; then
      if verify_ca_key_match "${CA_DIR}/${c_name}" "${CA_DIR}/${k_name}"; then
        CA_CERT="${CA_DIR}/${c_name}"
        CA_KEY="${CA_DIR}/${k_name}"
        return 0
      fi
    fi
  done

  # 2. Fallback: primo *.crt/*.pem e *.key in CA_DIR con modulo corrispondente
  if [[ -d "${CA_DIR}" ]]; then
    local -a crts=() keys=()
    local f c k
    while IFS= read -r f; do [[ -n "${f}" ]] && crts+=("${f}"); done < <(find "${CA_DIR}" -maxdepth 1 -type f \( -name '*.crt' -o -name '*.pem' \) | sort || true)
    while IFS= read -r f; do [[ -n "${f}" ]] && keys+=("${f}"); done < <(find "${CA_DIR}" -maxdepth 1 -type f -name '*.key' | sort || true)
    for c in "${crts[@]-}"; do
      for k in "${keys[@]-}"; do
        if [[ -n "${c}" && -n "${k}" ]] && verify_ca_key_match "${c}" "${k}"; then
          CA_CERT="${c}"
          CA_KEY="${k}"
          return 0
        fi
      done
    done
    # Se esistono file ma nessuna coppia valida, esponi il primo per segnalare errore esplicito
    if (( ${#crts[@]} > 0 || ${#keys[@]} > 0 )); then
      CA_CERT="${crts[0]:-${CA_DIR}/StarFinderCA.crt}"
      CA_KEY="${keys[0]:-${CA_DIR}/StarFinderCA.key}"
      return 0
    fi
  fi

  CA_CERT="${CA_DIR}/StarFinderCA.crt"
  CA_KEY="${CA_DIR}/StarFinderCA.key"
}

ensure_root_ca() {
  if [[ -f "${CA_CERT}" && -f "${CA_KEY}" ]]; then
    if ! verify_ca_key_match "${CA_CERT}" "${CA_KEY}"; then
      error "La chiave privata CA (${CA_KEY}) NON corrisponde al certificato CA (${CA_CERT}) (modulus mismatch). Interrompo per sicurezza."
      exit 1
    fi
    ok "Root CA esistente preservata invariata e verificata (modulus match): ${CA_CERT} + ${CA_KEY}"
    return 0
  fi

  if [[ -f "${CA_CERT}" && ! -f "${CA_KEY}" ]]; then
    error "Trovato certificato CA (${CA_CERT}) ma chiave privata mancante (${CA_KEY}). Interrompo per non sostituire la Root CA installata sugli utenti."
    exit 1
  fi
  if [[ ! -f "${CA_CERT}" && -f "${CA_KEY}" ]]; then
    error "Trovata chiave CA (${CA_KEY}) ma certificato CA mancante (${CA_CERT}). Interrompo per non sostituire la Root CA installata sugli utenti."
    exit 1
  fi

  if [[ "${CHECK_ONLY}" -eq 1 ]]; then
    warn "Root CA assente in ${CA_DIR} (verrebbe creata al prossimo rinnovo)."
    return 1
  fi

  info "Root CA assente in ${CA_DIR}: creazione nuova StarFinder Root CA (${CA_CERT_DAYS} giorni)..."
  mkdir -p "${CA_DIR}"
  chmod 755 "${CA_DIR}"

  local ca_cnf="${TMP_DIR}/ca.cnf"
  cat <<EOF > "${ca_cnf}"
[req]
distinguished_name = dn
x509_extensions = v3_ca
prompt = no

[dn]
CN = StarFinder Root CA
O = StarFinder

[v3_ca]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
EOF

  openssl genrsa -out "${CA_KEY}" 2048 >/dev/null 2>&1
  openssl req -x509 -new -nodes -key "${CA_KEY}" -sha256 \
    -days "${CA_CERT_DAYS}" \
    -config "${ca_cnf}" \
    -out "${CA_CERT}" >/dev/null 2>&1

  chmod 600 "${CA_KEY}"
  chmod 644 "${CA_CERT}"
  ok "StarFinder Root CA creata: ${CA_CERT} (valida ${CA_CERT_DAYS} giorni)."
}

# ------------------------------------------------------------------------------
# Helper: auto-rilevamento percorso certificato e chiave server
# ------------------------------------------------------------------------------
SERVER_CERT="${SERVER_CERT:-}"
SERVER_KEY="${SERVER_KEY:-}"
USE_NGINX=0

detect_server_cert_paths() {
  if [[ -n "${SERVER_CERT}" && -n "${SERVER_KEY}" ]]; then
    if [[ -f "${NGINX_SITE}" ]]; then
      USE_NGINX=1
    fi
    return 0
  fi

  if [[ -f "${NGINX_SITE}" ]]; then
    USE_NGINX=1
    local parsed_cert parsed_key
    parsed_cert="$(awk '!/^[[:space:]]*#/ && $1=="ssl_certificate" {gsub(/;/,"",$2); print $2; exit}' "${NGINX_SITE}" || true)"
    parsed_key="$(awk '!/^[[:space:]]*#/ && $1=="ssl_certificate_key" {gsub(/;/,"",$2); print $2; exit}' "${NGINX_SITE}" || true)"

    if [[ -z "${SERVER_CERT}" ]]; then
      SERVER_CERT="${parsed_cert:-/etc/ssl/starfinder/fullchain.pem}"
    fi
    if [[ -z "${SERVER_KEY}" ]]; then
      if [[ -n "${parsed_key}" ]]; then
        SERVER_KEY="${parsed_key}"
      elif [[ -f "/etc/ssl/starfinder/privkey.pem" ]]; then
        SERVER_KEY="/etc/ssl/starfinder/privkey.pem"
      elif [[ -f "/etc/ssl/starfinder/starfinder.key" ]]; then
        SERVER_KEY="/etc/ssl/starfinder/starfinder.key"
      else
        SERVER_KEY="/etc/ssl/starfinder/privkey.pem"
      fi
    fi
    return 0
  fi

  if [[ -f "/etc/ssl/starfinder/fullchain.pem" ]]; then
    SERVER_CERT="${SERVER_CERT:-/etc/ssl/starfinder/fullchain.pem}"
    if [[ -z "${SERVER_KEY}" ]]; then
      if [[ -f "/etc/ssl/starfinder/privkey.pem" ]]; then
        SERVER_KEY="/etc/ssl/starfinder/privkey.pem"
      else
        local found_sk
        found_sk="$(find /etc/ssl/starfinder -maxdepth 1 -type f -name '*.key' | sort | head -n1 || true)"
        SERVER_KEY="${found_sk:-/etc/ssl/starfinder/privkey.pem}"
      fi
    fi
    return 0
  fi

  # Fallback standalone aiohttp (ws_server.py)
  SERVER_CERT="${SERVER_CERT:-/etc/starfinder/ssl/cert.pem}"
  SERVER_KEY="${SERVER_KEY:-/etc/starfinder/ssl/key.pem}"
}

# ------------------------------------------------------------------------------
# Helper: costruzione lista SAN deduplicata
# ------------------------------------------------------------------------------
build_san_list() {
  local -a entries=(
    "DNS:starfinder.local"
    "DNS:localhost"
    "IP:${AP_IP}"
    "IP:127.0.0.1"
  )
  local -a detected_ips=()
  local ip_raw ip

  if command -v hostname >/dev/null 2>&1; then
    ip_raw="$(hostname -I 2>/dev/null || true)"
    for ip in ${ip_raw}; do
      detected_ips+=("${ip}")
    done
  fi
  if command -v ip >/dev/null 2>&1; then
    while IFS= read -r ip; do
      [[ -n "${ip}" ]] && detected_ips+=("${ip}")
    done < <(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 || true)
  fi

  for ip in "${detected_ips[@]-}"; do
    # Solo IPv4 validi e non già presenti
    if [[ "${ip}" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
      local candidate="IP:${ip}"
      local exists=0
      local e
      for e in "${entries[@]}"; do
        if [[ "${e}" == "${candidate}" ]]; then
          exists=1
          break
        fi
      done
      if [[ "${exists}" -eq 0 ]]; then
        entries+=("${candidate}")
      fi
    fi
  done

  local IFS=","
  printf '%s' "${entries[*]}"
}

# ------------------------------------------------------------------------------
# Helper: verifica se il certificato server necessita rinnovo
# ------------------------------------------------------------------------------
NEED_RENEW=0
RENEW_REASON=""
TOTAL_DAYS=""
REMAINING_DAYS=""

check_server_cert() {
  if [[ "${FORCE}" -eq 1 ]]; then
    NEED_RENEW=1
    RENEW_REASON="rinnovo forzato (--force)"
    return 0
  fi

  if [[ ! -f "${SERVER_CERT}" || ! -f "${SERVER_KEY}" ]]; then
    NEED_RENEW=1
    RENEW_REASON="certificato o chiave server mancanti (${SERVER_CERT} / ${SERVER_KEY})"
    return 0
  fi

  local dates_out not_before not_after nb_epoch na_epoch now_epoch
  dates_out="$(openssl x509 -in "${SERVER_CERT}" -noout -startdate -enddate 2>/dev/null || true)"
  not_before="$(printf '%s\n' "${dates_out}" | sed -n 's/^notBefore=//p' | head -n1)"
  not_after="$(printf '%s\n' "${dates_out}" | sed -n 's/^notAfter=//p' | head -n1)"

  if [[ -z "${not_before}" || -z "${not_after}" ]]; then
    NEED_RENEW=1
    RENEW_REASON="impossibile leggere le date di validità di ${SERVER_CERT}"
    return 0
  fi

  if nb_epoch="$(date_to_epoch "${not_before}")" && na_epoch="$(date_to_epoch "${not_after}")"; then
    now_epoch="$(date -u +%s)"
    TOTAL_DAYS=$(( (na_epoch - nb_epoch + 43200) / 86400 ))
    REMAINING_DAYS=$(( (na_epoch - now_epoch) / 86400 ))

    if (( TOTAL_DAYS > MAX_ALLOWED_DAYS )); then
      NEED_RENEW=1
      RENEW_REASON="validità totale troppo lunga (${TOTAL_DAYS} giorni > ${MAX_ALLOWED_DAYS})"
      return 0
    fi
  fi

  local checkend_sec=$(( RENEW_BEFORE_DAYS * 86400 ))
  if ! openssl x509 -in "${SERVER_CERT}" -noout -checkend "${checkend_sec}" >/dev/null 2>&1; then
    NEED_RENEW=1
    if [[ -n "${REMAINING_DAYS}" ]] && (( REMAINING_DAYS <= 0 )); then
      RENEW_REASON="certificato scaduto (${REMAINING_DAYS} giorni)"
    else
      RENEW_REASON="in scadenza entro ${RENEW_BEFORE_DAYS} giorni (residui: ${REMAINING_DAYS:-N/D} giorni)"
    fi
    return 0
  fi

  if [[ -f "${CA_CERT}" ]]; then
    if ! openssl verify -CAfile "${CA_CERT}" "${SERVER_CERT}" >/dev/null 2>&1; then
      NEED_RENEW=1
      RENEW_REASON="non firmato dalla Root CA attuale (${CA_CERT})"
      return 0
    fi
  fi

  NEED_RENEW=0
  return 0
}

# ------------------------------------------------------------------------------
# Main
# ------------------------------------------------------------------------------
if ! command -v openssl >/dev/null 2>&1; then
  error "openssl non trovato nel PATH."
  exit 1
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

discover_root_ca
detect_server_cert_paths

info "Root CA       : ${CA_CERT}"
info "Cert server   : ${SERVER_CERT}"
info "Chiave server : ${SERVER_KEY}"

CA_OK=1
if ! ensure_root_ca; then
  CA_OK=0
fi

check_server_cert

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  if [[ "${CA_OK}" -eq 0 ]]; then
    exit 1
  fi
  if [[ "${NEED_RENEW}" -eq 1 ]]; then
    warn "Rinnovo necessario: ${RENEW_REASON}"
    exit 1
  fi
  ok "Certificato server valido (${REMAINING_DAYS:-?} giorni residui, durata totale ${TOTAL_DAYS:-?} giorni)."
  exit 0
fi

if [[ "${NEED_RENEW}" -eq 0 ]]; then
  ok "Certificato server già valido (${REMAINING_DAYS:-?} giorni residui, durata totale ${TOTAL_DAYS:-?} giorni): nessun rinnovo necessario."
  exit 0
fi

info "Rinnovo certificato server avviato: ${RENEW_REASON}"

# Rileva eventuale necessità di generare o riutilizzare la chiave server
SERVER_DIR="$(dirname "${SERVER_CERT}")"
KEY_DIR="$(dirname "${SERVER_KEY}")"
mkdir -p "${SERVER_DIR}" "${KEY_DIR}"

TMP_KEY="${TMP_DIR}/server.key"
TMP_CSR="${TMP_DIR}/server.csr"
TMP_EXT="${TMP_DIR}/server.ext"
TMP_LEAF="${TMP_DIR}/server.crt"
TMP_FULLCHAIN="${TMP_DIR}/fullchain.pem"
NEW_KEY_GENERATED=0

if [[ -f "${SERVER_KEY}" ]] && openssl rsa -in "${SERVER_KEY}" -check -noout >/dev/null 2>&1; then
  cp "${SERVER_KEY}" "${TMP_KEY}"
  info "Riutilizzo chiave privata server esistente: ${SERVER_KEY}"
else
  info "Generazione nuova chiave privata RSA 2048 per il server..."
  openssl genrsa -out "${TMP_KEY}" 2048 >/dev/null 2>&1
  NEW_KEY_GENERATED=1
fi

SAN_LIST="$(build_san_list)"
info "SAN inclusi   : ${SAN_LIST}"

cat <<EOF > "${TMP_EXT}"
authorityKeyIdentifier=keyid,issuer
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=${SAN_LIST}
EOF

openssl req -new -key "${TMP_KEY}" \
  -subj "/CN=starfinder.local/O=StarFinder" \
  -out "${TMP_CSR}" >/dev/null 2>&1

SERIAL_HEX="0x$(openssl rand -hex 16)"
openssl x509 -req \
  -in "${TMP_CSR}" \
  -CA "${CA_CERT}" \
  -CAkey "${CA_KEY}" \
  -set_serial "${SERIAL_HEX}" \
  -out "${TMP_LEAF}" \
  -days "${SERVER_CERT_DAYS}" \
  -sha256 \
  -extfile "${TMP_EXT}" >/dev/null 2>&1

# Verifica catena prima di sovrascrivere i file in produzione
if ! openssl verify -CAfile "${CA_CERT}" "${TMP_LEAF}" >/dev/null 2>&1; then
  error "Verifica openssl della catena fallita sul nuovo certificato server! File esistenti non modificati."
  exit 1
fi

cat "${TMP_LEAF}" "${CA_CERT}" > "${TMP_FULLCHAIN}"

# Installazione atomica (mv nella stessa directory di destinazione)
if [[ "${NEW_KEY_GENERATED}" -eq 1 ]]; then
  cp "${TMP_KEY}" "${SERVER_KEY}.tmp.$$"
  mv -f "${SERVER_KEY}.tmp.$$" "${SERVER_KEY}"
fi

cp "${TMP_FULLCHAIN}" "${SERVER_CERT}.tmp.$$"
mv -f "${SERVER_CERT}.tmp.$$" "${SERVER_CERT}"

# Se esiste un cert.pem separato accanto a fullchain.pem in /etc/ssl/starfinder/, aggiorna anche quello
SIBLING_CERT="${SERVER_DIR}/cert.pem"
if [[ "${SERVER_CERT}" == */fullchain.pem && -f "${SIBLING_CERT}" ]]; then
  cp "${TMP_LEAF}" "${SIBLING_CERT}.tmp.$$"
  mv -f "${SIBLING_CERT}.tmp.$$" "${SIBLING_CERT}"
fi

# Permessi e proprietario (utente non-root del servizio)
TARGET_USER="$(resolve_service_user)"
chmod 755 "${SERVER_DIR}" 2>/dev/null || true
chmod 644 "${SERVER_CERT}" 2>/dev/null || true
chmod 640 "${SERVER_KEY}" 2>/dev/null || true
[[ -f "${SIBLING_CERT}" ]] && chmod 644 "${SIBLING_CERT}" 2>/dev/null || true

if [[ "${EUID:-$(id -u)}" -eq 0 && -n "${TARGET_USER}" && "${TARGET_USER}" != "root" ]]; then
  if id "${TARGET_USER}" >/dev/null 2>&1; then
    chown "${TARGET_USER}:${TARGET_USER}" "${SERVER_CERT}" "${SERVER_KEY}" 2>/dev/null || true
    [[ -f "${SIBLING_CERT}" ]] && chown "${TARGET_USER}:${TARGET_USER}" "${SIBLING_CERT}" 2>/dev/null || true
    ok "Permessi impostati per utente '${TARGET_USER}' (cert 644, key 640)."
  fi
fi

ok "Certificato server rinnovato con successo (${SERVER_CERT_DAYS} giorni, firmato dalla StarFinder Root CA esistente)."

# ------------------------------------------------------------------------------
# Reload sicuro (nginx -t -> reload, altrimenti restart starfinder.service)
# ------------------------------------------------------------------------------
if [[ "${NO_RELOAD}" -eq 1 ]]; then
  info "Reload saltato (--no-reload)."
  exit 0
fi

normalize_nginx_http2() {
  local site_file="$1"
  [[ -f "${site_file}" ]] || return 0
  grep -qE '^[[:space:]]*listen[[:space:]]+(\[::\]:)?443[[:space:]]+ssl[[:space:]]+http2;' "${site_file}" || return 0

  # Verifica che nginx supporti la direttiva moderna `http2 on;` (>= 1.25.1)
  local nv
  nv="$(nginx -v 2>&1 | sed -n 's/.*nginx\/\([0-9.]*\).*/\1/p' | head -n1 || true)"
  if [[ -n "${nv}" ]] && ! awk -v v="${nv}" 'BEGIN { split(v,a,"."); exit !((a[1]>1) || (a[1]==1 && a[2]>25) || (a[1]==1 && a[2]==25 && a[3]>=1)) }'; then
    return 0
  fi

  local bak="${TMP_DIR}/nginx-site.bak"
  cp "${site_file}" "${bak}"
  sed -i -E 's|^([[:space:]]*listen[[:space:]]+443[[:space:]]+ssl)[[:space:]]+http2;|\1;\n    http2 on;|' "${site_file}"
  sed -i -E 's|^([[:space:]]*listen[[:space:]]+\[::\]:443[[:space:]]+ssl)[[:space:]]+http2;|\1;|' "${site_file}"

  if nginx -t >/dev/null 2>&1; then
    ok "Configurazione Nginx aggiornata alla sintassi moderna (listen 443 ssl; + http2 on;)."
  else
    cp "${bak}" "${site_file}"
    warn "Migrazione http2 on; annullata (nginx -t fallito): ripristinata configurazione precedente."
  fi
}

if command -v nginx >/dev/null 2>&1 && { [[ "${USE_NGINX}" -eq 1 ]] || { command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet nginx; }; }; then
  normalize_nginx_http2 "${NGINX_SITE}"
  info "Verifica configurazione nginx (nginx -t)..."
  if nginx -t >/dev/null 2>&1; then
    if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
      systemctl reload nginx
      ok "nginx verificato e ricaricato correttamente."
    else
      ok "nginx -t OK (systemd non attivo: reload saltato)."
    fi
  else
    error "nginx -t FALLITO: reload annullato!"
    nginx -t || true
    exit 1
  fi
elif command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]] && systemctl is-active --quiet "${SERVICE_NAME}"; then
  systemctl restart "${SERVICE_NAME}"
  ok "Servizio ${SERVICE_NAME} riavviato per caricare il nuovo certificato SSL."
fi
