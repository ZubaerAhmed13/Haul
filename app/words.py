"""What the translator needs: its languages. They are loaded once, over the same connection as downloads, and stay on this device.
Which text or page you translate is never sent anywhere."""
import hashlib
import json
import os
import re
import sys
import threading
import time

LISTS = 'https://firefox.settings.services.mozilla.com/v1/buckets/main/collections/translations-models-v2/records'
FILES = 'https://firefox-settings-attachments.cdn.mozilla.net/'
READ = 'https://cdn.jsdelivr.net/npm/@tesseract.js-data/{0}@1.0.0/4.0.0_best_int/{0}.traineddata.gz'
# Fingerprints of the files for reading text in pictures. Mozilla's list carries those of the languages, and the translator checks them.
READERS = {
    'ara': 'f4746c44b02342dd5b3d4f0198000f47d7c49f1a229e63e0f436c0592dcd9639',
    'ben': 'a7c1fd170b796d6b8d01b401d4bfcc54409f47b313a200e9e3756ce20d742725',
    'ces': '1ea33a8b6f9a9c18a6aae44a71eda06bbfdc206fe53cf1fc8121fb74def99166',
    'chi_sim': 'b8a23f10c7de500891eb458a8adc9cc58ab7f242f08b7d149f5e9aea4ad5db7c',
    'chi_tra': '11fe2610dab05d8a880d02f193ce70203f4c4bbe061b987d5529a2c038a22743',
    'deu': '306c4280d0cbed46fbff727486bd43b92730181bae80f56941a091f363bdf28b',
    'eng': '45b4cb346724ac1774f1c36f42f182b887bcdb28ebe63e6fff90ac41f3fcff91',
    'fra': 'd611139672b3752c7097e671e4a1d9209dfd37f2aeb081ef6487fba3351e9255',
    'hin': 'f3b6a0d320df38d886178cdd727b90dbf9df3db053adb32bd9cf73f0463cda07',
    'ind': 'a8896d2f584a5baae73d658b86b765acc7b15b7ba05e014f62b1a2a23b699a91',
    'ita': 'f702fcfad297ce028ede3626d1467b67939f23ff23595f9badd54681cf25a4d3',
    'jpn': '2b63ebfbf1484de4a08ce53b29ef98a1c17658a93cbd38acb665d7d316d0be88',
    'kor': '78c21276ab14c9bb734d83be1055d9fe5469a4e7e977c51ad385be5737e61126',
    'nld': 'a2d904b6ddc4feb0d31ecfcd7361a554102e7aa2e278c54f4fc029e0d0815571',
    'pol': 'a20fdec4ff99d8f8e84c708da3e42a4e935c26863055a0ed88aef5c66a59b91b',
    'por': 'dacebc1386ddaaf8389f81094236cca0d690897cde693d48cbdaa881c86e2b4c',
    'ron': '3c2f550b6369f43254adf637cfe1088c7b6faff3d0382555219315112a24582a',
    'rus': 'f51f5edc992249ff9b70a227b22f242dfa47b2b1bbc7ae0ea74908640c101f6a',
    'spa': '40be52f97b5d4eb7460073dc1f94cd546b27150333c0bf854ed7e7132db6bceb',
    'swe': 'b60d9fea7e570d11d6fdf26c8d0ef1d63b49222313773ce66777ed08fa20dc5a',
    'tur': '384ba0dc28040451b7818d7d60e0a88df0d3003fa5a01d713a468779bc3d8c04',
    'ukr': 'ea2789a0ad99ff84bfd252a7410a1e8661a7bc5acaa41573d23b54b71446aa4c',
    'urd': '9e1860440339543c935fca7cee2ce5ac742b1d1249c4ba5982385ce19d23096f',
}


class Words:
    def __init__(self, haul, folder):
        self.haul, self.folder, self.lock, self.going, self.bad = haul, folder, threading.Lock(), {}, {}

    def load(self, url, path, most, sure=None):
        """Starts loading, or tells how far it is. True: the file is there."""
        if path.exists():
            return True
        with self.lock:
            if (failed := self.bad.get(path.name)) and time.time() - failed[0] < 5:
                raise RuntimeError(failed[1])
            if path.name in self.going:
                return False
            self.going[path.name] = most
        self.folder.mkdir(mode=0o700, exist_ok=True)
        part = path.with_name(path.name + '.part')

        def work():
            try:
                part.unlink(missing_ok=True)
                r = self.haul.ask({'task': 'fetch', 'url': url, 'to': str(part), 'most': most, 'opts': {}}, 900, '')
                if 'error' in r:
                    print('Translator:', url, r['error'].get('detail') or r['error'], file=sys.stderr)
                    raise RuntimeError('Haul could not load this language. Check your connection, then try again.' if r['error'].get('code') in ('other', None) else r['error']['message'])
                if sure and hashlib.sha256(part.read_bytes()).hexdigest() != sure:
                    raise RuntimeError('This part of the translator was changed on the way, so Haul does not use it.')
                os.replace(part, path)
                self.bad.pop(path.name, None)
            except Exception as e:
                print('Translator:', repr(e), file=sys.stderr)
                self.bad[path.name] = (time.time(), str(e))
                part.unlink(missing_ok=True)
            finally:
                self.going.pop(path.name, None)
        threading.Thread(target=work, daemon=True).start()
        return False

    def size_of(self, at):
        try:
            for r in json.loads((self.folder / 'records.json').read_text(encoding='utf-8'))['data']:
                if r.get('attachment', {}).get('location') == at:
                    return int(r['attachment']['size'])
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return 0

    def answer(self, web, what, q):
        get = lambda k: (q.get(k) or [''])[0]
        total = 0
        try:
            if what == 'space':
                return web.reply(200, {'size': self.space()})
            if what == 'records':
                path = self.folder / 'records.json'
                if path.exists() and time.time() - path.stat().st_mtime > 14 * 86400 and self.haul.allowed():
                    os.replace(path, path.with_name('records-old.json'))
                try:
                    done = self.load(LISTS, path, 20_000_000)
                except RuntimeError:
                    old = path.with_name('records-old.json')
                    if not old.exists():
                        raise
                    path, done = old, True
            elif what == 'file' and re.fullmatch(r'[\w-]+(/[\w-]+)*/[\w.-]+', get('at')) and '..' not in get('at'):
                total = self.size_of(get('at'))
                if not total:
                    return web.reply(404, {'error': 'Mozilla no longer offers this language file. Try again tomorrow.'})
                path = self.folder / (hashlib.sha256(get('at').encode()).hexdigest()[:40] + '.bin')
                done = self.load(FILES + get('at'), path, total + 1000)
            elif what == 'read' and get('lang') in READERS:
                path = self.folder / f'read-{get("lang")}.gz'
                done = self.load(READ.format(get('lang')), path, 8_000_000, READERS[get('lang')])
            else:
                return web.reply(404, {'error': 'Not found'})
            if done:
                return web.reply(200, path.read_bytes(), 'application/octet-stream', [('Cache-Control', 'no-store')])
            part = path.with_name(path.name + '.part')
            return web.reply(202, {'done': part.stat().st_size if part.exists() else 0, 'total': total})
        except (RuntimeError, OSError) as e:
            return web.reply(502, {'error': str(e)})

    def space(self):
        try:
            return sum(f.stat().st_size for f in self.folder.iterdir())
        except OSError:
            return 0

    def clear(self):
        for f in self.folder.glob('*') if self.folder.exists() else ():
            f.unlink(missing_ok=True)
