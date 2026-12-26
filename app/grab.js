// Runs inside pages: in Haul's browser window, and in Safari with the extension. Also in embedded players.
// It only watches which media addresses the page loads and reports them.
(() => {
  'use strict'
  if (window.__haul) return
  Object.defineProperty(window, '__haul', { value: true })
  const port = window.webkit?.messageHandlers?.found, seen = new Set(), sent = []
  const tell = m => document.dispatchEvent(new CustomEvent('haul-media', { detail: JSON.stringify(m) }))
  // In Safari the extension starts listening a little later and then asks for what it missed.
  const post = port ? port.postMessage.bind(port) : m => { sent.push(m); tell(m) }
  if (!port) document.addEventListener('haul-hello', () => sent.forEach(tell))
  if (port) port.postMessage({ hello: true })  // tells the program that this frame exists
  const NAME = /\.(m3u8|mpd|mp4|webm|m4v|mov|mp3|m4a)(?:$|[?#])/i
  const TYPE = /mpegurl|dash\+xml|^(?:video|audio)\/(?!mp2t|iso\.segment)/i
  const PIECE = /(?:^|[\/_.-])(?:seg|segment|chunk|frag|init)[\w-]*\.(?:mp4|m4a|webm)(?:$|[?#])|\.(?:ts|m4s|cmf[va]|aac|vtt)(?:$|[?#])/i

  function report(address, type, why) {
    let url
    try { url = new URL(address, document.baseURI) } catch { return }
    if (!/^https?:$/.test(url.protocol) || url.href.length > 6000) return
    const named = NAME.exec(url.pathname)
    if (PIECE.test(url.pathname) || !(named || TYPE.test(type || '') || why === 'player')) return
    const key = url.origin + url.pathname
    if (seen.has(key) || seen.size > 300) return
    seen.add(key)
    const kind = /mpegurl/i.test(type) || /m3u8/i.test(named?.[1]) ? 'm3u8' : /dash/i.test(type) || /mpd/i.test(named?.[1]) ? 'mpd' : (named?.[1] || 'video').toLowerCase()
    post({ url: url.href, kind, ref: location.href, title: document.title, agent: navigator.userAgent, top: window === window.top })
  }

  const fetch0 = window.fetch
  if (fetch0) window.fetch = function (...args) {
    const answer = Reflect.apply(fetch0, this, args)
    answer.then(r => report(r.url, r.headers.get('content-type'), 'fetch'), () => {})
    return answer
  }
  const send0 = XMLHttpRequest.prototype.send
  XMLHttpRequest.prototype.send = function (...args) {
    this.addEventListener('readystatechange', function look() {
      if (this.readyState < 2) return
      this.removeEventListener('readystatechange', look)
      if (this.status) report(this.responseURL, this.getResponseHeader('content-type'), 'xhr')
    })
    return Reflect.apply(send0, this, args)
  }
  const player = e => { if (e.target instanceof HTMLMediaElement && e.target.currentSrc) report(e.target.currentSrc, '', 'player') }
  for (const name of ['loadstart', 'loadedmetadata', 'playing']) document.addEventListener(name, player, true)
  try { new PerformanceObserver(list => list.getEntries().forEach(e => report(e.name, '', 'load'))).observe({ type: 'resource', buffered: true }) } catch {}
})()
