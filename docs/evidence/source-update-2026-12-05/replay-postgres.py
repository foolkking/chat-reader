"""Replay unchanged API assertions using explicitly disposable PostgreSQL, not production."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

repo = Path(__file__).resolve().parents[3]
tests = repo / "apps/api/tests"
out = Path(sys.argv[1]).resolve()
approved = [Path(r"E:\chat-reader-temp"), Path(r"C:\Users\86182\Desktop\wkkk")]
assert os.environ.get("READER_SOURCE_REPLAY_DISPOSABLE") == "1", "Explicit disposable PostgreSQL required"
assert os.environ.get("DATABASE_URL", "").startswith(("postgresql://", "postgresql+psycopg://"))
if os.name == "nt":
    assert any(out.is_relative_to(root) and out != root for root in approved)
out.mkdir()  # Never overwrite another run.
source = (tests / "test_auth.py").read_text(encoding="utf8")
fixture = source[source.index("@pytest.fixture()\ndef auth_client"):source.index("\n\ndef test_business_routes_are_protected")]
fixture = fixture.replace("def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch)",
                          "def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_schema)")
fixture = fixture.replace('    monkeypatch.setenv("APP_ENV", "test")',
    '    engine, migrate = isolated_schema\n    migrate("head")\n'
    '    db_url = engine.url.render_as_string(hide_password=False)\n    monkeypatch.setenv("APP_ENV", "test")')
fixture = fixture.replace('f"sqlite:///{tmp_path / \'auth.db\'}"', "db_url")
fixture = fixture.replace("    engine = create_engine(db_url)\n", "").replace("    Base.metadata.create_all(bind=engine)\n", "")
(out / "pg_support.py").write_text("from test_auth import *\nfrom test_import_profile_postgres import isolated_schema\n" + fixture, encoding="utf8")
files = []
for name in ("test_extension_source_updates.py", "test_extension_rebind.py", "test_reader_extension.py"):
    text = (tests / name).read_text(encoding="utf8")
    text = text.replace("from test_auth import auth_client, owner_login",
                        "from pg_support import auth_client, isolated_schema\nfrom test_auth import owner_login")
    text = text.replace("from test_auth import auth_client", "from pg_support import auth_client, isolated_schema")
    target = out / ("pg_" + name)
    target.write_text(text, encoding="utf8")
    files.append(str(target))
(out / "fixtures").mkdir()
shutil.copyfile(tests / "fixtures/reader_extension_profile_v1.zip", out / "fixtures/reader_extension_profile_v1.zip")
env = {**os.environ, "TEMP": str(out), "TMP": str(out), "PYTHONDONTWRITEBYTECODE": "1",
       "PYTHONPATH": os.pathsep.join(map(str, (out, repo / "apps/api", tests)))}
command = [sys.executable, "-m", "pytest", *files, "--basetemp", str(out / "pytest"), "-q"]
with (out / "pytest.log").open("wb") as log:
    result = subprocess.run(command, cwd=repo / "apps/api", env=env, stdout=log, stderr=subprocess.STDOUT)
print((out / "pytest.log").read_text(encoding="utf8", errors="replace"))
raise SystemExit(result.returncode)
