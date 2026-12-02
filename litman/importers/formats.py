"""Readers for RIS, BibTeX, EndNote XML and CSL-JSON.

Each returns {"items": [record], "collections": []} where a record is
{"key", "data", "tags", "notes", "files"} — the same shape as the Zotero reader.
"""
import json
import re
import xml.etree.ElementTree as ET

from ..db import clean_doi
from .zotero_rdf import html_to_text, parse_date

RIS_TYPES = {
    "JOUR": "journalArticle", "JFULL": "journalArticle", "EJOUR": "journalArticle",
    "BOOK": "book", "CHAP": "bookSection", "THES": "thesis", "RPRT": "report",
    "CONF": "conferencePaper", "CPAPER": "conferencePaper", "ELEC": "webpage",
    "GEN": "document", "MANSCPT": "manuscript",
}


def _name(s: str) -> dict:
    s = s.strip()
    if "," in s:
        fam, giv = s.split(",", 1)
        return {"family": fam.strip(), "given": giv.strip()}
    parts = s.split()
    if len(parts) == 1:
        return {"literal": s}
    return {"family": parts[-1], "given": " ".join(parts[:-1])}


def _rec(key, d, tags=(), notes=(), files=()):
    d = {k: v for k, v in d.items() if v}
    if d.get("doi"):
        d["doi"] = clean_doi(d["doi"])
    return {"key": key, "data": d, "tags": [(t, 0) for t in tags if t], "notes": [n for n in notes if n],
            "files": [f for f in files if f and not f.lower().startswith(("http://", "https://"))]}


# ---------------- RIS ----------------

def parse_ris(text: str) -> dict:
    items, cur = [], None
    for raw in text.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9])  - ?(.*)$", raw.rstrip("\r"))
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"TY": val, "_": []}
        elif cur is None:
            continue
        elif tag == "ER":
            items.append(_ris_item(cur, len(items)))
            cur = None
        else:
            cur["_"].append((tag, val))
    return {"items": items, "collections": []}


def _ris_item(r, n):
    d = {"item_type": RIS_TYPES.get(r["TY"], "journalArticle"), "authors": [], "editors": []}
    tags, notes, files = [], [], []
    sp = ep = ""
    for tag, val in r["_"]:
        if tag in ("AU", "A1"):
            d["authors"].append(_name(val))
        elif tag in ("ED", "A2", "A3") and d["item_type"] in ("book", "bookSection"):
            d["editors"].append(_name(val))
        elif tag in ("TI", "T1"):
            d["title"] = val
        elif tag in ("T2", "JF", "JO") and not d.get("journal"):
            d["journal"] = val
        elif tag in ("J2", "JA"):
            d["journal_abbr"] = val
        elif tag in ("PY", "Y1", "DA") and not d.get("year"):
            d["year"], d["date"] = parse_date(val)
        elif tag == "VL":
            d["volume"] = val
        elif tag == "IS":
            d["issue"] = val
        elif tag == "SP":
            sp = val
        elif tag == "EP":
            ep = val
        elif tag == "DO":
            d["doi"] = val
        elif tag == "AB" or tag == "N2":
            d["abstract"] = val
        elif tag == "SN":
            d["issn"] = val
        elif tag == "UR":
            if "10." in val and not d.get("doi") and "doi" in val.lower():
                d["doi"] = val
            d.setdefault("url", val)
        elif tag == "PB":
            d["publisher"] = val
        elif tag == "KW":
            tags.append(val)
        elif tag == "N1":
            notes.append(html_to_text(val))
        elif tag in ("L1", "L4"):
            files.append(re.sub(r"^file://", "", val))
        elif tag == "AN" and val.isdigit():
            d["pmid"] = val
        elif tag == "LA":
            d["language"] = val
    if sp:
        d["pages"] = f"{sp}-{ep}" if ep and ep != sp else sp
    return _rec(f"ris:{n}", d, tags, notes, files)


# ---------------- BibTeX ----------------

BIB_TYPES = {"article": "journalArticle", "book": "book", "incollection": "bookSection",
             "inbook": "bookSection", "phdthesis": "thesis", "mastersthesis": "thesis",
             "techreport": "report", "inproceedings": "conferencePaper", "misc": "document",
             "online": "webpage"}

LATEX = {r"\&": "&", r"\%": "%", r"\_": "_", "--": "\u2013", r"\'e": "é", r"\'a": "á", r'\"u': "ü",
         r'\"o': "ö", r'\"a': "ä", r"\`e": "è", r"\c{c}": "ç", r"\~n": "ñ"}


