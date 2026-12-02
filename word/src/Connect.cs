// The add-in Word loads: ribbon tab, side panel and the commands behind them.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Extensibility;
using OfficeCore;

namespace LitManager.Word
{
    [ComVisible(true)]
    [Guid("3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35")]
    [ProgId("LitManager.WordAddin")]
    [ClassInterface(ClassInterfaceType.AutoDispatch)]
    public class Connect : IDTExtensibility2, IRibbonExtensibility, ICustomTaskPaneConsumer
    {
        dynamic app;
        dynamic ctpFactory;
        dynamic ribbon;
        readonly Dictionary<long, dynamic> panes = new Dictionary<long, dynamic>();
        List<Dictionary<string, object>> styleList = new List<Dictionary<string, object>>();

        // ---------------------------------------------------------------- IDTExtensibility2
        public void OnConnection(object Application, ext_ConnectMode ConnectMode, object AddInInst, ref Array custom)
        {
            app = Application;
        }

        public void OnDisconnection(ext_DisconnectMode RemoveMode, ref Array custom)
        {
            foreach (var p in panes.Values) { try { p.Delete(); } catch { } }
            panes.Clear();
            app = null;
        }

        public void OnAddInsUpdate(ref Array custom) { }
        public void OnStartupComplete(ref Array custom) { }
        public void OnBeginShutdown(ref Array custom) { }

        // ---------------------------------------------------------------- ribbon
        public string GetCustomUI(string RibbonID)
        {
            return RibbonXml;
        }

        const string RibbonXml = @"<customUI xmlns=""http://schemas.microsoft.com/office/2009/07/customui"" onLoad=""OnRibbonLoad"">
  <ribbon>
    <tabs>
      <tab id=""litmanTab"" label=""LitManager"">
        <group id=""gCite"" label=""Citations"">
          <button id=""btnInsert"" label=""Insert Citation"" size=""large"" imageMso=""CitationInsert"" onAction=""OnInsert"" screentip=""Insert citation"" />
          <button id=""btnEdit"" label=""Edit Citation"" size=""large"" imageMso=""ReviewEditComment"" onAction=""OnEdit"" screentip=""Edit the citation at the cursor"" />
          <button id=""btnSuggest"" label=""Suggest"" size=""large"" imageMso=""ResearchPane"" onAction=""OnSuggest"" screentip=""Suggest references for the selected sentence"" />
          <button id=""btnBib"" label=""Bibliography"" size=""large"" imageMso=""BibliographyGallery"" onAction=""OnBibliography"" screentip=""Insert or update the bibliography"" />
          <button id=""btnRefresh"" label=""Refresh"" size=""large"" imageMso=""Refresh"" onAction=""OnRefresh"" screentip=""Update all citations and the bibliography"" />
          <button id=""btnMerge"" label=""Merge Citations"" size=""large"" imageMso=""MergeCells"" onAction=""OnMerge"" screentip=""Join citations that sit next to each other, including Zotero and EndNote ones"" />
        </group>
        <group id=""gStyle"" label=""Style"">
          <dropDown id=""ddStyle"" label=""Style"" showLabel=""false"" sizeString=""WWWWWWWWWWWWWWWWWWWWWWWW"" getItemCount=""StyleCount"" getItemLabel=""StyleLabel"" getItemID=""StyleId"" getSelectedItemIndex=""StyleSelected"" onAction=""OnStyle"" screentip=""Citation style for this document"" />
          <button id=""btnMoreStyles"" label=""More Styles…"" imageMso=""FindDialog"" onAction=""OnMoreStyles"" screentip=""Find a journal's style"" />
        </group>
        <group id=""gDoc"" label=""Document"">
          <button id=""btnConvert"" label=""Convert Zotero / EndNote"" imageMso=""ReplaceDialog"" onAction=""OnConvert"" screentip=""Turn Zotero, Mendeley or EndNote citations into LitManager citations"" />
          <button id=""btnZotero"" label=""Save Copy for Zotero"" imageMso=""FileSaveAs"" onAction=""OnZoteroCopy"" screentip=""Save a copy whose citations Zotero users can edit"" />
          <button id=""btnUnlink"" label=""Remove Field Codes"" imageMso=""HyperlinkRemove"" onAction=""OnUnlink"" screentip=""Turn citations into plain text, for the final submission"" />
        </group>
        <group id=""gPanel"" label=""Library"">
          <button id=""btnPanel"" label=""Panel"" size=""large"" imageMso=""FindDialog"" onAction=""OnTogglePane"" screentip=""Show or hide the LitManager panel"" />
          <button id=""btnOpenApp"" label=""Open LitManager"" imageMso=""FileOpen"" onAction=""OnOpenApp"" />
        </group>
      </tab>
    </tabs>
  </ribbon>
</customUI>";

