import './sites.js'
const { known, post, single } = globalThis.HaulSites
const PORTS = Array.from({ length: 10 }, (_, i) => 47653 + i)

/* ---------------------------------------------------------- talking to Haul */

class Off extends Error {}
let link = null

// Safari does not let extensions reach a program on this computer directly; there the part inside Haul.app passes it on.
const SAFARI = !chrome.webRequest && !!chrome.runtime.sendNativeMessage
const BROWSER = SAFARI ? 'Safari' : /Edg\//.test(navigator.userAgent) ? 'Edge' : navigator.brave ? 'Brave' : 'Chrome'
const MINE = chrome.runtime.getManifest().version

async function http(url, { method = 'GET', headers = {}, body, wait = 15000 } = {}) {
  headers = { ...headers, 'X-Haul-Extension': `${BROWSER} ${MINE}` }
  if (SAFARI) {
    const r = await chrome.runtime.sendNativeMessage('haul', { url, method, headers, body, wait })
    if (!r || r.error) throw new Error(r?.error || 'no answer')
    return { status: r.status, text: r.text }
  }
  const r = await fetch(url, { method, headers, body, credentials: 'omit', signal: AbortSignal.timeout(wait) })
  return { status: r.status, text: await r.text() }
}

async function connect() {
  const tries = PORTS.map(async port => {
    const base = `http://127.0.0.1:${port}`
    if (JSON.parse((await http(base + '/ping', { wait: 1500 })).text).app !== 'haul') throw new Error('something else')
    // Haul only answers its own extension, and gives it a key that can add downloads and nothing more.
    const token = JSON.parse((await http(base + '/pair', { method: 'POST', body: '{}', wait: 3000 })).text).token
    if (!token) throw new Error('no key')
    return { base, token }
  })
  try { link = await Promise.any(tries) } catch { link = null; throw new Off('Haul is not open') }
}

async function api(path, body) {
  for (const again of [false, true]) {
    if (!link) await connect()
    let r
    try {
      r = await http(`${link.base}/api/${path}`, { method: body ? 'POST' : 'GET', headers: { 'X-Token': link.token }, body: body && JSON.stringify(body) })
    } catch (e) {
      link = null
      if (again || body) throw new Off('Haul is not open')
      continue
    }
    if ([403, 404].includes(r.status) && !again) { link = null; continue }  // Haul was restarted and has a new key
    const answer = JSON.parse(r.text)
    if (r.status !== 200) throw new Error(answer.error || 'Haul could not do that')
    return answer
  }
}

/** Haul keeps the extension's folder up to date. Load the new version once it is there. */
async function renew(state) {
  if (SAFARI || !state.extension || state.extension === MINE) return
  const [a, b] = [state.extension, MINE].map(v => v.split('.').map(Number))
  if ((a[0] - b[0] || a[1] - b[1] || a[2] - b[2]) <= 0) return
  if ((await chrome.storage.local.get('renewed')).renewed === state.extension) return  // this copy lives elsewhere
  await chrome.storage.local.set({ renewed: state.extension })
  chrome.runtime.reload()
}

/* ------------------------------------------------- what the open tabs load */

const NAME = /\.(m3u8|mpd|mp4|webm|m4v|mov|mkv|mp3|m4a)$/i
const TYPE = /mpegurl|dash\+xml|^(video|audio)\/(?!mp2t|iso\.segment)/i
const PIECE = /(^|[/_.-])(seg|segment|chunk|frag|init)[\w-]*\.(mp4|m4a|webm)$|\.(ts|m4s|cmf[va]|aac|vtt)$/i
const EMBED = /^https:\/\/((www\.)?youtube(-nocookie)?\.com\/embed\/[\w-]{6,}|player\.vimeo\.com\/video\/\d+|(www|geo)\.dailymotion\.com\/(embed|player))/i
const key = id => 'tab' + id
let queue = Promise.resolve()
const change = f => (queue = queue.then(f, f))
const listOf = async id => (await chrome.storage.session.get(key(id)))[key(id)] || []

