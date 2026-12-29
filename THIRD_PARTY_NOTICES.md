# Third-party software

wamigrate's own source code is under the [MIT License](LICENSE).

## The downloadable app (`.dmg`)

The packaged app bundles the components below. Because it includes **wa-crypt-tools (GPL-3.0-or-later)**, the
app as a whole is distributed under the terms of the **GNU GPL v3 or later**. The complete source code of
everything in it is available:

- wamigrate: this repository, at the tag matching the app version
- the bundled GPL/LGPL components: the `wamigrate-<version>-third-party-sources.tar.gz` file attached to each
  [release](https://github.com/soensingh/wa-business-android-to-ios/releases)

Full license texts are inside the app at `wamigrate.app/Contents/Resources/licenses/`.

| Component | Used for | License | Source |
|---|---|---|---|
| [wa-crypt-tools](https://github.com/ElDavoo/wa-crypt-tools) | unlocking the Android backup | GPL-3.0-or-later | PyPI sdist / GitHub |
| [libimobiledevice](https://libimobiledevice.org) tools (`idevice_id`, `ideviceinfo`, `idevicepair`, `idevicebackup2`) | iPhone backup and restore | GPL-2.0 (tools), LGPL-2.1 (library) | github.com/libimobiledevice |
| libplist, libusbmuxd, libimobiledevice-glue | used by libimobiledevice | LGPL-2.1 | github.com/libimobiledevice |
| [OpenSSL](https://www.openssl.org) | used by libimobiledevice | Apache-2.0 | openssl.org |
| [Python](https://www.python.org) | runtime | PSF License | python.org |
| [pywebview](https://pywebview.flowrl.com) | the app window | BSD-3-Clause | github.com/r0x0r/pywebview |
| PyObjC | the app window on macOS | MIT | github.com/ronaldoussoren/pyobjc |
| pycryptodomex, protobuf, javaobj-py3 | used by wa-crypt-tools | BSD / public domain, BSD-3-Clause, Apache-2.0 | PyPI |
| [PyInstaller](https://pyinstaller.org) bootloader | starts the app | GPL-2.0 with bootloader exception | github.com/pyinstaller |

## Not bundled

**adb** (Android platform-tools) is not included: Google's license doesn't allow redistributing it. If adb isn't
already installed, the app downloads it directly from Google (`dl.google.com`) the first time it's needed, under
Google's own terms.

WhatsApp is a trademark of WhatsApp LLC. This project is not affiliated with WhatsApp LLC or Meta Platforms, Inc.
