// media-downloader - Launcher for main.py (tkinter)
// Build: csc-build.cmd media-downloader.cs
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class Launch {
    static string RawArgs() {
        string cl = Environment.CommandLine;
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

    [STAThread]
    static int Main() {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        string entry = Path.Combine(dir, "media-downloader.zip");
        if (!File.Exists(entry)) entry = Path.Combine(dir, "main.py");
        if (!File.Exists(entry)) {
            MessageBox.Show("找不到主程式：" + Path.Combine(dir, "media-downloader.zip"), "media-downloader");
            return 1;
        }

        string raw = RawArgs();
        string args = raw.Length > 0 ? "\"" + entry + "\" " + raw : "\"" + entry + "\"";

        try {
            Process.Start(new ProcessStartInfo {
                FileName = "python.exe",
                Arguments = args,
                UseShellExecute = false,
                CreateNoWindow = true,
            });
            return 0;
        } catch (Exception ex) {
            MessageBox.Show(
                "無法啟動 python.exe，請確認已安裝 Python 3 並加入 PATH。\n\n詳細錯誤：" + ex.Message,
                "media-downloader");
            return 1;
        }
    }
}
