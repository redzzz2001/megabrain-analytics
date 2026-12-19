#!/usr/bin/env python3
"""
Coletor Diário Zero-Cota via Playwright (pipeline/10_playwright_collector.py)
- Abre as páginas públicas dos 6 canais no YouTube usando Playwright (0 unidades de cota da API!)
- Coleta inscritos reais, vídeos efetivamente postados (públicos), views exatas, likes, comentários e duração
- Calcula o crescimento diário (deltas vs último snapshot)
- Gera o "Resumo do Dia" (tudo o que aconteceu nas últimas 24h)
- Atualiza dashboard/dashboard_data.json (preservando o Veredito do Juiz Semanal)
"""

from __future__ import annotations

import datetime
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

PIPE_DIR = Path(__file__).resolve().parent
ROOT_DIR = PIPE_DIR.parent
WORKSPACE_DIR = ROOT_DIR.parent
DASHBOARD_DATA_PATH = Path(__file__).resolve().parent / "dashboard_data.json"
SNAPSHOTS_PATH = Path(__file__).resolve().parent / "daily_snapshots.json"

import os, urllib.request
def log_line(tag, msg, level='INFO'):
    print(f'[{level}] [{tag}] {msg}', flush=True)
def call_gemini_json(prompt, temperature=0.4):
    key = os.getenv('GEMINI_API_KEY', '').strip()
    if not key:
        raise RuntimeError('No GEMINI_API_KEY')
    url = f'https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={key}'
    body = json.dumps({'contents': [{'parts': [{'text': prompt}]}], 'generationConfig': {'temperature': temperature, 'responseMimeType': 'application/json'}}).encode()
    req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.loads(r.read().decode())
    txt = data['candidates'][0]['content']['parts'][0]['text']
    return json.loads(txt)

BRT = datetime.timezone(datetime.timedelta(hours=-3))


def parse_compact_number(text: str | int | None) -> int:
    if text is None:
        return 0
    if isinstance(text, (int, float)):
        return int(text)
    s = str(text).strip().lower()
    if not s:
        return 0
    # Ex: "like this video along with 14 other people" -> 14
    m_along = re.search(r"along with\s+([\d.,]+)", s)
    if m_along:
        return int(re.sub(r"[^\d]", "", m_along.group(1)) or 0)
    # Remove labels
    s = s.replace("subscribers", "").replace("subscriber", "").replace("inscritos", "").replace("inscrito", "")
    s = s.replace("views", "").replace("visualizações", "").replace("likes", "").replace("gostei", "").strip()
    m = re.search(r"([\d.,]+)\s*(k|m|b|mil|mi)?", s)
    if not m:
        return 0
    num_str = m.group(1)
    suffix = (m.group(2) or "").lower()
    if suffix in ("k", "mil"):
        val = float(num_str.replace(",", "."))
        return int(round(val * 1_000))
    if suffix in ("m", "mi"):
        val = float(num_str.replace(",", "."))
        return int(round(val * 1_000_000))
    if suffix == "b":
        val = float(num_str.replace(",", "."))
        return int(round(val * 1_000_000_000))
    digits = re.sub(r"[^\d]", "", num_str)
    return int(digits) if digits else 0


