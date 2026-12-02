"""Citation markers inside a paper's sentence, resolved to the papers they point to.

When a paper says "Tat is secreted from infected cells (9-11)" the accurate reference for that
statement is usually works 9-11, not the paper itself. The paper's own reference list (read from
its PDF, in order) is matched once to the works already known for it, and kept.
"""
import json
import re

from . import db
from .db import norm_title, clean_doi

BRACKET = re.compile(r"\[(\d{1,3}(?:\s*[–\-,]\s*\d{1,3})*)\]")
PAREN_NUM = re.compile(r"\((\d{1,3}(?:\s*[–\-,]\s*\d{1,3})*)\)")
# superscript numbers come out of a PDF glued to the word or the full stop before them
SUPER = re.compile(r"(?:(?<=[a-z]{4})|(?<=[a-z]{3}[\.,\)]))(\d{1,3}(?:[–\-,]\d{1,3})*)(?=[\s\.,;:]|$)")
AUTHOR_YEAR = re.compile(r"\(([^()]{4,200}?(?:19|20)\d\d[a-z]?[^()]{0,40}?)\)")
ONE_AY = re.compile(r"([A-Z][A-Za-z'’\-]+)(?:\s+(?:et al\.?|and\s+[A-Z][A-Za-z'’\-]+|&\s+[A-Z][A-Za-z'’\-]+))?,?\s+((?:19|20)\d\d)")

_style_cache = {}


