export default async function handler(req, res) {
  const cronSecret = process.env.CRON_SECRET || "";
  if (cronSecret) {
    const auth = req.headers?.authorization || "";
    if (auth !== `Bearer ${cronSecret}`) {
      return res.status(401).json({ error: "Unauthorized" });
    }
  }

  const token = process.env.GH_DISPATCH_TOKEN || "";
  if (!token) {
    return res.status(500).json({ error: "GH_DISPATCH_TOKEN not set in Vercel Environment Variables" });
  }

  const slot = String(req.query?.slot || "1");
  const repo = "redzzz2001/canal-e-se-25d";
  const hdrs = {
    "Authorization": `Bearer ${token}`,
    "Accept": "application/vnd.github+json",
    "Content-Type": "application/json",
    "User-Agent": "ProjetoMegaBrain-VercelSchedule/2.0"
  };

  // Avoid duplicate dispatches if the same workflow already started in the last 90 min
  const recentlyTriggered = async (wf) => {
    try {
      const r = await fetch(
        `https://api.github.com/repos/${repo}/actions/workflows/${wf}/runs?per_page=1`,
        { headers: hdrs }
      );
      if (!r.ok) return false;
      const d = await r.json();
      const latest = (d.workflow_runs || [])[0];
      if (!latest) return false;
      if (latest.status === "in_progress" || latest.status === "queued") return true;
      const ageMin = (Date.now() - new Date(latest.created_at).getTime()) / 60000;
      return ageMin < 90;
    } catch {
      return false;
    }
  };

  const dispatch = async (wf) => {
    if (await recentlyTriggered(wf)) {
      return { workflow: wf, ok: true, skipped: true, reason: "already_running_or_recent" };
    }
    const r = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/${wf}/dispatches`, {
      method: "POST",
      headers: hdrs,
      body: JSON.stringify({ ref: "main" })
    });
    return { workflow: wf, ok: r.ok, status: r.status };
  };

  const jobs = [];
  // Slot 1 (06:45 BRT): run Pesquisador on odd days (every 2 days) + Turno 1 (15 channels)
  const dayBr = new Date(Date.now() - 3 * 3600 * 1000).getUTCDate();
  if (slot === "1" && dayBr % 2 === 1) {
    jobs.push(dispatch("daily_researcher.yml"));
  }
  jobs.push(dispatch("daily_youtube.yml"));
  jobs.push(dispatch("daily_reddit.yml"));

  const results = await Promise.all(jobs);
  return res.status(200).json({
    ok: results.every((x) => x.ok),
    slot,
    triggered_at: new Date().toISOString(),
    results
  });
}
