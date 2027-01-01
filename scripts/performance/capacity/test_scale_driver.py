"""Tiny synthetic-only controls for the independent archive experiment."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch
from zipfile import ZipFile

import probe
import run_matrix as matrix
import scale_input as scale
from truth import Reject


class Identity(unittest.TestCase):
    sid = '00000000-0000-0000-0000-000000000001'
    other = '00000000-0000-0000-0000-000000000002'

    def setUp(self):
        self.enterContext(patch.multiple(probe, _extra='combined', EXPECTED=scale.EXPECTED, create=True))
        self.run = Mock(work=Path('.'))
        self.client = probe.Probe(self.run, '')
        self.client._business_counts = Mock(return_value={str(i): 0 for i in range(9)})
        self.policy = dict(storage_quota_enabled=True, maximum_storage_bytes=12 << 30)
        self.failed = dict(job_type='import', job_id=self.sid, status='failed',
                           failure={'code': 'ACCOUNT_STORAGE_EXCEEDED'})
        self.retry = dict(job_type='import', job_id=self.sid, status='queued')
        self.done = dict(job_type='import', job_id=self.sid, status='committed')
        self.responses = [dict(storage_quota_enabled=True, maximum_storage_bytes=8 << 30, revision=1),
                          dict(import_id=self.sid, status='failed'), self.failed.copy(), self.failed,
                          self.policy, self.policy.copy(), self.retry,
                          dict(import_id=self.sid, status='committed'), self.done]
        self.client.get = Mock(side_effect=self.responses)

    def exercise(self):
        self.client._retry_quota(self.sid)
        self.client.poll(self.sid, 'commit')

    def test_original_id_at_rejection_retry_and_final_poll(self):
        self.exercise()
        rows = self.run.log.call_args_list
        self.assertEqual([r.args[0] for r in rows], ['poll', 'quota_rejection', 'quota_retry', 'poll'])
        self.assertTrue(all(r.kwargs['same_task'] is True for r in rows))
        self.assertNotIn(self.sid, repr(rows))
        self.assertEqual(self.client.get.call_args_list[6].args, ('/api/tasks/' + self.sid + '/retry', 'POST'))
        self.assertEqual(self.client.get.call_count, 9)

    def test_wrong_import_endpoint_id(self):
        for index in (1, 7):
            with self.subTest(index=index), patch.dict(self.responses[index], import_id=self.other):
                self.client.get.reset_mock()
                self.client.get.side_effect = self.responses
                with self.assertRaisesRegex(Reject, 'quota.poll_identity'):
                    self.exercise()

    def test_wrong_task_or_type_at_every_transition(self):
        for index, error in ((2, 'poll'), (3, 'failed'), (6, 'retry'), (8, 'poll')):
            for change in ({'job_id': self.other}, {'job_id': None}, {'job_type': 'export'}):
                with self.subTest(index=index, change=change), patch.dict(self.responses[index], change):
                    self.client.get.side_effect = self.responses
                    with self.assertRaisesRegex(Reject, 'quota.' + error + '_identity'):
                        self.exercise()

    def test_wrong_rejection_or_missing_quota_update(self):
        for index, change, error in ((3, {'status': 'queued'}, 'quota.task'),
                                    (3, {'failure': {'code': 'BUSY'}}, 'quota.task'),
                                    (5, {'maximum_storage_bytes': 8 << 30}, 'quota.confirmed'),
                                    (6, {'status': 'failed'}, 'quota.retry'),
                                    (8, {'status': 'queued'}, 'quota.terminal_status')):
            with self.subTest(index=index), patch.dict(self.responses[index], change):
                self.client.get.side_effect = self.responses
                with self.assertRaisesRegex(Reject, error):
                    self.exercise()


class Space(unittest.TestCase):
    storage = {'runner': 'runner', 'docker': 'docker'}

    def test_both_disks_before_and_after_build(self):
        for profile, required in {'combined': 19_777_556_480, 'count': 11_186_900_992, 'file': 14_572_572_672}.items():
            for phase, reserve in (('before_build', 3_827_367_936), ('after_build', 0)):
                for disk in self.storage:
                    with self.subTest(profile=profile, phase=phase, disk=disk), patch.dict(os.environ, READER_EXTRA=profile), \
                            patch.object(matrix, 'LENGTH', scale.EXPECTED[profile]['zip_bytes']):
                        result = {}
                        limit = required + reserve
                        free = {name: limit + 1 for name in self.storage}
                        with patch.object(matrix.shutil, 'disk_usage', side_effect=lambda d: SimpleNamespace(free=free[d])):
                            for low in (matrix.PRIOR_UPLOAD_PEAK + matrix.FLOOR + 1, limit - 1, limit):
                                free[disk] = low
                                with self.assertRaisesRegex(Reject, 'insufficient_disk'):
                                    matrix.guard_space(self.storage, result=result, phase=phase)
                                observed = result['disk_preflight'][phase]
                                self.assertFalse(observed['passed'])
                                self.assertEqual(observed['required'], limit)
                                self.assertEqual(observed['free'][disk], low)
                            free[disk] = limit + 1
                            self.assertEqual(matrix.guard_space(self.storage, result=result, phase=phase), free)
                            self.assertTrue(result['disk_preflight'][phase]['passed'])
        self.assertEqual(matrix.classify('insufficient_disk'), 'resource_blocked')

    def test_low_space_stops_before_build_or_before_create(self):
        self.enterContext(patch.dict(os.environ, READER_EXTRA='combined'))
        self.enterContext(patch.object(matrix, 'LENGTH', scale.EXPECTED['combined']['zip_bytes']))
        disk = self.enterContext(patch.object(matrix.shutil, 'disk_usage'))
        build = self.enterContext(patch.object(matrix, 'build'))
        create = self.enterContext(patch.object(matrix, 'create_args'))
        command = self.enterContext(patch.object(matrix, 'command', side_effect=AssertionError('no container')))
        cleanup = self.enterContext(patch.object(matrix, 'remove_workspace'))
        write = self.enterContext(patch.object(matrix, 'write'))
        self.enterContext(patch('builtins.print'))
        # Mock every path and external operation. Only the real case preflight and reporting code run.
        root = MagicMock(spec=Path)
        root.__truediv__.return_value.__truediv__.return_value.__fspath__.return_value = 'wire'
        enough, low = SimpleNamespace(free=100 << 30), SimpleNamespace(free=11 << 30)
        for phase in ('before_build', 'after_build'):
            with self.subTest(phase=phase):
                disk.side_effect = ([enough] * 2 if phase == 'after_build' else []) + [low, enough] * 2
                summary = matrix.case(root, root, self.storage, 'candidate', root, 'a' * 40, 1024,
                                      'b' * 64, measure_sql=True)
                self.assertEqual(summary['status'], 'resource_blocked')
                self.assertEqual(summary['reason'], 'insufficient_disk')
                self.assertFalse(summary['disk_preflight'][phase]['passed'])
                self.assertEqual(build.call_count, int(phase == 'after_build'))
                self.assertTrue(summary['removed_workspace'])
                self.assertIs(write.call_args.args[1], summary)
        self.assertEqual(cleanup.call_count, 2)
        create.assert_not_called()
        command.assert_not_called()

    def test_standard_preflight_unchanged(self):
        with patch.dict(os.environ, READER_EXTRA=''), patch.object(matrix.shutil, 'disk_usage') as usage:
            limit = 8_422_572_032 + (1536 << 20)
            usage.return_value.free = limit
            with self.assertRaisesRegex(Reject, 'insufficient_disk'):
                matrix.guard_space(self.storage)
            usage.return_value.free = limit + 1
            self.assertEqual(matrix.guard_space(self.storage)['runner'], limit + 1)


class Archives(unittest.TestCase):
    def test_only_pinned_inputs_without_streaming_them(self):
        self.assertEqual(scale.PROFILES, {'count': (22_500, 190_888), 'file': (12, 512 << 20),
                                          'combined': (22_500, 381_776)})
        self.assertEqual(set(scale.PROFILES), set(matrix.ARCHIVE_PEAKS))
        for key, size in {'combined': 8_598_837_227, 'file': 6_442_455_923, 'count': 4_303_789_931}.items():
            self.assertEqual(scale.source(key)[:3], (*scale.PROFILES[key], size))

    def test_tiny_stream(self):
        hashes = []
        data = b''.join(scale.archive(2, 35, hashes))
        with ZipFile(BytesIO(data)) as z:
            self.assertEqual(len(z.namelist()), 4)
            self.assertEqual(len(set(hashes)), 2)
            for i, digest in enumerate(hashes):
                raw = z.read(scale.asset_name(i))
                self.assertEqual(len(raw), 35)
                self.assertEqual(sha256(raw).hexdigest(), digest)
