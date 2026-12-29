# Move WhatsApp Business from Android to iPhone — free

[![CI](https://github.com/soensingh/wa-business-android-to-ios/actions/workflows/ci.yml/badge.svg)](https://github.com/soensingh/wa-business-android-to-ios/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)

WhatsApp says moving **WhatsApp Business** chats from Android to iPhone is *"currently not possible"*, and the apps
that do it charge for it. **wamigrate** does it for free, on your own computer: your chats, photos, videos, voice
notes, documents and calls go from the Android straight into WhatsApp Business on the iPhone, on the same number.

<p align="center"><img src="assets/how-it-works.svg" alt="Android → your computer → iPhone" width="820"></p>

- **Guided:** a free Mac app walks you through every step and checks each one. No terminal needed.
- **Private and open source:** your chats never leave your computer. Nothing is uploaded anywhere.
- **Stays a business account the whole time:** no detour through regular WhatsApp and back.

> [!WARNING]
> **Unofficial. Not affiliated with, authorized or endorsed by WhatsApp or Meta. Use at your own risk.**
> - Using it may be against WhatsApp's Terms of Service.
> - **Your account may get temporarily restricted** after the move. It happened once, for 24 hours. See
>   [Account restriction](#account-restriction).
> - At the end, your **whole iPhone** is restored from a backup. A new iPhone is the best case.
> - Keep the Android untouched until you're happy with the result. It's your fallback.

## Download

**Mac with Apple Silicon (M1 or newer), macOS 15 or newer:**
[**Download wamigrate for Mac**](https://github.com/soensingh/wa-business-android-to-ios/releases/latest/download/wamigrate-mac-apple-silicon.dmg)
(free, about 20 MB)

1. Open the downloaded file and drag **wamigrate** into **Applications**.
2. Open it. The app isn't signed by Apple (that costs $99 a year), so macOS blocks it the first time:
   - Click **Done**, open **System Settings → Privacy & Security**, scroll down to *"wamigrate" was blocked…*
     and click **Open Anyway**. You only need to do this once.
   - If it says the app *"is damaged"*, open Terminal and run `xattr -dr com.apple.quarantine /Applications/wamigrate.app`,
     then open it again.
3. Connect both phones with USB cables and follow the steps in the app. It takes about an hour, mostly waiting.

If adb (Android's USB tool) isn't installed yet, the app downloads it once, directly from Google, about 16 MB.
That download is the only time the app goes online.

**Windows:** coming soon. Until then, Windows, Linux and Intel Macs can use the
[command-line version](#command-line-version) (Windows and Linux are experimental).

<p align="center">
  <img src="assets/app-welcome.png" alt="wamigrate app: welcome screen with the risks explained" width="49%">
  <img src="assets/app-key.png" alt="wamigrate app: step 4, entering the 64-digit key" width="49%">
</p>

## Command-line version

The same guided steps in a terminal:

```sh
brew install libimobiledevice android-platform-tools ffmpeg pipx
pipx install git+https://github.com/soensingh/wa-business-android-to-ios
wamigrate start          # or: wamigrate app   (the app window)
```

New to Homebrew? Install it first from [brew.sh](https://brew.sh).

```text
── Step 4 of 12 · Unlock the backup with your 64-digit key ──────────────
   Type or paste your 64-digit key (spaces are fine). It isn't shown or saved anywhere.
  → 64-digit key:
   • unlocked: 412 chats, 58,301 messages, newest from 27 Dec 2026, 00:28
   ...
── Step 10 of 12 · Convert your chats into the backup ───────────────────
   • ready: 296 chats, 57,904 messages (35 were already on the iPhone)
   • media files: 3,212, calls in chats: 1,840
   • skipped on purpose: 116 chats with no real messages (only an encryption notice)
  → Write this into the iPhone backup now? (A rollback copy of the backup is kept.) [y/N]
```

(Example; your numbers will differ.)

The 12 steps, in the app and in the terminal: check your computer → connect the Android → make a fresh WhatsApp backup with a 64-digit key → unlock
it → copy media → put the Android in Airplane mode → connect the iPhone → register WhatsApp Business on the iPhone →
back up the iPhone → convert (dry run first) → restore the iPhone → what to do afterwards. If you stop at any point,
run `wamigrate start` again and it continues where it left off.

## Status

Tested end-to-end on a real account, about 428,000 messages, 8,400 chats, 13,500 media files and 16,600 calls:

| | Tested with |
|---|---|
| Android | WhatsApp Business 2.26.49, Android 16 |
| iPhone | WhatsApp Business 26.49.75, iOS 27.3 |
| Computer | macOS |

Other versions: see the [reports from other users](https://github.com/soensingh/wa-business-android-to-ios/issues?q=label%3Aworks-for-me).
WhatsApp changes its databases often, so check the dry-run summary carefully. **Did it work for you?**
[Tell others which versions you used](https://github.com/soensingh/wa-business-android-to-ios/issues/new?template=works-for-me.yml).

## What moves

- One-to-one and group chats, in the right order, including archived chats
- Text, including edited messages (shown as edited) and deleted messages ("This message was deleted")
- Photos, videos, voice messages, audio, documents, GIFs and stickers, with thumbnails. Only files still on the
  Android are carried over. For older media whose file is gone, the small preview is kept where Android had one.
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

- **The Mac app needs nothing else.** For the command-line version: Python 3.10 or newer, plus these programs:

  | | Install |
  |---|---|
  | **macOS** (tested) | `brew install libimobiledevice android-platform-tools ffmpeg pipx` |
  | **Windows** (experimental) | [adb platform-tools](https://developer.android.com/tools/releases/platform-tools); libimobiledevice tools for Windows (e.g. MSYS2: `pacman -S mingw-w64-x86_64-libimobiledevice`) plus Apple's *Apple Devices* app or iTunes for the USB driver; `winget install Gyan.FFmpeg` |
  | **Linux** (experimental) | `sudo apt install adb libimobiledevice-utils usbmuxd ffmpeg pipx` |

  Then `pipx install git+https://github.com/soensingh/wa-business-android-to-ios`, and check everything with
  `wamigrate check`.
- USB cables for both phones, and **USB debugging** on the Android (Settings → About phone → tap *Build number* 7
  times → Developer options → USB debugging).
- Free disk space: roughly a full iPhone backup, plus your WhatsApp media, plus a few GB. On a Mac the rollback copy
  of the backup takes no extra space; on Windows/Linux it is a full copy.

## Advanced: the individual steps

`wamigrate start` runs these for you. You can also run them yourself:

```sh
wamigrate check                                   # tools and connected phones
wamigrate media android/                          # copy media from the Android (only new files on re-runs)
wamigrate decrypt msgstore.db.crypt15 msgstore.db # asks for the 64-digit key (hidden)
idevicebackup2 backup --full ios-backup           # unencrypted iPhone backup -> ios-backup/<UDID>/
wamigrate convert --msgstore msgstore.db --media android \
    --backup ios-backup/<UDID> --work run1 --dry-run   # then again without --dry-run
idevicebackup2 -u <UDID> restore --system --settings ios-backup
```

The Android backup file is at `/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Databases/msgstore.db.crypt15`
(`adb pull` it). `convert` reads your own number from the iPhone backup; if that fails, pass `--own-pn` and
`--own-lid`. Before changing the backup it keeps a rollback copy as `<work>/backup-before-import`.

## To roll back

If the iPhone doesn't look right after the restore, restore the untouched copy of the backup. With
`wamigrate start` it is at `~/wamigrate/convert/backup-before-import`:

```sh
mkdir ~/rollback && mv ~/wamigrate/convert/backup-before-import ~/rollback/<UDID>
idevicebackup2 -u <UDID> restore --system --settings ~/rollback
```

`<UDID>` is the folder name inside `~/wamigrate/ios-backup/`. Your Android also still has everything, as long as
you haven't reset it.

## Account restriction

On the first real migration, WhatsApp restricted the account for 24 hours ("spam / bulk messaging", can't start new
chats) shortly after the move. What we found:

- Within seconds of the first launch, WhatsApp itself sent small hidden messages (no text, nothing visible to the
  contacts) to **46 contacts** whose chats had just been imported. 42 of those chats contained only the "messages are
  end-to-end encrypted" notice.
- To WhatsApp's spam detection this looks like a phone registered minutes ago starting conversations with dozens of
  people at once.
- The phone had also been restored twice within an hour, and the account had a history of large broadcast lists.

Since then wamigrate **skips chats with no real messages** (on that account, 7,756 of them, mostly broadcast-list
recipients). That removes 42 of the 46, but the cause isn't fully understood, so **the risk is lower, not gone**.

To keep it as low as possible:

- Restore once: let the dry run finish, read the summary, then restore.
- For a few days after the move, don't message many new people, send broadcasts, or re-register.
- Don't open WhatsApp Business on the old Android again: re-verifying the number there moves the account back.
- If you do get restricted: it's temporary. You can still reply to existing chats. Wait it out, or ask for a review
  from the restriction screen.

## FAQ

**Do I need to root the Android or jailbreak the iPhone?** No. It uses WhatsApp's own encrypted backup (unlocked
with your 64-digit key) and a normal iPhone backup.

**Does it upload my chats anywhere?** No. Everything happens on your computer. You can read the code.

**What about regular (personal) WhatsApp?** WhatsApp has an official Android → iPhone transfer for it; use that.
`wamigrate start --app personal` exists but is untested.

**Will my contacts notice anything?** They shouldn't see anything. But read [Account restriction](#account-restriction).

**Can I keep using WhatsApp Business on the Android?** No. A number can be active on one phone at a time, and
registering on the iPhone signs the Android out.

**Does it need an iCloud backup?** No.

## How it works

- **Android:** `msgstore.db` is a SQLite database, decrypted from WhatsApp's own `.crypt15` backup with
  [wa-crypt-tools](https://github.com/ElDavoo/wa-crypt-tools).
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
| `wamigrate/wizard.py` | the 12 guided steps (shared by the app and the terminal) |
| `wamigrate/ui.py`, `wamigrate/webui.py`, `wamigrate/web/` | terminal and app front ends |
| `wamigrate/devices.py` | talks to the phones (adb, libimobiledevice) |
| `wamigrate/decrypt.py` | unlocks the Android backup |
| `wamigrate/android.py` | reads the Android database |
| `wamigrate/convert.py` | maps chats and messages to iPhone rows |
| `wamigrate/ios_writer.py` | writes `ChatStorage.sqlite` rows, places media |
| `wamigrate/callhistory.py` | fills the Calls tab |
| `wamigrate/fixdefaults.py` | Core Data zero defaults |
| `wamigrate/iosbackup.py` | reads and edits an unencrypted iPhone backup |
| `wamigrate/inject.py` | puts databases, media and thumbnails into the backup |
| `wamigrate/thumbs.py` | thumbnails (`sips` on Mac, `ffmpeg` elsewhere) |
| `wamigrate/migrate.py` | `wamigrate convert` |
| `wamigrate/pbdump.py` | protobuf pretty-printer, for reverse engineering |

## Contributing

Reports of what worked (and what didn't) help most. Support for new WhatsApp versions and Windows/Linux testing
are next. See [CONTRIBUTING.md](CONTRIBUTING.md), including how the format mapping was found.

## Credits

- [wa-crypt-tools](https://github.com/ElDavoo/wa-crypt-tools): decrypting Android backups
- [WhatsApp-Chat-Exporter](https://github.com/KnugiHK/WhatsApp-Chat-Exporter): Android schema reference and an
  independent check that the converted database parses
- [libimobiledevice](https://libimobiledevice.org): iPhone backup and restore

## License

Source code: [MIT](LICENSE). The downloadable app bundles GPL software (wa-crypt-tools, libimobiledevice), so the app
as distributed is under GPL-3.0; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). WhatsApp is a trademark of WhatsApp LLC. This project is not affiliated with WhatsApp LLC or Meta
Platforms, Inc.
