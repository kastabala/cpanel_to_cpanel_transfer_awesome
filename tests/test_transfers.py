import json
import asyncio
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from app import main
from app import drive_worker


class TransferHistoryTests(unittest.TestCase):
    def setUp(self):
        main.PROBE_LOCK = asyncio.Lock()
        main.ACTIVE.clear()
        main.MONITORS.clear()
        self.directory = tempfile.TemporaryDirectory()
        self.previous_data = main.DATA
        main.DATA = Path(self.directory.name)
        self.client = TestClient(main.app, base_url="http://127.0.0.1:8090")
        self.headers = {"x-csrf-token": main.TOKEN}

    def tearDown(self):
        main.DATA = self.previous_data
        self.directory.cleanup()

    def body(self, user="customer1"):
        return {"source": {"host": "source.example.com", "username": user, "password": "source-secret"},
                "target": {"host": "target.example.com", "username": user, "password": "target-secret"}}

    def test_history_keeps_all_transfers_and_account_identity(self):
        for number in range(12):
            main.persist_job({"id": "%024x" % number, "stage": "complete", "source_host": "source.example.com",
                "target_host": "target.example.com", "source_username": "user" + str(number),
                "target_username": "new" + str(number), "created_at": number + 1, "folders": ["public_html", "etc", "mail"],
                "backup_name": "user" + str(number) + "_backup"})
        response = self.client.get("/api/jobs")
        self.assertEqual(response.status_code, 200)
        rows = response.json()
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]["source_username"], "user11")
        self.assertEqual(rows[0]["backup_name"], "user11_backup")

    def test_saved_job_rejects_another_account_on_same_servers(self):
        identifier = "b" * 24
        main.persist_job({"id": identifier, "source_host": "source.example.com", "target_host": "target.example.com",
                          "source_username": "customer1", "target_username": "customer1", "source_port": 22, "target_port": 22})
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}) as remote:
            response = self.client.post("/api/jobs/" + identifier + "/status", json=self.body("other"), headers=self.headers)
        self.assertEqual(response.status_code, 409)
        remote.assert_not_called()

    def test_start_twice_creates_distinct_named_backups_without_passwords(self):
        def prepared(body, google, record):
            return dict(record, bytes=1234, files=2, stage="prepared")
        with patch.object(main, "ensure_drive", new=AsyncMock(return_value={"folder": {"id": "folder-1234567890"}}), create=True), \
             patch.object(main.jobs, "prepare", side_effect=prepared), \
             patch.object(main.jobs, "launch", return_value={"pid": 123}), \
             patch.object(main, "monitor_transfer", new=AsyncMock(), create=True):
            first = self.client.post("/api/transfers", json=self.body("customer1"), headers=self.headers)
            second = self.client.post("/api/transfers", json=self.body("customer2"), headers=self.headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        a, b = first.json(), second.json()
        self.assertNotEqual(a["id"], b["id"])
        for record, user in ((a, "customer1"), (b, "customer2")):
            self.assertIn(user, record["backup_name"])
            self.assertIn("source.example.com", record["backup_name"])
            self.assertIn(record["id"], record["backup_name"])
            stored = (main.DATA / ("job-" + record["id"] + ".json")).read_text()
            self.assertNotIn("source-secret", stored)
            self.assertNotIn("target-secret", stored)
            self.assertNotIn('"password"', stored)

    def test_progress_is_saved_on_the_correct_history_row(self):
        identifier = "c" * 24
        record = {"id": identifier, "stage": "running", "source_host": "source.example.com", "target_host": "target.example.com",
                  "source_username": "customer1", "target_username": "customer1"}
        main.persist_job(record)
        def remote(endpoint, identifier):
            return {"stage": "archiving", "bytes_done": 400, "total_bytes": 1000} if endpoint.host.startswith("source") else {"stage": "waiting_for_source"}
        with patch.object(main.jobs, "status", side_effect=remote):
            response = self.client.post("/api/jobs/" + identifier + "/status", json=self.body(), headers=self.headers)
        self.assertEqual(response.status_code, 200)
        row = self.client.get("/api/jobs").json()[0]
        self.assertEqual(row["last_status"]["source"]["bytes_done"], 400)
        self.assertEqual(row["source_username"], "customer1")

    def test_same_target_account_cannot_be_started_twice(self):
        main.persist_job({"id": "d" * 24, "stage": "running", "source_host": "source.example.com", "target_host": "target.example.com",
                          "source_username": "customer1", "target_username": "customer1"})
        with patch.object(main.jobs, "prepare") as remote:
            response = self.client.post("/api/transfers", json=self.body(), headers=self.headers)
        self.assertEqual(response.status_code, 409)
        remote.assert_not_called()
        self.assertEqual(len(self.client.get("/api/jobs").json()), 1)

    def test_failed_start_stays_in_history_without_credentials(self):
        with patch.object(main, "ensure_drive", new=AsyncMock(side_effect=main.HTTPException(409, "Bağlantı gerekli."))):
            response = self.client.post("/api/transfers", json=self.body(), headers=self.headers)
        self.assertEqual(response.status_code, 409)
        row = self.client.get("/api/jobs").json()[0]
        self.assertEqual(row["stage"], "failed")
        self.assertEqual(row["source_username"], "customer1")
        stored = next(main.DATA.glob('job-*.json')).read_text()
        self.assertNotIn("source-secret", stored)
        self.assertNotIn("target-secret", stored)

    def test_technical_controls_are_on_a_separate_page(self):
        page = self.client.get('/').text
        settings = self.client.get('/settings').text
        self.assertIn('id="transfer-form"', page)
        self.assertNotIn('id="drive-client"', page)
        self.assertNotIn('id="publish-job"', page)
        self.assertIn('id="drive-client"', settings)
        self.assertIn('id="publish-job"', settings)

    def test_old_page_can_refresh_its_token_without_executing_rejected_start(self):
        stale = self.headers.copy()
        with patch.object(main, 'TOKEN', 'replacement-server-token'), patch.object(main.jobs, 'prepare') as prepare:
            rejected = self.client.post('/api/transfers', json=self.body(), headers=stale)
            self.assertEqual(rejected.status_code, 403)
            self.assertEqual(rejected.json().get('code'), 'csrf_expired')
            self.assertEqual(list(main.DATA.glob('job-*.json')), [])
            prepare.assert_not_called()
            refreshed = self.client.get('/api/jobs')
            self.assertEqual(refreshed.headers.get('x-csrf-token'), main.TOKEN)
            self.assertEqual(refreshed.headers.get('cache-control'), 'no-store')
            saved = self.client.put('/api/hosts', json={'source': 'source.example.com', 'target': 'target.example.com'},
                                    headers={'x-csrf-token': refreshed.headers['x-csrf-token']})
            self.assertEqual(saved.status_code, 200)

    def test_cross_origin_cannot_use_refresh_header_to_write(self):
        response = self.client.get('/health', headers={'origin': 'https://other.example'})
        self.assertNotIn('access-control-allow-origin', response.headers)
        blocked = self.client.post('/api/transfers', json=self.body(),
            headers={'origin': 'https://other.example', 'x-csrf-token': main.TOKEN})
        self.assertEqual(blocked.status_code, 403)
        self.assertNotEqual(blocked.json().get('code'), 'csrf_expired')
        self.assertEqual(list(main.DATA.glob('job-*.json')), [])

    def test_background_monitor_finishes_and_releases_credentials(self):
        identifier = "e" * 24
        main.persist_job({"id": identifier, "stage": "running", "source_host": "source.example.com", "target_host": "target.example.com",
                          "source_username": "customer1", "target_username": "customer1"})
        mail = {"accounts": [{"email": "info@example.com", "folders": [{"mailbox": "INBOX", "messages": 7, "vsize": 100}]}], "messages": 7}
        async def run():
            main.begin_monitor(identifier, main.Connections.model_validate(self.body()))
            await main.MONITORS[identifier]
            await asyncio.sleep(0)
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}), patch.object(main.jobs, "mail_status", return_value=mail):
            asyncio.run(run())
        row = self.client.get('/api/jobs').json()[0]
        self.assertEqual(row['stage'], 'complete')
        self.assertEqual(row['mail_verification']['target']['messages'], 7)
        self.assertFalse(row['monitoring'])
        self.assertNotIn(identifier, main.ACTIVE)

    def test_background_monitor_does_not_mark_mismatched_mail_complete(self):
        identifier = "f" * 24
        main.persist_job({"id": identifier, "stage": "running", "source_host": "source.example.com", "target_host": "target.example.com",
                          "source_username": "customer1", "target_username": "customer1"})
        def mail(endpoint, identifier):
            count = 7 if endpoint.host.startswith('source') else 8
            return {"accounts": [{"email": "info@example.com", "folders": [{"mailbox": "INBOX", "messages": count, "vsize": 100}]}], "messages": count}
        async def run():
            main.begin_monitor(identifier, main.Connections.model_validate(self.body()))
            await main.MONITORS[identifier]
            await asyncio.sleep(0)
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}), patch.object(main.jobs, "mail_status", side_effect=mail):
            asyncio.run(run())
        row = self.client.get('/api/jobs').json()[0]
        self.assertEqual(row['stage'], 'verification_required')
        self.assertFalse(row['mail_verification']['matching'])
        self.assertFalse(row['monitoring'])

    def test_reconnect_finishes_a_completed_remote_job_without_restarting_it(self):
        identifier = "a" * 24
        main.persist_job({"id": identifier, "stage": "running", "source_host": "source.example.com", "target_host": "target.example.com",
                          "source_username": "customer1", "target_username": "customer1"})
        mail = {"accounts": [], "messages": 0}
        async def run():
            await main.reconnect(identifier, main.Connections.model_validate(self.body()))
            await main.MONITORS[identifier]
            await asyncio.sleep(0)
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}), patch.object(main.jobs, "mail_status", return_value=mail), patch.object(main.jobs, "launch") as launch:
            asyncio.run(run())
        launch.assert_not_called()
        row = self.client.get('/api/jobs').json()[0]
        self.assertEqual(row['stage'], 'complete')
        self.assertFalse(row['monitoring'])

    def record(self, stage="running", identifier="2" * 24, user="customer1"):
        body = main.Migration.model_validate(self.body(user))
        record = dict(main.new_record(body), id=identifier, stage=stage)
        main.persist_job(record)
        return identifier, body

    def test_delayed_status_preserves_verification_and_other_new_fields(self):
        identifier, body = self.record()
        async def run():
            entered, release = asyncio.Event(), asyncio.Event()
            async def status(endpoint, identifier):
                entered.set()
                await release.wait()
                return {"stage": "complete"}
            original = asyncio.to_thread
            status_calls = 0
            async def remote(func, *args):
                nonlocal status_calls
                if func is main.jobs.status:
                    status_calls += 1
                    if status_calls <= 2:
                        return await status(*args)
                return await original(func, *args)
            with patch.object(main.asyncio, "to_thread", side_effect=remote):
                pending = asyncio.create_task(main.migration_status(identifier, body))
                await entered.wait()
                await main.verify_mail(identifier, body)
                latest = main.load_job(identifier, body)
                latest.update(drive_folder_id="new-folder")
                main.persist_job(latest)
                release.set()
                await pending
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}), \
             patch.object(main.jobs, "mail_status", return_value={"accounts": []}):
            asyncio.run(run())
        latest = main.load_job(identifier, body)
        self.assertEqual(latest["stage"], "complete")
        self.assertTrue(latest["mail_verification"]["matching"])
        self.assertEqual(latest["drive_folder_id"], "new-folder")

    def test_verification_merges_status_saved_during_remote_check(self):
        identifier, body = self.record()
        def mail(endpoint, identifier):
            latest = main.load_job(identifier, body)
            latest["drive_backup_id"] = "backup-created-during-verification"
            main.persist_job(latest)
            return {"accounts": []}
        # One mail call writes so the mocked remote boundary remains deterministic.
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}), \
             patch.object(main.jobs, "mail_status", side_effect=lambda endpoint, key: mail(endpoint, key) if endpoint == body.source else {"accounts": []}):
            asyncio.run(main.verify_mail(identifier, body))
        self.assertEqual(main.load_job(identifier, body)["drive_backup_id"], "backup-created-during-verification")

    def test_status_preserves_failed_verification(self):
        identifier, body = self.record("verification_required")
        record = main.load_job(identifier, body)
        record.update(last_error="mail mismatch", mail_verification={"matching": False})
        main.persist_job(record)
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}):
            asyncio.run(main.migration_status(identifier, body))
        latest = main.load_job(identifier, body)
        self.assertEqual(latest["stage"], "verification_required")
        self.assertEqual(latest["last_error"], "mail mismatch")

    def test_technical_prepare_and_start_share_target_admission(self):
        identifier, body = self.record("prepared")
        self.record("running", "3" * 24)
        with patch.object(main.jobs, "prepare") as prepare, patch.object(main.jobs, "launch") as launch:
            for path in ("/api/jobs/prepare", "/api/jobs/" + identifier + "/start"):
                response = self.client.post(path, json=self.body(), headers=self.headers)
                self.assertEqual(response.status_code, 409, response.text)
        prepare.assert_not_called()
        launch.assert_not_called()

    def test_invalid_history_blocks_all_admission_paths(self):
        identifier, body = self.record("prepared")
        for content in ("{broken", "[]", '{"id": "bad"}', json.dumps(dict(main.new_record(body), stage=[]))):
            with self.subTest(content=content):
                (main.DATA / ("job-" + "4" * 24 + ".json")).write_text(content)
                with patch.object(main.jobs, "prepare") as prepare, patch.object(main.jobs, "launch") as launch:
                    for path in ("/api/transfers", "/api/jobs/prepare", "/api/jobs/" + identifier + "/start"):
                        response = self.client.post(path, json=self.body(), headers=self.headers)
                        self.assertEqual(response.status_code, 409, response.text)
                    self.assertEqual(self.client.get("/api/jobs").status_code, 409)
                prepare.assert_not_called()
                launch.assert_not_called()

    def test_unreadable_history_blocks_admission(self):
        identifier, body = self.record("prepared")
        original = Path.read_text
        def unreadable(path, *args, **kwargs):
            if path.name.startswith("job-"):
                raise PermissionError("unreadable")
            return original(path, *args, **kwargs)
        with patch.object(Path, "read_text", unreadable), patch.object(main.jobs, "prepare") as prepare:
            response = self.client.post("/api/jobs/prepare", json=self.body(), headers=self.headers)
        self.assertEqual(response.status_code, 409)
        prepare.assert_not_called()

    def test_reconnect_recovers_only_missing_prepared_side_once(self):
        identifier, body = self.record("start_interrupted")
        states = {"source": {"stage": "prepared", "worker_running": False},
                  "target": {"stage": "waiting_for_source", "worker_running": True}}
        def status(endpoint, identifier):
            return states["source" if endpoint == body.source else "target"].copy()
        def launch(endpoint, identifier, action):
            self.assertEqual(action, "send")
            states["source"] = {"stage": "hashing", "worker_running": True}
        async def run():
            with patch.object(main, "begin_monitor"):
                await asyncio.gather(main.reconnect(identifier, body), main.reconnect(identifier, body))
        with patch.object(main.jobs, "status", side_effect=status), patch.object(main.jobs, "launch", side_effect=launch) as remote:
            asyncio.run(run())
        self.assertEqual(remote.call_count, 1)
        self.assertEqual(main.load_job(identifier, body)["stage"], "running")

    def test_recovery_starts_receiver_before_sender_and_stops_if_receiver_rejected(self):
        for rejected in (False, True):
            with self.subTest(rejected=rejected):
                identifier, body = self.record("start_interrupted")
                order = []
                def launch(endpoint, identifier, action):
                    order.append(action)
                    if rejected:
                        raise RuntimeError("TARGET_ACCOUNT_BUSY")
                with patch.object(main.jobs, "status", return_value={"stage": "prepared", "worker_running": False}), \
                     patch.object(main.jobs, "launch", side_effect=launch), patch.object(main, "begin_monitor"):
                    if rejected:
                        with self.assertRaises(main.HTTPException):
                            asyncio.run(main.reconnect(identifier, body))
                    else:
                        asyncio.run(main.reconnect(identifier, body))
                self.assertEqual(order, ["receive"] if rejected else ["receive", "send"])

    def test_reconnect_never_restarts_other_stages_or_dead_nonprepared_worker(self):
        for stage, remote_stage in (("running", "prepared"), ("blocked", "blocked"), ("complete", "complete"),
                                    ("start_interrupted", "hashing"), ("start_interrupted", "archive_ready")):
            with self.subTest(stage=stage):
                identifier, body = self.record(stage)
                def status(endpoint, identifier):
                    return {"stage": remote_stage if endpoint == body.source else "waiting_for_source", "worker_running": False}
                with patch.object(main.jobs, "status", side_effect=status), patch.object(main.jobs, "launch") as launch, \
                     patch.object(main, "begin_monitor"), patch.object(main.jobs, "stop", return_value={"stage": "stop_requested"}):
                    try:
                        asyncio.run(main.reconnect(identifier, body))
                    except main.HTTPException:
                        pass
                launch.assert_not_called()

    def test_blocked_monitor_stops_waiting_peer_and_reconnect_can_retry_stop(self):
        for fails in (False, True):
            with self.subTest(fails=fails):
                identifier, body = self.record()
                def status(endpoint, identifier):
                    return ({"stage": "blocked", "error": "UPLOAD_FAILED", "worker_running": False} if endpoint == body.source
                            else {"stage": "waiting_for_source", "worker_running": True})
                async def run():
                    main.begin_monitor(identifier, body)
                    await main.MONITORS[identifier]
                    await asyncio.sleep(0)
                    if fails:
                        self.assertIn("Durdur", main.load_job(identifier, body)["last_error"])
                        await main.reconnect(identifier, body)
                        self.assertIn(identifier, main.ACTIVE)
                with patch.object(main.jobs, "status", side_effect=status), \
                     patch.object(main.jobs, "stop", side_effect=RuntimeError("DISCONNECTED") if fails else None,
                                  return_value={"stage": "stop_requested"}) as stop:
                    asyncio.run(run())
                self.assertEqual(stop.call_count, 2 if fails else 1)
                self.assertTrue(all(call.args[0] == body.target for call in stop.call_args_list))
                self.assertEqual(main.load_job(identifier, body)["stage"], "blocked")
                main.ACTIVE.clear()

    def test_reconnect_observes_blocked_interrupted_start_and_stops_peer(self):
        identifier, body = self.record("start_interrupted")
        with patch.object(main.jobs, "status", return_value={"stage": "blocked", "error": "TARGET_ACCOUNT_BUSY"}), \
             patch.object(main.jobs, "launch") as launch, \
             patch.object(main.jobs, "stop", return_value={"stage": "stop_requested"}) as stop:
            value = asyncio.run(main.reconnect(identifier, body))
        self.assertEqual(value["target"]["stage"], "blocked")
        self.assertEqual(main.load_job(identifier, body)["stage"], "blocked")
        stop.assert_not_called()
        launch.assert_not_called()

    def test_publication_conflict_cleanup_preserves_finished_workers_for_publish(self):
        for source_stage, running in (("uploaded", False), ("complete", False), ("hashing", True), ("hashing", False)):
            with self.subTest(source_stage=source_stage, running=running):
                identifier, body = self.record()
                stopped = []
                def status(endpoint, identifier):
                    return ({"stage": source_stage, "worker_running": running} if endpoint == body.source
                            else {"stage": "publication_blocked", "worker_running": False})
                def stop(endpoint, identifier):
                    stopped.append(endpoint.host)
                    return {"stage": "stop_requested"}
                def publish(endpoint, identifier):
                    self.assertNotIn(body.target.host, stopped)
                    return {"pid": 123}
                with patch.object(main.jobs, "status", side_effect=status), \
                     patch.object(main.jobs, "stop", side_effect=stop), patch.object(main.jobs, "publish", side_effect=publish):
                    asyncio.run(main.reconnect(identifier, body))
                    result = asyncio.run(main.publish_migration(identifier, body))
                self.assertEqual(stopped, [body.source.host] if running else [])
                self.assertEqual(result, {"pid": 123})

    def test_recovery_accepts_completed_sender_without_relaunch(self):
        identifier, body = self.record("start_interrupted")
        def status(endpoint, identifier):
            return ({"stage": "uploaded", "worker_running": False} if endpoint == body.source
                    else {"stage": "waiting_for_source", "worker_running": True})
        with patch.object(main.jobs, "status", side_effect=status), patch.object(main.jobs, "launch") as launch, \
             patch.object(main, "begin_monitor"):
            asyncio.run(main.reconnect(identifier, body))
        launch.assert_not_called()
        self.assertEqual(main.load_job(identifier, body)["stage"], "running")

    def test_invalid_active_drive_settings_are_cleared_before_restoring_older_candidate(self):
        identifier, body = self.record("complete")
        old = {"token": {"refresh_token": "expired"}, "folder": {"id": "trashed"}}
        restored = {"token": {"refresh_token": "valid"}, "folder": {"id": "good"}}
        async def validate(candidate):
            if candidate["folder"]["id"] == "trashed":
                raise main.HTTPException(409, "trashed")
            self.assertEqual(main.google_connection, {})
            return restored
        with patch.dict(main.google_connection, old, clear=True), \
             patch.object(main.jobs, "restore_drive", return_value=restored), \
             patch.object(main, "validate_drive", side_effect=validate):
            result = asyncio.run(main.ensure_drive(body))
            self.assertEqual(result, restored)
            self.assertEqual(main.google_connection, restored)

    def test_all_rejected_drive_candidates_leave_no_global_connection(self):
        identifier, body = self.record("complete")
        with patch.dict(main.google_connection, {}, clear=True), \
             patch.object(main.jobs, "restore_drive", return_value={"token": {}, "folder": {"id": "bad"}}), \
             patch.object(main, "validate_drive", side_effect=main.HTTPException(409, "moved folder")):
            with self.assertRaises(main.HTTPException):
                asyncio.run(main.ensure_drive(body))
            self.assertEqual(main.google_connection, {})

    def test_drive_can_recover_from_matching_target_when_source_is_unavailable(self):
        identifier, body = self.record('complete')
        restored = {'token': {'refresh_token': 'valid'}, 'folder': {'id': 'good'}}
        def restore(endpoint, key):
            if endpoint == body.source:
                raise ConnectionError('source offline')
            self.assertEqual(endpoint, body.target)
            self.assertEqual(key, identifier)
            return restored
        with patch.dict(main.google_connection, {}, clear=True), \
             patch.object(main.jobs, 'restore_drive', side_effect=restore), \
             patch.object(main, 'validate_drive', new=AsyncMock(return_value=restored)):
            self.assertEqual(asyncio.run(main.ensure_drive(body)), restored)

    def test_drive_restore_does_not_try_other_target_account(self):
        identifier, body = self.record('complete')
        wrong = body.model_copy(update={'target': body.target.model_copy(update={'username': 'other'})})
        with patch.dict(main.google_connection, {}, clear=True), \
             patch.object(main.jobs, 'restore_drive', side_effect=ConnectionError('source offline')) as restore:
            with self.assertRaises(main.HTTPException):
                asyncio.run(main.ensure_drive(wrong))
        self.assertTrue(restore.call_args_list)
        self.assertTrue(all(call.args[0] == body.source for call in restore.call_args_list))

    def test_rejected_restored_drive_candidate_is_not_installed(self):
        self.record("complete", "5" * 24)
        self.record("complete", "6" * 24)
        body = main.Connections.model_validate(self.body())
        candidate = lambda folder: {"client_id": "client", "client_secret": "secret", "token": {"refresh_token": "refresh"}, "folder": {"id": folder}}
        installed = []
        async def validate(value):
            installed.append(dict(main.google_connection))
            if value["folder"]["id"] == "bad":
                raise main.HTTPException(409, "invalid folder")
            return dict(value, token_at=123)
        with patch.dict(main.google_connection, {}, clear=True), \
             patch.object(main.jobs, "restore_drive", side_effect=[candidate("bad"), candidate("good")]), \
             patch.object(main, "validate_drive", side_effect=validate, create=True):
            result = asyncio.run(main.ensure_drive(body))
            self.assertEqual(result["folder"]["id"], "good")
            self.assertEqual(main.google_connection["folder"]["id"], "good")
        self.assertEqual(installed, [{}, {}])

    def check_mail_format(self, existing_message):
        home = main.DATA / 'account'
        mail = home / 'mail'
        mail.mkdir(parents=True)
        marker = mail / 'mailbox_format.cpanel'
        marker.write_bytes(b'maildir')
        identifier = '1' * 24
        job = home / '.cpanel-migration' / identifier
        staging = job / 'staging/mail'
        staging.mkdir(parents=True)
        (staging / 'mailbox_format.cpanel').write_bytes(b'mdbox')
        manifest = {'job': identifier, 'folders': ['mail'], 'entries': [{'path': 'mail/mailbox_format.cpanel', 'mode': 0o640, 'sha256': hashlib.sha256(b'mdbox').hexdigest()}]}
        (job / 'manifest.json').write_text(json.dumps(manifest))
        (job / 'status.json').write_text(json.dumps({'stage': 'staged_verified'}))
        if existing_message:
            (mail / 'new').mkdir()
            (mail / 'new/message').write_bytes(b'keep this message')
        with patch.multiple(drive_worker, HOME=home, JOB=job), patch.object(drive_worker, 'cpanel_api', return_value=[]), patch.object(drive_worker, 'require_capacity'):
            if existing_message:
                with self.assertRaisesRegex(RuntimeError, 'TARGET_MAIL_DATA_ALREADY_EXISTS'):
                    drive_worker.approve_mail_format({'expected_target_sha256': hashlib.sha256(b'maildir').hexdigest()})
                self.assertEqual(marker.read_bytes(), b'maildir')
                self.assertEqual((mail / 'new/message').read_bytes(), b'keep this message')
                self.assertFalse((job / 'original-mailbox_format.cpanel').exists())
            else:
                drive_worker.approve_mail_format({'expected_target_sha256': hashlib.sha256(b'maildir').hexdigest()})
                self.assertEqual(marker.read_bytes(), b'mdbox')
                self.assertEqual((job / 'original-mailbox_format.cpanel').read_bytes(), b'maildir')

    def test_empty_target_mail_format_is_backed_up_before_alignment(self):
        self.check_mail_format(False)

    def test_target_message_blocks_format_change_without_touching_data(self):
        self.check_mail_format(True)


if __name__ == "__main__":
    unittest.main()
