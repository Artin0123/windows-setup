// ==========================================================================
//  核心邏輯：設定檔、WMI 掛載偵測、rclone 執行、VFS 刷新與路徑計畫
//  Windows 內建 csc.exe 為 C# 5 編譯器，不使用 $"..."、?.、nameof 等語法。
// ==========================================================================
#if !MODE_TRANSFER && !MODE_DELETE
#define MODE_TRANSFER
#endif

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;

namespace RcloneOperator
{
    internal enum OutKind { Normal, Head, Ok, Warn, Err, Cmd, Dim, Progress }

    internal sealed class Plan
    {
        public string Name = "", Verb = "copy", From = "", To = "", RefreshDir = "", Direction = "", Describe = "", RcAddr = "127.0.0.1:5572";
        public bool NeedsRefresh = false;
    }

    internal sealed class MountInfo
    {
        public string Remote = "";
        public char Drive = '\0';
        public string RcAddr = "127.0.0.1:5572";
    }

    internal sealed class Config
    {
        public const string FileName = "rclone-config.ini";

        public string FilePath = "";
        public string Remote = "";
        public string RemoteDrives = "";
        public string DownloadDir = "";
        public string UploadDir = "";
        public bool AutoDetected = false;
        public readonly List<MountInfo> Mounts = new List<MountInfo>();
        private readonly object _mountLock = new object();
        private string _lastPidSig = null;

        public bool HasLiveMounts { get { return Mounts.Count > 0; } }

        public static Config Load(string exeDir, bool skipRefresh)
        {
            Config c = new Config();
            c.FilePath = string.IsNullOrEmpty(exeDir) ? FileName : Path.Combine(exeDir, FileName);

            bool exists = File.Exists(c.FilePath);
            if (exists)
            {
                try
                {
                    string raw = File.ReadAllText(c.FilePath, Encoding.UTF8).TrimStart('\uFEFF');
                    foreach (string line0 in raw.Replace("\r\n", "\n").Split('\n'))
                    {
                        string line = line0.Trim();
                        if (line.Length == 0 || line[0] == ';' || line[0] == '#') continue;
                        int eq = line.IndexOf('=');
                        if (eq <= 0) continue;
                        string key = line.Substring(0, eq).Trim().ToLowerInvariant();
                        string val = RcloneCore.CleanPath(line.Substring(eq + 1));
                        if (key == "remote") c.Remote = val;
                        else if (key == "remotedrives") c.RemoteDrives = val;
                        else if (key == "downloaddir") c.DownloadDir = val;
                        else if (key == "uploaddir") c.UploadDir = val;
                    }
                }
                catch { }
            }

            if (!skipRefresh)
            {
                bool updated;
                if (c.RefreshMounts(out updated))
                {
                    if (updated || !exists) { c.AutoDetected = updated; c.Save(); }
                }
                else if (!exists)
                {
                    c.Save();
                }
            }
            return c;
        }

        private static string GetRclonePidSignature()
        {
            try
            {
                Process[] procs = Process.GetProcessesByName("rclone");
                if (procs == null || procs.Length == 0) return "";
                int[] ids = new int[procs.Length];
                for (int i = 0; i < procs.Length; i++)
                {
                    ids[i] = procs[i].Id;
                    try { procs[i].Dispose(); } catch { }
                }
                Array.Sort(ids);
                StringBuilder sb = new StringBuilder();
                for (int i = 0; i < ids.Length; i++)
                {
                    if (i > 0) sb.Append(',');
                    sb.Append(ids[i]);
                }
                return sb.ToString();
            }
            catch { return null; }
        }

        public bool RefreshMounts(out bool configUpdated)
        {
            lock (_mountLock)
            {
                configUpdated = false;
                string sig = GetRclonePidSignature();
                if (sig != null && sig == _lastPidSig)
                    return Mounts.Count > 0;

                _lastPidSig = sig;
                Mounts.Clear();
                if (sig == "") return false;

                HashSet<char> liveDrives = GetLiveRcloneDrives();
                if (liveDrives.Count == 0) return false;

                List<string> knownRemotes = QueryKnownRemotes();
                Mounts.AddRange(QueryRunningMounts(liveDrives, knownRemotes));
                if (Mounts.Count == 0) return false;

                MountInfo primary = Mounts[0];
                string newRemote = primary.Remote;
                string newDrive = primary.Drive.ToString();

                if (!string.Equals(Remote ?? "", newRemote, StringComparison.Ordinal) ||
                    !string.Equals(RemoteDrives ?? "", newDrive, StringComparison.OrdinalIgnoreCase))
                {
                    Remote = newRemote;
                    RemoteDrives = newDrive;
                    configUpdated = true;
                }

                if (string.IsNullOrEmpty(UploadDir))
                {
                    UploadDir = newDrive + ":\\";
                    configUpdated = true;
                }

                return true;
            }
        }

