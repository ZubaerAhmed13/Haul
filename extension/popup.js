'use strict'
const $ = id => document.getElementById(id)
const ask = async m => await chrome.runtime.sendMessage(m) || { error: 'No answer. Close this window and try again.' }
function el(tag, props = {}, ...kids) { const n = Object.assign(document.createElement(tag), props); n.append(...kids.flat().filter(k => k != null && k !== false)); return n }
const { size } = globalThis.HaulPanel
document.head.append(el('style', { textContent: globalThis.HaulPanel.CSS }))
let off = false, look = null, running = null

function draw() {
  const main = $('main'), d = look
  running?.stop(); running = null
  if (off) return main.replaceChildren(el('h1', {}, 'Haul isn’t open'), el('p', {}, 'This window continues by itself once it is.'), el('button', { className: 'go', style: 'margin-top:11px', onclick: () => ask({ do: 'launch' }) }, 'Open Haul'))
  if (!d) return
  if (d.error) return main.replaceChildren(el('h1', {}, 'That did not work'), el('p', { className: 'bad' }, d.error))
  if (d.note === 'nothing') return main.replaceChildren(el('h1', {}, 'No video here'), el('p', {}, 'Open a web page with a video, then click this button again.'))
  if (d.note === 'locked') return main.replaceChildren(el('h1', {}, d.title), el('p', { className: 'bad' }, 'This video is copy-protected, so it can’t be downloaded.'))
  if (d.note === 'many') return main.replaceChildren(el('h1', {}, d.title), el('p', {}, 'This page shows more than one post. Open the one you want, or let Haul show you what is here.'),
    el('button', { className: 'go', style: 'margin-top:11px', onclick: async e => { const b = e.target, r = await ask({ do: 'offer' }); b.textContent = r.error || 'Look in the Haul window' } }, 'Choose in Haul'))
  running = globalThis.HaulPanel.open(main, d, ask, { start: () => { refresh(); main.replaceChildren(el('h1', {}, 'Added to Haul'), el('p', {}, 'You can close this window. The download goes on.'), el('button', { style: 'margin-top:10px', onclick: again }, 'Download another version')) }, close: () => window.close(), time: async () => (await ask({ do: 'time' })).time })
}
async function again() { look = await ask({ do: 'look' }); if (look.off) { off = true; look = null } draw() }
let key = ''
async function refresh() {
  const s = await ask({ do: 'state' })
  if (!!s.off !== off) { off = !!s.off; if (!off && !look) return again(); draw() }
  const jobs = s.jobs || [], now = JSON.stringify([jobs, s.vpn])
  if (now === key) return
  key = now; $('jobs').hidden = !jobs.length
  const text = j => j.status === 'done' ? 'Saved' + (j.total ? `, ${size(j.total)}` : '') : j.status === 'running' ? (j.total ? `${Math.floor(j.done / j.total * 100)}% of ${size(j.total)}` + (j.speed ? `, ${size(j.speed)}/s` : '') : 'Getting ready') : j.status === 'processing' ? j.stage : j.status === 'queued' ? (s.vpn ? 'Waiting for your VPN' : 'Waiting for its turn') : j.status === 'paused' ? 'Paused' : j.error?.message || 'Failed'
  const act = (j, name, action) => el('button', { type: 'button', onclick: async () => { const r = await ask({ do: 'control', id: j.id, action }); if (r.error) alert(r.error); refresh() } }, name)
  $('jobs').replaceChildren(...jobs.map(j => el('div', { className: 'job ' + (j.status === 'waiting' ? 'error' : j.status) }, el('b', { title: j.title }, j.title), j.total && ['running', 'paused'].includes(j.status) ? el('div', { className: 'bar' }, el('i', { style: `width:${Math.min(100, j.done / j.total * 100)}%` })) : null, el('small', {}, text(j)),
    el('div', { className: 'do' }, j.status === 'done' ? act(j, 'Show in folder', 'reveal') : [['paused', 'error'].includes(j.status) ? act(j, j.status === 'error' ? 'Try again' : 'Continue', 'resume') : act(j, 'Pause', 'pause'), act(j, 'Cancel', 'remove')],
      ['login', 'refused'].includes(j.error?.code) && j.status === 'error' ? el('button', { type: 'button', onclick: async () => { const r = await ask({ do: 'signin', id: j.id }); if (r.error) alert(r.error); refresh() } }, 'Use my sign-in from this browser') : null))))
}
(async () => {
  const saved = await chrome.storage.local.get(['ask', 'button', 'off'])
  $('ask').checked = saved.ask !== false; $('button').checked = saved.button !== false
  for (const id of ['ask', 'button']) $(id).onchange = e => chrome.storage.local.set({ [id]: e.target.checked })
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true })
  let site = ''; try { site = /^https?:/.test(tab?.url) ? new URL(tab.url).hostname.replace(/^www\./, '') : '' } catch {}
  if (site) {
    $('hereRow').hidden = false; $('hereText').textContent = `Also on ${site}`; $('here').checked = !(saved.off || []).includes(site)
    $('here').onchange = async e => { const { off = [] } = await chrome.storage.local.get('off'), rest = off.filter(x => x !== site); chrome.storage.local.set({ off: e.target.checked ? rest : [...rest, site] }) }
  }
  await again(); refresh(); setInterval(refresh, 1000)
})()
