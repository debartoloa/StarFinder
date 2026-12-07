#!/usr/bin/env python3
"""
StarFinder v0.2.3 - Async Wi-Fi Connectivity & OTA System Update Manager

Manages the two user-facing operating modes via NetworkManager (`nmcli`):
  - Field Mode (Hotspot Offline): `StarFinder-AP` (192.168.4.1)
  - Maintenance Mode (Wi-Fi Client): Home router / smartphone hotspot for OTA updates

Includes an explicit FSM (`NetworkState`), non-blocking subprocess execution,
and an automatic 30-second fallback to `StarFinder-AP` if connecting to a new
Wi-Fi network fails (so the user is never locked out of the Raspberry Pi).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import socket
import time
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("starfinder.network")


class NetworkState(str, Enum):
    IDLE = "IDLE"
    HOTSPOT = "HOTSPOT"
    CLIENT = "CLIENT"
    SCANNING = "SCANNING"
    CONNECTING = "CONNECTING"
    UPDATING = "UPDATING"
    RECOVERY = "RECOVERY"
    ERROR = "ERROR"


def _unescape_nmcli_field(raw: str) -> str:
    return raw.replace(r"\:", ":").replace(r"\\", "\\").strip()


def parse_nmcli_wifi_list(output: str) -> List[Dict[str, Any]]:
    """
    Parse output of `nmcli -t -f SSID,SIGNAL,SECURITY device wifi list`.
    Excludes empty SSIDs, deduplicates keeping strongest signal, sorts descending by signal.
    """
    best_by_ssid: Dict[str, Dict[str, Any]] = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        # Split on unescaped ':'
        parts = re.split(r"(?<!\\):", line)
        if len(parts) < 2:
            continue
        ssid = _unescape_nmcli_field(parts[0])
        if not ssid or ssid == "--":
            continue
        try:
            signal = max(0, min(100, int(parts[1].strip())))
        except ValueError:
            signal = 0
        security = _unescape_nmcli_field(":".join(parts[2:])) if len(parts) >= 3 else ""
        if security == "--":
            security = ""
        secured = bool(security)

        prev = best_by_ssid.get(ssid)
        if prev is None or signal > prev["signal"]:
            best_by_ssid[ssid] = {
                "ssid": ssid,
                "signal": signal,
                "security": security or "OPEN",
                "secured": secured,
            }

    return sorted(best_by_ssid.values(), key=lambda x: (-x["signal"], x["ssid"].lower()))


class NetworkManagerController:
    """Async NetworkManager + OTA controller with 30s hotspot safety fallback."""

    def __init__(
        self,
        repo_root: Path,
        ap_ssid: str = "StarFinder-AP",
        ap_ip: str = "192.168.4.1",
        simulate: bool = False,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.ap_ssid = os.environ.get("STARFINDER_AP_SSID", ap_ssid)
        self.ap_ip = ap_ip
        self.simulate = bool(simulate)

        self.state: NetworkState = NetworkState.IDLE
        self.last_error: Optional[str] = None
        self.last_message: Optional[str] = None
        self._bg_task: Optional[asyncio.Task] = None
        self._has_nmcli: bool = shutil.which("nmcli") is not None

        # Simulated state for desktop testing
        self._sim_mode: str = "hotspot"
        self._sim_ssid: str = self.ap_ssid
        self._sim_ip: str = self.ap_ip

    def transition_to(self, next_state: NetworkState, reason: str = "") -> None:
        if self.state != next_state:
            logger.info(
                "Network FSM: %s -> %s%s",
                self.state.value,
                next_state.value,
                f" ({reason})" if reason else "",
            )
        self.state = next_state

    async def _run_cmd(
        self,
        args: List[str],
        timeout: float = 15.0,
        use_sudo: bool = False,
    ) -> Tuple[int, str, str]:
        cmd = (["sudo", "-n"] + args) if (use_sudo and os.name == "posix" and os.geteuid() != 0) else args
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            return (
                int(proc.returncode or 0),
                stdout_b.decode("utf-8", errors="replace").strip(),
                stderr_b.decode("utf-8", errors="replace").strip(),
            )
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            return 124, "", f"Timeout ({timeout:.0f}s) eseguendo {' '.join(args[:3])}"
        except Exception as exc:
            return 1, "", str(exc)

    async def check_internet(self, timeout: float = 2.0) -> bool:
        """Fast non-blocking TCP reachability probe (1.1.1.1:53 or github.com:443)."""
        for host, port in (("1.1.1.1", 53), ("github.com", 443)):
            try:
                _, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port), timeout=timeout
                )
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
                return True
            except Exception:
                continue
        return False

    def _detect_local_ip_sync(self) -> str:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("1.1.1.1", 80))
                return s.getsockname()[0]
        except Exception:
            try:
                return socket.gethostbyname(socket.gethostname())
            except Exception:
                return self.ap_ip

    async def get_status(self) -> Dict[str, Any]:
        online = await self.check_internet(timeout=1.5)

        if not self._has_nmcli or self.simulate:
            ip = self._sim_ip if self._sim_mode == "hotspot" else self._detect_local_ip_sync()
            return {
                "ok": True,
                "mode": self._sim_mode,
                "ssid": self._sim_ssid,
                "ip": ip,
                "online": online if self._sim_mode == "client" else False,
                "state": self.state.value,
                "ap_ssid": self.ap_ssid,
                "ap_ip": self.ap_ip,
                "available": self._has_nmcli,
                "simulated": not self._has_nmcli or self.simulate,
                "message": self.last_message,
                "error": self.last_error,
            }

        mode = "offline"
        ssid = ""
        ip = self._detect_local_ip_sync()

        rc, out, _ = await self._run_cmd(["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev", "status"], timeout=5.0)
        active_wifi_con = ""
        active_eth_con = ""
        if rc == 0:
            for line in out.splitlines():
                parts = re.split(r"(?<!\\):", line)
                if len(parts) >= 3 and parts[1] == "connected":
                    if parts[0] == "wifi":
                        active_wifi_con = _unescape_nmcli_field(parts[2])
                    elif parts[0] == "ethernet":
                        active_eth_con = _unescape_nmcli_field(parts[2])

        if active_wifi_con:
            rc2, out2, _ = await self._run_cmd(
                ["nmcli", "-t", "-f", "802-11-wireless.mode,802-11-wireless.ssid", "con", "show", active_wifi_con],
                timeout=5.0,
            )
            is_ap = active_wifi_con in (self.ap_ssid, "StarFinder", "StarFinder-AP")
            parsed_ssid = active_wifi_con
            if rc2 == 0:
                for ln in out2.splitlines():
                    if ln.startswith("802-11-wireless.mode:") and ln.split(":", 1)[1].strip() == "ap":
                        is_ap = True
                    elif ln.startswith("802-11-wireless.ssid:"):
                        val = ln.split(":", 1)[1].strip()
                        if val:
                            parsed_ssid = val
            mode = "hotspot" if is_ap else "client"
            ssid = parsed_ssid
            if is_ap:
                ip = self.ap_ip
        elif active_eth_con:
            mode = "client"
            ssid = f"Ethernet ({active_eth_con})"

        # Prefer hostname -I for real LAN IP when not hotspot
        if mode != "hotspot" and shutil.which("hostname"):
            rc_ip, ip_out, _ = await self._run_cmd(["hostname", "-I"], timeout=3.0)
            if rc_ip == 0 and ip_out:
                ip = ip_out.split()[0]

        if self.state not in (NetworkState.CONNECTING, NetworkState.UPDATING, NetworkState.RECOVERY):
            self.transition_to(NetworkState.HOTSPOT if mode == "hotspot" else NetworkState.CLIENT)

        return {
            "ok": True,
            "mode": mode,
            "ssid": ssid,
            "ip": ip,
            "online": online,
            "state": self.state.value,
            "ap_ssid": self.ap_ssid,
            "ap_ip": self.ap_ip,
            "available": True,
            "simulated": False,
            "message": self.last_message,
            "error": self.last_error,
        }

    async def scan_wifi(self) -> Dict[str, Any]:
        if not self._has_nmcli or self.simulate:
            return {
                "ok": True,
                "simulated": True,
                "networks": [
                    {"ssid": "Casa-WiFi-5G", "signal": 88, "security": "WPA2", "secured": True},
                    {"ssid": "iPhone-Hotspot", "signal": 72, "security": "WPA2 WPA3", "secured": True},
                    {"ssid": "Osservatorio-Guest", "signal": 45, "security": "OPEN", "secured": False},
                ],
            }

        prev = self.state
        self.transition_to(NetworkState.SCANNING, "nmcli wifi rescan")
        try:
            rc, out, err = await self._run_cmd(
                ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "yes"],
                timeout=20.0,
                use_sudo=True,
            )
            if rc != 0:
                # Retry without sudo in case polkit allows user nmcli directly
                rc, out, err = await self._run_cmd(
                    ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "yes"],
                    timeout=20.0,
                    use_sudo=False,
                )
            if rc != 0:
                self.last_error = f"Scansione Wi-Fi fallita: {err or 'errore nmcli'}"
                return {"ok": False, "error": self.last_error, "networks": []}

            networks = parse_nmcli_wifi_list(out)
            self.last_error = None
            return {"ok": True, "simulated": False, "networks": networks}
        finally:
            self.transition_to(prev if prev != NetworkState.SCANNING else NetworkState.IDLE)

    async def request_connect_wifi(self, ssid: str, password: str = "") -> Dict[str, Any]:
        ssid = (ssid or "").strip()
        if not ssid:
            raise ValueError("SSID mancante: seleziona o inserisci il nome di una rete Wi-Fi.")

        self.last_error = None
        self.last_message = (
            f"Il Raspberry Pi si sta collegando a {ssid}. "
            "Ricollega il telefono alla stessa rete Wi-Fi e apri https://starfinder.local/"
        )
        self.transition_to(NetworkState.CONNECTING, f"target={ssid}")

        if not self._has_nmcli or self.simulate:
            self._sim_mode = "client"
            self._sim_ssid = ssid
            self.transition_to(NetworkState.CLIENT, f"simulated connect {ssid}")
            return {
                "ok": True,
                "simulated": True,
                "status": "connecting",
                "ssid": ssid,
                "next_url": "https://starfinder.local/",
                "fallback_ap": self.ap_ssid,
                "fallback_url": f"https://{self.ap_ip}/",
                "message": self.last_message,
            }

        if self._bg_task and not self._bg_task.done():
            self._bg_task.cancel()
        self._bg_task = asyncio.create_task(
            self._connect_with_fallback(ssid, password, timeout_s=30.0),
            name="starfinder-wifi-connect",
        )
        return {
            "ok": True,
            "simulated": False,
            "status": "connecting",
            "ssid": ssid,
            "next_url": "https://starfinder.local/",
            "fallback_ap": self.ap_ssid,
            "fallback_url": f"https://{self.ap_ip}/",
            "message": self.last_message,
        }

    async def _activate_hotspot_now(self) -> bool:
        for con_name in (self.ap_ssid, "StarFinder-AP", "StarFinder"):
            rc, _, _ = await self._run_cmd(["nmcli", "connection", "up", con_name], timeout=15.0, use_sudo=True)
            if rc == 0:
                self.transition_to(NetworkState.HOTSPOT, f"hotspot {con_name} active")
                return True
        return False

    async def ensure_boot_connectivity(
        self,
        wait_seconds: float = 15.0,
        poll_interval: float = 1.5,
    ) -> str:
        """Boot auto-switch: wait up to 15s for a known client Wi-Fi, else start Hotspot."""
        if not self._has_nmcli or self.simulate:
            return "simulated"

        deadline = time.monotonic() + max(0.0, wait_seconds)
        logger.info(
            "Boot auto-switch: attendo fino a %.0fs eventuale connessione a una rete Wi-Fi salvata...",
            wait_seconds,
        )

        has_wifi_device = False
        while True:
            # Do not interfere if user manually triggered a switch or update
            if self.state in (NetworkState.CONNECTING, NetworkState.UPDATING):
                return "aborted"

            rc, out, _ = await self._run_cmd(
                ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev", "status"],
                timeout=5.0,
            )
            if rc == 0:
                for line in out.splitlines():
                    parts = re.split(r"(?<!\\):", line)
                    if len(parts) >= 3 and parts[0] == "wifi":
                        has_wifi_device = True
                        dev_state = parts[1].strip()
                        con_name = _unescape_nmcli_field(parts[2])
                        if dev_state == "connected" and con_name:
                            is_ap = con_name in (self.ap_ssid, "StarFinder", "StarFinder-AP")
                            if not is_ap:
                                self.transition_to(NetworkState.CLIENT, f"boot wifi client={con_name}")
                                self.last_message = f"Connesso automaticamente alla rete Wi-Fi {con_name}."
                                logger.info("Boot auto-switch: rete Wi-Fi nota '%s' connessa.", con_name)
                                return "client"
                            self.transition_to(NetworkState.HOTSPOT, f"boot hotspot={con_name}")
                            logger.info("Boot auto-switch: hotspot '%s' già attivo.", con_name)
                            return "hotspot"

            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(min(poll_interval, max(0.2, deadline - time.monotonic())))

        if not has_wifi_device:
            logger.info("Boot auto-switch: nessuna interfaccia Wi-Fi rilevata, salto attivazione hotspot.")
            return "no_wifi"

        logger.info(
            "Boot auto-switch: nessuna rete Wi-Fi nota connessa entro %.0fs -> attivo Hotspot %s (%s).",
            wait_seconds,
            self.ap_ssid,
            self.ap_ip,
        )
        ok = await self._activate_hotspot_now()
        if ok:
            self.last_message = f"Modalità Campo attiva automaticamente ({self.ap_ssid} · {self.ap_ip})."
            return "hotspot"

        self.last_error = f"Impossibile attivare automaticamente l'hotspot {self.ap_ssid} al boot."
        self.transition_to(NetworkState.ERROR, "boot hotspot activation failed")
        return "error"

    async def _connect_with_fallback(self, ssid: str, password: str, timeout_s: float = 30.0) -> None:
        # Grace delay so HTTP 200 JSON response flushes to the smartphone before wlan0 drops AP
        await asyncio.sleep(0.8)
        t_start = time.monotonic()

        try:
            # Temporarily bring down hotspot so wlan0 can act as Wi-Fi client
            await self._run_cmd(["nmcli", "connection", "down", self.ap_ssid], timeout=8.0, use_sudo=True)
            await asyncio.sleep(0.5)

            cmd = ["nmcli", "device", "wifi", "connect", ssid]
            if password:
                cmd += ["password", password]

            remaining = max(5.0, timeout_s - (time.monotonic() - t_start))
            rc, out, err = await self._run_cmd(cmd, timeout=remaining, use_sudo=True)

            if rc == 0:
                # Double-check connection stayed up
                await asyncio.sleep(1.5)
                rc_chk, chk_out, _ = await self._run_cmd(
                    ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev", "status"], timeout=5.0
                )
                if rc_chk == 0 and any(f"wifi:connected:" in ln for ln in chk_out.splitlines()):
                    self.last_error = None
                    self.last_message = f"Connesso a {ssid}."
                    self.transition_to(NetworkState.CLIENT, f"connected to {ssid}")
                    return

            reason = err or out or f"connessione fallita o timeout ({timeout_s:.0f}s)"
            raise RuntimeError(reason)
        except Exception as exc:
            self.last_error = f"Connessione a '{ssid}' fallita ({exc}). Ripristino Hotspot {self.ap_ssid}."
            logger.warning("%s", self.last_error)
            self.transition_to(NetworkState.RECOVERY, "fallback to hotspot")
            ok = await self._activate_hotspot_now()
            if not ok:
                self.transition_to(NetworkState.ERROR, "failed to restore hotspot")

    async def request_hotspot_mode(self) -> Dict[str, Any]:
        self.last_error = None
        self.last_message = (
            f"Attivazione Modalità Campo ({self.ap_ssid}). "
            f"Connetti il telefono al Wi-Fi {self.ap_ssid} e apri https://{self.ap_ip}/"
        )

        if not self._has_nmcli or self.simulate:
            self._sim_mode = "hotspot"
            self._sim_ssid = self.ap_ssid
            self.transition_to(NetworkState.HOTSPOT, "simulated hotspot")
            return {
                "ok": True,
                "simulated": True,
                "status": "hotspot",
                "ap_ssid": self.ap_ssid,
                "url": f"https://{self.ap_ip}/",
                "message": self.last_message,
            }

        if self._bg_task and not self._bg_task.done():
            self._bg_task.cancel()

        async def _switch() -> None:
            await asyncio.sleep(0.8)
            await self._activate_hotspot_now()

        self._bg_task = asyncio.create_task(_switch(), name="starfinder-hotspot-switch")
        return {
            "ok": True,
            "simulated": False,
            "status": "switching_to_hotspot",
            "ap_ssid": self.ap_ssid,
            "url": f"https://{self.ap_ip}/",
            "message": self.last_message,
        }

    async def run_system_update(self) -> Dict[str, Any]:
        online = await self.check_internet(timeout=2.0)
        if not online:
            return {
                "ok": False,
                "error": "Nessuna connessione Internet. Collega prima il Raspberry Pi a una rete Wi-Fi in Modalità Manutenzione.",
            }

        self.transition_to(NetworkState.UPDATING, "OTA git update requested")
        try:
            _, old_rev, _ = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "rev-parse", "--short", "HEAD"], timeout=5.0
            )
            rc_f, _, err_f = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "fetch", "origin"], timeout=30.0
            )
            if rc_f != 0:
                self.last_error = f"git fetch fallito: {err_f}"
                return {"ok": False, "error": self.last_error}

            rc_r, _, err_r = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "reset", "--hard", "origin/main"], timeout=15.0
            )
            if rc_r != 0:
                self.last_error = f"git reset fallito: {err_r}"
                return {"ok": False, "error": self.last_error}

            _, new_rev, _ = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "rev-parse", "--short", "HEAD"], timeout=5.0
            )
            updated = bool(old_rev and new_rev and old_rev != new_rev)

            # Update python dependencies if requirements.txt changed
            if updated:
                _, diff_out, _ = await self._run_cmd(
                    ["git", "-C", str(self.repo_root), "diff", "--name-only", old_rev, new_rev, "--", "pi-server/requirements.txt"],
                    timeout=5.0,
                )
                venv_pip = self.repo_root / "pi-server" / "venv" / "bin" / "pip"
                if diff_out and venv_pip.is_file():
                    await self._run_cmd(
                        [str(venv_pip), "install", "-r", str(self.repo_root / "pi-server" / "requirements.txt")],
                        timeout=120.0,
                    )

                # Schedule delayed systemd restart so HTTP response reaches the PWA first
                if shutil.which("systemctl"):
                    async def _delayed_restart() -> None:
                        await asyncio.sleep(1.5)
                        await self._run_cmd(["systemctl", "restart", "starfinder.service"], timeout=10.0, use_sudo=True)

                    asyncio.create_task(_delayed_restart(), name="starfinder-ota-restart")

            self.last_error = None
            return {
                "ok": True,
                "updated": updated,
                "old_rev": old_rev or "unknown",
                "new_rev": new_rev or "unknown",
                "message": (
                    f"Aggiornato {old_rev} → {new_rev}. Riavvio del servizio StarFinder in corso..."
                    if updated
                    else f"StarFinder è già all'ultima versione ({new_rev})."
                ),
            }
        finally:
            self.transition_to(NetworkState.CLIENT)
