"""Reference suggestions for a sentence.

Local: every paper is split into passages; each passage gets a meaning vector from a small language
model (BAAI bge-small-en-v1.5, run with onnxruntime on the CPU). A sentence is matched against the
passages by meaning and against the full-text index by keywords, and the two rankings are combined.

Online: only a few key terms from the sentence are sent to PubMed and OpenAlex, never the sentence.
"""
import json
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import config, db, metadata

MODEL_NAME = "bge-small-en-v1.5"
MODEL_FILES = {
    "model.onnx": "https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/main/onnx/model.onnx",
    "tokenizer.json": "https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/main/tokenizer.json",
}
# second model: reads the sentence and a passage together and judges whether the passage
# really supports it, instead of only sharing its topic
RERANK_NAME = "ms-marco-MiniLM-L-6-v2"
RERANK_FILES = {
    "model.onnx": "https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/onnx/model.onnx",
    "tokenizer.json": "https://huggingface.co/Xenova/ms-marco-MiniLM-L-6-v2/resolve/main/tokenizer.json",
}
# A passage must look like support, not just the same subject. The claim check is literal by
# nature, so its verdict is blended with meaning similarity: a paper that says the same thing in
# other words still counts. The bar is partly relative to the best match in the set.
SUPPORT_MIN = 0.30       # absolute floor
SUPPORT_REL = 0.55       # ...and at least this share of the best match
RERANK_WEIGHT = 0.68
# the claim check scores a plain statement far lower than a question, so its raw score is
# spread over a usable range instead of being squashed towards zero
CLAIM_SHIFT, CLAIM_SCALE = 4.0, 2.5
MEANING_LOW, MEANING_SPAN = 0.62, 0.28
RERANK_POOL = 30
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
PACKAGES = ["onnxruntime", "tokenizers", "numpy"]

state = {"status": "not started", "error": "", "rerank": False}
_lock = threading.Lock()


def model_dir(name=MODEL_NAME) -> Path:
    return config.DATA_DIR / "models" / name


# ---------------------------------------------------------------- setup (packages + model, once)

def _have_packages():
    try:
        import numpy, onnxruntime, tokenizers  # noqa
        return True
    except Exception:
        return False


def _install_packages():
    if getattr(sys, "frozen", False):    # installed app: packages are bundled, pip is not available
        raise RuntimeError("language model packages are missing from this installation")
    exe = Path(sys.executable)
    py = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
    flags = 0x08000000 if sys.platform == "win32" else 0     # no console window
    subprocess.run([str(py), "-m", "pip", "install", "--quiet", *PACKAGES], check=True, creationflags=flags,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1800)
    import importlib
    importlib.invalidate_caches()


