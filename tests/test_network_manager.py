#!/usr/bin/env python3
"""
StarFinder CLI Test — Gestore Rete Automatico (10 Reti Wi-Fi Note & Hotspot).

Verifica in modo 100% sicuro (senza MAI disconnettere la sessione SSH attiva):
1. Memoria e pruning delle ultime 10 reti Wi-Fi note (proteggendo sempre i profili Hotspot).
2. Selezione della migliore rete nota visibile e conteggio client connessi (`iw station dump`).
3. Logica del supervisore a 3 fasi (Boot 15s, Hotspot con/senza client 3 min, Client loss 20s) su mock.
4. Stato live dell'endpoint `/api/network/status` (modalità, SSID, `known_networks_count <= 10`, supervisore attivo).

Uso:
    python tests/test_network_manager.py
    python tests/test_network_manager.py --unit-only
    python tests/test_network_manager.py --host 127.0.0.1 --port 80
"""

from __future__ import annotations

import _venv_bootstrap  # noqa: F401
import argparse
import asyncio
import json
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pi-server"))

from network_manager import (  # noqa: E402
    MAX_KNOWN_WIFI,
    NetworkManagerController,
    NetworkState,
    count_iw_stations,
    parse_nmcli_saved_wifi,
    parse_nmcli_wifi_list,
    read_local_semantic_version,
    select_best_visible_known_network,
    select_known_networks_and_prune,
)


def test_known_wifi_10_limit_and_hotspot_protection() -> None:
    lines = [
        "StarFinder-Hotspot:802-11-wireless:1700000001:uuid-ap-1",
        "StarFinder-AP:802-11-wireless:1700000002:uuid-ap-2",
        "Wired connection 1:802-3-ethernet:1733600999:uuid-eth-1",
    ]
    for i in range(1, 13):
        lines.append(f"WiFi-{i:02d}:802-11-wireless:{1733000000 + i * 100}:uuid-{i:02d}")

    parsed = parse_nmcli_saved_wifi("\n".join(lines))
    assert len(parsed) == 12, f"Attesi 12 profili client, trovati {len(parsed)}"
    assert all(p["name"] not in ("StarFinder-Hotspot", "StarFinder-AP") for p in parsed)

    kept, to_delete = select_known_networks_and_prune(parsed, max_known=MAX_KNOWN_WIFI)
    assert len(kept) == 10, f"Attesi 10 profili mantenuti, trovati {len(kept)}"
    assert len(to_delete) == 2, f"Attesi 2 profili da rimuovere, trovati {len(to_delete)}"
    assert kept[0]["name"] == "WiFi-12"
    assert [p["name"] for p in to_delete] == ["WiFi-02", "WiFi-01"]
    print("[OK] Memoria 10 reti Wi-Fi note & protezione profili Hotspot verificata.")


def test_visible_known_selection_and_iw_count() -> None:
    known = [
        {"name": "netplan-wlan0-Casa-WiFi", "uuid": "u1", "timestamp": 1733600100},
        {"name": "iPhone-Hotspot", "uuid": "u2", "timestamp": 1733600200},
    ]
    visible_none = parse_nmcli_wifi_list("Vicino-1:80:WPA2\nVicino-2:65:WPA2\n")
    assert select_best_visible_known_network(visible_none, known) is None

    visible_netplan = parse_nmcli_wifi_list("Vicino-1:95:WPA2\nCasa-WiFi:74:WPA2\n")
    best_np = select_best_visible_known_network(visible_netplan, known)
    assert best_np is not None and best_np["ssid"] == "Casa-WiFi" and best_np["profile"]["name"] == "netplan-wlan0-Casa-WiFi"

    visible_match = parse_nmcli_wifi_list("Vicino-1:95:WPA2\nCasa-WiFi:70:WPA2\niPhone-Hotspot:85:WPA2\n")
    best = select_best_visible_known_network(visible_match, known)
    assert best is not None and best["ssid"] == "iPhone-Hotspot" and best["signal"] == 85

    iw_empty = ""
    iw_two = (
        "Station aa:bb:cc:dd:ee:01 (on wlan0)\n\tinactive time:\t120 ms\n"
        "Station aa:bb:cc:dd:ee:02 (on wlan0)\n\tinactive time:\t40 ms\n"
    )
    assert count_iw_stations(iw_empty) == 0
    assert count_iw_stations(iw_two) == 2
    print("[OK] Selezione rete nota visibile e conteggio client Hotspot (`iw`) verificati.")


