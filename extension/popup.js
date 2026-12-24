'use strict'
const $ = id => document.getElementById(id)
const ask = m => chrome.runtime.sendMessage(m)
function el(tag, props = {}, ...kids) { const n = Object.assign(document.createElement(tag), props); n.append(...kids.filter(k => k != null && k !== false)); return n }
const size = b => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b > 1e6 ? Math.round(b / 1e6) + ' MB' : b ? Math.round(b / 1e3) + ' KB' : ''
const clock = s => s ? `${s / 60 | 0}:${String(Math.round(s % 60)).padStart(2, '0')}` : ''
const WHAT = { post: 'Haul will download this post.', video: 'Haul found the video on this page.', sound: 'Haul found a sound file on this page.', page: 'No video has loaded yet. Press play first, or let Haul search the page.' }
const QUALITY = [['haul', 'As set in Haul'], ['0', 'Best'], ['2160', '4K'], ['1080', '1080p'], ['720', '720p'], ['480', '480p'], ['mp3', 'Only sound (MP3)']]
let quality = 'haul', off = false, look = null

async function run(pick, button) {
  button.disabled = true; button.textContent = 'Sending'
  const r = await ask({ do: 'start', pick })
  if (r.error) { button.disabled = false; button.textContent = 'Try again'; let p = $('err'); if (!p) button.after(p = el('p', { id: 'err', className: 'bad', style: 'margin-top:9px' })); p.textContent = r.error; return }
  button.textContent = 'Added to Haul'; refresh()
}
function draw() {
  const main = $('main'), d = look
  if (off) return main.replaceChildren(el('h1', {}, 'Haul isn’t open'), el('p', {}, 'This window continues by itself once it is.'), el('button', { id: 'go', onclick: () => ask({ do: 'launch' }) }, 'Open Haul'))
  if (!d) return
  if (d.note === 'nothing') return main.replaceChildren(el('h1', {}, 'No video here'), el('p', {}, 'Open a web page with a video, then click this button again.'))
  const kids = [el('h1', {}, d.title)]
  if (d.note === 'locked') kids.push(el('p', { className: 'bad' }, 'This video is copy-protected, so it can’t be downloaded.'))
  if (d.note === 'many') {
    kids.push(el('p', {}, 'This page shows more than one post. Open the one you want, or let Haul show you what is here.'))
    kids.push(el('button', { id: 'go', onclick: async () => { const s = await ask({ do: 'state' }); if (s.base) chrome.tabs.create({ url: `${s.base}/?add=${encodeURIComponent(d.url)}` }) } }, 'Choose in Haul'))
  }
  if (d.pick) {
    kids.push(el('p', {}, WHAT[d.pick.what] + (d.pick.length ? ` Length ${clock(d.pick.length)}.` : '')))
    const s = el('select', { onchange: () => { quality = s.value; chrome.storage.local.set({ quality }) } }, ...QUALITY.map(([v, t]) => el('option', { value: v, selected: v === quality }, t)))
    kids.push(el('label', { className: 'q' }, 'Quality', s))
    const go = el('button', { id: 'go' }, 'Download'); go.onclick = () => run(d.pick, go); kids.push(go)
  }
  if (d.others?.length) kids.push(el('details', {}, el('summary', {}, d.others.length === 1 ? 'Not the right one? 1 more' : `Not the right one? ${d.others.length} more`), ...d.others.slice(0, 12).map(o => {
    const b = el('button', {}, 'Download'); b.onclick = () => run(o, b)
    const u = new URL(o.url)
    return el('div', { className: 'other' }, el('div', {}, el('span', { title: o.url }, o.kind === 'embed' ? 'Embedded video' : u.pathname.split('/').pop() || u.hostname), el('small', {}, [clock(o.length), size(o.size), u.hostname].filter(Boolean).join(', '))), b)
  })))
  main.replaceChildren(...kids)
}
async function refresh() {
  const s = await ask({ do: 'state' })
  if (!!s.off !== off) { off = !!s.off; draw() }
  const jobs = s.jobs || []
  $('jobs').hidden = !jobs.length
  const text = j => j.status === 'done' ? 'Saved' : j.status === 'running' ? (j.total ? Math.floor(j.done / j.total * 100) + '%' + (j.speed ? `, ${size(j.speed)}/s` : '') : 'Getting ready') : j.status === 'processing' ? j.stage : j.status === 'queued' ? (s.vpn ? 'Waiting for your VPN' : 'Waiting for its turn') : j.status === 'paused' ? 'Paused' : j.error?.message || 'Failed'
  $('jobs').replaceChildren(...jobs.map(j => el('div', { className: 'job ' + (j.status === 'waiting' ? 'error' : j.status) }, el('b', { title: j.title }, j.title), j.status === 'running' && j.total ? el('div', { className: 'bar' }, el('i', { style: `width:${j.done / j.total * 100}%` })) : null, el('small', {}, text(j)), ['login', 'refused'].includes(j.error?.code) && j.status === 'error' ? el('button', { style: 'margin-top:6px', onclick: async e => { const b = e.target; b.disabled = true; const r = await ask({ do: 'signin', id: j.id }); if (r.error) alert(r.error); refresh() } }, 'Use my sign-in from this browser') : null)))
}
(async () => {
  const saved = await chrome.storage.local.get(['quality', 'button'])
  quality = saved.quality || 'haul'; $('button').checked = saved.button !== false
  $('button').onchange = e => chrome.storage.local.set({ button: e.target.checked })
  refresh(); setInterval(refresh, 1000)
  look = await ask({ do: 'look' }); draw()
})()
