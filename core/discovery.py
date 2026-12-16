"""Tarmoqdagi Android qurilmalarni (ayniqsa Android TV) avtomatik topish va ularga ulanish.

Ikki usul:
  1. mDNS — `adb mdns services`: Android 11+ «Simsiz nosozliklarni tuzatish» (_adb-tls-connect._tcp)
     va tarmoq ADB'si (_adb._tcp) e'lonlari.
  2. Port tekshiruvi — kompyuter turgan mahalliy tarmoqda (/24) 5555-port ochiq qurilmalar.
     Ochiq portga ADB «CNXN» paketi yuboriladi va javob haqiqatan ADB ekani tekshiriladi —
     boshqa xizmatlarga `adb connect` qilinmaydi. Bu tekshiruv qurilmada ruxsat oynasini chiqarmaydi
     (oyna faqat `adb connect` kalit yuborganda chiqadi).

Faqat xususiy (192.168.x, 10.x, 172.16–31.x) tarmoq va faqat standart yo'nalish (default route)
interfeysi tekshiriladi; docker/VPN kabi virtual tarmoqlar va katta tarmoqlar to'liq skanerlanmaydi.
Qt'ga bog'liq emas — alohida test qilinadi.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import struct
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .adb_manager import AdbError, AdbManager

ADB_PORT = 5555
RETRY_AFTER = 300.0          # bir manzilga avtomatik qayta urinish oralig'i (soniya)

# ADB protokoli (system/core/adb/protocol.txt)
A_CNXN = 0x4E584E43
A_AUTH = 0x48545541
A_STLS = 0x534C5453
A_VERSION = 0x01000001
MAX_PAYLOAD = 1024 * 1024

VIRTUAL_IFACES = ("lo", "docker", "br-", "veth", "virbr", "vboxnet", "vmnet", "tun", "tap", "wg",
                  "zt", "tailscale", "ppp")
CONNECT_SERVICES = ("_adb-tls-connect._tcp", "_adb._tcp")


# ---------------------------------------------------------------- ADB paket tekshiruvi
def adb_packet(command: int, arg0: int, arg1: int, payload: bytes) -> bytes:
    checksum = sum(payload) & 0xFFFFFFFF
    return struct.pack("<6I", command, arg0, arg1, len(payload), checksum, command ^ 0xFFFFFFFF) + payload


CNXN_PROBE = adb_packet(A_CNXN, A_VERSION, MAX_PAYLOAD, b"host::\0")


def is_adb_reply(data: bytes) -> bool:
    """Qurilma javobining birinchi 24 bayti ADB sarlavhasimi (CNXN / AUTH / STLS)."""
    if len(data) < 24:
        return False
    command, *_rest, magic = struct.unpack("<6I", data[:24])
    return command in (A_CNXN, A_AUTH, A_STLS) and magic == command ^ 0xFFFFFFFF


def probe_adb(host: str, port: int = ADB_PORT, timeout: float = 0.4, reply_timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(reply_timeout)
            s.sendall(CNXN_PROBE)
            data = b""
            while len(data) < 24:
                chunk = s.recv(24 - len(data))
                if not chunk:
                    break
                data += chunk
            return is_adb_reply(data)
    except OSError:
        return False


# ---------------------------------------------------------------- mahalliy tarmoq
def parse_ip_addr(output: str) -> list[tuple[str, ipaddress.IPv4Interface]]:
    """`ip -4 -o addr show` -> [(interfeys, 192.168.1.16/24), ...]"""
    result = []
    for line in output.splitlines():
        m = re.match(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+/\d+)", line)
        if m:
            result.append((m.group(1).split("@")[0], ipaddress.IPv4Interface(m.group(2))))
    return result


def parse_default_ifaces(output: str) -> set[str]:
    """`ip -4 route show default` -> {"wlan0", ...}"""
    return set(re.findall(r"\bdev\s+(\S+)", output))


def pick_networks(addrs: list[tuple[str, ipaddress.IPv4Interface]],
                  default_ifaces: set[str]) -> list[ipaddress.IPv4Interface]:
    usable = [(name, itf) for name, itf in addrs
              if itf.ip.is_private and not itf.ip.is_loopback and not itf.ip.is_link_local]
    if default_ifaces:
        chosen = [itf for name, itf in usable if name in default_ifaces]
        if chosen:
            return chosen
    return [itf for name, itf in usable if not name.startswith(VIRTUAL_IFACES)]


def hosts_to_scan(itf: ipaddress.IPv4Interface) -> list[str]:
    """Tarmoqdagi manzillar (o'zimizdan tashqari). /24 dan katta tarmoqda faqat o'z /24 qismimiz."""
    net = itf.network
    if net.prefixlen < 24:
        net = ipaddress.ip_network(f"{itf.ip}/24", strict=False)
    return [str(h) for h in net.hosts() if h != itf.ip]


def local_networks() -> list[ipaddress.IPv4Interface]:
    try:
        addrs = subprocess.run(["ip", "-4", "-o", "addr", "show"], capture_output=True, text=True,
                               timeout=5).stdout
        routes = subprocess.run(["ip", "-4", "route", "show", "default"], capture_output=True, text=True,
                                timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return pick_networks(parse_ip_addr(addrs), parse_default_ifaces(routes))


def scan_hosts(hosts: list[str], port: int = ADB_PORT, timeout: float = 0.4, workers: int = 128) -> list[str]:
    if not hosts:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(hosts)), thread_name_prefix="adb-scan") as ex:
        found = list(ex.map(lambda h: probe_adb(h, port, timeout), hosts))
    return [f"{h}:{port}" for h, ok in zip(hosts, found) if ok]


# ---------------------------------------------------------------- mDNS
def parse_mdns_services(output: str) -> list[tuple[str, str, str]]:
    """`adb mdns services` -> [(nom, xizmat, IP:port), ...]"""
    result = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 3 and re.fullmatch(r"\d+\.\d+\.\d+\.\d+:\d{1,5}", parts[2]):
            result.append((parts[0], parts[1].rstrip("."), parts[2]))
    return result


# ---------------------------------------------------------------- umumiy
@dataclass
class DiscoveryResult:
    connected: list[str] = field(default_factory=list)      # yangi ulangan manzillar
    unauthorized: list[str] = field(default_factory=list)   # qurilma ekranida ruxsat kutilmoqda
    failed: dict[str, str] = field(default_factory=dict)
    scanned: int = 0                                         # tekshirilgan manzillar soni
    networks: list[str] = field(default_factory=list)


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


def discover_addresses(adb: AdbManager, known: set[str],
                       networks: Optional[list[ipaddress.IPv4Interface]] = None) -> tuple[list[str], int, list[str]]:
    """Ulanish mumkin bo'lgan manzillar, tekshirilgan manzillar soni, tarmoqlar."""
    addrs: list[str] = []
    try:
        mdns = adb.run("mdns", "services", timeout=6)
    except AdbError:
        mdns = ""
    for name, service, addr in parse_mdns_services(mdns):
        if service in CONNECT_SERVICES and not any(s.startswith(name) for s in known):
            addrs.append(addr)
    nets = local_networks() if networks is None else networks
    hosts = [h for n in nets for h in hosts_to_scan(n)]
    addrs += scan_hosts(hosts)
    return _unique(a for a in addrs if a not in known), len(hosts), [str(n.network) for n in nets]


def find_and_connect(adb: AdbManager, known: set[str], attempted: dict[str, float], force: bool = False,
                     networks: Optional[list[ipaddress.IPv4Interface]] = None,
                     now: Optional[float] = None) -> DiscoveryResult:
    """Tarmoqdan qidiradi va yangi topilganlarga `adb connect` qiladi (bloklovchi — fonda chaqiring).

    attempted — {manzil: oxirgi urinish vaqti}: rad etgan qurilmaga har safar so'rov yuborib
    bezovta qilmaslik uchun avtomatik rejimda RETRY_AFTER soniyadan keyingina qayta uriniladi.
    """
    now = time.monotonic() if now is None else now
    candidates, scanned, nets = discover_addresses(adb, known, networks)
    res = DiscoveryResult(scanned=scanned, networks=nets)
    for addr in candidates:
        if not force and now - attempted.get(addr, -RETRY_AFTER) < RETRY_AFTER:
            continue
        attempted[addr] = now
        try:
            out = adb.run("connect", addr, timeout=12)
        except AdbError as e:
            out = str(e)
        low = out.lower()
        if "authenticate" in low or "unauthorized" in low:
            res.unauthorized.append(addr)
        elif "connected to" in low:              # "connected to" yoki "already connected to"
            res.connected.append(addr)
        else:
            res.failed[addr] = out.strip()
    return res
