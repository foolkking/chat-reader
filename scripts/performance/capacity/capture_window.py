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


import threading,functools,contextlib,importlib
cap=importlib.import_module('core_backup.capture')
clock=time.monotonic();done=threading.Event()
def event(stage, **payload):
    print(json.dumps({'timeline':stage,'sample_ns':time.monotonic_ns(),'at':round(time.monotonic()-clock,4),'cpu':round(time.process_time(),4),**payload}),flush=True)
def watch():
    while not done.wait(3):
        try:
            with psycopg.connect(admin,autocommit=True) as c:
                c.execute('SET default_transaction_read_only=on')
                rows=c.execute("""SELECT CASE WHEN usename='reader_backup' THEN 'backup' ELSE 'other' END,
                  backend_type,state,wait_event_type,wait_event,count(*),
                  floor(extract(epoch from max(clock_timestamp()-xact_start)))::int,
                  max(cardinality(pg_blocking_pids(pid))) FROM pg_stat_activity
                  WHERE datname=current_database() AND pid<>pg_backend_pid() AND (state<>'idle' OR usename='reader_backup')
                  GROUP BY 1,2,3,4,5 ORDER BY 1,2,3,4,5""").fetchall()
                event('waits',groups=rows)
        except Exception as ex:
            event('observer_error',kind=type(ex).__name__)
            return

def wrap(obj,key):
    prior=getattr(obj,key)
    @functools.wraps(prior)
    def measured(*a,**kw):
        event(key+'+')
        v=prior(*a,**kw)
        event(key+'-')
        return v
    setattr(obj,key,measured)
for k in ('catalog','delta','copy_baseline','acknowledge','copy_assets','publication'):wrap(cap,k)
for k in ('prepare','publish','check'):wrap(Store,k)
old=cap.cut
@contextlib.contextmanager
def traced(*a,**kw):
    event('cut+')
    with old(*a,**kw) as v:
        event('snapshot_ready')
        yield v
    event('cut-')
cap.cut=traced
event('ready')
thread=threading.Thread(target=watch,daemon=True);thread.start()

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
    event("snapshot_before");pre=snapshot(); start=time.monotonic()
    point=capture(dsn,store,Path('/data/assets'))
    event("captured");elapsed=time.monotonic()-start;post=snapshot(); _,sealed=store.latest()
    store.check(sealed,deep=True)
    assert set(sealed['base'])==CORE and not CORE & EXCLUDED and sealed['end']==point['end']
    if previous:
        assert previous['prior'] and point['prior']==previous['end'] and previous['base']==point['base']
        assert sealed['segments'][:-1]==previous['segments'] and previous['start']==point['start']
    event("verify_frames");frames=0;cursor=point['start']
    for seg in sealed['segments']:
        assert cursor==seg['start'];cursor=seg['end']
        frames+=sum(1 for _ in changes(messages(store,seg['blocks']),sealed['schema'],seg['start'],seg['end']))
    assert cursor==sealed['end']
    with psycopg.connect(dsn, autocommit=True) as db:
        assert db.execute('select current_user').fetchone()==('reader_backup',)
        assert slot_status(db,name)[0]==sealed['end']
    done.set();thread.join(2);event("done")
    print(json.dumps(dict(ok=True,generation=point['generation'],segments=len(sealed['segments']),pre=pre,post=post,objects=len(sealed['assets']),
         tables=len(sealed['base']),bytes_written=store.written,frames=frames,elapsed_s=round(elapsed,5))))
try:main()
except Exception as exc:
    print(json.dumps(dict(ok=False,error_type=type(exc).__name__,at=[Path(f.filename).name+':'+str(f.lineno)for f in traceback.extract_tb(exc.__traceback__)[-4:]])))
    raise SystemExit(1) from None
