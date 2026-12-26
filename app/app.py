"""Haul: a video and file downloader for Windows and macOS.

Runs a small server that only this computer can reach and shows the interface in
its own window. The downloading happens in worker.py, one process per download.
"""
import base64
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
import archive  # noqa: E402
import files  # noqa: E402
import gate  # noqa: E402
import net  # noqa: E402
import phone  # noqa: E402
import update  # noqa: E402
import vault  # noqa: E402
import words  # noqa: E402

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
    'folder': os.environ.get('HAUL_FOLDER') or str(Path.home() / 'Downloads' / 'Haul'), 'parallel': 3, 'connections': 8 if phone.ON else 16, 'limit': 0,
    'sort': '', 'browser': '', 'proxy': '', 'tags': True, 'auto_update': True,
    'window_on': False, 'window_from': '23:00', 'window_to': '07:00', 'clipboard': False, 'notify': phone.ON,
    'vpn_only': False, 'tor': False, 'forget': False, 'unpack': True, 'unpack_delete': False,
    'lock_after': 10, 'theme': '', 'mode': 'video', 'res': 1080, 'audio': 'mp3', 'container': 'mp4', 'subs': '', 'sponsor': False,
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
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as f:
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
    out['lock_after'] = min(240, max(0, out['lock_after']))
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
    if phone.ON:
        phone.link_tools(DATA / 'bin')
        return str(DATA / 'bin' / 'ffmpeg')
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


def shared(name):
    """Code that the extension and Haul's own browser have in common."""
    for p in (HERE / 'extension', HERE.parent / 'extension', HERE / 'shared'):
        if (p / name).exists():
            return (p / name).read_text(encoding='utf-8')
    return ''


def browser_code():
    text = lambda s: json.dumps(s).replace('<', '\\u003c')
    return '\n'.join([shared('sites.js'), shared('choose.js'), shared('watch.js'), (HERE / 'tr' / 'loop.js').read_text(encoding='utf-8'),
                      'globalThis.HAUL_CODE = {' + ', '.join(f'{k}: {text(v)}' for k, v in (
                          ('watch', shared('watch.js')), ('page', (HERE / 'tr' / 'page.js').read_text(encoding='utf-8')), ('post', (HERE / 'post.js').read_text(encoding='utf-8')))) + '}'])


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
    exe = Path(os.environ.get('HAUL_PYTHON') or sys.executable)
    return str(exe.with_name('python.exe')) if IS_WIN and exe.name.lower() == 'pythonw.exe' else str(exe)


