// Citations in a Word document: ADDIN fields whose code holds the cited items as JSON and whose
// result is the formatted citation. Works through Word's object model with late binding.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using Microsoft.Win32;

namespace LitManager.Word
{
    public class CiteField
    {
        public dynamic Field;
        public string Kind;                      // "cite" | "bib"
        public Dictionary<string, object> Data;  // cite: {id, items:[...]}
        public int Position;
        public int NoteIndex;
        public string Code;
    }

    public static class Citations
    {
        public const string CITE = "LITMAN_CITE";
        public const string BIBL = "LITMAN_BIBL";
        const int wdFieldEmpty = -1;
        static readonly object Missing = Type.Missing;

        // ------------------------------------------------------------ settings stored in the document
        public static string GetVar(dynamic doc, string name)
        {
            try { return (string)doc.Variables.Item(name).Value; } catch { return null; }
        }

        public static void SetVar(dynamic doc, string name, string value)
        {
            try { doc.Variables.Item(name).Value = value; }
            catch { doc.Variables.Add(name, value); }
        }

        public static string GetStyle(dynamic doc)
        {
            try
            {
                string p = GetVar(doc, "LITMAN_PREFS");
                if (!string.IsNullOrEmpty(p))
                {
                    var d = Api.D(Api.FromJson(p));
                    string s = Api.S(d, "style");
                    if (s != "") return s;
                }
            }
            catch { }
            return Registry.GetValue(@"HKEY_CURRENT_USER\Software\LitManager", "LastStyle", "cell") as string ?? "cell";
        }

        public static void SetStyle(dynamic doc, string style)
        {
            SetVar(doc, "LITMAN_PREFS", Api.ToJson(new Dictionary<string, object> { { "style", style } }));
            try { Registry.SetValue(@"HKEY_CURRENT_USER\Software\LitManager", "LastStyle", style); } catch { }
        }

        // ------------------------------------------------------------ finding citation fields
        static string JsonPart(string code)
        {
            int a = code.IndexOf('{'), b = code.LastIndexOf('}');
            return a >= 0 && b > a ? code.Substring(a, b - a + 1) : "{}";
        }

        static void AddFrom(dynamic fields, int noteIndex, int notePos, List<CiteField> outList)
        {
            int n = fields.Count;
            for (int i = 1; i <= n; i++)
            {
                dynamic f = fields.Item(i);
                string code;
                try { code = (string)f.Code.Text; } catch { continue; }
                if (code == null) continue;
                string kind = code.Contains(CITE) ? "cite" : code.Contains(BIBL) ? "bib" : null;
                if (kind == null) continue;
                var cf = new CiteField { Field = f, Kind = kind, Code = code, NoteIndex = noteIndex };
                cf.Position = noteIndex > 0 ? notePos : (int)f.Code.Start;
                if (kind == "cite")
                {
                    try { cf.Data = Api.D(Api.FromJson(JsonPart(code))); } catch { cf.Data = new Dictionary<string, object>(); }
                }
                outList.Add(cf);
            }
        }

        public static List<CiteField> Collect(dynamic doc)
        {
            var list = new List<CiteField>();
            AddFrom(doc.Fields, 0, 0, list);
            try
            {
                int nf = doc.Footnotes.Count;
                for (int i = 1; i <= nf; i++)
                {
                    dynamic fn = doc.Footnotes.Item(i);
                    AddFrom(fn.Range.Fields, i, (int)fn.Reference.Start, list);
                }
            }
            catch { }
            return list.OrderBy(c => c.Position).ToList();
        }

        public static CiteField FieldAtSelection(dynamic app)
        {
            dynamic doc = app.ActiveDocument;
            int s = app.Selection.Start;
            foreach (CiteField cf in (List<CiteField>)Collect(doc))
            {
                if (cf.Kind != "cite") continue;
                try
                {
                    int a = cf.Field.Code.Start - 1, b = cf.Field.Result.End + 1;
                    if (s >= a && s <= b) return cf;
                }
                catch { }
            }
            return null;
        }

        // ------------------------------------------------------------ writing formatted text
        static void Plain(dynamic font)
        {
            font.Italic = false;
            font.Bold = false;
            font.Superscript = false;
            font.Subscript = false;
            font.SmallCaps = false;
            font.Underline = 0;
        }

