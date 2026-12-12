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
import tempfile
import time
import datetime

import paramiko
import httpx
from . import connection_store, drive_control, jobs, replay
from .drive_worker import archive_retry_allowed
from .drive_control import connection as google_connection
from .drive_control import router as drive_router
from .drive_control import validate_drive
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


DATA = Path(os.environ.get("DATA_DIR", "/data"))
TOKEN = secrets.token_urlsafe(32)
LOCK = threading.Lock()
PROBE_LOCK = asyncio.Lock()
ACTIVE = {}
MONITORS = {}
RESUME_CONNECTIONS = {}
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


def read_record(identifier):
    try:
        job = json.loads(job_path(identifier).read_text())
    except (OSError, ValueError):
        raise HTTPException(404, "Aktarım bulunamadı.")
    if job.get("id") != identifier:
        raise HTTPException(409, "Aktarım kimliği eşleşmiyor.")
    return job


def load_job(identifier, body):
    job = read_record(identifier)
    if job.get("kind"):
        raise HTTPException(409, "Bu işlem için yedekten aktarım seçeneklerini kullanın.")
    if job["source_host"] != body.source.host or job["target_host"] != body.target.host:
        raise HTTPException(409, "Sunucular kayıtlı aktarımla eşleşmiyor.")
    for side in ("source", "target"):
        endpoint = getattr(body, side)
        if job.get(side + "_username") and job[side + "_username"] != endpoint.username:
            raise HTTPException(409, "Kullanıcı adı kayıtlı aktarımla eşleşmiyor.")
        if job.get(side + "_port", 22) != endpoint.port:
            raise HTTPException(409, "Bağlantı noktası kayıtlı aktarımla eşleşmiyor.")
    return job


def protect_origin(job):
    if job["stage"] == "complete" and any(row.get("origin_job_id") == job["id"] for row in saved_jobs()):
        raise HTTPException(409, "Bağlı denemelerin ilk aktarım kaydı korunuyor.")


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


def pending_worker_sides(record):
    return [side for side, state in (record.get("last_status") or {}).items()
            if side in ("source", "target") and state.get("worker_running") is True
            and state.get("stage") not in ("complete", "uploaded", "blocked", "publication_blocked")]


def cached_connection(record):
    saved = job_connection(record["id"])
    if saved is not None:
        return saved
    for body in [*ACTIVE.values(), *(entry[0] for entry in RESUME_CONNECTIONS.values())]:
        if all(getattr(body, side).host == record.get(side + "_host")
               and getattr(body, side).username == record.get(side + "_username")
               and getattr(body, side).port == record.get(side + "_port", 22) for side in ("source", "target")):
            return body
    return None


def save_connection(identifier, body):
    data = {}
    for side in ("source", "target"):
        endpoint = getattr(body, side)
        data[side] = {
            "host": endpoint.host, "port": endpoint.port, "username": endpoint.username,
            "password": endpoint.password.get_secret_value(),
        }
    try:
        connection_store.save(job_path(identifier).with_suffix(".connection"), identifier, data)
    except (OSError, ValueError):
        raise HTTPException(409, "Yerel şifre kasasına yazılamadı.") from None


def job_connection(identifier):
    reservation = RESUME_CONNECTIONS.get(identifier)
    data = connection_store.read(job_path(identifier).with_suffix(".connection"), identifier)
    if data is None:
        return reservation[0] if reservation else None
    try:
        body = Connections.model_validate(data)
        load_job(identifier, body)
    except (ValueError, HTTPException):
        return None
    return body


def get_job_connection(identifier, body):
    if body is not None:
        return body
    restored = job_connection(identifier)
    if restored is None:
        raise HTTPException(409, "Bu aktarım için kayıtlı bağlantı bulunamadı. Şifreleri bir kez girin.")
    return restored


REPLAY_RESERVED = {"preparing", "awaiting_approval", "publishing", "stopping", "reconciling",
                   "verification_required"}
REPLAY_STAGES = REPLAY_RESERVED | {"complete", "blocked", "failed", "stopped"}


def endpoint_info(endpoint):
    return endpoint.model_dump(exclude={"password"})


def account_info(job, role):
    return {"host": job[role + "_host"], "port": job.get(role + "_port", 22),
            "username": job.get(role + "_username")}


def server_keys(info):
    host = info["host"] if info["port"] == 22 else "[{}]:{}".format(info["host"], info["port"])
    keys = paramiko.HostKeys(str(Path(__file__).with_name("known_hosts"))).lookup(host)
    return {key.get_base64() for key in keys.values()} if keys else set()


def saved_endpoint(raw, role, expected):
    try:
        endpoint = Endpoint.model_validate(raw[role])
    except (ValueError, KeyError, TypeError):
        return None
    return endpoint if endpoint_info(endpoint) == expected else None


def saved_first_target(identifier, expected):
    raw = connection_store.read(job_path(identifier).with_suffix(".connection"), identifier)
    if raw is None and identifier in RESUME_CONNECTIONS:
        raw = {"target": RESUME_CONNECTIONS[identifier][0].target}
    return saved_endpoint(raw, "target", expected)