function remember(id, item) {
  change(async () => {
    const list = await listOf(id), same = u => u.split('?')[0]
    const old = list.find(x => same(x.url) === same(item.url))
    if (old) Object.assign(old, { url: item.url, size: Math.max(old.size || 0, item.size || 0) })
    else list.push(item)
    await chrome.storage.session.set({ [key(id)]: list.slice(-40) })
    badge(id, list.length)
  })
}
const forget = (id, keepAfter = Infinity) => change(async () => {
  const list = (await listOf(id)).filter(x => x.at > keepAfter)
  await chrome.storage.session.set({ [key(id)]: list }); badge(id, list.length)
})
function badge(id, n) {
  chrome.action.setBadgeBackgroundColor({ tabId: id, color: '#c92a57' }).catch(() => {})
  chrome.action.setBadgeText({ tabId: id, text: n ? String(n) : '' }).catch(() => {})
}

if (chrome.webRequest) {
  const referers = new Map(), types = ['xmlhttprequest', 'media', 'other', 'object']
  chrome.webRequest.onSendHeaders.addListener(d => {
    const ref = d.requestHeaders?.find(h => h.name.toLowerCase() === 'referer')?.value
    if (ref) { referers.set(d.requestId, ref); if (referers.size > 500) referers.delete(referers.keys().next().value) }
  }, { urls: ['http://*/*', 'https://*/*'], types }, ['requestHeaders', 'extraHeaders'])
  chrome.webRequest.onHeadersReceived.addListener(d => {
    const ref = referers.get(d.requestId); referers.delete(d.requestId)
    if (d.tabId < 0 || d.statusCode >= 300 || known(d.initiator || d.url)) return
    const head = n => d.responseHeaders?.find(h => h.name.toLowerCase() === n)?.value || ''
    let path; try { path = new URL(d.url).pathname } catch { return }
    const type = head('content-type'), ext = NAME.exec(path)?.[1]?.toLowerCase()
    if (PIECE.test(path) || !(ext || TYPE.test(type)) || /^(text\/html|image\/)/i.test(type)) return
    const kind = /mpegurl/i.test(type) || ext === 'm3u8' ? 'm3u8' : /dash/i.test(type) || ext === 'mpd' ? 'mpd' : 'file'
    const size = +(/\/(\d+)$/.exec(head('content-range'))?.[1] || head('content-length') || 0)
    if (kind === 'file' && size && size < 150_000) return  // sounds and previews
    remember(d.tabId, { url: d.url, kind, ref, size, sound: /^audio/i.test(type) || /^(mp3|m4a)$/.test(ext || ''), at: Date.now() })
  }, { urls: ['http://*/*', 'https://*/*'], types }, ['responseHeaders'])
  chrome.webRequest.onBeforeRequest.addListener(d => {
    if (d.type === 'main_frame') forget(d.tabId)
    else if (EMBED.test(d.url)) remember(d.tabId, { url: d.url.split('?')[0], kind: 'embed', at: Date.now() })
  }, { urls: ['http://*/*', 'https://*/*'], types: ['main_frame', 'sub_frame'] })
}
if (!chrome.webRequest) {
  chrome.tabs.onUpdated.addListener((id, info) => { if (info.status === 'loading') forget(id) })
  const watcher = { id: 'watch', js: ['grab.js'], matches: ['http://*/*', 'https://*/*'], world: 'MAIN', runAt: 'document_start', allFrames: true }
  chrome.scripting.getRegisteredContentScripts({ ids: ['watch'] }).then(x => x.length || chrome.scripting.registerContentScripts([watcher])).catch(e => console.warn(e))
}
/** Safari only: a page reports what it loaded. It could report anything, so this is only ever a suggestion. */
function reported(tab, m) {
  if (chrome.webRequest || !/^https?:/.test(m?.url || '') || m.url.length > 6000 || known(tab.url)) return
  const kind = ['m3u8', 'mpd'].includes(m.kind) ? m.kind : 'file'
  remember(tab.id, { url: m.url, kind, ref: /^https?:/.test(m.ref || '') ? m.ref : tab.url, size: 0, sound: ['mp3', 'm4a'].includes(m.kind), at: Date.now() })
}
chrome.tabs.onUpdated.addListener((id, info) => { if (info.url && !info.status) forget(id, Date.now() - 3000) })  // pages that change without loading
chrome.tabs.onRemoved.addListener(id => change(() => chrome.storage.session.remove(key(id))))

