"""Panel-side orchestration. Persist decisions before sending any remote write."""
import asyncio
import json
import os
import tempfile
from pathlib import Path
import re

from fastapi import HTTPException

from . import drive_control, jobs, main as panel
from .replay_preview import mail_summary


tasks = {}
ACTIONS = {
    "approve": {"awaiting_approval"},
    "recheck": {"blocked", "awaiting_approval"},
    "stop": {"preparing", "awaiting_approval", "publishing", "reconciling", "blocked"},
    "reconnect": {"preparing", "publishing", "reconciling", "stopping"},
    "verify": {"verification_required"},
    "close": {"verification_required"},
    "cleanup": {"complete", "stopped", "failed"},
}
ERRORS = {
    "REPLAY_ORIGINAL_KEY_UNAVAILABLE": "İlk hedefte geçerli özel anahtar bulunamadı.",
    "JOB_DIRECTORY_NOT_FOUND": "İlk hedefe bağlanıldı ancak eski aktarım dizini bulunamadı. "
                               "İlk hedefin sunucu yedeğinden özgün aktarım dizinini ve GPG anahtarını geri yükleyin.",
    "REPLAY_GPG_UNSUPPORTED": "Sunucudaki GPG farklı hesaba aktarımı desteklemiyor. İlk hesabı seçebilirsiniz.",
    "REPLAY_HOST_CHANGED": "SSH sunucu kimliği değişti. Güvenilen anahtarları kontrol edin.",
    "REPLAY_PLAN_CHANGED": "Önizlemeden sonra hedef değişti. Yayın başlamadı. Yeniden kontrol edin.",
    "REPLAY_MAIL_MISMATCH": "Yayın sonrası posta sonuçları ilk aktarım ile eşleşmedi.",
    "REPLAY_TOKEN_EXPIRED": "Drive erişim süresi doldu. Yeniden kontrol edin.",
    "ENCRYPTED_ARCHIVE_CHECKSUM_MISMATCH": "İndirilen yedeğin boyutu veya özeti eşleşmedi.",
    "REPLAY_ARCHIVE_CHANGED": "Drive yedeğinin kimliği veya sürümü değişti. Yeniden kontrol edin.",
    "ARCHIVE_DECRYPTION_FAILED": "Yedek ilk hedefin anahtarıyla açılamadı.",
    "REPLAY_GPG_FAILED": "Şifre çözme işlemi doğrulanamadı. GPG ve anahtar erişimini kontrol edin.",
}


def message(error):
    if isinstance(error, jobs.SSHConnectionError):
        return "SSH erişimi sağlanamadı. Kayıtlı hesap şifresini ve sunucu bağlantısını kontrol edin."
    code = str(error)
    if code in ERRORS:
        return ERRORS[code]
    if code.startswith(("TARGET_MAIL", "SOURCE_MAIL", "MAIL_STATUS")):
        return "Hedefte yeni veya farklı posta, hesap ya da kota bilgisi var veya eşleşme doğrulanamadı."
    if code.startswith("INSUFFICIENT_"):
        return "Hedefte disk alanı, inode veya hesap kotası yetersiz."
    return "İşlem doğrulanamadı. Hedef bağlantısını, arşivi ve sunucu izinlerini kontrol edin."


def historical_mail(job):
    if "mail" not in job["folders"]:
        return None
    proof = job["mail_verification"]
    if proof["matching"] is not True or mail_summary(proof["source"]) != mail_summary(proof["target"]):
        raise ValueError()
    return proof["source"]


def ineligible(job, active):
    if job.get("kind") or job["stage"] != "complete" or active:
        return "Yalnızca tamamlanmış ilk aktarım kullanılabilir."
    if not all(job.get(key) for key in ("drive_folder_id", "drive_backup_id", "backup_name",
                                         "source_username", "target_username", "folders")):
        return "İlk aktarımın Drive, hesap veya klasör bilgileri eksik."
    if (type(job.get("bytes")) is not int or job["bytes"] < 0
            or type(job.get("created_at")) not in (int, float) or job["created_at"] <= 0):
        return "İlk aktarımın tarihi veya boyutu eksik."
    try:
        panel.Migration.selected_roots(job["folders"])
    except (ValueError, TypeError):
        return "Yedek kapsamı doğrulanamadı."
    try:
        historical_mail(job)
    except (KeyError, RuntimeError, TypeError, ValueError):
        return "İlk aktarımın posta doğrulaması eksik veya tutarsız."
    return None


