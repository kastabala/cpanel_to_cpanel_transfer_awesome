"""SSH-only replay actions. The original job directory is never a write destination."""
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import urllib.request
from urllib.error import HTTPError

from app import drive_worker as w, replay_crypto as crypto, replay_preview


def read(name, default=None):
    path = w.JOB / name
    if path.is_symlink():
        raise RuntimeError("UNSAFE_JOB_PATH")
    return json.loads(path.read_text()) if path.is_file() else default


def original(options):
    origin = w.JOB.parent / w.ARCHIVE_ID
    w.private_directory(origin)
    status = origin / "status.json"
    archive = origin / "archive.json"
    if status.is_symlink() or archive.is_symlink():
        raise RuntimeError("UNSAFE_JOB_PATH")
    verified = json.loads(status.read_text()) if status.is_file() else {}
    evidence = None
    if verified.get("stage") == "complete" and type(verified.get("files_verified")) is int and archive.is_file():
        evidence = json.loads(archive.read_text())
    crypto.original_key(w.JOB, w.ARCHIVE_ID, options["alternate"])
    return {"evidence": evidence}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(options):
    pin = options["binding"]["archive"]
    if pin["job"] != w.ARCHIVE_ID or not re.fullmatch(r"[\w-]+", pin["file_id"], re.ASCII):
        raise RuntimeError("INVALID_ARCHIVE_DESCRIPTOR")
    path = w.JOB / "payload.tar.gpg"
    partial = w.JOB / "payload.tar.gpg.part"
    w.require_capacity(pin["bytes"] + 64 * w.MIB, 10)
    request = urllib.request.Request(
        "https://www.googleapis.com/drive/v3/files/" + pin["file_id"] + "?alt=media",
        headers={"Authorization": "Bearer " + options["token"]})
    digest = hashlib.sha256()
    count = 0
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=90) as response, partial.open("xb") as out:
            while True:
                w.check_stop()
                data = response.read(w.MIB)
                if not data:
                    break
                count += len(data)
                if count > pin["bytes"]:
                    raise RuntimeError("ENCRYPTED_ARCHIVE_CHECKSUM_MISMATCH")
                digest.update(data)
                out.write(data)
    except HTTPError as error:
        raise RuntimeError("REPLAY_TOKEN_EXPIRED" if error.code == 401 else "DRIVE_TRANSFER_FAILED")
    if count != pin["bytes"] or digest.hexdigest() != pin["sha256"]:
        raise RuntimeError("ENCRYPTED_ARCHIVE_CHECKSUM_MISMATCH")
    os.replace(str(partial), str(path))
    w.atomic_json(w.JOB / "archive.json", pin)
    return {"downloaded": True}


def plan(options):
    if w.sha256(w.JOB / "manifest.json") != options["manifest_sha256"]:
        raise RuntimeError("REPLAY_MANIFEST_CHANGED")
    w.verify_staging()
    return replay_preview.preview(w, dict(options["binding"], generation=options["generation"]), options["mail"])


def check_mail(manifest, boxes, final=False):
    """Re-scan both directions after cPanel calls and before leaving the mail tree."""
    entries = {e["path"]: e for e in manifest["entries"] if e["path"].split("/")[0] == "mail"}
    mailboxes = {box["email"]: "mail/" + box["domain"] + "/" + box["user"] for box in boxes}
    roots = set(mailboxes.values()) | {"mail"}
    new = {mailboxes[box["email"]] for box in boxes if not box["exists"]}
    mdbox = any("/storage/" in path or "/mailboxes/" in path for path in entries)
    if replay_preview.FORMAT in entries:
        mdbox = mdbox or (w.JOB / "staging" / replay_preview.FORMAT).read_text().strip() == "mdbox"
    adjusted = read("mail-quota-adjustments.json", {})
    counters = {mailboxes[email] + "/maildirsize" for email in adjusted}
    for entry in w.snapshot(["mail"]):
        name = entry["path"]
        source = entries.pop(name, None)
        if entry["type"] == "directory" and (not final or not source):
            continue
        if entry["type"] == "file" and (name in counters or replay_preview._transient(name, roots, mdbox)):
            continue
        root = "/".join(name.split("/")[:3])
        if (not final and root in new and entry["type"] == "file"
                and (w.is_mailbox_index(name) or name == root + "/maildirsize")):
            # cPanel initializes these files before the publisher sets them aside.
            continue
        if not source or replay_preview._fingerprint(entry) != replay_preview._fingerprint(source):
            raise RuntimeError("REPLAY_MAIL_MISMATCH")
    if final and set(entries) - counters:
        raise RuntimeError("REPLAY_MAIL_MISMATCH")


