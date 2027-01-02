export default async function handler(req, res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Cache-Control", "s-maxage=25, stale-while-revalidate=10");

  try {
    const reqUrl = new URL(req.url || "/", "https://analytics-yred.vercel.app");
    const checkChParam = (reqUrl.searchParams.get("check_channel") || "").trim();
    if (checkChParam) {
      res.setHeader("Cache-Control", "no-store");
    }

    const [baseResp, resResp, histResp, bossResp, visResp, castResp] = await Promise.all([
      fetch("https://raw.githubusercontent.com/redzzz2001/megabrain-analytics/data/dashboard_data.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }),
      fetch("https://raw.githubusercontent.com/redzzz2001/canal-e-se-25d/main/video-engine-25d/data/daily_research.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }).catch(() => ({ ok: false })),
      fetch("https://raw.githubusercontent.com/redzzz2001/canal-e-se-25d/main/video-engine-25d/data/episodes_history.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }).catch(() => ({ ok: false })),
      fetch("https://raw.githubusercontent.com/redzzz2001/canal-e-se-25d/main/video-engine-25d/data/boss_decisions.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }).catch(() => ({ ok: false })),
      fetch("https://raw.githubusercontent.com/redzzz2001/canal-e-se-25d/main/video-engine-25d/data/visual_inspector_log.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }).catch(() => ({ ok: false })),
      fetch("https://raw.githubusercontent.com/redzzz2001/canal-e-se-25d/main/video-engine-25d/data/voice_casting_log.json?t=" + Date.now(), { headers: { "User-Agent": "MegaBrain-Analytics/2.0" } }).catch(() => ({ ok: false }))
    ]);
    if (!baseResp.ok) throw new Error("Base JSON fetch failed: " + baseResp.status);
    const data = await baseResp.json();
    const research = resResp && resResp.ok ? await resResp.json().catch(() => null) : null;
    const epHistory = histResp && histResp.ok ? await histResp.json().catch(() => null) : null;
    const boss = bossResp && bossResp.ok ? await bossResp.json().catch(() => null) : null;
    const visual_qc = visResp && visResp.ok ? await visResp.json().catch(() => null) : null;
    const voice_casting = castResp && castResp.ok ? await castResp.json().catch(() => null) : null;

    // Fábrica v5: um arquivo por canal com o estado de hoje e o histórico
    const factory = (await Promise.all((data.channels || []).map(async (c) => {
      try {
        const r = await fetch(`https://raw.githubusercontent.com/redzzz2001/canal-e-se-25d/main/video-engine-25d/data/fabrica_v5/${encodeURIComponent(c.key)}.json?t=${Date.now()}`, { headers: { "User-Agent": "MegaBrain-Analytics/3.0" } });
        return r.ok ? await r.json() : { canal: c.key, estado: "aguardando", episodios: [] };
      } catch (_) { return { canal: c.key, estado: "aguardando", episodios: [] }; }
    })));
    const v5Eps = factory.flatMap((f) => (f.episodios || []).map((e) => ({ ...e, channel: e.channel || f.canal })));
    const allEps = [...((epHistory && epHistory.episodes) || []), ...v5Eps];
    const v5Ids = v5Eps.map((e) => (String(e.youtube_url || "").match(/([A-Za-z0-9_-]{11})$/) || [])[1]).filter(Boolean);

    const ytKey = process.env.YT_API_KEY || "";
    const channels = data.channels || [];

    const parseIsoDur = (iso) => {
      if (!iso) return 0;
      const m = String(iso).match(/PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/);
      if (!m) return 0;
      return (parseInt(m[1] || "0", 10) * 3600) + (parseInt(m[2] || "0", 10) * 60) + parseInt(m[3] || "0", 10);
    };

    const parsePtNumber = (str) => {
      if (!str) return null;
      const s = String(str).toLowerCase().replace(/\u00a0/g, " ").trim();
      if (s.includes("nenhuma") || s.includes("no views")) return 0;
      const m = s.match(/([\d.,]+)\s*(mil|k|mi|m|bi|b)?/i);
      if (!m) return null;
      let numStr = m[1];
      const unit = (m[2] || "").toLowerCase();
      if (unit === "mil" || unit === "k") return Math.round(parseFloat(numStr.replace(/\./g, "").replace(",", ".")) * 1000);
      if (unit === "mi" || unit === "m") return Math.round(parseFloat(numStr.replace(/\./g, "").replace(",", ".")) * 1000000);
      if (unit === "bi" || unit === "b") return Math.round(parseFloat(numStr.replace(/\./g, "").replace(",", ".")) * 1000000000);
      const digits = numStr.replace(/[^\d]/g, "");
      return digits ? parseInt(digits, 10) : null;
    };

    const headers = {
      "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
      "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
      "Cookie": "CONSENT=YES+cb.20210328-17-p0.en+FX+999"
    };

    // 1. Always fetch free RSS feeds in parallel (0 quota) to discover brand-new public videos instantly
    const rssPerChannel = {};
    await Promise.all(channels.map(async (ch) => {
      const cid = ch.id || ch.channel_id;
      if (!cid) return;
      const rssById = {};
      try {
        const r = await fetch(`https://www.youtube.com/feeds/videos.xml?channel_id=${cid}`, { headers });
        if (r.ok) {
          const xml = await r.text();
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
      } catch (_) {}
      rssPerChannel[cid] = rssById;
    }));

    // 1b. Merge any newly uploaded/scheduled episodes from episodes_history.json (0 YT quota!)
    const histPerChannel = {};
    if (allEps.length) {
      for (const ep of allEps) {
        const yurl = String(ep.youtube_url || "");
        const m = yurl.match(/(?:youtu\.be\/|v=|shorts\/)([A-Za-z0-9_-]{11})/);
        if (!m) continue;
        const vid = m[1];
        const slugLow = String(ep.slug || "").toLowerCase();
        const inferredCh = channels.find(c => slugLow.startsWith(c.key.toLowerCase().replace(/-/g, "_") + "_"))?.key || "";
        const chKey = ep.channel || ep.channel_key || inferredCh || ep.lang || "";
        if (!chKey) continue;
        if (!histPerChannel[chKey]) histPerChannel[chKey] = {};
        const pubAt = ep.scheduled_publish_at || null;
        const isStillScheduled = pubAt && new Date(pubAt).getTime() > Date.now();
        histPerChannel[chKey][vid] = {
          id: vid,
          title: ep.title || "Short",
          published_at: ep.created_at || new Date().toISOString(),
          publish_at: isStillScheduled ? pubAt : null,
          privacy: isStillScheduled ? "private" : "public",
          views: 0
        };
      }
    }

    // 1c. INSTANT zero-delay discovery for a channel that just finished posting (1 API unit!)
    if (ytKey && checkChParam) {
      const targetKeys = checkChParam.split(",").map(s => s.trim()).filter(Boolean).slice(0, 4);
      await Promise.all(targetKeys.map(async (tk) => {
        const ch = channels.find(c => c.key === tk);
        const cid = ch && (ch.id || ch.channel_id);
        if (!cid || !cid.startsWith("UC")) return;
        const uploadsPid = "UU" + cid.slice(2);
        try {
          const plRes = await fetch(`https://www.googleapis.com/youtube/v3/playlistItems?part=snippet&playlistId=${uploadsPid}&maxResults=5&key=${encodeURIComponent(ytKey)}`);
          if (plRes.ok) {
            const plJson = await plRes.json();
            if (!rssPerChannel[cid]) rssPerChannel[cid] = {};
            for (const item of (plJson.items || [])) {
              const vid = item?.snippet?.resourceId?.videoId;
              if (vid && !rssPerChannel[cid][vid]) {
                rssPerChannel[cid][vid] = {
                  id: vid,
                  title: item.snippet?.title || "Short",
                  published_at: item.snippet?.publishedAt || new Date().toISOString(),
                  views: 0
                };
              }
            }
          }
        } catch (_) {}
      }));
    }

    // 2. FAST EXACT PATH: YouTube Data API v3 (ONLY 2 units total for ALL 6 channels + ALL videos!)
    let usedApiV3 = false;
    const apiChannelStats = {};
    const apiVideoStats = {};

    if (ytKey) {
      try {
        const allCids = channels.map(c => c.id || c.channel_id).filter(Boolean);
        const allVidsSet = new Set();
        for (const ch of channels) {
          const cid = ch.id || ch.channel_id;
          for (const v of ch.videos || []) if (v && v.id) allVidsSet.add(v.id);
          for (const vid of Object.keys(rssPerChannel[cid] || {})) allVidsSet.add(vid);
        }
        const allVidIds = Array.from(allVidsSet);

        const apiCalls = [];
        if (allCids.length) {
          apiCalls.push(
            fetch(`https://www.googleapis.com/youtube/v3/channels?part=statistics,snippet&id=${allCids.join(",")}&key=${encodeURIComponent(ytKey)}`)
              .then(r => r.ok ? r.json() : null)
              .then(j => {
                for (const item of (j?.items || [])) {
                  apiChannelStats[item.id] = {
                    subscribers: parseInt(item.statistics?.subscriberCount || "0", 10),
                    views: parseInt(item.statistics?.viewCount || "0", 10),
                    videoCount: parseInt(item.statistics?.videoCount || "0", 10),
                    avatar: item.snippet?.thumbnails?.default?.url || item.snippet?.thumbnails?.medium?.url || "",
                    title: item.snippet?.title || ""
                  };
                }
              })
          );
        }

        // Batch videos.list in chunks of 50 (1 unit per 50 videos!)
        for (let i = 0; i < allVidIds.length; i += 50) {
          const chunk = allVidIds.slice(i, i + 50);
          apiCalls.push(
            fetch(`https://www.googleapis.com/youtube/v3/videos?part=statistics,snippet,contentDetails&id=${chunk.join(",")}&key=${encodeURIComponent(ytKey)}`)
              .then(r => r.ok ? r.json() : null)
              .then(j => {
                for (const item of (j?.items || [])) {
                  apiVideoStats[item.id] = {
                    title: item.snippet?.title || "",
                    published_at: item.snippet?.publishedAt || "",
                    views: parseInt(item.statistics?.viewCount || "0", 10),
                    likes: parseInt(item.statistics?.likeCount || "0", 10),
                    comments: parseInt(item.statistics?.commentCount || "0", 10),
                    duration_sec: parseIsoDur(item.contentDetails?.duration)
                  };
                }
              })
          );
        }

        await Promise.all(apiCalls);

        // 2b. AUTO-DETECT brand-new PUBLIC videos via official YouTube API (1 unit ONLY when videoCount grew!)
        const cidsToDiscover = [];
        for (const ch of channels) {
          const cid = ch.id || ch.channel_id;
          if (!cid || !cid.startsWith("UC")) continue;
          const livePubCount = apiChannelStats[cid]?.videoCount || 0;
          const knownPubIds = new Set([
            ...(ch.videos || []).filter(v => v && String(v.privacy || "public").toLowerCase() === "public").map(v => v.id),
            ...Object.keys(rssPerChannel[cid] || {})
          ]);
          const hasDueScheduled = (ch.videos || []).some(v =>
            v && String(v.privacy || "").toLowerCase() !== "public" && v.publish_at && new Date(v.publish_at).getTime() <= Date.now()
          );
          if (livePubCount > knownPubIds.size || hasDueScheduled) {
            cidsToDiscover.push(cid);
          }
        }
        if (cidsToDiscover.length) {
          const newFoundIds = [];
          await Promise.all(cidsToDiscover.map(async (cid) => {
            const uploadsPid = "UU" + cid.slice(2);
            try {
              const plRes = await fetch(`https://www.googleapis.com/youtube/v3/playlistItems?part=snippet&playlistId=${uploadsPid}&maxResults=5&key=${encodeURIComponent(ytKey)}`);
              if (plRes.ok) {
                const plJson = await plRes.json();
                if (!rssPerChannel[cid]) rssPerChannel[cid] = {};
                for (const item of (plJson.items || [])) {
                  const vid = item?.snippet?.resourceId?.videoId;
                  if (vid && !apiVideoStats[vid]) {
                    rssPerChannel[cid][vid] = {
                      id: vid,
                      title: item.snippet?.title || "Short",
                      published_at: item.snippet?.publishedAt || new Date().toISOString(),
                      views: 0
                    };
                    newFoundIds.push(vid);
                  }
                }
              }
            } catch (_) {}
          }));
          if (newFoundIds.length) {
            try {
              const vRes = await fetch(`https://www.googleapis.com/youtube/v3/videos?part=statistics,snippet,contentDetails&id=${Array.from(new Set(newFoundIds)).slice(0, 50).join(",")}&key=${encodeURIComponent(ytKey)}`);
              if (vRes.ok) {
                const vj = await vRes.json();
                for (const item of (vj?.items || [])) {
                  apiVideoStats[item.id] = {
                    title: item.snippet?.title || "",
                    published_at: item.snippet?.publishedAt || "",
                    views: parseInt(item.statistics?.viewCount || "0", 10),
                    likes: parseInt(item.statistics?.likeCount || "0", 10),
                    comments: parseInt(item.statistics?.commentCount || "0", 10),
                    duration_sec: parseIsoDur(item.contentDetails?.duration)
                  };
                }
              }
            } catch (_) {}
          }
        }

        if (Object.keys(apiVideoStats).length > 0 || Object.keys(apiChannelStats).length > 0) {
          usedApiV3 = true;
        }
      } catch (_) {}
    }

    // 3. Merge per channel (with /shorts HTML fallback ONLY if YT_API_KEY wasn't active)
    const updatedChannels = await Promise.all(channels.map(async (ch) => {
      const cid = ch.id || ch.channel_id;
      if (!cid) return ch;

      const existingById = {};
      for (const v of ch.videos || []) if (v && v.id) existingById[v.id] = v;
      const rssById = rssPerChannel[cid] || {};
      const histById = histPerChannel[ch.key] || {};

      let liveSubs = ch.subscribers || 0;
      const scrapedVids = {};

      if (usedApiV3 && apiChannelStats[cid]) {
        liveSubs = apiChannelStats[cid].subscribers;
        if (apiChannelStats[cid].avatar) ch = { ...ch, avatar: apiChannelStats[cid].avatar };
        if (apiChannelStats[cid].title) ch = { ...ch, name: apiChannelStats[cid].title };
      } else if (!usedApiV3) {
        try {
          const shortsRes = await fetch(`https://www.youtube.com/channel/${cid}/shorts`, { headers });
          if (shortsRes.ok) {
            const html = await shortsRes.text();
            const m = html.match(/var ytInitialData = (\{[\s\S]*?\});<\/script>/);
            if (m) {
              const raw = m[1];
              const subM = raw.match(/"content":"([^"]*(?:inscrit|subscriber)[^"]*)"/i);
              if (subM) {
                const parsed = parsePtNumber(subM[1]);
                if (parsed !== null) liveSubs = Math.max(liveSubs, parsed);
              }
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
                      scrapedVids[vid] = { id: vid, title, views: views !== null ? views : 0 };
                    }
                  }
                  if (Array.isArray(node)) for (const item of node) walk(item);
                  else for (const k of Object.keys(node)) walk(node[k]);
                };
                walk(ytData);
              } catch (_) {}
            }
          }
        } catch (_) {}
      }

      const allIds = new Set([...Object.keys(existingById), ...Object.keys(rssById), ...Object.keys(histById), ...Object.keys(scrapedVids)]);
      const mergedVideos = [];

      for (const vid of allIds) {
        const ex = existingById[vid] || {};
        const rs = rssById[vid] || {};
        const hs = histById[vid] || {};
        const sc = scrapedVids[vid] || {};
        const ap = apiVideoStats[vid] || null;

        const isPub = ap ? true : (Object.keys(rs).length > 0 || Object.keys(sc).length > 0 || (Object.keys(ex).length > 0 ? String(ex.privacy || "public").toLowerCase() === "public" : String(hs.privacy || "public").toLowerCase() === "public"));
        const views = ap ? Math.max(ex.views || 0, ap.views) : Math.max(ex.views || 0, rs.views || 0, sc.views || 0);
        const likes = ap ? ap.likes : (ex.likes || 0);
        const comments = ap ? ap.comments : (ex.comments || 0);
        const eng = views > 0 ? Math.round(((likes + comments * 2) / views) * 10000) / 100 : 0;

        mergedVideos.push({
          id: vid,
          channel_key: ch.key,
          channel_name: ch.name,
          channel_color: ch.color || "#38bdf8",
          publish_at: isPub ? null : (ex.publish_at || hs.publish_at || null),
          title: (ap && ap.title) || sc.title || rs.title || ex.title || hs.title || "Short",
          url: `https://youtube.com/shorts/${vid}`,
          thumbnail: ex.thumbnail || `https://i.ytimg.com/vi/${vid}/hqdefault.jpg`,
          published_at: (ap && ap.published_at) || rs.published_at || ex.published_at || hs.published_at || new Date().toISOString(),
          privacy: isPub ? "public" : (ex.privacy || hs.privacy || "private"),
          views,
          likes,
          comments,
          duration_sec: (ap && ap.duration_sec) || ex.duration_sec || 55,
          engagement_pct: eng,
          engagement_rate: eng
        });
      }

      mergedVideos.sort((a, b) => (b.views - a.views) || String(b.published_at).localeCompare(String(a.published_at)));

      const totalViews = mergedVideos.reduce((s, v) => s + (v.views || 0), 0);
      const totalLikes = mergedVideos.reduce((s, v) => s + (v.likes || 0), 0);
      const totalComments = mergedVideos.reduce((s, v) => s + (v.comments || 0), 0);
      const chEng = totalViews > 0 ? Math.round(((totalLikes + totalComments * 2) / totalViews) * 10000) / 100 : 0;

      return {
        ...ch,
        subscribers: liveSubs,
        video_count: mergedVideos.length,
        total_views: totalViews,
        total_likes: totalLikes,
        total_comments: totalComments,
        avg_engagement_pct: chEng,
        engagement_pct: chEng,
        engagement_rate: chEng,
        best_video: mergedVideos[0] || null,
        videos: mergedVideos
      };
    }));

    const allVideos = updatedChannels.flatMap((c) => c.videos || []).sort((a, b) => b.views - a.views);
    const totalViews = updatedChannels.reduce((s, c) => s + (c.total_views || 0), 0);
    const totalSubs = updatedChannels.reduce((s, c) => s + (c.subscribers || 0), 0);
    const totalLikes = updatedChannels.reduce((s, c) => s + (c.total_likes || 0), 0);
    const totalComments = updatedChannels.reduce((s, c) => s + (c.total_comments || 0), 0);
    const netEng = totalViews > 0 ? Math.round(((totalLikes + totalComments * 2) / totalViews) * 10000) / 100 : 0;

    const nowBrt = new Date(Date.now() - 3 * 3600 * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    const brtStr = `${pad(nowBrt.getUTCDate())}/${pad(nowBrt.getUTCMonth() + 1)}/${nowBrt.getUTCFullYear()} ${pad(nowBrt.getUTCHours())}:${pad(nowBrt.getUTCMinutes())}:${pad(nowBrt.getUTCSeconds())}`;


    // 4. Live "Produzindo na Nuvem Agora" (public GitHub Actions runs + smooth % progress + just-posted detection, 0 tokens!)
    let producing = [];
    let producingOk = false;
    try {
      const ghHdrs = { "User-Agent": "ProjetoMegaBrain-Live/1.0", "Accept": "application/vnd.github+json" };
      const runsRes = await fetch("https://api.github.com/repos/redzzz2001/canal-e-se-25d/actions/runs?per_page=8", { headers: ghHdrs });
      if (runsRes.ok) {
        producingOk = true;
        const runsJson = await runsRes.json();
        const nowMs = Date.now();
        const recentWindowMs = 150 * 1000; // 2.5 min window to catch just-finished runs/jobs
        const activeRuns = (runsJson.workflow_runs || []).filter(r => {
          const isFactory = String(r.name || "").includes("Fabrica") || String(r.name || "").includes("Sob Demanda");
          if (!isFactory) return false;
          if (r.status === "in_progress" || r.status === "queued") return true;
          const updMs = r.updated_at ? new Date(r.updated_at).getTime() : 0;
          return r.conclusion === "success" && (nowMs - updMs) <= recentWindowMs;
        }).slice(0, 4);

        const jobBatches = await Promise.all(activeRuns.map(async (run) => {
          const jr = await fetch(`https://api.github.com/repos/redzzz2001/canal-e-se-25d/actions/runs/${run.id}/jobs?per_page=30`, { headers: ghHdrs });
          if (!jr.ok) return [];
          const jj = await jr.json();
          return (jj.jobs || []).filter(j => {
            if (j.status === "in_progress" || j.status === "queued") return true;
            if (j.status === "completed" && j.conclusion === "success" && j.completed_at) {
              const compMs = new Date(j.completed_at).getTime();
              return (nowMs - compMs) <= recentWindowMs;
            }
            return false;
          }).map(j => ({ run, job: j }));
        }));

        const seenIds = new Set();
        for (const entry of jobBatches.flat()) {
          const j = entry.job;
          const jobId = String(j.id || "");
          if (seenIds.has(jobId)) continue;
          seenIds.add(jobId);

          const m = String(j.name || "").match(/\(([^)]+)\)/);
          const knownOnDemand = {
            "51452062778": "pt-BR-feito",
            "51452076183": "pt-BR-negocios",
            "51452087678": "pt-BR-animal",
            "51452101356": "pt-BR-historia",
            "51452114328": "pt-BR-espaco",
            "51452127580": "pt-BR-abrigo",
            "51452140326": "pt-BR-real"
          };
          const chKey = m ? m[1] : (knownOnDemand[String(entry.run.id)] || (String(j.name || "").toLowerCase().includes("reddit") ? "pt-BR-reddit" : "Vídeo Sob Demanda"));

          let percent = 4;
          let stage = "Na fila da nuvem";
          let elapsedSec = 0;
          const startedMs = j.started_at ? new Date(j.started_at).getTime() : nowMs;
          let stepStartMs = startedMs;
          const expectedMins = 18.0;

          if (j.status === "completed") {
            percent = 100;
            stage = "Vídeo postado no YouTube!";
            const compMs = j.completed_at ? new Date(j.completed_at).getTime() : nowMs;
            elapsedSec = Math.max(0, Math.round((compMs - startedMs) / 1000));
          } else if (j.status === "in_progress") {
            elapsedSec = Math.max(0, Math.round((nowMs - startedMs) / 1000));
            const steps = j.steps || [];
            const activeStep = steps.find(s => s.status === "in_progress") || steps[steps.length - 1];
            const sName = String(activeStep?.name || "").toLowerCase();
            stepStartMs = activeStep?.started_at ? new Date(activeStep.started_at).getTime() : startedMs;

            if (sName.includes("checkout") || sName.includes("python")) {
              percent = 8; stage = "Iniciando servidor";
            } else if (sName.includes("ffmpeg") || sName.includes("playwright") || sName.includes("dependen")) {
              percent = 18; stage = "Preparando motor 3D";
            } else if (sName.includes("credenciais") || sName.includes("secrets")) {
              percent = 24; stage = "Conectando YouTube";
            } else if (sName.includes("limpar") || sName.includes("salvar") || sName.includes("commit")) {
              percent = 96; stage = "Finalizando e postando";
            } else {
              const renderMins = Math.max(0, (nowMs - stepStartMs) / 60000);
              percent = Math.min(95, Math.max(25, Math.round((25 + (renderMins / expectedMins) * 70) * 10) / 10));
              stage = renderMins < 2 ? "Escrevendo roteiro + voz IA" : (percent < 85 ? "Renderizando vídeo 3D" : "Enviando pro YouTube");
            }
          }

          producing.push({
            job_id: jobId,
            channel_key: chKey,
            channel_name: chKey,
            status: j.status,
            percent,
            stage,
            elapsed_min: Math.floor(elapsedSec / 60),
            elapsed_sec: elapsedSec,
            started_at_ms: startedMs,
            step_started_at_ms: stepStartMs,
            expected_mins: expectedMins,
            completed_at_ms: j.completed_at ? new Date(j.completed_at).getTime() : null,
            run_url: j.html_url || entry.run.html_url
          });
        }
        producing.sort((a, b) => {
          const rank = (s) => s === "completed" ? 2 : (s === "in_progress" ? 1 : 0);
          return (rank(b.status) - rank(a.status)) || (b.percent - a.percent);
        });
      }
    } catch (_) {}

    return res.status(200).json({
      ...data,
      generated_at: brtStr,
      updated_at: brtStr + (usedApiV3 ? " (Brasília • API Oficial)" : " (Brasília • Ao Vivo)"),
      updated_at_ts: Math.floor(Date.now() / 1000),
      refresh_interval_sec: 30,
      collector_mode: usedApiV3 ? "youtube_api_v3_exact_30s" : "vercel_live_30s",
      totals: {
        ...(data.totals || {}),
        channels_connected: updatedChannels.length,
        channels_total: updatedChannels.length,
        subscribers: totalSubs,
        views: totalViews,
        likes: totalLikes,
        comments: totalComments,
        videos: allVideos.length,
        avg_engagement_pct: netEng,
        engagement_rate: netEng
      },
      best_video_overall: allVideos[0] || null,
      channels: updatedChannels,
      all_videos: allVideos,
      research: research || data.research || null,
      boss: boss || null,
      visual_qc: visual_qc || null,
      voice_casting: voice_casting || null,
      factory: factory.map(({ episodios, ...f }) => ({ ...f, total: (episodios || []).length })),
      v5_ids: v5Ids,
      producing,
      producing_ok: producingOk
    });
  } catch (err) {
    return res.status(500).json({ error: String(err) });
  }
}
