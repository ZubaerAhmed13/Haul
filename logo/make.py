"""Builds every size of Haul's logo from the three rendered pictures. Usage: make.py <repo>"""
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter
here, repo = Path(__file__).resolve().parent, Path(sys.argv[1])
glyph = Image.open(here / 'icon.png').convert('RGBA'); glyph = glyph.crop(glyph.getbbox())
def fit(im, w, h):
    k = min(w / im.width, h / im.height); return im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
def ground(n):
    top, low = (28, 92, 178), (9, 30, 66); g = Image.new('RGB', (1, n))
    for y in range(n): g.putpixel((0, y), tuple(round(a + (b - a) * y / n) for a, b in zip(top, low)))
    g = g.resize((n, n)); glow = Image.new('L', (n, n), 0); ImageDraw.Draw(glow).ellipse((-n * .2, -n * .45, n * .9, n * .5), fill=70)
    return Image.composite(Image.new('RGB', (n, n), (120, 180, 255)), g, glow.filter(ImageFilter.GaussianBlur(n * .12)))
def tile(n, margin=0., part=.74, round_=.225):
    """The square with the H. margin: free space around it, as Apple wants it."""
    N = 1024; m = round(N * margin); s = N - 2 * m
    mask = Image.new('L', (s * 2, s * 2), 0); ImageDraw.Draw(mask).rounded_rectangle((0, 0, s * 2 - 1, s * 2 - 1), s * 2 * round_, fill=255); mask = mask.resize((s, s), Image.LANCZOS)
    face = ground(s).convert('RGBA'); g = fit(glyph, s * part, s * part); at = ((s - g.width) // 2, (s - g.height) // 2)
    sh = Image.new('RGBA', (s, s)); sh.paste((4, 14, 34, 150), (at[0] + s // 45, at[1] + s // 22), g.getchannel('A')); face.alpha_composite(sh.filter(ImageFilter.GaussianBlur(s * .03))); face.alpha_composite(g, at)
    out = Image.new('RGBA', (N, N))
    if m:
        d = Image.new('RGBA', (N, N)); d.paste((0, 0, 0, 90), (m, m + 10), mask); out.alpha_composite(d.filter(ImageFilter.GaussianBlur(14)))
    out.paste(face, (m, m), mask); return out.resize((n, n), Image.LANCZOS)
tile(1024, .098).save(repo / 'mac/icon.png')
sizes = [16, 24, 32, 48, 64, 128, 256]
tile(256).save(repo / 'windows/haul.ico', sizes=[(n, n) for n in sizes], append_images=[tile(n, 0, .9 if n < 40 else .8 if n < 100 else .76) for n in sizes])
for n in (16, 32, 48, 128): tile(n, 0, .9 if n < 40 else .78).save(repo / f'extension/icons/{n}.png')
logo = repo / 'app/logo'; logo.mkdir(exist_ok=True)
tile(192).save(logo / 'icon.png')
for k in ('light', 'dark'):
    im = Image.open(here / f'{k}.png').convert('RGBA'); im = im.crop(im.getbbox()); fit(im, 760, 760).save(logo / f'{k}.webp', quality=90, method=6)
res = repo / 'android/app/src/main/res'
for name, n in (('mdpi', 108), ('hdpi', 162), ('xhdpi', 216), ('xxhdpi', 324), ('xxxhdpi', 432)):
    d = res / f'drawable-{name}'; d.mkdir(exist_ok=True); c = Image.new('RGBA', (1024, 1024)); g = fit(glyph, 560, 560); at = ((1024 - g.width) // 2, (1024 - g.height) // 2)
    sh = Image.new('RGBA', c.size); sh.paste((4, 14, 34, 140), (at[0] + 14, at[1] + 30), g.getchannel('A')); c.alpha_composite(sh.filter(ImageFilter.GaussianBlur(18))); c.alpha_composite(g, at)
    c.resize((n, n), Image.LANCZOS).save(d / 'icon_front.png')
    ground(n).save(d / 'icon_ground.png')
