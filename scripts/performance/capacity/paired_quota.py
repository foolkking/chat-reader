"""Repeat the original combined experiment for two independently pinned application sources."""
import json
import os
from pathlib import Path
from run_matrix import case, check_host, docker_config, now, write
from truth import check

def main():
    root = check_host()
    tier = int(os.environ['TIER'])
    check(tier in (512, 1024) and os.environ['READER_EXTRA']=='combined', 'workload')
    out = root / f'quota-pair-{tier}'
    out.mkdir(mode=0o700)
    order = ['v84', 'v85'] if tier == 512 else ['v85', 'v84']
    plans = {'v84': (root/'v84', 'c5a531ff0db23b7992aecc3413136fbfd6279379', 'cc98dd5d7d64ebbe037fe59da7fba6e641627e2eca13625ce8011b30fd7c2bff'),
             'v85': (Path(os.environ['GITHUB_WORKSPACE']).resolve(strict=True), '4076ed7e7bf735375c95453ba6ea744e48a81f1c', 'baa567b193006097b88a4bb75374f57810eb05472039bfb7d82f7e5b750fcc92')}
    receipt = dict(start=now(), tier=tier, run=os.environ['GITHUB_RUN_ID'], attempt=os.environ['GITHUB_RUN_ATTEMPT'],
                   harness=os.environ['GITHUB_SHA'], order=order, observed={})
    try:
        config = docker_config()
        storage = {'runner':root, 'docker':Path(config['DockerRootDir'])}
        for label in order:
            dest = out/label
            dest.mkdir(mode=0o700)
            source, revision, digest = plans[label]
            r = case(root, dest, storage, 'candidate', source, revision, tier, digest,
                     compact_archive=tier == 512, measure_sql=True)
            check(r['status']=='passed', 'full_workload_failed')
            e = [json.loads(line) for line in (dest/'candidate/events.jsonl').read_text().splitlines()]
            def only(kind):
                value, = [x for x in e if x['event']==kind]
                return value
            q = only('quota_rejection')
            check(q['reason']=='ACCOUNT_STORAGE_EXCEEDED' and q['limit']==8<<30 and q['payload']==8589960000,'quota.boundary')
            check(q['after']==only('quota_baseline')['before'] and len(q['after'])==9 and not any(q['after'].values()),'quota.leak')
            check(only('quota_retry')['same_task'] and only('quota_retry')['limit']==12<<30, 'quota.repeat')
            check(only('fixture')['turns']==22500 and only('fixture')['unique_assets']==22500, 'fixture.shape')
            check(r['input_bytes']==8598837227 and r['input_sha256']=='fe44dab9d93c2e764e27833654511cbf420c964c0033681e0bc91bdb2e5bddec', 'fixture.digest')
            check(r['final_sample']['memory_events']['oom']==0 and r['final_sample']['memory_events']['oom_kill']==0, 'oom')
            check(all(x['swap']==0 for x in e if x['event']=='sample'), 'swap')
            receipt['observed'][label] = dict(revision=revision, app=digest, elapsed=r['elapsed_s'],
                net_reject_s=q['seconds']-only('quota_baseline')['seconds'], business=only('truth')['business_sha256'])
            print(label,receipt['observed'][label],flush=True)
        results=receipt['observed']
        check(results['v84']['business']==results['v85']['business']=='4a2b12127aa0357a9c9f47cbbd739676982de459511cde99cf9b6630eb78602e','data.mismatch')
        receipt['verified']=True
    finally:
        write(out/'pair.json',dict(receipt,end=now()))

if __name__ == '__main__':
    main()
