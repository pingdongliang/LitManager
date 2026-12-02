"""Labs (research groups) derived from authorship, and citation links within a set of papers."""
import json
import re
import time
import unicodedata
from collections import Counter, defaultdict

from . import db, metadata


# ---------------------------------------------------------------- storing OpenAlex data

def store_oa(item_id: int, oa: dict, c):
    c.execute("DELETE FROM authorships WHERE item_id=?", (item_id,))
    for a in oa.get("authorships", []):
        c.execute("INSERT OR REPLACE INTO authorships(item_id, pos, oa_author, name, role, corresponding, institutions) "
                  "VALUES (?,?,?,?,?,?,?)", (item_id, a["pos"], a["oa_author"], a["name"], a["role"],
                                            a["corresponding"], json.dumps(a["institutions"], ensure_ascii=False)))
    c.execute("DELETE FROM refs WHERE item_id=?", (item_id,))
    for r in oa.get("refs", []):
        c.execute("INSERT OR IGNORE INTO refs(item_id, ref_oa) VALUES (?,?)", (item_id, r))
    c.execute("UPDATE items SET oa_done=1, cited_by_count=?, openalex_id=CASE WHEN openalex_id='' OR openalex_id IS NULL "
              "THEN ? ELSE openalex_id END WHERE id=?", (oa.get("cited_by_count"), oa.get("oa_id", ""), item_id))


# ---------------------------------------------------------------- names

