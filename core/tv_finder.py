"""«TV qidirish»: tarmoqdagi televizorlarni topadi — ADB yoqilmagan bo'lsa ham.

Manbalar (hammasi faqat mahalliy tarmoqda):
  • mDNS (224.0.0.251:5353, «legacy unicast» so'rov — avahi kerak emas):
      _androidtvremote2._tcp  — Android TV / Google TV pult xizmati (har bir Android TV'da bor)
      _googlecast._tcp        — Chromecast va Cast'li TV'lar (TXT: fn=nomi, md=modeli, ca=imkoniyatlar)
      _adb-tls-connect._tcp, _adb._tcp — ADB yoqilgan qurilmalar
  • SSDP / DIAL (239.255.255.250:1900): smart TV'lar (Samsung, LG, Sony, Fire TV...). Nomi va ishlab
    chiqaruvchisi qurilma tavsifi XML'idan olinadi (faqat javob bergan IP'ning o'zidan).
  • ADB 5555-port (discovery.scan_hosts) va tirik hostlarda Android TV pult porti 6466 / Cast 8009.

Natija: har bir IP uchun bitta TvCandidate — platforma (android / samsung / lg / other) va ADB manzili.
Qt'ga bog'liq emas — alohida test qilinadi.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import struct
import subprocess
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import discovery

MDNS_ADDR = ("224.0.0.251", 5353)
SSDP_ADDR = ("239.255.255.250", 1900)
MDNS_SERVICES = ("_androidtvremote2._tcp.local", "_googlecast._tcp.local",
                 "_adb-tls-connect._tcp.local", "_adb._tcp.local")
PAIRING_SERVICE = "_adb-tls-pairing._tcp.local"       # telefonda «juftlash» oynasi ochiq bo'lsa e'lon qilinadi
KNOWN_SERVICES = MDNS_SERVICES + (PAIRING_SERVICE,)
SSDP_TARGETS = ("urn:dial-multiscreen-org:service:dial:1", "urn:schemas-upnp-org:device:MediaRenderer:1",
                "urn:samsung.com:device:RemoteControlReceiver:1", "urn:lge-com:service:webos-second-screen:1")
TV_PORTS = {6466: "androidtv", 8009: "cast"}
TV_BRANDS = ("samsung", "lg", "sony", "philips", "tcl", "hisense", "xiaomi", "panasonic", "sharp", "toshiba",
             "vizio", "artel", "shivaki", "yasin", "roku", "amazon", "nvidia", "haier", "skyworth", "thomson",
             "kivi", "realme", "oneplus", "motorola", "nokia", "google")
CAST_VIDEO_OUT = 0x01
DESC_MAX_BYTES = 64 * 1024

T_A, T_PTR, T_TXT, T_SRV = 1, 12, 16, 33


# ================================================================ DNS (mDNS) xabarlari
def dns_name(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in name.strip(".").split(".")) + b"\0"


def mdns_query(services: tuple[str, ...] = MDNS_SERVICES) -> bytes:
    """PTR so'rovi, «QU» (unicast javob) biti bilan."""
    pkt = struct.pack(">6H", 0, 0, len(services), 0, 0, 0)
    for s in services:
        pkt += dns_name(s) + struct.pack(">HH", T_PTR, 0x8001)
    return pkt


def _read_name(data: bytes, off: int) -> tuple[str, int]:
    labels, end, hops = [], None, 0
    while True:
        if off >= len(data):
            raise ValueError("nom chegaradan chiqdi")
        ln = data[off]
        if ln & 0xC0 == 0xC0:                      # siqilgan nom (pointer)
            if off + 1 >= len(data):
                raise ValueError("pointer chala")
            if end is None:
                end = off + 2
            off = ((ln & 0x3F) << 8) | data[off + 1]
            hops += 1
            if hops > 32:
                raise ValueError("pointer halqasi")
            continue
        off += 1
        if ln == 0:
            break
        labels.append(data[off:off + ln].decode("utf-8", "replace"))
        off += ln
    return ".".join(labels), (end if end is not None else off)


