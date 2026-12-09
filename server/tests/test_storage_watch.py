import importlib.util
import io
import json
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit


def load():
    file = Path(__file__).resolve().parents[1] / 'storage' / 'nfs_owner_provisioner.py'
    spec = importlib.util.spec_from_file_location('owner_files', file)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, {'MAIMI_CHAT_NAMESPACE_UID': 'a' * 36,
              'MAIMI_EXECUTION_NAMESPACE_UID': 'b' * 36,
              'MAIMI_NFS_SERVER': 'storage.example', 'MAIMI_NFS_EXPORT': '/example'}):
        spec.loader.exec_module(module)
    return module


class Response(io.BytesIO):
    status = 200


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.m = load()
        self.api = self.m.API.__new__(self.m.API)
        self.api.connection = Mock()
        self.api.headers = Mock(return_value={'Accept': 'application/json'})
        self.connected, self.changed = threading.Event(), threading.Event()
        self.namespace = next(iter(self.m.INSTANCES))

    def watch(self, response):
        self.api.connection.getresponse.return_value = response
        value = self.api.watch(self.namespace, '11', self.connected, self.changed)
        self.assertFalse(self.connected.is_set())
        method, path = self.api.connection.request.call_args.args
        self.assertEqual(method, 'GET')
        self.assertEqual(urlsplit(path).path, '/api/v1/namespaces/' + self.namespace + '/persistentvolumeclaims')
        self.assertEqual(parse_qs(urlsplit(path).query)['resourceVersion'], ['11'])
        return value

    def test_bound_and_bookmark_only_advance_cursor(self):
        rows = [
            {'type': 'MODIFIED', 'object': {'metadata': {'resourceVersion': '12'},
              'spec': {'storageClassName': self.m.SC}, 'status': {'phase': 'Bound'}}},
            {'type': 'BOOKMARK', 'object': {'metadata': {'resourceVersion': '13'}}},
        ]
        self.assertEqual(self.watch(Response(b''.join(json.dumps(row).encode() + b'\n' for row in rows))), '13')
        self.assertFalse(self.changed.is_set())
        self.api.connection.close.assert_not_called()

    def test_new_claim_wakes_reconciliation(self):
        row = {'type': 'ADDED', 'object': {'metadata': {'resourceVersion': '12'},
              'spec': {'storageClassName': self.m.SC}, 'status': {'phase': 'Pending'}}}
        self.assertEqual(self.watch(Response(json.dumps(row).encode() + b'\n')), '12')
        self.assertTrue(self.changed.is_set())

    def test_expired_watch_resets_cursor(self):
        response = Response()
        response.status = 410
        self.assertIsNone(self.watch(response))
        self.assertFalse(self.changed.is_set())
        self.api.connection.close.assert_called_once()

    def test_uncertain_create_is_not_replayed_by_transport(self):
        self.api.connection.getresponse.side_effect = ConnectionResetError()
        with self.assertRaises(ConnectionResetError):
            self.api.call('POST', '/api/v1/persistentvolumes', {'kind': 'PersistentVolume'})
        self.api.connection.request.assert_called_once()
        self.api.connection.close.assert_called_once()

    def test_write_requires_storage_and_namespace_confirmation(self):
        descriptor = {'namespace': self.namespace, 'name': 'claim', 'uid': 'id', 'owner': 'owner', 'pv_name': 'pv'}
        owners = Mock()
        with patch.object(self.m, 'descriptor', return_value=descriptor), patch.object(self.m, 'qualify', side_effect=[None, ValueError('NAMESPACE_IDENTITY')]):
            api = Mock()
            api.call.side_effect = [(200, {}), (404, None)]
            with self.assertRaisesRegex(ValueError, 'NAMESPACE_IDENTITY'):
                self.m.reconcile(api, owners, {})
            self.assertEqual([args.args[0] for args in api.call.call_args_list], ['GET', 'GET'])


if __name__ == '__main__':
    unittest.main()