def linked_first_target(origin, history):
    # History is newest first. Never fall back past a rejected login.
    expected = account_info(origin, "target")
    keys = sorted(jobs.key_digest(key) for key in server_keys(expected))
    if not keys:
        return None
    for row in history:
        if row.get("origin_job_id") != origin["id"]:
            continue
        if not row["original_ready"]:
            return None
        if row["monitoring"] or any(row.get(k) != origin.get(k) for k in ("drive_folder_id", "drive_backup_id", "backup_name")):
            continue
        # A preview or a successful cleanup of the first host proves SSH login
        # even when the original archive directory could not be opened.
        cleaned = row.get("cleaned") and row["stage"] in ("blocked", "complete", "failed", "stopped")
        if not cleaned and row["stage"] != "awaiting_approval":
            continue
        job = read_record(row["id"])
        role = "original" if job.get("alternate") else "target"
        if role not in job.get("roles", []) or job.get("keys", {}).get(role) != keys:
            continue
        endpoint = replay_credentials(job).get(role)
        if endpoint and endpoint_info(endpoint) == expected:
            return endpoint
    return None


def replay_credentials(job):
    raw = connection_store.read(job_path(job["id"]).with_suffix(".connection"), job["id"])
    result = {}
    for role in ("original", "target"):
        endpoint = saved_endpoint(raw, role, account_info(job, role))
        if endpoint:
            result[role] = endpoint
    return result


def available_replay_credentials(job):
    credentials = replay_credentials(job)
    same = account_info(job, "original") == account_info(job, "target")
    if job.get("original_rejected"):
        credentials.pop("original", None)
        if same:
            credentials.pop("target", None)
        return credentials
    if "original" not in credentials:
        original = credentials.get("target") if same else None
        if not original:
            original = saved_first_target(job["origin_job_id"], account_info(job, "original"))
        if original:
            credentials["original"] = original
    if same and "original" in credentials:
        credentials["target"] = credentials["original"]
    return credentials


def save_replay_credentials(job, endpoints):
    path = job_path(job["id"]).with_suffix(".connection")
    data = {role: dict(endpoint_info(ep), password=ep.password.get_secret_value())
            for role, ep in endpoints.items()}
    try:
        connection_store.save(path, job["id"], data)
        if replay_credentials(job) != endpoints:
            raise ValueError()
    except (ValueError, OSError):
        raise HTTPException(409, "Şifreli bağlantı deposu kullanılamıyor.") from None


def reserve_replay(origin, original, target, request_id, history=None, **details):
    # Caller serializes admission and deletion with PROBE_LOCK.
    if history is None:
        history = saved_jobs()
    for row in history:
        if row.get("kind") == "replay" and row.get("request_id") == request_id:
            if row["origin_job_id"] != origin["id"] or account_info(row, "target") != endpoint_info(target):
                raise HTTPException(409, "Bu istek başka bir aktarıma ait.")
            return read_record(row["id"])
    admit_account(target, history=history)
    job = {key: origin[key] for key in ("source_host", "source_username", "source_port", "drive_backup_id",
           "drive_folder_id", "backup_name", "folders", "bytes", "files") if key in origin}
    for role, endpoint in (("original", original), ("target", target)):
        job.update({role + "_" + k: v for k, v in endpoint_info(endpoint).items()})
    job.update(id=secrets.token_hex(12), kind="replay", origin_job_id=origin["id"], version=1,
               stage="preparing", created_at=time.time(), request_id=request_id, cleaned=False,
               generation=1, roles=[], **details)
    save_replay_credentials(job, {"original": original, "target": target})
    persist_job(job)
    return job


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
                    or job.get("kind") not in (None, "replay")
                    or (job.get("kind") == "replay" and (
                        not re.fullmatch(r"[a-f0-9]{24}", job["origin_job_id"]) or job["stage"] not in REPLAY_STAGES))
                    or (not job.get("kind") and job["stage"] not in {"preparing", "prepared", "starting", "running", "start_interrupted", "files_complete", "verification_required", "complete", "failed", "blocked", "stopped"})
                    or any(key in job and (not isinstance(job[key], str) or not job[key]) for key in ("source_username", "target_username"))
                    or any(key in job and (type(job[key]) is not int or not 1 <= job[key] <= 65535) for key in ("source_port", "target_port"))
                    or any(job.get(key) is not None and not isinstance(job[key], (int, float)) for key in ("created_at", "updated_at"))):
                raise ValueError("invalid history")
            item = {key: job[key] for key in ("id", "stage", "source_host", "target_host")}
            for key in ("folders", "source_username", "target_username", "source_port", "target_port", "created_at", "updated_at", "last_checked_at", "backup_name", "drive_folder_id", "drive_backup_id", "bytes", "files", "last_status", "last_error", "connection_error", "target_cleanup"):
                if key in job: item[key] = job[key]
            item["monitoring"] = job["id"] in ACTIVE
            if job.get("kind") == "replay":
                for key in ("kind", "request_id", "origin_job_id", "version", "original_host", "original_username",
                            "original_port", "preview", "completed_at", "cleaned", "partial", "progress", "alternate", "review"):
                    if key in job:
                        item[key] = job[key]
                creds = available_replay_credentials(job)
                item.update(monitoring=job["id"] in replay.tasks, original_ready="original" in creds,
                            target_ready="target" in creds, resume_ready=len(creds) == 2)
                result.append(item)
                continue
            item["resume_ready"] = job_connection(job["id"]) is not None
            if job["stage"] == "complete":
                reason = replay.ineligible(job, item["monitoring"])
                item.update(replay_available=not reason, replay_reason=reason,
                            original_ready=item["resume_ready"] or saved_first_target(job["id"], account_info(job, "target")) is not None)
            if not item["monitoring"] and pending_worker_sides(job):
                item["delete_needs_connection"] = cached_connection(job) is None
            if "mail_verification" in job:
                item["mail_verification"] = job["mail_verification"]
            result.append(item)
        except (OSError, ValueError, KeyError, TypeError):
            raise HTTPException(409, "Aktarım geçmişi okunamıyor: " + path.name + ". Yeni aktarım başlatmadan önce kaydı kurtarın.")
    result.sort(key=lambda item: item.get("created_at") or 0, reverse=True)
    linked = {}
    for row in result:
        if row.get("origin_job_id"):
            linked.setdefault(row["origin_job_id"], []).append(row["id"])
    for row in result:
        if row["id"] in linked:
            row["replay_ids"] = linked[row["id"]]
            if row.get("original_ready") is False and not row.get("kind"):
                row["original_ready"] = linked_first_target(row, result) is not None
    return result


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern="^[a-f0-9]{32}$")
    confirmed: bool = Field(strict=True)
    original_password: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    target: Endpoint | None = None


class ReplayAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(strict=True, ge=1)
    confirmed: bool = Field(default=False, strict=True)
    writes_paused: bool = Field(default=False, strict=True)
    digest: str | None = None
    original_password: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    target_password: SecretStr | None = Field(default=None, min_length=1, max_length=4096)


@app.post("/api/jobs/{identifier}/replay")
async def start_replay(identifier: str, body: ReplayRequest):
    async with PROBE_LOCK:
        return replay.start(identifier, body)


@app.post("/api/jobs/{identifier}/replay/{action}")
async def control_replay(identifier: str, action: str, body: ReplayAction):
    async with PROBE_LOCK:
        return replay.control(identifier, action, body)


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


async def ensure_drive(body):
    async with drive_control.lock:
        if drive_control.authorization_pending():
            raise HTTPException(409, "Google bağlantı onayı bekleniyor. Teknik ayarlardan bağlantıyı tamamlayın.")
        candidate = google_connection if google_connection.get("token") else drive_control.saved_connection()
        if candidate and candidate.get("token") and candidate.get("folder"):
            try:
                validated = await validate_drive(candidate)
            except HTTPException:
                google_connection.clear()
            else:
                drive_control.save_connection(validated)
                google_connection.clear()
                google_connection.update(validated)
                return validated
        for previous in saved_jobs():
            for side in ("target", "source"):
                endpoint = getattr(body, side)
                if (previous[side + "_host"] != endpoint.host or previous.get(side + "_username") != endpoint.username
                        or previous.get(side + "_port", 22) != endpoint.port):
                    continue
                try:
                    restored = await asyncio.to_thread(jobs.restore_drive, endpoint, previous["id"])
                    if not restored.get("folder"):
                        continue
                    validated = await validate_drive(restored)
                except Exception:
                    continue
                drive_control.save_connection(validated)
                google_connection.clear()
                google_connection.update(validated)
                return validated
        raise HTTPException(409, "Yedekleme bağlantısı hazır değil. Teknik ayarlardan bağlantıyı tamamlayın.")


async def trash_transfer_backup(record):
    parent = record.get("drive_folder_id")
    backup = record.get("drive_backup_id")
    if not parent and not backup:
        return
    name = record.get("backup_name", "")
    if (not isinstance(parent, str) or not re.fullmatch(r"[\w-]+", parent, re.ASCII)
            or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,240}", name)
            or not name.endswith("_" + record["id"])):
        raise HTTPException(409, "Drive yedeği bu aktarımla güvenli biçimde eşleştirilemedi.")
    async with drive_control.lock:
        candidate = google_connection if google_connection.get("token") else drive_control.saved_connection()
        drive = await validate_drive(candidate or {})
        if drive.get("folder", {}).get("id") != parent:
            raise HTTPException(409, "Bu aktarımın Drive klasörüne teknik ayarlardan bağlanın.")
        drive_control.save_connection(drive)
    headers = {"Authorization": "Bearer " + drive["token"]["access_token"]}
    url = "https://www.googleapis.com/drive/v3/files"
    try:
        async with httpx.AsyncClient(timeout=30, headers=headers) as client:
            if backup:
                if not isinstance(backup, str) or backup == parent or not re.fullmatch(r"[\w-]+", backup, re.ASCII):
                    raise HTTPException(409, "Drive yedek kimliği geçersiz.")
                result = await client.get(url + "/" + backup, params={"fields": "id,name,parents,mimeType,trashed"})
                result.raise_for_status()
                items = [result.json()]
            else:
                result = await client.get(url, params={
                    "q": f"'{parent}' in parents and name = '{name}' and trashed = false",
                    "fields": "nextPageToken,incompleteSearch,files(id,name,parents,mimeType,trashed)",
                })
                result.raise_for_status()
                found = result.json()
                if found.get("nextPageToken") or found.get("incompleteSearch"):
                    raise HTTPException(409, "Drive yedeği tekil olarak doğrulanamadı.")
                items = found["files"]
                if not items:
                    return
            if len(items) != 1:
                raise HTTPException(409, "Drive yedeği tekil olarak doğrulanamadı.")
            item = items[0]
            key = item["id"]
            if (not re.fullmatch(r"[\w-]+", key, re.ASCII) or key == parent or (backup and key != backup)
                    or item["name"] != name or parent not in item["parents"]
                    or item["mimeType"] != "application/vnd.google-apps.folder"):
                raise HTTPException(409, "Drive yedeği bu aktarımla eşleşmiyor.")
            if not item.get("trashed"):
                result = await client.patch(url + "/" + key, params={"fields": "trashed"}, json={"trashed": True})
                result.raise_for_status()
                if result.json().get("trashed") is not True:
                    raise HTTPException(502, "Drive yedeğinin Çöp Kutusu’na taşındığı doğrulanamadı.")
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        raise HTTPException(502, "Drive yedeği silinemedi. Aktarım kaydı korunuyor.") from None


