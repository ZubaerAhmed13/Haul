"""Haul download worker.

One process per download. The main app sends a JSON job on the first stdin line,
then live messages such as {"rate": 500000}. Progress goes back as JSON lines.
If the app disappears, stdin closes and the worker stops. Partial data stays on
disk, so the next run carries on from the same byte.
"""
import hashlib
import io
import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.parse

from files import HIDDEN, mark_downloaded, unique

OUT = os.fdopen(os.dup(1), 'w', encoding='utf-8', buffering=1)
sys.stdout = sys.stderr  # nothing else may write into the message channel
_out_lock = threading.Lock()

IS_WIN = os.name == 'nt'
IS_MAC = sys.platform == 'darwin'


def emit(ev, **data):
    with _out_lock:
        OUT.write(json.dumps({'ev': ev, **data}) + '\n')
        OUT.flush()


# --------------------------------------------------------------- speed limit

class Limiter:
    """A shared limit that can be changed while a download is running."""

    def __init__(self):
        self.rate = 0
        self._next = 0.0
        self._lock = threading.Lock()

    def set(self, rate):
        with self._lock:
            self.rate = max(0, int(rate or 0))
            self._next = time.monotonic()

    def consume(self, n):
        with self._lock:
            rate = self.rate
            if rate <= 0 or n <= 0:
                return
            now = time.monotonic()
            self._next = max(self._next, now - 0.05) + n / rate
            until = self._next
        while True:
            left = until - time.monotonic()
            if left <= 0 or self.rate != rate:
                return
            time.sleep(min(left, 0.2))


LIMIT = Limiter()


class Speed:
    """Average over the last few seconds."""

    def __init__(self, window=4.0):
        self.window, self.points = window, []

    def add(self, total):
        now = time.monotonic()
        self.points.append((now, total))
        while len(self.points) > 2 and now - self.points[0][0] > self.window:
            self.points.pop(0)
        (t0, b0), (t1, b1) = self.points[0], self.points[-1]
        return max(0.0, (b1 - b0) / (t1 - t0)) if t1 > t0 else 0.0


# ------------------------------------------------------- segmented transfer

class CannotSplit(Exception):
    pass


class FileChanged(Exception):
    pass


CURRENT = None  # the running segmented download, so its position can be saved at any moment


class Segment:
    __slots__ = ('start', 'pos', 'end', 'busy')

    def __init__(self, start, pos, end):
        self.start, self.pos, self.end, self.busy = start, pos, end, False

    @property
    def left(self):
        return self.end + 1 - self.pos


def content_range(resp):
    m = re.match(r'bytes\s+(\d+)-(\d+)/(\d+)', resp.headers.get('Content-Range') or '')
    return tuple(map(int, m.groups())) if m else None