def _delatex(s):
    for a, b in LATEX.items():
        s = s.replace(a, b)
    s = re.sub(r"\\[a-zA-Z]+\{([^}]*)\}", r"\1", s)
    return re.sub(r"[{}]", "", s).strip()


def _bib_value(text, i):
    """Read a braced, quoted or bare value starting at i. Returns (value, new_i)."""
    while i < len(text) and text[i].isspace():
        i += 1
    if i >= len(text):
        return "", i
    if text[i] == "{":
        depth, j = 0, i
        while j < len(text):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    return text[i + 1:j], j + 1
            j += 1
        return text[i + 1:], len(text)
    if text[i] == '"':
        j = i + 1
        while j < len(text) and not (text[j] == '"' and text[j - 1] != "\\"):
            j += 1
        return text[i + 1:j], j + 1
    m = re.match(r"[^,}\s]+", text[i:])
    return (m.group(0) if m else ""), i + (m.end() if m else 0)


def parse_bibtex(text: str) -> dict:
    items = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]*)\s*,", text):
        etype = m.group(1).lower()
        if etype in ("comment", "string", "preamble"):
            continue
        i, fields = m.end(), {}
        while i < len(text):
            fm = re.compile(r"\s*([A-Za-z_\-]+)\s*=\s*").match(text, i)
            if not fm:
                break
            val, i = _bib_value(text, fm.end())
            fields[fm.group(1).lower()] = val
            sep = re.compile(r"\s*,?\s*").match(text, i)
            i = sep.end()
            if i < len(text) and text[i] == "}":
                break
        d = {"item_type": BIB_TYPES.get(etype, "journalArticle")}
        d["title"] = _delatex(fields.get("title", ""))
        d["authors"] = [_name(_delatex(a)) for a in re.split(r"\s+and\s+", fields.get("author", "")) if a.strip()]
        d["editors"] = [_name(_delatex(a)) for a in re.split(r"\s+and\s+", fields.get("editor", "")) if a.strip()]
        d["journal"] = _delatex(fields.get("journal", "") or fields.get("journaltitle", "") or fields.get("booktitle", ""))
        d["year"], d["date"] = parse_date(fields.get("date", "") or fields.get("year", ""))
        for k, src in (("volume", "volume"), ("issue", "number"), ("doi", "doi"), ("pmid", "pmid"),
                       ("issn", "issn"), ("url", "url"), ("publisher", "publisher")):
            if fields.get(src):
                d[k] = _delatex(fields[src])
        d["pages"] = _delatex(fields.get("pages", "")).replace("\u2013", "-")
        d["abstract"] = _delatex(fields.get("abstract", ""))
        if etype in ("phdthesis", "mastersthesis"):
            d["publisher"] = _delatex(fields.get("school", ""))
        tags = [t.strip() for t in re.split(r"[;,]", _delatex(fields.get("keywords", ""))) if t.strip()]
        files = []
        f = fields.get("file", "")
        for part in f.split(";"):
            bits = part.split(":")
            # Zotero/JabRef style  description:path:type  (Windows drive letters contain a colon)
            cand = [b for b in bits if b.lower().endswith(".pdf")]
            if cand:
                path = cand[0]
                idx = bits.index(cand[0])
                if idx > 0 and len(bits[idx - 1]) == 1:
                    path = bits[idx - 1] + ":" + path
                files.append(path.replace("\\\\", "\\"))
        items.append(_rec("bib:" + m.group(2), d, tags, [_delatex(fields.get("note", ""))], files))
    return {"items": items, "collections": []}


# ---------------- EndNote XML ----------------

def _all_text(el):
    return "".join(el.itertext()).strip() if el is not None else ""


EN_TYPES = {"Journal Article": "journalArticle", "Book": "book", "Book Section": "bookSection",
            "Thesis": "thesis", "Report": "report", "Conference Proceedings": "conferencePaper",
            "Web Page": "webpage", "Generic": "document", "Electronic Article": "journalArticle"}


