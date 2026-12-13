"""Worker-only GPG operations. Callers verify each local ciphertext before use."""
import json
import os
import re
import shutil
import stat
import subprocess


_EPHEMERAL = "replay-gnupg"
_SESSION = re.compile(rb"[1-9][0-9]{0,2}:(?:[A-Fa-f0-9]{2}){16,32}")
_KEY_ERROR = "REPLAY_ORIGINAL_KEY_UNAVAILABLE"
_RECIPIENT_ERROR = "REPLAY_RECIPIENT_MISMATCH"
_ENVELOPE_ERROR = "REPLAY_ENVELOPE_INVALID"


def _command(home):
    return ["gpg", "--no-options", "--batch", "--no-tty", "--homedir", str(home)]


def _run(home, *args, data=b"", timeout=30, error="REPLAY_GPG_FAILED"):
    try:
        result = subprocess.run(_command(home) + list(args), input=data, timeout=timeout,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        # TimeoutExpired can carry the complete private status stream.
        raise RuntimeError(error) from None
    if result.returncode:
        raise RuntimeError(error)
    return result.stdout


def _require_option(home, option):
    error = "REPLAY_GPG_UNSUPPORTED"
    options = _run(home, "--dump-options", error=error).splitlines()
    if b"--status-fd" not in options or option not in options:
        raise RuntimeError(error)


def _private(path, error, directory=True):
    try:
        info = path.lstat()
    except OSError:
        raise RuntimeError(error) from None
    check = stat.S_ISDIR if directory else stat.S_ISREG
    if not check(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise RuntimeError(error)


def _fingerprint(home, error, secret=True):
    listing = _run(home, "--with-colons", "--list-secret-keys" if secret else "--list-keys", error=error)
    fields = [line.split(b":") for line in listing.splitlines()]
    fingerprints = [row[9] for row in fields if row[0] == b"fpr" and len(row) > 9]
    if len(fingerprints) != 1 or not re.fullmatch(b"[0-9A-F]{40}", fingerprints[0]):
        raise RuntimeError(error)
    # '+' means a local secret key. A stub, card or unavailable key is insufficient.
    if secret and not any(row[0] == b"sec" and len(row) > 14 and row[14] == b"+" for row in fields):
        raise RuntimeError(error)
    return fingerprints[0].decode("ascii")


def original_key(job, origin_id, alternate):
    if not re.fullmatch(r"[a-f0-9]{24}", origin_id) or origin_id == job.name:
        raise RuntimeError(_KEY_ERROR)
    origin = job.parent / origin_id
    home = origin / "gnupg"
    marker = origin / "key-ready.json"
    _private(origin, _KEY_ERROR)
    _private(home, _KEY_ERROR)
    _private(marker, _KEY_ERROR, directory=False)
    try:
        expected = json.loads(marker.read_text())["fingerprint"]
    except (OSError, ValueError, TypeError, KeyError):
        raise RuntimeError(_KEY_ERROR) from None
    if alternate:
        _require_option(home, b"--show-only-session-key")
    if _fingerprint(home, _KEY_ERROR) != expected:
        raise RuntimeError(_KEY_ERROR)
    return expected


def recipient(job):
    home = job / _EPHEMERAL
    _require_option(job, b"--override-session-key-fd")
    home.mkdir(mode=0o700)
    try:
        _run(home, "--pinentry-mode", "loopback", "--passphrase", "", "--quick-generate-key",
             "cPanel replay " + job.name, "rsa3072", "encr", "1d", timeout=180)
        fingerprint = _fingerprint(home, _RECIPIENT_ERROR)
        exported = _run(home, "--armor", "--export", fingerprint)
        if not exported.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----"):
            raise RuntimeError(_RECIPIENT_ERROR)
        return {"fingerprint": fingerprint, "public_key": exported.decode("ascii")}
    except BaseException:
        cleanup(job)
        raise


def _session_key(home, archive):
    status = _run(home, "--status-fd", "1", "--yes", "--output", os.devnull,
                  "--show-only-session-key", "--decrypt", str(archive))
    prefix = b"[GNUPG:] SESSION_KEY "
    keys = [line[len(prefix):] for line in status.splitlines() if line.startswith(prefix)]
    if len(keys) != 1 or not _SESSION.fullmatch(keys[0]):
        raise RuntimeError("REPLAY_GPG_FAILED")
    return keys[0]


def _binding(job, origin_id, sha256, fingerprint):
    return json.dumps([job.name, origin_id, sha256, fingerprint], separators=(",", ":")).encode("ascii") + b"\n"


def seal(job, origin_id, sha256, recipient_dict):
    original_key(job, origin_id, True)
    home = job / _EPHEMERAL
    home.mkdir(mode=0o700)
    try:
        public = recipient_dict["public_key"].encode("ascii")
        if not public.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----"):
            raise RuntimeError(_RECIPIENT_ERROR)
        _run(home, "--import", data=public, error=_RECIPIENT_ERROR)
        fingerprint = _fingerprint(home, _RECIPIENT_ERROR, secret=False)
        if fingerprint != recipient_dict["fingerprint"]:
            raise RuntimeError(_RECIPIENT_ERROR)
        key = _session_key(job.parent / origin_id / "gnupg", job / "payload.tar.gpg")
        message = _binding(job, origin_id, sha256, fingerprint) + key
        sealed = _run(home, "--armor", "--trust-model", "always", "--recipient", fingerprint + "!",
                      "--encrypt", data=message)
        if not sealed.startswith(b"-----BEGIN PGP MESSAGE-----"):
            raise RuntimeError(_ENVELOPE_ERROR)
        return sealed.decode("ascii")
    finally:
        cleanup(job)


def decrypt(job, origin_id, sha256, envelope=None):
    """Return a stream process. Caller drains stdout and checks exit status before accepting staging."""
    args = ["--output", "-", "--decrypt", str(job / "payload.tar.gpg")]
    if envelope is None:
        original_key(job, origin_id, False)
        command = _command(job.parent / origin_id / "gnupg") + args
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    home = job / _EPHEMERAL
    _private(home, _RECIPIENT_ERROR)
    _require_option(home, b"--override-session-key-fd")
    fingerprint = _fingerprint(home, _RECIPIENT_ERROR)
    if not isinstance(envelope, str) or not envelope.startswith("-----BEGIN PGP MESSAGE-----"):
        raise RuntimeError(_ENVELOPE_ERROR)
    message = _run(home, "--max-output", "1024", "--decrypt", data=envelope.encode(), error=_ENVELOPE_ERROR)
    expected = _binding(job, origin_id, sha256, fingerprint)
    key = message[len(expected):]
    if not message.startswith(expected) or not _SESSION.fullmatch(key):
        raise RuntimeError(_ENVELOPE_ERROR)

    # The ciphertext is a named file, so fd 0 can be a dedicated anonymous pipe.
    reader, writer = os.pipe()
    try:
        with os.fdopen(writer, "wb") as stream:
            stream.write(key + b"\n")
        command = _command(home) + ["--override-session-key-fd", "0"] + args
        return subprocess.Popen(command, stdin=reader, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    finally:
        os.close(reader)


def cleanup(job):
    home = job / _EPHEMERAL
    error = "REPLAY_KEY_CLEANUP_FAILED"
    if not home.exists() and not home.is_symlink():
        return
    _private(home, error)
    try:
        try:
            subprocess.run(["gpgconf", "--homedir", str(home), "--kill", "all"], timeout=15,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        finally:
            shutil.rmtree(str(home))
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError(error) from None
