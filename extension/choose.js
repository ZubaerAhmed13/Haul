// From everything a page has loaded: which file is the video you are watching? Leaves out adverts, copies and pieces.
// Used by the browser extension and by Haul's own browser, so both decide the same way.
globalThis.HaulChoose = (() => {
  'use strict'
  const PIECE = /(^|[/_.-])(seg|segment|chunk|frag|init|part)[\w-]*\.(mp4|m4a|webm)$|\.(ts|m4s|cmf[va]|aac|vtt|srt|key)$/i
  const AD_HOST = /(^|\.)(doubleclick\.net|googlesyndication\.com|2mdn\.net|imasdk\.googleapis\.com|adnxs\.com|adsrvr\.org|innovid\.com|spotxchange\.com|springserve\.com|serving-sys\.com|teads\.tv|smartadserver\.com|exoclick\.com|exosrv\.com|exdynsrv\.com|magsrv\.com|realsrv\.com|trafficjunky\.(net|com)|tsyndicate\.com|trafficstars\.com|juicyads\.com|adsterra\.com|popads\.net|propellerads\.com|adtng\.com|contentabc\.com|clickadu\.com|hilltopads\.(net|com)|bidgear\.com|a-ads\.com|adspyglass\.com|plugrush\.com|ero-advertising\.com|twinrdsrv\.com|strpst\.com|stripchat\.com|doppiocdn\.(com|net|org|live)|saawsedge\.com|chaturbate\.com)$/i
  const AD_PATH = /(^|[/_.-])(vast|vpaid|preroll|pre-roll|midroll|postroll|advert|adverts|ads|adserver|banner|sponsor)([/_.-]|$)/i
  const SHORT = /\/(shorts?|reels?|clips?|gifs?|stories|status|story)(\/|$)/i
  const cut = u => String(u).split(/[?#]/)[0]
  const place = u => { try { const x = new URL(u); return x.origin + x.pathname } catch { return cut(u) } }
  const hostOf = u => { try { return new URL(u).hostname } catch { return '' } }
  const siteOf = u => hostOf(u).split('.').slice(-2).join('.')
  const nameOf = u => { try { return decodeURIComponent(new URL(u).pathname.split('/').pop() || '') } catch { return '' } }
  const list = k => k === 'm3u8' || k === 'mpd'
  function advert(x, page) {
    const h = hostOf(x.url)
    if (siteOf(x.url) === siteOf(page) || AD_HOST.test(hostOf(page))) return false  // a site's own video, on a site about anything
    let path = ''; try { path = new URL(x.url).pathname } catch {}
    return AD_HOST.test(h) || AD_PATH.test(path) || AD_HOST.test(hostOf(x.ref || ''))
  }
  /** The same thing twice: same address, same size to the byte, or the same name with the same length. */
  const twin = (a, b) => place(a.url) === place(b.url) || a.size > 0 && a.size === b.size && !list(a.kind) && !list(b.kind) || a.length > 0 && Math.abs(a.length - (b.length || 0)) < .6 && nameOf(a.url) === nameOf(b.url) || list(a.kind) && list(b.kind) && a.length > 0 && Math.abs(a.length - (b.length || 0)) < .35
  const RANK = { m3u8: 3, mpd: 3, embed: 2, file: 1 }
  const score = x => (RANK[x.kind] || 1) + (x.master ? 1 : 0) - (x.sound ? 2 : 0)

  function clean(items, page) {
    const inside = new Set(items.flatMap(x => x.parts || []).map(place)), out = []
    for (const x of items) {
      let path = x.url; try { path = new URL(x.url).pathname } catch {}
      if (x.piece || PIECE.test(path) || inside.has(place(x.url)) || advert(x, page)) continue
      const old = out.findIndex(y => twin(x, y))
      if (old < 0) out.push(x)
      else if (score(x) > score(out[old]) || score(x) === score(out[old]) && place(x.url) === place(out[old].url)) out[old] = { ...out[old], ...x, size: Math.max(x.size || 0, out[old].size || 0) }
    }
    return out
  }

  /** items: {url, kind, ref, size, sound, length, parts, master, locked}. media: from HaulWatch. Gives {main, others, advert}. */
  function pick(items, media, page) {
    const good = clean(items, page), want = media?.duration || 0, near = Math.max(3, want * .02)
    const fits = x => want > 0 && x.length > 0 && Math.abs(x.length - want) <= near
    const big = (a, b) => score(b) - score(a) || (b.length || 0) - (a.length || 0) || (b.size || 0) - (a.size || 0) || (b.at || 0) - (a.at || 0)
    let main = null, before = false, short = null
    if (media?.src) {
      const all = [...items, ...good], same = all.find(x => place(x.url) === place(media.src))
      main = { kind: /\.m3u8$/i.test(cut(media.src)) ? 'm3u8' : /\.mpd$/i.test(cut(media.src)) ? 'mpd' : 'file', size: 0, sound: !!media.sound, ...same, url: media.src, ref: media.frame || same?.ref || page }
      // An advert runs in the player before the film. Then the film is what you want.
      if (want > 0 && want <= 65 && !SHORT.test(cut(page)) || advert(main, page)) {
        const film = good.filter(x => place(x.url) !== place(main.url) && !x.sound && (x.length >= Math.max(120, want * 3) || !list(x.kind) && x.size >= 2e7 && x.size > (main.size || 1e6) * 6)).sort(big)[0]
        if (film) { short = { ...main, expect: want }; main = film; before = true }
      }
    } else if (media) {
      const lists = good.filter(x => !x.sound || media.sound)
      main = lists.filter(fits).sort(big)[0] || lists.filter(x => list(x.kind) && (!want || !x.length || media.live && x.live)).sort(big)[0] || (want ? null : lists.sort(big)[0]) || lists.filter(x => x.length > want * 1.5 && want <= 65).sort(big)[0]
        || lists.filter(x => x.kind === 'embed' || !list(x.kind) && x.size > 3e6).sort(big)[0] || null
      before = !!main && want > 0 && want <= 65 && main.length > want * 3
    } else main = [...good].sort((a, b) => (b.length > 65) - (a.length > 65) || big(a, b))[0] || null
    if (main && !before) main = { ...main, expect: want || main.length || 0 }
    if (main && before) main = { ...main, expect: main.length || 0 }
    const others = main ? good.filter(x => !twin(x, main) && !(x.length > 0 && x.length <= 65 && (main.expect || 0) > 180) && !(x.size > 0 && x.size < 1.5e6 && !list(x.kind))).sort(big).slice(0, 8) : []
    if (short) others.unshift(short)
    return { main, others, advert: before }
  }

  /** Read a playlist: how long, which parts belong to it, is it locked? */
  const LOCKED = /METHOD=SAMPLE-AES|KEYFORMAT="(com\.apple\.streamingkeydelivery|com\.microsoft\.playready|urn:uuid:edef8ba9)|skd:\/\//i
  async function study(x, read) {
    if (!list(x.kind)) return x
    const t = await read(x.url)
    if (x.kind === 'mpd') {
      const d = /mediaPresentationDuration="P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?/.exec(t)
      return { ...x, master: true, live: /type="dynamic"/.test(t), locked: /<(\w+:)?ContentProtection[^>]+(edef8ba9|9a04f079|94ce86fb)/i.test(t), length: d ? (+d[1] || 0) * 86400 + (+d[2] || 0) * 3600 + (+d[3] || 0) * 60 + (+d[4] || 0) : 0, res: Math.max(0, ...[...t.matchAll(/\bheight="(\d+)"/g)].map(m => +m[1])) }
    }
    const total = s => [...s.matchAll(/#EXTINF:([\d.]+)/g)].reduce((a, m) => a + +m[1], 0), full = u => { try { return new URL(u, x.url).href } catch { return '' } }
    if (!t.includes('#EXT-X-STREAM-INF')) return { ...x, locked: LOCKED.test(t), live: !!t && !/#EXT-X-ENDLIST/.test(t), length: /#EXT-X-ENDLIST/.test(t) ? total(t) : 0 }
    const parts = t.split('\n').map(s => s.trim()).filter(s => s && !s.startsWith('#')).map(full), more = [...t.matchAll(/URI="([^"]+)"/g)].map(m => full(m[1])), first = parts[0] ? await read(parts[0]) : ''
    return { ...x, master: true, parts: [...parts, ...more], locked: LOCKED.test(t) || LOCKED.test(first), live: !!first && !/#EXT-X-ENDLIST/.test(first), length: /#EXT-X-ENDLIST/.test(first) ? total(first) : 0, res: Math.max(0, ...[...t.matchAll(/RESOLUTION=\d+x(\d+)/g)].map(m => +m[1])) }
  }

  /** "START (3) Film name | Site.com" becomes "Film name". */
  function title(text, page = '') {
    let t = String(text || '').replace(/^\(\d+\+?\)\s*/, '').replace(/^[▶►⏵●\s]+/u, '').replace(/\s+/g, ' ').trim()
    const site = siteOf(page).split('.')[0].toLowerCase(), flat = s => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
    const m = /^(.*\S)\s+[|–—·•-]\s+([^|–—·•]{2,40})$/u.exec(t)
    if (m && site.length > 2 && (flat(m[2]).includes(flat(site)) || flat(site).includes(flat(m[2])) && flat(m[2]).length > 3) && m[1].length > 2) t = m[1]
    return t.slice(0, 150) || 'Video'
  }
  return { pick, clean, study, title, advert, twin, place, nameOf, hostOf, list, PIECE }
})()