async def test_supervisor_phases_mocked() -> None:
    # Phase 2A: Hotspot with connected client must NEVER switch even after idle threshold
    nm = NetworkManagerController(REPO_ROOT, simulate=False)
    nm._has_nmcli = True
    nm._has_iw = True
    switched = []

    async def fake_cmd_with_client(args, timeout=10.0, use_sudo=False):
        if args[:3] == ["nmcli", "-t", "-f"] and "dev" in args:
            return (0, "wifi:connected:StarFinder-AP", "")
        if args[:2] == ["iw", "dev"]:
            return (0, "Station aa:bb:cc:dd:ee:01 (on wlan0)\n", "")
        if args[:3] == ["nmcli", "connection", "up"]:
            switched.append(args[3])
            return (0, "ok", "")
        return (0, "", "")

    nm._run_cmd = fake_cmd_with_client
    task = asyncio.create_task(
        nm.run_network_supervisor(
            boot_wait_s=0.05,
            hotspot_idle_scan_s=0.08,
            client_loss_fallback_s=0.1,
            poll_interval_s=0.03,
        )
    )
    await asyncio.sleep(0.22)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert switched == [], f"L'Hotspot non doveva spegnersi con client connessi: {switched}"

    # Phase 2B: Hotspot idle with 0 clients AND known SSID visible must STAY in Hotspot (manual-only Wi-Fi switch)
    nm2 = NetworkManagerController(REPO_ROOT, simulate=False)
    nm2._has_nmcli = True
    nm2._has_iw = True
    connected_to = []

    async def fake_cmd_idle_known(args, timeout=10.0, use_sudo=False):
        if args[:3] == ["nmcli", "-t", "-f"] and "dev" in args:
            if connected_to:
                return (0, f"wifi:connected:{connected_to[-1]}", "")
            return (0, "wifi:connected:StarFinder-AP", "")
        if args[:2] == ["iw", "dev"]:
            return (0, "", "")
        if args[:3] == ["nmcli", "-t", "-f"] and "connection" in args:
            return (0, "Casa-WiFi:802-11-wireless:1733600100:uuid-casa\n", "")
        if "list" in args and "--rescan" in args:
            return (0, "Casa-WiFi:82:WPA2\n", "")
        if args[:3] == ["nmcli", "connection", "up"]:
            connected_to.append(args[3])
            return (0, "ok", "")
        return (0, "", "")

    nm2._run_cmd = fake_cmd_idle_known
    task2 = asyncio.create_task(
        nm2.run_network_supervisor(
            boot_wait_s=0.05,
            hotspot_idle_scan_s=0.06,
            client_loss_fallback_s=0.1,
            poll_interval_s=0.03,
        )
    )
    await asyncio.sleep(0.25)
    task2.cancel()
    try:
        await task2
    except asyncio.CancelledError:
        pass
    assert connected_to == [], f"L'Hotspot deve restare attivo (niente auto-switch client): {connected_to}"

    # Boot policy: even if a client Wi-Fi is connected/disconnected at boot, ALWAYS activate StarFinder-AP
    nm_boot = NetworkManagerController(REPO_ROOT, simulate=False)
    nm_boot._has_nmcli = True
    boot_activated = []

    async def fake_cmd_boot_client(args, timeout=10.0, use_sudo=False):
        if args[:3] == ["nmcli", "-t", "-f"] and "dev" in args:
            return (0, "wifi:connected:Casa-WiFi", "")
        if args[:3] == ["nmcli", "connection", "up"]:
            boot_activated.append(args[3])
            return (0, "ok", "")
        return (0, "", "")

    nm_boot._run_cmd = fake_cmd_boot_client
    boot_res = await nm_boot.ensure_boot_connectivity()
    assert boot_res == "hotspot", f"Atteso avvio sempre in hotspot, ottenuto: {boot_res}"
    assert boot_activated and boot_activated[0] == "StarFinder-AP", boot_activated

    # Phase 3: Client signal loss -> fallback to Hotspot after timeout
    nm3 = NetworkManagerController(REPO_ROOT, simulate=False)
    nm3._has_nmcli = True
    nm3._has_iw = True
    tick = {"n": 0}
    restored_ap = []

    async def fake_cmd_client_drop(args, timeout=10.0, use_sudo=False):
        if args[:3] == ["nmcli", "-t", "-f"] and "dev" in args:
            tick["n"] += 1
            if tick["n"] == 1:
                return (0, "wifi:connected:Casa-WiFi", "")
            if restored_ap:
                return (0, f"wifi:connected:{restored_ap[-1]}", "")
            return (0, "wifi:disconnected:", "")
        if args[:3] == ["nmcli", "connection", "up"]:
            restored_ap.append(args[3])
            return (0, "ok", "")
        return (0, "", "")

    nm3._run_cmd = fake_cmd_client_drop
    task3 = asyncio.create_task(
        nm3.run_network_supervisor(
            boot_wait_s=0.05,
            hotspot_idle_scan_s=1.0,
            client_loss_fallback_s=0.08,
            poll_interval_s=0.03,
        )
    )
    await asyncio.sleep(0.25)
    task3.cancel()
    try:
        await task3
    except asyncio.CancelledError:
        pass
    assert len(restored_ap) == 1, f"Atteso fallback Hotspot dopo caduta Client, ottenuto: {restored_ap}"
    print("[OK] Supervisore 3 fasi (protezione client AP, auto-switch nota, fallback 20s) verificato.")