class DeleteTransfer(BaseModel):
    confirmed: bool
    connections: Connections | None = None


@app.delete("/api/jobs/{identifier}")
async def delete_transfer(identifier: str, body: DeleteTransfer):
    if not body.confirmed:
        raise HTTPException(400, "Silme işlemi için onay gerekli.")
    async with PROBE_LOCK:
        path = job_path(identifier)
        record = next((row for row in saved_jobs() if row["id"] == identifier), None)
        if not record:
            raise HTTPException(404, "Aktarım bulunamadı.")
        if (record["monitoring"]
                or record["stage"] not in ("failed", "complete", "blocked", "stopped", "verification_required")):
            raise HTTPException(409, "Aktif aktarım silinemez.")
        if record.get("replay_ids"):
            raise HTTPException(409, "Bağlı denemeler silinmeden asıl aktarım silinemez.")
        if record.get("kind") and (record["stage"] in REPLAY_RESERVED or not record["cleaned"]):
            raise HTTPException(409, "Önce denemeyi sonuçlandırın ve geçici kopyaları temizleyin.")
        pending = pending_worker_sides(record)
        if pending:
            connection = body.connections or cached_connection(record)
            if connection is None:
                raise HTTPException(409, "Bu kaydın durduğunu doğrulamak için silme penceresini yeniden açıp bağlantı şifrelerini girin.")
            record = load_job(identifier, connection)
            try:
                statuses = await asyncio.gather(*(asyncio.to_thread(jobs.status, getattr(connection, side), identifier)
                                                  for side in pending))
            except Exception:
                raise HTTPException(409, "Uzak işlemin durduğu doğrulanamadı. Kayıt ve yedek korunuyor.") from None
            if any(status.get("worker_running") is not False for status in statuses):
                raise HTTPException(409, "Uzak işlem hâlâ çalışıyor veya durduğu doğrulanamadı. Kayıt ve yedek korunuyor.")
            record["last_status"].update(zip(pending, statuses))
            persist_job(record)
        if not record.get("kind"):
            await trash_transfer_backup(record)
        path.with_suffix(".files").unlink(missing_ok=True)
        path.with_suffix(".connection").unlink(missing_ok=True)
        path.unlink()
        RESUME_CONNECTIONS.pop(identifier, None)
        return {"deleted": True}


def can_resume_publication(target):
    return (target.get("stage") == "publication_blocked"
            or (target.get("stage") == "blocked" and target.get("error") in
                ("NEW_TARGET_FILE_REQUIRES_REVIEW", "TARGET_MAIL_DATA_ALREADY_EXISTS", "ARCHIVE_NOT_STAGED_AND_VERIFIED",
                 "CPANEL_ADD_POP_FAILED", "TARGET_MAILBOX_QUOTA_LIMIT")))


def remember_resume_connection(identifier, body):
    reservation = (body,)
    RESUME_CONNECTIONS[identifier] = reservation

    def expire():
        if RESUME_CONNECTIONS.get(identifier) is reservation:
            RESUME_CONNECTIONS.pop(identifier, None)

    asyncio.get_running_loop().call_later(30 * 60, expire)


async def monitor_transfer(identifier, body):
    try:
        while True:
            body = ACTIVE.get(identifier, body)
            try:
                value = await migration_status(identifier, body)
                target, source = value["target"], value["source"]
                if (target.get("stage") in ("complete", "publication_blocked")
                        or source.get("stage") in ("archive_ready", "indexing_backup", "uploading", "publishing_archive", "uploaded")):
                    try:
                        await asyncio.to_thread(cache_inventory, identifier, body, target.get("stage") == "complete")
                    except Exception:
                        pass  # Inventory display must not block transfer or verification.
                if target.get("stage") == "complete":
                    record = load_job(identifier, body)
                    if "mail" not in record.get("folders", ["mail"]):
                        record["stage"] = "complete"
                        record.pop("last_error", None)
                        persist_job(record)
                        await clean_completed_target(identifier, body)
                        return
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
                    if load_job(identifier, body)["stage"] in ("blocked", "stopped", "complete", "verification_required"):
                        remember_resume_connection(identifier, body)
                        return
            except HTTPException as error:
                record = load_job(identifier, body)
                record["connection_error"] = error.detail
                persist_job(record)
            await asyncio.sleep(20)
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
    admit_account(body.target, identifier)


