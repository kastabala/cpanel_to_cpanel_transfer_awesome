"""Read-only account checks executed on the hosting server over verified SSH."""
import base64
import json
import os
import pwd
import shutil
import socket
import stat
import subprocess
import sys


def api(module, function, *args):
    binary = shutil.which("uapi")
    if not binary:
        return None
    try:
        result = subprocess.run([binary, "--output=json", module, function, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, check=False)
        value = json.loads(result.stdout)
        value = value.get("result", value)
        return value.get("data") if value.get("status") == 1 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def main():
    peer = json.loads(base64.b64decode(sys.argv[1]))
    account = pwd.getpwuid(os.getuid())
    home = os.path.realpath(account.pw_dir)
    result = {"uid": os.getuid(), "home": home, "machine": socket.gethostname(), "shell": account.pw_shell, "tools": {}, "folders": {}, "outbound": []}
    if os.getuid() == 0:
        print(json.dumps({"status": "BLOCKED", "message": "Root kullanımı kapsam dışıdır."}))
        return
    for name in ("rsync", "ssh", "nohup", "setsid", "python3", "uapi", "ssh-keygen"):
        result["tools"][name] = shutil.which(name) is not None
    if result["tools"]["rsync"]:
        try:
            version = subprocess.run(["rsync", "--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5, check=False)
            result["rsync_version"] = version.stdout.decode(errors="replace").splitlines()[0]
        except (OSError, IndexError, subprocess.TimeoutExpired):
            result["tools"]["rsync"] = False
    for name in ("public_html", "etc", "mail"):
        path = os.path.join(home, name)
        try:
            attr = os.lstat(path)
            result["folders"][name] = {"directory": stat.S_ISDIR(attr.st_mode), "readable": os.access(path, os.R_OK | os.X_OK), "writable": os.access(path, os.W_OK | os.X_OK), "mode": oct(stat.S_IMODE(attr.st_mode))}
        except OSError:
            result["folders"][name] = {"directory": False, "readable": False, "writable": False}
    result["home_writable"] = os.access(home, os.W_OK | os.X_OK)
    vfs = os.statvfs(home)
    result["capacity"] = {"physical_free_bytes": vfs.f_bavail * vfs.f_frsize, "physical_free_inodes": vfs.f_favail}
    quota = api("Quota", "get_local_quota_info")
    if isinstance(quota, dict):
        result["capacity"]["quota"] = {key: quota.get(key) for key in ("byte_limit", "bytes_used", "inode_limit", "inodes_used")}
    mailboxes = api("Email", "list_pops", "no_validate=1", "skip_main=1")
    result["email"] = {"status": "PASS" if isinstance(mailboxes, list) else "NOT VERIFIED", "mailbox_count": len(mailboxes) if isinstance(mailboxes, list) else None, "messages": "NOT VERIFIED", "login": "NOT VERIFIED"}
    try:
        addresses = socket.getaddrinfo(peer["host"], peer["port"], type=socket.SOCK_STREAM)
        seen = set()
        for family, kind, protocol, _, address in addresses:
            if address[0] in seen:
                continue
            seen.add(address[0])
            connection = socket.socket(family, kind, protocol)
            connection.settimeout(5)
            try:
                connection.connect(address)
                result["outbound"].append({"address": address[0], "connected": True})
            except OSError as error:
                result["outbound"].append({"address": address[0], "connected": False, "error": type(error).__name__})
            finally:
                connection.close()
    except OSError:
        result["outbound"] = [{"connected": False, "error": "DNS"}]
    result.update({"status": "PASS", "message": "Kullanıcı düzeyinde SSH komutları çalıştı. Sunucuya dosya yazılmadı."})
    print(json.dumps(result))


if __name__ == "__main__":
    main()