def parse_endnote_xml(text: str) -> dict:
    root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    items = []
    for n, rec in enumerate(root.iter("record")):
        rt = rec.find("ref-type")
        d = {"item_type": EN_TYPES.get(rt.get("name", "") if rt is not None else "", "journalArticle")}
        d["authors"] = [_name(_all_text(a)) for a in rec.findall("contributors/authors/author")]
        d["editors"] = [_name(_all_text(a)) for a in rec.findall("contributors/secondary-authors/author")]
        d["title"] = _all_text(rec.find("titles/title"))
        d["journal"] = _all_text(rec.find("titles/secondary-title")) or _all_text(rec.find("periodical/full-title"))
        d["journal_abbr"] = _all_text(rec.find("periodical/abbr-1")) or _all_text(rec.find("titles/alt-title"))
        d["year"], d["date"] = parse_date(_all_text(rec.find("dates/year")) + " " + _all_text(rec.find("dates/pub-dates/date")))
        if d["year"] and not d["date"].startswith(d["year"]):
            d["date"] = d["year"]
        d["volume"] = _all_text(rec.find("volume"))
        d["issue"] = _all_text(rec.find("number"))
        d["pages"] = _all_text(rec.find("pages"))
        d["doi"] = _all_text(rec.find("electronic-resource-num"))
        d["abstract"] = _all_text(rec.find("abstract"))
        d["issn"] = _all_text(rec.find("isbn"))
        d["publisher"] = _all_text(rec.find("publisher"))
        d["url"] = _all_text(rec.find("urls/related-urls/url"))
        acc = _all_text(rec.find("accession-num"))
        if acc.isdigit():
            d["pmid"] = acc
        tags = [_all_text(k) for k in rec.findall("keywords/keyword")]
        files = [re.sub(r"^(file://|internal-pdf://)", "", _all_text(u)) for u in rec.findall("urls/pdf-urls/url")]
        items.append(_rec(f"en:{n}", d, tags, [_all_text(rec.find("notes"))], files))
    return {"items": items, "collections": []}


# ---------------- CSL-JSON ----------------

CSL_TYPES = {"article-journal": "journalArticle", "book": "book", "chapter": "bookSection",
             "thesis": "thesis", "report": "report", "paper-conference": "conferencePaper",
             "webpage": "webpage", "article": "preprint", "document": "document"}


def parse_csl_json(text: str) -> dict:
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("items", [data])
    items = []
    for n, r in enumerate(data):
        d = {"item_type": CSL_TYPES.get(r.get("type", ""), "journalArticle")}
        d["title"] = r.get("title", "")
        d["authors"] = [{k: a[k] for k in ("family", "given", "literal") if a.get(k)} for a in r.get("author", [])]
        d["editors"] = [{k: a[k] for k in ("family", "given", "literal") if a.get(k)} for a in r.get("editor", [])]
        d["journal"] = r.get("container-title", "")
        d["journal_abbr"] = r.get("container-title-short", "") or r.get("journalAbbreviation", "")
        parts = (r.get("issued") or {}).get("date-parts") or [[]]
        dp = [str(x) for x in (parts[0] or [])]
        d["year"], d["date"] = parse_date("-".join(dp)) if dp else ("", "")
        for k, src in (("volume", "volume"), ("issue", "issue"), ("pages", "page"), ("doi", "DOI"),
                       ("pmid", "PMID"), ("pmcid", "PMCID"), ("abstract", "abstract"), ("url", "URL"),
                       ("issn", "ISSN"), ("publisher", "publisher")):
            if r.get(src):
                d[k] = str(r[src])
        items.append(_rec(f"csl:{r.get('id', n)}", d))
    return {"items": items, "collections": []}


def detect_and_parse(filename: str, raw: bytes) -> dict:
    from .zotero_rdf import parse as parse_rdf
    name = filename.lower()
    text = raw.decode("utf-8-sig", errors="replace")
    if name.endswith(".rdf"):
        import tempfile, os
        with tempfile.NamedTemporaryFile(delete=False, suffix=".rdf") as f:
            f.write(raw)
        try:
            return parse_rdf(f.name)
        finally:
            os.unlink(f.name)
    if name.endswith((".ris", ".enw")) or text.lstrip().startswith("TY  -"):
        return parse_ris(text)
    if name.endswith(".bib") or text.lstrip().startswith("@"):
        return parse_bibtex(text)
    if name.endswith(".json"):
        return parse_csl_json(text)
    if name.endswith(".xml") or "<records>" in text[:2000]:
        return parse_endnote_xml(text)
    raise ValueError("Unrecognised file type. Use Zotero RDF, RIS, BibTeX, EndNote XML or CSL-JSON.")