def _download_model(files=None, name=MODEL_NAME):
    d = model_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    for name, url in (files or MODEL_FILES).items():
        dst = d / name
        if dst.exists() and dst.stat().st_size > 1000:
            continue
        tmp = dst.with_suffix(".part")
        req = urllib.request.Request(url, headers={"User-Agent": "LitManager/1.0"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        tmp.replace(dst)


def setup() -> bool:
    """Make the language model available. Returns True when ready."""
    with _lock:
        if state["status"] == "ready":
            return True
        try:
            if not _have_packages():
                state["status"] = "installing"
                _install_packages()
            state["status"] = "downloading model"
            _download_model()
            _embedder()
            state["status"] = "ready"
            check_passage_version()
            try:
                _download_model(RERANK_FILES, RERANK_NAME)
                _reranker()
                state["rerank"] = True
            except Exception as e:
                state["rerank"] = False
                db.log(f"Suggestions: claim check not available ({e}); ranking by similarity only")
            state["error"] = ""
            return True
        except Exception as e:
            state["status"] = "unavailable"
            state["error"] = str(e)
            db.log(f"Suggestions: language model not available ({e}); keyword matching only")
            return False


# ---------------------------------------------------------------- the embedder

_emb = {"obj": None, "rr": None}


def _threads():
    import os
    return max(2, min(8, os.cpu_count() or 4))


class Embedder:
    def __init__(self, folder: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np = np
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(max_length=512)
        self.tok.enable_padding(pad_id=0, pad_token="[PAD]")
        so = ort.SessionOptions()
        so.intra_op_num_threads = _threads()
        self.sess = ort.InferenceSession(str(folder / "model.onnx"), sess_options=so, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def embed(self, texts, batch=32):
        np = self.np
        out = []
        for i in range(0, len(texts), batch):
            enc = self.tok.encode_batch(texts[i:i + batch])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = self.sess.run(None, feed)[0]
            cls = hidden[:, 0, :]                          # BGE uses the first token
            cls = cls / np.linalg.norm(cls, axis=1, keepdims=True)
            out.append(cls.astype(np.float32))
        return np.vstack(out) if out else np.zeros((0, 384), dtype=np.float32)


class Reranker:
    """Cross-encoder: scores how well a passage answers/supports a sentence."""

    def __init__(self, folder: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np = np
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(max_length=256)
        self.tok.enable_padding(pad_id=0, pad_token="[PAD]")
        so = ort.SessionOptions()
        so.intra_op_num_threads = _threads()
        self.sess = ort.InferenceSession(str(folder / "model.onnx"), sess_options=so, providers=["CPUExecutionProvider"])

    def score(self, query, passages, batch=32):
        np = self.np
        if not passages:
            return self.np.zeros(0, dtype="float32")
        # short texts first: each batch is padded to its longest member
        order = sorted(range(len(passages)), key=lambda i: len(passages[i]))
        ordered = [passages[i] for i in order]
        out = []
        for i in range(0, len(ordered), batch):
            enc = self.tok.encode_batch([(query, p) for p in ordered[i:i + batch]])
            feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                    "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64)}
            out.append(self.sess.run(None, feed)[0].ravel())
        flat = np.concatenate(out)
        res = np.empty_like(flat)
        res[np.array(order)] = flat
        return res


def _embedder():
    if _emb["obj"] is None:
        _emb["obj"] = Embedder(model_dir())
    return _emb["obj"]


def _reranker():
    if _emb.get("rr") is None:
        _emb["rr"] = Reranker(model_dir(RERANK_NAME))
    return _emb["rr"]


def _sigmoid(x):
    import math
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, float(x)))))


def _claim_score(raw):
    return _sigmoid((float(raw) + CLAIM_SHIFT) / CLAIM_SCALE)


def _meaning_score(cos):
    return max(0.0, min(1.0, (float(cos) - MEANING_LOW) / MEANING_SPAN))


def ready():
    return state["status"] == "ready"


# ---------------------------------------------------------------- passages

PASSAGE_VERSION = 3
HEAD = re.compile(r"^\s*(references|references and notes|literature cited|bibliography)\s*$", re.I | re.M)
# a sentence ends at . ? ! — optionally followed by superscript citation numbers ("receptors.5-8 Next")
_SENT_RX = re.compile(r"((?<=[A-Za-z\)\]])[.?!]\d{1,3}(?:[–\-,]\d{1,3})*|[.?!])\s+(?=[A-Z(\[])")


def split_sentences(text: str) -> list[str]:
    return [x.strip() for x in _SENT_RX.sub(lambda m: m.group(1) + "\x00", text).split("\x00") if x.strip()]


SECTIONS = [
    ("Abstract", re.compile(r"^\s*(abstract|summary)\b", re.I)),
    ("Introduction", re.compile(r"^\s*(\d\.?\s*)?(introduction|background)\s*$", re.I)),
    ("Methods", re.compile(r"^\s*(\d\.?\s*)?((materials?\s+and\s+)?methods|experimental procedures|star\s*methods|"
                           r"methods?\s+and\s+materials|experimental section|method details)\b", re.I)),
    ("Results", re.compile(r"^\s*(\d\.?\s*)?(results|results\s+and\s+discussion|findings)\s*$", re.I)),
    ("Discussion", re.compile(r"^\s*(\d\.?\s*)?(discussion|general discussion)\s*$", re.I)),
    ("Conclusion", re.compile(r"^\s*(\d\.?\s*)?(conclusions?|concluding remarks)\b", re.I)),
    # end matter: not indexed
    ("Other", re.compile(r"^\s*(acknowledg(e)?ments?|author contributions?|funding( information)?|declarations?( of .*)?|"
                         r"competing interests?|conflicts? of interest|data availability( statement)?|"
                         r"supplementa\w+ (information|material|data)|abbreviations|ethics (statement|approval)|"
                         r"key resources table|resource availability)\s*:?\s*$", re.I)),
]
# how much a match in each section counts when checking a claim
SECTION_WEIGHT = {"Abstract": 1.0, "Results": 1.0, "Conclusion": 0.95, "Discussion": 0.9,
                  "Introduction": 0.88, "Methods": 0.8, "": 0.9}

_NOT_HEADING = re.compile(r"\b(fig|figure|table|et al|doi|vol|copyright|journal|www|http|university|department|"
                          r"received|accepted|published|license|page)\b", re.I)


def _section_of(line, current):
    if len(line.strip()) < 60:
        for name, rx in SECTIONS:
            if rx.match(line):
                return name
    return current


_HEAD_BAD_END = re.compile(r"\b(and|or|the|of|in|to|for|by|with|at|on|from|as|a|an|using|was|were|is|are|that|which)$", re.I)
_HEAD_VERB = re.compile(r"\b(was|were|is|are|been|had|has|have)\b", re.I)


def _is_method_heading(line, prev, nxt):
    """A short title line inside Methods, such as 'Western blotting' or 'Cell culture and transfection'."""
    t = line.strip()
    if not (4 <= len(t) <= 64) or len(t.split()) > 8 or t[-1] in ".,;:)-":
        return False
    if not t[0].isupper() or (t.isupper() and len(t) > 30):
        return False
    if sum(c.isalpha() or c in " -/,+" for c in t) < 0.9 * len(t) or _NOT_HEADING.search(t):
        return False
    if _HEAD_BAD_END.search(t) or _HEAD_VERB.search(t) or t.count("(") != t.count(")"):
        return False
    p = prev.strip()
    # after a full line of running text that does not end a sentence, this is a wrapped line, not a title
    if p and len(p) >= 40 and p[-1] not in ".)]" and not p[-1].isdigit():
        return False
    n = nxt.strip()
    return len(n) > 45 and n[0:1].isupper()


def make_passages(item) -> list[tuple]:
    """(page, section, heading, text) chunks of about three sentences, without reference list and end matter."""
    out = []
    title = (item.get("title") or "").strip()
    abstract = (item.get("abstract") or "").strip()
    if title or abstract:
        head = title + ("" if not title or title[-1] in ".?!" else ".") + (" " + abstract if abstract else "")
        out.append((0, "Abstract", "", head.strip()[:2000]))
    ft = db.q1("SELECT text FROM fulltext WHERE item_id=?", (item["id"],))
    if not ft or not ft["text"]:
        return out
    pages = ft["text"].split("\f")
    cut_page, cut_pos = None, None
    for pi, pg in enumerate(pages):
        for m in HEAD.finditer(pg):
            cut_page, cut_pos = pi, m.start()
    section, heading = "", ""
    for pi, pg in enumerate(pages):
        if cut_page is not None and pi > cut_page:
            break
        if cut_page is not None and pi == cut_page:
            pg = pg[:cut_pos]
        lines = pg.splitlines()
        segments, buf = [], []

        def flush():
            if buf:
                segments.append((section, heading, "\n".join(buf)))
                del buf[:]
        for li, line in enumerate(lines):
            found = _section_of(line, section)
            if found != section:
                flush()
                section, heading = found, ""
                continue                                   # the heading line itself is not content
            if section == "Methods" and _is_method_heading(
                    line, lines[li - 1] if li else "", lines[li + 1] if li + 1 < len(lines) else ""):
                flush()
                heading = line.strip()
                continue
            buf.append(line)
        flush()
        for seg_section, seg_heading, seg in segments:
            if seg_section == "Other":
                continue
            seg = re.sub(r"-\n(?=[a-z])", "", seg)
            seg = " ".join(seg.split())
            sents = split_sentences(seg)
            i = 0
            while i < len(sents):
                chunk, words = [], 0
                j = i
                while j < len(sents) and (words < 60 or len(chunk) < 2) and words < 140:
                    chunk.append(sents[j])
                    words += len(sents[j].split())
                    j += 1
                text = " ".join(chunk)
                letters = sum(ch.isalpha() for ch in text)
                if words >= 20 and letters > 0.6 * len(text):
                    out.append((pi + 1, seg_section, seg_heading, text[:1500]))
                i = max(j - 1, i + 1) if j - i > 2 else j   # one sentence overlap
    return out


def check_passage_version():
    """Re-index everything when the way passages are cut has changed."""
    if db.get_setting("passage_version") != PASSAGE_VERSION:
        with db.tx() as c:
            c.execute("DELETE FROM passages")
            c.execute("UPDATE items SET emb_done=0")
        db.set_setting("passage_version", PASSAGE_VERSION)
        _matrix["version"] += 1


def job_embed(item_id):
    if not ready():
        return
    it = db.get_item(item_id, full=False)
    if not it:
        return
    chunks = make_passages(it)
    vecs = _embedder().embed([c[3] for c in chunks]) if chunks else None
    with db.tx() as c:
        c.execute("DELETE FROM passages WHERE item_id=?", (item_id,))
        for n, (page, section, heading, text) in enumerate(chunks):
            c.execute("INSERT INTO passages(item_id, page, section, heading, text, emb) VALUES (?,?,?,?,?,?)",
                      (item_id, page, section, heading, text, vecs[n].tobytes()))
        c.execute("UPDATE items SET emb_done=1 WHERE id=?", (item_id,))
    _matrix["version"] += 1


def items_to_embed():
    # wait for text extraction: items with a main PDF whose text is not in yet are left for later
    return [r["id"] for r in db.q(
        "SELECT i.id FROM items i WHERE coalesce(i.emb_done,0)=0 AND NOT EXISTS ("
        " SELECT 1 FROM attachments a WHERE a.item_id=i.id AND a.role='main' AND a.missing=0 AND a.text_done=0)")]


# ---------------------------------------------------------------- matching

_matrix = {"version": 0, "loaded": -1, "M": None, "ids": None, "items": None, "sections": None, "pages": None}


def _load_matrix():
    np = _embedder().np
    if _matrix["loaded"] == _matrix["version"] and _matrix["M"] is not None:
        return
    version = _matrix["version"]
    rows = db.q("SELECT id, item_id, page, section, emb FROM passages")
    if rows:
        _matrix["M"] = np.vstack([np.frombuffer(r["emb"], dtype=np.float32) for r in rows])
        _matrix["ids"] = np.array([r["id"] for r in rows])
        _matrix["items"] = np.array([r["item_id"] for r in rows])
        _matrix["sections"] = np.array([r["section"] or "" for r in rows])
        _matrix["pages"] = np.array([r["page"] or 0 for r in rows])
    else:
        _matrix["M"] = None
    _matrix["loaded"] = version


STOP = set("""a about above after again against all also although am among an and any are as at be because been before
being below between both but by can could did do does doing down during each either et al etc few for from further had has
have having here how however i if in into is it its itself just may might more most much must no nor not now of off on once
only or other our out over own per same should since so some such than that the their them then there these they this those
through thus to too under until up upon very via was we were what when where whether which while who whom why will with
within without would yet""".split())
GENERIC = set("""study studies studied show shows shown showed demonstrate demonstrated demonstrates found find report reported
reports previous previously recent recently increase increased increases decrease decreased decreases result results resulted
role roles effect effects affect affects affected using use used data suggest suggests suggested indicate indicates indicated
known well significant significantly observed observe important potential possible associated association lead leads led
including include includes level levels involved involve involves further novel new mechanism mechanisms model models
analysis analyses performed perform suggesting revealed reveal reveals evidence composed contains contain consists""".split())


def keywords(text: str, n=6) -> list[str]:
    """The n most telling words of a sentence, in their original order."""
    text = re.sub(r"\[[\d,\s–-]+\]|\([^)]*\d{4}[^)]*\)", " ", text)       # drop existing citations
    toks = re.findall(r"[A-Za-zα-ωΑ-Ω0-9][A-Za-zα-ωΑ-Ω0-9\-/+]*", text)
    scored, seen = [], set()
    for pos, t in enumerate(toks):
        low = t.lower()
        if low in STOP or low in GENERIC or low in seen or re.fullmatch(r"\d+", t):
            continue
        if len(t) < 3 and not re.search(r"\d", t):
            continue
        seen.add(low)
        w = len(t) / 8
        if re.search(r"[A-Z]", t[1:]) or re.search(r"\d", t) or "-" in t or re.search(r"[α-ωΑ-Ω]", t):
            w += 2                                        # gene names, proteins, cell lines, drugs
        elif t[0].isupper() and pos > 0:
            w += 1
        scored.append((w, pos, t))
    best = sorted(scored, key=lambda x: -x[0])[:n]
    return [t for _, _, t in sorted(best, key=lambda x: x[1])]


def _fts_rank(text, limit=40):
    kws = keywords(text, 8)
    if not kws:
        return []
    q = " OR ".join('"' + k.replace('"', "") + '"' for k in kws)
    try:
        return [(r["rowid"], r["snip"]) for r in db.q(
            "SELECT rowid, snippet(search_idx, 6, '', '', ' … ', 24) AS snip FROM search_idx WHERE search_idx MATCH ? "
            "ORDER BY bm25(search_idx, 4.0, 1.0, 0.5, 2.0, 1.0, 1.0, 1.0) LIMIT ?", (q, limit))]
    except Exception:
        return []


REVIEW_RX = re.compile(r"\b(review|overview|perspectives?|current opinion|annual review|trends in|"
                       r"state of the art|an update|minireview)\b", re.I)
REVIEW_JOURNAL = re.compile(r"\b(nat(ure)?\.? rev|rev(iews?)?\b|curr(ent)?\.? opin|trends in|annu(al)?\.? rev|"
                            r"wiley interdiscip)", re.I)


def is_review(item) -> bool:
    if (item.get("item_type") or "") == "review":
        return True
    j = (item.get("journal_abbr") or "") + " " + (item.get("journal") or "")
    return bool(REVIEW_JOURNAL.search(j)) or bool(REVIEW_RX.search(item.get("title") or ""))


SPECIFIC = re.compile(r"^(?=.*[A-Za-z])(?:[A-Za-z]*\d|[A-Za-z]+-[A-Za-z0-9]|[A-Za-zα-ωΑ-Ω]*[α-ωΑ-Ω]|[A-Z]{2,})")
GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "kappa": "κ",
         "epsilon": "ε", "lambda": "λ", "mu": "μ", "sigma": "σ", "omega": "ω"}


