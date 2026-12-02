"""Online metadata: Crossref, OpenAlex, PubMed (NCBI E-utilities)."""
import difflib
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import db
from .db import clean_doi, norm_title


class NetworkError(Exception):
    pass


_rate_lock = threading.Lock()
_last_call = {}
MIN_GAP = {"api.crossref.org": 0.12, "api.openalex.org": 0.12, "eutils.ncbi.nlm.nih.gov": 0.35,
           "www.ncbi.nlm.nih.gov": 0.35, "pmc.ncbi.nlm.nih.gov": 0.35}


def _get(url, accept="application/json", retries=3):
    host = urllib.parse.urlparse(url).netloc
    email = db.get_setting("contact_email") or ""
    ua = "LitManager/1.0 (personal reference manager" + (f"; mailto:{email}" if email else "") + ")"
    for attempt in range(retries):
        with _rate_lock:
            gap = MIN_GAP.get(host, 0.2) - (time.time() - _last_call.get(host, 0))
            if gap > 0:
                time.sleep(gap)
            _last_call[host] = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": accept})
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise NetworkError(f"{host}: HTTP {e.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise NetworkError(f"{host}: {e}")
    return None


def _json(url):
    raw = _get(url)
    return json.loads(raw) if raw else None


def _email_param():
    e = db.get_setting("contact_email") or ""
    return f"&mailto={urllib.parse.quote(e)}" if e else ""


# ---------------- Crossref ----------------

CR_TYPES = {"journal-article": "journalArticle", "posted-content": "preprint", "book-chapter": "bookSection",
            "book": "book", "monograph": "book", "proceedings-article": "conferencePaper",
            "report": "report", "dissertation": "thesis"}


def _jats_to_text(s):
    s = re.sub(r"<jats:title>.*?</jats:title>", "", s or "", flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return " ".join(html.unescape(s).split())


def _date_parts(msg):
    for k in ("published-print", "published-online", "issued", "published", "created"):
        dp = (msg.get(k) or {}).get("date-parts")
        if dp and dp[0] and dp[0][0]:
            p = dp[0]
            y = str(p[0])
            date = y + (f"-{p[1]:02d}" if len(p) > 1 else "") + (f"-{p[2]:02d}" if len(p) > 2 else "")
            return y, date
    return "", ""


def crossref_normalize(m: dict) -> dict:
    year, date = _date_parts(m)
    authors = []
    for a in m.get("author", []) or []:
        if a.get("family"):
            authors.append({"family": a["family"], "given": a.get("given", "")})
        elif a.get("name"):
            authors.append({"literal": a["name"]})
    d = {
        "item_type": CR_TYPES.get(m.get("type", ""), "journalArticle"),
        "title": _jats_to_text((m.get("title") or [""])[0]),
        "authors": authors,
        "year": year, "date": date,
        "journal": html.unescape((m.get("container-title") or [""])[0]),
        "journal_abbr": html.unescape((m.get("short-container-title") or [""])[0]),
        "volume": m.get("volume", ""), "issue": m.get("issue", ""),
        "pages": (m.get("page") or "").replace("–", "-"),
        "doi": m.get("DOI", ""),
        "issn": (m.get("ISSN") or [""])[0],
        "publisher": m.get("publisher", ""),
        "abstract": _jats_to_text(m.get("abstract", "")),
        "url": m.get("URL", ""),
        "language": m.get("language", ""),
    }
    if d["item_type"] == "preprint" and not d["journal"]:
        inst = (m.get("institution") or [{}])[0].get("name", "")
        d["journal"] = inst or m.get("publisher", "")
    return {k: v for k, v in d.items() if v}


def crossref_by_doi(doi):
    j = _json("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/()") + "?" + _email_param().lstrip("&"))
    return crossref_normalize(j["message"]) if j and "message" in j else None


def crossref_search(title, author="", rows=5):
    qs = "query.bibliographic=" + urllib.parse.quote(title[:300])
    if author:
        qs += "&query.author=" + urllib.parse.quote(author)
    j = _json(f"https://api.crossref.org/works?{qs}&rows={rows}{_email_param()}")
    if not j:
        return []
    return [crossref_normalize(m) for m in j.get("message", {}).get("items", [])]


# ---------------- OpenAlex ----------------

def _inverted_to_text(inv):
    if not inv:
        return ""
    pos = []
    for word, idxs in inv.items():
        for i in idxs:
            pos.append((i, word))
    return " ".join(w for _, w in sorted(pos))


def openalex_by_doi(doi):
    j = _json("https://api.openalex.org/works/https://doi.org/" + urllib.parse.quote(doi, safe="/()") + "?" + _email_param().lstrip("&"))
    if not j:
        return None
    ids = j.get("ids", {}) or {}
    d = {
        "openalex_id": (j.get("id") or "").rsplit("/", 1)[-1],
        "abstract": _inverted_to_text(j.get("abstract_inverted_index")),
        "pmid": (ids.get("pmid") or "").rsplit("/", 1)[-1],
        "pmcid": (ids.get("pmcid") or "").rsplit("/", 1)[-1],
    }
    return {k: v for k, v in d.items() if v}


OA_SELECT = "id,doi,title,publication_year,authorships,referenced_works,cited_by_count,primary_location,ids"


def _short_id(url):
    return (url or "").rsplit("/", 1)[-1]


def openalex_work(doi="", oa_id=""):
    """Full OpenAlex record for one work: authorships and references."""
    if oa_id:
        url = f"https://api.openalex.org/works/{oa_id}?select={OA_SELECT}{_email_param()}"
    elif doi:
        url = ("https://api.openalex.org/works/https://doi.org/" + urllib.parse.quote(doi, safe="/()")
               + f"?select={OA_SELECT}{_email_param()}")
    else:
        return None
    j = _json(url)
    return parse_oa_work(j) if j else None


def parse_oa_work(j):
    auths = []
    for i, a in enumerate(j.get("authorships") or []):
        au = a.get("author") or {}
        auths.append({
            "pos": i,
            "oa_author": _short_id(au.get("id")),
            "name": au.get("display_name") or a.get("raw_author_name") or "",
            "role": a.get("author_position") or ("first" if i == 0 else "middle"),
            "corresponding": 1 if a.get("is_corresponding") else 0,
            "institutions": [inst.get("display_name") for inst in a.get("institutions") or [] if inst.get("display_name")],
        })
    src = ((j.get("primary_location") or {}).get("source") or {})
    ids = j.get("ids") or {}
    return {
        "oa_id": _short_id(j.get("id")),
        "doi": (j.get("doi") or "").replace("https://doi.org/", ""),
        "title": j.get("title") or "",
        "year": str(j.get("publication_year") or ""),
        "journal": src.get("display_name") or "",
        "authorships": auths,
        "refs": [_short_id(r) for r in j.get("referenced_works") or []],
        "cited_by_count": j.get("cited_by_count"),
        "abstract": _inverted_to_text(j.get("abstract_inverted_index")),
        "pmid": _short_id(ids.get("pmid") or ""),
        "pmcid": _short_id(ids.get("pmcid") or ""),
        "review": (j.get("type") or "") == "review",
        "is_oa": bool((j.get("open_access") or {}).get("is_oa")),
        "oa_pdf": ((j.get("best_oa_location") or {}).get("pdf_url") or ""),
        "oa_landing": ((j.get("best_oa_location") or {}).get("landing_page_url") or (j.get("open_access") or {}).get("oa_url") or ""),
    }


def openalex_batch(oa_ids):
    """Light records for many works (50 per request)."""
    out = []
    ids = list(dict.fromkeys(oa_ids))
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        url = ("https://api.openalex.org/works?per_page=50&select=id,doi,title,publication_year,authorships,"
               "primary_location,open_access,best_oa_location,ids"
               "&filter=openalex_id:" + "|".join(chunk) + _email_param())
        j = _json(url)
        for w in (j or {}).get("results", []):
            out.append(parse_oa_work(w))
    return out


def pubmed_search(term, retmax=10, sort="relevance"):
    """PubMed search: [{pmid, doi, title, year, journal, authors}] in PubMed's relevance order."""
    j = _json(f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&retmode=json&sort={sort}"
              f"&retmax={int(retmax)}&term=" + urllib.parse.quote(term))
    ids = (j or {}).get("esearchresult", {}).get("idlist", [])
    if not ids:
        return []
    s = _json("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&retmode=json&id=" + ",".join(ids))
    res = (s or {}).get("result", {})
    out = []
    for pmid in ids:
        r = res.get(pmid) or {}
        doi = ""
        pmcid = ""
        for a in r.get("articleids", []):
            if a.get("idtype") == "doi":
                doi = a.get("value", "")
            if a.get("idtype") == "pmc":
                pmcid = a.get("value", "")
        names = [a.get("name", "") for a in r.get("authors", []) if a.get("authtype", "Author") == "Author"]
        first = names[0].split(" ")[0] if names else ""
        authors = first + (" et al." if len(names) > 2 else (" and " + names[1].split(" ")[0] if len(names) == 2 else ""))
        types = [t.lower() for t in r.get("pubtype", [])]
        out.append({"pmid": pmid, "doi": doi, "pmcid": pmcid, "title": html.unescape(r.get("title", "")).rstrip("."),
                    "year": (r.get("pubdate") or "")[:4], "journal": r.get("source", ""), "authors": authors,
                    "review": any("review" in t for t in types)})
    return out


def openalex_search(query, per_page=10, latest=False, exclude_reviews=False):
    import datetime
    filters = ["type:article"] if exclude_reviews else ["type:article|review"]
    if latest:
        filters.append("from_publication_date:%d-01-01" % (datetime.date.today().year - 5))
    url = ("https://api.openalex.org/works?per_page=" + str(int(per_page)) + "&search=" + urllib.parse.quote(query)
           + "&filter=" + ",".join(filters)
           + ("&sort=publication_date:desc" if latest else "")
           + "&select=id,doi,title,publication_year,authorships,primary_location,type,"
           "open_access,best_oa_location,ids" + _email_param())
    j = _json(url)
    return [parse_oa_work(w) for w in (j or {}).get("results", [])]


def crossref_references(doi):
    """The reference list a publisher deposited with Crossref (often with DOIs)."""
    j = _json("https://api.crossref.org/works/" + urllib.parse.quote(doi, safe="/()") + "?" + _email_param().lstrip("&"))
    refs = []
    for r in ((j or {}).get("message", {}) or {}).get("reference", []) or []:
        refs.append({
            "doi": r.get("DOI", ""),
            "title": r.get("article-title") or r.get("volume-title") or "",
            "year": str(r.get("year") or ""),
            "authors": (r.get("author") or "") + (" et al." if r.get("author") else ""),
            "journal": r.get("journal-title") or r.get("series-title") or "",
            "unstructured": r.get("unstructured", ""),
        })
    return refs


def crossref_by_pii(pii):
    j = _json("https://api.crossref.org/works?rows=2&filter=alternative-id:" + urllib.parse.quote(pii) + _email_param())
    items = (j or {}).get("message", {}).get("items", [])
    return crossref_normalize(items[0]) if len(items) == 1 else None


# ---------------- PubMed ----------------

def pubmed_ids_for_doi(doi):
    try:
        j = _json("https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/?format=json&tool=litmanager&ids="
                  + urllib.parse.quote(doi) + _email_param().replace("mailto", "email"))
    except NetworkError:
        j = None
    out = {}
    if j:
        for rec in j.get("records", []):
            if rec.get("pmid"):
                out["pmid"] = str(rec["pmid"])
            if rec.get("pmcid"):
                out["pmcid"] = rec["pmcid"]
    if not out.get("pmid"):
        j = _json("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&retmode=json&term="
                  + urllib.parse.quote(f'"{doi}"[doi]'))
        ids = (j or {}).get("esearchresult", {}).get("idlist", [])
        if len(ids) == 1:
            out["pmid"] = ids[0]
    return out


def pubmed_fetch(pmid):
    raw = _get(f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&retmode=xml&id={pmid}",
               accept="application/xml")
    if not raw:
        return None
    root = ET.fromstring(raw)
    art = root.find(".//PubmedArticle/MedlineCitation/Article")
    if art is None:
        return None
    parts = []
    for ab in art.findall("Abstract/AbstractText"):
        label = ab.get("Label")
        txt = "".join(ab.itertext()).strip()
        parts.append(f"{label}: {txt}" if label and label.upper() not in ("UNLABELLED",) else txt)
    d = {
        "abstract": "\n".join(p for p in parts if p),
        "journal_abbr": (art.findtext("Journal/ISOAbbreviation") or "").strip(),
        "title": "".join(art.find("ArticleTitle").itertext()).strip() if art.find("ArticleTitle") is not None else "",
    }
    mesh = [m.findtext("DescriptorName") for m in root.findall(".//MeshHeadingList/MeshHeading")]
    d["mesh"] = [m for m in mesh if m]
    for aid in root.findall(".//PubmedData/ArticleIdList/ArticleId"):
        if aid.get("IdType") == "doi" and aid.text:
            d["doi"] = aid.text.strip()
        if aid.get("IdType") == "pmc" and aid.text:
            d["pmcid"] = aid.text.strip()
    return d


# ---------------- matching ----------------

def title_similarity(a, b):
    a, b = norm_title(a), norm_title(b)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def best_title_match(title, year="", author=""):
    """Search Crossref by title; return a record only when the match is clear."""
    cands = crossref_search(title, author)
    best, score = None, 0.0
    for c in cands:
        s = title_similarity(title, c.get("title", ""))
        if year and c.get("year") and abs(int(c["year"]) - int(year)) > 1:
            s -= 0.2
        if s > score:
            best, score = c, s
    return (best, score) if best and score >= 0.9 else (None, score)


def match_title_prefix(prefix, year, first_author):
    """For files named 'Year - Author - Title (truncated)'."""
    np_ = norm_title(prefix)
    if len(np_) < 20:
        return None
    for c in crossref_search(prefix, first_author):
        ct = norm_title(c.get("title", ""))
        fam = norm_title(((c.get("authors") or [{}])[0]).get("family", ""))
        if (ct.startswith(np_[: max(20, len(np_) - 3)]) or title_similarity(np_, ct[: len(np_)]) > 0.93) \
                and (not year or c.get("year") == year) and (not first_author or fam == norm_title(first_author)):
            return c
    return None


def complete(item: dict) -> tuple[dict, int, str]:
    """Look an item up online and return (fields to fill, verified flag, note).

    Only empty fields are filled; existing values are kept."""
    found = {}
    doi = clean_doi(item.get("doi", ""))
    note = ""
    if not doi and item.get("title") and len(norm_title(item["title"])) > 15:
        first = (item.get("authors") or [{}])[0]
        rec, score = best_title_match(item["title"], item.get("year", ""), first.get("family", ""))
        if rec:
            doi = rec.get("doi", "")
            found.update(rec)
            note = f"matched by title ({score:.2f})"
    if doi and not found:
        rec = crossref_by_doi(doi)
        if rec:
            found.update(rec)
    if doi:
        oa = openalex_work(doi=doi)
        if oa:
            found["_oa"] = oa
            for k in ("pmid", "pmcid"):
                if oa.get(k):
                    found.setdefault(k, oa[k])
            if oa.get("oa_id"):
                found.setdefault("openalex_id", oa["oa_id"])
            if oa.get("abstract") and not found.get("abstract"):
                found["abstract"] = oa["abstract"]
        if not (found.get("pmid") or item.get("pmid")):
            found.update({k: v for k, v in pubmed_ids_for_doi(doi).items() if v})
    pmid = item.get("pmid") or found.get("pmid")
    if pmid:
        pm = pubmed_fetch(pmid)
        if pm:
            if pm.get("abstract"):
                found["abstract"] = pm["abstract"]  # PubMed abstracts are the cleanest
            if pm.get("journal_abbr"):
                found["journal_abbr"] = pm["journal_abbr"]
            if pm.get("pmcid"):
                found.setdefault("pmcid", pm["pmcid"])
            found["_mesh"] = pm.get("mesh", [])
    if not found:
        return {}, -1, "not found online"
    fill = {}
    for k, v in found.items():
        if k.startswith("_"):
            continue
        cur = item.get(k)
        if k == "journal_abbr" and v and (not cur or cur == item.get("journal")):
            fill[k] = v
        elif k == "abstract" and v and (not cur or len(cur) < 0.6 * len(v)):
            fill[k] = v
        elif not cur and v:
            fill[k] = v
    if "_mesh" in found:
        fill["_mesh"] = found["_mesh"]
    if "_oa" in found:
        fill["_oa"] = found["_oa"]
    return fill, 1, note or "checked"
