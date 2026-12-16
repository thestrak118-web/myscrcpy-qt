"""Android bo'lmagan televizorlarni tarmoq orqali boshqarish (pult) — webOS (LG, Ziffler...) va Samsung (Tizen).

Bu televizorlarda ADB yo'q, shuning uchun ekranini scrcpy kabi uzatib bo'lmaydi. Lekin ikkalasi ham
rasmiy ilovalari (LG ThinQ, SmartThings) uchun WebSocket orqali pult API'sini ochib qo'ygan:

  • webOS: SSAP — ws://IP:3000 yoki wss://IP:3001. Birinchi ulanishda TV ekranida ruxsat so'raladi,
    tasdiqlangach «client-key» beriladi (saqlanadi — keyin so'ralmaydi). Tugmalar alohida «pointer»
    soketi orqali yuboriladi.
  • Samsung (2016+): wss://IP:8002 (eski modellarda ws://IP:8001) .../samsung.remote.control.
    Birinchi ulanishda TV'da ruxsat so'raladi, keyin «token» beriladi.

Qt'siz: tarmoq qismi `connect` (websocket-client'ning create_connection) orqali almashtiriladi — testlarda soxta soket.
"""

from __future__ import annotations

import base64
import json
import ssl
import threading
import urllib.request
from typing import Callable, Optional

from .control_protocol import Keycode

APP_NAME = "myscrcpy"


class TvControlError(Exception):
    pass


def _default_connect(url: str, timeout: float):
    try:
        import websocket
    except ImportError as e:        # pragma: no cover — paket o'rnatilmagan
        raise TvControlError("TV pulti uchun python3-websocket kerak: sudo apt install python3-websocket") from e
    return websocket.create_connection(url, timeout=timeout, sslopt={"cert_reqs": ssl.CERT_NONE,
                                                                     "check_hostname": False})


def _connect_first(urls: list[str], connect: Callable, timeout: float):
    """Birinchi ochilgan manzilga ulanadi (wss → ws). Hech biri bo'lmasa — tushunarli xato."""
    last = None
    for url in urls:
        try:
            return url, connect(url, timeout)
        except TvControlError:
            raise
        except Exception as e:      # ulanish rad etildi / vaqt tugadi / TLS
            last = e
    raise TvControlError(f"TV'ga ulanib bo'lmadi ({last}). TV yoqilganmi va kompyuter bilan bitta Wi-Fi'dami?")


# ============================================================ webOS (LG, Ziffler va boshqa webOS litsenziyali TV)
WEBOS_PERMISSIONS = [
    "LAUNCH", "LAUNCH_WEBAPP", "APP_TO_APP", "CLOSE", "TEST_OPEN", "TEST_PROTECTED", "CONTROL_AUDIO",
    "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK", "CONTROL_INPUT_MEDIA_RECORDING", "CONTROL_INPUT_MEDIA_PLAYBACK",
    "CONTROL_INPUT_TV", "CONTROL_POWER", "CONTROL_TV_SCREEN", "READ_APP_STATUS", "READ_CURRENT_CHANNEL",
    "READ_INPUT_DEVICE_LIST", "READ_NETWORK_STATE", "READ_RUNNING_APPS", "READ_TV_CHANNEL_LIST",
    "WRITE_NOTIFICATION_TOAST", "READ_POWER_STATE", "READ_COUNTRY_INFO", "READ_INSTALLED_APPS",
    "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD", "READ_LGE_SDX", "READ_NOTIFICATIONS", "SEARCH",
    "WRITE_SETTINGS", "WRITE_NOTIFICATION_ALERT", "CONTROL_BLUETOOTH", "READ_SETTINGS", "READ_LGE_TV_INPUT_EVENTS",
    "READ_TV_CURRENT_TIME",
]

# Android keycode -> webOS pult tugmasi (pointer soketi «type:button» nomi)
WEBOS_BUTTONS = {
    Keycode.DPAD_LEFT: "LEFT", Keycode.DPAD_RIGHT: "RIGHT", Keycode.DPAD_UP: "UP", Keycode.DPAD_DOWN: "DOWN",
    Keycode.DPAD_CENTER: "ENTER", Keycode.ENTER: "ENTER", Keycode.BACK: "BACK", Keycode.HOME: "HOME",
    Keycode.MENU: "MENU", Keycode.SETTINGS: "QMENU", Keycode.VOLUME_UP: "VOLUMEUP",
    Keycode.VOLUME_DOWN: "VOLUMEDOWN", Keycode.VOLUME_MUTE: "MUTE", Keycode.CHANNEL_UP: "CHANNELUP",
    Keycode.CHANNEL_DOWN: "CHANNELDOWN", Keycode.MEDIA_REWIND: "REWIND", Keycode.MEDIA_FAST_FORWARD: "FASTFORWARD",
}

