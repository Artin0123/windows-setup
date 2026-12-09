// ==========================================================================
//  Windows 底層輔助：深色視窗／滾動軸、防閃爍重繪、現代資料夾選取器與快速開啟
//  Windows 內建 csc.exe 為 C# 5 編譯器，不使用 $"..."、?.、nameof 等語法。
// ==========================================================================
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

namespace RcloneOperator
{
    internal static class NativeUi
    {
        public const int WS_EX_COMPOSITED = 0x02000000;
        private const int WM_SETREDRAW = 0x000B;

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int val, int size);

        [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)]
        private static extern int SetWindowTheme(IntPtr hwnd, string subApp, string subId);

        [DllImport("uxtheme.dll", EntryPoint = "#135")]
        private static extern int SetPreferredAppMode(int mode);

        [DllImport("uxtheme.dll", EntryPoint = "#133")]
        private static extern bool AllowDarkModeForWindow(IntPtr hwnd, bool allow);

        public static void EnableDpiAware()
        {
            try { SetProcessDPIAware(); } catch { }
        }

        public static void EnableDarkAppMode()
        {
            try { SetPreferredAppMode(2); } catch { }
        }

        public static void ApplyDarkTitleBar(IntPtr hwnd)
        {
            try
            {
                int dark = 1;
                DwmSetWindowAttribute(hwnd, 20, ref dark, 4);
                DwmSetWindowAttribute(hwnd, 19, ref dark, 4);
                AllowDarkModeForWindow(hwnd, true);
            }
            catch { }
        }

        public static void ApplyDarkScrollbar(IntPtr hwnd)
        {
            try
            {
                AllowDarkModeForWindow(hwnd, true);
                SetWindowTheme(hwnd, "DarkMode_Explorer", null);
            }
            catch { }
        }

        public static void SetRedraw(IntPtr hwnd, bool enable)
        {
            SendMessage(hwnd, WM_SETREDRAW, enable ? (IntPtr)1 : IntPtr.Zero, IntPtr.Zero);
        }
    }

    internal static class NativeFolder
    {
        [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
        private class DialogClass { }

        [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IDialog
        {
            [PreserveSig] int Show(IntPtr owner);
            void SetFileTypes(uint count, IntPtr filter);
            void SetFileTypeIndex(uint index);
            void GetFileTypeIndex(out uint index);
            void Advise(IntPtr events, out uint cookie);
            void Unadvise(uint cookie);
            void SetOptions(uint opts);
            void GetOptions(out uint opts);
            void SetDefaultFolder(IItem item);
            void SetFolder(IItem item);
            void GetFolder(out IItem item);
            void GetCurrentSelection(out IItem item);
            void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
            void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
            void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
            void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
            void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
            void GetResult(out IItem item);
        }

        [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        private interface IItem
        {
            void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
            void GetParent(out IItem ppsi);
            void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid, out IItem item);

        public static string Pick(IntPtr owner, string title, string initialDir)
        {
            IDialog dlg = null;
            try
            {
                dlg = (IDialog)new DialogClass();
                uint opts;
                dlg.GetOptions(out opts);
                dlg.SetOptions(opts | 0x20u | 0x40u);
                if (!string.IsNullOrEmpty(title)) dlg.SetTitle(title);

                if (!string.IsNullOrEmpty(initialDir) && Directory.Exists(initialDir))
                {
                    Guid iid = typeof(IItem).GUID;
                    IItem folder;
                    if (SHCreateItemFromParsingName(initialDir, IntPtr.Zero, ref iid, out folder) == 0 && folder != null)
                    {
                        dlg.SetFolder(folder);
                        Marshal.ReleaseComObject(folder);
                    }
                }
                if (dlg.Show(owner) != 0) return null;

                IItem res;
                dlg.GetResult(out res);
                if (res == null) return null;
                try { string path; res.GetDisplayName(0x80058000u, out path); return path; }
                finally { Marshal.ReleaseComObject(res); }
            }
            catch { return null; }
            finally { if (dlg != null) Marshal.ReleaseComObject(dlg); }
        }

        public static bool OpenFast(string dir)
        {
            try { Process.Start(new ProcessStartInfo(dir) { UseShellExecute = true }); return true; }
            catch { return false; }
        }
    }
}