        static void ApplyRun(dynamic rng, Dictionary<string, object> run)
        {
            if (run.ContainsKey("i")) rng.Font.Italic = true;
            if (run.ContainsKey("b")) rng.Font.Bold = true;
            if (run.ContainsKey("sup")) rng.Font.Superscript = true;
            if (run.ContainsKey("sub")) rng.Font.Subscript = true;
            if (run.ContainsKey("sc")) rng.Font.SmallCaps = true;
            if (run.ContainsKey("u")) rng.Font.Underline = 1;
        }

        static string RunsText(object[] runs)
        {
            var sb = new System.Text.StringBuilder();
            foreach (var r in runs) sb.Append(Api.S(Api.D(r), "t"));
            return sb.ToString();
        }

        static void WriteRuns(dynamic doc, dynamic field, List<object[]> paragraphs)
        {
            string text = string.Join("\r", paragraphs.Select(p => RunsText(p)));
            dynamic res = field.Result;
            res.Text = text;
            res = field.Result;
            Plain(res.Font);
            int pos = (int)res.Start;
            for (int pi = 0; pi < paragraphs.Count; pi++)
            {
                foreach (var ro in paragraphs[pi])
                {
                    var run = Api.D(ro);
                    string t = Api.S(run, "t");
                    if (run.Count > 1 && t.Length > 0)
                        ApplyRun(doc.Range(pos, pos + t.Length), run);
                    pos += t.Length;
                }
                pos += 1; // paragraph mark
            }
        }

        // ------------------------------------------------------------ inserting
        public static string NewId()
        {
            return Guid.NewGuid().ToString("N").Substring(0, 10);
        }

        /// <param name="order">"manual" keeps the papers in the writer's order; otherwise they are ordered by year</param>
        public static string CiteCode(string id, List<Dictionary<string, object>> items, string order = "")
        {
            var d = new Dictionary<string, object> { { "id", id }, { "items", items } };
            if (order == "manual") d["order"] = "manual";
            return " ADDIN " + CITE + " " + Api.ToJson(d) + " ";
        }

        /// <summary>
        /// Create a field at the cursor. A QUOTE field is made first because it gets a proper result
        /// section; its code is then replaced by ours. (An ADDIN field made directly has no result,
        /// and text written to it can end up visible.)
        /// </summary>
        static dynamic NewField(dynamic app, dynamic doc, string code, string placeholder)
        {
            dynamic sel = app.Selection;
            if ((int)sel.Start != (int)sel.End) sel.Collapse(0);
            dynamic field = doc.Fields.Add(sel.Range, 35, "\"" + placeholder + "\"", false);
            try
            {
                field.Code.Text = code;
                string res = (string)field.Result.Text;
                string back = (string)field.Code.Text;
                if (res == null || res.Contains("LITMAN_") || back == null || !back.Contains("LITMAN_"))
                    throw new InvalidOperationException();
            }
            catch
            {
                try { field.Delete(); } catch { }
                throw new ApiException("Word did not accept the citation field. Please tell me which Word version you use.");
            }
            try { doc.ActiveWindow.View.ShowFieldCodes = false; } catch { }
            return field;
        }

        static int FieldStart(CiteField cf) { return (int)cf.Field.Code.Start - 1; }
        static int FieldEnd(CiteField cf) { return (int)cf.Field.Result.End + 1; }

        static List<Dictionary<string, object>> MergeItems(List<Dictionary<string, object>> a, List<Dictionary<string, object>> b)
        {
            var outList = new List<Dictionary<string, object>>(a);
            var seen = new HashSet<string>();
            foreach (var x in a) seen.Add(Api.S(x, "id"));
            foreach (var x in b) if (seen.Add(Api.S(x, "id"))) outList.Add(x);
            return outList;
        }

        static bool Overlap(int a0, int a1, int b0, int b1) { return a0 < b1 && b0 < a1; }

        /// <summary>A new citation must not go inside another field (e.g. at the end of a Zotero citation's text).</summary>
        static int OutsideFields(dynamic doc, int pos)
        {
            int n = doc.Fields.Count;
            for (int i = 1; i <= n; i++)
            {
                try
                {
                    dynamic f = doc.Fields.Item(i);
                    int a = (int)f.Code.Start - 1, b = (int)f.Result.End + 1;
                    if (pos > a && pos < b) return b;
                }
                catch { }
            }
            return pos;
        }

