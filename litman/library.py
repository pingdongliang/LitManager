"""Library operations: importing, identifying PDFs, supplementary files, background jobs, folder watching."""
import hashlib
import queue
import re
import shutil
import threading
import time
import zipfile
from pathlib import Path

import pymupdf

from . import config, db, metadata
from .db import clean_doi, norm_title, DOI_RE

pymupdf.TOOLS.mupdf_display_errors(False)

SUPP_EXT = {".xlsx", ".xls", ".xlsm", ".csv", ".tsv", ".txt", ".docx", ".doc", ".pptx", ".ppt", ".zip", ".gz",
            ".tar", ".7z", ".mp4", ".mov", ".avi", ".m4v", ".wmv", ".tif", ".tiff", ".png", ".jpg", ".jpeg",
            ".fasta", ".fa", ".gb", ".pdb", ".rtf"}
SUPP_NAME = re.compile(
    r"(mmc\d+|moesm\d*|_esm\b|esm\.|supp|suppl|supplement|supporting|_si\b|\bsi[_\-\s]|appendix|"
    r"\.s\d{3}\b|_s\d+\b|\bs\d+[_\s\-]?(fig|table|data|file|movie|video)|figure[_\s]?s\d|table[_\s]?s\d|sapp|"
    r"media-\d+|data[_\s]?sheet|dataset[_\s]?s?\d)", re.I)
SUPP_TEXT = re.compile(r"\b(supplementa(l|ry) (information|material|data|figures?|methods|tables?)|supporting information"
                       r"|online (resource|appendix)|electronic supplementary material)\b", re.I)


def supp_like_name(path) -> bool:
    return bool(SUPP_NAME.search(Path(path).stem))


# ---------------------------------------------------------------- files

def sha1_file(path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


ILLEGAL = re.compile(r'[\\/:*?"<>|\r\n\t]')


def author_part(authors) -> str:
    names = [a.get("family") or a.get("literal") or "" for a in authors or []]
    names = [n for n in names if n]
    if not names:
        return "Unknown"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{names[0]} et al."


def std_stem(item: dict) -> str:
    title = re.sub(r"<[^>]+>", "", item.get("title") or "Untitled")
    title = ILLEGAL.sub("", title)
    title = " ".join(title.split())[:100].rstrip(" .")
    year = item.get("year") or "n.d."
    return f"{year} - {ILLEGAL.sub('', author_part(item.get('authors')))} - {title}"


def std_filename(item: dict) -> str:
    return std_stem(item) + ".pdf"


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    stem, suf = Path(name).stem, Path(name).suffix
    n = 2
    while p.exists():
        p = folder / f"{stem} ({n}){suf}"
        n += 1
    return p


def supp_dir() -> Path:
    d = config.LIBRARY_DIR / "Supplementary"
    d.mkdir(exist_ok=True)
    return d


def in_library_root(path: Path) -> bool:
    try:
        return Path(path).resolve().parent == config.LIBRARY_DIR.resolve()
    except Exception:
        return False


def in_library(path: Path) -> bool:
    try:
        rp = Path(path).resolve()
        return rp.parent in (config.LIBRARY_DIR.resolve(), config.INBOX_DIR.resolve(), supp_dir().resolve())
    except Exception:
        return False


def _transfer(src: Path, dst: Path, origin: str):
    policy = db.get_setting("outside_files")
    if origin == "external" and policy == "copy":
        shutil.copy2(src, dst)
    else:
        shutil.move(str(src), str(dst))


def place_file(src: Path, item: dict, origin: str) -> Path:
    """Put a main PDF where it belongs. origin: 'library' | 'inbox' | 'external' | 'upload'."""
    rename = db.get_setting("rename_files")
    target_name = std_filename(item) if rename else src.name
    if origin == "library":
        if rename and src.name != target_name:
            dst = unique_path(config.LIBRARY_DIR, target_name)
            src.rename(dst)
            return dst
        return src
    if origin == "external" and db.get_setting("outside_files") == "leave":
        return src
    dst = unique_path(config.LIBRARY_DIR, target_name)
    _transfer(src, dst, origin)
    return dst


def place_supplement(src: Path, item_id: int, origin: str) -> Path:
    if origin == "external" and db.get_setting("outside_files") == "leave":
        return src
    item = db.get_item(item_id, full=False)
    n = (db.q1("SELECT count(*) FROM attachments WHERE item_id=? AND role='supp'", (item_id,))[0] or 0) + 1
    if db.get_setting("rename_files"):
        name = f"{std_stem(item)[:150]} - Supp {n}{src.suffix.lower()}"
    else:
        name = src.name
    dst = unique_path(supp_dir(), name)
    _transfer(src, dst, origin)
    return dst


def find_local_file(path: str) -> Path | None:
    """Resolve an attachment path from another computer by its file name."""
    p = Path(path)
    if p.exists():
        return p
    name = re.split(r"[\\/]", path)[-1]
    folders = [config.LIBRARY_DIR, config.INBOX_DIR, config.LIBRARY_DIR / "Supplementary"]
    folders += [Path(w["path"]) for w in db.get_setting("watched_folders")]
    for folder in folders:
        cand = folder / name
        if cand.exists():
            return cand
    return None


def attach(item_id: int, path: Path, c=None, role="main", added=None):
    path = Path(path)
    sha = sha1_file(path)
    sql = ("INSERT OR REPLACE INTO attachments(item_id, path, sha1, size, missing, role, added) "
           "VALUES (?,?,?,?,0,?,?)")
    args = (item_id, str(path), sha, path.stat().st_size, role, time.time() if added is None else added)
    if c is not None:
        c.execute(sql, args)
    else:
        with db.tx() as c2:
            c2.execute(sql, args)
    mark_seen(path, "attached")


def has_main(item_id) -> bool:
    return bool(db.q1("SELECT 1 FROM attachments WHERE item_id=? AND missing=0 AND role='main'", (item_id,)))


def mark_seen(path: Path, status: str):
    try:
        st = Path(path).stat()
        size, mtime = st.st_size, st.st_mtime
    except OSError:
        size, mtime = 0, 0
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO seen_files(path, size, mtime, status) VALUES (?,?,?,?)",
                  (str(path), size, mtime, status))


