"""Runs on a hosting account. File data never passes through the control panel."""
import errno
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import time
import shutil
import signal
import zipfile
import configparser


ROOTS = ("public_html", "etc", "mail")
APPEND_ONLY_LOG = "public_html/error_log"
MIB = 1024 ** 2
MAX_ARCHIVE_MANIFEST_BYTES = 128 * MIB
HOME = Path(os.path.expanduser("~")).resolve()
JOB = None
ARCHIVE_ID = None


def atomic_json(path, value):
    temporary = path.with_name(path.name + ".new")
    with open(str(temporary), "w") as stream:
        os.chmod(str(temporary), 0o600)
        json.dump(value, stream, ensure_ascii=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(str(temporary), str(path))


def sha256(path):
    value = hashlib.sha256()
    with open(str(path), "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def state(stage, **fields):
    value = {"stage": stage, "updated": time.time(), "pid": os.getpid()}
    value.update(fields)
    atomic_json(JOB / "status.json", value)
    return value


def check_stop():
    if (JOB / "stop.requested").exists():
        raise RuntimeError("STOP_REQUESTED")


def archive_retry_allowed(side, current):
    if current.get("worker_running"):
        return False
    stage, error = current.get("stage"), current.get("error")
    if stage == "prepared":
        return True
    if side == "target":
        return stage in ("waiting_for_source", "downloading") or (
            stage == "blocked" and error in (
                "STOP_REQUESTED", "SOURCE_UPLOAD_WAIT_EXPIRED", "DRIVE_TRANSFER_FAILED", "INVALID_ARCHIVE_MANIFEST"))
    if side == "source" and stage == "blocked" and error == "PermissionError":
        return current.get("source_archive_unwritten") is True
    return side == "source" and (
        stage == "uploaded" or (stage == "blocked" and error in (
            "STOP_REQUESTED", "SOURCE_CHANGED_DURING_HASH", "SOURCE_CHANGED_DURING_ARCHIVE",
            "SOURCE_CHANGED_RESCAN_REQUIRED", "SOURCE_FILES_KEEP_CHANGING", "DRIVE_TRANSFER_FAILED")))


def read_retry_status():
    current = json.loads((JOB / "status.json").read_text())
    if current.get("stage") == "blocked" and current.get("error") == "PermissionError":
        # Legacy permission errors carry no phase. Require the absence of archive artifacts.
        current["source_archive_unwritten"] = False
        for name in ("manifest.json", "manifest.json.new", "encryption.log", "payload.tar.gpg.part",
                     "payload.tar.gpg", "archive.json", "archive.json.new"):
            try:
                (JOB / name).lstat()
            except FileNotFoundError:
                continue
            except OSError:
                break
            break
        else:
            current["source_archive_unwritten"] = True
    return current


def reset_archive_retry(options):
    previous = read_retry_status()
    if not archive_retry_allowed(options["side"], previous):
        raise RuntimeError("UNSAFE_ARCHIVE_RETRY")
    if options["side"] == "target" and any((JOB / name).exists() or (JOB / name).is_symlink()
                                            for name in ("staging", "manifest.json")):
        raise RuntimeError("TARGET_ALREADY_STAGED")
    if options["side"] == "target" and previous.get("error") == "INVALID_ARCHIVE_MANIFEST":
        for name in ("archive.json", "payload.tar.gpg"):
            path = JOB / name
            if path.is_symlink() or not path.is_file():
                raise RuntimeError("UNSAFE_ARCHIVE_RETRY")
    if previous["stage"] != "uploaded":
        install_worker(options["worker_code"])
        marker = JOB / "stop.requested"
        if marker.exists():
            marker.unlink()
        return state("prepared")
    return previous


def install_worker(code):
    temporary = JOB / "worker.py.new"
    with open(str(temporary), "x") as stream:
        stream.write(code)
    os.replace(str(temporary), str(JOB / "worker.py"))


def private_directory(path, create=False):
    if path.exists() or path.is_symlink():
        attr = path.lstat()
        if not stat.S_ISDIR(attr.st_mode) or attr.st_uid != os.getuid():
            raise RuntimeError("UNSAFE_JOB_DIRECTORY")
        if stat.S_IMODE(attr.st_mode) & 0o077:
            raise RuntimeError("JOB_DIRECTORY_NOT_PRIVATE")
    elif create:
        path.mkdir(mode=0o700)
    else:
        raise RuntimeError("JOB_DIRECTORY_NOT_FOUND")


def snapshot(roots, hashes=True, on_file=None, allow_log_growth=False):
    entries = []
    seen = set()
    for root in roots:
        base = HOME / root
        if not base.is_dir() or base.is_symlink():
            raise RuntimeError("SELECTED_ROOT_NOT_A_DIRECTORY")
        def scan_error(error):
            if isinstance(error, FileNotFoundError):
                raise error
            raise RuntimeError("SOURCE_DIRECTORY_NOT_READABLE")
        for directory, names, files in os.walk(str(base), followlinks=False, onerror=scan_error):
            paths = [Path(directory)] + [Path(directory) / name for name in names + files]
            for path in paths:
                relative = str(path.relative_to(HOME))
                if relative in seen:
                    continue
                seen.add(relative)
                attr = path.lstat()
                entry = {"path": relative, "mode": stat.S_IMODE(attr.st_mode),
                         "mtime_ns": attr.st_mtime_ns, "mtime": attr.st_mtime, "size": attr.st_size}
                if stat.S_ISLNK(attr.st_mode):
                    destination = path.resolve()
                    if not any(destination == HOME / selected or str(destination).startswith(str(HOME / selected) + "/") for selected in roots):
                        raise RuntimeError("SYMLINK_OUTSIDE_SELECTED_ROOTS")
                    entry.update({"type": "symlink", "link": os.readlink(str(path))})
                elif stat.S_ISDIR(attr.st_mode):
                    entry["type"] = "directory"
                elif stat.S_ISREG(attr.st_mode):
                    entry["type"] = "file"
                    if hashes and allow_log_growth and relative == APPEND_ONLY_LOG:
                        entry["source_identity"] = (attr.st_dev, attr.st_ino)
                        entry["sha256"] = read_archive_log(path, entry)
                    elif hashes:
                        entry["sha256"] = sha256(path)
                        after = path.lstat()
                        if (after.st_size, after.st_mtime_ns, after.st_ino) != (attr.st_size, attr.st_mtime_ns, attr.st_ino):
                            raise RuntimeError("SOURCE_CHANGED_DURING_HASH")
                    if on_file:
                        on_file()
                else:
                    raise RuntimeError("UNSUPPORTED_SPECIAL_FILE")
                entries.append(entry)
    return entries


def metadata(entries):
    return sorted((entry["path"], entry["type"], entry["mode"],
                   None if entry["type"] == "directory" else (entry["size"], entry["mtime_ns"], entry.get("link")))
                  for entry in entries)


def source_archive_space(roots, entries):
    manifest_entries = [dict(entry, sha256="0" * 64) if entry["type"] == "file" else entry
                        for entry in entries]
    manifest_bytes = len(json.dumps({"job": JOB.name, "folders": roots, "entries": manifest_entries}))
    # Count the private manifest, its TAR copy and the fixed TAR/GPG overhead.
    required = 2 * manifest_bytes + 64 * 1024 * 1024
    with tarfile.open(fileobj=io.BytesIO(), mode="w", format=tarfile.PAX_FORMAT) as probe:
        for entry in entries:
            info = probe.gettarinfo(str(HOME / entry["path"]), arcname=entry["path"])
            header = info.tobuf(format=probe.format, encoding=probe.encoding, errors=probe.errors)
            required += max(2048, len(header))
            if entry["type"] == "file":
                required += (entry["size"] + 511) // 512 * 512
    return required


def prepare(options):
    roots = options.get("folders", list(ROOTS))
    if not roots or len(set(roots)) != len(roots) or any(root not in ROOTS for root in roots):
        raise RuntimeError("INVALID_SELECTED_ROOTS")
    require_capacity(1024 * 1024, 20)
    parent = HOME / ".cpanel-migration"
    private_directory(parent, create=True)
    private_directory(JOB, create=True)
    if options.get("retry"):
        job_lock = open(str(JOB / "worker.lock"), "a")
        fcntl.flock(job_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        previous = JOB / "backup.json"
        if any((JOB / name).exists() for name in ("archive.json", "manifest.json", "payload.tar.gpg", "staging")):
            raise RuntimeError("JOB_ALREADY_STARTED")
        if previous.exists():
            identity = json.loads(previous.read_text())
            submitted = options.get("identity")
            if (not submitted or dict(identity, folders=submitted.get("folders")) != submitted
                    or not set(roots).issubset(identity.get("folders", []))):
                raise RuntimeError("BACKUP_IDENTITY_MISMATCH")
        partial = JOB / "rclone.zip"
        if partial.is_file() and not partial.is_symlink():
            partial.unlink()
    atomic_json(JOB / "selection.json", {"folders": roots, "compressed": options.get("compressed") is True,
                "mail_quota_policy": options.get("mail_quota_policy")})
    if options.get("identity"):
        identity = options["identity"]
        if identity.get("id") != JOB.name or not re.fullmatch(r"[A-Za-z0-9_.-]{1,240}", identity.get("backup_name", "")):
            raise RuntimeError("INVALID_BACKUP_IDENTITY")
        atomic_json(JOB / "backup.json", identity)
    if options.get("worker_code"):
        if options.get("retry"):
            install_worker(options["worker_code"])
        else:
            with open(str(JOB / "worker.py"), "x") as stream:
                stream.write(options["worker_code"])
    return state("prepared", folders=roots)


def rclone_binary():
    binary = shutil.which("rclone")
    return binary or str(JOB / "rclone")


def install_rclone():
    if shutil.which("rclone"):
        return {"status": "available"}
    if os.uname().machine != "x86_64":
        raise RuntimeError("UNSUPPORTED_RCLONE_PLATFORM")
    binary = JOB / "rclone"
    if binary.exists():
        if binary.is_symlink() or not binary.is_file() or not os.access(str(binary), os.X_OK):
            raise RuntimeError("UNSAFE_RCLONE_BINARY")
        return {"status": "installed"}
    require_capacity(256 * 1024 * 1024, 10)
    name = "rclone-v1.75.2-linux-amd64.zip"
    base = "https://downloads.rclone.org/v1.75.2/"
    checked = subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https", "--max-time", "30", base + "SHA256SUMS"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35)
    if checked.returncode:
        raise RuntimeError("OFFICIAL_RCLONE_CHECKSUM_DOWNLOAD_FAILED")
    checksums = checked.stdout.decode()
    expected = [line.split()[0] for line in checksums.splitlines() if line.split() and line.split()[-1].lstrip("*") == name]
    if len(expected) != 1 or not re.fullmatch(r"[a-fA-F0-9]{64}", expected[0]):
        raise RuntimeError("OFFICIAL_RCLONE_CHECKSUM_MISSING")
    archive_path = JOB / "rclone.zip"
    with open(str(archive_path), "xb") as output:
        fetched = subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https", "--max-time", "120", base + name], stdout=output, stderr=subprocess.PIPE, timeout=130)
    if fetched.returncode:
        raise RuntimeError("OFFICIAL_RCLONE_DOWNLOAD_FAILED")
    if sha256(archive_path).lower() != expected[0].lower():
        raise RuntimeError("RCLONE_DOWNLOAD_CHECKSUM_MISMATCH")
    member = "rclone-v1.75.2-linux-amd64/rclone"
    with zipfile.ZipFile(str(archive_path)) as zipped, zipped.open(member) as content, open(str(binary), "xb") as output:
        shutil.copyfileobj(content, output, length=1024 * 1024)
    os.chmod(str(binary), 0o700)
    archive_path.unlink()
    return {"status": "installed"}


def configure_drive(options):
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,128}", options["folder_id"]):
        raise RuntimeError("INVALID_DRIVE_FOLDER")
    for key in ("client_id", "client_secret"):
        if not isinstance(options[key], str) or "\n" in options[key] or "\r" in options[key]:
            raise RuntimeError("INVALID_OAUTH_CLIENT")
    config = "[transfer]\ntype = drive\nscope = drive.file\nclient_id = {client_id}\nclient_secret = {client_secret}\nroot_folder_id = {folder_id}\ntoken = {token}\n".format(
        client_id=options["client_id"], client_secret=options["client_secret"], folder_id=options["folder_id"], token=json.dumps(options["token"]))
    filename = JOB / "rclone.conf"
    if options.get("retry") and filename.exists():
        if filename.is_symlink() or drive_config()["folder"]["id"] != options["folder_id"]:
            raise RuntimeError("BACKUP_FOLDER_MISMATCH")
    else:
        with open(str(filename), "x") as stream:
            stream.write(config)
    remote_copy_command(["lsf", "transfer:", "--max-depth", "1"], "drive_connection")
    return {"status": "PASS"}


def remote_copy_command(arguments, stage):
    command = [rclone_binary(), "--config", str(JOB / "rclone.conf"), "--stats", "1s", "--use-json-log",
               "--log-level", "INFO", "--retries", "3", "--low-level-retries", "5"] + arguments
    log = open(str(JOB / "transfer.log"), "ab")
    start_offset = log.tell()
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=log)
    try:
        while process.poll() is None:
            if (JOB / "stop.requested").exists():
                process.terminate()
                raise RuntimeError("STOP_REQUESTED")
            progress = {}
            try:
                with open(str(JOB / "transfer.log"), "rb") as stream:
                    stream.seek(max(start_offset, os.fstat(stream.fileno()).st_size - 32768))
                    for line in stream.read().splitlines():
                        try:
                            item = json.loads(line)
                            if isinstance(item.get("stats"), dict):
                                progress = {key: item["stats"].get(key) for key in ("bytes", "totalBytes", "speed", "eta", "transfers", "errors")}
                        except ValueError:
                            pass
            except OSError:
                pass
            state(stage, progress=progress)
            time.sleep(0.5)
        if process.returncode:
            raise RuntimeError("DRIVE_TRANSFER_FAILED")
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        log.close()


def send_archive():
    if not (JOB / "archive.json").exists():
        archive()
    descriptor = json.loads((JOB / "archive.json").read_text())
    payload = JOB / "payload.tar.gpg"
    if sha256(payload) != descriptor["sha256"]:
        raise RuntimeError("SOURCE_ARCHIVE_CHECKSUM_MISMATCH")
    # Descriptor is the readiness marker and is published only after the complete archive.
    prefix = backup_prefix()
    if (JOB / "backup.json").exists():
        remote_copy_command(["copyto", str(JOB / "backup.json"), prefix + "backup.json", "--immutable"], "indexing_backup")
    remote_copy_command(["copyto", str(payload), prefix + "payload.tar.gpg", "--immutable"], "uploading")
    remote_copy_command(["copyto", str(JOB / "archive.json"), prefix + "archive.json", "--immutable"], "publishing_archive")
    return state("uploaded", encrypted_bytes=descriptor["bytes"], archive_sha256=descriptor["sha256"], backup_folder_id=backup_folder_id())


def receive_archive():
    deadline = time.monotonic() + 86400
    descriptor_path = JOB / "archive.json"
    while not descriptor_path.exists():
        if (JOB / "stop.requested").exists():
            raise RuntimeError("STOP_REQUESTED")
        command = [rclone_binary(), "--config", str(JOB / "rclone.conf"), "copyto", backup_prefix() + "archive.json", str(JOB / "archive.json.part"), "--retries", "1", "--low-level-retries", "1"]
        result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        if result.returncode == 0:
            descriptor = json.loads((JOB / "archive.json.part").read_text())
            if descriptor.get("job") != JOB.name or not isinstance(descriptor.get("bytes"), int) or descriptor["bytes"] <= 0 or not re.fullmatch(r"[a-f0-9]{64}", descriptor.get("sha256", "")):
                raise RuntimeError("INVALID_ARCHIVE_DESCRIPTOR")
            require_capacity(descriptor["bytes"] + 64 * 1024 * 1024, 10)
            os.replace(str(JOB / "archive.json.part"), str(descriptor_path))
            break
        if time.monotonic() > deadline:
            raise RuntimeError("SOURCE_UPLOAD_WAIT_EXPIRED")
        state("waiting_for_source")
        time.sleep(10)
    payload = JOB / "payload.tar.gpg"
    if not payload.exists():
        remote_copy_command(["copyto", backup_prefix() + "payload.tar.gpg", str(JOB / "payload.tar.gpg.part")], "downloading")
        os.replace(str(JOB / "payload.tar.gpg.part"), str(payload))
    stage_archive()
    return publish()


def backup_prefix():
    identity = json.loads((JOB / "backup.json").read_text()) if (JOB / "backup.json").exists() else {}
    name = identity.get("backup_name", JOB.name)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,240}", name):
        raise RuntimeError("INVALID_BACKUP_NAME")
    return "transfer:" + name + "/"