def _extract_channel_page(page, channel_id: str) -> tuple[int, list[str]]:
    """Visita /shorts e /videos do canal e retorna (subscribers, [video_ids])."""
    video_ids: list[str] = []
    seen: set[str] = set()
    subscribers = 0

    for tab in ("shorts", "videos"):
        url = f"https://www.youtube.com/channel/{channel_id}/{tab}?hl=en"
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1800)
            data = page.evaluate("() => window.ytInitialData || null")
            if not data:
                continue

            raw_str = json.dumps(data, ensure_ascii=False)

            # 1. Inscritos no header (vários formatos do YouTube)
            if subscribers == 0:
                sub_patterns = [
                    r'"subscriberCountText":\s*\{"simpleText":\s*"([^"]+)"',
                    r'"content":\s*"([\d.,]+\s*[KMBkmb]?\s*subscribers?)"',
                    r'"content":\s*"([\d.,]+\s*(?:mil|mi)?\s*inscritos?)"',
                ]
                for pat in sub_patterns:
                    m = re.search(pat, raw_str, flags=re.IGNORECASE)
                    if m:
                        subscribers = parse_compact_number(m.group(1))
                        break

            # 2. IDs dos vídeos públicos listados na aba
            # Shorts: entityId "shorts-shelf-item-VIDEOID" ou videoId dentro de onTap/reelWatchEndpoint
            for pat in (
                r'"reelWatchEndpoint":\s*\{"videoId":\s*"([A-Za-z0-9_-]{11})"',
                r'"videoRenderer":\s*\{"videoId":\s*"([A-Za-z0-9_-]{11})"',
                r'"shortsLockupViewModel".*?"videoId":\s*"([A-Za-z0-9_-]{11})"',
            ):
                for vid in re.findall(pat, raw_str):
                    if vid not in seen:
                        seen.add(vid)
                        video_ids.append(vid)
        except Exception as e:
            log_line("PW_COLLECTOR", f"Aviso ao ler /{tab} de {channel_id}: {e}", "WARN")

    return subscribers, video_ids[:20]


def _extract_video_details(page, video_id: str) -> dict[str, Any] | None:
    """Abre /watch?v=ID e extrai views exatas, likes, comentários, duração e data de publicação."""
    url = f"https://www.youtube.com/watch?v={video_id}&hl=en"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
        payload = page.evaluate(
            """() => ({
                player: window.ytInitialPlayerResponse || null,
                data: window.ytInitialData || null
            })"""
        )
        player = payload.get("player") or {}
        data = payload.get("data") or {}

        playability = (player.get("playabilityStatus") or {}).get("status", "")
        if playability and playability.upper() not in ("OK", "LIVE_STREAM_OFFLINE"):
            return None

        vd = player.get("videoDetails") or {}
        if not vd.get("videoId"):
            return None

        title = vd.get("title") or f"Vídeo {video_id}"
        views = parse_compact_number(vd.get("viewCount"))
        duration_sec = int(vd.get("lengthSeconds") or 0)
        micro = (player.get("microformat") or {}).get("playerMicroformatRenderer") or {}
        published_at = micro.get("publishDate") or micro.get("uploadDate") or ""

        # Extrair Likes e Comentários do ytInitialData
        raw_data = json.dumps(data, ensure_ascii=False)
        likes = 0
        for pat in (
            r'"likeStatusEntity".*?"likeCount":\s*(\d+)',
            r'"accessibilityText":\s*"like this video along with ([\d.,]+) other',
            r'"toggledText":\s*\{"accessibility":\s*\{"accessibilityData":\s*\{"label":\s*"([\d.,]+)\s*likes?"',
            r'"defaultText":\s*\{"accessibility":\s*\{"accessibilityData":\s*\{"label":\s*"([\d.,]+)\s*likes?"',
            r'"factoid":\s*\{"factoidRenderer":\s*\{"value":\s*\{"simpleText":\s*"([\d.,KMBkmb]+)"\},\s*"label":\s*\{"simpleText":\s*"Likes?"',
            r'"likeButtonViewModel".*?"title":\s*"([\d.,KMBkmb]+)"',
        ):
            m = re.search(pat, raw_data, flags=re.IGNORECASE)
            if m:
                likes = parse_compact_number(m.group(1))
                if likes > 0:
                    break

        comments = 0
        for pat in (
            r'"commentCount":\s*\{"simpleText":\s*"([\d.,KMBkmb]+)"',
            r'"contextualInfo":\s*\{"runs":\s*\[\{"text":\s*"([\d.,KMBkmb]+)"\}\]',
        ):
            m = re.search(pat, raw_data, flags=re.IGNORECASE)
            if m:
                comments = parse_compact_number(m.group(1))
                if comments > 0:
                    break

        engagement_pct = round(((likes + comments) / views) * 100, 2) if views > 0 else 0.0
        return {
            "id": video_id,
            "title": title,
            "url": f"https://youtu.be/{video_id}",
            "thumbnail": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            "published_at": published_at,
            "publish_at": None,
            "privacy": "public",
            "duration_sec": duration_sec,
            "views": views,
            "likes": likes,
            "comments": comments,
            "engagement_pct": engagement_pct,
        }
    except Exception as e:
        log_line("PW_COLLECTOR", f"Erro ao coletar vídeo {video_id}: {e}", "WARN")
        return None


