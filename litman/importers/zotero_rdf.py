"""Zotero RDF export reader (File > Export Library > Zotero RDF)."""
import html
import re
import xml.etree.ElementTree as ET

from ..db import clean_doi

NS = {
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "z": "http://www.zotero.org/namespaces/export#",
    "dcterms": "http://purl.org/dc/terms/",
    "bib": "http://purl.org/net/biblio#",
    "foaf": "http://xmlns.com/foaf/0.1/",
    "link": "http://purl.org/rss/1.0/modules/link/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "prism": "http://prismstandard.org/namespaces/1.2/basic/",
}
R = "{%s}" % NS["rdf"]
ABOUT = R + "about"
RES = R + "resource"

CONTAINER_TAGS = {f"{{{NS['bib']}}}Journal", f"{{{NS['bib']}}}Book", f"{{{NS['bib']}}}Periodical",
                  f"{{{NS['bib']}}}Series", f"{{{NS['bib']}}}Website"}
SKIP_TAGS = {f"{{{NS['z']}}}Attachment", f"{{{NS['bib']}}}Memo", f"{{{NS['z']}}}Collection",
             f"{{{NS['foaf']}}}Organization", f"{{{NS['foaf']}}}Person"} | CONTAINER_TAGS


def _t(el, path):
    x = el.find(path, NS)
    return (x.text or "").strip() if x is not None and x.text else ""


def _people(el, role):
    out = []
    for p in el.findall(f"bib:{role}/rdf:Seq/rdf:li/foaf:Person", NS):
        fam, giv = _t(p, "foaf:surname"), _t(p, "foaf:givenName")
        if fam and not giv:
            out.append({"literal": fam})      # single-field name, e.g. an organisation
        elif fam or giv:
            out.append({"family": fam, "given": giv})
    return out


def parse_date(s: str):
    s = (s or "").strip()
    y = re.search(r"(1[6-9]\d\d|20\d\d)", s)
    if not y:
        return "", ""
    year = y.group(1)
    m = d = None
    iso = re.match(r"(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?", s)
    us = re.match(r"(\d{1,2})/(\d{4})$", s)
    usd = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})$", s)
    if iso:
        m, d = iso.group(2), iso.group(3)
    elif us:
        m = us.group(1)
    elif usd:
        m, d = usd.group(1), usd.group(2)
    date = year
    if m and 1 <= int(m) <= 12:
        date += f"-{int(m):02d}"
        if d and 1 <= int(d) <= 31:
            date += f"-{int(d):02d}"
    return year, date