def drive_config():
    configuration = configparser.ConfigParser(interpolation=None)
    configuration.read(str(JOB / "rclone.conf"))
    remote = configuration["transfer"]
    if remote.get("scope") != "drive.file":
        raise RuntimeError("UNEXPECTED_DRIVE_SCOPE")
    return {"client_id": remote["client_id"], "client_secret": remote["client_secret"],
            "token": json.loads(remote["token"]), "folder": {"id": remote["root_folder_id"]}}


def file_list(options):
    entries = [entry for entry in json.loads((JOB / "manifest.json").read_text())["entries"] if entry["type"] != "directory"]
    if options.get("inventory") is True:
        return {"entries": [{key: entry[key] for key in ("path", "type", "size")} for entry in entries]}
    offset = max(0, int(options.get("offset", 0)))
    return {"total": len(entries), "offset": offset, "entries": entries[offset:offset + 100]}


def backup_folder_id(prefix=None):
    try:
        result = subprocess.run([rclone_binary(), "--config", str(JOB / "rclone.conf"), "lsjson", "transfer:", "--dirs-only", "--max-depth", "1"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        if result.returncode:
            return None
        folders = json.loads(result.stdout)
        if not isinstance(folders, list):
            return None
        name = (prefix or backup_prefix())[len("transfer:"):-1]
        return next((item["ID"] for item in folders if isinstance(item, dict) and item.get("Name") == name), None)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return None


def clean_target_copies(options):
    status = json.loads((JOB / "status.json").read_text())
    if status.get("stage") != "complete" or type(status.get("files_verified")) is not int:
        raise RuntimeError("TARGET_PUBLICATION_NOT_VERIFIED")
    archive = JOB / "payload.tar.gpg"
    staging = JOB / "staging"
    if archive.is_symlink() or (archive.exists() and not archive.is_file()):
        raise RuntimeError("UNSAFE_CLEANUP_PATH")
    if staging.is_symlink() or (staging.exists() and not staging.is_dir()):
        raise RuntimeError("UNSAFE_CLEANUP_PATH")
    if not archive.exists() and not staging.exists():
        return {"cleaned": True}

    backup_id = options.get("backup_id")
    descriptor = json.loads((JOB / "archive.json").read_text())
    prefix = backup_prefix()
    legacy_name = options.get("backup_name")
    if legacy_name and not (JOB / "backup.json").exists():
        if (not isinstance(legacy_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,240}", legacy_name)
                or not legacy_name.endswith("_" + JOB.name)):
            raise RuntimeError("CLEANUP_DRIVE_BACKUP_NOT_VERIFIED")
        prefix = "transfer:" + legacy_name + "/"
    if (not isinstance(backup_id, str) or not re.fullmatch(r"[\w-]+", backup_id, re.ASCII)
            or descriptor.get("job") != JOB.name or type(descriptor.get("bytes")) is not int
            or descriptor["bytes"] <= 0 or backup_folder_id(prefix) != backup_id):
        raise RuntimeError("CLEANUP_DRIVE_BACKUP_NOT_VERIFIED")
    rclone = [rclone_binary(), "--config", str(JOB / "rclone.conf"), "--retries", "2"]
    try:
        remote_descriptor = subprocess.check_output(rclone + ["cat", prefix + "archive.json"],
                                                    stderr=subprocess.DEVNULL, timeout=60)
        objects = subprocess.check_output(rclone + ["lsjson", prefix, "--files-only", "--max-depth", "1"],
                                          stderr=subprocess.DEVNULL, timeout=60)
        sizes = [item.get("Size") for item in json.loads(objects) if item.get("Name") == archive.name]
        if json.loads(remote_descriptor) != descriptor or sizes != [descriptor["bytes"]]:
            raise ValueError()
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        raise RuntimeError("CLEANUP_DRIVE_BACKUP_NOT_VERIFIED")
    if staging.exists():
        shutil.rmtree(str(staging))
    if archive.exists():
        archive.unlink()
    return {"cleaned": True}


def index_existing_backup(options):
    identity = options["identity"]
    if identity.get("id") != JOB.name or not re.fullmatch(r"[A-Za-z0-9_.-]{1,240}", identity.get("backup_name", "")):
        raise RuntimeError("INVALID_BACKUP_IDENTITY")
    result = subprocess.run([rclone_binary(), "--config", str(JOB / "rclone.conf"), "cat", "transfer:archive.json"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    descriptor = json.loads(result.stdout)
    if result.returncode or descriptor.get("job") != JOB.name:
        raise RuntimeError("EXISTING_DRIVE_BACKUP_IDENTITY_MISMATCH")
    atomic_json(JOB / "backup.json", identity)
    prefix = backup_prefix()
    for filename in ("payload.tar.gpg", "archive.json"):
        remote_copy_command(["moveto", "transfer:" + filename, prefix + filename, "--immutable"], "indexing_backup")
    remote_copy_command(["copyto", str(JOB / "backup.json"), prefix + "backup.json", "--immutable"], "indexing_backup")
    return state("uploaded", encrypted_bytes=descriptor["bytes"], archive_sha256=descriptor["sha256"], backup_folder_id=backup_folder_id())


def preflight(options):
    roots = options.get("folders", list(ROOTS))
    if not roots or any(root not in ROOTS for root in roots):
        raise RuntimeError("INVALID_SELECTED_ROOTS")
    entries = snapshot(roots, hashes=False)
    vfs = os.statvfs(str(HOME))
    quota = None
    try:
        call = subprocess.run(["uapi", "--output=json", "Quota", "get_local_quota_info"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        value = json.loads(call.stdout)
        result = value.get("result", value)
        if result.get("status") == 1 and isinstance(result.get("data"), dict):
            quota = result["data"]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    result = {"bytes": sum(entry["size"] for entry in entries if entry["type"] == "file"),
            "files": sum(entry["type"] == "file" for entry in entries), "entries": len(entries),
            "physical_free_bytes": vfs.f_bavail * vfs.f_frsize, "physical_free_inodes": vfs.f_favail,
            "quota": quota, "home_writable": os.access(str(HOME), os.W_OK | os.X_OK),
            "folders": roots}
    if options.get("archive_budget"):
        result["archive_bytes"] = source_archive_space(roots, entries)
        try:
            require_capacity(result["archive_bytes"], 40)
        except CapacityError as error:
            if error.capacity["resource"] != "disk":
                raise
            manifest_entries = [dict(entry, sha256="0" * 64) if entry["type"] == "file" else entry for entry in entries]
            result["archive_bytes"], _ = compressed_archive_space(roots, manifest_entries)
            # Actual hashes can compress less well than the fixed placeholders in this estimate.
            result["archive_bytes"] += result["files"] * 80
            result["archive_compressed"] = True
        binary = Path(rclone_binary())
        result["rclone_available"] = binary.is_file() and not binary.is_symlink() and os.access(str(binary), os.X_OK)
    elif "etc" in roots and "mail" in roots:
        limit = maximum_mailbox_quota_mib()
        if limit:
            boxes = cpanel_api("Email", "list_pops", ("no_validate=1", "skip_main=1"))
            if not isinstance(boxes, list):
                raise RuntimeError("TARGET_MAILBOX_LIST_NOT_VERIFIED")
            result["mail_quota_policy"] = {"limit_mib": limit, "existing": [box["email"] for box in boxes]}
    return result


class CapacityError(RuntimeError):
    def __init__(self, code, resource, available, required):
        super().__init__(code)
        self.capacity = {"resource": resource, "available": max(0, available), "required": required}


def require_capacity(required_bytes, required_inodes):
    """Both the filesystem and the account quota must accommodate this write."""
    vfs = os.statvfs(str(HOME))
    for resource, available, required in (("disk", vfs.f_bavail * vfs.f_frsize, required_bytes),
                                          ("inodes", vfs.f_favail, required_inodes)):
        if available < required:
            raise CapacityError("INSUFFICIENT_FILESYSTEM_CAPACITY", resource, available, required)
    try:
        call = subprocess.run(["uapi", "--output=json", "Quota", "get_local_quota_info"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
        result = json.loads(call.stdout)
        result = result.get("result", result)
        if call.returncode or result.get("status") != 1:
            raise ValueError()
        quota = result["data"]
        # cPanel reports a null limit for an unlimited quota; absent fields are not proof.
        for resource, limit_key, used_key, needed in (("disk", "byte_limit", "bytes_used", required_bytes),
                                                      ("inodes", "inode_limit", "inodes_used", required_inodes)):
            limit, used = quota[limit_key], quota[used_key]
            if limit is not None and int(limit) > 0:
                available = int(limit) - int(used)
                if available < needed:
                    raise CapacityError("INSUFFICIENT_ACCOUNT_CAPACITY", resource, available, needed)
    except RuntimeError:
        raise
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        raise RuntimeError("ACCOUNT_CAPACITY_NOT_VERIFIED")


def keygen():
    directory = JOB / "gnupg"
    private_directory(directory, create=True)
    command = ["gpg", "--homedir", str(directory), "--batch", "--pinentry-mode", "loopback",
               "--passphrase", "", "--quick-generate-key", "cPanel migration " + JOB.name,
               "rsa3072", "encr", "1d"]
    if not (JOB / "key-ready.json").exists():
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
        if result.returncode:
            raise RuntimeError("ENCRYPTION_KEY_CREATION_FAILED")
    listing = subprocess.run(["gpg", "--homedir", str(directory), "--batch", "--with-colons", "--list-keys"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    fingerprints = [line.split(":")[9] for line in listing.stdout.decode().splitlines() if line.startswith("fpr:")]
    if len(fingerprints) != 1:
        raise RuntimeError("UNEXPECTED_JOB_ENCRYPTION_KEY")
    fingerprint = fingerprints[0]
    exported = subprocess.run(["gpg", "--homedir", str(directory), "--batch", "--armor", "--export", fingerprint], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    atomic_json(JOB / "key-ready.json", {"fingerprint": fingerprint})
    return {"fingerprint": fingerprint, "public_key": exported.stdout.decode()}


def import_key(options):
    directory = JOB / "gnupg"
    private_directory(directory, create=True)
    imported = subprocess.run(["gpg", "--homedir", str(directory), "--batch", "--import"], input=options["public_key"].encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    listed = subprocess.run(["gpg", "--homedir", str(directory), "--batch", "--with-colons", "--list-keys"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    fingerprints = [line.split(":")[9] for line in listed.stdout.decode().splitlines() if line.startswith("fpr:")]
    if imported.returncode or fingerprints != [options["fingerprint"]]:
        raise RuntimeError("ENCRYPTION_RECIPIENT_MISMATCH")
    atomic_json(JOB / "recipient.json", {"fingerprint": options["fingerprint"]})
    return {"status": "PASS"}


def archive():
    for attempt in range(3):
        check_stop()
        try:
            return archive_once()
        except RuntimeError as error:
            if str(error) not in ("SOURCE_CHANGED_DURING_HASH", "SOURCE_CHANGED_DURING_ARCHIVE", "SOURCE_CHANGED_RESCAN_REQUIRED"):
                raise
        if attempt < 2:
            state("retrying_archive", attempt=attempt + 2, attempts=3)
            for unused in range(2 ** (attempt + 1)):
                check_stop()
                time.sleep(1)
    raise RuntimeError("SOURCE_FILES_KEEP_CHANGING")


def archive_snapshot(roots, **options):
    try:
        return snapshot(roots, allow_log_growth=True, **options)
    except FileNotFoundError:
        raise RuntimeError("SOURCE_CHANGED_RESCAN_REQUIRED")


class ArchiveLogReader:
    def __init__(self, stream, size):
        self.stream = stream
        self.remaining = size
        self.digest = hashlib.sha256()

    def read(self, size):
        block = self.stream.read(min(size, self.remaining))
        self.remaining -= len(block)
        self.digest.update(block)
        return block


def read_archive_log(path, entry, consume=None):
    def check_log(attr):
        if (not stat.S_ISREG(attr.st_mode) or (attr.st_dev, attr.st_ino) != entry["source_identity"]
                or stat.S_IMODE(attr.st_mode) != entry["mode"] or attr.st_size < entry["size"]
                or (attr.st_size == entry["size"] and attr.st_mtime_ns != entry["mtime_ns"])):
            raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")

    try:
        check_log(path.lstat())
        with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            check_log(os.fstat(stream.fileno()))
            reader = ArchiveLogReader(stream, entry["size"])
            if consume is None:
                while reader.read(MIB):
                    check_stop()
            else:
                consume(reader)
            check_log(os.fstat(stream.fileno()))
            check_log(path.lstat())
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ELOOP, errno.ENOTDIR) or str(error) == "unexpected end of data":
            raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE") from error
        raise
    digest = reader.digest.hexdigest()
    if reader.remaining or ("sha256" in entry and digest != entry["sha256"]):
        raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")
    return digest


def verify_archive_source(roots, entries):
    current = archive_snapshot(roots, hashes=False)
    log = next((entry for entry in entries if "source_identity" in entry), None)
    if log is not None:
        try:
            read_archive_log(HOME / APPEND_ONLY_LOG, log)
        except RuntimeError as error:
            if str(error) != "SOURCE_CHANGED_DURING_ARCHIVE":
                raise
            raise RuntimeError("SOURCE_CHANGED_RESCAN_REQUIRED") from error
        current = [log if entry["path"] == APPEND_ONLY_LOG else entry for entry in current]
    if metadata(current) != metadata(entries):
        raise RuntimeError("SOURCE_CHANGED_RESCAN_REQUIRED")


class ArchiveOutput:
    def __init__(self, output=None, limit=None):
        self.output = output
        self.limit = limit
        self.size = 0

    def write(self, block):
        self.size += len(block)
        if self.limit is not None and self.size > self.limit:
            raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")
        if self.output is not None:
            self.output.write(block)
        return len(block)


def write_tar(output, entries, manifest, compressed, on_file=None):
    mode = "w|gz" if compressed else "w|"
    with tarfile.open(fileobj=output, mode=mode, format=tarfile.PAX_FORMAT, dereference=False) as archive_file:
        info = tarfile.TarInfo("migration-manifest.json")
        info.size, info.mode = len(manifest), 0o600
        archive_file.addfile(info, io.BytesIO(manifest))
        for entry in entries:
            check_stop()
            path = HOME / entry["path"]
            try:
                if "source_identity" in entry:
                    info = archive_file.gettarinfo(str(path), arcname=entry["path"])
                    if info is None or not info.isfile():
                        raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")
                    info.size = entry["size"]
                    info.mtime = entry["mtime"]
                    info.mode = entry["mode"]
                    read_archive_log(path, entry, lambda reader: archive_file.addfile(info, reader))
                elif entry["type"] == "directory":
                    directory = archive_file.gettarinfo(str(path), arcname=entry["path"])
                    if directory is None or not directory.isdir() or stat.S_IMODE(directory.mode) != entry["mode"]:
                        raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")
                    directory.mtime = entry["mtime"]
                    archive_file.addfile(directory)
                    continue
                else:
                    current = path.lstat()
                    if (current.st_size, current.st_mtime_ns, stat.S_IMODE(current.st_mode)) != (entry["size"], entry["mtime_ns"], entry["mode"]):
                        raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")
                    archive_file.add(str(path), arcname=entry["path"], recursive=False)
            except FileNotFoundError:
                raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")
            except OSError as error:
                if str(error) == "unexpected end of data":
                    raise RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE")
                raise
            if on_file is not None and entry["type"] == "file":
                on_file(entry)


def compressed_archive_space(roots, entries, manifest=None):
    if manifest is None:
        manifest = json.dumps({"job": JOB.name, "folders": roots, "entries": entries}).encode()
    counter = ArchiveOutput()
    write_tar(counter, entries, manifest, compressed=True)
    # Keep room for the separate manifest, encryption framing and job files.
    return counter.size + len(manifest) + 16 * 1024 * 1024, counter.size


def archive_once():
    selection = json.loads((JOB / "selection.json").read_text())
    roots = selection["folders"]
    if (JOB / "payload.tar.gpg").exists():
        raise RuntimeError("ARCHIVE_ALREADY_EXISTS")
    quota_policy = selection.get("mail_quota_policy")
    measured_usage = {}

    def measure_usage(address):
        measured_usage[address] = source_mailbox_usage(address)
        return measured_usage[address]

    def recorded_usage(address):
        if address not in measured_usage:
            raise RuntimeError("SOURCE_CHANGED_RESCAN_REQUIRED")
        return measured_usage[address]

    files_hashed = 0
    last_report = time.monotonic()
    state("hashing", files_done=0)

    def report_hash():
        nonlocal files_hashed, last_report
        files_hashed += 1
        check_stop()
        now = time.monotonic()
        if now - last_report >= 1:
            state("hashing", files_done=files_hashed)
            last_report = now

    try:
        if quota_policy:
            # cPanel's mailbox status call can update Dovecot indexes.
            mail_roots = [root for root in roots if root in ("etc", "mail")]
            source_mail_quota_adjustments(archive_snapshot(mail_roots, hashes=False), quota_policy, measure_usage)
        entries = archive_snapshot(roots, on_file=report_hash)
        adjustments = source_mail_quota_adjustments(entries, quota_policy, recorded_usage) if quota_policy else None
    except FileNotFoundError as error:
        raise RuntimeError("SOURCE_CHANGED_RESCAN_REQUIRED") from error
    total = sum(e["size"] for e in entries if e["type"] == "file")
    compressed = selection.get("compressed") is True
    limit = None
    manifest_entries = [{key: value for key, value in entry.items() if key != "source_identity"}
                        if "source_identity" in entry else entry for entry in entries]
    manifest = {"job": JOB.name, "folders": roots, "entries": manifest_entries}
    if adjustments is not None:
        manifest["mail_quota_adjustments"] = adjustments
    encoded_manifest = json.dumps(manifest).encode()
    if len(encoded_manifest) > MAX_ARCHIVE_MANIFEST_BYTES:
        raise RuntimeError("ARCHIVE_MANIFEST_TOO_LARGE")
    try:
        if compressed:
            state("measuring_archive")
            needed, limit = compressed_archive_space(roots, entries, encoded_manifest)
        else:
            needed = source_archive_space(roots, entries)
            needed += len(json.dumps(manifest.get("mail_quota_adjustments", {})).encode()) * 2
        require_capacity(needed, 10)
    except FileNotFoundError:
        raise RuntimeError("SOURCE_CHANGED_RESCAN_REQUIRED")
    atomic_json(JOB / "manifest.json", manifest)
    recipient = json.loads((JOB / "recipient.json").read_text())["fingerprint"]
    partial = JOB / "payload.tar.gpg.part"
    command = ["gpg", "--homedir", str(JOB / "gnupg"), "--batch", "--yes", "--trust-model", "always",
               "--compress-algo", "none", "--encrypt", "--recipient", recipient, "--output", str(partial)]
    error_stream = open(str(JOB / "encryption.log"), "wb")
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=error_stream)
    copied = 0
    files_done = 0
    last_update = 0

    def report_file(entry):
        nonlocal copied, files_done, last_update
        copied += entry["size"]
        files_done += 1
        now = time.monotonic()
        if now - last_update >= 0.5:
            state("archiving", bytes_done=copied, total_bytes=total, files_done=files_done, current_file=entry["path"])
            last_update = now

    try:
        write_tar(ArchiveOutput(process.stdin, limit), entries, encoded_manifest, compressed, report_file)
        process.stdin.close()
        if process.wait(timeout=120):
            raise RuntimeError("ENCRYPTION_FAILED")
        verify_archive_source(roots, entries)
        final = JOB / "payload.tar.gpg"
        os.replace(str(partial), str(final))
        digest = sha256(final)
        atomic_json(JOB / "archive.json", {"job": JOB.name, "bytes": final.stat().st_size, "sha256": digest})
        return state("archive_ready", bytes_done=total, total_bytes=total, files_done=files_done,
                     encrypted_bytes=final.stat().st_size, archive_sha256=digest)
    except BaseException:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        partial.unlink(missing_ok=True) if sys.version_info >= (3, 8) else (partial.unlink() if partial.exists() else None)
        raise
    finally:
        error_stream.close()


def stage_archive(decrypt=None, folders=None):
    """Decrypt directly into an isolated directory; never extract into the account home."""
    expected = json.loads((JOB / "archive.json").read_text())
    encrypted = JOB / "payload.tar.gpg"
    if encrypted.is_symlink() or not encrypted.is_file():
        raise RuntimeError("ENCRYPTED_ARCHIVE_MISSING")
    if encrypted.stat().st_size != expected["bytes"] or sha256(encrypted) != expected["sha256"]:
        raise RuntimeError("ENCRYPTED_ARCHIVE_CHECKSUM_MISMATCH")
    staging = JOB / "staging"
    if staging.exists() or staging.is_symlink():
        raise RuntimeError("STAGING_ALREADY_EXISTS")
    if decrypt:
        process = decrypt()
    else:
        with open(str(JOB / "decryption.log"), "wb") as error_stream:
            process = subprocess.Popen(["gpg", "--homedir", str(JOB / "gnupg"), "--batch", "--decrypt", str(encrypted)],
                                       stdout=subprocess.PIPE, stderr=error_stream)
    try:
        with tarfile.open(fileobj=process.stdout, mode="r|*") as source:
            first = source.next()
            if first is None or first.name != "migration-manifest.json" or not first.isfile() or first.size <= 0:
                raise RuntimeError("INVALID_ARCHIVE_MANIFEST")
            if first.size > MAX_ARCHIVE_MANIFEST_BYTES:
                raise RuntimeError("ARCHIVE_MANIFEST_TOO_LARGE")
            manifest = json.loads(source.extractfile(first).read())
            roots = manifest["folders"]
            if folders is not None and roots != folders:
                raise RuntimeError("INVALID_ARCHIVE_SELECTION")
            if manifest["job"] != (ARCHIVE_ID or JOB.name) or not roots or len(set(roots)) != len(roots) or any(root not in ROOTS for root in roots):
                raise RuntimeError("INVALID_ARCHIVE_SELECTION")
            entries = {}
            for entry in manifest["entries"]:
                name = entry["path"]
                parts = name.split("/")
                if parts[0] not in roots or any(part in ("", ".", "..") for part in parts) or name in entries:
                    raise RuntimeError("UNSAFE_ARCHIVE_PATH")
                if entry["type"] not in ("file", "directory", "symlink") or not 0 <= entry["mode"] <= 0o777:
                    raise RuntimeError("UNSAFE_ARCHIVE_ENTRY")
                if entry["type"] == "file" and (entry["size"] < 0 or not re.fullmatch(r"[a-f0-9]{64}", entry["sha256"])):
                    raise RuntimeError("INVALID_FILE_MANIFEST")
                entries[name] = entry
            total = sum(e["size"] for e in entries.values() if e["type"] == "file")
            require_capacity(total + len(entries) * 4096 + 64 * 1024 * 1024, len(entries) + 10)
            staging.mkdir(mode=0o700)
            seen, links, directories = set(), [], []
            copied, files_done, last_update = 0, 0, 0
            # next() avoids the iterator replaying the already consumed manifest member.
            member = source.next()
            while member is not None:
                check_stop()
                entry = entries.get(member.name)
                if entry is None or member.name in seen:
                    raise RuntimeError("UNEXPECTED_ARCHIVE_MEMBER")
                seen.add(member.name)
                path = staging / member.name
                parent = path.parent
                if not parent.is_dir() or parent.is_symlink() or staging not in (parent,) + tuple(parent.parents):
                    raise RuntimeError("UNSAFE_ARCHIVE_PARENT")
                if member.mode != entry["mode"]:
                    raise RuntimeError("ARCHIVE_PERMISSION_MISMATCH")
                if entry["type"] == "directory" and member.isdir():
                    path.mkdir(mode=0o700)
                    directories.append((path, entry))
                elif entry["type"] == "file" and member.isfile() and member.size == entry["size"]:
                    digest = hashlib.sha256()
                    with source.extractfile(member) as content, open(str(path), "xb") as output:
                        for block in iter(lambda: content.read(1024 * 1024), b""):
                            output.write(block)
                            digest.update(block)
                            copied += len(block)
                            if time.monotonic() - last_update >= 0.5:
                                state("staging", bytes_done=copied, total_bytes=total, files_done=files_done)
                                last_update = time.monotonic()
                        output.flush()
                        os.fsync(output.fileno())
                    if digest.hexdigest() != entry["sha256"]:
                        raise RuntimeError("EXTRACTED_FILE_CHECKSUM_MISMATCH")
                    os.chmod(str(path), entry["mode"])
                    os.utime(str(path), ns=(entry["mtime_ns"], entry["mtime_ns"]))
                    files_done += 1
                elif entry["type"] == "symlink" and member.issym() and member.linkname == entry["link"]:
                    if os.path.isabs(member.linkname):
                        raise RuntimeError("ABSOLUTE_ARCHIVE_SYMLINK")
                    destination = Path(os.path.normpath(str(path.parent / member.linkname)))
                    if not any(destination == staging / root or staging / root in destination.parents for root in roots):
                        raise RuntimeError("ESCAPING_ARCHIVE_SYMLINK")
                    links.append((path, member.linkname))
                else:
                    raise RuntimeError("ARCHIVE_TYPE_MISMATCH")
                member = source.next()
            if seen != set(entries):
                raise RuntimeError("ARCHIVE_FILES_MISSING")
            # Consume trailing ciphertext so the GPG integrity check completes before accepting output.
            for unused in iter(lambda: process.stdout.read(1024 * 1024), b""):
                pass
            if process.wait(timeout=120):
                raise RuntimeError("ARCHIVE_DECRYPTION_FAILED")
            for path, link in links:
                os.symlink(link, str(path))
            # Resolve complete link chains before marking anything ready for publication.
            for path, unused in links:
                destination = path.resolve()
                if not any(destination == staging / root or staging / root in destination.parents for root in roots):
                    raise RuntimeError("ESCAPING_ARCHIVE_SYMLINK_CHAIN")
            for path, entry in sorted(directories, key=lambda item: len(item[0].parts), reverse=True):
                os.chmod(str(path), entry["mode"])
                os.utime(str(path), ns=(entry["mtime_ns"], entry["mtime_ns"]))
            atomic_json(JOB / "manifest.json", manifest)
            return state("staged_verified", bytes_done=copied, total_bytes=total, files_done=files_done)
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=15)
        process.stdout.close()


def cpanel_api(module, function, arguments=()):
    result = subprocess.run(["uapi", "--output=json", module, function] + list(arguments),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    try:
        value = json.loads(result.stdout)
        value = value.get("result", value)
        if result.returncode or value.get("status") != 1:
            raise ValueError()
        return value["data"]
    except (ValueError, KeyError):
        raise RuntimeError("CPANEL_" + function.upper() + "_FAILED")


def mail_status():
    boxes = cpanel_api("Email", "list_pops", ("no_validate=1", "skip_main=1"))
    result = []
    for box in boxes:
        address = box["email"]
        mailboxes = cpanel_api("Mailboxes", "get_mailbox_status_list", ("account=" + address,))
        result.append({"email": address, "folders": [{"mailbox": item["mailbox"], "messages": int(item["messages"]),
                         "vsize": int(item["vsize"])} for item in mailboxes]})
    return {"accounts": result, "messages": sum(folder["messages"] for box in result for folder in box["folders"])}


def maximum_mailbox_quota_mib():
    try:
        limit = str(cpanel_api("Email", "get_max_email_quota"))
    except (RuntimeError, OSError, subprocess.TimeoutExpired):
        return None
    if limit.isdigit() and int(limit) > 0:
        return int(limit) // MIB
    return None


def mailbox_quotas(path):
    if not path.is_file() or path.is_symlink():
        return {}
    quotas = {}
    for line in path.read_text().splitlines():
        fields = line.split(":")
        if len(fields) >= 2 and fields[1].isdigit():
            quotas[fields[0]] = int(fields[1])
    return quotas


def source_mailbox_usage(address):
    try:
        folders = cpanel_api("Mailboxes", "get_mailbox_status_list", ("account=" + address,))
        if not folders:
            raise ValueError()
        sizes = [int(folder["vsize"]) for folder in folders]
        if any(size < 0 for size in sizes):
            raise ValueError()
    except (RuntimeError, OSError, subprocess.TimeoutExpired, TypeError, ValueError, KeyError):
        raise RuntimeError("SOURCE_MAILBOX_USAGE_NOT_VERIFIED")
    return sum(sizes)


def source_mail_quota_adjustments(entries, policy, mailbox_usage=source_mailbox_usage):
    limit_mib = policy["limit_mib"]
    existing = set(policy["existing"])
    files = {entry["path"]: entry for entry in entries if entry["type"] == "file"}
    directories = {entry["path"] for entry in entries if entry["type"] == "directory"}
    physical = {}
    for relative, entry in files.items():
        if relative.startswith("mail/"):
            mailbox_root = "/".join(relative.split("/")[:3])
            physical[mailbox_root] = physical.get(mailbox_root, 0) + entry["size"]
    shared_storage = sum(size for root, size in physical.items() if root.startswith("mail/storage/"))
    adjustments = {}
    for relative in files:
        parts = relative.split("/")
        if len(parts) != 3 or parts[0] != "etc" or parts[2] != "passwd":
            continue
        domain = parts[1]
        passwd = HOME / relative
        quotas = mailbox_quotas(passwd.with_name("quota"))
        for line in passwd.read_text().splitlines():
            user = line.split(":")[0]
            address = user + "@" + domain
            quota = quotas.get(user)
            if address in existing:
                continue
            if quota is None:
                raise RuntimeError("SOURCE_MAILBOX_QUOTA_NOT_VERIFIED")
            if 0 < quota <= limit_mib * MIB:
                continue
            if "mail/" + domain + "/" + user not in directories:
                raise RuntimeError("SOURCE_MAILBOX_USAGE_NOT_VERIFIED")
            used = max(mailbox_usage(address), physical.get("mail/" + domain + "/" + user, 0) + shared_storage)
            if used >= limit_mib * MIB:
                raise RuntimeError("TARGET_MAILBOX_DATA_EXCEEDS_QUOTA")
            adjustments[address] = {"source_quota_bytes": quota, "used_bytes": used, "target_quota_mib": limit_mib}
    return adjustments


def enable_mdbox_mailboxes():
    manifest = staged_manifest()
    if (not (JOB / "mail-format-approval.json").is_file()
            or (HOME / "mail/mailbox_format.cpanel").read_text().strip() != "mdbox"):
        raise RuntimeError("MDBOX_CONFIGURATION_NOT_AUTHORIZED")
    if mail_status()["messages"]:
        raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
    markers = []
    for box in mailbox_plan(manifest):
        relative = "mail/" + box["domain"] + "/" + box["user"]
        root = target_path(relative)
        if not box["exists"] or root.is_symlink() or not root.is_dir():
            raise RuntimeError("TARGET_MAILBOX_NOT_RECOGNIZED")
        for directory, _, names in os.walk(str(root), followlinks=False):
            if Path(directory).name in ("cur", "new") and names:
                raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
        storage = [entry for entry in manifest["entries"] if entry["type"] == "file"
                   and entry["path"].startswith(relative + "/storage/")
                   and re.fullmatch(r"m\.[0-9]+", Path(entry["path"]).name)]
        if not storage:
            continue
        for entry in storage:
            path = target_path(entry["path"])
            if path.is_symlink() or not path.is_file() or sha256(path) != entry["sha256"]:
                raise RuntimeError("PUBLISHED_FILE_CHECKSUM_MISMATCH")
        marker = root / "mailbox_format.cpanel"
        if marker.is_symlink() or (marker.exists() and (not marker.is_file() or marker.read_text().strip() != "mdbox")):
            raise RuntimeError("TARGET_MAIL_FORMAT_CHANGED")
        if not marker.exists():
            markers.append(marker)
    for marker in markers:
        with open(str(marker), "x") as stream:
            stream.write("mdbox")
        os.chmod(str(marker), 0o640)
    return {"mailbox_markers_created": len(markers)}


def staged_manifest():
    value = json.loads((JOB / "manifest.json").read_text())
    current = json.loads((JOB / "status.json").read_text())
    if current.get("stage") not in ("staged_verified", "publication_blocked", "publishing", "complete"):
        raise RuntimeError("ARCHIVE_NOT_STAGED_AND_VERIFIED")
    if value.get("job") != (ARCHIVE_ID or JOB.name):
        raise RuntimeError("MANIFEST_JOB_MISMATCH")
    return value


def verify_staging():
    manifest = json.loads((JOB / "manifest.json").read_text())
    if manifest.get("job") != (ARCHIVE_ID or JOB.name):
        raise RuntimeError("MANIFEST_JOB_MISMATCH")
    verified, copied = 0, 0
    for entry in manifest["entries"]:
        relative = entry["path"]
        parts = relative.split("/")
        if parts[0] not in ROOTS or any(part in ("", ".", "..") for part in parts):
            raise RuntimeError("UNSAFE_STAGED_PATH")
        path = JOB / "staging" / relative
        attr = path.lstat()
        if entry["type"] == "file":
            if not stat.S_ISREG(attr.st_mode) or attr.st_size != entry["size"] or sha256(path) != entry["sha256"]:
                raise RuntimeError("STAGED_FILE_CHECKSUM_MISMATCH")
            verified += 1
            copied += entry["size"]
        elif entry["type"] == "directory" and not stat.S_ISDIR(attr.st_mode):
            raise RuntimeError("STAGED_DIRECTORY_MISMATCH")
        elif entry["type"] == "symlink":
            if not stat.S_ISLNK(attr.st_mode) or os.readlink(str(path)) != entry["link"]:
                raise RuntimeError("STAGED_SYMLINK_MISMATCH")
        if entry["type"] != "symlink" and stat.S_IMODE(attr.st_mode) != entry["mode"]:
            raise RuntimeError("STAGED_PERMISSION_MISMATCH")
    return state("staged_verified", files_done=verified, bytes_done=copied, total_bytes=copied)


def mailbox_plan(manifest):
    if "etc" not in manifest["folders"]:
        if "mail" in manifest["folders"]:
            raise RuntimeError("EMAIL_METADATA_REQUIRED_FOR_MAIL")
        return []
    existing = cpanel_api("Email", "list_pops", ("no_validate=1", "skip_main=1"))
    if not isinstance(existing, list):
        raise RuntimeError("TARGET_MAILBOX_LIST_NOT_VERIFIED")
    recognized = {item.get("email"): item for item in existing}
    mailboxes = []
    for entry in manifest["entries"]:
        parts = entry["path"].split("/")
        if len(parts) != 3 or parts[0] != "etc" or parts[2] != "passwd":
            continue
        domain = parts[1]
        if not re.fullmatch(r"[A-Za-z0-9.-]+", domain):
            raise RuntimeError("INVALID_MAIL_DOMAIN")
        shadow_path = JOB / "staging" / "etc" / domain / "shadow"
        if shadow_path.is_symlink() or not shadow_path.is_file():
            raise RuntimeError("MAILBOX_SHADOW_MISSING")
        secrets_by_user = {line.split(":")[0]: line.split(":")[1] for line in shadow_path.read_text().splitlines() if ":" in line}
        quotas = mailbox_quotas(shadow_path.with_name("quota"))
        for line in (JOB / "staging" / entry["path"]).read_text().splitlines():
            fields = line.split(":")
            user = fields[0]
            if len(fields) != 7 or not re.fullmatch(r"[A-Za-z0-9_.+-]+", user):
                raise RuntimeError("INVALID_MAILBOX_RECORD")
            password_hash = secrets_by_user.get(user, "")
            if not password_hash.startswith("$") or any(character.isspace() for character in password_hash):
                raise RuntimeError("UNSUPPORTED_MAILBOX_PASSWORD_HASH")
            address = user + "@" + domain
            exists = address in recognized
            if exists:
                target_shadow = HOME / "etc" / domain / "shadow"
                if target_shadow.is_symlink() or not target_shadow.is_file():
                    raise RuntimeError("TARGET_MAILBOX_SHADOW_NOT_VERIFIED")
                target_hashes = {item.split(":")[0]: item.split(":")[1] for item in target_shadow.read_text().splitlines() if ":" in item}
                if target_hashes.get(user) != password_hash:
                    raise RuntimeError("EXISTING_MAILBOX_PASSWORD_CONFLICT")
            mailboxes.append({"user": user, "domain": domain, "email": address,
                              "password_hash": password_hash, "quota_bytes": quotas.get(user), "exists": exists})
    return mailboxes


def native_mail_metadata(path, mailboxes):
    if not path.startswith("etc/"):
        return False
    parts = path.split("/")
    domains = {item["domain"] for item in mailboxes}
    return (len(parts) >= 3 and parts[0] == "etc" and parts[1] in domains
            and (parts[2] in ("passwd", "shadow", "quota") or parts[2] == "@pwcache"))


def target_path(relative):
    parts = relative.split("/")
    if parts[0] not in ROOTS or any(part in ("", ".", "..") for part in parts):
        raise RuntimeError("UNSAFE_PUBLICATION_PATH")
    current = HOME
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink() or (current.exists() and not current.is_dir()):
            raise RuntimeError("TARGET_PARENT_SYMLINK_OR_FILE")
    return HOME / relative


def approve_mail_format(options):
    """Back up and align the storage marker only on a verified empty target account."""
    manifest = staged_manifest()
    source = JOB / "staging/mail/mailbox_format.cpanel"
    target = target_path("mail/mailbox_format.cpanel")
    source_format = source.read_text().strip()
    target_format = target.read_text().strip()
    if source_format not in ("mdbox", "maildir") or target_format not in ("mdbox", "maildir") or source_format == target_format or target.is_symlink():
        raise RuntimeError("UNEXPECTED_MAIL_FORMAT_CHANGE")
    if sha256(target) != options.get("expected_target_sha256"):
        raise RuntimeError("TARGET_MAIL_FORMAT_CHANGED")
    if cpanel_api("Email", "list_pops", ("no_validate=1", "skip_main=1")) != []:
        raise RuntimeError("TARGET_ALREADY_HAS_MAILBOXES")
    target_mail_entries = snapshot(["mail"], hashes=False)
    for entry in target_mail_entries:
        if entry["type"] == "directory":
            continue
        if (target_format == "maildir" and entry["path"] == "mail/maildirsize"
                and entry["type"] == "file" and entry["size"] <= 128):
            with target_path(entry["path"]).open("rb") as quota:
                if re.fullmatch(rb"[0-9]+S(?:,[0-9]+C)?\n0 0\n", quota.read(129)):
                    continue
        if entry["type"] != "file" or not (entry["path"] == "mail/mailbox_format.cpanel" or re.fullmatch(r"mail/(?:\.(?:Drafts|Junk|Sent|Trash)/)?dovecot[.-][A-Za-z0-9_.-]+", entry["path"])):
            raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
    expected = next(e for e in manifest["entries"] if e["path"] == "mail/mailbox_format.cpanel")
    if sha256(source) != expected["sha256"]:
        raise RuntimeError("STAGED_MAIL_FORMAT_CHANGED")
    require_capacity(1024 * 1024, 5)
    backup = JOB / "original-mailbox_format.cpanel"
    with open(str(target), "rb") as content, open(str(backup), "xb") as output:
        shutil.copyfileobj(content, output)
        output.flush()
        os.fsync(output.fileno())
    atomic_json(JOB / "mail-format-approval.json", {"original_sha256": sha256(backup), "original_mode": stat.S_IMODE(target.stat().st_mode),
                "new_sha256": expected["sha256"], "approved_at": time.time()})
    metadata_backup = JOB / "empty-target-mail-indexes"
    metadata_backup.mkdir(mode=0o700)
    for entry in target_mail_entries:
        if entry["type"] == "file" and entry["path"] != "mail/mailbox_format.cpanel":
            original = target_path(entry["path"])
            current = original.lstat()
            if not stat.S_ISREG(current.st_mode) or (current.st_size, current.st_mtime_ns) != (entry["size"], entry["mtime_ns"]):
                raise RuntimeError("TARGET_MAIL_INDEX_CHANGED")
            saved = metadata_backup / Path(entry["path"]).relative_to("mail")
            saved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.rename(str(original), str(saved))
    temporary = target.with_name(".cpanel-migration-format-" + JOB.name)
    with open(str(source), "rb") as content, open(str(temporary), "xb") as output:
        shutil.copyfileobj(content, output)
        output.flush()
        os.fsync(output.fileno())
    os.chmod(str(temporary), expected["mode"])
    try:
        if cpanel_api("Email", "list_pops", ("no_validate=1", "skip_main=1")) != []:
            raise RuntimeError("TARGET_ALREADY_HAS_MAILBOXES")
        if any(entry["type"] != "directory" and entry["path"] not in (
                "mail/mailbox_format.cpanel", str(temporary.relative_to(HOME)))
               for entry in snapshot(["mail"], hashes=False)):
            raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
        if target.is_symlink() or sha256(target) != options["expected_target_sha256"]:
            raise RuntimeError("TARGET_MAIL_FORMAT_CHANGED")
        os.replace(str(temporary), str(target))
    finally:
        if temporary.exists():
            temporary.unlink()
    return {"status": "PASS", "source_format": source_format, "target_format": source_format,
            "original_metadata_backed_up": True}


def published_log_matches(path, entry):
    if entry["path"] != APPEND_ONLY_LOG or entry["type"] != "file" or path.is_symlink() or not path.is_file():
        return False
    if stat.S_IMODE(path.stat().st_mode) != entry["mode"] or path.stat().st_size <= entry["size"]:
        return False
    digest = hashlib.sha256()
    remaining = entry["size"]
    with open(str(path), "rb") as stream:
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                return False
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest() == entry["sha256"]


def publication_plan(recovery_dirs=(), full_conflicts=False, preserved=()):
    manifest = staged_manifest()
    boxes = mailbox_plan(manifest)
    conflicts, additions, identical, adapted = [], 0, 0, 0
    for entry in manifest["entries"]:
        path = target_path(entry["path"])
        if entry["path"] in preserved:
            continue
        if native_mail_metadata(entry["path"], boxes):
            adapted += 1
            continue
        if not path.exists() and not path.is_symlink():
            additions += 1
            continue
        attr = path.lstat()
        matches = False
        if entry["type"] == "directory":
            matches = stat.S_ISDIR(attr.st_mode) and (stat.S_IMODE(attr.st_mode) == entry["mode"] or entry["path"] in recovery_dirs)
        elif entry["type"] == "file":
            matches = (stat.S_ISREG(attr.st_mode) and attr.st_size == entry["size"] and stat.S_IMODE(attr.st_mode) == entry["mode"] and sha256(path) == entry["sha256"]) or published_log_matches(path, entry)
        elif entry["type"] == "symlink":
            matches = stat.S_ISLNK(attr.st_mode) and os.readlink(str(path)) == entry["link"]
        if matches:
            identical += 1
        else:
            conflicts.append(entry["path"])
    return {"additions": additions, "identical": identical, "conflict_count": len(conflicts), "conflicts": conflicts if full_conflicts else conflicts[:100],
            "native_mail_metadata_entries": adapted, "mailboxes": [{"email": box["email"], "exists": box["exists"]} for box in boxes]}


def is_mailbox_index(relative):
    parts = Path(relative).parts
    return ((len(parts) == 4 or (len(parts) == 5 and parts[3].startswith(".")))
            and parts[-1] in {"dovecot.mailbox.log", "dovecot-uidvalidity", "dovecot-uidlist",
                              "dovecot.list.index.log", "dovecot.index.log", "subscriptions"})


def back_up_empty_mailbox_metadata(plan):
    boxes = mailbox_plan(staged_manifest())
    roots = {"mail/" + box["domain"] + "/" + box["user"] for box in boxes if box["exists"]}
    if plan["conflict_count"] != len(plan["conflicts"]):
        return []
    quota_paths = []
    indexes = []
    for relative in plan["conflicts"]:
        path = Path(relative)
        root = str(Path(*path.parts[:3]))
        if root not in roots:
            return []
        if len(path.parts) == 4 and path.name == "maildirsize":
            target = target_path(relative)
            if target.is_symlink() or not target.is_file() or target.stat().st_size > 128:
                return []
            if not re.fullmatch(rb"[0-9]+S(?:,[0-9]+C)?\n0 0\n", target.read_bytes()):
                return []
            quota_paths.append(relative)
        elif is_mailbox_index(relative):
            indexes.append(relative)
        else:
            return []
    if mail_status()["messages"]:
        raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
    for root in roots:
        for directory, _, names in os.walk(str(target_path(root)), followlinks=False):
            for name in names:
                if (Path(directory).name in ("cur", "new")
                        or (Path(directory).name == "storage" and name.startswith("m."))):
                    raise RuntimeError("TARGET_MAIL_DATA_ALREADY_EXISTS")
    for relative in indexes:
        path = target_path(relative)
        saved = JOB / "recovered-empty-mailbox-metadata" / relative
        saved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.is_symlink() or not path.is_file() or saved.exists() or saved.is_symlink():
            raise RuntimeError("NEW_TARGET_FILE_REQUIRES_REVIEW")
        os.rename(str(path), str(saved))
    return quota_paths


def private_recovery_directories(manifest):
    inventory = {entry["path"]: entry for entry in manifest["entries"]}
    current = snapshot(manifest["folders"], hashes=False)
    folders = {}
    for entry in current:
        relative = entry["path"]
        expected = inventory.get(relative)
        if ((relative.startswith("public_html/") or relative in ("mail/mailboxes", "mail/storage"))
                and entry["type"] == "directory" and entry["mode"] == 0o700
                and expected and expected["type"] == "directory" and expected["mode"] != 0o700
                and target_path(relative).lstat().st_uid == os.getuid()):
            folders[relative] = (target_path(relative), expected)
    for entry in current:
        if entry["path"] not in inventory:
            for parent in Path(entry["path"]).parents:
                folders.pop(str(parent), None)
    return folders


def verified_quota_path(box, adjustments):
    quota = target_path("etc/{}/quota".format(box["domain"]))
    expected = adjustments[box["email"]]["target_quota_mib"] * MIB
    if mailbox_quotas(quota).get(box["user"]) != expected:
        raise RuntimeError("TARGET_MAILBOX_QUOTA_NOT_VERIFIED")
    return "mail/{}/{}/maildirsize".format(box["domain"], box["user"])


def require_publication_capacity(entries):
    require_capacity(sum(e["size"] for e in entries if e["type"] == "file")
                     + len(entries) * 4096 + 64 * MIB, len(entries) + 30)


def publish(align_mail=False, preserved_paths=(), before_write=None, check_mail=None):
    recovered = False
    recovery_dirs = {}
    preserved = list(preserved_paths)
    if align_mail:
        check_stop()
        previous = json.loads((JOB / "status.json").read_text())
        needs_staging_check = previous.get("stage") == "blocked" and previous.get("error") in (
            "TARGET_MAIL_DATA_ALREADY_EXISTS", "ARCHIVE_NOT_STAGED_AND_VERIFIED", "TARGET_MAILBOX_QUOTA_LIMIT")
        recovered = ((previous.get("stage") == "blocked" and previous.get("error") in (
                         "NEW_TARGET_FILE_REQUIRES_REVIEW", "CPANEL_ADD_POP_FAILED"))
                     or bool(previous.get("partial_publication"))
                     or (previous.get("stage") == "publication_blocked" and (JOB / "mail-format-approval.json").is_file()))
        if recovered:
            verify_staging()
            manifest = staged_manifest()
            recovery_dirs = private_recovery_directories(manifest)
            databases = {"etc/{}/{}.rcube.db".format(box["domain"], box["user"]) for box in mailbox_plan(manifest) if box["exists"]}
            for entry in manifest["entries"]:
                if entry["path"] not in databases or entry["type"] != "file":
                    continue
                path = target_path(entry["path"])
                if path.is_file() and not path.is_symlink() and sha256(path) != entry["sha256"]:
                    preserved.append(entry["path"])
        elif needs_staging_check:
            verify_staging()
        else:
            staged_manifest()
            state("staged_verified")
    manifest = staged_manifest()
    boxes = mailbox_plan(manifest)
    quota_receipt = JOB / "mail-quota-adjustments.json"
    quota_adjustments = json.loads(quota_receipt.read_text()) if quota_receipt.is_file() else {}

    for box in boxes:
        if box["exists"] and box["email"] in quota_adjustments:
            preserved.append(verified_quota_path(box, quota_adjustments))
    plan = publication_plan(recovery_dirs, full_conflicts=recovered, preserved=preserved)
    if recovered and plan["conflict_count"]:
        preserved.extend(back_up_empty_mailbox_metadata(plan))
        plan = publication_plan(recovery_dirs, preserved=preserved)
    format_conflict = plan["conflict_count"] == 1 and plan["conflicts"] == ["mail/mailbox_format.cpanel"]
    if plan["conflict_count"] and not format_conflict:
        plan["conflicts"] = plan["conflicts"][:100]
        return state("publication_blocked", partial_publication=recovered, **plan)
    new_boxes = [box for box in boxes if not box["exists"]]
    if any(box["quota_bytes"] is None for box in new_boxes):
        raise RuntimeError("SOURCE_MAILBOX_QUOTA_NOT_VERIFIED")
    source_adjustments = manifest.get("mail_quota_adjustments", {})
    max_mib = maximum_mailbox_quota_mib() if new_boxes else None
    selected_quotas = {}
    for box in new_boxes:
        requested_mib = (box["quota_bytes"] + MIB - 1) // MIB
        proof = source_adjustments.get(box["email"])
        if max_mib is None and proof:
            raise RuntimeError("TARGET_MAILBOX_QUOTA_NOT_VERIFIED")
        if max_mib is not None and (requested_mib == 0 or requested_mib > max_mib):
            if not proof or proof["source_quota_bytes"] != box["quota_bytes"]:
                raise RuntimeError("TARGET_MAILBOX_QUOTA_LIMIT")
            if proof["used_bytes"] >= max_mib * MIB:
                raise RuntimeError("TARGET_MAILBOX_DATA_EXCEEDS_QUOTA")
            selected_quotas[box["email"]] = max_mib
        else:
            selected_quotas[box["email"]] = requested_mib
    require_publication_capacity(manifest["entries"])
    if before_write:
        before_write()
    if format_conflict:
        check_stop()
        target = target_path("mail/mailbox_format.cpanel")
        if target.is_symlink() or not target.is_file():
            raise RuntimeError("UNEXPECTED_MAIL_FORMAT_CHANGE")
        approve_mail_format({"expected_target_sha256": sha256(target)})
        plan = publication_plan(recovery_dirs, preserved=preserved)
        if plan["conflict_count"]:
            return state("publication_blocked", partial_publication=recovered, **plan)
    # Retain the exact pre-creation paths: only fresh cPanel-generated files can be relocated.
    before = {e["path"] for e in snapshot(manifest["folders"], hashes=False)}
    if check_mail:
        check_mail()
    for box in boxes:
        if box["exists"]:
            continue
        check_stop()
        quota_mib = selected_quotas[box["email"]]
        adjusted = quota_mib * MIB < box["quota_bytes"] or (box["quota_bytes"] == 0 and quota_mib > 0)
        if adjusted:
            quota_adjustments[box["email"]] = dict(source_adjustments[box["email"]], target_quota_mib=quota_mib)
            atomic_json(quota_receipt, quota_adjustments)
        hash_file = JOB / "mailbox-hash-input"
        with open(str(hash_file), "x") as stream:
            stream.write(box["password_hash"])
        try:
            cpanel_api("Email", "add_pop", ("email=" + box["user"], "domain=" + box["domain"],
                       "password_hash=@" + str(hash_file), "quota=" + str(quota_mib),
                       "send_welcome_email=0", "skip_update_db=0"))
        finally:
            hash_file.unlink()
        if check_mail:
            check_mail()
        if adjusted:
            preserved.append(verified_quota_path(box, quota_adjustments))
    generated_fingerprints = {}
    for entry in snapshot(manifest["folders"], hashes=False):
        if entry["path"] not in before and entry["type"] == "file":
            path = target_path(entry["path"])
            # Only initialized metadata inside a mailbox this job has just created can be relocated.
            if (is_mailbox_index(entry["path"]) or entry["path"].endswith("/maildirsize")) and any(
                    entry["path"].startswith("mail/" + box["domain"] + "/" + box["user"] + "/") for box in new_boxes):
                generated_fingerprints[entry["path"]] = (path.stat().st_size, path.stat().st_mtime_ns, sha256(path))
    generated = JOB / "generated-mail-metadata"
    new_dirs, files_done, copied = list(recovery_dirs.values()), 0, 0
    entries = sorted(manifest["entries"], key=lambda item: not item["path"].startswith("mail/") and item["path"] != "mail")
    state("publishing", entries_done=0, total_entries=len(entries))
    mail_done = False
    for index, entry in enumerate(entries):
        check_stop()
        if index and index % 100 == 0:
            state("publishing", entries_done=index, total_entries=len(entries), files_done=files_done, bytes_done=copied)
        relative = entry["path"]
        if check_mail and not mail_done and relative.split("/")[0] != "mail":
            check_mail()
            mail_done = True
        path = target_path(relative)
        staged = JOB / "staging" / relative
        if relative in preserved:
            continue
        if native_mail_metadata(relative, boxes):
            continue
        if entry["type"] == "directory":
            if not path.exists():
                path.mkdir(mode=0o700)
                new_dirs.append((path, entry))
            elif relative not in before:
                new_dirs.append((path, entry))
            continue
        if path.exists() or path.is_symlink():
            if relative in before:
                # Recheck the complete conflict plan before publication; no existing file is overwritten.
                if entry["type"] == "file" and path.is_file() and not path.is_symlink() and sha256(path) == entry["sha256"]:
                    continue
                if not ARCHIVE_ID and published_log_matches(path, entry):
                    continue
                if entry["type"] == "symlink" and path.is_symlink() and os.readlink(str(path)) == entry["link"]:
                    continue
                raise RuntimeError("TARGET_CHANGED_BEFORE_PUBLICATION")
            # cPanel may initialize empty indexes while creating a new mailbox. Keep those privately.
            expected = generated_fingerprints.get(relative)
            if path.is_symlink() or not path.is_file() or expected != (path.stat().st_size, path.stat().st_mtime_ns, sha256(path)):
                raise RuntimeError("NEW_TARGET_FILE_REQUIRES_REVIEW")
            backup = generated / relative
            backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if backup.exists() or backup.is_symlink():
                raise RuntimeError("GENERATED_METADATA_BACKUP_ALREADY_EXISTS")
            os.rename(str(path), str(backup))
        if entry["type"] == "symlink":
            os.symlink(entry["link"], str(path))
        else:
            if staged.is_symlink() or sha256(staged) != entry["sha256"]:
                raise RuntimeError("STAGED_FILE_CHANGED_BEFORE_PUBLICATION")
            temporary = path.with_name(".cpanel-migration-" + JOB.name + ".part")
            with open(str(staged), "rb") as content, open(str(temporary), "xb") as output:
                try:
                    shutil.copyfileobj(content, output, length=1024 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
                    os.chmod(str(temporary), entry["mode"])
                    os.utime(str(temporary), ns=(entry["mtime_ns"], entry["mtime_ns"]))
                    check_stop()
                    os.link(str(temporary), str(path))  # Fails atomically if another writer has created the destination.
                finally:
                    temporary.unlink()
            copied += entry["size"]
            files_done += 1
    for path, entry in sorted(new_dirs, key=lambda item: len(item[0].parts), reverse=True):
        os.chmod(str(path), entry["mode"])
        os.utime(str(path), ns=(entry["mtime_ns"], entry["mtime_ns"]))
    return verify_published(manifest, boxes, preserved, quota_adjustments)


def verify_published(manifest, boxes, preserved, quota_adjustments):
    entries = manifest["entries"]
    # Native records must retain the original password hash under the target account's UID/home.
    recognized = mailbox_plan(manifest)
    if any(not box["exists"] for box in recognized):
        raise RuntimeError("CPANEL_MAILBOX_NOT_RECOGNIZED")
    for box in recognized:
        records = [line.split(":") for line in (HOME / "etc" / box["domain"] / "passwd").read_text().splitlines()]
        record = next((line for line in records if line[0] == box["user"]), [])
        if len(record) != 7 or record[2] != str(os.getuid()) or record[3] != str(os.getgid()) or record[5] != str(HOME / "mail" / box["domain"] / box["user"]):
            raise RuntimeError("TARGET_MAILBOX_IDENTITY_NOT_NATIVE")
    messages, message_bytes, verified, storage_files, storage_bytes = 0, 0, 0, 0, 0
    state("verifying_publication", entries_done=0, total_entries=len(entries))
    for index, entry in enumerate(manifest["entries"]):
        if index and index % 100 == 0:
            state("verifying_publication", entries_done=index, total_entries=len(entries))
        if entry["path"] in preserved:
            continue
        if ARCHIVE_ID and entry["type"] == "directory" and not native_mail_metadata(entry["path"], boxes):
            path = target_path(entry["path"])
            if path.is_symlink() or not path.is_dir() or stat.S_IMODE(path.stat().st_mode) != entry["mode"]:
                raise RuntimeError("PUBLISHED_DIRECTORY_MISMATCH")
        if entry["type"] == "symlink" and not native_mail_metadata(entry["path"], boxes):
            path = target_path(entry["path"])
            if not path.is_symlink() or os.readlink(str(path)) != entry["link"]:
                raise RuntimeError("PUBLISHED_SYMLINK_MISMATCH")
        if entry["type"] != "file" or native_mail_metadata(entry["path"], boxes):
            continue
        path = target_path(entry["path"])
        if (ARCHIVE_ID or not published_log_matches(path, entry)) and (path.is_symlink() or not path.is_file() or path.stat().st_size != entry["size"] or sha256(path) != entry["sha256"]):
            raise RuntimeError("PUBLISHED_FILE_CHECKSUM_MISMATCH")
        if stat.S_IMODE(path.stat().st_mode) != entry["mode"]:
            raise RuntimeError("PUBLISHED_FILE_PERMISSION_MISMATCH")
        verified += 1
        parts = entry["path"].split("/")
        if parts[0] == "mail" and len(parts) >= 3 and parts[-2] in ("cur", "new"):
            messages += 1
            message_bytes += entry["size"]
        if parts[0] == "mail" and len(parts) >= 3 and parts[-2] == "storage" and re.fullmatch(r"m\.[0-9]+", parts[-1]):
            storage_files += 1
            storage_bytes += entry["size"]
    return state("complete", files_verified=verified, preserved_target_paths=preserved, mail_quota_adjustments=quota_adjustments, message_files_verified=messages,
                 message_bytes_verified=message_bytes, mailboxes_recognized=len(boxes),
                 mdbox_storage_files_verified=storage_files, mdbox_storage_bytes_verified=storage_bytes,
                 native_metadata_preserved=True, mailbox_login="NOT_VERIFIED", delivery="NOT_VERIFIED")


def main():
    global JOB
    os.umask(0o077)
    action, identifier = sys.argv[1:3]
    if os.getuid() == 0 or not re.fullmatch(r"[a-f0-9]{24}", identifier):
        raise RuntimeError("INVALID_JOB_IDENTITY")
    JOB = HOME / ".cpanel-migration" / identifier
    options = json.load(sys.stdin) if action in ("prepare", "import-key", "preflight", "source-mail-quota-check", "configure-drive", "capacity", "approve-mail-format", "files", "index-backup", "reset-archive-retry", "clean-target-copies") else {}
    if action == "preflight":
        result = preflight(options)
    elif action == "source-mail-quota-check":
        result = source_mail_quota_adjustments(snapshot(["etc", "mail"], hashes=False), options)
    elif action == "capacity":
        require_capacity(options["bytes"], options["inodes"])
        result = {"status": "PASS"}
    elif action == "prepare":
        result = prepare(options)
    else:
        private_directory(HOME / ".cpanel-migration")
        private_directory(JOB)
        job_lock = open(str(JOB / "worker.lock"), "a")
        if action not in ("status", "stop", "files", "drive-config"):
            try:
                fcntl.flock(job_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print(json.dumps({"stage": "busy"}))
                return
        if action in ("receive", "publish", "publish-with-mail-format", "approve-mail-format", "enable-mdbox-mailboxes"):
            account_lock = open(str(HOME / ".cpanel-migration" / "publication.lock"), "a")
            try:
                fcntl.flock(account_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("TARGET_ACCOUNT_BUSY")
        if action == "keygen": result = keygen()
        elif action == "import-key": result = import_key(options)
        elif action == "archive": result = archive()
        elif action == "stage": result = stage_archive()
        elif action == "verify-staging": result = verify_staging()
        elif action == "install-rclone": result = install_rclone()
        elif action == "configure-drive": result = configure_drive(options)
        elif action == "send": result = send_archive()
        elif action == "reset-archive-retry": result = reset_archive_retry(options)
        elif action == "receive":
            state("waiting_for_source")
            result = receive_archive()
        elif action == "publication-plan": result = publication_plan()
        elif action == "mail-status": result = mail_status()
        elif action == "enable-mdbox-mailboxes": result = enable_mdbox_mailboxes()
        elif action == "files": result = file_list(options)
        elif action == "drive-config": result = drive_config()
        elif action == "clean-target-copies": result = clean_target_copies(options)
        elif action == "index-backup": result = index_existing_backup(options)
        elif action == "approve-mail-format": result = approve_mail_format(options)
        elif action == "publish": result = publish()
        elif action == "publish-with-mail-format": result = publish(align_mail=True)
        elif action == "stop":
            (JOB / "stop.requested").touch(mode=0o600, exist_ok=True)
            result = {"stage": "stop_requested"}
        elif action == "status":
            result = read_retry_status()
            try:
                fcntl.flock(job_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                result["worker_running"] = False
                fcntl.flock(job_lock.fileno(), fcntl.LOCK_UN)
            except BlockingIOError:
                result["worker_running"] = True
        else: raise RuntimeError("UNKNOWN_JOB_ACTION")
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        code = str(error) if isinstance(error, RuntimeError) else type(error).__name__
        details = {"capacity": error.capacity} if isinstance(error, CapacityError) else {}
        preserve_status = len(sys.argv) > 1 and sys.argv[1] in ("status", "files", "drive-config", "publication-plan", "preflight", "source-mail-quota-check", "capacity", "mail-status", "enable-mdbox-mailboxes", "reset-archive-retry", "clean-target-copies")
        if not preserve_status and JOB is not None and JOB.is_dir() and not JOB.is_symlink():
            state("blocked", error=code, **details)
        print(json.dumps(dict(details, stage="blocked", error=code)))
        sys.exit(1)
