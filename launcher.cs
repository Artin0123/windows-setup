using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;

// 需以 winexe 編譯（install-exe.ps1 已指定），否則開機會閃出主控台視窗
class Launcher {
    static readonly string ScoopRoot = GetScoopRoot();

    static string GetScoopRoot() {
        var env = Environment.GetEnvironmentVariable("SCOOP");
        if (!string.IsNullOrWhiteSpace(env))
            return env.Trim().Replace('/', '\\').TrimEnd('\\');

        foreach (var raw in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) {
            var dir = raw.Replace('/', '\\').Trim(' ', '"', '\\');
            if (dir.Length > 6 && dir.EndsWith("\\shims", StringComparison.OrdinalIgnoreCase) && File.Exists(dir + "\\scoop.ps1"))
                return dir.Substring(0, dir.Length - 6);
        }

        var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var xdg = Environment.GetEnvironmentVariable("XDG_CONFIG_HOME");
        var cfg = Path.Combine(string.IsNullOrWhiteSpace(xdg) ? Path.Combine(home, ".config") : xdg, "scoop\\config.json");
        try {
            if (File.Exists(cfg)) {
                var m = Regex.Match(File.ReadAllText(cfg), "\"root_path\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)+)\"");
                if (m.Success) {
                    var rp = Regex.Unescape(m.Groups[1].Value).Trim().Replace('/', '\\').TrimEnd('\\');
                    if (rp.Length > 0) return rp;
                }
            }
        } catch {}

        return Path.Combine(home, "scoop");
    }

    // 版本號每段數字補零到 20 位再比較，避免 int 溢位；無數字的資料夾一律排在版本號之後
    static string VersionKey(string name) {
        var parts = new List<string>();
        int i = 0;
        while (i < name.Length) {
            if (char.IsDigit(name[i])) {
                int start = i;
                while (i < name.Length && char.IsDigit(name[i])) i++;
                var num = name.Substring(start, i - start);
                parts.Add(num.Length < 20 ? num.PadLeft(20, '0') : num);
            } else {
                i++;
            }
        }
        return parts.Count > 0 ? "1:" + string.Join(".", parts.ToArray()) : "0:" + name;
    }

    static string FindTargetDir(string appName, string exeName) {
        var appRoot = Path.Combine(ScoopRoot, "apps", appName);
        try {
            var currentDir = Path.Combine(appRoot, "current");
            if (File.Exists(Path.Combine(currentDir, exeName))) return currentDir;

            if (!Directory.Exists(appRoot)) return null;
            string bestDir = null;
            string bestKey = null;
            foreach (var d in Directory.GetDirectories(appRoot)) {
                var name = Path.GetFileName(d);
                if (string.Equals(name, "current", StringComparison.OrdinalIgnoreCase)) continue;
                if (!File.Exists(Path.Combine(d, exeName))) continue;

                var key = VersionKey(name);
                if (bestKey == null || string.CompareOrdinal(key, bestKey) > 0) {
                    bestKey = key;
                    bestDir = d;
                }
            }
            return bestDir;
        } catch {
            return null;
        }
    }

    static bool IsProcessRunning(string processName) {
        var procs = Process.GetProcessesByName(processName);
        try {
            return procs.Length > 0;
        } finally {
            for (int i = 0; i < procs.Length; i++) procs[i].Dispose();
        }
    }

    static Process StartHidden(string exe, string args, string workDir) {
        if (!File.Exists(exe)) return null;
        try {
            return Process.Start(new ProcessStartInfo(exe, args) {
                WorkingDirectory = workDir,
                CreateNoWindow = true,
                UseShellExecute = false,
                WindowStyle = ProcessWindowStyle.Hidden
            });
        } catch {
            return null;
        }
    }

    static void Main() {
        if (!IsProcessRunning("syncthing")) {
            var sDir = FindTargetDir("syncthing", "syncthing.exe");
            if (sDir != null) {
                using (StartHidden(Path.Combine(sDir, "syncthing.exe"), "--no-console --no-browser", sDir)) {}
            }
        }

        if (!Directory.Exists("D:\\")) {
            var rDir = FindTargetDir("rclone", "rclone.exe");
            if (rDir != null) {
                var rcloneProc = StartHidden(
                    Path.Combine(rDir, "rclone.exe"),
                    "mount InfiniCLOUD: D: --vfs-disk-space-total-size 40G --vfs-cache-mode writes --dir-cache-time 1m --poll-interval 0 --vfs-cache-max-size 1G --network-mode --no-console --rc --rc-no-auth",
                    rDir
                );
                if (rcloneProc != null) {
                    try {
                        for (int i = 0; i < 150; i++) {
                            if (Directory.Exists("D:\\") || rcloneProc.HasExited) break;
                            Thread.Sleep(200);
                        }
                    } finally {
                        rcloneProc.Dispose();
                    }
                }
            }
        }
    }
}
