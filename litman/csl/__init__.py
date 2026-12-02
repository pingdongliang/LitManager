"""Citation formatting with citeproc-js (the CSL processor Zotero uses), run in Qt's JavaScript engine.

All calls go through one worker thread that owns the JS engine.
"""
import json
import queue
import re
import threading
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from .. import config, db

HERE = Path(__file__).resolve().parent
BUNDLED = HERE / "styles"


def user_styles_dir() -> Path:
    d = config.DATA_DIR / "styles"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- styles

def _style_path(style_id: str) -> Path | None:
    style_id = re.sub(r"[^a-z0-9\-]", "", style_id.lower())
    for d in (user_styles_dir(), BUNDLED):
        p = d / f"{style_id}.csl"
        if p.exists():
            return p
    return None


def style_info(path: Path) -> dict:
    head = path.read_text(encoding="utf-8", errors="ignore")[:6000]
    title = re.search(r"<title>([^<]*)</title>", head)
    parent = re.search(r'<link[^>]*rel="independent-parent"[^>]*>', head)
    href = re.search(r'href="([^"]+)"', parent.group(0)).group(1) if parent else ""
    cls = re.search(r'class="(note|in-text)"', head)
    fmt = re.search(r'citation-format="([^"]+)"', head)
    return {"id": path.stem, "title": _unescape(title.group(1)) if title else path.stem,
            "parent": href.rstrip("/").rsplit("/", 1)[-1] if href else "",
            "class": cls.group(1) if cls else "in-text", "format": fmt.group(1) if fmt else ""}


def _unescape(s):
    import html
    return html.unescape(s)


def installed_styles() -> list[dict]:
    seen, out = set(), []
    for d in (user_styles_dir(), BUNDLED):
        for p in sorted(d.glob("*.csl")):
            if p.stem in seen:
                continue
            seen.add(p.stem)
            info = style_info(p)
            # parents that are only there for dependents are listed too: they are real styles
            out.append(info)
    out.sort(key=lambda s: s["title"].lower())
    return out


def load_style_xml(style_id: str) -> str:
    p = _style_path(style_id)
    if not p:
        install_style(style_id)
        p = _style_path(style_id)
    if not p:
        raise ValueError(f"Citation style not found: {style_id}")
    info = style_info(p)
    if info["parent"]:
        return load_style_xml(info["parent"])
    return p.read_text(encoding="utf-8")


_index = {"t": 0, "rows": []}


