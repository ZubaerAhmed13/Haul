// What is playing or shown in this page or frame right now? Used by the browser extension and by Haul's own browser.
globalThis.HaulWatch = (() => {
  'use strict'
  const web = u => { try { const x = new URL(u, document.baseURI); return /^https?:$/.test(x.protocol) && x.href.length <= 6000 ? x.href : '' } catch { return '' } }
  function inView(n) {
    const r = n.getBoundingClientRect(), w = Math.min(r.right, innerWidth) - Math.max(r.left, 0), h = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0)
    return w > 0 && h > 0 ? w * h : 0
  }
  function all(selector, root = document, out = [], deep = 0) {
    out.push(...root.querySelectorAll(selector))
    if (deep < 4) for (const n of root.querySelectorAll('*')) if (n.shadowRoot) all(selector, n.shadowRoot, out, deep + 1)
    return out
  }
  const seen = n => { try { return n.checkVisibility ? n.checkVisibility({ opacityProperty: true, visibilityProperty: true }) : getComputedStyle(n).visibility !== 'hidden' } catch { return true } }
  /** A small picture of the moment you see, if the site allows it. */
  function shot(v) {
    try {
      if (v.readyState < 2 || !v.videoWidth) return ''
      const c = document.createElement('canvas'); c.width = 320; c.height = Math.max(1, Math.round(320 * v.videoHeight / v.videoWidth))
      const x = c.getContext('2d'); x.drawImage(v, 0, 0, c.width, c.height)
      const d = x.getImageData(0, 0, c.width, c.height).data; let light = 0
      for (let i = 0; i < d.length; i += 4000) light = Math.max(light, d[i], d[i + 1], d[i + 2])
      return light > 24 ? c.toDataURL('image/jpeg', .72) : ''  // a black picture tells nothing
    } catch { return '' }
  }
  const height = t => +(/(?:^|\D)(4320|2160|1440|1080|720|576|540|480|360|240|144)(?=p|\D|$)/i.exec(t || '')?.[1] || (/\b4k\b|uhd/i.test(t || '') ? 2160 : 0))
  /** The same video in several sizes, when the player lists them itself. */
  function sizes(v) {
    const list = [...v.querySelectorAll('source[src]')].map(s => ({ src: web(s.src), res: height(s.getAttribute('size') || s.getAttribute('res') || s.getAttribute('label') || s.title || '') || height(s.src.split('?')[0].split('/').pop()), type: s.type || '' })).filter(s => s.src && !/mpegurl|dash/i.test(s.type))
    return list.length > 1 && list.every(s => s.res) && new Set(list.map(s => s.res)).size === list.length ? list.map(({ src, res }) => ({ src, res })).sort((a, b) => b.res - a.res).slice(0, 12) : []
  }
  function tell(v, pictures) {
    const r = v.getBoundingClientRect(), sound = v.tagName === 'AUDIO', len = v.duration
    return {
      sound, src: web(v.currentSrc || v.src || ''), blob: /^blob:/.test(v.currentSrc || v.src || '') || !!v.srcObject,
      duration: Number.isFinite(len) ? len : 0, live: len === Infinity, time: Number.isFinite(v.currentTime) ? v.currentTime : 0,
      w: v.videoWidth || 0, h: v.videoHeight || 0, area: sound ? 0 : Math.round(inView(v)), size: Math.round(r.width * r.height),
      playing: !v.paused && !v.ended, touched: v.currentTime > 0 || v.played?.length > 0, quiet: v.muted && v.loop && !v.controls,
      rect: [r.left, r.top, r.width, r.height].map(Math.round), poster: web(v.poster || ''), sizes: sound ? [] : sizes(v), shot: pictures && !sound ? shot(v) : '',
    }
  }
  /** The one you are watching: the large one on screen. A long one wins over an advert on top of it. */
  function best(list) {
    const on = list.filter(v => !v.sound && v.area > 0 && (v.src || v.blob || v.duration)), most = Math.max(0, ...on.map(v => v.area))
    const large = on.filter(v => v.area >= most * .45)
    const value = v => (v.playing ? 4 : 0) + (v.touched ? 2 : 0) - (v.quiet ? 5 : 0) + (v.duration > 90 || v.live ? 3 : 0) + v.area / (most || 1)
    return large.sort((a, b) => value(b) - value(a))[0] || list.filter(v => v.sound && (v.playing || v.touched)).sort((a, b) => b.playing - a.playing || b.duration - a.duration)[0] || null
  }
  function photo() {
    const list = all('img').filter(n => n.naturalWidth >= 400 && n.naturalHeight >= 300 && inView(n) > innerWidth * innerHeight * .16 && seen(n)).sort((a, b) => inView(b) - inView(a)), n = list[0]
    return n && web(n.currentSrc || n.src) ? { src: web(n.currentSrc || n.src), w: n.naturalWidth, h: n.naturalHeight, area: Math.round(inView(n)) } : null
  }
  const meta = n => web(document.querySelector(`meta[property="${n}"],meta[name="${n}"]`)?.content || '')
  const elements = () => all('video,audio').filter(v => v.tagName === 'AUDIO' || seen(v))
  function look(pictures = true) {
    const nodes = elements(), quick = nodes.map(v => tell(v, false)), one = best(quick), at = quick.indexOf(one)
    return { view: [innerWidth, innerHeight], frame: location.href, top: window === window.top, title: document.title, type: document.contentType || '', media: one ? tell(nodes[at], pictures) : null,
      large: quick.filter(v => !v.sound && v.area > 20000).length, photo: photo(), image: meta('og:image') || meta('twitter:image') }
  }
  /** From all frames of a page: the frame with the video you are watching. */
  function join(frames) {
    frames = frames.filter(f => f && typeof f === 'object'); const top = frames.find(f => f.top) || frames[0] || {}
    const value = f => (f.media.playing ? 4 : 0) + (f.media.touched ? 2 : 0) - (f.media.quiet ? 5 : 0) + (f.media.duration > 90 || f.media.live ? 3 : 0) + Math.min(1, f.media.area / 400000) + (f.media.sound ? -6 : 0)
    const one = frames.filter(f => f.media).sort((a, b) => value(b) - value(a))[0]
    return { ...top, media: one ? { ...one.media, frame: one.frame, inside: !one.top } : null, image: top.image || one?.image || '' }
  }
  return { look, join, best, tell, elements, inView }
})()
