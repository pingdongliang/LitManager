"""Each paper's reference list: details, DOIs and free PDFs, cached so it opens instantly.

Sources, in order:
1. OpenAlex reference lists (stored with the paper's authorship data).
2. The reference list the publisher deposited with Crossref, when OpenAlex has none.
3. The reference section read from the paper's own PDF, matched online one by one.
Details for all references are fetched in the background, 50 per request, and kept in the database.
"""
import json
import re
import shutil
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import config, db, labs, metadata
from .db import clean_doi, norm_title

TAGS = re.compile(r"<[^>]+>")
BATCH_PER_JOB = 400     # references fetched per background job before letting other work run


# ---------------------------------------------------------------- background fetching

def missing_details(limit=None):
    sql = ("SELECT DISTINCT r.ref_oa FROM refs r LEFT JOIN oa_works w ON w.oa_id = r.ref_oa "
           "WHERE w.oa_id IS NULL OR w.full = 0")
    rows = [r[0] for r in db.q(sql + (f" LIMIT {int(limit)}" if limit else ""))]
    return rows


def job_prefetch():
    """Fetch details for up to BATCH_PER_JOB references; returns True when more remain."""
    ids = missing_details(BATCH_PER_JOB)
    if not ids:
        return False
    works = metadata.openalex_batch(ids)        # raises NetworkError when offline
    got = {w["oa_id"] for w in works}
    with db.tx() as c:
        labs.store_works(works, c)
        # works OpenAlex does not return (merged or deleted records): remember them so we stop asking
        for oid in ids:
            if oid not in got:
                c.execute("INSERT OR REPLACE INTO oa_works(oa_id, title, fetched, full) VALUES (?, '', ?, 1)",
                          (oid, time.time()))
    return len(ids) == BATCH_PER_JOB


def items_needing_fallback():
    return [r["id"] for r in db.q(
        "SELECT i.id FROM items i WHERE i.oa_done != 0 AND coalesce(i.refs_fallback, 0) < 2 "
        "AND NOT EXISTS (SELECT 1 FROM refs r WHERE r.item_id = i.id) "
        "AND NOT EXISTS (SELECT 1 FROM extra_refs e WHERE e.item_id = i.id)")]


def job_fallback(item_id):
    """Reference list from Crossref, else from the PDF."""
    it = db.get_item(item_id, full=False)
    if not it:
        return
    stage = it.get("refs_fallback") or 0
    refs, source = [], ""
    if stage < 1 and it.get("doi"):
        refs = metadata.crossref_references(it["doi"])
        source = "crossref"
        with db.tx() as c:
            c.execute("UPDATE items SET refs_fallback=1 WHERE id=?", (item_id,))
    if not refs:
        refs = refs_from_pdf(item_id)
        source = "pdf"
        with db.tx() as c:
            c.execute("UPDATE items SET refs_fallback=2 WHERE id=?", (item_id,))
    if refs:
        with db.tx() as c:
            c.execute("DELETE FROM extra_refs WHERE item_id=?", (item_id,))
            for n, r in enumerate(refs):
                c.execute("INSERT INTO extra_refs(item_id, pos, doi, title, year, authors, journal, unstructured, source) "
                          "VALUES (?,?,?,?,?,?,?,?,?)", (item_id, n, r.get("doi", ""), r.get("title", ""), r.get("year", ""),
                                                         r.get("authors", ""), r.get("journal", ""),
                                                         r.get("unstructured", ""), source))


# ---------------------------------------------------------------- reading references from a PDF

HEAD = re.compile(r"^\s*(references|references and notes|literature cited|bibliography|works cited|references cited)\s*$", re.I)
STOP = re.compile(r"^\s*(supplementa\w+ (information|material|data)|figure legends|figures?|tables?|appendix|"
                  r"acknowledg(e)?ments?|author contributions|star\s*methods|key resources table)\s*$", re.I)


NUM_START = re.compile(r"^\s*\[?(\d{1,3})(?:\]|\.|\)|(?=\s|$))\s*(.*)$")