def trash_file(path: Path):
    path = Path(path)
    if path.exists() and in_library(path):
        trash = config.DATA_DIR / "trash"
        trash.mkdir(exist_ok=True)
        shutil.move(str(path), str(unique_path(trash, path.name)))


# ---------------------------------------------------------------- text

def pdf_text(path, max_pages=None) -> list[str]:
    pages = []
    with pymupdf.open(str(path)) as doc:
        for i, page in enumerate(doc):
            if max_pages and i >= max_pages:
                break
            pages.append(page.get_text("text"))
    return pages


def docx_text(path) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        return re.sub(r"<[^>]+>", " ", xml)
    except Exception:
        return ""


def file_head_text(path) -> str:
    suf = Path(path).suffix.lower()
    try:
        if suf == ".pdf":
            return " ".join(pdf_text(path, max_pages=2))
        if suf == ".docx":
            return docx_text(path)[:20000]
        if suf in (".txt", ".csv", ".tsv"):
            return Path(path).read_text(errors="ignore")[:20000]
    except Exception:
        pass
    return ""


def pdf_title_guess(path) -> str:
    """Largest-font line(s) on page 1, a decent guess at the title."""
    try:
        with pymupdf.open(str(path)) as doc:
            if not len(doc):
                return ""
            meta_title = (doc.metadata or {}).get("title", "") or ""
            spans = []
            for b in doc[0].get_text("dict")["blocks"]:
                for line in b.get("lines", []):
                    txt = " ".join(s["text"] for s in line["spans"]).strip()
                    if len(txt) > 3:
                        spans.append((max(s["size"] for s in line["spans"]), line["bbox"][1], txt))
            if not spans:
                return meta_title
            big = max(s[0] for s in spans)
            lines = sorted([s for s in spans if s[0] >= big - 0.6], key=lambda s: s[1])
            run = [lines[0]]
            for ln in lines[1:]:  # keep the first contiguous run of big lines
                if ln[1] - run[-1][1] > 2.6 * big:
                    break
                run.append(ln)
            guess = " ".join(s[2] for s in run)[:300]
            if re.match(r"^\s*(PII|doi)\b", meta_title, re.I):
                meta_title = ""
            if len(meta_title) > 20 and not re.search(r"\.(docx?|pdf|indd)$|untitled|microsoft", meta_title, re.I):
                if len(guess) < 20 or len(guess) > 250:
                    return meta_title
            return guess
    except Exception:
        return ""