/* ------------------------------------------------- choosing the right video */

async function readText(url) {
  try {
    const r = await fetch(url, { credentials: 'include', signal: AbortSignal.timeout(4000) })
    return r.ok ? (await r.text()).slice(0, 2_000_000) : ''
  } catch { return '' }
}
const total = text => [...text.matchAll(/#EXTINF:([\d.]+)/g)].reduce((a, m) => a + +m[1], 0)
const LOCKED = /METHOD=SAMPLE-AES|KEYFORMAT="(com\.apple\.streamingkeydelivery|com\.microsoft\.playready|urn:uuid:edef8ba9)|skd:\/\//i

/** Look into playlists: which one is the whole film, how long it is, and is it copy-protected? */
async function study(list) {
  const items = await Promise.all(list.map(async x => {
    if (x.kind === 'mpd') {
      const t = await readText(x.url), d = /mediaPresentationDuration="PT(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?/.exec(t)
      return { ...x, rank: 3, locked: /<(\w+:)?ContentProtection[^>]+(edef8ba9|9a04f079|94ce86fb)/i.test(t), length: d ? (+d[1] || 0) * 3600 + (+d[2] || 0) * 60 + (+d[3] || 0) : 0 }
    }
    if (x.kind !== 'm3u8') return { ...x, rank: x.kind === 'embed' ? 2 : x.sound ? 0 : 1 }
    const t = await readText(x.url)
    if (!t.includes('#EXT-X-STREAM-INF')) return { ...x, rank: 2, locked: LOCKED.test(t), length: total(t) }
    const parts = t.split('\n').map(s => s.trim()).filter(s => s && !s.startsWith('#')).map(s => { try { return new URL(s, x.url).href } catch { return '' } })
    const sounds = [...t.matchAll(/URI="([^"]+)"/g)].map(m => { try { return new URL(m[1], x.url).href } catch { return '' } })
    const first = parts[0] ? await readText(parts[0]) : ''
    return { ...x, rank: 3, parts: [...parts, ...sounds].map(u => u.split('?')[0]), locked: LOCKED.test(t) || LOCKED.test(first), length: total(first) }
  }))
  const inside = new Set(items.flatMap(x => x.parts || []))
  return items.filter(x => !inside.has(x.url.split('?')[0]))
}

function order(items, video) {
  const fits = x => video?.duration > 0 && x.length > 0 && Math.abs(x.length - video.duration) < 3
  const plays = x => video?.src && x.url.split('?')[0] === video.src.split('?')[0]
  return [...items].sort((a, b) => plays(b) - plays(a) || fits(b) - fits(a) || b.rank - a.rank || (b.length || 0) - (a.length || 0) || (b.size || 0) - (a.size || 0))
}

/** Decide what "this video" means. Returns {pick, others} or {note}. */
async function decide(tab, video) {
  const title = clean(tab.title), page = video?.link || tab.url
  const asPage = url => ({ url, title, what: 'post' })
  if (single(page)) return { pick: asPage(page), others: [] }
  if (video?.frame && single(video.frame)) return { pick: { url: video.frame, ref: tab.url, title, what: 'video' }, others: [] }
  if (known(tab.url)) return { note: 'many', url: tab.url }
  const items = order(await study(await listOf(tab.id)), video)
  const agent = navigator.userAgent
  const make = x => ({ url: x.url, ref: x.ref || tab.url, title, agent, what: x.sound ? 'sound' : 'video', kind: x.kind, size: x.size, length: x.length, locked: x.locked })
  const all = items.map(make)
  if (video?.src && !all.some(x => x.url.split('?')[0] === video.src.split('?')[0]) && !all.some(x => x.kind === 'm3u8' || x.kind === 'mpd')) {
    all.unshift({ url: video.src, ref: video.frame || tab.url, title, agent, what: 'video', kind: 'file' })
  }
  const open = all.filter(x => !x.locked)
  if (all.length && !open.length) return { note: 'locked' }
  if (all[0]?.locked && video?.duration > 0) return { note: 'locked', others: open }
  return { pick: open[0] || { ...asPage(tab.url), what: 'page' }, others: open.slice(1) }
}
const clean = t => (t || '').replace(/^\(\d+\)\s*/, '').trim().slice(0, 150) || 'Video'

/** Ask every frame of the tab which video is on screen. */
async function onScreen(tabId) {
  try {
    const all = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: () => globalThis.haulVideo?.() })
    const best = all.map(x => x.result).filter(Boolean).sort((a, b) => b.playing - a.playing || b.area - a.area)[0] || null
    // In a feed only a video that is playing says clearly which post is meant.
    return best && !best.playing ? { ...best, link: null } : best
  } catch { return null }
}