def _numbered_entries(block: str) -> list[str]:
    """Split a numbered reference list, following the numbers in sequence.

    Every line starting with a number is a candidate; the longest chain whose numbers go up by one (a gap of
    one or two is allowed where the PDF lost an entry) wins. So a volume or year at the start of a wrapped
    line ("71 Infection. PLoS…") or a stray page number never splits an entry.
    """
    lines = block.split("\n")
    cands = []                                  # (line index, number)
    for i, ln in enumerate(lines):
        m = NUM_START.match(ln)
        if not m:
            continue
        rest = m.group(2)
        if not rest:                            # number alone on its line, entry text on the next
            rest = lines[i + 1].strip() if i + 1 < len(lines) else ""
        if re.match(r"[A-Z\u00c0-\u024f]", rest):
            cands.append((i, int(m.group(1))))
    if len(cands) < 5:
        return []
    best, prev = [0.0] * len(cands), [-1] * len(cands)
    for b, (_, nb) in enumerate(cands):
        best[b] = 1 - 0.6 * (nb - 1) if nb <= 3 else float("-inf")
        for a in range(max(0, b - 300), b):
            step = nb - cands[a][1]
            if 1 <= step <= 3 and best[a] > float("-inf"):
                v = best[a] + 1 - 0.6 * (step - 1)
                if v > best[b]:
                    best[b], prev[b] = v, a
    end = max(range(len(cands)), key=lambda k: best[k])
    if best[end] < 5:
        return []
    chain = []
    while end >= 0:
        chain.append(cands[end])
        end = prev[end]
    chain.reverse()
    # two-column pages can come out of the PDF in the wrong order ("14, 25…31, 15…"): runs of numbers
    # the chain skipped are added where they fill its gaps
    have = {n for _, n in chain}
    used = {i for i, _ in chain}
    top = max(have)
    rest = [c for c in cands if c[0] not in used]
    k = 0
    while k < len(rest):
        i0, n0 = rest[k]
        if n0 in have or n0 > top + 3:
            k += 1
            continue
        run, nxt, m = [(i0, n0)], n0 + 1, k + 1
        while m < len(rest) and m <= k + 40:
            if rest[m][1] == nxt and nxt not in have:
                run.append(rest[m])
                nxt += 1
            m += 1
        if len(run) >= 2:
            chain.extend(run)
            have.update(n for _, n in run)
            top = max(top, max(n for _, n in run))
            k = rest.index(run[-1]) + 1
        else:
            k += 1
    starts = sorted(chain)                      # in line order, to cut the text
    texts = {}
    for k, (i, n) in enumerate(starts):
        j = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        texts[n] = "\n".join(lines[i:j])
    return [texts[n] for n in sorted(texts) if len(texts[n]) > 40]


def split_references_numbered(text: str) -> list[tuple]:
    """Entries of a paper's reference list as (number or None, text)."""
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if HEAD.match(ln):
            start = i + 1                      # the last heading wins (main text may mention "references")
    if start is None:
        # no heading (e.g. Nature letters): the last place a numbered list starting at 1 runs on
        for i in range(len(lines) - 1, -1, -1):
            m = NUM_START.match(lines[i])
            if m and m.group(1) == "1" and len(_numbered_entries("\n".join(x.strip() for x in lines[i:]))) >= 8:
                start = i
                break
        if start is None:
            return []
    body = []
    for ln in lines[start:]:
        if STOP.match(ln) and len(body) > 5:
            break
        body.append(ln.strip())
    block = "\n".join(body).replace("\u200b", "")
    entries = _numbered_entries(block)
    if len(entries) < 5:
        # author-year lists: a line starting "Surname X," / "Surname, X." begins a new entry
        # once the current one already has its year
        start_re = re.compile(r"^[A-Z][A-Za-z'’\-]+(?: [a-z]{1,3})?,?\s+(?:[A-Z]\.?-?){1,3}[,\s\.]")
        year_re = re.compile(r"(19|20)\d\d")
        entries, cur = [], ""
        for ln in block.split("\n"):
            if cur and len(cur) > 60 and year_re.search(cur) and start_re.match(ln):
                entries.append(cur)
                cur = ln
            else:
                cur = (cur + "\n" + ln) if cur else ln
        if cur:
            entries.append(cur)
    out = []
    for e in entries:
        e = re.sub(r"-\n(?=[a-z])", "", e)          # rejoin hyphenated words
        e = " ".join(e.split())
        m = re.match(r"^\[?(\d{1,3})(?:\]|\.|\))?\s+", e)
        num = int(m.group(1)) if m else None
        e = e[m.end():] if m else e
        if len(e) >= 40:
            out.append((num, e[:1200]))          # a long one ran into figure text or a page footer
    return out[:800]


