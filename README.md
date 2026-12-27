# wa-business-android-to-ios

Move **WhatsApp Business** chats from an Android phone to an iPhone, offline, with your own computer.

WhatsApp officially doesn't support moving WhatsApp Business chat history from Android to iPhone. This tool does it the
way the paid apps do:

1. it reads the Android chat database (from WhatsApp's own end-to-end encrypted backup),
2. converts every chat, message, media file and call into the iPhone's WhatsApp format,
3. writes the result into a normal iPhone backup on your Mac, which you then restore to the iPhone.

> [!WARNING]
> **Unofficial. Not affiliated with, authorized or endorsed by WhatsApp or Meta. Use at your own risk.**
> - Using it may be against WhatsApp's Terms of Service.
> - **Your account may get temporarily restricted.** It happened on the one real migration done so far (24 hours,
>   "spam/bulk messaging"). See [Account restriction](#account-restriction).
> - You restore your **whole iPhone** from a backup. A new iPhone is the best case.
> - Keep the Android phone untouched until you're happy with the result. It's your fallback.

## Status

Tested end-to-end **once**, on a real account:

| | |
|---|---|
| Android | WhatsApp Business 2.26.49, Android 16 |
| iPhone | WhatsApp Business 26.49.75, iOS 27.3 |
| Computer | macOS, Python 3.14 |
| Data | about 428,000 messages, 8,400 chats, 13,500 media files, 16,600 calls |

WhatsApp changes its databases often. With other versions it may fail or produce chats that look wrong, so always do
the dry run and keep the rollback copy it makes.

## What moves

- One-to-one and group chats, in the right order, including archived chats
- Text, including edited messages (shown as edited) and deleted messages ("This message was deleted")
- Photos, videos, voice messages, audio, documents, GIFs and stickers, with thumbnails. Only files still on the Android
  are carried over. For older media whose file is gone, the small preview is kept where Android had one.
- Replies (quotes), reactions, starred messages, link previews, locations, contacts (several contacts in one message
  become a `.vcf` document)
- Voice and video calls, both in the chats and in the **Calls** tab
- Group names, name changes, members and admins
- Polls, business template messages with buttons, and group invites (all as text)
- View-once media, if the file is still on the phone; otherwise a placeholder

## What doesn't

- Channels, broadcast lists, status updates, and Meta AI / bot chats
- Business tools stored only on the phone, such as labels, quick replies, and greeting or away messages. Set them up
  again by hand.
- Chat settings such as pinned, muted, wallpaper and disappearing messages
- Most system messages ("joined", "left", "security code changed", ...)
- Chats that contain **nothing but** the "messages are end-to-end encrypted" notice or group system messages. They are
  skipped on purpose (see [Account restriction](#account-restriction)).
- Polls become text with the vote counts; they are not interactive any more.
- Message search works again only after WhatsApp has rebuilt its search index in the background.

## Requirements

- A **Mac**: thumbnails use `sips`, and the rollback copy uses APFS clones (`cp -c`).
- Python 3.10 or newer. No Python packages are needed for the converter itself.
- [Homebrew](https://brew.sh) tools:
  ```sh
  brew install libimobiledevice android-platform-tools ffmpeg
  ```
- [wa-crypt-tools](https://github.com/ElDavoo/wa-crypt-tools) to decrypt the Android backup:
  ```sh
  python3 -m venv .venv && .venv/bin/pip install wa-crypt-tools
  ```
- USB cables for both phones, and **USB debugging** turned on on the Android.
- Free disk space: roughly a full iPhone backup, plus your WhatsApp media, plus a few GB. Media is hard-linked into
  the backup instead of copied when both are on the same drive.

## Steps

The order matters. Read all of it once before you start.

### 1. Android: make a backup you can decrypt

In WhatsApp Business: **Settings → Chats → Chat backup → End-to-end encrypted backup → Turn on**, choose
**"Use 64-digit encryption key instead"**, and write the key down. Then tap **Back up**.

Save the key in a file only you can read, e.g. `secrets/key.txt` (`chmod 600`). Never share it: it unlocks all your
chats.

### 2. Copy the chats and media to the Mac

```sh
mkdir -p android
B="/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business"
adb pull "$B/Databases/msgstore.db.crypt15" android/
.venv/bin/wadecrypt "$(tr -d ' \n' < secrets/key.txt)" android/msgstore.db.crypt15 android/msgstore.db
tools/sync_media.sh android/files business      # creates android/files/Media
```

`sync_media.sh` copies only new or changed files, so you can run it again right before the switch.

Right after the **last** backup and media sync, put the **Android in Airplane mode**. New messages then wait on
WhatsApp's servers and reach the iPhone later, instead of landing on the old phone.

### 3. iPhone: register, then back up

1. Install WhatsApp Business on the iPhone and register **the same number**. Skip any restore it offers. This signs
   the Android out. From now on, don't open WhatsApp Business on the Android.
2. As soon as the (empty) chat list appears, turn on **Airplane mode** on the iPhone. Don't use WhatsApp until the
   restore is done: anything that happens on the iPhone after the next step's backup is lost by the restore.
3. Turn off **Find My iPhone** (Settings → your name → Find My). A restore is refused while it's on.
4. Make sure iPhone backups are **not encrypted**:
   ```sh
   ideviceinfo -q com.apple.mobile.backup -k WillEncrypt     # must print "false"
   # if it prints "true":  idevicebackup2 encryption off "<backup password>"
   ```
   Unencrypted backups don't include Health data, saved passwords or Wi-Fi settings, so after the restore those may
   be missing from the iPhone until iCloud syncs them back.
5. Back up the iPhone to the Mac:
   ```sh
   mkdir -p ios-backup
   idevicebackup2 backup --full ios-backup        # creates ios-backup/<UDID>/
   ```

### 4. Convert

Do a dry run first. It converts everything but doesn't touch the backup:

```sh
python3 -m wamigrate.migrate --msgstore android/msgstore.db --media android/files \
    --backup ios-backup/<UDID> --work run1 --dry-run
```

Read `run1/migrate.log`: how many chats and messages were converted, what was skipped and why, and
`integrity=ok`. Then run the same command without `--dry-run`. Before it changes anything, it saves an instant copy
of the untouched backup as `run1/backup-before-import` (your rollback point).

Your own number and WhatsApp ID are read from the iPhone backup. If that fails, pass `--own-pn` and `--own-lid`.
Keep `--work` on the same drive as the backup.

### 5. Restore the iPhone

```sh
idevicebackup2 -u <UDID> restore --system --settings ios-backup
```

The iPhone restarts. Unlock it, turn off Airplane mode and open WhatsApp Business. Leave it open for a while: it
downloads waiting messages and rebuilds search in the background. Turn **Find My** back on.

**To roll back**, restore the copy saved in step 4:

```sh
mkdir rollback && mv run1/backup-before-import rollback/<UDID>
idevicebackup2 -u <UDID> restore --system --settings rollback
```

## Account restriction

On the one real migration so far, WhatsApp restricted the account for 24 hours ("spam / bulk messaging", can't start
new chats) shortly after the move. What we found:

- Within seconds of the first launch, WhatsApp itself sent small hidden messages (no text, nothing visible to the
  contacts) to **46 contacts** whose chats had just been imported. 42 of those chats contained only the "messages are
  end-to-end encrypted" notice.
- To WhatsApp's spam detection this looks like a phone registered minutes ago starting conversations with dozens of
  people at once.
- The phone had also been restored twice within an hour, and the account had a history of large broadcast lists.

Since then the converter **skips chats with no real messages** (on that account, 7,756 of them, mostly broadcast-list
recipients). That removes 42 of the 46, but the cause isn't fully understood, so **the risk is lower, not gone**.

To keep it as low as possible:

- Restore once. Do the dry run, check the log, then restore.
- For a few days after the move, don't message many new people, send broadcasts, or re-register.
- Don't open WhatsApp Business on the old Android again: re-verifying the number there moves the account back.
- If you do get restricted: it's temporary. You can still reply to existing chats. Wait it out, or ask for a review
  from the restriction screen.

## How it works

- **Android:** `msgstore.db` is a SQLite database, decrypted from WhatsApp's own `.crypt15` backup with
  wa-crypt-tools.
- **iPhone:** WhatsApp keeps chats in `ChatStorage.sqlite`, a Core Data store in the app-group container
  (`AppDomainGroup-group.net.whatsapp.WhatsAppSMB.shared` in the backup). The format isn't documented. The mapping
  here comes from sending the same test messages on both platforms and comparing the rows: the Android `key_id` equals
  the iPhone `ZSTANZAID`. That covers message types, flags, media items, protobuf metadata for replies, links and
  calls, reaction receipts and edit info.
- The converter appends to what the freshly registered iPhone already has. Messages and chats that are already
  there are merged by date, not duplicated.
- It also adds contact ID ↔ phone pairs to `LID.sqlite` and the call log to `CallHistory.sqlite`. It fills in the
  zero defaults Core Data expects (without them WhatsApp hides the messages). Then it updates the backup's
  `Manifest.db`.

| File | What it does |
|---|---|
| `wamigrate/android.py` | reads the Android database |
| `wamigrate/convert.py` | maps chats and messages to iPhone rows |
| `wamigrate/ios_writer.py` | writes `ChatStorage.sqlite` rows, places media |
| `wamigrate/callhistory.py` | fills the Calls tab |
| `wamigrate/fixdefaults.py` | Core Data zero defaults |
| `wamigrate/iosbackup.py` | reads and edits an unencrypted iPhone backup |
| `wamigrate/inject.py` | puts databases, media and thumbnails into the backup |
| `wamigrate/thumbs.py` | thumbnails with `sips` / `ffmpeg` |
| `wamigrate/migrate.py` | the command you run |
| `wamigrate/pbdump.py` | protobuf pretty-printer, for reverse engineering |
| `tools/sync_media.sh` | copies media from the Android over USB |

`--app wa` targets regular WhatsApp instead of WhatsApp Business. It's untested; for regular WhatsApp, use
WhatsApp's own Android → iPhone transfer instead.

## Credits

- [wa-crypt-tools](https://github.com/ElDavoo/wa-crypt-tools): decrypting Android backups
- [WhatsApp-Chat-Exporter](https://github.com/KnugiHK/WhatsApp-Chat-Exporter): Android schema reference and an
  independent check that the converted database parses
- [libimobiledevice](https://libimobiledevice.org): iPhone backup and restore

## License

[MIT](LICENSE). WhatsApp is a trademark of WhatsApp LLC. This project is not affiliated with WhatsApp LLC or Meta
Platforms, Inc.