def worker_env():
    env = dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    home = Path(sys.executable).parent
    env['PATH'] = os.pathsep.join([str(home), str(home / 'Scripts'), env.get('PATH', '')])
    env.pop('PYTHONPATH', None)
    if places := [str(p) for p in (newer_engine(), os.environ.get('HAUL_SITE')) if p]:
        env['PYTHONPATH'] = os.pathsep.join(places)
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
        self.vault, self._signed = vault.Vault(DATA), (None, [])
        self.diary = vault.Diary(self.vault, DATA)
        self.vpn = net.vpn_ip()
        kept = read_json(DATA / 'settings.json', {})
        # Strict from the start: whoever has a VPN on when Haul starts for the first time gets the rule "only through it".
        self.settings = clean_settings(kept or {'vpn_only': bool(self.vpn)}, DEFAULTS)
        self.jobs, self.shelf, self.shut_since, self.wrong = [], None, 0, [0, 0]
        self.locked = self.vault.has_password()
        if not self.vault.sealed:
            self.open_up()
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
        self.tor = net.tor_port() if self.settings['tor'] else None
        self.offer, self.ui_seen, self.package = None, 0, None
        self.looks = {}  # what the browser extension asked about, for a few minutes
        self.window = None  # Haul's browser on Windows
        self.words = words.Words(self, DATA / 'translate')
        self.gate = gate.Gate(self)
        self.after, self.armed, self.finish_at = '', False, None  # what to do when everything is done; never kept
        self.newer, self.app_checked = None, read_json(DATA / 'engine.json', {}).get('app_checked', 0)
        self.news = update.after_start(DATA / 'update', VERSION)
        if self.settings['forget'] and not self.vault.sealed:
            self.forget()

    # what is private lies sealed on the disk
    def open_up(self):
        """Reads the private files. With a password this happens once it was given."""
        old, sealed = DATA / 'jobs.json', DATA / 'jobs.enc'
        try:
            self.jobs = json.loads(self.vault.load(sealed)) if sealed.exists() else read_json(old, [])
            hidden = json.loads(self.vault.load(DATA / 'secret.enc')) if (DATA / 'secret.enc').exists() else {}
            self.settings['proxy'] = hidden.get('proxy') or self.settings['proxy']
        except (vault.Locked, ValueError) as e:
            print('List:', e, file=sys.stderr)
            if sealed.exists():
                os.replace(sealed, sealed.with_suffix('.damaged'))
            self.jobs = read_json(old, [])
        for j in self.jobs:
            if j['status'] in ACTIVE:
                j['status'] = 'queued'
            j.update(speed=0, eta=None, live=0)
        for f in (DATA / 'signins').glob('*') if (DATA / 'signins').exists() else ():
            if not any(str(f) in (j.get('cookies'), j.get('page')) for j in self.jobs):
                f.unlink(missing_ok=True)
        for f in (DATA / 'thumbs').iterdir():
            if f.suffix != '.enc':
                self.seal_file(f)
        for f in (DATA / 'logs').glob('*.log'):
            self.seal_file(f)
        if self.settings['proxy'] or old.exists():
            self.save_settings()
        if old.exists():
            self.save()

    def seal_file(self, path):
        """Pictures and error reports tell what you downloaded, so they are sealed too."""
        try:
            self.vault.save(path.with_name(path.name + '.enc'), path.read_bytes())
            path.unlink(missing_ok=True)
        except (vault.Locked, OSError) as e:
            print('Not sealed:', e, file=sys.stderr)

    def save_settings(self):
        plain = dict(self.settings)
        try:
            if plain['proxy']:  # may hold a password
                self.vault.save(DATA / 'secret.enc', json.dumps({'proxy': plain.pop('proxy')}))
            else:
                (DATA / 'secret.enc').unlink(missing_ok=True)
        except vault.Locked:
            plain = dict(self.settings)
        write_json(DATA / 'settings.json', plain)

    # the lock
    def slow_down(self):
        """After five wrong passwords every further one costs time."""
        if (left := self.wrong[1] - time.time()) > 0:
            raise UserError(f'Too many wrong passwords. Try again in {int(left) + 1} s.')

    def was_wrong(self):
        self.wrong[0] += 1
        if self.wrong[0] >= 5:
            self.wrong[1] = time.time() + min(600, 5 * 2 ** (self.wrong[0] - 5))
        raise UserError('That password is wrong.')

    def unlock(self, password, history=False):
        with self.lock:
            self.slow_down()
            try:
                if history:
                    self.diary.unlock(str(password))
                elif self.vault.sealed:
                    self.vault.unlock(str(password))
                    self.open_up()
                    if self.settings['forget']:
                        self.forget()
                elif not self.vault.right(str(password)):
                    raise vault.WrongPassword
            except vault.WrongPassword:
                self.was_wrong()
            except vault.Locked as e:
                raise UserError(str(e)) from None
            self.wrong = [0, 0]
            if not history:
                self.locked = False
            return {}

    def lock_now(self, history=False):
        """Closes the windows, not the downloads: those that run carry on."""
        self.diary.close()
        if not history and self.vault.has_password():
            self.locked = True
        return {}

    def set_password(self, what, old, new):
        new = str(new or '')
        if new and len(new) < 4:
            raise UserError('Choose at least 4 characters. Longer is much safer.')
        with self.lock:
            self.slow_down()
            try:
                (self.diary if what == 'history' else self.vault).set_password(str(old or ''), new)
            except vault.WrongPassword:
                self.was_wrong()
            except vault.Locked as e:
                raise UserError(str(e)) from None
            self.wrong = [0, 0]
            if what != 'history' and new:
                self.reseal()
        return {}

    def reseal(self):
        """Files from Haul 1.6 used the old key. From now on they need the password as well."""
        for f in [*DATA.glob('*.enc'), *(DATA / 'signins').glob('*.enc'), *(DATA / 'thumbs').glob('*.enc')]:
            if f.name in ('history.enc', 'history-new.enc'):
                continue
            try:
                self.vault.save(f, self.vault.load_bytes(f))
            except (vault.Locked, OSError) as e:
                print('Not sealed again:', f.name, e, file=sys.stderr)

    def start_over(self, what):
        """You forgot a password. Nobody can open the old data then, so it is deleted. Your downloaded files stay."""
        with self.lock:
            self.diary.start_over()
            if what != 'history':
                for j in [j for j in self.jobs if j['id'] in self.procs]:
                    self.halt(j, 'paused')
                self.jobs, self.shelf = [], None
                for f in ('jobs.enc', 'jobs.json', 'cookies.enc', 'cookies.txt', 'browser.enc', 'secret.enc'):
                    (DATA / f).unlink(missing_ok=True)
                for folder in ('signins', 'thumbs', 'logs'):
                    for f in (DATA / folder).glob('*'):
                        f.unlink(missing_ok=True)
                self.vault.start_over()
                self.settings['proxy'], self.locked, self.wrong = '', False, [0, 0]
                self.save_settings()
        if what != 'history':
            self.sign_out()
        return {}

    # privacy
    def protected(self):
        return bool(self.tor if self.settings['tor'] else self.vpn or self.settings['proxy'])

    def allowed(self):
        return not (self.settings['vpn_only'] or self.settings['tor']) or self.protected()

    def why_not(self):
        return 'Tor Browser is not open' if self.settings['tor'] else 'Your VPN is off'

    def bind(self):
        return self.vpn if self.settings['vpn_only'] and not self.settings['tor'] else None

    def line(self):
        """The connection that downloads must use right now."""
        return ('tor', self.tor) if self.settings['tor'] else self.bind()

    def proxy(self, name):
        """With Tor, every download gets its own route, so that they can't be linked to each other."""
        return f'socks5h://haul:{name}@127.0.0.1:{self.tor or 9}' if self.settings['tor'] else self.settings['proxy']

    def watch_vpn(self):
        while not self.quit.is_set():
            try:
                self.vpn = net.vpn_ip()
                self.tor = net.tor_port() if self.settings['tor'] else None
                self.gate.changed()
                if self.settings['vpn_only'] or self.settings['tor']:
                    with self.lock:
                        # Stop everything that is not tied to the VPN connection we have right now.
                        wrong = [j for j in self.jobs if j['id'] in self.procs and
                                 (not self.protected() or self.bound.get(j['id']) != self.line())]
                    for j in wrong:
                        self.halt(j, 'queued')
            except Exception as e:
                print('VPN check:', repr(e), file=sys.stderr)
            time.sleep(0.7)

    def whoami(self):
        return self.ask({'task': 'whoami', 'url': '', 'opts': {}}, 40)

    def sign_ins(self):
        """Sign-ins made in Haul's own window. The window writes them down plainly; they are sealed at once."""
        plain, sealed = DATA / 'cookies.txt', DATA / 'cookies.enc'
        with self.lock:
            try:
                if plain.exists():
                    self.vault.save(sealed, plain.read_text(encoding='utf-8'))
                    plain.unlink(missing_ok=True)
                return self.vault.load(sealed) if sealed.exists() else ''
            except (vault.Locked, OSError, ValueError) as e:
                print('Sign-ins:', e, file=sys.stderr)
                return ''

    def signed_in(self):
        """Sites with a sign-in made in Haul's own window."""
        now = tuple(f.stat().st_mtime_ns if f.exists() else 0 for f in (DATA / 'cookies.txt', DATA / 'cookies.enc'))
        if now == self._signed[0]:
            return self._signed[1]
        sites = set()
        for line in self.sign_ins().splitlines():
            part = line.removeprefix('#HttpOnly_').split('\t')
            if len(part) == 7 and part[5] in SESSION_COOKIES:
                sites.add('.'.join(part[0].strip('.').split('.')[-2:]))
        sealed = DATA / 'cookies.enc'
        self._signed = ((0, sealed.stat().st_mtime_ns if sealed.exists() else 0), sorted(sites))
        return self._signed[1]

    def sign_in_for(self, j):
        """What one download needs to be signed in. It is handed to the download part in memory, never as a file."""
        path = Path(j['cookies']) if j and j.get('cookies') else None
        if not path or not path.exists():
            return self.sign_ins()
        try:
            return self.vault.load(path) if path.suffix == '.enc' else path.read_text(encoding='utf-8')
        except (vault.Locked, OSError, ValueError) as e:
            print('Sign-in:', e, file=sys.stderr)
            return ''

    def post_for(self, j):
        try:
            return self.vault.load(Path(j['page'])) if j.get('page') else ''
        except (vault.Locked, OSError, ValueError):
            return ''

    @staticmethod
    def cookie_text(cookies):
        lines = ['# Netscape HTTP Cookie File']
        for c in cookies[:300]:
            name, value, path, domain = (str(c.get(k) or '') for k in ('name', 'value', 'path', 'domain'))
            if not re.fullmatch(r'\.?[\w.-]+', domain) or re.search(r'[\t\r\n]', name + value + path):
                continue
            lines.append('\t'.join([('#HttpOnly_' if c.get('httpOnly') else '') + domain, str(domain.startswith('.')).upper(), path or '/',
                                    str(bool(c.get('secure'))).upper(), str(int(c.get('until') or 0)), name, value]))
        return '\n'.join(lines) + '\n'

    def keep_cookies(self, jid, cookies):
        """The sign-in for one download, handed over by the browser extension. Sealed, and deleted when it is done."""
        folder = DATA / 'signins'
        folder.mkdir(mode=0o700, exist_ok=True)
        path = folder / f'{jid}.enc'
        try:
            self.vault.save(path, self.cookie_text(cookies))
        except vault.Locked as e:
            raise UserError(f'The sign-in was not saved: {e}') from None
        return str(path)

    def sign_in(self, site, cookies):
        """You signed in to a site in Haul's browser and want downloads to use it. It replaces an earlier one for that site."""
        if not re.fullmatch(r'[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+', str(site)):
            raise UserError('That is not a website address.')
        mine = lambda line: ('.' + line.removeprefix('#HttpOnly_').split('\t')[0].lstrip('.')).endswith('.' + site)
        fresh = [x for x in self.cookie_text(cookies).splitlines()[1:] if mine(x)]
        if not fresh:
            raise UserError(f'You are not signed in to {site} yet.')
        with self.lock:
            old = [x for x in self.sign_ins().splitlines()[1:] if x and not mine(x)]
            try:
                self.vault.save(DATA / 'cookies.enc', '\n'.join(['# Netscape HTTP Cookie File', *old, *fresh]) + '\n')
            except vault.Locked as e:
                raise UserError(f'The sign-in was not saved: {e}') from None
        return {}

    def sign_out(self):
        with self.lock:
            for f in ('cookies.txt', 'cookies.enc'):
                (DATA / f).unlink(missing_ok=True)
        self.tell_window({'do': 'clear'})
        if not self.window or self.window.poll() is not None:
            shutil.rmtree(DATA / 'browser' / 'pages', ignore_errors=True)
        return {}

    def use_cookies(self, jid, cookies, browser=False):
        j = self.job(jid)
        if browser and not j.get('browser'):
            raise UserError('This download was not started in the browser.')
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
            keep = {j['thumb'] + '.enc' for j in self.jobs if j.get('thumb')} | {f"{j['id']}.log{x}" for j in self.jobs for x in ('', '.enc')}
            self.save()
        for folder in ('thumbs', 'logs', 'torrents'):
            for f in (DATA / folder).iterdir():
                if f.name not in keep and not any(j.get('torrent') == str(f) for j in self.jobs):
                    f.unlink(missing_ok=True)

    # storage
    def save(self):
        with self.lock:
            self.dirty = False
            if self.vault.sealed:
                return  # nothing was read yet, so there is nothing to save
            try:  # under the lock, so an older list never lands last
                self.vault.save(DATA / 'jobs.enc', json.dumps(self.jobs))
                (DATA / 'jobs.json').unlink(missing_ok=True)
            except vault.Locked:  # no keychain: better a readable list than none
                write_json(DATA / 'jobs.json', self.jobs)

    def job(self, jid):
        for j in self.jobs:
            if j['id'] == jid:
                return j
        raise UserError('That download is no longer in the list.')

    def tmp(self, j):
        return Path(j.get('tmp') or Path(self.settings['folder']) / '.haul-partial' / j['id'])

    def spec(self, j, **more):
        return {'task': j.get('task') or 'download', 'path': j.get('path'), 'url': j['url'], 'item': j.get('item'), 'opts': j['opts'],
                'torrent': j.get('torrent'), 'settings': {**self.settings, 'folder': j['folder'], 'proxy': self.proxy(j['id'])}, 'data': str(DATA),
                'tmp': str(self.tmp(j)), 'ffmpeg': self.ffmpeg,
                'kind': j['kind'], 'cookies': self.sign_in_for(j), 'page': self.post_for(j), **more}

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

    def probe(self, url, playlist, it=None):
        """What is behind this link? `it` holds what a browser knows about it: the page, the browser's name, the sign-in."""
        it, url = it or {}, self.check_url(url)
        if url.lower().startswith('magnet:'):
            name = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get('dn', ['Torrent'])[0]
            return {'kind': 'torrent', 'title': name}
        poster = it.get('poster') if re.match(r'https?://\S{1,4000}$', str(it.get('poster') or '')) else ''
        msg = self.ask({'task': 'probe', 'url': url, 'playlist': bool(playlist), 'opts': {**self.origin(it), 'poster': poster}, 'page': self.post_of(it)}, 120,
                       self.cookie_text(it['cookies']) if it.get('cookies') else None)
        if 'error' not in msg:
            if shot := self.keep_shot(it.get('shot')):
                msg['thumb'] = shot
            elif msg.get('thumb') and (DATA / 'thumbs' / msg['thumb']).exists():
                self.seal_file(DATA / 'thumbs' / msg['thumb'])
            msg['seen'] = any(j['url'] == url and j['status'] == 'done' for j in self.jobs)
        return msg

    def keep_shot(self, shot):
        """A small picture of the video you were watching, made by the browser."""
        m = re.fullmatch(r'data:image/jpeg;base64,([A-Za-z0-9+/=]{100,300000})', str(shot or ''))
        if not m:
            return None
        try:
            raw = base64.b64decode(m[1], validate=True)
            if raw[:3] != b'\xff\xd8\xff':
                return None
            name = hashlib.sha1(raw).hexdigest()
            self.vault.save(DATA / 'thumbs' / f'{name}.enc', raw)
            return name
        except (vault.Locked, OSError, ValueError):
            return None

    def study(self, it):
        """For Haul's browser: how long are the streams that a page has loaded, and what belongs together?"""
        lists = [{k: str(x.get(k) or '')[:6000] for k in ('url', 'ref', 'kind')} for x in it['items'][:16] if x.get('kind') in ('m3u8', 'mpd')]
        for x in lists:
            self.check_url(x['url'])
        if not lists:
            return {'items': []}
        return self.ask({'task': 'study', 'url': lists[0]['url'], 'items': lists, 'opts': self.origin({'ref': lists[0]['ref'] or None, 'agent': it.get('agent')})}, 25,
                        self.cookie_text(it['cookies']) if it.get('cookies') else None)

    @staticmethod
    def post_of(it):
        """What Haul's own browser on Android has read in an open Instagram post, because Instagram refuses the engine there."""
        text = it.get('page')
        if not isinstance(text, str) or len(text) > 3_000_000 or not re.match(r'https://(www\.)?instagram\.com/', str(it.get('url'))):
            return ''
        try:
            return text if isinstance(json.loads(text), dict) else ''
        except ValueError:
            return ''

    KNOWN = ('kind', 'title', 'by', 'duration', 'size', 'live', 'qualities', 'versions', 'single', 'langs', 'subs')

    def versions(self, it):
        """For the browser extension: which versions does this video have? Answers within seconds, or says to ask again."""
        key = hashlib.sha256(json.dumps([it.get(k) for k in ('url', 'ref', 'agent')] + [bool(it.get('cookies'))]).encode()).hexdigest()
        now = time.time()
        with self.lock:
            self.looks = {k: v for k, v in self.looks.items() if not v['done'].is_set() or now - v['at'] < (300 if 'error' not in v['answer'] else 5)}
            entry = self.looks.get(key)
            if not entry:
                if sum(not v['done'].is_set() for v in self.looks.values()) >= 4:
                    raise UserError('Haul is still looking at other videos. Try again in a moment.')
                entry = self.looks[key] = {'at': now, 'done': threading.Event(), 'answer': {}}

                def work():
                    try:
                        entry['answer'] = self.probe(it['url'], False, it)
                    except Exception as e:
                        entry['answer'] = {'error': {'message': str(e) if isinstance(e, (UserError, ValueError)) else 'Haul could not look at this page.'}}
                    entry['at'] = time.time()
                    entry['done'].set()
                threading.Thread(target=work, daemon=True).start()
        if not entry['done'].wait(10):
            return {'wait': True}
        m = entry['answer']
        if 'error' in m:
            return {'error': {k: m['error'].get(k) for k in ('message', 'code')}}
        return {**{k: m.get(k) for k in self.KNOWN}, 'entries': len(m['entries']) if m.get('entries') else 0}

    def control(self, jid, action):
        """What the browser extension may do with a download that was started there."""
        if action not in ('pause', 'resume', 'remove', 'reveal') or not self.job(jid).get('browser'):
            raise UserError('This is only possible in Haul itself.')
        self.act(jid, action)
        return {}

    # Haul's own browser
    def shelf_file(self):
        return DATA / 'browser.enc'

    def books(self, new=None):
        """Bookmarks, open tabs and choices of Haul's browser, and the history unless it is locked. On the disk all of it is encrypted."""
        page = lambda x: {'title': str(x.get('title') or '')[:200], 'url': str(x['url'])[:4000], 'at': float(x.get('at') or 0)}
        good = lambda x: isinstance(x, dict) and re.match(r'https?://', str(x.get('url') or ''))
        with self.lock:
            if self.shelf is None:
                try:
                    self.shelf = json.loads(self.vault.load(self.shelf_file())) if self.shelf_file().exists() else {}
                    if old := self.shelf.pop('history', None):  # until 1.6 it was in the same file
                        self.diary.add([page(x) for x in old if good(x)])
                        self.vault.save(self.shelf_file(), json.dumps(self.shelf))
                except (vault.Locked, OSError, ValueError) as e:
                    print('Bookmarks:', e, file=sys.stderr)
                    self.shelf = {}
            if new is not None:
                for k, most in (('marks', 500), ('tabs', 40)):
                    if isinstance(new.get(k), list):
                        self.shelf[k] = [page(x) for x in new[k] if good(x)][:most]
                if isinstance(new.get('prefs'), dict):
                    self.shelf['prefs'] = {str(k)[:20]: v for k, v in list(new['prefs'].items())[:20] if isinstance(v, (bool, int)) or isinstance(v, str) and len(v) < 600}
                try:
                    if new.get('wipe'):
                        self.diary.wipe()
                    if visits := [page(x) for x in new.get('visits') or [] if good(x)][:200]:
                        if not self.settings['forget']:
                            self.diary.add(visits)
                    if drop := new.get('drop'):
                        self.diary.write([x for x in self.diary.read() if x['url'] not in drop])
                    self.vault.save(self.shelf_file(), json.dumps(self.shelf))
                except vault.Locked as e:
                    print('Bookmarks:', e, file=sys.stderr)  # they last until Haul closes
            out = {k: self.shelf.get(k) for k in ('marks', 'tabs', 'prefs')}
            try:
                return {**out, 'history': [] if self.diary.locked else self.diary.read()[:1000], 'history_locked': self.diary.locked}
            except (vault.Locked, OSError, ValueError) as e:
                print('History:', e, file=sys.stderr)
                return {**out, 'history': [], 'history_locked': self.diary.locked}

    def window_program(self):
        path = Path(os.environ.get('HAUL_BROWSER') or HERE.parent / 'browser' / 'HaulBrowser.exe')
        return path if IS_WIN and path.exists() else None

    def tell_window(self, message):
        try:
            if self.window and self.window.poll() is None:
                self.window.stdin.write(json.dumps(message) + '\n')
                self.window.stdin.flush()
                return True
        except (OSError, ValueError):
            pass
        return False

    def browse(self, site=''):
        """Windows only: Haul's browser is a small program of its own. It gets its keys through a pipe that nobody else can read."""
        exe = self.window_program()
        if not exe:
            raise UserError('The browser is missing. Install Haul again.')
        if site and not re.fullmatch(r'[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+', site):
            raise UserError('That is not a website address.')
        if self.tell_window({'do': 'front', 'site': site}):
            return {}
        self.window = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, text=True, encoding='utf-8', cwd=str(exe.parent))
        self.tell_window({'do': 'start', 'port': int(self.base.rsplit(':', 1)[1]), 'ticket': new_ticket(), 'gate': self.gate.port, 'key': self.gate.key,
                          'data': str(DATA / 'browser'), 'ads': ad_hosts(), 'strict': self.settings['vpn_only'] or self.settings['tor'], 'site': site})
        return {}

    def ask(self, question, limit, cookies=None):
        """One short question for a worker, over the same connection as downloads."""
        if not self.allowed():
            raise UserError(self.why_not() + ', so Haul did not contact the site. Open it, then try again.' if self.settings['tor'] else
                            'Your VPN is off, so Haul did not contact the site. Connect your VPN, then try again.')
        spec = {**question, 'cookies': '' if question['task'] == 'whoami' else self.sign_ins() if cookies is None else cookies,
                'settings': {**self.settings, 'proxy': self.proxy(secrets.token_hex(6))}, 'data': str(DATA), 'ffmpeg': self.ffmpeg, 'bind': self.bind()}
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

    def add(self, items, opts, browser=False):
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
        for k, form in (('fmt', r'[\w.=-]{1,80}'), ('lang', r'[A-Za-z0-9-]{1,20}')):
            if re.fullmatch(form, str(opts.get(k) or '')):
                clean[k] = str(opts[k])
        named = str(opts.get('name') or '').strip()[:150] if len(items) == 1 else ''
        if opts.get('picks'):
            clean['picks'] = [int(x) for x in opts['picks']][:300]
        made = []
        for it in items[:2000]:
            url = self.check_url(it['url'])
            jid = uuid.uuid4().hex[:12]
            j = {
                'id': jid, 'url': url, 'item': int(it['item']) if it.get('item') else None,
                'title': str(named or it.get('title') or re.sub(r'^https?://(www\.)?', '', url))[:300],
                'by': str(it.get('by') or '')[:200], 'thumb': it['thumb'] if re.fullmatch(r'[0-9a-f]{40}', str(it.get('thumb') or '')) else self.keep_shot(it.get('shot')),
                'site': urllib.parse.urlsplit(url).hostname or 'Torrent', 'kind': it['kind'] if it.get('kind') in ('file', 'gallery', 'profile', 'torrent') else 'video',
                'duration': float(it['duration']) if isinstance(it.get('duration'), (int, float)) else None, 'opts': {**clean, **self.origin(it), **({'name': named} if named else {})}, 'folder': self.settings['folder'],
                'tmp': str(Path(self.settings['folder']) / '.haul-partial' / jid), 'status': 'queued',
                'start_at': float(opts['start_at']) if opts.get('start_at') else None, 'added': time.time(),
                'done': 0, 'total': int(it['size']) if isinstance(it.get('size'), (int, float)) and it['size'] > 0 else None, 'speed': 0, 'eta': None, 'live': 0, 'tries': 0,
                'torrent': None if browser else it.get('torrent'),
            }
            if isinstance(it.get('expect'), (int, float)) and it['expect'] > 0 and not clean.get('sponsor'):
                j['opts']['expect'] = float(it['expect'])
            if browser:
                j['browser'] = True
            if it.get('cookies'):
                j['cookies'] = self.keep_cookies(jid, it['cookies'])
            if not browser and (post := self.post_of(it)):
                path = DATA / 'signins' / f'{jid}.post.enc'
                path.parent.mkdir(mode=0o700, exist_ok=True)
                try:
                    self.vault.save(path, post)
                except vault.Locked as e:
                    raise UserError(f'This post was not saved: {e}') from None
                j['page'] = str(path)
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

    def made(self, raw, name):
        """Saves a file that a page has made itself, so that there is no address to load it from. Only for Haul's own browser."""
        name = files.plain_name(name)
        folder = Path(self.settings['folder'])
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = files.unique(str(folder / name))
            with open(path, 'xb') as f:
                f.write(raw)
        except OSError:
            raise UserError("Haul can't write to the download folder. Choose another one in Settings.") from None
        files.mark_downloaded(path)
        return {'name': os.path.basename(path), 'path': path}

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
        line, bind = self.line(), self.bind()
        p = spawn_worker(self.spec(j, rate=rate, bind=bind), log)
        self.bound[j['id']] = line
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
                    if m.get('thumb') and (DATA / 'thumbs' / m['thumb']).exists():
                        self.seal_file(DATA / 'thumbs' / m['thumb'])
                    j.update({k: v for k, v in m.items() if v is not None})
                    self.dirty = True
                elif ev == 'stage':
                    j.update(status='processing', stage=m['text'], speed=0, eta=None)
                elif ev == 'done':
                    j.update(status='done', finished=time.time(), path=m['path'], total=m['size'], done=m['size'],
                             res=m.get('res'), codec=m.get('codec'), count=m.get('count'), known=m.get('known'), segs=None, stage='',
                             note=m.get('note') or '', unpacked=bool(m.get('unpacked')), task=None)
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
                elif (DATA / 'logs' / f'{j["id"]}.log').exists():
                    self.seal_file(DATA / 'logs' / f'{j["id"]}.log')
        self.save()

    def tidy(self, j):
        try:
            self.tmp(j).parent.rmdir()  # only works once it is empty
        except OSError:
            pass
        for x in ('', '.enc'):
            (DATA / 'logs' / f'{j["id"]}.log{x}').unlink(missing_ok=True)
        for k in ('cookies', 'page'):
            if path := j.pop(k, None):
                Path(path).unlink(missing_ok=True)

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
        self.wind_down(now, pending)
        if PARENT and os.getppid() != PARENT:
            self.quit.set()  # the Mac app has closed
        if not PARENT and now - self.last_seen > 240 and not pending and not self.engine['busy']:
            self.quit.set()
        if s['auto_update'] and self.allowed() and not self.procs and not self.engine['busy'] and now - self.engine['checked'] > 86400:
            self.update_engine(quiet=True)
        elif s['auto_update'] and self.allowed() and not self.engine['busy'] and now - self.app_checked > 86400:
            self.look_for_haul(quiet=True)

    # when everything is done
    POWER = ('', 'sleep', 'shutdown', 'quit')

    def set_after(self, action):
        if action not in self.POWER:
            raise UserError('Haul does not know this.')
        if action == 'shutdown' and IS_MAC:
            # Ask for the permission now, not in the middle of the night.
            r = subprocess.run(['osascript', '-e', 'tell application "System Events" to get name'], capture_output=True)
            if r.returncode:
                raise UserError('macOS does not let Haul shut down this Mac. Allow it in System Settings, Privacy & Security, '
                                'Automation: Haul, System Events.')
        with self.lock:
            self.after, self.armed, self.finish_at = action, False, None
        return {}

    def wind_down(self, now, pending):
        if not self.after:
            return
        if pending or self.engine['busy']:
            self.armed, self.finish_at = self.armed or pending, None  # something new came in: start over
        elif self.armed and not self.finish_at:
            self.finish_at = now + (float(os.environ.get('HAUL_TEST_COUNTDOWN') or 60))
        elif self.finish_at and now >= self.finish_at:
            action = self.after
            self.after, self.armed, self.finish_at = '', False, None
            self.save()
            self.keep_awake(False)
            self.power(action)

    def power(self, action):
        if test := os.environ.get('HAUL_TEST_POWER'):
            Path(test).write_text(action)
        elif action == 'sleep':
            if IS_WIN:
                import ctypes
                ctypes.windll.powrprof.SetSuspendState(False, False, False)
            else:
                subprocess.Popen(['pmset', 'sleepnow'] if IS_MAC else ['systemctl', 'suspend'])
        elif action == 'shutdown':
            # The polite way: other programs may still ask about unsaved work.
            subprocess.Popen(['shutdown', '/s', '/t', '0'] if IS_WIN else
                             ['osascript', '-e', 'tell application "System Events" to shut down'] if IS_MAC else
                             ['systemctl', 'poweroff'], creationflags=NO_WINDOW)
        if action == 'quit':
            self.quit.set()

    # new versions of Haul itself
    def look_for_haul(self, quiet=False):
        if not self.allowed():
            raise UserError(self.why_not() + ', so Haul did not look for updates.')

        def work():
            self.app_checked = time.time()
            write_json(DATA / 'engine.json', {'checked': self.engine['checked'], 'app_checked': self.app_checked})
            try:
                self.newer = update.check(VERSION, self.proxy('updates'))
            except update.NoUpdates as e:
                return '' if quiet else str(e)
            return '' if quiet or self.newer else 'You already have the newest Haul.'
        return self.background('Looking for a new Haul', work, needs_quiet=False)

    def install_haul(self):
        info = self.newer
        if not info:
            raise UserError('There is no new version.')
        if not PACKAGED:
            webbrowser.open(update.PAGE)
            return {}
        if not self.allowed():
            raise UserError(self.why_not() + '. Open it, then try again.')

        def work():
            def report(part):
                self.engine['busy'] = f"Downloading Haul {info['version']}, {part * 100:.0f}%"
            try:
                if not IS_WIN and not phone.ON:
                    update.app_folder(HERE)  # says now, not after the download, if Haul can't be replaced
                path = update.fetch(info, DATA / 'update', report, self.proxy('updates'))
                self.engine['busy'] = 'Installing the new Haul'
                with self.lock:
                    running = [j for j in self.jobs if j['id'] in self.procs]
                for j in running:
                    self.halt(j, 'queued')  # they carry on in the new version
                self.save()
                if phone.ON:
                    self.package = str(path)  # Android asks you, checks the signature and restarts Haul
                    return ''
                if IS_WIN:
                    update.install_windows(path)
                else:
                    update.install_mac(path, info, HERE, DATA / 'update', PARENT or os.getpid())
            except update.NoUpdates as e:
                return str(e)
            except OSError as e:
                return f'The update did not work: {e.strerror or e}'
            self.engine['busy'] = 'Restarting'
            if not IS_WIN:
                self.quit.set()
            time.sleep(90)  # the installer closes Haul
            return 'The installer did not start. Try again.'
        return self.background(f"Downloading Haul {info['version']}", work, needs_quiet=False)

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
        elif action == 'unpack' and j['status'] == 'done' and not j.get('unpacked'):
            if not archive.SINGLE.search(self.path_of(j)):
                raise UserError('This file is not an archive that Haul can unpack.')
            j.update(status='queued', task='unpack', force=True, tries=0, note='')
        elif action in ('open', 'reveal'):
            self.reveal(j, action)
            return {'path': j['path']}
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
            sealed = path.with_name(path.name + '.enc')
            text = path.read_bytes() if path.exists() else self.vault.load_bytes(sealed) if sealed.exists() else b''
            return {'log': text.decode('utf-8', 'replace')[-20000:]}
        self.save()
        return {}

    def path_of(self, j):
        if not j.get('path') or not os.path.exists(j['path']):
            raise UserError('The file is no longer in that folder. It may have been moved or deleted.')
        return j['path']

    def reveal(self, j, action):
        path = self.path_of(j)
        if phone.ON:
            return  # the app shows it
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
        if not self.allowed():
            raise UserError(self.why_not() + ', so nothing was loaded.')
        if proxy := self.proxy('engine'):
            args = ('--proxy', re.sub(r'^socks5://', 'socks5h://', proxy), *args)
        uv = None if PACKAGED else os.environ.get('HAUL_UV') or shutil.which('uv')
        cmd = [uv, 'pip', 'install', '--python', python_exe(), *args] if uv else \
              [python_exe(), '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', *args]
        return subprocess.run(cmd, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1'), capture_output=True, text=True, encoding='utf-8', errors='replace',
                              creationflags=NO_WINDOW, timeout=900)

    def background(self, label, work, needs_quiet=True):
        with self.lock:
            if self.engine['busy']:
                raise UserError('Already working on it.')
            if self.procs and needs_quiet:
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
            write_json(DATA / 'engine.json', {'checked': self.engine['checked'], 'app_checked': self.app_checked})
            if PACKAGED:
                fresh = DATA / 'engine-new'
                shutil.rmtree(fresh, ignore_errors=True)
                if phone.ON:
                    try:
                        phone.fetch_engine(fresh, self.proxy('engine'), worker_env())
                    except Exception as e:
                        print('Engine update:', repr(e), file=sys.stderr)
                        return '' if quiet else str(e) if isinstance(e, RuntimeError) else 'The update failed. Check your internet connection.'
                    r = None
                else:
                    r = self.installer('--target', str(fresh), '--only-binary', ':all:', 'yt-dlp[default]', 'gallery-dl')
                if not (r and r.returncode) and engine_version(fresh):
                    shutil.rmtree(DATA / 'engine', ignore_errors=True)
                    os.replace(fresh, DATA / 'engine')
            else:
                r = self.installer('-U', 'yt-dlp[default]', 'gallery-dl')
            if r and r.returncode:
                print(r.stderr, file=sys.stderr)
                return '' if quiet else 'The update failed. Check your internet connection.'
            now = version()
            return f'Updated to {now}.' if now != before else '' if quiet else 'You already have the newest version.'
        return self.background('Updating the download engine', work)

    def torrents_on(self):
        return (DATA / 'torrent-engine' / ('on' if phone.ON else 'libtorrent')).is_dir()

    def enable_torrents(self):
        def work():
            if phone.ON:
                (DATA / 'torrent-engine' / 'on').mkdir(parents=True, exist_ok=True)
                return 'Torrents are on.'
            r = self.installer('--target', str(DATA / 'torrent-engine'), '--only-binary', ':all:', 'libtorrent')
            if r.returncode:
                print(r.stderr, file=sys.stderr)
                return "Torrents aren't available on this computer. They need 64-bit Windows, or macOS 14 on Apple silicon."
            return 'Torrents are on.'
        return self.background('Setting up torrents', work)

    def small_state(self):
        """All the browser extension may know: its own downloads and the quality you chose."""
        self.last_seen = time.time()
        with self.lock:
            jobs = [{k: j.get(k) for k in ('id', 'url', 'title', 'status', 'done', 'total', 'speed', 'eta', 'stage', 'error', 'count', 'res')}
                    for j in self.jobs if j.get('browser')][:50]
        s = {k: self.settings[k] for k in ('mode', 'res', 'audio', 'container', 'subs', 'sponsor')}
        s['vpn_only'] = self.settings['vpn_only'] or self.settings['tor']
        return {'jobs': jobs, 'settings': s, 'protected': self.protected(), 'extension': self.extension_version, 'version': VERSION}

    def brief(self):
        """For the notification on a phone, which must not disturb what the window is waiting for."""
        with self.lock:
            now = [j for j in self.jobs if j['status'] in ACTIVE]
            rest = sum(j['status'] in ('queued', 'waiting') for j in self.jobs)
            ended = [{'id': j['id'], 'title': j['title'], 'path': j.get('path'), 'ok': j['status'] == 'done'}
                     for j in self.jobs if j['status'] in ('done', 'error')][:200]
        known = [j for j in now if j['total']]
        if self.locked:
            now, ended = [{**j, 'title': 'Download'} for j in now], []
        return {'locked': self.locked, 'lock_after': self.settings['lock_after'] if self.vault.has_password() else -1, 'forget': bool(self.settings['forget']), 'running': [j['title'] for j in now], 'waiting': rest, 'speed': sum(j['speed'] or 0 for j in now),
                'done': sum(j['done'] or 0 for j in known), 'total': sum(j['total'] for j in known), 'ended': ended,
                'blocked': not self.allowed(), 'busy': self.engine['busy'], 'notify': self.settings['notify']}

    def take_offer(self, url):
        """The browser asks to show a page's downloads in Haul. The link is only filled in; you decide."""
        url = self.check_url(url)
        self.offer = url
        if not PARENT and time.time() - self.ui_seen > 5:
            open_window(self.base, '?add=' + urllib.parse.quote(url, safe=''))
            self.offer = None
        return {}

    def state(self, quiet=False):
        """`quiet` is for Haul's browser: what is waiting for the main window stays there."""
        self.last_seen, offer, package = time.time(), None, None
        if self.locked:
            return {'locked': True, 'version': VERSION, 'os': 'android' if phone.ON else 'win' if IS_WIN else 'mac' if IS_MAC else 'linux', 'jobs': [], 'allowed': self.allowed(),
                    'settings': {k: self.settings[k] for k in ('theme', 'vpn_only', 'tor')}, 'running': len(self.procs), 'protected': self.protected(), 'vpn': bool(self.vpn), 'tor': bool(self.tor)}
        if not quiet:
            self.ui_seen = self.last_seen
            offer, self.offer = self.offer, None
            package, self.package = self.package, None
        s = self.settings
        with self.lock:
            hide = ('tmp', 'torrent', 'front', 'force', 'cookies', 'page')
            jobs = [{k: v for k, v in j.items() if k not in hide} for j in self.jobs]
        try:
            free = shutil.disk_usage(next(p for p in (Path(s['folder']), *Path(s['folder']).parents) if p.exists())).free
        except (OSError, StopIteration):
            free = None
        return {'locked': False, 'password': self.vault.has_password(), 'history_password': self.diary.card() is not None, 'jobs': jobs, 'settings': s, 'free': free, 'os': 'android' if phone.ON else 'win' if IS_WIN else 'mac' if IS_MAC else 'linux',
                'engine': {**self.engine, 'version': version(), 'torrents': self.torrents_on()},
                'vpn': bool(self.vpn), 'tor': bool(self.tor), 'offer': offer, 'package': package,
                'newer': self.newer and self.newer['version'], 'news': self.news, 'after': self.after,
                'finish_in': max(0, round(self.finish_at - time.time())) if self.finish_at else None, 'protected': self.protected(), 'signed': self.signed_in(),
                'extension': self.extension_version, 'browsers': list(self.browsers), 'connected': self.connected,
                'browser': bool(self.window_program()), 'allowed': self.allowed(),
                'packaged': PACKAGED, 'version': VERSION, 'ffmpeg': bool(self.ffmpeg), 'now': time.time(),
                'hours': not s['window_on'] or in_window(time.strftime('%H:%M'), s['window_from'], s['window_to'])}

    def close(self):
        self.quit.set()
        for p in list(self.procs.values()):
            kill_tree(p)
        self.forget() if self.settings['forget'] else self.save()
        if self.settings['forget'] and not self.vault.sealed:
            self.books({'tabs': [], 'wipe': True})
        if self.window and self.window.poll() is None:
            self.window.stdin.close()  # the browser closes with Haul
            try:
                self.window.wait(6)
            except subprocess.TimeoutExpired:
                kill_tree(self.window)
        if IS_MAC and self.awake:
            self.awake.kill()