/* ------------------------------------------------------------- downloading */

async function quality() {
  const saved = (await chrome.storage.local.get('quality')).quality
  return saved || 'haul'
}
/* The sign-in of this browser, only for sites where you agreed to it. */
const siteOf = url => { try { const name = new URL(url).hostname, h = name.split('.'); if (/^[\d.]+$/.test(name)) return name; return h.slice(/^(co|com|org|net|gov|ac)$/.test(h.at(-2)) && h.at(-1).length === 2 ? -3 : -2).join('.') } catch { return '' } }
async function cookiesFor(url) {
  const site = siteOf(url), all = await chrome.cookies.getAll({ domain: site })
  return all.slice(0, 200).map(c => ({ domain: c.domain, path: c.path, secure: c.secure, httpOnly: c.httpOnly, until: c.expirationDate || 0, name: c.name, value: c.value }))
}
const agreed = async site => ((await chrome.storage.local.get('signins')).signins || []).includes(site)
async function useSignIn(id) {
  const job = (await api('state')).jobs.find(j => j.id === id)
  if (!job) throw new Error('That download is no longer in Haul.')
  const site = siteOf(job.url), cookies = await cookiesFor(job.url)
  if (!cookies.length) throw new Error(`You are not signed in to ${site} in this browser. Sign in there, then try again.`)
  const { signins = [] } = await chrome.storage.local.get('signins')
  await chrome.storage.local.set({ signins: [...new Set([...signins, site])] })
  await api('cookies', { id, cookies })
  return { id, title: job.title }
}

async function start(pick) {
  const state = await api('state')
  const [major, minor] = (state.version || '1.0').split('.').map(Number)
  if (major < 1 || (major === 1 && minor < 3)) throw new Error('This needs Haul 1.3 or newer. Install the newest Haul first.')
  const s = state.settings, q = await quality()
  const opts = { mode: s.mode, res: s.res, audio: s.audio, container: s.container, subs: s.subs, sponsor: s.sponsor }
  if (q === 'mp3') Object.assign(opts, { mode: 'audio', audio: 'mp3' })
  else if (q !== 'haul') Object.assign(opts, { mode: 'video', res: +q })
  const item = { url: pick.url, kind: 'video', title: pick.title }
  if (pick.ref) Object.assign(item, { ref: pick.ref, agent: pick.agent })
  if (await agreed(siteOf(pick.url))) item.cookies = await cookiesFor(pick.url)
  const before = new Set(state.jobs.map(j => j.id))
  await api('add', { items: [item], opts })
  const job = (await api('state')).jobs.find(j => !before.has(j.id) && j.url === pick.url)
  return { id: job?.id, title: pick.title }
}

const explain = e => e instanceof Off ? { off: true, error: 'Haul isn’t open.' } : { error: e.message }

