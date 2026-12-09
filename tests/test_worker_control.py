import unittest
import ast
import shlex
from unittest.mock import MagicMock, patch
from app import jobs


class WorkerControlTests(unittest.TestCase):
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