def endpoint(info, password):
    try:
        return panel.Endpoint(**info, password=password)
    except ValueError:
        raise HTTPException(409, "Hesap bilgilerini kontrol edip gerekli hedef şifresini girin.") from None


def start(identifier, body):
    origin = panel.read_record(identifier)
    reason = ineligible(origin, identifier in panel.ACTIVE)
    if reason or not body.confirmed:
        raise HTTPException(409, reason or "Yedek hazırlama onayı gerekiyor.")
    first = panel.account_info(origin, "target")
    source = panel.account_info(origin, "source")
    target = panel.endpoint_info(body.target) if body.target else first
    keys = [panel.server_keys(info) for info in (source, first, target)]
    if not all(keys):
        raise HTTPException(409, "Kaynak ve seçilen hesaplar için güvenilir SSH sunucu kaydı gerekiyor.")
    for info, trusted in zip((first, target), keys[1:]):
        if info["username"] == source["username"] and trusted & keys[0]:
            raise HTTPException(409, "İlk kaynak hesap hedef olarak kullanılamaz.")
    alternate = first["username"] != target["username"] or not keys[1] & keys[2]
    history = panel.saved_jobs()
    original = endpoint(first, body.original_password) if body.original_password else panel.saved_first_target(identifier, first)
    if original is None:
        original = panel.linked_first_target(origin, history)
    if original is None:
        original = endpoint(first, body.target.password if body.target and not alternate else None)
    destination = body.target if alternate else original
    pinned = {role: sorted(jobs.key_digest(k) for k in trusted) for role, trusted in
              (("original", keys[1]), ("target", keys[2] if alternate else keys[1]))}
    job = panel.reserve_replay(origin, original, destination, body.request_id, history=history,
                               alternate=alternate, keys=pinned, mail=historical_mail(origin))
    if any(row["id"] == job["id"] for row in history):
        return {"id": job["id"], "stage": job["stage"]}
    return launch(job, "prepare", {"original": original, "target": destination})


def control(identifier, action, body):
    job = panel.read_record(identifier)
    if (job.get("kind") != "replay" or job["version"] != body.version
            or job["stage"] not in ACTIONS.get(action, ()) or identifier in tasks and action != "stop"):
        raise HTTPException(409, "Deneme durumu değişti. Listeyi yenileyin.")
    if action in ("approve", "recheck", "close") and not body.confirmed:
        raise HTTPException(409, "İşlem için onay gerekiyor.")
    if action == "approve" and (not body.writes_paused or job["preview"]["conflict_count"]
                                or body.digest != job["preview"]["digest"]):
        raise HTTPException(409, "Yazmaları durdurup güncel ve çakışmasız önizlemeyi onaylayın.")
    if action == "close" and not job.get("partial"):
        raise HTTPException(409, "Kısmi sonuç henüz doğrulanmadı.")
    credentials = panel.available_replay_credentials(job)
    for role in ("original", "target"):
        password = getattr(body, role + "_password")
        if role == "target" and not job["alternate"]:
            credentials[role] = credentials["original"]
        elif password or role not in credentials:
            credentials[role] = endpoint(panel.account_info(job, role), password)
    if action in ("recheck", "approve"):
        panel.admit_account(credentials["target"], identifier)
    if body.original_password or body.target_password:
        panel.save_replay_credentials(job, credentials)
        if body.original_password:
            job.pop("original_rejected", None)
    job["version"] += 1
    if action == "stop":
        job["stage"] = "stopping"
    elif action == "approve":
        job.update(stage="publishing", approved=body.digest)
    elif action == "recheck":
        job.update(stage="preparing")
        job.pop("preview", None)
        job.pop("approved", None)
    return launch(job, action, credentials)


def launch(job, action, credentials):
    identifier = job["id"]
    job.pop("last_error", None)
    panel.persist_job(job)
    tasks[identifier] = asyncio.create_task(Attempt(job, credentials).run(action))
    return {"id": identifier, "stage": job["stage"]}


class AttemptTaskSuperseded(Exception):
    pass