        /// <summary>True when only a space or two separates positions a and b (a ≤ b).</summary>
        static bool OnlySpace(dynamic doc, int a, int b)
        {
            if (b < a) return false;
            if (b == a) return true;
            if (b - a > 2) return false;
            try
            {
                string t = (string)doc.Range(a, b).Text;
                return t != null && t.Trim(' ', '\u00a0', '\t') == "";
            }
            catch { return false; }
        }

        /// <summary>The cursor is in a citation, or right next to it with at most a space between.</summary>
        static bool Near(dynamic doc, int pos, int a, int b)
        {
            if (pos >= a && pos <= b) return true;
            if (pos > b) return OnlySpace(doc, b, pos);
            return OnlySpace(doc, pos, a);
        }

        /// <summary>Citations right next to each other (nothing or only a space between) become one citation (1–3, not 123).</summary>
        static void MergeAdjacent(dynamic doc)
        {
            List<CiteField> all = Collect(doc);
            List<CiteField> cites = all.Where(c => c.Kind == "cite" && c.NoteIndex == 0).ToList();
            for (int i = cites.Count - 1; i > 0; i--)
            {
                CiteField prev = cites[i - 1], cur = cites[i];
                int end, start, pstart;
                try { end = FieldEnd(prev); start = FieldStart(cur); pstart = FieldStart(prev); } catch { continue; }
                bool nested = start > pstart && start < end;          // one citation ended up inside the other
                if (!nested && !OnlySpace(doc, end, start)) continue;
                var items = MergeItems(ItemList(prev.Data), ItemList(cur.Data));
                string id = Api.S(prev.Data, "id");
                cur.Field.Delete();
                if (!nested && start > end) { try { doc.Range(end, start).Delete(); } catch { } }
                string order = Api.S(prev.Data, "order") == "manual" || Api.S(cur.Data, "order") == "manual" ? "manual" : "";
                prev.Field.Code.Text = CiteCode(id == "" ? NewId() : id, items, order);
                if (order != "") prev.Data["order"] = order;
                prev.Data["items"] = items;
            }
        }

        // ------------------------------------------------------------ Zotero / EndNote citations next to ours
        static bool IsForeignCite(string code)
        {
            if (code == null || code.Contains("LITMAN_")) return false;
            if (code.Contains("ZOTERO_ITEM") || code.Contains("CSL_CITATION")) return true;
            return code.Contains("EN.CITE") && !code.TrimStart().StartsWith("ADDIN EN.CITE.DATA");
        }

        /// <summary>Turn one Zotero/EndNote citation into a LitManager citation. False when it could not be read.</summary>
        static bool ConvertOne(dynamic f)
        {
            string code = (string)f.Code.Text;
            bool en = code.Contains("EN.CITE");
            var resp = Api.D(Api.Post("/api/cite/convert", new Dictionary<string, object> {
                { "code", code }, { "data", en ? FieldData(f) : "" } }));
            if (Api.S(resp, "kind") != "cite") return false;
            var items = new List<Dictionary<string, object>>();
            foreach (var o in Api.A(resp["items"])) items.Add(Api.D(o));
            if (items.Count == 0) return false;
            f.Code.Text = CiteCode(NewId(), items);
            return true;
        }

        /// <summary>Body-text citation fields of other programs, with their start and end.</summary>
        static List<Tuple<dynamic, int, int>> ForeignCites(dynamic doc)
        {
            var list = new List<Tuple<dynamic, int, int>>();
            int n = doc.Fields.Count;
            for (int i = 1; i <= n; i++)
            {
                dynamic f = doc.Fields.Item(i);
                try
                {
                    if (!IsForeignCite((string)f.Code.Text)) continue;
                    list.Add(new Tuple<dynamic, int, int>(f, (int)f.Code.Start - 1, (int)f.Result.End + 1));   // not Tuple.Create: fails at run time with a COM object
                }
                catch { }
            }
            return list;
        }