def doi_candidates(path) -> list[str]:
    cands = []
    suf = Path(path).suffix.lower()
    try:
        if suf == ".pdf":
            with pymupdf.open(str(path)) as doc:
                meta = doc.metadata or {}
                for v in meta.values():
                    if isinstance(v, str):
                        d = clean_doi(v)
                        if d:
                            cands.append(d)
                        pii = re.search(r"PII:?\s*(\d{4}-\d{3}[\dX]\(\d\d\)\d{5}-[\dX])", v)
                        if pii:  # old Elsevier PDFs: DOI = 10.1016/<PII>
                            cands.append("10.1016/" + pii.group(1))
                texts = [p.get_text("text") for i, p in enumerate(doc) if i < 2]
        else:
            texts = [file_head_text(path)]
        for txt in texts:
            txt = re.sub(r"doi\.org/\s+", "doi.org/", txt)
            for m in DOI_RE.finditer(txt):
                d = clean_doi(m.group(0))
                if d:
                    cands.append(d)
    except Exception:
        pass
    seen, out = set(), []
    for d in cands:
        k = d.lower()
        if k not in seen:
            seen.add(k)
            out.append(d)
    return out[:8]


def identify_pdf(path) -> tuple[dict | None, str]:
    """Return (metadata, how) or (None, reason). Raises metadata.NetworkError when offline."""
    try:
        first = " ".join(pdf_text(path, max_pages=2))
    except Exception:
        return None, "could not read PDF"
    if len(first.strip()) < 50:
        return None, "no text layer (scanned PDF?)"
    first_norm = norm_title(first)
    for doi in doi_candidates(path):
        rec = metadata.crossref_by_doi(doi)
        if not rec:
            continue
        t = norm_title(rec.get("title", ""))
        words = [w for w in t.split() if len(w) > 3]
        hit = sum(1 for w in words if w in first_norm)
        if words and hit / len(words) >= 0.7:
            return rec, f"DOI {doi}"
    guess = pdf_title_guess(path)
    if len(norm_title(guess)) > 15:
        rec, score = metadata.best_title_match(guess)
        if rec:
            return rec, f"title match ({score:.2f})"
    fm = re.match(r"^((?:1[6-9]|20)\d\d) - (.+?) - (.+)$", Path(path).stem)
    if fm:
        year, auth, tprefix = fm.group(1), fm.group(2), fm.group(3)
        first_author = re.split(r" et al\.| and ", auth)[0].strip()
        rec = metadata.match_title_prefix(tprefix, year, first_author)
        if rec:
            return rec, "file name match"
    return None, "no DOI or title match found"


# ---------------------------------------------------------------- supplementary files

def match_supplement(path: Path, allow_network=True) -> tuple[int | None, str]:
    """Find the paper a supplementary file belongs to."""
    # 1. the paper's DOI printed in the file (PLOS-style .s001 suffixes stripped)
    for doi in doi_candidates(path):
        base = re.sub(r"\.s\d{3}$", "", doi, flags=re.I)
        for d in dict.fromkeys([doi, base]):
            hit = db.find_duplicate(doi=d)
            if hit:
                return hit, f"DOI {d}"
    # 2. Elsevier names: 1-s2.0-S0896627316000452-mmc1.pdf
    m = re.search(r"\b(S\d{4}[\dX]{3,4}\d{8,10}[\dX]?)\b", Path(path).name, re.I)
    if m:
        pii = m.group(1).upper()
        r = db.q1("SELECT id FROM items WHERE upper(url) LIKE ?", (f"%{pii}%",))
        if r:
            return r["id"], "Elsevier file name"
        if allow_network:
            rec = metadata.crossref_by_pii(pii)
            if rec and rec.get("doi"):
                hit = db.find_duplicate(doi=rec["doi"])
                if hit:
                    return hit, "Elsevier file name"
    # 3. arrived together with a paper (within 20 minutes)
    r = db.q1("SELECT item_id FROM attachments WHERE role='main' AND added > ? ORDER BY added DESC LIMIT 1",
              (time.time() - 20 * 60,))
    if r:
        return r["item_id"], "added together"
    return None, ""