class Attempt:
    def __init__(self, job, credentials):
        self.job = job
        self.credentials = credentials
        self.identifier = job["id"]

    def current(self):
        if tasks.get(self.identifier) is not asyncio.current_task():
            raise AttemptTaskSuperseded()

    def save(self, **changes):
        self.current()
        self.job.update(changes)
        panel.persist_job(self.job)

    async def call(self, role, action, **options):
        self.current()
        job = self.job
        if role not in job["roles"]:
            job["roles"].append(role)
            self.save()
        options.update(origin=job["origin_job_id"], generation=job["generation"])
        try:
            result = await asyncio.to_thread(jobs.replay_call, self.credentials[role], job["keys"][role],
                                             self.identifier, action, options)
        except jobs.SSHConnectionError as error:
            if error.credentials_rejected and (role == "original" or not job["alternate"]):
                self.save(original_rejected=True)
            raise
        self.current()
        return result

    async def archive(self, evidence):
        origin = panel.read_record(self.job["origin_job_id"])
        try:
            pin, token = await drive_control.replay_archive(origin, evidence)
        except HTTPException as error:
            self.save(last_error=error.detail)
            raise
        self.current()
        if evidence and "file_id" in evidence and pin != evidence:
            raise RuntimeError("REPLAY_ARCHIVE_CHANGED")
        return pin, token

    def options(self):
        return {key: self.job[key] for key in ("binding", "manifest_sha256", "mail")}

    async def prepare(self):
        job = self.job
        self.save(progress="İlk hedefin anahtarı ve Drive yedeği doğrulanıyor.")
        first = "original" if job["alternate"] else "target"
        original = await self.call(first, "original", alternate=job["alternate"])
        pin, token = await self.archive(original["evidence"])
        binding = dict(archive=pin, attempt=self.identifier, generation=job["generation"],
                       origin=job["origin_job_id"], folders=job["folders"], keys=job["keys"],
                       target=panel.account_info(job, "target"))
        self.save(binding=binding, progress="Şifreli yedek indiriliyor ve doğrulanıyor.")
        if job["alternate"]:
            recipient = await self.call("target", "recipient")
        for role in job["roles"]:
            if role != first:
                _, token = await self.archive(pin)
            for attempt in range(2):
                try:
                    await self.call(role, "download", binding=binding, token=token)
                    break
                except RuntimeError as error:
                    if attempt or str(error) != "REPLAY_TOKEN_EXPIRED":
                        raise
                    _, token = await self.archive(pin)
        options = {}
        if job["alternate"]:
            sealed = await self.call("original", "seal", binding=binding, recipient=recipient)
            options["envelope"] = sealed["envelope"]
        self.save(progress="Yedek hedefin özel dizininde açılıyor.")
        staged = await self.call("target", "stage", binding=binding, **options)
        self.save(manifest_sha256=staged["manifest_sha256"], progress="Hedef ve yedek karşılaştırılıyor.")
        await self.inventory()
        preview = await self.call("target", "preview", **self.options())
        if not re.fullmatch("[0-9a-f]{64}", preview["digest"]):
            raise ValueError()
        if preview["conflict_count"]:
            self.save(preview=preview, last_error="Hedefte çakışan dosyalar var. Yayın başlamadı.")
            await self.finish("blocked")
        else:
            self.save(preview=preview, stage="awaiting_approval")

    async def inventory(self):
        path = panel.job_path(self.identifier).with_suffix(".files")
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
            try:
                stream.write("[")
                offset = 0
                while True:
                    page = await self.call("target", "inventory", offset=offset)
                    entries = page["entries"]
                    if offset and entries:
                        stream.write(",")
                    data = await asyncio.to_thread(json.dumps, entries)
                    stream.write(data[1:-1])
                    if page.get("next_offset") is None:
                        break
                    if not entries or page["next_offset"] != offset + len(entries):
                        raise ValueError()
                    offset = page["next_offset"]
                stream.write("]")
                stream.flush()
                self.current()
                os.replace(stream.name, path)
            finally:
                Path(stream.name).unlink(missing_ok=True)

    async def cleanup(self):
        clean = True
        for role in self.job["roles"]:
            try:
                result = await self.call(role, "cleanup")
                clean &= result.get("cleaned") is True
            except AttemptTaskSuperseded:
                raise
            except Exception:
                clean = False
        self.save(cleaned=clean)
        if not clean:
            self.save(last_error=(self.job.get("last_error", "") + " Geçici kopyalar temizlenemedi.").strip())
        return clean

    async def finish(self, stage, **changes):
        if stage in ("complete", "stopped"):
            self.job.pop("last_error", None)
        self.save(stage=stage, **changes)
        await self.cleanup()

    async def success(self, result):
        if (result.get("verified") is not True or result.get("digest") != self.job["approved"]
                or type(result.get("completed_at")) not in (float, int)):
            raise RuntimeError("REPLAY_APPROVAL_MISMATCH")
        await self.finish("complete", completed_at=result["completed_at"], partial=False)

    async def reconcile(self, closing=False):
        job = self.job
        stopping = job["stage"] == "stopping"
        self.save(progress="Uzak işlemlerin sonucu kontrol ediliyor.")
        states = {}
        for role in job["roles"]:
            try:
                states[role] = await self.call(role, "stop" if stopping else "status")
            except AttemptTaskSuperseded:
                raise
            except Exception:
                states[role] = {}
        target = states.get("target", {})
        if (any(state.get("running") is not False for state in states.values())
                or job.get("dispatched") and (target.get("absent") or type(target.get("started")) is not bool)):
            self.save(stage="stopping" if stopping else "reconciling", partial=False,
                      last_error="Tüm işçilerin durumu kesinleşmedi. Hedef ayrıldı. Yeniden bağlanın.")
        elif target.get("verified"):
            await self.success(target)
        elif target.get("started"):
            if not job.get("approved") or target.get("digest") != job["approved"]:
                raise RuntimeError("REPLAY_APPROVAL_MISMATCH")
            review = target.get("review")
            digest = target.get("review_digest")
            partial = bool(review and re.fullmatch("[0-9a-f]{64}", digest or ""))
            if closing and partial and job.get("review_digest") == digest and job.get("review") == review:
                await self.finish("failed", last_error="Kısmi yayın incelendi ve başarısız olarak kapatıldı.")
            else:
                self.save(stage="verification_required", partial=partial, review=review, review_digest=digest,
                          last_error="Yayın başladı ancak sonuç doğrulanamadı. Hedef ayrıldı. Değişiklikleri inceleyin.")
        else:
            if not stopping and not job.get("last_error"):
                self.save(last_error="Yayın başlamadı. Yedeği yeniden kontrol edin.")
            await self.finish("stopped" if stopping else "blocked", dispatched=False)

    async def execute(self, action):
        job = self.job
        if action == "recheck":
            if not job["cleaned"] and not await self.cleanup():
                self.save(stage="blocked")
                return
            self.save(roles=[], generation=job["generation"] + 1, cleaned=False, dispatched=False)
        if action in ("prepare", "recheck"):
            await self.prepare()
        elif action == "approve":
            self.save(progress="Drive sürümü ve yayın onayı doğrulanıyor.")
            await self.archive(job["binding"]["archive"])
            self.save(dispatched=True, progress="Yayın ve son doğrulama sürüyor.")
            await self.success(await self.call("target", "publish", digest=job["approved"], **self.options()))
        elif action == "verify":
            await self.success(await self.call("target", "verify", digest=job["approved"], **self.options()))
        elif action == "cleanup":
            await self.cleanup()
        else:
            await self.reconcile(closing=action == "close")

    async def run(self, action):
        try:
            try:
                await self.execute(action)
            except AttemptTaskSuperseded:
                return
            except Exception as error:
                self.save(last_error=self.job.get("last_error") or message(error))
                if isinstance(error, jobs.SSHConnectionError) and not self.job.get("binding") and action == "prepare":
                    self.save(roles=[])
                await self.reconcile()
        except AttemptTaskSuperseded:
            return
        except Exception:
            self.save(stage="reconciling", partial=False, last_error="Sonuç kesinleşmedi. Yeniden bağlanın.")
        finally:
            if tasks.get(self.identifier) is asyncio.current_task():
                self.job.pop("progress", None)
                self.job["version"] += 1
                panel.persist_job(self.job)
                tasks.pop(self.identifier)