class SegmentedDownload:
    """Downloads one file over many connections.

    When a connection finishes its part it takes half of the largest part that
    is still open, so all connections stay busy until the end. Connections that
    the server refuses are dropped and the others take over their part.
    """
    MIN_SPLIT = 512 * 1024
    READ = 128 * 1024

    def __init__(self, opener, path, total, tag, connections, on_progress, max_request=0):
        self.opener, self.path, self.total, self.tag = opener, path, total, tag
        self.state_path = path + '.state'
        self.connections = max(1, min(32, connections))
        self.on_progress = on_progress
        self.max_request = max_request
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.live = 0
        self.error = None
        self.segments = []

    # state on disk
    def _load(self):
        try:
            with open(self.state_path, encoding='utf-8') as f:
                st = json.load(f)
            if st['total'] == self.total and st['tag'] == self.tag and os.path.getsize(self.path) == self.total:
                segs = [Segment(*s) for s in st['segments']]
                expect = 0
                for s in segs:
                    if s.start != expect or not s.start <= s.pos <= s.end + 1:
                        return False
                    expect = s.end + 1
                if expect == self.total:
                    self.segments = segs
                    return True
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return False

    def _merged(self):
        """Neighbouring finished parts count as one."""
        out = []
        for s in sorted(self.segments, key=lambda s: s.start):
            if out and out[-1][1] == out[-1][2] + 1 and s.pos > s.end:
                out[-1][1], out[-1][2] = s.end + 1, s.end
            else:
                out.append([s.start, s.pos, s.end])
        return out

    def _save(self):
        with self.lock:
            data = {'total': self.total, 'tag': self.tag, 'segments': self._merged()}
        tmp = f'{self.state_path}.{threading.get_ident()}'
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            os.replace(tmp, self.state_path)
        except OSError:
            pass  # a virus scanner may hold the file; the next save will do

    def _create(self):
        with open(self.path, 'wb'):
            pass
        if IS_WIN:  # otherwise Windows first fills a large file with zeros
            import subprocess
            try:
                subprocess.run(['fsutil', 'sparse', 'setflag', self.path], creationflags=0x08000000,
                               capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                pass
        with open(self.path, 'r+b') as f:
            f.truncate(self.total)
        n = max(1, min(self.connections, self.total // self.MIN_SPLIT))
        step = self.total // n
        self.segments = [Segment(i * step, i * step, (self.total if i == n - 1 else (i + 1) * step) - 1)
                         for i in range(n)]

    # work sharing
    def _take(self):
        with self.lock:
            free = [s for s in self.segments if not s.busy and s.left > 0]
            if free:
                seg = max(free, key=lambda s: s.left)
                seg.busy = True
                return seg
            busy = [s for s in self.segments if s.busy and s.left > 2 * self.MIN_SPLIT]
            if busy:
                big = max(busy, key=lambda s: s.left)
                mid = big.pos + big.left // 2
                new = Segment(mid, mid, big.end)
                new.busy = True
                big.end = mid - 1
                self.segments.append(new)
                return new
            self.live -= 1  # nothing left to do; decided under the lock
            return None

    def _fetch(self, seg, f):
        start, end = seg.pos, seg.end
        if self.max_request:
            end = min(end, start + self.max_request - 1)
        resp = self.opener(start, end)
        try:
            got = content_range(resp)
            if resp.status != 206 or not got or got[0] != start:
                raise CannotSplit('The server ignored the requested range')
            if got[2] != self.total:
                raise FileChanged('The file on the server has changed')
            while not self.stop.is_set():
                with self.lock:
                    room = min(seg.end, end) + 1 - seg.pos
                if room <= 0:
                    return
                chunk = resp.read(min(self.READ, room))
                if not chunk:
                    raise ConnectionError('The connection closed early')
                f.seek(seg.pos)
                view = memoryview(chunk)[:room]
                while view:
                    view = view[f.write(view):]
                with self.lock:
                    seg.pos += min(len(chunk), room)
                LIMIT.consume(len(chunk))
        finally:
            resp.close()

    def _work(self):
        fails = 0
        seg = None
        try:
            with open(self.path, 'r+b', buffering=0) as f:
                while not self.stop.is_set():
                    if seg is None:
                        seg = self._take()
                        if seg is None:
                            return
                    before = seg.pos
                    try:
                        self._fetch(seg, f)
                        if seg.left <= 0:
                            seg.busy = False
                            seg = None
                        fails = 0
                    except (FileChanged, CannotSplit, OSError, Exception) as e:
                        if isinstance(e, FileChanged) or getattr(e, 'errno', None) == 28:
                            self.error = e
                            self.stop.set()
                            return
                        fails = 1 if seg.pos > before else fails + 1
                        refused = getattr(e, 'status', None) in (403, 416, 429, 503) or isinstance(e, CannotSplit)
                        with self.lock:
                            give_up = (self.live > 1 and (refused or fails >= 4)) or fails >= 8
                            if give_up:
                                seg.busy = False
                                self.live -= 1
                                self.error = e
                                return
                        self.stop.wait(min(8, 0.4 * 2 ** fails))
        except BaseException as e:
            self.error = e
            self.stop.set()

    def view(self):
        with self.lock:
            segs = self._merged()
            live = self.live
        done = sum(p - s for s, p, _ in segs)
        t = self.total or 1
        return done, live, [[round(s / t, 4), round(p / t, 4), round((e + 1) / t, 4)] for s, p, e in segs[:96]]

    def run(self):
        global CURRENT
        if not self._load():
            self._create()
        self._save()
        CURRENT = self
        self.live = self.connections
        threads = [threading.Thread(target=self._work, daemon=True) for _ in range(self.connections)]
        for t in threads:
            t.start()
        speed, saved = Speed(), time.monotonic()
        while any(t.is_alive() for t in threads):
            done, live, segs = self.view()
            self.on_progress(done, self.total, speed.add(done), live, segs)
            if time.monotonic() - saved > 0.5:
                self._save()
                saved = time.monotonic()
            time.sleep(0.05 if self.total < 2 ** 22 else 0.3)
        CURRENT = None
        self._save()
        if any(s.left > 0 for s in self.segments):
            raise self.error or ConnectionError('The download stopped early')
        done, _, segs = self.view()
        self.on_progress(done, self.total, 0, 0, segs)
        try:
            os.remove(self.state_path)
        except OSError:
            pass


# ------------------------------------------------------------------ yt-dlp

def load_ytdlp():
    import yt_dlp
    from yt_dlp.downloader.common import FileDownloader
    from yt_dlp.downloader.http import HttpFD
    from yt_dlp.networking import Request
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor

    # The live speed limit replaces yt-dlp's fixed one, for fragments too.
    def slow_down(self, start_time, now, byte_counter):
        last = self.__dict__.get('_haul_last', 0)
        delta = byte_counter - last if byte_counter >= last else byte_counter
        self.__dict__['_haul_last'] = byte_counter
        LIMIT.consume(delta)
    FileDownloader.slow_down = slow_down

    # FFmpeg would open its own connection and go around the VPN or a SOCKS proxy.
    from yt_dlp.downloader.external import FFmpegFD
    if PRIVATE:
        def refuse(self, *args, **kwargs):
            raise RuntimeError('VPN_FFMPEG')
        FFmpegFD.real_download = refuse

    if GUARD:
        try:
            from yt_dlp.networking._curlcffi import CurlCFFIRH
            GUARD.guard_curl(CurlCFFIRH)
        except ImportError:
            pass

    # A finished file does not say which web page it came from.
    from yt_dlp.postprocessor.ffmpeg import FFmpegMetadataPP
    tags = FFmpegMetadataPP._get_metadata_opts

    def without_address(self, info):
        for opts in tags(self, info):
            if not (len(opts) == 2 and re.match(r'(purl|comment)=', str(opts[1]))):
                yield opts
    FFmpegMetadataPP._get_metadata_opts = without_address

    # The small FFmpeg package has no ffprobe; ffmpeg itself can tell the length.
    original_duration = FFmpegPostProcessor._get_real_video_duration

    def real_duration(self, filepath, fatal=True):
        if self.probe_available:
            return original_duration(self, filepath, fatal)
        import subprocess
        p = subprocess.run([self.executable, '-hide_banner', '-i', filepath], capture_output=True,
                           creationflags=0x08000000 if IS_WIN else 0, stdin=subprocess.DEVNULL)
        m = re.search(rb'Duration: (\d+):(\d+):([\d.]+)', p.stderr)
        if m:
            return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        if fatal:
            raise yt_dlp.utils.PostProcessingError('Could not read the length of the video')
        return None
    FFmpegPostProcessor._get_real_video_duration = real_duration

    # Plain HTTP files use many connections. Anything unusual falls back to yt-dlp.
    original_download = HttpFD.real_download

    def real_download(self, filename, info):
        tmp = self.temp_name(filename)
        usable = (type(self) is HttpFD and not self.params.get('test') and filename != '-'
                  and not info.get('request_data') and not info.get('is_live')
                  and not (info.get('http_headers') or {}).get('Range') and CONNECTIONS > 1
                  and (os.path.exists(tmp + '.state') or not os.path.exists(tmp)))
        if not usable:
            return original_download(self, filename, info)
        url = info['url']
        ext = {}
        target = self._get_impersonate_target(info)
        if target is not None:
            ext['impersonate'] = target

        def opener(start, end):
            headers = {**(info.get('http_headers') or {}), 'Accept-Encoding': 'identity',
                       'Range': f'bytes={start}-{end}'}
            return self.ydl.urlopen(Request(url, headers=headers, extensions=ext))

        chunk = (info.get('downloader_options') or {}).get('http_chunk_size') or 0
        started = time.time()
        try:
            probe = opener(0, 0)
            got = content_range(probe) if probe.status == 206 else None
            probe.close()
            if not got or got[2] < 2 * 1024 * 1024:
                raise CannotSplit

            def progress(done, total, speed, live, segs):
                self._hook_progress({
                    'status': 'downloading', 'downloaded_bytes': done, 'total_bytes': total,
                    'speed': speed or None, 'eta': (total - done) / speed if speed else None,
                    'filename': filename, 'tmpfilename': tmp, 'elapsed': time.time() - started,
                    'segments': segs, 'live': live}, info)

            wide = 8 if chunk else 32  # sites that ask for small requests get fewer connections
            SegmentedDownload(opener, tmp, got[2], str(info.get('format_id')), min(CONNECTIONS, wide),
                              progress, chunk).run()
        except Exception as e:
            if getattr(e, 'errno', None) == 28:
                raise
            print('Falling back to one connection:', repr(e), file=sys.stderr)
            for p in (tmp, tmp + '.state'):
                if os.path.exists(p):
                    os.remove(p)
            return original_download(self, filename, info)
        self.try_rename(tmp, filename)
        size = os.path.getsize(filename)
        self._hook_progress({'status': 'finished', 'downloaded_bytes': size, 'total_bytes': size,
                             'filename': filename, 'elapsed': time.time() - started}, info)
        return True

    HttpFD.real_download = real_download
    return yt_dlp


CONNECTIONS = 16
GUARD = None
PRIVATE = False  # traffic is tied to a VPN or a SOCKS proxy


class Log:
    def __init__(self):
        self.errors = []

    def debug(self, m):
        print(m, file=sys.stderr)

    info = debug

    def warning(self, m):
        print('WARNING', m, file=sys.stderr)

    def error(self, m):
        self.errors.append(m)
        print(m, file=sys.stderr)


def base_opts(spec):
    s = spec['settings']
    opts = {
        'logger': Log(), 'noprogress': True, 'color': 'never', 'noplaylist': not spec.get('playlist'),
        'socket_timeout': 20, 'retries': 10, 'fragment_retries': 10, 'extractor_retries': 3,
        'file_access_retries': 5, 'cachedir': os.path.join(spec['data'], 'cache'),
        'js_runtimes': {'quickjs': {'path': os.environ['HAUL_QJS']}} if os.environ.get('HAUL_QJS') else {'deno': {}, 'node': {}},
    }
    if spec.get('ffmpeg'):
        opts['ffmpeg_location'] = spec['ffmpeg']
    if s.get('proxy'):
        opts['proxy'] = proxy_of(s)
    if spec.get('bind'):
        # Every connection must leave from the VPN's own address. If the VPN drops, that
        # address is gone, so connections fail instead of using the normal line.
        opts['source_address'] = spec['bind']
    headers = {k: v for k, v in (('Referer', spec['opts'].get('referer')), ('User-Agent', spec['opts'].get('agent'))) if v}
    if headers:
        opts['http_headers'] = headers
    if text := site_cookies(spec):
        opts['cookiefile'] = io.StringIO(text)
    if s.get('browser'):
        opts['cookiesfrombrowser'] = (s['browser'], None, None, None)
    return opts


def proxy_of(s):
    # socks5h also looks up website names through the proxy, not through your provider.
    return re.sub(r'^socks5://', 'socks5h://', s.get('proxy') or '')


def site_cookies(spec):
    """Sign-ins made in Haul's own window, or passed on by the browser. They only ever exist in memory here."""
    return spec.get('cookies') or ''


def is_site(url):
    from yt_dlp.extractor import gen_extractor_classes
    return any(ie.IE_NAME != 'generic' and ie.suitable(url) for ie in gen_extractor_classes())


def sniff(ydl, url):
    """Look at an ordinary link: is it a file, or a page that may hold a video?"""
    from yt_dlp.networking import Request
    resp = ydl.urlopen(Request(url, headers={'Range': 'bytes=0-', 'Accept-Encoding': 'identity'}))
    ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
    disp = resp.headers.get('Content-Disposition') or ''
    path = urllib.parse.urlsplit(resp.url).path
    attached = disp.lower().startswith('attachment')
    stream = 'mpegurl' in ctype or 'dash+xml' in ctype or path.lower().endswith(('.m3u8', '.mpd', '.ism/manifest'))
    page = ctype in ('text/html', 'application/xhtml+xml', '') and not attached
    torrent = ctype == 'application/x-bittorrent' or path.lower().endswith('.torrent')
    encoded = (resp.headers.get('Content-Encoding') or 'identity') != 'identity'
    got = content_range(resp) if resp.status == 206 and not encoded else None
    length = resp.headers.get('Content-Length')
    return {
        'resp': resp, 'kind': 'torrent' if torrent else 'video' if stream or page else 'file',
        'name': file_name(disp, resp.url, ctype), 'split': bool(got),
        'size': got[2] if got else int(length) if length and length.isdigit() and not encoded else None,
        'tag': resp.headers.get('ETag') or resp.headers.get('Last-Modified') or '',
    }


def file_name(disp, url, ctype):
    from yt_dlp.utils import sanitize_filename
    name = ''
    m = re.search(r"filename\*\s*=\s*([\w-]+)'[^']*'([^;]+)", disp, re.I)
    if m:
        try:
            name = urllib.parse.unquote(m[2].strip().strip('"'), encoding=m[1])
        except LookupError:
            pass
    if not name and (m := re.search(r'filename\s*=\s*("([^"]*)"|[^;]+)', disp, re.I)):
        name = m[2] if m[2] is not None else m[1].strip()
        try:
            name = name.encode('latin-1').decode('utf-8')
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    if not name:
        name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1])
    name = HIDDEN.sub('', re.split(r'[\\/]', name)[-1])
    name = sanitize_filename(name, restricted=False).strip(' .') or 'download'
    root, ext = os.path.splitext(name)
    if not ext and (guess := mimetypes.guess_extension(ctype or '')):
        ext = guess
    if IS_WIN and re.fullmatch(r'(con|prn|aux|nul|com\d|lpt\d)', root, re.I):
        root = '_' + root
    while len((root + ext).encode()) > 200:
        root = root[:-1]
    return root + ext[:40]


def save_thumb(ydl, spec, url, headers=None):
    if not url or not url.startswith('http'):
        return None
    name = hashlib.sha1(url.encode()).hexdigest()
    path = os.path.join(spec['data'], 'thumbs', name)
    try:
        if not os.path.exists(path):
            from yt_dlp.networking import Request
            resp = ydl.urlopen(Request(url, headers=headers or {}))
            data = resp.read(3_000_001)
            image = data[:3] == b'\xff\xd8\xff' or data[:4] in (b'\x89PNG', b'GIF8') or data[8:12] in (b'WEBP', b'ftyp')
            if len(data) > 3_000_000 or not image:
                return None
            with open(path, 'wb') as f:
                f.write(data)
        return name
    except Exception:
        return None


def describe(info):
    """Which qualities a video has, with a size estimate where the site gives one."""
    best = {}
    for v in versions(info):
        old = best.setdefault(v['res'], {'res': v['res'], 'size': 0, 'fps': 0, 'hdr': False})
        old.update(size=max(old['size'], v['size']), fps=max(old['fps'], v['fps']), hdr=old['hdr'] or v['hdr'])
    return [best[h] for h in sorted(best, reverse=True)]


CODECS = (('avc', 'H.264'), ('h264', 'H.264'), ('hev', 'H.265'), ('hvc', 'H.265'), ('h265', 'H.265'), ('vp09', 'VP9'), ('vp9', 'VP9'), ('vp8', 'VP8'), ('av01', 'AV1'), ('av1', 'AV1'))


def versions(info):
    """Every single version of the picture that the site offers, best first."""
    size = lambda f: f.get('filesize') or f.get('filesize_approx') or 0
    fmts = info.get('formats') or []
    audio = max((size(f) for f in fmts if f.get('vcodec') == 'none' and f.get('acodec') != 'none'), default=0)
    out = {}
    for f in fmts:
        if f.get('vcodec') == 'none' or not f.get('height') or not re.fullmatch(r'[\w.=-]{1,80}', str(f.get('format_id') or '')):
            continue
        codec = str(f.get('vcodec') or '').lower()
        v = {'id': str(f['format_id']), 'res': min(f['height'], f.get('width') or f['height']), 'fps': round(f.get('fps') or 0),
             'hdr': str(f.get('dynamic_range') or 'SDR') != 'SDR', 'codec': next((n for k, n in CODECS if codec.startswith(k)), ''),
             'ext': str(f.get('ext') or '')[:8], 'size': size(f) + (audio if f.get('acodec') == 'none' else 0) if size(f) else 0,
             'rate': round(f.get('tbr') or 0)}
        key = (v['res'], v['fps'], v['hdr'], v['codec'], v['ext'])
        if key not in out or (v['rate'], v['size']) > (out[key]['rate'], out[key]['size']):
            out[key] = v
    return sorted(out.values(), key=lambda v: (v['res'], v['fps'], v['hdr'], v['rate']), reverse=True)[:60]


COMMON = 'en de es fr it pt nl pl tr ar hi bn ur ru uk ja ko zh-Hans zh-Hant id'.split()


def languages(info):
    """Spoken languages, if there is a choice, and subtitles."""
    code = lambda x: isinstance(x, str) and re.fullmatch(r'[A-Za-z0-9-]{1,20}', x)
    spoken = {}
    for f in info.get('formats') or []:
        if f.get('acodec') != 'none' and code(f.get('language')):
            spoken[f['language']] = max(spoken.get(f['language'], -99), f.get('language_preference') or -1)
    written = [k for k in info.get('subtitles') or {} if code(k) and k != 'live_chat']
    machine = info.get('automatic_captions') or {}
    more = [k for k in COMMON if k in machine and k not in written]
    return {'langs': sorted(spoken, key=lambda k: (-spoken[k], k))[:40] if len(spoken) > 1 else [],
            'subs': [{'code': k, 'auto': False} for k in written[:40]] + [{'code': k, 'auto': True} for k in more]}


# ---------------------------------------------------------------- pictures

def clean_name(text):
    return file_name('', 'http://x/' + urllib.parse.quote(str(text), safe=''), '')


def use_picture_engine(spec):
    import pictures
    pictures.setup(spec, site_cookies(spec), proxy_of(spec['settings']))
    return pictures


def may_have_pictures(error):
    return explain(error)['code'] in ('none', 'login', 'other', 'gone')


def find_other_media(spec, ydl, error):
    """No video by the usual way: look for streams in the page, then for pictures.

    Returns ('streams' or 'pictures', title, items), or raises the better explanation."""
    engine = use_picture_engine(spec)
    try:
        items = engine.post(spec['url'], clean_name)
        if items:
            return 'pictures', '', items
        if explain(error)['code'] in ('none', 'other'):
            title, items = engine.streams_in_page(ydl, spec['url'])
            if items:
                return 'streams', title, items
            items = engine.pictures_in_page(ydl, spec['url'], clean_name)
            if items:
                return 'pictures', items[0]['text'], items
    except Exception as e:
        print('Nothing else either:', repr(e), file=sys.stderr)
        if explain(error)['code'] == 'none' and explain(e)['code'] not in ('none', 'other'):
            raise e from None
    raise error


def read_post(spec):
    """An Instagram post that Haul's browser has already opened: yt-dlp gets its content instead of asking for it."""
    if not spec.get('page'):
        return
    from yt_dlp.extractor.instagram import InstagramIE
    post = json.loads(spec['page'])

    def known(self, url):
        info = self._extract_product(post, video_id=self._match_id(url), get_comments=False)
        if info.get('_type') != 'playlist' and not info.get('formats'):
            self.raise_no_formats('There is no video in this post', expected=True)
        return info
    InstagramIE._real_initialize = lambda self: None
    InstagramIE._real_extract = known


def pictures_of_post(spec, make_name):
    """The files of such a post, in the form that the picture engine uses."""
    from yt_dlp.utils import url_or_none
    post, items = json.loads(spec['page']), []
    by, text = str((post.get('user') or {}).get('username') or ''), str((post.get('caption') or {}).get('text') or '').strip()
    size = lambda f: (f.get('width') or 0) * (f.get('height') or 0)
    for n, m in enumerate(post.get('carousel_media') or [post], 1):
        video = [f for f in m.get('video_versions') or [] if url_or_none(f.get('url'))]
        files = video or [f for f in (m.get('image_versions2') or {}).get('candidates') or [] if url_or_none(f.get('url'))]
        if files:
            url = max(files, key=size)['url']
            ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
            ext = ext if re.fullmatch(r'\.(jpe?g|png|webp|heic|mp4)', ext) else '.mp4' if video else '.jpg'
            items.append({'name': make_name(f'{by} {post.get("code") or ""} {n}'.strip()[:90]) + ext, 'url': url, 'video': bool(video),
                          'headers': {'Referer': 'https://www.instagram.com/'}, 'by': by, 'text': text.split('\n')[0][:100]})
    return items


def is_photo_link(url):
    """Posts that can mix photos and videos, where yt-dlp would leave out the photos."""
    return bool(re.match(r'https?://(www\.)?instagram\.com/([\w.]+/)?p/', url))


def mixed_post(spec):
    """Pictures of such a post, or nothing if it is just one video."""
    if not is_photo_link(spec['url']) or spec['opts'].get('mode') == 'audio':
        return []
    try:
        items = pictures_of_post(spec, clean_name) if spec.get('page') else use_picture_engine(spec).post(spec['url'], clean_name)
    except Exception as e:
        print('Picture engine:', repr(e), file=sys.stderr)
        return []
    return [] if len(items) == 1 and items[0]['video'] else items


def show_pictures(spec, ydl, items):
    first = next((i for i in items if not i['video']), None)
    title = items[0]['text'] or (f"Post by {items[0]['by']}" if items[0]['by'] else 'Pictures')
    emit('result', kind='gallery', title=title, by=items[0]['by'],
         thumb=save_thumb(ydl, spec, first['url'], first['headers']) if first else None,
         entries=[{'title': i['name'], 'url': spec['url'], 'item': n, 'video': i['video']} for n, i in enumerate(items, 1)])


def download_pictures(spec, ydl, items):
    from yt_dlp.networking import Request
    from yt_dlp.utils import sanitize_filename
    picks = set(spec['opts'].get('picks') or [])
    items = [i for n, i in enumerate(items, 1) if not picks or n in picks]
    if not items:
        raise RuntimeError('No video formats found on this page')
    title = items[0]['text'] or f"Post by {items[0]['by'] or 'someone'}"
    first = next((i for i in items if not i['video']), None)
    emit('meta', kind='gallery', title=title, by=items[0]['by'], count=len(items),
         thumb=save_thumb(ydl, spec, first['url'], first['headers']) if first else None)
    done, speed, count, last = 0, Speed(), len(items), 0
    for n, item in enumerate(items):
        part = os.path.join(spec['tmp'], item['name'])
        if os.path.exists(part):  # finished before a pause
            done += os.path.getsize(part)
            continue
        resp = ydl.urlopen(Request(item['url'], headers=item['headers']))
        size, got = int(resp.headers.get('Content-Length') or 0), 0
        with open(part + '.part', 'wb') as f:
            while chunk := resp.read(65536):
                f.write(chunk)
                got += len(chunk)
                done += len(chunk)
                LIMIT.consume(len(chunk))
                if time.monotonic() - last > 0.3:
                    last = time.monotonic()
                    share = got / size if size else 0.5
                    emit('progress', done=done, total=None, speed=speed.add(done), live=1, eta=None, frag=[n + 1, count],
                         segs=[[k / count, (k + (1 if k < n else share if k == n else 0)) / count, (k + 1) / count]
                               for k in range(min(count, 96))])
        resp.close()
        if size and got != size and not resp.headers.get('Content-Encoding'):
            raise ConnectionError('The connection closed early')
        os.replace(part + '.part', part)
    folder = target_folder(spec, 'picture', '', spec['url'])
    os.makedirs(folder, exist_ok=True)
    if count == 1:
        final = unique(os.path.join(folder, items[0]['name']))
        os.replace(os.path.join(spec['tmp'], items[0]['name']), final)
    else:
        final = unique(os.path.join(folder, sanitize_filename(HIDDEN.sub('', f"{items[0]['by']} {title}").strip()[:80]).strip(' .') or 'Pictures'))
        os.makedirs(final)
        for item in items:
            os.replace(os.path.join(spec['tmp'], item['name']), os.path.join(final, item['name']))
    emit('done', path=final, size=done)


def download_profile(spec, ydl):
    """Every photo and video of a profile, slowly. What is already there is skipped."""
    from yt_dlp.networking import Request
    engine = use_picture_engine(spec)
    site, name = engine.profile_of(spec['url']) or ('', 'Profile')
    want, limit = spec['opts'].get('want') or 'all', int(spec['opts'].get('newest') or 0)
    folder = os.path.join(target_folder(spec, 'picture', '', spec['url']), clean_name(f'{site.capitalize()} {name}'))
    os.makedirs(folder, exist_ok=True)
    emit('meta', kind='profile', title=f'{name} on {site.capitalize()}', by=name)
    state = {'posts': 0, 'new': 0, 'old': 0, 'bytes': 0, 'last': 0, 'thumb': False}
    speed = Speed()

    def report(force=False):
        if force or time.monotonic() - state['last'] > 0.4:
            state['last'] = time.monotonic()
            emit('progress', done=state['bytes'], total=None, speed=speed.add(state['bytes']), live=1, eta=None,
                 count=state['new'], known=state['old'])

    class Enough(Exception):
        pass

    def on_post():
        state['posts'] += 1
        if limit and state['posts'] > limit:
            raise Enough

    def on_file(item):
        if (want == 'photos' and item['video']) or (want == 'videos' and not item['video']):
            return
        final = os.path.join(folder, item['name'])
        if os.path.exists(final):
            state['old'] += 1
            return report()
        part = os.path.join(spec['tmp'], 'file.part')
        resp = ydl.urlopen(Request(item['url'], headers=item['headers']))
        size, got = int(resp.headers.get('Content-Length') or 0), 0
        with open(part, 'wb') as f:
            while chunk := resp.read(65536):
                f.write(chunk)
                got += len(chunk)
                state['bytes'] += len(chunk)
                LIMIT.consume(len(chunk))
                report()
        resp.close()
        if size and got != size and not resp.headers.get('Content-Encoding'):
            raise ConnectionError('The connection closed early')
        os.replace(part, final)
        state['new'] += 1
        if not state['thumb'] and not item['video']:
            state['thumb'] = True
            emit('meta', thumb=save_thumb(ydl, spec, item['url'], item['headers']))
        report(True)

    url = spec['url']
    if site == 'instagram':
        from gallery_dl import config
        config.set(('extractor', 'instagram'), 'include', 'reels' if want == 'videos' else 'posts')
    try:
        engine.walk(url, clean_name, on_file, on_post)
    except Enough:
        pass
    if not state['new'] and not state['old']:
        raise RuntimeError('PROFILE_EMPTY')
    emit('done', path=folder, size=state['bytes'], count=state['new'], known=state['old'])


# ------------------------------------------------------------- the four jobs

def probe(spec):
    yt_dlp = load_ytdlp()
    url = spec['url']
    read_post(spec)
    opts = {**base_opts(spec), 'extract_flat': 'in_playlist', 'skip_download': True, 'playlistend': 1000}
    with yt_dlp.YoutubeDL(opts) as ydl:
        profile = use_picture_engine(spec).profile_of(url)
        if profile and (profile[0] == 'instagram' or not is_site(url)):
            return emit('result', kind='profile', title=f'{profile[1]} on {profile[0].capitalize()}', by=profile[1], site=profile[0])
        if not is_site(url):
            s = sniff(ydl, url)
            s.pop('resp').close()
            if s['kind'] != 'video':
                poster = spec['opts'].get('poster')
                return emit('result', kind=s['kind'], title=s['name'], size=s['size'], split=s['split'], thumb=save_thumb(ydl, spec, poster, {'Referer': spec['opts'].get('referer') or url}))
        if not spec.get('playlist') and (items := mixed_post(spec)):
            return show_pictures(spec, ydl, items)
        try:
            info = ydl.extract_info(url, download=False)
        except Exception as e:
            if not may_have_pictures(e):
                raise
            kind, title, items = find_other_media(spec, ydl, e)
            if kind == 'pictures':
                return show_pictures(spec, ydl, items)
            many = len(items) > 1
            return emit('result', kind='video', title=title or url, by='', site='', entries=[
                {'title': f'{title or "Video"} ({n})' if many else title or 'Video', 'url': i['url'], 'ref': i['ref']}
                for n, i in enumerate(items, 1)])
        common = {
            'kind': 'video', 'title': info.get('title') or url, 'by': info.get('uploader') or info.get('channel') or '',
            'site': info.get('extractor_key') or '',
        }
        if info.get('_type') in ('playlist', 'multi_video'):
            entries = []
            for i, e in enumerate(info.get('entries') or [], 1):
                if not e:
                    continue
                own = e.get('_type') in ('url', 'url_transparent') and str(e.get('url', '')).startswith('http')
                entries.append({'title': e.get('title') or f'Video {i}', 'duration': e.get('duration'),
                                'url': e['url'] if own else url, 'item': None if own else i})
            if not entries:
                raise RuntimeError('No video formats found on this page')
            return emit('result', **common, entries=entries)
        thumb = info.get('thumbnail') or ((info.get('thumbnails') or [{}])[-1]).get('url')
        emit('result', **common, duration=info.get('duration'),
             thumb=save_thumb(ydl, spec, thumb) or save_thumb(ydl, spec, spec['opts'].get('poster'), {'Referer': spec['opts'].get('referer') or url}),
             qualities=describe(info), versions=versions(info), **languages(info), live=bool(info.get('is_live')),
             in_list=bool(re.search(r'[?&]list=', url)) and not spec.get('playlist'))


def mark_all(path):
    """Unpacked files get the mark too, or Windows and macOS would no longer check them."""
    if IS_MAC:
        import subprocess
        subprocess.run(['xattr', '-r', '-w', 'com.apple.quarantine', f'0081;{int(time.time()):x};Haul;', path], capture_output=True)
    elif IS_WIN:
        for root, _, files in os.walk(path) if os.path.isdir(path) else [(os.path.dirname(path), [], [os.path.basename(path)])]:
            for n in files:
                mark_downloaded(os.path.join(root, n))


def length_of(spec, path):
    """How long is this video or sound? None if that can't be told."""
    import subprocess
    if not spec.get('ffmpeg'):
        return None
    try:
        r = subprocess.run([spec['ffmpeg'], '-hide_banner', '-nostdin', '-i', path], capture_output=True, timeout=60, creationflags=0x08000000 if IS_WIN else 0)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(rb'Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)', r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None


def right_length(spec, path):
    """You chose a video of a certain length. If the site sent something else, such as an advert, it is not saved."""
    want = spec['opts'].get('expect')
    if not want or spec['opts'].get('clip') or spec['opts'].get('sponsor'):
        return
    got = length_of(spec, path)
    if got and abs(got - want) > max(6, want * .06):
        raise RuntimeError(f'WRONG_VIDEO: {got:.0f} s instead of {want:.0f} s')


def study(spec):
    """Reads the playlists that a page has loaded: how long, which parts belong together, are they locked? The same rules as in choose.js."""
    from concurrent.futures import ThreadPoolExecutor
    from yt_dlp.networking import Request
    yt_dlp = load_ytdlp()
    locked = re.compile(r'METHOD=SAMPLE-AES|KEYFORMAT="(com\.apple\.streamingkeydelivery|com\.microsoft\.playready|urn:uuid:edef8ba9)|skd://', re.I)
    with yt_dlp.YoutubeDL(base_opts(spec)) as ydl:
        def read(url, ref):
            try:
                return ydl.urlopen(Request(url, headers={'Referer': ref} if ref else {})).read(2_000_000).decode('utf-8', 'replace')
            except Exception as e:
                print('Playlist:', repr(e), file=sys.stderr)
                return ''

        def total(text):
            return sum(float(x) for x in re.findall(r'#EXTINF:([\d.]+)', text)) if '#EXT-X-ENDLIST' in text else 0

        def one(x):
            text, out = read(x['url'], x['ref']), dict(x)
            if x['kind'] == 'mpd':
                d = re.search(r'mediaPresentationDuration="P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?', text)
                out.update(master=True, live='type="dynamic"' in text, locked=bool(re.search(r'<(\w+:)?ContentProtection[^>]+(edef8ba9|9a04f079|94ce86fb)', text, re.I)),
                           length=sum(float(v or 0) * k for v, k in zip(d.groups(), (86400, 3600, 60, 1))) if d else 0, res=max([int(h) for h in re.findall(r'\bheight="(\d+)"', text)] or [0]))
            elif '#EXT-X-STREAM-INF' in text:
                full = lambda u: urllib.parse.urljoin(x['url'], u)
                parts = [full(s.strip()) for s in text.splitlines() if s.strip() and not s.startswith('#')]
                first = read(parts[0], x['ref']) if parts else ''
                out.update(master=True, parts=[*parts, *(full(u) for u in re.findall(r'URI="([^"]+)"', text))][:200], locked=bool(locked.search(text) or locked.search(first)),
                           live=bool(first) and '#EXT-X-ENDLIST' not in first, length=total(first), res=max([int(h) for h in re.findall(r'RESOLUTION=\d+x(\d+)', text)] or [0]))
            else:
                out.update(locked=bool(locked.search(text)), live=bool(text) and '#EXT-X-ENDLIST' not in text, length=total(text))
            return out
        with ThreadPoolExecutor(6) as pool:
            emit('result', items=list(pool.map(one, spec['items'])))


def fetch(spec):
    """Loads one part of the translator, over the same connection as downloads."""
    yt_dlp = load_ytdlp()
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import HTTPError
    with yt_dlp.YoutubeDL({**base_opts({**spec, 'cookies': '', 'data': ''}), 'cookiefile': None}) as ydl:
        # Mozilla stores its languages already compressed, and refuses programs that do not say they know that kind.
        for n, kinds in enumerate(KINDS := ('zstd, identity', '*', 'gzip, deflate, br, zstd')):
            try:
                resp, done = ydl.urlopen(Request(spec['url'], headers={'Accept': '*/*', 'Accept-Encoding': kinds})), 0
                break
            except HTTPError as e:
                if e.status != 406 or n == len(KINDS) - 1:
                    raise
        with open(spec['to'], 'wb') as f:
            while chunk := resp.read(262144):
                done += len(chunk)
                if done > spec['most']:
                    raise RuntimeError('This file is larger than expected')
                f.write(chunk)
    emit('result', size=done)


def finish_file(spec, final, unpack):
    """Report a finished file, unpacked if wished. A bad archive never costs you the download."""
    import archive
    size, note, path, done = os.path.getsize(final), '', final, False
    if unpack and (archive.can(final) or spec['task'] == 'unpack'):
        emit('stage', text='Unpacking')
        try:
            path = archive.unpack(final, spec['tmp'], unique)
            mark_all(path)
            done = True
            if spec['settings'].get('unpack_delete'):
                os.remove(final)
        except archive.Problem as e:
            note = str(e)
        except OSError as e:
            print(repr(e), file=sys.stderr)
            note = 'There is no space left to unpack this archive.' if e.errno == 28 else 'This archive could not be unpacked.'
    emit('done', path=path, size=size, note=note, unpacked=done)


def unpack_again(spec):
    os.makedirs(spec['tmp'], exist_ok=True)
    finish_file(spec, spec['path'], True)


def download_file(spec, ydl, s):
    from yt_dlp.networking import Request
    resp, total = s['resp'], s['size']
    if spec['opts'].get('name'):
        s['name'] = clean_name(spec['opts']['name'])[:120] + os.path.splitext(s['name'])[1]
    folder = target_folder(spec, 'file', s['name'], spec['url'])
    emit('meta', kind='file', title=s['name'], total=total)
    part = os.path.join(spec['tmp'], 'file.part')
    url = resp.url if spec['url'].split('#')[0] == resp.url else spec['url']

    def progress(done, total, speed, live=1, segs=None):
        emit('progress', done=done, total=total, speed=speed, live=live, segs=segs,
             eta=(total - done) / speed if speed and total else None)

    if s['split'] and total and total > 0:
        resp.close()

        def opener(start, end):
            return ydl.urlopen(Request(url, headers={'Accept-Encoding': 'identity', 'Range': f'bytes={start}-{end}'}))
        # After "change link" the server may differ, so only the size can be compared.
        tag = '' if spec['opts'].get('relinked') else s['tag']
        if spec['opts'].get('relinked') and os.path.exists(part + '.state'):
            with open(part + '.state', encoding='utf-8') as f:
                st = json.load(f)
            st['tag'] = ''
            with open(part + '.state', 'w', encoding='utf-8') as f:
                json.dump(st, f)
        SegmentedDownload(opener, part, total, tag, CONNECTIONS, progress).run()
    else:
        # No ranges on this server: one connection, from the start.
        done, speed, last = 0, Speed(), 0
        with open(part, 'wb') as f:
            while chunk := resp.read(65536):
                f.write(chunk)
                done += len(chunk)
                LIMIT.consume(len(chunk))
                if time.monotonic() - last > 0.3:
                    last = time.monotonic()
                    progress(done, total, speed.add(done))
        resp.close()
        if total and done != total:
            raise ConnectionError('The connection closed early')
        progress(done, done, 0, 0)
    right_length(spec, part)
    os.makedirs(folder, exist_ok=True)
    final = unique(os.path.join(folder, s['name']))
    os.replace(part, final)
    mark_downloaded(final)
    finish_file(spec, final, spec['settings'].get('unpack'))


KINDS = {
    'Music': '.mp3 .m4a .flac .wav .ogg .opus .aac', 'Video': '.mp4 .mkv .webm .mov .avi .m4v .ts',
    'Pictures': '.jpg .jpeg .png .gif .webp .heic .svg', 'Archives': '.zip .rar .7z .tar .gz .xz .bz2 .zst',
    'Documents': '.pdf .doc .docx .xls .xlsx .ppt .pptx .txt .csv .epub .odt',
    'Programs': '.exe .msi .dmg .pkg .deb .rpm .appimage .iso',
}


def target_folder(spec, kind, name, url):
    folder, how = spec['settings']['folder'], spec['settings'].get('sort')
    if how == 'type':
        if kind != 'file':
            return os.path.join(folder, {'audio': 'Music', 'video': 'Video', 'picture': 'Pictures'}.get(kind, 'Torrents'))
        ext = os.path.splitext(name)[1].lower()
        return os.path.join(folder, next((k for k, v in KINDS.items() if ext and ext in v.split()), 'Other'))
    if how == 'site':
        host = re.sub(r'^(www|m|mobile)\.', '', urllib.parse.urlsplit(url).hostname or 'Other')
        return os.path.join(folder, re.sub(r'[^\w.-]', '_', host))
    return folder


STAGES = {
    'Merger': 'Joining picture and sound', 'ExtractAudio': 'Converting the sound',
    'EmbedThumbnail': 'Adding the cover picture', 'Metadata': 'Adding title and artist',
    'ModifyChapters': 'Cutting out sponsor segments', 'EmbedSubtitle': 'Adding subtitles',
    'SponsorBlock': 'Looking up sponsor segments', 'MoveFiles': 'Saving',
}


def video_opts(spec, yt_dlp, extras):
    o, s = spec['opts'], spec['settings']
    audio = o.get('mode') == 'audio'
    q = '' if audio else '%(height& {}p|)s'
    own = clean_name(o['name'])[:120] if o.get('name') else ''
    name = own.replace('%', '%%') or '%(title).120B [%(id).40B]'
    clip = o.get('clip')
    cut = f' {int(clip[0])}-{int(clip[1]) if clip[1] else "end"}s' if clip else ''
    opts = {
        **base_opts(spec),
        # Finished in the job's own folder, so files you already have are never reused or replaced.
        'paths': {'home': os.path.join(spec['tmp'], 'ready'), 'temp': spec['tmp']},
        'outtmpl': {'default': f'{name}{q}{cut}.%(ext)s'},
        'windowsfilenames': True, 'concurrent_fragment_downloads': min(8, CONNECTIONS), 'overwrites': False,
        'postprocessors': [], 'updatetime': False,
    }
    pps = opts['postprocessors']
    if spec.get('item'):
        opts.update(playlist_items=str(spec['item']), noplaylist=False)
    if clip and not PRIVATE:
        opts['download_ranges'] = yt_dlp.utils.download_range_func(None, [(clip[0], clip[1] or float('inf'))])
        opts['force_keyframes_at_cuts'] = True
    sponsor = o.get('sponsor') and not clip
    if sponsor:
        pps.append({'key': 'SponsorBlock', 'categories': ['sponsor', 'selfpromo', 'interaction'],
                    'when': 'after_filter'})

    def spoken(choice):
        """The language you picked comes first, if the video has it."""
        if not o.get('lang'):
            return choice
        first = [re.sub(r'\bba\b', f"ba[language={o['lang']}]", x) for x in choice.split('/') if re.search(r'\bba\b', x)]
        return '/'.join([*first, choice])

    if audio:
        codec = o.get('audio', 'mp3')
        opts['format'] = spoken('ba[acodec^=mp4a]/ba/b' if codec == 'm4a' else 'ba/b')
        pps.append({'key': 'FFmpegExtractAudio', 'preferredcodec': {'original': 'best'}.get(codec, codec),
                    'preferredquality': '0'})
    else:
        # One exact version, if you picked one. Should the site no longer have it, the same resolution is the next best.
        opts['format'] = spoken((f"{o['fmt']}+ba/{o['fmt']}/" if o.get('fmt') else '') + 'bv*+ba/b')
        res = o.get('res')
        sort = [f'res:{res}' if res else 'res']
        if o.get('container', 'mp4') == 'mp4':
            opts['format_sort'] = [*sort, 'vcodec:h264', 'acodec:m4a']
            opts['merge_output_format'] = 'mp4'
        else:
            opts['format_sort'] = sort
            opts['merge_output_format'] = 'mkv'
        if o.get('subs') and extras:
            opts.update(writesubtitles=True, writeautomaticsub=True, subtitlesformat='srt/vtt/best',
                        subtitleslangs=[x for x in re.split(r'[,\s]+', o['subs']) if x])
            pps.append({'key': 'FFmpegEmbedSubtitle', 'already_have_subtitle': False})
    if sponsor:
        pps.append({'key': 'ModifyChapters', 'remove_sponsor_segments': ['sponsor', 'selfpromo', 'interaction']})
    if s.get('tags', True):
        pps.append({'key': 'FFmpegMetadata', 'add_chapters': True, 'add_metadata': True})
        if extras and not clip:
            opts['writethumbnail'] = True
            pps.append({'key': 'EmbedThumbnail', 'already_have_thumbnail': False})
    return opts


def cutter(ydl, start, end):
    """Cuts on this computer. Needs the whole video first, but no second connection."""
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
    from yt_dlp.utils import prepend_extension

    class Cut(FFmpegPostProcessor):
        def run(self, info):
            path = info['filepath']
            temp = prepend_extension(path, 'cut')
            encode = ['-c:v', 'libx264', '-crf', '18', '-preset', 'veryfast'] if path.endswith(('.mp4', '.mkv', '.mov')) else []
            length = ['-t', str(end - start)] if end else []
            emit('stage', text='Cutting out your part')
            self.real_run_ffmpeg([(path, ['-ss', str(start), *length])], [(temp, encode)])
            os.replace(temp, path)
            return [], info
    return Cut(ydl)


def download_video(spec, yt_dlp, extras=True):
    parts, state = {}, {'last': 0, 'meta': False, 'final': None}

    def meta(info):
        if state['meta']:
            return
        state['meta'] = True
        emit('meta', kind='video', title=spec['opts'].get('name') or info.get('title') or spec['url'], by=info.get('uploader') or '',
             site=info.get('extractor_key'), duration=info.get('duration'))
        emit('meta', thumb=save_thumb(ydl, spec, info.get('thumbnail')))

    def on_progress(d):
        info = d.get('info_dict') or {}
        meta(info)
        if d['status'] not in ('downloading', 'finished') or info.get('ext') in ('srt', 'vtt'):
            return
        done = d.get('downloaded_bytes') or 0
        total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
        parts[d.get('filename')] = (done, max(done, total))
        now = time.monotonic()
        if d['status'] == 'downloading' and now - state['last'] < 0.3:
            return
        state['last'] = now
        got = sum(p[0] for p in parts.values())
        known = sum(p[1] for p in parts.values())
        fmts = state.get('formats') or []
        planned = sum((f.get('filesize') or f.get('filesize_approx') or 0) for f in fmts)
        want = max(known, planned) if len(parts) < len(fmts) else known
        speed = d.get('speed') or 0
        emit('progress', done=got, total=want or None, speed=speed, segs=d.get('segments'),
             live=d.get('live') or 1, eta=(want - got) / speed if speed and want else None,
             frag=[d.get('fragment_index'), d.get('fragment_count')] if d.get('fragment_count') else None)

    def on_post(d):
        if d['status'] == 'started' and d['postprocessor'] in STAGES:
            emit('stage', text=STAGES[d['postprocessor']])

    opts = video_opts(spec, yt_dlp, extras)
    opts['progress_hooks'] = [on_progress]
    opts['postprocessor_hooks'] = [on_post]

    class YDL(yt_dlp.YoutubeDL):
        def prepare_filename(self, *a, **k):
            path = super().prepare_filename(*a, **k)
            return os.path.join(os.path.dirname(path), HIDDEN.sub('', os.path.basename(path))) if path else path

        def process_info(self, info):
            state['formats'] = info.get('requested_formats') or [info]
            meta(info)
            return super().process_info(info)

    with YDL(opts) as ydl:
        if PRIVATE and spec['opts'].get('clip'):
            ydl._pps['post_process'].insert(0, cutter(ydl, *spec['opts']['clip']))
        info = ydl.extract_info(spec['url'], download=True)
        if info and info.get('entries') is not None:
            info = next((e for e in info['entries'] if e), None)
        done = (info or {}).get('requested_downloads') or []
        if not done or not os.path.exists(done[0].get('filepath', '')):
            raise RuntimeError('; '.join(opts['logger'].errors) or 'Nothing was downloaded')
        ready = done[0]['filepath']
        right_length(spec, ready)
        folder = target_folder(spec, 'audio' if spec['opts'].get('mode') == 'audio' else 'video', '', spec['opts'].get('referer') or spec['url'])
        os.makedirs(folder, exist_ok=True)
        path = unique(os.path.join(folder, os.path.basename(ready)))
        os.replace(ready, path)
        emit('done', path=path, size=os.path.getsize(path), res=info.get('height'),
             codec=(info.get('vcodec') or '').split('.')[0])


def download(spec):
    if spec['url'].startswith('magnet:') or spec.get('torrent'):
        return download_torrent(spec)
    yt_dlp = load_ytdlp()
    read_post(spec)
    audio = spec['opts'].get('mode') == 'audio'
    if not spec.get('item') and not audio:
        profile = use_picture_engine(spec).profile_of(spec['url'])
        if profile and (spec.get('kind') == 'profile' or profile[0] == 'instagram' or not is_site(spec['url'])):
            if spec.get('kind') != 'profile':  # one of several pasted links: nobody chose an amount
                spec['opts'].setdefault('newest', 100)
            with yt_dlp.YoutubeDL(base_opts(spec)) as ydl:
                return download_profile(spec, ydl)
    if not spec.get('item') and not is_site(spec['url']):
        with yt_dlp.YoutubeDL(base_opts(spec)) as ydl:
            s = sniff(ydl, spec['url'])
            if s['kind'] == 'torrent':
                spec['torrent'] = os.path.join(spec['tmp'], 'source.torrent')
                with open(spec['torrent'], 'wb') as f:
                    f.write(s['resp'].read(20_000_000))
                s['resp'].close()
                return download_torrent(spec)
            media = s['name'].lower().endswith(tuple((KINDS['Video'] + ' ' + KINDS['Music']).split()))
            wants_video_tools = media and (audio or spec['opts'].get('clip'))
            if s['kind'] == 'file' and not wants_video_tools:
                return download_file(spec, ydl, s)
            s['resp'].close()
    if not spec.get('item') and (items := mixed_post(spec)):
        with yt_dlp.YoutubeDL(base_opts(spec)) as ydl:
            return download_pictures(spec, ydl, items)
    if spec.get('kind') != 'gallery':
        try:
            return download_video(spec, yt_dlp)
        except Exception as e:
            error = e
        # A missing subtitle or cover must not cost you the video.
        if re.search(r'subtitle|thumbnail|EmbedThumbnail|mutagen', str(error), re.I):
            return download_video(spec, yt_dlp, extras=False)
        if spec.get('item') or not may_have_pictures(error):
            raise error
    else:
        error = RuntimeError('No video formats found on this page')
    with yt_dlp.YoutubeDL(base_opts(spec)) as ydl:
        kind, title, items = find_other_media(spec, ydl, error)
        if kind == 'pictures':
            if audio or spec['opts'].get('clip'):
                raise error
            return download_pictures(spec, ydl, items)
    first = items[0]
    spec['opts'].update(referer=first['ref'], name=spec['opts'].get('name') or title)
    download_video({**spec, 'url': first['url']}, yt_dlp)


def download_torrent(spec):
    if os.environ.get('HAUL_ARIA2C'):
        import phone
        if not os.path.isdir(os.path.join(spec['data'], 'torrent-engine', 'on')):
            raise RuntimeError('TORRENT_OFF')
        if spec['settings'].get('proxy') and not spec.get('bind'):
            raise RuntimeError('TORRENT_PROXY')
        folder = target_folder(spec, 'torrent', '', '')
        os.makedirs(folder, exist_ok=True)
        return phone.torrent(spec, folder, emit, LIMIT)
    sys.path.insert(0, os.path.join(spec['data'], 'torrent-engine'))
    try:
        import libtorrent as lt
    except ImportError:
        raise RuntimeError('TORRENT_OFF')
    bind = spec.get('bind')
    if spec['settings'].get('proxy') and not bind:
        raise RuntimeError('TORRENT_PROXY')
    folder = target_folder(spec, 'torrent', '', '')
    os.makedirs(folder, exist_ok=True)
    tied = {'listen_interfaces': f'{bind}:0', 'outgoing_interfaces': bind, 'enable_lsd': False,
            'anonymous_mode': True} if bind else {}
    ses = lt.session({'listen_interfaces': '0.0.0.0:0,[::]:0', 'alert_mask': 0, 'user_agent': 'Haul',
                      'upload_rate_limit': 100_000, 'enable_upnp': False, 'enable_natpmp': False,
                      'enable_lsd': True, 'allow_multiple_connections_per_ip': True, **tied})
    if spec.get('torrent'):
        params = lt.add_torrent_params()
        params.ti = lt.torrent_info(spec['torrent'])
    else:
        params = lt.parse_magnet_uri(spec['url'])
    params.save_path = folder
    h = ses.add_torrent(params)
    for peer in spec.get('peers') or []:
        h.connect_peer(tuple(peer))
    named, rate = False, None
    while True:
        st = h.status()
        if rate != LIMIT.rate:
            rate = LIMIT.rate
            ses.apply_settings({'download_rate_limit': rate})
        if st.errc.value():
            raise RuntimeError(st.errc.message())
        if st.has_metadata and not named:
            named = True
            emit('meta', kind='torrent', title=st.name, total=st.total_wanted)
        emit('progress', done=st.total_wanted_done, total=st.total_wanted or None, speed=st.download_payload_rate,
             live=st.num_peers, peers=st.num_peers,
             eta=(st.total_wanted - st.total_wanted_done) / st.download_payload_rate if st.download_payload_rate else None)
        if st.has_metadata and st.is_finished:
            break
        time.sleep(0.5)
    h.flush_cache()
    h.pause()
    time.sleep(0.5)
    path = os.path.join(folder, h.status().name)
    emit('done', path=path, size=h.status().total_wanted)


# ------------------------------------------------------------------- errors

ERRORS = [
    ('wrong', r'WRONG_VIDEO', 'The site sent a different video than the one you chose, so Haul did not keep it. Play the video for a moment, then try again.'),
    ('none', r'PROFILE_EMPTY', 'No photos or videos were found on this profile. If it is private, only its followers can see them.'),
    ('vpn', r'as source address|assign requested address|Errno (49|99)\b|WinError 10049',
     'The VPN connection dropped, so Haul stopped before anything went over your normal line.'),
    ('private', r'VPN_FFMPEG', "This kind of stream can't be kept inside the VPN or proxy, so Haul did not load it."),
    ('private', r'TORRENT_PROXY', 'Torrents would go around the proxy, so Haul did not start this one. Use a VPN instead.'),
    ('local', r'LOCAL_NETWORK', 'This link leads into your own home network instead of the internet, so Haul stopped. Websites use this trick to attack routers.'),
    ('private', r'PROXY_BYPASS', 'Something in this download would have gone around Tor or the proxy, so Haul stopped it.'),
    ('dns', r'DNS_PRIVATE', "Haul couldn't look up the site inside your VPN, and it does not ask your internet provider instead. Try again, or choose another VPN server."),
    ('drm', r'\bDRM\b', "This video is copy-protected (DRM), so it can't be downloaded."),
    ('torrent', r'TORRENT_OFF', 'Torrents are switched off. Turn them on in Settings, then try again.'),
    ('cookies', r'could not (copy|find|decrypt).*cookie|cookies? database|failed to decrypt|Operation not permitted.*Cookies',
     "Haul couldn't read your sign-in from that browser. Firefox works most reliably: sign in to the site there, "
     'then choose Firefox in Settings.'),
    ('login', r'sign in|log ?in|logged.in|login page|AuthRequired|Authentication|--cookies|private video|members.only|account|rate-limit reached|empty media response',
     'The site only shows this to signed-in people.'),
    ('geo', r'(not|un)available (in|from) your (country|location)|geo.?restrict', "The site doesn't offer this in your country."),
    ('gone', r'HTTP Error (404|410)|video unavailable|has been removed|no longer available|does not exist',
     'This is no longer there. Check the link.'),
    ('none', r'Unsupported URL|No video formats|no video could be found|There.s no video|There is no video in this post',
     'No video was found on that page. Open the video itself and copy that link.'),
    ('disk', r'No space left|not enough space|Errno 28', 'The disk is full. Free up some space, then try again.'),
    ('denied', r'Permission denied|Access is denied|Operation not permitted|Read-only file',
     "Haul can't write to the download folder. Choose another one in Settings."),
    ('changed', r'has changed', 'The file on the server changed. Start again to get the new version.'),
    ('refused', r'HTTP Error (401|403)', 'The server refused the download. The link may have expired: copy it again and use “Change link”.'),
    # Without a sign-in Instagram answers the engine like this, no matter how long you wait.
    ('login', r'\[instagram[^\]]*\].*(HTTP Error (429|401|403)|Too Many Requests)', 'Instagram did not show this without a sign-in.'),
    ('busy', r'HTTP Error (429|5\d\d)|Too Many Requests', 'The site is busy or wants a break. Try again in a few minutes.'),
    ('network', r'timed? ?out|connection|resolve|getaddrinfo|network|unreachable|SSL|closed early|IncompleteRead',
     'The connection failed. Check your internet connection.'),
]
RETRY = {'dns', 'network', 'busy', 'other', 'vpn'}


def explain(e):
    text = re.sub(r'\x1b\[[\d;]*m', '', str(e) or repr(e))
    if type(e).__name__ in ('AuthRequired', 'AuthenticationError', 'AuthorizationError'):
        text = f'AuthRequired: {text}'
    if getattr(e, 'errno', None) == 28:
        text += ' No space left'
    for code, pattern, message in ERRORS:
        if re.search(pattern, text, re.I):
            break
    else:
        code, message = 'other', "The download didn't work. Updating the engine in Settings often fixes this."
    return {'code': code, 'message': message, 'detail': text[:1500], 'retry': code in RETRY}


def listen():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if 'rate' in msg:
            LIMIT.set(msg['rate'])
        if msg.get('stop'):
            save_position()
            emit('saved')
    # The app is gone: keep what we have and take helpers such as FFmpeg along.
    save_position()
    if IS_WIN:
        import subprocess
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(os.getpid())], creationflags=0x08000000, capture_output=True)
    elif os.getpgrp() == os.getpid():
        os.killpg(os.getpid(), 9)
    os._exit(3)


