"""SQLite storage."""
import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    item_type TEXT DEFAULT 'journalArticle',
    title TEXT DEFAULT '',
    short_title TEXT DEFAULT '',
    authors TEXT DEFAULT '[]',          -- JSON [{family, given}] or [{literal}]
    editors TEXT DEFAULT '[]',
    year TEXT DEFAULT '',
    date TEXT DEFAULT '',               -- ISO-ish yyyy[-mm[-dd]]
    journal TEXT DEFAULT '',
    journal_abbr TEXT DEFAULT '',
    volume TEXT DEFAULT '',
    issue TEXT DEFAULT '',
    pages TEXT DEFAULT '',
    publisher TEXT DEFAULT '',
    doi TEXT DEFAULT '',
    pmid TEXT DEFAULT '',
    pmcid TEXT DEFAULT '',
    openalex_id TEXT DEFAULT '',
    issn TEXT DEFAULT '',
    url TEXT DEFAULT '',
    abstract TEXT DEFAULT '',
    language TEXT DEFAULT '',
    extra TEXT DEFAULT '',
    inbox INTEGER DEFAULT 0,
    verified INTEGER DEFAULT 0,         -- 0 not checked, 1 matched, -1 not found, -2 lookup failed
    verify_note TEXT DEFAULT '',
    source TEXT DEFAULT '',
    source_key TEXT DEFAULT '',
    date_added REAL,
    date_modified REAL
);
CREATE INDEX IF NOT EXISTS ix_items_doi ON items(doi);
CREATE INDEX IF NOT EXISTS ix_items_pmid ON items(pmid);

CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY,
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    path TEXT UNIQUE,
    sha1 TEXT DEFAULT '',
    size INTEGER DEFAULT 0,
    missing INTEGER DEFAULT 0,
    text_done INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_att_item ON attachments(item_id);
CREATE INDEX IF NOT EXISTS ix_att_sha ON attachments(sha1);

CREATE TABLE IF NOT EXISTS fulltext (
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    text TEXT
);

CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY,
    name TEXT,
    parent_id INTEGER REFERENCES collections(id) ON DELETE CASCADE,
    source_key TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS item_collections (
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    collection_id INTEGER REFERENCES collections(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, collection_id)
);

CREATE TABLE IF NOT EXISTS tags (
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    tag TEXT,
    auto INTEGER DEFAULT 0,
    PRIMARY KEY (item_id, tag)
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    text TEXT,
    created REAL,
    modified REAL
);

CREATE TABLE IF NOT EXISTS unrecognized (
    id INTEGER PRIMARY KEY,
    path TEXT UNIQUE,
    sha1 TEXT,
    reason TEXT,
    added REAL
);

CREATE TABLE IF NOT EXISTS seen_files (
    path TEXT PRIMARY KEY,
    size INTEGER,
    mtime REAL,
    status TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY,
    t REAL,
    msg TEXT
);

-- OpenAlex authorship and references (step 3)
CREATE TABLE IF NOT EXISTS authorships (
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    pos INTEGER,
    oa_author TEXT,
    name TEXT,
    role TEXT,                   -- first | middle | last
    corresponding INTEGER DEFAULT 0,
    institutions TEXT DEFAULT '[]',
    PRIMARY KEY (item_id, pos)
);
CREATE INDEX IF NOT EXISTS ix_auth_author ON authorships(oa_author);

CREATE TABLE IF NOT EXISTS refs (
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    ref_oa TEXT,
    PRIMARY KEY (item_id, ref_oa)
);
CREATE INDEX IF NOT EXISTS ix_refs_ref ON refs(ref_oa);

CREATE TABLE IF NOT EXISTS oa_works (        -- cache of referenced works not in the library
    oa_id TEXT PRIMARY KEY,
    doi TEXT, title TEXT, year TEXT, authors TEXT, journal TEXT,
    author_ids TEXT DEFAULT '[]',
    fetched REAL
);

