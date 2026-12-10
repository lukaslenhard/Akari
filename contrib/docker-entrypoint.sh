#!/bin/sh
# Startet als root, gibt /data und die Ablage dem Benutzer PUID:PGID und läuft dann als dieser Benutzer weiter.
# So gehören Dateien in einer eingebundenen Ablage (z. B. ~/Dokumente/Berufsschule) weiter dir, nicht root.
set -e
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
if [ "$(id -u)" = "0" ]; then
    for d in "$AKARI_DATA" "$AKARI_ROOT" "$HOME"; do
        mkdir -p "$d"
        [ "$(stat -c %u:%g "$d")" = "$PUID:$PGID" ] || chown "$PUID:$PGID" "$d"
    done
    # weitere Ablagen im Datenvolume (falls PUID geändert wurde)
    if [ -d "$AKARI_DATA/ablagen" ] && [ "$(stat -c %u "$AKARI_DATA/ablagen")" != "$PUID" ]; then
        chown -R "$PUID:$PGID" "$AKARI_DATA/ablagen"
    fi
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups -- "$@"
fi
exec "$@"
