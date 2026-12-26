// Runs in the page you want translated. It hands out text, puts the translation in its place, and can take it back.
globalThis.__haulTr ||= (() => {
  'use strict'
  const me = Math.random().toString(36).slice(2, 8), was = new Map(), mine = new WeakMap(), jobs = new Map(), queue = new Set(), cues = new Map()
  let on = false, myTitle = null, count = 0, eyes = null, layer = null
  const SKIP = /^(SCRIPT|STYLE|NOSCRIPT|CODE|KBD|SAMP|PRE|TEXTAREA|INPUT|SELECT|SVG|MATH|TEMPLATE|OBJECT|AUDIO|CANVAS)$/i
  const INLINE = /^(A|B|I|EM|STRONG|SPAN|U|S|SMALL|MARK|SUB|SUP|FONT|ABBR|CITE|Q|TIME|LABEL|BDI|BDO|INS|DEL)$/i
  const letters = t => /\p{L}{2,}|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/u.test(t)
  function skipped(n) {
    for (let e = n.nodeType === 1 ? n : n.parentElement; e; e = e.parentElement) {
      if (SKIP.test(e.tagName) || e.isContentEditable || e === layer) return true
      // A page or a large part of it that forbids translation is translated all the same. A single name stays as it is.
      if ((e.getAttribute('translate') === 'no' || e.classList.contains('notranslate')) && INLINE.test(e.tagName) && e.textContent.length < 40) return true
    }
    return false
  }
  /** Text that belongs to one sentence: a block whose children are only words, links and bold parts. */
  function add(node) {
    if (node.parentElement?.tagName === 'TITLE') { if (document.title && document.title !== myTitle) queue.add('title'); return }
    if (!node.isConnected || skipped(node) || !letters(node.nodeValue) || mine.get(node) === node.nodeValue) return
    let box = node.parentElement
    while (box && INLINE.test(box.tagName) && box.parentElement && !SKIP.test(box.parentElement.tagName) && box.parentElement.childElementCount < 12) box = box.parentElement
    const nodes = []
    if (box) for (const c of box.childNodes) {
      if (c.nodeType === 3) nodes.push(c)
      else if (c.nodeType === 1 && INLINE.test(c.tagName) && !c.childElementCount && c.firstChild?.nodeType === 3 && c.childNodes.length === 1 && !skipped(c)) nodes.push(c.firstChild)
      else if (c.nodeType === 1 && !/^(BR|IMG|WBR)$/.test(c.tagName) && c.textContent.trim()) { nodes.length = 0; break }
      else if (c.nodeType === 1 && c.tagName === 'BR') { nodes.length = 0; break }
    }
    const group = nodes.length > 1 && nodes.length < 14 && nodes.includes(node) && nodes.some(n => n.parentElement === box && letters(n.nodeValue)) && nodes.reduce((a, n) => a + n.nodeValue.length, 0) < 1500 ? nodes : [node]
    queue.add(group.length > 1 ? box : node)
    if (group.length > 1) boxes.set(box, group)
  }
  const boxes = new Map(), NAMES = ['placeholder', 'title', 'alt', 'aria-label']
  function walk(root) {
    if (root.nodeType === 3) return add(root)
    if (root.nodeType !== 1 && root.nodeType !== 11 && root.nodeType !== 9) return
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT)
    for (let n = root; n; n = w.nextNode()) {
      if (n.nodeType === 3) add(n)
      else if (n.nodeType === 1) {
        if (n.shadowRoot && !seen.has(n.shadowRoot)) { seen.add(n.shadowRoot); walk(n.shadowRoot); eyes?.observe(n.shadowRoot, WATCH) }
        if (n.tagName === 'IFRAME') try { const d = n.contentDocument; if (d?.body && !seen.has(d)) { seen.add(d); walk(d.body); eyes?.observe(d, WATCH) } } catch {}
        for (const a of NAMES) if (n.hasAttribute(a) && letters(n.getAttribute(a)) && !(a === 'alt' && !n.complete)) attrs.push([n, a])
        if (n.tagName === 'INPUT' && /^(submit|button|reset)$/i.test(n.type) && letters(n.value)) attrs.push([n, 'value'])
      }
    }
  }
  let seen = new WeakSet(), attrs = []
  const WATCH = { childList: true, subtree: true, characterData: true }
  function start() {
    if (on) return true
    on = true; seen = new WeakSet(); attrs = []
    eyes = new MutationObserver(list => { for (const m of list) if (m.type === 'characterData') add(m.target); else for (const n of m.addedNodes) if (n !== layer) walk(n) })
    walk(document.body || document.documentElement); if (document.title) queue.add('title')
    eyes.observe(document.documentElement, WATCH); return true
  }
  const near = n => { const e = n === 'title' ? null : n.nodeType === 3 ? n.parentElement : n; if (!e) return 0; const r = e.getBoundingClientRect(); if (!r.width && !r.height) return 9e9; return r.bottom < 0 ? 5000 - r.bottom : r.top > innerHeight ? r.top - innerHeight : 0 }
  /** The next texts, first those that you can see. */
  function take(most = 3000) {
    if (!on) return JSON.stringify({ items: [], left: 0 })
    const items = []; let size = 0
    const put = (target, parts) => { const id = `${me}-${++count}`; jobs.set(id, target); items.push({ id, parts }); size += parts.join('').length }
    for (const [c] of cues) if (!mine.has(c)) { if (size > most) break; mine.set(c, c.text); was.set(c, c.text); put({ cue: c }, [c.text.replace(/<[^>]+>/g, '')]) }
    const list = [...queue].map(n => [n, near(n)]).sort((a, b) => a[1] - b[1])
    for (const [n] of list) {
      if (size > most) break
      queue.delete(n)
      if (n === 'title') { put({ title: true }, [document.title]); continue }
      const group = boxes.get(n); boxes.delete(n)
      if (group) { const ok = group.filter(x => x.isConnected); if (ok.length !== group.length) { ok.forEach(add); continue }
        // Always: text, marked word, text, marked word, text
        const parts = [], nodes = []; for (const x of group) { const marked = x.parentElement !== n; if (marked !== parts.length % 2 > 0) { parts.push(''); nodes.push(null) } if (marked === parts.length % 2 > 0) { parts.push(x.nodeValue); nodes.push(x) } }
        put({ nodes, seen: nodes.map(x => x?.nodeValue) }, parts) }
      else if (n.isConnected && letters(n.nodeValue) && mine.get(n) !== n.nodeValue) put({ nodes: [n], seen: [n.nodeValue] }, [n.nodeValue])
    }
    while (attrs.length && size < most) { const [n, a] = attrs.shift(); if (n.isConnected) put({ node: n, name: a }, [a === 'value' ? n.value : n.getAttribute(a)]) }
    return JSON.stringify({ items, left: queue.size + attrs.length })
  }
  function put(list) {
    if (!on) return false
    for (const { id, parts } of list) {
      const t = jobs.get(id); if (!t) continue
      jobs.delete(id)
      if (t.title) { was.set('title', document.title); document.title = parts[0]; myTitle = document.title }
      else if (t.cue) { try { t.cue.text = parts[0] } catch {} }
      else if (t.name) { was.set(t.node, { ...was.get(t.node), [t.name]: t.name === 'value' ? t.node.value : t.node.getAttribute(t.name) }); t.name === 'value' ? t.node.value = parts[0] : t.node.setAttribute(t.name, parts[0]) }
      else t.nodes.forEach((n, i) => { if (!n || n.nodeValue !== t.seen[i] || parts[i] == null) return; if (!was.has(n)) was.set(n, n.nodeValue); mine.set(n, parts[i]); n.nodeValue = parts[i] })
    }
    return true
  }
  function stop() {
    on = false; eyes?.disconnect(); queue.clear(); boxes.clear(); jobs.clear(); attrs = []
    for (const [n, old] of was) try {
      if (n === 'title') { if (document.title === myTitle) document.title = old; myTitle = null }
      else if (n.nodeType === 3) { if (mine.get(n) === n.nodeValue) n.nodeValue = old }
      else if (typeof old === 'string') { n.text = old; mine.delete(n) }
      else for (const [k, v] of Object.entries(old)) k === 'value' ? n.value = v : n.setAttribute(k, v)
    } catch {}
    was.clear(); cues.clear(); clear(); return true
  }
  /** What language might this be? */
  function sample() {
    const w = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT); let t = ''
    for (let n; t.length < 2500 && (n = w.nextNode());) if (n.nodeValue.trim().length > 12 && !SKIP.test(n.parentElement?.tagName || '')) t += n.nodeValue.trim() + ' '
    return JSON.stringify({ text: t.slice(0, 2500), claim: document.documentElement.lang || document.querySelector('meta[http-equiv="content-language" i]')?.content || '', tracks: tracks().length })
  }
  /* subtitles of videos on the page */
  const tracks = () => [...document.querySelectorAll('video')].flatMap(v => [...v.textTracks]).filter(t => /subtitles|captions/.test(t.kind))
  function subtitles(open) {
    const all = tracks(), shown = all.filter(t => t.mode === 'showing')
    if (!shown.length && open && all.length) { all[0].mode = 'showing'; shown.push(all[0]) }
    for (const t of shown) for (const c of t.cues || []) if (c.text && !cues.has(c)) cues.set(c, c.text)
    return shown.length
  }
  /* text in pictures: the translation is laid over the picture */
  function pictures() {
    const area = n => { const r = n.getBoundingClientRect(), l = Math.max(0, r.left), t = Math.max(0, r.top), w = Math.min(innerWidth, r.right) - l, h = Math.min(innerHeight, r.bottom) - t; return { x: l, y: t, w, h } }
    const list = [...document.querySelectorAll('img,canvas,video,svg,embed,object')].filter(n => n !== layer).map(area).filter(r => r.w > 60 && r.h > 26)
    for (const n of document.querySelectorAll('div,section,a,header')) if (/url\(/.test(getComputedStyle(n).backgroundImage) && !n.innerText.trim()) { const r = area(n); if (r.w > 90 && r.h > 40) list.push(r) }
    const own = list.filter((r, i) => !list.some((o, k) => k !== i && o.x <= r.x + 1 && o.y <= r.y + 1 && o.x + o.w >= r.x + r.w - 1 && o.y + o.h >= r.y + r.h - 1 && (o.w * o.h > r.w * r.h || k < i)))
    return JSON.stringify({ list: own.sort((a, b) => b.w * b.h - a.w * a.h).slice(0, 12), w: innerWidth, h: innerHeight })
  }
  function clear() { layer?.remove(); layer = null; return true }
  function paint(list) {
    if (!layer) { layer = document.createElement('div'); layer.style.cssText = 'all:initial;position:absolute;left:0;top:0;width:0;height:0;z-index:2147483646;pointer-events:none'; document.documentElement.append(layer) }
    const o = layer.getBoundingClientRect()
    for (const { x, y, w, h, text, dark } of list) {
      const d = document.createElement('div'); d.textContent = text
      d.style.cssText = `all:initial;position:absolute;left:${x - o.left - 2}px;top:${y - o.top - 2}px;width:${w + 4}px;min-height:${h + 4}px;box-sizing:border-box;padding:1px 3px;border-radius:3px;overflow-wrap:anywhere;font:600 14px/1.18 system-ui,sans-serif;display:flex;align-items:center;` + (dark ? 'background:rgb(18 24 36/.94);color:#fff' : 'background:rgb(255 255 255/.95);color:#10203a')
      layer.append(d); let s = Math.min(40, Math.max(11, h * .8)); d.style.fontSize = s + 'px'
      while (s > 9 && d.scrollHeight > h + 8) d.style.fontSize = (s -= 1) + 'px'
    }
    return true
  }
  return { start, take, put, stop, sample, subtitles, pictures, paint, clear, tracks: () => tracks().length }
})()