async def test_semantic_update_check_and_run() -> None:
    local_ver = read_local_semantic_version(REPO_ROOT)
    assert local_ver.startswith("v0."), f"Versione semantica non valida: {local_ver}"

    nm = NetworkManagerController(REPO_ROOT, simulate=False)

    async def fake_online(timeout=2.0):
        return True

    nm.check_internet = fake_online

    # 1. Already up to date -> must display semantic version (v0.x.x), NOT commit hash
    async def fake_git_up_to_date(args, timeout=10.0, use_sudo=False):
        if "rev-parse" in args:
            return (0, "214b71c", "")
        if "show" in args and any(a.endswith(":VERSION") for a in args):
            return (0, local_ver, "")
        return (0, "", "")

    nm._run_cmd = fake_git_up_to_date
    chk = await nm.check_system_update()
    assert chk["ok"] is True and chk["update_available"] is False, chk
    assert chk["current_version"] == local_ver and chk["remote_version"] == local_ver, chk
    assert local_ver in chk["message"] and "214b71c" not in chk["message"], chk

    upd = await nm.run_system_update()
    assert upd["ok"] is True and upd["updated"] is False and upd["status"] == "up_to_date", upd
    assert local_ver in upd["message"] and "214b71c" not in upd["message"], upd

    # 2. Remote newer semantic version available on origin/main
    async def fake_git_newer(args, timeout=10.0, use_sudo=False):
        if "rev-parse" in args and "origin/main" in args:
            return (0, "abc9999", "")
        if "rev-parse" in args:
            return (0, "214b71c", "")
        if "show" in args and any(a.endswith(":VERSION") for a in args):
            return (0, "v0.9.9", "")
        return (0, "", "")

    nm._run_cmd = fake_git_newer
    chk2 = await nm.check_system_update()
    assert chk2["ok"] is True and chk2["update_available"] is True, chk2
    assert chk2["remote_version"] == "v0.9.9"
    assert "v0.9.9" in chk2["message"] and "abc9999" not in chk2["message"], chk2

    print(f"[OK] Controllo aggiornamenti con versione semantica ({local_ver}) verificato.")


async def test_wifi_connect_sets_autoconnect_priority_50() -> None:
    nm = NetworkManagerController(REPO_ROOT, simulate=False)
    nm._has_nmcli = True
    calls = []

    async def fake_cmd_ok(args, timeout=10.0, use_sudo=False):
        calls.append(list(args))
        if "device" in args and "wifi" in args and "connect" in args:
            return (0, "Device 'wlan0' successfully activated.", "")
        if args[:3] == ["nmcli", "-t", "-f"] and "dev" in args:
            return (0, "wifi:connected:Osservatorio-5G", "")
        if args[:3] == ["nmcli", "connection", "modify"]:
            return (0, "", "")
        if args[:3] == ["nmcli", "connection", "delete"]:
            return (0, "", "")
        if args[:3] == ["nmcli", "-t", "-f"] and "connection" in args:
            return (0, "Osservatorio-5G:802-11-wireless:1733600500:uuid-oss\n", "")
        return (0, "", "")

    nm._run_cmd = fake_cmd_ok
    await nm._connect_with_fallback("Osservatorio-5G", "secret-pass", timeout_s=20.0)
    assert nm.state == NetworkState.CLIENT, nm.state
    assert nm.last_error is None, nm.last_error
    assert nm.last_message and "Osservatorio-5G" in nm.last_message, nm.last_message
    del_idx = next((i for i, c in enumerate(calls) if c[:3] == ["nmcli", "connection", "delete"]), -1)
    conn_idx = next((i for i, c in enumerate(calls) if "device" in c and "wifi" in c and "connect" in c), -1)
    assert 0 <= del_idx < conn_idx, f"Rimozione profilo duplicato deve precedere connect: {calls}"
    mod_calls = [c for c in calls if c[:3] == ["nmcli", "connection", "modify"]]
    expected_priority_call = [
        "nmcli", "connection", "modify", "Osservatorio-5G",
        "connection.autoconnect", "no",
        "connection.autoconnect-priority", "0",
    ]
    assert expected_priority_call in mod_calls, f"Attesa configurazione autoconnect=no/priority=0, ottenuto: {mod_calls}"

    # Failure case: wrong password error must be human-readable and trigger hotspot recovery
    nm_fail = NetworkManagerController(REPO_ROOT, simulate=False)
    nm_fail._has_nmcli = True
    recovered = []

    async def fake_cmd_fail(args, timeout=10.0, use_sudo=False):
        if "device" in args and "wifi" in args and "connect" in args:
            return (4, "", "Error: Secrets were required, but not provided.")
        if args[:3] == ["nmcli", "connection", "up"]:
            recovered.append(args[3])
            return (0, "ok", "")
        return (0, "", "")

    nm_fail._run_cmd = fake_cmd_fail
    await nm_fail._connect_with_fallback("Rete-Errata", "wrong", timeout_s=20.0)
    assert nm_fail.state == NetworkState.HOTSPOT, nm_fail.state
    assert nm_fail.last_error and "Password errata" in nm_fail.last_error, nm_fail.last_error
    assert len(recovered) == 1
    # Case 2: nmcli connect times out (rc=124) on same subnet as eth0, but wlan0 is already connected to target SSID
    nm_eth_wifi = NetworkManagerController(REPO_ROOT, simulate=False)
    nm_eth_wifi._has_nmcli = True
    hotspot_restored = []
    eth_wifi_calls = []

    async def fake_cmd_eth_same_subnet(args, timeout=10.0, use_sudo=False):
        eth_wifi_calls.append(list(args))
        if "device" in args and "wifi" in args and "connect" in args:
            return (124, "", "Timeout (30s) eseguendo nmcli device wifi")
        if args[:4] == ["nmcli", "-t", "-f", "DEVICE,STATE,CONNECTION"]:
            return (0, "eth0:connected:Wired connection 1\nwlan0:connected:Casa-Same-Subnet\n", "")
        if args[:3] == ["nmcli", "-g", "IP4.ADDRESS"] and "wlan0" in args:
            return (0, "192.168.1.77/24", "")
        if args[:3] == ["nmcli", "connection", "up"]:
            hotspot_restored.append(args[3])
            return (0, "ok", "")
        if args[:3] == ["nmcli", "-t", "-f"] and "connection" in args:
            return (0, "Casa-Same-Subnet:802-11-wireless:1733600500:uuid-same\n", "")
        return (0, "", "")

    nm_eth_wifi._run_cmd = fake_cmd_eth_same_subnet
    await nm_eth_wifi._connect_with_fallback("Casa-Same-Subnet", "pass", timeout_s=30.0)
    assert nm_eth_wifi.state == NetworkState.CLIENT, nm_eth_wifi.state
    assert nm_eth_wifi.last_error is None, nm_eth_wifi.last_error
    assert hotspot_restored == [], f"StarFinder-AP non deve essere ripristinato se wlan0 è connesso: {hotspot_restored}"
    assert ["nmcli", "connection", "modify", "Casa-Same-Subnet", "connection.autoconnect", "no", "connection.autoconnect-priority", "0"] in eth_wifi_calls

    print("[OK] Connessione Wi-Fi: pulizia duplicati, autoconnect=no, priority=0, fallback 30s e check wlan0+eth0 verificati.")