def verified_result(options, receipt):
    manifest = w.staged_manifest()
    if "mail" in manifest["folders"]:
        expected = replay_preview.mail_summary(options["mail"])
        if replay_preview.mail_summary(w.mail_status()) != expected:
            raise RuntimeError("REPLAY_MAIL_MISMATCH")
        check_mail(manifest, w.mailbox_plan(manifest), final=True)
    result = {"verified": True, "digest": receipt["digest"], "completed_at": time.time()}
    w.atomic_json(w.JOB / "verified.json", result)
    return result


def publish(options):
    completed = read("verified.json")
    if completed:
        if completed["digest"] != options["digest"]:
            raise RuntimeError("REPLAY_APPROVAL_MISMATCH")
        return completed
    if read("publication.json"):
        raise RuntimeError("REPLAY_ALREADY_STARTED")
    current = plan(options)

    w.check_stop()
    if current["digest"] != options["digest"] or current["conflict_count"]:
        raise RuntimeError("REPLAY_PLAN_CHANGED")
    manifest = w.staged_manifest()
    boxes = w.mailbox_plan(manifest)
    receipt = {"digest": current["digest"], "preserved": current["preserved"],
               "manifest_sha256": options["manifest_sha256"], "generation": options["generation"],
               "mailboxes": current["mailboxes"], "format_change": current["format_change"]}

    def start():
        missing = []
        for entry in manifest["entries"]:
            if w.native_mail_metadata(entry["path"], boxes):
                continue
            path = w.target_path(entry["path"])
            if not path.exists() and not path.is_symlink():
                missing.append(entry["path"])
        receipt["missing"] = missing
        # Check again after quota queries, immediately before the first mutation.
        if len(missing) != current["additions"] or plan(options)["digest"] != current["digest"]:
            raise RuntimeError("REPLAY_PLAN_CHANGED")
        w.check_stop()
        w.atomic_json(w.JOB / "publication.json", receipt)
        w.atomic_json(w.JOB / "replay.json", dict(read("replay.json"), started=True))

    monitor = (lambda: check_mail(manifest, boxes)) if "mail" in manifest["folders"] else None
    result = w.publish(preserved_paths=receipt["preserved"], before_write=start, check_mail=monitor)
    if result["stage"] != "complete" or not read("publication.json"):
        raise RuntimeError("REPLAY_PUBLICATION_BLOCKED")
    return verified_result(options, receipt)


def reconcile(options):
    receipt = read("publication.json")
    if not receipt or receipt["digest"] != options["digest"]:
        raise RuntimeError("REPLAY_APPROVAL_MISMATCH")
    completed = read("verified.json")
    if completed:
        if completed["digest"] != receipt["digest"]:
            raise RuntimeError("REPLAY_APPROVAL_MISMATCH")
        return completed
    if receipt["manifest_sha256"] != options["manifest_sha256"]:
        raise RuntimeError("REPLAY_MANIFEST_CHANGED")
    if w.sha256(w.JOB / "manifest.json") != options["manifest_sha256"]:
        raise RuntimeError("REPLAY_MANIFEST_CHANGED")
    w.verify_staging()
    manifest = w.staged_manifest()
    boxes = w.mailbox_plan(manifest)
    quotas = read("mail-quota-adjustments.json", {})
    preserved = list(receipt["preserved"])
    for box in boxes:
        if box["email"] in quotas:
            quota = w.target_path("etc/{}/quota".format(box["domain"]))
            if w.mailbox_quotas(quota).get(box["user"]) != quotas[box["email"]]["target_quota_mib"] * w.MIB:
                raise RuntimeError("TARGET_MAILBOX_QUOTA_NOT_VERIFIED")
            preserved.append("mail/{}/{}/maildirsize".format(box["domain"], box["user"]))
    w.verify_published(manifest, boxes, preserved, quotas)
    return verified_result(options, receipt)