def split_references(text: str) -> list[str]:
    return [e for _n, e in split_references_numbered(text)]


def match_reference(text: str) -> dict:
    """DOI printed in the entry, else the best Crossref match for the whole entry."""
    m = re.search(r"10\.\d{4,9}/[^\s]+", text)
    if m:
        doi = clean_doi(m.group(0))
        return {"doi": doi, "unstructured": text}
    try:
        cands = metadata.crossref_search(text[:500], rows=2)
    except metadata.NetworkError:
        return {"unstructured": text}
    t = norm_title(text)
    for c in cands:
        words = [w for w in norm_title(c.get("title", "")).split() if len(w) > 3]
        if words and sum(1 for w in words if w in t) / len(words) >= 0.8:
            a = c.get("authors") or [{}]
            return {"doi": c.get("doi", ""), "title": c.get("title", ""), "year": c.get("year", ""),
                    "authors": (a[0].get("family") or a[0].get("literal", "")) + (" et al." if len(a) > 1 else ""),
                    "journal": c.get("journal", ""), "unstructured": text}
    return {"unstructured": text}


def refs_from_pdf(item_id) -> list[dict]:
    from .library import pdf_text
    att = db.q1("SELECT path FROM attachments WHERE item_id=? AND role='main' AND missing=0", (item_id,))
    if not att or not Path(att["path"]).exists():
        return []
    try:
        text = "\n".join(pdf_text(att["path"]))
    except Exception:
        return []
    return [match_reference(e) for e in split_references(text)]


# ---------------------------------------------------------------- the list shown for a paper

def _in_library():
    by_oa = {r["openalex_id"]: r["id"] for r in db.q("SELECT id, openalex_id FROM items WHERE openalex_id != ''")}
    by_doi = {(r["doi"] or "").lower(): r["id"] for r in db.q("SELECT id, doi FROM items WHERE doi != ''")}
    return by_oa, by_doi


