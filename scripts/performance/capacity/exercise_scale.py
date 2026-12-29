"""Independent capacity experiment. Never a replacement for the release workloads."""
from functools import partial
import os
from pathlib import Path

from run_matrix import case, check_host, docker_config, now, write
from scale_input import PROFILES
from truth import check

SHA = 'e9ab98f8dc7df1b27ff9b39b50f94d398b1b8c1d'
TREE = 'baa567b193006097b88a4bb75374f57810eb05472039bfb7d82f7e5b750fcc92'


def main():
    root = check_host()
    tier, profile = int(os.environ['TIER']), os.environ['READER_EXTRA']
    check(tier in (512, 1024) and profile in (*PROFILES, 'users'), 'scenario')
    output = root / f'extra-{profile}-{tier}'
    output.mkdir(mode=0o700)
    source = Path(os.environ['GITHUB_WORKSPACE']).resolve(strict=True)
    receipt = dict(start=now(), source=SHA, harness=os.environ['GITHUB_SHA'], run=os.environ['GITHUB_RUN_ID'],
                   attempt=os.environ['GITHUB_RUN_ATTEMPT'], tier=tier, profile=profile)
    try:
        docker = receipt['docker'] = docker_config()
        storage = {'runner': root, 'docker': Path(docker['DockerRootDir'])}
        workload = None
        if profile == 'users':
            import resource
            import run_users
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            if soft < 2048:
                resource.setrlimit(resource.RLIMIT_NOFILE, (2048, hard))
            check(run_users.TARGETS[tier] in (100, 1000), 'control_changed')
            run_users.TARGETS[tier] = receipt['target_users'] = {512: 150, 1024: 1100}[tier]
            workload = partial(run_users.exercise, admission=True)
        result = case(root, output, storage, 'candidate', source, SHA, tier, TREE,
                      user_workload=workload, compact_archive=tier == 512 and workload is None,
                      measure_sql=workload is None)
        receipt['status'] = result['status']
        return int(result['status'] != 'passed')
    finally:
        write(output / 'run.json', dict(receipt, end=now()))


if __name__ == '__main__':
    raise SystemExit(main())
