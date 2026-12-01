#!/usr/bin/env bash
# =============================================================================
# StarFinder v0.1.0 - Raspberry Pi OS Lite (Bookworm 32-bit) Automated Setup
# Target: Raspberry Pi 2 Model B (1GB RAM) + Waveshare RPi Camera (F) OV5647
#         5MP NoIR + 4mm F2.0 Lens (60° FOV)
#
# What this script does:
#   1. Installs lightweight system & Python packages via apt (avoids heavy pip builds on Pi 2)
#   2. Ensures camera overlay (ov5647) is configured in /boot/firmware/config.txt
#   3. Builds the offline 60° FOV star database (data/starfinder_fov60_m6.npz)
#   4. Configures standalone Wi-Fi Access Point "StarFinder-AP" at 192.168.4.1
#      (uses NetworkManager nmcli on Bookworm, with hostapd/dnsmasq fallback)
#   5. Installs and enables systemd service `starfinder.service` on port 8080
#
# Usage:
#   chmod +x setup_pi.sh
#   sudo ./setup_pi.sh
# =============================================================================

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "[ERROR] Please run as root: sudo ./setup_pi.sh"
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
RUN_USER="${SUDO_USER:-pi}"
AP_SSID="${STARFINDER_AP_SSID:-StarFinder-AP}"
AP_PASS="${STARFINDER_AP_PASS:-starfinder123}"
AP_IP="192.168.4.1"
PORT="${STARFINDER_PORT:-8080}"

echo "==================================================================="
echo " StarFinder v0.1.0 Setup for Raspberry Pi OS Bookworm (32-bit)"
echo " Repo dir : ${REPO_DIR}"
echo " Run user : ${RUN_USER}"
echo " AP SSID  : ${AP_SSID} (${AP_IP})"
echo " Web Port : ${PORT}"
echo "==================================================================="

echo "[1/5] Updating apt cache and installing system packages..."
apt-get update -y
apt-get install -y \
  python3 \
  python3-pip \
  python3-numpy \
  python3-scipy \
  python3-aiohttp \
  python3-pil \
  python3-picamera2 \
  libcamera-apps \
  dnsmasq \
  hostapd \
  network-manager \
  rfkill

echo "[2/5] Checking OV5647 camera configuration in /boot/firmware/config.txt..."
BOOT_CFG="/boot/firmware/config.txt"
if [[ ! -f "${BOOT_CFG}" && -f "/boot/config.txt" ]]; then
  BOOT_CFG="/boot/config.txt"
fi
if [[ -f "${BOOT_CFG}" ]]; then
  if ! grep -q "^dtoverlay=ov5647" "${BOOT_CFG}"; then
    echo "" >> "${BOOT_CFG}"
    echo "# StarFinder Waveshare RPi Camera (F) OV5647 NoIR" >> "${BOOT_CFG}"
    echo "camera_auto_detect=0" >> "${BOOT_CFG}"
    echo "dtoverlay=ov5647" >> "${BOOT_CFG}"
    echo "[INFO] Added dtoverlay=ov5647 to ${BOOT_CFG} (reboot required after setup)."
  else
    echo "[INFO] dtoverlay=ov5647 already present in ${BOOT_CFG}."
  fi
fi

echo "[3/5] Building offline 60° FOV star database..."
sudo -u "${RUN_USER}" python3 "${SCRIPT_DIR}/build_db.py"
sudo -u "${RUN_USER}" python3 "${SCRIPT_DIR}/test_solve.py"

echo "[4/5] Configuring Wi-Fi Hotspot '${AP_SSID}' (${AP_IP})..."
rfkill unblock wifi || true

if command -v nmcli >/dev/null 2>&1 && systemctl is-active --quiet NetworkManager; then
  echo "[INFO] Configuring hotspot via NetworkManager (nmcli)..."
  # Remove existing profile if re-running setup
  nmcli connection delete "${AP_SSID}" >/dev/null 2>&1 || true

  # Ensure dnsmasq does not conflict with NetworkManager's built-in shared dnsmasq
  systemctl disable --now hostapd dnsmasq >/dev/null 2>&1 || true

  if nmcli device status | awk '$2=="wifi"{found=1} END{exit !found}'; then
    WIFI_IFACE="$(nmcli -t -f DEVICE,TYPE device status | awk -F: '$2=="wifi"{print $1; exit}')"
    nmcli connection add type wifi ifname "${WIFI_IFACE}" con-name "${AP_SSID}" autoconnect yes ssid "${AP_SSID}"
    nmcli connection modify "${AP_SSID}" 802-11-wireless.mode ap 802-11-wireless.band bg
    nmcli connection modify "${AP_SSID}" ipv4.method shared ipv4.addresses "${AP_IP}/24"
    nmcli connection modify "${AP_SSID}" wifi-sec.key-mgmt wpa-psk wifi-sec.psk "${AP_PASS}"
    nmcli connection up "${AP_SSID}" || echo "[WARN] Could not bring up ${AP_SSID} immediately; it will start on reboot."
    echo "[OK] NetworkManager AP '${AP_SSID}' configured on ${WIFI_IFACE} (${AP_IP})."
  else
    echo "[WARN] No Wi-Fi adapter detected right now (Pi 2 requires a USB Wi-Fi dongle)."
    echo "       Plug in your Wi-Fi dongle and re-run setup_pi.sh or bring up '${AP_SSID}' via nmcli."
  fi
else
  echo "[INFO] NetworkManager not active; writing hostapd + dnsmasq config for wlan0..."
  cat > /etc/hostapd/hostapd.conf <<EOF
interface=wlan0
driver=nl80211
ssid=${AP_SSID}
hw_mode=g
channel=7
wmm_enabled=0
macaddr_acl=0
auth_algs=1
ignore_broadcast_ssid=0
wpa=2
wpa_passphrase=${AP_PASS}
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
EOF

  cat > /etc/dnsmasq.d/starfinder.conf <<EOF
interface=wlan0
dhcp-range=192.168.4.10,192.168.4.50,255.255.255.0,24h
address=/starfinder.local/${AP_IP}
EOF

  systemctl unmask hostapd || true
  systemctl enable hostapd dnsmasq || true
fi

echo "[5/5] Installing and enabling systemd service 'starfinder.service'..."
cat > /etc/systemd/system/starfinder.service <<EOF
[Unit]
Description=StarFinder v0.1.0 Offline Plate-Solving Push-To Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${SCRIPT_DIR}
ExecStart=/usr/bin/python3 ${SCRIPT_DIR}/ws_server.py --host 0.0.0.0 --port ${PORT} --db ${SCRIPT_DIR}/data/starfinder_fov60_m6.npz --pwa-dir ${REPO_DIR}/pwa-client
Restart=on-failure
RestartSec=3
Environment=PYTHONUNBUFFERED=1
# Keep memory usage predictable on Raspberry Pi 2 (1GB RAM)
MemoryMax=450M

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable starfinder.service
systemctl restart starfinder.service

echo ""
echo "==================================================================="
echo " [OK] StarFinder v0.1.0 installation complete!"
echo "   1. Connect phone/tablet to Wi-Fi: ${AP_SSID} (password: ${AP_PASS})"
echo "   2. Open browser: http://${AP_IP}:${PORT}"
echo "   3. Check logs:   sudo journalctl -u starfinder -f"
echo "   4. Reboot now if camera overlay was just added: sudo reboot"
echo "==================================================================="
