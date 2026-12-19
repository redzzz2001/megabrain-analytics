#!/usr/bin/env python3
"""
Agente 5 — Distribuição Multi-Canal YouTube (05_youtube_upload.py)
Suporta múltiplos canais independentes (ex: pt-BR e en-US), salvando um token
OAuth separado por canal em `tokens/token_<channel>.json`.

Uso:
  # Conectar os 2 canais (1 única vez):
  python pipeline/05_youtube_upload.py --channel pt-BR --auth-only
  python pipeline/05_youtube_upload.py --channel en-US --auth-only

  # Enviar vídeo pronto:
  python pipeline/05_youtube_upload.py --channel pt-BR --project <slug> --privacy public
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import OUTPUT_DIR, ROOT_DIR, log_line

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
TOKENS_DIR = ROOT_DIR / "tokens"


def _ensure_google_libs() -> None:
    try:
        import googleapiclient  # noqa: F401
        import google_auth_oauthlib  # noqa: F401
    except ImportError:
        log_line("YT_UPLOAD", "Instalando bibliotecas oficiais do YouTube API...", "INFO")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "-q", "google-api-python-client", "google-auth-oauthlib"]
        )


def find_client_secret() -> Path | None:
    """Encontra client_secret.json ou client_secret_*.json na pasta do projeto ou na pasta pai."""
    for folder in (ROOT_DIR, ROOT_DIR.parent):
        exact = folder / "client_secret.json"
        if exact.exists():
            return exact
        matches = sorted(folder.glob("client_secret*.json"))
        if matches:
            return matches[0]
    return None


def get_channel_credentials(channel: str, interactive: bool = True):
    _ensure_google_libs()
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    secret_file = find_client_secret()
    TOKENS_DIR.mkdir(parents=True, exist_ok=True)
    token_file = TOKENS_DIR / f"token_{channel}.json"

    creds = None
    if token_file.exists():
        # Usa utf-8-sig para tolerar BOM gerado pelo PowerShell ao salvar/exportar secrets
        token_info = json.loads(token_file.read_text(encoding="utf-8-sig"))
        creds = Credentials.from_authorized_user_info(token_info, SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            token_file.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as e:
            log_line(
                "YT_UPLOAD",
                f"AUTH_EXPIRED no canal [{channel}]: falha ao renovar refresh_token ({e}). "
                "Verifique se o app no Google Cloud está em modo Production e reautorize o canal.",
                "ERROR",
            )
            if not interactive:
                return None

    if not interactive:
        return None

    if secret_file is None or not secret_file.exists():
        raise RuntimeError(
            f"Arquivo ausente: {ROOT_DIR / 'client_secret.json'}\n"
            "Baixe o JSON OAuth 2.0 (Aplicativo para computador) no Google Cloud Console "
            "(YouTube Data API v3) e solte ele dentro da pasta 'Ficar rico' ou 'video-engine-25d'."
        )

    log_line("YT_UPLOAD", f"Abrindo navegador para autorizar o canal [{channel}]...")
    flow = InstalledAppFlow.from_client_secrets_file(str(secret_file), SCOPES)
    creds = flow.run_local_server(port=0)
    token_file.write_text(creds.to_json(), encoding="utf-8")
    log_line("YT_UPLOAD", f"Canal [{channel}] conectado e salvo em {token_file.name}!")
    return creds


def is_channel_connected(channel: str) -> bool:
    return (TOKENS_DIR / f"token_{channel}.json").exists()


def preflight_check_auth(channel: str) -> tuple[bool, str]:
    """Valida o token OAuth ANTES de gastar tempo renderizando vídeo."""
    if not is_channel_connected(channel):
        return False, f"Token ausente para [{channel}]"
    try:
        creds = get_channel_credentials(channel, interactive=False)
        if creds is None:
            return False, f"AUTH_EXPIRED: Token inválido/expirado para [{channel}]"
        return True, "OK"
    except Exception as e:
        return False, f"AUTH_ERROR [{channel}]: {e}"


def upload_from_pack(
    pack_path: Path,
    channel: str,
    privacy: str = "public",
    publish_at: str | None = None,
    interactive: bool = False,
) -> str | None:
    creds = get_channel_credentials(channel, interactive=interactive)
    if creds is None:
        log_line(
            "YT_UPLOAD",
            f"Canal [{channel}] ainda não conectado (rode CONECTAR_CANAIS_YOUTUBE.bat). Vídeo salvo localmente.",
            "WARN",
        )
        return None

    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    video_file = Path(pack["video_file"])
    if not video_file.exists():
        raise RuntimeError(f"MP4 não encontrado: {video_file}")

    hashtags_str = " ".join(pack.get("hashtags", []))
    description = f"{pack.get('description', '').strip()}\n\n{hashtags_str}".strip()

    status_body: dict = {
        "privacyStatus": "private" if publish_at else privacy,
        "selfDeclaredMadeForKids": False,
    }
    if publish_at:
        status_body["publishAt"] = publish_at

    body = {
        "snippet": {
            "title": pack["title"][:100],
            "description": description[:5000],
            "tags": pack.get("tags", [])[:30],
            "categoryId": "24",
            "defaultLanguage": "pt-BR" if channel.startswith("pt") else "en-US",
        },
        "status": status_body,
    }

    youtube = build("youtube", "v3", credentials=creds)
    log_line("YT_UPLOAD", f"[{channel}] Enviando {video_file.name} -> '{body['snippet']['title']}'...")
    media = MediaFileUpload(str(video_file), mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            log_line("YT_UPLOAD", f"[{channel}] Upload: {int(status.progress() * 100)}%")

    video_id = response["id"]
    log_line("YT_UPLOAD", f"[{channel}] PUBLICADO! https://youtu.be/{video_id}")

    thumb = pack.get("thumbnail_file")
    if thumb and Path(thumb).exists():
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumb, mimetype="image/png"),
            ).execute()
            log_line("YT_UPLOAD", f"[{channel}] Thumbnail enviada com sucesso.")
        except Exception as e:
            log_line("YT_UPLOAD", f"[{channel}] Aviso ao enviar thumbnail: {e}", "WARN")

    pack["youtube_channel"] = channel
    pack["youtube_video_id"] = video_id
    pack["youtube_url"] = f"https://youtu.be/{video_id}"
    pack["status"] = "uploaded"
    pack_path.write_text(json.dumps(pack, indent=2, ensure_ascii=False), encoding="utf-8")
    return video_id


def main() -> int:
    parser = argparse.ArgumentParser(description="Agente de Upload Multi-Canal YouTube")
    parser.add_argument(
        "--channel",
        required=True,
        choices=[
            "pt-BR", "pt-BR-real", "pt-BR-sobreviver", "pt-BR-batalha",
            "pt-BR-corpo", "pt-BR-negocios", "pt-BR-reddit", "pt-BR-terror", "en-US",
        ],
    )
    parser.add_argument("--project", default=None, help="Slug do projeto")
    parser.add_argument("--privacy", default="public", choices=["private", "unlisted", "public"])
    parser.add_argument("--publish-at", default=None)
    parser.add_argument("--auth-only", action="store_true", help="Apenas conecta/autoriza o canal")
    args = parser.parse_args()

    if args.auth_only:
        get_channel_credentials(args.channel, interactive=True)
        return 0

    if not args.project:
        raise SystemExit("Informe --project <slug> ou use --auth-only")

    pack_path = OUTPUT_DIR / f"{args.project}_publish_pack.json"
    upload_from_pack(pack_path, channel=args.channel, privacy=args.privacy, publish_at=args.publish_at, interactive=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