# Android keycode -> Samsung pult kaliti
SAMSUNG_KEYS = {
    Keycode.DPAD_LEFT: "KEY_LEFT", Keycode.DPAD_RIGHT: "KEY_RIGHT", Keycode.DPAD_UP: "KEY_UP",
    Keycode.DPAD_DOWN: "KEY_DOWN", Keycode.DPAD_CENTER: "KEY_ENTER", Keycode.ENTER: "KEY_ENTER",
    Keycode.BACK: "KEY_RETURN", Keycode.HOME: "KEY_HOME", Keycode.MENU: "KEY_MENU", Keycode.SETTINGS: "KEY_TOOLS",
    Keycode.VOLUME_UP: "KEY_VOLUP", Keycode.VOLUME_DOWN: "KEY_VOLDOWN", Keycode.VOLUME_MUTE: "KEY_MUTE",
    Keycode.CHANNEL_UP: "KEY_CHUP", Keycode.CHANNEL_DOWN: "KEY_CHDOWN", Keycode.MEDIA_REWIND: "KEY_REWIND",
    Keycode.MEDIA_FAST_FORWARD: "KEY_FF", Keycode.POWER: "KEY_POWER",
}


def supported_keys(platform: str) -> set[int]:
    """Bu TV qaysi pult tugmalarini qabul qiladi (Ijro/pauza ikkalasida ham — alohida)."""
    table = WEBOS_BUTTONS if platform == "lg" else SAMSUNG_KEYS
    return {int(k) for k in table} | {int(Keycode.MEDIA_PLAY_PAUSE)}


class TvClient:
    """Umumiy interfeys: connect() -> kalit, key(), text(), apps(), launch(), power_off(), screenshot()."""
    platform = ""
    can_screenshot = False

    def connect(self, on_prompt: Optional[Callable[[], None]] = None) -> str:
        raise NotImplementedError

    def close(self) -> None:
        pass


