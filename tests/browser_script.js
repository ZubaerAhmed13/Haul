// Runs inside the bar of Haul's browser on a real Mac (see mac_window.py). %SITE% is the test website.
const wait = ms => new Promise(f => setTimeout(f, ms))
const until = async (f, s = 20) => { for (let i = 0; i < s * 5; i++) { try { const v = await f(); if (v) return v } catch {} await wait(200) } return null }
const out = {}, note = (k, v) => out[k] = v
try {
  note('gated', !!S)
  go(cur, '%SITE%/')
  const t = cur
  note('opened', !!await until(() => t.title === 'Page' && !t.loading)); note('title', t.title); if (!out.opened) throw new Error('The first page did not open: ' + JSON.stringify([t, S && S.allowed]))
  await until(() => t.found.length >= 2, 12); note('found', t.found.map(f => ({ kind: f.kind, ref: f.ref, url: f.url })))
  note('buttons', document.getElementById('get').textContent)
  note('cookies', (await cookies('%SITE%/')).map(c => c.name + '=' + c.value))
  grab(t.found.find(f => f.kind === 'm3u8'))
  const doc = () => document.querySelector('iframe')?.contentDocument
  note('versions', await until(() => [...doc().querySelectorAll('.pick button')].map(b => b.textContent).filter(x => /720p|180p/.test(x)).length === 2 && doc().querySelector('.pick').textContent, 40) || doc()?.body.innerText)
  const b = [...doc().querySelectorAll('.pick button')].find(x => /180p/.test(x.textContent)); b?.click(); doc().querySelector('.foot .main')?.click()
  note('job', await until(() => side === 'loads' && S.jobs[0] && { res: S.jobs[0].opts.res, ref: S.jobs[0].opts.referer, title: S.jobs[0].title }))
  sideHide()
  go(cur, '%SITE%/file'); note('file', await until(() => /report\.zip/.test(doc()?.getElementById('panel')?.innerText) && 'report.zip') || doc()?.body.innerText)
  sideHide()
  const n = tabs.length; go(cur, '%SITE%/popup'); await wait(3000); note('popups', tabs.length - n)
  go(cur, '%SITE%/ads'); await until(() => /Ads/.test(cur.title)); await wait(2500); note('ads', cur.title)
  const first = tabs[0], other = add(); await wait(600)
  if (MAC) { const b = document.querySelector('.tab').getBoundingClientRect(); native({ do: 'window', what: 'press', x: b.x + 60, y: b.y + 9 }); note('press', !!await until(() => cur === first, 4)) }
  close(other); prefs.aside = true; aside(); await wait(500); note('aside', JSON.parse(placed).left); prefs.aside = false; aside()
  add({ priv: true }); go(cur, '%SITE%/who'); note('private', await until(() => /^Cookie/.test(cur.title) && cur.title)); const p = cur
  add(); go(cur, '%SITE%/who'); note('normal', await until(() => /^Cookie/.test(cur.title) && cur.title))
  native({ do: 'forget', tab: cur.id, site: siteOf('%SITE%/') }); note('forgot', await until(() => /^Cookie/.test(cur.title) && !/member/.test(cur.title) && cur.title))
  close(p); go(cur, 'http://no-such-site.invalid/'); note('fail', !!await until(() => cur.failed))
  go(cur, '%SITE%/calls'); note('calls', await until(() => /^Calls/.test(cur.title) && cur.title))
  const mine = cur, ctl = add({ front: false }); go(ctl, 'http://example.com/'); note('outside', await until(() => /Example/.test(ctl.title)))
  const far = add({ front: false }); show(mine)
  await api('settings', { vpn_only: true }); note('stopped', !!await until(() => S.allowed === false)); await wait(500); note('t1', Date.now())
  const seen = await (async () => { native({ do: 'reload', tab: cur.id }); far.live = true; native({ do: 'open', tab: far.id, priv: true }); native({ do: 'go', tab: far.id, url: 'http://example.com/' }); native({ do: 'go', tab: ctl.id, url: 'http://example.org/' }); for (const [id, priv] of [['cut1', true], ['cut2', false]]) { native({ do: 'open', tab: id, priv }); native({ do: 'go', tab: id, url: '%SITE%/who' }) } await wait(3500); for (const id of ['cut1', 'cut2']) native({ do: 'close', tab: id }); note('outside_cut', [far.title, ctl.url, ctl.failed]); close(far); close(ctl); show(mine); return document.getElementById('page').innerText })(); note('blocked', seen)
  note('t2', Date.now()); await api('settings', { vpn_only: false }); note('back', !!await until(() => S.allowed && /^Calls/.test(cur.title)))
  sideHide(); go(cur, '%SITE%/'); await until(() => cur.found.length >= 2); await wait(2000); note('counted', cur.found.map(f => [f.kind, f.key, f.size, f.sound])); grab(cur.found.find(f => f.kind === 'm3u8')); await wait(5000)
} catch (e) { note('error', String(e && e.stack || e)) }
return JSON.stringify(out)
