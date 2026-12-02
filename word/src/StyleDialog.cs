// Find and install any journal's citation style from the Zotero style repository.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Threading;
using System.Windows.Forms;

namespace LitManager.Word
{
    public class StyleDialog : Form
    {
        TextBox search;
        ListBox list;
        Button ok;
        Label status;
        System.Windows.Forms.Timer typing;
        int seq;
        public string Chosen;

        class Row
        {
            public string Id, Title;
            public bool Installed;
            public override string ToString() { return Title + (Installed ? "   ✓" : ""); }
        }

        public StyleDialog()
        {
            Text = "Citation styles";
            Font = new Font("Segoe UI", 9f);
            Size = new Size(560, 520);
            StartPosition = FormStartPosition.CenterScreen;
            MinimizeBox = MaximizeBox = false;
            Padding = new Padding(10);
            search = new TextBox { Dock = DockStyle.Top };
            list = new ListBox { Dock = DockStyle.Fill, IntegralHeight = false };
            status = new Label { Dock = DockStyle.Bottom, Height = 22, ForeColor = SystemColors.GrayText };
            var bar = new FlowLayoutPanel { Dock = DockStyle.Bottom, FlowDirection = FlowDirection.RightToLeft, Height = 38 };
            var cancel = new Button { Text = "Cancel", DialogResult = DialogResult.Cancel, AutoSize = true };
            ok = new Button { Text = "Use style", AutoSize = true, Enabled = false };
            bar.Controls.Add(cancel);
            bar.Controls.Add(ok);
            Controls.Add(list);
            Controls.Add(new Panel { Dock = DockStyle.Top, Height = 6 });
            Controls.Add(search);
            Controls.Add(status);
            Controls.Add(bar);
            AcceptButton = ok;
            CancelButton = cancel;
            typing = new System.Windows.Forms.Timer { Interval = 300 };
            typing.Tick += (s, e) => { typing.Stop(); Run(); };
            search.TextChanged += (s, e) => { typing.Stop(); typing.Start(); };
            list.SelectedIndexChanged += (s, e) => ok.Enabled = list.SelectedItem != null;
            list.DoubleClick += (s, e) => Choose();
            ok.Click += (s, e) => Choose();
            Shown += (s, e) => search.Focus();
        }

        void Run()
        {
            string q = search.Text.Trim();
            int my = ++seq;
            if (q.Length < 2) { list.Items.Clear(); return; }
            status.Text = "Searching…";
            ThreadPool.QueueUserWorkItem(_ =>
            {
                object res = null;
                string err = null;
                try { res = Api.Get("/api/styles/search?q=" + Uri.EscapeDataString(q), 60000); }
                catch (Exception ex) { err = ex.Message; }
                try
                {
                    BeginInvoke((MethodInvoker)(() =>
                    {
                        if (my != seq) return;
                        list.Items.Clear();
                        if (err != null) { status.Text = err; return; }
                        foreach (var o in Api.A(res))
                        {
                            var d = Api.D(o);
                            list.Items.Add(new Row { Id = Api.S(d, "id"), Title = Api.S(d, "title"), Installed = Api.S(d, "installed") == "True" });
                        }
                        status.Text = list.Items.Count == 0 ? "No styles found" : "";
                    }));
                }
                catch { }
            });
        }

        void Choose()
        {
            var r = list.SelectedItem as Row;
            if (r == null) return;
            Cursor = Cursors.WaitCursor;
            try
            {
                if (!r.Installed) Api.Post("/api/styles/install", new Dictionary<string, object> { { "id", r.Id } }, 60000);
                Chosen = r.Id;
                DialogResult = DialogResult.OK;
                Close();
            }
            catch (Exception ex) { status.Text = ex.Message; }
            finally { Cursor = Cursors.Default; }
        }
    }
}
