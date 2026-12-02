"""HTTP API and web UI."""
import json
import re
import shutil
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile, File, Request
from fastapi.responses import FileResponse, Response, JSONResponse

from . import config, db, exporters, labs, library, metadata
from .importers.formats import detect_and_parse
from .importers.zotero_rdf import parse as parse_rdf

app = FastAPI(title="LitManager")


@app.on_event("startup")
def startup():
    db.init()
    # First run: import a Zotero RDF export that sits in the library folder.
    if not db.q1("SELECT 1 FROM items LIMIT 1"):
        for rdf in sorted(config.LIBRARY_DIR.glob("*.rdf")):
            try:
                library.import_records(parse_rdf(str(rdf)), f"Zotero ({rdf.name})")
            except Exception as e:
                db.log(f"Could not import {rdf.name}: {e}")
    library.start_background()


# ------------------------------------------------------------------ helpers

def short_authors(authors):
    return library.author_part(authors).replace("Unknown", "")


def row_summary(r):
    a = json.loads(r["authors"] or "[]")
    return {
        "id": r["id"], "title": r["title"], "authors": short_authors(a),
        "first_author": (a[0].get("family") or a[0].get("literal", "")) if a else "",
        "year": r["year"], "journal": r["journal_abbr"] or r["journal"], "item_type": r["item_type"],
        "has_pdf": bool(r["has_pdf"]), "inbox": bool(r["inbox"]), "verified": r["verified"],
        "date_added": r["date_added"], "doi": r["doi"], "n_supp": r["n_supp"],
    }


def fts_query(text: str, scope: str) -> str:
    tokens = re.findall(r'"[^"]+"|[\w\-À-￿]+', text)
    parts = []
    for t in tokens:
        t = t.strip('"').replace('"', "")
        if not t:
            continue
        parts.append(f'"{t}"*' if " " not in t else f'"{t}"')
    if not parts:
        return ""
    body = " AND ".join(parts)
    if scope == "basic":
        return "{title authors journal} : (" + body + ")"
    return body


# ------------------------------------------------------------------ status

@app.get("/api/status")
def status():
    c = lambda sql: db.q1(sql)[0]
    return {
        "counts": {
            "all": c("SELECT count(*) FROM items"),
            "inbox": c("SELECT count(*) FROM items WHERE inbox=1"),
            "unfiled": c("SELECT count(*) FROM items WHERE id NOT IN (SELECT item_id FROM item_collections)"),
            "nopdf": c("SELECT count(*) FROM items WHERE id NOT IN (SELECT item_id FROM attachments WHERE missing=0 AND role='main' AND item_id IS NOT NULL)"),
            "unverified": c("SELECT count(*) FROM items WHERE verified < 1"),
            "unrecognized": c("SELECT count(*) FROM unrecognized"),
        },
        "queue": library.jobs.qsize(),
        "refs_fetching": bool(library.status.get("refmeta_queued")),
        "suggest": _suggest_state(),
        "commands": _take_commands(),
        "current": library.status["current"],
        "offline": library.status["offline"],
        "last_error": library.status["last_error"],
        "library_dir": str(config.LIBRARY_DIR),
        "version": 3,
        "changed": db.q1("SELECT coalesce(max(date_modified),0) + count(*) FROM items")[0]
                   + db.q1("SELECT count(*) FROM item_collections")[0] + db.q1("SELECT count(*) FROM tags")[0]
                   + db.q1("SELECT count(*) FROM attachments")[0] + float(db.get_setting("labs_version") or 0)
                   + db.q1("SELECT count(*) + coalesce(sum(length(how)),0) FROM lab_items")[0]
                   + db.q1("SELECT count(*) + coalesce(sum(hidden + pinned*2),0) FROM labs")[0],
    }


@app.get("/api/log")
def get_log(limit: int = 100):
    return [dict(r) for r in db.q("SELECT t, msg FROM log ORDER BY id DESC LIMIT ?", (limit,))]


# ------------------------------------------------------------------ items

SORTS = {"title": "i.title COLLATE NOCASE", "year": "i.year", "author": "first_author COLLATE NOCASE",
         "journal": "coalesce(nullif(i.journal_abbr,''), i.journal) COLLATE NOCASE", "added": "i.date_added"}


