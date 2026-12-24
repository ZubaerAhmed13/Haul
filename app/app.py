"""Haul: a video and file downloader for Windows and macOS.

Runs a small server that only this computer can reach and shows the interface in
its own window. The downloading happens in worker.py, one process per download.
"""
import hashlib
import importlib.metadata
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net  # noqa: E402

IS_WIN = os.name == 'nt'
IS_MAC = sys.platform == 'darwin'
NO_WINDOW = 0x08000000 if IS_WIN else 0
HERE = Path(__file__).resolve().parent
PACKAGED = (HERE / 'packaged').exists()  # inside the Mac app or the Windows installer
VERSION = (HERE / 'VERSION').read_text().strip()


def data_dir():
    if os.environ.get('HAUL_DATA'):
        return Path(os.environ['HAUL_DATA'])
    if IS_WIN:
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local') / 'Haul'
    if IS_MAC:
        return Path.home() / 'Library/Application Support/Haul'
    return Path.home() / '.local/share/haul'


DATA = data_dir()
PARENT = os.getppid() if os.environ.get('HAUL_CHILD') else 0
DEFAULTS = {
    'folder': str(Path.home() / 'Downloads' / 'Haul'), 'parallel': 3, 'connections': 16, 'limit': 0,
    'sort': '', 'browser': '', 'proxy': '', 'tags': True, 'auto_update': True,
    'window_on': False, 'window_from': '23:00', 'window_to': '07:00', 'clipboard': False, 'notify': False,
    'vpn_only': False, 'forget': False,
    'theme': '', 'mode': 'video', 'res': 1080, 'audio': 'mp3', 'container': 'mp4', 'subs': '', 'sponsor': False,
}
SESSION_COOKIES = {'sessionid', 'c_user', 'auth_token', 'reddit_session', 'LOGIN_INFO', '_pinterest_sess', 'dailymotion_auth'}
BROWSERS = {'', 'firefox', 'chrome', 'edge', 'brave', 'safari', 'opera', 'vivaldi', 'chromium'}
ACTIVE = ('running', 'processing')


_write_lock = threading.Lock()


def write_json(path, value):
    """Replace a file in one step, so that a crash leaves either the old or the new version."""
    text = json.dumps(value)
    with _write_lock:  # two threads saving at once could otherwise publish half a file
        tmp = path.with_suffix('.new')
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for _ in range(10):
            try:
                return os.replace(tmp, path)
            except OSError:  # a virus scanner may hold the file for a moment
                time.sleep(0.1)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        try:  # keep an unreadable file for rescue instead of overwriting it
            os.replace(path, path.with_suffix('.damaged'))
        except OSError:
            pass
        return default


def clean_settings(new, old):
    out = dict(old)
    for k, v in new.items():
        if k not in DEFAULTS:
            continue
        if isinstance(DEFAULTS[k], bool):
            v = bool(v)
        elif isinstance(DEFAULTS[k], int):
            v = int(v or 0)
        else:
            v = str(v).strip()
        out[k] = v
    out['parallel'] = min(30, max(1, out['parallel']))
    out['connections'] = min(32, max(1, out['connections']))
    out['limit'] = max(0, out['limit'])
    if out['browser'] not in BROWSERS:
        out['browser'] = ''
    for k in ('window_from', 'window_to'):
        if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', out[k]):
            out[k] = DEFAULTS[k]
    if not out['folder'] or not Path(out['folder']).is_absolute():
        out['folder'] = old['folder']
    if out['proxy'] and not re.match(r'(https?|socks[45]h?)://', out['proxy']):
        raise ValueError('A proxy address starts with http:// or socks5://')
    return out


def in_window(now, start, end):
    """True when now (HH:MM) is inside start..end, also across midnight."""
    if start == end:
        return True
    return start <= now < end if start < end else now >= start or now < end


def share_limit(limit, jobs):
    """Split a total limit so that slow downloads leave their unused part to fast ones."""
    rates, left, rest = {}, float(limit), sorted(jobs, key=lambda j: j['speed'] or 0)
    for i, j in enumerate(rest):
        fair = left / (len(rest) - i)
        need = (j['speed'] or 0) * 1.3 + 20_000 if j['age'] > 6 else fair
        rates[j['id']] = fair if i == len(rest) - 1 else min(fair, need)
        left -= rates[j['id']]
    return {k: max(1024, int(v)) for k, v in rates.items()}


def ffmpeg_path():
    """A copy with the plain name, because other programs look for exactly that."""
    if found := shutil.which('ffmpeg'):
        if not os.environ.get('HAUL_OWN_FFMPEG'):
            return found
    target = DATA / 'bin' / ('ffmpeg.exe' if IS_WIN else 'ffmpeg')
    try:
        import imageio_ffmpeg
        src = Path(imageio_ffmpeg.get_ffmpeg_exe())
        if not target.exists() or target.stat().st_size != src.stat().st_size:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        return str(target)
    except Exception as e:
        print('No FFmpeg:', e, file=sys.stderr)
        return None


def extension_source():
    return next((p for p in (HERE / 'extension', HERE.parent / 'extension') if (p / 'manifest.json').exists()), None)