        private static HashSet<char> GetLiveRcloneDrives()
        {
            HashSet<char> set = new HashSet<char>();
            try
            {
                foreach (DriveInfo d in DriveInfo.GetDrives())
                {
                    if (string.Equals(d.DriveFormat, "FUSE-rclone", StringComparison.OrdinalIgnoreCase) &&
                        d.Name.Length >= 1)
                    {
                        set.Add(char.ToUpperInvariant(d.Name[0]));
                    }
                }
            }
            catch { }
            return set;
        }

        private static List<string> QueryKnownRemotes()
        {
            List<string> remotes = new List<string>();
            try
            {
                using (Process p = new Process())
                {
                    p.StartInfo = new ProcessStartInfo
                    {
                        FileName = "rclone",
                        Arguments = "listremotes",
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        RedirectStandardOutput = true,
                        StandardOutputEncoding = Encoding.UTF8
                    };
                    StringBuilder sb = new StringBuilder();
                    p.OutputDataReceived += delegate(object s, DataReceivedEventArgs e)
                    {
                        if (e.Data != null) lock (sb) { sb.AppendLine(e.Data); }
                    };
                    p.Start();
                    p.BeginOutputReadLine();
                    if (!p.WaitForExit(3000))
                    {
                        try { p.Kill(); } catch { }
                        return remotes;
                    }
                    p.WaitForExit();
                    string output;
                    lock (sb) { output = sb.ToString(); }
                    foreach (string raw in output.Replace("\r\n", "\n").Split('\n'))
                    {
                        string r = raw.Trim();
                        if (r.Length > 0) remotes.Add(r);
                    }
                    remotes.Sort(delegate(string a, string b) { return b.Length.CompareTo(a.Length); });
                }
            }
            catch { }
            return remotes;
        }

