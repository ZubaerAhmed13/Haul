# Haul

A video and file downloader for Mac, Windows and Android. Paste a link, choose the quality, download.

**[Get the newest version](../../releases/latest)**

- Over a thousand websites through [yt-dlp](https://github.com/yt-dlp/yt-dlp), which Haul keeps up to date by itself
- Up to 32 connections per download, pause and resume, also after a crash
- Photos, albums and whole profiles from Instagram and similar sites, through [gallery-dl](https://github.com/mikf/gallery-dl). Run a profile again to get only what is new
- **A browser of its own on every device:** press Download and it takes the video you are watching, also inside embedded players, with picture, name, length and all versions. It is laid out like the browser you know: tabs in the title bar (or on the side), a round address field, a start page, tab cards with previews on Android, a dark look for private tabs, bookmarks, history, search in the page and an ad blocker
- **A translator in that browser,** which runs on your device: whole pages (also signed-in ones, and ones that forbid it), text in pictures, and subtitles
- **Passwords:** one for opening Haul, one for the browser history
- Sign in to a site in Haul's own browser, or use the sign-in from your browser
- A Download button on every video in your browser, with a list of every resolution and version, sound only, a part of the video, subtitles and more. The [extension](extension) for Chrome, Edge and Brave is included: Settings, Browser button
- **In Safari:** Share, then Haul. Apple switches the button in Safari off again and again, because Haul is not registered with Apple
- **Only through my VPN:** downloads are tied to the VPN connection and stop when it drops
- **Through Tor**, with a separate route for every download, while Tor Browser is open
- Unpacks archives after downloading, and can put the computer to sleep or shut it down when everything is done
- Finds and installs its own new versions (works while this repository is public)
- Playlists, MP3, subtitles, clips, speed limits, download hours, sorting into folders
- Torrents, switched off until you turn them on
- **On Android:** Share to Haul from any app, and downloads that carry on in the background

Download only what is yours or what you have permission to keep. Copy-protected (DRM) video can't be downloaded.

## How it is built

| Folder | What it does |
|---|---|
| `app/app.py` | Queue, settings and a small server that only your own computer can reach |
| `app/worker.py` | One process per download: yt-dlp plus Haul's own multi-connection transfer |
| `app/pictures.py` | Photos, profiles, and media hidden in web pages |
| `app/net.py` | Recognises whether traffic goes through a VPN |
| `app/guard.py` | Rules for every connection: names looked up inside the VPN, nothing around Tor, no way into the home network |
| `app/vault.py` | Encrypts what Haul stores (AES-256-GCM, key in the Mac's keychain or tied to the Windows account, plus your password if you set one) |
| `app/words.py`, `app/tr/` | The translator: loads languages, runs [Mozilla's translation engine](https://github.com/mozilla/translations) and [Tesseract](https://github.com/naptha/tesseract.js) in a page without access to the internet |
| `extension/watch.js`, `extension/choose.js` | Which video are you watching? Shared by the extension and Haul's browser |
| `app/archive.py`, `app/update.py` | Unpacking, and new versions of Haul |
| `app/browser.html` | The bar, tabs and choices of Haul's browser on Mac and Windows |
| `app/gate.py` | The only way out for that browser: your VPN or Tor if you chose that |
| `app/grab.js` | Watches which videos a page loads, for the browser window |
| `app/ui.html` | The interface |
| `mac/`, `windows/` | Mac app and Windows installer, and the window around the browser |
| `app/phone.py` | What is different on Android: torrents and engine updates |
| `android/` | The Android app: starts the engine, shows the phone layout, and has the browser |
| `tests/` | Runs the finished app against a local test server |

## Security

- The window gets its key through a ticket that works once. The browser extension has a smaller key: it can add downloads, look up versions, and see, pause or cancel only its own. Requests from websites get no answer.
- With "Only through my VPN", website names are looked up through the VPN as well (encrypted, at Cloudflare or Google). If that fails, the download fails.
- Links, redirects and playlists that lead into your home network are stopped, unless you typed such an address yourself.
- The list, history, bookmarks, small pictures, logs and sign-ins are encrypted on the disk. With a password, the key is also sealed with it (scrypt), wrong tries take longer and longer, and nothing but the lock screen answers while Haul is locked. Downloads that run carry on. A forgotten password can't be recovered.
- The history can have its own password. New visits are then sealed with a public key, so Haul can write them down without being able to read them.
- Translation happens on your device. Only the language files come from outside: from [Mozilla's public model storage](https://github.com/mozilla/translations/blob/main/docs/README.md), the models checked against the fingerprint in Mozilla's list, and the reading help from jsDelivr, checked against a fixed fingerprint.
- Files get the mark of a download, so macOS and Windows still check them. Hidden characters that disguise a name are removed.
- Finished files do not contain the address of the page they came from.
- Archives are checked before unpacking, and updates are checked against the fingerprint GitHub publishes.
- `tests/test_security.py` attacks a running Haul in all these ways.

On Windows and from macOS 14 on, every website in Haul's browser goes out through a gate inside Haul (`app/gate.py`). With "Only through my VPN" or Tor it has no other way out, and open connections are cut when the VPN ends. On the Mac, Haul first asks each group of tabs for a page that only the gate can give; if it does not arrive, no website opens. (macOS keeps traffic to the Mac's own address inside the computer, past the gate.) On macOS 12 and 13, which can't do this, the browser window closes instead. Bookmarks and history are stored encrypted. `tests/test_browser.py` attacks the gate, and `tests/browser_script.js` uses the real browser on a real Mac and Windows computer.

On Android, while "Only through my VPN" is on, the built-in browser has no connection of its own: everything goes through a gate inside Haul that can only send from the VPN's address (`android/.../Gate.kt`). `tests/android_phone.py` switches a VPN off eight times while pages load and checks that nothing reaches the website. For protection of the whole phone, also use Android's own "Block connections without VPN".

On Android, the built-in browser tells every website the neutral name `app.hl.browser`; Android offers no way to switch that off. Downloads themselves do not carry it.

What no app can do: make you invisible. A site where you sign in knows your account, a VPN company sees your connection, and your provider can see that you use a VPN or Tor. The app is not registered with Apple, Microsoft or Google and has not been audited by anyone else.

Every change to `main` builds and tests both versions. To publish a new version, raise the number in `app/VERSION`, then create a release on GitHub with the same number as its tag, such as `v1.0.1`. The files are attached 10 to 30 minutes later. If GitHub has no free Mac, only the Mac files are missing: open Actions, choose the run and click Re-run failed jobs.

The Android file is signed with the key in `android/haul.p12`, which is locked with the password in the repository secret `ANDROID_KEY_PASSWORD`. Without exactly this key, phones refuse updates, so keep the password safe.

Build it on your own Mac: double-click "Install on this Mac". It uses Apple's free Command Line Tools and needs no GitHub build.

Run it from the source: `pip install -r app/requirements.txt`, then `python app/app.py`. The two "Start on" files do this without installing anything first.

## Built with

The translator uses fxtranslate and models by Mozilla (MPL 2.0), franc and Tesseract.js (see `app/tr/LICENSES.txt`).

yt-dlp, gallery-dl (GPL 2.0), FFmpeg, Deno, curl_cffi and Python, plus libtorrent if you turn torrents on. On Android, Python, FFmpeg, QuickJS and aria2 come from [youtubedl-android](https://github.com/yausername/youtubedl-android) (GPL 3.0), so the Android app as a whole is under the GPL 3.0. Each part has its own licence. The fonts are Instrument Sans and Bricolage Grotesque (SIL Open Font License, see `app/fonts`).
