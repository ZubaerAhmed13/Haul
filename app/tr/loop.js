// Leads a translation: takes text from the page, gives it to the translator, puts the answer back. Shared by Mac, Windows and Android.
globalThis.HaulTranslate = (() => {
  'use strict'
  const OCR = { de: 'deu', en: 'eng', fr: 'fra', es: 'spa', it: 'ita', pt: 'por', nl: 'nld', pl: 'pol', tr: 'tur', ar: 'ara', hi: 'hin', bn: 'ben', ur: 'urd', ru: 'rus', uk: 'ukr', ja: 'jpn', ko: 'kor', zh: 'chi_sim', 'zh-Hans': 'chi_sim', 'zh-Hant': 'chi_tra', id: 'ind', ro: 'ron', cs: 'ces', sv: 'swe' }
  const name = c => { try { return new Intl.DisplayNames(['en'], { type: 'language' }).of(c) } catch { return c } }
  let worker = null, waiting = new Map(), count = 0, token = ''
  function engine(m, say) {
    if (!worker) {
      worker = new Worker('/tr/worker.js')
      worker.onmessage = ({ data: d }) => { const w = waiting.get(d.id); if (!w) return; if ('done' in d) return w.say?.(d.done, d.total); waiting.delete(d.id); d.error ? w.no(new Error(d.error)) : w.yes(d.ok) }
      worker.onerror = e => { for (const w of waiting.values()) w.no(new Error('The translator stopped: ' + (e.message || 'not enough memory'))); waiting.clear(); worker?.terminate(); worker = null }
      worker.postMessage({ id: 0, do: 'start', token })
    }
    return new Promise((yes, no) => { const id = ++count; waiting.set(id, { yes, no, say }); worker.postMessage({ id, ...m }) })
  }
  const setToken = t => token = t
  /** Frees the memory that the languages need. */
  const rest = () => { worker?.terminate(); worker = null; waiting.clear() }
  const languages = () => engine({ do: 'languages' })
  /** The reading help does not always say that it failed. */
  const within = (p, s) => Promise.race([p, wait(s * 1000).then(() => { throw new Error('Reading the text took too long.') })])
  const wait = ms => new Promise(f => setTimeout(f, ms))

  /** run(code): runs code in the page and in its frames, and gives back a list of answers. shot(): a picture of what you see. */
  class Session {
    constructor({ run, shot, code, to, from = '', tell }) { Object.assign(this, { run, shot, code, to, from, tell, on: true, busy: false, pictures: false, tracks: 0, error: '' }) }
    async ask(call) { return (await this.run(`(() => { ${this.code}\n; return __haulTr.${call} })()`)).filter(x => x != null) }
    say(state, more = {}) { this.state = state; this.tell?.({ state, from: this.from, to: this.to, tracks: this.tracks, ...more }) }
    async guess() {
      const all = (await this.ask('sample()')).map(x => { try { return JSON.parse(x) } catch { return null } }).filter(Boolean)
      const big = all.sort((a, b) => b.text.length - a.text.length)[0]
      this.tracks = all.reduce((a, x) => a + (x.tracks || 0), 0)
      return big ? (await engine({ do: 'guess', text: big.text, claim: big.claim })).language : ''
    }
    async start() {
      try {
        this.say('looking')
        if (!this.from) this.from = await this.guess()
        if (!this.on) return
        if (!this.from) return this.say('unknown')
        if (this.from === this.to) return this.say('same')
        this.say('loading')
        await engine({ do: 'load', from: this.from, to: this.to }, (done, total) => this.say('loading', { done, total }))
        if (!this.on) return
        await this.ask('start()'); this.say('on')
        this.loop()
      } catch (e) { this.error = e.message; this.on = false; this.say('error', { error: e.message }) }
    }
    async loop() {
      let quiet = 0
      while (this.on) {
        let got = 0
        try {
          const items = (await this.ask('take(2600)')).flatMap(x => { try { return JSON.parse(x).items } catch { return [] } }).filter(i => typeof i?.id === 'string' && Array.isArray(i.parts))
          got = items.length
          // Little by little, so that what you see changes soon.
          for (let i = 0; i < items.length && this.on; i += 12) {
            const { out } = await engine({ do: 'translate', from: this.from, to: this.to, items: items.slice(i, i + 12).map(x => ({ id: x.id, parts: x.parts.map(p => String(p).slice(0, 5000)) })) })
            if (this.on) await this.ask(`put(${JSON.stringify(out)})`)
          }
          if (!got) { const alive = await this.ask('start()'); if (!alive.length) throw new Error('gone') }
        } catch (e) { if (!this.on) return; if (e.message !== 'gone') console.warn('translate', e.message) }
        quiet = got ? 0 : quiet + 1
        await wait(got ? 20 : Math.min(1500, 250 + quiet * 120))
      }
    }
    async stop() { this.on = false; try { await this.ask('stop()') } catch {} this.say('off') }
    async subtitles() { const n = (await this.ask('subtitles(true)')).reduce((a, x) => a + (+x || 0), 0); return n }

    /** Reads the text in the pictures you see now and lays the translation over it. */
    async readPictures(say = () => {}) {
      if (this.busy) return 0
      this.busy = true
      let reader = null
      try {
        await this.ask('clear()')
        const spots = JSON.parse((await this.ask('pictures()'))[0] || '{"list":[]}')
        if (!spots.list.length) return 0
        say('Looking at the page')
        const image = await this.shot(); if (!image) throw new Error('This page can’t be photographed.')
        const raw = Uint8Array.from(atob(image.split(',')[1]), x => x.charCodeAt(0))
        const bitmap = await createImageBitmap(new Blob([raw])), k = bitmap.width / spots.w
        const lang = [...new Set([OCR[this.from], this.from === 'en' ? null : 'eng'].filter(Boolean))]
        if (!OCR[this.from]) throw new Error(`Haul can't read ${name(this.from)} in pictures yet.`)
        say('Loading the reading help')
        const data = []; for (const l of lang) for (;;) {
          const r = await fetch('/api/tr/read?lang=' + l, { headers: { 'X-Token': token } })
          if (r.status === 202) { await wait(400); continue }
          if (!r.ok) throw new Error((await r.json()).error)
          data.push({ code: l, data: new Uint8Array(await r.arrayBuffer()) }); break
        }
        if (!globalThis.Tesseract) await new Promise((yes, no) => { const s = document.createElement('script'); s.nonce = document.querySelector('script[nonce]')?.nonce || ''; s.src = '/tr/tesseract.js'; s.onload = yes; s.onerror = () => no(new Error('The reading help is missing.')); document.head.append(s) })
        reader = await within(Tesseract.createWorker(data, 1, { errorHandler: e => console.warn('reading', String(e).slice(0, 200)), workerPath: '/tr/tesseract-worker.js', corePath: '/tr/tesseract-core.js', workerBlobURL: false, cacheMethod: 'none', gzip: true }), 60)
        await reader.setParameters({ tessedit_pageseg_mode: '11', user_defined_dpi: String(Math.round(96 * k)) })
        let found = 0, n = 0
        for (const s of spots.list) {
          say(`Reading picture ${++n} of ${spots.list.length}`)
          const up = Math.max(1, Math.min(2.5, 1100 / (s.w * k))), c = new OffscreenCanvas(Math.round(s.w * k * up), Math.round(s.h * k * up)), x = c.getContext('2d', { willReadFrequently: true })
          x.drawImage(bitmap, s.x * k, s.y * k, s.w * k, s.h * k, 0, 0, c.width, c.height)
          const { data: d } = await within(reader.recognize(await c.convertToBlob({ type: 'image/png' }), {}, { blocks: true, text: false }), 90)
          const blocks = (d.blocks || []).flatMap(b => b.paragraphs || []).map(p => ({ text: (p.lines || []).filter(l => l.confidence > 45).map(l => l.text.trim()).join(' ').trim(), b: p.bbox, sure: p.confidence })).filter(p => p.sure > 48 && (p.text.match(/\p{L}/gu) || []).length > 2)
          if (!blocks.length) continue
          const { out } = await engine({ do: 'translate', from: this.from, to: this.to, items: blocks.map((b, i) => ({ id: String(i), parts: [b.text] })) })
          const list = blocks.map((b, i) => {
            const w = b.b.x1 - b.b.x0, h = b.b.y1 - b.b.y0, px = x.getImageData(Math.max(0, b.b.x0 - 3), Math.max(0, b.b.y0 - 3), Math.max(1, Math.min(w, c.width)), 1).data; let sum = 0; for (let q = 0; q < px.length; q += 4) sum += px[q] + px[q + 1] + px[q + 2]
            return { x: s.x + b.b.x0 / k / up, y: s.y + b.b.y0 / k / up, w: w / k / up, h: h / k / up, text: out[i].parts[0], dark: sum / (px.length / 4) < 380 }
          }).filter((b, i) => b.text.toLowerCase() !== blocks[i].text.toLowerCase())
          found += list.length
          if (list.length) await this.run(`(() => { ${this.code}\n; return window === top ? __haulTr.paint(${JSON.stringify(list)}) : null })()`)
        }
        return found
      } finally { this.busy = false; reader?.terminate() }
    }
  }
  return { Session, languages, name, setToken, rest, engine, OCR }
})()