        private static string QueryRcFs(string rcAddr)
        {
            try
            {
                string addr = string.IsNullOrEmpty(rcAddr) ? "127.0.0.1:5572" : rcAddr;
                if (!addr.StartsWith("http://", StringComparison.OrdinalIgnoreCase) &&
                    !addr.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
                    addr = "http://" + addr;

                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(addr.TrimEnd('/') + "/vfs/stats");
                req.Method = "POST";
                req.ContentType = "application/json";
                req.Timeout = 500;
                byte[] body = Encoding.UTF8.GetBytes("{}");
                req.ContentLength = body.Length;
                using (Stream s = req.GetRequestStream()) s.Write(body, 0, body.Length);
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                using (StreamReader sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                {
                    string json = sr.ReadToEnd();
                    Match m = Regex.Match(json, "\"fs\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
                    if (m.Success)
                        return Regex.Unescape(m.Groups[1].Value);
                }
            }
            catch { }
            return "";
        }

        public static List<MountInfo> QueryRunningMounts(HashSet<char> liveDrives, List<string> knownRemotes)
        {
            List<MountInfo> results = new List<MountInfo>();
            HashSet<char> seenDrives = new HashSet<char>();
            try
            {
                using (ManagementObjectSearcher s = new ManagementObjectSearcher(
                    "SELECT CommandLine FROM Win32_Process WHERE Name LIKE 'rclone%'"))
                using (ManagementObjectCollection col = s.Get())
                {
                    foreach (ManagementBaseObject o in col)
                    {
                        string cmd = o["CommandLine"] as string;
                        MountInfo info;
                        if (TryParseMountCommand(cmd, liveDrives, knownRemotes, out info) && !seenDrives.Contains(info.Drive))
                        {
                            seenDrives.Add(info.Drive);
                            results.Add(info);
                        }
                    }
                }
            }
            catch { }
            return results;
        }

        public static bool TryParseMountCommand(string cmd, HashSet<char> liveDrives, List<string> knownRemotes, out MountInfo info)
        {
            info = null;
            if (string.IsNullOrEmpty(cmd)) return false;

            List<string> tokens = RcloneCore.SplitCommandLine(cmd);
            int idx = -1;
            for (int i = 1; i < tokens.Count; i++)
            {
                if (tokens[i].Equals("mount", StringComparison.OrdinalIgnoreCase) ||
                    tokens[i].Equals("nfsmount", StringComparison.OrdinalIgnoreCase))
                {
                    idx = i;
                    break;
                }
            }
            if (idx < 0) return false;

            string foundRemote = "";
            char foundDrive = '\0';
            string rcAddr = "127.0.0.1:5572";
            bool hasRc = false;

            for (int i = idx + 1; i < tokens.Count; i++)
            {
                string t = tokens[i];
                if (string.IsNullOrEmpty(t)) continue;

                if (t[0] == '-')
                {
                    if (t.Equals("--rc", StringComparison.OrdinalIgnoreCase))
                    {
                        hasRc = true;
                    }
                    else if (t.StartsWith("--rc-addr=", StringComparison.OrdinalIgnoreCase))
                    {
                        hasRc = true;
                        string v = t.Substring(10).Trim();
                        if (v.Length > 0) rcAddr = v;
                    }
                    else if (t.Equals("--rc-addr", StringComparison.OrdinalIgnoreCase) && i + 1 < tokens.Count)
                    {
                        hasRc = true;
                        string v = (tokens[++i] ?? "").Trim();
                        if (v.Length > 0) rcAddr = v;
                    }
                    continue;
                }

                if (foundDrive == '\0' && IsLiveDriveToken(t, liveDrives))
                    foundDrive = char.ToUpperInvariant(t[0]);
                else if (foundRemote.Length == 0 && knownRemotes != null && MatchKnownRemote(t, knownRemotes))
                    foundRemote = RcloneCore.NormRemote(t);
            }

            if (foundDrive != '\0' && foundRemote.Length == 0 && hasRc)
            {
                string rcFs = QueryRcFs(rcAddr);
                if (rcFs.Length > 0) foundRemote = RcloneCore.NormRemote(rcFs);
            }

            if (foundRemote.Length > 0 && foundDrive != '\0')
            {
                info = new MountInfo { Remote = foundRemote, Drive = foundDrive, RcAddr = rcAddr };
                return true;
            }
            return false;
        }

        private static bool IsLiveDriveToken(string t, HashSet<char> liveDrives)
        {
            if (t.Length < 2 || t.Length > 3 || t[1] != ':') return false;
            if (t.Length == 3 && t[2] != '\\' && t[2] != '/') return false;
            char ch = char.ToUpperInvariant(t[0]);
            return liveDrives == null || liveDrives.Contains(ch);
        }

        private static bool MatchKnownRemote(string t, List<string> knownRemotes)
        {
            foreach (string r in knownRemotes)
            {
                if (t.StartsWith(r, StringComparison.Ordinal)) return true;
            }
            return false;
        }

        public bool Save()
        {
            string text = "; Rclone Operator 設定檔（會自動同步目前執行中的 rclone mount）\r\n"
                + "remote = " + (Remote ?? "").Trim() + "\r\n"
                + "remoteDrives = " + (RemoteDrives ?? "").Trim() + "\r\n"
                + "downloadDir = " + (DownloadDir ?? "").Trim() + "\r\n"
                + "uploadDir = " + (UploadDir ?? "").Trim() + "\r\n";
            try { File.WriteAllText(FilePath, text, new UTF8Encoding(true)); return true; }
            catch { return false; }
        }

        public char RemoteDriveChar()
        {
            if (Mounts.Count > 0) return Mounts[0].Drive;
            string s = (RemoteDrives ?? "").Trim();
            foreach (char raw in s)
            {
                char ch = char.ToUpperInvariant(raw);
                if (ch >= 'A' && ch <= 'Z') return ch;
            }
            return '\0';
        }

        public bool IsRemoteDrive(char drive)
        {
            char up = char.ToUpperInvariant(drive);
            if (up < 'A' || up > 'Z') return false;
            if (Mounts.Count > 0)
            {
                foreach (MountInfo m in Mounts)
                    if (m.Drive == up) return true;
                return false;
            }
            foreach (char raw in (RemoteDrives ?? ""))
                if (char.ToUpperInvariant(raw) == up) return true;
            return false;
        }

        public MountInfo FindMountByDrive(char drive)
        {
            char up = char.ToUpperInvariant(drive);
            foreach (MountInfo m in Mounts)
                if (m.Drive == up) return m;
            return null;
        }

        public string Summary()
        {
            if (Mounts.Count == 0) return "";
            List<string> parts = new List<string>();
            foreach (MountInfo m in Mounts)
                parts.Add(m.Remote + " (" + m.Drive + ":)");
            return string.Join("  |  ", parts.ToArray());
        }
    }

    internal sealed class RcloneCore
    {
        private readonly Action<string, OutKind> _write;
        private readonly object _procLock = new object();
        private Process _current;

        private static readonly Regex StampRe =
            new Regex("^\\d{4}[-/]\\d{2}[-/]\\d{2} \\d{2}:\\d{2}:\\d{2}\\s+(\\w+):\\s?(.*)$", RegexOptions.Compiled);

        public RcloneCore(Action<string, OutKind> write) { _write = write; }

        public void KillCurrent()
        {
            lock (_procLock)
            {
                try { if (_current != null && !_current.HasExited) _current.Kill(); } catch { }
            }
        }

        private int Exec(string arguments, Action<string> onLine, out string errMsg)
        {
            errMsg = null;
            using (Process p = new Process())
            {
                p.StartInfo = new ProcessStartInfo
                {
                    FileName = "rclone",
                    Arguments = arguments,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Encoding.UTF8,
                    StandardErrorEncoding = Encoding.UTF8
                };
                try { p.StartInfo.WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile); } catch { }

                DataReceivedEventHandler h = delegate(object s, DataReceivedEventArgs e)
                {
                    if (e.Data != null && onLine != null) onLine(e.Data);
                };
                p.OutputDataReceived += h;
                p.ErrorDataReceived += h;

                try
                {
                    p.Start();
                    lock (_procLock) { _current = p; }
                    p.BeginOutputReadLine();
                    p.BeginErrorReadLine();
                    p.WaitForExit();
                    return p.ExitCode;
                }
                catch (Exception ex)
                {
                    errMsg = ex.Message;
                    return -1;
                }
                finally
                {
                    lock (_procLock) { _current = null; }
                }
            }
        }

        public int Run(string arguments)
        {
            _write("rclone " + arguments, OutKind.Cmd);
            string err;
            int code = Exec(arguments, Emit, out err);
            if (err != null) _write("無法啟動全域 rclone：" + err, OutKind.Err);
            return code;
        }

        public static string NormalizeRefreshDir(string dir)
        {
            return (dir ?? "").Replace('\\', '/').Trim('/');
        }

        public static string NormalizeRcAddr(string rcAddr)
        {
            string addr = (rcAddr ?? "").Trim();
            return addr.Length == 0 ? "127.0.0.1:5572" : addr;
        }

        public void RefreshMount(string dir, string rcAddr)
        {
            string cur = NormalizeRefreshDir(dir);
            string addr = NormalizeRcAddr(rcAddr);
            _write("正在刷新掛載點（dir=/" + cur + "）…", OutKind.Dim);

            string firstErr = "";
            while (true)
            {
                string args = "rc vfs/refresh"
                    + (cur.Length > 0 ? " dir=" + Q(cur) : "")
                    + " recursive=false --rc-addr " + Q(addr);

                StringBuilder sb = new StringBuilder();
                string err;
                int code = Exec(args, delegate(string l) { lock (sb) { sb.AppendLine(l); } }, out err);
                string output = err ?? sb.ToString();

                string bad = null;
                Match errM = Regex.Match(output, "\"error\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
                if (errM.Success)
                {
                    bad = Regex.Unescape(errM.Groups[1].Value);
                }
                else
                {
                    Match resM = Regex.Match(output, "\"result\"\\s*:\\s*\\{([^}]*)\\}");
                    if (resM.Success)
                    {
                        foreach (Match m in Regex.Matches(resM.Groups[1].Value, "\"((?:[^\"\\\\]|\\\\.)*)\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\""))
                        {
                            if (m.Groups[2].Value != "OK") { bad = Regex.Unescape(m.Groups[2].Value); break; }
                        }
                    }
                }

                if (code == 0 && bad == null)
                {
                    _write("掛載點已刷新：/" + cur, OutKind.Ok);
                    return;
                }

                if (firstErr.Length == 0) firstErr = bad ?? FirstNonEmptyLine(output);

                if (code == 0 && cur.Length > 0)
                {
                    int idx = cur.LastIndexOf('/');
                    cur = idx < 0 ? "" : cur.Substring(0, idx);
                    continue;
                }
                break;
            }
            _write("刷新失敗（不影響剛剛的結果）：" + firstErr, OutKind.Warn);
        }

        private static string FirstNonEmptyLine(string s)
        {
            if (s == null) return "";
            foreach (string l in s.Split('\n'))
                if (l.Trim().Length > 0) return l.Trim();
            return "";
        }

        private void Emit(string raw)
        {
            string line = (raw ?? "").TrimEnd();
            if (line.Trim().Length == 0) return;

            string level = null, msg = line;
            Match m = StampRe.Match(line);
            if (m.Success) { level = m.Groups[1].Value.ToUpperInvariant(); msg = m.Groups[2].Value; }

            if (level == "ERROR" || level == "CRITICAL" || level == "FATAL" || level == "PANIC")
            { _write(msg, OutKind.Err); return; }
            if (level == "WARNING" || level == "WARN")
            { _write(msg, OutKind.Warn); return; }
            if (IsStats(msg)) { _write(msg.Trim(), OutKind.Progress); return; }

            _write(msg, OutKind.Normal);
        }

        private static bool IsStats(string s)
        {
            string t = (s ?? "").Trim();
            if (t.Length == 0) return false;
            if (t.StartsWith("Transferred:") || t.StartsWith("Checks:") || t.StartsWith("Deleted:") ||
                t.StartsWith("Renamed:") || t.StartsWith("Moved:") || t.StartsWith("Elapsed time:"))
                return true;
            return Regex.IsMatch(t, "\\d+(\\.\\d+)?\\s*%") && Regex.IsMatch(t, "ETA|B/s|/");
        }

        public static bool TryPlan(string src, Config cfg,
            string downloadDir, string uploadDir, out Plan plan, out string err)
        {
            plan = null; err = null;
            char drive;
            if (!TryGetDrive(src, out drive)) { err = "無法判斷磁碟代號（不支援 UNC 路徑）：" + src; return false; }
            if (!File.Exists(src) && !Directory.Exists(src)) { err = "找不到這個項目：" + src; return false; }

            MountInfo srcMount = cfg.FindMountByDrive(drive);
            bool isRemote = (srcMount != null);
            bool isDir = Directory.Exists(src);

#if MODE_TRANSFER
            if (isRemote)
            {
                string relRemote = RemoteRelFromMount(src);
                if (relRemote.Length == 0) { err = "不支援下載整個磁碟根目錄。"; return false; }
                string destRoot = Expand(downloadDir);
                if (string.IsNullOrEmpty(destRoot)) { err = "尚未設定下載位置，請先在下方選取下載位置。"; return false; }

                string relWin = relRemote.Replace('/', '\\');
                plan = new Plan
                {
                    Name = Path.GetFileName(relWin),
                    Verb = isDir ? "copy" : "copyto",
                    From = JoinRemote(srcMount.Remote, relRemote),
                    To = Path.Combine(destRoot, relWin),
                    RefreshDir = "",
                    NeedsRefresh = false,
                    Direction = "下載",
                    RcAddr = srcMount.RcAddr
                };
                plan.Describe = plan.From + "\r\n      → " + plan.To;
                return true;
            }

            string ulPath = Expand(uploadDir);
            if (string.IsNullOrEmpty(ulPath)) { err = "尚未設定上傳位置，請先在下方選取上傳位置。"; return false; }
            char ulDrive;
            MountInfo ulMount = TryGetDrive(ulPath, out ulDrive) ? cfg.FindMountByDrive(ulDrive) : null;
            if (ulMount == null)
            { err = "上傳位置必須是遠端掛載磁碟內的路徑：" + ulPath; return false; }

            string norm = src.TrimEnd('\\', '/');
            string name = Path.GetFileName(norm);
            if (string.IsNullOrEmpty(name)) { err = "不能上傳整個磁碟根目錄：" + src; return false; }

            string up = RemoteRelFromMount(ulPath);
            string relTarget = (up.Length == 0 ? name : up + "/" + name);
            string target = JoinRemote(ulMount.Remote, relTarget);
            plan = new Plan
            {
                Name = name,
                Verb = isDir ? "copy" : "copyto",
                From = norm,
                To = target,
                RefreshDir = "/" + up,
                NeedsRefresh = true,
                Direction = "上傳",
                Describe = norm + "\r\n      → " + target,
                RcAddr = ulMount.RcAddr
            };
            return true;
#else
            if (!isRemote) { err = "「" + src + "」不是遠端掛載磁碟，已拒絕刪除本機項目。"; return false; }
            string relRemote = RemoteRelFromMount(src);
            if (relRemote.Length == 0) { err = "不能刪除整個磁碟根目錄。"; return false; }

            plan = new Plan
            {
                Name = Path.GetFileName(relRemote.Replace('/', '\\')),
                Verb = isDir ? "purge" : "deletefile",
                From = JoinRemote(srcMount.Remote, relRemote),
                RefreshDir = ParentRemoteDir(relRemote),
                NeedsRefresh = true,
                Direction = "刪除",
                RcAddr = srcMount.RcAddr
            };
            plan.Describe = plan.From;
            return true;
#endif
        }

        public static string JoinRemote(string remote, string rel)
        {
            string r = NormRemote(remote);
            string p = (rel ?? "").TrimStart('/');
            if (r.EndsWith(":")) return r + "/" + p;
            if (r.EndsWith("/")) return r + p;
            return r + "/" + p;
        }

        public static string NormRemote(string r)
        {
            string t = CleanPath(r);
            if (t.Length == 0) return "";
            return t.IndexOf(':') >= 0 ? t : t + ":";
        }

        public static List<string> SplitCommandLine(string cmd)
        {
            List<string> list = new List<string>();
            if (string.IsNullOrEmpty(cmd)) return list;

            StringBuilder cur = new StringBuilder();
            bool inQuotes = false;
            bool hasToken = false;

            for (int i = 0; i < cmd.Length; i++)
            {
                char c = cmd[i];
                if (c == '\\')
                {
                    int bs = 0;
                    while (i < cmd.Length && cmd[i] == '\\') { bs++; i++; }
                    if (i < cmd.Length && cmd[i] == '"')
                    {
                        cur.Append('\\', bs / 2);
                        if ((bs % 2) == 1) cur.Append('"');
                        else inQuotes = !inQuotes;
                    }
                    else
                    {
                        cur.Append('\\', bs);
                        i--;
                    }
                    hasToken = true;
                }
                else if (c == '"')
                {
                    inQuotes = !inQuotes;
                    hasToken = true;
                }
                else if (char.IsWhiteSpace(c) && !inQuotes)
                {
                    if (hasToken)
                    {
                        list.Add(cur.ToString());
                        cur.Length = 0;
                        hasToken = false;
                    }
                }
                else
                {
                    cur.Append(c);
                    hasToken = true;
                }
            }
            if (hasToken) list.Add(cur.ToString());
            return list;
        }

        public static string CleanPath(string s) { return (s ?? "").Trim().Trim('"').Trim(); }

        public static string Expand(string s)
        {
            try { return string.IsNullOrEmpty(s) ? "" : Environment.ExpandEnvironmentVariables(s); }
            catch { return s ?? ""; }
        }

        public static string RemoteRelFromMount(string path)
        {
            string full;
            try { full = Path.GetFullPath(path); } catch { full = path; }
            return full.Length <= 3 ? "" : full.Substring(3).Trim('\\').Replace('\\', '/');
        }

        public static string ParentRemoteDir(string rel)
        {
            int i = string.IsNullOrEmpty(rel) ? -1 : rel.LastIndexOf('/');
            return i <= 0 ? "/" : rel.Substring(0, i);
        }

        public static bool TryGetDrive(string path, out char drive)
        {
            drive = '\0';
            try
            {
                string root = Path.GetPathRoot(path);
                if (!string.IsNullOrEmpty(root) && !root.StartsWith("\\\\") && !root.StartsWith("//")
                    && root.Length >= 2 && root[1] == ':')
                {
                    drive = char.ToUpperInvariant(root[0]);
                    return drive >= 'A' && drive <= 'Z';
                }
            }
            catch { }
            return false;
        }

        public static string Q(string s)
        {
            string t = Regex.Replace(s ?? "", @"(\\+)$", "$1$1");
            return "\"" + t + "\"";
        }
    }
}
