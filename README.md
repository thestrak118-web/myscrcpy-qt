# myscrcpy-qt

Android telefon va **Android TV** ekranini kompyuterda ko'rsatish va boshqarish uchun shaxsiy dastur.
Python 3 + PyQt6 (OpenGL) + PyAV, telefon tomonida rasmiy `scrcpy-server` **v4.1**.

## O'rnatish (Kali Linux)

```bash
# majburiy
sudo apt install adb python3-pyqt6 python3-av python3-numpy
# ixtiyoriy: tizim scrcpy-server'i (bo'lmasa loyihadagi assets/scrcpy-server ishlatiladi)
sudo apt install scrcpy && sudo /usr/libexec/scrcpy-update-server
```

`python3-av` o'rniga virtual muhit ham bo'ladi:

```bash
python3 -m venv --system-site-packages .venv && .venv/bin/pip install av
```

Telefonda: **Dasturchilar uchun → USB debugging** va (Xiaomi'da) **USB debugging (Xavfsizlik sozlamalari)**.

## Ishga tushirish

```bash
./run.sh                         # oyna ochiladi, qurilmani tanlab «Ulanish»
./run.sh --connect               # birinchi qurilmaga avtomatik ulanish
./run.sh -c -m 1280 -b 8M --max-fps 60
./run.sh -s 192.168.1.20:5555 -c # Wi-Fi orqali
./run.sh -s 192.168.1.30:5555 -c # Android TV (tarmoq orqali)
./run.sh --all                   # har bir ulangan telefon — alohida oynada
./run.sh --x11                   # X11 rejimi («har doim ustida» Wayland'da ishlamaydi)
```

## Arxitektura

```
main.py                    argumentlar, QApplication, qorong'i mavzu
core/adb_manager.py        adb: qurilmalar, Wi-Fi (connect / pair / tcpip), TV'ni aniqlash, push, install, forward
core/discovery.py          tarmoqdan avtomatik topish: adb mDNS + 5555-port (ADB CNXN tekshiruvi bilan)
core/tv_finder.py          «TV qidirish»: mDNS (Android TV pult, Cast, ADB), SSDP/DIAL, 6466/8009 portlar
core/session.py            scrcpy-server'ni yuklash, tunnel, video/ovoz/boshqaruv soketlari (TCP_NODELAY)
core/stream_decoder.py     QThread: 12 baytli sarlavhalar -> PyAV (LOW_DELAY) -> QImage, kadr tashlash
core/control_protocol.py   boshqaruv xabarlari + telefondan keladigan xabarlar (clipboard)
core/audio_player.py       telefon ovozi (raw PCM -> pw-play / paplay / aplay), kechikish nazorati
core/macro.py              makro yozish/saqlash (JSON) va ijro etish
core/unlock.py             qulf holati, PIN bilan ochish, GNOME Keyring'da saqlash
ui/main_window.py          ulanish paneli, yon panel, menyu, drag-and-drop, klaviatura, bir nechta oyna
ui/logcat_window.py        jonli logcat: paket/daraja/qidiruv filtri, crash/ANR ajratish, saqlash
ui/dialogs.py              ilovani ochish va makroni ijro etish dialoglari
ui/tv_remote.py            TV pulti paneli (D-pad, OK, Orqaga, Menyu, ovoz, media, kanal)
ui/tv_search.py            «TV qidirish» oynasi: qidiruv bosqichlari, topilgan TV'lar, holati va «Ulash» tugmasi
ui/widgets.py              aylanuvchi «kutilmoqda» belgisi (Spinner)
core/tv_control.py         webOS (SSAP) va Samsung pult protokollari (Qt'siz)
ui/tv_control_window.py    «TV pulti» oynasi: webOS / Samsung TV
ui/pair_dialog.py          «Telefonni Wi-Fi orqali juftlash»: QR kod yoki 6 xonali kod, port mDNS'dan
ui/video_widget.py         QOpenGLWidget: GPU'da masshtablash, sichqoncha -> telefon koordinatalari
ui/icons.py, ui/theme.py   QPainter ikonkalar, dark mode
tests/                     protokol testlari (scrcpy'ning rasmiy test vektorlari asosida)
assets/scrcpy-server       rasmiy v4.1 server (SHA256 tekshirilgan)
```

```
telefon: scrcpy-server ──H.264──► adb forward ──TCP──► StreamDecoder (QThread) ──► VideoWidget (OpenGL)
kompyuter: sichqoncha/klaviatura ──► control_protocol ──TCP──► scrcpy-server ──► Android InputManager
```

Kechikishni kamaytirish uchun:
- `TCP_NODELAY` ikkala soketda ham;
- dekoder `LOW_DELAY` rejimida va frame-threading'siz;
- soketda keyingi kadr to'liq kelib turgan bo'lsa, joriy kadr chizilmaydi;
- `update()` chaqiruvlari birlashadi, shuning uchun ekranga faqat eng so'nggi kadr chiqadi;
- vsync o'chirilgan (`swapInterval 0`).

## Boshqaruv

| Amal | Natija |
|---|---|
| Chap tugma / sudrash | tap / swipe (real vaqtda) |
| O'ng tugma, Esc | Orqaga (ekran o'chiq bo'lsa yoqadi) |
| O'rta tugma | Bosh ekran |
| G'ildirak | aylantirish |
| Klaviatura | matn; o'zbekcha `‘` va kirill clipboard orqali joylanadi |
| Ctrl+V | kompyuter clipboard'ini telefonga joylash |
| Ctrl+A/C/X/Z… | telefonga Ctrl kombinatsiyasi |
| Faylni oynaga tashlash | `.apk` → o'rnatiladi, boshqalar → `/sdcard/Download/` |

Yon panel: panel, Orqaga, Bosh ekran, Oxirgi ilovalar, Ovoz +/−, Ekranni o'chirish/yoqish, Skrinshot
(`~/Pictures/myscrcpy/`), **Logcat**, **● Makro yozish**, **⋯ menyu**, Quvvat.

`⋯` menyusi: Ilovani ochish, Makroni ijro etish/to'xtatish, Ekranni burish, Oynani videoga moslash,
Kompyuterda ovozni o'chirish, To'liq ekran (**F11**), Har doim ustida, Yangi oyna.

Panel → **Qo'shimcha**: Ovoz, Bosishlarni ko'rsatish, **Bufer** (clipboard sinxron).

**Ulanmagan paytdagi ekran** (1.4.0): o'rtada holatga mos rasm va yo'riqnoma — «Qurilma topilmadi»
(qanday ulash), «Ruxsat kutilmoqda» (telefonda tasdiqlash), «Ulanmoqda…» (aylanuvchi belgi),
«Ulanib bo'lmadi» / «Aloqa uzildi» (sabab + «Qayta ulanish»). Qurilma tayyor bo'lsa — katta **«Ulanish»**
tugmasi yoki **Enter**. Holat qatoridagi nuqta: kulrang — ulanmagan, sariq — ulanmoqda/ruxsat kutilmoqda,
yashil — ulangan, qizil — xato. Ulanmaganda yon paneldagi telefon tugmalari xira (bosib bo'lmaydi);
qurilmalar ro'yxatida USB / Wi-Fi / TV ikonkalari.

![Ulanmagan paytdagi oyna](docs/screenshot.png)

## Wi-Fi tezligi

**Avtomatik tez rejim** (tugma yo'q, doim ishlaydi): qurilma Wi-Fi orqali ulanganda o'lcham ≤ 1920 px,
bitreyt ≤ 8 Mb/s, ≤ 60 fps bo'ladi (tanlangan sozlama kichikroq bo'lsa — o'zgarmaydi). USB'ga ta'sir qilmaydi.
Rejim qo'llanganda video ostidagi ma'lumot qatorida **⚡Wi-Fi** belgisi ko'rinadi.

**Silliq ko'rsatish** (1.3.5, Wi-Fi'da avtomatik): adb har bir paket uchun telefondan javob kutadi, shuning
uchun Wi-Fi'da kadrlar RTT (15–50 ms) bo'yicha to'da-to'da keladi. Avval to'dadagi oxirgi kadrdan boshqalari
tashlanardi (ekranda 60 o'rniga 20–50 fps). Endi Wi-Fi'da hech bir kadr tashlanmaydi: har biri telefondagi
vaqti (PTS) bo'yicha tekis ko'rsatiladi. Bufer avtomatik — so'nggi 2 s tebranishining 95-persentili, ko'pi
bilan 150 ms (shu qadar qo'shimcha kechikish evaziga harakat tekis). USB'da — avvalgidek eng kam kechikish.
Ekran qimirlamasa telefon yangi kadr yubormaydi (har 100 ms bir xil kadrni takrorlaydi) — ma'lumot qatorida
fps o'rniga «ekran tinch» yoziladi. Har soniyalik statistika: `~/.cache/myscrcpy/video_stats.log`.
Ulanganda qurilma **2.4 GHz** Wi-Fi'da bo'lsa, holat qatorida 5 GHz'ga o'tish maslahati chiqadi.

O'lchov (Galaxy Note20 Ultra, 2.4 GHz, Wi-Fi ADB ~28 Mbit/s; RESET_VIDEO → to'liq kadr yetib kelishi):

| Sozlama | Kadr yetib kelishi (median / max) | PC dekodlash |
|---|---|---|
| Asl 1440×3088, 16M, 120fps | 418 / 793 ms | 19.9 ms/kadr — 60 fps'ga ulgurmaydi |
| **1920 px, 8M, 60fps (Wi-Fi avtomatik)** | **185 / 384 ms** | 9.2 ms/kadr |
| 1280 px, 6M, 60fps | 184 / 333 ms | 5.0 ms/kadr |
| H.265 1920 px, 6M | 184 / 418 ms | 14.8 ms/kadr — foyda yo'q, shuning uchun H.264 |

Qo'shimcha maslahatlar: telefon ekrani 60 Hz bo'lsa 120 fps hech narsa bermaydi; eng katta yutuq — telefonni
routerning **5 GHz** tarmog'iga ulash; USB kabel Wi-Fi'dan doim tezroq.

## Android TV

**TV'da bir marta sozlash:** Sozlamalar → Qurilma sozlamalari → Haqida → «Build» ni 7 marta bosing →
«Dasturchilar uchun» → **USB debugging** (ba'zi TV'larda «Tarmoq orqali nosozliklarni tuzatish») ni yoqing.
Android 11+ / Google TV'da «Simsiz nosozliklarni tuzatish» ham ishlaydi.

**TV qidirish** (asosiy paneldagi tugma) — tarmoqdagi televizorlarni **ADB yoqilmagan bo'lsa ham** topadi:
- mDNS (`_androidtvremote2` — har bir Android TV / Google TV'da bor, `_googlecast`, `_adb-tls-connect`, `_adb`),
  SSDP/DIAL (Samsung, LG, Sony, Fire TV...; nomi UPnP tavsifidan, faqat javob bergan IP'dan), 6466/8009 portlar;
- har bir TV uchun holat: ✅ ADB yoqilgan → «Ulash» (TV'da ruxsat berilishi bilan ko'rsatish o'zi boshlanadi),
  ⏳ ruxsat kutilmoqda, ⚠ Android TV lekin ADB o'chiq (yo'riqnoma), ✖ Samsung/LG — Android emas;
- hech narsa topilmasa — sabablar ro'yxati (TV o'chiq, boshqa Wi-Fi, mehmon tarmog'i, AP isolation);
- qidiruv paytida bosqichlar ko'rinadi (ADB porti → TV xizmatlari → nomlar); har bir qatorda rangli holat
  belgisi; Samsung / webOS TV uchun maslahat — telefon ekranini TV'ga «Smart View» orqali chiqarish;
  «Android TV'da ADB'ni yoqish» yo'riqnomasi faqat kerak bo'lganda (TV yo'q yoki ADB o'chiq) o'zi ochiladi.
  Boshqa qurilma ko'rsatilayotgan bo'lsa, TV yangi oynada ochiladi.

**Fonda avtomatik ulanish** (`Wi-Fi ▾` → «Avtomatik topish», standart holatda yoqilgan):
- dastur ochilganda, keyin ulanmagan paytda har 30 soniyada va **⟳** bosilganda fonda qidiradi;
- `adb mdns services` (Android 11+ simsiz nosozliklarni tuzatish) va kompyuter turgan /24 tarmoqda 5555-port;
- ochiq portga ADB `CNXN` paketi yuboriladi — faqat haqiqiy ADB javob bersa `adb connect` qilinadi
  (bu tekshiruv TV'da oyna chiqarmaydi); faqat xususiy tarmoq va default route interfeysi (docker/VPN emas);
- birinchi ulanishda TV ekranida «Nosozliklarni tuzatishga ruxsat berilsinmi?» chiqadi — pult bilan tasdiqlang
  («Har doim ruxsat berish» belgilansa, keyingi safar so'ralmaydi). Rad etilgan manzilga 5 daqiqa qayta urinilmaydi.

**`Wi-Fi ▾` menyusi (1.4.4 — ixcham):** bitta manzil qatori + «Ulash», ostida «Tarmoqdan qidirish»,
«USB → Wi-Fi», «Avtomatik topish» va «Qo'shimcha ▸» (kod / QR bilan juftlash, barcha portlarni tekshirish).
«Ulash» o'zi hal qiladi: port yozilmasa 5555; telefon juftlanmagan bo'lsa — juftlash oynasi ochiladi; ulangach
ko'rsatish darhol boshlanadi. Uzun yo'riqnoma menyudan olib tashlandi — TV uchun u «TV qidirish» oynasida.

**Juftlash oynasi (1.4.5 — ixcham):** chapda QR kod, o'ngda bitta jumla; telefondagi yo'l faqat «Qayerda? ▸» bosilganda ochiladi; pastda «Kod bilan» havolasi (6 xonali kod sahifasi).

### Telefon Wi-Fi orqali, USB'siz (Android 11+, masalan Xiaomi) — 1.4.3

Telefonda: Sozlamalar → (Xiaomi: Qo'shimcha sozlamalar →) Dasturchilar uchun → **Simsiz nosozliklarni tuzatish**.
Bu rejimda telefon **tasodifiy portda** (masalan 46201) kutadi va o'zini mDNS orqali e'lon qiladi:
- dastur endi o'zining mDNS so'rovi bilan ham qidiradi (ba'zi kompyuterlarda `adb mdns services` bo'sh qaytadi —
  avval shu sababli telefon umuman topilmasdi) — ⟳ va har 30 soniyadagi avtomatik qidiruvda ~4 s;
- topilgan, lekin juftlanmagan telefon ro'yxatda **«192.168.1.15 — juftlash kerak»** bo'lib chiqadi va
  **juftlash oynasi** ochiladi: **QR kod** (telefonda «QR kod bilan qurilmani juftlash» → skanerlash — hech narsa
  yozilmaydi) yoki **6 xonali kod** (IP:port telefon oynasidan o'zi to'ldiriladi). Bir marta juftlangach o'zi ulanadi.
  QR uchun `python3-qrcode` kerak (bo'lmasa faqat kod bilan).

**Barcha portlarni tekshirish** (`Wi-Fi ▾` → «Qo'shimcha» yoki «TV qidirish» oynasida) — mDNS ham topmasa: tarmoqdagi tirik
qurilmalarning **barcha portlari (1–65535)** tekshiriladi va har bir ochiq portga ADB `CNXN` yuborib ko'riladi.
Avval har bir qurilmaga 16 ta port bilan «yopiq portga javob beradimi» sinovi: Android darhol RST qaytaradi,
Windows kompyuterlari paketni tashlab yuboradi — ular o'tkazib yuboriladi (o'lchov: 13 qurilma to'liq — 233 s,
shu saralash bilan — 34 s). Router va o'zimiz tekshirilmaydi; faqat xususiy tarmoqda.

Telefonda hech qanday tarmoq ADB'si yoqilmagan bo'lsa (faqat USB debugging), unda tarmoqda ochiq ADB porti
umuman bo'lmaydi — hech qanday skaner topa olmaydi. Unda: «Simsiz nosozliklarni tuzatish» ni yoqing yoki USB bilan
ulab «USB → Wi-Fi» bosing.

### Samsung (Tizen) va webOS (LG, Ziffler...) televizorlar — TV pulti (1.4.6)

Bu televizorlar Android emas: ADB yo'q, shuning uchun ekranini uzatib bo'lmaydi. Lekin ular rasmiy ilovalari
uchun tarmoq orqali pult API'sini ochib qo'ygan — myscrcpy shundan foydalanadi:
«TV qidirish» → TV qatorida **«Pult»** → alohida «TV pulti» oynasi:
- yo'nalish tugmalari / OK / orqaga / bosh ekran / menyu, ovoz, kanal, ijro / pauza, o'tkazish;
- klaviatura: strelkalar, Enter, Esc / Backspace (orqaga), Home, +/− (ovoz), PageUp/PageDown (kanal), Space;
- **ilovani ochish** (TV'dagi ilovalar ro'yxati), **matn yozish** (TV'da klaviatura ochiq bo'lsa), TV'ni o'chirish;
- webOS ekran rasmini bersa — oynada TV ekranining ko'rinishi (har 1,2 s); bermasa yashirin.

Birinchi ulanishda TV ekranida ruxsat so'raladi — pult bilan «Ruxsat berish» ni tanlang; kalit saqlanadi,
keyingi safar so'ralmaydi. Protokollar: webOS — SSAP (wss :3001 / ws :3000), Samsung — wss :8002 / ws :8001.
`python3-websocket` kerak (deb'da tavsiya etilgan).

**TV'ni aniqlash:** `ro.build.characteristics=tv` yoki `android.software.leanback` / `android.hardware.type.television`.
Ro'yxatda TV televizor ikonkasi bilan ko'rinadi; ulanganda sarlavhada `[TV]` va video ostida **TV pulti** chiqadi.

| TV pulti | Klaviatura |
|---|---|
| ◀ ▲ ▼ ▶ (bosib tursa takrorlanadi), **OK** (`DPAD_CENTER`) | strelkalar, Enter |
| Orqaga, Bosh ekran, Menyu, Sozlamalar | Esc / o'ng tugma, o'rta tugma |
| Ovoz −, Ovozsiz, Ovoz + | — |
| Oldingi, ⏪, Ijro/pauza, ⏩, Keyingi | — |
| CH+ / CH− (efir TV bo'lsa) | — |

Pultni yashirish/ko'rsatish: `⋯` → «TV pulti» yoki **F9** (telefonda ham D-pad sinovi uchun ishlaydi).

## QA uchun

- **Logcat** — paket nomini yozing, **«Ekrandagi ilova»** ni bosing (telefonda ochiq ilova filtrga qo'yiladi)
  yoki «Ilovani ochish» orqali oching — filtr avtomatik qo'yiladi. Filtrsiz butun tizim logi (shovqin) chiqadi.
  Qator ko'rinishi ixcham: `vaqt  D  Teg: xabar` — daraja rangli nishon, teg ko'k; «Ko'rinish ▾» → uzun qatorlarni
  o'rash (standart holatda yoqilgan) yoki to'liq format (sana, PID, TID). «Oxiriga ergashish» yuqoriga aylantirsangiz
  o'zi to'xtaydi, pastga tushsangiz qayta yoqiladi. Crash va ANR qizil fonda, sonlari pastda, holat qatorida
  ogohlantirish. «Saqlash» — to'liq formatda, `~/Documents/myscrcpy/`. Oyna doim ekranga sig'adi.
- **Makro** — ● bosib harakatlarni bajaring, yana ● — `~/Documents/myscrcpy/macros/*.json` ga saqlanadi.
  Ijro: tezlik (0.25–8×) va takrorlash soni. Koordinatalar nisbiy — boshqa sifatda ham ishlaydi.
- **Ilovani ochish** — paket nomi bo'yicha (avtomatik to'ldirish), ixtiyoriy force-stop bilan toza ishga tushirish.

## Qulfni PIN bilan ochish

Yon paneldagi qulf tugmasi (yoki `⋯` → «Qulfni ochish (PIN kiritish)...»): ekranni uyg'otadi, yuqoriga suradi,
PIN'ni kiritadi va Enter bosadi. PIN **GNOME Keyring**'da shifrlangan holda saqlanadi (faqat qulf haqiqatan
ochilgandan keyin), makro/log/holat qatoriga yozilmaydi. Faqat **bitta urinish** qilinadi; saqlangan PIN ishlamasa,
u o'chiriladi — telefon noto'g'ri urinishlar tufayli bloklanmaydi. «Ulanganda avtomatik ochish» ixtiyoriy.

## Testlar

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Cheklovlar

- Faqat scrcpy-server **4.x** (protokol versiyalar orasida o'zgaradi). Boshqa versiya topilsa, loyihadagi nusxa ishlatiladi.
- Ovoz Android 11+ da ishlaydi; kompyuterda `pw-play`, `paplay` yoki `aplay` bo'lishi kerak.
- Faqat **Android TV / Google TV** (Sony, TCL, Xiaomi Mi TV/Box, Chromecast, Nvidia Shield...). Samsung (Tizen),
  LG (webOS) kabi Android bo'lmagan televizorlarda ADB yo'q — ular bilan ishlamaydi.
- DRM bilan himoyalangan video (Netflix, YouTube Premium...) uzatishda qora ko'rinishi mumkin — bu Android cheklovi.
- 4K TV'da «Asl» o'lcham kodlovchiga og'ir — 1280/1920 px tavsiya etiladi.
- GNOME Wayland'da «Har doim ustida» uchun: sarlavhada o'ng tugma → «Har doim ustida», yoki `--x11`.

## Litsenziya

MIT — `LICENSE`. `assets/scrcpy-server` — o'zgartirilmagan rasmiy scrcpy v4.1 relizi (Genymobile, Romain Vimont), Apache License 2.0: https://github.com/Genymobile/scrcpy