def _norm_terms(s: str) -> str:
    """Lower case, Greek letters spelled out, hyphens and spaces inside names removed for comparison."""
    s = s.lower().replace("‑", "-").replace("‐", "-")
    for name, ch in GREEK.items():
        s = s.replace(ch, name)
    return s


def specific_terms(text: str) -> list[str]:
    """Gene names, proteins, cell lines, drugs: the words a paper must actually contain."""
    return [t for t in keywords(text, 8) if SPECIFIC.search(t) and len(t) >= 3][:4]


def _term_variants(t: str):
    base = _norm_terms(t)
    return {base, base.replace("-", ""), base.replace("-", " ")}


def _haystack(item_id, cache):
    hay = cache.get(item_id)
    if hay is None:
        it = db.get_item(item_id, full=False) or {}
        ft = db.q1("SELECT text FROM fulltext WHERE item_id=?", (item_id,))
        hay = _norm_terms(((it.get("title") or "") + " " + (it.get("abstract") or "") + " " +
                           ((ft["text"] if ft else "") or ""))[:400000])
        cache[item_id] = hay
    return hay


VERB_RX = re.compile(
    r"\b(is|are|was|were|be|been|has|have|had|can|could|may|might|will|would|does|do|did|"
    r"[a-z]+(?:ates?|ated|izes?|ized|ises?|ised|ifies|ified|uces?|uced|ires?|ired|ains?|ained|ows?|owed|"
    r"eals?|ealed|ibits?|ibited|otes?|oted|ives?|ived|eases?|eased|ects?|ected|inds?|ound|ents?|ented|"
    r"orms?|ormed|ects|ulates?|ulated|ires|esses|essed|ains|akes?|ades?|eads?|esults?|auses?|aused|"
    r"ediates?|ediated|lays?|layed|ows|ields?|ielded))\b", re.I)