CREATE TABLE IF NOT EXISTS extra_refs (     -- reference lists from Crossref or read from the PDF
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    pos INTEGER,
    doi TEXT DEFAULT '', title TEXT DEFAULT '', year TEXT DEFAULT '', authors TEXT DEFAULT '',
    journal TEXT DEFAULT '', unstructured TEXT DEFAULT '', source TEXT DEFAULT '',
    PRIMARY KEY (item_id, pos)
);

CREATE TABLE IF NOT EXISTS passages (       -- text passages with meaning vectors, for suggestions
    id INTEGER PRIMARY KEY,
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    page INTEGER,
    section TEXT DEFAULT '',
    heading TEXT DEFAULT '',
    text TEXT,
    emb BLOB
);
CREATE INDEX IF NOT EXISTS ix_passages_item ON passages(item_id);

CREATE TABLE IF NOT EXISTS ref_order (      -- a paper's own numbered reference list, matched to known works
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    pos INTEGER,
    num INTEGER,
    text TEXT,
    oa_id TEXT DEFAULT '',
    doi TEXT DEFAULT '',
    PRIMARY KEY (item_id, pos)
);
CREATE TABLE IF NOT EXISTS ref_order_done (item_id INTEGER PRIMARY KEY, n INTEGER, numbered INTEGER DEFAULT 0,
                                           works INTEGER DEFAULT -1, ftlen INTEGER DEFAULT -1);

