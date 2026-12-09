import asyncio
import base64
import copy
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import threading
import time
import datetime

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
ACTIVE = {}
MONITORS = {}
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
        value = value.strip()
        if value.strip().lower() == "root":
            raise ValueError("Root erişimi kapsam dışıdır")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", value):
            raise ValueError("Geçersiz cPanel kullanıcı adı")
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
    for side in ("source", "target"):
        endpoint = getattr(body, side)
        if job.get(side + "_username") and job[side + "_username"] != endpoint.username:
            raise HTTPException(409, "Kullanıcı adı kayıtlı aktarımla eşleşmiyor.")
        if job.get(side + "_port", 22) != endpoint.port:
            raise HTTPException(409, "Bağlantı noktası kayıtlı aktarımla eşleşmiyor.")
    return job


def persist_job(job):
    with LOCK:
        DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
        job["updated_at"] = time.time()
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
    for path in DATA.glob("job-*.json"):
        try:
            job = json.loads(path.read_text())
            if (not isinstance(job, dict)
                    or any(not isinstance(job.get(key), str) or not job[key] for key in ("id", "stage", "source_host", "target_host"))
                    or not re.fullmatch(r"[a-f0-9]{24}", job["id"])
                    or path.name != "job-" + job["id"] + ".json"
                    or job["stage"] not in {"preparing", "prepared", "starting", "running", "start_interrupted", "files_complete", "verification_required", "complete", "failed", "blocked", "stopped"}
                    or any(key in job and (not isinstance(job[key], str) or not job[key]) for key in ("source_username", "target_username"))
                    or any(key in job and (type(job[key]) is not int or not 1 <= job[key] <= 65535) for key in ("source_port", "target_port"))
                    or any(job.get(key) is not None and not isinstance(job[key], (int, float)) for key in ("created_at", "updated_at"))):
                raise ValueError("invalid history")
            item = {key: job[key] for key in ("id", "stage", "source_host", "target_host")}
            for key in ("folders", "source_username", "target_username", "source_port", "target_port", "created_at", "updated_at", "backup_name", "drive_folder_id", "drive_backup_id", "bytes", "files", "last_status", "last_error", "connection_error"):
                if key in job: item[key] = job[key]
            item["monitoring"] = job["id"] in ACTIVE
            if "mail_verification" in job:
                item["mail_verification"] = job["mail_verification"]
            result.append(item)
        except (OSError, ValueError, KeyError, TypeError):
            raise HTTPException(409, "Aktarım geçmişi okunamıyor: " + path.name + ". Yeni aktarım başlatmadan önce kaydı kurtarın.")
    return sorted(result, key=lambda item: item.get("created_at") or 0, reverse=True)


def new_record(body):
    identifier = secrets.token_hex(12)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    def label(value):
        return re.sub(r"[^A-Za-z0-9_.-]", "-", value)[:40]
    return {"id": identifier, "stage": "preparing", "created_at": time.time(), "folders": body.folders,
            "source_host": body.source.host, "target_host": body.target.host,
            "source_username": body.source.username, "target_username": body.target.username,
            "source_port": body.source.port, "target_port": body.target.port,
            "backup_name": "_".join((stamp, label(body.source.username), label(body.source.host), "to",
                                        label(body.target.username), label(body.target.host), identifier))}


async def validate_drive(candidate):
    candidate = copy.deepcopy(candidate)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            refresh = await client.post("https://oauth2.googleapis.com/token", data={
                "client_id": candidate["client_id"], "client_secret": candidate["client_secret"],
                "refresh_token": candidate["token"]["refresh_token"], "grant_type": "refresh_token"})
            refresh.raise_for_status()
            candidate["token"].update(refresh.json())
            candidate["token_at"] = time.time()
            response = await client.get("https://www.googleapis.com/drive/v3/files/" + candidate["folder"]["id"],
                params={"fields": "id,parents,trashed"}, headers={"Authorization": "Bearer " + candidate["token"]["access_token"]})
            response.raise_for_status()
            folder = response.json()
            if folder.get("trashed") or "1qIImgYWSkeT6bzDp67GrUXGS6O2K3Xu0" not in folder.get("parents", []):
                raise HTTPException(409, "Yedekleme klasörü onaylanan konumda değil.")
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(409, "Yedekleme bağlantısı yenilenemedi. Teknik ayarlardan tekrar bağlayın.")
    return candidate


