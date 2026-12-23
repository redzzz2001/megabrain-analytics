export default async function handler(req, res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Cache-Control", "s-maxage=25, stale-while-revalidate=10");

  try {
    const [baseResp, resResp] = await Promise.all([
      fetch("https://raw.githubusercontent.com/redzzz2001/megabrain-analytics/data/dashboard_data.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }),
      fetch("https://raw.githubusercontent.com/redzzz2001/megabrain-analytics/data/daily_research.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }).catch(() => ({ ok: false }))
    ]);
    if (!baseResp.ok) throw new Error("Base JSON fetch failed: " + baseResp.status);
    const data = await baseResp.json();
    const research = resResp && resResp.ok ? await resResp.json().catch(() => null) : null;

    const parsePtNumber = (str) => {
      if (!str) return null;
      const s = String(str).toLowerCase().replace(/\u00a0/g, " ").trim();
      if (s.includes("nenhuma") || s.includes("no views")) return 0;
      const m = s.match(/([\d.,]+)\s*(mil|k|mi|m|bi|b)?/i);
      if (!m) return null;
      let numStr = m[1];
      const unit = (m[2] || "").toLowerCase();
      if (unit === "mil" || unit === "k") {
        return Math.round(parseFloat(numStr.replace(/\./g, "").replace(",", ".")) * 1000);
      }
      if (unit === "mi" || unit === "m") {
        return Math.round(parseFloat(numStr.replace(/\./g, "").replace(",", ".")) * 1000000);
      }
      if (unit === "bi" || unit === "b") {
        return Math.round(parseFloat(numStr.replace(/\./g, "").replace(",", ".")) * 1000000000);
      }
      const digits = numStr.replace(/[^\d]/g, "");
      return digits ? parseInt(digits, 10) : null;
    };

    const scrapeChannel = async (ch) => {
      const cid = ch.id || ch.channel_id;
      if (!cid) return ch;

      const existingById = {};
      for (const v of ch.videos || []) {
        if (v && v.id) existingById[v.id] = v;
      }

      const headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        "Cookie": "CONSENT=YES+cb.20210328-17-p0.en+FX+999"
      };

      const [shortsRes, rssRes] = await Promise.allSettled([
        fetch(`https://www.youtube.com/channel/${cid}/shorts`, { headers }),
        fetch(`https://www.youtube.com/feeds/videos.xml?channel_id=${cid}`, { headers })
      ]);

      // Parse RSS for published dates & titles
      const rssById = {};
      if (rssRes.status === "fulfilled" && rssRes.value.ok) {
        const xml = await rssRes.value.text();
        const entries = xml.match(/<entry>[\s\S]*?<\/entry>/g) || [];
        for (const e of entries) {
          const idM = e.match(/<yt:videoId>([^<]+)<\/yt:videoId>/);
          const titleM = e.match(/<title>([^<]+)<\/title>/);
          const pubM = e.match(/<published>([^<]+)<\/published>/);
          const viewsM = e.match(/views="(\d+)"/);
          if (idM) {
            rssById[idM[1]] = {
              id: idM[1],
              title: titleM ? titleM[1].replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#39;/g, "'") : "",
              published_at: pubM ? pubM[1] : "",
              views: viewsM ? parseInt(viewsM[1], 10) : 0
            };
          }
        }
      }

      // Parse /shorts HTML for live subscribers + live views
      let liveSubs = ch.subscribers || 0;
      const liveVids = {};
      if (shortsRes.status === "fulfilled" && shortsRes.value.ok) {
        const html = await shortsRes.value.text();
        const m = html.match(/var ytInitialData = (\{[\s\S]*?\});<\/script>/);
        if (m) {
          const raw = m[1];
          // Subscribers
          const subM = raw.match(/"content":"([^"]*(?:inscrit|subscriber)[^"]*)"/i);
          if (subM) {
            const parsed = parsePtNumber(subM[1]);
            if (parsed !== null) liveSubs = Math.max(liveSubs, parsed);
          }
          // Shorts lockups via JSON walk
          try {
            const ytData = JSON.parse(raw);
            const walk = (node) => {
              if (!node || typeof node !== "object") return;
              if (node.shortsLockupViewModel) {
                const vm = node.shortsLockupViewModel;
                const vid = vm?.onTap?.innertubeCommand?.reelWatchEndpoint?.videoId
                  || (vm?.entityId || "").replace("shorts-shelf-item-", "");
                if (vid && vid.length === 11) {
                  const title = vm?.overlayMetadata?.primaryText?.content || "";
                  const secTxt = vm?.overlayMetadata?.secondaryText?.content || "";
                  const accTxt = vm?.accessibilityText || "";
                  const accViewsM = accTxt.match(/([\d.,]+\s*(?:mil|k|mi|m|bi|b)?\s*(?:visualiza|view)|nenhuma\s+visualiza|no\s+views)/i);
                  const viewsTxt = secTxt || (accViewsM ? accViewsM[1] : "");
                  const views = parsePtNumber(viewsTxt);
                  liveVids[vid] = {
                    id: vid,
                    title,
                    views: views !== null ? views : 0
                  };
                }
              }
              if (Array.isArray(node)) {
                for (const item of node) walk(item);
              } else {
                for (const k of Object.keys(node)) walk(node[k]);
              }
            };
            walk(ytData);
          } catch (_) {}
        }
      }

      // Merge all discovered videos (existing + RSS + live /shorts)
      const allIds = new Set([
        ...Object.keys(existingById),
        ...Object.keys(rssById),
        ...Object.keys(liveVids)
      ]);

      const mergedVideos = [];
      for (const vid of allIds) {
        const ex = existingById[vid] || {};
        const rs = rssById[vid] || {};
        const lv = liveVids[vid] || {};
        const views = Math.max(ex.views || 0, rs.views || 0, lv.views || 0);
        const likes = ex.likes || 0;
        const comments = ex.comments || 0;
        mergedVideos.push({
          id: vid,
          channel_key: ch.key,
          channel_name: ch.name,
          channel_color: ch.color || "#38bdf8",
          publish_at: ex.publish_at || null,
          title: lv.title || rs.title || ex.title || "Short",
          url: `https://youtube.com/shorts/${vid}`,
          thumbnail: ex.thumbnail || `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
          published_at: rs.published_at || ex.published_at || new Date().toISOString(),
          privacy: ex.privacy || "public",
          views,
          likes,
          comments,
          duration_sec: ex.duration_sec || 55,
          engagement_pct: views > 0 ? Math.round(((likes + comments * 2) / views) * 10000) / 100 : 0,
          engagement_rate: views > 0 ? Math.round(((likes + comments * 2) / views) * 10000) / 100 : 0
        });
      }

      mergedVideos.sort((a, b) => (b.views - a.views) || String(b.published_at).localeCompare(String(a.published_at)));

      const totalViews = mergedVideos.reduce((s, v) => s + (v.views || 0), 0);
      const totalLikes = mergedVideos.reduce((s, v) => s + (v.likes || 0), 0);
      const totalComments = mergedVideos.reduce((s, v) => s + (v.comments || 0), 0);

      return {
        ...ch,
        subscribers: liveSubs,
        video_count: mergedVideos.length,
        total_views: totalViews,
        total_likes: totalLikes,
        total_comments: totalComments,
        engagement_pct: totalViews > 0 ? Math.round(((totalLikes + totalComments * 2) / totalViews) * 10000) / 100 : 0,
        engagement_rate: totalViews > 0 ? Math.round(((totalLikes + totalComments * 2) / totalViews) * 10000) / 100 : 0,
        best_video: mergedVideos[0] || null,
        videos: mergedVideos
      };
    };

    const updatedChannels = await Promise.all((data.channels || []).map(scrapeChannel));
    const allVideos = updatedChannels.flatMap((c) => c.videos || []).sort((a, b) => b.views - a.views);

    const totalViews = updatedChannels.reduce((s, c) => s + (c.total_views || 0), 0);
    const totalSubs = updatedChannels.reduce((s, c) => s + (c.subscribers || 0), 0);
    const totalLikes = updatedChannels.reduce((s, c) => s + (c.total_likes || 0), 0);
    const totalComments = updatedChannels.reduce((s, c) => s + (c.total_comments || 0), 0);

    // Format Brasília time (UTC-3)
    const nowBrt = new Date(Date.now() - 3 * 3600 * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    const brtStr = `${pad(nowBrt.getUTCDate())}/${pad(nowBrt.getUTCMonth() + 1)}/${nowBrt.getUTCFullYear()} ${pad(nowBrt.getUTCHours())}:${pad(nowBrt.getUTCMinutes())}:${pad(nowBrt.getUTCSeconds())}`;

    const out = {
      ...data,
      generated_at: brtStr,
      updated_at: brtStr + " (Brasília • Ao Vivo)",
      updated_at_ts: Math.floor(Date.now() / 1000),
      refresh_interval_sec: 30,
      collector_mode: "vercel_live_2m30s",
      totals: {
        ...(data.totals || {}),
        channels_connected: updatedChannels.length,
        channels_total: updatedChannels.length,
        subscribers: totalSubs,
        views: totalViews,
        likes: totalLikes,
        comments: totalComments,
        videos: allVideos.length,
        engagement_rate: totalViews > 0 ? Math.round(((totalLikes + totalComments * 2) / totalViews) * 10000) / 100 : 0
      },
      best_video_overall: allVideos[0] || null,
      channels: updatedChannels,
      all_videos: allVideos,
      research: research || data.research || null
    };

    return res.status(200).json(out);
  } catch (err) {
    return res.status(500).json({ error: String(err) });
  }
}
