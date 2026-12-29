#!/bin/bash
# Builds the Linux packages into dist/.
#   bash packaging/linux/build.sh            .deb and AppImage
#   bash packaging/linux/build.sh deb        only the .deb
#   bash packaging/linux/build.sh appimage   only the AppImage
# Missing build tools are installed with apt. Build the AppImage on the oldest Ubuntu it should run on.
set -euo pipefail
cd "$(dirname "$0")/../.."
WHAT="${1:-all}"
PY="${PYTHON:-python3}"
VERSION="$(sed -n 's/^VERSION = "\(.*\)".*/\1/p' src/timelapse_maker.py)"
PKG=satdump-timelapse
HERE=packaging/linux
mkdir -p build dist

build_deb() {
    local root=build/deb
    rm -rf "$root"
    install -d "$root/DEBIAN"
    install -Dm644 src/timelapse_maker.py "$root/usr/share/$PKG/timelapse_maker.py"
    sed -i 's/\r$//' "$root/usr/share/$PKG/timelapse_maker.py"
    install -Dm644 src/assets/icon.png "$root/usr/share/$PKG/assets/icon.png"
    install -Dm644 src/assets/icon.png "$root/usr/share/icons/hicolor/256x256/apps/$PKG.png"
    install -Dm644 "$HERE/$PKG.desktop" "$root/usr/share/applications/$PKG.desktop"
    install -Dm644 LICENSE "$root/usr/share/doc/$PKG/copyright"
    install -d "$root/usr/bin"
    printf '#!/bin/sh\nexec /usr/bin/python3 /usr/share/%s/timelapse_maker.py "$@"\n' "$PKG" > "$root/usr/bin/$PKG"
    chmod 755 "$root/usr/bin/$PKG"
    cat > "$root/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Section: hamradio
Priority: optional
Architecture: all
Depends: python3 (>= 3.8), python3-tk, ffmpeg, fonts-dejavu-core, xdg-utils
Maintainer: Michael W. Rippey <Michael@rippey.info>
Homepage: https://github.com/KC9oXP/SatDumpTimeLapse
Description: GOES Time-lapse Maker
 Makes one time-lapse video per GOES image type from SatDump's live output,
 and adds only the new images each time it runs.
EOF
    dpkg-deb --build --root-owner-group "$root" "dist/SatDumpTimeLapse-$VERSION-linux-all.deb"
}

install_tools() {
    command -v apt-get > /dev/null || return 0
    local sudo="" pkg missing=()
    [ "$(id -u)" = 0 ] || sudo=sudo
    for pkg in python3-tk python3-venv python3-dev desktop-file-utils file curl; do
        [ "$(dpkg-query -W -f='${db:Status-Status}' "$pkg" 2> /dev/null)" = installed ] || missing+=("$pkg")
    done
    [ ${#missing[@]} = 0 ] || $sudo apt-get install -y "${missing[@]}"
}

build_appimage() {
    install_tools
    local app=build/AppDir tool=build/appimagetool
    rm -rf build/venv build/pyi "$app"
    "$PY" -m venv build/venv
    build/venv/bin/pip install --quiet pyinstaller==6.22.3
    build/venv/bin/pyinstaller --noconfirm --clean --windowed --name "$PKG" \
        --add-data "$PWD/src/assets/icon.png:assets" \
        --distpath build/pyi/dist --workpath build/pyi/work --specpath build/pyi src/timelapse_maker.py
    install -d "$app/usr/bin"
    cp -a "build/pyi/dist/$PKG/." "$app/usr/bin/"
    install -Dm644 LICENSE "$app/usr/share/doc/$PKG/copyright"
    cp "$HERE/$PKG.desktop" "$app/"
    cp src/assets/icon.png "$app/$PKG.png"
    printf '#!/bin/sh\nexec "$(dirname "$(readlink -f "$0")")/usr/bin/%s" "$@"\n' "$PKG" > "$app/AppRun"
    chmod 755 "$app/AppRun"
    [ -x "$tool" ] || { curl -fsSL -o "$tool" https://github.com/AppImage/appimagetool/releases/download/1.9.0/appimagetool-x86_64.AppImage; chmod +x "$tool"; }
    ARCH=x86_64 "$tool" --appimage-extract-and-run "$app" "dist/SatDumpTimeLapse-$VERSION-x86_64.AppImage"
}

case "$WHAT" in
    deb) build_deb ;;
    appimage) build_appimage ;;
    all) build_deb; build_appimage ;;
    *) echo "Use deb, appimage or all" >&2; exit 2 ;;
esac
ls -l dist
