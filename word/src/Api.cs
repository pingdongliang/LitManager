// Talks to the LitManager app running on this computer (http://127.0.0.1:8765).
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace LitManager.Word
{
    public class ApiException : Exception
    {
        public ApiException(string m) : base(m) { }
    }

    public static class Api
    {
        public static string Base = "http://127.0.0.1:8765";
        static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue, RecursionLimit = 200 };

        public static string ToJson(object o) { return Json.Serialize(o); }
        public static object FromJson(string s) { return Json.DeserializeObject(s); }

        static WebClient Client(int timeoutMs)
        {
            var wc = new TimeoutWebClient(timeoutMs);
            wc.Proxy = null;
            wc.Encoding = Encoding.UTF8;
            return wc;
        }

        class TimeoutWebClient : WebClient
        {
            readonly int timeout;
            public TimeoutWebClient(int t) { timeout = t; }
            protected override WebRequest GetWebRequest(Uri address)
            {
                var r = base.GetWebRequest(address);
                r.Timeout = timeout;
                return r;
            }
        }

        static string Message(WebException e)
        {
            try
            {
                var resp = e.Response as HttpWebResponse;
                if (resp != null)
                {
                    using (var sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                    {
                        var d = FromJson(sr.ReadToEnd()) as Dictionary<string, object>;
                        if (d != null && d.ContainsKey("detail")) return Convert.ToString(d["detail"]);
                    }
                }
            }
            catch { }
            return "LitManager is not reachable (" + e.Message + ")";
        }

        public static object Get(string path, int timeoutMs = 30000)
        {
            try
            {
                using (var wc = Client(timeoutMs)) return FromJson(wc.DownloadString(Base + path));
            }
            catch (WebException e) { throw new ApiException(Message(e)); }
        }

        public static object Post(string path, object body, int timeoutMs = 120000)
        {
            try
            {
                using (var wc = Client(timeoutMs))
                {
                    wc.Headers[HttpRequestHeader.ContentType] = "application/json; charset=utf-8";
                    return FromJson(wc.UploadString(Base + path, "POST", ToJson(body)));
                }
            }
            catch (WebException e) { throw new ApiException(Message(e)); }
        }

        public static bool Alive()
        {
            try { Get("/api/status", 2500); return true; } catch { return false; }
        }

        /// <summary>How to start the app: LitManager.exe when installed, otherwise the development copy (pythonw run.py).</summary>
        public static ProcessStartInfo StartInfo(string args)
        {
            string dir = Registry.GetValue(@"HKEY_CURRENT_USER\Software\LitManager", "InstallDir", null) as string;
            if (string.IsNullOrEmpty(dir)) return null;
            string exe = Path.Combine(dir, "LitManager.exe");
            if (File.Exists(exe))
                return new ProcessStartInfo(exe, args) { WorkingDirectory = dir, UseShellExecute = false };
            string pyw = Path.Combine(dir, @"env\pythonw.exe");
            if (!File.Exists(pyw)) pyw = Path.Combine(dir, @"env\Scripts\pythonw.exe");
            if (!File.Exists(pyw)) return null;
            return new ProcessStartInfo(pyw, "\"" + Path.Combine(dir, "run.py") + "\" " + args)
            {
                WorkingDirectory = dir,
                UseShellExecute = false,
                CreateNoWindow = true
            };
        }

        /// <summary>Make sure the LitManager app is running; start it in the tray if not.</summary>
        public static bool Ensure()
        {
            if (Alive()) return true;
            try
            {
                var psi = StartInfo("--tray");
                if (psi == null) return false;
                Process.Start(psi);
                for (int i = 0; i < 40; i++)
                {
                    Thread.Sleep(500);
                    if (Alive()) return true;
                }
            }
            catch { }
            return false;
        }

        public const int NeedVersion = 3;

        /// <summary>The app must be at least as new as this add-in.</summary>
        public static void CheckVersion()
        {
            var st = D(Get("/api/status", 5000));
            int v = 0;
            int.TryParse(S(st, "version"), out v);
            if (v < NeedVersion)
                throw new ApiException("LitManager is running an older version than this Word add-in.\n" +
                                       "Quit LitManager from its tray icon and start it again.");
        }

        // ---- small helpers for the loosely typed JSON
        public static Dictionary<string, object> D(object o) { return o as Dictionary<string, object> ?? new Dictionary<string, object>(); }
        public static object[] A(object o)
        {
            var arr = o as object[];
            if (arr != null) return arr;
            var al = o as ArrayList;
            return al != null ? al.ToArray() : new object[0];
        }
        public static string S(Dictionary<string, object> d, string k)
        {
            object v;
            return d != null && d.TryGetValue(k, out v) && v != null ? Convert.ToString(v) : "";
        }
    }
}
