# Contributing

Thanks for helping! The most valuable contributions, in order:

1. **"It worked for me" reports** with your versions ([issue template](https://github.com/soensingh/wa-business-android-to-ios/issues/new?template=works-for-me.yml)).
   They tell the next person whether their combination is safe to try.
2. **Bug reports** for a failed step or something that looks wrong on the iPhone.
3. **Support for new WhatsApp versions** and message types (see below).
4. **Windows and Linux testing.** The code has portable paths for both, but they haven't been tried on a real move.

## Privacy rules (please read)

Never post `msgstore.db`, iPhone backups, `ChatStorage.sqlite`, your 64-digit key, or logs and screenshots that
show phone numbers, names or message text, in issues, pull requests or discussions. Test fixtures must be
synthetic.

## Setting up

```sh
git clone https://github.com/soensingh/wa-business-android-to-ios
cd wa-business-android-to-ios
python3 -m venv .venv && .venv/bin/pip install -e . pytest
.venv/bin/pytest -q
```

`WAMIGRATE_PORTABLE=1` makes a Mac use the Windows/Linux code paths (ffmpeg thumbnails, plain-copy snapshot).

### The app

`wamigrate app` opens the guided steps in a window (`pip install -e ".[app]"` for pywebview; without it, the
browser is used). `wamigrate app --no-window` prints the local address instead. The steps live in
`wamigrate/wizard.py` and talk only to the small interface in `wamigrate/ui.py`, so the terminal and the app always
run the same logic; `wamigrate/webui.py` + `wamigrate/web/` are the app front end.

To test without phones, put stand-in `adb` / `idevice*` scripts in a folder and set `WAMIGRATE_TOOLS_DIR` to it:
that folder is searched first.

### Building the Mac app

```sh
brew install libimobiledevice
python -m pip install pyinstaller pywebview .
python packaging/macos/build.py          # -> dist/wamigrate.app and dist/wamigrate-mac-apple-silicon.dmg
```

GitHub Actions builds the `.dmg` and attaches it to every published release (`.github/workflows/build-mac.yml`).
Mind the licenses when bundling anything new: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## How the format mapping was found (and how to extend it)

Neither database format is documented. Everything in `wamigrate/convert.py` was found like this:

1. Register a **test** WhatsApp Business account on a spare iPhone, and use a spare Android.
2. Send the same thing on both (a reply, a reaction, a poll, a call, ...) in a chat between them.
3. Decrypt the Android backup and take an unencrypted iPhone backup. Find the same message on both sides: the
   Android `message.key_id` equals the iPhone `ZWAMESSAGE.ZSTANZAID`.
4. Compare the rows. `wamigrate/pbdump.py` decodes the protobuf blobs (`ZMETADATA`, `ZPUSHNAME`, `ZRECEIPTINFO`)
   so you can see which fields carry what.
5. Add the mapping in `convert.py`, run `wamigrate convert --dry-run`, then restore to the **test** iPhone and
   check it looks identical to a message WhatsApp created itself.

Things that bit us before:
- Core Data writes `0`, never `NULL`, into required number columns. WhatsApp filters on some of them, so a `NULL`
  hides the message. `fixdefaults.py` handles this; check it if new columns appear.
- Chats that contain only an encryption notice make WhatsApp contact those people after the first launch.
  `has_real_messages()` skips them.

Use a test account and test phones for experiments. Restoring your real phone over and over is how accounts get
restricted.