def cleanup():
    crypto.cleanup(w.JOB)
    for name in ("payload.tar.gpg", "payload.tar.gpg.part", "staging", "manifest.json", "mailbox-hash-input"):
        path = w.JOB / name
        if path.is_symlink():
            raise RuntimeError("UNSAFE_CLEANUP_PATH")
        if path.exists():
            if name == "staging":
                shutil.rmtree(str(path))
            else:
                path.unlink()
    return {"cleaned": True}


def run(action, options):
    if action == "original":
        return original(options)
    if action == "recipient":
        return crypto.recipient(w.JOB)
    if action == "download":
        return download(options)
    if action == "seal":
        digest = options["binding"]["archive"]["sha256"]
        if w.sha256(w.JOB / "payload.tar.gpg") != digest:
            raise RuntimeError("ENCRYPTED_ARCHIVE_CHECKSUM_MISMATCH")
        try:
            return {"envelope": crypto.seal(w.JOB, w.ARCHIVE_ID, digest, options["recipient"])}
        finally:
            crypto.cleanup(w.JOB)
    if action == "stage":
        binding = options["binding"]
        if read("archive.json") != binding["archive"]:
            raise RuntimeError("INVALID_ARCHIVE_DESCRIPTOR")

        def decrypt():
            return crypto.decrypt(w.JOB, w.ARCHIVE_ID, binding["archive"]["sha256"], options.get("envelope"))

        try:
            w.stage_archive(decrypt, binding["folders"])
            return {"manifest_sha256": w.sha256(w.JOB / "manifest.json")}
        finally:
            crypto.cleanup(w.JOB)
    if action == "inventory":
        return w.file_list({"inventory": True})
    if action == "preview":
        current = plan(options)
        current.pop("preserved", None)
        return current
    if action == "publish":
        return publish(options)
    if action == "verify":
        return reconcile(options)
    raise RuntimeError("UNKNOWN_JOB_ACTION")


def review(receipt):
    """Compare the approved pre-write inventory with the live account under its lock."""
    if w.sha256(w.JOB / "manifest.json") != receipt["manifest_sha256"]:
        raise RuntimeError("REPLAY_MANIFEST_CHANGED")
    w.verify_staging()
    manifest = w.staged_manifest()
    boxes = w.mailbox_plan(manifest)
    initial = {item["email"]: item["exists"] for item in receipt["mailboxes"]}
    if set(initial) != {box["email"] for box in boxes}:
        raise RuntimeError("REPLAY_MAIL_MISMATCH")
    observed = {"accounts": {}}
    counts = dict(added=0, missing=0, changed=0, mailboxes_created=0)
    for box in boxes:
        email = box["email"]
        if box["exists"]:
            replay_preview._check_native_identity(w, box)
            if not initial[email]:
                counts["mailboxes_created"] += 1
        elif initial[email]:
            raise RuntimeError("REPLAY_MAIL_MISMATCH")
        observed["accounts"][email] = box["exists"]
    if "mail" in manifest["folders"]:
        summary = replay_preview.mail_summary(w.mail_status())
        if set(summary) != {box["email"] for box in boxes if box["exists"]}:
            raise RuntimeError("REPLAY_MAIL_MISMATCH")
        observed["summary"] = summary
    missing = set(receipt["missing"])
    preserved = set(receipt["preserved"])
    for entry in manifest["entries"]:
        name = entry["path"]
        if name in preserved:
            continue
        target = replay_preview._target(w, name)
        observed[name] = target
        if w.native_mail_metadata(name, boxes):
            continue
        if target is None:
            counts["missing"] += 1
        else:
            if target[0] == stat.S_IFDIR:
                target = ("directory",) + target[1:]
            if target != replay_preview._fingerprint(entry):
                counts["changed"] += 1
            elif name in missing:
                counts["added"] += 1
            elif name == replay_preview.FORMAT and receipt["format_change"]:
                counts["changed"] += 1
    if "mail" in manifest["folders"]:
        # Include extra messages and changed maps even when folder totals match.
        for entry in w.snapshot(["mail"]):
            name = entry["path"]
            if name not in observed and name not in preserved and entry["type"] != "directory":
                observed[name] = replay_preview._fingerprint(entry)
                counts["changed"] += 1
    digest = hashlib.sha256()
    for part in json.JSONEncoder(sort_keys=True, separators=(",", ":")).iterencode([receipt, observed]):
        digest.update(part.encode())
    return {"review": counts, "review_digest": digest.hexdigest()}


