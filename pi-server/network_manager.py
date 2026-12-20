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
import json
import logging
import os
import re
import shutil
import socket
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger("starfinder.network")

MAX_KNOWN_WIFI = 10
PROTECTED_AP_NAMES = ("StarFinder-Hotspot", "StarFinder-AP", "StarFinder")

SEMVER_RE = re.compile(r"\bv?(\d+\.\d+\.\d+)\b")
APP_VERSION_ASSIGN_RE = re.compile(r"""APP_VERSION\s*=\s*["'](v?\d+\.\d+\.\d+)["']""")


def _normalize_semver(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    m = SEMVER_RE.search(str(raw).strip())
    return f"v{m.group(1)}" if m else None


def _parse_semver_tuple(ver: Optional[str]) -> Tuple[int, int, int]:
    norm = _normalize_semver(ver)
    if not norm:
        return (0, 0, 0)
    parts = norm.lstrip("v").split(".")
    return (int(parts[0]), int(parts[1]), int(parts[2]))


def _extract_version_from_source(text: str) -> Optional[str]:
    m = APP_VERSION_ASSIGN_RE.search(text or "")
    if m:
        return _normalize_semver(m.group(1))
    return _normalize_semver(text)


def read_local_semantic_version(repo_root: Path) -> str:
    """Read official semantic version (v0.x.x) from VERSION, build_db.py, or app.js."""
    candidates = [
        (repo_root / "VERSION", False),
        (repo_root / "pi-server" / "build_db.py", True),
        (repo_root / "pwa-client" / "js" / "app.js", True),
    ]
    for path, is_source in candidates:
        try:
            if path.is_file():
                content = path.read_text(encoding="utf-8", errors="ignore")
                ver = _extract_version_from_source(content) if is_source else _normalize_semver(content)
                if ver:
                    return ver
        except Exception:
            continue
    return "v0.0.0"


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


def parse_nmcli_saved_wifi(
    output: str,
    protected_names: Iterable[str] = PROTECTED_AP_NAMES,
) -> List[Dict[str, Any]]:
    """
    Parse output of `nmcli -t -f NAME,TYPE,TIMESTAMP,UUID connection show`.
    Keeps only `802-11-wireless` client profiles (excluding protected Hotspot profiles)
    and sorts them by most recently used (`timestamp` descending).
    """
    protected: Set[str] = {str(n).strip() for n in protected_names if n}
    profiles: List[Dict[str, Any]] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = re.split(r"(?<!\\):", line)
        if len(parts) < 4:
            continue
        name = _unescape_nmcli_field(parts[0])
        con_type = _unescape_nmcli_field(parts[1])
        ts_raw = _unescape_nmcli_field(parts[2])
        uuid = _unescape_nmcli_field(parts[3])
        if con_type != "802-11-wireless" or not name or name in protected:
            continue
        try:
            timestamp = int(ts_raw) if ts_raw else 0
        except ValueError:
            timestamp = 0
        profiles.append({"name": name, "uuid": uuid, "timestamp": timestamp})

    profiles.sort(key=lambda p: (-p["timestamp"], p["name"].lower()))
    return profiles


def select_known_networks_and_prune(
    profiles: List[Dict[str, Any]],
    max_known: int = MAX_KNOWN_WIFI,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Keep the `max_known` most recent client Wi-Fi profiles and return the excess ones to prune."""
    ordered = sorted(profiles, key=lambda p: (-int(p.get("timestamp", 0)), str(p.get("name", "")).lower()))
    limit = max(1, int(max_known))
    return ordered[:limit], ordered[limit:]


def _infer_ssid_from_con_name(name: str) -> str:
    """Strip Raspberry Pi OS netplan prefix (e.g. 'netplan-wlan0-WiFi-Sec' -> 'WiFi-Sec')."""
    return re.sub(r"^netplan-wlan\d+-", "", name).strip() or name


def select_best_visible_known_network(
    visible_networks: List[Dict[str, Any]],
    known_profiles: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Match currently visible SSIDs against the kept known Wi-Fi profiles.
    Matches both the explicit `ssid` (if present), `name`, and netplan-stripped `name`.
    Returns the best match (highest signal, tie-broken by newest timestamp) or None if none is visible.
    """
    known_by_ssid: Dict[str, Dict[str, Any]] = {}
    for p in known_profiles:
        name = str(p.get("name", "")).strip()
        if not name:
            continue
        explicit_ssid = str(p.get("ssid", "")).strip()
        inferred_ssid = _infer_ssid_from_con_name(name)
        for key in {k for k in (explicit_ssid, name, inferred_ssid) if k}:
            prev = known_by_ssid.get(key)
            if prev is None or int(p.get("timestamp", 0)) > int(prev.get("timestamp", 0)):
                known_by_ssid[key] = p

    candidates: List[Tuple[int, int, Dict[str, Any]]] = []
    for net in visible_networks:
        ssid = str(net.get("ssid", "")).strip()
        if ssid and ssid in known_by_ssid:
            prof = known_by_ssid[ssid]
            candidates.append(
                (
                    int(net.get("signal", 0)),
                    int(prof.get("timestamp", 0)),
                    {"ssid": ssid, "signal": int(net.get("signal", 0)), "profile": prof},
                )
            )
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]["ssid"].lower()))
    return candidates[0][2]


def count_iw_stations(output: str) -> int:
    """Count connected Wi-Fi stations from `iw dev <iface> station dump` output."""
    return sum(1 for line in output.splitlines() if line.lstrip().startswith("Station "))


