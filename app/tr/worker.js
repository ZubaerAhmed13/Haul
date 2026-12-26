// The translator. It runs on this device: text goes in, text comes out, and nothing is sent anywhere.
importScripts('/tr/fxtranslate.js', '/tr/guess.js')
const Fx = globalThis.FxTranslate
let token = '', records = null, list = null, started = null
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
  if (!records) { records = await (await get('records')).text(); list = JSON.parse(Fx.parseRecords(records)) }
}
const key = v => String(v).split('.').map(p => parseInt(p, 10) || 0)
const newer = (a, b) => { a = key(a); b = key(b); for (let i = 0; i < Math.max(a.length, b.length); i++) if ((a[i] || 0) !== (b[i] || 0)) return (a[i] || 0) > (b[i] || 0); return false }
const pick = (type, src, trg) => list.filter(r => r.fileType === type && r.sourceLanguage === src && r.targetLanguage === trg && key(r.version)[0] === 3).reduce((a, r) => !a || newer(r.version, a.version) ? r : a, null)
async function leg(src, trg, say) {
  const name = src + '>' + trg
  if (engines.has(name)) { const e = engines.get(name); engines.delete(name); engines.set(name, e); return e }
  const need = [pick('model', src, trg), pick('vocab', src, trg) || pick('srcvocab', src, trg), pick('vocab', src, trg) ? null : pick('trgvocab', src, trg), pick('lex', src, trg)]
  if (!need[0] || !need[1]) throw new Error('There is no translation between these languages yet.')
  const files = []
  for (const r of need) files.push(r && Fx.verifyAndDecompress(new Uint8Array(await (await get('file?at=' + encodeURIComponent(r.location), r === need[0] ? say : null)).arrayBuffer()), r.decompressedHash))
  while (engines.size >= 2) { const [old, e] = engines.entries().next().value; engines.delete(old); e.free() }
  const e = new Fx.Translator(files[0], files[1], files[2] || files[1], files[3] || undefined)
  engines.set(name, e); return e
}
async function road(from, to, say) {
  await know()
  const r = JSON.parse(Fx.resolveRoute(records, from, to))
  return r.kind === 'pivot' ? [await leg(r.src, r.pivot, say), await leg(r.pivot, r.trg, say)] : [await leg(r.src, r.trg, say)]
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
  async languages() { await know(); const c = JSON.parse(Fx.catalog(records, 'en')); return { from: [...new Set(['en', ...c.bidirectional, ...c.sourceOnly])], to: [...new Set(['en', ...c.bidirectional, ...c.targetOnly])] } },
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
