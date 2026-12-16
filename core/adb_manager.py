"""ADB bilan ishlash: qurilmalar ro'yxati, Wi-Fi ulanish, fayl yuklash, scrcpy-server'ni ishga tushirish."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEVICE_SERVER_PATH = "/data/local/tmp/myscrcpy-server.jar"
SUPPORTED_MAJOR = "4"  # protokol scrcpy v4.x uchun yozilgan

SERVER_CANDIDATES = [
    os.environ.get("MYSCRCPY_SERVER", ""),
    os.environ.get("SCRCPY_SERVER_PATH", ""),
    "/usr/share/scrcpy/scrcpy-server",
    "/usr/local/share/scrcpy/scrcpy-server",
    os.path.join(PROJECT_DIR, "assets", "scrcpy-server"),
]


class AdbError(RuntimeError):
    pass


def wifi_error_hint(address: str, raw: str) -> str:
    """adb connect xatosini foydalanuvchiga tushunarli qilib beradi."""
    low = raw.lower()
    if "refused" in low:
        return (f"{address}: qurilma ulanishni rad etdi — unda tarmoq orqali ADB yoqilmagan "
                "(telefon qayta yoqilganda o'chadi). Telefon: USB bilan ulab «USB → Wi-Fi» bosing. "
                "Android TV: «Dasturchilar uchun» → «USB debugging» / «Tarmoq orqali nosozliklarni "
                "tuzatish» ni yoqing. Android 11+ da «Simsiz nosozliklarni tuzatish» → «Juftlash» qiling.")
    if any(k in low for k in ("no route", "timed out", "unreachable", "timeout")):
        return (f"{address}: qurilmaga tarmoq orqali yetib bo'lmadi — qurilma (telefon/TV) va kompyuter "
                "bitta tarmoqda ekanini va IP manzil to'g'riligini tekshiring.")
    if "authenticate" in low or "unauthorized" in low:
        return (f"{address}: qurilma ruxsat bermadi — ekranda chiqqan «Nosozliklarni tuzatishga ruxsat "
                "berilsinmi?» oynasini pult bilan tasdiqlang va qayta «Ulash» bosing.")
    return raw.strip() or "ulanib bo'lmadi"


def looks_like_tv(characteristics: str, features: str) -> bool:
    """Android TV / Google TV'ni aniqlaydi.

    characteristics — `getprop ro.build.characteristics` (masalan "tv" yoki "nosdcard,tv"),
    features — `pm list features` chiqishi.
    """
    if "tv" in {c.strip().lower() for c in characteristics.split(",")}:
        return True
    return any(f in features for f in ("android.software.leanback", "android.hardware.type.television"))


def parse_wifi_frequency(mwifiinfo_line: str) -> Optional[int]:
    """`dumpsys wifi` dagi «mWifiInfo SSID: ..., Frequency: 2422MHz, ...» qatoridan chastota."""
    m = re.search(r"Frequency: (\d+)\s*MHz", mwifiinfo_line)
    freq = int(m.group(1)) if m else 0
    return freq if freq > 0 else None


def pick_lan_ip(ip_addr_output: str) -> Optional[str]:
    """`ip -f inet addr show` chiqishidan mahalliy tarmoqdagi IP'ni tanlaydi.

    Telefonda odatda wlan0, TV pristavkada esa ko'pincha kabel (eth0) bo'ladi. Mobil internet
    (rmnet/ccmni), loopback va 169.254.x.x (DHCP ishlamagan) manzillar tashlab yuboriladi.
    """
    found: list[tuple[str, str]] = []
    iface = ""
    for line in ip_addr_output.splitlines():
        head = re.match(r"^\d+:\s+([^:@\s]+)", line)
        if head:
            iface = head.group(1)
            continue
        m = re.search(r"\binet (\d+\.\d+\.\d+\.\d+)", line)
        if m and iface:
            found.append((iface, m.group(1)))
    skip = ("lo", "rmnet", "ccmni", "dummy", "tun", "p2p")
    usable = [(i, ip) for i, ip in found
              if not i.startswith(skip) and not ip.startswith(("127.", "169.254."))]
    for prefix in ("wlan", "eth"):
        for i, ip in usable:
            if i.startswith(prefix):
                return ip
    return usable[0][1] if usable else None


def pair_error_hint(raw: str) -> str:
    low = raw.lower()
    if "wrong password" in low or "authentication" in low or "protocol fault" in low:
        return "Juftlash kodi noto'g'ri yoki eskirgan — telefonda yangi kod oling."
    if "unable to start pairing" in low or "refused" in low or "no route" in low:
        return ("Juftlash portiga ulanib bo'lmadi — telefonda «Qurilmani kod bilan juftlash» oynasi ochiq "
                "turganini va manzil (IP:port) shu oynadagi bilan bir xil ekanini tekshiring.")
    return raw.strip() or "juftlab bo'lmadi"


@dataclass
class Device:
    serial: str
    state: str
    model: str = ""
    product: str = ""

    @property
    def is_wifi(self) -> bool:
        return ":" in self.serial or self.serial.startswith("adb-")

    @property
    def ready(self) -> bool:
        return self.state == "device"

    @property
    def label(self) -> str:
        kind = "Wi-Fi" if self.is_wifi else "USB"
        name = self.model.replace("_", " ") or self.serial
        state = "" if self.ready else f" — {self.state}"
        return f"{name}  [{kind}]{state}"


@dataclass
class ServerInfo:
    path: str
    version: str


class AdbManager:
    def __init__(self, adb_path: Optional[str] = None):
        self.adb = adb_path or shutil.which("adb")
        if not self.adb:
            raise AdbError("adb topilmadi. O'rnatish: sudo apt install adb")

    # ------------------------------------------------------------ umumiy
    def cmd(self, *args: str, serial: Optional[str] = None) -> list[str]:
        base = [self.adb] + (["-s", serial] if serial else [])
        return base + list(args)

    def run(self, *args: str, serial: Optional[str] = None, timeout: float = 30) -> str:
        try:
            r = subprocess.run(self.cmd(*args, serial=serial), capture_output=True,
                               text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise AdbError(f"adb {' '.join(args)}: vaqt tugadi ({timeout:.0f} s)") from e
        except OSError as e:
            raise AdbError(f"adb ishga tushmadi: {e}") from e
        if r.returncode != 0:
            msg = (r.stderr or r.stdout).strip() or f"kod {r.returncode}"
            raise AdbError(f"adb {' '.join(args)}: {msg}")
        return r.stdout.strip()

    # ------------------------------------------------------------ qurilmalar
    def devices(self) -> list[Device]:
        out = self.run("devices", "-l", timeout=10)
        result = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 2:
                continue
            props = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
            result.append(Device(parts[0], parts[1], props.get("model", ""), props.get("product", "")))
        return result

    def connect_wifi(self, address: str) -> str:
        address = address.strip()
        if not re.fullmatch(r"[\w.\-]+(:\d{1,5})?", address):
            raise AdbError(f"Noto'g'ri manzil: {address!r} (masalan: 192.168.1.20:5555)")
        if ":" not in address:
            address += ":5555"
        try:
            out = self.run("connect", address, timeout=15)
        except AdbError as e:
            raise AdbError(wifi_error_hint(address, str(e))) from e
        if "connected" not in out or "cannot" in out or "failed" in out:
            raise AdbError(wifi_error_hint(address, out))
        return address

    def pair(self, address: str, code: str, qr: bool = False) -> str:
        """Android 11+ «Simsiz nosozliklarni tuzatish» — USB'siz juftlash (adb pair).
        qr=True — QR kod orqali: kod o'rniga QR'dagi parol (harf va raqamlar)."""
        address, code = address.strip(), code.strip()
        if not re.fullmatch(r"[\w.\-]+:\d{1,5}", address):
            raise AdbError("Juftlash manzili IP:port ko'rinishida bo'lishi kerak — telefondagi "
                           "«Qurilmani kod bilan juftlash» oynasidagi manzil")
        if not re.fullmatch(r"[A-Za-z0-9]{6,32}" if qr else r"\d{6}", code):
            raise AdbError("Juftlash kodi 6 ta raqamdan iborat")
        try:
            out = self.run("pair", address, code, timeout=25)
        except AdbError as e:
            raise AdbError(pair_error_hint(str(e))) from e
        if "successfully paired" not in out.lower():
            raise AdbError(pair_error_hint(out))
        return out.strip()

    def is_stable(self, serial: str, checks: int = 3) -> bool:
        """Bir necha marta ketma-ket buyruq bajarilsa — aloqa barqaror."""
        for _ in range(checks):
            try:
                if self.run("shell", "echo", "ok", serial=serial, timeout=5).strip() != "ok":
                    return False
            except AdbError:
                return False
            time.sleep(0.5)
        return True

    def is_tv(self, serial: str) -> Optional[bool]:
        """Qurilma Android TV / Google TV ekanini aniqlaydi. Aniqlab bo'lmasa (adb xatosi) — None."""
        try:
            chars = self.run("shell", "getprop", "ro.build.characteristics", serial=serial, timeout=8)
            if looks_like_tv(chars, ""):
                return True
            feats = self.run("shell", "pm", "list", "features", serial=serial, timeout=10)
        except AdbError:
            return None
        return looks_like_tv(chars, feats)

    def wifi_frequency(self, serial: str) -> Optional[int]:
        """Qurilma ulangan Wi-Fi chastotasi (MHz): <3000 — 2.4 GHz, >4900 — 5/6 GHz. Bilib bo'lmasa — None."""
        try:
            out = self.run("shell", "dumpsys wifi | grep -m1 mWifiInfo", serial=serial, timeout=8)
        except AdbError:
            return None
        return parse_wifi_frequency(out)

    def enable_wifi(self, serial: str, port: int = 5555) -> str:
        """USB orqali ulangan qurilmada tarmoq ADB'sini yoqadi va unga ulanadi. Manzilni qaytaradi."""
        out = self.run("shell", "ip", "-f", "inet", "addr", "show", serial=serial, timeout=10)
        ip = pick_lan_ip(out)
        if not ip:
            raise AdbError("Qurilma tarmoqqa ulanmagan (Wi-Fi yoki LAN kabelda IP manzil yo'q)")
        self.run("tcpip", str(port), serial=serial, timeout=15)
        address = f"{ip}:{port}"
        # adbd TCP rejimida qayta ishga tushadi; juda erta ulansa aloqa bir necha soniyadan keyin uziladi
        time.sleep(1.5)
        last = ""
        for _ in range(10):
            try:
                self.connect_wifi(address)
                if self.is_stable(address):
                    return address
            except AdbError as e:
                last = str(e)
            time.sleep(0.8)
        raise AdbError(f"{address} ga ulanib bo'lmadi. {last}".strip())

    # ------------------------------------------------------------ fayllar
    def push(self, serial: str, local: str, remote: str, timeout: float = 600) -> None:
        self.run("push", local, remote, serial=serial, timeout=timeout)

    def install(self, serial: str, apk: str, timeout: float = 600) -> str:
        return self.run("install", "-r", apk, serial=serial, timeout=timeout)

    def shell(self, serial: str, *args: str, timeout: float = 15) -> str:
        return self.run("shell", *args, serial=serial, timeout=timeout)

    # ------------------------------------------------------------ tunnel
    def forward(self, serial: str, remote: str) -> int:
        """Bo'sh lokal portni avtomatik tanlab, `adb forward` qiladi. Port raqamini qaytaradi."""
        out = self.run("forward", "tcp:0", remote, serial=serial, timeout=10)
        try:
            return int(out.splitlines()[-1])
        except (ValueError, IndexError) as e:
            raise AdbError(f"adb forward kutilmagan javob berdi: {out!r}") from e

    def remove_forward(self, serial: str, port: int) -> None:
        try:
            self.run("forward", "--remove", f"tcp:{port}", serial=serial, timeout=5)
        except AdbError:
            pass

    # ------------------------------------------------------------ scrcpy-server
    def find_server(self) -> ServerInfo:
        """Tizimdagi yoki loyihadagi scrcpy-server'ni topadi (faqat v4.x)."""
        tried = []
        for path in filter(None, SERVER_CANDIDATES):
            if not os.path.isfile(path):
                continue
            version = self._server_version(path)
            tried.append(f"{path} (v{version or '?'})")
            if version and version.split(".")[0] == SUPPORTED_MAJOR:
                return ServerInfo(path, version)
        hint = "; ".join(tried) or "hech qayerda topilmadi"
        raise AdbError(f"Mos scrcpy-server (v{SUPPORTED_MAJOR}.x) topilmadi: {hint}")

    @staticmethod
    def _server_version(path: str) -> Optional[str]:
        side = path + ".version"          # loyihadagi nusxa uchun
        if os.path.isfile(side):
            with open(side) as f:
                return f.read().strip()
        if path.startswith("/usr/"):      # tizimdagi scrcpy bilan bir xil versiya
            exe = shutil.which("scrcpy")
            if exe:
                try:
                    out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5).stdout
                    m = re.search(r"scrcpy (\d+\.\d+(?:\.\d+)?)", out)
                    if m:
                        return m.group(1)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        return None

    def start_server(self, serial: str, server: ServerInfo, params: dict) -> subprocess.Popen:
        args = ["shell", f"CLASSPATH={DEVICE_SERVER_PATH}", "app_process", "/",
                "com.genymobile.scrcpy.Server", server.version]
        args += [f"{k}={str(v).lower() if isinstance(v, bool) else v}" for k, v in params.items()]
        return subprocess.Popen(self.cmd(*args, serial=serial), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)