        /// <summary>A Zotero/EndNote citation at (or a space away from) the cursor becomes ours, so the two can merge.</summary>
        static void ConvertForeignAt(dynamic doc, int pos)
        {
            foreach (var t in ForeignCites(doc))
            {
                if (Near(doc, pos, t.Item2, t.Item3))
                {
                    try { ConvertOne(t.Item1); } catch { }
                    return;
                }
            }
        }

        /// <summary>Zotero/EndNote citations sitting right next to one of ours become ours (then they merge).</summary>
        static void ConvertForeignNextToOurs(dynamic doc)
        {
            var foreign = ForeignCites(doc);
            if (foreign.Count == 0) return;
            var ours = new List<int[]>();
            foreach (CiteField cf in (List<CiteField>)Collect(doc))
            {
                if (cf.Kind != "cite" || cf.NoteIndex != 0) continue;
                try { ours.Add(new[] { FieldStart(cf), FieldEnd(cf) }); } catch { }
            }
            foreach (var t in foreign)
            {
                int ts = t.Item2, te = t.Item3;
                if (ours.Any(o => Overlap(o[0], o[1], ts, te) || (bool)OnlySpace(doc, te, o[0]) || (bool)OnlySpace(doc, o[1], ts)))
                {
                    try { ConvertOne(t.Item1); } catch { }
                }
            }
        }

        public static string LastConvertError = "";

        /// <summary>
        /// Merge every group of neighbouring citations (nothing or a space between), converting Zotero/EndNote
        /// ones in such a group first. Returns (citations removed by merging, fields that could not be converted).
        /// </summary>
        public static int[] MergeAll(dynamic app, dynamic doc)
        {
            LastConvertError = "";
            int failed = 0;
            List<Tuple<dynamic, int, int>> foreign = ForeignCites(doc);
            var spans = new List<int[]>();
            foreach (CiteField cf in (List<CiteField>)Collect(doc))
            {
                if (cf.Kind != "cite" || cf.NoteIndex != 0) continue;
                try { spans.Add(new[] { FieldStart(cf), FieldEnd(cf) }); } catch { }
            }
            foreach (var t in foreign) spans.Add(new[] { t.Item2, t.Item3 });
            foreach (var t in foreign)
            {
                bool next = false;
                foreach (var o in spans)
                {
                    if (o[0] == t.Item2) continue;
                    if (Overlap(o[0], o[1], t.Item2, t.Item3) ||
                        (bool)OnlySpace(doc, t.Item3, o[0]) || (bool)OnlySpace(doc, o[1], t.Item2)) { next = true; break; }
                }
                if (!next) continue;
                try
                {
                    if (!ConvertOne(t.Item1)) { failed++; LastConvertError = "LitManager could not read the Zotero/EndNote field."; }
                }
                catch (Exception e) { failed++; LastConvertError = e.Message; }
            }
            int before = ((List<CiteField>)Collect(doc)).Count(c => c.Kind == "cite");
            Refresh(app, doc);
            int after = ((List<CiteField>)Collect(doc)).Count(c => c.Kind == "cite");
            return new[] { before - after, failed };
        }

        /// <summary>"word (Smith 2020)", not "word(Smith 2020)".</summary>
        static void SpaceBefore(dynamic doc, CiteField cf, string text)
        {
            if (cf.NoteIndex != 0 || string.IsNullOrEmpty(text)) return;
            char first = text[0];
            if (first != '(' && first != '[') return;
            int fs;
            try { fs = FieldStart(cf); } catch { return; }
            if (fs <= 0) return;
            string before;
            try { before = (string)doc.Range(fs - 1, fs).Text; } catch { return; }
            if (string.IsNullOrEmpty(before)) return;
            char c = before[0];
            if (char.IsWhiteSpace(c) || "([{\"'“‘/\u2013\u2014-\r\n\a\v\f\u00a0".IndexOf(c) >= 0) return;
            try { doc.Range(fs, fs).InsertBefore(" "); } catch { }
        }

