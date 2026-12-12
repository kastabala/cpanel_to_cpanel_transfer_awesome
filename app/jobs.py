"""SSH control traffic and metadata; migrated payloads stay on hosting and Drive."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import base64
import datetime
import hashlib
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import shlex
import socket
import threading
import time
from urllib.parse import unquote, urlparse
import zlib

import paramiko
import socks


WORKER = Path(__file__).with_name("drive_worker.py").read_text()
WORKER_PAYLOAD = base64.b64encode(zlib.compress(WORKER.encode())) + b"\n"
WORKER_BOOTSTRAP = "import base64,sys,zlib; exec(compile(zlib.decompress(base64.b64decode(sys.stdin.buffer.readline())), '<migration-worker>', 'exec'))"
SSH_LOCKS = defaultdict(threading.Lock)
SSH_BACKOFF = {}


class SSHProxyError(OSError):
    pass


def rejected_credentials(error):
    return isinstance(error, paramiko.AuthenticationException) and not any(
        reason in str(error).lower() for reason in ("transport shut down", "authentication timeout", "eof")
    )


def ssh_failure_message(error):
    if isinstance(error, SSHProxyError):
        return str(error)
    if rejected_credentials(error):
        return "SSH kullanıcı girişi reddedildi."
    if isinstance(error, paramiko.AuthenticationException):
        return "SSH bağlantısı kullanıcı girişi tamamlanmadan kesildi."
    if isinstance(error, paramiko.BadHostKeyException) or "not found in known_hosts" in str(error):
        return "SSH sunucu anahtarı güvenilir kayıtla doğrulanamadı."
    if "Error reading SSH protocol banner" in str(error):
        return "Sunucu SSH karşılama mesajını göndermedi. Bağlantı kullanıcı girişinden önce kesildi."
    if isinstance(error, EOFError):
        return "SSH oturumu kurulurken bağlantı kapandı."
    if isinstance(error, TimeoutError):
        return "SSH bağlantısı zaman aşımına uğradı."
    if isinstance(error, OSError):
        return "SSH bağlantısı açılamadı. Sunucu adresini ve SSH portunu kontrol edin."
    return "SSH oturumu kurulamadı."


class SSHConnectionError(RuntimeError):
    def __init__(self, endpoint, error, retry_after=None):
        self.account = (endpoint.host, endpoint.port, endpoint.username)
        self.credentials_rejected = rejected_credentials(error)
        message = error if isinstance(error, str) else ssh_failure_message(error)
        if retry_after is not None:
            message += f" Yeni SSH denemesi için {retry_after} saniye bekleniyor."
        super().__init__(message)


def connect(endpoint):
    server = (endpoint.host, endpoint.port)
    account = (*server, endpoint.username)
    with SSH_LOCKS[server]:
        now = time.monotonic()
        for key in (server, account):
            previous = SSH_BACKOFF.get(key)
            if previous and previous[1] > now:
                raise SSHConnectionError(endpoint, previous[2], math.ceil(previous[1] - now))
        try:
            client = open_ssh_client(endpoint)
        except (paramiko.SSHException, OSError, EOFError) as error:
            if not isinstance(error, paramiko.BadHostKeyException) and "not found in known_hosts" not in str(error):
                key = account if rejected_credentials(error) else server
                previous = SSH_BACKOFF.get(key)
                failures = min(previous[0] + 1, 3) if previous else 1
                delay = 15 * (2 ** failures)
                SSH_BACKOFF[key] = (failures, time.monotonic() + delay, ssh_failure_message(error))
                raise SSHConnectionError(endpoint, error, delay) from None
            raise SSHConnectionError(endpoint, error) from None
        SSH_BACKOFF.pop(server, None)
        SSH_BACKOFF.pop(account, None)
        return client


def open_ssh_client(endpoint):
    client = paramiko.SSHClient()
    client.load_host_keys(str(Path(__file__).with_name("known_hosts")))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    tunnel = None
    try:
        tunnel = ssh_proxy_socket(endpoint)
        compact = tunnel is not None and os.environ.get("MIGRATION_SSH_PROXY_COMPACT_KEX") == "1"
        client.connect(endpoint.host, port=endpoint.port, username=endpoint.username,
                       password=endpoint.password.get_secret_value(), timeout=15,
                       banner_timeout=15, auth_timeout=15, look_for_keys=False, allow_agent=False,
                       sock=tunnel, transport_factory=compact_proxy_transport if compact else None)
    except (paramiko.SSHException, OSError, EOFError):
        client.close()
        if tunnel is not None:
            tunnel.close()
        raise
    return client


def compact_proxy_transport(stream, **options):
    transport = paramiko.Transport(stream, **options)
    algorithms = transport.get_security_options()
    algorithms.kex = ("curve25519-sha256@libssh.org",)
    algorithms.key_types = ("ssh-ed25519",)
    algorithms.ciphers = ("aes128-ctr",)
    algorithms.digests = ("hmac-sha2-256",)
    algorithms.compression = ("none",)
    return transport


def ssh_proxy_socket(endpoint):
    hosts = os.environ.get("MIGRATION_SSH_PROXY_HOSTS", "").split(",")
    if not any(endpoint.host.lower() == host.strip().lower() for host in hosts):
        return None
    try:
        proxy = urlparse(os.environ.get("MIGRATION_SSH_PROXY_URL", ""))
        port = proxy.port if proxy.port is not None else 1080
        if (proxy.scheme != "socks5" or not proxy.hostname or not 1 <= port <= 65535
                or proxy.path not in ("", "/") or proxy.query or proxy.fragment
                or (proxy.username is None) != (proxy.password is None)):
            raise ValueError()
    except ValueError:
        raise SSHProxyError("Seçilen sunucu için SOCKS5 proxy ayarı geçersiz.") from None
    try:
        # Docker Desktop's local relay listens on IPv4. A second IPv6 attempt
        # would replace a meaningful SOCKS reply with a local network error.
        proxy_host = socket.gethostbyname(proxy.hostname) if proxy.hostname == "host.docker.internal" else proxy.hostname
        return socks.create_connection(
            (endpoint.host, endpoint.port), timeout=15, proxy_type=socks.SOCKS5,
            proxy_addr=proxy_host, proxy_port=port, proxy_rdns=True,
            proxy_username=None if proxy.username is None else unquote(proxy.username),
            proxy_password=None if proxy.password is None else unquote(proxy.password),
        )
    except OSError as error:
        # PySocks can wrap the SOCKS status in a GeneralProxyError.
        reply = getattr(error, "socket_err", None)
        if isinstance(error, socks.SOCKS5Error) or isinstance(reply, socks.SOCKS5Error):
            raise SSHProxyError("SOCKS5 proxy yanıt verdi ancak sunucunun SSH portuna bağlanamadı.") from None
        raise SSHProxyError("SSH için SOCKS5 proxy bağlantısı kurulamadı. Proxy erişimini ve ayarlarını kontrol edin.") from None


def connection_detail(error, body):
    for label, endpoint in (("Kaynak", body.source), ("Hedef", body.target)):
        if error.account == (endpoint.host, endpoint.port, endpoint.username):
            return f"{label}: {error}"
    return str(error)


def capacity_detail(code, details):
    if code not in ("INSUFFICIENT_ACCOUNT_CAPACITY", "INSUFFICIENT_FILESYSTEM_CAPACITY") or not isinstance(details, dict):
        return code
    resource, available, required = (details.get(key) for key in ("resource", "available", "required"))
    if any(type(value) is not int or value < 0 for value in (available, required)):
        return code
    scope = "Hesap kotası" if code == "INSUFFICIENT_ACCOUNT_CAPACITY" else "Sunucu kapasitesi"
    if resource == "disk":
        return f"{scope} · Boş disk: {available / 1024**2:.1f} MiB. Gereken: {required / 1024**2:.1f} MiB."
    if resource == "inodes":
        return f"{scope} · Boş inode: {available}. Gereken: {required}."
    return code


@lru_cache(maxsize=1)
def replay_payload():
    # Remote accounts have Python but no checkout. Load the same modules used by local tests.
    bootstrap = ["import types, sys", "sys.modules['app'] = types.ModuleType('app')"]
    for name in ("drive_worker", "replay_crypto", "replay_preview", "replay_worker"):
        source = Path(__file__).with_name(name + ".py").read_text()
        bootstrap.extend([f"m = types.ModuleType('app.{name}')",
                          f"sys.modules[m.__name__] = sys.modules['app'].{name} = m",
                          f"exec(compile({source!r}, m.__name__, 'exec'), m.__dict__)"])
    bootstrap.append("m.main()")
    return base64.b64encode(zlib.compress("\n".join(bootstrap).encode())) + b"\n"


def key_digest(encoded):
    return hashlib.sha256(encoded.encode()).hexdigest()


def replay_call(endpoint, keys, identifier, action, options):
    with connect(endpoint) as client:
        key = client.get_transport().get_remote_server_key()
        if key_digest(key.get_base64()) not in keys:
            raise RuntimeError("REPLAY_HOST_CHANGED")
        if action not in ("status", "stop"):
            return call(client, "replay-" + action, identifier, options, timeout=86400)
        # Paramiko's channel read timeout does not bound recv_exit_status().
        deadline = threading.Timer(240, client.close)
        deadline.start()
        try:
            return call(client, "replay-" + action, identifier, options, timeout=240)
        finally:
            deadline.cancel()


def call(client, action, identifier, options=None, timeout=240):
    # Keep channel requests short. Send the worker itself through SSH stdin.
    command = "python3 -c " + shlex.quote(WORKER_BOOTSTRAP) + " " + action + " " + identifier
    worker = replay_payload() if action.startswith("replay-") else WORKER_PAYLOAD
    payload = worker + (json.dumps(options).encode() if options is not None else b"")
    try:
        stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
        compact = (os.environ.get("MIGRATION_SSH_PROXY_COMPACT_KEX") == "1"
                   and isinstance(client.get_transport().sock, socks.socksocket))
        block_size = 512 if compact else 1024
        for start in range(0, len(payload), block_size):
            stdin.channel.sendall(payload[start:start + block_size])
            if compact:
                time.sleep(0.006)
        stdin.channel.shutdown_write()
        output = stdout.read(32 * 1024 * 1024 + 1)
        error = stdout.channel.recv_exit_status()
    except (paramiko.SSHException, OSError, EOFError):
        raise RuntimeError("Uzak SSH komutu tamamlanmadan bağlantı kesildi.") from None
    if len(output) > 32 * 1024 * 1024:
        # Never propagate remote stderr: it can contain secret-bearing API arguments.
        raise RuntimeError("REMOTE_" + action.upper().replace("-", "_") + "_FAILED")
    try:
        result = json.loads(output)
    except ValueError:
        raise RuntimeError("Uzak SSH komutu geçerli bir durum yanıtı döndürmedi.") from None
    if error:
        code = result.get("error", "REMOTE_ACTION_FAILED")
        if not isinstance(code, str) or not code.replace("_", "").isalnum() or len(code) > 100:
            code = "REMOTE_ACTION_FAILED"
        raise RuntimeError(capacity_detail(code, result.get("capacity")))
    if action not in ("status", "replay-status", "replay-stop") and result.get("stage") in ("blocked", "busy"):
        raise RuntimeError(result.get("error", "REMOTE_JOB_BUSY"))
    return result


def check_capacity(client, identifier, side, byte_count, inodes):
    try:
        call(client, "capacity", identifier, {"bytes": byte_count, "inodes": inodes})
    except RuntimeError as error:
        raise RuntimeError(f"{side}: {error}") from error


def prepare(body, google, record, retry=False):
    identifier = record["id"]
    source = target = None
    try:
        source, target = connect(body.source), connect(body.target)
        if (source.get_transport().get_remote_server_key().asbytes() == target.get_transport().get_remote_server_key().asbytes()
                and body.source.username == body.target.username):
            raise RuntimeError("SOURCE_AND_TARGET_ARE_THE_SAME_ACCOUNT")
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(call, source, "preflight", identifier, {"folders": body.folders, "archive_budget": True})
            b = pool.submit(call, target, "preflight", identifier, {"folders": body.folders})
            try:
                inventory = a.result()
            except RuntimeError as error:
                raise RuntimeError(f"Kaynak: {error}") from error
            try:
                existing = b.result()
            except RuntimeError as error:
                raise RuntimeError(f"Hedef: {error}") from error
        if not all(item["home_writable"] for item in (inventory, existing)):
            raise RuntimeError("ACCOUNT_HOME_NOT_WRITABLE")
        quota_policy = existing.get("mail_quota_policy")
        if quota_policy:
            call(source, "source-mail-quota-check", identifier, quota_policy)
        headers = inventory["entries"] * 8192
        source_archive_bytes = inventory["archive_bytes"]
        # The temporary installer zip is removed before the source archive is written.
        source_install_bytes = 0 if inventory["rclone_available"] else 256 * 1024 * 1024
        check_capacity(source, identifier, "Kaynak", max(source_archive_bytes, source_install_bytes), 40)
        check_capacity(target, identifier, "Hedef", 3 * inventory["bytes"] + headers + 320 * 1024 * 1024,
                       2 * inventory["entries"] + 40)
        for client in (source, target):
            identity = {key: record[key] for key in ("id", "backup_name", "source_host", "target_host", "source_username", "target_username", "source_port", "target_port", "created_at", "folders")}
            call(client, "prepare", identifier, {"folders": body.folders, "worker_code": WORKER,
                                                 "identity": identity, "retry": retry,
                                                 "mail_quota_policy": quota_policy if client is source else None,
                                                 "compressed": client is source and inventory.get("archive_compressed") is True})
        recipient = call(target, "keygen", identifier)
        call(source, "import-key", identifier, recipient)
        token = google["token"].copy()
        token["expiry"] = datetime.datetime.fromtimestamp(google["token_at"] + token.get("expires_in", 3600), datetime.timezone.utc).isoformat()
        configuration = {"client_id": google["client_id"], "client_secret": google["client_secret"],
                         "token": token, "folder_id": google["folder"]["id"], "retry": retry}
        for client in (source, target):
            call(client, "install-rclone", identifier, timeout=300)
            if client is source:
                check_capacity(source, identifier, "Kaynak", source_archive_bytes, 10)
            call(client, "configure-drive", identifier, configuration)
        return dict(record, **{"id": identifier, "stage": "prepared", "bytes": inventory["bytes"],
                "files": inventory["files"], "entries": inventory["entries"], "folders": body.folders,
                "source_host": body.source.host, "target_host": body.target.host})
    finally:
        if source: source.close()
        if target: target.close()


def launch(endpoint, identifier, action):
    client = connect(endpoint)
    try:
        # setsid creates a separate session; stdin/stdout/stderr never retain the control channel.
        script = """import os,subprocess,json,fcntl,time
