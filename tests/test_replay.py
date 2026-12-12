import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, AsyncMock

from fastapi.testclient import TestClient
from app import main


class ReplayTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / 'key').mkdir()
        for context in (patch.object(main, 'DATA', root), patch.object(main, 'PROBE_LOCK', asyncio.Lock()),
                        patch.dict(os.environ, CREDENTIAL_KEY_DIR=str(root / 'key'))):
            context.start()
            self.addCleanup(context.stop)
        self.client = TestClient(main.app, base_url="http://127.0.0.1:8090")
        self.headers = {"x-csrf-token": main.TOKEN}
        self.body = main.Migration(source=dict(host='src.test', username='from', password='old-secret'),
                                   target=dict(host='dst.test', username='to', password='secret'), folders=['public_html'])
        self.origin = dict(main.new_record(self.body), stage="complete", bytes=123, drive_backup_id='folder', drive_folder_id='root')
        main.persist_job(self.origin)
        self.id = self.origin['id']

    def test_history_and_secret_isolation(self):
        child = main.reserve_replay(self.origin, self.body.target, self.body.target, 'a'*32)
        self.assertEqual(main.reserve_replay(self.origin, self.body.target, self.body.target, 'a'*32)['id'], child['id'])
        with self.assertRaises(main.HTTPException):
            main.reserve_replay(self.origin, self.body.target, self.body.target, 'b'*32)
        with self.assertRaises(main.HTTPException):
            main.load_job(child['id'], self.body)
        self.assertEqual(main.replay_credentials(child)['target'], self.body.target)
        self.assertNotIn('secret', json.dumps(main.saved_jobs()))
        self.assertNotIn('secret', main.job_path(child['id']).with_suffix('.connection').read_text())
        child.update(stage='stopped', cleaned=True)
        main.persist_job(child)
        with patch.object(main, 'trash_transfer_backup', new=AsyncMock()) as trash:
            def delete(identifier):
                return self.client.request('DELETE', '/api/jobs/'+identifier,
                                           headers=self.headers, json={'confirmed': True}).status_code
            self.assertEqual(delete(self.id), 409)
            self.assertEqual(delete(child['id']), 200)
            trash.assert_not_called()
        self.assertFalse(main.job_path(child['id']).with_suffix('.connection').exists())
        self.assertEqual(self.origin, main.load_job(self.id, self.body))

    def api(self):
        self.calls = []
        self.pin = dict(job=self.id, sha256='b'*64, bytes=100, version='1', file_id='payload')
        self.preview = dict(digest='f'*64, conflict_count=0, additions=1, identical=2,
                            conflicts=[], mailboxes=[], format_change=False, quotas=[])
        self.verified = dict(verified=True, digest=self.preview['digest'], completed_at=1000)
        self.status = dict(running=False, started=False)
        self.errors = {}

        def remote(ep, keys, identifier, action, options):
            self.assertNotEqual(ep.host, 'src.test')
            self.calls.append((ep.host, action))
            if action in self.errors:
                raise RuntimeError(self.errors[action])
            return dict(original={'evidence': None}, recipient={'public_key': 'pub'},
                        download={'downloaded': True}, seal={'envelope': 'private-value'},
                        stage={'manifest_sha256': 'd'*64}, inventory={'entries': []},
                        preview=self.preview, publish=self.verified, status=self.status, stop=self.status,
                        verify=self.verified, cleanup={'cleaned': True})[action]

        for ctx in (patch.object(main, 'server_keys', lambda info: {info['host'].replace('alias.', '')}),
                    patch.object(main.jobs, 'replay_call', remote, create=True),
                    patch.object(main.drive_control, 'replay_archive', AsyncMock(return_value=(self.pin, 'private-token')))):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.client = self.enterContext(self.client)
        main.save_connection(self.id, self.body)

    def post(self, path, code=200, **body):
        response = self.client.post('/api/jobs/'+path, headers=self.headers, json=body)
        self.assertEqual(response.status_code, code, response.text)
        return response.json()

    def prepare(self, code=200, **body):
        data = self.post(self.id+'/replay', code, confirmed=True, request_id='a'*32, **body)
        if code == 200:
            self.child = data['id']
            return self.wait()

    def wait(self):
        import time
        for _ in range(300):
            row = next(x for x in main.saved_jobs() if x['id'] == self.child)
            if not row['monitoring']:
                self.assertNotIn('private-', json.dumps(row) + main.job_path(self.child).read_text())
                return row
            time.sleep(.01)
        self.fail('worker still active')

    def action(self, action, row, code=200, **body):
        self.post(self.child+'/replay/'+action, code, version=row['version'], **body)
        return self.wait()

    def approve(self, row, code=200):
        return self.action('approve', row, code, confirmed=True, writes_paused=True, digest=row['preview']['digest'])

    def test_prepare_approve_and_no_source_calls(self):
        self.api()
        row = self.prepare()
        self.assertEqual(row['stage'], 'awaiting_approval', row)
        self.assertEqual(self.prepare(), row)
        self.assertNotIn(('dst.test', 'publish'), self.calls)
        self.action('approve', row, 409, confirmed=True, digest=self.preview['digest'])
        self.action('approve', row, 422, target={'host': 'other'})
        self.action('approve', row, 409, confirmed=True, writes_paused=True, digest='4'*64)
        done = self.approve(row)
        self.assertEqual(done['stage'], 'complete')
        self.assertTrue(done['cleaned'])
        self.approve(row, 409)
        self.assertEqual(self.calls.count(('dst.test', 'publish')), 1)
        self.assertEqual(main.read_record(self.id), self.origin)
        self.assertEqual(self.client.get('/api/jobs/'+self.child+'/files').json()['total'], 0)

    def test_lost_publish_response_keeps_account_until_verified(self):
        self.api()
        row = self.prepare()
        self.errors.update(publish='private-token', status='private-token')
        pending = self.approve(row)
        self.assertEqual(pending['stage'], 'reconciling')
        with self.assertRaises(main.HTTPException):
            main.admit_account(self.body.target.model_copy(update={'host':'alias.dst.test'}))
        del self.errors['status']
        self.status.update(started=True, **self.verified)
        done = self.action('reconnect', pending)
        self.assertEqual(done['completed_at'], 1000)
        self.assertEqual(self.calls.count(('dst.test', 'publish')), 1)

    def test_partial_publication_needs_review(self):
        self.api()
        row = self.prepare()
        self.errors.update(publish='private-token', verify='REPLAY_MAIL_MISMATCH')
        self.status.update(started=True, digest=self.preview['digest'])
        pending = self.approve(row)
        self.assertEqual(pending['stage'], 'verification_required')
        self.action('close', pending, 409, confirmed=True)
        self.status.update(review=dict(added=1, missing=2, changed=1, mailboxes_created=0), review_digest='3'*64)
        pending = self.action('verify', pending)
        self.assertTrue(pending['partial'])
        done = self.action('close', pending, confirmed=True)
        self.assertEqual(done['stage'], 'failed')
        main.admit_account(self.body.target)

    def test_alternate_access_and_source_alias(self):
        self.api()
        target = dict(host='alias.src.test', username='from', password='private-pass')
        self.prepare(409, target=target)
        target.update(host='new.test')
        row = self.prepare(target=target)
        self.assertEqual([host for host, action in self.calls if action == 'download'], ['dst.test', 'new.test'])
        self.assertIn(('dst.test','seal'), self.calls)
        self.assertEqual(self.approve(row)['stage'], 'complete')

    def test_key_missing_blocks_before_recipient(self):
        self.api()
        self.errors['original'] = 'REPLAY_ORIGINAL_KEY_UNAVAILABLE'
        row = self.prepare(target=dict(host='new.test', username='to', password='private-pass'))
        self.assertEqual(row['stage'], 'blocked')
        self.assertNotIn('new.test', [host for host, action in self.calls])
        self.assertEqual(self.action('stop', row)['stage'], 'stopped')

    def test_drive_change_requires_fresh_approval(self):
        self.api()
        row = self.prepare()
        self.pin.update(version='2')
        blocked = self.approve(row)
        self.assertEqual(blocked['stage'], 'blocked')
        self.assertNotIn(('dst.test','publish'), self.calls)
        ready = self.action('recheck', blocked, confirmed=True)
        self.assertEqual(ready['stage'], 'awaiting_approval')
        self.approve(row, 409)
        self.assertTrue(self.action('stop', ready)['cleaned'])

    def test_legacy_routes_cannot_publish_or_rewrite_evidence(self):
        self.api()
        self.prepare()
        data = {role: dict(main.endpoint_info(ep), password='pass')
                for role, ep in [('source', self.body.source), ('target', self.body.target)]}
        with patch.object(main.jobs, 'publish') as publish, patch.object(main.jobs, 'status') as status:
            for route in ('status', 'publish', 'verify-mail', 'reconnect', 'start', 'retry'):
                self.post(self.child+'/'+route, 409, **data)
            self.post(self.id+'/status', 409, **data)
            self.post(self.id+'/reconnect', 409, **data)
            status.assert_not_called()
            publish.assert_not_called()
        self.assertEqual(main.read_record(self.id), self.origin)

    def test_stopped_worker_or_missing_receipt_cannot_release_account(self):
        self.api()
        ready = self.prepare()
        self.errors['publish'] = 'network'
        self.status.update(absent=True)
        unknown = self.approve(ready)
        self.assertEqual(unknown['stage'], 'reconciling')
        with self.assertRaises(main.HTTPException):
            main.admit_account(self.body.target)
        self.action('close', unknown, 409, confirmed=True)
        self.assertEqual(self.client.request('DELETE', '/api/jobs/'+self.child, headers=self.headers,
                                             json={'confirmed':True}).status_code, 409)

    def test_early_stop_cannot_be_overwritten_by_late_result(self):
        import threading
        self.api()
        call = main.jobs.replay_call
        entered, release = threading.Event(), threading.Event()
        def delayed(*args):
            if args[3] == 'original':
                entered.set()
                release.wait(3)
            return call(*args)
        with patch.object(main.jobs, 'replay_call', delayed):
            try:
                response = self.post(self.id+'/replay', confirmed=True, request_id='c'*32)
                self.child = response['id']
                self.assertTrue(entered.wait(2))
                result = self.action('stop', main.read_record(self.child))
                self.assertEqual(result['stage'], 'stopped')
            finally:
                release.set()
        self.assertEqual(self.wait()['stage'], 'stopped')
        self.assertNotIn(('dst.test', 'download'), self.calls)

    def test_password_reentry_does_not_change_first_account(self):
        self.api()
        main.job_path(self.id).with_suffix('.connection').unlink()
        self.prepare(409)
        ready = self.prepare(original_password='private-first')
        main.job_path(self.child).with_suffix('.connection').unlink()
        self.action('stop', ready, 409)
        self.assertTrue(self.action('stop', ready, original_password='private-second')['cleaned'])
        self.assertFalse(main.job_path(self.id).with_suffix('.connection').exists())

    def test_missing_first_password_reused_only_after_verified_linked_login(self):
        self.api()
        path = main.job_path(self.id).with_suffix('.connection')
        path.unlink()
        ready = self.prepare(original_password='private-first',
                             target=dict(host='other.test', username='to', password='private-other'))
        self.assertEqual(ready['stage'], 'awaiting_approval')
        self.assertTrue(self.action('stop', ready)['cleaned'])
        self.assertFalse(path.exists())
        self.assertEqual(main.read_record(self.id), self.origin)
        history = main.saved_jobs()
        self.assertTrue(next(row for row in history if row['id'] == self.id)['original_ready'])
        self.assertNotIn('private-', json.dumps(history))
        self.assertNotIn('private-', main.job_path(self.child).with_suffix('.connection').read_text())
        with patch.object(main, 'server_keys', return_value={'changed'}):
            self.assertFalse(next(row for row in main.saved_jobs() if row['id'] == self.id)['original_ready'])
            self.post(self.id+'/replay', 409, confirmed=True, request_id='b'*32)
        self.child = self.post(self.id+'/replay', confirmed=True, request_id='b'*32)['id']
        self.assertEqual(self.wait()['stage'], 'awaiting_approval')
        creds = main.replay_credentials(main.read_record(self.child))
        self.assertEqual(creds['original'].password.get_secret_value(), 'private-first')
        self.assertEqual(creds['target'], creds['original'])

    def test_unverified_attempt_is_not_a_source_of_credentials(self):
        self.api()
        main.job_path(self.id).with_suffix('.connection').unlink()
        denied = main.jobs.SSHConnectionError(self.body.target, main.paramiko.AuthenticationException())
        with patch.object(main.jobs, 'replay_call', side_effect=denied):
            self.prepare(original_password='private-unverified')
        self.assertFalse(next(row for row in main.saved_jobs() if row['id'] == self.id)['original_ready'])
        self.post(self.id+'/replay', 409, confirmed=True, request_id='b'*32)

    def test_missing_original_directory_does_not_require_password_again(self):
        self.api()
        main.job_path(self.id).with_suffix('.connection').unlink()
        self.errors['original'] = 'JOB_DIRECTORY_NOT_FOUND'
        blocked = self.prepare(original_password='private-first')
        self.assertEqual(blocked['stage'], 'blocked')
        self.assertTrue(blocked['cleaned'])
        self.assertTrue(next(row for row in main.saved_jobs() if row['id'] == self.id)['original_ready'])
        other = dict(self.origin, id='1'*24)
        main.persist_job(other)
        self.assertFalse(next(row for row in main.saved_jobs() if row['id'] == other['id'])['original_ready'])
        self.errors.clear()
        self.child = self.post(self.id+'/replay', confirmed=True, request_id='b'*32)['id']
        self.assertEqual(self.wait()['stage'], 'awaiting_approval')

    def test_delete_blocked_attempt_requires_cleanup_and_keeps_shared_backup(self):
        self.api()
        self.errors['original'] = 'JOB_DIRECTORY_NOT_FOUND'
        self.errors['cleanup'] = 'CLEANUP_FAILED'
        blocked = self.prepare()
        self.assertEqual(blocked['stage'], 'blocked')
        self.assertFalse(blocked['cleaned'])

        def delete(identifier):
            return self.client.request('DELETE', '/api/jobs/'+identifier, headers=self.headers,
                                       json={'confirmed': True}).status_code

        with patch.object(main, 'trash_transfer_backup', new=AsyncMock()) as trash:
            self.assertEqual(delete(self.child), 409)
            del self.errors['cleanup']
            ready = self.action('recheck', blocked, confirmed=True)
            self.assertEqual(ready['stage'], 'blocked')
            self.assertTrue(ready['cleaned'])
            self.assertEqual(delete(self.id), 409)
            self.assertEqual(delete(self.child), 200)
            trash.assert_not_called()
        self.assertEqual(main.read_record(self.id), self.origin)
        self.assertNotIn('replay_ids', main.saved_jobs()[0])

    def test_historical_mail_must_be_complete_and_consistent(self):
        self.api()
        self.origin['folders'] = ['mail', 'etc']
        for proof in [None, dict(matching=True, source=dict(messages=0, accounts=[]), target={})]:
            self.origin['mail_verification'] = proof
            main.persist_job(self.origin)
            self.assertFalse(main.saved_jobs()[0]['replay_available'])
            self.prepare(409)
        self.assertFalse(self.calls)

    def test_ssh_worker_payload_reads_stdin_on_isolated_host(self):
        import subprocess
        import sys
        payload = main.jobs.replay_payload() + json.dumps(dict(origin=self.id, generation=1)).encode()
        result = subprocess.run([sys.executable, '-c', main.jobs.WORKER_BOOTSTRAP, 'replay-status', 'c'*24],
                                input=payload, capture_output=True, cwd=main.DATA,
                                env=dict(os.environ, HOME=str(main.DATA)), timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout)['absent'])

    def test_control_commands_have_shorter_ssh_timeout_than_transfers(self):
        with patch.object(main.jobs, 'connect') as connect, patch.object(main.jobs, 'call') as call:
            client = connect.return_value.__enter__.return_value
            client.get_transport.return_value.get_remote_server_key.return_value.get_base64.return_value = 'host-key'
            for action in ('status', 'stop', 'download', 'publish'):
                main.jobs.replay_call(self.body.target, [main.jobs.key_digest('host-key')], self.id, action, {})
                if action in ('status', 'stop'):
                    self.assertLessEqual(call.call_args.kwargs['timeout'], 240)
                else:
                    self.assertEqual(call.call_args.kwargs['timeout'], 86400)

    def test_timed_out_stop_keeps_reservation_until_reconnect(self):
        self.api()
        ready = self.prepare()
        with patch.object(main.jobs, 'replay_call', side_effect=TimeoutError()):
            pending = self.action('stop', ready)
        self.assertEqual(pending['stage'], 'stopping')
        with self.assertRaises(main.HTTPException):
            main.admit_account(self.body.target)
        stopped = self.action('reconnect', pending)
        self.assertEqual(stopped['stage'], 'stopped')
        self.assertTrue(stopped['cleaned'])
        main.admit_account(self.body.target)

    def test_replay_can_use_target_without_source_credentials(self):
        self.api()
        path = main.job_path(self.id).with_suffix('.connection')
        saved = main.connection_store.read(path, self.id)
        del saved['source']
        main.connection_store.save(path, self.id, saved)
        row = main.saved_jobs()[0]
        self.assertFalse(row['resume_ready'])
        self.assertTrue(row['original_ready'])
        self.assertNotIn('secret', json.dumps(row))
        ready = self.prepare()
        self.assertEqual(ready['stage'], 'awaiting_approval')
        self.assertEqual(main.replay_credentials(main.read_record(self.child))['original'], self.body.target)
        self.assertEqual(main.connection_store.read(path, self.id), saved)

    def test_mismatched_target_password_is_never_reused(self):
        self.api()
        path = main.job_path(self.id).with_suffix('.connection')
        saved = main.connection_store.read(path, self.id)
        for key, value in [('host', 'other.test'), ('port', 2200), ('username', 'other')]:
            other = dict(saved, target={**saved['target'], key: value})
            main.connection_store.save(path, self.id, other)
            self.assertFalse(main.saved_jobs()[0]['original_ready'])
            self.prepare(409)
        self.assertFalse(self.calls)

    def test_replay_can_recover_its_original_from_first_transfer(self):
        self.api()
        self.prepare()
        main.job_path(self.child).with_suffix('.connection').unlink()
        ready = self.wait()
        self.assertTrue(ready['original_ready'])
        self.assertTrue(ready['target_ready'])
        self.assertEqual(self.approve(ready)['stage'], 'complete')

    def test_rejected_first_login_can_be_corrected_without_changing_the_origin(self):
        self.api()
        denied = main.jobs.SSHConnectionError(self.body.target, main.paramiko.AuthenticationException())
        with patch.object(main.jobs, 'replay_call', side_effect=denied):
            blocked = self.prepare()
        self.assertEqual(blocked['stage'], 'blocked')
        self.assertFalse(blocked['original_ready'])
        ready = self.action('recheck', blocked, confirmed=True, original_password='private-replacement')
        self.assertTrue(ready['original_ready'])
        self.assertEqual(ready['stage'], 'awaiting_approval')
        self.assertEqual(main.job_connection(self.id).target, self.body.target)
