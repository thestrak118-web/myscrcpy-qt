#!/usr/bin/env bash
# myscrcpy .deb paketini yig'ish:  ./packaging/build-deb.sh
# Natija: dist/myscrcpy_<versiya>_all.deb   O'rnatish: sudo apt install ./dist/myscrcpy_<versiya>_all.deb
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PKG=myscrcpy
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/main.py")"
[ -n "$VERSION" ] || { echo "main.py da __version__ topilmadi" >&2; exit 1; }

BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
D="$BUILD/${PKG}_${VERSION}_all"
LIB="$D/usr/lib/$PKG"

# --- dastur fayllari
install -Dm644 "$ROOT/main.py" "$LIB/main.py"
for f in "$ROOT"/core/*.py "$ROOT"/ui/*.py; do
    rel="${f#"$ROOT"/}"
    install -Dm644 "$f" "$LIB/$rel"
done
install -Dm644 "$ROOT/assets/scrcpy-server"         "$LIB/assets/scrcpy-server"
install -Dm644 "$ROOT/assets/scrcpy-server.version" "$LIB/assets/scrcpy-server.version"
install -Dm644 "$ROOT/assets/myscrcpy.svg"          "$LIB/assets/myscrcpy.svg"

# --- ishga tushirgich, menyu, ikonka, hujjatlar
install -Dm755 /dev/stdin "$D/usr/bin/$PKG" <<'EOF'
#!/bin/sh
exec /usr/bin/python3 /usr/lib/myscrcpy/main.py "$@"
EOF
install -Dm644 "$ROOT/packaging/myscrcpy.desktop" "$D/usr/share/applications/myscrcpy.desktop"
install -Dm644 "$ROOT/assets/myscrcpy.svg"        "$D/usr/share/icons/hicolor/scalable/apps/myscrcpy.svg"
install -Dm644 "$ROOT/README.md"                  "$D/usr/share/doc/$PKG/README.md"
install -Dm644 "$ROOT/packaging/copyright"        "$D/usr/share/doc/$PKG/copyright"

# --- DEBIAN boshqaruv fayllari
mkdir -p "$D/DEBIAN"
SIZE="$(du -sk "$D/usr" | cut -f1)"
cat > "$D/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.10), python3-pyqt6, python3-av (>= 12), python3-numpy, adb
Recommends: python3-keyring, python3-qrcode, python3-websocket
Suggests: scrcpy
Installed-Size: $SIZE
Maintainer: myscrcpy <myscrcpy@localhost>
Description: Android ekranini kompyuterda ko'rsatish va boshqarish
 PyQt6 (OpenGL) va PyAV asosidagi past kechikishli scrcpy mijozi.
 Telefon tomonida rasmiy scrcpy-server v4.1 ishlatiladi (paket ichida).
 .
 Imkoniyatlar: sichqoncha va klaviatura bilan boshqarish, USB va Wi-Fi ADB
 (Wi-Fi avtomatik tez rejim: <=1920 px, <=8 Mb/s, <=60 fps; silliq 60 fps ko'rsatish; 2.4 GHz ogohlantirishi),
 Android TV: «TV qidirish» (mDNS, SSDP/DIAL — ADB o'chiq bo'lsa ham topadi),
 fonda avtomatik ulanish (mDNS + 5555-port), kod bilan juftlash,
 TV'ni avtomatik aniqlash va TV pulti (D-pad, OK, media, kanal),
 yon panel (Orqaga, Bosh ekran, ovoz, ekranni o'chirish, skrinshot),
 faylni oynaga tashlash (.apk o'rnatiladi, boshqalari Download'ga).
EOF

cat > "$D/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    python3 -m compileall -q /usr/lib/myscrcpy >/dev/null 2>&1 || true
fi
EOF
cat > "$D/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
find /usr/lib/myscrcpy -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
EOF
chmod 755 "$D/DEBIAN/postinst" "$D/DEBIAN/prerm"

# --- yig'ish
find "$D" -type d -exec chmod 755 {} +
mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/${PKG}_${VERSION}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$D" "$OUT" >/dev/null
echo "Tayyor: $OUT ($(du -h "$OUT" | cut -f1))"
