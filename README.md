# Haul

A video and file downloader for Mac and Windows. Paste a link, choose the quality, download.

**[Get the newest version](../../releases/latest)**

- Over a thousand websites through [yt-dlp](https://github.com/yt-dlp/yt-dlp), which Haul keeps up to date by itself
- Up to 32 connections per download, pause and resume, also after a crash
- Photos, albums and whole profiles from Instagram and similar sites, through [gallery-dl](https://github.com/mikf/gallery-dl). Run a profile again to get only what is new
- Finds videos inside embedded players. On the Mac, **Browse** opens a window that spots the video while you watch it
- Sign in to a site in Haul's own window (Mac) or use the sign-in from your browser
- A Download button on every video in your browser. The [extension](extension) for Chrome, Edge, Brave and Safari is included: Settings, Download button in your browser
- **Only through my VPN:** downloads are tied to the VPN connection and stop when it drops
- **Through Tor**, with a separate route for every download, while Tor Browser is open
- Unpacks archives after downloading, and can put the computer to sleep or shut it down when everything is done
- Finds and installs its own new versions (works while this repository is public)
- Playlists, MP3, subtitles, clips, speed limits, download hours, sorting into folders
- Torrents, switched off until you turn them on

Download only what is yours or what you have permission to keep. Copy-protected (DRM) video can't be downloaded.

## How it is built

| Folder | What it does |
|---|---|
| `app/app.py` | Queue, settings and a small server that only your own computer can reach |
| `app/worker.py` | One process per download: yt-dlp plus Haul's own multi-connection transfer |
| `app/pictures.py` | Photos, profiles, and media hidden in web pages |
| `app/net.py` | Recognises whether traffic goes through a VPN |
| `app/guard.py` | Rules for every connection: names looked up inside the VPN, nothing around Tor, no way into the home network |
| `app/vault.py` | Encrypts saved sign-ins (AES-256-GCM, key in the Mac's keychain or tied to the Windows account) |
| `app/archive.py`, `app/update.py` | Unpacking, and new versions of Haul |
| `app/grab.js` | Watches which videos a page loads, for the browser window |
| `app/ui.html` | The interface |
| `mac/`, `windows/` | Mac app and Windows installer |
| `tests/` | Runs the finished app against a local test server |

## Security

- The window gets its key through a ticket that works once. The browser extension has a smaller key: it can add downloads and see only its own. Requests from websites get no answer.
- With "Only through my VPN", website names are looked up through the VPN as well (encrypted, at Cloudflare or Google). If that fails, the download fails.
- Links, redirects and playlists that lead into your home network are stopped, unless you typed such an address yourself.
- Finished files do not contain the address of the page they came from.
- Archives are checked before unpacking, and updates are checked against the fingerprint GitHub publishes.
- `tests/test_security.py` attacks a running Haul in all these ways.

What no app can do: make you invisible. A site where you sign in knows your account, a VPN company sees your connection, and your provider can see that you use a VPN or Tor. The app is not registered with Apple or Microsoft and has not been audited by anyone else.

Every change to `main` builds and tests both versions. To publish a new version, raise the number in `app/VERSION`, then create a release on GitHub with the same number as its tag, such as `v1.0.1`. The Mac and Windows files are attached a few minutes later.

Build it on your own Mac: double-click "Install on this Mac". It uses Apple's free Command Line Tools and needs no GitHub build.

Run it from the source: `pip install -r app/requirements.txt`, then `python app/app.py`. The two "Start on" files do this without installing anything first.

## Built with

yt-dlp, gallery-dl (GPL 2.0), FFmpeg, Deno, curl_cffi and Python, plus libtorrent if you turn torrents on. Each has its own licence. The fonts are Instrument Sans and Bricolage Grotesque (SIL Open Font License, see `app/fonts`).
