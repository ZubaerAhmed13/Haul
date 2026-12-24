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
| `app/grab.js` | Watches which videos a page loads, for the browser window |
| `app/ui.html` | The interface |
| `mac/`, `windows/` | Mac app and Windows installer |
| `tests/` | Runs the finished app against a local test server |

Every change to `main` builds and tests both versions. To publish a new version, raise the number in `app/VERSION`, then create a release on GitHub with the same number as its tag, such as `v1.0.1`. The Mac and Windows files are attached a few minutes later.

Build it on your own Mac: double-click "Install on this Mac". It uses Apple's free Command Line Tools and needs no GitHub build.

Run it from the source: `pip install -r app/requirements.txt`, then `python app/app.py`. The two "Start on" files do this without installing anything first.

## Built with

yt-dlp, gallery-dl (GPL 2.0), FFmpeg, Deno, curl_cffi and Python, plus libtorrent if you turn torrents on. Each has its own licence. The fonts are Instrument Sans and Bricolage Grotesque (SIL Open Font License, see `app/fonts`).
