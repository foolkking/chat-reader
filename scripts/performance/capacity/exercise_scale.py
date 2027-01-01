"""Independent capacity experiment. Never a replacement for the release workloads."""
import os
from pathlib import Path

from run_matrix import case, check_host, docker_config, now, write
from scale_input import PROFILES
from truth import check

SHA = '8756c87d29138476875a47d285db9817e073f0b6'
TREE = '856e7f2a3473c1e8b4c2215f686fa52ced130457c9909939b076b180c5626023'


def main():
    root = check_host()
    tier, profile = int(os.environ['TIER']), os.environ['READER_EXTRA']
    check(tier in (512, 1024) and profile in PROFILES, 'scenario')
    output = root / f'extra-{profile}-{tier}'
    output.mkdir(mode=0o700)
    source = Path(os.environ['GITHUB_WORKSPACE']).resolve(strict=True)
    receipt = dict(start=now(), source=SHA, harness=os.environ['GITHUB_SHA'], run=os.environ['GITHUB_RUN_ID'],
                   attempt=os.environ['GITHUB_RUN_ATTEMPT'], tier=tier, profile=profile,
                   branch=os.environ['GITHUB_REF_NAME'], tree_sha256=TREE, evidence_version='expanded-archive-v2')
    try:
        check(receipt['branch'] == 'codex/reader-archives-8756c87d2913' and os.environ['GITHUB_EVENT_NAME'] == 'push', 'branch')
        docker = receipt['docker'] = docker_config()
        storage = {'runner': root, 'docker': Path(docker['DockerRootDir'])}
        result = case(root, output, storage, 'candidate', source, SHA, tier, TREE,
                      user_workload=None, compact_archive=tier == 512, measure_sql=True)
        receipt['status'] = result['status']
        return int(result['status'] != 'passed')
    finally:
        write(output / 'run.json', dict(receipt, end=now()))


if __name__ == '__main__':
    raise SystemExit(main())