def version():
    folder = newer_engine()
    return engine_version(folder) if folder else built_in_version() or 'missing'


# ------------------------------------------------------------------ server

TOKEN = secrets.token_urlsafe(32)    # opens everything; only Haul's own window gets it
LIMITED = secrets.token_urlsafe(32)  # for the browser extension: add downloads and see those, nothing else
EXTENSION = 'chrome-extension://ebekhdcnjblfknhcegemlhbiigjjiege'
TICKETS = {}


def ad_hosts():
    try:
        return (HERE / 'ads.txt').read_text(encoding='utf-8').split()
    except OSError:
        return []


CSP = ("default-src 'none'; script-src 'nonce-{n}'; style-src 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self'; worker-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def new_ticket():
    """Opens Haul's window once, within two minutes. Unlike the key itself it may show up in a list of programs."""
    now = time.time()
    for t in [t for t, end in list(TICKETS.items()) if end < now]:
        TICKETS.pop(t, None)
    ticket = secrets.token_urlsafe(24)
    TICKETS[ticket] = now + 120
    return ticket


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    timeout = 180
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
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        if ('X-Bridge', '') in extra:  # Microsoft's window loses its connection to a page with the next header
            extra = [x for x in extra if x[0] != 'X-Bridge']
        else:
            self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def version_string(self):
        return 'Haul'

    def trusted(self):
        """Websites you visit can try to reach programs on this computer. They get no answer at all,
        so they can neither use Haul nor find out that it is there."""
        port = self.server.server_address[1]
        own, origin, where = f'127.0.0.1:{port}', self.headers.get('Origin'), self.headers.get('Sec-Fetch-Site')
        helper = self.headers.get('X-Haul-Extension')  # a website can't add this without asking first, which is refused
        good = self.headers.get('Host') == own and origin in (None, f'http://{own}', EXTENSION) and \
            (where in (None, 'same-origin', 'none') or bool(helper) or origin == EXTENSION)
        if not good:
            self.close_connection = True
        return good

    def rank(self):
        """2: Haul's own window, 1: the browser extension, 0: nobody we know."""
        given = (self.headers.get('X-Token') or '').encode()
        return 2 if secrets.compare_digest(given, TOKEN.encode()) else 1 if secrets.compare_digest(given, LIMITED.encode()) else 0

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if not self.trusted():
            return
        if path == '/browser' and not phone.ON:
            nonce = secrets.token_urlsafe(16)
            page = (HERE / 'browser.html').read_text(encoding='utf-8').replace('__NONCE__', nonce)
            page = page.replace('/*SITES*/', browser_code())
            return self.reply(200, page.encode(), 'text/html; charset=utf-8',
                              [('Content-Security-Policy', CSP.format(n=nonce) + "; frame-src 'self'"), ('Cache-Control', 'no-store'), ('X-Bridge', '')])
        if path == '/':
            if re.match(r'(Chrome|Edge|Brave|Safari) 1\.[01]\.', self.headers.get('X-Haul-Extension') or ''):
                # The extension of Haul 1.2 looks for its key here. It then replaces itself with the new one.
                return self.reply(200, f"TOKEN = '{LIMITED}'".encode(), 'text/plain')
            nonce = secrets.token_urlsafe(16)
            page = (HERE / 'ui.html').read_text(encoding='utf-8').replace('__NONCE__', nonce).replace('/*SHARED*/', shared('sites.js') + shared('choose.js') + shared('watch.js'))
            # Only Haul's own browser window may show this page inside another one.
            sheet = 'sheet' in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
            rules = CSP.format(n=nonce).replace("frame-ancestors 'none'", "frame-ancestors 'self'" if sheet else "frame-ancestors 'none'")
            return self.reply(200, page.encode(), 'text/html; charset=utf-8',
                              [('Content-Security-Policy', rules), ('Cache-Control', 'no-store')])
        if path == '/ping':
            return self.reply(200, {'app': 'haul'})
        if (m := re.fullmatch(r'/tr/([\w-]+\.(?:js|wasm|html))', path)) and (HERE / 'tr' / m[1]).is_file():
            # The translator. Its parts may run WebAssembly, and may talk to nobody but Haul.
            kind = {'js': 'text/javascript', 'wasm': 'application/wasm', 'html': 'text/html; charset=utf-8'}[m[1].rsplit('.', 1)[1]]
            return self.reply(200, (HERE / 'tr' / m[1]).read_bytes(), kind, [('Cache-Control', 'no-store'), ('Content-Security-Policy',
                              "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' data: blob:; img-src blob: data:; worker-src 'self'; base-uri 'none'; frame-ancestors 'self'")])
        if path.startswith('/api/tr/') and self.rank() == 2 and not self.haul.locked:
            return self.haul.words.answer(self, path[8:], urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
        if m := re.fullmatch(r'/(thumb|font|logo)/([\w.-]+)', path):
            f = {'thumb': DATA / 'thumbs', 'font': HERE / 'fonts', 'logo': HERE / 'logo'}[m[1]] / (m[2] + ('.enc' if m[1] == 'thumb' else ''))
            if '..' not in m[2] and f.is_file() and not (m[1] == 'thumb' and self.haul.locked):
                try:
                    data = self.haul.vault.load_bytes(f) if m[1] == 'thumb' else f.read_bytes()
                except (vault.Locked, OSError):
                    return self.reply(404, {'error': 'Not found'})
                kind = 'font/woff2' if m[1] == 'font' else 'image/png' if data[:4] == b'\x89PNG' else \
                    'image/webp' if data[8:12] == b'WEBP' else 'image/gif' if data[:3] == b'GIF' else \
                    'image/avif' if data[4:8] == b'ftyp' else 'image/jpeg'
                return self.reply(200, data, kind, [('Cache-Control', 'no-store' if m[1] == 'thumb' else 'max-age=604800')])
        if path == '/api/state' and (rank := self.rank()):
            self.haul.saw_extension(self.headers.get('X-Haul-Extension'))
            if rank == 1 and self.haul.locked:
                return self.reply(423, {'error': 'Haul is locked. Open Haul and type your password.'})
            return self.reply(200, self.haul.state('quiet' in self.path) if rank == 2 else self.haul.small_state())
        if path == '/api/shelf' and self.rank() == 2 and not self.haul.locked:
            return self.reply(200, self.haul.books())
        if path == '/api/brief' and self.rank() == 2:
            return self.reply(200, self.haul.brief())
        self.reply(404, {'error': 'Not found'})

    def do_OPTIONS(self):
        self.close_connection = True

    def open_door(self, path):
        """The only things that work without a key."""
        size = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(size) or b'{}') if size < 2000 else {}
        if path == '/pair' and (self.headers.get('Origin') == EXTENSION or
                                (not self.headers.get('Origin') and (self.headers.get('X-Haul-Extension') or '').startswith('Safari '))):
            return self.reply(200, {'token': LIMITED})
        if path == '/open' and TICKETS.pop(str(body.get('ticket')), 0) > time.time():
            return self.reply(200, {'token': TOKEN})
        self.close_connection = True
        self.reply(403, {'error': 'Not allowed'})

    def do_POST(self):
        if not self.trusted():
            return
        h, path = self.haul, urllib.parse.urlsplit(self.path).path
        try:
            size = int(self.headers.get('Content-Length') or 0)
            if path in ('/pair', '/open'):
                return self.open_door(path)
            rank = self.rank()
            if not rank or not 0 <= size <= 30_000_000 or (rank == 1 and path not in ('/api/add', '/api/cookies', '/api/offer', '/api/versions', '/api/control')):
                self.close_connection = True
                return self.reply(403, {'error': 'Not allowed'})
            raw = self.rfile.read(size)
            if h.locked and path not in ('/api/unlock', '/api/start-over', '/api/quit', '/api/ticket', '/api/lock'):
                return self.reply(423, {'error': 'Haul is locked. Open Haul and type your password.'})
            if path == '/api/torrent-file':
                return self.reply(200, h.add_torrent_file(raw, urllib.parse.unquote(self.headers.get('X-Name') or 'Torrent')))
            if path == '/api/made':
                return self.reply(200, h.made(raw, urllib.parse.unquote(self.headers.get('X-Name') or 'File')))
            b = json.loads(raw or b'{}')
            if path == '/api/probe':
                out = h.probe(b['url'], b.get('playlist'), b)
            elif path == '/api/study':
                out = h.study(b)
            elif path == '/api/tr-clear':
                out = h.words.clear() or {}
            elif path == '/api/unlock':
                out = h.unlock(b.get('password') or '', history=bool(b.get('history')))
            elif path == '/api/lock':
                out = h.lock_now(history=bool(b.get('history')))
            elif path == '/api/password':
                out = h.set_password(b.get('what'), b.get('old'), b.get('new'))
            elif path == '/api/start-over':
                out = h.start_over(b.get('what'))
            elif path == '/api/versions':
                out = h.versions(b)
            elif path == '/api/control':
                out = h.control(b['id'], b['action'])
            elif path == '/api/shelf':
                out = h.books(b)
            elif path == '/api/browse':
                out = h.browse(b.get('site') or '')
            elif path == '/api/signin':
                out = h.sign_in(b['site'], b['cookies'])
            elif path == '/api/signout':
                out = h.sign_out()
            elif path == '/api/add':
                out = h.add(b['items'], b.get('opts') or {}, browser=rank == 1)
            elif path == '/api/job':
                out = h.act(b['id'], b['action'], b.get('value'))
            elif path == '/api/all':
                out = h.act_all(b['action'])
            elif path == '/api/settings':
                with h.lock:
                    h.settings = clean_settings(b, h.settings)
                h.gate.changed()
                h.save_settings()
                out = h.settings
            elif path == '/api/pick-folder':
                out = h.pick_folder()
            elif path == '/api/cookies':
                out = h.use_cookies(b['id'], b['cookies'], browser=rank == 1)
            elif path == '/api/offer':
                out = h.take_offer(b['url'])
            elif path == '/api/ticket':
                out = {'ticket': new_ticket()}
            elif path == '/api/extension':
                out = h.extension_help(b['action'], b.get('browser'))
            elif path == '/api/after':
                out = h.set_after(b.get('action') or '')
            elif path == '/api/haul':
                out = h.install_haul() if b.get('install') else h.look_for_haul()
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


def open_window(base, page='', ticket=None):
    """A window of its own if a Chromium browser is there, otherwise a normal tab."""
    if os.environ.get('HAUL_NO_WINDOW'):
        return
    url = f'{base}/{page}#ticket={ticket or new_ticket()}'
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


def call(port, path):
    """Ask the Haul that is already running. Its key is in a file that only this user can read."""
    req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', b'{}',
                                 {'X-Token': read_json(DATA / 'port.json', {}).get('token', '')})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
            return json.load(r)
    except (OSError, ValueError):
        return None


