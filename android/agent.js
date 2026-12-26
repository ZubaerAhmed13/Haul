// In every page and embedded player of Haul's browser on Android. It waits until Haul asks: which video is this,
// which text is here, what is in this file that the page made? It never tells anything to the page.
(() => {
  'use strict'
  const door = window['@NAME@']
  try { delete window['@NAME@'] } catch {}
  if (!door) return
  const parse = JSON.parse, write = JSON.stringify, tell = door.postMessage.bind(door), load = window.fetch?.bind(window)
  const watch = () => { /*WATCH*/ }
  const words = () => { /*PAGE*/ return globalThis.__haulTr }
  const CALLS = new Set(['start', 'stop', 'take', 'put', 'sample', 'subtitles', 'clear'])
  const names = new Map()  // the name that the page gives to a file it made
  document.addEventListener('click', e => { const a = e.composedPath?.().find(n => n.tagName === 'A' && n.download && /^blob:/.test(n.href)); if (a && names.size < 50) names.set(a.href, String(a.download).slice(0, 150)) }, true)
  async function file(url) {
    const b = await (await load(url)).blob(); if (b.size > 40e6) return { big: true }
    const r = new FileReader(); await new Promise((f, no) => { r.onload = f; r.onerror = no; r.readAsDataURL(b) }); return { data: r.result, name: names.get(url) || '' }
  }
  door.onmessage = async e => {
    let m, out = null; try { m = parse(e.data) } catch { return }
    try { out = m.do === 'look' ? write(watch().look()) : m.do === 'file' ? write(await file(m.url)) : m.do === 'words' && CALLS.has(m.call) ? words()[m.call](...m.args) : null } catch {}
    tell(write({ id: m.id, out: out ?? null }))
  }
  tell(write({ hello: true }))
})()