def query_kind(text: str) -> str:
    """'topic' for a heading-like phrase ("HIV genome and protein functions"), 'claim' for a statement."""
    words = re.findall(r"[A-Za-z][A-Za-z\-']+", text)
    if len(words) <= 9 and not VERB_RX.search(text):
        return "topic"
    return "claim"


def _best_sentences(query, passages):
    """For each passage, the one sentence that best supports the query (one batched call)."""
    out = [""] * len(passages)
    flat, owners = [], []
    for n, p in enumerate(passages):
        if not p:
            continue
        sents = [x for x in split_sentences(p) if len(x.split()) >= 6] or [p]
        if len(sents) == 1 or not state.get("rerank"):
            out[n] = sents[0][:500]
            continue
        for x in sents[:8]:
            flat.append(x)
            owners.append(n)
    if flat:
        sc = _reranker().score(query, flat)
        best = {}
        for i, owner in enumerate(owners):
            if owner not in best or sc[i] > sc[best[owner]]:
                best[owner] = i
        for owner, i in best.items():
            out[owner] = flat[i][:500]
    return out


DEEP_PAPERS = 12        # papers whose three closest passages are all checked; the rest get one


def _candidates(text, scope=None, only_section=None, pool=RERANK_POOL):
    """item_id -> [(cosine, passage_id, page, section)], best first, from meaning plus keyword search."""
    cands = {}
    if not ready():
        return cands, None
    np = _embedder().np
    _load_matrix()
    if _matrix["M"] is None:
        return cands, None
    q = _embedder().embed([QUERY_PREFIX + text])[0]
    sims = _matrix["M"] @ q
    usable = np.ones(len(sims), dtype=bool)
    if scope is not None:
        usable &= np.isin(_matrix["items"], np.array(sorted(scope) or [-1]))
    if only_section:
        usable &= (_matrix["sections"] == only_section)
    masked = np.where(usable, sims, -2.0)
    for idx in np.argsort(-masked)[:1500]:
        if masked[idx] <= -1.0:
            break
        iid = int(_matrix["items"][idx])
        lst = cands.get(iid)
        if lst is None:
            if len(cands) >= pool:
                continue
            lst = cands[iid] = []
        if len(lst) < 3:
            lst.append((float(sims[idx]), int(_matrix["ids"][idx]), int(_matrix["pages"][idx]),
                        str(_matrix["sections"][idx])))
    return cands, (sims, usable)