def admit_account(target, identifier=None, history=None):
    info = endpoint_info(target)
    for previous in history if history is not None else saved_jobs():
        stages = REPLAY_RESERVED if previous.get("kind") else {
            "preparing", "prepared", "starting", "running", "start_interrupted", "files_complete"}
        if previous["id"] == identifier or previous["stage"] not in stages:
            continue
        other = account_info(previous, "target")
        if other["username"] and other["username"] != target.username:
            continue
        if ((other["host"], other["port"]) == (target.host, target.port)
                or server_keys(info) & server_keys(other)):
            raise HTTPException(409, "Bu hedef hesapta devam eden aktarım var. Listedeki aktarımın durumunu kontrol edin.")


def operation_error(error, body):
    if isinstance(error, HTTPException):
        return error.detail
    if isinstance(error, jobs.SSHConnectionError):
        return jobs.connection_detail(error, body)
    return str(error) if isinstance(error, RuntimeError) else type(error).__name__


@app.post("/api/transfers")
async def create_transfer(body: Migration):
    async with PROBE_LOCK:
        admit_target(body)
        record = new_record(body)
        persist_job(record)
        try:
            save_connection(record["id"], body)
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
            record["last_error"] = operation_error(error, body)
            persist_job(record)
            remember_resume_connection(record["id"], body)
            raise HTTPException(409, "Aktarım başlatılamadı: " + record["last_error"])


@app.post("/api/jobs/prepare")
async def prepare_migration(body: Migration):
    async with PROBE_LOCK:
        admit_target(body)
        record = new_record(body)
        persist_job(record)
        try:
            save_connection(record["id"], body)
            google = await ensure_drive(body)
            record["drive_folder_id"] = google["folder"]["id"]
            record = await asyncio.to_thread(jobs.prepare, body, google, record)
            persist_job(record)
            return record
        except Exception as error:
            record["stage"] = "failed"
            record["last_error"] = operation_error(error, body)
            persist_job(record)
            remember_resume_connection(record["id"], body)
            raise HTTPException(409, "Hazırlık tamamlanamadı: " + record["last_error"])


@app.post("/api/jobs/{identifier}/start")
async def start_migration(identifier: str, body: Connections):
    async with PROBE_LOCK:
        return await start_workers(identifier, body)


async def start_workers(identifier, body, recover=False, source_uploaded=False):
    job = load_job(identifier, body)
    admit_target(body, identifier)
    if job["stage"] != ("start_interrupted" if recover else "prepared"):
        raise HTTPException(409, "Aktarım zaten başlatılmış; durumunu kontrol edin.")
    save_connection(identifier, body)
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
            if not source_uploaded:
                await asyncio.to_thread(jobs.launch, body.source, identifier, "send")
        job = load_job(identifier, body)
        if job["stage"] == "starting":
            job["stage"] = "running"
        job.pop("last_error", None)
        persist_job(job)
        return job
    except Exception as error:
        job = load_job(identifier, body)
        if job["stage"] == "starting":
            job["stage"] = "start_interrupted"
        job["last_error"] = (jobs.connection_detail(error, body) if isinstance(error, jobs.SSHConnectionError)
                             else "Başlatma tamamlanamadı. Yeniden bağlanarak uzaktaki durumu kontrol edin.")
        persist_job(job)
        remember_resume_connection(identifier, body)
        raise HTTPException(409, job["last_error"])