        public static void Insert(dynamic app, List<Dictionary<string, object>> items)
        {
            dynamic doc = app.ActiveDocument;
            // inserting at (or a space away from) a citation adds to that citation
            int pos = (int)app.Selection.Start;
            if ((int)app.Selection.End == pos)
            {
                try { ConvertForeignAt(doc, pos); } catch { }
                foreach (CiteField cf in (List<CiteField>)Collect(doc))
                {
                    if (cf.Kind != "cite" || cf.NoteIndex != 0) continue;
                    int a0, b0;
                    try { a0 = FieldStart(cf); b0 = FieldEnd(cf); } catch { continue; }
                    if (Near(doc, pos, a0, b0))
                    {
                        string id = Api.S(cf.Data, "id");
                        cf.Field.Code.Text = CiteCode(id == "" ? NewId() : id, MergeItems(ItemList(cf.Data), items), Api.S(cf.Data, "order"));
                        Refresh(app, doc);
                        try { int after = FieldEnd(cf); app.Selection.SetRange(after, after); } catch { }
                        return;
                    }
                }
            }
            try { app.UndoRecord.StartCustomRecord("Insert citation"); } catch { }
            try
            {
                int safe = OutsideFields(doc, (int)app.Selection.Start);
                if (safe != (int)app.Selection.Start) app.Selection.SetRange(safe, safe);
                dynamic field = NewField(app, doc, CiteCode(NewId(), items), "…");
                Refresh(app, doc);
                try
                {
                    int after = (int)field.Result.End + 1;
                    app.Selection.SetRange(after, after);
                }
                catch { }
            }
            finally { try { app.UndoRecord.EndCustomRecord(); } catch { } }
        }

        public static void Update(dynamic app, CiteField cf, List<Dictionary<string, object>> items, bool manual = false)
        {
            string id = Api.S(cf.Data, "id");
            if (id == "") id = NewId();
            if (items.Count == 0)
            {
                cf.Field.Delete();
            }
            else
            {
                cf.Field.Code.Text = CiteCode(id, items, manual ? "manual" : "");
            }
            Refresh(app, app.ActiveDocument);
        }

        public static void InsertBibliography(dynamic app)
        {
            dynamic doc = app.ActiveDocument;
            foreach (CiteField cf in (List<CiteField>)Collect(doc))
            {
                if (cf.Kind == "bib")
                {
                    Refresh(app, doc);
                    cf.Field.Result.Select();
                    return;
                }
            }
            NewField(app, doc, " ADDIN " + BIBL + " {} ", "Bibliography");
            Refresh(app, doc);
        }

        // ------------------------------------------------------------ refresh everything
        public static int Refresh(dynamic app, dynamic doc)
        {
            try { ConvertForeignNextToOurs(doc); } catch { }
            try { MergeAdjacent(doc); } catch { }
            List<CiteField> fields = Collect(doc);
            if (fields.Count == 0) return 0;
            string style = GetStyle(doc);
            var seen = new HashSet<string>();
            var cits = new List<object>();
            foreach (var cf in fields.Where(f => f.Kind == "cite"))
            {
                string id = Api.S(cf.Data, "id");
                if (id == "" || seen.Contains(id))
                {
                    // copied citations share an id: give the copy its own
                    id = NewId();
                    cf.Data["id"] = id;
                    cf.Field.Code.Text = CiteCode(id, ItemList(cf.Data), Api.S(cf.Data, "order"));
                }
                seen.Add(id);
                cits.Add(new Dictionary<string, object> { { "id", id }, { "items", cf.Data.ContainsKey("items") ? cf.Data["items"] : new object[0] }, { "noteIndex", cf.NoteIndex },
                    { "order", Api.S(cf.Data, "order") } });
            }
            bool hasBib = fields.Any(f => f.Kind == "bib");
            var resp = Api.D(Api.Post("/api/cite/render", new Dictionary<string, object> {
                { "style", style }, { "citations", cits }, { "bibliography", hasBib } }));
            var rc = Api.D(resp.ContainsKey("citations") ? resp["citations"] : null);
            var itemData = Api.D(resp.ContainsKey("itemData") ? resp["itemData"] : null);

            bool screen = app.ScreenUpdating;
            app.ScreenUpdating = false;
            bool ownUndo = false;
            try
            {
                if (!(bool)app.UndoRecord.IsRecordingCustomRecord) { app.UndoRecord.StartCustomRecord("Update citations"); ownUndo = true; }
            }
            catch { }
            try
            {
                foreach (var cf in fields)
                {
                    if (cf.Kind == "cite")
                    {
                        string id = Api.S(cf.Data, "id");
                        if (!rc.ContainsKey(id)) continue;
                        var c = Api.D(rc[id]);
                        var runs = Api.A(c["runs"]);
                        string text = Api.S(c, "text");
                        string current = "";
                        try { current = (string)cf.Field.Result.Text; } catch { }
                        if (current != text || HasFormatting(runs))
                            WriteRuns(doc, cf.Field, new List<object[]> { runs });
                        SpaceBefore(doc, cf, text);
                        // keep the embedded copy of each reference current (documents travel without the library)
                        var items = ItemList(cf.Data);
                        bool changed = false;
                        foreach (var it in items)
                        {
                            string key = Api.S(it, "id");
                            if (itemData.ContainsKey(key))
                            {
                                string a = Api.ToJson(it.ContainsKey("itemData") ? it["itemData"] : null), b = Api.ToJson(itemData[key]);
                                if (a != b) { it["itemData"] = itemData[key]; changed = true; }
                            }
                        }
                        if (changed) cf.Field.Code.Text = CiteCode(id, items, Api.S(cf.Data, "order"));
                    }
                    else
                    {
                        WriteBibliography(doc, cf.Field, Api.D(resp.ContainsKey("bibliography") ? resp["bibliography"] : null));
                    }
                }
            }
            finally
            {
                if (ownUndo) { try { app.UndoRecord.EndCustomRecord(); } catch { } }
                app.ScreenUpdating = screen;
                try { doc.ActiveWindow.View.ShowFieldCodes = false; } catch { }
            }
            return fields.Count;
        }

