import json
import asyncio
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from app import main
from app import drive_control
from app import drive_worker


class TransferHistoryTests(unittest.TestCase):
    def setUp(self):
        main.PROBE_LOCK = asyncio.Lock()
        main.ACTIVE.clear()
        main.MONITORS.clear()
        main.RESUME_CONNECTIONS.clear()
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

    def test_stop_waits_until_both_workers_are_idle(self):
        identifier, body = self.record("running")
        source = {"stage": "blocked", "error": "STOP_REQUESTED", "worker_running": False}
        target = {"stage": "waiting_for_source", "worker_running": True}

        def status(endpoint, _identifier):
            return source if endpoint == body.source else target

        with patch.object(main.jobs, "status", side_effect=status):
            asyncio.run(main.migration_status(identifier, body))
            self.assertEqual(main.load_job(identifier, body)["stage"], "running")
            target.update(source)
            asyncio.run(main.migration_status(identifier, body))
            self.assertEqual(main.load_job(identifier, body)["stage"], "stopped")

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

    def test_panel_routes_select_separate_views_and_issue_style_nonces(self):
        panel = self.client.get('/')
        settings = self.client.get('/settings')
        self.assertIn('data-page="index"', panel.text)
        self.assertIn('data-page="settings"', settings.text)
        nonces = []
        for response in (panel, settings):
            nonce_tag = '<meta property="csp-nonce" nonce="'
            nonce = response.text.split(nonce_tag, 1)[1].split('"', 1)[0]
            policy = response.headers["Content-Security-Policy"]
            self.assertIn('/static/sdk/panel.js', response.text)
            self.assertIn(f"style-src 'self' 'nonce-{nonce}'", policy)
            self.assertIn("script-src 'self';", policy)
            self.assertNotIn("'unsafe-inline'", policy)
            self.assertNotEqual(nonce, main.TOKEN)
            nonces.append(nonce)
        self.assertNotEqual(*nonces)

    def test_preview_address_redirects_to_panel_but_cannot_write(self):
        local = TestClient(main.app, base_url="http://127.0.0.1:8091")
        response = local.get("/", follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        self.assertEqual(response.headers["location"], "http://127.0.0.1:8090/")
        self.assertEqual(local.post("/api/transfers", json=self.body(), headers=self.headers).status_code, 403)

    def test_delete_only_removes_history_after_drive_succeeds(self):
        identifier, _ = self.record("complete")
        path = main.job_path(identifier)
        manifest = path.with_suffix(".files")
        manifest.write_text("[]")
        url = "/api/jobs/" + identifier
        with patch.object(main, "trash_transfer_backup", new=AsyncMock(side_effect=main.HTTPException(502, "Drive unavailable"))) as trash:
            self.assertEqual(self.client.request("DELETE", url, json={"confirmed": False}, headers=self.headers).status_code, 400)
            trash.assert_not_called()
            self.assertEqual(self.client.request("DELETE", url, json={"confirmed": True}, headers=self.headers).status_code, 502)
        self.assertTrue(path.exists())
        self.assertTrue(manifest.exists())
        with patch.object(main, "trash_transfer_backup", new=AsyncMock()):
            self.assertEqual(self.client.request("DELETE", url, json={"confirmed": True}, headers=self.headers).status_code, 200)
        self.assertFalse(path.exists())
        self.assertFalse(manifest.exists())

    def test_drive_trash_verifies_job_folder_before_patching(self):
        identifier, _ = self.record("complete")
        record = {"id": identifier, "stage": "complete", "drive_folder_id": "parent",
                  "drive_backup_id": "child", "backup_name": "backup_" + identifier}
        response = main.httpx.Response(200, request=main.httpx.Request("GET", "https://www.googleapis.com"),
            json={"id": "child", "name": record["backup_name"], "parents": ["parent"],
                  "mimeType": "application/vnd.google-apps.folder", "trashed": False})
        trashed = main.httpx.Response(200, request=main.httpx.Request("PATCH", "https://www.googleapis.com"), json={"trashed": True})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.return_value = response
        client.patch.return_value = trashed
        drive = {"folder": {"id": "parent"}, "token": {"access_token": "fake"}}
        with patch.object(main, "validate_drive", new=AsyncMock(return_value=drive)), \
             patch.object(main.httpx, "AsyncClient", return_value=client):
            asyncio.run(main.trash_transfer_backup(record))
            client.patch.assert_awaited_once_with("https://www.googleapis.com/drive/v3/files/child",
                                                  params={"fields": "trashed"}, json={"trashed": True})
            client.patch.reset_mock()
            with self.assertRaises(main.HTTPException):
                asyncio.run(main.trash_transfer_backup(dict(record, backup_name="different_" + identifier)))
            client.patch.assert_not_called()

    def test_active_transfer_cannot_be_deleted(self):
        identifier, _ = self.record("running")
        with patch.object(main, "trash_transfer_backup", new=AsyncMock()) as trash:
            response = self.client.request("DELETE", "/api/jobs/" + identifier, json={"confirmed": True}, headers=self.headers)
            self.assertEqual(response.status_code, 409)
            trash.assert_not_called()

    def test_source_outage_does_not_discard_target_progress(self):
        identifier, body = self.record()
        status = {"stage": "publishing", "entries_done": 370, "total_entries": 500, "worker_running": True}

        def query(endpoint, _):
            if endpoint == body.source:
                raise OSError("disconnected")
            return status

        with patch.object(main.jobs, "status", side_effect=query):
            with self.assertRaises(main.HTTPException):
                asyncio.run(main.migration_status(identifier, body))
        record = main.load_job(identifier, body)
        self.assertEqual(record["stage"], "running")
        self.assertEqual(record["last_status"]["target"]["entries_done"], 370)
        self.assertIn("checked_at", record["last_status"]["target"])
        self.assertNotIn("last_checked_at", record)

    def test_delete_rechecks_a_blocked_job_using_matching_cached_connection(self):
        identifier, body = self.record("blocked")
        record = main.load_job(identifier, body)
        record["last_status"] = {"target": {"stage": "waiting_for_source", "worker_running": True}}
        main.persist_job(record)
        url = f"/api/jobs/{identifier}"
        with patch.object(main, "trash_transfer_backup", new=AsyncMock()) as trash:
            self.assertEqual(self.client.request("DELETE", url, json={"confirmed": True}, headers=self.headers).status_code, 409)
            trash.assert_not_called()
            main.RESUME_CONNECTIONS["another-job"] = (body,)
            for running, expected in ((True, 409), (False, 200)):
                with patch.object(main.jobs, "status", return_value={"stage": "blocked", "worker_running": running}):
                    self.assertEqual(self.client.request("DELETE", url, json={"confirmed": True}, headers=self.headers).status_code, expected)
            trash.assert_awaited_once()
        self.assertFalse(main.job_path(identifier).exists())

    def test_blocked_job_without_a_drive_backup_allows_verified_empty_search(self):
        identifier, _ = self.record("blocked")
        record = {"id": identifier, "stage": "blocked", "drive_folder_id": "parent", "backup_name": "backup_" + identifier}
        found = main.httpx.Response(200, request=main.httpx.Request("GET", "https://www.googleapis.com"), json={"files": []})
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.get.return_value = found
        drive = {"folder": {"id": "parent"}, "token": {"access_token": "fake"}}
        with patch.object(main, "validate_drive", new=AsyncMock(return_value=drive)), \
             patch.object(main.httpx, "AsyncClient", return_value=client):
            asyncio.run(main.trash_transfer_backup(record))
        client.patch.assert_not_called()

    def test_publication_accepts_only_a_byte_exact_source_prefix_in_growing_error_log(self):
        path = main.DATA / "error_log"
        original = b"source log\n"
        path.write_bytes(original + b"target log\n")
        path.chmod(0o640)
        entry = {"path": "public_html/error_log", "type": "file", "mode": 0o640,
                 "size": len(original), "sha256": hashlib.sha256(original).hexdigest()}
        self.assertTrue(drive_worker.published_log_matches(path, entry))
        self.assertFalse(drive_worker.published_log_matches(path, dict(entry, path="public_html/index.php")))
        path.write_bytes(b"rewritten source log\n")
        self.assertFalse(drive_worker.published_log_matches(path, entry))

    def test_partial_recovery_keeps_untracked_subtrees_private(self):
        home = main.DATA / "account"
        for directory in ("known", "other"):
            path = home / "public_html" / directory
            path.mkdir(mode=0o700, parents=True)
            path.chmod(0o700)
        extra = home / "public_html" / "other" / "local-only.txt"
        extra.write_text("local data")
        manifest = {"folders": ["public_html"], "entries": [
            {"path": "public_html/" + directory, "type": "directory", "mode": 0o755}
            for directory in ("known", "other")
        ]}
        with patch.object(drive_worker, "HOME", home):
            recovered = drive_worker.private_recovery_directories(manifest)
        self.assertEqual(list(recovered), ["public_html/known"])
        self.assertEqual(extra.read_text(), "local data")

    def test_resume_uses_staged_backup_only_for_mail_format_conflict(self):
        identifier, body = self.record("blocked")
        record = main.load_job(identifier, body)
        target = {"stage": "publication_blocked", "conflict_count": 1}
        url = "/api/jobs/" + identifier + "/resume-publication"
        with patch.object(main.jobs, "publish") as publish, patch.object(main, "begin_monitor") as monitor:
            for stage, expected in (("waiting_for_source", 409), ("publication_blocked", 200)):
                record["last_status"] = {"target": dict(target, stage=stage, conflicts=["mail/mailbox_format.cpanel"])}
                main.persist_job(record)
                connections = main.Connections.model_validate(self.body())
                main.RESUME_CONNECTIONS[identifier] = (connections,)
                response = self.client.post(url, headers=self.headers)
                self.assertEqual(response.status_code, expected, response.text)
                if expected == 409:
                    publish.assert_not_called()
            publish.assert_called_once_with(body.target, identifier, align_mail=True)
            monitor.assert_called_once()
            self.assertNotIn(identifier, main.RESUME_CONNECTIONS)
        self.assertEqual(main.load_job(identifier, body)["stage"], "running")

    def test_saved_inventory_can_be_paged_without_server_credentials(self):
        identifier, body = self.record("complete")
        entries = [{"path": f"public_html/{i}", "type": "file", "size": i} for i in range(105)]
        with patch.object(main.jobs, "file_list", return_value={"entries": entries}) as remote:
            main.cache_inventory(identifier, body, target_first=True)
            remote.assert_called_once_with(body.target, identifier, inventory=True)
            remote.reset_mock()
            response = self.client.get(f"/api/jobs/{identifier}/files?offset=100")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"entries": entries[100:], "total": 105, "offset": 100})
            remote.assert_not_called()

    def test_retry_reuses_job_id_and_connection(self):
        identifier, body = self.record("blocked")
        main.RESUME_CONNECTIONS[identifier] = (body,)
        source = {"stage": "blocked", "error": "SOURCE_CHANGED_DURING_ARCHIVE", "worker_running": False}
        target = {"stage": "blocked", "error": "STOP_REQUESTED", "worker_running": False}
        with patch.object(main.jobs, "status", side_effect=lambda endpoint, _: source if endpoint == body.source else target), \
             patch.object(main.jobs, "reset_archive_retry") as reset, \
             patch.object(main.jobs, "launch"), patch.object(main, "begin_monitor"):
            response = self.client.post(f"/api/jobs/{identifier}/retry", headers=self.headers)
            self.assertEqual(self.client.post(f"/api/jobs/{identifier}/retry", headers=self.headers).status_code, 409)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["id"], identifier)
        self.assertEqual([row["id"] for row in main.saved_jobs()], [identifier])
        self.assertEqual(reset.call_count, 2)

    def test_retry_reuses_record_after_source_permission_failure_before_archive(self):
        identifier, body = self.record("blocked")
        main.RESUME_CONNECTIONS[identifier] = (body,)
        source = {"stage": "blocked", "error": "PermissionError", "worker_running": False}
        target = {"stage": "blocked", "error": "STOP_REQUESTED", "worker_running": False}
        with patch.object(main.jobs, "status", side_effect=lambda endpoint, _: source if endpoint == body.source else target), \
             patch.object(main.jobs, "reset_archive_retry") as reset, \
             patch.object(main.jobs, "launch") as launch, patch.object(main, "begin_monitor"):
            url = f"/api/jobs/{identifier}/retry"
            self.assertEqual(self.client.post(url, headers=self.headers).status_code, 409)
            reset.assert_not_called()
            launch.assert_not_called()
            source["source_archive_unwritten"] = True
            response = self.client.post(url, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["id"], identifier)
            self.assertEqual(reset.call_count, 2)
            self.assertEqual(launch.call_count, 2)

    def test_saved_connection_survives_memory_clear_and_is_removed_on_delete(self):
        identifier, body = self.record("failed")
        encrypted = main.job_path(identifier).with_suffix(".connection")
        with tempfile.TemporaryDirectory() as keys, patch.dict(os.environ, {"CREDENTIAL_KEY_DIR": keys}):
            main.save_connection(identifier, body)
            main.RESUME_CONNECTIONS.clear()
            self.assertEqual(main.job_connection(identifier).source.password.get_secret_value(), "source-secret")
            self.assertNotIn(b"source-secret", encrypted.read_bytes())
            self.assertNotIn("source-secret", self.client.get("/api/jobs").text)
            self.assertTrue(self.client.get("/api/jobs").json()[0]["resume_ready"])
            self.assertEqual(encrypted.stat().st_mode & 0o777, 0o600)
            self.assertEqual((Path(keys) / "connection.key").stat().st_mode & 0o777, 0o600)
            with patch.object(main, "ensure_drive", return_value={"folder": {"id": "configured-folder"}}), \
                 patch.object(main.jobs, "prepare", side_effect=lambda *args, **kw: dict(args[2], stage="prepared")), \
                 patch.object(main.jobs, "launch"), patch.object(main, "begin_monitor"):
                self.assertEqual(self.client.post(f"/api/jobs/{identifier}/retry", headers=self.headers).status_code, 200)
            record = main.load_job(identifier, body)
            record["stage"] = "failed"
            main.persist_job(record)
            with patch.object(main, "trash_transfer_backup", new=AsyncMock()):
                self.assertEqual(self.client.request("DELETE", f"/api/jobs/{identifier}", json={"confirmed": True}, headers=self.headers).status_code, 200)
            self.assertFalse(encrypted.exists())

    def test_retry_rejects_a_target_that_has_started_publication(self):
        identifier, body = self.record("blocked")
        main.RESUME_CONNECTIONS[identifier] = (body,)
        with patch.object(main.jobs, "status", return_value={"stage": "publishing", "worker_running": False}), \
             patch.object(main.jobs, "reset_archive_retry") as reset, patch.object(main.jobs, "launch") as launch:
            response = self.client.post(f"/api/jobs/{identifier}/retry", headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(main.load_job(identifier, body)["stage"], "blocked")
        reset.assert_not_called()
        launch.assert_not_called()

    def test_retry_after_target_manifest_error_uses_only_uploaded_archive(self):
        identifier, body = self.record("blocked")
        main.RESUME_CONNECTIONS[identifier] = (body,)
        source = {"stage": "prepared", "worker_running": False}
        target = {"stage": "blocked", "error": "INVALID_ARCHIVE_MANIFEST", "worker_running": False}
        with patch.object(main.jobs, "status", side_effect=lambda endpoint, _: source if endpoint == body.source else target), \
             patch.object(main.jobs, "reset_archive_retry") as reset, \
             patch.object(main.jobs, "launch") as launch, patch.object(main, "begin_monitor"):
            url = f"/api/jobs/{identifier}/retry"
            self.assertEqual(self.client.post(url, headers=self.headers).status_code, 409)
            reset.assert_not_called()
            launch.assert_not_called()
            source["stage"] = "uploaded"
            response = self.client.post(url, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["id"], identifier)
            launch.assert_called_once_with(body.target, identifier, "receive")

    def test_retry_after_failed_setup_preserves_backup_identity(self):
        identifier, body = self.record("failed")
        record = main.load_job(identifier, body)
        google = {"folder": {"id": "configured-folder"}}
        url = f"/api/jobs/{identifier}/retry"
        self.assertEqual(self.client.post(url, headers=self.headers).status_code, 409)
        with patch.object(main, "ensure_drive", return_value=google), \
             patch.object(main.jobs, "prepare", side_effect=lambda *_, **kw: dict(record, stage="prepared")) as prepare, \
             patch.object(main.jobs, "launch"), patch.object(main, "begin_monitor"):
            response = self.client.post(url, json=self.body(), headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["id"] for row in main.saved_jobs()], [identifier])
        self.assertEqual(prepare.call_args.args[2]["backup_name"], record["backup_name"])
        self.assertTrue(prepare.call_args.kwargs["retry"])

    def test_website_only_retry_uses_same_record_and_skips_mail_verification(self):
        identifier, body = self.record("failed")
        main.RESUME_CONNECTIONS[identifier] = (body,)
        with patch.object(main, "ensure_drive", return_value={"folder": {"id": "configured-folder"}}), \
             patch.object(main.jobs, "prepare", side_effect=lambda *args, **kw: dict(args[2], stage="prepared")) as prepare, \
             patch.object(main.jobs, "launch"), patch.object(main, "begin_monitor"):
            response = self.client.post(f"/api/jobs/{identifier}/retry?website_only=true", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(prepare.call_args.args[0].folders, ["public_html"])
        self.assertEqual([row["id"] for row in main.saved_jobs()], [identifier])

        async def finish():
            main.begin_monitor(identifier, body)
            await main.MONITORS[identifier]

        with patch.object(main.jobs, "status", return_value={"stage": "complete"}), \
             patch.object(main, "cache_inventory"), patch.object(main, "verify_mail") as verify:
            asyncio.run(finish())
            verify.assert_not_called()
        self.assertEqual(main.load_job(identifier, body)["stage"], "complete")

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

    def test_mdbox_verification_waits_for_all_folders_after_activation(self):
        identifier, body = self.record("files_complete")

        def mail(count):
            return {"accounts": [{"email": "info@example.com", "folders": [
                {"mailbox": "INBOX", "messages": count, "vsize": count * 100},
            ]}], "messages": count}

        target_reads = iter(map(mail, (0, 0, 3, 7)))
        with patch.object(main.jobs, "status", return_value={"stage": "complete", "mdbox_storage_files_verified": 1}), \
             patch.object(main.jobs, "mail_status", side_effect=lambda endpoint, _: mail(7) if endpoint == body.source else next(target_reads)), \
             patch.object(main.jobs, "enable_mdbox_mailboxes") as activate, \
             patch.object(main.asyncio, "sleep") as sleep:
            result = asyncio.run(main.verify_mail(identifier, body))

        activate.assert_called_once_with(body.target, identifier)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [2, 5])
        self.assertTrue(result["matching"])
        self.assertEqual(main.load_job(identifier, body)["stage"], "complete")

    def test_mail_verification_rechecks_a_nonempty_folder_with_zero_bytes(self):
        identifier, body = self.record("files_complete")

        def mail(spam_count):
            return {"accounts": [{"email": "info@example.com", "folders": [
                {"mailbox": "INBOX", "messages": 101, "vsize": 2055819},
                {"mailbox": "INBOX.spam", "messages": spam_count, "vsize": 0},
            ]}], "messages": 101 + spam_count}

        target_reads = iter((mail(16), mail(0)))
        with patch.object(main.jobs, "status", return_value={"stage": "complete"}), \
             patch.object(main.jobs, "mail_status", side_effect=lambda endpoint, _: mail(0) if endpoint == body.source else next(target_reads)), \
             patch.object(main.asyncio, "sleep") as sleep:
            result = asyncio.run(main.verify_mail(identifier, body))
        sleep.assert_awaited_once_with(5)
        self.assertTrue(result["matching"])
        self.assertEqual(result["target"]["messages"], 101)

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
             patch.object(main.jobs, "mail_status", side_effect=lambda endpoint, key: mail(endpoint, key) if endpoint == body.source else {"accounts": []}), \
             patch.object(main.jobs, "clean_target_copies", return_value={"cleaned": True}) as cleanup:
            asyncio.run(main.verify_mail(identifier, body))
        self.assertEqual(main.load_job(identifier, body)["drive_backup_id"], "backup-created-during-verification")
        self.assertTrue(main.load_job(identifier, body)["target_cleanup"]["cleaned"])
        cleanup.assert_called_once_with(body.target, identifier, "backup-created-during-verification",
                                        main.load_job(identifier, body).get("backup_name"))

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

    def test_drive_recovery_survives_restart_for_new_hosting_accounts(self):
        identifier, previous = self.record("complete")
        new_accounts = main.Connections.model_validate(self.body("other"))
        restored = {"client_id": "client", "client_secret": "synthetic-client-secret",
                    "token": {"refresh_token": "synthetic-refresh-token", "access_token": "temporary"},
                    "folder": {"id": "good"}, "token_at": 123}

        async def validate(candidate):
            return {**candidate, "token": {**candidate["token"], "access_token": "renewed"}, "token_at": 456}

        with patch.dict(os.environ, {"CREDENTIAL_KEY_DIR": self.directory.name}), \
             patch.object(drive_control, "FOLDER_FILE", main.DATA / "drive-folder.json"), \
             patch.dict(main.google_connection, {}, clear=True), \
             patch.object(main.jobs, "restore_drive", return_value=restored) as recover, \
             patch.object(main, "validate_drive", side_effect=validate), \
             patch.object(drive_control, "validate_drive", side_effect=validate):
            asyncio.run(main.ensure_drive(previous))
            recover.assert_called_once_with(previous.target, identifier)
            main.google_connection.clear()
            recover.reset_mock()
            result = asyncio.run(main.ensure_drive(new_accounts))
            self.assertEqual(result["folder"], {"id": "good"})
            self.assertEqual(result["token"]["access_token"], "renewed")
            recover.assert_not_called()
            encrypted = (main.DATA / "drive.connection").read_bytes()
            self.assertNotIn(b"synthetic-client-secret", encrypted)
            self.assertNotIn(b"synthetic-refresh-token", encrypted)
            main.google_connection.clear()
            status = self.client.get("/api/drive/status").json()
            self.assertEqual(status, {"connected": True, "scope": "drive.file", "folder": {"id": "good"}})

            main.google_connection.clear()
            encrypted = (main.DATA / "drive.connection").read_bytes()
            with patch.object(drive_control, "validate_drive", side_effect=main.HTTPException(409, "revoked")):
                status = self.client.get("/api/drive/status").json()
                self.assertFalse(status["connected"])
                self.assertEqual(main.google_connection, {})
                self.assertEqual((main.DATA / "drive.connection").read_bytes(), encrypted)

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

    def check_mail_format(self, existing_message, quota=b'0S,0C\n0 0\n', capacity_error=None):
        home = main.DATA / 'account'
        mail = home / 'mail'
        mail.mkdir(parents=True)
        (home / 'etc').mkdir()
        marker = mail / 'mailbox_format.cpanel'
        marker.write_bytes(b'maildir')
        quota_file = mail / 'maildirsize'
        quota_file.write_bytes(quota)
        identifier = '1' * 24
        job = home / '.cpanel-migration' / identifier
        staging = job / 'staging/mail'
        staging.mkdir(parents=True)
        (staging / 'mailbox_format.cpanel').write_bytes(b'mdbox')
        manifest = {'job': identifier, 'folders': ['etc', 'mail'], 'entries': [
            {'path': 'mail/mailbox_format.cpanel', 'type': 'file', 'size': len(b'mdbox'),
             'mode': 0o640, 'sha256': hashlib.sha256(b'mdbox').hexdigest()}]}
        (job / 'manifest.json').write_text(json.dumps(manifest))
        (job / 'status.json').write_text(json.dumps({'stage': 'staged_verified'}))
        if existing_message:
            (mail / 'new').mkdir()
            (mail / 'new/message').write_bytes(b'keep this message')
        with patch.multiple(drive_worker, HOME=home, JOB=job), patch.object(drive_worker, 'cpanel_api', return_value=[]), patch.object(drive_worker, 'require_capacity', side_effect=capacity_error):
            if existing_message or quota != b'0S,0C\n0 0\n' or capacity_error:
                with self.assertRaisesRegex(RuntimeError, str(capacity_error or 'TARGET_MAIL_DATA_ALREADY_EXISTS')):
                    drive_worker.publish()
                self.assertEqual(marker.read_bytes(), b'maildir')
                if existing_message:
                    self.assertEqual((mail / 'new/message').read_bytes(), b'keep this message')
                self.assertEqual(quota_file.read_bytes(), quota)
                self.assertFalse((job / 'original-mailbox_format.cpanel').exists())
            else:
                self.assertEqual(drive_worker.publish()['stage'], 'complete')
                self.assertEqual(marker.read_bytes(), b'mdbox')
                self.assertEqual((job / 'original-mailbox_format.cpanel').read_bytes(), b'maildir')
                self.assertEqual((job / 'empty-target-mail-indexes/maildirsize').read_bytes(), quota)

    def test_empty_target_mail_format_is_backed_up_before_alignment(self):
        self.check_mail_format(False)

    def test_target_message_blocks_format_change_without_touching_data(self):
        self.check_mail_format(True)

    def test_nonempty_quota_counter_blocks_format_change(self):
        self.check_mail_format(False, b'0S,0C\n10 1\n')

    def test_publication_capacity_is_checked_before_format_change(self):
        self.check_mail_format(False, capacity_error=RuntimeError('INSUFFICIENT_CAPACITY'))

    def test_target_mailbox_quota_is_checked_before_format_change(self):
        plan = {'conflict_count': 1, 'conflicts': ['mail/mailbox_format.cpanel']}
        mailbox = {'email': 'info@example.com', 'exists': False, 'quota_bytes': 10 * 1024 ** 3}
        with patch.object(drive_worker, 'publication_plan', return_value=plan), \
                patch.object(drive_worker, 'JOB', main.DATA), \
                patch.object(drive_worker, 'staged_manifest', return_value={}), \
                patch.object(drive_worker, 'mailbox_plan', return_value=[mailbox]), \
                patch.object(drive_worker, 'cpanel_api', return_value=str(1024 ** 3)), \
                patch.object(drive_worker, 'approve_mail_format') as approve:
            with self.assertRaisesRegex(RuntimeError, 'TARGET_MAILBOX_QUOTA_LIMIT'):
                drive_worker.publish()
            approve.assert_not_called()

    def test_source_quota_adaptation_uses_live_size_and_archive_size(self):
        home = main.DATA / 'account'
        metadata = home / 'etc/example.com'
        mailbox = home / 'mail/example.com/info'
        metadata.mkdir(parents=True)
        mailbox.mkdir(parents=True)
        (metadata / 'passwd').write_text('info:x\n')
        (metadata / 'quota').write_text('info:10737418240\n')
        (mailbox / 'message').write_bytes(b'x' * 100)
        policy = {'limit_mib': 1024, 'existing': []}
        with patch.object(drive_worker, 'HOME', home), patch.object(drive_worker, 'cpanel_api') as api:
            entries = drive_worker.snapshot(['etc', 'mail'], hashes=False)
            api.return_value = [{'vsize': 200}]
            proof = drive_worker.source_mail_quota_adjustments(entries, policy)
            self.assertEqual(proof['info@example.com'], {
                'source_quota_bytes': 10 * 1024 ** 3, 'used_bytes': 200, 'target_quota_mib': 1024})
            api.return_value = [{'vsize': 1024 ** 3}]
            with self.assertRaisesRegex(RuntimeError, 'TARGET_MAILBOX_DATA_EXCEEDS_QUOTA'):
                drive_worker.source_mail_quota_adjustments(entries, policy)

    def test_publication_records_adjusted_quota_and_keeps_target_counter(self):
        home = main.DATA / 'account'
        job = main.DATA / 'job'
        job.mkdir()
        (home / 'etc/example.com').mkdir(parents=True)
        mailbox = home / 'mail/example.com/info'
        mailbox.mkdir(parents=True)
        address = 'info@example.com'
        quota = 10 * 1024 ** 3
        proof = {'source_quota_bytes': quota, 'used_bytes': 200, 'target_quota_mib': 1024}
        manifest = {'folders': ['etc', 'mail'], 'entries': [], 'mail_quota_adjustments': {address: proof}}
        box = {'email': address, 'user': 'info', 'domain': 'example.com', 'exists': False,
               'quota_bytes': quota, 'password_hash': 'test-hash'}
        plan = {'conflict_count': 0}

        def cpanel(module, function, arguments):
            self.assertEqual((module, function), ('Email', 'add_pop'))
            self.assertIn('quota=1024', arguments)
            (home / 'etc/example.com/quota').write_text('info:1073741824\n')
            (home / 'etc/example.com/passwd').write_text(
                f'info:x:{os.getuid()}:{os.getgid()}::{mailbox}:\n')
            (mailbox / 'maildirsize').write_bytes(b'1073741824S,0C\n0 0\n')

        with patch.multiple(drive_worker, HOME=home, JOB=job), \
                patch.object(drive_worker, 'publication_plan', return_value=plan), \
                patch.object(drive_worker, 'staged_manifest', return_value=manifest), \
                patch.object(drive_worker, 'mailbox_plan', side_effect=[[box], [dict(box, exists=True)]]), \
                patch.object(drive_worker, 'maximum_mailbox_quota_mib', return_value=1024), \
                patch.object(drive_worker, 'cpanel_api', side_effect=cpanel), \
                patch.object(drive_worker, 'require_capacity'):
            result = drive_worker.publish()
        self.assertEqual(result['stage'], 'complete')
        self.assertEqual(result['mail_quota_adjustments'], {address: proof})
        self.assertIn('mail/example.com/info/maildirsize', result['preserved_target_paths'])
        self.assertEqual((mailbox / 'maildirsize').read_bytes(), b'1073741824S,0C\n0 0\n')

    def test_empty_mailbox_recovery_keeps_quota_and_backs_up_folder_index(self):
        home = main.DATA / 'account'
        job = main.DATA / 'job'
        root = 'mail/example.com/info'
        quota_path = root + '/maildirsize'
        index_path = root + '/.Junk/dovecot-uidlist'
        (home / index_path).parent.mkdir(parents=True)
        (home / quota_path).write_bytes(b'1073741824S,0C\n0 0\n')
        (home / index_path).write_bytes(b'initial index')
        plan = {'conflict_count': 2, 'conflicts': [quota_path, index_path]}
        boxes = [{'domain': 'example.com', 'user': 'info', 'exists': True}]
        with patch.multiple(drive_worker, HOME=home, JOB=job), \
                patch.object(drive_worker, 'staged_manifest'), \
                patch.object(drive_worker, 'mailbox_plan', return_value=boxes), \
                patch.object(drive_worker, 'mail_status', return_value={'messages': 0}):
            self.assertEqual(drive_worker.back_up_empty_mailbox_metadata(plan), [quota_path])
        self.assertTrue((home / quota_path).is_file())
        self.assertFalse((home / index_path).exists())
        self.assertEqual((job / 'recovered-empty-mailbox-metadata' / index_path).read_bytes(), b'initial index')


if __name__ == "__main__":
    unittest.main()
