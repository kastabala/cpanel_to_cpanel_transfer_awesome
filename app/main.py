import asyncio
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import threading

import paramiko
import httpx
from . import jobs
from .drive_control import connection as google_connection
from .drive_control import router as drive_router
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


DATA = Path(os.environ.get("DATA_DIR", "/data"))
TOKEN = secrets.token_urlsafe(32)
LOCK = threading.Lock()
PROBE_LOCK = asyncio.Lock()
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(drive_router)


def valid_host(value):
    value = value.strip()
    if not value:
        return ""
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        pass
    try:
        value = value.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError("Geçersiz sunucu adresi")
    if len(value) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p) for p in value.split(".")):
        raise ValueError("Yalnızca IP veya sunucu adı girin; URL ve kullanıcı bilgisi girmeyin")
    return value


class Hosts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(max_length=253)
    target: str = Field(max_length=253)
    _hosts = field_validator("source", "target")(valid_host)


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=1, max_length=253)
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=4096)
    port: int = Field(default=22, ge=1, le=65535)
    _host = field_validator("host")(valid_host)

    @field_validator("username")
    @classmethod
    def account_user(cls, value):
        if value.strip().lower() == "root":
            raise ValueError("Root erişimi kapsam dışıdır")
        return value

    @field_validator("host")
    @classmethod
    def nonempty(cls, value):
        if not value:
            raise ValueError("Sunucu gerekli")
        return value