CREATE TABLE IF NOT EXISTS labs (
    id INTEGER PRIMARY KEY,
    name TEXT,                   -- PI display name
    custom_name TEXT DEFAULT '',
    institution TEXT DEFAULT '',
    hidden INTEGER DEFAULT 0,
    pinned INTEGER DEFAULT 0,
    manual INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lab_pis (
    lab_id INTEGER REFERENCES labs(id) ON DELETE CASCADE,
    pi_key TEXT PRIMARY KEY      -- OpenAlex author id, or n:family|initial when offline
);
CREATE TABLE IF NOT EXISTS lab_items (
    lab_id INTEGER REFERENCES labs(id) ON DELETE CASCADE,
    item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
    how TEXT DEFAULT 'auto',     -- auto | manual | excluded
    PRIMARY KEY (lab_id, item_id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS search_idx USING fts5(
    title, authors, journal, abstract, tags, notes, fulltext,
    tokenize = 'unicode61 remove_diacritics 2'
);
"""

DEFAULT_SETTINGS = {
    "watched_folders": [],          # [{path, recursive}]
    "outside_files": "copy",        # copy | move | leave
    "rename_files": True,
    "contact_email": "",
    "suggest_strictness": "normal",  # strict | normal | broad
    "proxy_prefix": "",             # library proxy, e.g. https://proxy.example.edu/login?url=
}

ITEM_FIELDS = [
    "item_type", "title", "short_title", "authors", "editors", "year", "date", "journal",
    "journal_abbr", "volume", "issue", "pages", "publisher", "doi", "pmid", "pmcid",
    "openalex_id", "issn", "url", "abstract", "language", "extra",
]


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


_conn = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = connect()
    return _conn


@contextmanager
def tx():
    with _lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def q(sql, args=()):
    with _lock:
        return conn().execute(sql, args).fetchall()


def q1(sql, args=()):
    with _lock:
        return conn().execute(sql, args).fetchone()


def _migrate(c):
    def cols(t):
        return {r[1] for r in c.execute(f"PRAGMA table_info({t})")}
    ic = cols("items")
    if "oa_done" not in ic:
        c.execute("ALTER TABLE items ADD COLUMN oa_done INTEGER DEFAULT 0")
    if "cited_by_count" not in ic:
        c.execute("ALTER TABLE items ADD COLUMN cited_by_count INTEGER")
    ac = cols("attachments")
    if "role" not in ac:
        c.execute("ALTER TABLE attachments ADD COLUMN role TEXT DEFAULT 'main'")
    if "added" not in ac:
        c.execute("ALTER TABLE attachments ADD COLUMN added REAL")
    oc = cols("oa_works")
    for col, typ in (("is_oa", "INTEGER DEFAULT 0"), ("oa_pdf", "TEXT DEFAULT ''"), ("oa_landing", "TEXT DEFAULT ''"),
                     ("pmid", "TEXT DEFAULT ''"), ("pmcid", "TEXT DEFAULT ''"), ("full", "INTEGER DEFAULT 0")):
        if col not in oc:
            c.execute(f"ALTER TABLE oa_works ADD COLUMN {col} {typ}")
    if "emb_done" not in cols("items"):
        c.execute("ALTER TABLE items ADD COLUMN emb_done INTEGER DEFAULT 0")
    if "heading" not in cols("passages"):
        c.execute("ALTER TABLE passages ADD COLUMN heading TEXT DEFAULT ''")
    if "section" not in cols("passages"):
        c.execute("ALTER TABLE passages ADD COLUMN section TEXT DEFAULT ''")
        c.execute("DELETE FROM passages")                 # rebuild with sections
        c.execute("UPDATE items SET emb_done=0")
    if "refs_fallback" not in cols("items"):
        c.execute("ALTER TABLE items ADD COLUMN refs_fallback INTEGER DEFAULT 0")   # 1 Crossref tried, 2 PDF tried
    rc = cols("ref_order_done")
    for col in ("numbered", "works", "ftlen"):
        if col not in rc:
            c.execute(f"ALTER TABLE ref_order_done ADD COLUMN {col} INTEGER DEFAULT {0 if col == 'numbered' else -1}")
    uc = cols("unrecognized")
    if "item_hint" not in uc:
        c.execute("ALTER TABLE unrecognized ADD COLUMN item_hint INTEGER")


def init():
    config.ensure_dirs()
    with tx() as c:
        c.executescript(SCHEMA)
        _migrate(c)
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, json.dumps(v)))


def get_setting(key):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(r["value"]) if r else DEFAULT_SETTINGS.get(key)


def set_setting(key, value):
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (key, json.dumps(value)))


def log(msg: str):
    with tx() as c:
        c.execute("INSERT INTO log(t, msg) VALUES (?, ?)", (time.time(), msg))


# ---------- normalisation helpers ----------

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.I)


def clean_doi(s: str) -> str:
    if not s:
        return ""
    m = DOI_RE.search(s)
    if not m:
        return ""
    d = m.group(0).rstrip(".,;:)]}'”")
    # keep balanced parentheses such as 10.1016/S0002-9440(10)64304-0
    while d.count(")") > d.count("(") and d.endswith(")"):
        d = d[:-1]
    return d


def norm_title(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


# ---------- item CRUD ----------

def _encode(field, value):
    if field in ("authors", "editors"):
        return json.dumps(value or [], ensure_ascii=False)
    return "" if value is None else str(value).strip()


def create_item(data: dict, c=None) -> int:
    now = time.time()
    fields = [f for f in ITEM_FIELDS if f in data]
    cols = fields + ["inbox", "verified", "source", "source_key", "date_added", "date_modified"]
    vals = [_encode(f, data[f]) for f in fields] + [
        int(data.get("inbox", 0)), int(data.get("verified", 0)), data.get("source", ""),
        data.get("source_key", ""), data.get("date_added") or now, now,
    ]
    sql = f"INSERT INTO items({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
    if c is not None:
        return c.execute(sql, vals).lastrowid
    with tx() as c2:
        return c2.execute(sql, vals).lastrowid


def update_item(item_id: int, data: dict, c=None):
    fields = [f for f in ITEM_FIELDS if f in data]
    extra = {k: data[k] for k in ("inbox", "verified", "verify_note") if k in data}
    if not fields and not extra:
        return
    sets = [f"{f}=?" for f in fields] + [f"{k}=?" for k in extra] + ["date_modified=?"]
    vals = [_encode(f, data[f]) for f in fields] + list(extra.values()) + [time.time(), item_id]
    sql = f"UPDATE items SET {','.join(sets)} WHERE id=?"
    if c is not None:
        c.execute(sql, vals)
    else:
        with tx() as c2:
            c2.execute(sql, vals)


def item_dict(row) -> dict:
    d = dict(row)
    d["authors"] = json.loads(d.get("authors") or "[]")
    d["editors"] = json.loads(d.get("editors") or "[]")
    return d


def get_item(item_id: int, full=True) -> dict | None:
    r = q1("SELECT * FROM items WHERE id=?", (item_id,))
    if not r:
        return None
    d = item_dict(r)
    if full:
        d["tags"] = [dict(t) for t in q("SELECT tag, auto FROM tags WHERE item_id=? ORDER BY tag COLLATE NOCASE", (item_id,))]
        d["collections"] = [x["collection_id"] for x in q("SELECT collection_id FROM item_collections WHERE item_id=?", (item_id,))]
        d["notes"] = [dict(n) for n in q("SELECT * FROM notes WHERE item_id=? ORDER BY created", (item_id,))]
        d["attachments"] = [dict(a) for a in q(
            "SELECT id, path, size, missing, role FROM attachments WHERE item_id=? "
            "ORDER BY role='supp', id", (item_id,))]
        d["labs"] = [dict(r) for r in q(
            "SELECT l.id, coalesce(nullif(l.custom_name,''), l.name) AS name, l.institution FROM lab_items li "
            "JOIN labs l ON l.id=li.lab_id WHERE li.item_id=? AND li.how!='excluded' ORDER BY name", (item_id,))]
    return d


def find_duplicate(doi="", pmid="", title="", year="", sha1="") -> int | None:
    if doi:
        r = q1("SELECT id FROM items WHERE lower(doi)=?", (doi.lower(),))
        if r:
            return r["id"]
    if pmid:
        r = q1("SELECT id FROM items WHERE pmid=?", (pmid,))
        if r:
            return r["id"]
    if sha1:
        r = q1("SELECT item_id FROM attachments WHERE sha1=? AND item_id IS NOT NULL", (sha1,))
        if r:
            return r["item_id"]
    nt = norm_title(title)
    if nt and len(nt) > 20:
        for r in q("SELECT id, title, year FROM items WHERE year=? OR ?=''", (year or "", year or "")):
            if norm_title(r["title"]) == nt:
                return r["id"]
    return None


def reindex(item_id: int, c=None):
    def run(cx):
        r = cx.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        cx.execute("DELETE FROM search_idx WHERE rowid=?", (item_id,))
        if not r:
            return
        authors = " ".join(
            (a.get("family", "") + " " + a.get("given", "") + " " + a.get("literal", ""))
            for a in json.loads(r["authors"] or "[]"))
        tags = " ".join(t[0] for t in cx.execute("SELECT tag FROM tags WHERE item_id=?", (item_id,)))
        notes = " ".join(n[0] or "" for n in cx.execute("SELECT text FROM notes WHERE item_id=?", (item_id,)))
        ft = cx.execute("SELECT text FROM fulltext WHERE item_id=?", (item_id,)).fetchone()
        cx.execute(
            "INSERT INTO search_idx(rowid, title, authors, journal, abstract, tags, notes, fulltext) VALUES (?,?,?,?,?,?,?,?)",
            (item_id, r["title"], authors, (r["journal"] or "") + " " + (r["journal_abbr"] or ""),
             r["abstract"], tags, notes, ft[0] if ft else ""))
    if c is not None:
        run(c)
    else:
        with tx() as c2:
            run(c2)


def add_tag(item_id, tag, auto=0, c=None):
    tag = (tag or "").strip()
    if not tag:
        return
    sql = "INSERT OR IGNORE INTO tags(item_id, tag, auto) VALUES (?,?,?)"
    if c is not None:
        c.execute(sql, (item_id, tag, auto))
    else:
        with tx() as c2:
            c2.execute(sql, (item_id, tag, auto))