def ask_to_quit():
    """Used by the Windows installer before it replaces files."""
    port = already_running()
    if not port or call(port, '/api/quit') is None:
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
    if not IS_WIN:
        os.chmod(DATA, 0o700)  # nobody else on this computer looks inside
    if '--quit' in sys.argv:
        return ask_to_quit()
    page = page_for(sys.argv)
    if port := already_running():
        answer = call(port, '/api/ticket')
        return open_window(f'http://127.0.0.1:{port}', page, answer['ticket']) if answer else None
    (DATA / 'port.json').unlink(missing_ok=True)  # left over from a crash, with a key that no longer fits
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
    if not phone.ON:  # Android has its own gate
        haul.gate.start()
    write_json(DATA / 'port.json', {'port': port, 'token': TOKEN, 'gate': haul.gate.port, 'gatekey': haul.gate.key})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=haul.loop, daemon=True).start()
    threading.Thread(target=haul.watch_vpn, daemon=True).start()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *a: haul.quit.set())
    print(f'Haul is running at http://127.0.0.1:{port}/', file=sys.stderr)
    haul.base = f'http://127.0.0.1:{port}'
    open_window(haul.base, page)
    while not haul.quit.wait(1):
        pass
    haul.close()
    (DATA / 'port.json').unlink(missing_ok=True)
    os._exit(0)


if __name__ == '__main__':
    main()