def parse_dns(data: bytes) -> list[tuple[str, int, object]]:
    """DNS javobidagi yozuvlar: [(nom, tur, qiymat)]. PTR -> nom, TXT -> {kalit: qiymat}, SRV -> (port, nishon),
    A -> IP. Buzuq paketda — shu joygacha o'qilganlari."""
    recs: list[tuple[str, int, object]] = []
    try:
        _id, _flags, qd, an, ns, ar = struct.unpack(">6H", data[:12])
        off = 12
        for _ in range(qd):
            _n, off = _read_name(data, off)
            off += 4
        for _ in range(an + ns + ar):
            name, off = _read_name(data, off)
            rtype, _cls, _ttl, rdlen = struct.unpack(">HHIH", data[off:off + 10])
            off += 10
            rd = data[off:off + rdlen]
            if len(rd) < rdlen:                    # paket kesilgan — qolganini o'qib bo'lmaydi
                break
            value: object = None
            if rtype == T_PTR:
                value, _ = _read_name(data, off)
            elif rtype == T_TXT:
                txt, i = {}, 0
                while i < len(rd):
                    ln = rd[i]
                    item = rd[i + 1:i + 1 + ln].decode("utf-8", "replace")
                    k, _, v = item.partition("=")
                    txt[k.lower()] = v
                    i += 1 + ln
                value = txt
            elif rtype == T_SRV and rdlen >= 7:
                _prio, _w, port = struct.unpack(">HHH", rd[:6])
                target, _ = _read_name(data, off + 6)
                value = (port, target)
            elif rtype == T_A and rdlen == 4:
                value = socket.inet_ntoa(rd)
            recs.append((name, rtype, value))
            off += rdlen
    except (ValueError, struct.error, IndexError, OSError):
        pass
    return recs


@dataclass
class MdnsHost:
    services: set[str] = field(default_factory=set)      # "androidtvremote2", "googlecast", "adb-tls-connect", "adb"
    names: dict[str, str] = field(default_factory=dict)  # xizmat -> qurilma nomi (instance)
    txt: dict[str, str] = field(default_factory=dict)
    ports: dict[str, int] = field(default_factory=dict)  # xizmat -> port (SRV)


def _service_key(name: str) -> Optional[str]:
    for s in KNOWN_SERVICES:
        if name.lower().endswith(s.lower()):
            return s.split(".")[0].lstrip("_")
    return None


def merge_mdns(host: MdnsHost, recs: list[tuple[str, int, object]]) -> None:
    for name, rtype, value in recs:
        if rtype == T_PTR and isinstance(value, str):
            key = _service_key(name)
            if key:
                host.services.add(key)
                instance = value[: -len(name) - 1] if value.lower().endswith("." + name.lower()) else value
                host.names.setdefault(key, instance.replace("\\032", " ").strip())
        elif rtype == T_TXT and isinstance(value, dict):
            for k in ("fn", "md", "ca", "id"):
                if k in value:
                    host.txt.setdefault(k, value[k])
        elif rtype == T_SRV and isinstance(value, tuple):
            key = _service_key(name)
            if key:
                host.services.add(key)
                host.ports[key] = value[0]


def mdns_browse(local_ips: list[str], timeout: float = 2.5,
                services: tuple[str, ...] = MDNS_SERVICES) -> dict[str, MdnsHost]:
    """Har bir mahalliy interfeysdan so'rov yuborib, javoblarni IP bo'yicha yig'adi."""
    hosts: dict[str, MdnsHost] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as s:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.settimeout(0.3)
        query = mdns_query(services)
        for attempt in range(2):
            for ip in local_ips or [""]:
                try:
                    if ip:
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                    s.sendto(query, MDNS_ADDR)
                except OSError:
                    pass
            if attempt == 0:
                time.sleep(0.15)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, (src, _port) = s.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            merge_mdns(hosts.setdefault(src, MdnsHost()), parse_dns(data))
    return {ip: h for ip, h in hosts.items() if h.services}


# ================================================================ SSDP / DIAL
def ssdp_request(st: str) -> bytes:
    return (f"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
            f"MX: 2\r\nST: {st}\r\n\r\n").encode()


def parse_ssdp(data: bytes) -> dict[str, str]:
    """SSDP javob sarlavhalari (kichik harfli kalitlar)."""
    head: dict[str, str] = {}
    for line in data.decode("utf-8", "replace").split("\r\n")[1:]:
        k, sep, v = line.partition(":")
        if sep:
            head[k.strip().lower()] = v.strip()
    return head


@dataclass
class SsdpHost:
    targets: set[str] = field(default_factory=set)
    server: str = ""
    locations: set[str] = field(default_factory=set)


SSDP_RESEND_AT = (0.0, 0.8, 1.8)     # Wi-Fi'da multicast tez-tez yo'qoladi — so'rov 3 marta yuboriladi