@app.get("/api/items")
def list_items(view: str = "all", collection: int | None = None, tag: str | None = None, q: str = "",
               scope: str = "all", sort: str = "added", order: str = "desc", sub: int = 1, lab: int | None = None):
    where, args = [], []
    if lab is not None:
        where.append("i.id IN (SELECT item_id FROM lab_items WHERE lab_id=? AND how!='excluded')")
        args.append(lab)
    if view == "inbox":
        where.append("i.inbox=1")
    elif view == "unfiled":
        where.append("i.id NOT IN (SELECT item_id FROM item_collections)")
    elif view == "nopdf":
        where.append("i.id NOT IN (SELECT item_id FROM attachments WHERE missing=0 AND role='main' AND item_id IS NOT NULL)")
    elif view == "unverified":
        where.append("i.verified < 1")
    if collection is not None:
        ids = [collection]
        if sub:
            frontier = [collection]
            while frontier:
                kids = [r["id"] for r in db.q(f"SELECT id FROM collections WHERE parent_id IN ({','.join('?'*len(frontier))})", frontier)]
                ids += kids
                frontier = kids
        where.append(f"i.id IN (SELECT item_id FROM item_collections WHERE collection_id IN ({','.join('?'*len(ids))}))")
        args += ids
    if tag:
        where.append("i.id IN (SELECT item_id FROM tags WHERE tag=?)")
        args.append(tag)
    snippet = {}
    if q.strip():
        fq = fts_query(q, scope)
        if fq:
            try:
                hits = db.q("SELECT rowid, snippet(search_idx, 6, '[[', ']]', ' … ', 12) AS snip "
                            "FROM search_idx WHERE search_idx MATCH ? ORDER BY rank LIMIT 2000", (fq,))
            except Exception:
                hits = []
            snippet = {h["rowid"]: h["snip"] for h in hits}
            where.append(f"i.id IN ({','.join(str(h) for h in snippet) or 'NULL'})")
    sql = ("SELECT i.*, json_extract(i.authors, '$[0].family') AS first_author, "
           "EXISTS(SELECT 1 FROM attachments a WHERE a.item_id=i.id AND a.missing=0 AND a.role='main') AS has_pdf, "
           "(SELECT count(*) FROM attachments a WHERE a.item_id=i.id AND a.missing=0 AND a.role='supp') AS n_supp "
           "FROM items i")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {SORTS.get(sort, SORTS['added'])} {'ASC' if order == 'asc' else 'DESC'}, i.id DESC"
    rows = [row_summary(r) for r in db.q(sql, args)]
    ctx = labs.context_ids(lab=lab, collection=collection)
    cites, cited = labs.counts(ctx)
    for r in rows:
        r["cites_in"], r["cited_in"] = cites[r["id"]], cited[r["id"]]
    if sort in ("cites", "cited"):
        key = "cites_in" if sort == "cites" else "cited_in"
        rows.sort(key=lambda r: r[key], reverse=(order != "asc"))
    for r in rows:
        s = snippet.get(r["id"])
        if s and "[[" in s:
            r["snippet"] = s
    return rows


@app.get("/api/items/{item_id}")
def get_item(item_id: int):
    it = db.get_item(item_id)
    if not it:
        raise HTTPException(404)
    return it


@app.patch("/api/items/{item_id}")
async def patch_item(item_id: int, request: Request):
    data = await request.json()
    if not db.get_item(item_id, full=False):
        raise HTTPException(404)
    if "doi" in data:
        data["doi"] = metadata.clean_doi(data["doi"]) or data["doi"].strip()
    db.update_item(item_id, data)
    db.reindex(item_id)
    return db.get_item(item_id)


@app.post("/api/items/{item_id}/refresh")
def refresh_item(item_id: int):
    item = db.get_item(item_id, full=False)
    if not item:
        raise HTTPException(404)
    try:
        fill, verified, note = metadata.complete(item)
    except metadata.NetworkError as e:
        raise HTTPException(503, f"Lookup failed: {e}")
    filled = [k for k in fill if not k.startswith("_")]
    fill.update(verified=verified, verify_note=note)
    library._store_lookup(item_id, fill)
    return {"filled": filled, "item": db.get_item(item_id)}


def _trash_item(item_id, c):
    trash = config.DATA_DIR / "trash"
    trash.mkdir(exist_ok=True)
    for a in c.execute("SELECT path, missing FROM attachments WHERE item_id=?", (item_id,)).fetchall():
        if not a["missing"]:
            library.trash_file(Path(a["path"]))
    c.execute("DELETE FROM search_idx WHERE rowid=?", (item_id,))
    c.execute("DELETE FROM items WHERE id=?", (item_id,))


