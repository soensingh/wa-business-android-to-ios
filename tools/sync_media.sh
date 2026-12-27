#!/bin/bash
# Copy WhatsApp media from an Android phone (USB debugging on) to this computer.
# Only new or changed files are pulled, so it can be re-run right before the switch.
#
#   tools/sync_media.sh <destination folder> [business|personal]
#
# The destination ends up containing a "Media" folder; pass that destination as --media to wamigrate.
set -euo pipefail
DEST="${1:?usage: $0 <destination folder> [business|personal]}"
case "${2:-business}" in
  business) REMOTE="/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media" ;;
  personal) REMOTE="/sdcard/Android/media/com.whatsapp/WhatsApp/Media" ;;
  *) echo "second argument must be 'business' or 'personal'" >&2; exit 1 ;;
esac
LOCAL="$DEST/Media"
LIST="$(mktemp)"
trap 'rm -f "$LIST"' EXIT
adb shell "cd \"$REMOTE\" && find . -type f -exec stat -c '%s|%n' {} +" | tr -d '\r' > "$LIST"
filesize() { stat -f %z "$1" 2>/dev/null || stat -c %s "$1"; }
total=$(wc -l < "$LIST"); new=0
while IFS='|' read -r size rel; do
  rel="${rel#./}"
  dst="$LOCAL/$rel"
  if [ ! -f "$dst" ] || [ "$(filesize "$dst")" != "$size" ]; then
    mkdir -p "$(dirname "$dst")"
    adb pull "$REMOTE/$rel" "$dst" >/dev/null </dev/null
    new=$((new+1))
  fi
done < "$LIST"
echo "files on phone: $total, pulled now: $new"
