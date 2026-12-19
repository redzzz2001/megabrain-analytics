#!/usr/bin/env python3
"""
Coletor Multi-Canal + Juiz (Agente Analista Global) — 09_dashboard_collector.py
1. Coleta estatísticas ao vivo de TODOS os 6 canais via YouTube Data API v3:
   - Inscritos, Views totais, Vídeos, Avatar, Todos os vídeos com views/likes/comentários/engajamento
   - Melhor vídeo de cada canal + Melhor vídeo GERAL entre todos os canais
2. Envia o panorama consolidado para o JUIZ (Agente Analista via Gemini) gerar:
   - Veredito geral da rede, ranking de canais, padrões vencedores, o que evitar e diretrizes
3. Salva `dashboard/dashboard_data.json` (para o site) e atualiza `data/analyst_insights.json`
   (lido automaticamente pelo Caçador e Roteirista nos próximos vídeos!).
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import re
import sys
from pathlib import Path

PIPE_DIR = Path(__file__).resolve().parent
ENGINE_DIR = PIPE_DIR.parent
WORKSPACE_DIR = ENGINE_DIR.parent
DASHBOARD_DIR = WORKSPACE_DIR / "dashboard"

sys.path.insert(0, str(PIPE_DIR))
from common import DATA_DIR, call_gemini_json, log_line

CHANNELS_REGISTRY = [
    {"key": "pt-BR-corpo", "label": "CORPO EXPLICADO", "schedule": "10:30", "color": "#22d3ee"},
    {"key": "pt-BR", "label": "E se...", "schedule": "12:00", "color": "#f59e0b"},
    {"key": "pt-BR-sobreviver", "label": "Manual Do Perigo", "schedule": "15:00", "color": "#eab308"},
    {"key": "pt-BR-reddit", "label": "Rei Do Reddit", "schedule": "16:30", "color": "#a855f7"},
    {"key": "pt-BR-negocios", "label": "JOGADA BILIONÁRIA", "schedule": "17:00", "color": "#22c55e"},
    {"key": "pt-BR-real", "label": "ISSO ACONTECEU", "schedule": "18:00", "color": "#ef4444"},
]


def _load_upload_mod():
    spec = importlib.util.spec_from_file_location("yt_upload", PIPE_DIR / "05_youtube_upload.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def parse_iso_duration(iso_dur: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso_dur or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def collect_channel(up_mod, ch_meta: dict) -> dict:
    key = ch_meta["key"]
    creds = up_mod.get_channel_credentials(key, interactive=False)
    if creds is None:
        return {
            "key": key,
            "name": ch_meta["label"],
            "schedule": ch_meta["schedule"],
            "color": ch_meta["color"],
            "connected": False,
            "subscribers": 0,
            "total_views": 0,
            "video_count": 0,
            "total_likes": 0,
            "total_comments": 0,
            "avg_engagement_pct": 0.0,
            "avatar": "",
            "best_video": None,
            "videos": [],
        }

    from googleapiclient.discovery import build

    yt = build("youtube", "v3", credentials=creds)
    mine = yt.channels().list(part="snippet,contentDetails,statistics", mine=True).execute()
    items = mine.get("items") or []
    if not items:
        return {**ch_meta, "name": ch_meta["label"], "connected": False, "videos": []}

    ch = items[0]
    snippet = ch.get("snippet", {})
    stats = ch.get("statistics", {})
    uploads_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    avatar = (snippet.get("thumbnails", {}).get("medium") or snippet.get("thumbnails", {}).get("default") or {}).get("url", "")

    pl_items = yt.playlistItems().list(part="contentDetails", playlistId=uploads_pl, maxResults=50).execute().get("items", [])
    vids_ids = [it["contentDetails"]["videoId"] for it in pl_items]

    videos: list[dict] = []
    if vids_ids:
        v_resp = yt.videos().list(
            part="snippet,statistics,contentDetails,status",
            id=",".join(vids_ids[:50]),
        ).execute()
        for v in v_resp.get("items", []):
            vst = v.get("statistics", {})
            vsn = v.get("snippet", {})
            status_obj = v.get("status", {})
            views = int(vst.get("viewCount", 0))
            likes = int(vst.get("likeCount", 0))
            comments = int(vst.get("commentCount", 0))
            eng = round(((likes + comments * 2) / max(1, views)) * 100, 2) if views > 0 else 0.0
            thumb = (vsn.get("thumbnails", {}).get("high") or vsn.get("thumbnails", {}).get("medium") or {}).get("url", "")
            videos.append(
                {
                    "id": v["id"],
                    "channel_key": key,
                    "channel_name": snippet.get("title") or ch_meta["label"],
                    "channel_color": ch_meta["color"],
                    "title": vsn.get("title", ""),
                    "url": f"https://youtu.be/{v['id']}",
                    "thumbnail": thumb,
                    "published_at": vsn.get("publishedAt", ""),
                    "publish_at": status_obj.get("publishAt"),
                    "privacy": status_obj.get("privacyStatus", ""),
                    "duration_sec": parse_iso_duration(v.get("contentDetails", {}).get("duration", "")),
                    "views": views,
                    "likes": likes,
                    "comments": comments,
                    "engagement_pct": eng,
                }
            )

    videos.sort(key=lambda x: (x["views"], x["likes"], x["published_at"]), reverse=True)
    total_likes = sum(v["likes"] for v in videos)
    total_comments = sum(v["comments"] for v in videos)
    total_video_views = sum(v["views"] for v in videos)
    ch_views = max(int(stats.get("viewCount", 0)), total_video_views)
    avg_eng = round(((total_likes + total_comments * 2) / max(1, ch_views)) * 100, 2) if ch_views > 0 else 0.0

    return {
        "key": key,
        "id": ch["id"],
        "name": snippet.get("title") or ch_meta["label"],
        "handle": snippet.get("customUrl", ""),
        "schedule": ch_meta["schedule"],
        "color": ch_meta["color"],
        "connected": True,
        "avatar": avatar,
        "subscribers": int(stats.get("subscriberCount", 0)),
        "total_views": ch_views,
        "video_count": max(int(stats.get("videoCount", 0)), len(videos)),
        "total_likes": total_likes,
        "total_comments": total_comments,
        "avg_engagement_pct": avg_eng,
        "best_video": videos[0] if videos else None,
        "videos": videos,
    }


def update_views_timeseries(all_videos: list[dict], tz_br) -> dict:
    """Registra pontos de crescimento de views por horário (Brasília) para o Juiz detectar o pico real."""
    ts_path = DATA_DIR / "views_timeseries.json"
    try:
        ts_data = json.loads(ts_path.read_text(encoding="utf-8")) if ts_path.exists() else {"videos": {}}
    except Exception:
        ts_data = {"videos": {}}

    now_br = datetime.datetime.now(tz_br)
    now_iso = now_br.isoformat(timespec="minutes")
    hour_br = now_br.hour

    for v in all_videos:
        if v.get("privacy") != "public":
            continue
        vid = v["id"]
        entry = ts_data["videos"].setdefault(
            vid,
            {
                "channel_key": v["channel_key"],
                "channel_name": v["channel_name"],
                "title": v["title"],
                "published_at": v["published_at"],
                "points": [],
            },
        )
        pts = entry["points"]
        # Evita duplicar ponto na mesma hora exata
        if not pts or pts[-1].get("ts") != now_iso:
            pts.append({"ts": now_iso, "hour_br": hour_br, "views": v["views"]})
            entry["points"] = pts[-60:]  # Mantém últimos 60 pontos por vídeo

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ts_path.write_text(json.dumps(ts_data, indent=2, ensure_ascii=False), encoding="utf-8")

    # Calcula crescimento (delta de views) por faixa horária para cada canal
    growth_by_channel: dict[str, dict[str, int]] = {}
    for entry in ts_data["videos"].values():
        ch_name = entry.get("channel_name", "?")
        buckets = growth_by_channel.setdefault(ch_name, {"manha_06_12": 0, "tarde_12_18": 0, "noite_18_24": 0})
        pts = entry.get("points", [])
        for i in range(1, len(pts)):
            delta = max(0, int(pts[i]["views"]) - int(pts[i - 1]["views"]))
            h = int(pts[i].get("hour_br", 12))
            if 6 <= h < 12:
                buckets["manha_06_12"] += delta
            elif 12 <= h < 18:
                buckets["tarde_12_18"] += delta
            else:
                buckets["noite_18_24"] += delta
    return growth_by_channel


def run_judge(channels_data: list[dict], all_videos: list[dict], growth_by_channel: dict) -> dict:
    """O JUIZ (Agente Analista Global) avalia todos os canais, curva de crescimento por horário e gera veredito + horários ideais."""
    summary_for_ai = [
        {
            "canal": c["name"],
            "conectado": c["connected"],
            "inscritos": c["subscribers"],
            "views_totais": c["total_views"],
            "videos": c["video_count"],
            "likes": c["total_likes"],
            "comentarios": c["total_comments"],
            "engajamento_pct": c["avg_engagement_pct"],
            "melhor_video": c["best_video"]["title"] if c.get("best_video") else None,
            "melhor_video_views": c["best_video"]["views"] if c.get("best_video") else 0,
        }
        for c in channels_data
    ]

    top_vids = [
        {
            "canal": v["channel_name"],
            "titulo": v["title"],
            "views": v["views"],
            "likes": v["likes"],
            "comentarios": v["comments"],
            "engajamento_pct": v["engagement_pct"],
            "duracao_seg": v["duration_sec"],
            "status": v["privacy"],
        }
        for v in all_videos[:15]
    ]

    prompt = f"""