def _unrecognized(path: Path, reason: str, hint=None):
    sha = sha1_file(path)
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO unrecognized(path, sha1, reason, added, item_hint) VALUES (?,?,?,?,?)",
                  (str(path), sha, reason, time.time(), hint))
    mark_seen(path, "unrecognized")
    db.log(f"Not recognized: {path.name} ({reason})")
    return {"status": "unrecognized", "reason": reason}


def attach_supplement(path: Path, item_id: int, origin: str, how: str = "") -> dict:
    dst = place_supplement(path, item_id, origin)
    attach(item_id, dst, role="supp")
    db.log(f"Supplement added: {dst.name}" + (f" ({how})" if how else ""))
    return {"status": "supplement", "item_id": item_id}


_deferred = {}           # path -> first time it could not be matched
DEFER_SECONDS = 10 * 60


def add_file(path: Path, origin: str) -> dict:
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        return add_pdf(path, origin)
    return add_other(path, origin)


def _dup_file(path: Path, origin: str):
    """Exact same file already in the library."""
    sha = sha1_file(path)
    r = db.q1("SELECT item_id, path FROM attachments WHERE sha1=? AND item_id IS NOT NULL", (sha,))
    if not r:
        return None
    if origin in ("inbox", "upload") and Path(r["path"]).exists() and Path(r["path"]) != path:
        path.unlink(missing_ok=True)
    else:
        mark_seen(path, "duplicate")
    return {"status": "duplicate", "item_id": r["item_id"]}


def _defer_or_give_up(path: Path, reason: str):
    first = _deferred.setdefault(str(path), time.time())
    if time.time() - first < DEFER_SECONDS:
        return {"status": "waiting"}
    _deferred.pop(str(path), None)
    return _unrecognized(path, reason)


def add_other(path: Path, origin: str) -> dict:
    dup = _dup_file(path, origin)
    if dup:
        return dup
    item_id, how = match_supplement(path)
    if item_id:
        _deferred.pop(str(path), None)
        return attach_supplement(path, item_id, origin, how)
    return _defer_or_give_up(path, "supplementary file — paper not found")


def add_pdf(path: Path, origin: str) -> dict:
    """Process one new PDF: a paper, or a supplement of one."""
    dup = _dup_file(path, origin)
    if dup:
        return dup
    text = file_head_text(path)
    looks_supp = supp_like_name(path) or bool(SUPP_TEXT.search(text[:3000]))
    if looks_supp:
        item_id, how = match_supplement(path)
        if item_id:
            _deferred.pop(str(path), None)
            return attach_supplement(path, item_id, origin, how)
    rec, how = identify_pdf(path)
    if not rec:
        if looks_supp:
            return _defer_or_give_up(path, "supplementary file — paper not found")
        return _unrecognized(path, how)
    _deferred.pop(str(path), None)
    dup_id = db.find_duplicate(rec.get("doi", ""), rec.get("pmid", ""), rec.get("title", ""), rec.get("year", ""))
    if dup_id:
        if has_main(dup_id):
            if looks_supp:
                return attach_supplement(path, dup_id, origin, how)
            return _unrecognized(path, "same paper as an existing entry — another version or a supplement?", dup_id)
        item = db.get_item(dup_id, full=False)
        dst = place_file(path, item, origin)
        with db.tx() as c:
            c.execute("DELETE FROM attachments WHERE item_id=? AND missing=1 AND role='main'", (dup_id,))
            attach(dup_id, dst, c)
        jobs.put(("text", dup_id))
        db.log(f"PDF added to existing item: {dst.name}")
        return {"status": "attached", "item_id": dup_id}
    rec.update(inbox=1, verified=1, source="pdf")
    item_id = db.create_item(rec)
    db.update_item(item_id, {"verified": 1, "verify_note": how})
    dst = place_file(path, rec, origin)
    attach(item_id, dst)
    db.reindex(item_id)
    jobs.put(("complete", item_id))
    jobs.put(("text", item_id))
    db.log(f"Added: {dst.name} ({how})")
    return {"status": "added", "item_id": item_id}


