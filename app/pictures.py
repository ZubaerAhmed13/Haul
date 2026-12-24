"""Pictures, whole profiles, and media hidden in ordinary web pages."""
import html
import io
import os
import re
import urllib.parse

VIDEO_EXT = {'mp4', 'webm', 'mov', 'm4v', 'mkv'}
# Pages of these sites that are neither a single post nor better handled by yt-dlp.
PROFILE_SITES = {'instagram', 'twitter', 'facebook', 'pinterest', 'tumblr', 'bluesky', 'flickr', 'deviantart', 'threads'}
PROFILE_KINDS = {'user', 'posts', 'reels', 'photos', 'timeline', 'media', 'profile', 'board', 'blog', 'gallery',
                 'section', 'tweets', 'album', 'set'}


def setup(spec, cookie_text, proxy):
    """Point gallery-dl at the same connection and sign-in as everything else."""
    from gallery_dl import config
    config.clear()
    config.set(('cache',), 'file', None)
    config.set(('output',), 'private', True)
    config.set(('extractor', 'instagram'), 'videos', 'merged')
    config.set(('extractor', 'ytdl'), 'enabled', False)
    options = {'cookies-update': False, 'timeout': 20, 'retries': 3}
    if proxy:
        options['proxy'] = proxy
    if spec.get('bind'):
        options['source-address'] = spec['bind']
    host = urllib.parse.urlsplit(spec['url']).hostname or ''
    base = '.'.join(host.split('.')[-2:])
    if any(base in line.split('\t')[0] for line in cookie_text.splitlines()):
        from gallery_dl import util
        from gallery_dl.extractor.common import Extractor

        def from_memory(self, source, load=Extractor.cookies_load):
            if source != 'haul':
                return load(self, source)
            for cookie in util.cookiestxt_load(io.StringIO(cookie_text)):
                self.cookies.set_cookie(cookie)
        Extractor.cookies_load = from_memory
        options['cookies'] = 'haul'
    elif spec['settings'].get('browser'):
        options['cookies'] = [spec['settings']['browser']]
    for key, value in options.items():
        config.set(('extractor',), key, value)


def extractor_for(url):
    from gallery_dl import extractor
    found = extractor.find(url)
    return None if not found or found.category in ('directlink', 'ytdl', 'recursive', 'generic') else found


def profile_of(url):
    """(site, name) if the link is a whole profile, board or album."""
    found = extractor_for(url)
    if not found or found.category not in PROFILE_SITES or found.subcategory not in PROFILE_KINDS:
        return None
    parts = [p for p in urllib.parse.urlsplit(url).path.split('/') if p]
    if found.category == 'instagram' and (not parts or parts[0] in ('explore', 'accounts', 'direct', 'stories')):
        return None
    if found.category in ('flickr', 'bluesky'):
        parts = parts[1:]  # /photos/NAME, /profile/NAME
    name = urllib.parse.unquote(' '.join(parts[:2] if found.category == 'pinterest' else parts[:1]))
    return found.category, name.strip('@') or urllib.parse.urlsplit(url).hostname.split('.')[0]


def describe(meta, root, make_name):
    """One file of a post: what it is called and what must be sent along to get it."""
    ext = re.sub(r'\W', '', str(meta.get('extension') or '')).lower()[:5] or 'jpg'
    who = next((meta[k] for k in ('username', 'uploader', 'author', 'user') if meta.get(k)), '')
    who = str(who.get('name') or who.get('username') or '') if isinstance(who, dict) else str(who)
    code = str(next((meta[k] for k in ('post_shortcode', 'tweet_id', 'post_id', 'id', 'filename') if meta.get(k)), 'picture'))
    date = meta['date'].strftime('%Y-%m-%d') if hasattr(meta.get('date'), 'strftime') else ''
    headers = {k: v.decode('latin-1') if isinstance(v, bytes) else str(v)
               for k, v in (meta.get('_http_headers') or {}).items() if v}
    headers.setdefault('Referer', root + '/')
    text = str(next((meta[k] for k in ('description', 'content', 'title') if meta.get(k)), '')).strip()
    return {'name': make_name(' '.join(filter(None, (who, date, code)))[:90]), 'ext': ext, 'headers': headers,
            'video': ext in VIDEO_EXT, 'by': who, 'text': text.split('\n')[0][:120]}


def walk(url, make_name, on_file, on_post=lambda: None):
    """Go through a post or profile and hand over every file as it is found."""
    from gallery_dl import extractor, job
    used = set()

    class Walk(job.Job):
        depth = 0

        def handle_directory(self, kwdict):
            on_post()

        def handle_url(self, link, kwdict):
            if not str(link).startswith('http'):
                return
            item = describe(kwdict, getattr(self.extractor, 'root', '') or link.rsplit('/', 1)[0], make_name)
            n, full = 1, f"{item['name']}.{item['ext']}"
            while full.lower() in used:
                n += 1
                full = f"{item['name']} {n}.{item['ext']}"
            used.add(full.lower())
            item.update(url=link, name=full)
            on_file(item)

        def handle_queue(self, link, kwdict):
            cls = kwdict.get('_extractor')
            child = cls.from_url(link) if cls else extractor.find(link)
            if child and child.category == self.extractor.category and self.depth < 2:
                task = Walk(child)
                task.depth = self.depth + 1
                task.go()

        def go(self):
            self._init()
            self.dispatch(self.extractor)

    Walk(url).go()