def _build_daily_summary(
    totals: dict[str, Any],
    prev_snap: dict[str, Any] | None,
    channels_out: list[dict[str, Any]],
    all_videos: list[dict[str, Any]],
    new_videos: list[dict[str, Any]],
) -> dict[str, Any]:
    now_brt = datetime.datetime.now(BRT)
    prev_totals = (prev_snap or {}).get("totals") or {}
    delta_views = max(0, totals["views"] - int(prev_totals.get("views", 0))) if prev_snap else totals["views"]
    delta_likes = max(0, totals["likes"] - int(prev_totals.get("likes", 0))) if prev_snap else totals["likes"]
    delta_subs = max(0, totals["subscribers"] - int(prev_totals.get("subscribers", 0))) if prev_snap else totals["subscribers"]

    best_today = max(all_videos, key=lambda v: v.get("views", 0), default=None)
    active_channels = [c["name"] for c in channels_out if c["video_count"] > 0]
    inactive_channels = [c["name"] for c in channels_out if c["video_count"] == 0]

    # Tenta resumo inteligente via Gemini (com fallback determinístico instantâneo)
    headline = f"Rede soma {totals['views']} views, {totals['likes']} likes e {totals['subscribers']} inscritos em {totals['videos']} vídeos publicados."
    highlights = [
        f"Crescimento desde a última coleta: +{delta_views} views, +{delta_likes} likes e +{delta_subs} inscritos.",
        f"{len(new_videos)} vídeo(s) novo(s) detectado(s) hoje no YouTube." if new_videos else "Nenhum vídeo novo detectado desde a última coleta.",
        f"Destaque geral: '{best_today['title']}' ({best_today['channel_name']}) com {best_today['views']} views e {best_today['likes']} likes." if best_today else "Aguardando primeiros vídeos públicos.",
    ]
    if inactive_channels:
        highlights.append(f"Canais aguardando primeiro vídeo público: {', '.join(inactive_channels)}.")

    try:
        prompt = f"""
Você é o Agente Resumo Diário do painel Mega Brain Analytics.
Gere um resumo curto, direto e motivador em Português do Brasil do que aconteceu HOJE ({now_brt.strftime('%d/%m/%Y')}) nos 6 canais do YouTube.
DADOS REAIS COLETADOS AGORA VIA PLAYWRIGHT:
- Totais: {json.dumps(totals, ensure_ascii=False)}
- Crescimento (delta vs coleta anterior): +{delta_views} views, +{delta_likes} likes, +{delta_subs} inscritos
- Vídeos novos detectados hoje: {json.dumps([{'canal': v['channel_name'], 'titulo': v['title'], 'views': v['views'], 'likes': v['likes']} for v in new_videos], ensure_ascii=False)}
- Canais: {json.dumps([{'nome': c['name'], 'inscritos': c['subscribers'], 'videos': c['video_count'], 'views': c['total_views'], 'likes': c['total_likes']} for c in channels_out], ensure_ascii=False)}

Responda EXCLUSIVAMENTE em JSON válido:
{{
  "headline": "Frase curta de 1 linha resumindo o dia",
  "highlights": ["Ponto 1 curto", "Ponto 2 curto", "Ponto 3 curto", "Ponto 4 curto (opcional)"]
}}
"""
        ai_res = call_gemini_json(prompt, temperature=0.4)
        if isinstance(ai_res, dict) and ai_res.get("headline") and ai_res.get("highlights"):
            headline = str(ai_res["headline"])
            highlights = [str(x) for x in ai_res["highlights"][:5]]
    except Exception as e:
        log_line("PW_COLLECTOR", f"Resumo Gemini indisponível, usando resumo determinístico: {e}", "WARN")

    return {
        "date": now_brt.strftime("%d/%m/%Y"),
        "updated_at": now_brt.strftime("%d/%m/%Y %H:%M (Brasília)"),
        "source": "Playwright (0 cota API)",
        "delta_views": delta_views,
        "delta_likes": delta_likes,
        "delta_subscribers": delta_subs,
        "new_videos_count": len(new_videos),
        "new_videos": [
            {
                "id": v["id"],
                "title": v["title"],
                "channel_name": v["channel_name"],
                "channel_color": v["channel_color"],
                "url": v["url"],
                "views": v["views"],
                "likes": v["likes"],
            }
            for v in new_videos
        ],
        "headline": headline,
        "highlights": highlights,
        "active_channels": active_channels,
        "inactive_channels": inactive_channels,
    }


