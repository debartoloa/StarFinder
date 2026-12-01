#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# StarFinder v0.1.3 — Wrapper Retrocompatibile Configurazione Hotspot Wi-Fi
#
# NOTA: Questo script NON è più necessario per gli utenti finali.
# L'installer principale `install.sh` alla radice del repository configura già
# automaticamente dipendenze, Tetra3, database stellare, servizio systemd (:80)
# e Hotspot Wi-Fi `StarFinder-AP`.
#
# Uso manuale (solo per riconfigurare l'Hotspot):
#   sudo ./setup_pi.sh
# ==============================================================================

AP_SSID="${STARFINDER_AP_SSID:-StarFinder-AP}"
AP_PSK="${STARFINDER_AP_PSK:-starfinder123}"
AP_IP="192.168.4.1"
AP_IP_CIDR="${AP_IP}/24"

echo "[INFO] Configurazione Hotspot Wi-Fi '${AP_SSID}' (${AP_IP_CIDR}) tramite NetworkManager..."

if ! command -v nmcli >/dev/null 2>&1; then
  echo "[ERR]  nmcli (NetworkManager) non trovato. Installa con: sudo apt-get install -y network-manager" >&2
  exit 1
fi

sudo mkdir -p /etc/NetworkManager/dnsmasq-shared.d
sudo tee /etc/NetworkManager/dnsmasq-shared.d/starfinder.conf >/dev/null <<EOF
# Risoluzione locale starfinder.local e Captive Portal su StarFinder-AP
address=/starfinder.local/${AP_IP}
address=/#/${AP_IP}
EOF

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
  ipv4.method shared \
  ipv4.addresses "${AP_IP_CIDR}" \
  ipv6.method disabled \
  wifi-sec.key-mgmt wpa-psk \
  wifi-sec.psk "${AP_PSK}" \
  connection.autoconnect yes \
  connection.autoconnect-priority 10

ACTIVE_WIFI="$(nmcli -t -f TYPE,STATE,CONNECTION dev status 2>/dev/null | grep '^wifi:connected:' || true)"
if [[ -n "${ACTIVE_WIFI}" ]]; then
  echo "[WARN] Connessione Wi-Fi attiva rilevata: profilo '${AP_SSID}' salvato senza interrompere SSH (attivo al riavvio)."
else
  sudo nmcli con up "${AP_SSID}" || echo "[WARN] Profilo salvato; si attiverà automaticamente al riavvio o all'inserimento del dongle Wi-Fi."
fi

echo "[OK]   Hotspot '${AP_SSID}' configurato (Password: ${AP_PSK})."
echo "[OK]   Apri http://${AP_IP} oppure http://starfinder.local dal telefono."