async def ensure_drive(body):
    if google_connection.get("token") and google_connection.get("folder"):
        try:
            validated = await validate_drive(google_connection)
        except HTTPException:
            google_connection.clear()
        else:
            google_connection.update(validated)
            return validated
    for previous in saved_jobs():
        for side in ("source", "target"):
            endpoint = getattr(body, side)
            if (previous[side + "_host"] != endpoint.host or previous.get(side + "_username") != endpoint.username
                    or previous.get(side + "_port", 22) != endpoint.port):
                continue
            try:
                restored = await asyncio.to_thread(jobs.restore_drive, endpoint, previous["id"])
                validated = await validate_drive(restored)
            except Exception:
                continue
            google_connection.clear()
            google_connection.update(validated)
            return validated
    raise HTTPException(409, "Yedekleme bağlantısı hazır değil. Teknik ayarlardan bağlantıyı tamamlayın.")


async def monitor_transfer(identifier, body):
    try:
        while True:
            body = ACTIVE.get(identifier, body)
            try:
                value = await migration_status(identifier, body)
                target, source = value["target"], value["source"]
                if target.get("stage") == "complete":
                    try:
                        await verify_mail(identifier, body)
                    except HTTPException as error:
                        record = load_job(identifier, body)
                        record["stage"] = "verification_required"
                        record["last_error"] = error.detail
                        persist_job(record)
                    return
                if any(item.get("stage") in ("blocked", "publication_blocked") for item in (source, target)):
                    await stop_blocked_peer(identifier, body, value)
                    return
            except HTTPException:
                record = load_job(identifier, body)
                record["connection_error"] = "Bağlantı bekleniyor; sunucudaki aktarım devam edebilir."
                persist_job(record)
            await asyncio.sleep(10)
    finally:
        if MONITORS.get(identifier) is asyncio.current_task():
            ACTIVE.pop(identifier, None)


def begin_monitor(identifier, body):
    ACTIVE[identifier] = body
    if identifier in MONITORS and not MONITORS[identifier].done():
        return
    task = asyncio.create_task(monitor_transfer(identifier, body))
    MONITORS[identifier] = task
    def finished(completed):
        if MONITORS.get(identifier) is completed:
            MONITORS.pop(identifier, None)
            ACTIVE.pop(identifier, None)
        if not completed.cancelled():
            completed.exception()
    task.add_done_callback(finished)


def admit_target(body, identifier=None):
    for previous in saved_jobs():
        if (previous["id"] != identifier and previous["target_host"] == body.target.host
                and previous.get("target_username", body.target.username) == body.target.username
                and previous.get("target_port", 22) == body.target.port
                and previous["stage"] in ("preparing", "prepared", "starting", "running", "start_interrupted")):
            raise HTTPException(409, "Bu hedef hesapta devam eden aktarım var. Listedeki aktarımın durumunu kontrol edin.")


@app.post("/api/transfers")
async def create_transfer(body: Migration):
    async with PROBE_LOCK:
        admit_target(body)
        record = new_record(body)
        persist_job(record)
        try:
            google = await ensure_drive(body)
            record["drive_folder_id"] = google["folder"]["id"]
            record = await asyncio.to_thread(jobs.prepare, body, google, record)
            persist_job(record)
            await start_workers(record["id"], body)
            begin_monitor(record["id"], body)
            return json.loads(job_path(record["id"]).read_text())
        except Exception as error:
            record = json.loads(job_path(record["id"]).read_text())
            if record["stage"] != "start_interrupted": record["stage"] = "failed"
            record["last_error"] = error.detail if isinstance(error, HTTPException) else (str(error) if isinstance(error, RuntimeError) else type(error).__name__)
            persist_job(record)
            raise HTTPException(409, "Aktarım başlatılamadı: " + record["last_error"])