def html_to_text(s: str) -> str:
    s = re.sub(r"<\s*br\s*/?>", "\n", s or "", flags=re.I)
    s = re.sub(r"</\s*(p|div|li|h\d)\s*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


def parse(path: str) -> dict:
    root = ET.parse(path).getroot()
    children = list(root)

    attachments, memos, collections = {}, {}, []
    for el in children:
        about = el.get(ABOUT, "")
        if el.tag == f"{{{NS['z']}}}Attachment":
            p = el.find("z:path", NS)
            fpath = p.get(RES) if p is not None else ""
            if not fpath:
                fpath = _t(el, "z:path")
            if fpath and not fpath.lower().startswith(("http://", "https://")):
                attachments[about] = fpath
        elif el.tag == f"{{{NS['bib']}}}Memo":
            memos[about] = html_to_text(_t(el, "rdf:value"))
        elif el.tag == f"{{{NS['z']}}}Collection":
            collections.append({
                "key": about,
                "name": _t(el, "dc:title"),
                "members": [h.get(RES) for h in el.findall("dcterms:hasPart", NS)],
            })

    # Containers (journals) follow their article; pair them in order by rdf:about.
    pending = {}
    items = []
    for el in children:
        if el.tag in SKIP_TAGS and el.tag not in CONTAINER_TAGS:
            continue
        about = el.get(ABOUT, "")
        if el.tag in CONTAINER_TAGS:
            queue = pending.get(about)
            if queue:
                _apply_container(queue.pop(0), el)
            continue
        itype = _t(el, "z:itemType")
        if not itype or itype in ("attachment", "note"):
            continue
        rec = _item(el, about, itype, attachments, memos)
        part = el.find("dcterms:isPartOf", NS)
        if part is not None and part.get(RES):
            pending.setdefault(part.get(RES), []).append(rec)
        elif part is not None and len(part):
            _apply_container(rec, part[0])
        items.append(rec)

    # collection hierarchy: a collection member that is another collection
    coll_keys = {c["key"] for c in collections}
    out_colls = []
    for c in collections:
        out_colls.append({
            "key": c["key"], "name": c["name"], "parent": None,
            "items": [m for m in c["members"] if m not in coll_keys],
        })
    for c in collections:
        for m in c["members"]:
            if m in coll_keys:
                for oc in out_colls:
                    if oc["key"] == m:
                        oc["parent"] = c["key"]
    return {"items": items, "collections": out_colls}


def _apply_container(rec, el):
    d = rec["data"]
    if not d.get("journal"):
        d["journal"] = _t(el, "dc:title")
    abbr = _t(el, "dcterms:alternative")
    if abbr and not d.get("journal_abbr"):
        d["journal_abbr"] = abbr
    for k, tag in (("volume", "prism:volume"), ("issue", "prism:number")):
        v = _t(el, tag)
        if v and not d.get(k):
            d[k] = v
    for ident in el.findall("dc:identifier", NS):
        txt = (ident.text or "").strip()
        if txt.upper().startswith("DOI") and not d.get("doi"):
            d["doi"] = clean_doi(txt)
        elif txt.upper().startswith("ISSN") and not d.get("issn"):
            d["issn"] = txt[4:].strip()


def _item(el, about, itype, attachments, memos):
    year, date = parse_date(_t(el, "dc:date"))
    d = {
        "item_type": itype,
        "title": _t(el, "dc:title"),
        "short_title": _t(el, "z:shortTitle"),
        "authors": _people(el, "authors"),
        "editors": _people(el, "editors"),
        "year": year,
        "date": date,
        "pages": _t(el, "bib:pages"),
        "abstract": _t(el, "dcterms:abstract"),
        "language": _t(el, "z:language"),
        "pmid": _t(el, "z:PMID"),
        "volume": _t(el, "prism:volume"),
        "issue": _t(el, "prism:number"),
        "extra": _t(el, "dc:description"),
    }
    pub = el.find("dc:publisher/foaf:Organization/foaf:name", NS)
    if pub is not None and pub.text:
        d["publisher"] = pub.text.strip()
    url = _t(el, "dc:identifier/dcterms:URI/rdf:value")
    if url:
        d["url"] = url
    for ident in el.findall("dc:identifier", NS):
        txt = (ident.text or "").strip()
        if txt.upper().startswith("DOI"):
            d["doi"] = clean_doi(txt)
    if not d.get("doi") and url and "10." in url:
        d["doi"] = clean_doi(url.replace("%2F", "/"))
    if itype == "thesis" and not d.get("publisher"):
        uni = _t(el, "dc:publisher/foaf:Organization/foaf:name")
        if uni:
            d["publisher"] = uni
    if itype == "document" and _t(el, "z:type"):
        d["extra"] = (d["extra"] + "\n" if d["extra"] else "") + "Document number: " + _t(el, "z:type")
    tags = []
    for s in el.findall("dc:subject", NS):
        auto = s.find("z:AutomaticTag/rdf:value", NS)
        if auto is not None and auto.text:
            tags.append((auto.text.strip(), 1))
        elif s.text and s.text.strip():
            tags.append((s.text.strip(), 0))
    files = [attachments[l.get(RES)] for l in el.findall("link:link", NS) if l.get(RES) in attachments]
    notes = [memos[n.get(RES)] for n in el.findall("dcterms:isReferencedBy", NS) if memos.get(n.get(RES))]
    return {"key": about, "data": {k: v for k, v in d.items() if v}, "tags": tags, "notes": notes, "files": files}
