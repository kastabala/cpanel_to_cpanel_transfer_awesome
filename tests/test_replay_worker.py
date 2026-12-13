import json
import fcntl
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import drive_worker as w, replay_worker as replay


class ReplayWorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.dest = home / 'public_html'
        self.dest.mkdir()
        self.job = home / '.cpanel-migration' / ('1' * 24)
        self.job.mkdir(parents=True)
        self.job.parent.chmod(0o700)
        self.job.chmod(0o700)
        self.origin = '2' * 24
        ctx = patch.multiple(w, JOB=self.job, HOME=home, ARCHIVE_ID=self.origin)
        ctx.start()
        self.addCleanup(ctx.stop)
        cap = patch.object(w, 'require_capacity')
        cap.start()
        self.addCleanup(cap.stop)
        staging = self.job / 'staging/public_html'
        staging.mkdir(parents=True)
        f = staging / 'file'
        f.write_bytes(b'test')
        manifest = dict(job=self.origin, folders=['public_html'], entries=[
            dict(path='public_html/file', type='file', size=4, sha256=w.sha256(f),
                 mode=f.stat().st_mode & 0o777, mtime_ns=f.stat().st_mtime_ns)])
        w.atomic_json(self.job / 'manifest.json', manifest)
        self.options = {'origin': self.origin, 'generation': 1, 'binding': {'origin': self.origin, 'folders': ['public_html']},
                        'manifest_sha256': w.sha256(self.job / 'manifest.json'), 'mail': None}
        w.state('staged_verified')
        w.atomic_json(self.job / 'replay.json', dict(origin=self.origin, attempt=self.job.name, generation=1))

    def dispatch(self, action, **overrides):
        uid = os.getuid()
        # The disposable Docker image runs as root. Keep real filesystem ownership checks.
        with patch.object(os, 'getuid', side_effect=[1000] + [uid] * 20):
            return replay.dispatch(action, self.job.name, dict(self.options, **overrides))

    def approve(self):
        self.options['digest'] = replay.plan(self.options)['digest']

    def test_publish_once_and_preserve_completed_receipt(self):
        self.options['digest'] = replay.plan(self.options)['digest']
        result = replay.publish(self.options)
        self.assertTrue(result['verified'])
        self.assertEqual((self.dest / 'file').read_bytes(), b'test')
        (self.dest / 'file').unlink()
        self.assertEqual(replay.publish(self.options), result)
        self.assertFalse((self.dest / 'file').exists())

    def test_changed_target_rejects_approval(self):
        self.options['digest'] = replay.plan(self.options)['digest']
        (self.dest / 'file').write_bytes(b'newer')
        with self.assertRaises(RuntimeError):
            replay.publish(self.options)
        self.assertFalse((self.job / 'publication.json').exists())
        self.assertEqual((self.dest / 'file').read_bytes(), b'newer')

    def test_manifest_cannot_be_substituted(self):
        self.options['digest'] = replay.plan(self.options)['digest']
        w.atomic_json(self.job / 'manifest.json', dict(job=self.origin, folders=['public_html'], entries=[]))
        with self.assertRaises(RuntimeError):
            replay.publish(self.options)
        self.assertFalse((self.job / 'publication.json').exists())

    def test_equal_files_are_never_replaced_and_inventory_is_redacted(self):
        dest = self.dest / 'file'
        dest.write_bytes(b'test')
        observed = dest.stat()
        self.assertEqual(self.dispatch('inventory')['entries'], [
            {'path': 'public_html/file', 'type': 'file', 'size': 4}])
        self.assertEqual(self.dispatch('preview')['additions'], 0)
        self.approve()
        result = self.dispatch('publish')
        self.assertEqual(dest.stat().st_ctime_ns, observed.st_ctime_ns)
        self.assertTrue(result['verified'])
        for action in ('status', 'stop'):
            status = self.dispatch(action)
            self.assertFalse(status['running'])
            self.assertTrue(status['started'])
            self.assertEqual(status['completed_at'], result['completed_at'])
        self.dispatch('cleanup')
        self.dispatch('cleanup')
        self.assertEqual(self.dispatch('verify'), result)
        with self.assertRaises(RuntimeError):
            self.dispatch('recipient', generation=2)
        self.assertTrue((self.job / 'publication.json').is_file())

    def test_idle_status_blocks_delayed_publish_until_cleanup_and_recheck(self):
        self.approve()
        self.assertFalse(self.dispatch('status')['started'])
        with self.assertRaises(RuntimeError):
            self.dispatch('publish')
        with patch.object(replay, 'original', return_value={'evidence': None}):
            with self.assertRaises(RuntimeError):
                self.dispatch('original', generation=2)
            self.dispatch('cleanup')
            with self.assertRaises(RuntimeError):
                self.dispatch('original')
            self.dispatch('original', generation=2)
            self.assertFalse((self.job / 'stop.requested').exists())
            for action in ('stop', 'original', 'cleanup', 'publish'):
                with self.assertRaises(RuntimeError):
                    self.dispatch(action)
            self.assertFalse((self.job / 'stop.requested').exists())
        self.assertFalse((self.dest / 'file').exists())

    def test_absent_stop_remains_absent_and_fences_delayed_initialization(self):
        shutil.rmtree(self.job)
        for action in ('stop', 'status', 'cleanup', 'status'):
            self.assertTrue(self.dispatch(action)['absent'])
        with patch.object(replay, 'original') as action:
            with self.assertRaises(RuntimeError):
                self.dispatch('original')
            action.assert_not_called()

    def test_stop_while_busy_checks_identity_then_persists(self):
        with (self.job / 'worker.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(RuntimeError):
                self.dispatch('stop', origin='3' * 24)
            self.assertFalse((self.job / 'stop.requested').exists())
            self.assertTrue(self.dispatch('stop')['running'])
            self.assertTrue((self.job / 'stop.requested').is_file())

    def test_interrupted_publish_compares_live_target_and_verifies_even_after_stop(self):
        self.approve()
        with patch.object(w, 'verify_published', side_effect=RuntimeError('INTERRUPTED')):
            with self.assertRaisesRegex(RuntimeError, 'INTERRUPTED'):
                self.dispatch('publish')
        status = self.dispatch('stop')
        self.assertTrue(status['started'])
        self.assertEqual(status['digest'], self.options['digest'])
        self.assertEqual(status['review'], {'added': 1, 'changed': 0, 'missing': 0, 'mailboxes_created': 0})
        dest = self.dest / 'file'
        dest.write_bytes(b'no')
        changed = self.dispatch('status')
        self.assertEqual(changed['review']['changed'], 1)
        dest.write_bytes(b'other')
        self.assertNotEqual(changed['review_digest'], self.dispatch('status')['review_digest'])
        dest.unlink()
        self.assertEqual(self.dispatch('status')['review']['missing'], 1)
        with self.assertRaises(RuntimeError):
            self.dispatch('publish')
        self.assertFalse(dest.exists())
        dest.write_bytes(b'test')
        result = self.dispatch('verify')
        self.assertEqual(self.dispatch('verify'), result)
        self.assertEqual(self.dispatch('status')['completed_at'], result['completed_at'])

    def test_missing_staging_cannot_attest_to_partial_publication(self):
        self.approve()
        with patch.object(w, 'verify_published', side_effect=RuntimeError('INTERRUPTED')):
            with self.assertRaisesRegex(RuntimeError, 'INTERRUPTED'):
                self.dispatch('publish')
        (self.job / 'manifest.json').unlink()
        self.assertNotIn('review', self.dispatch('status'))

    def test_reverification_requires_directories_and_exact_site_log(self):
        stage = self.job / 'staging'
        (stage / w.APPEND_ONLY_LOG).write_bytes(b'log')
        (stage / 'public_html/sub').mkdir()
        with patch.object(w, 'HOME', stage):
            entries = w.snapshot(['public_html'])
        w.atomic_json(self.job / 'manifest.json', dict(job=self.origin, folders=['public_html'], entries=entries))
        self.options['manifest_sha256'] = w.sha256(self.job / 'manifest.json')
        self.approve()
        with patch.object(replay, 'verified_result', side_effect=RuntimeError('INTERRUPTED')):
            with self.assertRaisesRegex(RuntimeError, 'INTERRUPTED'):
                self.dispatch('publish')
        (self.dest / 'sub').rmdir()
        with self.assertRaises(RuntimeError):
            self.dispatch('verify')
        (self.dest / 'sub').mkdir()
        (w.HOME / w.APPEND_ONLY_LOG).write_bytes(b'log\nextra')
        with self.assertRaises(RuntimeError):
            self.dispatch('verify')
        self.assertFalse((self.job / 'verified.json').exists())

    def add_mail(self, files=None):
        stage = self.job / 'staging'
        for root in ('etc', 'mail'):
            (stage / root).mkdir()
            (w.HOME / root).mkdir()
        for name in files or []:
            for base in (stage, w.HOME):
                path = base / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('existing')
        folders = ['public_html', 'etc', 'mail']
        with patch.object(w, 'HOME', stage):
            entries = w.snapshot(folders)
        w.atomic_json(self.job / 'manifest.json', dict(job=self.origin, folders=folders, entries=entries))
        self.options['manifest_sha256'] = w.sha256(self.job / 'manifest.json')
        self.options['binding']['folders'] = folders
        self.options['mail'] = {'accounts': [], 'messages': 0}

    def test_new_message_during_final_mail_query_blocks_success(self):
        self.add_mail()

        def query():
            if (self.dest / 'file').exists():
                (w.HOME / 'mail/new').mkdir(exist_ok=True)
                (w.HOME / 'mail/new/message').write_text('fresh')
            return self.options['mail']

        with patch.object(w, 'mail_status', side_effect=query), patch.object(w, 'cpanel_api', return_value=[]):
            self.approve()
            with self.assertRaisesRegex(RuntimeError, 'REPLAY_MAIL_MISMATCH'):
                self.dispatch('publish')
        self.assertTrue((self.dest / 'file').exists())
        self.assertFalse((self.job / 'verified.json').exists())

    def test_failed_replay_decrypt_never_opens_a_diagnostic_log(self):
        shutil.rmtree(self.job / 'staging')
        encrypted = self.job / 'payload.tar.gpg'
        encrypted.write_bytes(b'data')
        w.atomic_json(self.job / 'archive.json', dict(bytes=4, sha256=w.sha256(encrypted)))

        def unavailable():
            raise RuntimeError('KEY_UNAVAILABLE')

        with self.assertRaisesRegex(RuntimeError, 'KEY_UNAVAILABLE'):
            w.stage_archive(unavailable, ['public_html'])
        self.assertFalse((self.job / 'decryption.log').exists())

    def test_missing_message_after_status_query_blocks_success(self):
        self.add_mail(['mail/cur/1'])

        def query():
            if (self.dest / 'file').exists():
                (w.HOME / 'mail/cur/1').unlink()
            return self.options['mail']

        with patch.object(w, 'mail_status', side_effect=query), patch.object(w, 'cpanel_api', return_value=[]):
            self.approve()
            with self.assertRaisesRegex(RuntimeError, 'REPLAY_MAIL_MISMATCH'):
                self.dispatch('publish')
        self.assertFalse((self.job / 'verified.json').exists())

    def test_new_message_during_publication_stops_remaining_site_writes(self):
        self.add_mail()
        original = w.state

        def state(stage, **details):
            if stage == 'publishing':
                (w.HOME / 'mail/new').mkdir()
                (w.HOME / 'mail/new/1').write_text('fresh')
            return original(stage, **details)

        with patch.object(w, 'state', side_effect=state), patch.object(w, 'cpanel_api', return_value=[]):
            self.approve()
            with self.assertRaisesRegex(RuntimeError, 'REPLAY_MAIL_MISMATCH'):
                self.dispatch('publish')
        self.assertFalse((self.dest / 'file').exists())
        self.assertEqual((w.HOME / 'mail/new/1').read_text(), 'fresh')

    def test_missing_publication_evidence_after_publish_is_not_an_unwritten_attempt(self):
        self.approve()
        self.dispatch('publish')
        (self.job / 'publication.json').unlink()
        self.assertTrue(self.dispatch('status')['absent'])
        self.assertTrue(self.dispatch('stop')['absent'])
        shutil.rmtree(self.job)
        self.assertTrue(self.dispatch('status')['absent'])

    def test_stop_during_file_copy_removes_temporary_file_and_blocks_link(self):
        self.approve()
        copy = shutil.copyfileobj

        def stop(*args, **kwargs):
            copy(*args, **kwargs)
            (self.job / 'stop.requested').touch()

        with patch.object(shutil, 'copyfileobj', side_effect=stop):
            with self.assertRaisesRegex(RuntimeError, 'STOP_REQUESTED'):
                self.dispatch('publish')
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(self.dispatch('status')['review']['missing'], 1)

    def test_unrecognized_job_folder_is_never_claimed_or_cleaned(self):
        (self.job / 'replay.json').unlink()
        original_files = set(self.job.iterdir())
        for action in ('status', 'stop', 'cleanup'):
            self.assertTrue(self.dispatch(action)['absent'])
        self.assertEqual(set(self.job.iterdir()), original_files)
        with self.assertRaises(RuntimeError):
            self.dispatch('recipient')
        self.assertEqual(set(self.job.iterdir()), original_files)

    def test_checking_stop_does_not_follow_a_symlink(self):
        marker = self.job / 'replay.json'
        (self.job / 'stop.requested').symlink_to(marker)
        with self.assertRaisesRegex(RuntimeError, 'UNSAFE_JOB_PATH'):
            self.dispatch('stop')

    def test_inventory_pages_fit_the_ssh_response_limit(self):
        entry = {'path': 'public_html/' + 'İ' * 500, 'size': 123, 'type': 'file'}
        with patch.object(w, 'file_list', return_value={'entries': [entry] * 12000}):
            first = self.dispatch('inventory', offset=0)
            self.assertLess(len(json.dumps(first)), 32 * 1024 * 1024)
            second = self.dispatch('inventory', offset=first['next_offset'])
            self.assertEqual(len(first['entries']) + len(second['entries']), 12000)
            self.assertIsNone(second['next_offset'])