def ssdp_search(local_ips: list[str], timeout: float = 3.2) -> dict[str, SsdpHost]:
    hosts: dict[str, SsdpHost] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as s:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.settimeout(0.2)

        def send_all() -> None:
            for ip in local_ips or [""]:
                try:
                    if ip:
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                    for st in SSDP_TARGETS:
                        s.sendto(ssdp_request(st), SSDP_ADDR)
                except OSError:
                    pass

        start = time.monotonic()
        end = start + timeout
        pending = [start + d for d in SSDP_RESEND_AT if d < timeout]
        while time.monotonic() < end:
            if pending and time.monotonic() >= pending[0]:
                pending.pop(0)
                send_all()
            try:
                data, (src, _port) = s.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            head = parse_ssdp(data)
            h = hosts.setdefault(src, SsdpHost())
            if head.get("st"):
                h.targets.add(head["st"])
            h.server = h.server or head.get("server", "")
            if head.get("location"):
                h.locations.add(head["location"])
    return hosts


def location_allowed(url: str, ip: str) -> bool:
    """Tavsif faqat javob bergan qurilmaning o'zidan, oddiy http orqali olinadi (boshqa manzilga so'rov yo'q)."""
    try:
        u = urllib.parse.urlsplit(url)
        return u.scheme == "http" and u.hostname == ip
    except ValueError:
        return False


