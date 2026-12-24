// Shared by the button on the page, the popup and the background part.
globalThis.HaulSites = (() => {
  // Haul knows these sites by the address of the post. Streams they load are only pieces.
  const KNOWN = /(^|\.)(youtube\.com|youtube-nocookie\.com|youtu\.be|instagram\.com|tiktok\.com|facebook\.com|fb\.watch|x\.com|twitter\.com|reddit\.com|vimeo\.com|dailymotion\.com|twitch\.tv|pinterest\.[a-z.]+|soundcloud\.com|bilibili\.com|streamable\.com|rumble\.com|vk\.com|ted\.com|ardmediathek\.de|zdf\.de|arte\.tv)$/i
  // Addresses that stand for exactly one post or video.
  const POST = [
    /^https?:\/\/(www\.|m\.|music\.)?youtube(-nocookie)?\.com\/(watch\?(.*&)?v=|shorts\/|live\/|embed\/)[\w-]{6,}/i, /^https?:\/\/youtu\.be\/[\w-]{6,}/i,
    /^https?:\/\/(www\.)?instagram\.com\/([\w.]+\/)?(p|reel|reels|tv)\/[\w-]{5,}/i,
    /^https?:\/\/(www\.|m\.)?tiktok\.com\/@[\w.-]+\/(video|photo)\/\d+/i, /^https?:\/\/v[mt]\.tiktok\.com\/\w+/i,
    /^https?:\/\/(www\.|m\.|web\.)?facebook\.com\/(reel\/\d+|watch\/?\?(.*&)?v=\d+|share\/[vr]\/\w+|[^/?#]+\/videos\/|story\.php|permalink\.php|[^/?#]+\/posts\/|photo)/i, /^https?:\/\/fb\.watch\/\w+/i,
    /^https?:\/\/(www\.|mobile\.)?(x|twitter)\.com\/\w+\/status\/\d+/i,
    /^https?:\/\/(www\.|old\.|new\.)?reddit\.com\/(r|user)\/[\w-]+\/comments\/\w+/i,
    /^https?:\/\/(www\.|player\.)?vimeo\.com\/(video\/)?(channels\/[\w-]+\/)?\d+/i, /^https?:\/\/(www\.|geo\.)?dailymotion\.com\/(embed\/)?(video\/\w+|player)/i,
    /^https?:\/\/(www\.|clips\.|m\.)?twitch\.tv\/(videos\/\d+|\w+\/clip\/|[A-Z]\w+-)/i, /^https?:\/\/([a-z]+\.)?pinterest\.[a-z.]+\/pin\/\d+/i,
  ]
  const STRICT = /(^|\.)(youtube\.com|instagram\.com|tiktok\.com|facebook\.com|x\.com|twitter\.com|reddit\.com|vimeo\.com|pinterest\.[a-z.]+)$/i
  const host = u => { try { return new URL(u).hostname } catch { return '' } }
  const known = u => KNOWN.test(host(u))
  const post = u => POST.some(r => r.test(u))
  return { known, post, single: u => post(u) || (known(u) && !STRICT.test(host(u))) }
})()