async function status(id) {
  const s = await api('state'), j = s.jobs.find(x => x.id === id)
  if (!j) return { gone: true }
  const needs = ['login', 'refused'].includes(j.error?.code) && j.status === 'error'
  const paused = s.settings.vpn_only && !s.protected && j.status === 'queued'
  return { status: j.status, title: j.title, part: j.total ? j.done / j.total : null, done: j.done, count: j.count, stage: j.stage, vpn: paused, error: ['error', 'waiting'].includes(j.status) ? j.error?.message || 'The download failed.' : null, site: needs && !await agreed(siteOf(j.url)) ? siteOf(j.url) : null }
}

async function fromPage(tab, video) {
  const d = await decide(tab, video)
  if (d.note === 'locked') return { error: 'This video is copy-protected, so it can’t be downloaded.' }
  if (d.note === 'many') return { error: 'Open this video on its own page first, then click Download.' }
  return start(d.pick)
}

chrome.runtime.onMessage.addListener((m, from, reply) => {
  if (from.id !== chrome.runtime.id) return
  const inPage = !from.url?.startsWith(chrome.runtime.getURL(''))
  const jobs = {
    video: async () => fromPage(await chrome.tabs.get(from.tab.id), m.video),
    status: () => status(m.id),
    signin: () => useSignIn(m.id),
    launch: async () => { await chrome.tabs.update(from.tab?.id ?? (await chrome.tabs.query({ active: true, currentWindow: true }))[0].id, { url: 'haul://open' }); return {} },
    media: async () => { reported(from.tab, m.item); return {} },
    // the popup only
    look: async () => {
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
      if (!/^https?:/.test(tab?.url || '')) return { note: 'nothing' }
      return { ...await decide(tab, await onScreen(tab.id)), title: clean(tab.title) }
    },
    state: async () => { const s = await api('state'); renew(s); return { jobs: s.jobs.slice(0, 4), vpn: s.settings.vpn_only && !s.protected } },
    offer: async () => { await api('offer', { url: m.url }); return {} },
    start: () => start(m.pick),
  }
  if (inPage && !['video', 'status', 'signin', 'launch', 'media'].includes(m.do)) return
  jobs[m.do]?.().then(reply, e => reply(explain(e)))
  return true
})

/* --------------------------------------------------------- right-click menu */

chrome.runtime.onInstalled.addListener(async () => {
  api('state').catch(() => {})  // lets Haul show that the browser is connected
  await chrome.contextMenus.removeAll()
  chrome.contextMenus.create({ id: 'link', title: 'Download link with Haul', contexts: ['link'] })
  chrome.contextMenus.create({ id: 'image', title: 'Download picture with Haul', contexts: ['image'] })
  chrome.contextMenus.create({ id: 'video', title: 'Download video with Haul', contexts: ['video', 'audio'] })
  chrome.contextMenus.create({ id: 'page', title: 'Download video on this page with Haul', contexts: ['page'] })
  // Pages that are already open get the button too, without reloading.
  for (const tab of await chrome.tabs.query({ url: ['http://*/*', 'https://*/*'] })) {
    chrome.scripting.executeScript({ target: { tabId: tab.id, allFrames: true }, files: ['sites.js', 'content.js'] }).catch(() => {})
  }
})
chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  let r
  try {
    const src = /^https?:/.test(info.srcUrl || '') ? info.srcUrl : null
    if (info.menuItemId === 'link') r = await start({ url: info.linkUrl, title: '' })
    else if (info.menuItemId === 'image') {
      if (!src) throw new Error('This picture can’t be downloaded on its own.')
      const name = decodeURIComponent(new URL(src).pathname.split('/').pop() || '').replace(/\.\w{2,5}$/, '') || 'Picture'
      r = await start({ url: src, ref: info.frameUrl || info.pageUrl, title: name, agent: navigator.userAgent })
    } else r = await fromPage(tab, { ...await onScreen(tab.id), ...(src ? { src } : {}) })
  } catch (e) { r = explain(e) }
  chrome.tabs.sendMessage(tab.id, { show: r }, { frameId: 0 }).catch(() => {})
})
