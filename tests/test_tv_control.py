"""1.4.6: webOS (LG, Ziffler) va Samsung TV pulti — protokol soxta WebSocket bilan, oyna soxta mijoz bilan."""

import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core import tv_control as tc  # noqa: E402
from core.control_protocol import Keycode  # noqa: E402


class FakeWs:
    """websocket-client o'rniga: send() larni yozib boradi, recv() — navbatdagi javob (yoki funksiya)."""

    def __init__(self, url, replies=()):
        self.url, self.sent, self.replies, self.timeout, self.closed = url, [], list(replies), None, False

    def send(self, data):
        self.sent.append(data)

    def recv(self):
        if not self.replies:
            raise TimeoutError("timeout")
        r = self.replies.pop(0)
        return r(self) if callable(r) else json.dumps(r)

    def settimeout(self, t):
        self.timeout = t

    def close(self):
        self.closed = True


def echo_ok(payload=None):
    """Oxirgi yuborilgan so'rovning id'si bilan javob qaytaradi."""
    def reply(ws):
        rid = json.loads(ws.sent[-1])["id"]
        return json.dumps({"type": "response", "id": rid, "payload": {"returnValue": True, **(payload or {})}})
    return reply


class Connector:
    def __init__(self, plan):
        self.plan, self.opened = plan, []      # plan: url-prefiks -> FakeWs yoki Exception

    def __call__(self, url, timeout):
        for prefix, target in sorted(self.plan.items(), key=lambda kv: -len(kv[0])):   # eng aniq prefiks
            if url.startswith(prefix):
                if isinstance(target, Exception):
                    raise target
                target.url = url
                self.opened.append(url)
                return target
        raise ConnectionRefusedError(url)


class TestWebOs(unittest.TestCase):
    def test_first_pairing_prompt_then_key(self):
        main = FakeWs("", [{"type": "response", "id": "register_0", "payload": {"pairingType": "PROMPT"}},
                           {"type": "registered", "id": "register_0", "payload": {"client-key": "KEY123"}}])
        conn = Connector({"wss://192.168.1.19:3001": ConnectionRefusedError("tls"), "ws://192.168.1.19:3000": main})
        tv = tc.WebOsTv("192.168.1.19", connect=conn)
        prompts = []
        self.assertEqual(tv.connect(on_prompt=lambda: prompts.append(1)), "KEY123")
        self.assertEqual(prompts, [1])                                     # TV'da ruxsat so'raldi
        self.assertEqual(conn.opened, ["ws://192.168.1.19:3000/"])        # wss bo'lmasa — ws
        reg = json.loads(main.sent[0])
        self.assertEqual((reg["type"], reg["payload"]["pairingType"]), ("register", "PROMPT"))
        self.assertNotIn("client-key", reg["payload"])

        pointer = FakeWs("")
        conn.plan["ws://192.168.1.19:3000/resources"] = pointer
        main.replies.append(echo_ok({"socketPath": "ws://192.168.1.19:3000/resources/abc/netinput.pointer.sock"}))
        tv.key(Keycode.DPAD_UP)
        tv.key(Keycode.DPAD_CENTER)
        self.assertEqual(pointer.sent, ["type:button\nname:UP\n\n", "type:button\nname:ENTER\n\n"])

    def test_saved_key_sent_and_requests_matched_by_id(self):
        main = FakeWs("", [{"type": "registered", "id": "register_0", "payload": {"client-key": "KEY123"}}])
        tv = tc.WebOsTv("192.168.1.19", "KEY123", connect=Connector({"wss://": main}))
        tv.connect(on_prompt=lambda: self.fail("saqlangan kalit bilan ruxsat so'ralmasligi kerak"))
        self.assertEqual(json.loads(main.sent[0])["payload"]["client-key"], "KEY123")
        main.replies += [{"type": "response", "id": "boshqa", "payload": {}},          # begona xabar — o'tkaziladi
                         echo_ok({"launchPoints": [{"id": "youtube.leanback.v4", "title": "YouTube"},
                                                   {"id": "netflix", "title": "Netflix"}]})]
        self.assertEqual(tv.apps(), [("Netflix", "netflix"), ("YouTube", "youtube.leanback.v4")])
        main.replies.append(echo_ok())
        tv.text("salom", enter=False)
        self.assertEqual(json.loads(main.sent[-1])["payload"], {"text": "salom", "replace": 0})

    def test_denied_and_unreachable(self):
        main = FakeWs("", [{"type": "error", "id": "register_0", "error": "403 User denied access"}])
        with self.assertRaisesRegex(tc.TvControlError, "ruxsat berilmadi"):
            tc.WebOsTv("1.2.3.4", connect=Connector({"wss://": main})).connect()
        with self.assertRaisesRegex(tc.TvControlError, "TV yoqilganmi"):
            tc.WebOsTv("1.2.3.4", connect=Connector({})).connect()

    def test_no_answer_to_prompt(self):
        main = FakeWs("", [])
        with self.assertRaisesRegex(tc.TvControlError, "tasdiqlanmadi"):
            tc.WebOsTv("1.2.3.4", connect=Connector({"wss://": main})).connect(prompt_timeout=0.01)

    def test_screenshot(self):
        main = FakeWs("", [{"type": "registered", "id": "register_0", "payload": {"client-key": "K"}},
                           echo_ok({"imageUri": "http://192.168.1.19:3000/resources/x/capture.jpg"})])
        tv = tc.WebOsTv("192.168.1.19", connect=Connector({"wss://": main}))
        tv.connect()
        self.assertEqual(tv.screenshot(fetch=lambda url: url.encode()), b"http://192.168.1.19:3000/resources/x/capture.jpg")


