import hashlib
import json
import unittest
from unittest.mock import patch

import httpx
from fastapi import HTTPException

from app import drive_control as drive


class ReplayDriveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        job = 'a' * 24
        self.archive = dict(job=job, bytes=123456, sha256='b' * 64)
        self.source = dict(archive_sha256=self.archive['sha256'], encrypted_bytes=self.archive['bytes'])
        self.identity = dict(id=job, backup_name='backup_' + job, folders=['public_html'], target_host='dst.test')
        self.origin = dict(self.identity, stage='complete', drive_folder_id='root',
                           drive_backup_id='backup', last_status=dict(source=self.source))
        self.credentials = dict(client_id='panel', client_secret='client-secret',
                                token=dict(refresh_token='refresh-secret'), folder=dict(id='root', name='configured'))
        folder = dict(mimeType='application/vnd.google-apps.folder', trashed=False)
        blob = dict(mimeType='application/octet-stream', trashed=False, version='42',
                    capabilities=dict(canDownload=True), parents=['backup'])
        self.items = {
            'root': dict(folder, id='root', name='configured', parents=['1qIImgYWSkeT6bzDp67GrUXGS6O2K3Xu0']),
            'backup': dict(folder, id='backup', name=self.identity['backup_name'], parents=['root']),
            'file': dict(blob, id='file', name='payload.tar.gpg', size=str(self.archive['bytes'])),
        }
        self.media = {}
        self.add_json('index', 'backup.json', self.identity)
        self.add_json('descriptor', 'archive.json', self.archive)
        self.page2 = dict(files=[self.items['file']])
        self.metadata_changes = {}
        self.expired = False
        client = httpx.AsyncClient
        self.enterContext(patch.object(drive.httpx, 'AsyncClient',
            side_effect=lambda **kwargs: client(transport=httpx.MockTransport(self.respond), **kwargs)))
        self.enterContext(patch.object(drive, 'connection', {}))
        self.enterContext(patch.object(drive, 'saved_connection', return_value=self.credentials))

    def add_json(self, key, name, data):
        body = json.dumps(data).encode()
        self.media[key] = body
        self.items[key] = dict(self.items['file'], id=key, name=name, size=str(len(body)),
                               sha256Checksum=hashlib.sha256(body).hexdigest())

    def respond(self, request):
        if request.url.host == 'oauth2.googleapis.com':
            self.assertEqual(request.method, 'POST')
            return httpx.Response(200, json=dict(access_token='access-secret', scope=drive.SCOPE))
        self.assertEqual(request.url.host, 'www.googleapis.com')
        self.assertEqual(request.method, 'GET')
        self.assertNotIn('secret', str(request.url))
        self.assertEqual(request.headers['Authorization'], 'Bearer access-secret')
        key = request.url.path.split('/')[-1]
        if key == 'files':
            self.assertIn("'backup' in parents", request.url.params['q'])
            if request.url.params.get('pageToken') == 'more':
                return httpx.Response(200, json=self.page2)
            return httpx.Response(200, json=dict(nextPageToken='more', files=[
                item for key, item in self.items.items() if key in ('descriptor', 'index')]))
        if request.url.params.get('alt') == 'media':
            self.assertIn(key, self.media, 'The panel must never download the payload')
            if self.expired:
                return httpx.Response(401, text='access-secret')
            return httpx.Response(200, content=self.media[key])
        return httpx.Response(200, json=dict(self.items[key], **self.metadata_changes.get(key, {})))

    async def rejected(self, evidence=None):
        with self.assertRaises(HTTPException) as failure:
            await drive.replay_archive(self.origin, evidence)
        self.assertNotIn('secret', str(failure.exception))

    async def test_pins_all_files_without_drive_payload_checksum_or_persisting_access(self):
        pin, token = await drive.replay_archive(self.origin, None)
        self.assertEqual(token, 'access-secret')
        self.assertNotIn('secret', json.dumps(pin))
        for key, value in dict(self.archive, file_id='file', version='42').items():
            self.assertEqual(pin[key], value)
        for key in ('file', 'descriptor', 'index'):
            with self.subTest(key=key), patch.dict(self.items[key], version='43'):
                self.assertNotEqual(pin, (await drive.replay_archive(self.origin, None))[0])

    async def test_no_drive_only_proof_and_no_conflicting_proof(self):
        del self.items['index']
        del self.source['archive_sha256']
        await self.rejected()
        pin, _ = await drive.replay_archive(self.origin, self.archive)
        self.assertEqual(pin['sha256'], self.archive['sha256'])
        await self.rejected(dict(self.archive, job='f' * 24))
        await self.rejected(dict(self.archive, bytes=234567))
        self.source['archive_sha256'] = 'c' * 64
        await self.rejected(self.archive)

    async def test_current_connection_and_matching_drive_payload_checksum(self):
        drive.connection.update(self.credentials)
        self.items['file']['sha256Checksum'] = self.archive['sha256']
        pin, _ = await drive.replay_archive(self.origin, self.archive)
        self.assertEqual(pin['sha256'], self.archive['sha256'])
        drive.saved_connection.assert_not_called()

    async def test_reused_file_id_stops_before_downloading_any_metadata_body(self):
        self.items['descriptor']['id'] = 'file'
        with patch.object(drive, 'read_descriptor') as read:
            await self.rejected()
            read.assert_not_awaited()

    async def test_second_page_cannot_hide_duplicates_or_incomplete_search(self):
        for key in ('file', 'descriptor', 'index'):
            with self.subTest(key=key), patch.dict(self.page2, files=[
                    self.items['file'], dict(self.items[key], id='other')]):
                await self.rejected()
        self.page2.update(incompleteSearch=True)
        await self.rejected()
        self.page2.update(incompleteSearch=False, files=[])
        await self.rejected()

    async def test_parent_identity_type_size_and_metadata_mutation(self):
        for key, delta in (
            ('root', dict(name='renamed')), ('root', dict(parents=['other'])),
            ('backup', dict(parents=['elsewhere'])), ('backup', dict(name='renamed')),
            ('backup', dict(trashed=True)), ('backup', dict(mimeType='text/plain')),
            ('file', dict(parents=['other'])), ('file', dict(size='23')),
            ('file', dict(sha256Checksum='e' * 64)), ('file', dict(capabilities={'canDownload': False})),
            ('descriptor', dict(mimeType='application/vnd.google-apps.shortcut')),
            ('descriptor', dict(size='123456789')),
        ):
            with self.subTest(key=key, delta=delta), patch.dict(self.items[key], delta):
                await self.rejected()
        self.metadata_changes['file'] = dict(version='43')
        await self.rejected()

    async def test_conflicting_backup_and_archive_rejected(self):
        self.add_json('index', 'backup.json', dict(self.identity, folders=['mail']))
        await self.rejected()
        self.add_json('index', 'backup.json', self.identity)
        self.add_json('descriptor', 'archive.json', dict(self.archive, sha256='c' * 64))
        await self.rejected()

    async def test_expired_access_and_wrong_connection(self):
        self.expired = True
        await self.rejected()
        self.expired = False
        drive.connection.update(self.credentials, folder=dict(id='different', name='configured'))
        await self.rejected()