@app.post("/api/jobs/prepare")
async def prepare_migration(body: Migration):
    async with PROBE_LOCK:
        admit_target(body)
        record = new_record(body)
        persist_job(record)
        try:
            google = await ensure_drive(body)
            record["drive_folder_id"] = google["folder"]["id"]
            record = await asyncio.to_thread(jobs.prepare, body, google, record)
            persist_job(record)
            return record
        except Exception as error:
            record["stage"] = "failed"
            record["last_error"] = error.detail if isinstance(error, HTTPException) else type(error).__name__
            persist_job(record)
            raise HTTPException(409, "Hazırlık tamamlanamadı: " + record["last_error"])


@app.post("/api/jobs/{identifier}/start")
async def start_migration(identifier: str, body: Connections):
    async with PROBE_LOCK:
        return await start_workers(identifier, body)


async def start_workers(identifier, body, recover=False):
    job = load_job(identifier, body)
    admit_target(body, identifier)
    if job["stage"] != ("start_interrupted" if recover else "prepared"):
        raise HTTPException(409, "Aktarım zaten başlatılmış; durumunu kontrol edin.")
    job["stage"] = "starting"
    persist_job(job)
    try:
        if recover:
            source, target = await asyncio.gather(asyncio.to_thread(jobs.status, body.source, identifier),
                                                  asyncio.to_thread(jobs.status, body.target, identifier))
            if any(item.get("stage") in ("blocked", "publication_blocked") for item in (source, target)):
                raise RuntimeError("REMOTE_WORKER_BLOCKED")
            if target.get("stage") == "complete":
                return load_job(identifier, body)
            # Only an untouched prepared worker is safe to launch again. A dead worker
            # with progress needs technical inspection, not an automatic restart.
            for side, state in (("source", source), ("target", target)):
                if (state.get("worker_running") is False and state.get("stage") != "prepared"
                        and not (side == "source" and state.get("stage") == "uploaded")):
                    raise RuntimeError("REMOTE_WORKER_STOPPED_REQUIRES_INSPECTION")
            if target.get("stage") == "prepared":
                if target.get("worker_running") is True:
                    raise RuntimeError("RECEIVER_NOT_READY")
                await asyncio.to_thread(jobs.launch, body.target, identifier, "receive")
            elif target.get("stage") not in ("waiting_for_source", "downloading", "staging", "staged_verified", "publishing"):
                raise RuntimeError("RECEIVER_NOT_READY")
            if source.get("stage") == "prepared" and source.get("worker_running") is not True:
                await asyncio.to_thread(jobs.launch, body.source, identifier, "send")
        else:
            # launch returns only after the receiver holds its worker/account locks.
            await asyncio.to_thread(jobs.launch, body.target, identifier, "receive")
            await asyncio.to_thread(jobs.launch, body.source, identifier, "send")
        job = load_job(identifier, body)
        if job["stage"] == "starting":
            job["stage"] = "running"
        job.pop("last_error", None)
        persist_job(job)
        return job
    except Exception:
        job = load_job(identifier, body)
        if job["stage"] == "starting":
            job["stage"] = "start_interrupted"
        job["last_error"] = "Başlatma tamamlanamadı. Yeniden bağlanarak uzaktaki durumu kontrol edin."
        persist_job(job)
        raise HTTPException(409, job["last_error"])


@app.post("/api/jobs/{identifier}/status")
async def migration_status(identifier: str, body: Connections):
    job = load_job(identifier, body)
    try:
        source, target = await asyncio.gather(asyncio.to_thread(jobs.status, body.source, identifier),
                                               asyncio.to_thread(jobs.status, body.target, identifier))
        job = load_job(identifier, body)
        job["last_status"] = {"source": source, "target": target}
        if source.get("backup_folder_id"):
            job["drive_backup_id"] = source["backup_folder_id"]
        job.pop("connection_error", None)
        if target.get("stage") == "complete" and job["stage"] in ("prepared", "starting", "running", "start_interrupted"):
            job["stage"] = "files_complete"
        elif job["stage"] not in ("complete", "verification_required") and any(item.get("stage") in ("blocked", "publication_blocked") for item in (source, target)):
            job["stage"] = "stopped" if any(item.get("error") == "STOP_REQUESTED" for item in (source, target)) else "blocked"
            if job["stage"] == "stopped":
                job.pop("last_error", None)
            else:
                job["last_error"] = target.get("error") or source.get("error") or "Mevcut dosyalarla çakışma var; teknik inceleme gerekli."
        persist_job(job)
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