from pathlib import Path
p=Path.home()/'.cpanel-migration'/IDENTIFIER
lock=open(str(p/'launch.lock'),'a')
fcntl.flock(lock.fileno(),fcntl.LOCK_EX)
worker=open(str(p/'worker.lock'),'a')
try:
    fcntl.flock(worker.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:
    print(json.dumps({'running':True}))
else:
    fcntl.flock(worker.fileno(),fcntl.LOCK_UN)
    log=open(str(p/'worker.log'),'ab')
    process=subprocess.Popen(['python3',str(p/'worker.py'),ACTION,IDENTIFIER],stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    deadline=time.monotonic()+15
    while process.poll() is None:
        try:
            fcntl.flock(worker.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            fcntl.flock(worker.fileno(),fcntl.LOCK_UN)
        except BlockingIOError:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError('WORKER_LOCK_NOT_CONFIRMED')
        time.sleep(0.05)
    print(json.dumps({'pid':process.pid}))
""".replace("IDENTIFIER", repr(identifier)).replace("ACTION", repr(action))
        stdin, stdout, stderr = client.exec_command("python3 -c " + shlex.quote(script), timeout=20)
        stdin.close()
        result = json.loads(stdout.read(4096))
        if stdout.channel.recv_exit_status() or not (result.get("pid") or result.get("running")):
            raise RuntimeError("DETACHED_WORKER_START_FAILED")
        deadline = time.monotonic() + 20
        while True:
            current = call(client, "status", identifier)
            if (action in ("publish", "publish-with-mail-format") and (
                    current.get("stage") == "publication_blocked" or current.get("error") in
                    ("NEW_TARGET_FILE_REQUIRES_REVIEW", "TARGET_MAIL_DATA_ALREADY_EXISTS", "ARCHIVE_NOT_STAGED_AND_VERIFIED",
                     "CPANEL_ADD_POP_FAILED", "TARGET_MAILBOX_QUOTA_LIMIT"))
                    and current.get("worker_running")):
                if time.monotonic() >= deadline:
                    raise RuntimeError("WORKER_READINESS_NOT_CONFIRMED")
                time.sleep(0.2)
                continue
            if current.get("stage") in ("blocked", "publication_blocked"):
                if action in ("publish", "publish-with-mail-format") and current.get("error"):
                    raise RuntimeError(current["error"])
                raise RuntimeError("REMOTE_WORKER_BLOCKED")
            if current.get("worker_running") and current.get("stage") not in ("prepared", "drive_connection"):
                break
            if current.get("stage") in ("complete", "uploaded"):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("WORKER_READINESS_NOT_CONFIRMED")
            time.sleep(0.2)
        return result
    finally:
        client.close()


def status(endpoint, identifier):
    client = connect(endpoint)
    try:
        return call(client, "status", identifier)
    finally:
        client.close()


def reset_archive_retry(endpoint, identifier, side):
    with connect(endpoint) as client:
        return call(client, "reset-archive-retry", identifier, {"side": side, "worker_code": WORKER})


def clean_target_copies(endpoint, identifier, backup_id, backup_name):
    with connect(endpoint) as client:
        return call(client, "clean-target-copies", identifier, {"backup_id": backup_id, "backup_name": backup_name})


def stop(endpoint, identifier):
    client = connect(endpoint)
    try:
        return call(client, "stop", identifier)
    finally:
        client.close()


def publication_plan(endpoint, identifier):
    client = connect(endpoint)
    try:
        return call(client, "publication-plan", identifier)
    finally:
        client.close()


def mail_status(endpoint, identifier):
    client = connect(endpoint)
    try:
        return call(client, "mail-status", identifier)
    finally:
        client.close()


def enable_mdbox_mailboxes(endpoint, identifier):
    client = connect(endpoint)
    try:
        return call(client, "enable-mdbox-mailboxes", identifier)
    finally:
        client.close()


def restore_drive(endpoint, identifier):
    client = connect(endpoint)
    try:
        return call(client, "drive-config", identifier)
    finally:
        client.close()


def file_list(endpoint, identifier, offset=0, *, inventory=False):
    client = connect(endpoint)
    try:
        return call(client, "files", identifier, {"offset": offset, "inventory": inventory}, timeout=30)
    finally:
        client.close()


def publish(endpoint, identifier, *, align_mail=False):
    client = connect(endpoint)
    try:
        if not align_mail:
            plan = call(client, "publication-plan", identifier)
            if plan["conflict_count"] and not (plan["conflict_count"] == 1 and plan["conflicts"] == ["mail/mailbox_format.cpanel"]):
                raise RuntimeError("TARGET_CONFLICTS_REQUIRE_REVIEW")
        sftp = client.open_sftp()
        try:
            relative = ".cpanel-migration/" + identifier + "/"
            with sftp.open(relative + "worker-update.py", "wx") as output:
                output.write(WORKER)
            sftp.chmod(relative + "worker-update.py", 0o600)
            sftp.posix_rename(relative + "worker-update.py", relative + "worker.py")
        finally:
            sftp.close()
    finally:
        client.close()
    return launch(endpoint, identifier, "publish-with-mail-format" if align_mail else "publish")