def status(running, marker):
    receipt = read("publication.json")
    result = {"running": running, "started": bool(receipt)}
    if marker.get("absent") or (marker.get("started") and not receipt):
        result["absent"] = True
    elif receipt:
        result["digest"] = receipt["digest"]
        completed = read("verified.json")
        if completed:
            if completed["digest"] != receipt["digest"]:
                raise RuntimeError("REPLAY_APPROVAL_MISMATCH")
            result.update(completed)
        elif not running:
            try:
                with (w.JOB.parent / "publication.lock").open("a") as account:
                    fcntl.flock(account, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    result.update(review(receipt))
            except Exception:
                # Unavailable or incomplete evidence keeps the reservation open.
                pass
    return result


def dispatch(action, identifier, options):
    origin, generation = options["origin"], options["generation"]
    if (os.getuid() == 0 or origin == identifier or type(generation) is not int or generation < 1
            or not all(re.fullmatch(r"[a-f0-9]{24}", key) for key in (origin, identifier))):
        raise RuntimeError("INVALID_JOB_IDENTITY")
    w.JOB = w.HOME / ".cpanel-migration" / identifier
    w.ARCHIVE_ID = origin
    w.private_directory(w.JOB.parent, create=True)
    w.private_directory(w.JOB, create=True)
    # Serialize generation changes and stop signals without waiting for the
    # long-running worker. A delayed stop must never cancel a new preparation.
    guard = os.open(str(w.JOB), os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(guard, fcntl.LOCK_EX)
        marker = read("replay.json")
        initial = action in ("original", "recipient")
        control = action in ("stop", "status", "cleanup")
        if marker:
            if (marker["origin"] != origin or marker["attempt"] != identifier
                    or marker["generation"] > generation):
                raise RuntimeError("REPLAY_IDENTITY_MISMATCH")
        elif any(path.name != "worker.lock" for path in w.JOB.iterdir()):
            if control:
                return {"running": False, "started": False, "absent": True}
            raise RuntimeError("REPLAY_IDENTITY_MISMATCH")
        stop = w.JOB / "stop.requested"
        if stop.is_symlink() or (w.JOB / "worker.lock").is_symlink():
            raise RuntimeError("UNSAFE_JOB_PATH")
        with (w.JOB / "worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if marker and marker["generation"] == generation and action in ("status", "stop"):
                    if action == "stop":
                        stop.touch(mode=0o600)
                    return status(True, marker)
                raise RuntimeError("REMOTE_JOB_BUSY")
            if not marker or generation > marker["generation"]:
                if not (initial or control) or (marker and (not marker.get("cleaned") or marker.get("started")
                                                          or read("publication.json") or read("verified.json"))):
                    raise RuntimeError("REPLAY_IDENTITY_MISMATCH")
                marker = dict(origin=origin, attempt=identifier, generation=generation, absent=not initial)
                w.atomic_json(w.JOB / "replay.json", marker)
                if initial and stop.exists():
                    stop.unlink()
            if control:
                stop.touch(mode=0o600)
            fcntl.flock(guard, fcntl.LOCK_UN)
            if action in ("status", "stop"):
                return status(False, marker)
            if action == "cleanup":
                result = cleanup()
                w.atomic_json(w.JOB / "replay.json", dict(marker, cleaned=True))
                return dict(result, absent=marker["absent"] if "absent" in marker else False)
            if action != "verify":
                w.check_stop()
                if marker.get("absent") or marker.get("cleaned") or marker.get("started"):
                    raise RuntimeError("REPLAY_ALREADY_STARTED")
            if action in ("publish", "verify", "preview"):
                with (w.JOB.parent / "publication.lock").open("a") as account:
                    try:
                        fcntl.flock(account, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        raise RuntimeError("TARGET_ACCOUNT_BUSY")
                    return run(action, options)
            return run(action, options)
    finally:
        os.close(guard)


def main():
    os.umask(0o077)
    try:
        print(json.dumps(dispatch(sys.argv[1][7:], sys.argv[2], json.load(sys.stdin))))
    except Exception as error:
        code = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        print(json.dumps({"error": code if re.fullmatch("[A-Z_]{1,80}", code) else "REPLAY_WORKER_FAILED"}))
        sys.exit(1)