def _origin_of(path: Path) -> str:
    if path.parent == config.INBOX_DIR:
        return "inbox"
    return "library" if in_library_root(path) else "external"


def add_unrecognized_anyway(unrec_id: int, doi: str = "") -> dict:
    r = db.q1("SELECT * FROM unrecognized WHERE id=?", (unrec_id,))
    if not r:
        return {"status": "missing"}
    path = Path(r["path"])
    if not path.exists():
        with db.tx() as c:
            c.execute("DELETE FROM unrecognized WHERE id=?", (unrec_id,))
        return {"status": "missing"}
    rec = None
    if doi:
        rec = metadata.crossref_by_doi(clean_doi(doi) or doi)
        if not rec:
            return {"status": "doi_not_found"}
        dup = db.find_duplicate(doi=rec.get("doi", ""))
        if dup:
            return attach_unrecognized(unrec_id, dup)
    if not rec:
        title = pdf_title_guess(path) if path.suffix.lower() == ".pdf" else path.stem
        rec = {"title": title or path.stem, "item_type": "document"}
    rec.update(inbox=1, source="file")
    item_id = db.create_item(rec)
    if path.suffix.lower() == ".pdf":
        dst = place_file(path, rec, _origin_of(path))
        attach(item_id, dst)
    else:
        attach_supplement(path, item_id, _origin_of(path))
    db.reindex(item_id)
    with db.tx() as c:
        c.execute("DELETE FROM unrecognized WHERE id=?", (unrec_id,))
    if doi:
        jobs.put(("complete", item_id))
    jobs.put(("text", item_id))
    return {"status": "added", "item_id": item_id}


def attach_unrecognized(unrec_id: int, item_id: int, role: str = "") -> dict:
    r = db.q1("SELECT * FROM unrecognized WHERE id=?", (unrec_id,))
    if not r:
        return {"status": "missing"}
    path = Path(r["path"])
    if not path.exists():
        with db.tx() as c:
            c.execute("DELETE FROM unrecognized WHERE id=?", (unrec_id,))
        return {"status": "missing"}
    if not role:
        role = "main" if path.suffix.lower() == ".pdf" and not has_main(item_id) else "supp"
    if role == "main":
        item = db.get_item(item_id, full=False)
        dst = place_file(path, item, _origin_of(path))
        attach(item_id, dst)
        jobs.put(("text", item_id))
        res = {"status": "attached", "item_id": item_id}
    else:
        res = attach_supplement(path, item_id, _origin_of(path), "chosen by hand")
    with db.tx() as c:
        c.execute("DELETE FROM unrecognized WHERE id=?", (unrec_id,))
    return res


def attach_upload(item_id: int, tmp: Path, original_name: str, role: str = "") -> dict:
    """A file attached to an item from the details panel."""
    suffix = Path(original_name).suffix.lower() or tmp.suffix
    if not role:
        role = "main" if suffix == ".pdf" and not has_main(item_id) else "supp"
    if role == "main":
        item = db.get_item(item_id, full=False)
        dst = place_file(tmp, item, "upload")
        with db.tx() as c:
            c.execute("DELETE FROM attachments WHERE item_id=? AND missing=1 AND role='main'", (item_id,))
            attach(item_id, dst, c)
        jobs.put(("text", item_id))
    else:
        named = tmp.with_name(Path(original_name).stem + suffix)
        tmp.rename(named)
        attach_supplement(named, item_id, "upload")
    return {"status": "ok"}


def set_main(att_id: int):
    r = db.q1("SELECT item_id FROM attachments WHERE id=?", (att_id,))
    if not r:
        return
    with db.tx() as c:
        c.execute("UPDATE attachments SET role='supp' WHERE item_id=? AND role='main'", (r["item_id"],))
        c.execute("UPDATE attachments SET role='main' WHERE id=?", (att_id,))
        c.execute("UPDATE attachments SET text_done=0 WHERE id=?", (att_id,))
    jobs.put(("text", r["item_id"]))


