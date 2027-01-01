"""Small synthetic event receipts. Never generate an archive or start a service."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from scale_evidence import (
    ARCHIVES, FOLLOWUP, HISTORICAL_HARNESS, STAGES, audit, check_events, counts, read_events,
)
from truth import Reject


MANIFEST = {'package.json': 'a' * 64}
TREE = sha256(('a' * 64 + '  package.json\n').encode()).hexdigest()
PINS = dict(source='b' * 40, harness='c' * 40, tree=TREE, run=21, attempt=3)


def sample(profile='combined', tier=512):
    spec = ARCHIVES[profile]
    n = spec.turns
    rows = []
    stage = 'startup'
    peak = {'combined': 18_166_943_744, 'count': 9_576_288_256, 'file': 12_961_959_936}[profile]
    preflight = {}
    for phase, reserve in (('before_build', 3_827_367_936), ('after_build', 0)):
        required = peak + (1536 << 20) + reserve
        preflight[phase] = dict(prior_peak=8_422_572_032, observed_peak=peak, build_reserve=reserve,
                                floor=1536 << 20, required=required, passed=True,
                                free=dict(runner=required + 1024, docker=required + 2048))
    available = preflight['after_build']['free']

    def emit(event, **data):
        rows.append(dict(event=event, stage=stage, seconds=len(rows), **data))

    emit('start', memory_bytes=tier << 20, swap_bytes=0, quota_us=100000, period_us=100000,
         initial_free=available.copy())
    resource = dict(memory_events=dict(oom=0, oom_kill=0), peak=(tier << 20) + 4096, swap=0,
                    free={k: v - 11 for k, v in available.items()})
    emit('sample', **resource)
    emit('proof', effective_memory_bytes=tier << 20, account_capacity_bytes=8 << 30)
    emit('pg_activity')
    stats = {}
    for stage in STAGES + (['web_return'] if tier == 512 else FOLLOWUP):
        emit('stage_started')
        if stage == 'upload':
            emit('http', status=201, sent=spec.size + 177)
            emit('bytes_sent', expected=spec.size + 177, multipart_bytes=spec.size + 177)
            emit('fixture', **spec.receipt())
        elif stage == 'analysis':
            emit('poll', state='READY')
        elif stage == 'confirm':
            if profile == 'combined':
                emit('quota_baseline', before=counts(0))
            emit('http', status=202, sent=20)
        elif stage == 'commit':
            if profile == 'combined':
                emit('poll', state='failed', attempt=1, same_task=True)
                emit('quota_rejection', same_task=True, reason='ACCOUNT_STORAGE_EXCEEDED', after=counts(0),
                     payload=8_589_960_000, limit=8 << 30)
                emit('quota_retry', same_task=True, status='queued', limit=12 << 30)
            identity = {'same_task': True} if profile == 'combined' else {}
            emit('poll', state='committed', attempt=1, processed=2 * n, **identity)
        elif stage == 'canonical':
            for i in [*range(256, n, 256), n]:
                emit('pg_check', objects=i, messages=2 * i, prefix_sha256=spec.business)
            emit('truth', counts=counts(n), business_sha256=spec.business)
        elif stage == 'attachments':
            emit('readback', counts=dict(attachments=n, references=n))
        elif stage == 'attachment_content_sample':
            for _ in range(3):
                emit('readback', byte_size=spec.each)
        elif stage == 'markdown':
            emit('readback', counts=dict(messages=2 * n, placeholders=n))
        elif stage == 'canjson':
            emit('readback', counts=dict(messages=2 * n, attachments=n, references=n, records=6 * n + 2))
        elif stage.endswith('_download'):
            emit('readback', byte_size=spec.size if 'initial' in stage else 394)
        elif stage.endswith('_readback'):
            changed = int('initial' in stage)
            if changed:
                for i in [*range(256, n, 256), n]:
                    emit('object_check', objects=i, byte_size=i * spec.each, prefix_sha256=spec.objects)
            emit('verified_offline', counts=dict(conversations=changed, messages=2 * n * changed,
                                                references=n * changed, objects=n * changed, revision=1))
        emit('stage_finished', completed=True, stage_seconds=1)
        stats[stage] = dict(completed=True, seconds=1)
        if stage == 'offline_unchanged_readback':
            emit('pg_activity')
    result = dict(variant='candidate', revision=PINS['source'], tree_sha256=TREE, source_files=1,
                  tier_mib=tier, vcpu=1, swap=0, input_sha256=spec.sha, input_bytes=spec.size,
                  status='passed', removed_own_container=True, removed_workspace=True,
                  before_cleanup=dict(OOMKilled=False, has_runtime_error=False),
                  process_errors=dict(exceptions=[], signals=[]), elapsed_s=len(rows), stage_stats=stats,
                  group_memory_peak=resource['peak'], observed_disk_delta=dict(runner=11, docker=11),
                  disk_preflight=preflight, initial_free=preflight['before_build']['free'].copy(),
                  free_after_build=available.copy(), disk_free_min=resource['free'].copy(),
                  collector_including_log={'samples': 1}, final_sample=deepcopy(resource))
    if tier == 512:
        result['launch'] = 'compact_web_pg4_old48'
    return rows, result


def encode(rows):
    return b''.join(json.dumps(r).encode() + b'\n' for r in rows)


class ScaleEvidence(unittest.TestCase):
    def setUp(self):
        self.rows, self.result = sample()

    def row(self, event, stage=None):
        return next(r for r in self.rows if r['event'] == event and (not stage or r['stage'] == stage))

    def reject(self, code):
        with self.assertRaises(Reject) as cm:
            check_events(self.rows, 'combined', 512, self.result)
        self.assertEqual(cm.exception.code, code)

    def test_retry_resets_counter_and_kernel_peak_can_exceed_limit(self):
        report = check_events(read_events(encode(self.rows)), 'combined', 512, self.result)
        self.assertEqual(report['payload_over_limit'], 25_408)
        self.assertEqual(report['retry_to_commit_s'], 1)
        self.assertEqual(report['task_identity_evidence'], 'response_ids_compared')
        self.assertEqual(report['disk_margins_bytes'], {'before_build': 1024, 'after_build': 1024})

    def test_declared_retry_alone_is_historical_only(self):
        for row in self.rows:
            if row['event'] != 'quota_retry':
                row.pop('same_task', None)
        self.reject('quota.rejection.same_task')
        del self.result['disk_preflight']
        report = check_events(self.rows, 'combined', 512, self.result, historical=True)
        self.assertEqual(report['task_identity_evidence'], 'driver_declaration_only')

    def test_missing_poll_identity_including_intermediate_response(self):
        for state in ('failed', 'queued', 'committed'):
            with self.subTest(state=state):
                self.rows, self.result = sample()
                failed = self.row('poll', 'commit')
                if state == 'queued':
                    self.rows.insert(self.rows.index(failed), dict(failed, state=state))
                poll = next(r for r in self.rows if r.get('state') == state)
                del poll['same_task']
                self.reject('quota.poll.same_task')

    def test_preflight_below_bound_despite_claimed_pass(self):
        for phase, key in (('before_build', 'initial_free'), ('after_build', 'free_after_build')):
            for disk in ('runner', 'docker'):
                with self.subTest(phase=phase, disk=disk):
                    self.rows, self.result = sample()
                    check = self.result['disk_preflight'][phase]
                    check['free'][disk] = self.result[key][disk] = check['required']
                    self.reject('disk.' + phase + '.space')

    def test_missing_or_underreported_disk_checks(self):
        del self.result['disk_preflight']['after_build']
        self.reject('disk.phases')
        self.rows, self.result = sample()
        self.result['disk_preflight']['before_build']['required'] -= 1
        self.reject('disk.before_build.required')
        self.rows, self.result = sample()
        self.result['free_after_build']['docker'] -= 1
        self.reject('disk.after_build.free.docker')
        self.rows, self.result = sample()
        self.row('sample')['free']['docker'] = 1
        self.reject('disk.minimum.docker')

    def test_twelve_objects_require_512_mib_each(self):
        self.rows, self.result = sample('file', 1024)
        self.row('fixture')['asset_bytes_each'] -= 1
        with self.assertRaisesRegex(Reject, 'fixture.asset_bytes_each'):
            check_events(self.rows, 'file', 1024, self.result)

    def test_truncated_multipart_even_if_client_and_server_sizes_agree(self):
        self.row('bytes_sent').update(expected=8_598_837_400, multipart_bytes=8_598_837_400)
        self.row('http', 'upload')['sent'] = 8_598_837_400
        self.reject('multipart.expected')

    def test_same_size_different_fixture(self):
        self.row('fixture')['asset_ledger'] = '0' * 64
        self.reject('fixture.asset_ledger')

    def test_second_upload_even_without_second_fixture(self):
        self.rows.append(dict(self.row('http', 'upload'), stage='commit'))
        self.reject('upload.repeated')

    def test_commit_without_observed_failure(self):
        self.rows.remove(self.row('poll', 'commit'))
        self.reject('commit.sequence')

    def test_wrong_quota_or_task_or_incomplete_rollback(self):
        for event, key, value, expected in (
            ('quota_rejection', 'limit', 8_589_934_591, 'quota.rejection.limit'),
            ('quota_rejection', 'reason', 'RESOURCE_BUSY', 'quota.rejection.reason'),
            ('quota_rejection', 'after', dict(counts(0), links=1), 'quota.after.links'),
            ('quota_baseline', 'before', dict(counts(0), objects=False), 'quota.before.objects'),
            ('quota_retry', 'same_task', False, 'quota.retry.same_task'),
            ('quota_retry', 'limit', 13 << 30, 'quota.retry.limit'),
        ):
            with self.subTest(event=event, key=key):
                self.rows, self.result = sample()
                self.row(event)[key] = value
                self.reject(expected)

    def test_retry_before_rejection(self):
        a, b = (self.rows.index(self.row(key)) for key in ('quota_rejection', 'quota_retry'))
        self.rows[a], self.rows[b] = self.rows[b], self.rows[a]
        self.reject('commit.sequence')

    def test_missing_intermediate_object_check(self):
        self.rows.remove(self.row('object_check'))
        self.reject('object_check.coverage')

    def test_canonical_mismatch(self):
        self.row('truth')['counts']['versions'] -= 1
        self.reject('truth.counts.versions')

    def test_unchanged_offline_contains_an_object(self):
        self.row('verified_offline', 'offline_unchanged_readback')['counts']['objects'] = 1
        self.reject('offline_unchanged_readback.objects')

    def test_startup_retries_and_observed_disk_peak_are_distinct_from_gate_failures(self):
        self.rows.append(dict(event='http', stage='startup', sent=0, status=502))
        report = check_events(self.rows, 'combined', 512, self.result)
        self.assertEqual(report['startup_502'], 1)
        self.assertEqual(report['disk_peak_stage'], 'startup')
        self.result['observed_disk_delta']['runner'] -= 1
        self.reject('samples.disk')

    def test_oom_in_sample_despite_clean_summary(self):
        self.row('sample')['memory_events']['oom_kill'] = 1
        self.reject('memory.oom_kill')

    def test_cross_stage_evidence(self):
        self.row('quota_retry')['stage'] = 'confirm'
        with self.assertRaisesRegex(Reject, 'stage.misplaced'):
            read_events(encode(self.rows))


class ArchiveJobs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.actions = dict(databaseId=21, attempt=3, headSha=PINS['harness'], status='completed',
                            headBranch='codex/reader-archives-' + PINS['source'][:12], event='push',
                            conclusion='success', workflowName='Additional Reader capacity experiment', jobs=[])
        for profile in ('combined', 'count', 'file'):
            for tier in (512, 1024):
                name = f'sample ({profile}, {tier})'
                self.actions['jobs'].append(dict(name=name, databaseId=len(self.actions['jobs']) + 1,
                                                 status='completed', conclusion='success'))
                d = self.root / f'extra-{profile}-{tier}-3'
                p = d / 'candidate'
                p.mkdir(parents=True)
                meta = dict(profile=profile, tier=tier, run='21', attempt='3', source=PINS['source'],
                            harness=PINS['harness'], status='passed', tree_sha256=TREE,
                            evidence_version='expanded-archive-v2', branch=self.actions['headBranch'])
                rows, result = sample(profile, tier)
                (d / 'run.json').write_text(json.dumps(meta), encoding='utf-8')
                (p / 'inputs.json').write_text(json.dumps(dict(manifest=MANIFEST, files=1, tree_sha256=TREE)),
                                               encoding='utf-8')
                (p / 'result.json').write_text(json.dumps(result), encoding='utf-8')
                (p / 'events.jsonl').write_bytes(encode(rows))

    def test_complete_six_without_login_artifacts(self):
        report = audit(self.actions, self.root, **PINS)
        self.assertEqual(len(report['archive_jobs']), 6)
        self.assertEqual([r['zip_bytes'] for r in report['archive_jobs']],
                         [8_598_837_227] * 2 + [4_303_789_931] * 2 + [6_442_455_923] * 2)

    def test_wrong_push_branch_conclusion_or_extra_jobs(self):
        for key, value in (('event', 'workflow_dispatch'), ('headBranch', 'codex/reader-extra-bb7e18eebe'),
                           ('conclusion', 'failure')):
            with self.subTest(key=key), self.assertRaisesRegex(Reject, 'actions.' + key):
                audit({**self.actions, key: value}, self.root, **PINS)
        self.actions['jobs'].append(dict(name='sample (users, 512)'))
        with self.assertRaisesRegex(Reject, 'actions.six_jobs'):
            audit(self.actions, self.root, **PINS)

    def test_no_downgrade_by_hiding_version_or_reusing_old_harness(self):
        meta = self.root / 'extra-combined-512-3' / 'run.json'
        doc = json.loads(meta.read_bytes())
        del doc['evidence_version']
        meta.write_text(json.dumps(doc), encoding='utf-8')
        with self.assertRaisesRegex(Reject, 'run.evidence_version'):
            audit(self.actions, self.root, **PINS)
        with self.assertRaisesRegex(Reject, 'historical.pins'):
            audit(dict(self.actions, headSha=HISTORICAL_HARNESS), self.root, **dict(PINS, harness=HISTORICAL_HARNESS))

    def test_partial_download_despite_six_successful_jobs(self):
        with self.assertRaisesRegex(Reject, 'extra-combined-512-3.FileNotFoundError'):
            audit(self.actions, self.root / 'absent', **PINS)
        (self.root / 'extra-file-1024-3' / 'candidate' / 'events.jsonl').unlink()
        with self.assertRaisesRegex(Reject, 'extra-file-1024-3.FileNotFoundError'):
            audit(self.actions, self.root, **PINS)

    def test_wrong_attempt_or_revision(self):
        for key, wrong in (('source', '0' * 40), ('harness', '1' * 40), ('run', 22), ('attempt', 1)):
            with self.subTest(key=key), self.assertRaises(Reject):
                audit(self.actions, self.root, **{**PINS, key: wrong})

    def test_stale_artifact_in_current_job(self):
        meta = self.root / 'extra-combined-512-3' / 'run.json'
        doc = json.loads(meta.read_bytes())
        meta.write_text(json.dumps(dict(doc, attempt='2')), encoding='utf-8')
        with self.assertRaisesRegex(Reject, 'run.attempt'):
            audit(self.actions, self.root, **PINS)

    def test_missing_or_duplicate_job(self):
        job = self.actions['jobs'].pop()
        with self.assertRaisesRegex(Reject, 'extra-file-1024-3.job'):
            audit(self.actions, self.root, **PINS)
        self.actions['jobs'].extend([job, job])
        with self.assertRaisesRegex(Reject, 'extra-file-1024-3.job'):
            audit(self.actions, self.root, **PINS)

    def test_failed_job_despite_successful_receipts(self):
        self.actions['jobs'][0]['conclusion'] = 'failure'
        with self.assertRaisesRegex(Reject, 'job.conclusion'):
            audit(self.actions, self.root, **PINS)

    def test_mismatched_prefix_despite_matching_final_digests(self):
        p = self.root / 'extra-combined-1024-3' / 'candidate' / 'events.jsonl'
        rows = read_events(p.read_bytes())
        first = next(r for r in rows if r['event'] == 'object_check')
        first['prefix_sha256'] = 'f' * 64
        p.write_bytes(encode(rows))
        with self.assertRaisesRegex(Reject, 'extra-combined-1024-3.checkpoints'):
            audit(self.actions, self.root, **PINS)

    def test_changed_manifest_with_unchanged_tree_field(self):
        p = self.root / 'extra-combined-512-3' / 'candidate' / 'inputs.json'
        p.write_text(json.dumps(dict(manifest={'other': 'a' * 64}, files=1, tree_sha256=TREE)), encoding='utf-8')
        with self.assertRaisesRegex(Reject, 'inputs.digest'):
            audit(self.actions, self.root, **PINS)
