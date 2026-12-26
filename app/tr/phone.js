// On Android the browser is not a page of Haul, so this page out of sight leads the translation and talks to it through the app.
'use strict'
const app = window.HaulTr, asked = new Map(), T = globalThis.HaulTranslate
let count = 0, session = null, code = ''
T.setToken(new URLSearchParams(location.hash.slice(1)).get('key') || ''); history.replaceState(0, '', location.pathname)
window.trAnswer = (id, value) => { asked.get(id)?.(value); asked.delete(id) }
const ask = (what, arg) => new Promise(f => { const id = 'a' + ++count; asked.set(id, f); app[what](id, arg || ''); setTimeout(() => { if (asked.delete(id)) f(null) }, 12000) })
const run = async c => { const v = await ask('run', c); return v == null ? [] : [v] }
const tell = m => app.state(JSON.stringify(m))
window.trStart = async (to, from) => {
  if (session) session.on = false
  code ||= await (await fetch('/tr/page.js')).text()
  const s = session = new T.Session({ run, shot: () => ask('shot'), code, to, from, tell: m => { if (session === s) tell(m) } })
  const one = s.ask.bind(s)  // also the players and pages embedded in this one
  s.ask = async call => {
    const m = /^(\w+)\((.*)\)$/s.exec(call), all = await Promise.all([one(call), m && m[1] !== 'pictures' ? ask('frames', JSON.stringify({ call: m[1], args: JSON.parse(`[${m[2]}]`) })) : null])
    let more = []; try { more = JSON.parse(all[1] || '[]') } catch {}
    return [...all[0], ...more]
  }
  s.start()
}
window.trStop = () => { session?.stop(); session = null }
window.trGone = () => { if (session) session.on = false; session = null }
window.trPictures = async () => { try { const n = await session.readPictures(t => tell({ state: 'reading', text: t, from: session.from, to: session.to })); tell({ state: 'on', from: session.from, to: session.to, tracks: session.tracks, note: n ? 'The translation lies over the pictures.' : 'No text was found in the pictures you see.' }) } catch (e) { tell({ state: 'on', from: session?.from, to: session?.to, note: e.message }) } }
window.trSubtitles = async () => { const n = await session.subtitles(); tell({ state: 'on', from: session.from, to: session.to, tracks: session.tracks, note: n ? 'The subtitles are translated too.' : 'This video has no subtitles.' }) }
window.trLanguages = async () => { try { const l = await T.languages(); tell({ state: 'languages', ...l }) } catch (e) { tell({ state: 'error', error: e.message }) } }
app.ready()
