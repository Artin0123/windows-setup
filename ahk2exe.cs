// ahk2exe.cs - 將 AutoHotkey v2 腳本打包為單檔 exe（透過 Win32 Resource API，免安裝官方 Ahk2Exe）
// 編譯：csc-build.cmd exe ahk2exe.cs
// 用法：
//   ahk2exe.exe <script.ahk> [out.exe] [--base <AutoHotkey64.exe>] [--icon <icon.ico>]
//   ahk2exe.exe --find
// 退出碼：0=成功，2=找不到 AutoHotkey v2，1=其他錯誤
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32;

static class Ahk2Exe {
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern IntPtr BeginUpdateResource(string pFileName, bool bDeleteExistingResources);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool UpdateResource(IntPtr hUpdate, IntPtr lpType, IntPtr lpName, ushort wLanguage, byte[] lpData, uint cbData);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool EndUpdateResource(IntPtr hUpdate, bool fDiscard);

    static string FindAutoHotkeyV2() {
        // 1. 註冊表（支援使用者級 HKCU、系統級 HKLM 與任意自訂安裝路徑）
        foreach (var root in new[] { Registry.CurrentUser, Registry.LocalMachine }) {
            try {
                using (var key = root.OpenSubKey(@"Software\AutoHotkey")) {
                    if (key == null) continue;
                    var dir = key.GetValue("InstallDir") as string;
                    if (string.IsNullOrWhiteSpace(dir)) continue;
                    dir = dir.Trim().TrimEnd('\\');
                    foreach (var rel in new[] { @"v2\AutoHotkey64.exe", "AutoHotkey64.exe" }) {
                        var cand = Path.Combine(dir, rel);
                        if (File.Exists(cand)) return cand;
                    }
                }
            } catch {}
        }

        // 2. PATH（若使用者自行加入 PATH 或使用可攜版）
        foreach (var raw in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) {
            var dir = raw.Replace('/', '\\').Trim(' ', '"', '\\');
            if (dir.Length == 0) continue;
            var cand = Path.Combine(dir, "AutoHotkey64.exe");
            if (File.Exists(cand)) return cand;
        }

        // 3. 常見預設路徑與 Scoop
        var localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var progFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        var scoop = Environment.GetEnvironmentVariable("SCOOP");
        if (string.IsNullOrWhiteSpace(scoop))
            scoop = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "scoop");
        else
            scoop = scoop.Trim().Replace('/', '\\').TrimEnd('\\');

