// Side panel inside Word: search the library and insert a citation in one step.
// Editing an existing citation (pages, prefix, suffix, papers) uses the lower part of the panel.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

namespace LitManager.Word
{
    [ComVisible(true)]
    [Guid("6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11")]
    [ProgId("LitManager.WordPane")]
    [ClassInterface(ClassInterfaceType.AutoDispatch)]
    public class Pane : UserControl
    {
        internal Connect Owner;
        TextBox search;
        ListBox results;
        Button insertBtn;
        Panel editPanel;
        ListBox cluster;
        Button updateBtn, cancelBtn, removeBtn, upBtn, downBtn, byYearBtn;
        bool manualOrder;
        Panel sortRow;
        ComboBox sortBox;
        System.Windows.Forms.Timer typing;
        CiteField editing;
        int searchSeq;

        class Hit
        {
            public int Id;
            public string Label, Title;
            public bool Message;
            public string Kind = "item";            // item | header | suggest | online | more
            public string Passage = "", Extra = "", Meta = "";
            public int Page;
            public bool Review, CitedHere, Original, Weak, Background, Source;
            public Dictionary<string, object> Online;
            public override string ToString() { return Label + " — " + Title; }
        }

        // suggestion mode: the sentence and where its citation goes
        Panel suggestBar;
        Label suggestText;
        ComboBox modeBox, labBox;
        CheckBox noReviews;
        dynamic target;
        bool suggesting, showAll;
        string sentence = "";
        List<int> citedIds = new List<int>();

        class Entry
        {
            public int Id;
            public string Label, Title, Locator = "", Prefix = "", Suffix = "", LocLabel = "page";
            public Dictionary<string, object> ItemData;
            public override string ToString() { return Locator != "" ? Label + ", p. " + Locator : Label; }
        }

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, string l);

        // lets the LitManager window come to the front (Windows only allows it when the program in front agrees)
        [DllImport("user32.dll")]
        static extern bool AllowSetForegroundWindow(int processId);

        static void Cue(TextBox t, string text)
        {
            t.HandleCreated += (s, e) => SendMessage(t.Handle, 0x1501, (IntPtr)1, text);
        }

