"""Offline end-to-end GPG test with temporary homes and a synthetic archive."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
import unittest

from unittest.mock import patch

from app import replay_crypto as crypto, replay_worker, drive_worker as worker


def archive_bytes(origin):
    content = b"replay file\n"
    manifest = {"job": origin, "folders": ["public_html"], "entries": [
        {"path": "public_html", "type": "directory", "mode": 0o700, "mtime_ns": 1},
        {"path": "public_html/index.html", "type": "file", "mode": 0o600, "size": len(content), "mtime_ns": 1,
         "sha256": hashlib.sha256(content).hexdigest()},
    ]}
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as tar:
        for name, data in (("migration-manifest.json", json.dumps(manifest).encode()),
                           ("public_html", None), ("public_html/index.html", content)):
            member = tarfile.TarInfo(name)
            if data is None:
                member.mode, member.type = 0o700, tarfile.DIRTYPE
                tar.addfile(member)
            else:
                member.mode, member.size = 0o600, len(data)
                tar.addfile(member, io.BytesIO(data))
    return output.getvalue()


class ReplayGpg(unittest.TestCase):
    def test_same_target_then_handoff(self):
        self.assertNotEqual(os.getuid(), 0)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        origin = root / "a" / ("1" * 24)
        helper, target, other = [root / account / ("2" * 24) for account in "abc"]
        wrong_attempt = root / "a" / ("3" * 24)
        for path in (origin, helper, target, other, wrong_attempt):
            path.mkdir(mode=0o700, parents=True)
            self.addCleanup(crypto.cleanup, path)
        home = origin / "gnupg"
        home.mkdir(mode=0o700)
        self.addCleanup(subprocess.run, ["gpgconf", "--homedir", str(home), "--kill", "all"], check=True)

        # Create and encrypt in the past. At replay time the one-day key has expired.
        gpg = ["gpg", "--no-options", "--batch", "--homedir", str(home),
               "--faked-system-time", str(int(time.time()) - 2 * 86400)]
        subprocess.run(gpg + ["--pinentry-mode", "loopback", "--passphrase", "", "--quick-generate-key",
                              "Original migration", "rsa3072", "encr", "1d"], check=True)
        listing = subprocess.check_output(gpg + ["--with-colons", "--list-keys"])
        fingerprint, = [line.split(b":")[9].decode() for line in listing.splitlines() if line.startswith(b"fpr:")]
        marker = origin / "key-ready.json"
        marker.write_text(json.dumps({"fingerprint": fingerprint}))
        marker.chmod(0o600)
        original = archive_bytes(origin.name)
        encrypted = subprocess.check_output(gpg + ["--trust-model", "always", "--recipient", fingerprint,
                                                   "--encrypt"], input=original)
        digest = hashlib.sha256(encrypted).hexdigest()
        for path in (helper, target, other, wrong_attempt):
            (path / "payload.tar.gpg").write_bytes(encrypted)

        def verify(job, envelope=None):
            with crypto.decrypt(job, origin.name, digest, envelope) as process:
                plaintext, diagnostic = process.communicate(timeout=30)
                self.assertIsNone(diagnostic)
                self.assertEqual(process.returncode, 0)
                self.assertEqual(hashlib.sha256(plaintext).digest(), hashlib.sha256(original).digest())

        self.assertEqual(crypto.original_key(helper, origin.name, False), fingerprint)
        verify(helper)
        recipient = crypto.recipient(target)
        other_recipient = crypto.recipient(other)
        with self.assertRaisesRegex(RuntimeError, "REPLAY_RECIPIENT_MISMATCH"):
            crypto.seal(helper, origin.name, digest, dict(recipient, fingerprint=other_recipient["fingerprint"]))
        envelope = crypto.seal(helper, origin.name, digest, recipient)
        self.assertTrue(envelope.startswith("-----BEGIN PGP MESSAGE-----"))
        verify(target, envelope)
        misplaced = crypto.seal(wrong_attempt, origin.name, digest, recipient)
        for path, expected_hash, sealed in ((other, digest, envelope), (target, "0" * 64, envelope),
                                            (target, digest, misplaced), (target, digest, envelope[:80])):
            with self.assertRaisesRegex(RuntimeError, "REPLAY_ENVELOPE_INVALID"):
                crypto.decrypt(path, origin.name, expected_hash, sealed)
        for job, sealed in ((helper, None), (target, envelope)):
            site = job.parent / "public_html"
            site.mkdir(mode=0o700)
            pin = dict(bytes=len(encrypted), sha256=digest, job=origin.name)
            worker.atomic_json(job / "archive.json", pin)
            worker.atomic_json(job / "replay.json", dict(origin=origin.name, attempt=job.name, generation=1))
            binding = dict(archive=pin, folders=["public_html"], generation=1)
            with patch.multiple(worker, JOB=job, HOME=job.parent, ARCHIVE_ID=origin.name), patch.object(worker, "require_capacity"):
                result = replay_worker.run("stage", dict(binding=binding, envelope=sealed))
                options = dict(result, binding=binding, mail=None, generation=1)
                preview = replay_worker.run("preview", options)
                self.assertEqual(preview["additions"], 1)
                self.assertFalse((site / "index.html").exists())
                published = replay_worker.run("publish", dict(options, digest=preview["digest"]))
                self.assertTrue(published["verified"])
                self.assertEqual((site / "index.html").read_bytes(), b"replay file\n")
                self.assertTrue(replay_worker.cleanup()["cleaned"])
        for path in (helper, target, other, wrong_attempt):
            crypto.cleanup(path)
            self.assertFalse((path / "replay-gnupg").exists())
            self.assertFalse((path / "decryption.log").exists())
        self.assertEqual(crypto.original_key(helper, origin.name, False), fingerprint)


if __name__ == "__main__":
    unittest.main()