@app.delete("/api/items/{item_id}")
def delete_item(item_id: int):
    with db.tx() as c:
        _trash_item(item_id, c)
    return {"ok": True}


@app.post("/api/items/bulk")
async def bulk(request: Request):
    data = await request.json()
    ids = [int(i) for i in data.get("ids", [])]
    action, value = data.get("action"), data.get("value")
    with db.tx() as c:
        for i in ids:
            if action == "add_collection":
                c.execute("INSERT OR IGNORE INTO item_collections(item_id, collection_id) VALUES (?,?)", (i, int(value)))
                c.execute("UPDATE items SET inbox=0 WHERE id=?", (i,))
            elif action == "remove_collection":
                c.execute("DELETE FROM item_collections WHERE item_id=? AND collection_id=?", (i, int(value)))
            elif action == "add_tag":
                db.add_tag(i, value, 0, c)
                db.reindex(i, c)
            elif action == "remove_tag":
                c.execute("DELETE FROM tags WHERE item_id=? AND tag=?", (i, value))
                db.reindex(i, c)
            elif action == "mark_reviewed":
                c.execute("UPDATE items SET inbox=0 WHERE id=?", (i,))
            elif action == "delete":
                _trash_item(i, c)
            elif action == "refresh":
                library.jobs.put(("complete", i))
            elif action == "add_lab":
                c.execute("INSERT OR REPLACE INTO lab_items(lab_id, item_id, how) VALUES (?,?, 'manual')", (int(value), i))
            elif action == "remove_lab":
                c.execute("INSERT OR REPLACE INTO lab_items(lab_id, item_id, how) VALUES (?,?, 'excluded')", (int(value), i))
    return {"ok": True, "count": len(ids)}