class NetworkManagerController:
    """Async NetworkManager + OTA controller with 30s hotspot safety fallback."""

    def __init__(
        self,
        repo_root: Path,
        ap_ssid: str = "StarFinder-AP",
        ap_ip: str = "192.168.4.1",
        simulate: bool = False,
        state_file: Optional[Path] = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.ap_ssid = os.environ.get("STARFINDER_AP_SSID", ap_ssid)
        self.ap_ip = ap_ip
        self.simulate = bool(simulate)
        self.state_file: Path = (
            Path(state_file)
            if state_file is not None
            else (self.repo_root / "pi-server" / "data" / "wifi_mode_state.json")
        )

        self.state: NetworkState = NetworkState.IDLE
        self.last_error: Optional[str] = None
        self.last_message: Optional[str] = None
        self.bootstrapping: bool = False
        self.boot_status_message: Optional[str] = None
        self._bg_task: Optional[asyncio.Task] = None
        self._has_nmcli: bool = shutil.which("nmcli") is not None
        self._has_iw: bool = shutil.which("iw") is not None
        self.supervisor_active: bool = False
        self.last_hotspot_clients: int = 0
        self._switch_lock: asyncio.Lock = asyncio.Lock()

        # Simulated state for desktop testing
        self._sim_mode: str = "hotspot"
        self._sim_ssid: str = self.ap_ssid
        self._sim_ip: str = self.ap_ip
        self._sim_known_profiles: List[Dict[str, Any]] = [
            {"name": "Casa-WiFi-5G", "uuid": "sim-uuid-1", "timestamp": 1733600000},
            {"name": "iPhone-Hotspot", "uuid": "sim-uuid-2", "timestamp": 1733500000},
        ]

    def _protected_ap_names(self) -> Set[str]:
        return {self.ap_ssid, *PROTECTED_AP_NAMES}

    def load_wifi_mode_state(self) -> Dict[str, Any]:
        """Load persisted Wi-Fi mode (`AP` or `CLIENT`). Defaults to `AP` on missing/corrupt file."""
        default_state: Dict[str, Any] = {"mode": "AP", "ssid": None, "updated_at": None}
        try:
            if not self.state_file.is_file():
                return default_state
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return default_state
            mode = str(raw.get("mode", "")).strip().upper()
            ssid_raw = raw.get("ssid")
            ssid = str(ssid_raw).strip() if isinstance(ssid_raw, str) and ssid_raw.strip() else None
            updated_at = raw.get("updated_at")
            if mode == "CLIENT" and ssid:
                return {"mode": "CLIENT", "ssid": ssid, "updated_at": updated_at}
            if mode == "AP":
                return {"mode": "AP", "ssid": None, "updated_at": updated_at}
            return default_state
        except Exception as exc:
            logger.warning("Impossibile leggere %s (%s): uso default AP.", self.state_file, exc)
            return default_state

    def save_wifi_mode_state(self, mode: str, ssid: Optional[str] = None) -> Dict[str, Any]:
        """Atomically persist last user-selected Wi-Fi mode (`AP` or `CLIENT`)."""
        norm_ssid = str(ssid).strip() if isinstance(ssid, str) and ssid.strip() else None
        norm_mode = "CLIENT" if str(mode).strip().upper() == "CLIENT" and norm_ssid else "AP"
        payload: Dict[str, Any] = {
            "mode": norm_mode,
            "ssid": norm_ssid if norm_mode == "CLIENT" else None,
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.state_file.with_suffix(self.state_file.suffix + ".tmp")
            tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp_path, self.state_file)
            logger.info("Stato Wi-Fi persistente salvato: mode=%s ssid=%s (%s)", payload["mode"], payload["ssid"], self.state_file)
        except Exception as exc:
            logger.warning("Impossibile salvare lo stato Wi-Fi in %s: %s", self.state_file, exc)
        return payload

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

    async def get_known_wifi_profiles(self) -> List[Dict[str, Any]]:
        """Return up to MAX_KNOWN_WIFI (10) saved client Wi-Fi profiles sorted by last use."""
        if not self._has_nmcli or self.simulate:
            kept, _ = select_known_networks_and_prune(self._sim_known_profiles, MAX_KNOWN_WIFI)
            return kept

        rc, out, _ = await self._run_cmd(
            ["nmcli", "-t", "-f", "NAME,TYPE,TIMESTAMP,UUID", "connection", "show"],
            timeout=5.0,
        )
        if rc != 0:
            return []
        parsed = parse_nmcli_saved_wifi(out, protected_names=self._protected_ap_names())
        kept, _ = select_known_networks_and_prune(parsed, MAX_KNOWN_WIFI)
        return kept

    async def enforce_known_wifi_limit(self, max_known: int = MAX_KNOWN_WIFI) -> Dict[str, Any]:
        """
        Ensure saved client Wi-Fi profiles remain manual-only (`connection.autoconnect no`,
        `connection.autoconnect-priority 0`) and prune any client profiles older than the
        `max_known` (10) most recent. Never touches protected StarFinder Hotspot profiles.
        """
        if not self._has_nmcli or self.simulate:
            kept, pruned = select_known_networks_and_prune(self._sim_known_profiles, max_known)
            self._sim_known_profiles = kept
            return {"kept": len(kept), "pruned": [p["name"] for p in pruned]}

        rc, out, _ = await self._run_cmd(
            ["nmcli", "-t", "-f", "NAME,TYPE,TIMESTAMP,UUID", "connection", "show"],
            timeout=5.0,
        )
        if rc != 0:
            return {"kept": 0, "pruned": []}

        parsed = parse_nmcli_saved_wifi(out, protected_names=self._protected_ap_names())
        kept, to_delete = select_known_networks_and_prune(parsed, max_known=max_known)

        for prof in kept:
            if prof.get("uuid"):
                await self._run_cmd(
                    [
                        "nmcli",
                        "connection",
                        "modify",
                        prof["uuid"],
                        "connection.autoconnect",
                        "no",
                        "connection.autoconnect-priority",
                        "0",
                    ],
                    timeout=5.0,
                    use_sudo=True,
                )

        pruned_names: List[str] = []
        for prof in to_delete:
            if prof["name"] in self._protected_ap_names():
                continue
            target = prof.get("uuid") or prof["name"]
            rc_del, _, _ = await self._run_cmd(
                ["nmcli", "connection", "delete", target],
                timeout=8.0,
                use_sudo=True,
            )
            if rc_del == 0:
                pruned_names.append(prof["name"])
                logger.info("Known Wi-Fi limit (%d): rimosso profilo più vecchio '%s'.", max_known, prof["name"])

        return {"kept": len(kept), "pruned": pruned_names}

    async def _detect_interfaces(self) -> Tuple[str, str, str, str, str]:
        """
        Dynamically detect active Wi-Fi and Ethernet interfaces via NetworkManager.
        Returns `(wifi_dev, wifi_state, wifi_con, eth_dev, eth_con)`.
        """
        wifi_dev = ""
        wifi_state = "none"
        wifi_con = ""
        eth_dev = ""
        eth_con = ""
        if not self._has_nmcli or self.simulate:
            return wifi_dev, wifi_state, wifi_con, eth_dev, eth_con

        rc, out, _ = await self._run_cmd(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev", "status"],
            timeout=5.0,
        )
        if rc == 0 and out:
            for line in out.splitlines():
                parts = re.split(r"(?<!\\):", line)
                if len(parts) >= 4:
                    dev = _unescape_nmcli_field(parts[0])
                    dtype = _unescape_nmcli_field(parts[1])
                    dstate = _unescape_nmcli_field(parts[2])
                    con = _unescape_nmcli_field(":".join(parts[3:]))
                    if dtype == "wifi" and not wifi_dev:
                        wifi_dev, wifi_state, wifi_con = dev, dstate, con
                    elif dtype == "ethernet" and dstate == "connected" and not eth_dev:
                        eth_dev, eth_con = dev, con
                    elif dtype == "ethernet" and not eth_dev:
                        eth_dev = dev
        return wifi_dev, wifi_state, wifi_con, eth_dev, eth_con

    async def count_hotspot_clients(self, iface: Optional[str] = None) -> int:
        """Count stations connected to the local Hotspot using `iw dev <iface> station dump`."""
        if not self._has_iw or self.simulate:
            return 0
        target_iface = iface
        if not target_iface:
            wifi_dev, _, _, _, _ = await self._detect_interfaces()
            target_iface = wifi_dev or "wlan0"
        rc, out, _ = await self._run_cmd(["iw", "dev", target_iface, "station", "dump"], timeout=4.0, use_sudo=False)
        if rc != 0:
            return 0
        count = count_iw_stations(out)
        self.last_hotspot_clients = count
        return count

    async def _get_iface_ipv4(self, iface: str) -> str:
        """Return active IPv4 address for a network interface (eth0 / wlan0) or empty string."""
        if shutil.which("ip"):
            rc, out, _ = await self._run_cmd(
                ["ip", "-4", "-o", "addr", "show", "dev", iface, "scope", "global"],
                timeout=3.0,
            )
            if rc == 0 and out:
                for ln in out.splitlines():
                    m = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)/", ln)
                    if m:
                        return m.group(1)
        if self._has_nmcli:
            rc2, out2, _ = await self._run_cmd(
                ["nmcli", "-g", "IP4.ADDRESS", "dev", "show", iface],
                timeout=3.0,
            )
            if rc2 == 0 and out2:
                first = out2.splitlines()[0].strip()
                if "/" in first:
                    return first.split("/", 1)[0]
                if re.match(r"^\d+\.\d+\.\d+\.\d+$", first):
                    return first
        return ""

    async def _get_iface_driver(self, iface: str) -> str:
        """Return active kernel driver name for a network interface (driver-agnostic)."""
        if not iface:
            return ""
        if self.simulate or not self._has_nmcli:
            return "simulated"
        try:
            drv_link = Path(f"/sys/class/net/{iface}/device/driver")
            if drv_link.exists():
                return drv_link.resolve().name
        except Exception:
            pass
        if shutil.which("ethtool"):
            rc, out, _ = await self._run_cmd(["ethtool", "-i", iface], timeout=3.0)
            if rc == 0 and out:
                for ln in out.splitlines():
                    if ln.startswith("driver:"):
                        return ln.split(":", 1)[1].strip()
        return ""

    async def get_status(self) -> Dict[str, Any]:
        online = await self.check_internet(timeout=1.5)
        known_profiles = await self.get_known_wifi_profiles()

        if not self._has_nmcli or self.simulate:
            ip = self._sim_ip if self._sim_mode == "hotspot" else self._detect_local_ip_sync()
            is_ap = self._sim_mode == "hotspot"
            wlan_mode_label = "ERROR" if self.state == NetworkState.ERROR else ("AP" if is_ap else ("CLIENT" if self._sim_mode == "client" else "DISCONNECTED"))
            return {
                "ok": True,
                "mode": self._sim_mode,
                "ssid": self._sim_ssid,
                "ip": ip,
                "online": online if self._sim_mode == "client" else False,
                "state": self.state.value,
                "ap_ssid": self.ap_ssid,
                "ap_ip": self.ap_ip,
                "eth_connected": False,
                "eth_ip": "",
                "eth_connection": "",
                "wifi_mode": self._sim_mode,
                "wifi_ssid": self._sim_ssid,
                "wifi_ip": ip,
                "wifi_driver": "simulated",
                "hotspot_active": is_ap,
                "lan": {
                    "connected": False,
                    "iface": "eth0",
                    "ip": None,
                },
                "wifi": {
                    "mode": wlan_mode_label,
                    "iface": "wlan0",
                    "ssid": self._sim_ssid or None,
                    "ip": ip or None,
                    "error": self.last_error,
                },
                "interfaces": {
                    "eth0": {
                        "device": "eth0",
                        "status": "disconnected",
                        "connected": False,
                        "ip": "",
                        "connection": "",
                    },
                    "wlan0": {
                        "device": "wlan0",
                        "mode": wlan_mode_label,
                        "ssid": self._sim_ssid,
                        "ip": ip,
                        "driver": "simulated",
                    },
                },
                "known_networks_count": len(known_profiles),
                "known_networks_max": MAX_KNOWN_WIFI,
                "known_networks": [p["name"] for p in known_profiles],
                "hotspot_clients": 0,
                "supervisor_active": self.supervisor_active,
                "bootstrapping": self.bootstrapping,
                "boot_status_message": self.boot_status_message,
                "saved_wifi_mode": self.load_wifi_mode_state(),
                "available": self._has_nmcli,
                "simulated": not self._has_nmcli or self.simulate,
                "message": self.last_message,
                "error": self.last_error,
            }

        det_wifi_dev, det_wifi_state, det_wifi_con, det_eth_dev, det_eth_con = await self._detect_interfaces()
        active_wifi_con = det_wifi_con if det_wifi_state == "connected" else ""
        active_eth_con = det_eth_con
        wifi_iface = det_wifi_dev or "wlan0"
        eth_iface = det_eth_dev or "eth0"

        if not det_wifi_dev and not det_eth_dev:
            rc, out, _ = await self._run_cmd(["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev", "status"], timeout=5.0)
            if rc == 0:
                for line in out.splitlines():
                    parts = re.split(r"(?<!\\):", line)
                    if len(parts) >= 3 and parts[1].strip() == "connected":
                        if parts[0] == "wifi":
                            active_wifi_con = _unescape_nmcli_field(parts[2])
                        elif parts[0] == "ethernet":
                            active_eth_con = _unescape_nmcli_field(parts[2])

        eth_ip = await self._get_iface_ipv4(eth_iface)
        eth_connected = bool(active_eth_con or eth_ip)
        wlan_ip = await self._get_iface_ipv4(wifi_iface)

        wifi_mode = "offline"
        wifi_ssid = ""
        hotspot_active = False
        if active_wifi_con:
            rc2, out2, _ = await self._run_cmd(
                ["nmcli", "-t", "-f", "802-11-wireless.mode,802-11-wireless.ssid", "con", "show", active_wifi_con],
                timeout=5.0,
            )
            is_ap = active_wifi_con in self._protected_ap_names()
            parsed_ssid = active_wifi_con
            if rc2 == 0:
                for ln in out2.splitlines():
                    if ln.startswith("802-11-wireless.mode:") and ln.split(":", 1)[1].strip() == "ap":
                        is_ap = True
                    elif ln.startswith("802-11-wireless.ssid:"):
                        val = ln.split(":", 1)[1].strip()
                        if val:
                            parsed_ssid = val
            hotspot_active = is_ap
            wifi_mode = "hotspot" if is_ap else "client"
            wifi_ssid = parsed_ssid
            if is_ap and not wlan_ip:
                wlan_ip = self.ap_ip

        # Primary mode/IP: prefer active Ethernet (eth0) for LAN/Internet status, while preserving real Hotspot state
        if eth_connected and eth_ip:
            mode = "client"
            ssid = f"Ethernet ({active_eth_con or 'eth0'})"
            ip = eth_ip
        elif wifi_mode == "client":
            mode = "client"
            ssid = wifi_ssid
            ip = wlan_ip or self._detect_local_ip_sync()
        elif wifi_mode == "hotspot":
            mode = "hotspot"
            ssid = wifi_ssid
            ip = wlan_ip or self.ap_ip
        elif eth_connected:
            mode = "client"
            ssid = f"Ethernet ({active_eth_con or 'eth0'})"
            ip = self._detect_local_ip_sync()
        else:
            mode = "offline"
            ssid = ""
            ip = self._detect_local_ip_sync()

        if self.state not in (NetworkState.CONNECTING, NetworkState.UPDATING, NetworkState.RECOVERY):
            if mode == "hotspot":
                self.transition_to(NetworkState.HOTSPOT)
            elif mode == "client":
                self.transition_to(NetworkState.CLIENT)

        hotspot_clients = await self.count_hotspot_clients(wifi_iface) if hotspot_active else 0
        wifi_driver = await self._get_iface_driver(wifi_iface)
        wlan_mode_label = (
            "ERROR"
            if self.state == NetworkState.ERROR
            else ("AP" if hotspot_active else ("CLIENT" if wifi_mode == "client" else "DISCONNECTED"))
        )

        return {
            "ok": True,
            "mode": mode,
            "ssid": ssid,
            "ip": ip,
            "online": online,
            "state": self.state.value,
            "ap_ssid": self.ap_ssid,
            "ap_ip": self.ap_ip,
            "eth_connected": eth_connected,
            "eth_ip": eth_ip,
            "eth_connection": active_eth_con,
            "wifi_mode": wifi_mode,
            "wifi_ssid": wifi_ssid,
            "wifi_ip": wlan_ip,
            "wifi_driver": wifi_driver,
            "hotspot_active": hotspot_active,
            "lan": {
                "connected": eth_connected,
                "iface": eth_iface,
                "ip": eth_ip or None,
            },
            "wifi": {
                "mode": wlan_mode_label,
                "iface": wifi_iface,
                "ssid": wifi_ssid or None,
                "ip": wlan_ip or None,
                "error": self.last_error,
            },
            "interfaces": {
                "eth0": {
                    "device": eth_iface,
                    "status": "connected" if eth_connected else "disconnected",
                    "connected": eth_connected,
                    "ip": eth_ip,
                    "connection": active_eth_con,
                },
                "wlan0": {
                    "device": wifi_iface,
                    "mode": wlan_mode_label,
                    "ssid": wifi_ssid,
                    "ip": wlan_ip,
                    "driver": wifi_driver,
                },
            },
            "known_networks_count": len(known_profiles),
            "known_networks_max": MAX_KNOWN_WIFI,
            "known_networks": [p["name"] for p in known_profiles],
            "hotspot_clients": hotspot_clients,
            "supervisor_active": self.supervisor_active,
            "bootstrapping": self.bootstrapping,
            "boot_status_message": self.boot_status_message,
            "saved_wifi_mode": self.load_wifi_mode_state(),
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

        if self.state in (NetworkState.CONNECTING, NetworkState.UPDATING):
            return {
                "ok": False,
                "error": "Operazione di rete già in corso. Attendi il completamento e riprova.",
                "networks": [],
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
                # Fallback to cached scan results (some USB dongles reject active rescan while in AP mode)
                rc_cached, out_cached, _ = await self._run_cmd(
                    ["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "no"],
                    timeout=10.0,
                    use_sudo=True,
                )
                if rc_cached == 0 and out_cached:
                    rc, out = rc_cached, out_cached
            if rc != 0:
                self.last_error = (
                    f"Scansione Wi-Fi fallita ({err or 'errore nmcli'}). "
                    "Alcune chiavette USB non supportano la scansione attiva in modalità Hotspot: "
                    "inserisci eventualmente l'SSID manualmente."
                )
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

        if self._switch_lock.locked():
            return {
                "ok": False,
                "status": "busy",
                "error": "Operazione di cambio Wi-Fi già in corso. Attendi il completamento prima di riprovare.",
            }

        self.last_error = None
        self.last_message = (
            f"Il Raspberry Pi si sta collegando a {ssid}. "
            "Ricollega il telefono alla stessa rete Wi-Fi e apri http://starfinder.local/"
        )
        self.transition_to(NetworkState.CONNECTING, f"target={ssid}")

        if not self._has_nmcli or self.simulate:
            self._sim_mode = "client"
            self._sim_ssid = ssid
            self.save_wifi_mode_state("CLIENT", ssid)
            self.last_message = f"Connesso a {ssid} (IP: {self._sim_ip})."
            self.transition_to(NetworkState.CLIENT, f"simulated connect {ssid}")
            return {
                "ok": True,
                "simulated": True,
                "status": "connected",
                "ssid": ssid,
                "ip": self._sim_ip,
                "next_url": "http://starfinder.local/",
                "fallback_ap": self.ap_ssid,
                "fallback_url": "http://starfinder.local/",
                "message": self.last_message,
            }

        self._bg_task = asyncio.create_task(
            self._connect_with_fallback(ssid, password, timeout_s=55.0),
            name="starfinder-wifi-connect",
        )
        return {
            "ok": True,
            "simulated": False,
            "status": "connecting",
            "ssid": ssid,
            "fallback_timeout_s": 55,
            "next_url": "http://starfinder.local/",
            "fallback_ap": self.ap_ssid,
            "fallback_url": "http://starfinder.local/",
            "message": self.last_message,
        }

    async def _ensure_open_ap_profile(self, con_name: str) -> None:
        """Ensure the Hotspot profile exists, is completely OPEN (no wifi-sec), and is not locked to a specific dongle/MAC."""
        rc_list, out_list, _ = await self._run_cmd(
            ["nmcli", "-t", "-f", "NAME", "connection", "show"],
            timeout=5.0,
        )
        exists = False
        if rc_list == 0 and out_list:
            exists = any(_unescape_nmcli_field(ln) == con_name for ln in out_list.splitlines())
        if not exists:
            await self._run_cmd(
                [
                    "nmcli",
                    "connection",
                    "add",
                    "type",
                    "wifi",
                    "ifname",
                    "*",
                    "con-name",
                    con_name,
                    "autoconnect",
                    "yes",
                    "ssid",
                    con_name,
                ],
                timeout=10.0,
                use_sudo=True,
            )
        await self._run_cmd(
            [
                "nmcli",
                "connection",
                "modify",
                con_name,
                "802-11-wireless.mode",
                "ap",
                "802-11-wireless.band",
                "bg",
                "802-11-wireless.powersave",
                "2",
                "802-11-wireless.mac-address",
                "",
                "connection.interface-name",
                "",
                "ipv4.method",
                "shared",
                "ipv4.addresses",
                f"{self.ap_ip}/24",
                "ipv6.method",
                "disabled",
                "connection.autoconnect",
                "yes",
                "connection.autoconnect-priority",
                "100",
            ],
            timeout=10.0,
            use_sudo=True,
        )
        # Always strip any residual WPA/WPA2 security section
        await self._run_cmd(
            ["nmcli", "connection", "modify", con_name, "remove", "802-11-wireless-security"],
            timeout=8.0,
            use_sudo=True,
        )

    async def _activate_hotspot_now(self, clear_error: bool = True) -> bool:
        # Cleanly disconnect any active client Wi-Fi connection before bringing up Hotspot
        wifi_dev, wifi_state, active_wifi_con, _, _ = await self._detect_interfaces()
        wifi_iface = wifi_dev or "wlan0"
        if wifi_state == "connected" and active_wifi_con and active_wifi_con not in self._protected_ap_names():
            await self._run_cmd(["nmcli", "connection", "down", active_wifi_con], timeout=6.0, use_sudo=True)
        if shutil.which("ip"):
            await self._run_cmd(["ip", "addr", "flush", "dev", wifi_iface], timeout=4.0, use_sudo=True)

        await self._ensure_open_ap_profile(self.ap_ssid)
        last_err = ""
        candidates = list(dict.fromkeys((self.ap_ssid, "StarFinder-AP", "StarFinder-Hotspot", "StarFinder")))
        for con_name in candidates:
            rc, out, err = await self._run_cmd(["nmcli", "connection", "up", con_name], timeout=15.0, use_sudo=True)
            if rc == 0:
                if clear_error:
                    self.last_error = None
                self.transition_to(NetworkState.HOTSPOT, f"hotspot {con_name} active")
                return True
            if err or out:
                last_err = (err or out).strip()
        self.last_error = (
            f"Impossibile attivare Hotspot {self.ap_ssid}: "
            f"{last_err or 'verifica supporto modalità AP della chiavetta Wi-Fi'}"
        )
        self.transition_to(NetworkState.ERROR, "hotspot activation failed")
        return False

    async def _get_wifi_dev_state(self) -> Tuple[bool, str, str]:
        """Return (has_wifi_dev, state, connection_name) from nmcli dev status."""
        rc, out, _ = await self._run_cmd(
            ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev", "status"],
            timeout=5.0,
        )
        if rc != 0:
            return False, "unknown", ""
        for line in out.splitlines():
            parts = re.split(r"(?<!\\):", line)
            if len(parts) >= 3 and parts[0] == "wifi":
                return True, parts[1].strip(), _unescape_nmcli_field(parts[2])
        return False, "none", ""

    async def run_network_supervisor(
        self,
        boot_wait_s: float = 15.0,
        hotspot_idle_scan_s: float = 180.0,
        client_loss_fallback_s: float = 30.0,
        poll_interval_s: float = 5.0,
    ) -> None:
        """
        Resilient background network supervisor:
          - Phase 1 (Boot): ALWAYS start in open Hotspot mode (`StarFinder-AP`), no auto-connect to external Wi-Fi.
          - Phase 2 (Hotspot active): Remain permanently in Hotspot until the user explicitly selects a Wi-Fi client in Setup.
          - Phase 3 (Watchdog anti-isolation): If `wlan0` stays disconnected for >=30s (client signal loss or hotplug),
            automatically re-activate `StarFinder-AP`.
        """
        self.supervisor_active = True
        try:
            boot_outcome = await self.ensure_boot_connectivity(wait_seconds=boot_wait_s)
            if boot_outcome == "client":
                await self.enforce_known_wifi_limit()

            if not self._has_nmcli or self.simulate:
                # Keep supervisor flag active in simulated mode without touching host network
                while True:
                    await asyncio.sleep(30.0)

            client_lost_since: Optional[float] = None
            disconnected_since: Optional[float] = None
            was_wifi_client = boot_outcome == "client"

            while True:
                await asyncio.sleep(poll_interval_s)

                # Never interfere with manual user Wi-Fi switch or OTA update
                if self._switch_lock.locked() or self.state in (NetworkState.CONNECTING, NetworkState.UPDATING):
                    client_lost_since = None
                    disconnected_since = None
                    continue

                has_wifi, dev_state, con_name = await self._get_wifi_dev_state()
                if not has_wifi:
                    disconnected_since = None
                    continue

                is_connected = dev_state == "connected" and bool(con_name)
                is_ap = is_connected and con_name in self._protected_ap_names()
                is_client = is_connected and not is_ap
                now = time.monotonic()

                if is_client:
                    was_wifi_client = True
                    client_lost_since = None
                    disconnected_since = None
                    if self.state != NetworkState.CLIENT:
                        self.transition_to(NetworkState.CLIENT, f"supervisor detected client={con_name}")
                    continue

                if is_ap:
                    was_wifi_client = False
                    client_lost_since = None
                    disconnected_since = None
                    if self.state != NetworkState.HOTSPOT:
                        self.transition_to(NetworkState.HOTSPOT, f"supervisor detected hotspot={con_name}")
                    # Keep Hotspot active until explicit user switch from Setup
                    await self.count_hotspot_clients()
                    continue

                # Phase 3: Client signal loss -> wait up to 20s for recovery, then re-activate Hotspot
                if was_wifi_client:
                    disconnected_since = None
                    if client_lost_since is None:
                        client_lost_since = now
                        logger.warning(
                            "Supervisor Phase 3: segnale Wi-Fi Client perso (stato=%s), attendo %.0fs prima di riattivare Hotspot...",
                            dev_state,
                            client_loss_fallback_s,
                        )
                    elif now - client_lost_since >= client_loss_fallback_s:
                        logger.warning(
                            "Supervisor Phase 3: segnale Client assente da %.0fs -> riattivo Hotspot %s.",
                            client_loss_fallback_s,
                            self.ap_ssid,
                        )
                        client_lost_since = None
                        was_wifi_client = False
                        self.transition_to(NetworkState.RECOVERY, "client signal lost 20s")
                        await self._activate_hotspot_now()
                elif dev_state in ("disconnected", "unavailable"):
                    # USB dongle hotplugged or interface dropped while idle -> bring up StarFinder-AP
                    hotplug_delay_s = min(client_loss_fallback_s, 10.0)
                    if disconnected_since is None:
                        disconnected_since = now
                    elif now - disconnected_since >= hotplug_delay_s:
                        disconnected_since = None
                        logger.info(
                            "Supervisor: interfaccia Wi-Fi in stato '%s' da %.0fs -> attivo Hotspot %s.",
                            dev_state,
                            hotplug_delay_s,
                            self.ap_ssid,
                        )
                        await self._activate_hotspot_now()
                else:
                    disconnected_since = None
        except asyncio.CancelledError:
            raise
        finally:
            self.supervisor_active = False

    async def ensure_boot_connectivity(
        self,
        wait_seconds: float = 15.0,
        poll_interval: float = 1.5,
    ) -> str:
        """
        Boot policy: restore the last user-selected Wi-Fi mode (`AP` or `CLIENT`) on `wlan0` only.
          - If saved mode is `AP` (or missing/corrupt): ensure open Hotspot (`StarFinder-AP`) is active.
          - If saved mode is `CLIENT` with a saved NetworkManager profile: attempt connection with
            `ip addr flush`, `mtu 1500`, and timeout >= 55s (`nmcli --wait 50`).
          - If the saved `CLIENT` SSID is unreachable or missing: fall back safely to `StarFinder-AP`
            WITHOUT overwriting the persisted state file (so the next reboot at home retries `CLIENT`).
          - Never touches `eth0`.
        """
        if not self._has_nmcli or self.simulate:
            return "simulated"

        # Do not interfere if user manually triggered a switch or update
        if self.state in (NetworkState.CONNECTING, NetworkState.UPDATING):
            return "aborted"

        async with self._switch_lock:
            self.bootstrapping = True
            self.boot_status_message = "Verifica interfaccia Wi-Fi all'avvio..."
            try:
                # Wait briefly if the USB Wi-Fi dongle is still enumerating at boot
                deadline = time.monotonic() + min(max(0.0, float(wait_seconds)), 8.0)
                has_wifi_device = False
                dev_state = "none"
                con_name = ""
                while True:
                    has_wifi_device, dev_state, con_name = await self._get_wifi_dev_state()
                    if has_wifi_device and dev_state != "unavailable":
                        break
                    if time.monotonic() >= deadline:
                        break
                    await asyncio.sleep(min(poll_interval, 1.0))

                if not has_wifi_device:
                    logger.info("Boot Wi-Fi: nessuna interfaccia Wi-Fi rilevata, salto bootstrap.")
                    return "no_wifi"

                saved = self.load_wifi_mode_state()
                saved_mode = saved.get("mode", "AP")
                target_ssid = saved.get("ssid")

                if saved_mode == "CLIENT" and target_ssid:
                    self.boot_status_message = f"Ripristino Wi-Fi Client '{target_ssid}' all'avvio..."
                    self.transition_to(NetworkState.CONNECTING, f"boot restore client={target_ssid}")

                    # Check if already connected to target SSID
                    already_connected, active_con = await self._check_wlan0_connected_to_ssid(target_ssid)
                    if already_connected:
                        target_prof = active_con or target_ssid
                        await self._configure_client_profile_priority(target_prof, priority=0, autoconnect=False)
                        await self._sanitize_client_profile_ipv4(target_prof)
                        self.last_error = None
                        self.last_message = f"Connesso a {target_ssid}."
                        self.transition_to(NetworkState.CLIENT, f"boot already connected={target_ssid}")
                        return "client"

                    # Look up matching saved NetworkManager profile
                    known_profiles = await self.get_known_wifi_profiles()
                    matched_profile: Optional[Dict[str, Any]] = None
                    for prof in known_profiles:
                        pname = str(prof.get("name", "")).strip()
                        inferred = _infer_ssid_from_con_name(pname)
                        if pname == target_ssid or inferred == target_ssid or pname.startswith(f"{target_ssid} "):
                            matched_profile = prof
                            break

                    if matched_profile is not None:
                        prof_ident = str(matched_profile.get("uuid") or matched_profile["name"]).strip()
                        wifi_dev, _, active_wifi_con, _, _ = await self._detect_interfaces()
                        wifi_iface = wifi_dev or "wlan0"

                        # Bring down ANY active connection on wlan0 only (never touch eth0)
                        cons_to_down = [self.ap_ssid]
                        if active_wifi_con and active_wifi_con not in cons_to_down:
                            cons_to_down.insert(0, active_wifi_con)
                        for c_down in cons_to_down:
                            await self._run_cmd(["nmcli", "connection", "down", c_down], timeout=6.0, use_sudo=True)

                        await self._reset_wifi_interface_for_sta(wifi_iface)
                        await asyncio.sleep(0.8)
                        await self._run_cmd(["nmcli", "device", "wifi", "rescan"], timeout=5.0, use_sudo=True)
                        await asyncio.sleep(0.5)

                        t_start = time.monotonic()
                        timeout_s = 55.0
                        cmd = ["nmcli", "--wait", "50", "connection", "up", prof_ident]
                        rc, _, _ = await self._run_cmd(cmd, timeout=timeout_s, use_sudo=True)

                        is_connected, active_con = await self._check_wlan0_connected_to_ssid(target_ssid)
                        if not is_connected and rc == 0:
                            up_deadline = t_start + timeout_s
                            while time.monotonic() < up_deadline:
                                await asyncio.sleep(1.0)
                                is_connected, active_con = await self._check_wlan0_connected_to_ssid(target_ssid)
                                if is_connected:
                                    break

                        if is_connected:
                            target_prof = active_con or matched_profile["name"]
                            await self._configure_client_profile_priority(target_prof, priority=0, autoconnect=False)
                            await self._sanitize_client_profile_ipv4(target_prof)
                            ip_addr = (await self._get_iface_ipv4(wifi_iface)) or self._detect_local_ip_sync()
                            self.last_error = None
                            self.last_message = f"Connesso a {target_ssid} (ripristinato all'avvio, IP: {ip_addr})."
                            self.transition_to(NetworkState.CLIENT, f"boot restored {target_ssid}")
                            return "client"

                    # Safety fallback to StarFinder-AP WITHOUT overwriting persisted CLIENT state
                    fallback_msg = f"Rete '{target_ssid}' non trovata all'avvio: attivato Hotspot {self.ap_ssid}."
                    logger.warning("Boot Wi-Fi: %s", fallback_msg)
                    self.boot_status_message = f"Rete '{target_ssid}' non trovata: attivazione Hotspot {self.ap_ssid}..."
                    self.last_error = None
                    self.last_message = fallback_msg
                    self.transition_to(NetworkState.RECOVERY, f"boot client fallback={target_ssid}")
                    ok = await self._activate_hotspot_now(clear_error=False)
                    if ok:
                        self.last_message = fallback_msg
                        return "hotspot"
                    self.last_error = f"Impossibile attivare automaticamente l'hotspot {self.ap_ssid} dopo fallback da '{target_ssid}'."
                    self.transition_to(NetworkState.ERROR, "boot hotspot fallback failed")
                    return "error"

                # Default / saved AP mode
                self.boot_status_message = f"Avvio Hotspot {self.ap_ssid}..."
                if dev_state == "connected" and con_name in self._protected_ap_names():
                    self.transition_to(NetworkState.HOTSPOT, f"boot hotspot={con_name}")
                    self.last_message = f"Hotspot {self.ap_ssid} attivo — rete aperta (nessuna password)."
                    logger.info("Boot Hotspot: hotspot '%s' già attivo.", con_name)
                    return "hotspot"

                logger.info(
                    "Boot Hotspot: attivo immediatamente %s (%s) — rete aperta.",
                    self.ap_ssid,
                    self.ap_ip,
                )
                ok = await self._activate_hotspot_now()
                if ok:
                    self.last_message = f"Hotspot {self.ap_ssid} attivo — rete aperta (nessuna password)."
                    return "hotspot"

                self.last_error = f"Impossibile attivare automaticamente l'hotspot {self.ap_ssid} al boot."
                self.transition_to(NetworkState.ERROR, "boot hotspot activation failed")
                return "error"
            finally:
                self.bootstrapping = False
                self.boot_status_message = None

    async def _configure_client_profile_priority(
        self,
        profile_name: str,
        priority: int = 0,
        autoconnect: bool = False,
    ) -> bool:
        """Keep client Wi-Fi profiles manual-only (no autoconnect at boot) so StarFinder always boots in AP mode."""
        if not profile_name or profile_name in self._protected_ap_names():
            return False
        ac_val = "yes" if autoconnect else "no"
        rc, _, err = await self._run_cmd(
            [
                "nmcli",
                "connection",
                "modify",
                profile_name,
                "connection.autoconnect",
                ac_val,
                "connection.autoconnect-priority",
                str(int(priority)),
            ],
            timeout=10.0,
            use_sudo=True,
        )
        if rc != 0:
            logger.warning(
                "Impossibile impostare autoconnect=%s/priority=%d su profilo '%s': %s",
                ac_val,
                priority,
                profile_name,
                err,
            )
            return False
        logger.info(
            "Profilo Wi-Fi '%s' configurato con autoconnect=%s e autoconnect-priority=%d.",
            profile_name,
            ac_val,
            priority,
        )
        return True

    async def _delete_duplicate_wifi_profiles(self, ssid: str) -> int:
        """Delete any incomplete or duplicate saved Wi-Fi profiles matching `ssid` before connecting."""
        target = (ssid or "").strip()
        if not target or target in self._protected_ap_names():
            return 0
        rc, out, _ = await self._run_cmd(
            ["nmcli", "-t", "-f", "NAME,TYPE,TIMESTAMP,UUID", "connection", "show"],
            timeout=6.0,
        )
        if rc != 0:
            return 0
        profiles = parse_nmcli_saved_wifi(out, protected_names=self._protected_ap_names())
        deleted = 0
        for prof in profiles:
            pname = str(prof.get("name", "")).strip()
            puuid = str(prof.get("uuid", "")).strip()
            inferred = _infer_ssid_from_con_name(pname)
            if pname == target or inferred == target or pname.startswith(f"{target} "):
                ident = puuid or pname
                rc_del, _, _ = await self._run_cmd(
                    ["nmcli", "connection", "delete", ident],
                    timeout=6.0,
                    use_sudo=True,
                )
                if rc_del == 0:
                    deleted += 1
                    logger.info("Rimosso profilo Wi-Fi duplicato/incompleto '%s' (%s) prima del collegamento.", pname, ident)
        return deleted

    @staticmethod
    def _format_nmcli_connect_error(raw_reason: str, ssid: str) -> str:
        low = (raw_reason or "").lower()
        if "operation not permitted" in low or "sudo:" in low:
            return (
                f"Permessi sudo insufficienti per nmcli ({raw_reason}). "
                "Esegui ~/StarFinder/update.sh sul Raspberry Pi per aggiornare systemd e /etc/sudoers.d/starfinder-wifi."
            )
        if "secrets were required" in low or "no secrets" in low or "802-11-wireless-security" in low or "password" in low:
            return f"Password errata o rifiutata dalla rete '{ssid}'."
        if "no network with ssid" in low or "not found" in low:
            return f"Rete Wi-Fi '{ssid}' non trovata o fuori portata."
        if "ip-config-unavailable" in low or "ip configuration could not be reserved" in low or "dhcp" in low:
            return (
                f"Associato a '{ssid}', ma nessun indirizzo IP ricevuto dal DHCP (timeout). "
                "Verifica che il router/hotspot abbia il DHCP attivo e non applichi isolamento client o filtro MAC."
            )
        if "timeout" in low:
            return f"Timeout connessione a '{ssid}' (verifica password, segnale o risposta DHCP)."
        return raw_reason or f"Connessione a '{ssid}' non riuscita."

    async def _check_wlan0_connected_to_ssid(self, ssid: str) -> Tuple[bool, str]:
        """Return (True, profile_name) when any Wi-Fi interface is `connected` to the target SSID."""
        target = (ssid or "").strip()
        if not target:
            return False, ""

        candidates: List[str] = []
        rc_dyn, out_dyn, _ = await self._run_cmd(
            ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev", "status"],
            timeout=5.0,
        )
        if rc_dyn == 0 and out_dyn:
            for ln in out_dyn.splitlines():
                parts = re.split(r"(?<!\\):", ln)
                if len(parts) >= 4 and parts[1].strip() == "wifi" and parts[2].strip() == "connected":
                    candidates.append(_unescape_nmcli_field(":".join(parts[3:])))

        if not candidates:
            rc, out, _ = await self._run_cmd(
                ["nmcli", "-t", "-f", "DEVICE,STATE,CONNECTION", "device"],
                timeout=5.0,
            )
            if rc == 0 and out:
                for ln in out.splitlines():
                    parts = re.split(r"(?<!\\):", ln)
                    if len(parts) >= 3 and parts[1].strip() == "connected" and parts[0].strip().startswith("wl"):
                        candidates.append(_unescape_nmcli_field(parts[2]))

        if not candidates:
            rc_fb, out_fb, _ = await self._run_cmd(
                ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev", "status"],
                timeout=5.0,
            )
            if rc_fb == 0 and out_fb:
                for ln in out_fb.splitlines():
                    parts = re.split(r"(?<!\\):", ln)
                    if len(parts) >= 3 and parts[0].strip() == "wifi" and parts[1].strip() == "connected":
                        candidates.append(_unescape_nmcli_field(parts[2]))

        for con_name in candidates:
            if not con_name or con_name in self._protected_ap_names():
                continue
            inferred = _infer_ssid_from_con_name(con_name)
            if con_name == target or inferred == target or con_name.startswith(f"{target} "):
                return True, con_name
        return False, ""

    async def _sanitize_client_profile_ipv4(self, profile_name: str) -> None:
        """Ensure client Wi-Fi profile uses DHCP with no residual static IP or gateway."""
        if not profile_name or profile_name in self._protected_ap_names():
            return
        await self._run_cmd(
            [
                "nmcli",
                "connection",
                "modify",
                profile_name,
                "ipv4.method",
                "auto",
                "ipv4.addresses",
                "",
                "ipv4.gateway",
                "",
            ],
            timeout=8.0,
            use_sudo=True,
        )

    async def _reset_wifi_interface_for_sta(self, wifi_iface: str) -> None:
        """Flush stale AP/static IP addresses and reset MTU to 1500 after bringing down Hotspot (e.g. 8188eu leaves 192.168.4.1 / mtu 2312)."""
        if not wifi_iface:
            return
        if shutil.which("ip"):
            await self._run_cmd(["ip", "addr", "flush", "dev", wifi_iface], timeout=4.0, use_sudo=True)
            await self._run_cmd(["ip", "link", "set", "dev", wifi_iface, "mtu", "1500"], timeout=4.0, use_sudo=True)

    async def _connect_with_fallback(self, ssid: str, password: str, timeout_s: float = 55.0) -> None:
        async with self._switch_lock:
            # Grace delay so HTTP 200 JSON response flushes to the smartphone before wlan0 drops AP
            await asyncio.sleep(0.8)
            t_start = time.monotonic()
            wifi_dev, _, active_wifi_con, _, _ = await self._detect_interfaces()
            wifi_iface = wifi_dev or "wlan0"

            try:
                # Remove any incomplete/duplicate profiles with the same SSID before connecting
                await self._delete_duplicate_wifi_profiles(ssid)

                # Bring down ANY active connection on wlan0 (AP or previous Client A) before switching to Client B
                cons_to_down = [self.ap_ssid]
                if active_wifi_con and active_wifi_con not in cons_to_down:
                    cons_to_down.insert(0, active_wifi_con)
                for con_name in cons_to_down:
                    await self._run_cmd(["nmcli", "connection", "down", con_name], timeout=6.0, use_sudo=True)

                # Clean stale AP/client IP and Realtek 8188eu AP MTU (2312 -> 1500) before STA association
                await self._reset_wifi_interface_for_sta(wifi_iface)

                # Allow single-radio USB Wi-Fi dongles to switch AP -> STA and populate scan cache
                await asyncio.sleep(0.8)
                await self._run_cmd(["nmcli", "device", "wifi", "rescan"], timeout=5.0, use_sudo=True)
                await asyncio.sleep(0.5)

                cmd = ["nmcli", "--wait", str(int(max(45, timeout_s - 5))), "device", "wifi", "connect", ssid]
                if password:
                    cmd += ["password", password]

                remaining = max(45.0, timeout_s - (time.monotonic() - t_start))
                rc, out, err = await self._run_cmd(cmd, timeout=remaining, use_sudo=True)

                # Verify Wi-Fi state even if eth0 is active on the same subnet or nmcli timed out during DHCP
                is_connected, active_con = await self._check_wlan0_connected_to_ssid(ssid)
                if not is_connected and rc == 0:
                    deadline = t_start + timeout_s
                    while time.monotonic() < deadline:
                        await asyncio.sleep(1.0)
                        is_connected, active_con = await self._check_wlan0_connected_to_ssid(ssid)
                        if is_connected:
                            break

                if is_connected:
                    target_prof = active_con or ssid
                    await self._configure_client_profile_priority(target_prof, priority=0, autoconnect=False)
                    await self._sanitize_client_profile_ipv4(target_prof)
                    ip_addr = (await self._get_iface_ipv4(wifi_iface)) or self._detect_local_ip_sync()
                    self.save_wifi_mode_state("CLIENT", ssid)
                    self.last_error = None
                    self.last_message = f"Connesso a {ssid} (IP: {ip_addr})."
                    self.transition_to(NetworkState.CLIENT, f"connected to {ssid}")
                    await self.enforce_known_wifi_limit()
                    return

                reason = self._format_nmcli_connect_error(err or out or f"timeout ({timeout_s:.0f}s)", ssid)
                raise RuntimeError(reason)
            except Exception as exc:
                # Final safety check: never restore Hotspot if Wi-Fi actually reached `connected` to target SSID
                is_connected, active_con = await self._check_wlan0_connected_to_ssid(ssid)
                if is_connected:
                    target_prof = active_con or ssid
                    await self._configure_client_profile_priority(target_prof, priority=0, autoconnect=False)
                    await self._sanitize_client_profile_ipv4(target_prof)
                    ip_addr = (await self._get_iface_ipv4(wifi_iface)) or self._detect_local_ip_sync()
                    self.save_wifi_mode_state("CLIENT", ssid)
                    self.last_error = None
                    self.last_message = f"Connesso a {ssid} (IP: {ip_addr})."
                    self.transition_to(NetworkState.CLIENT, f"connected to {ssid}")
                    await self.enforce_known_wifi_limit()
                    return

                # Clean up any broken/wrong-password profile left behind by nmcli before restoring Hotspot
                await self._delete_duplicate_wifi_profiles(ssid)
                self.last_error = f"{exc} Ripristinato Hotspot {self.ap_ssid}."
                logger.warning("%s", self.last_error)
                self.transition_to(NetworkState.RECOVERY, "fallback to hotspot")
                ok = await self._activate_hotspot_now(clear_error=False)
                self.save_wifi_mode_state("AP", None)
                if not ok:
                    self.transition_to(NetworkState.ERROR, "failed to restore hotspot")

    async def request_hotspot_mode(self) -> Dict[str, Any]:
        if self._switch_lock.locked():
            return {
                "ok": False,
                "status": "busy",
                "error": "Operazione di cambio Wi-Fi già in corso. Attendi il completamento prima di riprovare.",
            }

        self.last_error = None
        self.last_message = (
            f"Attivazione Hotspot {self.ap_ssid} (rete aperta, nessuna password). "
            f"Connetti il telefono a {self.ap_ssid} e apri http://starfinder.local/"
        )

        if not self._has_nmcli or self.simulate:
            self._sim_mode = "hotspot"
            self._sim_ssid = self.ap_ssid
            self.save_wifi_mode_state("AP", None)
            self.transition_to(NetworkState.HOTSPOT, "simulated hotspot")
            return {
                "ok": True,
                "simulated": True,
                "status": "hotspot",
                "ap_ssid": self.ap_ssid,
                "url": "http://starfinder.local/",
                "message": self.last_message,
            }

        self.transition_to(NetworkState.CONNECTING, "switching to hotspot")

        async def _switch() -> None:
            async with self._switch_lock:
                await asyncio.sleep(0.8)
                ok = await self._activate_hotspot_now()
                if ok:
                    self.save_wifi_mode_state("AP", None)
                elif self.state != NetworkState.ERROR:
                    if not self.last_error:
                        self.last_error = f"Impossibile attivare Hotspot {self.ap_ssid}."
                    self.transition_to(NetworkState.ERROR, "hotspot switch failed")

        self._bg_task = asyncio.create_task(_switch(), name="starfinder-hotspot-switch")
        return {
            "ok": True,
            "simulated": False,
            "status": "switching_to_hotspot",
            "ap_ssid": self.ap_ssid,
            "url": "http://starfinder.local/",
            "message": self.last_message,
        }

    async def _read_git_semantic_version(self, git_ref: str) -> Optional[str]:
        """Read semantic version (v0.x.x) from a git ref (e.g. HEAD or origin/main)."""
        for rel_path, is_source in (
            ("VERSION", False),
            ("pi-server/build_db.py", True),
            ("pwa-client/js/app.js", True),
        ):
            rc, out, _ = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "show", f"{git_ref}:{rel_path}"],
                timeout=5.0,
            )
            if rc == 0 and out:
                ver = _extract_version_from_source(out) if is_source else _normalize_semver(out)
                if ver:
                    return ver
        return None

    async def check_system_update(self) -> Dict[str, Any]:
        """Compare installed semantic version against origin/main on GitHub."""
        current_version = read_local_semantic_version(self.repo_root)
        _, local_rev, _ = await self._run_cmd(
            ["git", "-C", str(self.repo_root), "rev-parse", "--short", "HEAD"], timeout=5.0
        )

        online = await self.check_internet(timeout=2.0)
        if not online:
            return {
                "ok": False,
                "current_version": current_version,
                "remote_version": None,
                "local_rev": local_rev or "unknown",
                "remote_rev": None,
                "update_available": False,
                "error": "Nessuna connessione Internet. Collega prima il Raspberry Pi a una rete Wi-Fi in Modalità Manutenzione.",
            }

        rc_f, _, err_f = await self._run_cmd(
            ["git", "-C", str(self.repo_root), "fetch", "origin"], timeout=30.0
        )
        if rc_f != 0:
            self.last_error = f"git fetch fallito: {err_f}"
            return {
                "ok": False,
                "current_version": current_version,
                "remote_version": None,
                "local_rev": local_rev or "unknown",
                "remote_rev": None,
                "update_available": False,
                "error": self.last_error,
            }

        _, remote_rev, _ = await self._run_cmd(
            ["git", "-C", str(self.repo_root), "rev-parse", "--short", "origin/main"], timeout=5.0
        )
        remote_version = (await self._read_git_semantic_version("origin/main")) or current_version

        semver_newer = _parse_semver_tuple(remote_version) > _parse_semver_tuple(current_version)
        rev_diff = bool(local_rev and remote_rev and local_rev != remote_rev)
        update_available = semver_newer or rev_diff

        if update_available:
            if remote_version != current_version:
                msg = f"Aggiornamento disponibile: {current_version} → {remote_version}."
            else:
                msg = f"Aggiornamento disponibile per {remote_version} (nuovi miglioramenti su main)."
        else:
            msg = f"StarFinder è già all'ultima versione ({current_version})."

        return {
            "ok": True,
            "status": "update_available" if update_available else "up_to_date",
            "update_available": update_available,
            "version": current_version,
            "current_version": current_version,
            "remote_version": remote_version,
            "local_rev": local_rev or "unknown",
            "remote_rev": remote_rev or "unknown",
            "message": msg,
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
            old_version = read_local_semantic_version(self.repo_root)
            _, old_rev, _ = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "rev-parse", "--short", "HEAD"], timeout=5.0
            )
            rc_f, _, err_f = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "fetch", "origin"], timeout=30.0
            )
            if rc_f != 0:
                self.last_error = f"git fetch fallito: {err_f}"
                return {"ok": False, "error": self.last_error}

            remote_version = (await self._read_git_semantic_version("origin/main")) or old_version

            rc_r, _, err_r = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "reset", "--hard", "origin/main"], timeout=15.0
            )
            if rc_r != 0:
                self.last_error = f"git reset fallito: {err_r}"
                return {"ok": False, "error": self.last_error}

            _, new_rev, _ = await self._run_cmd(
                ["git", "-C", str(self.repo_root), "rev-parse", "--short", "HEAD"], timeout=5.0
            )
            new_version = read_local_semantic_version(self.repo_root) or remote_version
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
            if updated:
                if old_version != new_version:
                    message = f"Aggiornato {old_version} → {new_version}. Riavvio del servizio StarFinder in corso..."
                else:
                    message = f"Aggiornato a {new_version} (build {new_rev}). Riavvio del servizio StarFinder in corso..."
            else:
                message = f"StarFinder è già all'ultima versione ({new_version})."

            return {
                "ok": True,
                "status": "updated" if updated else "up_to_date",
                "updated": updated,
                "version": new_version,
                "current_version": old_version,
                "remote_version": new_version,
                "old_version": old_version,
                "new_version": new_version,
                "old_rev": old_rev or "unknown",
                "new_rev": new_rev or "unknown",
                "message": message,
            }
        finally:
            self.transition_to(NetworkState.CLIENT)
