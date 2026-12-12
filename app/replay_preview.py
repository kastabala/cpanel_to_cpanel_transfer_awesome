"""Read-only replay checks. Runs alongside drive_worker on the destination."""
import hashlib
import json
import os
import re
import stat


FORMAT = "mail/mailbox_format.cpanel"


def mail_summary(status):
    """Reject missing or ambiguous observations before comparing folder totals."""
    try:
        result = {}
        total = 0
        if not isinstance(status["accounts"], list) or type(status["messages"]) is not int:
            raise ValueError()
        for account in status["accounts"]:
            email = account["email"]
            if not isinstance(email, str) or not email or email in result or not account["folders"]:
                raise ValueError()
            folders = result[email] = {}
            for folder in account["folders"]:
                name = folder["mailbox"]
                count, size = folder["messages"], folder["vsize"]
                if (not isinstance(name, str) or not name or name in folders
                        or type(count) is not int or type(size) is not int
                        or count < 0 or size < 0 or bool(count) != bool(size)):
                    raise ValueError()
                folders[name] = (count, size)
                total += count
        if total != status["messages"]:
            raise ValueError()
        return result
    except (KeyError, ValueError, TypeError):
        raise RuntimeError("MAIL_STATUS_NOT_VERIFIED") from None


def _quotas(w, manifest, boxes, expected):
    new = [box for box in boxes if not box["exists"]]
    limit = w.maximum_mailbox_quota_mib() if new else None
    selected = {}
    for box in new:
        email, quota = box["email"], box["quota_bytes"]
        if quota is None:
            raise RuntimeError("SOURCE_MAILBOX_QUOTA_NOT_VERIFIED")
        requested = (quota + w.MIB - 1) // w.MIB
        proof = manifest.get("mail_quota_adjustments", {}).get(email)
        if limit is None and proof:
            raise RuntimeError("TARGET_MAILBOX_QUOTA_NOT_VERIFIED")
        if limit is not None and (not requested or requested > limit):
            if not proof or proof.get("source_quota_bytes") != quota:
                raise RuntimeError("TARGET_MAILBOX_QUOTA_LIMIT")
            usage = proof.get("used_bytes")
            if type(usage) is not int or usage < 0:
                raise RuntimeError("SOURCE_MAILBOX_USAGE_NOT_VERIFIED")
            size = sum(size for _, size in expected.get(email, {}).values())
            if max(size, usage) >= limit * w.MIB:
                raise RuntimeError("TARGET_MAILBOX_DATA_EXCEEDS_QUOTA")
            requested = limit
        selected[email] = requested
    return limit, selected


def _check_native_identity(w, box):
    domain, user = box["domain"], box["user"]
    path = w.target_path("etc/" + domain + "/passwd")
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("TARGET_MAILBOX_IDENTITY_NOT_NATIVE")
    records = [line.split(":") for line in path.read_text().splitlines() if line.startswith(user + ":")]
    if (len(records) != 1 or len(records[0]) != 7
            or records[0][2:4] != [str(os.getuid()), str(os.getgid())]
            or records[0][5] != str(w.HOME / "mail" / domain / user)):
        raise RuntimeError("TARGET_MAILBOX_IDENTITY_NOT_NATIVE")


def _fingerprint(entry):
    return entry["type"], entry["mode"], entry.get("sha256"), entry.get("link")


def _target(w, relative):
    path = w.target_path(relative)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        return "symlink", stat.S_IMODE(mode), None, os.readlink(str(path))
    if stat.S_ISREG(mode):
        return "file", stat.S_IMODE(mode), w.sha256(path), None
    return stat.S_IFMT(mode), stat.S_IMODE(mode), None, None