@app.post("/api/jobs/{identifier}/stop-active")
async def stop_active(identifier: str):
    job_path(identifier)
    body = ACTIVE.get(identifier)
    if body is None:
        raise HTTPException(409, "Durdurmak için listedeki aktarımın hesap bilgileriyle yeniden bağlanın.")
    return await stop_migration(identifier, body)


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
        job = load_job(identifier, body)
        result = dict(job.get("mail_verification", {}), matching=matches, source=source, target=target)
        result.setdefault("mailbox_password_login", "NOT_VERIFIED")
        result.setdefault("new_message_delivery", "NOT_VERIFIED")
        job["mail_verification"] = result
        if matches:
            job["stage"] = "complete"
            job.pop("last_error", None)
        else:
            job["stage"] = "verification_required"
            job["last_error"] = "Kaynak ve hedef posta sayıları farklı."
        persist_job(job)
        return result
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(409, "Posta doğrulaması tamamlanamadı: " + (str(error) if isinstance(error, RuntimeError) else type(error).__name__))


async def stop_blocked_peer(identifier, body, status):
    try:
        for side in ("source", "target"):
            worker = status[side]
            if (worker.get("worker_running") is True
                    and worker.get("stage") not in ("blocked", "publication_blocked", "uploaded", "complete")):
                await asyncio.to_thread(jobs.stop, getattr(body, side), identifier)
    except Exception:
        record = load_job(identifier, body)
        record["last_error"] = "Diğer sunucudaki çalışan durdurulamadı; yeniden bağlanıp Durdur ile tekrar deneyin."
        persist_job(record)
        return False
    return True


@app.post("/api/jobs/{identifier}/reconnect")
async def reconnect(identifier: str, body: Connections):
    async with PROBE_LOCK:
        record = load_job(identifier, body)
        value = await migration_status(identifier, body)
        if record["stage"] == "start_interrupted" and load_job(identifier, body)["stage"] == "start_interrupted":
            await start_workers(identifier, body, recover=True)
            value = await migration_status(identifier, body)
    if any(value[side].get("stage") in ("blocked", "publication_blocked") for side in ("source", "target")):
        if await stop_blocked_peer(identifier, body, value):
            ACTIVE.pop(identifier, None)
        else:
            ACTIVE[identifier] = body
    else:
        begin_monitor(identifier, body)
    return value


@app.post("/api/jobs/{identifier}/restore-drive")
async def restore_backup_connection(identifier: str, body: Connections):
    load_job(identifier, body)
    value = await ensure_drive(body)
    return {"connected": True, "folder": value["folder"]}


@app.post("/api/jobs/{identifier}/files")
async def transferred_files(identifier: str, body: Connections, offset: int = 0):
    load_job(identifier, body)
    if offset < 0:
        raise HTTPException(422, "Geçersiz sayfa.")
    try:
        return await asyncio.to_thread(jobs.file_list, body.source, identifier, offset)
    except Exception:
        raise HTTPException(409, "Dosya listesi alınamadı; hesap bilgilerini ve bağlantıyı kontrol edin.")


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
            return JSONResponse({"detail": "Paneli yenileyin.", "code": "csrf_expired"}, status_code=403)
    response = await call_next(request)
    response.headers.update({"Cache-Control": "no-store", "X-CSRF-Token": TOKEN, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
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


@app.get("/settings", response_class=HTMLResponse)
def settings_page():
    return Path(__file__).with_name("settings.html").read_text().replace("__TOKEN__", TOKEN)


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