@app.post("/api/jobs/{identifier}/retry")
async def retry_transfer(identifier: str, body: Connections | None = None, website_only: bool = False):
    async with PROBE_LOCK:
        supplied = body is not None
        body = get_job_connection(identifier, body)
        job = load_job(identifier, body)
        if identifier in ACTIVE or job["stage"] not in ("failed", "blocked", "stopped", "start_interrupted"):
            raise HTTPException(409, "Bu aktarım yeniden başlatılamıyor. Güncel durumunu kontrol edin.")
        admit_target(body, identifier)
        if website_only:
            if (job["stage"] != "failed" or job.get("drive_backup_id") or job.get("last_status")
                    or "public_html" not in job.get("folders", [])):
                raise HTTPException(409, "Yalnızca hazırlıkta duran ve yedeği olmayan bir aktarım siteyle sınırlandırılabilir.")
            job["folders"] = ["public_html"]
            persist_job(job)
        if supplied:
            save_connection(identifier, body)
        remember_resume_connection(identifier, body)
        try:
            if job["stage"] == "start_interrupted":
                await migration_status(identifier, body)
                job = load_job(identifier, body)
            if job["stage"] == "start_interrupted":
                await start_workers(identifier, body, recover=True)
            elif job["stage"] == "failed":
                migration = Migration(source=body.source, target=body.target, folders=job["folders"])
                google = await ensure_drive(body)
                folder = google["folder"]["id"]
                if job.get("drive_folder_id", folder) != folder:
                    raise RuntimeError("BACKUP_FOLDER_MISMATCH")
                job = await asyncio.to_thread(jobs.prepare, migration, google, dict(job, drive_folder_id=folder), retry=True)
                persist_job(job)
                await start_workers(identifier, body)
            elif job["stage"] in ("blocked", "stopped"):
                source, target = await asyncio.gather(asyncio.to_thread(jobs.status, body.source, identifier),
                                                      asyncio.to_thread(jobs.status, body.target, identifier))
                source_uploaded = source["stage"] == "uploaded"
                if (not archive_retry_allowed("source", source) or not archive_retry_allowed("target", target)
                        or (target.get("error") == "INVALID_ARCHIVE_MANIFEST" and not source_uploaded)):
                    raise HTTPException(409, "Sunucudaki aşama güvenli yeniden denemeye uygun değil. Aktarım kaydı korunuyor.")
                await asyncio.to_thread(jobs.reset_archive_retry, body.target, identifier, "target")
                await asyncio.to_thread(jobs.reset_archive_retry, body.source, identifier, "source")
                job["stage"] = "prepared"
                job.pop("last_status", None)
                job.pop("connection_error", None)
                persist_job(job)
                await start_workers(identifier, body, source_uploaded=source_uploaded)
        except HTTPException:
            raise
        except Exception as error:
            detail = operation_error(error, body)
            job = load_job(identifier, body)
            if job["stage"] == "failed" or isinstance(error, jobs.SSHConnectionError):
                job["last_error"] = detail
                persist_job(job)
            raise HTTPException(409, "Aktarım yeniden başlatılamadı: " + detail) from None
        RESUME_CONNECTIONS.pop(identifier, None)
        begin_monitor(identifier, body)
        return {"id": identifier, "stage": load_job(identifier, body)["stage"]}


@app.post("/api/jobs/{identifier}/status")
async def migration_status(identifier: str, body: Connections):
    job = load_job(identifier, body)
    protect_origin(job)
    try:
        sides = ("source", "target")
        results = await asyncio.gather(*(asyncio.to_thread(jobs.status, getattr(body, side), identifier)
                                         for side in sides), return_exceptions=True)
        job = load_job(identifier, body)
        protect_origin(job)
        now = time.time()
        if any(isinstance(result, Exception) for result in results):
            last = job.setdefault("last_status", {})
            for side, result in zip(sides, results):
                if isinstance(result, dict):
                    last[side] = dict(result, checked_at=now)
            if last.get("target", {}).get("stage") == "complete" and job["stage"] == "running":
                job["stage"] = "files_complete"
            persist_job(job)
            errors = [jobs.connection_detail(result, body) for result in results if isinstance(result, jobs.SSHConnectionError)]
            raise HTTPException(409, " ".join(errors) or "Bağlantı bekleniyor; sunucudaki aktarım devam edebilir.")
        source, target = (dict(result, checked_at=now) for result in results)
        job["last_status"] = {"source": source, "target": target}
        job["last_checked_at"] = now
        if source.get("backup_folder_id"):
            job["drive_backup_id"] = source["backup_folder_id"]
        job.pop("connection_error", None)
        if target.get("stage") == "complete" and job["stage"] in ("prepared", "starting", "running", "start_interrupted", "blocked"):
            job["stage"] = "files_complete"
        elif job["stage"] not in ("complete", "verification_required") and any(item.get("stage") in ("blocked", "publication_blocked") for item in (source, target)):
            failure = next((item["error"] for item in (target, source)
                            if item.get("error") and item["error"] != "STOP_REQUESTED"), None)
            stopped = any(item.get("error") == "STOP_REQUESTED" for item in (source, target))
            if stopped and not failure and not can_resume_publication(target):
                if all(item.get("worker_running") is False for item in (source, target)):
                    job["stage"] = "stopped"
                    job.pop("last_error", None)
            else:
                job["stage"] = "blocked"
                if failure:
                    failed_side = "Hedef" if target.get("error") == failure else "Kaynak"
                    details = (target if failed_side == "Hedef" else source).get("capacity")
                    job["last_error"] = f"{failed_side}: {jobs.capacity_detail(failure, details)}" if details else failure
                else:
                    job["last_error"] = "Mevcut dosyalarla çakışma var; teknik inceleme gerekli."
        persist_job(job)
        return {"id": identifier, "source": source, "target": target}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(409, "Durum alınamadı; sunucudaki aktarım kontrol bağlantısından bağımsız devam eder.")


@app.post("/api/jobs/{identifier}/stop")
async def stop_migration(identifier: str, body: Connections):
    protect_origin(load_job(identifier, body))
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
    async with PROBE_LOCK:
        job = load_job(identifier, body)
        if job["stage"] == "complete":
            raise HTTPException(409, "Tamamlanmış aktarım tekrar yayınlanamaz.")
        admit_target(body, identifier)
        try:
            result = await asyncio.to_thread(jobs.publish, body.target, identifier)
        except Exception as error:
            raise HTTPException(409, "Yayınlama başlatılamadı: " + (str(error) if isinstance(error, RuntimeError) else type(error).__name__))
        job["stage"] = "running"
        persist_job(job)
        begin_monitor(identifier, body)
        return result


