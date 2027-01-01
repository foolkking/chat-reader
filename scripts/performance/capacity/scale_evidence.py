"""Offline audit of the six expanded archive jobs in reader-extra artifacts.

Pass the saved gh run view JSON, the download directory and independent pins.
Only metadata is read. No ZIP generation, service access or workflow dispatch.
Only the original driver can use the legacy identity declaration. All new
runs require six successful jobs and the actual comparison and disk evidence.
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

from truth import Reject, check, fields, loads, one


HISTORICAL_HARNESS = '55242261aea80ee9a032e9d019157c6bb9747956'
HISTORICAL_SOURCE = 'bb7e18eebedc410a2bd8dfc8f2bec83131e6882e'
HISTORICAL_TREE = '174cdc304c0dc90f51bf727284c5bba03729ac7141ab82efd4ccd00eae780a0a'
VERSION = 'expanded-archive-v2'
# Independent lower bounds from the six archive artifacts in 53106592441/1.
OBSERVED_PEAK = {'combined': 18_166_943_744, 'count': 9_576_288_256, 'file': 12_961_959_936}
BUILD_RESERVE = 3_827_367_936
FLOOR = 1536 << 20
PRIOR_UPLOAD_PEAK = 8_422_572_032


@dataclass(frozen=True)
class Archive:
    turns: int
    each: int
    size: int
    sha: str
    ledger: str
    business: str
    objects: str

    def receipt(self):
        return dict(turns=self.turns, messages=2 * self.turns, unique_assets=self.turns,
                    asset_bytes_each=self.each, asset_payload_bytes=self.turns * self.each,
                    zip_bytes=self.size, sha256=self.sha, asset_ledger=self.ledger)


# Input pins from 55242261's scale_input.py. The canonical and offline object
# digests agreed between both independent jobs per input in 53106592441/1.
ARCHIVES = {
    'combined': Archive(22_500, 381_776, 8_598_837_227,
                        'fe44dab9d93c2e764e27833654511cbf420c964c0033681e0bc91bdb2e5bddec',
                        '65bc485020f40244b948d39171b9505e00b6e3cc302932a7a6c2f22482e66f2c',
                        '4a2b12127aa0357a9c9f47cbbd739676982de459511cde99cf9b6630eb78602e',
                        '68a8b32d7bc8382c47b3bf115930e37516f8b1dbb9c41cfa5bef7e95210215ae'),
    'count': Archive(22_500, 190_888, 4_303_789_931,
                     '79283fc9164c57b04bd0c607707041dfdc4f9d47cf57fa5a70492eeae8f2d8da',
                     '5c86d0405563b5ac92bc3145afad34dc6ce84161e9185a75428ac314d6069a5e',
                     'bc77cbe031a72cee58a2100a7b39a492430b959f3e82f5f7d541b990f1a0b87a',
                     '181eee7425060fdbb145dd3bf432767c076dc1d7394536637412fcba87438285'),
    'file': Archive(12, 512 << 20, 6_442_455_923,
                    'b58f15a6f16ed384a0c75ca0f27dd8dd140eb3b201554981f47e619f7463de32',
                    'fcbeae3070432f199ad7ff3c9d8a890d0ccc50802801c0ebbad78f4bcd225030',
                    'a3682688ad01c23c5c31c58b1436553c2306e382793011749e95c1515f86da4c',
                    'f61e925c3f7e803a5d7fa71e2143008755b8ccb2d94baea131408d8fe17e9c85'),
}
STAGES = ('login upload analysis preview confirm commit canonical reader_first reader_locate search '
          'position attachments attachment_content_sample markdown canjson offline_initial_generate '
          'offline_initial_download offline_initial_readback offline_unchanged_generate '
          'offline_unchanged_download offline_unchanged_readback').split()
FOLLOWUP = ('reader_parallel_1_0 reader_parallel_4_1 reader_parallel_4_2 reader_parallel_1_3 '
            'archive_append_open archive_append_choices archive_append_review archive_append_commit '
            'archive_append_verify').split()


def counts(n):
    return dict(conversations=int(n > 0), messages=2 * n, versions=2 * n, source_refs=2 * n, links=n,
                attachments=n, objects=n, project_links=int(n > 0), headings=0)


def exact(row, expected, label):
    fields(row, expected, label)
    check(row.keys() == expected.keys(), label + '.keys')


def check_preflight(profile, result):
    checks = result['disk_preflight']
    check(set(checks) == {'before_build', 'after_build'}, 'disk.phases')
    margins = {}
    for phase, key, reserve in (('before_build', 'initial_free', BUILD_RESERVE),
                                ('after_build', 'free_after_build', 0)):
        label = 'disk.' + phase
        free = result[key]
        check(set(free) == {'runner', 'docker'} and all(type(v) is int for v in free.values()), label + '.devices')
        required = max(PRIOR_UPLOAD_PEAK, OBSERVED_PEAK[profile], 2 * ARCHIVES[profile].size) + FLOOR + reserve
        fields(checks[phase], dict(prior_peak=PRIOR_UPLOAD_PEAK, observed_peak=OBSERVED_PEAK[profile],
                                   build_reserve=reserve, floor=FLOOR, required=required, passed=True), label)
        exact(checks[phase]['free'], free, label + '.free')
        margins[phase] = min(free.values()) - required
        check(margins[phase] > 0, label + '.space')
    return margins


def check_commit(rows, profile, *, historical):
    # Manual retry resets attempt_count. Check the observed sequence instead.
    sequence = []
    for row in rows:
        event, stage = row['event'], row['stage']
        if event.startswith('quota_'):
            check(stage == ('confirm' if event == 'quota_baseline' else 'commit'), 'quota.stage')
            sequence.append((event, row))
        elif event == 'http' and stage == 'confirm':
            fields(row, dict(status=202), 'confirm')
            sequence.append(('accepted', row))
        elif event == 'poll' and stage == 'commit' and row['state'] in ('failed', 'committed'):
            sequence.append((row['state'], row))
    expected = ['accepted', 'committed']
    if profile == 'combined':
        expected = ['quota_baseline', 'accepted', 'failed', 'quota_rejection', 'quota_retry', 'committed']
    check([name for name, _ in sequence] == expected, 'commit.sequence')
    events = dict(sequence)
    spec = ARCHIVES[profile]
    fields(events['committed'], dict(processed=2 * spec.turns), 'commit')
    if profile != 'combined':
        return {}
    baseline, rejection, retry = (events[k] for k in ('quota_baseline', 'quota_rejection', 'quota_retry'))
    exact(baseline['before'], counts(0), 'quota.before')
    exact(rejection['after'], counts(0), 'quota.after')
    fields(rejection, dict(reason='ACCOUNT_STORAGE_EXCEEDED', limit=8 << 30,
                           payload=spec.turns * spec.each), 'quota.rejection')
    # The historical driver logged a constant. Its receipt cannot establish ID comparison.
    if not historical:
        fields(rejection, dict(same_task=True), 'quota.rejection')
        for row in rows:
            if row['event'] == 'poll' and row['stage'] == 'commit':
                fields(row, dict(same_task=True), 'quota.poll')
    fields(retry, dict(limit=12 << 30, status='queued', same_task=True), 'quota.retry')
    return dict(task_identity_evidence='driver_declaration_only' if historical else 'response_ids_compared',
                payload_over_limit=rejection['payload'] - rejection['limit'],
                rejection_s=round(rejection['seconds'] - baseline['seconds'], 4),
                retry_to_commit_s=round(events['committed']['seconds'] - retry['seconds'], 4))


def check_events(rows, profile, tier, result, *, historical=False):
    spec = ARCHIVES[profile]
    n = spec.turns

    def select(kind, stage=None):
        return [r for r in rows if r['event'] == kind and (stage is None or r['stage'] == stage)]

    def single(kind, stage=None):
        return one(select(kind, stage), kind + '.cardinality')

    start = single('start')
    fields(start, dict(memory_bytes=tier << 20, swap_bytes=0, quota_us=100000, period_us=100000), 'limits')
    fields(single('proof'), dict(effective_memory_bytes=tier << 20, account_capacity_bytes=8 << 30), 'proof')
    check(result.get('launch') == ('compact_web_pg4_old48' if tier == 512 else None), 'launch')
    samples = select('sample')
    check(samples and len(samples) == result['collector_including_log']['samples'], 'samples.count')
    for sample in [*samples, result['final_sample']]:
        fields(sample, dict(swap=0), 'sample')
        fields(sample['memory_events'], dict(oom=0, oom_kill=0), 'memory')
    check(max(s['peak'] for s in samples) == result['group_memory_peak'], 'samples.peak')
    initial_free = start['initial_free']['runner']
    lowest = min(samples, key=lambda r: r['free']['runner'])
    delta = max(0, initial_free - lowest['free']['runner'])
    check(delta == result['observed_disk_delta']['runner'], 'samples.disk')

    stages = STAGES + (['web_return'] if tier == 512 else FOLLOWUP)
    check(set(result['stage_stats']) == set(stages), 'stages.summary')
    markers = [(r['stage'], r['event']) for r in rows if r['event'] in ('stage_started', 'stage_finished')]
    check(markers == [(s, k) for s in stages for k in ('stage_started', 'stage_finished')], 'stages.order')
    for r in select('stage_finished'):
        fields(r, dict(completed=True), 'stage')
        duration = r['stage_seconds']
        check(type(duration) in (int, float) and math.isfinite(duration) and duration >= 0, 'stage.duration')
        fields(result['stage_stats'][r['stage']], dict(completed=True, seconds=r['stage_seconds']), 'summary')
    check(not select('guard_stop') and not select('memory_retry_loop'), 'guard')

    fields(single('fixture'), dict(stage='upload', **spec.receipt()), 'fixture')
    sent = single('bytes_sent')
    fields(sent, dict(stage='upload', multipart_bytes=sent['expected']), 'upload')
    # The fixed large.zip multipart envelope in probe.multipart adds 177 bytes.
    fields(sent, dict(expected=spec.size + 177), 'multipart')
    upload = single('http', 'upload')
    fields(upload, dict(status=201, sent=sent['expected']), 'upload.http')
    check([r for r in select('http') if r['sent'] >= spec.size] == [upload], 'upload.repeated')
    check(sum(r['state'] == 'READY' for r in select('poll', 'analysis')) == 1, 'analysis')
    summary = check_commit(rows, profile, historical=historical)
    if not historical:
        summary['disk_margins_bytes'] = check_preflight(profile, result)
        for disk in ('runner', 'docker'):
            start_free = start['initial_free'][disk]
            minimum = min(start_free, *(s['free'][disk] for s in samples))
            check(minimum >= FLOOR and minimum == result['disk_free_min'][disk]
                  and start_free - minimum == result['observed_disk_delta'][disk], 'disk.minimum.' + disk)
            check(result['final_sample']['free'][disk] == samples[-1]['free'][disk], 'disk.final.' + disk)
    check(lowest['stage'] in ['startup', *stages], 'samples.stage')
    summary.update(disk_peak_stage=lowest['stage'] if delta else None, initial_free_bytes=initial_free,
                   startup_502=sum(r['status'] == 502 for r in select('http', 'startup')))
    truth = single('truth')
    fields(truth, dict(stage='canonical', business_sha256=spec.business), 'truth')
    exact(truth['counts'], counts(n), 'truth.counts')

    # Both readers emit a checkpoint for every 256 objects and the last partial group.
    checkpoints = [*range(256, n, 256), n]
    prefixes = sha256()
    for name, stage, digest in (('pg_check', 'canonical', spec.business),
                                ('object_check', 'offline_initial_readback', spec.objects)):
        records = select(name)
        check([r['objects'] for r in records] == checkpoints, name + '.coverage')
        for r, i in zip(records, checkpoints, strict=True):
            units = dict(messages=2 * i) if name == 'pg_check' else dict(byte_size=i * spec.each)
            fields(r, dict(stage=stage, **units), name)
            check(re.fullmatch('[a-f0-9]{64}', r['prefix_sha256']), name + '.digest')
            prefixes.update(r['prefix_sha256'].encode('ascii'))
        fields(records[-1], dict(prefix_sha256=digest), name)
    summary['checkpoints_sha256'] = prefixes.hexdigest()

    for stage, expected in (('attachments', dict(attachments=n, references=n)),
                            ('markdown', dict(messages=2 * n, placeholders=n)),
                            ('canjson', dict(messages=2 * n, attachments=n, references=n, records=6 * n + 2))):
        exact(single('readback', stage)['counts'], expected, stage)
    sample = select('readback', 'attachment_content_sample')
    check(len(sample) == 3 and all(r['byte_size'] == spec.each for r in sample), 'attachments.sample')
    check(len(select('verified_offline')) == 2, 'offline.cardinality')
    for kind, changed in (('initial', 1), ('unchanged', 0)):
        label = 'offline_' + kind
        size = single('readback', label + '_download')['byte_size']
        check(type(size) is int and size > 0, 'offline.empty')
        summary[label + '_bytes'] = size
        exact(single('verified_offline', label + '_readback')['counts'],
              dict(conversations=changed, messages=2 * n * changed, references=n * changed,
                   objects=n * changed, revision=1), label + '_readback')
    return summary


def read_events(raw):
    rows = []
    active = None
    previous = None
    last = 0
    for line in raw.splitlines():
        row = loads(line)
        now = row['seconds']
        check(type(now) in (int, float) and math.isfinite(now) and now >= last, 'events.clock')
        last = now
        # The watchdog can take samples between stages or before stage_started.
        if row['event'] == 'stage_started':
            check(active is None, 'stage.nested')
            active = row['stage']
        elif row['event'] == 'pg_activity' and active is None:
            # run_matrix.case samples the database after execute(), before web_return.
            check(row['stage'] == (previous or 'startup'), 'database.stage')
        elif row['event'] != 'sample':
            check(row['stage'] == (active or ('startup' if previous is None else None)), 'stage.misplaced')
        if row['event'] == 'stage_finished':
            previous, active = active, None
        rows.append(row)
    check(active is None, 'stage.unfinished')
    return rows


def audit_case(directory, profile, tier, *, run, attempt, source, harness, tree):
    spec = ARCHIVES[profile]
    meta = loads((directory / 'run.json').read_bytes())
    fields(meta, dict(run=str(run), attempt=str(attempt), profile=profile, tier=tier, source=source,
                      harness=harness, status='passed'), 'run')
    historical = harness == HISTORICAL_HARNESS
    if not historical:
        fields(meta, dict(evidence_version=VERSION, branch='codex/reader-archives-' + source[:12],
                          tree_sha256=tree), 'run')
    path = directory / 'candidate'
    inputs = loads((path / 'inputs.json').read_bytes())
    manifest = inputs['manifest']
    fields(inputs, dict(files=len(manifest), tree_sha256=tree), 'inputs')
    check(all(re.fullmatch('[0-9a-f]{64}', h) and '\n' not in p and '\r' not in p
              for p, h in manifest.items()), 'inputs.manifest')
    content = ''.join(f'{h}  {p}\n' for p, h in sorted(manifest.items())).encode()
    check(manifest and sha256(content).hexdigest() == tree, 'inputs.digest')
    raw = (path / 'result.json').read_bytes()
    result = loads(raw)
    fields(result, dict(variant='candidate', revision=source, tree_sha256=tree, source_files=len(manifest),
                        tier_mib=tier, vcpu=1, swap=0, input_sha256=spec.sha, input_bytes=spec.size,
                        status='passed', removed_own_container=True, removed_workspace=True), 'result')
    fields(result['before_cleanup'], dict(OOMKilled=False, has_runtime_error=False), 'cleanup')
    fields(result['process_errors'], dict(exceptions=[], signals=[]), 'process')
    events = (path / 'events.jsonl').read_bytes()
    rows = read_events(events)
    summary = check_events(rows, profile, tier, result, historical=historical)
    elapsed = result['elapsed_s']
    check(type(elapsed) in (int, float) and math.isfinite(elapsed) and elapsed >= rows[-1]['seconds'], 'elapsed')
    return dict(profile=profile, mib=tier, zip_bytes=spec.size, elapsed_s=result['elapsed_s'],
                memory_peak=result['group_memory_peak'], disk_delta=result['observed_disk_delta']['runner'],
                result_sha256=sha256(raw).hexdigest(), events_sha256=sha256(events).hexdigest(), **summary)


def audit(actions, artifacts, *, run, attempt, source, harness, tree):
    check(run > 0 and attempt > 0 and re.fullmatch('[0-9a-f]{64}', tree) and
          all(re.fullmatch('[0-9a-f]{40}', rev) for rev in (source, harness)), 'pins')
    fields(actions, dict(databaseId=run, attempt=attempt, headSha=harness, status='completed',
                         workflowName='Additional Reader capacity experiment'), 'actions')
    check(source != harness, 'pins.child')
    if harness == HISTORICAL_HARNESS:
        check((source, tree) == (HISTORICAL_SOURCE, HISTORICAL_TREE), 'historical.pins')
        fields(actions, dict(headBranch='codex/reader-extra-bb7e18eebe'), 'historical')
    else:
        fields(actions, dict(conclusion='success', event='push', headBranch='codex/reader-archives-' + source[:12]),
               'actions')
    cases = []
    for profile in ARCHIVES:
        previous_digest = None
        for tier in (512, 1024):
            label = f'extra-{profile}-{tier}-{attempt}'
            name = f'sample ({profile}, {tier})'
            job = one([j for j in actions['jobs'] if j['name'] == name], label + '.job')
            fields(job, dict(status='completed', conclusion='success'), label + '.job')
            jid = job['databaseId']
            check(type(jid) is int and jid > 0 and all(c['job'] != jid for c in cases), label + '.id')
            try:
                case = audit_case(artifacts / label, profile, tier, run=run, attempt=attempt,
                                  source=source, harness=harness, tree=tree)
            except Reject as exc:
                raise Reject(label + '.' + exc.code) from None
            except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
                raise Reject(label + '.' + type(exc).__name__) from None
            check(previous_digest is None or case['checkpoints_sha256'] == previous_digest, label + '.checkpoints')
            previous_digest = case['checkpoints_sha256']
            cases.append(dict(job=jid, **case))
    if harness != HISTORICAL_HARNESS:
        check(len(actions['jobs']) == len(cases), 'actions.six_jobs')
    return dict(run=run, attempt=attempt, source=source, harness=harness, tree=tree,
                workflow_conclusion=actions['conclusion'], archive_jobs=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--actions', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    for name in ('run', 'attempt'):
        parser.add_argument('--' + name, type=int, required=True)
    for name in ('source', 'harness', 'tree'):
        parser.add_argument('--' + name, required=True)
    args = vars(parser.parse_args())
    try:
        args['actions'] = loads(args['actions'].read_bytes())
        print(json.dumps(audit(**args), indent=2))
    except (Reject, OSError, ValueError, KeyError, TypeError) as exc:
        print('Incomplete or invalid archive evidence', exc.code if isinstance(exc, Reject) else type(exc).__name__,
              file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