def remove_attachment(att_id: int):
    r = db.q1("SELECT path, missing FROM attachments WHERE id=?", (att_id,))
    if not r:
        return
    if not r["missing"]:
        trash_file(Path(r["path"]))
    with db.tx() as c:
        c.execute("DELETE FROM attachments WHERE id=?", (att_id,))


# ---------------------------------------------------------------- importing records

def import_records(parsed: dict, source: str) -> dict:
    stats = {"created": 0, "merged": 0, "files_linked": 0, "files_missing": 0, "collections": 0}
    key_to_id = {}
    with db.tx() as c:
        for rec in parsed["items"]:
            d = dict(rec["data"])
            dup = db.find_duplicate(d.get("doi", ""), d.get("pmid", ""), d.get("title", ""), d.get("year", ""))
            if dup:
                cur = db.get_item(dup, full=False)
                fill = {k: v for k, v in d.items() if v and not cur.get(k)}
                db.update_item(dup, fill, c)
                item_id = dup
                stats["merged"] += 1
            else:
                d.update(source=source, source_key=rec["key"])
                item_id = db.create_item(d, c)
                stats["created"] += 1
            key_to_id[rec["key"]] = item_id
            for tag, auto in rec["tags"]:
                db.add_tag(item_id, tag, auto, c)
            for n in rec["notes"]:
                exists = c.execute("SELECT 1 FROM notes WHERE item_id=? AND text=?", (item_id, n)).fetchone()
                if not exists:
                    c.execute("INSERT INTO notes(item_id, text, created, modified) VALUES (?,?,?,?)",
                              (item_id, n, time.time(), time.time()))
            main_taken = bool(c.execute("SELECT 1 FROM attachments WHERE item_id=? AND role='main' AND missing=0",
                                        (item_id,)).fetchone())
            for fpath in rec["files"]:
                is_pdf = fpath.lower().endswith(".pdf")
                role = "main" if is_pdf and not main_taken and not supp_like_name(fpath) else "supp"
                if role == "main":
                    main_taken = True
                local = find_local_file(fpath)
                if local:
                    attach(item_id, local, c, role=role, added=0)
                    stats["files_linked"] += 1
                else:
                    c.execute("INSERT OR IGNORE INTO attachments(item_id, path, missing, role) VALUES (?,?,1,?)",
                              (item_id, fpath, role))
                    stats["files_missing"] += 1

        coll_ids = {}
        for col in parsed.get("collections", []):
            r = c.execute("SELECT id FROM collections WHERE name=? AND parent_id IS NULL", (col["name"],)).fetchone()
            if r and not col.get("parent"):
                coll_ids[col["key"]] = r["id"]
            else:
                coll_ids[col["key"]] = c.execute("INSERT INTO collections(name, source_key) VALUES (?,?)",
                                                 (col["name"], col["key"])).lastrowid
                stats["collections"] += 1
        for col in parsed.get("collections", []):
            if col.get("parent") in coll_ids:
                c.execute("UPDATE collections SET parent_id=? WHERE id=?", (coll_ids[col["parent"]], coll_ids[col["key"]]))
            for k in col["items"]:
                if k in key_to_id:
                    c.execute("INSERT OR IGNORE INTO item_collections(item_id, collection_id) VALUES (?,?)",
                              (key_to_id[k], coll_ids[col["key"]]))
        for item_id in set(key_to_id.values()):
            db.reindex(item_id, c)
    for item_id in set(key_to_id.values()):
        jobs.put(("complete", item_id))
        jobs.put(("text", item_id))
    db.log(f"Imported from {source}: {stats['created']} new, {stats['merged']} merged, "
           f"{stats['files_linked']} files linked, {stats['files_missing']} files not found")
    return stats


# ---------------------------------------------------------------- background jobs

jobs: "queue.Queue[tuple]" = queue.Queue()
status = {"current": "", "done": 0, "offline": False, "last_error": "", "labs_dirty": True}


def _store_lookup(item_id, fill):
    from . import labs
    mesh = fill.pop("_mesh", [])
    oa = fill.pop("_oa", None)
    with db.tx() as c:
        db.update_item(item_id, fill, c)
        for m in mesh:
            db.add_tag(item_id, m, 1, c)
        if oa:
            labs.store_oa(item_id, oa, c)
        db.reindex(item_id, c)
    if oa:
        status["labs_dirty"] = True


