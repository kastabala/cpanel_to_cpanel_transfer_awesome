import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import drive_worker as worker, replay_preview


ADDRESS = "info@example.com"
ROOT = "mail/example.com/info"
MESSAGE = ROOT + "/cur/1"
INDEX = ROOT + "/dovecot.list.index.log"
FORMAT = "mail/mailbox_format.cpanel"


class ReplayPreviewTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.job = self.home / "job"
        self.stage = self.job / "staging"
        self.stage.mkdir(parents=True)
        (self.home / "public_html").mkdir()
        (self.stage / "public_html").mkdir()
        (self.job / "status.json").write_text('{"stage":"staged_verified"}')
        self.binding = {"id": "attempt", "revision": 1, "target": "key", "archive": "pin"}
        self.expected = None
        self.accounts = []
        self.folders = [{"mailbox": "INBOX", "messages": 1, "vsize": 10}]
        for context in (patch.multiple(worker, HOME=self.home, JOB=self.job),
                        patch.object(worker, "cpanel_api", side_effect=self.api)):
            context.start()
            self.addCleanup(context.stop)
        capacity = patch.object(worker, "require_capacity")
        self.capacity = capacity.start()
        self.addCleanup(capacity.stop)

    def api(self, module, function, arguments=()):
        if function == "list_pops":
            return self.accounts
        if function == "get_mailbox_status_list":
            return self.folders
        if function == "get_max_email_quota":
            return 2 * worker.MIB
        self.fail("Unexpected cPanel operation: " + function)

    def write(self, root, path, content):
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
        return file

    def archive(self, **metadata):
        roots = sorted(path.name for path in self.stage.iterdir())
        with patch.object(worker, "HOME", self.stage):
            manifest = dict(job=self.job.name, folders=roots, entries=worker.snapshot(roots), **metadata)
        (self.job / "manifest.json").write_text(json.dumps(manifest))

    def mail(self, existing=True, mdbox=False):
        passwd = 'info:x:{}:{}::{}:\n'.format(os.getuid(), os.getgid(), self.home / ROOT)
        self.write(self.stage, "etc/example.com/passwd", passwd)
        self.write(self.stage, "etc/example.com/shadow", "info:$secret-hash:\n")
        self.write(self.stage, "etc/example.com/quota", "info:4194304\n")
        self.write(self.stage, FORMAT, "mdbox" if mdbox else "maildir")
        self.write(self.stage, INDEX, "old")
        if mdbox:
            self.write(self.stage, ROOT + "/storage/m.1", "content")
            self.write(self.stage, ROOT + "/storage/dovecot.map.index", "map")
        else:
            self.write(self.stage, MESSAGE, "content")
        self.expected = {"accounts": [{"email": ADDRESS, "folders": list(self.folders)}], "messages": 1}
        if existing:
            self.accounts = [{"email": ADDRESS}]
            for name in ("etc", "mail"):
                shutil.copytree(self.stage / name, self.home / name)
        else:
            (self.home / "etc").mkdir()
            self.write(self.home, FORMAT, "maildir")
        self.archive()

    def preview(self):
        return replay_preview.preview(worker, self.binding, self.expected)

    def test_digest_includes_hidden_conflicts_permissions_and_attempt_identity(self):
        for i in range(101):
            self.write(self.home, "public_html/" + str(i), "target")
            self.write(self.stage, "public_html/" + str(i), "backup")
        self.archive()
        result = self.preview()
        self.assertEqual(result["conflict_count"], 101)
        self.assertEqual(len(result["conflicts"]), 100)
        affected = {str(p.relative_to(self.home)) for p in (self.home / "public_html").iterdir()}
        hidden, = affected - set(result["conflicts"])
        (self.home / hidden).write_text("change")
        changed = self.preview()
        self.assertNotEqual(changed["digest"], result["digest"])
        (self.home / hidden).chmod(0o700)
        mode = self.preview()
        self.assertNotEqual(mode["digest"], changed["digest"])
        self.binding["revision"] = 2
        self.assertNotEqual(mode["digest"], self.preview()["digest"])

    def test_rechecks_capacity_and_site_without_accessing_mail(self):
        self.write(self.stage, "public_html/site", "missing")
        self.archive()
        with patch.object(worker, "cpanel_api", side_effect=AssertionError):
            self.assertEqual(self.preview()["additions"], 1)
            self.capacity.side_effect = RuntimeError("INSUFFICIENT_ACCOUNT_CAPACITY")
            with self.assertRaisesRegex(RuntimeError, "INSUFFICIENT_ACCOUNT_CAPACITY"):
                self.preview()
        self.assertFalse((self.home / "public_html/site").exists())

    def test_a_growing_site_log_is_a_content_difference_on_replay(self):
        self.write(self.stage, worker.APPEND_ONLY_LOG, "original")
        self.write(self.home, worker.APPEND_ONLY_LOG, "original\nnew entry")
        self.archive()
        self.assertEqual(self.preview()["conflicts"], [worker.APPEND_ONLY_LOG])

    def test_mail_queries_refresh_transient_index_without_invalidating_equal_mail(self):
        self.write(self.stage, "public_html/site", "missing")
        self.mail()
        (self.home / INDEX).unlink()

        def query(*args):
            if args[1] == "get_mailbox_status_list":
                with (self.home / INDEX).open("a") as log:
                    log.write(" refreshed")
            return self.api(*args)

        with patch.object(worker, "cpanel_api", side_effect=query):
            first = self.preview()
            self.assertEqual(first["digest"], self.preview()["digest"])
        self.assertEqual(first["additions"], 1)
        self.assertEqual(first["conflict_count"], 0)
        self.assertEqual(first["preserved"], [INDEX])
        self.assertNotIn("secret-hash", json.dumps(first))
        self.assertEqual((self.home / MESSAGE).read_text(), "content")
        result = worker.publish(preserved_paths=first["preserved"])
        self.assertEqual(result["stage"], "complete")
        self.assertEqual(result["message_files_verified"], 1)
        self.assertEqual((self.home / INDEX).read_text(), " refreshed refreshed")
        self.assertEqual((self.home / "public_html/site").read_text(), "missing")

    def test_native_identity_and_password_are_checked_before_site_publication(self):
        self.mail()
        metadata = self.home / "etc/example.com"
        (metadata / "passwd").write_text("info:x:0:0::/other/account:\n")
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAILBOX_IDENTITY_NOT_NATIVE"):
            self.preview()
        (metadata / "shadow").write_text("info:$other-hash:\n")
        with self.assertRaisesRegex(RuntimeError, "^EXISTING_MAILBOX_PASSWORD_CONFLICT$"):
            self.preview()

    def test_delivery_during_status_query_blocks_site_as_well(self):
        self.write(self.stage, "public_html/site", "missing")
        self.mail()
        self.preview()

        def query(*args):
            if args[1] == "get_mailbox_status_list":
                self.write(self.home, ROOT + "/new/dovecot.index.cache", "new mail")
            return self.api(*args)

        with patch.object(worker, "cpanel_api", side_effect=query):
            with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
                self.preview()
        self.assertFalse((self.home / "public_html/site").exists())

    def test_delivery_during_final_quota_query_blocks_format_account_and_site_writes(self):
        self.write(self.stage, "public_html/site", "missing")
        self.mail(existing=False, mdbox=True)
        self.write(self.stage, "etc/example.com/quota", "info:1048576\n")
        self.archive()
        approved = self.preview()
        self.assertTrue(approved["format_change"])

        def quota():
            self.write(self.home, "mail/new/1", "late delivery")
            return 2

        with patch.object(worker, "maximum_mailbox_quota_mib", side_effect=quota), \
                patch.object(worker, "approve_mail_format") as change:
            with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL_DATA_ALREADY_EXISTS"):
                worker.publish(preserved_paths=approved["preserved"], before_write=self.preview)
        change.assert_not_called()
        self.assertFalse((self.home / "public_html/site").exists())
        self.assertEqual((self.home / "mail/new/1").read_text(), "late delivery")

    def test_same_count_changed_content_partial_store_and_extra_box_are_blocked(self):
        self.mail()
        (self.home / MESSAGE).write_text("altered")
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()
        (self.home / MESSAGE).unlink()
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()
        (self.home / MESSAGE).write_text("content")
        self.accounts.append({"email": "other@example.com"})
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()

    def test_mdbox_map_change_or_absence_cannot_be_treated_as_cache(self):
        self.mail(mdbox=True)
        self.assertEqual(self.preview()["conflict_count"], 0)
        mapping = self.home / ROOT / "storage/dovecot.map.index"
        mapping.write_text("new")
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()
        mapping.unlink()
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()

    def test_mdbox_message_requires_map_and_matching_mailbox_index(self):
        self.mail(mdbox=True)
        index = ROOT + "/mailboxes/INBOX/dbox-Mails/dovecot.index"
        self.write(self.stage, index, "flags")
        self.write(self.home, index, "changed flags")
        self.archive()
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()
        (self.stage / ROOT / "storage/dovecot.map.index").unlink()
        self.archive()
        with self.assertRaisesRegex(RuntimeError, "MAIL_STORAGE_NOT_VERIFIED"):
            self.preview()

    def test_orphan_mdbox_map_is_not_an_empty_destination(self):
        self.mail(mdbox=True)
        (self.home / ROOT / "storage/m.1").unlink()
        self.folders = [{"mailbox": "INBOX", "messages": 0, "vsize": 0}]
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()

    def test_populated_mail_cannot_merge_a_missing_message_or_extra_folder(self):
        self.mail()
        self.write(self.stage, ROOT + "/new/2", "second")
        self.expected["accounts"][0]["folders"] = [{"mailbox": "INBOX", "messages": 2, "vsize": 20}]
        self.expected["messages"] = 2
        self.archive()
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()
        (self.home / MESSAGE).unlink()
        self.folders = [{"mailbox": "Other", "messages": 0, "vsize": 0}]
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()

    def test_quota_reduction_requires_proof_and_format_change_requires_empty_target(self):
        self.mail(existing=False, mdbox=True)
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAILBOX_QUOTA_LIMIT"):
            self.preview()
        proof = {"source_quota_bytes": 4 * worker.MIB, "used_bytes": 2 * worker.MIB, "target_quota_mib": 3}
        self.archive(mail_quota_adjustments={ADDRESS: proof})
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAILBOX_DATA_EXCEEDS_QUOTA"):
            self.preview()
        proof["used_bytes"] = 100
        self.archive(mail_quota_adjustments={ADDRESS: proof})
        result = self.preview()
        self.assertTrue(result["format_change"])
        self.assertEqual(result["conflict_count"], 0)
        self.assertIn(ADDRESS, result["quotas"][0])
        self.assertIn("2 MiB", result["quotas"][0])
        self.assertEqual((self.home / FORMAT).read_text(), "maildir")
        self.write(self.home, "mail/maildirsize", "0S,0C\n1 1\n")
        with self.assertRaisesRegex(RuntimeError, "TARGET_MAIL"):
            self.preview()

    def test_historical_mail_reference_must_be_complete(self):
        self.mail()
        for reference in (None, {}, dict(self.expected, messages=2),
                          {"accounts": [{"email": ADDRESS, "folders": []}], "messages": 0}):
            self.expected = reference
            with self.assertRaisesRegex(RuntimeError, "MAIL"):
                self.preview()
