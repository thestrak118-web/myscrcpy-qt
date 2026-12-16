"""Tarmoqdagi Android qurilmalarni (ayniqsa Android TV) avtomatik topish va ularga ulanish.

Usullar:
  1. mDNS — Android 11+ «Simsiz nosozliklarni tuzatish» (_adb-tls-connect._tcp, port tasodifiy) va tarmoq
     ADB'si (_adb._tcp) e'lonlari. Ikki manba: `adb mdns services` va o'zimizning mDNS so'rovimiz
     (tv_finder.mdns_browse) — ba'zi kompyuterlarda adb'ning mDNS'i hech narsa qaytarmaydi.
  2. Port tekshiruvi — kompyuter turgan mahalliy tarmoqda (/24) 5555-port ochiq qurilmalar.
  3. Chuqur qidiruv (faqat so'ralganda) — tirik qurilmalarning BARCHA portlari (1–65535). Avval har bir
     qurilmaga 16 ta port bilan «yopiq portga javob beradimi» tekshiriladi: Android yopiq portga darhol RST
     qaytaradi, Windows kompyuterlari esa paketni tashlab yuboradi — ular to'liq skanerlanmaydi
     (aks holda har bir port kutish vaqtini oladi: 13 qurilma 233 s o'rniga ~10–20 s).
Ochiq portga ADB «CNXN» paketi yuboriladi va javob haqiqatan ADB ekani tekshiriladi — boshqa xizmatlarga
`adb connect` qilinmaydi. Bu tekshiruv qurilmada ruxsat oynasini chiqarmaydi (oyna faqat `adb connect`
kalit yuborganda chiqadi). «Simsiz nosozliklarni tuzatish» porti TLS so'raydi (STLS javobi) — kompyuter
qurilma bilan avval juftlanmagan bo'lsa, `adb connect` rad etiladi: natijada «juftlash kerak» deb belgilanadi.

Faqat xususiy (192.168.x, 10.x, 172.16–31.x) tarmoq va faqat standart yo'nalish (default route)
interfeysi tekshiriladi; docker/VPN kabi virtual tarmoqlar va katta tarmoqlar to'liq skanerlanmaydi.
Qt'ga bog'liq emas — alohida test qilinadi.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import struct
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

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

ALL_PORTS = range(1, 65536)
SAMPLE_PORTS = range(1, 17)       # deyarli hech qachon ochiq bo'lmaydigan portlar — «RST qaytaradimi» sinovi
SAMPLE_MIN_REFUSED = 4            # 16 tadan kamida shuncha port darhol rad etilsa — qurilma skanerlanadi
DEEP_CONCURRENCY = 1000
DEEP_TIMEOUT = 0.6


# ---------------------------------------------------------------- ADB paket tekshiruvi
def adb_packet(command: int, arg0: int, arg1: int, payload: bytes) -> bytes:
    checksum = sum(payload) & 0xFFFFFFFF
    return struct.pack("<6I", command, arg0, arg1, len(payload), checksum, command ^ 0xFFFFFFFF) + payload


CNXN_PROBE = adb_packet(A_CNXN, A_VERSION, MAX_PAYLOAD, b"host::\0")


REPLY_KINDS = {A_CNXN: "cnxn", A_AUTH: "auth", A_STLS: "tls"}


def adb_reply_kind(data: bytes) -> Optional[str]:
    """Javobning birinchi 24 bayti ADB sarlavhasi bo'lsa — 'cnxn' / 'auth' / 'tls' (Simsiz nosozliklarni
    tuzatish porti), aks holda None."""
    if len(data) < 24:
        return None
    command, *_rest, magic = struct.unpack("<6I", data[:24])
    if command in REPLY_KINDS and magic == command ^ 0xFFFFFFFF:
        return REPLY_KINDS[command]
    return None


def is_adb_reply(data: bytes) -> bool:
    """Qurilma javobining birinchi 24 bayti ADB sarlavhasimi (CNXN / AUTH / STLS)."""
    return adb_reply_kind(data) is not None


def probe_kind(host: str, port: int = ADB_PORT, timeout: float = 0.4, reply_timeout: float = 1.5) -> Optional[str]:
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
            return adb_reply_kind(data)
    except OSError:
        return None


def probe_adb(host: str, port: int = ADB_PORT, timeout: float = 0.4, reply_timeout: float = 1.5) -> bool:
    return probe_kind(host, port, timeout, reply_timeout) is not None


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


def parse_gateways(output: str) -> set[str]:
    """`ip -4 route show default` -> {"192.168.1.1", ...} — router ADB qurilmasi emas, skanerlanmaydi."""
    return set(re.findall(r"\bvia\s+(\d+\.\d+\.\d+\.\d+)", output))


def parse_neighbors(output: str) -> dict[str, str]:
    """`ip neigh show` -> {IP: MAC} — faqat javob bergan (MAC'i ma'lum) IPv4 qo'shnilar."""
    result = {}
    for line in output.splitlines():
        m = re.match(r"^(\d+\.\d+\.\d+\.\d+)\s.*\blladdr\s+([0-9A-Fa-f:]{17})", line)
        if m and "FAILED" not in line and "INCOMPLETE" not in line:
            result[m.group(1)] = m.group(2).lower()
    return result


