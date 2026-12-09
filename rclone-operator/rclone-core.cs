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
using System.Text;
using System.Text.RegularExpressions;

namespace RcloneOperator
{
    internal enum OutKind { Normal, Head, Ok, Warn, Err, Cmd, Dim, Progress }

    internal sealed class Plan
    {
        public string Name = "", Verb = "copy", From = "", To = "", RefreshDir = "/", Direction = "", Describe = "";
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

        public static Config Load(string exeDir)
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

            if (string.IsNullOrEmpty(c.Remote) || string.IsNullOrEmpty(c.RemoteDrives))
            {
                if (c.TryDetectMount()) { c.AutoDetected = true; c.Save(); }
                else if (!exists) c.Save();
            }
            return c;
        }

        public bool TryDetectMount()
        {
            try
            {
                using (ManagementObjectSearcher s = new ManagementObjectSearcher(
                    "SELECT CommandLine FROM Win32_Process WHERE Name LIKE 'rclone%'"))
                using (ManagementObjectCollection col = s.Get())
                {
                    foreach (ManagementBaseObject o in col)
                    {
                        string cmd = o["CommandLine"] as string;
                        if (string.IsNullOrEmpty(cmd)) continue;

                        List<string> tokens = new List<string>();
                        foreach (Match m in Regex.Matches(cmd, "\"([^\"]+)\"|(\\S+)"))
                            tokens.Add(m.Groups[1].Success ? m.Groups[1].Value : m.Groups[2].Value);

                        int idx = tokens.FindIndex(delegate(string t)
                        {
                            return t.Equals("mount", StringComparison.OrdinalIgnoreCase)
                                || t.Equals("nfsmount", StringComparison.OrdinalIgnoreCase);
                        });
                        if (idx < 0) continue;

                        string foundRemote = "", foundDrive = "";
                        for (int i = idx + 1; i < tokens.Count; i++)
                        {
                            string t = tokens[i];
                            if (t.StartsWith("-")) continue;
                            if (foundDrive.Length == 0 && Regex.IsMatch(t, @"^[A-Za-z]:\\?$"))
                                foundDrive = char.ToUpperInvariant(t[0]).ToString();
                            else if (foundRemote.Length == 0 && t.Length > 2 && t.IndexOf(':') > 0)
                                foundRemote = t.Substring(0, t.IndexOf(':') + 1);
                        }

                        if (foundRemote.Length > 0 && foundDrive.Length > 0)
                        {
                            if (string.IsNullOrEmpty(Remote)) Remote = foundRemote;
                            if (string.IsNullOrEmpty(RemoteDrives)) RemoteDrives = foundDrive;
                            return true;
                        }
                    }
                }
            }
            catch { }
            return false;
        }

        public bool Save()
        {
            string text = "; Rclone Operator 設定檔（刪除此檔後重開會重新偵測掛載點）\r\n"
                + "remote = " + (Remote ?? "").Trim() + "\r\n"
                + "remoteDrives = " + (RemoteDrives ?? "").Trim() + "\r\n"
                + "downloadDir = " + (DownloadDir ?? "").Trim() + "\r\n"
                + "uploadDir = " + (UploadDir ?? "").Trim() + "\r\n";
            try { File.WriteAllText(FilePath, text, new UTF8Encoding(true)); return true; }
            catch { return false; }
        }

        public char RemoteDriveChar()
        {
            string s = (RemoteDrives ?? "").Trim();
            if (s.Length == 0) return '\0';
            char ch = char.ToUpperInvariant(s[0]);
            return (ch >= 'A' && ch <= 'Z') ? ch : '\0';
        }

        public string Summary()
        {
            string r = RcloneCore.NormRemote(Remote);
            char d = RemoteDriveChar();
            return (string.IsNullOrEmpty(r) || d == '\0') ? "" : r + " (" + d + ":)";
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
            Process p = new Process();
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
                lock (_procLock) { _current = null; }
                return p.ExitCode;
            }
            catch (Exception ex)
            {
                lock (_procLock) { _current = null; }
                errMsg = ex.Message;
                return -1;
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

        public void RefreshMount(string dir)
        {
            string cur = (dir ?? "").Replace('\\', '/').Trim('/');
            _write("正在刷新掛載點（dir=/" + cur + "）…", OutKind.Dim);

            string firstErr = "";
            while (true)
            {
                string args = "rc vfs/refresh"
                    + (cur.Length > 0 ? " dir=" + Q(cur) : "")
                    + " recursive=false --rc-addr 127.0.0.1:5572";

                StringBuilder sb = new StringBuilder();
                string err;
                int code = Exec(args, delegate(string l) { lock (sb) { sb.AppendLine(l); } }, out err);
                string output = err ?? sb.ToString();

                string bad = null;
                foreach (Match m in Regex.Matches(output, "\"((?:[^\"\\\\]|\\\\.)*)\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\""))
                {
                    if (m.Groups[1].Value == "error" || m.Groups[2].Value != "OK") { bad = m.Groups[2].Value; break; }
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

        public static bool TryPlan(string src, string remote, char remoteDrive,
            string downloadDir, string uploadDir, out Plan plan, out string err)
        {
            plan = null; err = null;
            char drive;
            if (!TryGetDrive(src, out drive)) { err = "無法判斷磁碟代號（不支援 UNC 路徑）：" + src; return false; }
            if (!File.Exists(src) && !Directory.Exists(src)) { err = "找不到這個項目：" + src; return false; }

            bool isRemote = (drive == remoteDrive);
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
                    From = remote + "/" + relRemote,
                    To = Path.Combine(destRoot, relWin),
                    RefreshDir = ParentRemoteDir(relRemote),
                    Direction = "下載"
                };
                plan.Describe = plan.From + "\r\n      → " + plan.To;
                return true;
            }

            string ulPath = Expand(uploadDir);
            if (string.IsNullOrEmpty(ulPath)) { err = "尚未設定上傳位置，請先在下方選取上傳位置。"; return false; }
            char ulDrive;
            if (!TryGetDrive(ulPath, out ulDrive) || ulDrive != remoteDrive)
            { err = "上傳位置必須是遠端掛載磁碟內的路徑：" + ulPath; return false; }

            string norm = src.TrimEnd('\\', '/');
            string name = Path.GetFileName(norm);
            if (string.IsNullOrEmpty(name)) { err = "不能上傳整個磁碟根目錄：" + src; return false; }

            string up = RemoteRelFromMount(ulPath);
            string target = remote + "/" + (up.Length == 0 ? name : up + "/" + name);
            plan = new Plan
            {
                Name = name,
                Verb = isDir ? "copy" : "copyto",
                From = norm,
                To = target,
                RefreshDir = "/" + up,
                Direction = "上傳",
                Describe = norm + "\r\n      → " + target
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
                From = remote + "/" + relRemote,
                RefreshDir = ParentRemoteDir(relRemote),
                Direction = "刪除"
            };
            plan.Describe = plan.From;
            return true;
#endif
        }

        public static string NormRemote(string r)
        {
            string t = CleanPath(r);
            return (t.Length == 0 || t.EndsWith(":")) ? t : t + ":";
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
            string t = s ?? "";
            if (t.EndsWith("\\")) t += "\\";
            return "\"" + t + "\"";
        }
    }
}
