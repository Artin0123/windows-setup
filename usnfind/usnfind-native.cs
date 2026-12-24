// ==========================================================================
//  UsnFind — Windows 底層介面、現代資料夾選取器、檔案總管右鍵選單與雙緩衝清單
//  Windows 內建 csc.exe 為 C# 5 編譯器，不使用 $"..."、?.、nameof 等語法。
// ==========================================================================
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Win32;

namespace UsnFind
{
    internal static class NativeUi
    {
        private static readonly IntPtr DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = new IntPtr(-4);

        [DllImport("user32.dll")]
        private static extern bool SetProcessDpiAwarenessContext(IntPtr value);

        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int val, int size);

        [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)]
        private static extern int SetWindowTheme(IntPtr hwnd, string subApp, string subId);

        [DllImport("uxtheme.dll", EntryPoint = "#135")]
        private static extern int SetPreferredAppMode(int mode);

        [DllImport("uxtheme.dll", EntryPoint = "#133")]
        private static extern bool AllowDarkModeForWindow(IntPtr hwnd, bool allow);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, string lParam);

        private const int EM_SETCUEBANNER = 0x1501;

        public static void EnableDpiAware()
        {
            try { SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2); }
            catch { }
        }

        public static void EnableDarkAppMode()
        {
            try { SetPreferredAppMode(2); }
            catch { }
        }

        public static void ApplyDarkTitleBar(IntPtr hwnd)
        {
            try
            {
                int dark = 1;
                DwmSetWindowAttribute(hwnd, 20, ref dark, 4);
                AllowDarkModeForWindow(hwnd, true);
            }
            catch { }
        }

        public static void ApplyDarkTheme(IntPtr hwnd, string theme)
        {
            try
            {
                AllowDarkModeForWindow(hwnd, true);
                SetWindowTheme(hwnd, theme, null);
            }
            catch { }
        }

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        private static extern bool InvalidateRect(IntPtr hWnd, IntPtr lpRect, bool bErase);

        private const int LVM_GETHEADER = 0x101F;

        public static IntPtr GetListViewHeader(IntPtr listViewHwnd)
        {
            try { return SendMessage(listViewHwnd, LVM_GETHEADER, IntPtr.Zero, IntPtr.Zero); }
            catch { return IntPtr.Zero; }
        }

        public static void InvalidateListViewHeader(IntPtr listViewHwnd)
        {
            IntPtr hHdr = GetListViewHeader(listViewHwnd);
            if (hHdr != IntPtr.Zero)
                InvalidateRect(hHdr, IntPtr.Zero, true);
        }

        public static void SetCueBanner(TextBox box, string placeholder)
        {
            if (box == null || !box.IsHandleCreated) return;
            try { SendMessage(box.Handle, EM_SETCUEBANNER, (IntPtr)1, placeholder ?? ""); }
            catch { }
        }

        /// <summary>
        /// 讀取 Windows 檔案總管「顯示隱藏的項目」設定（Hidden == 1 表示顯示，2 表示隱藏）。
        /// </summary>
        public static bool IsExplorerShowingHidden()
        {
            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced", false))
                {
                    if (key == null) return false;
                    object val = key.GetValue("Hidden");
                    return val != null && Convert.ToInt32(val) == 1;
                }
            }
            catch
            {
                return false;
            }
        }
    }

    internal sealed class DarkMenuColorTable : ProfessionalColorTable
    {
        private static readonly Color Bg = Color.FromArgb(32, 32, 36);
        private static readonly Color Border = Color.FromArgb(62, 62, 70);
        private static readonly Color Hover = Color.FromArgb(52, 56, 66);
        private static readonly Color Sep = Color.FromArgb(58, 58, 66);

        public override Color ToolStripDropDownBackground { get { return Bg; } }
        public override Color MenuBorder { get { return Border; } }
        public override Color MenuItemBorder { get { return Hover; } }
        public override Color MenuItemSelected { get { return Hover; } }
        public override Color MenuItemSelectedGradientBegin { get { return Hover; } }
        public override Color MenuItemSelectedGradientEnd { get { return Hover; } }
        public override Color ImageMarginGradientBegin { get { return Bg; } }
        public override Color ImageMarginGradientMiddle { get { return Bg; } }
        public override Color ImageMarginGradientEnd { get { return Bg; } }
        public override Color SeparatorDark { get { return Sep; } }
        public override Color SeparatorLight { get { return Sep; } }
    }

    internal sealed class DarkMenuRenderer : ToolStripProfessionalRenderer
    {
        public DarkMenuRenderer() : base(new DarkMenuColorTable())
        {
            RoundedEdges = false;
        }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            e.TextColor = Color.FromArgb(232, 232, 236);
            base.OnRenderItemText(e);
        }
    }

    internal sealed class DarkHeaderWindow : NativeWindow
    {
        private const int WM_ERASEBKGND = 0x0014;
        private const int WM_LBUTTONDOWN = 0x0201;
        private const int WM_LBUTTONDBLCLK = 0x0203;
        private const int HDM_HITTEST = 0x1206;
        private const uint HHT_ONHEADER = 0x0002;

        [StructLayout(LayoutKind.Sequential)]
        private struct POINT
        {
            public int x;
            public int y;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct HDHITTESTINFO
        {
            public POINT pt;
            public uint flags;
            public int iItem;
        }

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, ref HDHITTESTINFO lParam);

        private readonly Color _bg;

        public DarkHeaderWindow(IntPtr headerHwnd, Color bg)
        {
            _bg = bg;
            if (headerHwnd != IntPtr.Zero)
                AssignHandle(headerHwnd);
        }

        protected override void WndProc(ref Message m)
        {
            if (m.Msg == WM_LBUTTONDBLCLK)
            {
                // 把在欄位標題上的快速連點（雙擊）轉成一般單擊，避免第二次點擊被系統吃掉
                int lp = m.LParam.ToInt32();
                HDHITTESTINFO hti = new HDHITTESTINFO
                {
                    pt = new POINT { x = (short)(lp & 0xFFFF), y = (short)((lp >> 16) & 0xFFFF) }
                };
                SendMessage(Handle, HDM_HITTEST, IntPtr.Zero, ref hti);
                if ((hti.flags & HHT_ONHEADER) != 0)
                {
                    m.Msg = WM_LBUTTONDOWN;
                }
            }
            else if (m.Msg == WM_ERASEBKGND)
            {
                try
                {
                    using (Graphics g = Graphics.FromHdc(m.WParam))
                    using (SolidBrush br = new SolidBrush(_bg))
                    {
                        g.FillRectangle(br, g.VisibleClipBounds);
                    }
                    m.Result = (IntPtr)1;
                    return;
                }
                catch { }
            }
            base.WndProc(ref m);
        }
    }

    internal sealed class BufferedListView : ListView
    {
        private DarkHeaderWindow _headerSub;

        public BufferedListView()
        {
            DoubleBuffered = true;
            SetStyle(ControlStyles.OptimizedDoubleBuffer | ControlStyles.AllPaintingInWmPaint, true);
        }

        public void AttachDarkHeader(Color headerBg)
        {
            ReleaseHeaderSub();
            IntPtr hHdr = NativeUi.GetListViewHeader(Handle);
            if (hHdr != IntPtr.Zero)
            {
                NativeUi.ApplyDarkTheme(hHdr, "DarkMode_ItemsView");
                _headerSub = new DarkHeaderWindow(hHdr, headerBg);
            }
        }

        private void ReleaseHeaderSub()
        {
            if (_headerSub != null)
            {
                try { _headerSub.ReleaseHandle(); } catch { }
                _headerSub = null;
            }
        }

        protected override void OnHandleDestroyed(EventArgs e)
        {
            ReleaseHeaderSub();
            base.OnHandleDestroyed(e);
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

        public static string Pick(IntPtr owner, string title)
        {
            IDialog dlg = null;
            try
            {
                dlg = (IDialog)new DialogClass();
                uint opts;
                dlg.GetOptions(out opts);
                // FOS_PICKFOLDERS (0x20) | FOS_FORCEFILESYSTEM (0x40)
                dlg.SetOptions(opts | 0x20u | 0x40u);
                if (!string.IsNullOrEmpty(title)) dlg.SetTitle(title);
                if (dlg.Show(owner) != 0) return null;

                IItem res;
                dlg.GetResult(out res);
                if (res == null) return null;
                try
                {
                    string path;
                    res.GetDisplayName(0x80058000u, out path);
                    return path;
                }
                finally
                {
                    Marshal.ReleaseComObject(res);
                }
            }
            catch
            {
                return null;
            }
            finally
            {
                if (dlg != null) Marshal.ReleaseComObject(dlg);
            }
        }
    }

    internal static class ShellOpen
    {
        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern int SHParseDisplayName(
            string pszName,
            IntPtr pbc,
            out IntPtr ppidl,
            uint sfgaoIn,
            out uint psfgaoOut);

        [DllImport("shell32.dll")]
        private static extern int SHOpenFolderAndSelectItems(
            IntPtr pidlFolder,
            uint cidl,
            IntPtr apidl,
            uint dwFlags);

        [DllImport("shell32.dll")]
        private static extern void ILFree(IntPtr pidl);

        public static void OpenItem(string fullPath)
        {
            if (string.IsNullOrEmpty(fullPath)) return;
            try
            {
                Process.Start(new ProcessStartInfo(fullPath) { UseShellExecute = true });
            }
            catch { }
        }

        /// <summary>
        /// 使用 Shell 原生 SHOpenFolderAndSelectItems 直接透過現有檔案總管定位並選取目標，
        /// 不必另起 explorer.exe 子進程，速度明顯更快且會重用已開啟的資料夾視窗。
        /// </summary>
        public static void RevealInExplorer(string fullPath)
        {
            if (string.IsNullOrEmpty(fullPath)) return;
            IntPtr pidl = IntPtr.Zero;
            try
            {
                uint psfgaoOut;
                if (SHParseDisplayName(fullPath, IntPtr.Zero, out pidl, 0, out psfgaoOut) == 0 && pidl != IntPtr.Zero)
                {
                    if (SHOpenFolderAndSelectItems(pidl, 0, IntPtr.Zero, 0) == 0)
                        return;
                }
            }
            catch { }
            finally
            {
                if (pidl != IntPtr.Zero) ILFree(pidl);
            }

            // 備援：僅在 Shell API 失敗時才退回開啟上層資料夾
            try
            {
                string dir = Directory.Exists(fullPath) ? fullPath : Path.GetDirectoryName(fullPath);
                if (!string.IsNullOrEmpty(dir) && Directory.Exists(dir))
                    Process.Start(new ProcessStartInfo(dir) { UseShellExecute = true });
            }
            catch { }
        }
    }

    /// <summary>
    /// 免提權檔案總管右鍵選單管理（HKCU\Software\Classes 經典選單）。
    /// 所有狀態一律以真實註冊表為準，確保核取方塊與實際狀態絕對一致。
    /// </summary>
    internal static class ExplorerContextMenu
    {
        private const string KeyName = "UsnFindSearch";
        private const string MenuLabel = "使用 UsnFind 搜尋";

        private static readonly string[] Targets = new string[]
        {
            @"Software\Classes\Directory\shell\" + KeyName,
            @"Software\Classes\Directory\Background\shell\" + KeyName
        };

        private static readonly string[] ArgTemplates = new string[]
        {
            "\"%1\"",
            "\"%V\""
        };

        private const string FolderOnlyAppliesTo = "NOT System.FileName:~=\":\"";

        public enum Status
        {
            Disabled,
            Enabled,
            PartialOrMoved
        }

        public static Status QueryStatus(string exePath)
        {
            if (string.IsNullOrEmpty(exePath)) return Status.Disabled;
            int exactMatches = 0;
            int anyPresent = 0;

            for (int i = 0; i < Targets.Length; i++)
            {
                string expectedCmd = "\"" + exePath + "\" " + ArgTemplates[i];
                try
                {
                    using (RegistryKey key = Registry.CurrentUser.OpenSubKey(Targets[i], false))
                    {
                        if (key == null) continue;
                        anyPresent++;
                        using (RegistryKey cmdKey = key.OpenSubKey("command", false))
                        {
                            if (cmdKey == null) continue;
                            string val = cmdKey.GetValue(null) as string;
                            if (string.Equals(val, expectedCmd, StringComparison.OrdinalIgnoreCase))
                                exactMatches++;
                        }
                    }
                }
                catch { }
            }

            if (exactMatches == Targets.Length) return Status.Enabled;
            if (anyPresent > 0) return Status.PartialOrMoved;
            return Status.Disabled;
        }

        public static void Register(string exePath)
        {
            if (string.IsNullOrEmpty(exePath)) return;
            for (int i = 0; i < Targets.Length; i++)
            {
                using (RegistryKey key = Registry.CurrentUser.CreateSubKey(Targets[i]))
                {
                    if (key == null) continue;
                    key.SetValue(null, MenuLabel);
                    key.SetValue("Icon", "\"" + exePath + "\",0");
                    if (i == 0) key.SetValue("AppliesTo", FolderOnlyAppliesTo);
                    using (RegistryKey cmdKey = key.CreateSubKey("command"))
                    {
                        if (cmdKey != null)
                            cmdKey.SetValue(null, "\"" + exePath + "\" " + ArgTemplates[i]);
                    }
                }
            }
        }

        public static void Unregister()
        {
            for (int i = 0; i < Targets.Length; i++)
            {
                try
                {
                    Registry.CurrentUser.DeleteSubKeyTree(Targets[i], false);
                }
                catch { }
            }
        }
    }
}