def list_refs(item_id: int, fetch_missing=True) -> dict:
    oa_ids = [r["ref_oa"] for r in db.q("SELECT ref_oa FROM refs WHERE item_id=?", (item_id,))]
    if oa_ids and fetch_missing:
        missing = [o for o in oa_ids if not db.q1("SELECT 1 FROM oa_works WHERE oa_id=? AND full=1", (o,))]
        if missing:
            try:
                labs._cache_works(missing)       # at most a few requests for one paper
            except Exception:
                pass
    by_oa, by_doi = _in_library()
    rows = []
    pending = 0
    for o in oa_ids:
        w = db.q1("SELECT * FROM oa_works WHERE oa_id=?", (o,))
        if not w or not w["full"]:
            pending += 1
            rows.append({"oa_id": o, "pending": True, "title": "", "doi": "", "year": "", "authors": "", "journal": ""})
            continue
        if not w["title"] and not w["doi"]:
            continue                              # record no longer exists in OpenAlex
        rows.append({"oa_id": o, "doi": w["doi"] or "", "title": w["title"] or "", "year": w["year"] or "",
                     "authors": w["authors"] or "", "journal": w["journal"] or "", "is_oa": bool(w["is_oa"]),
                     "oa_pdf": w["oa_pdf"] or "", "oa_landing": w["oa_landing"] or "", "pmid": w["pmid"] or "",
                     "pmcid": w["pmcid"] or "", "source": "OpenAlex"})
    source = "OpenAlex" if oa_ids else ""
    if not oa_ids:
        for r in db.q("SELECT * FROM extra_refs WHERE item_id=? ORDER BY pos", (item_id,)):
            rows.append({"oa_id": "", "doi": r["doi"], "title": r["title"] or "", "year": r["year"], "authors": r["authors"],
                         "journal": r["journal"], "unstructured": r["unstructured"], "is_oa": False, "oa_pdf": "",
                         "oa_landing": "", "pmid": "", "pmcid": "", "source": "Crossref" if r["source"] == "crossref" else "PDF"})
            source = rows[-1]["source"]
    for r in rows:
        lib = by_oa.get(r.get("oa_id")) or by_doi.get((r.get("doi") or "").lower())
        r["item_id"] = lib
        if lib and not r.get("authors"):
            li = db.get_item(lib, full=False)
            if li:
                from .library import author_part
                r["authors"] = author_part(li["authors"]).replace("Unknown", "")
    rows = _number_rows(item_id, rows, by_oa, by_doi)
    it = db.get_item(item_id, full=False) or {}
    state = "ok" if rows else ("searching" if (it.get("refs_fallback") or 0) < 2 and it.get("oa_done") != 0 else
                               "waiting" if it.get("oa_done") == 0 else "none")
    return {"refs": rows, "pending": pending, "source": source, "state": state,
            "proxy": db.get_setting("proxy_prefix") or ""}


def _number_rows(item_id, rows, by_oa, by_doi):
    """Give each reference the label the paper cites it by ('12' or 'Smith 2003'), in the paper's order."""
    from . import citemarks
    try:
        entries = citemarks.ordered_refs(item_id)
        numbered = citemarks.is_numbered(item_id)
    except Exception:
        return rows
    if not entries:
        for r in rows:
            r["label"] = citemarks.surname_year(r.get("authors", ""), str(r.get("year") or ""), r.get("unstructured", ""))
        return rows
    words = []
    for r in rows:
        w = [x for x in norm_title(TAGS.sub("", r.get("title") or r.get("unstructured") or "")).split() if len(x) > 3]
        words.append(w)
    used, matched = set(), 0
    extra = []
    for e in entries:
        ri = None
        for i, r in enumerate(rows):
            if i in used:
                continue
            if (e["oa_id"] and r.get("oa_id") == e["oa_id"]) or \
               (e["doi"] and (r.get("doi") or "").lower() == e["doi"].lower()):
                ri = i
                break
        if ri is None:
            nt = " " + norm_title(e["text"]) + " "
            best, best_s = None, 0.0
            for i, w in enumerate(words):
                if i in used or len(w) < 3:
                    continue
                s = sum(1 for x in w if (" " + x + " ") in nt) / len(w)
                if s > best_s:
                    best, best_s = i, s
            if best is not None and best_s >= 0.75:
                ri = best
            else:
                ri = citemarks.by_name_year(e["text"], rows, used)
        if ri is None:
            extra.append(e)
            continue
        used.add(ri)
        matched += 1
        r = rows[ri]
        r["pos"], r["ref_text"] = e["pos"], e["text"]
        if numbered and e["num"]:
            r["num"] = e["num"]
    # entries only in the PDF: add them when the PDF's list is clearly the same list
    nums = [e["num"] for e in entries]
    clean = numbered and len(nums) >= 5 and \
        sum(1 for a, b in zip(nums, nums[1:]) if a and b and b == a + 1) >= 0.9 * (len(nums) - 1)
    if not rows or clean or matched >= 0.5 * len(entries):
        for e in extra:
            doi = e["doi"] or ""
            rows.append({"oa_id": "", "doi": doi, "title": "", "year": "", "authors": "", "journal": "",
                         "unstructured": e["text"], "is_oa": False, "oa_pdf": "", "oa_landing": "", "pmid": "",
                         "pmcid": "", "source": "PDF", "pos": e["pos"], "ref_text": e["text"],
                         "num": e["num"] if numbered and e["num"] else None,
                         "item_id": by_doi.get(doi.lower()) if doi else None})
    for r in rows:
        if r.get("num"):
            r["label"] = str(r["num"])
        else:
            r["label"] = citemarks.surname_year(r.get("authors", ""), str(r.get("year") or ""),
                                                r.get("unstructured") or r.get("ref_text", ""))
    rows.sort(key=lambda r: (r.get("pos") is None, r.get("pos") if r.get("pos") is not None else 0))
    return rows


