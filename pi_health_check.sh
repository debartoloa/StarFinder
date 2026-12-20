#!/usr/bin/env bash
set -uo pipefail

# ==============================================================================
# StarFinder — Diagnostica Hardware, Alimentazione & Rete Raspberry Pi
# Uso:
#   ./pi_health_check.sh          # Output leggibile a terminale
#   ./pi_health_check.sh --json   # Output JSON strutturato (per PWA/API)
#
# Exit code:
#   0 = Tutto regolare (nessun warning o errore critico)
#   1 = Presenti warning o errori critici
# ==============================================================================

export PATH="${PATH}:/usr/sbin:/sbin"

JSON_MODE=0
if [[ "${1:-}" == "--json" ]]; then
  JSON_MODE=1
elif [[ -n "${1:-}" ]]; then
  echo "Uso: $0 [--json]" >&2
  exit 2
fi

WARNINGS=0
ERRORS=0

if [[ "${JSON_MODE}" -eq 0 && -t 1 ]]; then
  GREEN='\033[0;32m'
  YELLOW='\033[1;33m'
  RED='\033[0;31m'
  CYAN='\033[0;36m'
  BOLD='\033[1m'
  NC='\033[0m'
else
  GREEN='' YELLOW='' RED='' CYAN='' BOLD='' NC=''
fi

# Accumulatori per riepilogo / JSON
THROTTLE_RAW="unavailable"
THROTTLE_STATUS="warn"
THROTTLE_ACTIVE=()
THROTTLE_HISTORY=()

CPU_TEMP="N/D"
CPU_TEMP_C=""
RAM_INFO="N/D"
RAM_USED_PCT=""
DISK_INFO="N/D"
DISK_USED_PCT=""
UPTIME_STR="N/D"
LOAD_AVG="N/D"

DMESG_MATCHES=()
NET_JSON_ITEMS=()
SVC_JSON_ITEMS=()
DNSMASQ_STATUS="unknown"

SSL_CHECK_PATH=""
SSL_CHECK_STATUS="missing"
SSL_CHECK_ISSUER=""
SSL_CHECK_TOTAL_DAYS=""
SSL_CHECK_REMAINING_DAYS=""
SSL_CHECK_NOT_AFTER=""

log_ok()   { [[ "${JSON_MODE}" -eq 0 ]] && echo -e "  ${GREEN}[OK]${NC}   $*"; }
log_warn() { WARNINGS=$((WARNINGS + 1)); [[ "${JSON_MODE}" -eq 0 ]] && echo -e "  ${YELLOW}[WARN]${NC} $*"; }
log_err()  { ERRORS=$((ERRORS + 1)); [[ "${JSON_MODE}" -eq 0 ]] && echo -e "  ${RED}[ERR]${NC}  $*"; }

section() {
  if [[ "${JSON_MODE}" -eq 0 ]]; then
    echo ""
    echo -e "${CYAN}${BOLD}=== $* ===${NC}"
  fi
}

# ------------------------------------------------------------------------------
# 1. Alimentazione & Throttling (vcgencmd get_throttled)
# ------------------------------------------------------------------------------
section "1. Alimentazione & Throttling"

