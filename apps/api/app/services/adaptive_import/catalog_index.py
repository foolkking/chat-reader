"""Immutable, disposable preview index. Only the publishing transaction owns its filename."""
from contextlib import closing
import json
import sqlite3


_SECTIONS = ("members", "unresolved_references", "issues")


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def write_index(path, catalog):
    with path.open("xb"):
        pass
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE header (body TEXT NOT NULL)")
        db.execute("CREATE TABLE rows (section TEXT, pos INTEGER, identity TEXT, body TEXT NOT NULL, "
                   "PRIMARY KEY(section,pos), UNIQUE(section,identity)) WITHOUT ROWID")
        header = dict(catalog)
        for name in _SECTIONS:
            rows = header.pop(name, [])
            db.executemany("INSERT INTO rows VALUES (?,?,?,?)", (
                (name, idx, item.get("member_id") if name == "members" else None, _encode(item))
                for idx, item in enumerate(rows)))
        db.execute("INSERT INTO header VALUES (?)", (_encode(header),))


def _open(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


class _Lookup:
    def __init__(self, path):
        self.db = _open(path)

    def get(self, identity):
        row = self.db.execute("SELECT body FROM rows WHERE section='members' AND identity=?", (identity,)).fetchone()
        return json.loads(row[0]) if row else None

    def clear(self):
        self.db.close()


class _Rows:
    def __init__(self, path, section, count):
        self.path, self.section, self.count = path, section, count

    def __len__(self):
        return self.count

    def lookup(self):
        return _Lookup(self.path)

    def _range(self, start, stop):
        with closing(_open(self.path)) as db:
            for (body,) in db.execute("SELECT body FROM rows WHERE section=? AND pos>=? AND pos<? ORDER BY pos",
                                      (self.section, start, stop)):
                yield json.loads(body)

    def __iter__(self):
        return self._range(0, self.count)

    def __getitem__(self, key):
        if isinstance(key, slice):
            start, stop, step = key.indices(self.count)
            return list(self._range(start, stop)) if step == 1 else list(self)[key]
        idx = key + self.count if key < 0 else key
        if not 0 <= idx < self.count:
            raise IndexError(key)
        return next(self._range(idx, idx + 1))


def read_index(path, artifact_id):
    with closing(_open(path)) as db:
        row = db.execute("SELECT body FROM header").fetchone()
        header = json.loads(row[0]) if row else None
        if not isinstance(header, dict) or header.get("artifact_id") != str(artifact_id):
            raise ValueError("Mismatched archive index")
        counts = dict(db.execute("SELECT section, count(*) FROM rows GROUP BY section"))
        for name in _SECTIONS:
            header[name] = _Rows(path, name, counts.get(name, 0))
        # Issue lists are displayed and edited as JSON, unlike the paged member tables.
        header["issues"] = list(header["issues"])
        return header