def is_random_mac(mac: str) -> bool:
    """«Mahalliy boshqariladigan» (tasodifiy) MAC — Android 10+ va iOS telefonlari shunday manzil ishlatadi."""
    try:
        return bool(int(mac[:2], 16) & 0x02)
    except ValueError:
        return False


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


def _ip_cmd(*args: str) -> str:
    try:
        return subprocess.run(["ip", *args], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def scan_hosts(hosts: list[str], port: int = ADB_PORT, timeout: float = 0.4, workers: int = 128) -> list[str]:
    if not hosts:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(hosts)), thread_name_prefix="adb-scan") as ex:
        found = list(ex.map(lambda h: probe_adb(h, port, timeout), hosts))
    return [f"{h}:{port}" for h, ok in zip(hosts, found) if ok]


# ---------------------------------------------------------------- chuqur qidiruv (barcha portlar)
def _raise_open_files(want: int) -> int:
    """Bir vaqtda ochiq soketlar uchun fayl cheklovini ko'taradi (ish stolidan ochilganda ko'pincha 1024)."""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft < want:
            new = want if hard == resource.RLIM_INFINITY else min(want, hard)
            resource.setrlimit(resource.RLIMIT_NOFILE, (new, hard))
            soft = new
        return soft
    except (ImportError, ValueError, OSError):
        return 1024


async def _connect_scan(pairs: Iterable[tuple[str, int]], concurrency: int, timeout: float,
                        on_result: Callable[[str, int, str], None]) -> None:
    """(host, port) juftlarini bir vaqtda `concurrency` tadan ulab ko'radi: 'open' / 'refused' / 'timeout'."""
    it = iter(pairs)

    async def worker() -> None:
        for host, port in it:            # umumiy iterator: asyncio bitta oqimda — poyga yo'q
            try:
                _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
                writer.close()
                on_result(host, port, "open")
            except ConnectionRefusedError:
                on_result(host, port, "refused")
            except (OSError, asyncio.TimeoutError):
                on_result(host, port, "timeout")

    await asyncio.gather(*(worker() for _ in range(concurrency)))


@dataclass
class DeepScanResult:
    found: dict[str, str] = field(default_factory=dict)      # "ip:port" -> 'cnxn' / 'auth' / 'tls'
    scanned_hosts: list[str] = field(default_factory=list)   # barcha portlari tekshirilganlar
    skipped_hosts: list[str] = field(default_factory=list)   # yopiq portga javob bermaydi (Windows va h.k.)
    open_ports: dict[str, list[int]] = field(default_factory=dict)
    seconds: float = 0.0


