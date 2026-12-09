"""SSH control traffic and metadata; migrated payloads stay on hosting and Drive."""
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
from pathlib import Path
import secrets
import shlex

import paramiko


WORKER = Path(__file__).with_name("drive_worker.py").read_text()


def connect(endpoint):
    client = paramiko.SSHClient()
    client.load_host_keys(str(Path(__file__).with_name("known_hosts")))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    client.connect(endpoint.host, port=endpoint.port, username=endpoint.username,
                   password=endpoint.password.get_secret_value(), timeout=15,
                   banner_timeout=15, auth_timeout=15, look_for_keys=False, allow_agent=False)
    return client


def call(client, action, identifier, options=None, timeout=240):
    command = "python3 -c " + shlex.quote(WORKER) + " " + action + " " + identifier
    stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
    if options is not None:
        stdin.write(json.dumps(options))
        stdin.flush()
    stdin.channel.shutdown_write()
    output = stdout.read(32 * 1024 * 1024 + 1)
    error = stdout.channel.recv_exit_status()
    if len(output) > 32 * 1024 * 1024:
        # Never propagate remote stderr: it can contain secret-bearing API arguments.
        raise RuntimeError("REMOTE_" + action.upper().replace("-", "_") + "_FAILED")
    result = json.loads(output)
    if error:
        code = result.get("error", "REMOTE_ACTION_FAILED")
        if not isinstance(code, str) or not code.replace("_", "").isalnum() or len(code) > 100:
            code = "REMOTE_ACTION_FAILED"
        raise RuntimeError(code)
    if result.get("stage") in ("blocked", "busy"):
        raise RuntimeError(result.get("error", "REMOTE_JOB_BUSY"))
    return result


def prepare(body, google):
    identifier = secrets.token_hex(12)
    source = target = None
    try:
        source, target = connect(body.source), connect(body.target)
        if (source.get_transport().get_remote_server_key().asbytes() == target.get_transport().get_remote_server_key().asbytes()
                and body.source.username == body.target.username):
            raise RuntimeError("SOURCE_AND_TARGET_ARE_THE_SAME_ACCOUNT")
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(call, source, "preflight", identifier, {"folders": body.folders})
            b = pool.submit(call, target, "preflight", identifier, {"folders": body.folders})
            inventory, existing = a.result(), b.result()
        if not all(item["home_writable"] for item in (inventory, existing)):
            raise RuntimeError("ACCOUNT_HOME_NOT_WRITABLE")
        # Includes encrypted archive, extraction, tar headers, allocation overhead and tools.
        overhead = inventory["entries"] * 8192 + 320 * 1024 * 1024
        call(source, "capacity", identifier, {"bytes": inventory["bytes"] + overhead, "inodes": 40})
        call(target, "capacity", identifier, {"bytes": 3 * inventory["bytes"] + overhead, "inodes": 2 * inventory["entries"] + 40})
        for client in (source, target):
            call(client, "prepare", identifier, {"folders": body.folders, "worker_code": WORKER})
        recipient = call(target, "keygen", identifier)
        call(source, "import-key", identifier, recipient)
        token = google["token"].copy()
        token["expiry"] = datetime.datetime.fromtimestamp(google["token_at"] + token.get("expires_in", 3600), datetime.timezone.utc).isoformat()
        configuration = {"client_id": google["client_id"], "client_secret": google["client_secret"],
                         "token": token, "folder_id": google["folder"]["id"]}
        for client in (source, target):
            call(client, "install-rclone", identifier, timeout=300)
            call(client, "configure-drive", identifier, configuration)
        return {"id": identifier, "stage": "prepared", "bytes": inventory["bytes"],
                "files": inventory["files"], "entries": inventory["entries"], "folders": body.folders,
                "source_host": body.source.host, "target_host": body.target.host}
    finally:
        if source: source.close()
        if target: target.close()


def launch(endpoint, identifier, action):
    client = connect(endpoint)
    try:
        # setsid creates a separate session; stdin/stdout/stderr never retain the control channel.
        script = "import os,subprocess,json; from pathlib import Path; p=Path.home()/'.cpanel-migration'/" + repr(identifier) + "; log=open(str(p/'worker.log'),'ab'); process=subprocess.Popen(['python3',str(p/'worker.py')," + repr(action) + "," + repr(identifier) + "],stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True); print(json.dumps({'pid':process.pid}))"
        stdin, stdout, stderr = client.exec_command("python3 -c " + shlex.quote(script), timeout=20)
        stdin.close()
        result = json.loads(stdout.read(4096))
        if stdout.channel.recv_exit_status() or not result.get("pid"):
            raise RuntimeError("DETACHED_WORKER_START_FAILED")
        return result
    finally:
        client.close()


def status(endpoint, identifier):
    client = connect(endpoint)
    try:
        return call(client, "status", identifier)
    finally:
        client.close()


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


def publish(endpoint, identifier):
    client = connect(endpoint)
    try:
        plan = call(client, "publication-plan", identifier)
        if plan["conflict_count"]:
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
    return launch(endpoint, identifier, "publish")