class Connections(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Endpoint
    target: Endpoint


class Migration(Connections):
    folders: list[str] = Field(default_factory=lambda: ["public_html", "etc", "mail"])

    @field_validator("folders")
    @classmethod
    def selected_roots(cls, value):
        if not value or len(set(value)) != len(value) or any(root not in {"public_html", "etc", "mail"} for root in value):
            raise ValueError("Geçersiz klasör seçimi")
        return value


def job_path(identifier):
    if not re.fullmatch(r"[a-f0-9]{24}", identifier):
        raise HTTPException(404, "Aktarım bulunamadı.")
    return DATA / ("job-" + identifier + ".json")


def load_job(identifier, body):
    try:
        job = json.loads(job_path(identifier).read_text())
    except (OSError, ValueError):
        raise HTTPException(404, "Aktarım bulunamadı.")
    if job["source_host"] != body.source.host or job["target_host"] != body.target.host:
        raise HTTPException(409, "Sunucular kayıtlı aktarımla eşleşmiyor.")
    return job


def persist_job(job):
    with LOCK:
        path = job_path(job["id"])
        temporary = path.with_suffix(".new")
        with open(temporary, "w") as stream:
            os.chmod(temporary, 0o600)
            json.dump(job, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)


@app.get("/api/jobs")
def saved_jobs():
    result = []
    for path in sorted(DATA.glob("job-*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[:10]:
        try:
            job = json.loads(path.read_text())
            item = {key: job[key] for key in ("id", "stage", "source_host", "target_host", "folders")}
            if "mail_verification" in job:
                item["mail_verification"] = job["mail_verification"]
            result.append(item)
        except (OSError, ValueError, KeyError):
            continue
    return result


@app.post("/api/jobs/prepare")
async def prepare_migration(body: Migration):
    if body.source.host == body.target.host:
        raise HTTPException(409, "Kaynak ve hedef farklı hesaplar olmalı.")
    if PROBE_LOCK.locked():
        raise HTTPException(409, "Başka bir ön kontrol sürüyor.")
    async with PROBE_LOCK:
        if not google_connection.get("token") or not google_connection.get("folder"):
            raise HTTPException(409, "Google Drive bağlantısı ve aktarım alt klasörü gerekli.")
        try:
            # Confirm the app-owned folder is inside the exact destination authorized by the user.
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.get("https://www.googleapis.com/drive/v3/files/" + google_connection["folder"]["id"],
                    params={"fields": "id,parents,trashed"}, headers={"Authorization": "Bearer " + google_connection["token"]["access_token"]})
                response.raise_for_status()
                folder = response.json()
                if folder.get("trashed") or "1qIImgYWSkeT6bzDp67GrUXGS6O2K3Xu0" not in folder.get("parents", []):
                    raise HTTPException(409, "Aktarım alt klasörü onaylanan Drive klasöründe değil.")
            job = await asyncio.to_thread(jobs.prepare, body, google_connection.copy())
            DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
            persist_job(job)
            return job
        except HTTPException:
            raise
        except Exception as error:
            message = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            raise HTTPException(409, "Hazırlık tamamlanamadı: " + message)


@app.post("/api/jobs/{identifier}/start")
async def start_migration(identifier: str, body: Connections):
    job = load_job(identifier, body)
    if job["stage"] != "prepared":
        raise HTTPException(409, "Aktarım zaten başlatılmış; durumunu kontrol edin.")
    job["stage"] = "starting"
    persist_job(job)
    try:
        await asyncio.to_thread(jobs.launch, body.target, identifier, "receive")
        await asyncio.to_thread(jobs.launch, body.source, identifier, "send")
        job["stage"] = "running"
        persist_job(job)
        return job
    except Exception:
        job["stage"] = "start_interrupted"
        persist_job(job)
        raise HTTPException(409, "Başlatma tamamlanamadı. Yeniden başlatmadan önce uzaktaki durumu kontrol edin.")


@app.post("/api/jobs/{identifier}/status")
async def migration_status(identifier: str, body: Connections):
    job = load_job(identifier, body)
    try:
        source, target = await asyncio.gather(asyncio.to_thread(jobs.status, body.source, identifier),
                                               asyncio.to_thread(jobs.status, body.target, identifier))
        return {"id": identifier, "source": source, "target": target}
    except Exception:
        raise HTTPException(409, "Durum alınamadı; sunucudaki aktarım kontrol bağlantısından bağımsız devam eder.")


@app.post("/api/jobs/{identifier}/stop")
async def stop_migration(identifier: str, body: Connections):
    load_job(identifier, body)
    try:
        source, target = await asyncio.gather(asyncio.to_thread(jobs.stop, body.source, identifier),
                                               asyncio.to_thread(jobs.stop, body.target, identifier))
        return {"source": source, "target": target}
    except Exception:
        raise HTTPException(409, "Durdurma iki sunucuda doğrulanamadı; durumu yeniden kontrol edin.")


@app.post("/api/jobs/{identifier}/publication-plan")
async def publication_plan(identifier: str, body: Connections):
    load_job(identifier, body)
    try:
        return await asyncio.to_thread(jobs.publication_plan, body.target, identifier)
    except Exception as error:
        raise HTTPException(409, "Yayınlama kontrolü tamamlanamadı: " + (str(error) if isinstance(error, RuntimeError) else type(error).__name__))


@app.post("/api/jobs/{identifier}/publish")
async def publish_migration(identifier: str, body: Connections):
    load_job(identifier, body)
    try:
        return await asyncio.to_thread(jobs.publish, body.target, identifier)
    except Exception as error:
        raise HTTPException(409, "Yayınlama başlatılmadı: " + (str(error) if isinstance(error, RuntimeError) else type(error).__name__))


@app.post("/api/jobs/{identifier}/verify-mail")
async def verify_mail(identifier: str, body: Connections):
    job = load_job(identifier, body)
    try:
        target_state = await asyncio.to_thread(jobs.status, body.target, identifier)
        if target_state.get("stage") != "complete":
            raise HTTPException(409, "Önce hedefte yayınlama ve dosya doğrulaması tamamlanmalı.")
        source, target = await asyncio.gather(asyncio.to_thread(jobs.mail_status, body.source, identifier),
                                               asyncio.to_thread(jobs.mail_status, body.target, identifier))
        def comparable(value):
            return sorted((box["email"], folder["mailbox"], folder["messages"], folder["vsize"])
                          for box in value["accounts"] for folder in box["folders"])
        matches = comparable(source) == comparable(target)
        result = dict(job.get("mail_verification", {}), matching=matches, source=source, target=target)
        result.setdefault("mailbox_password_login", "NOT_VERIFIED")
        result.setdefault("new_message_delivery", "NOT_VERIFIED")
        job["mail_verification"] = result
        if matches:
            job["stage"] = "complete"
        persist_job(job)
        return result
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(409, "Posta doğrulaması tamamlanamadı: " + (str(error) if isinstance(error, RuntimeError) else type(error).__name__))


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic's default response includes submitted passwords in invalid input.
    return JSONResponse({"detail": "Alanları kontrol edin: geçerli sunucu, kullanıcı, şifre ve port gerekli."}, status_code=422)


@app.middleware("http")
async def local_only(request: Request, call_next):
    allowed = {"localhost:8090", "127.0.0.1:8090"}
    if request.headers.get("host") not in allowed:
        return JSONResponse({"detail": "Yalnızca yerel panel kullanılabilir."}, status_code=403)
    if request.method not in {"GET", "HEAD"}:
        origin = request.headers.get("origin")
        if origin and origin not in {"http://localhost:8090", "http://127.0.0.1:8090"}:
            return JSONResponse({"detail": "Geçersiz kaynak."}, status_code=403)
        if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), TOKEN):
            return JSONResponse({"detail": "Paneli yenileyin."}, status_code=403)
    response = await call_next(request)
    response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
    return response


def read_hosts():
    try:
        return Hosts.model_validate_json((DATA / "settings.json").read_text()).model_dump()
    except (OSError, ValueError):
        return {"source": "", "target": ""}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index():
    return Path(__file__).with_name("index.html").read_text().replace("__TOKEN__", TOKEN)


@app.get("/api/hosts")
def get_hosts():
    return read_hosts()


@app.put("/api/hosts")
def save_hosts(hosts: Hosts):
    with LOCK:
        DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = DATA / ("settings-" + secrets.token_hex(8))
        try:
            with open(temp, "x", encoding="utf-8") as file:
                os.chmod(temp, 0o600)
                json.dump(hosts.model_dump(), file)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, DATA / "settings.json")
        finally:
            temp.unlink(missing_ok=True)
    return hosts.model_dump()