def deep_scan(hosts: list[str], progress: Optional[Callable[[str], None]] = None,
              ports: range = ALL_PORTS, timeout: float = DEEP_TIMEOUT) -> DeepScanResult:
    """Berilgan tirik qurilmalarning barcha portlarida ADB qidiradi (bloklovchi — fonda chaqiring)."""
    t0 = time.monotonic()
    say = progress or (lambda _m: None)
    res = DeepScanResult()
    if not hosts:
        return res
    concurrency = max(32, min(DEEP_CONCURRENCY, _raise_open_files(DEEP_CONCURRENCY + 512) - 256))

    say(f"{len(hosts)} ta qurilma: yopiq portga javob beradimi...")
    refused: dict[str, int] = {}

    def on_sample(host: str, _port: int, status: str) -> None:
        if status in ("refused", "open"):
            refused[host] = refused.get(host, 0) + 1

    asyncio.run(_connect_scan([(h, p) for h in hosts for p in SAMPLE_PORTS], concurrency, 0.8, on_sample))
    targets = [h for h in hosts if refused.get(h, 0) >= SAMPLE_MIN_REFUSED]
    res.skipped_hosts = [h for h in hosts if h not in targets]
    res.scanned_hosts = targets
    if not targets:
        res.seconds = time.monotonic() - t0
        return res

    total = len(targets) * len(ports)
    done = [0]
    step = max(1, total // 20)

    def on_port(host: str, port: int, status: str) -> None:
        done[0] += 1
        if status == "open":
            res.open_ports.setdefault(host, []).append(port)
        if done[0] % step == 0:
            say(f"Barcha portlar: {len(targets)} ta qurilma × {len(ports):,} port — {100 * done[0] // total}%"
                .replace(",", " "))

    # navbat: portlar bo'yicha aralash (har bir qurilmaga yuk teng taqsimlansin)
    pairs = ((h, p) for p in ports for h in targets)
    asyncio.run(_connect_scan(pairs, concurrency, timeout, on_port))

    opened = [(h, p) for h, ps in res.open_ports.items() for p in sorted(ps)]
    if opened:
        say(f"Ochiq portlar ADB ekani tekshirilmoqda ({len(opened)} ta)...")
        with ThreadPoolExecutor(max_workers=min(64, len(opened)), thread_name_prefix="adb-probe") as ex:
            kinds = list(ex.map(lambda hp: probe_kind(hp[0], hp[1], 1.0, 2.0), opened))
        res.found = {f"{h}:{p}": k for (h, p), k in zip(opened, kinds) if k}
    res.seconds = time.monotonic() - t0
    return res


def live_hosts(nets: list[ipaddress.IPv4Interface], exclude: set[str]) -> list[str]:
    """Tirik qurilmalar (ARP jadvalidan; 5555-skanerdan keyin to'lgan bo'ladi) — o'zimiz, router va
    istisnolardan tashqari. Tasodifiy MAC'lilar (telefonlar) oldinda."""
    neigh = parse_neighbors(_ip_cmd("neigh", "show"))
    gateways = parse_gateways(_ip_cmd("-4", "route", "show", "default"))
    own = {str(n.ip) for n in nets}
    networks = [n.network if n.network.prefixlen >= 24 else ipaddress.ip_network(f"{n.ip}/24", strict=False)
                for n in nets]
    hosts = [ip for ip in neigh if ip not in own | gateways | exclude
             and any(ipaddress.IPv4Address(ip) in net for net in networks)]
    return sorted(hosts, key=lambda ip: (not is_random_mac(neigh[ip]), tuple(int(x) for x in ip.split("."))))


# ---------------------------------------------------------------- mDNS
def mdns_adb(local_ips: list[str]) -> dict[str, str]:
    """O'zimizning mDNS so'rovimiz: {"ip:port": 'tls' | ''} — `adb mdns services` ishlamasa ham topadi."""
    if not local_ips:
        return {}
    from .tv_finder import mdns_browse      # tv_finder bu moduldan import qiladi — sikl bo'lmasin
    found: dict[str, str] = {}
    try:
        hosts = mdns_browse(local_ips, timeout=2.0,
                            services=("_adb-tls-connect._tcp.local", "_adb._tcp.local"))
    except OSError:
        return found
    for ip, host in hosts.items():
        if "adb-tls-connect" in host.ports:
            found[f"{ip}:{host.ports['adb-tls-connect']}"] = "tls"
        elif "adb" in host.ports:
            found[f"{ip}:{host.ports['adb']}"] = ""
    return found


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
    need_pairing: list[str] = field(default_factory=list)   # Simsiz nosozliklarni tuzatish — avval juftlash kerak
    failed: dict[str, str] = field(default_factory=dict)
    scanned: int = 0                                         # tekshirilgan manzillar soni
    networks: list[str] = field(default_factory=list)
    deep: Optional[DeepScanResult] = None                    # chuqur qidiruv (barcha portlar) natijasi


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


def _known_ips(known: set[str]) -> set[str]:
    return {s.rsplit(":", 1)[0] for s in known if re.fullmatch(r"\d+\.\d+\.\d+\.\d+:\d+", s)}


def discover_addresses(adb: AdbManager, known: set[str],
                       networks: Optional[list[ipaddress.IPv4Interface]] = None,
                       kinds: Optional[dict[str, str]] = None) -> tuple[list[str], int, list[str]]:
    """Ulanish mumkin bo'lgan manzillar, tekshirilgan manzillar soni, tarmoqlar.
    kinds berilsa — topilgan manzil turi yoziladi ('tls' — Simsiz nosozliklarni tuzatish porti)."""
    kinds = {} if kinds is None else kinds
    addrs: list[str] = []
    try:
        mdns = adb.run("mdns", "services", timeout=6)
    except AdbError:
        mdns = ""
    for name, service, addr in parse_mdns_services(mdns):
        if service in CONNECT_SERVICES and not any(s.startswith(name) for s in known):
            addrs.append(addr)
            if service == "_adb-tls-connect._tcp":
                kinds[addr] = "tls"
    nets = local_networks() if networks is None else networks
    known_ips = _known_ips(known)
    for addr, kind in mdns_adb([str(n.ip) for n in nets]).items():
        if addr.rsplit(":", 1)[0] not in known_ips:      # allaqachon ulangan qurilmaning ikkinchi porti emas
            addrs.append(addr)
            if kind:
                kinds[addr] = kind
    hosts = [h for n in nets for h in hosts_to_scan(n)]
    addrs += scan_hosts(hosts)
    return _unique(a for a in addrs if a not in known), len(hosts), [str(n.network) for n in nets]


def find_and_connect(adb: AdbManager, known: set[str], attempted: dict[str, float], force: bool = False,
                     networks: Optional[list[ipaddress.IPv4Interface]] = None,
                     now: Optional[float] = None, deep: bool = False,
                     progress: Optional[Callable[[str], None]] = None) -> DiscoveryResult:
    """Tarmoqdan qidiradi va yangi topilganlarga `adb connect` qiladi (bloklovchi — fonda chaqiring).

    attempted — {manzil: oxirgi urinish vaqti}: rad etgan qurilmaga har safar so'rov yuborib
    bezovta qilmaslik uchun avtomatik rejimda RETRY_AFTER soniyadan keyingina qayta uriniladi.
    deep=True — qo'shimcha ravishda tirik qurilmalarning barcha portlari tekshiriladi (10–60 s).
    """
    now = time.monotonic() if now is None else now
    say = progress or (lambda _m: None)
    nets = local_networks() if networks is None else networks
    kinds: dict[str, str] = {}
    say("mDNS va 5555-port tekshirilmoqda...")
    candidates, scanned, net_names = discover_addresses(adb, known, nets, kinds)
    res = DiscoveryResult(scanned=scanned, networks=net_names)
    if deep:
        exclude = _known_ips(known) | {a.rsplit(":", 1)[0] for a in candidates}
        res.deep = deep_scan(live_hosts(nets, exclude), say)
        for addr, kind in res.deep.found.items():
            if addr not in known and addr not in candidates:
                candidates.append(addr)
            kinds[addr] = kind
    for addr in candidates:
        if not force and now - attempted.get(addr, -RETRY_AFTER) < RETRY_AFTER:
            continue
        attempted[addr] = now
        try:
            out = adb.run("connect", addr, timeout=12)
        except AdbError as e:
            out = str(e)
        low = out.lower()
        if "connected to" in low and "failed" not in low:   # "connected to" yoki "already connected to"
            res.connected.append(addr)
        elif kinds.get(addr) == "tls":           # TLS port: kompyuter bu qurilma bilan hali juftlanmagan
            res.need_pairing.append(addr)
        elif "authenticate" in low or "unauthorized" in low:
            res.unauthorized.append(addr)
        else:
            res.failed[addr] = out.strip()
    return res
