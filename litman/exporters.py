"""Export to RIS, BibTeX, CSL-JSON and EndNote XML."""
import json
import re
import unicodedata
from xml.sax.saxutils import escape

TO_RIS = {"journalArticle": "JOUR", "book": "BOOK", "bookSection": "CHAP", "thesis": "THES",
          "report": "RPRT", "conferencePaper": "CPAPER", "webpage": "ELEC", "document": "GEN",
          "preprint": "JOUR", "manuscript": "MANSCPT"}
TO_BIB = {"journalArticle": "article", "book": "book", "bookSection": "incollection", "thesis": "phdthesis",
          "report": "techreport", "conferencePaper": "inproceedings", "preprint": "article"}
TO_CSL = {"journalArticle": "article-journal", "book": "book", "bookSection": "chapter", "thesis": "thesis",
          "report": "report", "conferencePaper": "paper-conference", "webpage": "webpage",
          "preprint": "article", "document": "document", "manuscript": "manuscript"}
TO_EN = {"journalArticle": ("Journal Article", 17), "book": ("Book", 6), "bookSection": ("Book Section", 5),
         "thesis": ("Thesis", 32), "report": ("Report", 27), "conferencePaper": ("Conference Proceedings", 10),
         "webpage": ("Web Page", 12), "preprint": ("Journal Article", 17), "document": ("Generic", 13)}


def _person(a, style="last_first"):
    if a.get("literal"):
        return a["literal"]
    return f"{a.get('family', '')}, {a.get('given', '')}".strip(", ")


def _pages(p):
    p = (p or "").replace("–", "-")
    if "-" in p:
        a, b = p.split("-", 1)
        return a.strip(), b.strip()
    return p.strip(), ""


def to_ris(items) -> str:
    out = []
    for it in items:
        L = [f"TY  - {TO_RIS.get(it['item_type'], 'JOUR')}"]
        L += [f"AU  - {_person(a)}" for a in it["authors"]]
        L += [f"ED  - {_person(a)}" for a in it.get("editors", [])]
        for tag, key in (("TI", "title"), ("T2", "journal"), ("J2", "journal_abbr"), ("PY", "year"),
                         ("DA", "date"), ("VL", "volume"), ("IS", "issue"), ("DO", "doi"), ("SN", "issn"),
                         ("PB", "publisher"), ("UR", "url"), ("AB", "abstract"), ("LA", "language")):
            if it.get(key):
                val = it[key].replace("-", "/") if key == "date" else it[key]
                L.append(f"{tag}  - {' '.join(str(val).split())}")
        sp, ep = _pages(it.get("pages"))
        if sp:
            L.append(f"SP  - {sp}")
        if ep:
            L.append(f"EP  - {ep}")
        if it.get("pmid"):
            L.append(f"AN  - {it['pmid']}")
        L += [f"KW  - {t['tag']}" for t in it.get("tags", []) if not t.get("auto")]
        L += [f"N1  - {' '.join(n['text'].split())}" for n in it.get("notes", [])]
        L += [f"L1  - file:///{a['path'].replace(chr(92), '/')}" for a in it.get("attachments", []) if not a.get("missing")]
        L.append("ER  - ")
        out.append("\n".join(L))
    return "\n\n".join(out) + "\n"


