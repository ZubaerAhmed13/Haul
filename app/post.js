/* Runs in an Instagram post that is open in Haul's browser on Android. Instagram answers a real browser, but not
   the engine, so the engine gets what the page already knows: the versions of the video, or the pictures.
   Gives back JSON text, or null as long as there is nothing. */
code => {
  const has = o => o && (o.video_versions?.length || o.carousel_media?.length || o.image_versions2?.candidates?.length)
  const seek = (o, depth) => {
    if (!o || typeof o !== 'object' || depth > 60) return null
    const m = o.xig_polaris_media, p = m && (m.if_not_gated_logged_out || m)
    if (has(p) && (p.code || m.code || code) === code) return p
    if (has(o) && o.code === code) return o
    for (const k in o) { const r = seek(o[k], depth + 1); if (r) return r }
    return null
  }
  const files = l => (l || []).slice(0, 40).map(v => ({ id: v.id, type: v.type, width: v.width, height: v.height, url: v.url }))
  const media = m => ({ pk: m.pk && String(m.pk), video_versions: files(m.video_versions), video_dash_manifest: m.video_dash_manifest || undefined, video_codec: m.video_codec || undefined,
    has_audio: m.has_audio ?? undefined, video_duration: m.video_duration || undefined, image_versions2: { candidates: files(m.image_versions2?.candidates) } })
  const read = text => {
    if (!/video_versions|image_versions2/.test(text)) return null
    let p; try { p = seek(JSON.parse(text), 0) } catch { return null }
    return p && JSON.stringify({ ...media(p), code, title: p.title || undefined, taken_at: p.taken_at || undefined, caption: p.caption?.text ? { text: String(p.caption.text).slice(0, 2000) } : undefined,
      user: { username: p.user?.username || p.owner?.username, full_name: p.user?.full_name || undefined }, carousel_media: p.carousel_media?.length ? p.carousel_media.slice(0, 40).map(media) : undefined })
  }
  for (const s of document.querySelectorAll('script[type="application/json"]')) { const r = read(s.textContent); if (r) return r }
  // The page may have tidied up after itself. Then ask for its text once more, as the browser that it is.
  const w = window, k = '__' + code
  if (w[k] === undefined && document.readyState === 'complete') {
    w[k] = null
    fetch(location.pathname, { credentials: 'include' }).then(r => r.text()).then(t => {
      for (const s of new DOMParser().parseFromString(t, 'text/html').querySelectorAll('script[type="application/json"]')) { const r = read(s.textContent); if (r) { w[k] = r; return } }
    }).catch(() => {})
  }
  return w[k] || null
}
