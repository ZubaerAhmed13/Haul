// The choices before a download: which video, which version, and everything else.
// Used by the Download button on pages and by the popup of the toolbar button.
globalThis.HaulPanel = (() => {
  const CSS = `
  .hp{--ground:light-dark(#e6edf5,#0d1f38);--deck:light-dark(#fff,#15304f);--sunk:light-dark(#d5e0ec,#0a1829);--ink:light-dark(#0f2a4d,#e8f0fa);--soft:light-dark(#4a617f,#a3b8d2);--line:light-dark(#bccbdc,#2c4a6e);--hull:light-dark(#1c5fb0,#7db4f5);--on:light-dark(#fff,#0b1c33);--buoy:light-dark(#c92a57,#ff8ba7);--done:light-dark(#0d7565,#5fd1bb);color-scheme:light dark;color:var(--ink);font:400 14.5px/1.45 system-ui,sans-serif;font-variant-numeric:tabular-nums;text-align:left}
  .hp{box-sizing:border-box}.hp *{box-sizing:border-box;font:inherit;color:inherit;letter-spacing:normal}.hp [hidden]{display:none!important}
  .hp h1{font-size:16px;line-height:1.35;font-weight:650;margin:0;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
  .hp p{margin:4px 0 0;color:var(--soft);font-size:14px}.hp p.bad{color:var(--buoy)}
  .hp button,.hp select,.hp input[type=text],.hp input[type=datetime-local]{border-radius:7px;border:1px solid var(--line);background:var(--deck);padding:7px 10px;min-width:0;margin:0}
  .hp input[type=text],.hp input[type=datetime-local],.hp select{width:100%;height:36px}
  .hp button{cursor:pointer;font-weight:600}.hp button:hover{border-color:var(--hull)}.hp button:disabled{opacity:.6;cursor:default}
  .hp .go{display:block;width:100%;background:var(--hull);border-color:var(--hull);color:var(--on);font-size:16px;font-weight:700;padding:11px}.hp .go:hover{filter:brightness(1.07)}
  .hp .tabs{display:flex;background:var(--sunk);border-radius:8px;padding:3px;margin-top:11px}.hp .tabs button{flex:1;border:0;background:none;color:var(--soft);padding:5px}.hp .tabs button[aria-pressed=true]{background:var(--deck);color:var(--ink)}
  .hp .list{background:var(--deck);border:1px solid var(--line);border-radius:8px;margin-top:9px;max-height:226px;overflow:auto}
  .hp .list label{display:flex;gap:10px;align-items:center;padding:7px 11px;cursor:pointer}.hp .list label+label{border-top:1px solid color-mix(in srgb,var(--line) 50%,transparent)}.hp .list label:hover{background:color-mix(in srgb,var(--sunk) 55%,transparent)}
  .hp .list label:has(:checked){background:color-mix(in srgb,var(--hull) 17%,var(--deck))}.hp .list b{font-weight:650;min-width:66px}.hp .list span{flex:1;color:var(--soft);font-size:13.5px}.hp .list i{font-style:normal;font-size:13.5px}
  .hp input[type=radio],.hp input[type=checkbox]{width:16px;height:16px;margin:0;accent-color:var(--hull);flex:none}
  .hp .busy{display:flex;gap:8px;align-items:center;margin-top:9px;color:var(--soft);font-size:13.5px}.hp .busy::before{content:"";width:13px;height:13px;border:2px solid var(--line);border-top-color:var(--hull);border-radius:50%;animation:hp 1s linear infinite;flex:none}@keyframes hp{to{transform:rotate(1turn)}}
  .hp details{margin-top:10px}.hp summary{cursor:pointer;color:var(--hull);font-weight:600;width:max-content}
  .hp .f{display:block;margin-top:10px}.hp .f>span{display:block;color:var(--soft);font-size:13.5px;margin-bottom:3px}.hp .two{display:grid;grid-template-columns:1fr auto 1fr auto;gap:5px;align-items:center}.hp .two button{padding:7px 8px;font-size:13px}
  .hp .c{display:flex;gap:9px;align-items:center;margin-top:11px}.hp .chips{display:flex;flex-wrap:wrap;gap:5px;max-height:104px;overflow:auto}.hp .chips button{padding:3px 9px;font-size:13.5px;font-weight:500}.hp .chips button[aria-pressed=true]{background:var(--ink);color:var(--ground);border-color:var(--ink)}
  .hp .head{display:flex;gap:11px;align-items:flex-start}.hp .head canvas{width:112px;height:auto;max-height:84px;object-fit:cover;border-radius:7px;background:var(--sunk);flex:none}.hp .head>div{min-width:0;flex:1}
  .hp .alt{display:grid;gap:5px;margin-top:8px}.hp .alt button{text-align:left;font-weight:500;padding:7px 10px;overflow:hidden}.hp .alt b{display:block;font-weight:600;font-size:13.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.hp .alt small{color:var(--soft);font-size:13px}
  .hp .foot{position:sticky;bottom:-13px;background:var(--ground);padding:11px 0 13px;margin-bottom:-13px}.hp .quiet{border-color:transparent;background:none;color:var(--hull);padding:6px 0;margin-top:3px}
  .hp :focus-visible{outline:2px solid var(--buoy);outline-offset:1px}@media(prefers-reduced-motion:reduce){.hp .busy::before{animation:none}}`

  function el(tag, props = {}, ...kids) { const n = document.createElement(tag); for (const [k, v] of Object.entries(props)) k in n ? n[k] = v : n.setAttribute(k, v); n.append(...kids.flat().filter(k => k != null && k !== false && k !== '')); return n }
  const size = b => b >= 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b >= 1e6 ? Math.round(b / 1e6) + ' MB' : b ? Math.max(1, Math.round(b / 1e3)) + ' KB' : ''
  const clock = s => { if (!s) return ''; s = Math.round(s); const h = s / 3600 | 0, m = (s % 3600) / 60 | 0, x = String(s % 60).padStart(2, '0'); return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}` }
  const resName = r => ({ 4320: '8K', 2160: '4K' })[r] || r + 'p'
  const langName = c => { try { return new Intl.DisplayNames(['en'], { type: 'language' }).of(c) } catch { return c } }
  const seconds = t => { t = (t || '').trim(); if (!t) return 0; if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(t)) throw new Error('Write times like 1:30 or 0:01:30.'); return t.split(':').reduce((a, b) => a * 60 + parseFloat(b), 0) }
  const SOUND = [['mp3', 'MP3', 'Plays everywhere'], ['m4a', 'M4A', 'Smaller, good on Apple'], ['original', 'Original', 'Not converted']]

  /** Drawn by hand, because the rules of a page can forbid pictures that it does not know. */
  function picture(data) {
    const c = el('canvas', { width: 320, height: 180, 'aria-hidden': 'true' })
    try {
      const raw = Uint8Array.from(atob(data.split(',')[1]), x => x.charCodeAt(0))
      createImageBitmap(new Blob([raw], { type: 'image/jpeg' })).then(b => { c.width = b.width; c.height = b.height; c.getContext('2d').drawImage(b, 0, 0) }, () => c.remove())
    } catch { return null }
    return c
  }

  /** box: where to draw. look: {title, picks, choice}. ask: talks to the background part. on.start(result), on.time() is the position of the video. */
  function open(box, look, ask, on) {
    let at = 0, v = null, me = 0, alive = true
    const c = { mode: 'video', res: 1080, audio: 'mp3', container: 'mp4', ...look.choice, fmt: '', lang: '', name: '', from: '', to: '', at: '' }
    const opened = new Set(), wanted = c.res
    async function load() {
      const mine = ++me; v = null; c.fmt = ''; c.lang = ''; draw()
      let r
      do { r = await ask({ do: 'versions', id: look.picks[at].id }) } while (alive && mine === me && r.wait)
      if (!alive || mine !== me) return
      if (typeof r.error === 'string') r = { error: { message: r.error } }
      const p = look.picks[at], far = !r.live && p.length > 0 && r.duration > 0 && !r.entries && Math.abs(r.duration - p.length) > Math.max(6, p.length * .06)
      // The site wants a sign-in, or has something else at this address: take exactly what is playing.
      if (at === 0 && look.spare && (r.error || far && ['post', 'page'].includes(p.what))) { look.picks[0] = look.spare; look.spare = null; return load() }
      if (p.sizes?.length > 1 && !r.error) r = { ...r, kind: 'video', qualities: p.sizes.map(res => ({ res, size: res === p.res ? r.size || 0 : 0 })), versions: [] }
      v = r
      if (v.qualities?.length) { const fits = v.qualities.map(q => q.res); c.res = !wanted ? fits[0] : fits.find(x => x <= wanted) || fits.at(-1) }
      draw()
    }
    const press = (t, is, f) => el('button', { type: 'button', 'aria-pressed': String(is), onclick: e => { if (e.isTrusted) f() } }, t)
    const field = (k, ph, type = 'text') => el('input', { type, value: c[k], placeholder: ph, oninput: e => c[k] = e.target.value, 'aria-label': ph || k })
    const radio = (name, is, f, ...cells) => el('label', {}, el('input', { type: 'radio', name, checked: is, onchange: f }), ...cells)
    const fold = (k, title, ...kids) => el('details', { open: opened.has(k), ontoggle: e => e.target.open ? opened.add(k) : opened.delete(k) }, el('summary', {}, title), ...kids)

    const named = () => (['post', 'page'].includes(look.picks[at].what) && v?.title) || look.title
    function choices() {
      if (c.mode === 'audio') return [el('div', { className: 'list', role: 'radiogroup', 'aria-label': 'Kind of sound' }, SOUND.map(([k, a, b]) => radio('a', c.audio === k, () => c.audio = k, el('b', {}, a), el('span', {}, b))))]
      if (v?.kind === 'file') return [el('p', { style: 'margin-top:11px' }, `There is one version: the original file${v.size ? ', ' + size(v.size) : ''}.`)]
      if (v?.single && !v.qualities?.length) return [el('p', { style: 'margin-top:11px' }, 'There is one version of this video.')]
      const rows = v?.qualities?.length ? v.qualities.map(q => radio('q', !c.fmt && c.res === q.res, () => { c.fmt = ''; c.res = q.res }, el('b', {}, resName(q.res) + (q.fps > 30 ? ` ${q.fps}` : '')), el('span', {}, q.hdr ? 'HDR' : ''), el('i', {}, size(q.size))))
        : [0, 2160, 1440, 1080, 720, 480, 360].map(r => radio('q', c.res === r, () => c.res = r, el('b', {}, r ? resName(r) : 'Best'), el('span', {}, r ? 'or the closest there is' : '')))
      return [el('div', { className: 'list', role: 'radiogroup', 'aria-label': 'Resolution' }, rows),
        !v ? el('div', { className: 'busy' }, 'Looking up the real versions and sizes') : null,
        v?.versions?.length > 1 ? fold('all', `All ${v.versions.length} versions`, el('div', { className: 'list' }, v.versions.map(x => radio('q', c.fmt === x.id, () => { c.fmt = x.id; c.res = x.res }, el('b', {}, resName(x.res) + (x.fps > 30 ? ` ${x.fps}` : '')), el('span', {}, [x.codec, x.ext.toUpperCase(), x.hdr ? 'HDR' : ''].filter(Boolean).join(', ')), el('i', {}, size(x.size) || (x.rate ? (x.rate / 1000).toFixed(1) + ' Mbit/s' : '')))))) : null]
    }
    function more(p) {
      const now = k => on.time ? el('button', { type: 'button', title: 'Take the position of the video', onclick: async () => { const t = await on.time(); if (t != null) { c[k] = clock(t) || '0:00'; draw() } } }, 'Now') : el('i')
      const subs = () => (c.subs || '').split(/[,\s]+/).filter(Boolean)
      return fold('more', 'More options',
        el('div', { className: 'f' }, el('span', {}, 'Only a part of it, from and to'), el('div', { className: 'two' }, field('from', '0:30'), now('from'), field('to', '1:45'), now('to'))),
        v?.langs?.length ? el('label', { className: 'f' }, el('span', {}, 'Language of the sound'), el('select', { onchange: e => c.lang = e.target.value }, v.langs.map((l, i) => el('option', { value: i ? l : '', selected: c.lang === l }, langName(l) + (i ? '' : ' (original)'))))) : null,
        c.mode === 'video' && v?.subs?.length ? el('div', { className: 'f' }, el('span', {}, 'Subtitles'), el('div', { className: 'chips' }, v.subs.map(s => press(langName(s.code) + (s.auto ? ' (automatic)' : ''), subs().includes(s.code), () => { const o = subs(); c.subs = (o.includes(s.code) ? o.filter(x => x !== s.code) : [...o, s.code]).join(', '); draw() })))) : null,
        c.mode === 'video' && v?.kind !== 'file' ? el('label', { className: 'f' }, el('span', {}, 'File type'), el('select', { onchange: e => c.container = e.target.value }, el('option', { value: 'mp4', selected: c.container === 'mp4' }, 'MP4, plays on most devices'), el('option', { value: 'mkv', selected: c.container === 'mkv' }, 'MKV, highest quality'))) : null,
        el('label', { className: 'f' }, el('span', {}, 'File name'), field('name', named())),
        el('label', { className: 'f' }, el('span', {}, 'Start later'), field('at', '', 'datetime-local')),
        /youtu/.test(p.host) ? el('label', { className: 'c' }, el('input', { type: 'checkbox', checked: !!c.sponsor, onchange: e => c.sponsor = e.target.checked }), 'Cut out sponsor segments') : null)
    }
    function draw() {
      const top = box.scrollTop, inner = [...box.querySelectorAll('.list')].map(x => x.scrollTop), p = look.picks[at], login = ['login', 'refused'].includes(v?.error?.code), pictures = ['gallery', 'profile'].includes(v?.kind)
      const err = el('p', { className: 'bad', role: 'alert', hidden: true })
      const go = el('button', { className: 'go', type: 'button' }, 'Download')
      go.onclick = async e => {
        if (!e.isTrusted) return
        const fail = t => { err.textContent = t; err.hidden = false; go.disabled = false; go.textContent = 'Try again' }
        let clip; try { clip = [seconds(c.from), seconds(c.to)] } catch (x) { return fail(x.message) }
        go.disabled = true; go.textContent = 'Sending to Haul'
        const opts = { mode: c.mode, res: c.res, fmt: c.mode === 'video' ? c.fmt : '', audio: c.audio, container: c.container, subs: c.subs || '', lang: c.lang, sponsor: !!c.sponsor, name: c.name.trim(), ...(clip[0] || clip[1] ? { clip } : {}), ...(c.at ? { start_at: new Date(c.at) / 1000 } : {}) }
        const r = await ask({ do: 'start', id: p.id, opts, kind: v?.kind || 'video', title: v?.title || '' })
        if (!alive) return
        r.error ? fail(r.error) : on.start(r)
      }
      const len = v?.duration || p.length, best = v?.qualities?.[0]?.res || (v?.kind === 'file' || !v ? p.res : 0)
      const facts = [v?.by || (p.what === 'page' ? 'No video is playing, so Haul searches the page.' : p.what === 'photo' ? 'Photo' : ''), clock(len), best ? (v?.qualities?.length > 1 ? 'up to ' : '') + resName(best) : '', v?.kind === 'file' ? size(v.size) : '', v?.live || p.live ? 'Live now' : ''].filter(Boolean).join(', ')
      const alt = look.picks.map((x, i) => [x, i]).filter(([, i]) => i !== at)
      box.replaceChildren(...[el('div', { className: 'head' }, at === 0 && look.picture ? picture(look.picture) : null, el('div', {}, el('h1', {}, named()), el('p', {}, facts))),
        look.advert && at === 0 ? el('p', {}, 'An advert is playing. This is the video behind it.') : null,
        ...(v?.error ? [el('p', { className: 'bad' }, v.error.code === 'refused' ? 'The site refused this. It may only be for people who are signed in.' : v.error.message), login ? el('p', {}, `Haul can use the sign-in you have for ${p.site} in this browser. It stays on this computer.`) : null, login ? el('button', { type: 'button', style: 'margin-top:9px', onclick: async e => { if (!e.isTrusted) return; const r = await ask({ do: 'trust', id: p.id }); r.error ? (v.error = { message: r.error }, draw()) : load() } }, `Use my ${p.site} sign-in`) : null] : []),
        ...(v?.entries ? [el('p', {}, `This is a list with ${v.entries} videos. Choose in Haul which ones you want.`), el('div', { className: 'foot' }, el('button', { className: 'go', type: 'button', onclick: async () => { await ask({ do: 'offer', id: p.id }); on.close?.() } }, 'Choose in Haul'))]
          : pictures ? [el('p', {}, 'Haul saves the pictures and videos of this post in full size.'), el('div', { className: 'foot' }, err, go)]
            : [el('div', { className: 'tabs' }, press('Video', c.mode === 'video', () => { c.mode = 'video'; draw() }), press('Only sound', c.mode === 'audio', () => { c.mode = 'audio'; draw() })), ...choices(), more(p),
              alt.length ? fold('alt', 'Not this one?', el('div', { className: 'alt' }, alt.map(([x, i]) => el('button', { type: 'button', onclick: e => { if (!e.isTrusted) return; at = i; opened.delete('alt'); load() } }, el('b', {}, x.name), el('small', {}, [clock(x.length), x.res ? resName(x.res) : '', size(x.size)].filter(Boolean).join(', ') || x.host))))) : null,
              el('div', { className: 'foot' }, err, go)])].filter(Boolean))
      box.scrollTop = top; [...box.querySelectorAll('.list')].forEach((x, i) => { if (inner[i]) x.scrollTop = inner[i] })
      if (!inner.length || !inner.some(Boolean)) { const on = box.querySelector('.list :checked'), l = on?.closest('.list'); if (l && on.offsetTop > l.scrollTop + l.clientHeight - 30) l.scrollTop = on.offsetTop - 60 }
    }
    load()
    return { stop() { alive = false } }
  }
  return { CSS, open, size, clock }
})()