        var candidates = new List<string> {
            Path.Combine(localApp, @"Programs\AutoHotkey\v2\AutoHotkey64.exe"),
            Path.Combine(progFiles, @"AutoHotkey\v2\AutoHotkey64.exe"),
            Path.Combine(scoop, @"apps\autohotkey\current\v2\AutoHotkey64.exe"),
            Path.Combine(scoop, @"apps\autohotkey\current\AutoHotkey64.exe")
        };
        foreach (var cand in candidates) {
            if (File.Exists(cand)) return cand;
        }
        return null;
    }

    static void EmbedIcon(IntPtr hUpdate, string icoPath) {
        var ico = File.ReadAllBytes(icoPath);
        if (ico.Length < 6 || BitConverter.ToUInt16(ico, 0) != 0 || BitConverter.ToUInt16(ico, 2) != 1)
            throw new Exception("無效的 .ico 檔案：" + icoPath);

        ushort count = BitConverter.ToUInt16(ico, 4);
        if (count == 0 || ico.Length < 6 + count * 16)
            throw new Exception("損毀的 .ico 檔案：" + icoPath);

        // 組裝 RT_GROUP_ICON（標頭 6 bytes + 每筆 GRPICONDIRENTRY 14 bytes）
        var grp = new byte[6 + count * 14];
        Array.Copy(ico, 0, grp, 0, 6);

        for (int i = 0; i < count; i++) {
            int srcOff = 6 + i * 16;
            int dstOff = 6 + i * 14;
            int imgSize = (int)BitConverter.ToUInt32(ico, srcOff + 8);
            int imgOff  = (int)BitConverter.ToUInt32(ico, srcOff + 12);
            if (imgOff < 0 || imgSize <= 0 || imgOff + imgSize > ico.Length)
                throw new Exception("無效的 .ico 影像區段");

            ushort iconId = (ushort)(500 + i);
            var imgData = new byte[imgSize];
            Array.Copy(ico, imgOff, imgData, 0, imgSize);

            if (!UpdateResource(hUpdate, (IntPtr)3, (IntPtr)iconId, 0x0409, imgData, (uint)imgData.Length))
                throw new Exception("寫入 RT_ICON 失敗，錯誤碼：" + Marshal.GetLastWin32Error());

            Array.Copy(ico, srcOff, grp, dstOff, 12);
            grp[dstOff + 12] = (byte)(iconId & 0xFF);
            grp[dstOff + 13] = (byte)((iconId >> 8) & 0xFF);
        }

        // AutoHotkey v2 主程式與系統匣預設圖示的 RT_GROUP_ICON 資源 ID 為 159
        if (!UpdateResource(hUpdate, (IntPtr)14, (IntPtr)159, 0x0409, grp, (uint)grp.Length))
            throw new Exception("寫入 RT_GROUP_ICON 失敗，錯誤碼：" + Marshal.GetLastWin32Error());
    }

    static void Pack(string baseExe, string scriptPath, string outExe, string iconPath) {
        var outDir = Path.GetDirectoryName(Path.GetFullPath(outExe));
        if (!string.IsNullOrEmpty(outDir)) Directory.CreateDirectory(outDir);

        File.Copy(baseExe, outExe, true);
        var data = File.ReadAllBytes(scriptPath);
        var h = BeginUpdateResource(outExe, false);
        if (h == IntPtr.Zero)
            throw new Exception("BeginUpdateResource 失敗，錯誤碼：" + Marshal.GetLastWin32Error());

        // AutoHotkey v2 以 .exe 作為 Base 時，內嵌腳本放在 RT_RCDATA (10)、整數資源 ID 1
        bool ok = UpdateResource(h, (IntPtr)10, (IntPtr)1, 0x0409, data, (uint)data.Length);
        if (!ok) {
            EndUpdateResource(h, true);
            throw new Exception("UpdateResource 失敗，錯誤碼：" + Marshal.GetLastWin32Error());
        }
        if (!string.IsNullOrEmpty(iconPath)) {
            try {
                EmbedIcon(h, iconPath);
            } catch {
                EndUpdateResource(h, true);
                throw;
            }
        }
        if (!EndUpdateResource(h, false))
            throw new Exception("EndUpdateResource 失敗，錯誤碼：" + Marshal.GetLastWin32Error());
    }

    static int Main(string[] args) {
        if (args.Length == 1 && args[0] == "--find") {
            var found = FindAutoHotkeyV2();
            if (found == null) return 2;
            Console.WriteLine(found);
            return 0;
        }

        string scriptPath = null;
        string outExe = null;
        string baseExe = null;
        string iconPath = null;

        for (int i = 0; i < args.Length; i++) {
            if (args[i] == "--base" && i + 1 < args.Length) {
                baseExe = args[++i];
            } else if (args[i] == "--icon" && i + 1 < args.Length) {
                iconPath = args[++i];
            } else if (scriptPath == null) {
                scriptPath = args[i];
            } else if (outExe == null) {
                outExe = args[i];
            }
        }

        if (string.IsNullOrEmpty(scriptPath)) {
            Console.Error.WriteLine("用法：ahk2exe.exe <script.ahk> [out.exe] [--base <AutoHotkey64.exe>] [--icon <icon.ico>]");
            return 1;
        }
        if (!File.Exists(scriptPath)) {
            Console.Error.WriteLine("找不到腳本：" + scriptPath);
            return 1;
        }
        if (!string.IsNullOrEmpty(iconPath) && !File.Exists(iconPath)) {
            Console.Error.WriteLine("找不到指定的圖示檔案：" + iconPath);
            return 1;
        }
        if (string.IsNullOrEmpty(outExe)) {
            outExe = Path.ChangeExtension(scriptPath, ".exe");
        }
        if (string.IsNullOrEmpty(baseExe)) {
            baseExe = FindAutoHotkeyV2();
            if (baseExe == null) {
                Console.Error.WriteLine("找不到 AutoHotkey v2（AutoHotkey64.exe）");
                return 2;
            }
        } else if (!File.Exists(baseExe)) {
            Console.Error.WriteLine("找不到指定的 Base 檔案：" + baseExe);
            return 1;
        }

        try {
            Pack(baseExe, scriptPath, outExe, iconPath);
            return 0;
        } catch (Exception ex) {
            Console.Error.WriteLine("打包失敗：" + ex.Message);
            return 1;
        }
    }
}