def place_extension():
    """Browsers load the extension from a folder, so keep a current copy where it can stay."""
    source, target = extension_source(), DATA / 'Haul Browser Extension'
    if not source:
        return None, ''
    try:
        version = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))['version']
        skip = shutil.ignore_patterns('make_safari.py', '__pycache__', '.*')
        shutil.copytree(source, target, dirs_exist_ok=True, ignore=skip)
        return target, version
    except (OSError, ValueError, KeyError) as e:
        print('Extension folder:', e, file=sys.stderr)
        return None, ''


def installed_browsers():
    if IS_MAC:
        homes = (Path('/Applications'), Path.home() / 'Applications')
        names = {'Chrome': 'Google Chrome', 'Safari': 'Safari', 'Edge': 'Microsoft Edge', 'Brave': 'Brave Browser'}
        return {k: v for k, v in names.items() if k == 'Safari' or any((h / f'{v}.app').exists() for h in homes)}
    if IS_WIN:
        roots = [os.environ.get(k) for k in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')]
        names = {'Chrome': r'Google\Chrome\Application\chrome.exe', 'Edge': r'Microsoft\Edge\Application\msedge.exe',
                 'Brave': r'BraveSoftware\Brave-Browser\Application\brave.exe'}
        found = {k: next((os.path.join(r, v) for r in roots if r and os.path.exists(os.path.join(r, v))), None) for k, v in names.items()}
        return {k: v for k, v in found.items() if v}
    return {}


def engine_version(folder):
    for d in folder.glob('yt_dlp-*.dist-info'):
        return d.name[7:-10]
    return ''


def as_numbers(v):
    return [int(x) for x in re.findall(r'\d+', v)]


def built_in_version():
    try:
        return importlib.metadata.version('yt-dlp')
    except importlib.metadata.PackageNotFoundError:
        return ''


def newer_engine():
    """The app itself is sealed, so a packaged Haul keeps engine updates next to its data."""
    folder = DATA / 'engine'
    if PACKAGED and as_numbers(engine_version(folder)) > as_numbers(built_in_version()):
        return folder
    return None


def python_exe():
    exe = Path(sys.executable)
    return str(exe.with_name('python.exe')) if IS_WIN and exe.name.lower() == 'pythonw.exe' else str(exe)


def worker_env():
    env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    home = Path(sys.executable).parent
    env['PATH'] = os.pathsep.join([str(home), str(home / 'Scripts'), env.get('PATH', '')])
    env.pop('PYTHONPATH', None)
    if engine := newer_engine():
        env['PYTHONPATH'] = str(engine)
    return env


def spawn_worker(spec, log):
    p = subprocess.Popen([python_exe(), str(HERE / 'worker.py')], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=log, env=worker_env(), text=True, encoding='utf-8', bufsize=1,
                         creationflags=NO_WINDOW, start_new_session=not IS_WIN)
    p.stdin.write(json.dumps(spec) + '\n')
    p.stdin.flush()
    return p


def kill_tree(p):
    if IS_WIN and p.poll() is not None:
        return
    try:
        if IS_WIN:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        if p.poll() is None:
            p.kill()
    try:
        p.wait(10)
    except subprocess.TimeoutExpired:
        pass


class UserError(Exception):
    pass


class Haul:
    def __init__(self):
        for d in ('thumbs', 'cache', 'logs', 'torrents'):
            (DATA / d).mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.settings = clean_settings(read_json(DATA / 'settings.json', {}), DEFAULTS)
        self.jobs = read_json(DATA / 'jobs.json', [])
        for j in self.jobs:
            if j['status'] in ACTIVE:
                j['status'] = 'queued'
            j.update(speed=0, eta=None, live=0)
        self.procs, self.started, self.rates, self.saved = {}, {}, {}, {}
        self.dirty = False
        self.ffmpeg = ffmpeg_path()
        self.last_seen = time.time()
        self.engine = {'busy': '', 'message': '', 'checked': read_json(DATA / 'engine.json', {}).get('checked', 0)}
        self.awake = None
        self.quit = threading.Event()
        self.bound = {}
        self.extension, self.extension_version = place_extension()
        self.browsers = installed_browsers()
        self.connected = read_json(DATA / 'browsers.json', {})
        for f in (DATA / 'signins').glob('*') if (DATA / 'signins').exists() else ():
            if not any(j.get('cookies') == str(f) for j in self.jobs):
                f.unlink(missing_ok=True)
        self.vpn = net.vpn_ip()
        if self.settings['forget']:
            self.forget()

    # privacy
    def protected(self):
        return bool(self.vpn or self.settings['proxy'])

    def allowed(self):
        return not self.settings['vpn_only'] or self.protected()

    def bind(self):
        return self.vpn if self.settings['vpn_only'] else None

    def watch_vpn(self):
        while not self.quit.is_set():
            try:
                self.vpn = net.vpn_ip()
                if self.settings['vpn_only']:
                    with self.lock:
                        # Stop everything that is not tied to the VPN connection we have right now.
                        wrong = [j for j in self.jobs if j['id'] in self.procs and
                                 (not self.protected() or self.bound.get(j['id']) != self.vpn)]
                    for j in wrong:
                        self.halt(j, 'queued')
            except Exception as e:
                print('VPN check:', repr(e), file=sys.stderr)
            time.sleep(0.7)

    def whoami(self):
        return self.ask({'task': 'whoami', 'url': '', 'opts': {}}, 40)

    def signed_in(self):
        """Sites with a sign-in made in Haul's own window."""
        sites = set()
        try:
            for line in (DATA / 'cookies.txt').read_text(encoding='utf-8').splitlines():
                part = line.removeprefix('#HttpOnly_').split('\t')
                if len(part) == 7 and part[5] in SESSION_COOKIES:
                    sites.add('.'.join(part[0].strip('.').split('.')[-2:]))
        except OSError:
            pass
        return sorted(sites)

    def keep_cookies(self, jid, cookies):
        """The sign-in for one download, handed over by the browser extension. Deleted when it is done."""
        lines = ['# Netscape HTTP Cookie File']
        for c in cookies[:300]:
            name, value, path, domain = (str(c.get(k) or '') for k in ('name', 'value', 'path', 'domain'))
            if not re.fullmatch(r'\.?[\w.-]+', domain) or re.search(r'[\t\r\n]', name + value + path):
                continue
            lines.append('\t'.join([('#HttpOnly_' if c.get('httpOnly') else '') + domain, str(domain.startswith('.')).upper(), path or '/',
                                    str(bool(c.get('secure'))).upper(), str(int(c.get('until') or 0)), name, value]))
        folder = DATA / 'signins'
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / f'{jid}.txt'
        path.unlink(missing_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        return str(path)

    def use_cookies(self, jid, cookies):
        j = self.job(jid)
        if j['status'] == 'done':
            raise UserError('This download is already finished.')
        self.halt(j, 'queued')
        j.update(cookies=self.keep_cookies(jid, cookies), error=None, tries=0, force=True)
        self.save()
        return {}

    def saw_extension(self, header):
        m = re.fullmatch(r'(Chrome|Edge|Brave|Safari) ([\d.]{1,20})', header or '')
        if m and (m[1] not in self.connected or time.time() - self.connected[m[1]]['at'] > 60 or self.connected[m[1]]['version'] != m[2]):
            self.connected[m[1]] = {'at': time.time(), 'version': m[2]}
            write_json(DATA / 'browsers.json', self.connected)

    def extension_help(self, action, browser):
        if action == 'folder':
            if not self.extension:
                raise UserError('The extension is missing. Install Haul again.')
            if IS_WIN:
                subprocess.Popen(f'explorer /select,"{self.extension}"')
            else:
                subprocess.Popen(['open', '-R', str(self.extension)] if IS_MAC else ['xdg-open', str(self.extension)])
        elif action == 'open' and browser in self.browsers:
            subprocess.Popen(['open', '-a', self.browsers[browser]] if IS_MAC else [self.browsers[browser]])
        return {}

    def forget(self):
        """Private mode: leave no list of finished downloads behind. The files stay."""
        with self.lock:
            self.jobs = [j for j in self.jobs if j['status'] != 'done']
            keep = {j.get('thumb') for j in self.jobs} | {f"{j['id']}.log" for j in self.jobs}
            self.save()
        for folder in ('thumbs', 'logs', 'torrents'):
            for f in (DATA / folder).iterdir():
                if f.name not in keep and not any(j.get('torrent') == str(f) for j in self.jobs):
                    f.unlink(missing_ok=True)

    # storage
    def save(self):
        with self.lock:
            self.dirty = False
            write_json(DATA / 'jobs.json', self.jobs)  # under the lock, so an older list never lands last

    def job(self, jid):
        for j in self.jobs:
            if j['id'] == jid:
                return j
        raise UserError('That download is no longer in the list.')

    def tmp(self, j):
        return Path(j.get('tmp') or Path(self.settings['folder']) / '.haul-partial' / j['id'])

    def spec(self, j, **more):
        return {'task': 'download', 'url': j['url'], 'item': j.get('item'), 'opts': j['opts'],
                'torrent': j.get('torrent'), 'settings': {**self.settings, 'folder': j['folder']}, 'data': str(DATA),
                'tmp': str(self.tmp(j)), 'ffmpeg': self.ffmpeg,
                'kind': j['kind'], 'cookies': j.get('cookies'), **more}

    # adding
    @staticmethod
    def check_url(url):
        url = str(url).strip()
        if re.match(r'(?i)magnet:\?', url):
            return url
        parts = urllib.parse.urlsplit(url)
        if parts.scheme.lower() not in ('http', 'https') or not parts.hostname or re.search(r'\s', url):
            raise UserError("That doesn't look like a link. It should start with https://")
        return url

    def probe(self, url, playlist):
        url = self.check_url(url)
        if url.lower().startswith('magnet:'):
            name = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get('dn', ['Torrent'])[0]
            return {'kind': 'torrent', 'title': name}
        msg = self.ask({'task': 'probe', 'url': url, 'playlist': bool(playlist), 'opts': {}}, 120)
        if 'error' not in msg:
            msg['seen'] = any(j['url'] == url and j['status'] == 'done' for j in self.jobs)
        return msg

    def ask(self, question, limit):
        """One short question for a worker, over the same connection as downloads."""
        if not self.allowed():
            raise UserError('Your VPN is off, so Haul did not contact the site. Connect your VPN, then try again.')
        spec = {**question, 'settings': self.settings, 'data': str(DATA), 'ffmpeg': self.ffmpeg, 'bind': self.bind()}
        path = DATA / 'logs' / f'ask-{uuid.uuid4().hex[:8]}.log'
        try:
            with open(path, 'w', encoding='utf-8') as log:
                p = spawn_worker(spec, log)
                timer = threading.Timer(limit, kill_tree, [p])
                timer.start()
                try:
                    for line in p.stdout:
                        msg = json.loads(line)
                        return {'error': msg} if msg.pop('ev') == 'error' else msg
                finally:
                    timer.cancel()
                    kill_tree(p)
        finally:
            path.unlink(missing_ok=True)
        raise UserError('The site took too long to answer. Try again.')

    def add(self, items, opts):
        clean = {
            'mode': 'audio' if opts.get('mode') == 'audio' else 'video', 'res': int(opts.get('res') or 0),
            'audio': opts.get('audio') if opts.get('audio') in ('mp3', 'm4a', 'original') else 'mp3',
            'container': 'mkv' if opts.get('container') == 'mkv' else 'mp4',
            'subs': re.sub(r'[^\w,.* -]', '', str(opts.get('subs') or ''))[:80], 'sponsor': bool(opts.get('sponsor')),
        }
        if clip := opts.get('clip'):
            a, b = float(clip[0] or 0), float(clip[1] or 0)
            if b and b <= a:
                raise UserError('The end of the clip must come after its start.')
            clean['clip'] = [a, b]
        if opts.get('want') in ('all', 'photos', 'videos'):
            clean['want'] = opts['want']
        if opts.get('newest'):
            clean['newest'] = min(100_000, max(1, int(opts['newest'])))
        if opts.get('picks'):
            clean['picks'] = [int(x) for x in opts['picks']][:300]
        made = []
        for it in items[:2000]:
            url = self.check_url(it['url'])
            jid = uuid.uuid4().hex[:12]
            j = {
                'id': jid, 'url': url, 'item': int(it['item']) if it.get('item') else None,
                'title': str(it.get('title') or re.sub(r'^https?://(www\.)?', '', url))[:300],
                'by': str(it.get('by') or '')[:200], 'thumb': it.get('thumb') or None,
                'site': urllib.parse.urlsplit(url).hostname or 'Torrent', 'kind': it.get('kind') or 'video',
                'duration': it.get('duration'), 'opts': {**clean, **self.origin(it)}, 'folder': self.settings['folder'],
                'tmp': str(Path(self.settings['folder']) / '.haul-partial' / jid), 'status': 'queued',
                'start_at': float(opts['start_at']) if opts.get('start_at') else None, 'added': time.time(),
                'done': 0, 'total': it.get('size'), 'speed': 0, 'eta': None, 'live': 0, 'tries': 0,
                'torrent': it.get('torrent'),
            }
            if it.get('cookies'):
                j['cookies'] = self.keep_cookies(jid, it['cookies'])
            made.append(j)
        with self.lock:
            self.jobs = made + self.jobs
        self.save()
        return {'added': len(made)}

    @staticmethod
    def origin(it):
        """What a video found inside a page needs to be loaded: the page it came from."""
        out = {}
        if it.get('ref'):
            out['referer'] = Haul.check_url(it['ref'])
            out['name'] = str(it.get('title') or '')[:200]
        if it.get('agent') and re.fullmatch(r'[\x20-\x7e]{5,400}', str(it['agent'])):
            out['agent'] = it['agent']
        return out

    def add_torrent_file(self, raw, name):
        if not raw.startswith(b'd') or len(raw) > 20_000_000:
            raise UserError("That file isn't a torrent.")
        path = DATA / 'torrents' / (hashlib.sha1(raw).hexdigest() + '.torrent')
        path.write_bytes(raw)
        return self.add([{'url': 'magnet:?dn=' + urllib.parse.quote(name), 'title': name, 'kind': 'torrent',
                          'torrent': str(path)}], {})

    # running
    def start(self, j):
        folder = Path(j['folder'])
        tmp = self.tmp(j)
        try:
            tmp.mkdir(parents=True, exist_ok=True)
            if IS_WIN:
                subprocess.run(['attrib', '+h', str(folder / '.haul-partial')], creationflags=NO_WINDOW,
                               capture_output=True)
        except OSError as e:
            j.update(status='error', error={'code': 'denied', 'detail': str(e), 'message':
                     "Haul can't write to the download folder. Choose another one in Settings."})
            self.dirty = True
            return
        log = open(DATA / 'logs' / f'{j["id"]}.log', 'w', encoding='utf-8')
        j.update(status='running', error=None, stage='', speed=0, eta=None, retry_at=None)
        rate = self.rates.get(j['id']) or j.get('limit') or self.settings['limit']
        bind = self.bind()
        p = spawn_worker(self.spec(j, rate=rate, bind=bind), log)
        self.bound[j['id']] = bind
        self.procs[j['id']] = p
        self.saved[p.pid] = threading.Event()
        self.started[j['id']] = time.time()
        threading.Thread(target=self.follow, args=(j, p, log), daemon=True).start()

    def follow(self, j, p, log):
        ended = False
        for line in p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m['ev'] == 'saved':
                self.saved[p.pid].set()
                break
            with self.lock:
                if self.procs.get(j['id']) is not p:
                    continue
                ev = m.pop('ev')
                if ev == 'progress':
                    j.update(status='running', **{k: m.get(k) for k in ('done', 'total', 'speed', 'eta', 'live', 'segs', 'frag', 'count', 'known')})
                elif ev == 'meta':
                    j.update({k: v for k, v in m.items() if v is not None})
                    self.dirty = True
                elif ev == 'stage':
                    j.update(status='processing', stage=m['text'], speed=0, eta=None)
                elif ev == 'done':
                    j.update(status='done', finished=time.time(), path=m['path'], total=m['size'], done=m['size'],
                             res=m.get('res'), codec=m.get('codec'), count=m.get('count'), known=m.get('known'), segs=None, stage='')
                    ended = True
                elif ev == 'error':
                    self.failed(j, m)
                    ended = True
        p.wait()
        log.close()
        self.saved.pop(p.pid, None)
        with self.lock:
            if self.procs.get(j['id']) is p:
                del self.procs[j['id']]
                if not ended and j['status'] in ACTIVE:
                    self.failed(j, {'code': 'other', 'retry': True, 'detail': f'The worker stopped (code {p.returncode}).',
                                    'message': 'The download stopped unexpectedly.'})
                j.update(speed=0, eta=None, live=0)
                if j['status'] == 'done':
                    shutil.rmtree(self.tmp(j), ignore_errors=True)
                    self.tidy(j)
        self.save()

    def tidy(self, j):
        try:
            self.tmp(j).parent.rmdir()  # only works once it is empty
        except OSError:
            pass
        (DATA / 'logs' / f'{j["id"]}.log').unlink(missing_ok=True)
        if j.pop('cookies', None):
            (DATA / 'signins' / f'{j["id"]}.txt').unlink(missing_ok=True)

    def failed(self, j, err):
        j['tries'] = j.get('tries', 0) + 1
        j.update(status='error', error=err, speed=0, eta=None)
        if err.get('retry') and j['tries'] <= 4:
            pause = [5, 20, 60, 180][j['tries'] - 1]
            if j['kind'] == 'profile' and err.get('code') == 'busy':
                pause = 1800  # the site asked for a break, so give it a real one
            j.update(status='waiting', retry_at=time.time() + pause)

    def halt(self, j, status):
        """Stop the worker. What was downloaded stays, so it can carry on later."""
        with self.lock:
            p = self.procs.pop(j['id'], None)
            j.update(status=status, speed=0, eta=None, live=0, stage='')
        if p:
            done = self.saved.get(p.pid)
            try:
                p.stdin.write('{"stop": true}\n')
                p.stdin.flush()
                if done:
                    done.wait(1.5)
            except (OSError, ValueError):
                pass
            kill_tree(p)

    def loop(self):
        last = {'save': 0, 'rate': 0}
        while not self.quit.is_set():
            try:
                self.tick(last)
            except Exception:
                import traceback
                traceback.print_exc()
            time.sleep(0.4)

    def tick(self, last):
        now = time.time()
        s = self.settings
        open_now = not s['window_on'] or in_window(time.strftime('%H:%M'), s['window_from'], s['window_to'])
        stop = []
        with self.lock:
            for j in self.jobs:
                if j['status'] == 'waiting' and now >= (j.get('retry_at') or 0):
                    j['status'] = 'queued'
                if j['status'] in ACTIVE and not open_now and not j.get('force'):
                    stop.append(j)
            if not self.engine['busy'] and self.allowed():
                free = s['parallel'] - len(self.procs)
                # Oldest first, unless you moved one to the front.
                ready = [j for j in reversed(self.jobs) if j['status'] == 'queued' and j['id'] not in self.procs
                         and (j.get('start_at') or 0) <= now and (open_now or j.get('force'))]
                ready.sort(key=lambda j: -(j.get('front') or 0))
                # Profiles of one site never run side by side; that gets accounts blocked.
                busy = {j['site'] for j in self.jobs if j['kind'] == 'profile' and j['id'] in self.procs}
                for j in ready:
                    if free <= 0:
                        break
                    if j['kind'] == 'profile':
                        if j['site'] in busy:
                            continue
                        busy.add(j['site'])
                    self.start(j)
                    free -= 1
        for j in stop:
            self.halt(j, 'queued')
        if now - last['rate'] > 1.5:
            last['rate'] = now
            self.balance(now)
        if self.dirty or (self.procs and now - last['save'] > 5):
            last['save'] = now
            self.save()
        self.keep_awake(bool(self.procs))
        pending = any(j['status'] in ('queued', 'waiting', *ACTIVE) for j in self.jobs)
        if PARENT and os.getppid() != PARENT:
            self.quit.set()  # the Mac app has closed
        if not PARENT and now - self.last_seen > 240 and not pending and not self.engine['busy']:
            self.quit.set()
        if s['auto_update'] and self.allowed() and not self.procs and not self.engine['busy'] and now - self.engine['checked'] > 86400:
            self.update_engine(quiet=True)

    def balance(self, now):
        with self.lock:
            run = [{'id': j['id'], 'speed': j['speed'], 'age': now - self.started.get(j['id'], now), 'own': j.get('limit') or 0}
                   for j in self.jobs if j['id'] in self.procs]
            shares = share_limit(self.settings['limit'], run) if self.settings['limit'] and run else {}
            for r in run:
                rate = min(x for x in (shares.get(r['id']), r['own'], 1 << 60) if x)
                rate = 0 if rate == 1 << 60 else rate
                old = self.rates.get(r['id'], 0)
                if bool(rate) != bool(old) or abs(rate - old) > 0.05 * max(rate, old, 1):
                    self.rates[r['id']] = rate
                    try:
                        self.procs[r['id']].stdin.write(json.dumps({'rate': rate}) + '\n')
                        self.procs[r['id']].stdin.flush()
                    except (OSError, ValueError):
                        pass

    def keep_awake(self, on):
        if on == bool(self.awake):
            return
        try:
            if IS_WIN:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)
                self.awake = on
            elif IS_MAC:
                if on:
                    self.awake = subprocess.Popen(['caffeinate', '-i', '-w', str(os.getpid())])
                else:
                    self.awake.kill()
                    self.awake.wait()
                    self.awake = None
        except OSError:
            pass

    # actions
    def act(self, jid, action, value=None):
        j = self.job(jid)
        if action == 'pause' and j['status'] not in ('done',):
            self.halt(j, 'paused')
            j['force'] = False
        elif action == 'resume' and j['status'] in ('paused', 'error', 'waiting', 'queued'):
            # Pressing start means now, also outside the download hours.
            j.update(status='queued', force=True, start_at=None, tries=0, error=None)
        elif action == 'front':
            j.update(front=time.time())
        elif action == 'again' and j['status'] == 'done':  # for a profile: get what is new
            j.update(status='queued', done=0, tries=0, force=True, segs=None)
        elif action == 'link':
            url = self.check_url(value)
            self.halt(j, 'queued')
            j.update(url=url, tries=0, error=None, force=True)
            j['opts']['relinked'] = True
        elif action == 'limit':
            j['limit'] = max(0, int(value or 0))
        elif action in ('remove', 'delete'):
            self.halt(j, 'removed')
            shutil.rmtree(self.tmp(j), ignore_errors=True)
            self.tidy(j)
            if action == 'delete' and j.get('path') and os.path.isfile(j['path']):
                os.remove(j['path'])
            with self.lock:
                self.jobs = [x for x in self.jobs if x['id'] != jid]
        elif action in ('open', 'reveal'):
            self.reveal(j, action)
        elif action == 'hash':
            path = self.path_of(j)
            if not os.path.isfile(path):
                raise UserError('Checksums only work for single files.')
            sha, md5 = hashlib.sha256(), hashlib.md5(usedforsecurity=False)
            with open(path, 'rb') as f:
                while b := f.read(1 << 20):
                    sha.update(b)
                    md5.update(b)
            return {'sha256': sha.hexdigest(), 'md5': md5.hexdigest()}
        elif action == 'log':
            path = DATA / 'logs' / f'{jid}.log'
            return {'log': path.read_text(encoding='utf-8', errors='replace')[-20000:] if path.exists() else ''}
        self.save()
        return {}

    def path_of(self, j):
        if not j.get('path') or not os.path.exists(j['path']):
            raise UserError('The file is no longer in that folder. It may have been moved or deleted.')
        return j['path']

    def reveal(self, j, action):
        path = self.path_of(j)
        media = re.search(r'\.(mp4|mkv|webm|mov|m4v|avi|mp3|m4a|opus|ogg|flac|wav|aac|jpe?g|png|gif|webp|pdf|txt)$', path, re.I)
        if action == 'open' and media:
            os.startfile(path) if IS_WIN else subprocess.Popen(['open' if IS_MAC else 'xdg-open', path])
        elif IS_WIN:
            subprocess.Popen(f'explorer /select,"{path}"')
        elif IS_MAC:
            subprocess.Popen(['open', '-R', path])
        else:
            subprocess.Popen(['xdg-open', os.path.dirname(path)])

    def act_all(self, action):
        with self.lock:
            jobs = list(self.jobs)
        for j in jobs:
            if action == 'pause' and j['status'] in ('queued', 'waiting', *ACTIVE):
                self.act(j['id'], 'pause')
            elif action == 'resume' and j['status'] in ('paused', 'error'):
                self.act(j['id'], 'resume')
            elif action == 'clear' and j['status'] == 'done':
                self.act(j['id'], 'remove')
        return {}

    def pick_folder(self):
        cmd = None
        if IS_MAC:
            cmd = ['osascript', '-e', 'POSIX path of (choose folder with prompt "Save downloads in")']
        elif IS_WIN:
            script = ('Add-Type -AssemblyName System.Windows.Forms;[Console]::OutputEncoding=[Text.Encoding]::UTF8;'
                      '$o=New-Object System.Windows.Forms.Form -Property @{TopMost=$true};'
                      '$d=New-Object System.Windows.Forms.FolderBrowserDialog;'
                      'if($d.ShowDialog($o) -eq "OK"){$d.SelectedPath}')
            cmd = ['powershell', '-NoProfile', '-STA', '-Command', script]
        if not cmd:
            raise UserError('Type the folder instead.')
        r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', creationflags=NO_WINDOW)
        return {'folder': r.stdout.strip().rstrip('/') or None}

    # engine
    def installer(self, *args):
        uv = None if PACKAGED else os.environ.get('HAUL_UV') or shutil.which('uv')
        cmd = [uv, 'pip', 'install', '--python', python_exe(), *args] if uv else \
              [python_exe(), '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', *args]
        return subprocess.run(cmd, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1'), capture_output=True, text=True, encoding='utf-8', errors='replace',
                              creationflags=NO_WINDOW, timeout=900)

    def background(self, label, work):
        with self.lock:
            if self.engine['busy']:
                raise UserError('Already working on it.')
            if self.procs:
                raise UserError('Pause your downloads first, then try again.')
            self.engine.update(busy=label, message='')

        def run():
            try:
                self.engine['message'] = work()
            except Exception as e:
                self.engine['message'] = f"That didn't work: {e}"
            self.engine['busy'] = ''
        threading.Thread(target=run, daemon=True).start()
        return {}

    def update_engine(self, quiet=False):
        def work():
            before = version()
            self.engine['checked'] = time.time()
            write_json(DATA / 'engine.json', {'checked': self.engine['checked']})
            if PACKAGED:
                fresh = DATA / 'engine-new'
                shutil.rmtree(fresh, ignore_errors=True)
                r = self.installer('--target', str(fresh), '--only-binary', ':all:', 'yt-dlp[default]', 'gallery-dl')
                if not r.returncode and engine_version(fresh):
                    shutil.rmtree(DATA / 'engine', ignore_errors=True)
                    os.replace(fresh, DATA / 'engine')
            else:
                r = self.installer('-U', 'yt-dlp[default]', 'gallery-dl')
            if r.returncode:
                print(r.stderr, file=sys.stderr)
                return '' if quiet else 'The update failed. Check your internet connection.'
            now = version()
            return f'Updated to {now}.' if now != before else '' if quiet else 'You already have the newest version.'
        return self.background('Updating the download engine', work)

    def torrents_on(self):
        return (DATA / 'torrent-engine' / 'libtorrent').is_dir()

    def enable_torrents(self):
        def work():
            r = self.installer('--target', str(DATA / 'torrent-engine'), '--only-binary', ':all:', 'libtorrent')
            if r.returncode:
                print(r.stderr, file=sys.stderr)
                return "Torrents aren't available on this computer. They need 64-bit Windows, or macOS 14 on Apple silicon."
            return 'Torrents are on.'
        return self.background('Setting up torrents', work)

    def state(self):
        self.last_seen = time.time()
        s = self.settings
        with self.lock:
            hide = ('tmp', 'torrent', 'front', 'force', 'cookies')
            jobs = [{k: v for k, v in j.items() if k not in hide} for j in self.jobs]
        try:
            free = shutil.disk_usage(next(p for p in (Path(s['folder']), *Path(s['folder']).parents) if p.exists())).free
        except (OSError, StopIteration):
            free = None
        return {'jobs': jobs, 'settings': s, 'free': free, 'os': 'win' if IS_WIN else 'mac' if IS_MAC else 'linux',
                'engine': {**self.engine, 'version': version(), 'torrents': self.torrents_on()},
                'vpn': bool(self.vpn), 'protected': self.protected(), 'signed': self.signed_in(),
                'extension': self.extension_version, 'browsers': list(self.browsers), 'connected': self.connected,
                'packaged': PACKAGED, 'version': VERSION, 'ffmpeg': bool(self.ffmpeg), 'now': time.time(),
                'hours': not s['window_on'] or in_window(time.strftime('%H:%M'), s['window_from'], s['window_to'])}

    def close(self):
        self.quit.set()
        for p in list(self.procs.values()):
            kill_tree(p)
        self.forget() if self.settings['forget'] else self.save()
        if IS_MAC and self.awake:
            self.awake.kill()


def version():
    folder = newer_engine()
    return engine_version(folder) if folder else built_in_version() or 'missing'


# ------------------------------------------------------------------ server

TOKEN = secrets.token_urlsafe(24)
CSP = ("default-src 'none'; script-src 'nonce-{n}'; style-src 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    haul = None

    def log_message(self, *a):
        pass

    def reply(self, code, body, ctype='application/json', extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def trusted(self):
        """Only pages served by this app may talk to it, not websites you visit."""
        port = self.server.server_address[1]
        return self.headers.get('Host') in (f'127.0.0.1:{port}', f'localhost:{port}')

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if not self.trusted():
            return self.reply(403, {'error': 'Not allowed'})
        if path == '/':
            nonce = secrets.token_urlsafe(16)
            page = (HERE / 'ui.html').read_text(encoding='utf-8').replace('__TOKEN__', TOKEN).replace('__NONCE__', nonce)
            return self.reply(200, page.encode(), 'text/html; charset=utf-8',
                              [('Content-Security-Policy', CSP.format(n=nonce)), ('Cache-Control', 'no-store')])
        if path == '/ping':
            return self.reply(200, {'app': 'haul'})
        if m := re.fullmatch(r'/(thumb|font)/([\w.-]+)', path):
            f = (DATA / 'thumbs' if m[1] == 'thumb' else HERE / 'fonts') / m[2]
            if '..' not in m[2] and f.is_file():
                data = f.read_bytes()
                kind = 'font/woff2' if m[1] == 'font' else 'image/png' if data[:4] == b'\x89PNG' else \
                    'image/webp' if data[8:12] == b'WEBP' else 'image/gif' if data[:3] == b'GIF' else \
                    'image/avif' if data[4:8] == b'ftyp' else 'image/jpeg'
                return self.reply(200, data, kind, [('Cache-Control', 'max-age=604800')])
        if path == '/api/state' and self.headers.get('X-Token') == TOKEN:
            self.haul.saw_extension(self.headers.get('X-Haul-Extension'))
            return self.reply(200, self.haul.state())
        self.reply(404, {'error': 'Not found'})

    def do_POST(self):
        size = int(self.headers.get('Content-Length') or 0)
        if not self.trusted() or not secrets.compare_digest(self.headers.get('X-Token') or '', TOKEN) or size > 30_000_000:
            self.close_connection = True
            return self.reply(403, {'error': 'Not allowed'})
        raw = self.rfile.read(size)
        h, path = self.haul, urllib.parse.urlsplit(self.path).path
        try:
            if path == '/api/torrent-file':
                return self.reply(200, h.add_torrent_file(raw, urllib.parse.unquote(self.headers.get('X-Name') or 'Torrent')))
            b = json.loads(raw or b'{}')
            if path == '/api/probe':
                out = h.probe(b['url'], b.get('playlist'))
            elif path == '/api/add':
                out = h.add(b['items'], b.get('opts') or {})
            elif path == '/api/job':
                out = h.act(b['id'], b['action'], b.get('value'))
            elif path == '/api/all':
                out = h.act_all(b['action'])
            elif path == '/api/settings':
                with h.lock:
                    h.settings = clean_settings(b, h.settings)
                write_json(DATA / 'settings.json', h.settings)
                out = h.settings
            elif path == '/api/pick-folder':
                out = h.pick_folder()
            elif path == '/api/cookies':
                out = h.use_cookies(b['id'], b['cookies'])
            elif path == '/api/extension':
                out = h.extension_help(b['action'], b.get('browser'))
            elif path == '/api/whoami':
                out = h.whoami()
            elif path == '/api/update':
                out = h.update_engine()
            elif path == '/api/torrents':
                out = h.enable_torrents()
            elif path == '/api/quit':
                self.reply(200, {})
                return h.quit.set()
            else:
                return self.reply(404, {'error': 'Not found'})
            self.reply(200, out)
        except (UserError, ValueError) as e:
            self.reply(400, {'error': str(e)})
        except (KeyError, TypeError) as e:
            self.reply(400, {'error': f'Incomplete request: {e}'})
        except OSError as e:
            self.reply(500, {'error': f"That didn't work: {e.strerror or e}"})


def open_window(url):
    """A window of its own if a Chromium browser is there, otherwise a normal tab."""
    if os.environ.get('HAUL_NO_WINDOW'):
        return
    try:
        if IS_WIN:
            roots = [os.environ.get(k) for k in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA')]
            for app in (r'Microsoft\Edge\Application\msedge.exe', r'Google\Chrome\Application\chrome.exe',
                        r'BraveSoftware\Brave-Browser\Application\brave.exe'):
                for r in filter(None, roots):
                    if os.path.exists(exe := os.path.join(r, app)):
                        subprocess.Popen([exe, f'--app={url}'])
                        return
        elif IS_MAC:
            for app in ('Google Chrome', 'Microsoft Edge', 'Brave Browser'):
                if any((Path(d) / f'{app}.app').exists() for d in ('/Applications', Path.home() / 'Applications')):
                    if not subprocess.run(['open', '-na', app, '--args', f'--app={url}'], capture_output=True).returncode:
                        return
    except OSError:
        pass
    webbrowser.open(url)


def already_running():
    port = read_json(DATA / 'port.json', {}).get('port')
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{int(port)}/ping', timeout=2) as r:
            return port if json.load(r).get('app') == 'haul' else None
    except (OSError, ValueError, TypeError):
        return None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not IS_WIN  # on Windows this would let two programs share the port


def ask_to_quit():
    """Used by the Windows installer before it replaces files."""
    port = already_running()
    if not port:
        return
    req = urllib.request.Request(f'http://127.0.0.1:{port}/api/quit', b'{}',
                                 {'X-Token': read_json(DATA / 'port.json', {}).get('token', '')})
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5).close()
    except OSError:
        return
    for _ in range(40):
        if not already_running():
            break
        time.sleep(0.25)


def page_for(args):
    """haul://open and haul://add?url=..., used by the browser extension and the bookmark."""
    link = next((x for x in args[1:] if x.lower().startswith('haul:')), '')
    url = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get('url', [''])[0]
    return '?add=' + urllib.parse.quote(url, safe='') if re.match(r'https?://', url) else ''


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    if '--quit' in sys.argv:
        return ask_to_quit()
    page = page_for(sys.argv)
    if port := already_running():
        return open_window(f'http://127.0.0.1:{port}/{page}')
    if sys.stderr is None or not sys.stderr.isatty():
        sys.stdout = sys.stderr = open(DATA / 'haul.log', 'w', encoding='utf-8', buffering=1)
    haul = Handler.haul = Haul()
    for port in (*range(47653, 47663), 0):
        try:
            server = Server(('127.0.0.1', port), Handler)
            break
        except OSError:
            continue
    port = server.server_address[1]
    write_json(DATA / 'port.json', {'port': port, 'token': TOKEN})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=haul.loop, daemon=True).start()
    threading.Thread(target=haul.watch_vpn, daemon=True).start()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *a: haul.quit.set())
    print(f'Haul is running at http://127.0.0.1:{port}/', file=sys.stderr)
    open_window(f'http://127.0.0.1:{port}/{page}')
    while not haul.quit.wait(1):
        pass
    haul.close()
    (DATA / 'port.json').unlink(missing_ok=True)
    os._exit(0)


if __name__ == '__main__':
    main()