@app.post("/api/jobs/{identifier}/resume-publication")
async def resume_publication(identifier: str, body: Connections | None = None):
    async with PROBE_LOCK:
        supplied = body is not None
        body = get_job_connection(identifier, body)
        job = load_job(identifier, body)
        if job["stage"] != "blocked" or identifier in ACTIVE:
            raise HTTPException(409, "Bu aktarım yayınlamayı beklemiyor.")
        admit_target(body, identifier)
        target = (job.get("last_status") or {}).get("target", {})
        if not can_resume_publication(target):
            raise HTTPException(409, "Bu aktarım hazır yedekten devam etmeye uygun değil.")
        if supplied:
            save_connection(identifier, body)
        try:
            await asyncio.to_thread(jobs.publish, body.target, identifier, align_mail=True)
        except Exception as error:
            try:
                await migration_status(identifier, body)
            except HTTPException:
                pass
            detail = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            raise HTTPException(409, "Yayınlama başlatılamadı: " + detail) from None
        job = load_job(identifier, body)
        job["stage"] = "running"
        job.pop("last_error", None)
        persist_job(job)
        RESUME_CONNECTIONS.pop(identifier, None)
        begin_monitor(identifier, body)
        return {"id": identifier, "stage": "running"}


async def clean_completed_target(identifier, body):
    job = load_job(identifier, body)
    if job["stage"] != "complete" or ("mail" in job.get("folders", ["mail"])
                                      and not (job.get("mail_verification") or {}).get("matching")):
        raise HTTPException(409, "Temizlik için aktarım doğrulamasının tamamlanması gerekiyor.")
    if job.get("target_cleanup", {}).get("cleaned"):
        return job["target_cleanup"]
    backup_id = job.get("drive_backup_id")
    if not backup_id:
        result = {"cleaned": False, "reason": "CLEANUP_DRIVE_BACKUP_NOT_VERIFIED"}
    else:
        try:
            result = await asyncio.to_thread(jobs.clean_target_copies, body.target, identifier, backup_id, job.get("backup_name"))
        except RuntimeError as error:
            reason = str(error)
            result = {"cleaned": False, "reason": reason if re.fullmatch(r"[A-Z_]+", reason) else "TARGET_CLEANUP_FAILED"}
        except OSError:
            result = {"cleaned": False, "reason": "TARGET_CLEANUP_FAILED"}
    job = load_job(identifier, body)
    job["target_cleanup"] = result
    persist_job(job)
    return result


@app.post("/api/jobs/{identifier}/cleanup")
async def cleanup_transfer(identifier: str):
    async with PROBE_LOCK:
        return await clean_completed_target(identifier, get_job_connection(identifier, None))


@app.post("/api/jobs/{identifier}/verify-mail")
async def verify_mail(identifier: str, body: Connections):
    job = load_job(identifier, body)
    protect_origin(job)
    if "mail" not in job.get("folders", ["mail"]):
        raise HTTPException(409, "Bu aktarım posta dosyalarını içermiyor.")
    try:
        target_state = await asyncio.to_thread(jobs.status, body.target, identifier)
        if target_state.get("stage") != "complete":
            raise HTTPException(409, "Önce hedefte yayınlama ve dosya doğrulaması tamamlanmalı.")
        async def read_mail_statuses():
            return await asyncio.gather(asyncio.to_thread(jobs.mail_status, body.source, identifier),
                                        asyncio.to_thread(jobs.mail_status, body.target, identifier))

        source, target = await read_mail_statuses()
        def comparable(value):
            return sorted((box["email"], folder["mailbox"], folder["messages"], folder["vsize"])
                          for box in value["accounts"] for folder in box["folders"])
        expected = comparable(source)
        if source.get("messages", 0) > 0 and target.get("messages") == 0 and target_state.get("mdbox_storage_files_verified"):
            try:
                await asyncio.to_thread(jobs.enable_mdbox_mailboxes, body.target, identifier)
            except (RuntimeError, OSError, paramiko.SSHException):
                pass
            else:
                # Dovecot may still report the previous mailbox format immediately after activation.
                for delay in (0, 2, 5, 10):
                    if delay:
                        await asyncio.sleep(delay)
                    target = await asyncio.to_thread(jobs.mail_status, body.target, identifier)
                    if comparable(target) == expected:
                        break
        matches = expected == comparable(target)
        for delay in (5, 15, 30):
            if matches or not any(count > 0 and size == 0 for status in (source, target)
                                  for _, _, count, size in comparable(status)):
                break
            # A nonempty folder with zero bytes can be a stale Dovecot index.
            await asyncio.sleep(delay)
            source, target = await read_mail_statuses()
            matches = comparable(source) == comparable(target)
        job = load_job(identifier, body)
        protect_origin(job)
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
        if matches:
            await clean_completed_target(identifier, body)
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
async def reconnect(identifier: str, body: Connections | None = None):
    async with PROBE_LOCK:
        supplied = body is not None
        body = get_job_connection(identifier, body)
        record = load_job(identifier, body)
        protect_origin(record)
        if supplied:
            save_connection(identifier, body)
        try:
            value = await migration_status(identifier, body)
        except HTTPException:
            if record["stage"] not in ("running", "files_complete") or identifier in ACTIVE:
                raise
            begin_monitor(identifier, body)
            return {"id": identifier, "stage": load_job(identifier, body)["stage"]}
        if record["stage"] == "start_interrupted" and load_job(identifier, body)["stage"] == "start_interrupted":
            await start_workers(identifier, body, recover=True)
            value = await migration_status(identifier, body)
    if any(value[side].get("stage") in ("blocked", "publication_blocked") for side in ("source", "target")):
        if load_job(identifier, body)["stage"] in ("starting", "running", "start_interrupted", "files_complete"):
            begin_monitor(identifier, body)
        elif await stop_blocked_peer(identifier, body, value):
            ACTIVE.pop(identifier, None)
        else:
            ACTIVE[identifier] = body
    else:
        begin_monitor(identifier, body)
    return value


