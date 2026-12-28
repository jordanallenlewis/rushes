#!/usr/bin/env bash
# Starts the program of the AppImage with the libraries of this computer (src/libraries.rs runs this at every start).
#
# Video and sound play through GStreamer's plugins, and those are the computer's own. The AppImage's start program looks
# for them in a folder inside the AppImage, which has none, and the older GLib and GStreamer in here could not load the
# computer's. So a library this computer has wins over the copy in the AppImage, except WebKit, which has to match its
# own helper programs. A computer without GStreamer keeps the copies.
links_to_system_libraries() {
    local ldconfig have links name path
    ldconfig="$(PATH="$PATH:/usr/sbin:/sbin" command -v ldconfig)" || return 1
    have="$("$ldconfig" -p 2> /dev/null | awk '/x86-64/ && !seen[$1]++ { print $1, $NF }')" || return 1
    case "$have" in *libgstreamer-1.0.so.0*) ;; *) return 1 ;; esac
    links="${XDG_CACHE_HOME:-$HOME/.cache}/cloud.rushes.desktop/system-libraries"
    mkdir -p "$links" || return 1
    while read -r name path; do
        case "$name" in libwebkit2gtk-* | libjavascriptcoregtk-*) continue ;; esac
        if [ -e "$APPDIR/usr/lib/$name" ] && [ -e "$path" ]; then ln -sfn "$path" "$links/$name" || return 1; fi
    done <<< "$have"
    echo "$links"
}
links="$(links_to_system_libraries)" || links=""
cd "$APPDIR/usr" || exit 1 # WebKit finds its helper programs from here
export LD_LIBRARY_PATH="${links:+$links:}$APPDIR/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$APPDIR/usr/bin/rushes-desktop" "$@"
