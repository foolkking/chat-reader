"""Isolated Linux cgroup only. No credentials or backup bytes leave this container."""
import json,sys,os,time,secrets,traceback
from pathlib import Path
import psycopg
from core_backup.capture import capture, CORE, EXCLUDED, changes, messages, slot_status
from core_backup.storage import Store, require

base = Path('/tmp/lab-capture')
name = 'test_window'
admin = 'host=127.0.0.1 dbname=chat_reader user=postgres connect_timeout=5'
dsn = 'host=127.0.0.1 dbname=chat_reader user=reader_backup connect_timeout=5'

def snapshot():
    with psycopg.connect(admin,autocommit=True) as db:
        return list(db.execute('''SELECT (SELECT count(*) FROM task_execution_controls WHERE finished_at IS NULL),
            (SELECT count(*) FROM imports WHERE status IN ('queued','processing')),
            (SELECT count(*) FROM background_jobs WHERE status IN ('queued','processing')),
            (SELECT count(*) FROM messages), (SELECT count(*) FROM message_versions)''').fetchone())

def main():
    assert os.getuid()!=0 and Path('/sys/fs/cgroup/memory.swap.max').read_text().strip()=='0'
    mode=sys.argv[1];assert mode in ('initial','active','after')
    os.umask(0o077)
    if mode=='initial':
        from scripts.database_roles import prepare, ROLES
        from core_backup.provision import provision
        base.mkdir(mode=0o700);(base/'sealed').mkdir(mode=0o700)
        (base/'key').write_bytes(secrets.token_bytes(32))
        with psycopg.connect(admin,autocommit=True) as db:
            prepare(db, {r:secrets.token_urlsafe(32) for r in ROLES},adopt=True)
            provision(db,name,secrets.token_urlsafe(32))
    store=Store(base/'sealed',name,(base/'key').read_bytes())
    _,previous=store.latest(); assert (previous is None)==(mode=='initial')
    pre=snapshot(); start=time.monotonic()
    point=capture(dsn,store,Path('/data/assets'))
    elapsed=time.monotonic()-start;post=snapshot(); _,sealed=store.latest()
    store.check(sealed,deep=True)
    assert set(sealed['base'])==CORE and not CORE & EXCLUDED and sealed['end']==point['end']
    if previous:
        assert previous['prior'] and point['prior']==previous['end'] and previous['base']==point['base']
        assert sealed['segments'][:-1]==previous['segments'] and previous['start']==point['start']
    frames=0;cursor=point['start']
    for seg in sealed['segments']:
        assert cursor==seg['start'];cursor=seg['end']
        frames+=sum(1 for _ in changes(messages(store,seg['blocks']),sealed['schema'],seg['start'],seg['end']))
    assert cursor==sealed['end']
    with psycopg.connect(dsn, autocommit=True) as db:
        assert db.execute('select current_user').fetchone()==('reader_backup',)
        assert slot_status(db,name)[0]==sealed['end']
    print(json.dumps(dict(ok=True,generation=point['generation'],segments=len(sealed['segments']),pre=pre,post=post,objects=len(sealed['assets']),
         tables=len(sealed['base']),bytes_written=store.written,frames=frames,elapsed_s=round(elapsed,5))))
try:main()
except Exception as exc:
    print(json.dumps(dict(ok=False,error_type=type(exc).__name__,at=[Path(f.filename).name+':'+str(f.lineno)for f in traceback.extract_tb(exc.__traceback__)[-4:]])))
    raise SystemExit(1) from None
