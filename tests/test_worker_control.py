import unittest
import ast
import io
import json
import os
import shlex
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
import paramiko
from app import drive_worker, jobs


class WorkerControlTests(unittest.TestCase):
    def test_stage_accepts_a_manifest_larger_than_the_old_32_mib_limit(self):
        with TemporaryDirectory() as directory:
            job = Path(directory)
            encrypted = job / "payload.tar.gpg"
            encrypted.write_bytes(b"encrypted archive")
            (job / "archive.json").write_text(json.dumps({
                "bytes": encrypted.stat().st_size, "sha256": drive_worker.sha256(encrypted),
            }))
            entry = {"path": "public_html", "type": "directory", "mode": 0o700, "mtime_ns": 0}
            manifest = json.dumps({"job": job.name, "folders": ["public_html"], "entries": [entry]}).encode()
            manifest = manifest.ljust(33 * 1024 * 1024, b" ")
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as output:
                first = tarfile.TarInfo("migration-manifest.json")
                first.size = len(manifest)
                output.addfile(first, io.BytesIO(manifest))
                root = tarfile.TarInfo("public_html")
                root.type, root.mode = tarfile.DIRTYPE, 0o700
                output.addfile(root)
            archive.seek(0)
            process = MagicMock(stdout=archive)
            process.wait.return_value = 0
            with patch.object(drive_worker, "JOB", job), patch.object(drive_worker, "require_capacity"), \
                    patch.object(drive_worker.subprocess, "Popen", return_value=process):
                self.assertEqual(drive_worker.stage_archive()["stage"], "staged_verified")
            self.assertTrue((job / "staging" / "public_html").is_dir())

    def test_permission_retry_requires_an_unwritten_source_archive(self):
        with TemporaryDirectory() as directory:
            job = Path(directory)
            status_path = job / "status.json"
            previous = {"stage": "blocked", "error": "PermissionError"}
            status_path.write_text(json.dumps(previous))
            with patch.object(drive_worker, "JOB", job), patch.object(drive_worker, "install_worker") as install:
                manifest = job / "manifest.json"
                manifest.touch()
                with self.assertRaisesRegex(RuntimeError, "UNSAFE_ARCHIVE_RETRY"):
                    drive_worker.reset_archive_retry({"side": "source", "worker_code": "test worker"})
                install.assert_not_called()
                self.assertEqual(json.loads(status_path.read_text()), previous)
                manifest.unlink()
                self.assertEqual(
                    drive_worker.reset_archive_retry({"side": "source", "worker_code": "test worker"})["stage"],
                    "prepared",
                )
                install.assert_called_once_with("test worker")

    def test_target_manifest_retry_requires_downloaded_archive_and_no_staging(self):
        with TemporaryDirectory() as directory:
            job = Path(directory)
            (job / "status.json").write_text(json.dumps({"stage": "blocked", "error": "INVALID_ARCHIVE_MANIFEST"}))
            options = {"side": "target", "worker_code": "test worker"}
            with patch.object(drive_worker, "JOB", job), patch.object(drive_worker, "install_worker") as install:
                with self.assertRaisesRegex(RuntimeError, "UNSAFE_ARCHIVE_RETRY"):
                    drive_worker.reset_archive_retry(options)
                (job / "archive.json").touch()
                (job / "payload.tar.gpg").touch()
                (job / "staging").mkdir()
                with self.assertRaisesRegex(RuntimeError, "TARGET_ALREADY_STAGED"):
                    drive_worker.reset_archive_retry(options)
                install.assert_not_called()
                (job / "staging").rmdir()
                self.assertEqual(drive_worker.reset_archive_retry(options)["stage"], "prepared")
                install.assert_called_once_with("test worker")

    def test_cleanup_keeps_published_files_and_requires_verified_drive_archive(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            job = home / "job"
            (job / "staging").mkdir(parents=True)
            (job / "staging" / "index.html").write_bytes(b"staged data")
            (job / "payload.tar.gpg").write_bytes(b"test")
            descriptor = {"job": job.name, "bytes": 4, "sha256": "a" * 64}
            (job / "archive.json").write_text(json.dumps(descriptor))
            (job / "status.json").write_text(json.dumps({"stage": "complete", "files_verified": 1}))
            (home / "index.html").write_bytes(b"published data")
            with patch.object(drive_worker, "JOB", job), \
                    patch.object(drive_worker, "backup_folder_id", return_value="backup-id"), \
                    patch.object(drive_worker.subprocess, "check_output") as rclone:
                rclone.side_effect = [json.dumps(descriptor).encode(), b'[]']
                with self.assertRaisesRegex(RuntimeError, "CLEANUP_DRIVE_BACKUP_NOT_VERIFIED"):
                    drive_worker.clean_target_copies({"backup_id": "backup-id"})
                self.assertTrue((job / "payload.tar.gpg").exists())
                self.assertTrue((job / "staging").is_dir())
                rclone.side_effect = [json.dumps(descriptor).encode(), b'[{"Name":"payload.tar.gpg","Size":4}]']
                options = {"backup_id": "backup-id", "backup_name": "legacy_job"}
                self.assertTrue(drive_worker.clean_target_copies(options)["cleaned"])
                self.assertIn("transfer:legacy_job/archive.json", rclone.call_args_list[-2].args[0])
                self.assertTrue(drive_worker.clean_target_copies({"backup_id": "backup-id"})["cleaned"])
            self.assertTrue((job / "archive.json").exists())
            self.assertFalse((job / "payload.tar.gpg").exists())
            self.assertFalse((job / "staging").exists())
            self.assertEqual((home / "index.html").read_bytes(), b"published data")

    def test_measured_compressed_archive_is_readable_and_smaller(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / "public_html"
            root.mkdir()
            (root / ".file").write_bytes(b"website data\n" * 10000)
            with patch.object(drive_worker, "HOME", home), patch.object(drive_worker, "JOB", home / "job"):
                entries = drive_worker.snapshot(["public_html"])
                manifest = json.dumps({"job": "job", "folders": ["public_html"], "entries": entries}).encode()
                _, size = drive_worker.compressed_archive_space(["public_html"], entries)
                buffer = io.BytesIO()
                drive_worker.write_tar(drive_worker.ArchiveOutput(buffer, size), entries, manifest, True)
                self.assertEqual(len(buffer.getvalue()), size)
                self.assertLess(size, entries[-1]["size"])
                buffer.seek(0)
                with tarfile.open(fileobj=buffer, mode="r|*") as archive:
                    self.assertEqual(archive.next().name, "migration-manifest.json")
                    self.assertTrue(archive.next().isdir())
                    member = archive.next()
                    self.assertEqual(member.name, "public_html/.file")
                    self.assertEqual(archive.extractfile(member).read(), (root / ".file").read_bytes())

    def test_shutdown_during_authentication_is_not_a_bad_password(self):
        cutoff = paramiko.AuthenticationException("Authentication failed: transport shut down or saw EOF")
        denied = paramiko.AuthenticationException("Authentication failed.")
        self.assertFalse(jobs.rejected_credentials(cutoff))
        self.assertTrue(jobs.rejected_credentials(denied))
        self.assertIn("tamamlanmadan kesildi", jobs.ssh_failure_message(cutoff))

    def test_source_archive_budget_counts_manifest_and_allocated_tar_blocks(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / "public_html"
            root.mkdir()
            (root / ".file").write_bytes(b"x" * 513)
            with patch.object(drive_worker, "HOME", home), patch.object(drive_worker, "JOB", home / "job"):
                entries = drive_worker.snapshot(["public_html"], hashes=False)
                estimate = drive_worker.source_archive_space(["public_html"], entries)
            margin = 64 * 1024 * 1024
            self.assertGreater(estimate, margin + 1024)
            self.assertLess(estimate, margin + len(entries) * 8192)

    def test_reports_the_limited_capacity_resource_and_amount(self):
        client = self.response(b'{"stage":"blocked","error":"INSUFFICIENT_ACCOUNT_CAPACITY","capacity":{"resource":"inodes","available":14,"required":40}}', 1)
        with self.assertRaisesRegex(RuntimeError, "Boş inode: 14. Gereken: 40"):
            jobs.check_capacity(client, "a" * 24, "Kaynak", 1024, 40)

    def test_only_selected_ssh_hosts_use_the_proxy_and_keep_host_key_verification(self):
        from app.main import Endpoint
        source = Endpoint(host="source.example.com", username="demo", password="test-password")
        target = Endpoint(host="target.example.com", username="demo", password="test-password")
        env = {"MIGRATION_SSH_PROXY_HOSTS": source.host, "MIGRATION_SSH_PROXY_URL": "socks5://proxy.example.com:1081"}
        client, tunnel = MagicMock(), MagicMock()
        with patch.dict(jobs.os.environ, env), patch.object(jobs.socks, "create_connection", return_value=tunnel) as route, \
             patch.object(jobs.paramiko, "SSHClient", return_value=client):
            jobs.open_ssh_client(source)
            self.assertIs(client.connect.call_args.kwargs["sock"], tunnel)
            self.assertEqual(client.connect.call_args.args, (source.host,))
            self.assertIsInstance(client.set_missing_host_key_policy.call_args.args[0], paramiko.RejectPolicy)
            jobs.open_ssh_client(target)
            self.assertIsNone(client.connect.call_args.kwargs["sock"])
        route.assert_called_once_with((source.host, 22), timeout=15, proxy_type=jobs.socks.SOCKS5,
                                      proxy_addr="proxy.example.com", proxy_port=1081, proxy_rdns=True,
                                      proxy_username=None, proxy_password=None)

    def test_unreachable_proxy_does_not_fall_back_to_direct_ssh(self):
        from app.main import Endpoint
        source = Endpoint(host="source.example.com", username="demo", password="test-password")
        env = {"MIGRATION_SSH_PROXY_HOSTS": source.host, "MIGRATION_SSH_PROXY_URL": "socks5://proxy.example.com:1080"}
        client = MagicMock()
        with patch.dict(jobs.os.environ, env), patch.object(jobs.socks, "create_connection", side_effect=TimeoutError()), \
             patch.object(jobs.paramiko, "SSHClient", return_value=client), \
             self.assertRaisesRegex(jobs.SSHProxyError, "SOCKS5 proxy bağlantısı kurulamadı"):
            jobs.open_ssh_client(source)
        client.connect.assert_not_called()
        client.close.assert_called_once()

    def test_proxy_reply_distinguishes_unreachable_ssh_destination(self):
        from app.main import Endpoint
        source = Endpoint(host="source.example.com", username="demo", password="test-password")
        env = {"MIGRATION_SSH_PROXY_HOSTS": source.host, "MIGRATION_SSH_PROXY_URL": "socks5://host.docker.internal:11080"}
        with patch.dict(jobs.os.environ, env), patch.object(jobs.socket, "gethostbyname", return_value="192.168.65.254"), \
             patch.object(jobs.socks, "create_connection", side_effect=jobs.socks.GeneralProxyError(
                 "Socket error", jobs.socks.SOCKS5Error("0x04: Host unreachable"))) as proxy, \
             self.assertRaisesRegex(jobs.SSHProxyError, "proxy yanıt verdi"):
            jobs.ssh_proxy_socket(source)
        self.assertEqual(proxy.call_args.kwargs["proxy_addr"], "192.168.65.254")

    def test_failed_host_backs_off_without_blocking_other_hosts(self):
        from app.main import Endpoint
        source = Endpoint(host="source.example.com", username="demo", password="test-password")
        other_user = Endpoint(host=source.host, username="other", password="test-password")
        target = Endpoint(host="target.example.com", username="demo", password="test-password")
        target_client, recovered = MagicMock(), MagicMock()
        with patch.dict(jobs.SSH_BACKOFF, clear=True), \
             patch.object(jobs.time, "monotonic", return_value=100) as clock, \
             patch.object(jobs, "open_ssh_client", side_effect=[TimeoutError(), target_client, TimeoutError(), recovered]) as opened:
            with self.assertRaisesRegex(jobs.SSHConnectionError, "30 saniye"):
                jobs.connect(source)
            with self.assertRaisesRegex(jobs.SSHConnectionError, "30 saniye"):
                jobs.connect(other_user)
            self.assertEqual(opened.call_count, 1)
            self.assertIs(jobs.connect(target), target_client)
            clock.return_value = 130
            with self.assertRaisesRegex(jobs.SSHConnectionError, "60 saniye"):
                jobs.connect(source)
            clock.return_value = 190
            self.assertIs(jobs.connect(source), recovered)
            self.assertNotIn((source.host, source.port), jobs.SSH_BACKOFF)

    def test_banner_failure_names_source_and_preserves_host_key_policy(self):
        from app.main import Endpoint, Connections
        source = Endpoint(host="source.example.com", username="demo", password="test-password")
        target = Endpoint(host="target.example.com", username="demo", password="test-password")
        client = MagicMock()
        client.connect.side_effect = paramiko.SSHException("Error reading SSH protocol banner")
        with patch.dict(jobs.SSH_BACKOFF, clear=True), patch.object(jobs.paramiko, "SSHClient", return_value=client), \
             self.assertRaises(jobs.SSHConnectionError) as raised:
            jobs.connect(source)
        self.assertIn("Kaynak: Sunucu SSH karşılama", jobs.connection_detail(raised.exception, Connections(source=source, target=target)))
        self.assertIsInstance(client.set_missing_host_key_policy.call_args.args[0], paramiko.RejectPolicy)
        client.close.assert_called_once()

    def test_archive_retries_a_transient_source_change(self):
        with patch.object(drive_worker, "archive_once", side_effect=[
            RuntimeError("SOURCE_CHANGED_DURING_ARCHIVE"), {"stage": "archive_ready"},
        ]) as attempt, patch.object(drive_worker, "check_stop"), \
             patch.object(drive_worker, "state") as state, patch.object(drive_worker.time, "sleep"):
            self.assertEqual(drive_worker.archive()["stage"], "archive_ready")
        self.assertEqual(attempt.call_count, 2)
        state.assert_called_once_with("retrying_archive", attempt=2, attempts=3)

    def test_directory_timestamp_does_not_hide_or_mimic_a_file_change(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / "public_html"
            root.mkdir()
            content = root / "index.html"
            content.write_text("original")
            with patch.object(drive_worker, "HOME", home), patch.object(drive_worker, "JOB", home / "job"):
                entries = drive_worker.archive_snapshot(["public_html"])
                changed_at = root.stat().st_mtime_ns + 2_000_000_000
                os.utime(root, ns=(changed_at, changed_at))
                payload = io.BytesIO()
                drive_worker.write_tar(payload, entries, b"{}", False)
                payload.seek(0)
                with tarfile.open(fileobj=payload, mode="r:") as archive:
                    member = archive.getmember("public_html")
                    self.assertTrue(member.isdir())
                    self.assertEqual(member.mtime, entries[0]["mtime"])
                    self.assertEqual(member.mode, entries[0]["mode"])
                after = drive_worker.archive_snapshot(["public_html"], hashes=False)
                self.assertEqual(drive_worker.metadata(entries), drive_worker.metadata(after))
                (root / "new-file").write_text("new")
                self.assertNotEqual(drive_worker.metadata(entries), drive_worker.metadata(drive_worker.archive_snapshot(["public_html"], hashes=False)))
                content.write_text("different content")
                with self.assertRaisesRegex(RuntimeError, "SOURCE_CHANGED_DURING_ARCHIVE"):
                    drive_worker.write_tar(io.BytesIO(), entries, b"{}", False)
                root.chmod(entries[0]["mode"] ^ 0o100)
                with self.assertRaisesRegex(RuntimeError, "SOURCE_CHANGED_DURING_ARCHIVE"):
                    drive_worker.write_tar(io.BytesIO(), entries, b"{}", False)

    def test_archive_does_not_publish_after_persistent_source_changes(self):
        with patch.object(drive_worker, "archive_once", side_effect=RuntimeError("SOURCE_CHANGED_RESCAN_REQUIRED")) as attempt, \
             patch.object(drive_worker, "check_stop"), patch.object(drive_worker, "state"), patch.object(drive_worker.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "SOURCE_FILES_KEEP_CHANGING"):
                drive_worker.archive()
        self.assertEqual(attempt.call_count, 3)

    def test_archive_keeps_verified_error_log_prefix_when_log_grows(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / "public_html"
            root.mkdir()
            log = root / "error_log"
            log.write_bytes(b"initial\n")
            with patch.object(drive_worker, "HOME", home), patch.object(drive_worker, "JOB", home / "job"):
                entries = drive_worker.archive_snapshot(["public_html"])
                with log.open("ab") as stream:
                    stream.write(b"later\n")
                for compressed in (False, True):
                    with self.subTest(compressed=compressed):
                        payload = io.BytesIO()
                        drive_worker.write_tar(payload, entries, b"{}", compressed)
                        drive_worker.verify_archive_source(["public_html"], entries)
                        payload.seek(0)
                        with tarfile.open(fileobj=payload) as archive:
                            self.assertEqual(archive.extractfile("public_html/error_log").read(), b"initial\n")
                log.write_bytes(b"changed\nlater\n")
                with self.assertRaisesRegex(RuntimeError, "SOURCE_CHANGED_DURING_ARCHIVE"):
                    drive_worker.write_tar(io.BytesIO(), entries, b"{}", False)
                with self.assertRaisesRegex(RuntimeError, "SOURCE_CHANGED_RESCAN_REQUIRED"):
                    drive_worker.verify_archive_source(["public_html"], entries)
                replacement = root / "replacement"
                replacement.write_bytes(b"initial\nlater\n")
                replacement.replace(log)
                with self.assertRaisesRegex(RuntimeError, "SOURCE_CHANGED_DURING_ARCHIVE"):
                    drive_worker.write_tar(io.BytesIO(), entries, b"{}", False)

    def test_archive_captures_mail_index_after_quota_query_updates_it(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            metadata = home / "etc/example.com"
            mailbox = home / "mail/example.com/info"
            job = home / "job"
            metadata.mkdir(parents=True)
            mailbox.mkdir(parents=True)
            job.mkdir()
            (metadata / "passwd").write_text("info:x\n")
            (metadata / "quota").write_text("info:2097152\n")
            log = mailbox / "dovecot.list.index.log"
            log.write_bytes(b"original")
            (job / "selection.json").write_text(json.dumps({
                "folders": ["etc", "mail"], "mail_quota_policy": {"limit_mib": 1, "existing": []},
            }))
            (job / "recipient.json").write_text(json.dumps({"fingerprint": "test"}))

            def mailbox_status(*args):
                with log.open("ab") as stream:
                    stream.write(b" update")
                return [{"vsize": 1}]

            process = MagicMock(stdin=io.BytesIO(), returncode=0)
            process.wait.return_value = 0
            (job / "payload.tar.gpg.part").write_bytes(b"encrypted")
            with patch.object(drive_worker, "HOME", home), patch.object(drive_worker, "JOB", job), \
                    patch.object(drive_worker, "cpanel_api", side_effect=mailbox_status) as quota, \
                    patch.object(drive_worker, "require_capacity"), \
                    patch.object(drive_worker.subprocess, "Popen", return_value=process):
                self.assertEqual(drive_worker.archive_once()["stage"], "archive_ready")
            quota.assert_called_once_with("Mailboxes", "get_mailbox_status_list", ("account=info@example.com",))
            manifest = json.loads((job / "manifest.json").read_text())
            entry = next(item for item in manifest["entries"] if item["path"].endswith("/dovecot.list.index.log"))
            self.assertEqual(entry["sha256"], drive_worker.sha256(log))
            self.assertEqual(manifest["mail_quota_adjustments"]["info@example.com"]["used_bytes"], log.stat().st_size)

    def response(self, payload, code=0):
        client = MagicMock()
        output = MagicMock()
        output.read.return_value = payload
        output.channel.recv_exit_status.return_value = code
        client.exec_command.return_value = (MagicMock(), output, MagicMock())
        return client

    def test_blocked_and_stopped_status_remain_observable(self):
        for code in ('TARGET_ACCOUNT_BUSY', 'STOP_REQUESTED'):
            client = self.response(('{"stage":"blocked","error":"' + code + '"}').encode())
            self.assertEqual(jobs.call(client, 'status', 'a' * 24)['error'], code)

    def test_command_failure_still_raises(self):
        client = self.response(b'{"stage":"blocked","error":"TARGET_ACCOUNT_BUSY"}')
        with self.assertRaises(RuntimeError):
            jobs.call(client, 'publish', 'a' * 24)

    def test_receiver_readiness_required_before_launch_returns(self):
        client = self.response(b'{"pid":123}')
        with patch.object(jobs, 'connect', return_value=client), patch.object(jobs, 'call', side_effect=[
            {'stage': 'prepared', 'worker_running': False},
            {'stage': 'waiting_for_source', 'worker_running': True}
        ]) as query, patch.object(jobs.time, 'sleep'):
            self.assertEqual(jobs.launch(object(), 'a' * 24, 'receive')['pid'], 123)
            self.assertEqual(query.call_count, 2)
        client.close.assert_called_once()
        script = shlex.split(client.exec_command.call_args.args[0])[2]
        ast.parse(script, feature_version=(3, 6))

    def test_receiver_lock_failure_prevents_success(self):
        client = self.response(b'{"pid":123}')
        with patch.object(jobs, 'connect', return_value=client), patch.object(jobs, 'call', return_value={
            'stage': 'blocked', 'error': 'TARGET_ACCOUNT_BUSY'
        }):
            with self.assertRaisesRegex(RuntimeError, 'REMOTE_WORKER_BLOCKED'):
                jobs.launch(object(), 'a' * 24, 'receive')

    def test_source_capacity_is_rechecked_after_temporary_installer_is_removed(self):
        from app import main
        body = main.Migration.model_validate({
            "source": {"host": "source.example", "username": "demo", "password": "test"},
            "target": {"host": "target.example", "username": "demo", "password": "test"},
        })
        source, target = MagicMock(), MagicMock()
        usage = 1_054_903_565
        entries = 45_790
        free = 1_744_945_152
        source_actions = []
        quota_policy = {"limit_mib": 1024, "existing": []}

        def remote(client, action, identifier, options=None, **kwargs):
            if client is source:
                source_actions.append(action)
            if action == "source-mail-quota-check":
                self.assertIs(client, source)
                self.assertEqual(options, quota_policy)
            if action == "prepare":
                self.assertEqual(options["mail_quota_policy"], quota_policy if client is source else None)
            if action == "capacity" and client is source:
                self.assertLessEqual(options["bytes"], free)
            if action == "preflight":
                result = {"home_writable": True, "bytes": usage, "files": 39076, "entries": entries,
                          "archive_bytes": usage + 110_000_000, "rclone_available": False}
                if client is target:
                    result["mail_quota_policy"] = quota_policy
                return result
            return {}

        google = {"client_id": "test", "client_secret": "test", "token": {}, "token_at": 0, "folder": {"id": "test"}}
        with patch.object(jobs, "connect", side_effect=[source, target]), patch.object(jobs, "call", side_effect=remote):
            self.assertEqual(jobs.prepare(body, google, main.new_record(body))["stage"], "prepared")
        self.assertLess(source_actions.index("capacity"), source_actions.index("prepare"))
        self.assertLess(source_actions.index("source-mail-quota-check"), source_actions.index("prepare"))
        self.assertEqual(source_actions[source_actions.index("install-rclone") + 1], "capacity")