        public Pane()
        {
            Font = new Font("Segoe UI", 9f);
            BackColor = SystemColors.Window;
            // Word passes its own text colour to the pane (white in a dark theme); labels and buttons would
            // inherit it and become invisible on the white background
            ForeColor = SystemColors.WindowText;
            Padding = new Padding(8);

            search = new TextBox { Dock = DockStyle.Top };
            Cue(search, "Search author, title, year");
            results = new ListBox
            {
                Dock = DockStyle.Fill, IntegralHeight = false, DrawMode = DrawMode.OwnerDrawVariable,
                BorderStyle = BorderStyle.None, SelectionMode = SelectionMode.MultiExtended
            };
            results.MeasureItem += MeasureHit;
            results.DrawItem += DrawHit;
            results.SelectedIndexChanged += (s, e) => UpdateButtons();

            insertBtn = new Button { Text = "Insert", AutoSize = true, Dock = DockStyle.Bottom, Height = 30 };
            insertBtn.Click += (s, e) => InsertSelected();

            // ---- editing an existing citation
            editPanel = new Panel { Dock = DockStyle.Bottom, Visible = false, Padding = new Padding(0, 8, 0, 0) };
            var grid = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 4 };
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            var head = new Label { Text = "Editing citation", AutoSize = true, Font = new Font(Font, FontStyle.Bold), Margin = new Padding(0, 0, 0, 4) };
            grid.Controls.Add(head, 0, 0);
            cluster = new ListBox { Height = (int)(Font.Height * 8), IntegralHeight = false, Dock = DockStyle.Fill };
            cluster.SelectedIndexChanged += (s, e) => UpdateButtons();
            // drag a paper up or down to reorder
            cluster.AllowDrop = true;
            Point dragFrom = Point.Empty;
            cluster.MouseDown += (s, e) => { dragFrom = e.Button == MouseButtons.Left ? e.Location : Point.Empty; };
            cluster.MouseMove += (s, e) =>
            {
                if (e.Button != MouseButtons.Left || dragFrom == Point.Empty) return;
                if (Math.Abs(e.Y - dragFrom.Y) < SystemInformation.DragSize.Height) return;
                int i = cluster.IndexFromPoint(dragFrom);
                dragFrom = Point.Empty;
                if (i >= 0) cluster.DoDragDrop(cluster.Items[i], DragDropEffects.Move);
            };
            cluster.DragOver += (s, e) => { e.Effect = e.Data.GetDataPresent(typeof(Entry)) ? DragDropEffects.Move : DragDropEffects.None; };
            cluster.DragDrop += (s, e) =>
            {
                var item = e.Data.GetData(typeof(Entry)) as Entry;
                if (item == null) return;
                int to = cluster.IndexFromPoint(cluster.PointToClient(new Point(e.X, e.Y)));
                if (to < 0) to = cluster.Items.Count - 1;
                int from = cluster.Items.IndexOf(item);
                if (from < 0 || from == to) return;
                cluster.Items.RemoveAt(from);
                cluster.Items.Insert(to, item);
                cluster.SelectedIndex = to;
                manualOrder = true;
                UpdateButtons();
            };
            grid.Controls.Add(cluster, 0, 1);
            var order = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, Margin = new Padding(0, 4, 0, 0) };
            upBtn = new Button { Text = "\u2191", Width = 32 };
            downBtn = new Button { Text = "\u2193", Width = 32 };
            upBtn.Click += (s, e) => MoveEntry(-1);
            downBtn.Click += (s, e) => MoveEntry(1);
            removeBtn = new Button { Text = "Remove paper", AutoSize = true };
            removeBtn.Click += (s, e) => RemoveEntry();
            byYearBtn = new Button { Text = "Sort by year", AutoSize = true };
            byYearBtn.Click += (s, e) => { manualOrder = false; SortByYear(); UpdateButtons(); };
            order.Controls.Add(upBtn);
            order.Controls.Add(downBtn);
            order.Controls.Add(removeBtn);
            order.Controls.Add(byYearBtn);
            grid.Controls.Add(order, 0, 2);
            var btns = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, Margin = new Padding(0, 6, 0, 0) };
            updateBtn = new Button { Text = "Update", AutoSize = true };
            cancelBtn = new Button { Text = "Cancel", AutoSize = true };
            updateBtn.Click += (s, e) => CommitEdit();
            cancelBtn.Click += (s, e) => EndEdit();
            btns.Controls.Add(updateBtn);
            btns.Controls.Add(cancelBtn);
            grid.Controls.Add(btns, 0, 3);
            editPanel.Controls.Add(grid);
            editPanel.Height = (int)(Font.Height * 16);

            // ---- sorting the search results
            sortRow = new Panel { Dock = DockStyle.Top, Height = (int)(Font.Height * 2.3), Padding = new Padding(0, 4, 0, 0) };
            sortBox = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 140, Dock = DockStyle.Left };
            sortBox.Items.AddRange(new object[] { "Recently added", "Author A\u2013Z", "Newest first", "Oldest first" });
            int saved = 0;
            try { saved = Convert.ToInt32(Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\LitManager", "PaneSort", 0) ?? 0); } catch { }
            sortBox.SelectedIndex = saved >= 0 && saved < sortBox.Items.Count ? saved : 0;
            sortBox.SelectedIndexChanged += (s, e) =>
            {
                try { Microsoft.Win32.Registry.SetValue(@"HKEY_CURRENT_USER\Software\LitManager", "PaneSort", sortBox.SelectedIndex); } catch { }
                RunSearch();
            };
            sortRow.Controls.Add(sortBox);

            suggestBar = new Panel { Dock = DockStyle.Top, Height = (int)(Font.Height * 6.4), Visible = false, Padding = new Padding(0, 6, 0, 4) };
            var topRow = new Panel { Dock = DockStyle.Top, Height = (int)(Font.Height * 2.6) };
            var back = new LinkLabel { Text = "Back to search", AutoSize = true, Dock = DockStyle.Right };
            back.LinkClicked += (s, e) => ExitSuggest();
            suggestText = new Label { Dock = DockStyle.Fill, ForeColor = SystemColors.GrayText, AutoEllipsis = true };
            topRow.Controls.Add(suggestText);
            topRow.Controls.Add(back);
            var ctl = new FlowLayoutPanel { Dock = DockStyle.Top, Height = (int)(Font.Height * 2.4), WrapContents = true, AutoScroll = false };
            modeBox = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 110 };
            modeBox.Items.AddRange(new object[] { "Best match", "Original", "Latest" });
            modeBox.SelectedIndex = 0;
            modeBox.SelectedIndexChanged += (s, e) => Refresh2();
            modeBox.Margin = new Padding(0, 0, 6, 0);
            labBox = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Width = 130 };
            labBox.Items.Add("All labs");
            labBox.SelectedIndex = 0;
            labBox.SelectedIndexChanged += (s, e) => Refresh2();
            labBox.Margin = new Padding(0, 0, 6, 0);
            noReviews = new CheckBox { Text = "No reviews", AutoSize = true, Margin = new Padding(0, 3, 0, 0) };
            noReviews.CheckedChanged += (s, e) => Refresh2();
            ctl.Controls.Add(modeBox);
            ctl.Controls.Add(labBox);
            ctl.Controls.Add(noReviews);
            suggestBar.Controls.Add(ctl);
            suggestBar.Controls.Add(topRow);

            Controls.Add(results);
            Controls.Add(suggestBar);
            Controls.Add(sortRow);
            Controls.Add(new Panel { Dock = DockStyle.Top, Height = 6 });
            Controls.Add(search);
            Controls.Add(insertBtn);
            Controls.Add(editPanel);

            typing = new System.Windows.Forms.Timer { Interval = 250 };
            typing.Tick += (s, e) => { typing.Stop(); RunSearch(); };
            search.TextChanged += (s, e) =>
            {
                if (suggesting && search.Text.Length > 0) ExitSuggest(false);
                typing.Stop();
                typing.Start();
            };
            search.KeyDown += (s, e) =>
            {
                if (e.KeyCode == Keys.Down && results.Items.Count > 0)
                {
                    results.Focus();
                    results.ClearSelected();
                    results.SelectedIndex = 0;
                    e.Handled = true;
                }
                if (e.KeyCode == Keys.Enter)
                {
                    e.SuppressKeyPress = true;
                    if (results.SelectedIndices.Count == 0 && results.Items.Count > 0 && !((Hit)results.Items[0]).Message)
                        results.SelectedIndex = 0;
                    Activate();
                }
            };
            results.DoubleClick += (s, e) => Activate();
            results.MouseDown += (s, e) =>
            {
                if (e.Button != MouseButtons.Right) return;
                int i = results.IndexFromPoint(e.Location);
                if (i < 0) return;
                var h = (Hit)results.Items[i];
                if (h.Message || h.Kind == "header" || h.Kind == "more") return;
                if (!results.GetSelected(i)) { results.ClearSelected(); results.SetSelected(i, true); }
                RowMenu(h).Show(results, e.Location);
            };
            results.KeyDown += (s, e) => { if (e.KeyCode == Keys.Enter) { e.SuppressKeyPress = true; Activate(); } };
            UpdateButtons();
        }

        static void AddRow(TableLayoutPanel g, int row, string label, Control c)
        {
            g.Controls.Add(new Label { Text = label, AutoSize = true, Anchor = AnchorStyles.Left, Margin = new Padding(0, 6, 6, 0) }, 0, row);
            g.Controls.Add(c, 1, row);
        }

        // ---------------------------------------------------------------- search
        void RunSearch()
        {
            string q = search.Text.Trim();
            int seq = ++searchSeq;
            string[] sorts = { "sort=added&order=desc", "sort=author&order=asc", "sort=year&order=desc", "sort=year&order=asc" };
            int si = sortBox.SelectedIndex;
            string sortQ = sorts[si >= 0 && si < sorts.Length ? si : 0];
            ThreadPool.QueueUserWorkItem(_ =>
            {
                object res = null;
                string err = null;
                try { res = Api.Get("/api/items?scope=basic&" + sortQ + "&q=" + Uri.EscapeDataString(q)); }
                catch (Exception ex) { err = ex.Message; }
                try
                {
                    BeginInvoke((MethodInvoker)(() =>
                    {
                        if (seq != searchSeq) return;
                        results.BeginUpdate();
                        results.Items.Clear();
                        if (err != null)
                            results.Items.Add(new Hit { Label = "LitManager is not reachable", Title = "Start it from its shortcut", Message = true });
                        else
                        {
                            int n = 0;
                            foreach (var o in Api.A(res))
                            {
                                var d = Api.D(o);
                                results.Items.Add(new Hit
                                {
                                    Id = Convert.ToInt32(d["id"]),
                                    Label = (Api.S(d, "authors") != "" ? Api.S(d, "authors") : Api.S(d, "first_author")) + " " + Api.S(d, "year"),
                                    Title = System.Text.RegularExpressions.Regex.Replace(Api.S(d, "title"), "<[^>]+>", "")
                                });
                                if (++n >= 80) break;
                            }
                            if (n == 0 && q != "") results.Items.Add(new Hit { Label = "No matches", Title = "", Message = true });
                        }
                        results.EndUpdate();
                        UpdateButtons();
                    }));
                }
                catch { }
            });
        }

        const TextFormatFlags Wrap = TextFormatFlags.WordBreak | TextFormatFlags.NoPrefix | TextFormatFlags.EndEllipsis;

        int PassageHeight(Hit h, int width)
        {
            if (string.IsNullOrEmpty(h.Passage)) return 0;
            using (var it = new Font(Font, FontStyle.Italic))
            {
                var sz = TextRenderer.MeasureText(h.Passage, it, new Size(Math.Max(50, width - 8), int.MaxValue), Wrap);
                return Math.Min(sz.Height, Font.Height * 4);
            }
        }

        void MeasureHit(object sender, MeasureItemEventArgs e)
        {
            if (e.Index < 0 || e.Index >= results.Items.Count) return;
            var h = (Hit)results.Items[e.Index];
            int lh = Font.Height;
            if (h.Kind == "header") e.ItemHeight = (int)(lh * 1.8);
            else if (h.Kind == "more") e.ItemHeight = (int)(lh * 1.9);
            else if (h.Kind == "suggest") e.ItemHeight = lh * 3 + 12 + PassageHeight(h, results.ClientSize.Width);
            else if (h.Kind == "online" && h.Source) e.ItemHeight = lh * 2 + 6;
            else if (h.Kind == "online") e.ItemHeight = lh * 3 + 8;
            else e.ItemHeight = (int)(lh * 2.6);
        }

        static readonly Color BadgeTeal = Color.FromArgb(15, 118, 110);
        static readonly Color BadgeAmber = Color.FromArgb(180, 83, 9);

        int DrawBadge(Graphics g, string text, Color color, int x, int y, bool sel)
        {
            using (var f = new Font(Font.FontFamily, Font.Size * 0.85f, FontStyle.Bold))
            {
                var sz = TextRenderer.MeasureText(g, text, f, new Size(400, 100), TextFormatFlags.NoPadding);
                var r = new Rectangle(x, y, sz.Width + 10, Font.Height);
                using (var b = new SolidBrush(sel ? Color.FromArgb(70, Color.White) : Color.FromArgb(28, color)))
                    g.FillRectangle(b, r);
                TextRenderer.DrawText(g, text, f, r, sel ? SystemColors.HighlightText : color,
                                      TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding);
                return r.Right + 5;
            }
        }

        void DrawHit(object sender, DrawItemEventArgs e)
        {
            if (e.Index < 0) return;
            var h = (Hit)results.Items[e.Index];
            int lh = Font.Height;
            if (h.Kind == "header")
            {
                e.Graphics.FillRectangle(SystemBrushes.Window, e.Bounds);
                using (var b = new Font(Font.FontFamily, Font.Size * 0.9f, FontStyle.Bold))
                    TextRenderer.DrawText(e.Graphics, h.Label.ToUpperInvariant(), b,
                        new Rectangle(e.Bounds.X + 2, e.Bounds.Y + lh / 2, e.Bounds.Width - 4, lh), SystemColors.GrayText, TextFormatFlags.NoPrefix);
                return;
            }
            bool sel = (e.State & DrawItemState.Selected) != 0 && !h.Message;
            e.Graphics.FillRectangle(sel ? SystemBrushes.Highlight : SystemBrushes.Window, e.Bounds);
            if (h.Kind == "more")
            {
                using (var u = new Font(Font, FontStyle.Underline))
                    TextRenderer.DrawText(e.Graphics, h.Label, u, new Rectangle(e.Bounds.X + 4, e.Bounds.Y + 4, e.Bounds.Width - 8, lh),
                        sel ? SystemColors.HighlightText : BadgeTeal, TextFormatFlags.NoPrefix);
                return;
            }
            var fg = h.Message ? SystemColors.GrayText : sel ? SystemColors.HighlightText : SystemColors.WindowText;
            var sub = sel ? SystemColors.HighlightText : SystemColors.GrayText;
            int x = e.Bounds.X + 4, w = e.Bounds.Width - 8, y = e.Bounds.Y + 3;
            if (h.Source)
            {
                int ix = x + 18;
                TextRenderer.DrawText(e.Graphics, "\u21b3", Font, new Rectangle(x + 2, y, 16, lh), sub, TextFormatFlags.NoPrefix);
                using (var bold = new Font(Font, FontStyle.Bold))
                {
                    var sz = TextRenderer.MeasureText(e.Graphics, h.Label, bold, new Size(w, lh), TextFormatFlags.NoPadding);
                    TextRenderer.DrawText(e.Graphics, h.Label, bold, new Rectangle(ix, y, sz.Width + 4, lh), fg, TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding);
                    TextRenderer.DrawText(e.Graphics, h.Extra, Font, new Rectangle(ix + sz.Width + 8, y, w - 26 - sz.Width, lh), sub, TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
                }
                TextRenderer.DrawText(e.Graphics, h.Title, Font, new Rectangle(ix, y + lh, w - 18, lh), sub, TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
                return;
            }
            using (var bold = new Font(Font, FontStyle.Bold))
                TextRenderer.DrawText(e.Graphics, h.Label, h.Message ? Font : bold, new Rectangle(x, y, w, lh), fg, TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
            y += lh;
            TextRenderer.DrawText(e.Graphics, h.Title, Font, new Rectangle(x, y, w, lh), h.Kind == "item" ? sub : fg, TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
            y += lh;
            if (h.Kind == "suggest")
            {
                if (h.Passage != "")
                {
                    int ph = PassageHeight(h, e.Bounds.Width);
                    using (var it = new Font(Font, FontStyle.Italic))
                        TextRenderer.DrawText(e.Graphics, h.Passage, it, new Rectangle(x, y + 2, w, ph), sub, Wrap);
                    y += ph + 4;
                }
                int bx = x;
                if (h.Meta != "")
                {
                    var sz = TextRenderer.MeasureText(e.Graphics, h.Meta, Font, new Size(w, lh), TextFormatFlags.NoPadding);
                    TextRenderer.DrawText(e.Graphics, h.Meta, Font, new Rectangle(bx, y, sz.Width + 2, lh), sub, TextFormatFlags.NoPrefix | TextFormatFlags.NoPadding);
                    bx += sz.Width + 8;
                }
                if (h.Original) bx = DrawBadge(e.Graphics, "original", BadgeTeal, bx, y, sel);
                if (h.Background) bx = DrawBadge(e.Graphics, "background statement", BadgeAmber, bx, y, sel);
                if (h.Review) bx = DrawBadge(e.Graphics, "review", BadgeAmber, bx, y, sel);
                if (h.CitedHere) bx = DrawBadge(e.Graphics, "already cited", BadgeTeal, bx, y, sel);
                if (h.Weak) DrawBadge(e.Graphics, "same topic only", BadgeAmber, bx, y, sel);
            }
            if (h.Kind == "online")
                TextRenderer.DrawText(e.Graphics, h.Extra, Font, new Rectangle(x, y, w, lh), sub, TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);

        }

        List<Hit> SelectedHits()
        {
            var list = new List<Hit>();
            foreach (var o in results.SelectedItems)
            {
                var h = (Hit)o;
                if (!h.Message && h.Kind != "header") list.Add(h);
            }
            return list;
        }

        static Dictionary<string, object> ItemData(int id)
        {
            return Api.D(Api.D(Api.Get("/api/cite/item/" + id))["itemData"]);
        }

        void UpdateButtons()
        {
            int n = 0;
            foreach (var h in SelectedHits()) if (h.Kind != "more") n++;
            insertBtn.Visible = editing == null;
            insertBtn.Enabled = n > 0;
            string verb = suggesting ? "Cite" : "Insert";
            insertBtn.Text = n > 1 ? verb + " " + n + " papers" : verb;
            if (editing != null)
            {
                int i = cluster.SelectedIndex;
                removeBtn.Enabled = i >= 0;
                upBtn.Enabled = i > 0;
                downBtn.Enabled = i >= 0 && i < cluster.Items.Count - 1;
                byYearBtn.Enabled = manualOrder && cluster.Items.Count > 1;
            }
        }

        void Fail(Exception ex)
        {
            var inner = ex is System.Reflection.TargetInvocationException && ex.InnerException != null ? ex.InnerException : ex;
            MessageBox.Show(inner.Message, "LitManager", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }

        /// <summary>Double-click or Enter: insert the selected papers, or add them to the citation being edited.</summary>
        void Activate()
        {
            var hits = SelectedHits();
            if (hits.Count == 1 && hits[0].Kind == "more")
            {
                showAll = true;
                Refresh2();
                return;
            }
            if (editing != null) AddToEdit();
            else InsertSelected();
        }

        void InsertSelected()
        {
            var hits = SelectedHits();
            if (hits.Count == 0 || Owner == null) return;
            Cursor = Cursors.WaitCursor;
            try
            {
                var items = new List<Dictionary<string, object>>();
                foreach (var h in hits)
                {
                    if (h.Kind == "more") continue;
                    int id = h.Id;
                    if (h.Kind == "online" && id == 0)
                    {
                        var res = Api.D(Api.Post("/api/suggest/add", h.Online, 180000));
                        int.TryParse(Api.S(res, "item_id"), out id);
                        if (id == 0)
                        {
                            MessageBox.Show("Could not find this reference online:\n" + h.Title, "LitManager");
                            continue;
                        }
                        if (h.Source) { h.Id = id; h.Extra = "cited for this \u00b7 in your library"; results.Invalidate(); items.Add(new Dictionary<string, object> { { "id", id }, { "itemData", ItemData(id) } }); continue; }
                        h.Kind = "suggest";
                        h.Id = id;
                        h.Extra = "";
                        results.Invalidate();
                    }
                    items.Add(new Dictionary<string, object> { { "id", id }, { "itemData", ItemData(id) } });
                }
                if (items.Count == 0) return;
                if (suggesting && target != null) Owner.InsertCitationAt(target, items);
                else Owner.InsertCitation(items);
                results.ClearSelected();
                UpdateButtons();
            }
            catch (Exception ex) { Fail(ex); }
            finally { Cursor = Cursors.Default; }
        }

        // ---------------------------------------------------------------- editing a citation
        public void LoadForEdit(CiteField cf)
        {
            editing = cf;
            manualOrder = Api.S(cf.Data, "order") == "manual";
            cluster.Items.Clear();
            foreach (var it in Citations.ItemList(cf.Data))
            {
                var data = Api.D(it.ContainsKey("itemData") ? it["itemData"] : null);
                int id;
                int.TryParse(Api.S(it, "id"), out id);
                cluster.Items.Add(new Entry
                {
                    Id = id, Label = LabelFromCsl(data), Title = Api.S(data, "title"), ItemData = data,
                    Locator = Api.S(it, "locator"), Prefix = Api.S(it, "prefix"), Suffix = Api.S(it, "suffix"),
                    LocLabel = Api.S(it, "label") != "" ? Api.S(it, "label") : "page"
                });
            }
            if (!manualOrder) SortByYear();
            editPanel.Visible = true;
            if (cluster.Items.Count > 0) cluster.SelectedIndex = 0;
            UpdateButtons();
            FocusSearch();
        }

        void AddToEdit()
        {
            try
            {
                foreach (var h in SelectedHits())
                {
                    bool have = false;
                    foreach (Entry x in cluster.Items) if (x.Id == h.Id) have = true;
                    if (!have) cluster.Items.Add(new Entry { Id = h.Id, Label = h.Label, Title = h.Title, ItemData = ItemData(h.Id) });
                }
                if (!manualOrder) SortByYear();
                if (cluster.Items.Count > 0) cluster.SelectedIndex = cluster.Items.Count - 1;
            }
            catch (Exception ex) { Fail(ex); }
            UpdateButtons();
        }

        static int YearOf(Dictionary<string, object> d)
        {
            try
            {
                var parts = Api.A(Api.D(d.ContainsKey("issued") ? d["issued"] : null)["date-parts"]);
                return Convert.ToInt32(Api.A(parts[0])[0]);
            }
            catch { return 9999; }
        }

        /// <summary>Oldest first, then by author: the automatic order.</summary>
        void SortByYear()
        {
            var list = cluster.Items.Cast<Entry>().ToList();
            var sel = cluster.SelectedItem;
            list = list.OrderBy(e => YearOf(e.ItemData ?? new Dictionary<string, object>()))
                       .ThenBy(e => e.Label, StringComparer.OrdinalIgnoreCase).ToList();
            cluster.Items.Clear();
            foreach (var e in list) cluster.Items.Add(e);
            if (sel != null) cluster.SelectedItem = sel;
        }

        void MoveEntry(int by)
        {
            int i = cluster.SelectedIndex, j = i + by;
            if (i < 0 || j < 0 || j >= cluster.Items.Count) return;
            var e = cluster.Items[i];
            cluster.Items.RemoveAt(i);
            cluster.Items.Insert(j, e);
            cluster.SelectedIndex = j;
            manualOrder = true;
            UpdateButtons();
        }

        void RemoveEntry()
        {
            int i = cluster.SelectedIndex;
            if (i < 0) return;
            cluster.Items.RemoveAt(i);
            if (cluster.Items.Count > 0) cluster.SelectedIndex = Math.Min(i, cluster.Items.Count - 1);
            UpdateButtons();
        }

        void CommitEdit()
        {
            if (editing == null || Owner == null) return;
            var items = new List<Dictionary<string, object>>();
            foreach (Entry e in cluster.Items)
            {
                var d = new Dictionary<string, object> { { "id", e.Id }, { "itemData", e.ItemData } };
                if (e.Locator != "") { d["locator"] = e.Locator; d["label"] = e.LocLabel; }
                if (e.Prefix != "") d["prefix"] = e.Prefix;
                if (e.Suffix != "") d["suffix"] = e.Suffix;
                items.Add(d);
            }
            if (items.Count == 0 &&
                MessageBox.Show("Remove this citation from the document?", "LitManager", MessageBoxButtons.OKCancel) != DialogResult.OK)
                return;
            Cursor = Cursors.WaitCursor;
            try
            {
                Owner.UpdateCitation(editing, items, manualOrder);
                EndEdit();
            }
            catch (Exception ex) { Fail(ex); }
            finally { Cursor = Cursors.Default; }
        }

        void EndEdit()
        {
            editing = null;
            cluster.Items.Clear();
            editPanel.Visible = false;
            UpdateButtons();
        }

        static string LabelFromCsl(Dictionary<string, object> d)
        {
            string who = "";
            var authors = Api.A(d.ContainsKey("author") ? d["author"] : null);
            if (authors.Length > 0)
            {
                var a = Api.D(authors[0]);
                who = Api.S(a, "family") != "" ? Api.S(a, "family") : Api.S(a, "literal");
                if (authors.Length == 2) who += " and " + Api.S(Api.D(authors[1]), "family");
                else if (authors.Length > 2) who += " et al.";
            }
            string year = "";
            try { year = Convert.ToString(Api.A(Api.A(Api.D(d["issued"])["date-parts"])[0])[0]); } catch { }
            return (who + " " + year).Trim();
        }

        // ---------------------------------------------------------------- suggestions
        public void ShowSuggestions(string text, dynamic where, List<int> cited)
        {
            if (editing != null) EndEdit();
            suggesting = true;
            target = where;
            sentence = text;
            citedIds = cited ?? new List<int>();
            showAll = false;
            string shown = text.Length > 200 ? text.Substring(0, 200) + "…" : text;
            suggestText.Text = "“" + shown.Trim() + "”";
            suggestBar.Visible = true;
            sortRow.Visible = false;
            LoadLabs();
            Refresh2();
        }

        void LoadLabs()
        {
            if (labBox.Items.Count > 1) return;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                object res = null;
                try { res = Api.Get("/api/labs", 8000); } catch { }
                Ui(() =>
                {
                    foreach (var o in Api.A(res))
                    {
                        var d = Api.D(o);
                        var it = new ComboBoxItem { Id = Convert.ToInt32(d["id"]), Text = Api.S(d, "name") };
                        labBox.Items.Add(it);
                    }
                });
            });
        }

        class ComboBoxItem
        {
            public int Id;
            public string Text;
            public override string ToString() { return Text; }
        }

        string ModeKey()
        {
            return modeBox.SelectedIndex == 1 ? "original" : modeBox.SelectedIndex == 2 ? "latest" : "best";
        }

        void Refresh2()
        {
            if (!suggesting || sentence == "") return;
            searchSeq++;
            int seq = searchSeq;
            results.Items.Clear();
            results.Items.Add(new Hit { Kind = "header", Label = "From your library" });
            results.Items.Add(new Hit { Label = "Matching…", Title = "", Message = true });
            UpdateButtons();
            var body = new Dictionary<string, object> {
                { "text", sentence }, { "mode", ModeKey() }, { "exclude_reviews", noReviews.Checked },
                { "cited", citedIds.ToArray() }, { "show_all", showAll } };
            var lab = labBox.SelectedItem as ComboBoxItem;
            if (lab != null) body["lab"] = lab.Id;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                object local = null, online = null;
                string err = null;
                try { local = Api.Post("/api/suggest", body, 90000); }
                catch (Exception ex) { err = ex.Message; }
                Ui(() => { if (seq == searchSeq) FillLocal(local, err); });
                var ob = new Dictionary<string, object>(body);
                ob.Remove("cited");
                ob.Remove("show_all");
                try { online = Api.Post("/api/suggest/online", ob, 90000); }
                catch { online = null; }
                Ui(() => { if (seq == searchSeq) FillOnline(online); });
            });
        }

        void Ui(Action a)
        {
            try { BeginInvoke((MethodInvoker)(() => a())); } catch { }
        }

        void FillLocal(object res, string err)
        {
            results.BeginUpdate();
            results.Items.Clear();
            results.Items.Add(new Hit { Kind = "header", Label = "From your library" });
            if (res == null)
                results.Items.Add(new Hit { Label = err ?? "LitManager is not reachable", Title = "", Message = true });
            else
            {
                var top = Api.D(res);
                int n = 0;
                foreach (var o in Api.A(top["results"]))
                {
                    var d = Api.D(o);
                    int page = 0;
                    int.TryParse(Api.S(d, "page"), out page);
                    var meta = new List<string>();
                    if (Api.S(d, "section") != "") meta.Add(Api.S(d, "section"));
                    if (page > 0) meta.Add("p. " + page);
                    results.Items.Add(new Hit
                    {
                        Kind = "suggest", Id = Convert.ToInt32(d["id"]), Label = Api.S(d, "label"),
                        Title = Api.S(d, "title"), Passage = Api.S(d, "passage"), Page = page,
                        Meta = string.Join(" · ", meta),
                        Review = Api.S(d, "review") == "True", CitedHere = Api.S(d, "cited_here") == "True",
                        Original = Api.S(d, "original") == "True", Weak = Api.S(d, "strong") != "True",
                        Background = Api.S(d, "background") == "True"
                    });
                    n++;
                    // the works this statement cites: often the more accurate reference
                    foreach (var so in Api.A(d.ContainsKey("sources") ? d["sources"] : null))
                    {
                        var sd = Api.D(so);
                        int have = 0;
                        int.TryParse(Api.S(sd, "item_id"), out have);
                        string state = have > 0 ? "in your library"
                            : (Api.S(sd, "oa_pdf") != "" || Api.S(sd, "pmcid") != "") ? "free PDF"
                            : Api.S(sd, "doi") != "" ? "not in library" : "look up";
                        results.Items.Add(new Hit
                        {
                            Kind = "online", Source = true, Id = have, Label = Api.S(sd, "label"),
                            Title = Api.S(sd, "title"), Extra = "cited for this \u00b7 " + state, Online = sd,
                            CitedHere = have > 0 && citedIds.Contains(have)
                        });
                    }
                }
                if (n == 0)
                {
                    string note = Api.S(top, "note");
                    results.Items.Add(new Hit { Label = note != "" ? note : "No matching papers in your library", Title = "", Message = true });
                }
                int more = 0, moreStrong = 0;
                int.TryParse(Api.S(top, "more"), out more);
                int.TryParse(Api.S(top, "more_strong"), out moreStrong);
                if (more > 0 && !showAll)
                    results.Items.Add(new Hit { Kind = "more", Label = moreStrong > 0
                        ? "Show " + more + " more"
                        : "Show " + more + " weaker match" + (more == 1 ? "" : "es") });
                if (Api.S(top, "kind") == "topic")
                    results.Items.Add(new Hit { Label = "Matched as a topic. Write a full sentence to check a specific claim.", Title = "", Message = true });
                if (Api.S(top, "claim_check") != "True")
                    results.Items.Add(new Hit { Label = "Claim check not available — ranked by similarity", Title = "", Message = true });
            }
            results.Items.Add(new Hit { Kind = "header", Label = "PubMed and OpenAlex" });
            results.Items.Add(new Hit { Label = "Searching PubMed and OpenAlex…", Title = "", Message = true });
            results.EndUpdate();
            UpdateButtons();
        }

        void FillOnline(object res)
        {
            // drop the "Searching…" line under the last header
            int last = results.Items.Count - 1;
            if (last >= 0 && ((Hit)results.Items[last]).Message) results.Items.RemoveAt(last);
            if (res == null)
            {
                results.Items.Add(new Hit { Label = "Online search not available", Title = "", Message = true });
                return;
            }
            var d0 = Api.D(res);
            int n = 0;
            foreach (var o in Api.A(d0["results"]))
            {
                var d = Api.D(o);
                int have = 0;
                int.TryParse(Api.S(d, "item_id"), out have);
                var extra = new List<string>();
                if (Api.S(d, "journal") != "") extra.Add(Api.S(d, "journal"));
                if (have > 0) extra.Add("in your library");
                else if (Api.S(d, "oa_pdf") != "" || Api.S(d, "pmcid") != "") extra.Add("free PDF");
                if (Api.S(d, "review") == "True") extra.Add("review");
                var src = Api.A(d.ContainsKey("sources") ? d["sources"] : null);
                if (src.Length > 0) extra.Add(string.Join(" + ", Array.ConvertAll(src, x => Convert.ToString(x))));
                results.Items.Add(new Hit
                {
                    Kind = "online", Id = have, Label = (Api.S(d, "authors") + " " + Api.S(d, "year")).Trim(),
                    Title = Api.S(d, "title"), Extra = string.Join(" · ", extra), Online = d,
                    CitedHere = have > 0 && citedIds.Contains(have)
                });
                n++;
            }
            if (n == 0) results.Items.Add(new Hit { Label = "Nothing found online", Title = "", Message = true });
        }

        ContextMenuStrip RowMenu(Hit h)
        {
            var m = new ContextMenuStrip();
            if (h.Kind == "online")
            {
                m.Items.Add(h.Id > 0 ? "Cite" : "Add to library and cite", null, (s, e) => InsertSelected());
                if (h.Source && Api.S(h.Online, "title") != "")
                    m.Items.Add("Search Google Scholar", null, (s2, e2) => Open(
                        "https://scholar.google.com/scholar?q=" + Uri.EscapeDataString(Api.S(h.Online, "title"))));
                if (h.Id > 0)
                    m.Items.Add("Show in LitManager", null, (s2, e2) => UiCommand(new Dictionary<string, object> {
                        { "action", "show_item" }, { "item_id", h.Id } }));
                string doi = Api.S(h.Online, "doi");
                if (doi != "")
                    m.Items.Add("Open publisher page", null, (s, e) => Open("https://doi.org/" + doi));
                string pmid = Api.S(h.Online, "pmid");
                if (pmid != "")
                    m.Items.Add("Open in PubMed", null, (s, e) => Open("https://pubmed.ncbi.nlm.nih.gov/" + pmid + "/"));
                return m;
            }
            m.Items.Add(suggesting ? "Cite" : "Insert", null, (s, e) => Activate());
            if (h.Page > 0)
                m.Items.Add("Show the passage in the PDF", null, (s, e) => UiCommand(new Dictionary<string, object> {
                    { "action", "open_pdf" }, { "item_id", h.Id }, { "page", h.Page }, { "find", h.Passage } }));
            m.Items.Add("Show in LitManager", null, (s, e) => UiCommand(new Dictionary<string, object> {
                { "action", "show_item" }, { "item_id", h.Id } }));
            return m;
        }

        static void Open(string url)
        {
            try { System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo(url) { UseShellExecute = true }); }
            catch { }
        }

        void UiCommand(Dictionary<string, object> cmd)
        {
            try { AllowSetForegroundWindow(-1); } catch { }
            ThreadPool.QueueUserWorkItem(_ =>
            {
                try { Api.Post("/api/ui/command", cmd, 10000); } catch { }
            });
        }

        void ExitSuggest(bool clear = true)
        {
            suggesting = false;
            target = null;
            sentence = "";
            suggestBar.Visible = false;
            sortRow.Visible = true;
            if (clear) { results.Items.Clear(); RunSearch(); }
            UpdateButtons();
        }

        // ---------------------------------------------------------------- called by the add-in
        public void FocusSearch()
        {
            search.Focus();
            search.SelectAll();
            if (results.Items.Count == 0) RunSearch();
        }
    }
}