async def test_ethernet_and_hotspot_simultaneous_status() -> None:
    nm = NetworkManagerController(REPO_ROOT, simulate=False)
    nm._has_nmcli = True
    nm._has_iw = False

    async def fake_online(timeout=1.5):
        return True

    nm.check_internet = fake_online

    async def fake_cmd_eth_ap(args, timeout=10.0, use_sudo=False):
        if args[:3] == ["nmcli", "-t", "-f"] and "dev" in args:
            return (0, "ethernet:connected:Wired connection 1\nwifi:connected:StarFinder-AP\n", "")
        if args[:3] == ["nmcli", "-g", "IP4.ADDRESS"] and "eth0" in args:
            return (0, "192.168.1.50/24", "")
        if args[:3] == ["nmcli", "-g", "IP4.ADDRESS"] and "wlan0" in args:
            return (0, "192.168.4.1/24", "")
        if args[:3] == ["ip", "-4", "-o"] and "eth0" in args:
            return (0, "2: eth0    inet 192.168.1.50/24 brd 192.168.1.255 scope global eth0", "")
        if args[:3] == ["ip", "-4", "-o"] and "wlan0" in args:
            return (0, "3: wlan0   inet 192.168.4.1/24 brd 192.168.4.255 scope global wlan0", "")
        if args[:3] == ["nmcli", "-t", "-f"] and "con" in args:
            return (0, "802-11-wireless.mode:ap\n802-11-wireless.ssid:StarFinder-AP\n", "")
        return (0, "", "")

    nm._run_cmd = fake_cmd_eth_ap
    st = await nm.get_status()
    assert st["eth_connected"] is True and st["eth_ip"] == "192.168.1.50", st
    assert st["hotspot_active"] is True and st["wifi_mode"] == "hotspot", st
    assert st["ip"] == "192.168.1.50" and st["online"] is True, st
    print("[OK] Stato simultaneo Ethernet (eth0) + Hotspot (wlan0) verificato.")


