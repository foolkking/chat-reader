import json, os, pathlib, secrets, socket, subprocess, sys, time, urllib.request
from tempfile import mkdtemp

P=pathlib.Path
# Explicitly disposable, local-only Windows acceptance fixture. No personal profile or credentials.
source=P(__file__).resolve().parent
def directory(name):
    p=P(os.environ['REPLAY_'+name]).resolve(strict=True); assert p.is_dir(),name; return p
root=directory('TEMP'); allowed=[P(r"E:\chat-reader-temp").resolve(),(P.home()/'Desktop'/'wkkk').resolve()]
assert any(base in root.parents for base in allowed), 'Use a task subdirectory under an approved temp root.'
assert os.name=='nt' and socket.gethostbyname('localhost')=='127.0.0.1'
for key,version in [('OLD','0.3.9'),('NEW','0.3.10')]:
    extension=directory(key); manifest=json.loads((extension/'manifest.json').read_bytes()); assert manifest['version']==version
    assert manifest['host_permissions']==['http://127.0.0.1:18792/*','https://chatgpt.com/*'] and (extension/'config.js').read_text().strip()=='globalThis.READER_ORIGIN="http://127.0.0.1:18792";'
api=directory('READER')/'apps'/'api';pg=directory('PG');assert (api/'alembic.ini').is_file()
node=P(os.environ['REPLAY_NODE']).resolve(strict=True); edge=P(os.environ['REPLAY_EDGE']).resolve(strict=True); directory('PLAYWRIGHT')
d=P(mkdtemp(prefix='accept-',dir=root))
for port in [18791,18792]:
    with socket.socket() as s:s.bind(("127.0.0.1",port))
password=secrets.token_urlsafe(26);pw=d/"setup.pass";pw.write_bytes((password+"\n").encode())
base="http://127.0.0.1:18792"
env=dict(os.environ,TEMP=str(d),TMP=str(d),APP_ENV="test",DATABASE_URL=f"postgresql+psycopg://readerlab:{password}@127.0.0.1:18791/postgres",
    PYTHONDONTWRITEBYTECODE="1",PYTHONPATH=str(api)+os.pathsep+str(source),AUTH_ENABLED="true",AUTH_COOKIE_SECURE="false",
    PUBLIC_WEB_BASE_URL=base,CORS_ORIGINS=base,AUTH_SESSION_SECRET=secrets.token_hex(32),ATTACHMENT_CURSOR_SECRET=secrets.token_hex(32),
    ADMIN_EMAIL="readerlab@example.test",ADMIN_PASSWORD=secrets.token_urlsafe(32),READER_EXTENSION_IDS="gihbiofiiflkckcmomddkkjkoifkddfi",
    BATCH_LAB=str(d),IMPORT_COMMIT_INLINE="false")
for k in ["IMPORT","ASSET","EXPORT","OFFLINE"]:
    f=d/k.lower();f.mkdir();env[k+"_STORAGE_DIR"]=str(f)
children=[]
def run(name,args,cwd,timeout=180):
    with (d/(name+".log")).open("wb") as log:
        rc=subprocess.run(list(map(str,args)),cwd=cwd,env=env,stdout=log,stderr=log,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW).returncode
    print(name,rc,flush=True);assert rc==0,name
def start(name,args):
    f=(d/(name+".log")).open("wb");children.append((subprocess.Popen(args,cwd=api,env=env,stdout=f,stderr=f,creationflags=subprocess.CREATE_NO_WINDOW),f))
pg_live=False
print(d,flush=True)
try:
    run("init",[pg/"initdb","-D",d/"pg","-U","readerlab","--auth=scram-sha-256","--encoding=UTF8","--locale=C","--pwfile="+str(pw)],d);pw.unlink()
    run("pg-start",[pg/"pg_ctl","-D",d/"pg","-l",d/"postgres.log","-o","-h 127.0.0.1 -p 18791 -c shared_buffers=32MB","-w","start"],d);pg_live=True
    run("migrate",[sys.executable,"-B","-m","alembic","upgrade","head"],api)
    run("owner",[sys.executable,"-B","-m","scripts.owner_auth","ensure-configured"],api)
    start("api",[sys.executable,"-B","-m","uvicorn","lab_api:app","--host","127.0.0.1","--port","18792","--no-access-log"])
    for _ in range(65):
        try:
            if urllib.request.urlopen(base+"/api/health",timeout=2).status==200:break
        except OSError:pass
        time.sleep(1)
    else:raise RuntimeError("API did not start")
    start("worker",[sys.executable,"-B","-m","app.workers.import_worker"])
    run("browser",[node,source/"batch-browser.cjs"],d,timeout=650)
    assert json.loads((d/"result.json").read_bytes())["nextUpdate"]=="appended"
finally:
    pw.unlink(missing_ok=True)
    for child,log in reversed(children):
        if child.poll() is None:child.terminate();child.wait(20)
        log.close()
    if pg_live:run("pg-stop",[pg/"pg_ctl","-D",d/"pg","-m","fast","-w","stop"],d)