def probe_ssh(endpoint, peer):
    client = paramiko.SSHClient()
    try:
        client.load_host_keys(str(Path(__file__).with_name("known_hosts")))
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        client.connect(endpoint.host, port=endpoint.port, username=endpoint.username,
                       password=endpoint.password.get_secret_value(), timeout=12,
                       banner_timeout=12, auth_timeout=12, look_for_keys=False, allow_agent=False)
        script = Path(__file__).with_name("probe.py").read_text()
        payload = base64.b64encode(json.dumps({"host": peer.host, "port": peer.port}).encode()).decode()
        command = "python3 -c " + shlex.quote(script) + " " + shlex.quote(payload)
        stdin, stdout, stderr = client.exec_command(command, timeout=90)
        stdin.close()
        output = stdout.read(128 * 1024 + 1)
        if len(output) > 128 * 1024 or stdout.channel.recv_exit_status() != 0:
            return {"status": "BLOCKED", "message": "Kullanıcı kabuğu veya salt okunur yetenek kontrolü çalışmadı."}
        result = json.loads(output)
        if not isinstance(result, dict):
            raise ValueError("Invalid result")
        return result
    except paramiko.AuthenticationException:
        return {"status": "BLOCKED", "message": "SSH kullanıcı girişi reddedildi."}
    except paramiko.BadHostKeyException:
        return {"status": "BLOCKED", "message": "SSH sunucu anahtarı güvenilmiş kayıtla eşleşmiyor. Otomatik kabul edilmedi."}
    except paramiko.SSHException:
        return {"status": "BLOCKED", "message": "SSH bağlantısı doğrulanamadı. Sunucunun güvenilmiş known_hosts kaydını ve SSH yetkisini kontrol edin."}
    except (socket.timeout, TimeoutError):
        return {"status": "BLOCKED", "message": "SSH bağlantısı veya yetenek kontrolü zaman aşımına uğradı."}
    except Exception:
        return {"status": "BLOCKED", "message": "SSH yetenek kontrolü tamamlanamadı. Sunucu, port ve hesap erişimini kontrol edin."}
    finally:
        client.close()


@app.post("/api/connections")
async def connections(body: Connections):
    if PROBE_LOCK.locked():
        raise HTTPException(409, "Bağlantı testi sürüyor.")
    async with PROBE_LOCK:
        source, target = await asyncio.gather(
            asyncio.to_thread(probe_ssh, body.source, body.target),
            asyncio.to_thread(probe_ssh, body.target, body.source))
        direction = None
        reason = "İki uçta kullanıcı SSH erişimi, rsync ve gerekli araçlar doğrulanmalı."
        if source.get("status") == target.get("status") == "PASS":
            if source.get("machine") == target.get("machine") and source.get("home") == target.get("home"):
                reason = "Kaynak ve hedef aynı hesap/home olarak görünüyor; aktarım engellendi."
            elif all(result.get("tools", {}).get(tool) for result in (source, target) for tool in ("rsync", "ssh", "python3", "nohup", "setsid", "ssh-keygen")):
                if any(address.get("connected") for address in source.get("outbound", [])):
                    direction = "source_push"
                elif any(address.get("connected") for address in target.get("outbound", [])):
                    direction = "target_pull"
                reason = ("Doğrudan SSH ağ yolu açık. Envanter, kapasite bütçesi, güvenli yazma ve pilot onayı henüz tamamlanmadı."
                          if direction else "Her iki yönde sunucular arası SSH erişimi kapalı. Sağlayıcı en az bir yönde TCP SSH erişimini açmalı. Yerel cihaz üzerinden aktarıma geçilmedi.")
        return {"source": source, "target": target, "direction": direction,
                "direct_connection": "PASS" if direction else "BLOCKED", "transfer": "BLOCKED", "reason": reason}


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