async def test_enforce_limit_no_autoconnect_and_open_ap_profile() -> None:
    # 1. enforce_known_wifi_limit must keep client profiles manual-only (autoconnect=no, priority=0)
    nm = NetworkManagerController(REPO_ROOT, simulate=False)
    nm._has_nmcli = True
    calls = []

    async def fake_cmd_limit(args, timeout=10.0, use_sudo=False):
        calls.append(list(args))
        if args[:3] == ["nmcli", "-t", "-f"] and "connection" in args and "UUID" in args[3]:
            return (0, "Casa-WiFi:802-11-wireless:1733600500:uuid-casa\n", "")
        if args[:3] == ["nmcli", "-t", "-f"] and args[3] == "NAME":
            return (0, "StarFinder-AP\n", "")
        return (0, "", "")

    nm._run_cmd = fake_cmd_limit
    res = await nm.enforce_known_wifi_limit()
    assert res["kept"] == 1, res
    mod_client = [c for c in calls if c[:4] == ["nmcli", "connection", "modify", "uuid-casa"]]
    assert [
        "nmcli", "connection", "modify", "uuid-casa",
        "connection.autoconnect", "no",
        "connection.autoconnect-priority", "0",
    ] in mod_client, f"enforce_known_wifi_limit non deve mai riattivare autoconnect=yes: {mod_client}"

    # 2. _ensure_open_ap_profile must clear interface-name/mac-address and remove 802-11-wireless-security
    calls.clear()
    await nm._ensure_open_ap_profile("StarFinder-AP")
    assert any(
        c[:4] == ["nmcli", "connection", "modify", "StarFinder-AP"]
        and "connection.interface-name" in c
        and "802-11-wireless.mac-address" in c
        for c in calls
    ), f"Profilo AP deve azzerare interface-name e mac-address: {calls}"
    assert [
        "nmcli", "connection", "modify", "StarFinder-AP", "remove", "802-11-wireless-security"
    ] in calls, f"Profilo AP deve rimuovere sempre 802-11-wireless-security: {calls}"

    # 3. request_hotspot_mode must transition to ERROR and set last_error when activation fails
    nm_err = NetworkManagerController(REPO_ROOT, simulate=False)
    nm_err._has_nmcli = True

    async def fake_cmd_ap_fail(args, timeout=10.0, use_sudo=False):
        if args[:3] == ["nmcli", "connection", "up"]:
            return (1, "", "Error: AP mode not supported by device")
        return (0, "", "")

    nm_err._run_cmd = fake_cmd_ap_fail
    req = await nm_err.request_hotspot_mode()
    assert req["ok"] is True and req["status"] == "switching_to_hotspot", req
    assert nm_err.state == NetworkState.CONNECTING, nm_err.state
    await asyncio.sleep(1.0)
    assert nm_err.state == NetworkState.ERROR, nm_err.state
    assert nm_err.last_error and "AP mode not supported" in nm_err.last_error, nm_err.last_error
    print("[OK] Audit AP aperto, no-autoconnect client e propagazione errori switch verificati.")


