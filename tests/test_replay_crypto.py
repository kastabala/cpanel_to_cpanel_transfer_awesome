import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import replay_crypto as crypto


class ReplayCryptoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.origin = Path(temp.name) / ("1" * 24)
        self.job = self.origin.parent / ("2" * 24)
        self.job.mkdir(mode=0o700)
        self.origin.mkdir(mode=0o700)
        (self.origin / "gnupg").mkdir(mode=0o700)
        (self.origin / "key-ready.json").write_text(json.dumps({"fingerprint": "A" * 40}))
        (self.origin / "key-ready.json").chmod(0o600)

    def test_unavailable_features_block_handoff_before_access(self):
        for options, call in (
                (b"--status-fd\n", lambda: crypto.original_key(self.job, self.origin.name, True)),
                (b"--override-session-key-fd\n", lambda: crypto.recipient(self.job)),
                (b"--status-fd\n", lambda: crypto.recipient(self.job))):
            with self.subTest(options=options), patch.object(subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, options)
                with self.assertRaisesRegex(RuntimeError, "REPLAY_GPG_UNSUPPORTED"):
                    call()
                self.assertEqual(run.call_count, 1)
                self.assertIn("--dump-options", run.call_args.args[0])
                self.assertFalse((self.job / "replay-gnupg").exists())

    def test_unsafe_original_does_not_start_gpg(self):
        for name in ("gnupg", "key-ready.json", ""):
            original = self.origin / name
            moved = original.with_name("moved")
            original.rename(moved)
            original.symlink_to(moved)
            with self.subTest(name=name), patch.object(subprocess, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "REPLAY_ORIGINAL_KEY_UNAVAILABLE"):
                    crypto.original_key(self.job, self.origin.name, False)
                run.assert_not_called()
            original.unlink()
            moved.rename(original)

    def test_missing_key_and_wrong_fingerprint(self):
        for listing in (b"", b"sec:u:3072:1:123:::::::ecEC:::+:::\nfpr:::::::::" + b"B" * 40 + b":\n"):
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, listing)):
                with self.assertRaisesRegex(RuntimeError, "REPLAY_ORIGINAL_KEY_UNAVAILABLE"):
                    crypto.original_key(self.job, self.origin.name, False)

    def test_session_extraction_rejects_ambiguous_status_and_suppresses_diagnostics(self):
        secret = b"9:" + b"F" * 64
        line = b"[GNUPG:] SESSION_KEY " + secret + b"\n"
        for result in (subprocess.CompletedProcess([], 0, line * 2),
                       subprocess.CompletedProcess([], 2, line, secret),
                       subprocess.TimeoutExpired("gpg", 30, output=line, stderr=secret)):
            with self.subTest(result=type(result)), patch.object(subprocess, "run", side_effect=[result]) as run:
                with self.assertRaises(RuntimeError) as caught:
                    crypto._session_key(self.origin / "gnupg", self.job / "payload.tar.gpg")
                self.assertNotIn(secret.decode(), str(caught.exception))
                self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
                self.assertIn("--show-only-session-key", run.call_args.args[0])

    def test_cleanup_does_not_follow_links_to_original_key(self):
        (self.job / "replay-gnupg").symlink_to(self.origin / "gnupg")
        with patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "REPLAY_KEY_CLEANUP_FAILED"):
                crypto.cleanup(self.job)
            run.assert_not_called()
        self.assertTrue((self.origin / "gnupg").is_dir())
