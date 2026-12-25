// The Download button on videos, and the small message that follows a click.
(() => {
  'use strict'
  try { globalThis.haulStop?.() } catch {}  // an older version of this extension, after an update
  if (globalThis.haulVideo && !globalThis.haulStop) return
  const { single, post } = globalThis.HaulSites

  /* which video, and which post does it belong to */
  function postOf(video) {
    if (post(location.href)) return location.href
    for (let n = video, i = 0; n && i < 18; n = n.parentElement || n.getRootNode()?.host, i++) {
      const a = [...(n.querySelectorAll?.('a[href]') || [])].find(x => post(x.href))
      if (a) return a.href
      if (n.matches?.('a[href]') && post(n.href)) return n.href
    }
    return null
  }
  const describe = v => ({
    src: /^https?:/.test(v.currentSrc) ? v.currentSrc : null, duration: Number.isFinite(v.duration) ? v.duration : 0,
    link: window === top ? postOf(v) : null, frame: window === top ? null : location.href,
    playing: +(!v.paused && inView(v) > 0), area: inView(v), time: Number.isFinite(v.currentTime) ? v.currentTime : null,
  })
  function inView(v) {
    const r = v.getBoundingClientRect()
    return Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)) * Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0))
  }
  const big = v => { const r = v.getBoundingClientRect(); return r.width >= 180 && r.height >= 100 }
  function videos(root = document, out = []) {
    for (const n of root.querySelectorAll('video')) if (big(n)) out.push(n)
    return out
  }
  globalThis.haulVideo = () => videos().map(describe).sort((a, b) => b.playing - a.playing || b.area - a.area)[0] || null

  /* our own layer, kept apart from the page's styles */
  const host = document.createElement('div')
  host.style.cssText = 'all:initial;position:fixed;inset:auto;margin:0;padding:0;border:0;background:none;overflow:visible;width:0;height:0;top:0;left:0'
  host.popover = 'manual'
  const root = host.attachShadow({ mode: 'closed' })
  const { CSS, open: openPanel, size } = globalThis.HaulPanel
  root.innerHTML = `<style>${CSS}
    #get,#get *,#note,#note *{box-sizing:border-box;font:600 14px/1.35 system-ui,sans-serif}
    button{cursor:pointer;border:0}
    #get{position:fixed;display:flex;gap:7px;align-items:center;background:#123a6b;color:#fff;padding:8px 13px 8px 10px;border-radius:7px;box-shadow:0 2px 10px rgb(0 0 0/.35)}
    #get:hover{background:#1c5fb0}#get:disabled{opacity:.7}
    svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
    #note{position:fixed;right:18px;bottom:18px;width:min(340px,calc(100vw - 36px));background:#0f2a4d;color:#fff;border-radius:10px;padding:13px 15px;box-shadow:0 6px 24px rgb(0 0 0/.4)}
    #note p{margin:0;padding-right:26px;overflow-wrap:anywhere}#note small{display:block;font-weight:400;font-size:13px;color:#c3d3e8;margin-top:3px;overflow-wrap:anywhere;max-height:5.4em;overflow:hidden}
    #note.bad p{color:#ffb3c4}
    #bar{height:6px;background:#0a1829;border-radius:3px;margin-top:10px;overflow:hidden}#bar i{display:block;height:100%;width:0;background:#7db4f5;transition:width .4s}
    #do{display:block;margin-top:10px;background:#7db4f5;color:#0b1c33;border-radius:7px;padding:8px 13px}#do:hover{background:#a3cbf8}
    #ctl{display:flex;gap:7px;margin-top:10px}#ctl button{background:#1c3d66;color:#fff;border-radius:7px;padding:6px 11px;font-size:13.5px}#ctl button:hover{background:#2a5488}
    #panel{position:fixed;width:min(348px,calc(100vw - 16px));max-height:min(610px,calc(100vh - 16px));overflow:auto;background:var(--ground);border:1px solid var(--line);border-radius:12px;padding:14px 15px 13px;box-shadow:0 10px 34px rgb(0 0 0/.42)}#panel h1{padding-right:28px}
    #shut{position:fixed;width:28px;height:28px;border-radius:7px;background:none;color:light-dark(#4a617f,#a3b8d2);color-scheme:light dark;font-size:19px;line-height:1}#shut:hover{background:light-dark(#d5e0ec,#0a1829)}
    #close{position:absolute;top:8px;right:8px;background:none;color:#c3d3e8;width:28px;height:28px;border-radius:6px;font-size:18px;line-height:1}#close:hover{background:#1c3d66}
    :focus-visible{outline:2px solid #ff8ba7;outline-offset:2px}[hidden]{display:none!important}
    @media(prefers-reduced-motion:reduce){#bar i{transition:none}}
  </style>
  <button id="get" hidden><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg><span>Download</span></button>
  <div id="note" role="status" hidden><p></p><small></small><div id="bar"><i></i></div><button id="do" hidden></button><div id="ctl" hidden></div><button id="close" aria-label="Close">×</button></div>
  <div id="panel" class="hp" role="dialog" aria-label="Choose what to download" hidden></div><button id="shut" aria-label="Close" hidden>×</button>`
  const $ = id => root.getElementById(id), get = $('get'), note = $('note'), panel = $('panel')
  for (const type of ['click', 'dblclick', 'mousedown', 'mouseup', 'pointerdown', 'pointerup', 'touchstart', 'touchend', 'keydown', 'keyup']) host.addEventListener(type, e => e.stopPropagation())
  function layer(on) {
    if (on && !host.isConnected) document.documentElement.append(host)
    try { on ? !host.matches(':popover-open') && host.showPopover() : host.matches(':popover-open') && host.hidePopover() } catch {}
  }

  /* the button */
  let current = null, hide = 0, last = 0, enabled = true, choosing = true
  const site = () => location.hostname.replace(/^www\./, '')
  const learn = async () => { const x = await chrome.storage.local.get(['button', 'ask', 'off']); enabled = x.button !== false && !(x.off || []).includes(site()); choosing = x.ask !== false; if (!enabled) away() }
  learn(); chrome.storage.onChanged.addListener(learn)
  function away() { current = null; get.hidden = true; if (note.hidden && panel.hidden) layer(false) }
  function under(x, y, scope = document) {
    for (const n of scope.elementsFromPoint(x, y)) {
      if (n instanceof HTMLVideoElement && big(n)) return n
      if (n.shadowRoot && n !== host) { const v = under(x, y, n.shadowRoot); if (v) return v }
    }
    return null
  }
  addEventListener('pointermove', e => {
    if (!enabled || !panel.hidden || e.timeStamp - last < 90 || document.fullscreenElement) return
    last = e.timeStamp
    if (e.composedPath()[0] === host || e.target === host) { clearTimeout(hide); hide = setTimeout(away, 4000); return }
    const v = under(e.clientX, e.clientY) || videos().find(n => { const r = n.getBoundingClientRect(); return e.clientX > r.left && e.clientX < r.right && e.clientY > r.top && e.clientY < r.bottom && e.composedPath().some(p => p instanceof Element && p.contains(n) && p.clientHeight < r.height * 1.6) })
    if (!v) { if (current) { clearTimeout(hide); hide = setTimeout(away, 500) } return }
    const r = v.getBoundingClientRect()
    current = v; layer(true); get.hidden = false
    get.style.left = Math.max(8, r.left + 12) + 'px'; get.style.top = Math.max(8, r.top + 12) + 'px'
    clearTimeout(hide); hide = setTimeout(away, 2600)
  }, { passive: true, capture: true })
  addEventListener('scroll', () => { if (current) away() }, { passive: true, capture: true })
  document.addEventListener('fullscreenchange', away)
  get.onclick = async e => {
    if (!e.isTrusted || !current) return
    const v = current, video = describe(v), box = get.getBoundingClientRect()
    get.disabled = true; say(choosing ? 'Looking at this video' : 'Sending to Haul', '')
    const m = { do: choosing ? 'look' : 'video', video }, r = await ask(m)
    get.disabled = false
    const next = r => choosing ? choose(r, box, v) : follow(r)
    r.off ? open(() => ask(m), next) : next(r)
  }

  /* the panel with all versions */
  let running = null
  function shut() { running?.stop(); running = null; panel.hidden = $('shut').hidden = true; panel.replaceChildren(); if (note.hidden && get.hidden) layer(false) }
  function choose(r, at, video) {
    if (r.error) return say(r.error, '', true)
    if (r.note === 'locked') return say('This video is copy-protected, so it can’t be downloaded.', '', true)
    if (r.note || !r.picks?.length) return say('Open this video on its own page first, then click Download.', '', true)
    close(); shut(); layer(true); get.hidden = true; panel.hidden = $('shut').hidden = false
    const w = Math.min(348, innerWidth - 16), x = Math.max(8, Math.min(at ? at.left : (innerWidth - w) / 2, innerWidth - w - 8))
    const spot = () => { const h = panel.offsetHeight, y = Math.max(8, Math.min(at ? at.top : (innerHeight - h) / 3, innerHeight - h - 8)); panel.style.left = x + 'px'; panel.style.top = y + 'px'; $('shut').style.left = x + w - 38 + 'px'; $('shut').style.top = y + 9 + 'px' }
    running = openPanel(panel, r, ask, { start: x => { shut(); follow(x) }, close: shut, time: video ? async () => video.currentTime : null })
    spot(); const watch = new ResizeObserver(() => panel.hidden ? watch.disconnect() : spot()); watch.observe(panel)
    panel.tabIndex = -1; panel.focus({ preventScroll: true })
  }
  $('shut').onclick = shut
  root.addEventListener('keydown', e => { if (e.key === 'Escape' && !panel.hidden) shut() })
  addEventListener('pointerdown', e => { if (!panel.hidden && e.composedPath()[0] !== host && e.target !== host) shut() }, true)

  /** Haul is closed: offer to open it, then carry on by itself. */
  function open(again, next) {
    const me = ++watching
    say('Haul isn’t open.', 'Your download starts as soon as it is.', true)
    offer('Open Haul', async () => {
      say('Opening Haul', 'Allow it if the browser asks.'); ask({ do: 'launch' })
      for (let i = 0; i < 30 && me === watching; i++) {
        await new Promise(f => setTimeout(f, 1500))
        const r = await again()
        if (me !== watching) return
        if (!r.off) return next(r)
      }
      if (me === watching) say('Haul did not open. Start it yourself, then click Download again.', '', true)
    })
  }

  /* the message */
  const ask = async m => { try { return await chrome.runtime.sendMessage(m) || { error: 'No answer. Reload this page and try again.' } } catch { return { error: 'The extension was updated. Reload this page and try again.' } } }
  let watching = 0
  function offer(text, f) { const b = $('do'); b.hidden = false; b.textContent = text; b.onclick = e => { if (e.isTrusted) f() } }
  function controls(id, list) {
    const box = $('ctl'); box.hidden = false
    const key = id + list.map(x => x[0]).join(); if (box.dataset.key === key) return
    box.dataset.key = key
    box.replaceChildren(...list.map(([text, action]) => { const b = document.createElement('button'); b.textContent = text; b.onclick = async e => { if (!e.isTrusted) return; const r = await ask({ do: 'control', id, action }); if (r.error) say(r.error, '', true); else if (action === 'remove') close() }; return b }))
  }
  function say(text, small, bad, part) {
    $('do').hidden = $('ctl').hidden = true; layer(true); note.hidden = false; note.className = bad ? 'bad' : ''
    note.querySelector('p').textContent = text; const s = note.querySelector('small'); s.textContent = small || ''; s.hidden = !small
    $('bar').hidden = part == null; if (part != null) $('bar').firstChild.style.width = Math.round(part * 100) + '%'
  }
  function close() { watching++; note.hidden = true; if (get.hidden && panel.hidden) layer(false) }
  $('close').onclick = close
  async function follow(r) {
    const me = ++watching
    if (r.error) return say(r.error, '', true)
    say('Added to Haul', r.title)
    let sure = 0
    while (me === watching && r.id) {
      await new Promise(f => setTimeout(f, 900))
      const s = await ask({ do: 'status', id: r.id })
      if (me !== watching) return
      if (s.gone) return close()
      if (s.error && s.site) {
        say(`${s.site} seems to want a sign-in.`, `Haul can use the sign-in you have for ${s.site} in this browser. It stays on this computer.`, true)
        return offer(`Use my ${s.site} sign-in`, async () => { say('Passing on your sign-in', s.title); follow(await ask({ do: 'signin', id: r.id })) })
      }
      if (s.error) { if (s.status !== 'waiting' || ++sure > 2) { say(s.error, s.title, true); return controls(r.id, [['Try again', 'resume'], ['Remove', 'remove']]) } continue }
      if (s.vpn) say('Waiting for your VPN', s.title)
      else if (s.status === 'done') { say('Saved. You’ll find it in Haul.', s.title); controls(r.id, [['Show in folder', 'reveal']]); setTimeout(() => me === watching && close(), 9000); return }
      else if (s.status === 'processing') say(s.stage || 'Almost done', s.title, false, 1)
      else if (s.status === 'running' && s.part != null) say(`Downloading, ${Math.floor(s.part * 100)}%` + (s.speed ? `, ${size(s.speed)}/s` : ''), s.title, false, s.part)
      else say(s.status === 'paused' ? 'Paused' : s.status === 'queued' ? 'Waiting for its turn' : 'Getting ready', s.title, false, s.status === 'paused' ? s.part : null)
      controls(r.id, [s.status === 'paused' ? ['Continue', 'resume'] : ['Pause', 'pause'], ['Cancel', 'remove']])
    }
  }
  // Safari only: what the page's own watcher has seen.
  document.addEventListener('haul-media', e => { try { ask({ do: 'media', item: JSON.parse(e.detail) }) } catch {} })
  document.dispatchEvent(new CustomEvent('haul-hello'))
  chrome.runtime.onMessage.addListener(m => { if (m.panel && window === top) return void choose(m.panel); if (m.show && window === top) m.show.off ? say('Haul isn’t open. Open it, then try again.', '', true) : follow(m.show) })
  globalThis.haulStop = () => { shut(); close(); away(); enabled = false; host.remove() }
})()
