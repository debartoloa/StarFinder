#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder — Verifica Versione Locale & Online (GitHub)
# Uso: ./check_version.sh   (oppure ~/StarFinder/check_version.sh)
# ==============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION_FILE="${SCRIPT_DIR}/VERSION"
REMOTE_VERSION_URL="https://raw.githubusercontent.com/debartoloa/StarFinder/main/VERSION"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m'

normalize_ver() {
  local raw="${1:-}"
  if [[ "$raw" =~ v?([0-9]+\.[0-9]+\.[0-9]+) ]]; then
    printf "v%s" "${BASH_REMATCH[1]}"
  else
    printf ""
  fi
}

ver_gt() {
  # Returns 0 (true) if $1 > $2 (SemVer vX.Y.Z)
  local a="${1#v}"
  local b="${2#v}"
  [[ "$a" != "$b" ]] && [[ "$(printf '%s\n%s\n' "$b" "$a" | sort -V | tail -n1)" == "$a" ]]
}

# 1. Versione installata localmente
LOCAL_VER=""
if [[ -f "${VERSION_FILE}" ]]; then
  LOCAL_VER="$(normalize_ver "$(cat "${VERSION_FILE}")")"
fi
if [[ -z "${LOCAL_VER}" && -f "${SCRIPT_DIR}/pi-server/build_db.py" ]]; then
  LOCAL_VER="$(normalize_ver "$(grep -E 'APP_VERSION\s*=' "${SCRIPT_DIR}/pi-server/build_db.py" | head -n1 || true)")"
fi
if [[ -z "${LOCAL_VER}" && -f "${SCRIPT_DIR}/pwa-client/js/app.js" ]]; then
  LOCAL_VER="$(normalize_ver "$(grep -E 'APP_VERSION\s*=' "${SCRIPT_DIR}/pwa-client/js/app.js" | head -n1 || true)")"
fi
[[ -z "${LOCAL_VER}" ]] && LOCAL_VER="sconosciuta"

LOCAL_REV=""
if [[ -d "${SCRIPT_DIR}/.git" ]] && command -v git >/dev/null 2>&1; then
  LOCAL_REV="$(git -C "${SCRIPT_DIR}" rev-parse --short HEAD 2>/dev/null || true)"
fi

echo ""
echo -e "${CYAN}${BOLD}★ StarFinder — Controllo Versione ★${NC}"
echo -e "  Installata : ${BOLD}${LOCAL_VER}${NC}${LOCAL_REV:+ (${LOCAL_REV})}"

# 2. Verifica versione online (solo se Internet è raggiungibile)
ONLINE=0
REMOTE_VER=""
REMOTE_REV=""

if command -v curl >/dev/null 2>&1; then
  RAW_REMOTE="$(curl -fsSL --connect-timeout 3 --max-time 6 "${REMOTE_VERSION_URL}" 2>/dev/null || true)"
  if [[ -n "${RAW_REMOTE}" ]]; then
    ONLINE=1
    REMOTE_VER="$(normalize_ver "${RAW_REMOTE}")"
  fi
fi

if [[ "${ONLINE}" -eq 0 && -d "${SCRIPT_DIR}/.git" ]] && command -v git >/dev/null 2>&1; then
  if git -C "${SCRIPT_DIR}" ls-remote --exit-code origin main >/dev/null 2>&1; then
    ONLINE=1
    git -C "${SCRIPT_DIR}" fetch --quiet origin main 2>/dev/null || true
    REMOTE_VER="$(normalize_ver "$(git -C "${SCRIPT_DIR}" show origin/main:VERSION 2>/dev/null || true)")"
    REMOTE_REV="$(git -C "${SCRIPT_DIR}" rev-parse --short origin/main 2>/dev/null || true)"
  fi
elif [[ "${ONLINE}" -eq 1 && -d "${SCRIPT_DIR}/.git" ]] && command -v git >/dev/null 2>&1; then
  REMOTE_REV="$(git -C "${SCRIPT_DIR}" ls-remote origin refs/heads/main 2>/dev/null | awk '{print substr($1,1,7)}' || true)"
fi

if [[ "${ONLINE}" -eq 0 || -z "${REMOTE_VER}" ]]; then
  echo -e "  Online     : ${YELLOW}non disponibile (nessuna connessione Internet o GitHub non raggiungibile)${NC}"
  echo ""
  exit 0
fi

echo -e "  Online     : ${BOLD}${REMOTE_VER}${NC}${REMOTE_REV:+ (${REMOTE_REV})}"

if [[ "${LOCAL_VER}" != "sconosciuta" ]] && ver_gt "${REMOTE_VER}" "${LOCAL_VER}"; then
  echo -e "  Stato      : ${YELLOW}${BOLD}Aggiornamento disponibile!${NC} Esegui: ${BOLD}${SCRIPT_DIR}/update.sh${NC}"
elif [[ -n "${LOCAL_REV}" && -n "${REMOTE_REV}" && "${LOCAL_REV}" != "${REMOTE_REV}" ]]; then
  echo -e "  Stato      : ${YELLOW}${BOLD}Nuovi commit disponibili su origin/main.${NC} Esegui: ${BOLD}${SCRIPT_DIR}/update.sh${NC}"
else
  echo -e "  Stato      : ${GREEN}${BOLD}StarFinder è aggiornato all'ultima versione.${NC}"
fi
echo ""