def suggest_local(text: str, k=5, mode="best", lab=None, exclude_reviews=False,
                  cited=None, show_all=False) -> dict:
    """mode: best | original | latest"""
    text = " ".join(text.split())[:1500]
    cited = set(cited or [])
    kind = query_kind(text)
    if kind == "topic":
        k = max(k, 10)
    scope = None
    if lab:
        scope = {r["item_id"] for r in db.q("SELECT item_id FROM lab_items WHERE lab_id=? AND how!='excluded'", (lab,))}
        if not scope:
            return {"results": [], "mode": mode, "kind": kind, "model": state["status"],
                    "note": "This lab has no papers yet", "more": 0, "claim_check": False, "terms": []}

    # 1. candidates: by meaning, plus papers the keyword search finds
    cands, simdata = _candidates(text, scope)
    fts = _fts_rank(text, 30)
    fts_snip = dict(fts)
    for iid, _ in fts:
        if (scope is not None and iid not in scope) or iid in cands:
            continue
        cands[iid] = []
        if simdata is not None:                         # give a keyword hit its own closest passage
            np = _embedder().np
            sims, usable = simdata
            own = np.where((_matrix["items"] == iid) & usable)[0]
            if len(own):
                j = own[int(np.argmax(sims[own]))]
                cands[iid].append((float(sims[j]), int(_matrix["ids"][j]), int(_matrix["pages"][j]),
                                   str(_matrix["sections"][j])))
    order = sorted(cands.items(), key=lambda kv: -(kv[1][0][0] if kv[1] else 0))[:RERANK_POOL + 8]

    # 2. specific terms (genes, proteins, cell lines, drugs) must really be in the paper
    terms = specific_terms(text) if kind == "claim" else []
    hay_cache = {}
    has = {}
    for iid, _pl in order:
        if terms:
            hay = _haystack(iid, hay_cache)
            has[iid] = {t for t in terms if any(v in hay for v in _term_variants(t))}
        else:
            has[iid] = set()
    n_c = max(1, len(order))
    # a term nearly every candidate has (HIV-1 in an HIV library) tells papers apart less than a rare one
    rare = [t for t in terms if 0 < sum(t in has[i] for i, _ in order) <= 0.6 * n_c]

    kept = []
    for rank, (iid, plist) in enumerate(order):
        if terms and not has[iid]:
            continue
        it = db.get_item(iid, full=False)
        if not it:
            continue
        pdata = []
        for sim, pid, page, section in plist[: (3 if rank < DEEP_PAPERS else 1)]:
            p = db.q1("SELECT text FROM passages WHERE id=?", (pid,))
            if p:
                pdata.append((sim, page, section, p["text"]))
        kept.append((iid, it, pdata))

    # 3. claim check on every kept passage in one batch
    flat = [(n, pd) for n, (_i, _it, pdata) in enumerate(kept) for pd in pdata]
    scores = None
    if flat and state.get("rerank"):
        scores = _reranker().score(text, [pd[3] for _n, pd in flat])
    rows = []
    by_owner = {}
    for fi, (owner, pd) in enumerate(flat):
        by_owner.setdefault(owner, []).append((fi, pd))
    claim_w = RERANK_WEIGHT if kind == "claim" else 0.35       # a topic is matched mostly by meaning
    for n, (iid, it, pdata) in enumerate(kept):
        support, best = 0.0, None
        rev = is_review(it)
        for fi, pd in by_owner.get(n, []):
            if scores is not None:
                v = claim_w * _claim_score(scores[fi]) + (1 - claim_w) * _meaning_score(pd[0])
            else:
                v = _meaning_score(pd[0])
            if kind == "claim":
                v *= SECTION_WEIGHT.get(pd[2], 0.9)
            elif pd[2] == "Methods":
                v *= 0.8
            if v > support:
                support, best = v, pd
        if kind == "topic" and rev:
            support *= 1.12                                 # for a topic, a review is often the right citation
        if rare and not (has[iid] & set(rare)):
            support *= 0.6                                  # mentions only the common term, not the telling one
        rows.append({"id": iid, "item": it, "support": support, "best": best, "review": rev,
                     "missing": [t for t in rare if t not in has[iid]]})

    # 4. keep what clears the bar
    top = max((r["support"] for r in rows), default=0.0)
    if state.get("rerank") or ready():
        bar = max(SUPPORT_MIN, SUPPORT_REL * top)
    else:
        bar = 0.0
    rows.sort(key=lambda r: -r["support"])
    if exclude_reviews:
        rows = [r for r in rows if not r["review"]]
    strong = [r for r in rows if r["support"] >= bar]
    weak = [r for r in rows if r["support"] < bar]
    chosen = list(strong)

    def year_of(r, default):
        y = str(r["item"].get("year") or "")
        return int(y) if y.isdigit() else default

    if mode == "latest":
        chosen.sort(key=lambda r: (-year_of(r, 0), -r["support"]))
    elif mode == "original":
        ids = {r["id"] for r in chosen}
        from . import labs
        cited_by, cites_out = {}, {}
        for src, dst in labs.library_edges():
            if src in ids and dst in ids:
                cited_by[dst] = cited_by.get(dst, 0) + 1
                cites_out[src] = cites_out.get(src, 0) + 1
        for r in chosen:
            # the source of the finding: other matches cite it, it cites none of them, and it is not a review
            r["root"] = cited_by.get(r["id"], 0) > 0 and cites_out.get(r["id"], 0) == 0 and not r["review"]
            r["cited_by_matches"] = cited_by.get(r["id"], 0)
        chosen.sort(key=lambda r: (not r["root"], r["review"], year_of(r, 9999), -r["support"]))

    shown = chosen[:k] if not show_all else (chosen + weak)[:40]
    sentences = _best_sentences(text, [r["best"][3] if r["best"] else "" for r in shown])
    out = []
    from .library import author_part
    from . import citemarks
    for n, r in enumerate(shown):
        it = r["item"]
        title = re.sub(r"<[^>]+>", "", it.get("title", ""))
        sentence, page, section = "", None, ""
        if r["best"]:
            _sim, page, section, _ptext = r["best"]
            sentence = sentences[n]
            if page == 0 and title and sentence.startswith(title):
                rest = sentence[len(title):].lstrip(" .")
                sentence = rest or sentence
        elif fts_snip.get(r["id"]):
            sentence = fts_snip[r["id"]]
        sources = []
        if r["best"] and page:
            try:
                sources = citemarks.sources_for(r["id"], sentence)
            except Exception:
                sources = []
        out.append({
            "id": r["id"],
            "label": f"{author_part(it['authors']).replace('Unknown', '')} {it.get('year', '')}".strip(),
            "title": title,
            "year": it.get("year", ""),
            "passage": citemarks.strip_marks(sentence) if sources else sentence,
            "page": page,
            "section": section,
            "support": round(r["support"], 3),
            "strong": r["support"] >= bar,
            "review": r["review"],
            "cited_here": r["id"] in cited,
            "original": bool(r.get("root")),
            # the paper says this by citing others: those may be the papers to cite
            "background": bool(sources) or (kind == "claim" and (r["review"] or section == "Introduction")),
            "sources": sources,
            "missing_terms": r["missing"],
        })
    note = ""
    if not out and rows:
        note = "No paper in your library clearly supports this sentence"
    elif not out:
        note = "No match in your library"
    total = len(chosen) + len(weak)
    return {"results": out, "mode": mode, "kind": kind, "model": state["status"],
            "claim_check": bool(state.get("rerank")), "terms": terms,
            "more": max(0, total - len(out)), "more_strong": max(0, len(chosen) - len(out)), "note": note}


