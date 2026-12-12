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
        self.origin = dict(main.new_record(self.body), stage="complete", drive_backup_id='folder', drive_folder_id='root')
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
