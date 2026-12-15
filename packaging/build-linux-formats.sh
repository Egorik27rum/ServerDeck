#!/usr/bin/env bash
set -euo pipefail

app_id=io.github.Egorik27rum.GameServerClient
stage=$1
output=$2
icon=$3
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$output"
output=$(realpath "$output")
stage=$(realpath "$stage")
icon=$(realpath "$icon")
cd "$work"
mkdir -p AppDir/usr flatpak-app/files/bin flatpak-app/export/share/applications \
  flatpak-app/export/share/icons/hicolor/128x128/apps

cat > "$app_id.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=ServerDeck
Exec=ServerDeck
Icon=$app_id
Categories=Game;
Terminal=false
DESKTOP
desktop-file-validate "$app_id.desktop"
cp "$app_id.desktop" AppDir/
cp "$icon" "AppDir/$app_id.png"
cp -a "$stage" AppDir/usr/client
cat > AppDir/AppRun <<'APP'
#!/bin/sh
exec "$(dirname "$0")/usr/client/ServerDeck" "$@"
APP
chmod +x AppDir/AppRun
curl -fsSL --retry 3 https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage -o appimagetool
chmod +x appimagetool
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 ./appimagetool AppDir "$output/ServerDeck-x86_64.AppImage"

cp -a "$stage" flatpak-app/files/client
ln -s ../client/ServerDeck flatpak-app/files/bin/ServerDeck
cp "$app_id.desktop" flatpak-app/export/share/applications/
cp "$icon" "flatpak-app/export/share/icons/hicolor/128x128/apps/$app_id.png"
cat > flatpak-app/metadata <<METADATA
[Application]
name=$app_id
runtime=org.freedesktop.Platform/x86_64/25.08
sdk=org.freedesktop.Sdk/x86_64/25.08
command=ServerDeck

[Context]
shared=network;ipc;
sockets=x11;ssh-auth;
devices=dri;
filesystems=host;

[Session Bus Policy]
org.freedesktop.Flatpak=talk
METADATA
flatpak build-export flatpak-repo flatpak-app stable
flatpak build-bundle --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
  flatpak-repo "$output/ServerDeck-x86_64.flatpak" "$app_id" stable