Você é o JUIZ (Agente Analista Estratégico) de uma rede automatizada de canais no YouTube Shorts no Brasil.
Analise os dados REAIS ao vivo de TODOS os canais abaixo:

RESUMO DOS CANAIS:
{json.dumps(summary_for_ai, ensure_ascii=False, indent=2)}

TOP VÍDEOS DA REDE:
{json.dumps(top_vids, ensure_ascii=False, indent=2)}

CRESCIMENTO REAL DE VIEWS POR FAIXA HORÁRIA (Brasília):
{json.dumps(growth_by_channel, ensure_ascii=False, indent=2)}

Dê um veredito semanal completo, direto, honesto e prático em Português do Brasil (geral da rede + o que mudar e melhorar em CADA canal + sugestão de melhor horário HH:MM entre 09:00 e 21:00 baseado na curva de crescimento).
Responda EXCLUSIVAMENTE em JSON válido:
{{
  "verdict_headline": "Frase curta de impacto resumindo o desempenho da semana",
  "champion_channel": "Nome do canal campeão da semana",
  "score_network": 82,
  "winning_patterns": ["padrão vencedor 1", "padrão vencedor 2", "padrão vencedor 3"],
  "avoid_patterns": ["o que parar de fazer 1", "o que parar de fazer 2"],
  "next_week_directives": "Diretriz objetiva (2-3 frases) que os robôs vão aplicar automaticamente nos roteiros da próxima semana.",
  "action_items": ["mudança prática 1", "mudança prática 2", "mudança prática 3"],
  "per_channel": {{
    "CORPO EXPLICADO": "Veredito curto e o que melhorar neste canal",
    "E se...": "Veredito curto e o que melhorar neste canal",
    "Manual Do Perigo": "Veredito curto e o que melhorar neste canal",
    "Rei Do Reddit": "Veredito curto e o que melhorar neste canal",
    "JOGADA BILIONÁRIA": "Veredito curto e o que melhorar neste canal",
    "ISSO ACONTECEU": "Veredito curto e o que melhorar neste canal"
  }},
  "recommended_schedules": {{
    "pt-BR-corpo": {{"hour": 10, "minute": 30, "reason": "motivo curto baseado nos dados"}},
    "pt-BR": {{"hour": 10, "minute": 0, "reason": "motivo curto baseado nos dados"}},
    "pt-BR-sobreviver": {{"hour": 15, "minute": 0, "reason": "motivo curto baseado nos dados"}},
    "pt-BR-reddit": {{"hour": 16, "minute": 30, "reason": "motivo curto baseado nos dados"}},
    "pt-BR-negocios": {{"hour": 17, "minute": 0, "reason": "motivo curto baseado nos dados"}},
    "pt-BR-real": {{"hour": 18, "minute": 0, "reason": "motivo curto baseado nos dados"}}
  }}
}}
"""
    try:
        judge = call_gemini_json(prompt, temperature=0.4)
    except Exception as e:
        log_line("JUDGE", f"Fallback do Juiz (erro Gemini: {e})", "WARN")
        judge = {
            "verdict_headline": "Rede operando com dados coletados ao vivo — aguardando mais vídeos publicados.",
            "champion_channel": channels_data[0]["name"] if channels_data else "Rei Do Reddit",
            "score_network": 75,
            "winning_patterns": [
                "Ganchos fortes nos primeiros 2 segundos com conflito imediato",
                "Publicação 1-2h antes do pico de audiência",
                "Legendas dinâmicas e ritmo acelerado",
            ],
            "avoid_patterns": ["Introduções lentas", "Títulos genéricos sem curiosidade"],
            "next_week_directives": "Manter constância diária nos 6 canais, testar micro-viradas a cada 15s e focar em títulos de alta curiosidade.",
            "action_items": [
                "Monitorar taxa de permanência (Stayed to watch) acima de 70%",
                "Conectar todos os 6 canais na nuvem",
                "Comparar desempenho entre vídeos de 60s e 2m",
            ],
        }

    judge["updated_at"] = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M")
    return judge


def main() -> int:
    log_line("DASHBOARD", "=== COLETANDO ANALYTICS AO VIVO DE TODOS OS CANAIS ===")
    up_mod = _load_upload_mod()

    channels_data = []
    all_videos = []
    for ch_meta in CHANNELS_REGISTRY:
        try:
            c = collect_channel(up_mod, ch_meta)
            channels_data.append(c)
            all_videos.extend(c.get("videos", []))
            log_line("DASHBOARD", f"[{c['name']}] conectado={c['connected']} | views={c['total_views']} | subs={c['subscribers']} | videos={c['video_count']}")
        except Exception as e:
            log_line("DASHBOARD", f"Erro ao coletar {ch_meta['label']}: {e}", "WARN")

    all_videos.sort(key=lambda x: (x["views"], x["likes"], x["published_at"]), reverse=True)
    totals = {
        "channels_connected": sum(1 for c in channels_data if c["connected"]),
        "channels_total": len(channels_data),
        "subscribers": sum(c["subscribers"] for c in channels_data),
        "views": sum(c["total_views"] for c in channels_data),
        "likes": sum(c["total_likes"] for c in channels_data),
        "comments": sum(c["total_comments"] for c in channels_data),
        "videos": sum(c["video_count"] for c in channels_data),
    }
    totals["avg_engagement_pct"] = (
        round(((totals["likes"] + totals["comments"] * 2) / max(1, totals["views"])) * 100, 2)
        if totals["views"] > 0
        else 0.0
    )

    tz_br = datetime.timezone(datetime.timedelta(hours=-3))
    growth_by_channel = update_views_timeseries(all_videos, tz_br)
    judge = run_judge(channels_data, all_videos, growth_by_channel)

    dashboard_payload = {
        "updated_at": datetime.datetime.now(tz_br).strftime("%d/%m/%Y %H:%M (Brasília)"),
        "totals": totals,
        "best_video_overall": all_videos[0] if all_videos else None,
        "channels": channels_data,
        "all_videos": all_videos,
        "growth_by_channel": growth_by_channel,
        "judge": judge,
    }

    # Trava anti-ruído + versionamento de backup antes de sobrescrever analyst_insights.json
    published_with_views = [v for v in all_videos if v.get("views", 0) > 0]
    has_enough_data = (len(published_with_views) >= 5) and (totals["views"] >= 500)
    judge["mode"] = "active_optimization" if has_enough_data else "observation"
    judge["min_data_rule"] = f"{len(published_with_views)}/5 vídeos com views | {totals['views']}/500 views"

    DASHBOARD_DIR.mkdir(parents=True, exist_ok=True)
    out_dash = DASHBOARD_DIR / "dashboard_data.json"
    out_dash.write_text(json.dumps(dashboard_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    insights_file = DATA_DIR / "analyst_insights.json"
    if has_enough_data:
        # Versionamento: salva backup do arquivo anterior antes de atualizar
        if insights_file.exists():
            hist_dir = DATA_DIR / "insights_history"
            hist_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now(tz_br).strftime("%Y-%m-%d_%H%M")
            (hist_dir / f"analyst_insights_{stamp}.json").write_text(
                insights_file.read_text(encoding="utf-8"), encoding="utf-8"
            )
        insights_file.write_text(json.dumps(judge, indent=2, ensure_ascii=False), encoding="utf-8")

        # Auto-ajusta horários no channels.json (com backup) baseado na curva real de views
        rec_sched = judge.get("recommended_schedules") or {}
        ch_cfg_path = ENGINE_DIR / "config" / "channels.json"
        if rec_sched and ch_cfg_path.exists():
            hist_dir = DATA_DIR / "insights_history"
            hist_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now(tz_br).strftime("%Y-%m-%d_%H%M")
            (hist_dir / f"channels_backup_{stamp}.json").write_text(
                ch_cfg_path.read_text(encoding="utf-8"), encoding="utf-8"
            )
            ch_cfg = json.loads(ch_cfg_path.read_text(encoding="utf-8"))
            changed = 0
            for ckey, rec in rec_sched.items():
                if ckey in ch_cfg.get("channels", {}) and isinstance(rec, dict):
                    h = int(rec.get("hour", 12))
                    m = int(rec.get("minute", 0))
                    if 9 <= h <= 21 and 0 <= m <= 59:
                        ch_cfg["channels"][ckey]["schedule_hour_local"] = h
                        ch_cfg["channels"][ckey]["schedule_minute_local"] = m
                        changed += 1
            if changed:
                ch_cfg_path.write_text(json.dumps(ch_cfg, indent=2, ensure_ascii=False), encoding="utf-8")
                log_line("DASHBOARD", f"Juiz otimizou horários de {changed} canais em channels.json (backup salvo).")

        log_line("DASHBOARD", "Juiz em MODO ATIVO: backup salvo e analyst_insights.json atualizado.")
    else:
        log_line(
            "DASHBOARD",
            f"Juiz em MODO OBSERVAÇÃO ({judge['min_data_rule']}): dashboard atualizado, prompts preservados contra ruído.",
        )

    log_line("DASHBOARD", f"Dashboard atualizado: {totals['views']} views totais | {totals['videos']} vídeos | Juiz OK!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