def post(url, make_name):
    """All files of one post."""
    if not extractor_for(url) or profile_of(url):
        return []
    items = []
    walk(url, make_name, items.append)
    return items


# ------------------------------------------------------------ ordinary pages

STREAM = re.compile(r'https?:(?:\\?/){2}[^\s"\'<>\\]+(?:\\/[^\s"\'<>\\]+)*?\.(m3u8|mpd|mp4|webm)(?:\?[^\s"\'<>\\]*)?', re.I)


def fetch(ydl, url, referer=None):
    from yt_dlp.networking import Request
    resp = ydl.urlopen(Request(url, headers={'Referer': referer} if referer else {}))
    kind = resp.headers.get('Content-Type') or ''
    if kind and 'html' not in kind and 'xml' not in kind:
        resp.close()
        return '', resp.url
    raw = resp.read(6_000_000)
    charset = re.search(r'charset=["\']?([\w-]+)', kind + raw[:2000].decode('latin-1'), re.I)
    try:
        return raw.decode(charset[1] if charset else 'utf-8', 'replace'), resp.url
    except LookupError:
        return raw.decode('utf-8', 'replace'), resp.url


def title_of(page):
    m = re.search(r'property=["\']og:title["\'][^>]*content=["\']([^"\']+)', page, re.I) or re.search(r'<title[^>]*>([^<]+)', page, re.I)
    return html.unescape(m[1]).strip()[:150] if m else ''


def streams_in_page(ydl, url):
    """Video addresses written into a page or into the players embedded in it."""
    found, title, seen, todo = {}, '', set(), [(url, None, 0)]
    while todo and len(seen) < 9:
        address, referer, depth = todo.pop(0)
        if address in seen:
            continue
        seen.add(address)
        try:
            page, address = fetch(ydl, address, referer)
        except Exception:
            if not depth:
                raise
            continue
        title = title or title_of(page)
        text = html.unescape(page).replace('\\u002F', '/').replace('\\u0026', '&').replace('\\/', '/')
        for m in STREAM.finditer(text):
            found.setdefault(m[0].split('?')[0], {'url': m[0], 'ref': address, 'ext': m[1].lower()})
        if depth < 2:
            for m in re.finditer(r'<iframe[^>]+?src=["\']([^"\']+)', text, re.I):
                link = urllib.parse.urljoin(address, m[1])
                if link.startswith('http'):
                    todo.append((link, address, depth + 1))
    # An adaptive playlist holds every quality, so it beats single files.
    items = sorted(found.values(), key=lambda i: ('m3u8', 'mpd', 'mp4', 'webm').index(i['ext']))
    playlists = [i for i in items if i['ext'] in ('m3u8', 'mpd')]
    return title, (playlists or items)[:40]


def pictures_in_page(ydl, url, make_name):
    page, base = fetch(ydl, url)
    title, links = title_of(page), {}
    for tag in re.findall(r'<(?:img|source|meta|a)\b[^>]*>', page, re.I):
        attrs = {k.lower(): html.unescape(v) for k, v in re.findall(r'([\w:-]+)\s*=\s*["\']([^"\']*)["\']', tag)}
        options = []
        for part in (attrs.get('srcset') or attrs.get('data-srcset') or '').split(', '):
            m = re.match(r'\s*(\S+)(?:\s+([\d.]+)[wx])?', part)
            if m:
                options.append((float(m[2] or 1), m[1]))
        pick = max(options)[1] if options else attrs.get('data-src') or attrs.get('src')
        if tag[1:5].lower() == 'meta':
            pick = attrs.get('content') if attrs.get('property') == 'og:image' else None
        elif re.match(r'<a\b', tag, re.I):
            pick = attrs.get('href') if re.search(r'\.(jpe?g|png|webp|gif|avif)$', attrs.get('href', ''), re.I) else None
        elif re.match(r'<source', tag, re.I) and not options:
            pick = None
        small = any(attrs.get(k, '').isdigit() and int(attrs[k]) < 64 for k in ('width', 'height'))
        if pick and not small and not pick.startswith('data:') and not re.search(r'\.svg(\?|$)', pick, re.I):
            link = urllib.parse.urljoin(base, pick)
            if link.startswith('http'):
                links.setdefault(link.split('#')[0])
    items, used = [], set()
    for link in list(links)[:300]:
        stem, ext = os.path.splitext(urllib.parse.unquote(urllib.parse.urlsplit(link).path.rsplit('/', 1)[-1]))
        ext = ext[1:].lower() if re.fullmatch(r'\.(jpe?g|png|webp|gif|avif|heic)', ext, re.I) else 'jpg'
        name, n = make_name(stem or 'picture'), 1
        full = f'{name}.{ext}'
        while full.lower() in used:
            n += 1
            full = f'{name} {n}.{ext}'
        used.add(full.lower())
        items.append({'url': link, 'name': full, 'headers': {'Referer': base}, 'video': False, 'by': '', 'text': title})
    return items