        public void OnRibbonLoad(object ribbonUI) { ribbon = ribbonUI; }

        string ControlId(object control)
        {
            try { return (string)((dynamic)control).Id; } catch { return ""; }
        }

        // ---------------------------------------------------------------- task pane
        public void CTPFactoryAvailable(object CTPFactoryInst) { ctpFactory = CTPFactoryInst; }

        long WindowKey()
        {
            try { return (long)app.ActiveWindow.Hwnd; } catch { return 0; }
        }

        Pane GetPane(bool show)
        {
            if (ctpFactory == null) return null;
            long key = WindowKey();
            dynamic ctp;
            if (!panes.TryGetValue(key, out ctp))
            {
                ctp = ctpFactory.CreateCTP("LitManager.WordPane", "LitManager", app.ActiveWindow);
                ctp.Width = 360;
                panes[key] = ctp;
            }
            Pane pane = ctp.ContentControl as Pane;
            if (pane != null) pane.Owner = this;
            if (show) ctp.Visible = true;
            return pane;
        }

        public void OnTogglePane(object control)
        {
            Guard(() =>
            {
                long key = WindowKey();
                dynamic ctp;
                if (panes.TryGetValue(key, out ctp) && (bool)ctp.Visible) { ctp.Visible = false; return; }
                var p = GetPane(true);
                if (p != null) p.FocusSearch();
            });
        }

        // ---------------------------------------------------------------- commands
        void Guard(Action a, bool needService = true)
        {
            try
            {
                if (needService && !Api.Ensure())
                {
                    MessageBox.Show("LitManager is not running and could not be started.\nStart it from its shortcut and try again.",
                                    "LitManager", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return;
                }
                if (needService) Api.CheckVersion();
                a();
            }
            catch (Exception ex)
            {
                var inner = ex is System.Reflection.TargetInvocationException && ex.InnerException != null ? ex.InnerException : ex;
                MessageBox.Show(inner.Message, "LitManager", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        bool HasDocument()
        {
            try { return (int)app.Documents.Count > 0; } catch { return false; }
        }

        public void OnInsert(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                var p = GetPane(true);
                if (p != null) p.FocusSearch();
            });
        }

        public void OnSuggest(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                dynamic doc = app.ActiveDocument;
                dynamic sel = app.Selection;
                dynamic span = (int)sel.Start != (int)sel.End ? sel.Range : sel.Range.Sentences.Item(1);
                string text = (string)span.Text ?? "";
                text = text.Replace("\r", " ").Replace("\a", " ").Trim();
                if (text.Length < 15)
                {
                    MessageBox.Show("Select a sentence, or put the cursor in one.", "LitManager");
                    return;
                }
                // the citation goes at the end of the sentence, before its final punctuation
                int end = (int)span.End;
                while (end > (int)span.Start)
                {
                    string ch = (string)doc.Range(end - 1, end).Text;
                    if (ch == " " || ch == "\r" || ch == "\t" || ch == "\u00a0") end--;
                    else break;
                }
                string last = end > (int)span.Start ? (string)doc.Range(end - 1, end).Text : "";
                if (last == "." || last == ";" || last == ":" || last == ",") end--;
                dynamic target = doc.Range(end, end);
                var p = GetPane(true);
                if (p != null) p.ShowSuggestions(text, target, Citations.CitedItemIds(doc));
            });
        }