def find_methods(query: str = "", lab=None, k=40) -> dict:
    """Methods passages by method name or by description; with no query, the method headings found."""
    query = " ".join((query or "").split())
    scope = None
    if lab:
        scope = {r["item_id"] for r in db.q("SELECT item_id FROM lab_items WHERE lab_id=? AND how!='excluded'", (lab,))}
    from .library import author_part
    lab_names = {}
    for r in db.q("SELECT li.item_id, coalesce(nullif(l.custom_name,''), l.name) AS n FROM lab_items li "
                  "JOIN labs l ON l.id=li.lab_id WHERE li.how!='excluded'"):
        lab_names.setdefault(r["item_id"], []).append(r["n"])
    if not query:
        names = {}
        for r in db.q("SELECT heading, item_id FROM passages WHERE section='Methods' AND heading!=''"):
            if scope is not None and r["item_id"] not in scope:
                continue
            key = re.sub(r"\s+", " ", r["heading"].lower()).strip()
            d = names.setdefault(key, {"name": r["heading"], "items": set()})
            d["items"].add(r["item_id"])
        rows = [{"name": d["name"], "papers": len(d["items"])} for d in names.values()]
        rows.sort(key=lambda x: (-x["papers"], x["name"].lower()))
        return {"names": rows[:600], "results": []}

    picked = {}                 # passage id -> cosine
    cands, _ = _candidates(query, scope, only_section="Methods", pool=60)
    for iid, plist in cands.items():
        for sim, pid, _pg, _sec in plist:
            picked[pid] = sim
    # by name: a heading or the text contains the words
    words = [w for w in re.findall(r"[A-Za-z0-9α-ω\-]{3,}", query) if w.lower() not in STOP][:5]
    if words:
        like = " AND ".join("(lower(heading) LIKE ? OR lower(text) LIKE ?)" for _ in words)
        args = [x for w in words for x in (f"%{w.lower()}%", f"%{w.lower()}%")]
        for r in db.q(f"SELECT id, item_id FROM passages WHERE section='Methods' AND {like} LIMIT 300", args):
            if scope is None or r["item_id"] in scope:
                picked.setdefault(r["id"], 0.0)
    if not picked:
        return {"names": [], "results": [], "note": "No Methods text matches" if ready() else "Still indexing"}
    ids = list(picked)[:160]
    prow = {r["id"]: r for r in db.q(
        f"SELECT id, item_id, page, heading, text FROM passages WHERE id IN ({','.join('?' * len(ids))})", ids)}
    ids = [i for i in ids if i in prow]
    if state.get("rerank"):
        sc = _reranker().score(query, [prow[i]["text"] for i in ids])
        score = {i: 0.75 * _claim_score(sc[n]) + 0.25 * _meaning_score(picked[i]) for n, i in enumerate(ids)}
    else:
        score = {i: _meaning_score(picked[i]) for i in ids}
    ql = query.lower()
    for i in ids:                                       # a matching heading is the method by name
        if prow[i]["heading"] and ql in prow[i]["heading"].lower():
            score[i] += 0.5
    per_item = {}
    out = []
    for i in sorted(ids, key=lambda x: -score[x]):
        p = prow[i]
        if per_item.get(p["item_id"], 0) >= 2:
            continue
        per_item[p["item_id"]] = per_item.get(p["item_id"], 0) + 1
        it = db.get_item(p["item_id"], full=False)
        if not it:
            continue
        out.append({"id": p["item_id"], "label": f"{author_part(it['authors']).replace('Unknown', '')} {it.get('year', '')}".strip(),
                    "title": re.sub(r"<[^>]+>", "", it.get("title", "")), "year": it.get("year", ""),
                    "labs": "; ".join(lab_names.get(p["item_id"], [])), "heading": p["heading"] or "",
                    "page": p["page"], "text": p["text"], "score": round(score[i], 3)})
        if len(out) >= k:
            break
    if out:                                             # drop the tail that is far below the best
        floor = max(0.25, 0.45 * out[0]["score"])
        out = [x for x in out if x["score"] >= floor] or out[:1]
    return {"names": [], "results": out}