def _ascii(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def cite_key(it, used):
    a = (it["authors"] or [{}])[0]
    fam = _ascii(a.get("family") or a.get("literal") or "anon")
    fam = re.sub(r"[^A-Za-z]", "", fam).lower() or "anon"
    words = [w for w in re.findall(r"[A-Za-z]+", _ascii(it.get("title", ""))) if len(w) > 3]
    key = f"{fam}{it.get('year', '')}{words[0].lower() if words else ''}"
    base, n = key, 1
    while key in used:
        key = base + "abcdefghijklmnopqrstuvwxyz"[n % 26]
        n += 1
    used.add(key)
    return key


def _bibesc(s):
    return (s or "").replace("&", r"\&").replace("%", r"\%").replace("_", r"\_")


def to_bibtex(items) -> str:
    used, out = set(), []
    for it in items:
        f = []
        if it["authors"]:
            f.append(("author", " and ".join(("{" + a["literal"] + "}") if a.get("literal") else _person(a)
                                             for a in it["authors"])))
        f.append(("title", "{" + _bibesc(it.get("title")) + "}"))
        key = "journal" if it["item_type"] in ("journalArticle", "preprint") else (
            "booktitle" if it["item_type"] in ("bookSection", "conferencePaper") else "howpublished")
        if it.get("journal"):
            f.append((key, _bibesc(it["journal"])))
        for k, src in (("year", "year"), ("volume", "volume"), ("number", "issue"), ("doi", "doi"),
                       ("pmid", "pmid"), ("issn", "issn"), ("publisher", "publisher"), ("url", "url"),
                       ("abstract", "abstract")):
            if it.get(src):
                f.append((k, _bibesc(it[src]) if k not in ("doi", "url") else it[src]))
        if it.get("pages"):
            f.append(("pages", it["pages"].replace("-", "--")))
        kws = [t["tag"] for t in it.get("tags", []) if not t.get("auto")]
        if kws:
            f.append(("keywords", _bibesc(", ".join(kws))))
        body = ",\n".join(f"  {k} = {{{v}}}" for k, v in f)
        out.append(f"@{TO_BIB.get(it['item_type'], 'misc')}{{{cite_key(it, used)},\n{body}\n}}")
    return "\n\n".join(out) + "\n"


def csl_item(it) -> dict:
    d = {"id": f"item{it['id']}", "type": TO_CSL.get(it["item_type"], "article-journal"), "title": it.get("title", "")}
    if it["authors"]:
        d["author"] = [{k: a[k] for k in ("family", "given", "literal") if a.get(k)} for a in it["authors"]]
    if it.get("editors"):
        d["editor"] = [{k: a[k] for k in ("family", "given", "literal") if a.get(k)} for a in it["editors"]]
    date = it.get("date") or it.get("year")
    if date:
        d["issued"] = {"date-parts": [[int(x) for x in date.split("-") if x.isdigit()]]}
    for k, src in (("container-title", "journal"), ("container-title-short", "journal_abbr"),
                   ("volume", "volume"), ("issue", "issue"), ("page", "pages"), ("DOI", "doi"),
                   ("PMID", "pmid"), ("PMCID", "pmcid"), ("ISSN", "issn"), ("publisher", "publisher"),
                   ("URL", "url"), ("abstract", "abstract"), ("language", "language")):
        if it.get(src):
            d[k] = it[src]
    return d


def to_csl_json(items) -> str:
    return json.dumps([csl_item(it) for it in items], ensure_ascii=False, indent=2)


def to_endnote_xml(items) -> str:
    recs = []
    for n, it in enumerate(items, 1):
        name, num = TO_EN.get(it["item_type"], ("Journal Article", 17))
        e = lambda s: escape(str(s or ""))
        parts = [f"<record><rec-number>{n}</rec-number>",
                 f'<ref-type name="{name}">{num}</ref-type>',
                 "<contributors><authors>" + "".join(f"<author>{e(_person(a))}</author>" for a in it["authors"])
                 + "</authors></contributors>",
                 f"<titles><title>{e(it.get('title'))}</title><secondary-title>{e(it.get('journal'))}</secondary-title>"
                 + (f"<alt-title>{e(it.get('journal_abbr'))}</alt-title>" if it.get("journal_abbr") else "") + "</titles>",
                 f"<periodical><full-title>{e(it.get('journal'))}</full-title>"
                 + (f"<abbr-1>{e(it.get('journal_abbr'))}</abbr-1>" if it.get("journal_abbr") else "") + "</periodical>"]
        for tag, key in (("pages", "pages"), ("volume", "volume"), ("number", "issue"),
                         ("electronic-resource-num", "doi"), ("abstract", "abstract"), ("isbn", "issn"),
                         ("publisher", "publisher"), ("accession-num", "pmid"), ("language", "language")):
            if it.get(key):
                parts.append(f"<{tag}>{e(it[key])}</{tag}>")
        kws = [t["tag"] for t in it.get("tags", []) if not t.get("auto")]
        if kws:
            parts.append("<keywords>" + "".join(f"<keyword>{e(k)}</keyword>" for k in kws) + "</keywords>")
        if it.get("year"):
            parts.append(f"<dates><year>{e(it['year'])}</year></dates>")
        urls = []
        if it.get("url"):
            urls.append(f"<related-urls><url>{e(it['url'])}</url></related-urls>")
        pdfs = [a["path"] for a in it.get("attachments", []) if not a.get("missing")]
        if pdfs:
            urls.append("<pdf-urls>" + "".join(f"<url>file:///{e(p.replace(chr(92), '/'))}</url>" for p in pdfs) + "</pdf-urls>")
        if urls:
            parts.append("<urls>" + "".join(urls) + "</urls>")
        if it.get("notes"):
            parts.append(f"<notes>{e(chr(10).join(x['text'] for x in it['notes']))}</notes>")
        parts.append("</record>")
        recs.append("".join(parts))
    return '<?xml version="1.0" encoding="UTF-8"?>\n<xml><records>' + "".join(recs) + "</records></xml>\n"


FORMATS = {
    "ris": (to_ris, "application/x-research-info-systems", "ris"),
    "bibtex": (to_bibtex, "application/x-bibtex", "bib"),
    "csljson": (to_csl_json, "application/json", "json"),
    "endnote": (to_endnote_xml, "application/xml", "xml"),
}
