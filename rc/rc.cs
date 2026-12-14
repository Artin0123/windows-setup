using System;
using System.Diagnostics;
using System.IO;

class RcShim {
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
        var script = Environment.GetEnvironmentVariable("RC_SCRIPT");
        if (string.IsNullOrWhiteSpace(script)) {
            var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            script = Path.Combine(home, "uwu", "portable-tools", "rc", "rc.py");
        }
        if (!File.Exists(script)) {
            Console.Error.WriteLine("rc shim: 找不到 " + script);
            return 1;
        }

        // Ctrl+C 時讓子行程先完成收尾，避免 shim 提前結束
        Console.CancelKeyPress += (s, e) => { e.Cancel = true; };

        var raw = RawArgs();
        var pyArgs = string.IsNullOrEmpty(raw)
            ? "\"" + script + "\""
            : "\"" + script + "\" " + raw;

        var psi = new ProcessStartInfo("python", pyArgs) {
            UseShellExecute = false,
            CreateNoWindow = false,
            RedirectStandardOutput = false,
            RedirectStandardError = false,
            RedirectStandardInput = false
        };

        try {
            using (var p = Process.Start(psi)) {
                if (p == null) {
                    Console.Error.WriteLine("rc shim: 無法啟動 python");
                    return 1;
                }
                p.WaitForExit();
                return p.ExitCode;
            }
        } catch (Exception ex) {
            Console.Error.WriteLine("rc shim: " + ex.Message);
            return 1;
        }
    }
}