def _transient(relative, roots, mdbox):
    # Dovecot's mdbox index and transaction logs can hold irreplaceable flags
    # and mappings. A cache-like filename inside cur/new is still a message.
    parent, name = relative.rsplit("/", 1)
    if name == "dovecot.index.cache" and "/mailboxes/" in parent and parent.endswith("/dbox-Mails"):
        return parent.split("/mailboxes/", 1)[0] in roots
    if parent.rsplit("/", 1)[-1].startswith("."):
        parent = parent.rsplit("/", 1)[0]
    if parent not in roots:
        return False
    if name in ("dovecot.index.cache", "dovecot.list.index", "dovecot.list.index.log",
                "dovecot.list.index.log.2"):
        return True
    return not mdbox and name in ("dovecot.index", "dovecot.index.log", "dovecot.index.log.2")


def _format_change(w, archive, target, actual):
    if FORMAT not in archive or FORMAT not in target or archive[FORMAT] == target[FORMAT]:
        return False
    if archive[FORMAT][0] != "file" or target[FORMAT][0] != "file":
        raise RuntimeError("TARGET_MAIL_FORMAT_CHANGED")
    source = (w.JOB / "staging" / FORMAT).read_text().strip()
    current = w.target_path(FORMAT).read_text().strip()
    if source == current:
        return False
    if {source, current} != {"maildir", "mdbox"} or actual:
        raise RuntimeError("TARGET_MAIL_FORMAT_CHANGED")
    for name, state in target.items():
        if name == FORMAT or state[0] == "directory":
            continue
        if state[0] == "file":
            if (name == "mail/maildirsize" and current == "maildir"
                    and w.target_path(name).stat().st_size <= 128
                    and re.fullmatch(rb"[0-9]+S(?:,[0-9]+C)?\n0 0\n", w.target_path(name).read_bytes())):
                continue
            if (re.fullmatch(r"mail/(?:\.(?:Drafts|Junk|Sent|Trash)/)?[^/]+", name)
                    and _transient(name, {"mail"}, current == "mdbox")):
                continue
        raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
    return True


def _mail_inventory(w, manifest, boxes, expected, actual):
    archive = {e["path"]: _fingerprint(e) for e in manifest["entries"] if e["path"].startswith("mail/")}
    target = {e["path"]: _fingerprint(e) for e in w.snapshot(["mail"])}
    roots = {"mail/" + box["domain"] + "/" + box["user"] for box in boxes}
    roots.add("mail")
    change = _format_change(w, archive, target, actual)
    mdbox = any("/storage/" in path or "/mailboxes/" in path for path in archive)
    if FORMAT in archive and archive[FORMAT][0] == "file":
        mdbox = mdbox or (w.JOB / "staging" / FORMAT).read_text().strip() == "mdbox"

    def data(paths):
        return {name for name, state in paths.items() if state[0] != "directory"
                and re.search(r"/(?:(?:cur|new)/[^/]+|storage/m\.[0-9]+)\Z", name)}

    original, current = data(archive), data(target)
    counts = {}
    for name in original:
        if archive[name][0] != "file":
            raise RuntimeError("MAIL_STORAGE_NOT_VERIFIED")
        root = "/".join(name.split("/")[:3])
        counts[root] = counts.get(root, 0) + 1
        if "/storage/" in name:
            mapping = name.rsplit("/", 1)[0] + "/dovecot.map.index"
            if mapping not in archive or archive[mapping][0] != "file":
                raise RuntimeError("MAIL_STORAGE_NOT_VERIFIED")
    for box in boxes:
        root = "mail/" + box["domain"] + "/" + box["user"]
        count = sum(count for count, _ in expected[box["email"]].values())
        if not mdbox and count != counts.get(root, 0):
            raise RuntimeError("MAIL_STORAGE_NOT_VERIFIED")
        if count and not original:
            raise RuntimeError("MAIL_STORAGE_NOT_VERIFIED")

    populated = (bool(current) or any("/storage/dovecot.map.index" in name for name in target)
                 or any(count for folders in actual.values() for count, _ in folders.values()))
    if populated and (current != original or actual != expected):
        raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
    preserved = []
    for name in sorted(set(target) | set(archive)):
        existing = target.get(name)
        source = archive.get(name)
        if name == "mail" or change:
            continue
        if (existing and existing[0] == "file" and (not source or source[0] == "file")
                and _transient(name, roots, mdbox)):
            # The status query itself may refresh this file on each call.
            target[name] = existing[:2]
            if source:
                preserved.append(name)
            continue
        if existing == source:
            continue
        if existing and existing[0] != "directory":
            raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
        if populated and source and source[0] != "directory":
            raise RuntimeError("TARGET_MAIL_STORAGE_INCOMPLETE")
    return target, preserved, change