def _job_complete(item_id):
    item = db.get_item(item_id, full=False)
    if not item:
        return
    try:
        fill, verified, note = metadata.complete(item)
    except metadata.NetworkError as e:
        db.update_item(item_id, {"verified": -2, "verify_note": str(e)})
        status["offline"] = True
        status["last_error"] = str(e)
        return
    status["offline"] = False
    fill["verified"] = verified
    fill["verify_note"] = note
    _store_lookup(item_id, fill)


def _job_oa(item_id):
    """Authorship and references only (items already checked before step 3)."""
    from . import labs
    item = db.get_item(item_id, full=False)
    if not item or item.get("oa_done"):
        return
    try:
        oa = metadata.openalex_work(doi=item.get("doi", ""), oa_id=item.get("openalex_id", ""))
    except metadata.NetworkError as e:
        status["offline"] = True
        status["last_error"] = str(e)
        return
    status["offline"] = False
    with db.tx() as c:
        if oa:
            labs.store_oa(item_id, oa, c)
        else:
            c.execute("UPDATE items SET oa_done=-1 WHERE id=?", (item_id,))
    status["labs_dirty"] = True


def _job_text(item_id):
    att = db.q1("SELECT id, path FROM attachments WHERE item_id=? AND missing=0 AND role='main' ORDER BY id LIMIT 1",
                (item_id,))
    if not att or not Path(att["path"]).exists() or not att["path"].lower().endswith(".pdf"):
        return
    try:
        text = "\n\f".join(pdf_text(att["path"]))
    except Exception:
        return
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO fulltext(item_id, text) VALUES (?,?)", (item_id, text))
        c.execute("UPDATE attachments SET text_done=1 WHERE id=?", (att["id"],))
        c.execute("UPDATE items SET emb_done=0 WHERE id=?", (item_id,))
        db.reindex(item_id, c)
    from . import suggest
    if suggest.ready():
        jobs.put(("embed", item_id))


def _job_file(path, origin):
    p = Path(path)
    if not p.exists():
        return
    try:
        res = add_file(p, origin)
        status["offline"] = False
        if res.get("status") == "added":
            status["labs_dirty"] = True
        return res
    except metadata.NetworkError as e:
        status["offline"] = True
        status["last_error"] = str(e)
        with db.tx() as c:  # leave it unseen so the watcher retries later
            c.execute("DELETE FROM seen_files WHERE path=?", (str(p),))


def queue_reference_work():
    """Reference details and fallback reference lists, fetched in the background once."""
    from . import references
    if not status.get("refmeta_queued") and not status["offline"]:
        status["refmeta_queued"] = True
        jobs.put(("refmeta",))
    for iid in references.items_needing_fallback():
        if iid not in _fallback_queued:
            _fallback_queued.add(iid)
            jobs.put(("reffallback", iid))


_fallback_queued = set()


def _job_refmeta():
    from . import references
    try:
        more = references.job_prefetch()
    except metadata.NetworkError as e:
        status["offline"] = True
        status["last_error"] = str(e)
        status["refmeta_queued"] = False
        return
    status["offline"] = False
    if more:
        jobs.put(("refmeta",))       # continue after whatever else is waiting
    else:
        status["refmeta_queued"] = False


def _job_reffallback(item_id):
    from . import references
    try:
        references.job_fallback(item_id)
    except metadata.NetworkError as e:
        status["offline"] = True
        status["last_error"] = str(e)
    finally:
        _fallback_queued.discard(item_id)


def _job_embed_setup():
    from . import suggest
    if suggest.setup():
        for iid in suggest.items_to_embed():
            jobs.put(("embed", iid))