# ---------------------------------------------------------------- online

def suggest_online(text: str, k=12, mode="best", lab=None, exclude_reviews=False) -> dict:
    from .db import find_duplicate
    kws = keywords(text, 6)
    if not kws:
        return {"results": [], "keywords": []}
    pi = ""
    if lab:
        r = db.q1("SELECT coalesce(nullif(custom_name,''), name) AS n FROM labs WHERE id=?", (lab,))
        if r and r["n"]:
            pi = re.split(r"[,(]", r["n"])[0].strip()
    found, order = {}, []

    def add(rec, src):
        key = (rec.get("doi") or "").lower() or ("pmid:" + rec.get("pmid", "")) or rec.get("title", "").lower()
        if not key:
            return
        if key in found:
            found[key]["sources"].add(src)
            for f in ("oa_pdf", "pmcid", "oa_id", "pmid", "doi"):
                if not found[key].get(f) and rec.get(f):
                    found[key][f] = rec[f]
            found[key]["review"] = found[key].get("review") or rec.get("review", False)
            return
        rec["sources"] = {src}
        found[key] = rec
        order.append(key)

    # PubMed: all key terms, then fewer if that finds too little
    extra = []
    if pi:
        extra.append(pi + "[au]")
    if mode == "latest":
        extra.append('("last 5 years"[dp])')
    if exclude_reviews:
        extra.append("NOT review[pt]")
    for terms in (kws, keywords(text, 4), keywords(text, 3)):
        try:
            q = " AND ".join(terms + [e for e in extra if not e.startswith("NOT")])
            if exclude_reviews:
                q += " NOT review[pt]"
            pm = metadata.pubmed_search(q, retmax=10, sort="date" if mode == "latest" else "relevance")
        except metadata.NetworkError:
            pm = []
        for r in pm:
            add(r, "PubMed")
        if len(pm) >= 5:
            break
    try:
        for w in metadata.openalex_search(" ".join(kws + ([pi] if pi else [])), per_page=10,
                                          latest=(mode == "latest"), exclude_reviews=exclude_reviews):
            add({"doi": w["doi"], "title": w["title"], "year": w["year"], "journal": w["journal"],
                 "authors": _short(w.get("authorships", [])), "oa_id": w["oa_id"], "oa_pdf": w.get("oa_pdf", ""),
                 "pmid": w.get("pmid", ""), "pmcid": w.get("pmcid", ""), "review": w.get("review", False)}, "OpenAlex")
    except metadata.NetworkError:
        pass
    out = []
    for key in sorted(order, key=lambda k_: -len(found[k_]["sources"])):
        r = found[key]
        # papers already in the library are kept and marked, not hidden
        r["item_id"] = find_duplicate(doi=r.get("doi", ""), pmid=r.get("pmid", ""))
        r["review"] = bool(r.get("review")) or is_review(
            {"title": r.get("title", ""), "journal": r.get("journal", ""), "journal_abbr": ""})
        if exclude_reviews and r["review"]:
            continue
        r["sources"] = sorted(r["sources"])
        out.append(r)
        if len(out) >= k:
            break
    if mode == "latest":
        out.sort(key=lambda r: -(int(r["year"]) if str(r.get("year") or "").isdigit() else 0))
    elif mode == "original":
        out.sort(key=lambda r: (r.get("review", False),
                                int(r["year"]) if str(r.get("year") or "").isdigit() else 9999))
    return {"results": out, "keywords": kws + ([pi] if pi else [])}