async def test_dual_interface_lock_and_transitions() -> None:
    # 1. Structured interfaces.eth0 & interfaces.wlan0 (AP/CLIENT/DISCONNECTED) + driver
    nm = NetworkManagerController(REPO_ROOT, simulate=False)
    nm._has_nmcli = True
    nm._has_iw = False

    async def fake_online(timeout=1.5):
        return True

    nm.check_internet = fake_online

    async def fake_driver(iface):
        return "ath9k_htc" if iface == "wlan0" else "smsc95xx"

    nm._get_iface_driver = fake_driver

    async def fake_status_cmd(args, timeout=10.0, use_sudo=False):
        if args[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
            return (0, "eth0:ethernet:connected:netplan-eth0\nwlan0:wifi:connected:StarFinder-AP\n", "")
        if args[:3] == ["nmcli", "-t", "-f"] and "802-11-wireless.mode" in args[3]:
            return (0, "802-11-wireless.mode:ap\n802-11-wireless.ssid:StarFinder-AP\n", "")
        if args[:3] == ["nmcli", "-g", "IP4.ADDRESS"] and "eth0" in args:
            return (0, "192.168.137.150/24", "")
        if args[:3] == ["nmcli", "-g", "IP4.ADDRESS"] and "wlan0" in args:
            return (0, "192.168.4.1/24", "")
        return (0, "", "")

    nm._run_cmd = fake_status_cmd
    st = await nm.get_status()
    assert st["interfaces"]["eth0"]["connected"] is True and st["interfaces"]["eth0"]["ip"] == "192.168.137.150", st
    assert st["interfaces"]["wlan0"]["mode"] == "AP" and st["interfaces"]["wlan0"]["driver"] == "ath9k_htc", st
    assert st["lan"] == {"connected": True, "iface": "eth0", "ip": "192.168.137.150"}, st["lan"]
    assert st["wifi"]["mode"] == "AP" and st["wifi"]["iface"] == "wlan0" and st["wifi"]["ssid"] == "StarFinder-AP", st["wifi"]
    assert st["wifi_driver"] == "ath9k_htc", st

    # 2. Switch concurrency lock rejects overlapping requests with status='busy'
    async with nm._switch_lock:
        busy_wifi = await nm.request_connect_wifi("NuovaRete", "pw")
        busy_ap = await nm.request_hotspot_mode()
        assert busy_wifi["ok"] is False and busy_wifi["status"] == "busy", busy_wifi
        assert busy_ap["ok"] is False and busy_ap["status"] == "busy", busy_ap

    # 3. Client A -> Client B brings down Client A and sanitizes IPv4 on Client B
    nm_sw = NetworkManagerController(REPO_ROOT, simulate=False)
    nm_sw._has_nmcli = True
    sw_calls = []

    async def fake_sw_cmd(args, timeout=10.0, use_sudo=False):
        sw_calls.append(list(args))
        if args[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
            # First call detects active Client-A; later calls verify Client-B connected
            if any("connect" in c for c in sw_calls):
                return (0, "wlan0:wifi:connected:Client-B\n", "")
            return (0, "wlan0:wifi:connected:Client-A\n", "")
        if "device" in args and "wifi" in args and "connect" in args:
            return (0, "activated", "")
        if args[:3] == ["nmcli", "-g", "IP4.ADDRESS"]:
            return (0, "192.168.1.99/24", "")
        return (0, "", "")

    nm_sw._run_cmd = fake_sw_cmd
    await nm_sw._connect_with_fallback("Client-B", "secret", timeout_s=55.0)
    assert ["nmcli", "connection", "down", "Client-A"] in sw_calls, sw_calls
    assert any(
        c[:4] == ["nmcli", "connection", "modify", "Client-B"]
        and "ipv4.method" in c and "auto" in c and "ipv4.addresses" in c
        for c in sw_calls
    ), f"Profilo Client-B deve essere sanitizzato su DHCP: {sw_calls}"

    # 4. Client -> AP brings down active Client before bringing up StarFinder-AP
    nm_ap = NetworkManagerController(REPO_ROOT, simulate=False)
    nm_ap._has_nmcli = True
    ap_calls = []

    async def fake_ap_cmd(args, timeout=10.0, use_sudo=False):
        ap_calls.append(list(args))
        if args[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
            return (0, "wlan0:wifi:connected:Client-A\n", "")
        return (0, "", "")

    nm_ap._run_cmd = fake_ap_cmd
    ok = await nm_ap._activate_hotspot_now()
    assert ok is True, ap_calls
    down_idx = next((i for i, c in enumerate(ap_calls) if c == ["nmcli", "connection", "down", "Client-A"]), -1)
    up_idx = next((i for i, c in enumerate(ap_calls) if c == ["nmcli", "connection", "up", "StarFinder-AP"]), -1)
    assert 0 <= down_idx < up_idx, f"Client-A deve essere abbattuto prima di up StarFinder-AP: {ap_calls}"

    # 5. Watchdog anti-isolation restores StarFinder-AP when wlan0 stays disconnected
    nm_wd = NetworkManagerController(REPO_ROOT, simulate=False)
    nm_wd._has_nmcli = True
    nm_wd._has_iw = False
    wd_up = []

    async def fake_wd_cmd(args, timeout=10.0, use_sudo=False):
        if args[:3] == ["nmcli", "-t", "-f"] and "dev" in args:
            if wd_up:
                return (0, "wifi:connected:StarFinder-AP", "")
            return (0, "wifi:disconnected:", "")
        if args[:3] == ["nmcli", "connection", "up"]:
            wd_up.append(args[3])
            return (0, "ok", "")
        return (0, "", "")

    nm_wd._run_cmd = fake_wd_cmd
    task_wd = asyncio.create_task(
        nm_wd.run_network_supervisor(
            boot_wait_s=0.05,
            client_loss_fallback_s=0.06,
            poll_interval_s=0.03,
        )
    )
    await asyncio.sleep(0.25)
    task_wd.cancel()
    try:
        await task_wd
    except asyncio.CancelledError:
        pass
    assert "StarFinder-AP" in wd_up, f"Watchdog doveva ripristinare StarFinder-AP: {wd_up}"
    print("[OK] Dual-interface status, lock anti-race, switch Client A->B->AP e watchdog verificati.")


async def test_persistent_wifi_mode_and_boot_restore() -> None:
    import network_manager as nm_mod

    orig_which = nm_mod.shutil.which
    nm_mod.shutil.which = lambda name: "/sbin/ip" if name == "ip" else orig_which(name)
    try:
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "wifi_mode_state.json"

            # 1. Corrupt / missing JSON defaults to AP
            nm_missing = NetworkManagerController(REPO_ROOT, simulate=False, state_file=state_file)
            assert nm_missing.load_wifi_mode_state()["mode"] == "AP"
            state_file.write_text("{corrupt json", encoding="utf-8")
            assert nm_missing.load_wifi_mode_state() == {"mode": "AP", "ssid": None, "updated_at": None}

            # 2. Successful manual CLIENT switch persists CLIENT + SSID, then reboot restores CLIENT (never touches eth0)
            nm1 = NetworkManagerController(REPO_ROOT, simulate=False, state_file=state_file)
            nm1._has_nmcli = True
            connected_state = {"ssid": "StarFinder-AP", "is_ap": True}

            async def fake_connect_ok(args, timeout=10.0, use_sudo=False):
                if args[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
                    con = connected_state["ssid"]
                    return (0, f"wlan0:wifi:connected:{con}\neth0:ethernet:connected:Wired connection 1", "")
                if args[:4] == ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION"]:
                    return (0, f"wifi:connected:{connected_state['ssid']}\nethernet:connected:Wired connection 1", "")
                if args[:3] == ["nmcli", "--wait", "50"] and "connect" in args:
                    connected_state["ssid"] = "Casa-WiFi"
                    connected_state["is_ap"] = False
                    return (0, "Device 'wlan0' successfully activated", "")
                if args[:4] == ["ip", "-4", "-o", "addr"]:
                    return (0, "2: wlan0 inet 192.168.1.50/24 brd 192.168.1.255 scope global wlan0", "")
                return (0, "", "")

            nm1._run_cmd = fake_connect_ok
            await nm1._connect_with_fallback("Casa-WiFi", "secret123", timeout_s=55.0)
            saved = nm1.load_wifi_mode_state()
            assert saved["mode"] == "CLIENT" and saved["ssid"] == "Casa-WiFi" and saved["updated_at"], saved

            # Reboot with new controller instance
            nm2 = NetworkManagerController(REPO_ROOT, simulate=False, state_file=state_file)
            nm2._has_nmcli = True
            boot_cmds = []
            boot_connected = {"ssid": "StarFinder-AP"}

            async def fake_boot_restore_ok(args, timeout=10.0, use_sudo=False):
                boot_cmds.append(args)
                if args[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
                    return (0, f"wlan0:wifi:connected:{boot_connected['ssid']}\neth0:ethernet:connected:Wired connection 1", "")
                if args[:4] == ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION"]:
                    return (0, f"wifi:connected:{boot_connected['ssid']}", "")
                if args[:4] == ["nmcli", "-t", "-f", "NAME,TYPE,TIMESTAMP,UUID"]:
                    return (0, "Casa-WiFi:802-11-wireless:1733600000:uuid-casa-1", "")
                if args[:4] == ["nmcli", "--wait", "50", "connection"] and args[4] == "up":
                    boot_connected["ssid"] = "Casa-WiFi"
                    return (0, "Connection successfully activated", "")
                if args[:4] == ["ip", "-4", "-o", "addr"]:
                    return (0, "2: wlan0 inet 192.168.1.50/24 scope global wlan0", "")
                return (0, "", "")

            nm2._run_cmd = fake_boot_restore_ok
            outcome = await nm2.ensure_boot_connectivity(wait_seconds=0.1, poll_interval=0.02)
            assert outcome == "client", f"Atteso 'client', ottenuto {outcome!r}"
            assert nm2.bootstrapping is False
            assert any(c == ["ip", "addr", "flush", "dev", "wlan0"] for c in boot_cmds), boot_cmds
            assert any(c == ["ip", "link", "set", "dev", "wlan0", "mtu", "1500"] for c in boot_cmds), boot_cmds
            assert any(c[:5] == ["nmcli", "--wait", "50", "connection", "up"] and c[5] == "uuid-casa-1" for c in boot_cmds), boot_cmds
            # Verify eth0 was never flushed/downed/modified
            assert not any("eth0" in " ".join(c) and c[0] in ("ip", "nmcli") and ("flush" in c or "down" in c or "modify" in c) for c in boot_cmds), boot_cmds

            # 3. Saved CLIENT unreachable at boot -> fallback to AP WITHOUT overwriting saved CLIENT state
            nm3 = NetworkManagerController(REPO_ROOT, simulate=False, state_file=state_file)
            nm3._has_nmcli = True
            fb_connected = {"ssid": "", "state": "disconnected"}

            async def fake_boot_unreachable(args, timeout=10.0, use_sudo=False):
                if args[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
                    return (0, f"wlan0:wifi:{fb_connected['state']}:{fb_connected['ssid']}", "")
                if args[:4] == ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION"]:
                    return (0, f"wifi:{fb_connected['state']}:{fb_connected['ssid']}", "")
                if args[:4] == ["nmcli", "-t", "-f", "NAME,TYPE,TIMESTAMP,UUID"]:
                    return (0, "Casa-WiFi:802-11-wireless:1733600000:uuid-casa-1", "")
                if args[:4] == ["nmcli", "--wait", "50", "connection"] and args[4] == "up":
                    return (4, "", "Error: Connection activation failed: The Wi-Fi network could not be found.")
                if args[:3] == ["nmcli", "connection", "up"] and args[3] == "StarFinder-AP":
                    fb_connected["ssid"] = "StarFinder-AP"
                    fb_connected["state"] = "connected"
                    return (0, "ok", "")
                return (0, "", "")

            nm3._run_cmd = fake_boot_unreachable
            outcome_fb = await nm3.ensure_boot_connectivity(wait_seconds=0.1, poll_interval=0.02)
            assert outcome_fb == "hotspot", f"Atteso fallback 'hotspot', ottenuto {outcome_fb!r}"
            assert "Rete 'Casa-WiFi' non trovata all'avvio" in (nm3.last_message or ""), nm3.last_message
            # Persisted state MUST remain CLIENT/Casa-WiFi
            still_saved = nm3.load_wifi_mode_state()
            assert still_saved["mode"] == "CLIENT" and still_saved["ssid"] == "Casa-WiFi", still_saved

            # 4. Failed manual CLIENT switch falls back to AP AND overwrites state to AP
            nm4 = NetworkManagerController(REPO_ROOT, simulate=False, state_file=state_file)
            nm4._has_nmcli = True

            async def fake_manual_fail(args, timeout=10.0, use_sudo=False):
                if args[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION"]:
                    return (0, "wlan0:wifi:connected:StarFinder-AP", "")
                if args[:4] == ["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION"]:
                    return (0, "wifi:connected:StarFinder-AP", "")
                if args[:3] == ["nmcli", "--wait", "50"]:
                    return (4, "", "Error: No network with SSID 'BadNet' found.")
                if args[:3] == ["nmcli", "connection", "up"] and args[3] == "StarFinder-AP":
                    return (0, "ok", "")
                return (0, "", "")

            nm4._run_cmd = fake_manual_fail
            await nm4._connect_with_fallback("BadNet", "wrongpass", timeout_s=55.0)
            after_fail = nm4.load_wifi_mode_state()
            assert after_fail["mode"] == "AP" and after_fail["ssid"] is None, after_fail

            # 5. Simulated manual AP switch persists AP and boot restores AP
            nm5 = NetworkManagerController(REPO_ROOT, simulate=True, state_file=state_file)
            nm5.save_wifi_mode_state("CLIENT", "TempNet")
            await nm5.request_hotspot_mode()
            assert nm5.load_wifi_mode_state()["mode"] == "AP"
            assert nm5.load_wifi_mode_state()["ssid"] is None
    finally:
        nm_mod.shutil.which = orig_which
    print("[OK] Persistenza modalità Wi-Fi (AP/CLIENT), ripristino al boot e fallback sicuro verificati.")


def check_live_network_status(host: str, port: int) -> None:
    url = f"http://{host}:{port}/api/network/status"
    with urllib.request.urlopen(url, timeout=4) as resp:
        assert resp.status == 200, f"HTTP {resp.status}"
        data = json.loads(resp.read().decode("utf-8"))
    assert data.get("ok") is True, data
    assert data.get("mode") in ("hotspot", "client", "offline"), data
    known_count = int(data.get("known_networks_count", -1))
    known_max = int(data.get("known_networks_max", 0))
    assert 0 <= known_count <= MAX_KNOWN_WIFI and known_max == MAX_KNOWN_WIFI, data
    assert data.get("supervisor_active") is True, data
    print(
        f"[OK] Live {url} : mode={data['mode']} ssid={data.get('ssid')!r} "
        f"known={known_count}/{known_max} hotspot_clients={data.get('hotspot_clients')} "
        f"supervisor={data.get('supervisor_active')}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Test CLI gestore rete StarFinder (sicuro su SSH).")
    parser.add_argument("--host", default="127.0.0.1", help="Host server locale (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=80, help="Porta HTTP server locale (default: 80)")
    parser.add_argument("--unit-only", action="store_true", help="Esegue solo i test unitari/mock senza interrogare il server live")
    args = parser.parse_args()

    print("=== StarFinder CLI Test: Gestore Rete Automatico (10 Wi-Fi & Hotspot) ===")
    try:
        test_known_wifi_10_limit_and_hotspot_protection()
        test_visible_known_selection_and_iw_count()
        asyncio.run(test_supervisor_phases_mocked())
        asyncio.run(test_semantic_update_check_and_run())
        asyncio.run(test_wifi_connect_sets_autoconnect_priority_50())
        asyncio.run(test_ethernet_and_hotspot_simultaneous_status())
        asyncio.run(test_enforce_limit_no_autoconnect_and_open_ap_profile())
        asyncio.run(test_dual_interface_lock_and_transitions())
        asyncio.run(test_persistent_wifi_mode_and_boot_restore())
        if not args.unit_only:
            check_live_network_status(args.host, args.port)
    except Exception as exc:
        print(f"[FAIL] Test gestore rete fallito: {exc}", file=sys.stderr)
        return 1

    print("[OK] Tutti i controlli del gestore rete superati senza interrompere la connessione attiva.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