class TestSamsung(unittest.TestCase):
    def test_token_keys_text(self):
        main = FakeWs("", [{"event": "ms.channel.connect", "data": {"token": "98765"}}])
        conn = Connector({"wss://192.168.1.50:8002": main})
        tv = tc.SamsungTv("192.168.1.50", connect=conn)
        prompts = []
        self.assertEqual(tv.connect(on_prompt=lambda: prompts.append(1)), "98765")
        self.assertEqual(prompts, [1])
        self.assertIn("name=" + base64.b64encode(b"myscrcpy").decode(), conn.opened[0])
        tv.key(Keycode.BACK)
        tv.key(Keycode.VOLUME_UP)
        self.assertEqual([json.loads(m)["params"]["DataOfCmd"] for m in main.sent], ["KEY_RETURN", "KEY_VOLUP"])
        tv.text("kino")
        self.assertEqual(json.loads(main.sent[-2])["params"]["Cmd"], base64.b64encode(b"kino").decode())
        with self.assertRaises(tc.TvControlError):
            tv.key(Keycode.MEDIA_NEXT)                                    # Samsung'da yo'q

    def test_saved_token_in_url_and_unauthorized(self):
        main = FakeWs("", [{"event": "ms.channel.unauthorized"}])
        conn = Connector({"wss://": main})
        with self.assertRaisesRegex(tc.TvControlError, "ruxsat berilmadi"):
            tc.SamsungTv("192.168.1.50", "TOK", connect=conn).connect()
        self.assertIn("&token=TOK", conn.opened[0])

    def test_supported_keys(self):
        self.assertNotIn(int(Keycode.MEDIA_NEXT), tc.supported_keys("lg"))
        self.assertIn(int(Keycode.DPAD_CENTER), tc.supported_keys("samsung"))
        self.assertIn(int(Keycode.MEDIA_PLAY_PAUSE), tc.supported_keys("lg"))
        with self.assertRaises(tc.TvControlError):
            tc.make_client("other", "1.2.3.4")


class FakeClient(tc.TvClient):
    platform = "lg"
    can_screenshot = True

    def __init__(self):
        self.keys, self.texts, self.launched, self.closed = [], [], [], False

    def connect(self, on_prompt=None):
        on_prompt and on_prompt()
        return "KEY-1"

    def key(self, code):
        self.keys.append(code)

    def text(self, value, enter=False):
        self.texts.append((value, enter))

    def apps(self):
        return [("YouTube", "youtube")]

    def launch(self, app_id):
        self.launched.append(app_id)

    def screenshot(self, fetch=None):
        raise tc.TvControlError("Bu TV ekran rasmini bermaydi")

    def close(self):
        self.closed = True


class TestWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tempfile
        from PyQt6.QtCore import QSettings
        from PyQt6.QtWidgets import QApplication
        cls.tmp = tempfile.TemporaryDirectory()
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls.tmp.name)
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def wait(self, cond, ms=2000):
        from PyQt6.QtCore import QDeadlineTimer
        t = QDeadlineTimer(ms)
        while not cond() and not t.hasExpired():
            self.app.processEvents()
        self.assertTrue(cond())

    def test_connect_keys_text_apps(self):
        from PyQt6.QtCore import QSettings
        from ui.tv_control_window import TvControlWindow, settings_key
        settings = QSettings(os.path.join(self.tmp.name, "t.ini"), QSettings.Format.IniFormat)
        client = FakeClient()
        win = TvControlWindow("lg", "192.168.1.19", "webOS TV", settings, client=client)
        self.assertFalse(win.remote.isEnabled())                          # ulanmaguncha o'chiq
        self.assertTrue(win.remote.buttons[int(Keycode.MEDIA_NEXT)].isHidden())     # webOS'da yo'q — yashirin
        win.show()
        win.start()
        self.wait(lambda: win.connected and win.apps_combo.count() == 2)
        self.assertEqual(settings.value(settings_key("192.168.1.19")), "KEY-1")
        self.assertTrue(win.preview.isHidden())                           # ekran rasmi yo'q — ko'rinish yashirin
        win.remote.buttons[int(Keycode.DPAD_LEFT)].click()
        win.text_edit.setText("salom")
        win._send_text()
        win._launch_selected(1)
        self.wait(lambda: client.keys and client.texts and client.launched)
        self.assertEqual((client.keys, client.texts, client.launched),
                         ([int(Keycode.DPAD_LEFT)], [("salom", True)], ["youtube"]))
        win.close()
        self.wait(lambda: client.closed)

    def test_failure_shows_retry(self):
        from ui.tv_control_window import TvControlWindow
        client = FakeClient()
        client.connect = lambda on_prompt=None: (_ for _ in ()).throw(tc.TvControlError("TV'ga ulanib bo'lmadi"))
        win = TvControlWindow("lg", "192.168.1.19", client=client)
        win.show()
        win.start()
        self.wait(lambda: not win.retry_btn.isHidden())
        self.assertIn("ulanib bo'lmadi", win.status.text())
        win.close()


if __name__ == "__main__":
    unittest.main()