def save_position():
    current = CURRENT
    if current:
        try:
            current._save()
        except Exception:
            pass


def whoami(spec):
    """What a website sees of you, over exactly the connection that downloads use."""
    yt_dlp = load_ytdlp()
    with yt_dlp.YoutubeDL(base_opts({**spec, 'data': ''})) as ydl:
        text = ydl.urlopen('https://www.cloudflare.com/cdn-cgi/trace').read().decode()
    seen = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
    emit('result', ip=seen.get('ip'), country=seen.get('loc'))


def main():
    global CONNECTIONS, PRIVATE
    sys.stdin.reconfigure(encoding='utf-8')
    spec = json.loads(sys.stdin.readline())
    CONNECTIONS = int(spec['settings'].get('connections') or 16)
    if spec.get('ffmpeg'):  # yt-dlp ignores ffmpeg_location when it cuts out a part, but it does search PATH
        os.environ['PATH'] = os.path.dirname(spec['ffmpeg']) + os.pathsep + os.environ.get('PATH', '')
    PRIVATE = bool(spec.get('bind')) or (spec['settings'].get('proxy') or '').startswith('socks')
    if spec['settings'].get('tor'):
        CONNECTIONS = min(CONNECTIONS, 4)  # Tor is run by volunteers
    if spec['task'] != 'unpack':
        import guard
        global GUARD
        GUARD = guard.Guard(spec.get('bind'), proxy_of(spec['settings']),
                            guard.may_be_local(spec['url'], spec['opts'].get('referer')))
        GUARD.install()
    LIMIT.set(spec.get('rate'))
    threading.Thread(target=listen, daemon=True).start()
    code = 0
    try:
        {'probe': probe, 'study': study, 'fetch': fetch, 'download': download, 'whoami': whoami, 'unpack': unpack_again}[spec['task']](spec)
    except BaseException as e:
        import traceback
        traceback.print_exc()
        emit('error', **explain(e))
        code = 1
    OUT.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == '__main__':
    main()
