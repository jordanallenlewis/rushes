#!/usr/bin/env bash
# Whether the AppImage can play video on this computer: the environment its window starts in has to find GStreamer's
# plugins. Needs the packages gstreamer1.0-tools, -plugins-base, -plugins-good, -plugins-bad and -libav.
#   check-appimage-video.sh Rushes.AppImage
set -euo pipefail
image="$(realpath "$1")"
at="$(mktemp -d)"
trap 'rm -rf "$at"' EXIT
cd "$at"
"$image" --appimage-extract > /dev/null
export APPDIR="$at/squashfs-root" XDG_CACHE_HOME="$at/cache"
grep -q system-libraries.sh "$APPDIR/usr/bin/rushes-desktop" || { echo "the app does not start the script"; exit 1; }
# In the window's place: the same environment, asked for what plays an .mp4
cat > "$APPDIR/usr/bin/rushes-desktop" <<'PROBE'
#!/usr/bin/env bash
if ldd "$APPDIR/usr/lib/libwebkit2gtk-4.1.so.0" | grep -E "not found|not defined"; then echo "a library is missing or too old"; exit 1; fi
for element in playbin autoaudiosink appsink qtdemux h264parse avdec_h264 avdec_aac; do
    gst-inspect-1.0 --exists "$element" || { echo "no $element: this AppImage plays no video"; exit 1; }
done
echo "the AppImage finds what it needs to play video"
PROBE
bash "$APPDIR/usr/share/rushes/system-libraries.sh"