def _short(auths):
    from .labs import split_display
    names = [split_display(a["name"])[0] for a in auths]
    if not names:
        return ""
    return names[0] + (" et al." if len(names) > 2 else (" and " + names[1] if len(names) == 2 else ""))


def add_and_get(d: dict) -> dict:
    """Put a suggested outside paper in the library (with its free PDF when there is one)."""
    from . import references, library
    from .db import find_duplicate
    doi, pmid = d.get("doi", ""), d.get("pmid", "")
    if not doi and not pmid and not d.get("oa_id") and d.get("ref_text"):
        # known only as the printed reference: look it up first
        doi = references.match_reference(d["ref_text"]).get("doi", "")
        if not doi:
            return {"status": "not_found"}
    dup = find_duplicate(doi=doi, pmid=pmid)
    if dup:
        return {"status": "in_library", "item_id": dup}
    if d.get("oa_pdf") or d.get("pmcid"):
        res = references.download(doi, d.get("oa_id", ""), d.get("oa_pdf", ""), d.get("pmcid", ""))
        if res.get("item_id"):
            return res
    rec = metadata.crossref_by_doi(doi) if doi else None
    if not rec and pmid:
        pm = metadata.pubmed_fetch(pmid)
        if pm and pm.get("doi"):
            rec = metadata.crossref_by_doi(pm["doi"])
    if not rec:
        rec = {k: d.get(k, "") for k in ("title", "year", "journal", "doi", "pmid")}
        rec["date"] = rec.get("year", "")
        if d.get("authors"):
            rec["authors"] = [{"literal": d["authors"]}]
    rec.update(inbox=1, source="suggested for a manuscript")
    item_id = db.create_item(rec)
    db.reindex(item_id)
    library.jobs.put(("complete", item_id))
    return {"status": "added_without_pdf", "item_id": item_id}
