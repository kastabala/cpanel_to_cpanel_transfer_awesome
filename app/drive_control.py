"""OAuth and Drive metadata only. Hosting file contents never enter this process."""
import asyncio
import base64
import copy
import hashlib
import secrets
import time
import json
import os
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from . import connection_store
from pydantic import BaseModel, ConfigDict, Field, SecretStr

router = APIRouter()
SCOPE = "https://www.googleapis.com/auth/drive.file"
REDIRECT = "http://127.0.0.1:8090/oauth/callback"
connection = {}
lock = asyncio.Lock()
FOLDER_FILE = Path(os.environ.get("DATA_DIR", "/data")) / "drive-folder.json"
CONNECTION_ID = "google-drive"


def saved_connection():
    return connection_store.read(FOLDER_FILE.with_name("drive.connection"), CONNECTION_ID)


def authorization_pending():
    return bool(connection.get("state")) and connection["expires"] > time.monotonic()


def save_connection(candidate):
    if connection_store.key_path() is None:
        return
    try:
        record = {key: candidate[key] for key in ("client_id", "client_secret")}
        record["token"] = {"refresh_token": candidate["token"]["refresh_token"]}
        if "folder" in candidate:
            record["folder"] = {key: candidate["folder"][key] for key in ("id", "name") if key in candidate["folder"]}
        FOLDER_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection_store.save(FOLDER_FILE.with_name("drive.connection"), CONNECTION_ID, record)
    except (OSError, KeyError, TypeError, ValueError):
        raise HTTPException(409, "Google Drive bağlantısı yerel şifre kasasına kaydedilemedi.") from None


async def validate_drive(candidate):
    candidate = copy.deepcopy(candidate)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            refresh = await client.post("https://oauth2.googleapis.com/token", data={
                "client_id": candidate["client_id"], "client_secret": candidate["client_secret"],
                "refresh_token": candidate["token"]["refresh_token"], "grant_type": "refresh_token"})
            refresh.raise_for_status()
            token = refresh.json()
            if not token.get("access_token") or ("scope" in token and set(token["scope"].split()) != {SCOPE}):
                raise ValueError("Unexpected Google grant")
            candidate["token"].update(token)
            candidate["token_at"] = time.time()
            if candidate.get("folder"):
                response = await client.get("https://www.googleapis.com/drive/v3/files/" + candidate["folder"]["id"],
                    params={"fields": "id,name,parents,trashed"}, headers={"Authorization": "Bearer " + token["access_token"]})
                response.raise_for_status()
                folder = response.json()
                if folder.get("trashed") or "1qIImgYWSkeT6bzDp67GrUXGS6O2K3Xu0" not in folder.get("parents", []):
                    raise HTTPException(409, "Yedekleme klasörü onaylanan konumda değil.")
                if folder.get("name"):
                    candidate["folder"]["name"] = folder["name"]
    except (httpx.HTTPError, AttributeError, KeyError, ValueError, TypeError):
        raise HTTPException(409, "Yedekleme bağlantısı yenilenemedi. Teknik ayarlardan tekrar bağlayın.") from None
    return candidate


class Client(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(pattern=r"^[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com$")
    client_secret: SecretStr = Field(min_length=16, max_length=256)


@router.post("/api/drive/client")
async def configure(body: Client):
    async with lock:
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        connection.clear()
        connection.update(client_id=body.client_id, client_secret=body.client_secret.get_secret_value(),
                          state=secrets.token_urlsafe(32), verifier=verifier, expires=time.monotonic() + 900)
        try:
            folder = json.loads(FOLDER_FILE.read_text())
            if folder.get("client_id") == body.client_id:
                connection["folder"] = {key: folder[key] for key in ("id", "name")}
        except (OSError, ValueError, KeyError):
            pass
        query = {"client_id": body.client_id, "redirect_uri": REDIRECT, "response_type": "code",
                 "scope": SCOPE, "state": connection["state"], "access_type": "offline",
                 "prompt": "consent", "code_challenge": challenge, "code_challenge_method": "S256"}
        return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(query)}


@router.get("/oauth/callback", response_class=HTMLResponse)
async def callback(state: str = "", code: str = "", error: str = ""):
    async with lock:
        if not connection.get("state") or not secrets.compare_digest(state, connection["state"]) or time.monotonic() > connection["expires"]:
            raise HTTPException(400, "Google bağlantı isteği geçersiz veya süresi dolmuş.")
        connection.pop("state")
        if error or not code:
            raise HTTPException(400, "Google erişimi verilmedi. Panelden yeniden bağlanabilirsiniz.")
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post("https://oauth2.googleapis.com/token", data={
                    "client_id": connection["client_id"], "client_secret": connection["client_secret"],
                    "code": code, "redirect_uri": REDIRECT, "grant_type": "authorization_code",
                    "code_verifier": connection.pop("verifier")})
                response.raise_for_status()
                token = response.json()
                if set(token.get("scope", "").split()) != {SCOPE} or not token.get("refresh_token") or not token.get("access_token"):
                    raise ValueError("Unexpected Google grant")
                authorized = dict(connection, token=token, token_at=time.time())
        except (httpx.HTTPError, ValueError, KeyError):
            connection.pop("token", None)
            raise HTTPException(502, "Sınırlı Google Drive bağlantısı kurulamadı; panelden yeniden deneyin.")
        save_connection(authorized)
        connection.update(authorized)
        return '<!doctype html><html lang="tr"><meta charset="utf-8"><title>Drive bağlandı</title><p>Google Drive yalnızca uygulamanın oluşturduğu dosyalara erişimle bağlandı.</p><a href="/">Aktarım paneline dön</a></html>'


@router.get("/api/drive/status")
async def status():
    async with lock:
        if not connection.get("token") and not authorization_pending():
            candidate = saved_connection()
            if candidate:
                try:
                    validated = await validate_drive(candidate)
                    save_connection(validated)
                except HTTPException:
                    pass  # Keep the encrypted record available for a later retry.
                else:
                    connection.clear()
                    connection.update(validated)
        return {"connected": bool(connection.get("token")), "scope": "drive.file", "folder": connection.get("folder")}


@router.post("/api/drive/folder")
async def create_folder():
    async with lock:
        if connection.get("folder"):
            if connection.get("token"):
                save_connection(connection)
            return connection["folder"]
        token = connection.get("token")
        if not token:
            raise HTTPException(409, "Önce Google Drive bağlantısını tamamlayın.")
        name = "cpanel-migration-" + secrets.token_hex(6)
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post("https://www.googleapis.com/drive/v3/files",
                    headers={"Authorization": "Bearer " + token["access_token"]},
                    params={"fields": "id,name,webViewLink"},
                    json={"name": name, "mimeType": "application/vnd.google-apps.folder"})
                response.raise_for_status()
                folder = response.json()
                if not folder.get("id"):
                    raise ValueError()
                connection["folder"] = folder
                FOLDER_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                temporary = FOLDER_FILE.with_suffix(".new")
                with open(temporary, "w") as stream:
                    os.chmod(temporary, 0o600)
                    json.dump(dict(folder, client_id=connection["client_id"]), stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, FOLDER_FILE)
                save_connection(connection)
                return folder
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "Drive aktarım alt klasörü oluşturulamadı.")