@app.get("/api/items/{item_id}/pdf")
def item_pdf(item_id: int):
    r = db.q1("SELECT path FROM attachments WHERE item_id=? AND missing=0 ORDER BY role!='main', "
              "lower(path) NOT LIKE '%.pdf', id LIMIT 1", (item_id,))
    if not r or not Path(r["path"]).exists():
        raise HTTPException(404, "PDF not found")
    p = Path(r["path"])
    return FileResponse(p, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{p.name.encode("ascii", "ignore").decode()}"'})


@app.get("/api/attachments/{att_id}/file")
def attachment_file(att_id: int):
    r = db.q1("SELECT path FROM attachments WHERE id=? AND missing=0", (att_id,))
    if not r or not Path(r["path"]).exists():
        raise HTTPException(404, "File not found")
    p = Path(r["path"])
    return FileResponse(p, filename=p.name)


@app.patch("/api/attachments/{att_id}")
async def edit_attachment(att_id: int, request: Request):
    d = await request.json()
    if d.get("role") == "main":
        library.set_main(att_id)
    return {"ok": True}


@app.delete("/api/attachments/{att_id}")
def delete_attachment(att_id: int):
    library.remove_attachment(att_id)
    return {"ok": True}


@app.post("/api/items/{item_id}/attach")
async def attach_file(item_id: int, file: UploadFile = File(...), role: str = ""):
    if not db.get_item(item_id, full=False):
        raise HTTPException(404)
    name = Path(file.filename or "file.pdf").name
    tmp = config.DATA_DIR / f"upload-{time.time_ns()}{Path(name).suffix.lower()}"
    with open(tmp, "wb") as f:
        shutil.copyfileobj(file.file, f)
    library.attach_upload(item_id, tmp, name, role)
    return db.get_item(item_id)


# ------------------------------------------------------------------ notes & tags

@app.post("/api/items/{item_id}/notes")
async def add_note(item_id: int, request: Request):
    text = (await request.json()).get("text", "")
    with db.tx() as c:
        nid = c.execute("INSERT INTO notes(item_id, text, created, modified) VALUES (?,?,?,?)",
                        (item_id, text, time.time(), time.time())).lastrowid
        db.reindex(item_id, c)
    return {"id": nid}


@app.patch("/api/notes/{note_id}")
async def edit_note(note_id: int, request: Request):
    text = (await request.json()).get("text", "")
    r = db.q1("SELECT item_id FROM notes WHERE id=?", (note_id,))
    if not r:
        raise HTTPException(404)
    with db.tx() as c:
        c.execute("UPDATE notes SET text=?, modified=? WHERE id=?", (text, time.time(), note_id))
        db.reindex(r["item_id"], c)
    return {"ok": True}


@app.delete("/api/notes/{note_id}")
def delete_note(note_id: int):
    r = db.q1("SELECT item_id FROM notes WHERE id=?", (note_id,))
    with db.tx() as c:
        c.execute("DELETE FROM notes WHERE id=?", (note_id,))
        if r:
            db.reindex(r["item_id"], c)
    return {"ok": True}


@app.get("/api/tags")
def tags(auto: int = 0):
    sql = "SELECT tag, count(*) AS n, min(auto) AS auto FROM tags"
    if not auto:
        sql += " WHERE auto=0"
    return [dict(r) for r in db.q(sql + " GROUP BY tag ORDER BY tag COLLATE NOCASE")]


# ------------------------------------------------------------------ collections

@app.get("/api/collections")
def collections():
    rows = db.q("SELECT c.id, c.name, c.parent_id, (SELECT count(*) FROM item_collections ic WHERE ic.collection_id=c.id) AS n "
                "FROM collections c ORDER BY c.name COLLATE NOCASE")
    return [dict(r) for r in rows]


@app.post("/api/collections")
async def create_collection(request: Request):
    d = await request.json()
    name = (d.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name required")
    with db.tx() as c:
        cid = c.execute("INSERT INTO collections(name, parent_id) VALUES (?,?)", (name, d.get("parent_id"))).lastrowid
    return {"id": cid}


@app.patch("/api/collections/{cid}")
async def edit_collection(cid: int, request: Request):
    d = await request.json()
    with db.tx() as c:
        if "name" in d:
            c.execute("UPDATE collections SET name=? WHERE id=?", (d["name"].strip(), cid))
        if "parent_id" in d:
            p = d["parent_id"]
            # refuse to move a group inside itself
            node = p
            while node:
                if node == cid:
                    raise HTTPException(400, "A group cannot be inside itself")
                r = c.execute("SELECT parent_id FROM collections WHERE id=?", (node,)).fetchone()
                node = r["parent_id"] if r else None
            c.execute("UPDATE collections SET parent_id=? WHERE id=?", (p, cid))
    return {"ok": True}


@app.delete("/api/collections/{cid}")
def delete_collection(cid: int):
    with db.tx() as c:
        c.execute("DELETE FROM collections WHERE id=?", (cid,))
    return {"ok": True}


# ------------------------------------------------------------------ adding

@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    out = []
    for f in files:
        name = Path(f.filename or "upload.pdf").name
        if Path(name).suffix.lower() not in library.SUPP_EXT | {".pdf"}:
            out.append({"name": name, "status": "skipped"})
            continue
        dst = library.unique_path(config.INBOX_DIR, re.sub(r'[\\/:*?"<>|]', "", name))
        with open(dst, "wb") as fh:
            shutil.copyfileobj(f.file, fh)
        library._queued.add(str(dst))
        library.jobs.put(("file", str(dst), "upload"))
        out.append({"name": name, "status": "queued"})
    return out


@app.post("/api/add_ids")
async def add_ids(request: Request):
    text = (await request.json()).get("text", "")
    results = []
    tokens = re.findall(r"10\.\d{4,9}/[^\s,;]+|\bPMID:?\s*\d{5,9}\b|\b\d{6,9}\b", text, re.I)
    for tok in tokens:
        try:
            if tok.startswith("10."):
                doi = metadata.clean_doi(tok)
            else:
                pmid = re.sub(r"\D", "", tok)
                pm = metadata.pubmed_fetch(pmid)
                doi = (pm or {}).get("doi", "")
                if not doi:
                    results.append({"id": tok, "status": "not found"})
                    continue
            dup = db.find_duplicate(doi=doi)
            if dup:
                results.append({"id": tok, "status": "already in library", "item_id": dup})
                continue
            rec = metadata.crossref_by_doi(doi)
            if not rec:
                results.append({"id": tok, "status": "not found"})
                continue
            rec.update(inbox=1, source="identifier")
            item_id = db.create_item(rec)
            db.reindex(item_id)
            library.jobs.put(("complete", item_id))
            results.append({"id": tok, "status": "added", "item_id": item_id, "title": rec.get("title", "")})
        except metadata.NetworkError as e:
            results.append({"id": tok, "status": f"lookup failed: {e}"})
    return results


@app.post("/api/import")
async def import_file(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        parsed = detect_and_parse(file.filename or "", raw)
    except Exception as e:
        raise HTTPException(400, str(e))
    stats = await _run_in_thread(library.import_records, parsed, f"Import ({file.filename})")
    return stats


async def _run_in_thread(fn, *args):
    import asyncio
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


@app.get("/api/unrecognized")
def unrecognized():
    return [dict(r) | {"name": Path(r["path"]).name, "exists": Path(r["path"]).exists()}
            for r in db.q("SELECT * FROM unrecognized ORDER BY added DESC")]


@app.post("/api/unrecognized/{uid}/add")
async def unrecognized_add(uid: int, request: Request):
    doi = (await request.json()).get("doi", "")
    try:
        return library.add_unrecognized_anyway(uid, doi)
    except metadata.NetworkError as e:
        raise HTTPException(503, str(e))


@app.post("/api/unrecognized/{uid}/ignore")
def unrecognized_ignore(uid: int):
    r = db.q1("SELECT path FROM unrecognized WHERE id=?", (uid,))
    with db.tx() as c:
        c.execute("DELETE FROM unrecognized WHERE id=?", (uid,))
    if r:
        p = Path(r["path"])
        if p.parent == config.INBOX_DIR and p.exists():
            library.trash_file(p)  # copies dropped in the Inbox go to the trash folder
        else:
            library.mark_seen(p, "ignored")
    return {"ok": True}


@app.get("/api/unrecognized/{uid}/pdf")
def unrecognized_pdf(uid: int):
    r = db.q1("SELECT path FROM unrecognized WHERE id=?", (uid,))
    if not r or not Path(r["path"]).exists():
        raise HTTPException(404)
    return FileResponse(r["path"], filename=Path(r["path"]).name)


@app.post("/api/unrecognized/{uid}/attach")
async def unrecognized_attach(uid: int, request: Request):
    d = await request.json()
    return library.attach_unrecognized(uid, int(d["item_id"]), d.get("role", ""))


# ------------------------------------------------------------------ labs & citation links

@app.get("/api/labs")
def get_labs(all: int = 0):
    return labs.list_labs(show_all=bool(all))


@app.post("/api/labs")
async def create_lab(request: Request):
    d = await request.json()
    name = (d.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Name required")
    with db.tx() as c:
        lid = c.execute("INSERT INTO labs(name, custom_name, manual) VALUES (?,?,1)", (name, name)).lastrowid
        for i in d.get("ids", []):
            c.execute("INSERT OR REPLACE INTO lab_items(lab_id, item_id, how) VALUES (?,?, 'manual')", (lid, int(i)))
    return {"id": lid}


@app.patch("/api/labs/{lab_id}")
async def edit_lab(lab_id: int, request: Request):
    d = await request.json()
    with db.tx() as c:
        if "name" in d:
            c.execute("UPDATE labs SET custom_name=? WHERE id=?", (d["name"].strip(), lab_id))
        for k in ("hidden", "pinned"):
            if k in d:
                c.execute(f"UPDATE labs SET {k}=? WHERE id=?", (1 if d[k] else 0, lab_id))
    return {"ok": True}


@app.post("/api/labs/{lab_id}/merge")
async def merge_lab(lab_id: int, request: Request):
    into = int((await request.json())["into"])
    if into == lab_id:
        raise HTTPException(400, "Choose another lab")
    labs.merge(lab_id, into)
    return {"ok": True}


@app.post("/api/labs/recompute")
def recompute_labs():
    labs.recompute()
    return {"ok": True}


@app.get("/api/network")
def network(lab: int | None = None, collection: int | None = None):
    return labs.network(lab=lab, collection=collection)


@app.get("/api/items/{item_id}/relations")
def relations(item_id: int, lab: int | None = None, collection: int | None = None):
    ctx = labs.context_ids(lab=lab, collection=collection)
    return labs.relations(item_id, ctx)


@app.post("/api/add_missing")
async def add_missing(request: Request):
    """Add a referenced paper that is not in the library yet."""
    d = await request.json()
    doi, oa_id = (d.get("doi") or "").strip(), (d.get("oa_id") or "").strip()
    try:
        if doi:
            dup = db.find_duplicate(doi=doi)
            if dup:
                return {"status": "already in library", "item_id": dup}
            rec = metadata.crossref_by_doi(doi)
        else:
            rec = None
        if not rec and oa_id:
            w = metadata.openalex_work(oa_id=oa_id)
            if w:
                names = [labs.split_display(a["name"]) for a in w["authorships"]]
                rec = {"title": w["title"], "year": w["year"], "date": w["year"], "journal": w["journal"],
                       "doi": w["doi"], "authors": [{"family": f, "given": g} for f, g in names]}
    except metadata.NetworkError as e:
        raise HTTPException(503, str(e))
    if not rec:
        raise HTTPException(404, "Not found online")
    rec.update(inbox=1, source="cited by your papers")
    item_id = db.create_item(rec)
    db.reindex(item_id)
    library.jobs.put(("complete", item_id))
    return {"status": "added", "item_id": item_id}


@app.post("/api/retry_lookups")
def retry_lookups():
    library.retry_offline()
    return {"queued": library.jobs.qsize()}


# ------------------------------------------------------------------ export

@app.get("/api/export")
def export(format: str = "ris", ids: str = "", collection: int | None = None):
    if format not in exporters.FORMATS:
        raise HTTPException(400, "Unknown format")
    if ids:
        id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()]
    elif collection is not None:
        id_list = [r["item_id"] for r in db.q("SELECT item_id FROM item_collections WHERE collection_id=?", (collection,))]
    else:
        id_list = [r["id"] for r in db.q("SELECT id FROM items ORDER BY id")]
    items = [db.get_item(i) for i in id_list]
    fn, mime, ext = exporters.FORMATS[format]
    name = "library"
    if collection is not None:
        r = db.q1("SELECT name FROM collections WHERE id=?", (collection,))
        name = re.sub(r"[^\w\- ]", "", r["name"]) if r else name
    return Response(fn([i for i in items if i]), media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="{name}.{ext}"'})


# ------------------------------------------------------------------ settings

@app.get("/api/settings")
def get_settings():
    return {k: db.get_setting(k) for k in db.DEFAULT_SETTINGS}


@app.put("/api/settings")
async def put_settings(request: Request):
    d = await request.json()
    errors = []
    if "watched_folders" in d:
        clean = []
        for w in d["watched_folders"]:
            p = (w.get("path") or "").strip().strip('"')
            if not p:
                continue
            if not Path(p).is_dir():
                errors.append(f"Folder not found: {p}")
                continue
            clean.append({"path": p, "recursive": bool(w.get("recursive"))})
        d["watched_folders"] = clean
    for k in db.DEFAULT_SETTINGS:
        if k in d:
            db.set_setting(k, d[k])
    return {"settings": get_settings(), "errors": errors}


# ------------------------------------------------------------------ Word add-in: styles and citations

def _csl():
    from . import csl
    return csl


@app.get("/api/styles")
def styles():
    return _csl().installed_styles()


@app.get("/api/styles/search")
def styles_search(q: str = ""):
    try:
        return _csl().search_styles(q)
    except Exception as e:
        raise HTTPException(503, f"Style list not available: {e}")


@app.post("/api/styles/install")
async def styles_install(request: Request):
    sid = (await request.json()).get("id", "")
    try:
        return _csl().install_style(sid)
    except Exception as e:
        raise HTTPException(503, f"Could not install style: {e}")


@app.post("/api/cite/render")
async def cite_render(request: Request):
    d = await request.json()
    try:
        return await _run_in_thread(_csl().render, d.get("style") or "cell", d.get("citations") or [],
                                    bool(d.get("bibliography", True)))
    except Exception as e:
        raise HTTPException(500, f"Formatting failed: {e}")


@app.get("/api/cite/item/{item_id}")
def cite_item(item_id: int):
    it = db.get_item(item_id)
    if not it:
        raise HTTPException(404)
    d = exporters.csl_item(it)
    d.pop("id", None)
    return {"id": item_id, "itemData": d, "label": f"{library.author_part(it['authors'])} {it.get('year', '')}".strip(),
            "title": it.get("title", "")}


def _match_or_create(data: dict, source: str) -> int:
    from .importers.formats import parse_csl_json
    rec = parse_csl_json(json.dumps([data]))["items"][0]["data"]
    dup = db.find_duplicate(rec.get("doi", ""), rec.get("pmid", ""), rec.get("title", ""), rec.get("year", ""))
    if dup:
        return dup
    rec.update(inbox=1, source=source)
    iid = db.create_item(rec)
    db.reindex(iid)
    library.jobs.put(("complete", iid))
    return iid


def _endnote_records(code: str, data: str) -> list[dict]:
    """CSL-like dicts from an EndNote 'EN.CITE' field (inline XML or base64 field data)."""
    import base64
    from .importers.formats import parse_endnote_xml
    text = code + "\n" + (data or "")
    xml = re.search(r"<EndNote>.*</EndNote>", text, re.S)
    if not xml:
        for chunk in re.findall(r"[A-Za-z0-9+/=\s]{40,}", data or ""):
            try:
                dec = base64.b64decode(re.sub(r"\s", "", chunk) + "==").decode("utf-8", "ignore")
            except Exception:
                continue
            xml = re.search(r"<EndNote>.*</EndNote>", dec, re.S)
            if xml:
                break
    if not xml:
        return []
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml.group(0))
    out = []
    for cite in root.iter("Cite"):
        rec = cite.find("record")
        pages = (cite.findtext("Pages") or "").strip()
        if rec is None:
            continue
        wrapped = "<xml><records>" + ET.tostring(rec, encoding="unicode") + "</records></xml>"
        parsed = parse_endnote_xml(wrapped)["items"]
        if parsed:
            out.append({"data": parsed[0]["data"], "locator": pages})
    return out


def _to_csl(rec_data: dict) -> dict:
    from .exporters import csl_item
    d = csl_item({"id": 0, "tags": [], "notes": [], "attachments": [], **{k: "" for k in db.ITEM_FIELDS}, **rec_data})
    d.pop("id", None)
    return d


@app.post("/api/cite/convert")
async def cite_convert(request: Request):
    """Turn a Zotero, Mendeley or EndNote field into a LitManager citation."""
    d = await request.json()
    code, data = d.get("code", ""), d.get("data", "")
    c = code.strip()
    if re.search(r"ZOTERO_BIBL|CSL_BIBLIOGRAPHY|EN\.REFLIST|Mendeley Bibliography", c):
        return {"kind": "bib"}
    m = re.search(r"(?:ZOTERO_ITEM\s+)?CSL_CITATION\s+(\{.*\})\s*$", c, re.S)
    if m:
        try:
            z = json.loads(m.group(1))
        except Exception:
            return {"kind": "unknown"}
        items = []
        for ci in z.get("citationItems", []):
            data_ = ci.get("itemData") or {}
            iid = _match_or_create(data_, "Word document (Zotero)")
            items.append({"id": iid, "locator": ci.get("locator", ""), "label": ci.get("label", ""),
                          "prefix": ci.get("prefix", ""), "suffix": ci.get("suffix", ""),
                          "suppress_author": bool(ci.get("suppress-author")),
                          "itemData": cite_item(iid)["itemData"]})
        return {"kind": "cite", "items": items}
    if "EN.CITE" in c:
        items = []
        for r in _endnote_records(code, data):
            csl_d = _to_csl(r["data"])
            iid = _match_or_create(csl_d, "Word document (EndNote)")
            items.append({"id": iid, "locator": r["locator"], "itemData": cite_item(iid)["itemData"]})
        return {"kind": "cite" if items else "unknown", "items": items}
    return {"kind": "unknown"}


@app.post("/api/cite/zotero_code")
async def cite_zotero_code(request: Request):
    """Field code that Zotero understands, for sharing a document with Zotero users."""
    import uuid
    d = await request.json()
    items = []
    for n, it in enumerate(d.get("items", []), 1):
        data = dict(it.get("itemData") or {})
        data["id"] = n
        ci = {"id": n, "uris": [], "itemData": data}
        for k in ("locator", "label", "prefix", "suffix"):
            if it.get(k):
                ci[k] = it[k]
        items.append(ci)
    text = d.get("text", "")
    z = {"citationID": uuid.uuid4().hex[:8], "properties": {"formattedCitation": text, "plainCitation": text, "noteIndex": 0},
         "citationItems": items, "schema": "https://github.com/citation-style-language/schema/raw/master/csl-citation.json"}
    return {"code": " ADDIN ZOTERO_ITEM CSL_CITATION " + json.dumps(z, ensure_ascii=False) + " ",
            "bib_code": ' ADDIN ZOTERO_BIBL {"uncited":[],"omitted":[],"custom":[]} CSL_BIBLIOGRAPHY ',
            "pref": '<data data-version="3"><session id="litman"/><style id="http://www.zotero.org/styles/'
                    + re.sub(r"[^a-z0-9\-]", "", d.get("style", "cell")) + '" hasBibliography="1" bibliographyStyleHasBeenSet="1"/>'
                    '<prefs><pref name="fieldType" value="Field"/></prefs></data>'}


# ------------------------------------------------------------------ references of a paper

@app.get("/api/items/{item_id}/references")
async def item_references(item_id: int):
    from . import references
    if not db.get_item(item_id, full=False):
        raise HTTPException(404)
    return await _run_in_thread(references.list_refs, item_id)


@app.post("/api/references/download")
async def reference_download(request: Request):
    from . import references
    d = await request.json()
    try:
        return await _run_in_thread(lambda: references.download(d.get("doi", ""), d.get("oa_id", ""),
                                                                d.get("oa_pdf", ""), d.get("pmcid", "")))
    except metadata.NetworkError as e:
        raise HTTPException(503, str(e))


@app.post("/api/references/url")
async def reference_url(request: Request):
    from . import references
    d = await request.json()
    return {"url": references.open_url(d.get("doi", ""), d.get("oa_landing", ""), d.get("pmid", ""), d.get("title", ""))}


@app.post("/api/items/{item_id}/references/from_pdf")
async def references_from_pdf(item_id: int):
    """Read the reference list from the paper's PDF now (when online sources have none)."""
    from . import references
    with db.tx() as c:
        c.execute("UPDATE items SET refs_fallback=1 WHERE id=?", (item_id,))
    await _run_in_thread(references.job_fallback, item_id)
    return await _run_in_thread(references.list_refs, item_id)


# ------------------------------------------------------------------ suggestions for a sentence

def _suggest_state():
    from . import suggest
    st = suggest.state["status"]
    if st == "ready":
        left = db.q1("SELECT count(*) FROM items WHERE coalesce(emb_done,0)=0")[0]
        if left:
            return f"indexing {left}"
        return "ready" if suggest.state.get("rerank") else "ready (no claim check)"
    return st


@app.post("/api/suggest")
async def suggest_local(request: Request):
    from . import suggest
    d = await request.json()
    lab = d.get("lab")
    return await _run_in_thread(lambda: suggest.suggest_local(
        d.get("text", ""), int(d.get("k", 5)), d.get("mode", "best"),
        int(lab) if lab else None, bool(d.get("exclude_reviews")),
        [int(x) for x in (d.get("cited") or [])], bool(d.get("show_all"))))


@app.post("/api/suggest/online")
async def suggest_online(request: Request):
    from . import suggest
    d = await request.json()
    lab = d.get("lab")
    return await _run_in_thread(lambda: suggest.suggest_online(
        d.get("text", ""), mode=d.get("mode", "best"), lab=int(lab) if lab else None,
        exclude_reviews=bool(d.get("exclude_reviews"))))


@app.post("/api/suggest/add")
async def suggest_add(request: Request):
    from . import suggest
    d = await request.json()
    try:
        return await _run_in_thread(suggest.add_and_get, d)
    except metadata.NetworkError as e:
        raise HTTPException(503, str(e))


# ------------------------------------------------------------------ commands for the app window

_ui_commands = []


def _take_commands():
    out = list(_ui_commands)
    del _ui_commands[:]
    return out


_ui_event = None


def _event():
    global _ui_event
    if _ui_event is None:
        import asyncio
        _ui_event = asyncio.Event()
    return _ui_event


@app.post("/api/ui/command")
async def ui_command(request: Request):
    d = await request.json()
    _ui_commands.append(d)
    if len(_ui_commands) > 10:
        del _ui_commands[:-10]
    _event().set()
    return {"ok": True}


@app.get("/api/ui/wait")
async def ui_wait():
    """Returns as soon as a command for the window arrives (or after 20 s with none)."""
    import asyncio
    ev = _event()
    if not _ui_commands:
        ev.clear()
        try:
            await asyncio.wait_for(ev.wait(), 20)
        except asyncio.TimeoutError:
            pass
    return {"commands": _take_commands()}


@app.post("/api/methods")
async def methods(request: Request):
    from . import suggest
    d = await request.json()
    lab = d.get("lab")
    return await _run_in_thread(lambda: suggest.find_methods(d.get("q", ""), int(lab) if lab else None))