@app.post("/api/jobs/{identifier}/restore-drive")
async def restore_backup_connection(identifier: str, body: Connections | None = None):
    supplied = body is not None
    body = get_job_connection(identifier, body)
    load_job(identifier, body)
    value = await ensure_drive(body)
    if supplied:
        save_connection(identifier, body)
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


def cache_inventory(identifier, body, target_first=False):
    path = job_path(identifier).with_suffix(".files")
    if path.exists():
        return
    endpoints = (body.target, body.source) if target_first else (body.source, body.target)
    for endpoint in endpoints:
        try:
            entries = jobs.file_list(endpoint, identifier, inventory=True)["entries"]
            break
        except Exception:
            continue
    else:
        raise RuntimeError("Aktarım envanteri alınamadı.")
    with tempfile.NamedTemporaryFile(mode="w", dir=DATA, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(entries, stream)
            stream.flush()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


@app.get("/api/jobs/{identifier}/files")
async def saved_transfer_files(identifier: str, offset: int = 0):
    job = job_path(identifier)
    if not job.is_file():
        raise HTTPException(404, "Aktarım bulunamadı.")
    if offset < 0:
        raise HTTPException(422, "Geçersiz sayfa.")
    path = job.with_suffix(".files")
    if not path.is_file():
        raise HTTPException(409, "Bu aktarım için kayıtlı dosya listesi henüz yok.")
    entries = await asyncio.to_thread(lambda: json.loads(path.read_text()))
    return {"entries": entries[offset:offset + 100], "total": len(entries), "offset": offset}


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Pydantic's default response includes submitted passwords in invalid input.
    return JSONResponse({"detail": "Alanları kontrol edin: geçerli sunucu, kullanıcı, şifre ve port gerekli."}, status_code=422)


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = request.headers.get("host")
    if host in {"localhost:8091", "127.0.0.1:8091"} and request.method in {"GET", "HEAD"} and request.url.path == "/":
        return RedirectResponse("http://127.0.0.1:8090/", status_code=307, headers={"Cache-Control": "no-store"})
    allowed = {"localhost:8090", "127.0.0.1:8090"}
    if host not in allowed:
        return JSONResponse({"detail": "Yalnızca yerel panel kullanılabilir."}, status_code=403)
    if request.method not in {"GET", "HEAD"}:
        origin = request.headers.get("origin")
        if origin and origin not in {"http://localhost:8090", "http://127.0.0.1:8090"}:
            return JSONResponse({"detail": "Geçersiz kaynak."}, status_code=403)
        if not secrets.compare_digest(request.headers.get("x-csrf-token", ""), TOKEN):
            return JSONResponse({"detail": "Paneli yenileyin.", "code": "csrf_expired"}, status_code=403)
    response = await call_next(request)
    style_nonce = getattr(request.state, "style_nonce", None)
    style_policy = "style-src 'self'"
    if style_nonce:
        style_policy += f" 'nonce-{style_nonce}'"
    response.headers.update({
        "Cache-Control": "no-store",
        "X-CSRF-Token": TOKEN,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": (
            f"default-src 'self'; script-src 'self'; {style_policy}; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        ),
    })
    return response


def read_hosts():
    try:
        return Hosts.model_validate_json((DATA / "settings.json").read_text()).model_dump()
    except (OSError, ValueError):
        return {"source": "", "target": ""}


@app.get("/health")
def health():
    return {"status": "ok"}


def render_panel(request: Request, template: str) -> str:
    # UI SDK generates styles for modal focus and hidden component states.
    nonce = secrets.token_urlsafe(24)
    request.state.style_nonce = nonce
    return Path(__file__).with_name(template).read_text().replace(
        "__TOKEN__", TOKEN
    ).replace("__STYLE_NONCE__", nonce)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return render_panel(request, "index.html")


@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request):
    return render_panel(request, "settings.html")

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
    client = None
    try:
        client = jobs.connect(endpoint)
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
    except jobs.SSHConnectionError as error:
        return {"status": "BLOCKED", "message": str(error)}
    except paramiko.SSHException as error:
        return {"status": "BLOCKED", "message": jobs.ssh_failure_message(error)}
    except (socket.timeout, TimeoutError):
        return {"status": "BLOCKED", "message": "SSH bağlantısı veya yetenek kontrolü zaman aşımına uğradı."}
    except Exception:
        return {"status": "BLOCKED", "message": "SSH yetenek kontrolü tamamlanamadı. Sunucu, port ve hesap erişimini kontrol edin."}
    finally:
        if client is not None:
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