def collect_via_playwright() -> dict[str, Any]:
    if not DASHBOARD_DATA_PATH.exists():
        raise FileNotFoundError(f"Arquivo base não encontrado: {DASHBOARD_DATA_PATH}")

    existing = json.loads(DASHBOARD_DATA_PATH.read_text(encoding="utf-8"))
    base_channels = existing.get("channels") or []

    # Carrega snapshots anteriores para delta diário e detecção de vídeos novos
    snapshots: list[dict[str, Any]] = []
    if SNAPSHOTS_PATH.exists():
        try:
            snapshots = json.loads(SNAPSHOTS_PATH.read_text(encoding="utf-8"))
        except Exception:
            snapshots = []
    prev_snap = snapshots[-1] if snapshots else None
    prev_video_ids = set((prev_snap or {}).get("video_ids") or [v.get("id") for v in existing.get("all_videos", []) if v.get("privacy") == "public"])

    log_line("PW_COLLECTOR", f"Iniciando coleta zero-cota via Playwright em {len(base_channels)} canais...")

    channels_out: list[dict[str, Any]] = []
    all_videos: list[dict[str, Any]] = []
    new_videos: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            locale="en-US",
            viewport={"width": 1280, "height": 800},
        )
        # Cookie SOCS pula o banner de consentimento do YouTube na Europa/servidores cloud
        context.add_cookies(
            [
                {
                    "name": "SOCS",
                    "value": "CAESHAgBEhJnd3NfMjAyMzA4MTAtMF9SQzIaAmVuIAEaBgiAo_CmBg",
                    "domain": ".youtube.com",
                    "path": "/",
                }
            ]
        )
        page = context.new_page()

        for ch in base_channels:
            ch_id = ch.get("id", "")
            ch_name = ch.get("name", ch.get("key", ""))
            ch_key = ch.get("key", "")
            ch_color = ch.get("color", "#3b82f6")
            log_line("PW_COLLECTOR", f"Coletando [{ch_name}] ({ch_id})...")

            subs, vid_ids = _extract_channel_page(page, ch_id)
            if subs == 0 and ch.get("subscribers"):
                # Mantém último conhecido apenas se o header não retornou número
                subs = int(ch.get("subscribers", 0))

            ch_videos: list[dict[str, Any]] = []
            for vid in vid_ids:
                info = _extract_video_details(page, vid)
                if not info:
                    continue
                info["channel_key"] = ch_key
                info["channel_name"] = ch_name
                info["channel_color"] = ch_color
                ch_videos.append(info)
                all_videos.append(info)
                if vid not in prev_video_ids:
                    new_videos.append(info)

            ch_videos.sort(key=lambda v: v["views"], reverse=True)
            tot_views = sum(v["views"] for v in ch_videos)
            tot_likes = sum(v["likes"] for v in ch_videos)
            tot_comments = sum(v["comments"] for v in ch_videos)
            avg_eng = round(((tot_likes + tot_comments) / tot_views) * 100, 2) if tot_views > 0 else 0.0

            ch_obj = {
                "key": ch_key,
                "id": ch_id,
                "name": ch_name,
                "handle": ch.get("handle", ""),
                "schedule": ch.get("schedule", ""),
                "color": ch_color,
                "connected": True,
                "avatar": ch.get("avatar", ""),
                "subscribers": subs,
                "total_views": tot_views,
                "video_count": len(ch_videos),
                "total_likes": tot_likes,
                "total_comments": tot_comments,
                "avg_engagement_pct": avg_eng,
                "best_video": ch_videos[0] if ch_videos else None,
                "videos": ch_videos,
            }
            channels_out.append(ch_obj)
            log_line(
                "PW_COLLECTOR",
                f"  -> {ch_name}: {subs} inscritos | {len(ch_videos)} vídeos públicos | {tot_views} views | {tot_likes} likes",
            )

        browser.close()

    all_videos.sort(key=lambda v: v["views"], reverse=True)
    pub_ids = {v["id"] for v in all_videos}

    # Mantém apenas vídeos agendados futuros que ainda não foram publicados
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    upcoming_kept = []
    for uv in existing.get("upcoming_videos", []):
        if uv.get("id") in pub_ids:
            continue
        pat = uv.get("publish_at")
        if pat:
            try:
                dt = datetime.datetime.fromisoformat(pat.replace("Z", "+00:00"))
                if dt > now_utc:
                    upcoming_kept.append(uv)
            except Exception:
                pass

    totals = {
        "channels_connected": len(channels_out),
        "channels_total": len(channels_out),
        "subscribers": sum(c["subscribers"] for c in channels_out),
        "views": sum(c["total_views"] for c in channels_out),
        "likes": sum(c["total_likes"] for c in channels_out),
        "comments": sum(c["total_comments"] for c in channels_out),
        "videos": len(all_videos),
        "avg_engagement_pct": round(
            ((sum(c["total_likes"] for c in channels_out) + sum(c["total_comments"] for c in channels_out))
             / sum(c["total_views"] for c in channels_out)) * 100,
            2,
        )
        if sum(c["total_views"] for c in channels_out) > 0
        else 0.0,
    }

    now_brt = datetime.datetime.now(BRT)
    today_str = now_brt.strftime("%d/%m/%Y")
    existing_summary = existing.get("daily_summary") or {}
    # Gera o Resumo do Dia apenas 1x por dia (às 21h BRT, ou se ainda não existir nenhum resumo)
    should_update_summary = (
        not existing_summary
        or (now_brt.hour == 21 and existing_summary.get("finalized_date") != today_str)
    )

    if should_update_summary:
        daily_summary = _build_daily_summary(totals, prev_snap, channels_out, all_videos, new_videos)
        if now_brt.hour == 21:
            daily_summary["finalized_date"] = today_str
        # Salva snapshot diário apenas quando o resumo do dia é atualizado
        snapshots.append(
            {
                "timestamp": now_brt.isoformat(),
                "date": now_brt.strftime("%Y-%m-%d"),
                "totals": totals,
                "video_ids": sorted(pub_ids),
            }
        )
        SNAPSHOTS_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOTS_PATH.write_text(json.dumps(snapshots[-60:], indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        daily_summary = existing_summary
        log_line("PW_COLLECTOR", "Mantendo Resumo do Dia atual (próximo resumo oficial às 21h BRT).")

    out = {
        "updated_at": now_brt.strftime("%d/%m/%Y %H:%M:%S (Brasília)"),
        "updated_at_ts": int(time.time()),
        "refresh_interval_sec": 150,
        "totals": totals,
        "daily_summary": daily_summary,
        "best_video_overall": all_videos[0] if all_videos else None,
        "channels": channels_out,
        "all_videos": all_videos,
        "upcoming_videos": upcoming_kept,
        "schedule_slots": existing.get("schedule_slots", []),
        "judge": existing.get("judge", {}),
    }

    DASHBOARD_DATA_PATH.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")

    log_line(
        "PW_COLLECTOR",
        f"Coleta concluída! {totals['videos']} vídeos públicos | {totals['views']} views | {totals['likes']} likes | {totals['subscribers']} inscritos",
    )
    return out


if __name__ == "__main__":
    collect_via_playwright()
