#! /usr/bin/env bash
# Sourced by the AppImage's AppRun (tauri.conf.json puts it into apprun-hooks/).
#
# Video and sound play through GStreamer's plugins, and those are the computer's own. The AppImage's start program looks
# for them in a folder inside the AppImage, which has none, and the older GLib and GStreamer in here could not load the
# computer's. So Rushes starts without that program, and a library this computer has wins over the copy in here, except
# WebKit, which has to match its own helper programs. A computer without GStreamer starts as before.
rushes_start_with_system_libraries() {
    local ldconfig have links name path
    ldconfig="$(PATH="$PATH:/usr/sbin:/sbin" command -v ldconfig)" || return 0
    have="$("$ldconfig" -p 2> /dev/null | awk '/x86-64/ && !seen[$1]++ { print $1, $NF }')" || return 0
    case "$have" in *libgstreamer-1.0.so.0*) ;; *) return 0 ;; esac
    # linuxdeploy sources the hooks in no promised order, and the one for GTK sets what the window needs
    if [ -z "${GTK_DATA_PREFIX:-}" ] && [ -f "$APPDIR/apprun-hooks/linuxdeploy-plugin-gtk.sh" ]; then
        source "$APPDIR/apprun-hooks/linuxdeploy-plugin-gtk.sh"
    fi
    links="${XDG_CACHE_HOME:-$HOME/.cache}/cloud.rushes.desktop/system-libraries"
    mkdir -p "$links" || return 0
    while read -r name path; do
        case "$name" in libwebkit2gtk-* | libjavascriptcoregtk-*) continue ;; esac
        if [ -e "$APPDIR/usr/lib/$name" ] && [ -e "$path" ]; then ln -sfn "$path" "$links/$name" || return 0; fi
    done <<< "$have"
    cd "$APPDIR/usr" || return 0 # WebKit finds its helper programs from here
    export LD_LIBRARY_PATH="$links:$APPDIR/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export PATH="$APPDIR/usr/bin:$PATH"
    exec "$APPDIR/usr/bin/rushes-desktop" "$@"
}
export APPDIR="${APPDIR:-"$(dirname "$(realpath "$0")")"}"
rushes_start_with_system_libraries "$@"
