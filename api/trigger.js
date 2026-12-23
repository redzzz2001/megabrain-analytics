export default async function handler(req, res) {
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
    "User-Agent": "ProjetoMegaBrain-Cron/1.0"
  };

  const dispatch = async (wf) => {
    const r = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/${wf}/dispatches`, {
      method: "POST",
      headers: hdrs,
      body: JSON.stringify({ ref: "main" })
    });
    return { workflow: wf, ok: r.ok, status: r.status };
  };

  const jobs = [];
  // On Slot 1 (07:00 BRT), run Pesquisador on odd days (every 2 days) + Turno 1 (15 channels)
  const dayBr = new Date(Date.now() - 3 * 3600 * 1000).getUTCDate();
  if (slot === "1" && dayBr % 2 === 1) {
    jobs.push(dispatch("daily_researcher.yml"));
  }
  jobs.push(dispatch("daily_youtube.yml"));
  jobs.push(dispatch("daily_reddit.yml"));

  const results = await Promise.all(jobs);
  return res.status(200).json({
    ok: results.every(x => x.ok),
    slot,
    triggered_at: new Date().toISOString(),
    results
  });
}
