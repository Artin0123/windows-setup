using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;

class FfmpegShim {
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

    static string FindTargetExe(string appName, string relativeExe) {
        var appRoot = Path.Combine(GetScoopRoot(), "apps", appName);
        try {
            var currentExe = Path.Combine(appRoot, "current", relativeExe);
            if (File.Exists(currentExe)) return currentExe;

            if (!Directory.Exists(appRoot)) return null;
            string bestExe = null;
            string bestKey = null;
            foreach (var d in Directory.GetDirectories(appRoot)) {
                var name = Path.GetFileName(d);
                if (string.Equals(name, "current", StringComparison.OrdinalIgnoreCase)) continue;

                var candidate = Path.Combine(d, relativeExe);
                if (!File.Exists(candidate)) continue;

                var key = VersionKey(name);
                if (bestKey == null || string.CompareOrdinal(key, bestKey) > 0) {
                    bestKey = key;
                    bestExe = candidate;
                }
            }
            return bestExe;
        } catch {
            return null;
        }
    }

    // 取出原始命令列中「執行檔之後」的部分，原樣轉交，保留所有引號與空字串引數
    static string RawArgs() {
        var cl = Environment.CommandLine;
        int i = 0;
        while (i < cl.Length && char.IsWhiteSpace(cl[i])) i++;
        if (i < cl.Length && cl[i] == '"') {
            i = cl.IndexOf('"', i + 1);
            i = i < 0 ? cl.Length : i + 1;
        } else {
            while (i < cl.Length && !char.IsWhiteSpace(cl[i])) i++;
        }
        return cl.Substring(i).TrimStart();
    }

    static int Main(string[] args) {
        var exe = FindTargetExe("kdenlive", Path.Combine("bin", "ffmpeg.exe"));
        if (exe == null) {
            Console.Error.WriteLine("ffmpeg shim: 找不到 kdenlive 的 bin\\ffmpeg.exe");
            return 1;
        }

        // Ctrl+C 時讓子行程先完成收尾與寫檔，避免 shim 提前結束
        Console.CancelKeyPress += (s, e) => { e.Cancel = true; };

        var psi = new ProcessStartInfo(exe, RawArgs()) {
            UseShellExecute = false,
            CreateNoWindow = false,
            RedirectStandardOutput = false,
            RedirectStandardError = false,
            RedirectStandardInput = false
        };
        using (var p = Process.Start(psi)) {
            if (p == null) {
                Console.Error.WriteLine("ffmpeg shim: 無法啟動 " + exe);
                return 1;
            }
            p.WaitForExit();
            return p.ExitCode;
        }
    }
}