class WebOsTv(TvClient):
    platform = "lg"
    can_screenshot = True

    def __init__(self, ip: str, client_key: str = "", connect: Callable = _default_connect, timeout: float = 5.0):
        self.ip, self.client_key = ip, client_key
        self._connect, self._timeout = connect, timeout
        self._ws = None
        self._pointer = None
        self._id = 0
        self._lock = threading.RLock()
        self._playing = True                         # Ijro/pauza almashinuvi uchun taxmin

    # ---------------------------------------------------------------- ulanish va ro'yxatdan o'tish
    def connect(self, on_prompt: Optional[Callable[[], None]] = None, prompt_timeout: float = 60.0) -> str:
        with self._lock:
            _url, self._ws = _connect_first([f"wss://{self.ip}:3001/", f"ws://{self.ip}:3000/"],
                                            self._connect, self._timeout)
            payload = {"forcePairing": False, "pairingType": "PROMPT",
                       "manifest": {"manifestVersion": 1, "appVersion": "1.1", "permissions": WEBOS_PERMISSIONS,
                                    "signed": {"appId": "uz.myscrcpy", "vendorId": "myscrcpy",
                                               "created": "20261216", "localizedAppNames": {"": APP_NAME},
                                               "localizedVendorNames": {"": APP_NAME},
                                               "permissions": WEBOS_PERMISSIONS, "serial": "myscrcpy-1"},
                                    "signatures": [{"signatureVersion": 1, "signature": "myscrcpy"}]}}
            if self.client_key:
                payload["client-key"] = self.client_key
            self._send({"type": "register", "id": "register_0", "payload": payload})
            self._ws.settimeout(prompt_timeout)
            try:
                while True:
                    msg = self._recv()
                    if msg.get("id") != "register_0":
                        continue
                    if msg.get("type") == "registered":
                        self.client_key = msg.get("payload", {}).get("client-key", self.client_key)
                        return self.client_key
                    if msg.get("type") == "error":
                        raise TvControlError(_webos_error(msg))
                    if msg.get("payload", {}).get("pairingType") == "PROMPT" and on_prompt:
                        on_prompt()                  # TV ekranida «Ruxsat berasizmi?» chiqdi
            finally:
                self._ws.settimeout(self._timeout)

    def close(self) -> None:
        with self._lock:
            for ws in (self._pointer, self._ws):
                try:
                    ws and ws.close()
                except Exception:
                    pass
            self._ws = self._pointer = None

    # ---------------------------------------------------------------- SSAP so'rovlari
    def _send(self, obj: dict) -> None:
        if self._ws is None:
            raise TvControlError("TV bilan aloqa yo'q")
        try:
            self._ws.send(json.dumps(obj))
        except Exception as e:
            self._ws = None
            raise TvControlError(f"TV bilan aloqa uzildi: {e}") from e

    def _recv(self) -> dict:
        try:
            raw = self._ws.recv()
        except Exception as e:
            if type(e).__name__ in ("WebSocketTimeoutException", "TimeoutError", "timeout"):
                raise TvControlError("TV javob bermadi — ekrandagi ruxsat oynasi tasdiqlanmadi") from e
            self._ws = None
            raise TvControlError(f"TV bilan aloqa uzildi: {e}") from e
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return {}

    def request(self, uri: str, payload: Optional[dict] = None) -> dict:
        with self._lock:
            self._id += 1
            rid = f"req_{self._id}"
            msg = {"type": "request", "id": rid, "uri": uri}
            if payload is not None:
                msg["payload"] = payload
            self._send(msg)
            while True:
                reply = self._recv()
                if reply.get("id") != rid:
                    continue
                body = reply.get("payload", {}) or {}
                if reply.get("type") == "error" or body.get("returnValue") is False:
                    raise TvControlError(_webos_error(reply))
                return body

    # ---------------------------------------------------------------- pult
    def _pointer_socket(self):
        if self._pointer is None:
            path = self.request("ssap://com.webos.service.networkinput/getPointerInputSocket").get("socketPath")
            if not path:
                raise TvControlError("TV pult soketini bermadi")
            self._pointer = self._connect(path, self._timeout)
        return self._pointer

    def button(self, name: str) -> None:
        with self._lock:
            try:
                self._pointer_socket().send(f"type:button\nname:{name}\n\n")
            except TvControlError:
                raise
            except Exception:                       # soket yopilgan bo'lsa — bir marta qayta ochamiz
                self._pointer = None
                self._pointer_socket().send(f"type:button\nname:{name}\n\n")

    def key(self, code: int) -> None:
        if code == Keycode.MEDIA_PLAY_PAUSE:
            self._playing = not self._playing
            self.request("ssap://media.controls/" + ("play" if self._playing else "pause"))
            return
        name = WEBOS_BUTTONS.get(code)
        if not name:
            raise TvControlError("Bu tugma webOS TV'da yo'q")
        self.button(name)

    def move(self, dx: int, dy: int) -> None:
        with self._lock:
            self._pointer_socket().send(f"type:move\ndx:{dx}\ndy:{dy}\ndown:0\n\n")

    def click(self) -> None:
        with self._lock:
            self._pointer_socket().send("type:click\n\n")

    def text(self, value: str, enter: bool = False) -> None:
        self.request("ssap://com.webos.service.ime/insertText", {"text": value, "replace": 0})
        if enter:
            self.request("ssap://com.webos.service.ime/sendEnterKey")

    def apps(self) -> list[tuple[str, str]]:
        points = self.request("ssap://com.webos.applicationManager/listLaunchPoints").get("launchPoints", [])
        return sorted(((p.get("title") or p.get("id", ""), p.get("id", "")) for p in points if p.get("id")),
                      key=lambda t: t[0].lower())

    def launch(self, app_id: str) -> None:
        self.request("ssap://system.launcher/launch", {"id": app_id})

    def toast(self, message: str) -> None:
        self.request("ssap://system.notifications/createToast", {"message": message})

    def power_off(self) -> None:
        self.request("ssap://system/turnOff")

    def screenshot(self, fetch: Callable[[str], bytes] = None) -> bytes:
        """TV ekranining rasmi (barcha webOS'da emas — bo'lmasa TvControlError)."""
        uri = self.request("ssap://tv/executeOneShot").get("imageUri")
        if not uri:
            raise TvControlError("Bu TV ekran rasmini bermaydi")
        return (fetch or _http_get)(uri)


def _webos_error(msg: dict) -> str:
    text = msg.get("error") or msg.get("payload", {}).get("errorText") or "noma'lum xato"
    if "denied" in str(text).lower() or "cancel" in str(text).lower() or "rejected" in str(text).lower():
        return "TV'da ruxsat berilmadi — qayta urinib, TV ekranidagi oynada «Ruxsat berish» ni tanlang"
    return f"TV xatosi: {text}"


def _http_get(url: str, limit: int = 8 * 1024 * 1024) -> bytes:
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with urllib.request.urlopen(url, timeout=5, context=ctx) as r:   # noqa: S310 — faqat TV'ning o'z manzili
        return r.read(limit)


