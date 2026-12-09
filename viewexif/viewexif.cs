// viewexif - Launcher for main.py (tkinter)
// Build: csc-build.cmd viewexif.cs
using System;
using System.Diagnostics;
using System.IO;

static class Program {
  static string RawArgs() {
    string cl = Environment.CommandLine;
    int i = 0;
    if (cl.Length > 0 && cl[0] == '"') {
      i = cl.IndexOf('"', 1);
      i = i < 0 ? cl.Length : i + 1;
    } else {
      while (i < cl.Length && !char.IsWhiteSpace(cl[i])) i++;
    }
    return cl.Substring(i).TrimStart();
  }

  [STAThread]
  static int Main() {
    string mainPy = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "main.py");
    if (!File.Exists(mainPy)) return 1;

    string raw = RawArgs();
    string args = raw.Length > 0 ? "\"" + mainPy + "\" " + raw : "\"" + mainPy + "\"";

    Process.Start(new ProcessStartInfo("python", args) {
      UseShellExecute = false,
      CreateNoWindow = true
    });
    return 0;
  }
}
