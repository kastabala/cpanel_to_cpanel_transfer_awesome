"""Authenticated encryption for this panel's local connection records."""

import json
import os
from pathlib import Path
import tempfile

from cryptography.fernet import Fernet, InvalidToken


def key_path():
    directory = os.environ.get("CREDENTIAL_KEY_DIR")
    return Path(directory) / "connection.key" if directory else None


def write_private(path, content, *, replace=True):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        pending = Path(temporary.name)
        try:
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
            if replace:
                os.replace(pending, path)
            else:
                try:
                    os.link(pending, path)
                except FileExistsError:
                    pass
        finally:
            pending.unlink(missing_ok=True)


def save(path, identifier, data):
    key = key_path()
    if key is None:
        return
    if not key.exists():
        write_private(key, Fernet.generate_key(), replace=False)
    cipher = Fernet(key.read_bytes())
    write_private(path, cipher.encrypt(json.dumps({"id": identifier, "connection": data}).encode()))


def read(path, identifier):
    key = key_path()
    if key is None:
        return None
    try:
        token = path.read_bytes()
        cipher = Fernet(key.read_bytes())
        data = json.loads(cipher.decrypt(token))
        if isinstance(data, dict) and data.get("id") == identifier:
            return data.get("connection")
    except (OSError, InvalidToken, ValueError):
        return None
    return None