def parse_description(xml_bytes: bytes) -> dict[str, str]:
    """UPnP qurilma tavsifi: friendlyName, manufacturer, modelName, deviceType (birinchi device)."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return {}
    out: dict[str, str] = {}
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("friendlyName", "manufacturer", "modelName", "deviceType") and tag not in out and el.text:
            out[tag] = el.text.strip()
    return out


def fetch_description(url: str, timeout: float = 1.5) -> dict[str, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:     # noqa: S310 — http, faqat LAN qurilmasi
            return parse_description(r.read(DESC_MAX_BYTES))
    except (OSError, ValueError):
        return {}


# ================================================================ tirik hostlar va portlar
def parse_neigh(output: str, network: ipaddress.IPv4Network) -> list[str]:
    """`ip neigh show` dan shu tarmoqdagi MAC'i ma'lum (javob bergan) hostlar."""
    hosts = []
    for line in output.splitlines():
        m = re.match(r"^(\d+\.\d+\.\d+\.\d+)\s.*\blladdr\s+\S+", line)
        if m and "FAILED" not in line and "INCOMPLETE" not in line:
            try:
                if ipaddress.IPv4Address(m.group(1)) in network:
                    hosts.append(m.group(1))
            except ValueError:
                pass
    return hosts


def port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# ================================================================ natija
@dataclass
class TvCandidate:
    ip: str
    name: str = ""
    manufacturer: str = ""
    model: str = ""
    platform: str = "other"          # android | samsung | lg | other
    is_tv: bool = False              # televizor/pristavka belgisi bor (faqat ADB bo'lsa — noma'lum)
    adb_addr: str = ""               # ADB ulanish manzili (ip:port), topilgan bo'lsa
    signals: set[str] = field(default_factory=set)

    @property
    def title(self) -> str:
        return self.name or " ".join(x for x in (self.manufacturer, self.model) if x) or self.ip

    @property
    def supported(self) -> bool:
        return self.platform == "android"


def classify(ip: str, mdns: Optional[MdnsHost], ssdp: Optional[SsdpHost], desc: dict[str, str],
             open_ports: set[int], adb_addr: str) -> Optional[TvCandidate]:
    """Bitta IP haqidagi barcha belgilardan TV nomzodini yasaydi (TV ham, ADB ham bo'lmasa — None)."""
    c = TvCandidate(ip=ip)
    sig = c.signals
    if mdns:
        sig.update(mdns.services)
        c.name = mdns.txt.get("fn") or mdns.names.get("androidtvremote2") or mdns.names.get("googlecast", "")
        c.model = mdns.txt.get("md", "")
    if ssdp:
        sig.update(f"ssdp:{t}" for t in ssdp.targets)
        if ssdp.server:
            sig.add(f"server:{ssdp.server}")
    c.name = c.name or desc.get("friendlyName", "")
    c.manufacturer = desc.get("manufacturer", "")
    c.model = c.model or desc.get("modelName", "")
    sig.update(TV_PORTS[p] for p in open_ports if p in TV_PORTS)
    low_sig = {s.lower() for s in sig}

    text = " ".join([c.name, c.manufacturer, c.model, ssdp.server if ssdp else "",
                     " ".join(ssdp.targets) if ssdp else "", desc.get("deviceType", "")]).lower()
    androidtv = "androidtvremote2" in sig or "androidtv" in sig
    cast = "googlecast" in sig or "cast" in sig
    cast_video = True
    if mdns and "ca" in mdns.txt:
        try:
            cast_video = bool(int(mdns.txt["ca"]) & CAST_VIDEO_OUT)
        except ValueError:
            pass
    dial = any("dial-multiscreen" in s for s in low_sig)
    renderer_tv = any("mediarenderer" in s for s in low_sig) and any(b in text for b in TV_BRANDS)
    samsung = "samsung" in text or any("samsung.com" in s for s in low_sig)
    lg = bool(re.search(r"\blg\b|webos|lge", text))
    adb_from_mdns = mdns and ({"adb", "adb-tls-connect"} & mdns.services)

    if adb_from_mdns and not adb_addr:
        key = "adb-tls-connect" if "adb-tls-connect" in mdns.ports else "adb"
        if key in mdns.ports:
            adb_addr = f"{ip}:{mdns.ports[key]}"
    c.adb_addr = adb_addr
    c.is_tv = androidtv or (cast and cast_video) or dial or renderer_tv or "tvdevice" in text
    if not c.is_tv and not adb_addr:
        return None

    if androidtv or adb_addr or "amazon" in text or "fire tv" in text:
        c.platform = "android"
    elif samsung:
        c.platform = "samsung"
    elif lg:
        c.platform = "lg"
    else:
        c.platform = "other"
    return c


@dataclass
class TvSearchResult:
    candidates: list[TvCandidate] = field(default_factory=list)
    networks: list[str] = field(default_factory=list)
    scanned: int = 0
    seconds: float = 0.0


def find_tvs(progress: Optional[Callable[[str], None]] = None) -> TvSearchResult:
    """Bloklovchi (3–6 soniya) — fonda chaqiring."""
    t0 = time.monotonic()
    say = progress or (lambda _m: None)
    nets = discovery.local_networks()
    local_ips = [str(n.ip) for n in nets]
    hosts = [h for n in nets for h in discovery.hosts_to_scan(n)]
    res = TvSearchResult(networks=[str(n.network) for n in nets], scanned=len(hosts))

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="tv-find") as ex:
        f_mdns = ex.submit(mdns_browse, local_ips)
        f_ssdp = ex.submit(ssdp_search, local_ips)
        say(f"ADB porti tekshirilmoqda ({len(hosts)} manzil)...")
        adb_found = {a.rsplit(":", 1)[0]: a for a in discovery.scan_hosts(hosts)}

        say("Televizor xizmatlari tekshirilmoqda...")
        try:
            neigh = subprocess.run(["ip", "neigh", "show"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            neigh = ""
        live = sorted({h for n in nets for h in parse_neigh(neigh, n.network)} - set(local_ips))
        pairs = [(h, p) for h in live for p in TV_PORTS]
        ports: dict[str, set[int]] = {}
        if pairs:
            with ThreadPoolExecutor(max_workers=min(64, len(pairs))) as pex:
                for (h, p), ok in zip(pairs, pex.map(lambda hp: port_open(*hp), pairs)):
                    if ok:
                        ports.setdefault(h, set()).add(p)
        mdns_hosts = f_mdns.result()
        ssdp_hosts = f_ssdp.result()

    say("Qurilma nomlari olinmoqda...")
    descs: dict[str, dict[str, str]] = {}
    urls = [(ip, url) for ip, h in ssdp_hosts.items() for url in sorted(h.locations) if location_allowed(url, ip)]
    if urls:
        with ThreadPoolExecutor(max_workers=8) as dex:
            for (ip, _url), d in zip(urls, dex.map(lambda iu: fetch_description(iu[1]), urls)):
                merged = descs.setdefault(ip, {})
                tv_first = "tv" in d.get("deviceType", "").lower() or "mediarenderer" in d.get("deviceType", "").lower()
                for k, v in d.items():
                    if k not in merged or tv_first:
                        merged[k] = v

    for ip in sorted(set(mdns_hosts) | set(ssdp_hosts) | set(adb_found) | set(ports),
                     key=lambda x: tuple(int(p) for p in x.split("."))):
        if ip in local_ips:
            continue
        c = classify(ip, mdns_hosts.get(ip), ssdp_hosts.get(ip), descs.get(ip, {}), ports.get(ip, set()),
                     adb_found.get(ip, ""))
        if c:
            res.candidates.append(c)
    res.seconds = time.monotonic() - t0
    return res