        static bool HasFormatting(object[] runs)
        {
            foreach (var r in runs) if (Api.D(r).Count > 1) return true;
            return false;
        }

        public static List<Dictionary<string, object>> ItemList(Dictionary<string, object> data)
        {
            var list = new List<Dictionary<string, object>>();
            if (data != null && data.ContainsKey("items"))
                foreach (var o in Api.A(data["items"])) list.Add(Api.D(o));
            return list;
        }

        static void WriteBibliography(dynamic doc, dynamic field, Dictionary<string, object> bib)
        {
            var entries = new List<object[]>();
            if (bib.ContainsKey("entries"))
                foreach (var e in Api.A(bib["entries"])) entries.Add(Api.A(e));
            if (entries.Count == 0)
            {
                field.Result.Text = "Bibliography (no citations yet)";
                return;
            }
            WriteRuns(doc, field, entries);
            dynamic pf = field.Result.ParagraphFormat;
            if (Convert.ToBoolean(bib.ContainsKey("hanging_indent") ? bib["hanging_indent"] : false))
            {
                pf.LeftIndent = 36f;
                pf.FirstLineIndent = -36f;
            }
            else if (Api.S(bib, "second_field_align") != "")
            {
                float w = 24f;
                pf.TabStops.ClearAll();
                pf.TabStops.Add(w);
                pf.LeftIndent = w;
                pf.FirstLineIndent = -w;
            }
            else
            {
                pf.LeftIndent = 0f;
                pf.FirstLineIndent = 0f;
            }
        }

        // ------------------------------------------------------------ other documents' citations
        static string FieldData(dynamic f)
        {
            var sb = new System.Text.StringBuilder();
            try { sb.Append((string)f.Data); } catch { }
            try
            {
                dynamic inner = f.Code.Fields;
                int n = inner.Count;
                for (int i = 1; i <= n; i++)
                {
                    try { sb.Append("\n").Append((string)inner.Item(i).Data); } catch { }
                }
            }
            catch { }
            return sb.ToString();
        }