if command -v vcgencmd >/dev/null 2>&1; then
  RAW_OUT="$(vcgencmd get_throttled 2>/dev/null || true)"
  THROTTLE_RAW="${RAW_OUT#throttled=}"
  if [[ "${THROTTLE_RAW}" =~ ^0x[0-9a-fA-F]+$ ]]; then
    T_VAL=$((THROTTLE_RAW))
    if (( T_VAL == 0 )); then
      THROTTLE_STATUS="ok"
      log_ok "Alimentazione e temperatura regolari (${THROTTLE_RAW})"
    else
      # Bit attuali
      (( T_VAL & 0x1 )) && THROTTLE_ACTIVE+=("Under-voltage attivo (0x1)")
      (( T_VAL & 0x2 )) && THROTTLE_ACTIVE+=("Frequenza ARM limitata ora (0x2)")
      (( T_VAL & 0x4 )) && THROTTLE_ACTIVE+=("Throttling CPU attivo ora (0x4)")
      (( T_VAL & 0x8 )) && THROTTLE_ACTIVE+=("Limite temperatura soft attivo (0x8)")

      # Bit storici dall'ultimo boot
      (( T_VAL & 0x10000 )) && THROTTLE_HISTORY+=("Under-voltage rilevato in passato (0x10000)")
      (( T_VAL & 0x20000 )) && THROTTLE_HISTORY+=("Frequenza ARM limitata in passato (0x20000)")
      (( T_VAL & 0x40000 )) && THROTTLE_HISTORY+=("Throttling CPU rilevato in passato (0x40000)")
      (( T_VAL & 0x80000 )) && THROTTLE_HISTORY+=("Limite temperatura soft raggiunto in passato (0x80000)")

      if (( ${#THROTTLE_ACTIVE[@]} > 0 )); then
        THROTTLE_STATUS="error"
        for msg in "${THROTTLE_ACTIVE[@]}"; do
          log_err "ATTUALE: ${msg}"
        done
      else
        THROTTLE_STATUS="warn"
      fi

      for msg in "${THROTTLE_HISTORY[@]}"; do
        log_warn "STORICO: ${msg}"
      done
    fi
  else
    log_warn "Valore get_throttled non valido: '${RAW_OUT}'"
  fi
else
  log_warn "vcgencmd non disponibile su questo sistema"
fi

# ------------------------------------------------------------------------------
# 2. Temperatura CPU, RAM, Disco & Uptime
# ------------------------------------------------------------------------------
section "2. Temperatura CPU, RAM, Disco & Uptime"

if command -v vcgencmd >/dev/null 2>&1; then
  TEMP_OUT="$(vcgencmd measure_temp 2>/dev/null || true)"
  if [[ "${TEMP_OUT}" =~ ([0-9]+(\.[0-9]+)?) ]]; then
    CPU_TEMP_C="${BASH_REMATCH[1]}"
    CPU_TEMP="${CPU_TEMP_C}°C"
  fi
elif [[ -f /sys/class/thermal/thermal_zone0/temp ]]; then
  RAW_T="$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null || echo "")"
  if [[ "${RAW_T}" =~ ^[0-9]+$ ]]; then
    CPU_TEMP_C="$(awk -v t="${RAW_T}" 'BEGIN { printf "%.1f", t/1000 }')"
    CPU_TEMP="${CPU_TEMP_C}°C"
  fi
fi

if [[ -n "${CPU_TEMP_C}" ]]; then
  T_INT="${CPU_TEMP_C%.*}"
  if (( T_INT >= 80 )); then
    log_err "Temperatura CPU critica: ${CPU_TEMP}"
  elif (( T_INT >= 70 )); then
    log_warn "Temperatura CPU elevata: ${CPU_TEMP}"
  else
    log_ok "Temperatura CPU: ${CPU_TEMP}"
  fi
else
  log_warn "Temperatura CPU non leggibile"
fi

if command -v free >/dev/null 2>&1; then
  RAM_INFO="$(free -h | awk '/^Mem:/ { printf "%s usata / %s totale (disp: %s)", $3, $2, $7 }')"
  RAM_USED_PCT="$(free | awk '/^Mem:/ { if ($2 > 0) printf "%.0f", ($3/$2)*100 }')"
  if [[ -n "${RAM_USED_PCT}" ]] && (( RAM_USED_PCT >= 90 )); then
    log_warn "RAM: ${RAM_INFO} (${RAM_USED_PCT}%)"
  else
    log_ok "RAM: ${RAM_INFO}${RAM_USED_PCT:+ (${RAM_USED_PCT}%)}"
  fi
fi

if command -v df >/dev/null 2>&1; then
  DISK_INFO="$(df -h / | awk 'NR==2 { printf "%s usati / %s (liberi: %s, %s)", $3, $2, $4, $5 }')"
  DISK_USED_PCT="$(df / | awk 'NR==2 { gsub(/%/,"",$5); print $5 }')"
  if [[ -n "${DISK_USED_PCT}" ]] && (( DISK_USED_PCT >= 92 )); then
    log_err "Spazio disco su / quasi esaurito: ${DISK_INFO}"
  elif [[ -n "${DISK_USED_PCT}" ]] && (( DISK_USED_PCT >= 85 )); then
    log_warn "Spazio disco su / elevato: ${DISK_INFO}"
  else
    log_ok "Disco /: ${DISK_INFO}"
  fi
fi

if command -v uptime >/dev/null 2>&1; then
  UPTIME_STR="$(uptime -p 2>/dev/null || uptime)"
  LOAD_AVG="$(awk '{ print $1, $2, $3 }' /proc/loadavg 2>/dev/null || echo "N/D")"
  log_ok "Uptime: ${UPTIME_STR} | Load average: ${LOAD_AVG}"
fi

# ------------------------------------------------------------------------------
# 3. Log Kernel (dmesg) — Anomalie hardware / USB / Wi-Fi / Camera
# ------------------------------------------------------------------------------
section "3. Log Kernel (dmesg — ultimi eventi critici)"

DMESG_PATTERN='under-voltage|voltage|usb.*disconnect|usb.*reset|wlan0|8188eu|ath9k|mt7601u|ov5647|mmal|oom-killer'
DMESG_IGNORE='module is from the staging directory|loading out-of-tree module taints kernel'
if command -v dmesg >/dev/null 2>&1; then
  DMESG_RAW="$(dmesg -T --level=err,warn 2>/dev/null || dmesg --level=err,warn 2>/dev/null || dmesg 2>/dev/null || true)"
  if [[ -n "${DMESG_RAW}" ]]; then
    mapfile -t DMESG_MATCHES < <(printf '%s\n' "${DMESG_RAW}" | grep -iE "${DMESG_PATTERN}" | grep -ivE "${DMESG_IGNORE}" | tail -n 15)
    if (( ${#DMESG_MATCHES[@]} == 0 )); then
      log_ok "Nessun errore/warning critico su alimentazione, USB, Wi-Fi o camera."
    else
      log_warn "Trovati ${#DMESG_MATCHES[@]} eventi recenti in dmesg:"
      if [[ "${JSON_MODE}" -eq 0 ]]; then
        for line in "${DMESG_MATCHES[@]}"; do
          echo "         ${line}"
        done
      fi
    fi
  else
    log_warn "Impossibile leggere dmesg (permessi insufficienti?)"
  fi
fi

# ------------------------------------------------------------------------------
# 4. Stato Rete (eth0, wlan0) & Servizi StarFinder
# ------------------------------------------------------------------------------
section "4. Interfacce di Rete"

get_iface_driver() {
  local iface="$1"
  local drv="N/D"
  if command -v ethtool >/dev/null 2>&1; then
    drv="$(ethtool -i "${iface}" 2>/dev/null | awk -F': ' '/^driver:/ {print $2}' | head -n1 || true)"
  fi
  if [[ -z "${drv}" && -L "/sys/class/net/${iface}/device/driver" ]]; then
    drv="$(basename "$(readlink -f "/sys/class/net/${iface}/device/driver")")"
  fi
  printf '%s' "${drv:-N/D}"
}

get_wifi_pm() {
  local iface="$1"
  local pm="N/D"
  if command -v iw >/dev/null 2>&1; then
    local iw_out
    iw_out="$(iw dev "${iface}" get power_save 2>/dev/null || true)"
    if [[ -n "${iw_out}" ]]; then
      pm="${iw_out#Power save: }"
    fi
  elif command -v iwconfig >/dev/null 2>&1; then
    pm="$(iwconfig "${iface}" 2>/dev/null | sed -n 's/.*Power Management:\([^ ]*\).*/\1/p' | head -n1 || true)"
  fi
  printf '%s' "${pm:-N/D}"
}

get_iface_conn_details() {
  local iface="$1"
  local mode="DISCONNECTED"
  local ssid=""
  local conn=""

  if command -v nmcli >/dev/null 2>&1; then
    local dev_line
    dev_line="$(nmcli -t -f DEVICE,STATE,CONNECTION dev status 2>/dev/null | awk -F: -v d="${iface}" '$1==d {print; exit}' || true)"
    if [[ -n "${dev_line}" ]]; then
      local state
      state="$(printf '%s' "${dev_line}" | cut -d: -f2)"
      conn="$(printf '%s' "${dev_line}" | cut -d: -f3-)"
      [[ "${conn}" == "--" ]] && conn=""
      if [[ "${iface}" == "eth0" ]]; then
        if [[ "${state}" == "connected" && -n "${conn}" ]]; then
          mode="CONNECTED"
        else
          mode="DISCONNECTED"
          conn=""
        fi
      elif [[ "${iface}" == "wlan0" && "${state}" == "connected" && -n "${conn}" ]]; then
        local nm_mode nm_ssid
        nm_mode="$(nmcli -g 802-11-wireless.mode connection show "${conn}" 2>/dev/null | head -n1 | tr -d '\r\n' || true)"
        nm_ssid="$(nmcli -g 802-11-wireless.ssid connection show "${conn}" 2>/dev/null | head -n1 | tr -d '\r\n' || true)"
        if [[ "${nm_mode}" == "ap" || "${conn}" == "StarFinder-AP" || "${conn}" == "StarFinder-Hotspot" ]]; then
          mode="AP"
        else
          mode="CLIENT"
        fi
        ssid="${nm_ssid:-${conn}}"
      fi
    fi
  fi

  # Fallback via `iw dev wlan0 info` if nmcli did not populate mode/ssid
  if [[ "${iface}" == "wlan0" && "${mode}" == "DISCONNECTED" ]] && command -v iw >/dev/null 2>&1; then
    local iw_info iw_type iw_ssid
    iw_info="$(iw dev "${iface}" info 2>/dev/null || true)"
    iw_type="$(printf '%s\n' "${iw_info}" | awk '/^[[:space:]]*type / {print $2; exit}' || true)"
    iw_ssid="$(printf '%s\n' "${iw_info}" | sed -n 's/^[[:space:]]*ssid //p' | head -n1 | tr -d '\r\n' || true)"
    if [[ "${iw_type}" == "AP" ]]; then
      mode="AP"
      ssid="${iw_ssid}"
    elif [[ "${iw_type}" == "managed" && -n "${iw_ssid}" ]]; then
      mode="CLIENT"
      ssid="${iw_ssid}"
    fi
  fi

  printf '%s|%s|%s' "${mode}" "${ssid}" "${conn}"
}

for iface in eth0 wlan0; do
  if [[ -d "/sys/class/net/${iface}" ]]; then
    OPERSTATE="$(cat "/sys/class/net/${iface}/operstate" 2>/dev/null || echo "unknown")"
    MTU="$(cat "/sys/class/net/${iface}/mtu" 2>/dev/null || echo "N/D")"
    IP_ADDR="$(ip -4 -o addr show dev "${iface}" scope global 2>/dev/null | awk '{print $4}' | paste -sd',' - || true)"
    IP_ADDR="${IP_ADDR:-nessuno}"
    DRV="$(get_iface_driver "${iface}")"
    PM="N/A"
    [[ "${iface}" == "wlan0" ]] && PM="$(get_wifi_pm "${iface}")"

    CONN_DETAILS="$(get_iface_conn_details "${iface}")"
    IF_MODE="$(printf '%s' "${CONN_DETAILS}" | cut -d'|' -f1)"
    IF_SSID="$(printf '%s' "${CONN_DETAILS}" | cut -d'|' -f2)"
    IF_CONN="$(printf '%s' "${CONN_DETAILS}" | cut -d'|' -f3)"

    if [[ "${iface}" == "wlan0" ]]; then
      if [[ "${IF_MODE}" == "AP" || "${IF_MODE}" == "CLIENT" ]]; then
        SUMMARY="${iface}: mode=${IF_MODE} | ssid=\"${IF_SSID}\" | ip=${IP_ADDR} | mtu=${MTU} | driver=${DRV} | power_save=${PM}"
      else
        SUMMARY="${iface}: mode=DISCONNECTED | ip=${IP_ADDR} | mtu=${MTU} | driver=${DRV} | power_save=${PM}"
      fi
    else
      if [[ -n "${IF_CONN}" ]]; then
        SUMMARY="${iface}: state=${OPERSTATE} | conn=\"${IF_CONN}\" | ip=${IP_ADDR} | mtu=${MTU} | driver=${DRV}"
      else
        SUMMARY="${iface}: state=${OPERSTATE} | conn=unplugged | ip=${IP_ADDR} | mtu=${MTU} | driver=${DRV}"
      fi
    fi

    if [[ "${iface}" == "wlan0" && "${IF_MODE}" == "DISCONNECTED" ]]; then
      log_warn "${SUMMARY}"
    else
      log_ok "${SUMMARY}"
    fi
    NET_JSON_ITEMS+=("${iface}|${OPERSTATE}|${IP_ADDR}|${MTU}|${DRV}|${PM}|${IF_MODE}|${IF_SSID}|${IF_CONN}")
  else
    log_warn "${iface}: interfaccia non presente"
    NET_JSON_ITEMS+=("${iface}|absent|nessuno|N/D|N/D|N/A|DISCONNECTED||")
  fi
done

section "5. Servizi StarFinder & Sistema"

check_service() {
  local svc="$1"
  local required="${2:-1}"
  local active="unknown"
  local enabled="unknown"
  if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
    active="$(systemctl is-active "${svc}" 2>/dev/null || echo "inactive")"
    enabled="$(systemctl is-enabled "${svc}" 2>/dev/null || echo "disabled")"
  fi
  SVC_JSON_ITEMS+=("${svc}|${active}|${enabled}")
  if [[ "${active}" == "active" ]]; then
    log_ok "${svc}: active (${enabled})"
  elif [[ "${required}" -eq 1 ]]; then
    log_err "${svc}: ${active} (${enabled})"
  else
    log_warn "${svc}: ${active} (${enabled})"
  fi
}

check_service "starfinder.service" 1
check_service "nginx" 0
check_service "avahi-daemon" 1
check_service "NetworkManager" 1

# Verifica esplicita che il dnsmasq di sistema sia disabilitato (per evitare conflitti con l'AP di NetworkManager)
if command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]; then
  DM_ACTIVE="$(systemctl is-active dnsmasq 2>/dev/null | head -n1 | tr -d '\r\n')"
  [[ -z "${DM_ACTIVE}" ]] && DM_ACTIVE="inactive"
  DM_ENABLED="$(systemctl is-enabled dnsmasq 2>/dev/null | head -n1 | tr -d '\r\n')"
  [[ -z "${DM_ENABLED}" ]] && DM_ENABLED="not-found"
  DNSMASQ_STATUS="active=${DM_ACTIVE},enabled=${DM_ENABLED}"
  if [[ "${DM_ACTIVE}" == "active" ]]; then
    log_err "dnsmasq di sistema ATTIVO (può entrare in conflitto con l'Hotspot di NetworkManager!)"
  elif [[ "${DM_ENABLED}" == "enabled" ]]; then
    log_warn "dnsmasq di sistema inattivo ma ABILITATO al boot (disabilitare con: sudo systemctl disable dnsmasq)"
  else
    log_ok "dnsmasq di sistema disabilitato/inattivo (${DM_ENABLED}/${DM_ACTIVE})"
  fi
else
  log_warn "systemd non rilevato: verifica dnsmasq saltata"
fi

# ------------------------------------------------------------------------------
# 6. Certificato SSL Server (durata <= 200 gg e scadenza > 120 gg)
# ------------------------------------------------------------------------------
section "6. Certificato SSL Server"

if [[ -n "${SSL_CERT_PATH:-}" ]]; then
  SSL_CHECK_PATH="${SSL_CERT_PATH}"
elif [[ -f "/etc/ssl/starfinder/fullchain.pem" ]]; then
  SSL_CHECK_PATH="/etc/ssl/starfinder/fullchain.pem"
elif [[ -f "/etc/starfinder/ssl/cert.pem" ]]; then
  SSL_CHECK_PATH="/etc/starfinder/ssl/cert.pem"
fi

ssl_date_to_epoch() {
  local raw="$1"
  local epoch=""
  if epoch="$(date -u -d "${raw}" +%s 2>/dev/null)" && [[ "${epoch}" =~ ^[0-9]+$ ]]; then
    printf '%s' "${epoch}"
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    python3 - "${raw}" <<'PYEOF'
import sys
from datetime import datetime, timezone
s = sys.argv[1].strip()
for fmt in ("%b %d %H:%M:%S %Y %Z", "%b %d %H:%M:%S %Y"):
    try:
        dt = datetime.strptime(s, fmt)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        print(int(dt.timestamp()))
        sys.exit(0)
    except ValueError:
        pass
sys.exit(1)
PYEOF
    return $?
  fi
  return 1
}

if [[ -z "${SSL_CHECK_PATH}" || ! -f "${SSL_CHECK_PATH}" ]]; then
  SSL_CHECK_STATUS="missing"
  log_warn "Nessun certificato SSL server trovato (/etc/ssl/starfinder/fullchain.pem o /etc/starfinder/ssl/cert.pem)"
elif ! command -v openssl >/dev/null 2>&1; then
  SSL_CHECK_STATUS="unavailable"
  log_warn "openssl non disponibile: impossibile verificare ${SSL_CHECK_PATH}"
else
  SSL_META="$(openssl x509 -in "${SSL_CHECK_PATH}" -noout -startdate -enddate -issuer 2>/dev/null || true)"
  SSL_NOT_BEFORE="$(printf '%s\n' "${SSL_META}" | sed -n 's/^notBefore=//p' | head -n1)"
  SSL_CHECK_NOT_AFTER="$(printf '%s\n' "${SSL_META}" | sed -n 's/^notAfter=//p' | head -n1)"
  SSL_CHECK_ISSUER="$(printf '%s\n' "${SSL_META}" | sed -n 's/^issuer=//p' | head -n1 | sed 's/^[[:space:]]*//')"

  if [[ -z "${SSL_NOT_BEFORE}" || -z "${SSL_CHECK_NOT_AFTER}" ]]; then
    SSL_CHECK_STATUS="error"
    log_err "Impossibile leggere le date del certificato SSL: ${SSL_CHECK_PATH}"
  elif NB_EP="$(ssl_date_to_epoch "${SSL_NOT_BEFORE}")" && NA_EP="$(ssl_date_to_epoch "${SSL_CHECK_NOT_AFTER}")"; then
    NOW_EP="$(date -u +%s)"
    SSL_CHECK_TOTAL_DAYS=$(( (NA_EP - NB_EP + 43200) / 86400 ))
    SSL_CHECK_REMAINING_DAYS=$(( (NA_EP - NOW_EP) / 86400 ))

    if (( SSL_CHECK_REMAINING_DAYS <= 0 )); then
      SSL_CHECK_STATUS="error"
      log_err "Certificato SSL SCADUTO (${SSL_CHECK_REMAINING_DAYS} gg) — ${SSL_CHECK_PATH} (esegui: sudo ~/StarFinder/scripts/renew_server_cert.sh)"
    elif (( SSL_CHECK_TOTAL_DAYS > 200 )); then
      SSL_CHECK_STATUS="warn"
      log_warn "Validità totale troppo lunga (${SSL_CHECK_TOTAL_DAYS} gg > 200 gg, rischio ERR_CERT_VALIDITY_TOO_LONG) — ${SSL_CHECK_PATH} (esegui: sudo ~/StarFinder/scripts/renew_server_cert.sh)"
    elif (( SSL_CHECK_REMAINING_DAYS <= 120 )); then
      SSL_CHECK_STATUS="warn"
      log_warn "Certificato SSL in scadenza tra ${SSL_CHECK_REMAINING_DAYS} gg (${SSL_CHECK_NOT_AFTER}) — ${SSL_CHECK_PATH}"
    else
      SSL_CHECK_STATUS="ok"
      log_ok "${SSL_CHECK_PATH}: residui ${SSL_CHECK_REMAINING_DAYS} gg / durata totale ${SSL_CHECK_TOTAL_DAYS} gg | issuer: ${SSL_CHECK_ISSUER}"
    fi
  else
    SSL_CHECK_STATUS="warn"
    log_warn "Impossibile calcolare i giorni residui di ${SSL_CHECK_PATH} (scadenza: ${SSL_CHECK_NOT_AFTER})"
  fi
fi

# ------------------------------------------------------------------------------
# Riepilogo / Output JSON
# ------------------------------------------------------------------------------
EXIT_CODE=0
(( WARNINGS > 0 || ERRORS > 0 )) && EXIT_CODE=1

if [[ "${JSON_MODE}" -eq 1 ]]; then
  SF_SSL_PATH="${SSL_CHECK_PATH}" \
  SF_SSL_STATUS="${SSL_CHECK_STATUS}" \
  SF_SSL_ISSUER="${SSL_CHECK_ISSUER}" \
  SF_SSL_TOTAL_DAYS="${SSL_CHECK_TOTAL_DAYS}" \
  SF_SSL_REMAINING_DAYS="${SSL_CHECK_REMAINING_DAYS}" \
  SF_SSL_NOT_AFTER="${SSL_CHECK_NOT_AFTER}" \
  python3 - <<PYEOF
import json, os

throttle_active = $(printf '%s\n' "${THROTTLE_ACTIVE[@]-}" | python3 -c 'import sys,json; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))')
throttle_history = $(printf '%s\n' "${THROTTLE_HISTORY[@]-}" | python3 -c 'import sys,json; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))')
dmesg_lines = $(printf '%s\n' "${DMESG_MATCHES[@]-}" | python3 -c 'import sys,json; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))')
net_raw = $(printf '%s\n' "${NET_JSON_ITEMS[@]-}" | python3 -c 'import sys,json; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))')
svc_raw = $(printf '%s\n' "${SVC_JSON_ITEMS[@]-}" | python3 -c 'import sys,json; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))')

interfaces = {}
for item in net_raw:
    parts = item.split("|")
    if len(parts) == 9:
        interfaces[parts[0]] = {
            "state": parts[1],
            "ip": parts[2],
            "mtu": parts[3],
            "driver": parts[4],
            "power_save": parts[5],
            "mode": parts[6],
            "ssid": parts[7],
            "connection": parts[8],
        }

services = {}
for item in svc_raw:
    parts = item.split("|")
    if len(parts) == 3:
        services[parts[0]] = {
            "active": parts[1],
            "enabled": parts[2],
        }

def _opt_int(val):
    try:
        return int(val)
    except (TypeError, ValueError):
        return None

payload = {
    "ok": ${EXIT_CODE} == 0,
    "warnings": ${WARNINGS},
    "errors": ${ERRORS},
    "throttle": {
        "raw": "${THROTTLE_RAW}",
        "status": "${THROTTLE_STATUS}",
        "active": throttle_active,
        "history": throttle_history,
    },
    "system": {
        "cpu_temp": "${CPU_TEMP}",
        "cpu_temp_c": "${CPU_TEMP_C}",
        "ram": "${RAM_INFO}",
        "ram_used_pct": "${RAM_USED_PCT}",
        "disk_root": "${DISK_INFO}",
        "disk_used_pct": "${DISK_USED_PCT}",
        "uptime": "${UPTIME_STR}",
        "load_avg": "${LOAD_AVG}",
    },
    "dmesg_anomalies": dmesg_lines,
    "interfaces": interfaces,
    "services": services,
    "system_dnsmasq": "${DNSMASQ_STATUS}",
    "ssl": {
        "path": os.environ.get("SF_SSL_PATH", ""),
        "status": os.environ.get("SF_SSL_STATUS", ""),
        "issuer": os.environ.get("SF_SSL_ISSUER", ""),
        "total_days": _opt_int(os.environ.get("SF_SSL_TOTAL_DAYS", "")),
        "remaining_days": _opt_int(os.environ.get("SF_SSL_REMAINING_DAYS", "")),
        "not_after": os.environ.get("SF_SSL_NOT_AFTER", ""),
    },
}
print(json.dumps(payload, ensure_ascii=False, indent=2))
PYEOF
  exit "${EXIT_CODE}"
fi

echo ""
echo -e "${CYAN}${BOLD}=== Riepilogo Health Check ===${NC}"
if (( ERRORS == 0 && WARNINGS == 0 )); then
  echo -e "  ${GREEN}${BOLD}[OK]${NC}   Tutti i controlli superati (0 warning, 0 errori)."
else
  echo -e "  ${YELLOW}${BOLD}[WARN/ERR]${NC} Warning: ${WARNINGS} | Errori critici: ${ERRORS}"
fi
echo ""
exit "${EXIT_CODE}"