        public void OnEdit(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                CiteField cf = Citations.FieldAtSelection(app);
                if (cf == null)
                {
                    MessageBox.Show("Put the cursor in a citation first.", "LitManager");
                    return;
                }
                var p = GetPane(true);
                if (p != null) p.LoadForEdit(cf);
            });
        }

        public void OnBibliography(object control)
        {
            Guard(() => { if (HasDocument()) Citations.InsertBibliography(app); });
        }

        public void OnRefresh(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                Cursor.Current = Cursors.WaitCursor;
                int n = Citations.Refresh(app, app.ActiveDocument);
                app.StatusBar = n > 0 ? "LitManager: updated " + n + " citation fields" : "LitManager: no citations in this document";
            });
        }

        public void OnMerge(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                Cursor.Current = Cursors.WaitCursor;
                int[] r = Citations.MergeAll(app, app.ActiveDocument);
                if (r[1] > 0)
                    MessageBox.Show((r[0] > 0 ? "Merged " + r[0] + ". " : "") + r[1] + " Zotero/EndNote citation" + (r[1] == 1 ? "" : "s") +
                                    " could not be converted:\n" + Citations.LastConvertError, "LitManager");
                else
                    app.StatusBar = r[0] > 0 ? "LitManager: merged " + r[0] + " citation" + (r[0] == 1 ? "" : "s")
                                             : "LitManager: no neighbouring citations to merge";
            });
        }

        public void OnConvert(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                Cursor.Current = Cursors.WaitCursor;
                int[] r = Citations.ConvertForeign(app, app.ActiveDocument);
                string msg = r[0] == 0 ? "No Zotero, Mendeley or EndNote citations found."
                    : "Converted " + r[0] + " field" + (r[0] == 1 ? "" : "s") + ". Papers not yet in your library were added to its Inbox.";
                if (r[1] > 0) msg += "\n" + r[1] + " field" + (r[1] == 1 ? "" : "s") + " could not be read.";
                MessageBox.Show(msg, "LitManager");
            });
        }

        public void OnZoteroCopy(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                Cursor.Current = Cursors.WaitCursor;
                string path = Citations.SaveZoteroCopy(app, app.ActiveDocument);
                MessageBox.Show("Saved:\n" + path, "LitManager");
            });
        }

        public void OnUnlink(object control)
        {
            Guard(() =>
            {
                if (!HasDocument()) return;
                if (MessageBox.Show("Turn all citations and the bibliography in this document into plain text?\n" +
                                    "They can no longer be updated afterwards. Keep a copy of the document with live citations.",
                                    "LitManager", MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK) return;
                int n = Citations.Unlink(app.ActiveDocument);
                app.StatusBar = "LitManager: " + n + " fields turned into text";
            }, false);
        }

        public void OnOpenApp(object control)
        {
            Guard(() =>
            {
                try
                {
                    var psi = Api.StartInfo("");
                    if (psi != null) System.Diagnostics.Process.Start(psi);
                }
                catch { }
            }, false);
        }

        // ---------------------------------------------------------------- styles
        void LoadStyles()
        {
            try
            {
                var list = new List<Dictionary<string, object>>();
                foreach (var o in Api.A(Api.Get("/api/styles", 5000))) list.Add(Api.D(o));
                styleList = list;
            }
            catch { }
        }

        public int StyleCount(object control)
        {
            if (styleList.Count == 0 && Api.Alive()) LoadStyles();
            return Math.Max(styleList.Count, 1);
        }

        public string StyleLabel(object control, int index)
        {
            if (styleList.Count == 0) return "(start LitManager)";
            return index < styleList.Count ? Api.S(styleList[index], "title") : "";
        }

        public string StyleId(object control, int index)
        {
            if (styleList.Count == 0) return "none";
            return index < styleList.Count ? Api.S(styleList[index], "id") : "none";
        }

        public int StyleSelected(object control)
        {
            if (!HasDocument()) return 0;
            string cur = Citations.GetStyle(app.ActiveDocument);
            for (int i = 0; i < styleList.Count; i++)
                if (Api.S(styleList[i], "id") == cur) return i;
            return 0;
        }

        public void OnStyle(object control, string selectedId, int selectedIndex)
        {
            Guard(() =>
            {
                if (!HasDocument() || selectedId == "none") return;
                Citations.SetStyle(app.ActiveDocument, selectedId);
                Cursor.Current = Cursors.WaitCursor;
                Citations.Refresh(app, app.ActiveDocument);
            });
        }

        public void OnMoreStyles(object control)
        {
            Guard(() =>
            {
                using (var d = new StyleDialog())
                {
                    if (d.ShowDialog() == DialogResult.OK && d.Chosen != null)
                    {
                        LoadStyles();
                        try { ribbon.InvalidateControl("ddStyle"); } catch { }
                        if (HasDocument())
                        {
                            Citations.SetStyle(app.ActiveDocument, d.Chosen);
                            Citations.Refresh(app, app.ActiveDocument);
                            try { ribbon.InvalidateControl("ddStyle"); } catch { }
                        }
                    }
                }
            });
        }

        // ---------------------------------------------------------------- called by the panel
        internal void InsertCitation(List<Dictionary<string, object>> items)
        {
            if (!HasDocument()) throw new ApiException("Open a document first.");
            if (!Api.Ensure()) throw new ApiException("LitManager is not running.");
            Api.CheckVersion();
            Citations.Insert(app, items);
            try { app.ActiveWindow.SetFocus(); } catch { }
        }

        internal void InsertCitationAt(dynamic target, List<Dictionary<string, object>> items)
        {
            if (!HasDocument()) throw new ApiException("Open a document first.");
            if (!Api.Ensure()) throw new ApiException("LitManager is not running.");
            Api.CheckVersion();
            int pos = (int)target.Start;
            app.Selection.SetRange(pos, pos);
            Citations.Insert(app, items);
            try { app.ActiveWindow.SetFocus(); } catch { }
        }

        internal void UpdateCitation(CiteField cf, List<Dictionary<string, object>> items, bool manual)
        {
            if (!Api.Ensure()) throw new ApiException("LitManager is not running.");
            Api.CheckVersion();
            Citations.Update(app, cf, items, manual);
        }
    }
}
