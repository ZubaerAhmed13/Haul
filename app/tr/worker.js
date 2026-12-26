// The translator. It runs on this device: text goes in, text comes out, and nothing is sent anywhere.
importScripts('/tr/fxtranslate.js', '/tr/guess.js')
const Fx = globalThis.FxTranslate
let token = '', list = null, started = null
const engines = new Map()
const get = async (path, wait) => {
  for (;;) {
    const r = await fetch('/api/tr/' + path, { headers: { 'X-Token': token } })
    if (r.status === 202) { const s = await r.json(); wait?.(s.done, s.total); await new Promise(f => setTimeout(f, 400)); continue }
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'The translator could not be loaded.')
    return r
  }
}
const ready = () => started ||= Fx.ready('/tr/fxtranslate.wasm')
async function know() {
  await ready()
  list ||= (await (await get('records')).json()).list
}
const pair = (from, to) => list.find(m => m.from === from && m.to === to)
async function leg(m, say) {
  const name = m.from + '>' + m.to
  if (engines.has(name)) { const e = engines.get(name); engines.delete(name); engines.set(name, e); return e }
  const files = []
  for (const at of m.files) files.push(new Uint8Array(await (await get('file?at=' + encodeURIComponent(at), at === m.files[0] ? say : null)).arrayBuffer()))
  while (engines.size >= 2) { const [old, e] = engines.entries().next().value; engines.delete(old); e.free() }
  // model, one vocabulary or two of them, and the list of likely words
  const e = new Fx.Translator(files[0], files[1], files.at(-2), files.at(-1))
  engines.set(name, e); return e
}
/** Straight from one language to the other, or by way of English. */
async function road(from, to, say) {
  await know()
  const one = pair(from, to), a = pair(from, 'en'), b = pair('en', to)
  if (one) return [await leg(one, say)]
  if (!a || !b) throw new Error('There is no translation between these languages yet.')
  return [await leg(a, say), await leg(b, say)]
}
const memory = new Map()
function say_(legs, text, name) {
  const k = name + text; if (memory.has(k)) return memory.get(k)
  const lead = /^\s*/.exec(text)[0], tail = /\s*$/.exec(text)[0], core = text.trim()
  if (!/\p{L}/u.test(core)) return text
  let out = core; for (const e of legs) out = e.translate_long(out)
  out = lead + out.trim() + tail
  if (memory.size > 4000) memory.clear()
  memory.set(k, out); return out
}
/** A sentence with links or bold words is translated as a whole, then cut again where these words are. */
function cutUp(whole, parts, legs, name) {
  const each = parts.map(p => say_(legs, p, name)), low = whole.toLowerCase(), at = []; let from = 0
  for (let i = 1; i < parts.length; i += 2) {  // the odd ones are the marked words
    const w = each[i].trim().toLowerCase().replace(/[.,;:!?]+$/, ''); const p = w ? low.indexOf(w, from) : -1
    if (p < 0) return each
    at.push([p, p + w.length]); from = p + w.length
  }
  const out = []; let last = 0
  for (const [a, b] of at) { out.push(whole.slice(last, a), whole.slice(a, b)); last = b }
  out.push(whole.slice(last)); return out.slice(0, parts.length)
}
const ISO = { deu: 'de', eng: 'en', fra: 'fr', spa: 'es', ita: 'it', por: 'pt', nld: 'nl', pol: 'pl', tur: 'tr', arb: 'ar', hin: 'hi', ben: 'bn', urd: 'ur', rus: 'ru', ukr: 'uk', jpn: 'ja', kor: 'ko', cmn: 'zh', ind: 'id', zlm: 'ms', ron: 'ro', ces: 'cs', swe: 'sv', hun: 'hu', ell: 'el', bul: 'bg', srp: 'sr', hrv: 'hr', bos: 'bs', pes: 'fa', vie: 'vi', tha: 'th', tam: 'ta', tel: 'te', kan: 'kn', mal: 'ml', guj: 'gu', mar: 'mr', bel: 'be', cat: 'ca', fin: 'fi', dan: 'da', nob: 'nb', azj: 'az', heb: 'he', slk: 'sk', slv: 'sl', lit: 'lt', lvs: 'lv', ekk: 'et' }
/** Which language is this? The page's own claim counts, unless the text clearly says otherwise. */
function guess(text, claim) {
  claim = String(claim || '').toLowerCase().split(/[-_]/)[0]
  const t = text.slice(0, 4000), n = r => (t.match(r) || []).length, letters = n(/\p{L}/gu)
  if (letters < 25) return claim || ''
  for (const [r, l] of [[/[\u3040-\u30ff]/g, 'ja'], [/[\uac00-\ud7af]/g, 'ko'], [/\p{Script=Thai}/gu, 'th'], [/\p{Script=Bengali}/gu, 'bn'], [/\p{Script=Tamil}/gu, 'ta'], [/\p{Script=Greek}/gu, 'el'], [/\p{Script=Hebrew}/gu, 'he']]) if (n(r) > letters * .12) return l
  if (n(/\p{Script=Han}/gu) > letters * .3) return 'zh'
  const all = HaulGuess(t, { minLength: 20 }).filter(x => ISO[x[0]]).slice(0, 5), best = all[0]
  if (!best) return claim
  if (claim && all.some(x => ISO[x[0]] === claim && x[1] > .9)) return claim
  return ISO[best[0]]
}
const jobs = {
  async start(m) { token = m.token; return {} },
  async languages() { await know(); const from = new Set(list.filter(m => m.to === 'en').map(m => m.from)), to = new Set(list.filter(m => m.from === 'en').map(m => m.to)); return { from: ['en', ...from], to: ['en', ...to] } },
  async guess(m) { return { language: guess(m.text, m.claim) } },
  async load(m, say) { await road(m.from, m.to, say); return {} },
  async translate(m, say) {
    const legs = await road(m.from, m.to, say), name = m.from + m.to + '\n'
    return { out: m.items.map(({ id, parts }) => ({ id, parts: parts.length === 1 ? [say_(legs, parts[0], name)] : cutUp(say_(legs, parts.join(''), name), parts, legs, name) })) }
  },
}
let line = Promise.resolve()
onmessage = ({ data: m }) => {
  const say = (done, total) => postMessage({ id: m.id, done, total })
  line = line.then(async () => { try { postMessage({ id: m.id, ok: await jobs[m.do](m, say) }) } catch (e) { postMessage({ id: m.id, error: String(e?.message || e) }) } })
}