def worker():
    from . import labs
    while True:
        try:
            job = jobs.get(timeout=2)
        except queue.Empty:
            if status["labs_dirty"]:
                status["labs_dirty"] = False
                try:
                    labs.recompute()
                except Exception as e:
                    db.log(f"Error updating labs: {e}")
                queue_reference_work()
            continue
        kind = job[0]
        status["current"] = kind
        try:
            if kind == "complete":
                _job_complete(job[1])
            elif kind == "oa":
                _job_oa(job[1])
            elif kind == "text":
                _job_text(job[1])
            elif kind in ("pdf", "file"):
                _job_file(job[1], job[2])
            elif kind == "embed_setup":
                _job_embed_setup()
            elif kind == "embed":
                from . import suggest
                suggest.job_embed(job[1])
            elif kind == "refmeta":
                _job_refmeta()
            elif kind == "reffallback":
                _job_reffallback(job[1])
        except Exception as e:  # keep the worker alive
            db.log(f"Error in {kind}: {e}")
            status["last_error"] = str(e)
        finally:
            status["done"] += 1
            status["current"] = ""
            jobs.task_done()


# ---------------------------------------------------------------- folder watcher

_pending_sizes = {}
_queued = set()
_last_try = {}


def watched() -> list[tuple[Path, bool, str]]:
    out = [(config.LIBRARY_DIR, False, "library"), (config.INBOX_DIR, False, "inbox")]
    for w in db.get_setting("watched_folders") or []:
        p = Path(w["path"])
        if p.exists():
            out.append((p, bool(w.get("recursive")), "external"))
    return out


def _wanted(p: Path, origin: str) -> bool:
    suf = p.suffix.lower()
    if suf == ".pdf":
        return True
    return origin in ("inbox", "library") and suf in SUPP_EXT


def scan_once():
    known = {r["path"] for r in db.q("SELECT path FROM attachments")}
    seen = {r["path"]: (r["size"], r["mtime"]) for r in db.q("SELECT path, size, mtime FROM seen_files")}
    ready = []
    for folder, recursive, origin in watched():
        try:
            it = folder.rglob("*") if recursive else folder.iterdir()
            files = [p for p in it if p.is_file() and _wanted(p, origin) and not p.name.startswith(("~$", "."))]
        except OSError:
            continue
        for p in files:
            sp = str(p)
            if sp in known or sp in _queued or config.DATA_DIR in p.parents:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if sp in seen and seen[sp][0] == st.st_size and abs((seen[sp][1] or 0) - st.st_mtime) < 1:
                continue
            if sp in _deferred and time.time() - _last_try.get(sp, 0) < 45:
                continue
            # wait until the file has stopped growing (copy or download finished)
            if _pending_sizes.get(sp) != st.st_size or time.time() - st.st_mtime < 3:
                _pending_sizes[sp] = st.st_size
                continue
            _pending_sizes.pop(sp, None)
            ready.append((p, origin))
    # papers first, supplements after, so a supplement finds the paper it came with
    ready.sort(key=lambda x: (x[0].suffix.lower() != ".pdf" or supp_like_name(x[0]), x[0].stat().st_mtime))
    for p, origin in ready:
        _queued.add(str(p))
        _last_try[str(p)] = time.time()
        jobs.put(("file", str(p), origin))


def _drain_queued():
    for sp in list(_queued):
        done = db.q1("SELECT 1 FROM seen_files WHERE path=?", (sp,)) or not Path(sp).exists() \
            or db.q1("SELECT 1 FROM attachments WHERE path=?", (sp,)) or sp in _deferred
        if done:
            _queued.discard(sp)


def watcher(interval=8):
    while True:
        try:
            _drain_queued()
            scan_once()
        except Exception as e:
            db.log(f"Watcher error: {e}")
        time.sleep(interval)


def retry_offline():
    for r in db.q("SELECT id FROM items WHERE verified IN (0, -2)"):
        jobs.put(("complete", r["id"]))
    for r in db.q("SELECT id FROM items WHERE verified NOT IN (0, -2) AND oa_done=0 AND (doi != '' OR openalex_id != '')"):
        jobs.put(("oa", r["id"]))


def start_background():
    threading.Thread(target=worker, daemon=True, name="worker").start()
    threading.Thread(target=watcher, daemon=True, name="watcher").start()
    for r in db.q("SELECT DISTINCT item_id FROM attachments WHERE missing=0 AND text_done=0 AND role='main' "
                  "AND item_id IS NOT NULL"):
        jobs.put(("text", r["item_id"]))
    retry_offline()
    jobs.put(("embed_setup",))