        /// <summary>Convert Zotero, Mendeley and EndNote citations to LitManager ones. Returns (converted, skipped).</summary>
        public static int[] ConvertForeign(dynamic app, dynamic doc)
        {
            var targets = new List<dynamic>();
            int n = doc.Fields.Count;
            for (int i = 1; i <= n; i++) targets.Add(doc.Fields.Item(i));
            int done = 0, skipped = 0;
            app.ScreenUpdating = false;
            try
            {
                foreach (var f in targets)
                {
                    string code;
                    try { code = (string)f.Code.Text; } catch { continue; }   // removed with its parent
                    if (code == null || code.Contains("LITMAN_")) continue;
                    bool zot = code.Contains("ZOTERO_ITEM") || code.Contains("CSL_CITATION");
                    bool en = code.Contains("EN.CITE") && !code.TrimStart().StartsWith("ADDIN EN.CITE.DATA");
                    bool bib = code.Contains("ZOTERO_BIBL") || code.Contains("CSL_BIBLIOGRAPHY") || code.Contains("EN.REFLIST")
                               || code.Contains("Mendeley Bibliography");
                    if (!zot && !en && !bib) continue;
                    var resp = Api.D(Api.Post("/api/cite/convert", new Dictionary<string, object> {
                        { "code", code }, { "data", en ? FieldData(f) : "" } }));
                    string kind = Api.S(resp, "kind");
                    if (kind == "cite")
                    {
                        var items = new List<Dictionary<string, object>>();
                        foreach (var o in Api.A(resp["items"])) items.Add(Api.D(o));
                        f.Code.Text = CiteCode(NewId(), items);
                        done++;
                    }
                    else if (kind == "bib")
                    {
                        f.Code.Text = " ADDIN " + BIBL + " {} ";
                        done++;
                    }
                    else skipped++;
                }
            }
            finally { app.ScreenUpdating = true; }
            if (done > 0) Refresh(app, doc);
            return new[] { done, skipped };
        }

        /// <summary>Library ids of every paper already cited in this document.</summary>
        public static List<int> CitedItemIds(dynamic doc)
        {
            var ids = new List<int>();
            foreach (CiteField cf in (List<CiteField>)Collect(doc))
            {
                if (cf.Kind != "cite") continue;
                foreach (var it in ItemList(cf.Data))
                {
                    int id;
                    if (int.TryParse(Api.S(it, "id"), out id) && id > 0 && !ids.Contains(id)) ids.Add(id);
                }
            }
            return ids;
        }

        /// <summary>Turn all LitManager citations into plain text.</summary>
        public static int Unlink(dynamic doc)
        {
            List<CiteField> fields = Collect(doc);
            for (int i = fields.Count - 1; i >= 0; i--) fields[i].Field.Unlink();
            return fields.Count;
        }

        /// <summary>Save a copy of the document whose citations Zotero can read.</summary>
        public static string SaveZoteroCopy(dynamic app, dynamic doc)
        {
            string src = doc.FullName;
            if (string.IsNullOrEmpty((string)doc.Path)) throw new ApiException("Save the document first.");
            doc.Save();
            string dir = Path.GetDirectoryName(src), name = Path.GetFileNameWithoutExtension(src), ext = Path.GetExtension(src);
            string dst = Path.Combine(dir, name + " (Zotero)" + ext);
            int k = 2;
            while (File.Exists(dst)) dst = Path.Combine(dir, name + " (Zotero " + (k++) + ")" + ext);
            File.Copy(src, dst);
            dynamic copy = app.Documents.Open(dst, false, false, false, Missing, Missing, Missing, Missing, Missing, Missing, Missing, false);
            try
            {
                string style = GetStyle(copy);
                string pref = null;
                foreach (CiteField cf in (List<CiteField>)Collect(copy))
                {
                    if (cf.Kind == "cite")
                    {
                        var resp = Api.D(Api.Post("/api/cite/zotero_code", new Dictionary<string, object> {
                            { "items", ItemList(cf.Data) }, { "text", (string)cf.Field.Result.Text }, { "style", style } }));
                        cf.Field.Code.Text = Api.S(resp, "code");
                        pref = Api.S(resp, "pref");
                    }
                    else
                    {
                        cf.Field.Code.Text = " ADDIN ZOTERO_BIBL {\"uncited\":[],\"omitted\":[],\"custom\":[]} CSL_BIBLIOGRAPHY ";
                    }
                }
                if (pref != null)
                {
                    for (int i = 0, part = 1; i < pref.Length; i += 255, part++)
                    {
                        string chunk = pref.Substring(i, Math.Min(255, pref.Length - i));
                        try { copy.CustomDocumentProperties.Item("ZOTERO_PREF_" + part).Delete(); } catch { }
                        copy.CustomDocumentProperties.Add("ZOTERO_PREF_" + part, false, 4, chunk);
                    }
                }
                copy.Save();
            }
            finally { copy.Close(false); }
            return dst;
        }
    }
}