def preview(w, binding, expected_mail):
    manifest = w.staged_manifest()
    entries = manifest["entries"]
    with_mail = "mail" in manifest["folders"]
    expected = mail_summary(expected_mail) if with_mail else {}
    boxes = w.mailbox_plan(manifest)
    if with_mail and (len(boxes) != len(expected) or {box["email"] for box in boxes} != set(expected)):
        raise RuntimeError("MAIL_STATUS_NOT_VERIFIED")
    for box in boxes:
        if box["exists"]:
            _check_native_identity(w, box)
    limit, selected = _quotas(w, manifest, boxes, expected)
    w.require_capacity(sum(e["size"] for e in entries if e["type"] == "file")
                       + len(entries) * 4096 + 64 * w.MIB, len(entries) + 30)
    # A folder status query can create or refresh Dovecot files. Do it before
    # counting additions as well as before the full inventory.
    try:
        actual = mail_summary(w.mail_status()) if with_mail else {}
    except (TypeError, KeyError, ValueError):
        raise RuntimeError("TARGET_MAIL_STATUS_NOT_VERIFIED") from None
    if with_mail and set(actual) != {box["email"] for box in boxes if box["exists"]}:
        raise RuntimeError("TARGET_MAILBOX_LIST_NOT_VERIFIED")
    if any(set(folders) - set(expected[email]) for email, folders in actual.items()):
        raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
    plan = w.publication_plan(full_conflicts=True)
    if plan["mailboxes"] != [{"email": box["email"], "exists": box["exists"]} for box in boxes]:
        raise RuntimeError("TARGET_MAILBOX_LIST_NOT_VERIFIED")
    preserved, change = [], False
    paths = {e["path"]: _target(w, e["path"]) for e in entries if e["path"].split("/")[0] != "mail"}
    if with_mail:
        mail, preserved, change = _mail_inventory(w, manifest, boxes, expected, actual)
        paths.update(mail)
    ignored = set(preserved)
    if change:
        ignored.add(FORMAT)
    conflicts = [path for path in plan["conflicts"] if path not in ignored]
    identical = plan["identical"] + len(set(preserved).intersection(plan["conflicts"]))
    # First-time transfers permit an appended log. Replay requires exact content.
    log = paths.get(w.APPEND_ONLY_LOG)
    if log and log[0] == "file" and w.APPEND_ONLY_LOG not in conflicts:
        source = next(entry for entry in entries if entry["path"] == w.APPEND_ONLY_LOG)
        if log != _fingerprint(source):
            conflicts.append(w.APPEND_ONLY_LOG)
            identical -= 1
    result = {"additions": plan["additions"], "identical": identical,
              "conflict_count": len(conflicts), "conflicts": conflicts[:100],
              "mailboxes": plan["mailboxes"], "format_change": change,
              "quotas": [email + " → " + (str(quota) + " MiB" if quota else "sınırsız")
                         for email, quota in sorted(selected.items())], "preserved": preserved}
    evidence = [binding, w.sha256(w.JOB / "manifest.json"), paths, expected, actual, limit, selected, result, conflicts]
    digest = hashlib.sha256()
    for chunk in json.JSONEncoder(sort_keys=True, separators=(",", ":")).iterencode(evidence):
        digest.update(chunk.encode())
    result["digest"] = digest.hexdigest()
    return result