def _ascii(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def name_key(family, given):
    fam = re.sub(r"[^a-z]", "", _ascii(family))
    ini = re.sub(r"[^a-z]", "", _ascii(given))[:1]
    return f"n:{fam}|{ini}" if fam else ""


def split_display(name):
    parts = (name or "").split()
    if not parts:
        return "", ""
    return parts[-1], " ".join(parts[:-1])


# ---------------------------------------------------------------- deriving labs

def _pi_records():
    """Yield (item_id, year, pi_key, family, given, institutions) for each PI on each paper."""
    items = {r["id"]: r for r in db.q("SELECT id, year, authors FROM items")}
    by_item = defaultdict(list)
    for a in db.q("SELECT * FROM authorships ORDER BY item_id, pos"):
        by_item[a["item_id"]].append(a)
    out = []
    for iid, it in items.items():
        cref = json.loads(it["authors"] or "[]")
        auths = by_item.get(iid)
        if auths:
            n = len(auths)
            for a in auths:
                is_pi = a["role"] == "last" or n == 1 or (a["corresponding"] and a["role"] != "first")
                if not is_pi or not a["oa_author"]:
                    continue
                fam, giv = split_display(a["name"])
                if len(cref) == n and cref[a["pos"]].get("family"):  # Crossref names are split properly
                    fam, giv = cref[a["pos"]]["family"], cref[a["pos"]].get("given", "")
                out.append((iid, it["year"], a["oa_author"], fam, giv, json.loads(a["institutions"] or "[]")))
        elif cref:
            last = cref[-1]
            if last.get("family"):
                key = name_key(last["family"], last.get("given", ""))
                out.append((iid, it["year"], key, last["family"], last.get("given", ""), []))
    return out


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def recompute():
    recs = _pi_records()
    uf = _UF()
    info = defaultdict(lambda: {"names": Counter(), "inst": Counter(), "latest": ("", ""), "nk": ""})
    for iid, year, key, fam, giv, insts in recs:
        uf.find(key)
        d = info[key]
        d["names"][(fam, giv)] += 1
        d["nk"] = name_key(fam, giv)
        for inst in insts:
            d["inst"][inst] += 1
        if insts and (year or "") >= d["latest"][0]:
            d["latest"] = (year or "", insts[0])
    # keys the user merged stay together
    for r in db.q("SELECT lab_id, group_concat(pi_key, char(31)) AS keys FROM lab_pis GROUP BY lab_id"):
        ks = r["keys"].split("\x1f")
        for k in ks:
            uf.find(k)
        for k in ks[1:]:
            uf.union(ks[0], k)
    # same name (family + first initial) and a shared institution: same person split by OpenAlex
    by_nk = defaultdict(list)
    for k, d in info.items():
        if d["nk"]:
            by_nk[d["nk"]].append(k)
    for nk, keys in by_nk.items():
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                ia, ib = set(info[a]["inst"]), set(info[b]["inst"])
                if a.startswith("n:") or b.startswith("n:") or (ia & ib):
                    if a.startswith("n:") or b.startswith("n:"):
                        # an offline name key joins a real author only if that name is unambiguous
                        if len([k for k in keys if not k.startswith("n:")]) > 1:
                            continue
                    uf.union(a, b)

    groups = defaultdict(set)
    for k in list(uf.p):
        groups[uf.find(k)].add(k)

    key_items = defaultdict(set)
    for iid, year, key, *_ in recs:
        key_items[key].add(iid)

    with db.tx() as c:
        existing = {r["pi_key"]: r["lab_id"] for r in c.execute("SELECT pi_key, lab_id FROM lab_pis")}
        c.execute("DELETE FROM lab_items WHERE how='auto'")
        for root, keys in groups.items():
            items = set().union(*(key_items.get(k, set()) for k in keys))
            lab_ids = sorted({existing[k] for k in keys if k in existing})
            names, insts, latest = Counter(), Counter(), ("", "")
            for k in keys:
                if k in info:
                    names.update(info[k]["names"])
                    insts.update(info[k]["inst"])
                    if info[k]["latest"][0] >= latest[0] and info[k]["latest"][1]:
                        latest = info[k]["latest"]
            if not items and not lab_ids:
                continue
            fam, giv = names.most_common(1)[0][0] if names else ("Unknown", "")
            display = f"{fam}, {giv}".strip(", ")
            inst = latest[1] or (insts.most_common(1)[0][0] if insts else "")
            if lab_ids:
                lab_id = lab_ids[0]
                c.execute("UPDATE labs SET name=?, institution=? WHERE id=?", (display, inst, lab_id))
            else:
                lab_id = c.execute("INSERT INTO labs(name, institution) VALUES (?,?)", (display, inst)).lastrowid
            for k in keys:
                c.execute("INSERT OR REPLACE INTO lab_pis(lab_id, pi_key) VALUES (?,?)", (lab_id, k))
            for iid in items:
                c.execute("INSERT OR IGNORE INTO lab_items(lab_id, item_id, how) VALUES (?,?, 'auto')", (lab_id, iid))
        # drop empty automatic labs nobody touched
        c.execute("DELETE FROM labs WHERE manual=0 AND pinned=0 AND hidden=0 AND custom_name='' "
                  "AND id NOT IN (SELECT lab_id FROM lab_items WHERE how!='excluded')")
    db.set_setting("labs_version", time.time())


def list_labs(show_all=False):
    rows = db.q("""
        SELECT l.id, coalesce(nullif(l.custom_name,''), l.name) AS name, l.institution, l.hidden, l.pinned, l.manual,
               (SELECT count(*) FROM lab_items li WHERE li.lab_id=l.id AND li.how!='excluded') AS n
        FROM labs l ORDER BY name COLLATE NOCASE""")
    out = []
    for r in rows:
        d = dict(r)
        if not show_all and (d["hidden"] or (d["n"] < 2 and not d["pinned"] and not d["manual"])):
            continue
        out.append(d)
    return out


def merge(src, dst):
    with db.tx() as c:
        c.execute("UPDATE lab_pis SET lab_id=? WHERE lab_id=?", (dst, src))
        for r in c.execute("SELECT item_id, how FROM lab_items WHERE lab_id=?", (src,)).fetchall():
            c.execute("INSERT OR IGNORE INTO lab_items(lab_id, item_id, how) VALUES (?,?,?)", (dst, r["item_id"], r["how"]))
        c.execute("DELETE FROM labs WHERE id=?", (src,))
    recompute()


def lab_item_ids(lab_id):
    return [r["item_id"] for r in db.q("SELECT item_id FROM lab_items WHERE lab_id=? AND how!='excluded'", (lab_id,))]


def lab_pi_oa_ids(lab_id):
    return {r["pi_key"] for r in db.q("SELECT pi_key FROM lab_pis WHERE lab_id=?", (lab_id,)) if not r["pi_key"].startswith("n:")}


# ---------------------------------------------------------------- citation links

def library_edges():
    """(citing item id, cited item id) for all citations between papers in the library."""
    rows = db.q("SELECT r.item_id AS src, i.id AS dst FROM refs r JOIN items i ON i.openalex_id = r.ref_oa "
                "WHERE i.openalex_id != '' AND r.item_id != i.id")
    return [(r["src"], r["dst"]) for r in rows]


def context_ids(lab=None, collection=None):
    if lab is not None:
        return set(lab_item_ids(lab))
    if collection is not None:
        ids, frontier = [collection], [collection]
        while frontier:
            kids = [r["id"] for r in db.q(f"SELECT id FROM collections WHERE parent_id IN ({','.join('?' * len(frontier))})", frontier)]
            ids += kids
            frontier = kids
        return {r["item_id"] for r in db.q(
            f"SELECT item_id FROM item_collections WHERE collection_id IN ({','.join('?' * len(ids))})", ids)}
    return {r["id"] for r in db.q("SELECT id FROM items")}


def counts(ctx: set):
    cites, cited = Counter(), Counter()
    for s, d in library_edges():
        if s in ctx and d in ctx:
            cites[s] += 1
            cited[d] += 1
    return cites, cited


def relations(item_id, ctx: set):
    out = {"cites": [], "cited_by": []}
    edges = library_edges()
    want_c = {d for s, d in edges if s == item_id and d in ctx}
    want_b = {s for s, d in edges if d == item_id and s in ctx}
    ids = want_c | want_b
    if not ids:
        return out
    rows = {r["id"]: r for r in db.q(f"SELECT id, title, year, authors FROM items WHERE id IN ({','.join('?' * len(ids))})", list(ids))}
    for key, group in (("cites", want_c), ("cited_by", want_b)):
        for i in sorted(group, key=lambda x: rows[x]["year"] or "", reverse=True):
            r = rows[i]
            a = json.loads(r["authors"] or "[]")
            first = (a[0].get("family") or a[0].get("literal", "")) if a else ""
            out[key].append({"id": i, "title": r["title"], "year": r["year"], "first_author": first})
    return out


def store_works(works, c):
    for w in works:
        auths = w.get("authorships", [])
        names = [a["name"] for a in auths]
        short = (split_display(names[0])[0] + (" et al." if len(names) > 2 else
                 (" and " + split_display(names[1])[0] if len(names) == 2 else ""))) if names else ""
        c.execute("INSERT OR REPLACE INTO oa_works(oa_id, doi, title, year, authors, journal, author_ids, fetched, "
                  "is_oa, oa_pdf, oa_landing, pmid, pmcid, full) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
                  (w["oa_id"], w["doi"], w["title"], w["year"], short, w["journal"],
                   json.dumps([a["oa_author"] for a in auths]), time.time(), 1 if w.get("is_oa") else 0,
                   w.get("oa_pdf", ""), w.get("oa_landing", ""), w.get("pmid", ""), w.get("pmcid", "")))


def _cache_works(oa_ids):
    oa_ids = list(oa_ids)
    have = set()
    for i in range(0, len(oa_ids), 500):
        chunk = oa_ids[i:i + 500]
        have |= {r["oa_id"] for r in db.q(f"SELECT oa_id FROM oa_works WHERE full=1 AND oa_id IN ({','.join('?' * len(chunk))})", chunk)}
    need = [o for o in oa_ids if o not in have]
    if need:
        try:
            works = metadata.openalex_batch(need)
        except metadata.NetworkError:
            works = []
        with db.tx() as c:
            store_works(works, c)


def network(lab=None, collection=None):
    ctx = context_ids(lab, collection)
    edges = [(s, d) for s, d in library_edges() if s in ctx and d in ctx]
    cites, cited = Counter(s for s, _ in edges), Counter(d for _, d in edges)
    nodes = []
    if ctx:
        for r in db.q(f"SELECT id, title, year, authors, openalex_id FROM items WHERE id IN ({','.join('?' * len(ctx))})", list(ctx)):
            a = json.loads(r["authors"] or "[]")
            nodes.append({"id": r["id"], "title": r["title"], "year": r["year"],
                          "first_author": (a[0].get("family") or a[0].get("literal", "")) if a else "",
                          "cites_in": cites[r["id"]], "cited_in": cited[r["id"]], "has_oa": bool(r["openalex_id"])})
    # papers outside this set that cite into it
    outside = {s for s, d in library_edges() if d in ctx and s not in ctx}
    # missing papers
    lib_oa = {r["openalex_id"] for r in db.q("SELECT openalex_id FROM items WHERE openalex_id != ''")}
    lib_doi = {(r["doi"] or "").lower() for r in db.q("SELECT doi FROM items WHERE doi != ''")}
    ref_count = Counter()
    if ctx:
        for r in db.q(f"SELECT item_id, ref_oa FROM refs WHERE item_id IN ({','.join('?' * len(ctx))})", list(ctx)):
            if r["ref_oa"] not in lib_oa:
                ref_count[r["ref_oa"]] += 1
    missing = []
    if lab is not None:
        pis = lab_pi_oa_ids(lab)
        cands = list(ref_count)
        _cache_works(cands)
        for w in _works(cands):
            if pis & set(json.loads(w["author_ids"] or "[]")) and (w["doi"] or "").lower() not in lib_doi:
                missing.append(w | {"n": ref_count[w["oa_id"]]})
    elif collection is not None:
        cands = [k for k, n in ref_count.items() if n >= 2]
        _cache_works(cands)
        for w in _works(cands):
            if (w["doi"] or "").lower() not in lib_doi:
                missing.append(w | {"n": ref_count[w["oa_id"]]})
        known = {m["oa_id"] for m in missing}
        for k in cands:  # offline: show what we know
            if k not in known and not db.q1("SELECT 1 FROM oa_works WHERE oa_id=?", (k,)):
                missing.append({"oa_id": k, "doi": "", "title": "", "year": "", "authors": "", "journal": "", "n": ref_count[k]})
    missing.sort(key=lambda m: (-m["n"], -(int(m["year"]) if str(m.get("year") or "").isdigit() else 0)))
    return {"nodes": nodes, "edges": edges, "outside_citers": len(outside), "missing": missing[:200],
            "no_refs": sum(1 for n in nodes if not n["has_oa"])}


def _works(oa_ids):
    if not oa_ids:
        return []
    out = []
    for i in range(0, len(oa_ids), 500):
        chunk = oa_ids[i:i + 500]
        out += [dict(r) for r in db.q(f"SELECT * FROM oa_works WHERE oa_id IN ({','.join('?' * len(chunk))})", chunk)]
    return out