# ============================================================ Samsung (Tizen, 2016+)
class SamsungTv(TvClient):
    platform = "samsung"

    def __init__(self, ip: str, token: str = "", connect: Callable = _default_connect, timeout: float = 5.0):
        self.ip, self.token = ip, token
        self._connect, self._timeout = connect, timeout
        self._ws = None
        self._lock = threading.RLock()
        self._playing = True

    def _urls(self) -> list[str]:
        name = base64.b64encode(APP_NAME.encode()).decode()
        path = f"/api/v2/channels/samsung.remote.control?name={name}"
        secure = path + (f"&token={self.token}" if self.token else "")
        return [f"wss://{self.ip}:8002{secure}", f"ws://{self.ip}:8001{path}"]

    def connect(self, on_prompt: Optional[Callable[[], None]] = None, prompt_timeout: float = 60.0) -> str:
        with self._lock:
            _url, self._ws = _connect_first(self._urls(), self._connect, self._timeout)
            if on_prompt and not self.token:
                on_prompt()                          # birinchi marta — TV ekranida ruxsat so'raladi
            self._ws.settimeout(prompt_timeout)
            try:
                while True:
                    msg = self._recv()
                    event = msg.get("event", "")
                    if event == "ms.channel.connect":
                        self.token = str(msg.get("data", {}).get("token") or self.token)
                        return self.token
                    if event in ("ms.channel.unauthorized", "ms.channel.timeOut"):
                        raise TvControlError("TV'da ruxsat berilmadi — qayta urinib, TV ekranidagi oynada "
                                             "«Ruxsat berish» ni tanlang")
            finally:
                self._ws.settimeout(self._timeout)

    def close(self) -> None:
        with self._lock:
            try:
                self._ws and self._ws.close()
            except Exception:
                pass
            self._ws = None

    def _send(self, obj: dict) -> None:
        with self._lock:
            if self._ws is None:
                raise TvControlError("TV bilan aloqa yo'q")
            try:
                self._ws.send(json.dumps(obj))
            except Exception as e:
                self._ws = None
                raise TvControlError(f"TV bilan aloqa uzildi: {e}") from e

    def _recv(self) -> dict:
        try:
            raw = self._ws.recv()
        except Exception as e:
            if type(e).__name__ in ("WebSocketTimeoutException", "TimeoutError", "timeout"):
                raise TvControlError("TV javob bermadi — ekrandagi ruxsat oynasi tasdiqlanmadi") from e
            self._ws = None
            raise TvControlError(f"TV bilan aloqa uzildi: {e}") from e
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return {}

    def send_key(self, name: str) -> None:
        self._send({"method": "ms.remote.control",
                    "params": {"Cmd": "Click", "DataOfCmd": name, "Option": "false", "TypeOfRemote": "SendRemoteKey"}})

    def key(self, code: int) -> None:
        if code == Keycode.MEDIA_PLAY_PAUSE:
            self._playing = not self._playing
            return self.send_key("KEY_PLAY" if self._playing else "KEY_PAUSE")
        name = SAMSUNG_KEYS.get(code)
        if not name:
            raise TvControlError("Bu tugma Samsung TV'da yo'q")
        self.send_key(name)

    def text(self, value: str, enter: bool = False) -> None:
        self._send({"method": "ms.remote.control",
                    "params": {"Cmd": base64.b64encode(value.encode()).decode(), "DataOfCmd": "base64",
                               "TypeOfRemote": "SendInputString"}})
        self._send({"method": "ms.remote.control", "params": {"TypeOfRemote": "SendInputEnd"}})
        if enter:
            self.send_key("KEY_ENTER")

    def apps(self) -> list[tuple[str, str]]:
        with self._lock:
            self._send({"method": "ms.channel.emit", "params": {"event": "ed.installedApp.get", "to": "host"}})
            for _ in range(20):
                msg = self._recv()
                if msg.get("event") == "ed.installedApp.get":
                    items = msg.get("data", {}).get("data", []) or []
                    self._app_types = {a.get("appId"): a.get("app_type", 2) for a in items}
                    return sorted(((a.get("name") or a.get("appId", ""), a.get("appId", "")) for a in items
                                   if a.get("appId")), key=lambda t: t[0].lower())
            return []

    def launch(self, app_id: str) -> None:
        kind = "NATIVE_LAUNCH" if getattr(self, "_app_types", {}).get(app_id) == 4 else "DEEP_LINK"
        self._send({"method": "ms.channel.emit",
                    "params": {"event": "ed.apps.launch", "to": "host",
                               "data": {"appId": app_id, "action_type": kind}}})

    def power_off(self) -> None:
        self.send_key("KEY_POWER")

    def screenshot(self, fetch=None) -> bytes:
        raise TvControlError("Samsung TV ekran rasmini bermaydi")


def make_client(platform: str, ip: str, key: str = "", **kw) -> TvClient:
    if platform == "lg":
        return WebOsTv(ip, key, **kw)
    if platform == "samsung":
        return SamsungTv(ip, key, **kw)
    raise TvControlError(f"Bu turdagi TV'ni boshqarib bo'lmaydi: {platform}")