def style_index() -> list[dict]:
    """All styles in the Zotero style repository (about 10,000), cached for a week."""
    cache = user_styles_dir() / "_index.json"
    if not _index["rows"]:
        if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
            _index["rows"] = json.loads(cache.read_text(encoding="utf-8"))
        else:
            req = urllib.request.Request("https://www.zotero.org/styles-files/styles.json",
                                         headers={"User-Agent": "LitManager/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read())
            rows = [{"id": s["name"], "title": s.get("title", s["name"]), "dependent": bool(s.get("dependent"))}
                    for s in data]
            cache.write_text(json.dumps(rows), encoding="utf-8")
            _index["rows"] = rows
    return _index["rows"]


def search_styles(q: str, limit=60) -> list[dict]:
    words = [w for w in re.split(r"\s+", q.lower().strip()) if w]
    if not words:
        return []
    inst = {s["id"] for s in installed_styles()}
    hits = []
    for s in style_index():
        hay = (s["title"] + " " + s["id"]).lower()
        if all(w in hay for w in words):
            hits.append(s | {"installed": s["id"] in inst})
    hits.sort(key=lambda s: (not s["title"].lower().startswith(words[0]), len(s["title"])))
    return hits[:limit]


def install_style(style_id: str) -> dict:
    style_id = re.sub(r"[^a-z0-9\-]", "", style_id.lower())
    req = urllib.request.Request(f"https://www.zotero.org/styles/{style_id}", headers={"User-Agent": "LitManager/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        xml = r.read().decode("utf-8")
    if "<style" not in xml:
        raise ValueError("Not a CSL style")
    p = user_styles_dir() / f"{style_id}.csl"
    p.write_text(xml, encoding="utf-8")
    info = style_info(p)
    if info["parent"] and not _style_path(info["parent"]):
        install_style(info["parent"])
    return info


# ---------------------------------------------------------------- HTML -> runs for Word

class _Runs(HTMLParser):
    """Turn citeproc-js HTML into text runs with simple formatting flags."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.runs, self.stack = [], [{}]

    def _push(self, **kw):
        st = dict(self.stack[-1])
        st.update(kw)
        self.stack.append(st)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        style = (a.get("style") or "").replace(" ", "").lower()
        if tag in ("i", "em"):
            self._push(i=1)
        elif tag in ("b", "strong"):
            self._push(b=1)
        elif tag == "sup":
            self._push(sup=1)
        elif tag == "sub":
            self._push(sub=1)
        elif tag == "span":
            kw = {}
            if "font-style:italic" in style:
                kw["i"] = 1
            if "font-style:normal" in style:
                kw["i"] = 0
            if "font-weight:bold" in style:
                kw["b"] = 1
            if "font-weight:normal" in style:
                kw["b"] = 0
            if "font-variant:small-caps" in style:
                kw["sc"] = 1
            if "text-decoration:underline" in style:
                kw["u"] = 1
            if "vertical-align:sup" in style:
                kw["sup"] = 1
            self._push(**kw)
        elif tag == "div":
            cls = a.get("class", "")
            self._push(div=cls)
        else:
            self._push()

    def handle_endtag(self, tag):
        top = self.stack.pop() if len(self.stack) > 1 else {}
        if tag == "div" and top.get("div") == "csl-left-margin":
            self._text("\t")

    def handle_data(self, data):
        data = re.sub(r"\s+", " ", data)
        if data.strip() or (data and self.runs):
            self._text(data)

    def _text(self, t):
        st = self.stack[-1]
        fmt = {k: st[k] for k in ("i", "b", "sup", "sub", "sc", "u") if st.get(k)}
        if self.runs and {k: v for k, v in self.runs[-1].items() if k != "t"} == fmt:
            self.runs[-1]["t"] += t
        else:
            self.runs.append({"t": t, **fmt})


def html_runs(html: str) -> list[dict]:
    p = _Runs()
    p.feed(html or "")
    runs = p.runs
    if runs:
        runs[0]["t"] = runs[0]["t"].lstrip(" ")
        runs[-1]["t"] = runs[-1]["t"].rstrip(" ")
    return [r for r in runs if r["t"]]


def runs_text(runs):
    return "".join(r["t"] for r in runs)


# ---------------------------------------------------------------- JS engine thread

_q: "queue.Queue" = queue.Queue()
_started = threading.Lock()
_thread = None


def _ensure_thread():
    global _thread
    with _started:
        if _thread is None:
            _thread = threading.Thread(target=_engine_loop, daemon=True, name="citeproc")
            _thread.start()


def _call(kind, payload, timeout=120):
    _ensure_thread()
    box = {"ev": threading.Event()}
    _q.put((kind, payload, box))
    if not box["ev"].wait(timeout):
        raise TimeoutError("Citation formatting timed out")
    if "error" in box:
        raise RuntimeError(box["error"])
    return box["result"]


_JS_SETUP = r"""
var LM = {
  items: {},
  locales: {},
  engines: {},
  sys: {
    retrieveLocale: function (lang) { return LM.locales[lang] || LM.locales["en-US"]; },
    retrieveItem: function (id) { return LM.items[id]; }
  },
  render: function (req) {
    req = JSON.parse(req);
    for (var k in req.items) { LM.items[k] = req.items[k]; }
    var key = req.style;
    var eng = LM.engines[key];
    if (!eng) {
      eng = new CSL.Engine(LM.sys, CSL.parseXml(req.styleXml), "en-US", true);
      LM.engines[key] = eng;
    }
    eng.opt.development_extensions.wrap_url_and_doi = false;
    eng.setOutputFormat("html");
    var cits = req.citations.map(function (c, i) {
      var props = { noteIndex: c.noteIndex || 0 };
      if (c.unsorted) props.unsorted = true;      // keep the order given (by year, or the writer's own)
      return { citationID: c.id, citationItems: c.items, properties: props };
    });
    var res = eng.rebuildProcessorState(cits, "html", []);
    var out = { citations: {}, bibliography: null };
    for (var i = 0; i < res.length; i++) { out.citations[res[i][0]] = res[i][2]; }
    if (req.bibliography && eng.bibliography && eng.bibliography.tokens.length) {
      var bib = eng.makeBibliography();
      if (bib) { out.bibliography = { params: bib[0], entries: bib[1] }; }
    } else if (req.bibliography) {
      out.bibliography = { params: {}, entries: [], none: true };
    }
    return JSON.stringify(out);
  }
};
"""


def _engine_loop():
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtQml import QJSEngine, QJSValue
    if QCoreApplication.instance() is None:  # service started without the window
        _engine_loop.app = QCoreApplication([])
    js = QJSEngine()
    src = (HERE / "citeproc.js").read_text(encoding="utf-8")
    # citeproc_commonjs.js ends with module.exports = CSL; give it a module object
    r = js.evaluate("var module = {exports: {}}; var exports = module.exports;\n" + src + "\nvar CSL = module.exports;")
    if r.isError():
        raise RuntimeError("citeproc load failed: " + r.toString())
    r = js.evaluate(_JS_SETUP)
    loc = (HERE / "locales-en-US.xml").read_text(encoding="utf-8")
    js.globalObject().setProperty("_locxml", QJSValue(loc))
    r = js.evaluate('LM.locales["en-US"] = CSL.parseXml(_locxml);')
    if r.isError():
        raise RuntimeError("locale load failed: " + r.toString())
    styles = {}
    while True:
        kind, payload, box = _q.get()
        try:
            if kind == "render":
                style_id = payload["style"]
                if style_id not in styles:
                    styles[style_id] = load_style_xml(style_id)
                payload["styleXml"] = styles[style_id]
                fn = js.globalObject().property("LM").property("render")
                arg = [QJSValue(json.dumps(payload))]
                res = fn.call(arg)
                if res.isError():
                    # a broken engine state: drop it and retry once with a fresh engine
                    js.evaluate(f'delete LM.engines[{json.dumps(style_id)}];')
                    res = fn.call(arg)
                    if res.isError():
                        raise RuntimeError(res.toString())
                box["result"] = json.loads(res.toString())
            elif kind == "reset_style":
                styles.pop(payload, None)
                js.evaluate(f'delete LM.engines[{json.dumps(payload)}];')
                box["result"] = True
        except Exception as e:
            box["error"] = str(e)
        finally:
            box["ev"].set()


# ---------------------------------------------------------------- rendering a document

def _item_data(cit_item: dict) -> tuple[str, dict]:
    """CSL data for one cited item: from the library when we have it, else what the document carries."""
    from ..exporters import csl_item
    lib_id = cit_item.get("id")
    if isinstance(lib_id, int) or (isinstance(lib_id, str) and lib_id.isdigit()):
        it = db.get_item(int(lib_id))
        if it:
            d = csl_item(it)
            return d["id"], d
    data = dict(cit_item.get("itemData") or {})
    key = "doc-" + re.sub(r"[^A-Za-z0-9]", "", (data.get("DOI") or data.get("title") or json.dumps(data))[:60])
    data["id"] = key
    return key, data


_numeric_cache = {}


def is_numeric(style: str) -> bool:
    """Numbered styles ([1-3], superscripts) keep their numbers in order."""
    if style not in _numeric_cache:
        try:
            xml = load_style_xml(style)
            cit = re.search(r"<citation\b.*?</citation>", xml, re.S)
            _numeric_cache[style] = bool(cit and "citation-number" in cit.group(0))
        except Exception:
            _numeric_cache[style] = False
    return _numeric_cache[style]


def _year_key(it):
    d = _item_data(it)[1] or {}
    try:
        year = int(((d.get("issued") or {}).get("date-parts") or [[9999]])[0][0])
    except (TypeError, ValueError, IndexError):
        year = 9999
    au = d.get("author") or [{}]
    name = (au[0].get("family") or au[0].get("literal") or "").lower() if au else ""
    return (year, name)


def render(style: str, citations: list[dict], bibliography: bool = True) -> dict:
    """citations: [{id, items:[{id, locator, label, prefix, suffix, itemData}], noteIndex, order}]

    Papers in a citation are ordered oldest first (then by author); order "manual" keeps the writer's order.
    Numbered styles keep number order unless the order is manual.
    """
    items, js_cits, item_data_out = {}, [], {}
    numeric = is_numeric(style)
    for c in citations:
        ci = []
        manual = c.get("order") == "manual"
        src = list(c.get("items", []))
        if not manual and not numeric:
            src.sort(key=_year_key)
        for it in src:
            key, data = _item_data(it)
            items[key] = data
            item_data_out[str(it.get("id"))] = {k: v for k, v in data.items() if k != "id"}
            entry = {"id": key}
            for k in ("locator", "label", "prefix", "suffix"):
                if it.get(k):
                    entry[k] = it[k]
            if it.get("suppress_author"):
                entry["suppress-author"] = True
            ci.append(entry)
        if ci:
            js_cits.append({"id": c["id"], "items": ci, "noteIndex": c.get("noteIndex", 0),
                            "unsorted": manual or not numeric})
    res = _call("render", {"style": style, "items": items, "citations": js_cits, "bibliography": bibliography})
    out = {"citations": {}, "bibliography": None, "itemData": item_data_out}
    for cid, html in res["citations"].items():
        runs = html_runs(html)
        out["citations"][cid] = {"runs": runs, "text": runs_text(runs)}
    if res.get("bibliography"):
        b = res["bibliography"]
        p = b.get("params") or {}
        out["bibliography"] = {
            "entries": [html_runs(e) for e in b.get("entries", [])],
            "hanging_indent": bool(p.get("hangingindent")),
            "second_field_align": p.get("second-field-align") or "",
            "line_spacing": p.get("linespacing") or 1,
            "entry_spacing": p.get("entryspacing") or 1,
        }
    return out