# ---------------------------------------------------------------- downloading

def _fetch_pdf(url: str, dst: Path) -> bool:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LitManager/1.0",
        "Accept": "application/pdf,*/*;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            head = r.read(5)
            if head != b"%PDF-":
                return False
            with open(dst, "wb") as f:
                f.write(head)
                shutil.copyfileobj(r, f)
        return dst.stat().st_size > 10000
    except Exception:
        return False


def download(doi: str = "", oa_id: str = "", oa_pdf: str = "", pmcid: str = "") -> dict:
    """Get a free PDF of a cited paper and add it to the library. Returns {status, item_id?}."""
    from . import library
    urls = []
    if oa_pdf:
        urls.append(oa_pdf)
    if pmcid:
        urls.append(f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={pmcid}&blobtype=pdf")
    if not urls and (doi or oa_id):
        w = None
        try:
            w = metadata.openalex_work(doi=doi, oa_id=oa_id)
        except metadata.NetworkError:
            pass
        if w:
            if w.get("oa_pdf"):
                urls.append(w["oa_pdf"])
            if w.get("pmcid"):
                urls.append(f"https://europepmc.org/backend/ptpmcrender.fcgi?accid={w['pmcid']}&blobtype=pdf")
    tmp = config.DATA_DIR / f"dl-{time.time_ns()}.pdf"
    ok = any(_fetch_pdf(u, tmp) for u in urls)
    if not ok:
        tmp.unlink(missing_ok=True)
        return {"status": "no_free_pdf"}
    # we know which paper this is: add it directly instead of guessing from the file
    rec = metadata.crossref_by_doi(doi) if doi else None
    if not rec and oa_id:
        w = metadata.openalex_work(oa_id=oa_id)
        if w:
            names = [labs.split_display(a["name"]) for a in w["authorships"]]
            rec = {"title": w["title"], "year": w["year"], "date": w["year"], "journal": w["journal"], "doi": w["doi"],
                   "authors": [{"family": f, "given": g} for f, g in names]}
    if not rec:
        dst = library.unique_path(config.INBOX_DIR, f"download-{time.time_ns()}.pdf")
        shutil.move(str(tmp), str(dst))
        return {"status": "queued"}
    dup = db.find_duplicate(rec.get("doi", ""), rec.get("pmid", ""), rec.get("title", ""), rec.get("year", ""))
    if dup and library.has_main(dup):
        tmp.unlink(missing_ok=True)
        return {"status": "in_library", "item_id": dup}
    if dup:
        item_id = dup
    else:
        rec.update(inbox=1, source="downloaded from references")
        item_id = db.create_item(rec)
        db.update_item(item_id, {"verified": 1, "verify_note": "downloaded"})
    item = db.get_item(item_id, full=False)
    dst = library.place_file(tmp, item, "upload")
    library.attach(item_id, dst)
    db.reindex(item_id)
    library.jobs.put(("complete", item_id))
    library.jobs.put(("text", item_id))
    library.status["labs_dirty"] = True
    db.log(f"Downloaded: {dst.name}")
    return {"status": "added", "item_id": item_id}


def open_url(doi: str = "", oa_landing: str = "", pmid: str = "", title: str = "") -> str:
    """Best page to open in the browser for a reference, through the library proxy when set."""
    proxy = (db.get_setting("proxy_prefix") or "").strip()
    if doi:
        url = "https://doi.org/" + doi
        return proxy + url if proxy else url
    if oa_landing:
        return oa_landing
    if pmid:
        return f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    return "https://scholar.google.com/scholar?q=" + urllib.parse.quote(title)