def _numbers(spec: str) -> list[int]:
    out = []
    for part in re.split(r"\s*,\s*", spec.strip()):
        m = re.match(r"^(\d{1,3})\s*[–\-]\s*(\d{1,3})$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b <= a + 30:
                out.extend(range(a, b + 1))
        elif part.isdigit():
            out.append(int(part))
    return out


def paper_style(item_id) -> str:
    """How this paper marks citations: 'bracket', 'paren', 'super', 'author' or ''."""
    if item_id in _style_cache:
        return _style_cache[item_id]
    ft = db.q1("SELECT text FROM fulltext WHERE item_id=?", (item_id,))
    text = (ft["text"] if ft else "") or ""
    body = text[: int(len(text) * 0.75)]
    counts = {
        "bracket": len(BRACKET.findall(body)),
        "paren": len(PAREN_NUM.findall(body)),
        "author": sum(1 for m in AUTHOR_YEAR.finditer(body) if ONE_AY.search(m.group(1))),
        "super": len(SUPER.findall(body)),
    }
    style = max(counts, key=counts.get)
    if counts[style] < 8:
        style = ""
    _style_cache[item_id] = style
    return style


def strip_marks(sentence: str) -> str:
    s = BRACKET.sub("", sentence)
    s = SUPER.sub("", s)
    return re.sub(r"\s+([.,;])", r"\1", s).strip()


# ---------------------------------------------------------------- the paper's reference list, in order

def _known_works(item_id):
    """Works this paper is known to cite: from OpenAlex, else Crossref/PDF lists."""
    rows = [dict(r) for r in db.q(
        "SELECT w.oa_id, w.doi, w.title, w.year, w.authors, w.journal, w.oa_pdf, w.pmid, w.pmcid "
        "FROM refs r JOIN oa_works w ON w.oa_id = r.ref_oa WHERE r.item_id=? AND w.full=1 AND w.title!=''", (item_id,))]
    if not rows:
        rows = [dict(r) | {"oa_id": "", "oa_pdf": "", "pmid": "", "pmcid": ""} for r in db.q(
            "SELECT doi, title, year, authors, journal FROM extra_refs WHERE item_id=? AND title!=''", (item_id,))]
    return rows


ORDER_VERSION = 6          # raise when the reading of reference lists changes: stored orders are rebuilt


def _inputs(item_id):
    """What the stored order was built from: number of known works and length of the text (with the version)."""
    works = len(_known_works(item_id))
    ft = db.q1("SELECT length(text) FROM fulltext WHERE item_id=?", (item_id,))
    return works, (ft[0] if ft and ft[0] else 0) * 100 + ORDER_VERSION


def ordered_refs(item_id) -> list[dict]:
    done = db.q1("SELECT * FROM ref_order_done WHERE item_id=?", (item_id,))
    if not done or (done["works"], done["ftlen"]) != _inputs(item_id):
        _build_order(item_id)
    return [dict(r) for r in db.q("SELECT pos, num, text, oa_id, doi FROM ref_order WHERE item_id=? ORDER BY pos", (item_id,))]


def _build_order(item_id):
    from .references import split_references_numbered
    ft = db.q1("SELECT text FROM fulltext WHERE item_id=?", (item_id,))
    entries = split_references_numbered((ft["text"] if ft else "") or "")
    # trust the printed numbers only when they run in sequence
    works_n, ftlen = _inputs(item_id)
    nums = [n for n, _ in entries]
    good = sum(1 for i, n in enumerate(nums) if n == i + 1)
    sequential = entries and good >= 0.8 * len(entries)
    works = _known_works(item_id)
    wwords = []
    for w in works:
        words = [x for x in norm_title(w["title"]).split() if len(x) > 3]
        wwords.append(words)
    used = set()
    with db.tx() as c:
        c.execute("DELETE FROM ref_order WHERE item_id=?", (item_id,))
        for pos, (num, text) in enumerate(entries):
            nt = " " + norm_title(text) + " "
            best, best_s = None, 0.0
            for wi, words in enumerate(wwords):
                if wi in used or len(words) < 3:
                    continue
                hit = sum(1 for x in words if (" " + x + " ") in nt) / len(words)
                if hit > best_s and (not works[wi]["year"] or works[wi]["year"] in text):
                    best, best_s = wi, hit
            oa_id = doi = ""
            if best is None or best_s < 0.75:
                alt = by_name_year(text, works, used)      # lists without titles (e.g. JBC style)
                if alt is not None:
                    best, best_s = alt, 1.0
            if best is not None and best_s >= 0.75:
                used.add(best)
                oa_id, doi = works[best]["oa_id"], works[best]["doi"] or ""
            if not doi:
                m = re.search(r"10\.\d{4,9}/[^\s]+", text)
                doi = clean_doi(m.group(0)) if m else ""
            if sequential:
                n_out = num or pos + 1          # numbered list in order
            elif all(n is None for n in nums):
                n_out = pos + 1                 # unnumbered list (author-year style)
            else:
                n_out = num or 0                # numbers present but gaps: trust only printed ones
            c.execute("INSERT INTO ref_order(item_id, pos, num, text, oa_id, doi) VALUES (?,?,?,?,?,?)",
                      (item_id, pos, n_out, text, oa_id, doi))
        c.execute("INSERT OR REPLACE INTO ref_order_done(item_id, n, numbered, works, ftlen) VALUES (?,?,?,?,?)",
                  (item_id, len(entries), int(any(n is not None for n in nums)), works_n, ftlen))


def is_numbered(item_id) -> bool:
    """True when the paper cites by number (its reference list is numbered)."""
    style = paper_style(item_id)
    if style in ("bracket", "paren", "super"):
        return True
    if style == "author":
        return False
    ordered_refs(item_id)
    r = db.q1("SELECT numbered FROM ref_order_done WHERE item_id=?", (item_id,))
    return bool(r and r["numbered"])


def surname_year(authors="", year="", text="") -> str:
    """'Smith 2003' from a work's authors and year, or from the start of a reference entry."""
    name = re.split(r"[,\s]", (authors or "").strip())[0] if authors else ""
    if not name and text:
        m = re.match(r"\s*([A-Z][A-Za-z'’\-]+)", text)
        name = m.group(1) if m else ""
    if not year and text:
        m = re.search(r"\b(19|20)\d\d[a-z]?\b", text)
        year = m.group(0) if m else ""
    return f"{name} {year}".strip()


def entry_key(text: str):
    """(first author's surname, year) at the start of a reference entry."""
    m = re.match(r"\s*([A-Z][A-Za-z'’\-]+)", text or "")
    y = re.search(r"\b(19|20)\d\d\b", text or "")
    return ((m.group(1).lower() if m else ""), (y.group(0) if y else ""))


def by_name_year(text, candidates, used):
    """Index of the one unused candidate whose first author and year match the entry, else None."""
    name, year = entry_key(text)
    if not name or not year:
        return None
    hits = [i for i, c in enumerate(candidates) if i not in used and str(c.get("year") or "") == year
            and (c.get("authors") or "").lower().split(",")[0].split()[:1] == [name]]
    return hits[0] if len(hits) == 1 else None


def invalidate(item_id):
    """Call when a paper's reference data changed."""
    with db.tx() as c:
        c.execute("DELETE FROM ref_order_done WHERE item_id=?", (item_id,))
    _style_cache.pop(item_id, None)


# ---------------------------------------------------------------- resolving

def _describe(oa_id="", doi="", text="", lib=None, num=0):
    w = None
    if oa_id:
        w = db.q1("SELECT * FROM oa_works WHERE oa_id=?", (oa_id,))
    d = {"oa_id": oa_id, "doi": doi or (w["doi"] if w else "") or "", "title": (w["title"] if w else "") or "",
         "year": (w["year"] if w else "") or "", "authors": (w["authors"] if w else "") or "",
         "journal": (w["journal"] if w else "") or "", "oa_pdf": (w["oa_pdf"] if w else "") or "",
         "pmid": (w["pmid"] if w else "") or "", "pmcid": (w["pmcid"] if w else "") or ""}
    if not d["title"] and text:
        d["title"] = text[:160]
        y = re.search(r"(19|20)\d\d", text)
        d["year"] = y.group(0) if y else ""
        d["authors"] = re.split(r"[,\s]", text.strip())[0]
    item_id = None
    if d["oa_id"]:
        r = db.q1("SELECT id FROM items WHERE openalex_id=?", (d["oa_id"],))
        item_id = r["id"] if r else None
    if not item_id and d["doi"]:
        item_id = db.find_duplicate(doi=d["doi"])
    d["item_id"] = item_id
    d["ref_text"] = text[:600] if not d["doi"] and not d["oa_id"] else ""
    d["label"] = surname_year(d["authors"], d["year"], text) or d["title"][:40]
    if num:
        d["label"] = f"[{num}] {d['label']}"
        d["num"] = num
    return d


def sources_for(item_id, sentence: str, limit=6) -> list[dict]:
    """The works a sentence of this paper cites."""
    style = paper_style(item_id)
    if not style or not sentence:
        return []
    out, seen = [], set()

    def add(d):
        key = d["oa_id"] or d["doi"] or d["title"]
        if key and key not in seen:
            seen.add(key)
            out.append(d)

    if style == "author":
        works = _known_works(item_id)
        for m in AUTHOR_YEAR.finditer(sentence):
            for am in ONE_AY.finditer(m.group(1)):
                surname, year = am.group(1).lower(), am.group(2)
                hit = [w for w in works if w["year"] == year and (w["authors"] or "").lower().startswith(surname)]
                if hit:
                    add(_describe(hit[0]["oa_id"], hit[0]["doi"] or ""))
                    continue
                for e in ordered_refs(item_id):
                    if e["text"].lower().startswith(surname) and year in e["text"]:
                        add(_describe(e["oa_id"], e["doi"], e["text"]))
                        break
    else:
        rx = {"bracket": BRACKET, "paren": PAREN_NUM, "super": SUPER}[style]
        wanted = []
        for m in rx.finditer(sentence):
            wanted.extend(_numbers(m.group(1)))
        if wanted:
            by_num = {e["num"]: e for e in ordered_refs(item_id) if e["num"]}
            for n in dict.fromkeys(wanted):
                e = by_num.get(n)
                if e:
                    add(_describe(e["oa_id"], e["doi"], e["text"], num=n))
    return out[:limit]
