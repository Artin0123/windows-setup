// ime-tip.cs - 極簡中英輸入法狀態提示（文字游標旁終端機底線＋無底線自動備援三色 I-Beam）
// 編譯：csc-build.cmd /nopause ime-tip\ime-tip.cs
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace ImeTip {
    enum ImeState { English, Chinese, Caps }

    static class Native {
        public const uint OCR_IBEAM = 32513;
        public const uint IMAGE_CURSOR = 2;
        public const uint LR_SHARED = 0x8000;
        public const uint SPI_SETCURSORS = 0x0057;

        public const uint WM_IME_CONTROL = 0x0283;
        public const int IMC_GETCONVERSIONMODE = 0x0001;
        public const int IMC_GETOPENSTATUS = 0x0005;
        public const uint SMTO_ABORTIFHUNG = 0x0002;
        public const int VK_LBUTTON = 0x01;
        public const int VK_CAPITAL = 0x14;
        public const uint OBJID_CARET = 0xFFFFFFF8;
        public const int OBJID_CARET_SIGNED = -8;
        public const uint EVENT_OBJECT_LOCATIONCHANGE = 0x800B;
        public const uint WINEVENT_OUTOFCONTEXT = 0x0000;
        public const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
        public const int STATE_SYSTEM_INVISIBLE = 0x00008000;
        public const int STATE_SYSTEM_OFFSCREEN = 0x00010000;

        public delegate void WinEventDelegate(IntPtr hWinEventHook, uint eventType, IntPtr hwnd, int idObject, int idChild, uint dwEventThread, uint dwmsEventTime);

        public const int WS_EX_TOOLWINDOW = 0x00000080;
        public const int WS_EX_TOPMOST = 0x00000008;
        public const int WS_EX_TRANSPARENT = 0x00000020;
        public const int WS_EX_NOACTIVATE = 0x08000000;
        public const int SW_SHOWNOACTIVATE = 4;
        public const int SW_HIDE = 0;
        public const uint SWP_NOACTIVATE = 0x0010;
        public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);

        [StructLayout(LayoutKind.Sequential)]
        public struct ICONINFO {
            public bool fIcon;
            public int xHotspot, yHotspot;
            public IntPtr hbmMask, hbmColor;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct BITMAP {
            public int bmType, bmWidth, bmHeight, bmWidthBytes;
            public ushort bmPlanes, bmBitsPixel;
            public IntPtr bmBits;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct BITMAPINFOHEADER {
            public uint biSize;
            public int biWidth, biHeight;
            public ushort biPlanes, biBitCount;
            public uint biCompression, biSizeImage;
            public int biXPelsPerMeter, biYPelsPerMeter;
            public uint biClrUsed, biClrImportant;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct RECT { public int Left, Top, Right, Bottom; }

        [StructLayout(LayoutKind.Sequential)]
        public struct POINT { public int X, Y; }

        [StructLayout(LayoutKind.Sequential)]
        public struct GUITHREADINFO {
            public int cbSize;
            public uint flags;
            public IntPtr hwndActive;
            public IntPtr hwndFocus;
            public IntPtr hwndCapture;
            public IntPtr hwndMenuOwner;
            public IntPtr hwndMoveSize;
            public IntPtr hwndCaret;
            public RECT rcCaret;
        }

        [ComImport, Guid("618736E0-3C3D-11CF-810C-00AA00389B71"), InterfaceType(ComInterfaceType.InterfaceIsDual)]
        public interface IAccessible {
            object accParent { [DispId(-5000)] get; }
            int accChildCount { [DispId(-5001)] get; }
            [DispId(-5002)] object get_accChild(object varChild);
            [DispId(-5003)] string get_accName(object varChild);
            [DispId(-5004)] string get_accValue(object varChild);
            [DispId(-5005)] string get_accDescription(object varChild);
            [DispId(-5006)] object get_accRole(object varChild);
            [DispId(-5007)] object get_accState(object varChild);
            [DispId(-5008)] string get_accHelp(object varChild);
            [DispId(-5009)] int get_accHelpTopic(out string pszHelpFile, object varChild);
            [DispId(-5010)] string get_accKeyboardShortcut(object varChild);
            object accFocus { [DispId(-5011)] get; }
            object accSelection { [DispId(-5012)] get; }
            [DispId(-5013)] string get_accDefaultAction(object varChild);
            [DispId(-5014)] void accSelect(int flagsSelect, object varChild);
            [DispId(-5015)] void accLocation(out int pxLeft, out int pyTop, out int pcxWidth, out int pcyHeight, object varChild);
        }

        [ComImport, Guid("FF48DBA4-60EF-4201-AA87-54103EEF594E")]
        public class CUIAutomation { }

        [ComImport, Guid("30CBE57D-D9D0-452A-AB13-7AC5AC4825EE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IUIAutomation {
            void CompareElements();
            void CompareRuntimeIds();
            void GetRootElement();
            void ElementFromHandle();
            void ElementFromPoint();
            [PreserveSig] int GetFocusedElement(out IUIAutomationElement element);
        }

        [ComImport, Guid("D22108AA-8AC5-49A5-837B-37BBB3D7591E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IUIAutomationElement {
            void SetFocus();
            void GetRuntimeId();
            void FindFirst();
            void FindAll();
            void FindFirstBuildCache();
            void FindAllBuildCache();
            void BuildUpdatedCache();
            [PreserveSig] int GetCurrentPropertyValue(int propertyId, out object retVal);
            void GetCurrentPropertyValueEx();
            void GetCachedPropertyValue();
            void GetCachedPropertyValueEx();
            [PreserveSig] int GetCurrentPatternAs(int patternId, ref Guid riid, [MarshalAs(UnmanagedType.IUnknown)] out object patternObject);
        }

        [ComImport, Guid("32EBA289-3583-42C9-9C59-3B6D9A1E9B6A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IUIAutomationTextPattern {
            void RangeFromPoint();
            void RangeFromChild();
            [PreserveSig] int GetSelection(out IUIAutomationTextRangeArray ranges);
        }

        [ComImport, Guid("506A921A-FCC9-409F-B23B-37EB74106872"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IUIAutomationTextPattern2 {
            void RangeFromPoint();
            void RangeFromChild();
            [PreserveSig] int GetSelection(out IUIAutomationTextRangeArray ranges);
            void GetVisibleRanges();
            void get_DocumentRange();
            void get_SupportedTextSelection();
            void RangeFromAnnotation();
            [PreserveSig] int GetCaretRange(out int isActive, out IUIAutomationTextRange range);
        }

        [ComImport, Guid("CE4AE76A-E717-4C98-81EA-47371D028EB6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IUIAutomationTextRangeArray {
            [PreserveSig] int get_Length(out int length);
            [PreserveSig] int GetElement(int index, out IUIAutomationTextRange element);
        }

        [ComImport, Guid("A543CC6A-F4AE-494B-8239-C814481187A8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        public interface IUIAutomationTextRange {
            void Clone();
            void Compare();
            void CompareEndpoints();
            [PreserveSig] int ExpandToEnclosingUnit(int unit);
            void FindAttribute();
            void FindText();
            void GetAttributeValue();
            [PreserveSig] int GetBoundingRectangles([MarshalAs(UnmanagedType.SafeArray, SafeArraySubType = VarEnum.VT_R8)] out double[] boundingRects);
        }

        [DllImport("user32.dll")] public static extern IntPtr LoadImage(IntPtr hInst, IntPtr name, uint type, int cx, int cy, uint fuLoad);
        [DllImport("user32.dll")] public static extern bool GetIconInfo(IntPtr hIcon, out ICONINFO piconinfo);
        [DllImport("user32.dll")] public static extern IntPtr CreateIconIndirect(ref ICONINFO piconinfo);
        [DllImport("user32.dll")] public static extern IntPtr CopyIcon(IntPtr hIcon);
        [DllImport("user32.dll")] public static extern bool SetSystemCursor(IntPtr hcur, uint id);
        [DllImport("user32.dll")] public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, IntPtr pvParam, uint fWinIni);
        [DllImport("gdi32.dll")] public static extern int GetObject(IntPtr h, int c, out BITMAP bm);
        [DllImport("gdi32.dll")] public static extern IntPtr CreateCompatibleDC(IntPtr hdc);
        [DllImport("gdi32.dll")] public static extern bool DeleteDC(IntPtr hdc);
        [DllImport("gdi32.dll")] public static extern bool DeleteObject(IntPtr hObject);
        [DllImport("gdi32.dll")] public static extern int GetDIBits(IntPtr hdc, IntPtr hbm, uint start, uint cLines, [Out] byte[] lpvBits, ref BITMAPINFOHEADER lpbmi, uint usage);
        [DllImport("gdi32.dll")] public static extern IntPtr CreateDIBSection(IntPtr hdc, ref BITMAPINFOHEADER pbmi, uint iUsage, out IntPtr ppvBits, IntPtr hSection, uint dwOffset);
        [DllImport("gdi32.dll")] public static extern IntPtr CreateBitmap(int nWidth, int nHeight, uint cPlanes, uint cBitsPerPel, byte[] lpvBits);

        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
        [DllImport("user32.dll")] public static extern IntPtr GetKeyboardLayout(uint idThread);
        [DllImport("user32.dll")] public static extern short GetKeyState(int nVirtKey);
        [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vKey);
        [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT lpPoint);
        [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint idThread, ref GUITHREADINFO lpgui);
        [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);
        [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
        [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        public static extern IntPtr SendMessageTimeout(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam, uint fuFlags, uint uTimeout, out IntPtr lpdwResult);
        [DllImport("imm32.dll")] public static extern IntPtr ImmGetDefaultIMEWnd(IntPtr hWnd);
        [DllImport("oleacc.dll")]
        public static extern int AccessibleObjectFromWindow(IntPtr hwnd, uint dwId, ref Guid riid, [MarshalAs(UnmanagedType.Interface)] out IAccessible ppvObject);
        [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
        [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr hwnd);
        [DllImport("user32.dll")] public static extern uint GetDpiForSystem();
        [DllImport("user32.dll")] public static extern bool DestroyIcon(IntPtr hIcon);
        [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder lpString, int nMaxCount);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr OpenProcess(uint dwDesiredAccess, bool bInheritHandle, uint dwProcessId);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern bool QueryFullProcessImageName(IntPtr hProcess, uint dwFlags, StringBuilder lpExeName, ref int lpdwSize);
        [DllImport("kernel32.dll", SetLastError = true)] public static extern bool CloseHandle(IntPtr hObject);
        [DllImport("user32.dll")] public static extern IntPtr GetDC(IntPtr hWnd);
        [DllImport("user32.dll")] public static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);
        [DllImport("gdi32.dll")] public static extern uint GetPixel(IntPtr hdc, int nXPos, int nYPos);
        [DllImport("user32.dll")] public static extern IntPtr SetWinEventHook(uint eventMin, uint eventMax, IntPtr hmodWinEventProc, WinEventDelegate lpfnWinEventProc, uint idProcess, uint idThread, uint dwFlags);
        [DllImport("user32.dll")] public static extern bool UnhookWinEvent(IntPtr hWinEventHook);
    }

    // 備援滑鼠游標染色：僅在抓不到文字游標的視窗（如 winc / Zed）自動啟用 1:1 原生輪廓三色 I-Beam
    static class CursorRecolor {
        private static bool[,] _silhouette;
        private static int _srcW, _srcH, _srcHotX, _srcHotY;
        private static IntPtr _originalCursor = IntPtr.Zero;

        public static void CaptureNativeIBeam() {
            Native.SystemParametersInfo(Native.SPI_SETCURSORS, 0, IntPtr.Zero, 0);
            IntPtr hCur = Native.LoadImage(IntPtr.Zero, (IntPtr)Native.OCR_IBEAM, Native.IMAGE_CURSOR, 0, 0, Native.LR_SHARED);
            if (hCur == IntPtr.Zero) return;

            _originalCursor = Native.CopyIcon(hCur);

            Native.ICONINFO ii;
            if (!Native.GetIconInfo(hCur, out ii)) return;

            try {
                _srcHotX = ii.xHotspot;
                _srcHotY = ii.yHotspot;

                Native.BITMAP bmMask;
                Native.GetObject(ii.hbmMask, Marshal.SizeOf(typeof(Native.BITMAP)), out bmMask);
                IntPtr hdc = Native.CreateCompatibleDC(IntPtr.Zero);

                try {
                    if (ii.hbmColor != IntPtr.Zero) {
                        Native.BITMAP bmColor;
                        Native.GetObject(ii.hbmColor, Marshal.SizeOf(typeof(Native.BITMAP)), out bmColor);
                        _srcW = bmColor.bmWidth;
                        _srcH = bmColor.bmHeight;
                        _silhouette = new bool[_srcW, _srcH];

                        byte[] colorBits = ReadBitmapBGRA(hdc, ii.hbmColor, _srcW, _srcH);
                        byte[] maskBits = ReadBitmapBGRA(hdc, ii.hbmMask, _srcW, _srcH);
                        for (int y = 0; y < _srcH; y++) {
                            for (int x = 0; x < _srcW; x++) {
                                int off = (y * _srcW + x) * 4;
                                bool hasColor = (colorBits[off + 3] > 20) || (colorBits[off] > 0 || colorBits[off + 1] > 0 || colorBits[off + 2] > 0);
                                _silhouette[x, y] = hasColor || (maskBits[off] == 0);
                            }
                        }
                    } else {
                        _srcW = bmMask.bmWidth;
                        _srcH = bmMask.bmHeight / 2;
                        _silhouette = new bool[_srcW, _srcH];
                        byte[] fullMask = ReadBitmapBGRA(hdc, ii.hbmMask, _srcW, bmMask.bmHeight);
                        for (int y = 0; y < _srcH; y++) {
                            for (int x = 0; x < _srcW; x++) {
                                byte andPx = fullMask[(y * _srcW + x) * 4];
                                byte xorPx = fullMask[((y + _srcH) * _srcW + x) * 4];
                                _silhouette[x, y] = (andPx == 0) || (xorPx != 0);
                            }
                        }
                    }
                } finally {
                    Native.DeleteDC(hdc);
                }
            } finally {
                if (ii.hbmMask != IntPtr.Zero) Native.DeleteObject(ii.hbmMask);
                if (ii.hbmColor != IntPtr.Zero) Native.DeleteObject(ii.hbmColor);
            }
        }

        private static byte[] ReadBitmapBGRA(IntPtr hdc, IntPtr hbm, int w, int h) {
            var bmi = new Native.BITMAPINFOHEADER {
                biSize = (uint)Marshal.SizeOf(typeof(Native.BITMAPINFOHEADER)),
                biWidth = w, biHeight = -h, biPlanes = 1, biBitCount = 32
            };
            byte[] buf = new byte[w * h * 4];
            Native.GetDIBits(hdc, hbm, 0, (uint)h, buf, ref bmi, 0);
            return buf;
        }

        public static IntPtr CreateColoredIBeam(Color color, Color outlineColor) {
            if (_silhouette == null) return IntPtr.Zero;
            int dstW = _srcW, dstH = _srcH;
            bool hasOutline = !outlineColor.IsEmpty;

            bool[,] border = new bool[dstW, dstH];
            if (hasOutline) {
                int[] dx = { -1, 1, 0, 0 };
                int[] dy = { 0, 0, -1, 1 };
                for (int y = 0; y < dstH; y++) {
                    for (int x = 0; x < dstW; x++) {
                        if (!_silhouette[x, y]) continue;
                        for (int d = 0; d < 4; d++) {
                            int nx = x + dx[d], ny = y + dy[d];
                            if (nx >= 0 && nx < dstW && ny >= 0 && ny < dstH && !_silhouette[nx, ny])
                                border[nx, ny] = true;
                        }
                    }
                }
            }

            var bmi = new Native.BITMAPINFOHEADER {
                biSize = (uint)Marshal.SizeOf(typeof(Native.BITMAPINFOHEADER)),
                biWidth = dstW, biHeight = -dstH, biPlanes = 1, biBitCount = 32
            };

            IntPtr pBits;
            IntPtr hdc = Native.CreateCompatibleDC(IntPtr.Zero);
            IntPtr hbmColor = Native.CreateDIBSection(hdc, ref bmi, 0, out pBits, IntPtr.Zero, 0);
            Native.DeleteDC(hdc);
            if (hbmColor == IntPtr.Zero) return IntPtr.Zero;

            byte[] pixels = new byte[dstW * dstH * 4];
            int maskStride = ((dstW + 15) / 16) * 2;
            byte[] maskBytes = new byte[maskStride * dstH];
            for (int i = 0; i < maskBytes.Length; i++) maskBytes[i] = 0xFF;

            for (int y = 0; y < dstH; y++) {
                for (int x = 0; x < dstW; x++) {
                    if (_silhouette[x, y] || border[x, y]) {
                        Color c = _silhouette[x, y] ? color : outlineColor;
                        int off = (y * dstW + x) * 4;
                        pixels[off] = c.B;
                        pixels[off + 1] = c.G;
                        pixels[off + 2] = c.R;
                        pixels[off + 3] = 255;
                        maskBytes[y * maskStride + (x >> 3)] &= (byte)~(0x80 >> (x & 7));
                    }
                }
            }

            Marshal.Copy(pixels, 0, pBits, pixels.Length);
            IntPtr hbmMask = Native.CreateBitmap(dstW, dstH, 1, 1, maskBytes);
            var ii = new Native.ICONINFO { fIcon = false, xHotspot = _srcHotX, yHotspot = _srcHotY, hbmMask = hbmMask, hbmColor = hbmColor };
            IntPtr hCur = Native.CreateIconIndirect(ref ii);
            Native.DeleteObject(hbmColor);
            Native.DeleteObject(hbmMask);
            return hCur;
        }

        public static void ApplyCursor(IntPtr hCur) {
            if (hCur == IntPtr.Zero) return;
            IntPtr copy = Native.CopyIcon(hCur);
            if (copy != IntPtr.Zero) Native.SetSystemCursor(copy, Native.OCR_IBEAM);
        }

        public static void RestoreOriginalFast() {
            if (_originalCursor != IntPtr.Zero) ApplyCursor(_originalCursor);
            else Native.SystemParametersInfo(Native.SPI_SETCURSORS, 0, IntPtr.Zero, 0);
        }

        public static void RestoreAndDispose() {
            Native.SystemParametersInfo(Native.SPI_SETCURSORS, 0, IntPtr.Zero, 0);
            if (_originalCursor != IntPtr.Zero) {
                Native.DestroyIcon(_originalCursor);
                _originalCursor = IntPtr.Zero;
            }
        }
    }

    // 終端機底線提示視窗：純實色無邊框，依背景明暗自動切換「深底高亮／白底飽和」兩階
    class CaretBarForm : Form {
        private Color _darkBgColor = Color.FromArgb(92, 194, 255);
        private Color _lightBgColor = Color.FromArgb(2, 132, 199);
        private Color _renderedColor = Color.FromArgb(92, 194, 255);
        private readonly int _w;
        private readonly int _h;
        private int _lastX = int.MinValue, _lastY = int.MinValue;
        private int _lastColorY = int.MinValue;
        private IntPtr _lastColorHwnd = IntPtr.Zero;
        private bool _isShown = false;
        public bool IsShown { get { return _isShown; } }
        private bool _needsColorRefresh = false;

        public CaretBarForm() {
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            AutoScaleMode = AutoScaleMode.None;
            MinimumSize = new Size(1, 1);
            StartPosition = FormStartPosition.Manual;

            float scale = 1.0f;
            using (var g = Graphics.FromHwnd(IntPtr.Zero))
                scale = g.DpiX / 96.0f;

            _w = (int)Math.Round(9 * scale);
            _h = Math.Max(3, (int)Math.Round(2.4 * scale));
            BackColor = _renderedColor;
            Size = new Size(_w, _h);
        }

        protected override bool ShowWithoutActivation { get { return true; } }

        protected override CreateParams CreateParams {
            get {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= Native.WS_EX_TOOLWINDOW | Native.WS_EX_TOPMOST | Native.WS_EX_TRANSPARENT | Native.WS_EX_NOACTIVATE;
                return cp;
            }
        }

        public void SetPalette(Color darkBgColor, Color lightBgColor) {
            if (_darkBgColor == darkBgColor && _lightBgColor == lightBgColor) return;
            _darkBgColor = darkBgColor;
            _lightBgColor = lightBgColor;
            _needsColorRefresh = true;
        }

        private void ApplyRenderedColor(Color c) {
            if (_renderedColor == c) return;
            _renderedColor = c;
            BackColor = c;
        }

        // 取樣「輸入框內緊鄰上方（y - 3）」與「底線落點列（y + _h/2）」兩列各 3 點：
        // 1. 依背景平均亮度決定預設色（深底用高亮版、白／淺底用飽和深版）
        // 2. 若任一列過半點與該色 RGB 過近（例如同色系輸入框或邊框），自動反切另一階避免融色
        private Color PickContrastShade(int x, int y, int prevX, int prevY, bool wasShown) {
            IntPtr hdc = Native.GetDC(IntPtr.Zero);
            if (hdc == IntPtr.Zero) return _darkBgColor;
            try {
                Rectangle scr = Screen.FromPoint(new Point(x, y)).Bounds;
                int[] rows = { y - 3, y + _h / 2 };
                int[] sx = { x + 1, x + _w / 2, x + _w - 1 };

                int[,] rVal = new int[2, 3], gVal = new int[2, 3], bVal = new int[2, 3];
                bool[,] ok = new bool[2, 3];
                int sumLum = 0, totalValid = 0;

                for (int r = 0; r < 2; r++) {
                    int sampleY = rows[r];
                    for (int i = 0; i < 3; i++) {
                        int px = sx[i];
                        if (wasShown && px >= prevX && px < prevX + _w && sampleY >= prevY && sampleY < prevY + _h) {
                            int rightPx = Math.Max(x + _w, prevX + _w) + 2 + i * 2;
                            px = (rightPx < scr.Right) ? rightPx : (Math.Min(x, prevX) - 2 - i * 2);
                        }
                        uint cref = Native.GetPixel(hdc, px, sampleY);
                        if (cref == 0xFFFFFFFF) continue;
                        ok[r, i] = true;
                        int bgR = (int)(cref & 0xFF);
                        int bgG = (int)((cref >> 8) & 0xFF);
                        int bgB = (int)((cref >> 16) & 0xFF);
                        rVal[r, i] = bgR; gVal[r, i] = bgG; bVal[r, i] = bgB;
                        sumLum += (bgR * 299 + bgG * 587 + bgB * 114) / 1000;
                        totalValid++;
                    }
                }

                bool isDarkBg = (totalValid == 0) || (sumLum / totalValid < 128);
                Color primary = isDarkBg ? _darkBgColor : _lightBgColor;
                Color fallback = isDarkBg ? _lightBgColor : _darkBgColor;

                for (int r = 0; r < 2; r++) {
                    int closeCount = 0, validCount = 0;
                    for (int i = 0; i < 3; i++) {
                        if (!ok[r, i]) continue;
                        validCount++;
                        int dist = Math.Abs(rVal[r, i] - primary.R) + Math.Abs(gVal[r, i] - primary.G) + Math.Abs(bVal[r, i] - primary.B);
                        if (dist < 110) closeCount++;
                    }
                    if (validCount > 0 && closeCount * 2 >= validCount)
                        return fallback;
                }
                return primary;
            } finally {
                Native.ReleaseDC(IntPtr.Zero, hdc);
            }
        }

        public void ShowAt(int caretX, int caretBottom, IntPtr focusHwnd) {
            int x = caretX + 2;
            int y = caretBottom;
            if (_isShown && !_needsColorRefresh && x == _lastX && y == _lastY) return;

            int prevX = _lastX, prevY = _lastY;
            bool wasShown = _isShown;
            _lastX = x;
            _lastY = y;

            // GetPixel 會觸發 DWM GPU 同步（約 5~15ms/次），因此只在「切換狀態、換控制項、或換行」時才取樣一次，
            // 同一行快速打字時 0 次 GetPixel，確保底線 <1ms 緊貼閃爍游標！
            bool needSample = _needsColorRefresh || !wasShown || focusHwnd != _lastColorHwnd || Math.Abs(y - _lastColorY) > 6;
            _needsColorRefresh = false;
            if (needSample) {
                _lastColorHwnd = focusHwnd;
                _lastColorY = y;
                ApplyRenderedColor(PickContrastShade(x, y, prevX, prevY, wasShown));
            }

            if (!IsHandleCreated) CreateHandle();
            Native.SetWindowPos(Handle, Native.HWND_TOPMOST, x, y, _w, _h, Native.SWP_NOACTIVATE);
            if (!_isShown) {
                Native.ShowWindow(Handle, Native.SW_SHOWNOACTIVATE);
                _isShown = true;
            }
        }

        public void HideBar() {
            if (_isShown && IsHandleCreated) {
                Native.ShowWindow(Handle, Native.SW_HIDE);
                _isShown = false;
                _lastX = int.MinValue;
                _lastY = int.MinValue;
                _lastColorY = int.MinValue;
                _lastColorHwnd = IntPtr.Zero;
            }
        }
    }

    class AppContext : ApplicationContext {
        private static readonly Guid IID_IAccessible  = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71");
        private static readonly Guid IID_TextPattern  = new Guid("32EBA289-3583-42C9-9C59-3B6D9A1E9B6A");
        private static readonly Guid IID_TextPattern2 = new Guid("506A921A-FCC9-409F-B23B-37EB74106872");
        private const int UIA_TextPatternId  = 10014;
        private const int UIA_TextPattern2Id = 10024;
        private const int UIA_ControlTypePropertyId = 30003;
        private const int UIA_ValueIsReadOnlyPropertyId = 30046;
        private const int UIA_EditControlTypeId = 50004;
        // 橘／藍／紫雙階自適應三色（索引對應 ImeState：0=English, 1=Chinese, 2=Caps）
        private static readonly Color[] PaletteDarkBg = {
            Color.FromArgb(92, 194, 255),  // 英文（深底高亮）：亮天藍 #5CC2FF
            Color.FromArgb(251, 146, 60),  // 中文（深底高亮）：亮橘 #FB923C
            Color.FromArgb(192, 132, 252)  // 大寫（深底高亮）：亮紫 #C084FC
        };
        private static readonly Color[] PaletteLightBg = {
            Color.FromArgb(2, 132, 199),   // 英文（白底飽和）：寶藍 #0284C7
            Color.FromArgb(234, 88, 12),   // 中文（白底飽和）：深橘 #EA580C
            Color.FromArgb(124, 58, 237)   // 大寫（白底飽和）：深紫 #7C3AED
        };

        private readonly NotifyIcon _tray;
        private readonly CaretBarForm _bar;
        private readonly System.Windows.Forms.Timer _timer;
        private readonly Native.WinEventDelegate _winEventProc;
        private Native.IUIAutomation _uia;
        private IntPtr _winEventHook = IntPtr.Zero;
        private IntPtr _fallbackHIcon = IntPtr.Zero;
        private readonly IntPtr[] _curDark = new IntPtr[3];
        private readonly IntPtr[] _curLight = new IntPtr[3];
        private ImeState? _lastState = null;
        private ImeState? _appliedCursorState = null;
        private bool _appliedCursorDarkBg = true;
        private bool _fgIsDarkBg = true;
        private IntPtr _fgBgSampledHwnd = IntPtr.Zero;
        private string _fgBgSampledTitle = "";
        private int _noCaretSince = 0;
        private int _lastUiaTick = 0;
        private bool _lastUiaValid = false;
        private int _lastUiaX = 0, _lastUiaBottom = 0;
        private IntPtr _lastFgHwnd = IntPtr.Zero;
        private string _lastFgTitle = "";
        private string _lastFgProc = "";
        private bool _fallbackUnlocked = false;
        private readonly HashSet<string> _caretApps = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private int _staleX = int.MinValue, _staleY = int.MinValue;
        private bool _hasStaleGuard = false;
        private int _lastStaleCheckTick = 0;
        private bool _wasLButtonDown = false;
        private int _prevCx = int.MinValue, _prevCy = int.MinValue;
        private bool _cleanedUp = false;

        public AppContext() {
            CursorRecolor.CaptureNativeIBeam();
            Color darkOutline = Color.FromArgb(30, 30, 30); // 中性深灰 #1E1E1E（貼合深色編輯器底色，不顯黑邊又防縮放變細）
            for (int i = 0; i < 3; i++) {
                _curDark[i]  = CursorRecolor.CreateColoredIBeam(PaletteDarkBg[i], darkOutline);
                _curLight[i] = CursorRecolor.CreateColoredIBeam(PaletteLightBg[i], Color.Empty); // 淺色視窗用飽和深色、無外框
            }

            _bar = new CaretBarForm();

            var menu = new ContextMenuStrip();
            menu.Items.Add("Exit", null, (s, e) => ExitThread());

            _tray = new NotifyIcon {
                Icon = LoadAppIcon(),
                Text = "ime-tip",
                ContextMenuStrip = menu,
                Visible = true
            };

            try { _uia = (Native.IUIAutomation)new Native.CUIAutomation(); } catch { _uia = null; }

            _winEventProc = OnCaretLocationEvent;
            _winEventHook = Native.SetWinEventHook(
                Native.EVENT_OBJECT_LOCATIONCHANGE, Native.EVENT_OBJECT_LOCATIONCHANGE,
                IntPtr.Zero, _winEventProc, 0, 0, Native.WINEVENT_OUTOFCONTEXT);

            _timer = new System.Windows.Forms.Timer { Interval = 20 };
            _timer.Tick += OnTick;
            _timer.Start();

            Application.ApplicationExit += (s, e) => Cleanup();
        }

        // 事件驅動快路徑：游標移動當下只更新位置（不重跑 IME IPC 與標題查詢，延遲 <1ms）
        private void OnCaretLocationEvent(IntPtr hHook, uint eventType, IntPtr hwnd, int idObject, int idChild, uint dwEventThread, uint dwmsEventTime) {
            if (idObject != Native.OBJID_CARET_SIGNED || !_lastState.HasValue) return;
            IntPtr fg = Native.GetForegroundWindow();
            if (fg == IntPtr.Zero || fg != _lastFgHwnd) return;

            uint pid;
            uint tid = Native.GetWindowThreadProcessId(fg, out pid);
            var gti = new Native.GUITHREADINFO { cbSize = Marshal.SizeOf(typeof(Native.GUITHREADINFO)) };
            bool hasGti = Native.GetGUIThreadInfo(tid, ref gti);
            IntPtr focusHwnd = (hasGti && gti.hwndFocus != IntPtr.Zero) ? gti.hwndFocus : fg;

            int cx, cBottom;
            if (TryGetCaretScreenPos(fg, hasGti, ref gti, focusHwnd, false, out cx, out cBottom)) {
                if (_hasStaleGuard && cx == _staleX && cBottom == _staleY) return;
                _hasStaleGuard = false;
                _prevCx = cx;
                _prevCy = cBottom;
                _bar.ShowAt(cx, cBottom, focusHwnd);
            }
        }

        private void OnTick(object sender, EventArgs e) {
            UpdateStateAndCaret();
        }

        private void UpdateStateAndCaret() {
            IntPtr fg = Native.GetForegroundWindow();
            if (fg == IntPtr.Zero) {
                _bar.HideBar();
                _noCaretSince = 0;
                DisableCursorFallback();
                return;
            }

            uint pid;
            uint tid = Native.GetWindowThreadProcessId(fg, out pid);
            IntPtr focusHwnd = fg;

            var gti = new Native.GUITHREADINFO { cbSize = Marshal.SizeOf(typeof(Native.GUITHREADINFO)) };
            bool hasGti = Native.GetGUIThreadInfo(tid, ref gti);
            if (hasGti && gti.hwndFocus != IntPtr.Zero)
                focusHwnd = gti.hwndFocus;

            ImeState state = DetectImeState(focusHwnd, tid);

            // 只在「同一個視窗切換分頁（標題改變）且當下底線正在顯示」時啟動殘影過濾；
            // 換到全新視窗或原本沒顯示底線時不誤殺後續自動聚焦的輸入框（如瀏覽器按 + 開新分頁）
            bool lbtnDown = (Native.GetAsyncKeyState(Native.VK_LBUTTON) & 0x8000) != 0;
            bool lbtnJustPressed = lbtnDown && !_wasLButtonDown;
            _wasLButtonDown = lbtnDown;

            string fgTitle = GetWindowTitle(fg);
            bool fgChanged = (fg != _lastFgHwnd);
            bool titleChanged = !fgChanged && (fgTitle != _lastFgTitle);
            if (fgChanged || titleChanged) {
                bool wasBarShown = _bar.IsShown;
                _lastFgHwnd = fg;
                _lastFgTitle = fgTitle;
                _fallbackUnlocked = false;
                _noCaretSince = 0;
                _lastUiaValid = false;
                _lastUiaTick = 0;
                _bar.HideBar();
                if (fgChanged) {
                    _lastFgProc = GetProcessName(pid);
                    _hasStaleGuard = false;
                } else if (wasBarShown && _prevCx != int.MinValue) {
                    _staleX = _prevCx;
                    _staleY = _prevCy;
                    _hasStaleGuard = true;
                    _lastStaleCheckTick = 0;
                }
            }

            // 殘影鎖定期間，若使用者在該輸入框附近重新點擊滑鼠左鍵，立刻解除鎖定讓底線出現
            if (_hasStaleGuard && !titleChanged && lbtnJustPressed) {
                Native.POINT pt;
                if (Native.GetCursorPos(out pt) && Math.Abs(pt.Y - _staleY) < 80)
                    _hasStaleGuard = false;
            }

            bool userToggledIme = false;
            if (!_lastState.HasValue || state != _lastState.Value) {
                userToggledIme = _lastState.HasValue && !fgChanged && !titleChanged;
                _lastState = state;
                _bar.SetPalette(PaletteDarkBg[(int)state], PaletteLightBg[(int)state]);
            }

            int cx, cBottom;
            if (TryGetCaretScreenPos(fg, hasGti, ref gti, focusHwnd, true, out cx, out cBottom)) {
                if (_hasStaleGuard) {
                    if (cx == _staleX && cBottom == _staleY) {
                        int now = Environment.TickCount;
                        bool isEdit = false;
                        if (_lastStaleCheckTick == 0 || unchecked(now - _lastStaleCheckTick) >= 150) {
                            _lastStaleCheckTick = (now == 0) ? 1 : now;
                            isEdit = IsFocusedElementEdit();
                        }
                        if (!isEdit) {
                            _bar.HideBar();
                            HandleNoCaret(fg, state, userToggledIme);
                            return;
                        }
                    }
                    _hasStaleGuard = false;
                }
                MarkCaretSupported(_lastFgProc);
                _fallbackUnlocked = false;
                _noCaretSince = 0;
                DisableCursorFallback();
                _prevCx = cx;
                _prevCy = cBottom;
                _bar.ShowAt(cx, cBottom, focusHwnd);
            } else {
                _hasStaleGuard = false;
                _bar.HideBar();
                HandleNoCaret(fg, state, userToggledIme);
            }
        }

        // 無文字游標時的備援策略：
        // 1. 本次執行期已看過底線的程式（純記憶體學習）：平常維持原生滑鼠游標；僅在使用者主動切換輸入法仍無底線時破例啟用。
        // 2. 未曾出現過底線的程式（如 winc / Zed）：連續 250ms 無底線即啟用三色 I-Beam 備援。
        private void HandleNoCaret(IntPtr fgHwnd, ImeState state, bool userToggledIme) {
            bool isKnownCaretApp = !string.IsNullOrEmpty(_lastFgProc) && _caretApps.Contains(_lastFgProc);
            if (!isKnownCaretApp) {
                EnableCursorFallbackIfNeeded(fgHwnd, state, false);
                return;
            }

            if (userToggledIme) _fallbackUnlocked = true;

            if (_fallbackUnlocked) {
                EnableCursorFallbackIfNeeded(fgHwnd, state, true);
            } else {
                _noCaretSince = 0;
                DisableCursorFallback();
            }
        }

        private void MarkCaretSupported(string procName) {
            if (!string.IsNullOrEmpty(procName)) _caretApps.Add(procName);
        }

        // 以 PROCESS_QUERY_LIMITED_INFORMATION 取得執行檔名（一般權限亦可跨權限讀取系統管理員視窗）
        private static string GetProcessName(uint pid) {
            if (pid == 0) return "";
            IntPtr hProc = Native.OpenProcess(Native.PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
            if (hProc == IntPtr.Zero) return "";
            try {
                var sb = new StringBuilder(260);
                int len = sb.Capacity;
                if (Native.QueryFullProcessImageName(hProc, 0, sb, ref len) && len > 0)
                    return Path.GetFileNameWithoutExtension(sb.ToString(0, len)) ?? "";
            } catch {
            } finally {
                Native.CloseHandle(hProc);
            }
            return "";
        }

        // 連續 250ms 抓不到文字游標才啟用三色 I-Beam 備援（破例解鎖時立即生效）；切換視窗時取樣一次視窗底色明暗決定深/淺外框
        private void EnableCursorFallbackIfNeeded(IntPtr fgHwnd, ImeState state, bool immediate) {
            if (!immediate) {
                int now = Environment.TickCount;
                if (_noCaretSince == 0) {
                    _noCaretSince = (now == 0) ? 1 : now;
                    return;
                }
                if (unchecked(now - _noCaretSince) < 250) return;
            }

            if (fgHwnd != _fgBgSampledHwnd || _lastFgTitle != _fgBgSampledTitle) {
                _fgBgSampledHwnd = fgHwnd;
                _fgBgSampledTitle = _lastFgTitle;
                _fgIsDarkBg = IsWindowBackgroundDark(fgHwnd);
            }

            if (!_appliedCursorState.HasValue || _appliedCursorState.Value != state || _appliedCursorDarkBg != _fgIsDarkBg) {
                CursorRecolor.ApplyCursor((_fgIsDarkBg ? _curDark : _curLight)[(int)state]);
                _appliedCursorState = state;
                _appliedCursorDarkBg = _fgIsDarkBg;
            }
        }

        // 在視窗內部 5 個分散點做多數決（避開邊框與單一文字/圖片誤判），僅在換視窗或換分頁時跑一次
        private static bool IsWindowBackgroundDark(IntPtr hwnd) {
            Native.RECT r;
            if (!Native.GetWindowRect(hwnd, out r)) return true;
            int w = r.Right - r.Left, h = r.Bottom - r.Top;
            if (w < 40 || h < 40) return true;

            Rectangle scr = Screen.FromPoint(new Point((r.Left + r.Right) / 2, (r.Top + r.Bottom) / 2)).Bounds;
            int[,] ratios = { { 25, 30 }, { 75, 30 }, { 50, 50 }, { 25, 70 }, { 75, 70 } };

            IntPtr hdc = Native.GetDC(IntPtr.Zero);
            if (hdc == IntPtr.Zero) return true;
            try {
                int darkCount = 0, validCount = 0;
                for (int i = 0; i < 5; i++) {
                    int px = Math.Max(scr.Left + 1, Math.Min(scr.Right - 2, r.Left + w * ratios[i, 0] / 100));
                    int py = Math.Max(scr.Top + 1,  Math.Min(scr.Bottom - 2, r.Top + h * ratios[i, 1] / 100));
                    uint cref = Native.GetPixel(hdc, px, py);
                    if (cref == 0xFFFFFFFF) continue;
                    validCount++;
                    int lum = ((int)(cref & 0xFF) * 299 + (int)((cref >> 8) & 0xFF) * 587 + (int)((cref >> 16) & 0xFF) * 114) / 1000;
                    if (lum < 128) darkCount++;
                }
                return (validCount == 0) || (darkCount * 2 >= validCount);
            } finally {
                Native.ReleaseDC(IntPtr.Zero, hdc);
            }
        }

        private void DisableCursorFallback() {
            if (_appliedCursorState.HasValue) {
                CursorRecolor.RestoreOriginalFast();
                _appliedCursorState = null;
            }
        }

        private static string GetWindowTitle(IntPtr hwnd) {
            var sb = new StringBuilder(256);
            Native.GetWindowText(hwnd, sb, sb.Capacity);
            return sb.ToString();
        }

        private static bool IsInsideFg(bool hasFgRect, ref Native.RECT fgRect, int x, int y) {
            return !hasFgRect || (x >= fgRect.Left && x <= fgRect.Right && y >= fgRect.Top && y <= fgRect.Bottom);
        }

        private static ImeState DetectImeState(IntPtr hwnd, uint tid) {
            if ((Native.GetKeyState(Native.VK_CAPITAL) & 1) != 0)
                return ImeState.Caps;

            IntPtr hkl = Native.GetKeyboardLayout(tid);
            int langId = ((int)hkl.ToInt64()) & 0xFF;
            if (langId != 0x04)
                return ImeState.English;

            IntPtr imeWnd = Native.ImmGetDefaultIMEWnd(hwnd);
            if (imeWnd == IntPtr.Zero)
                return ImeState.English;

            IntPtr openStatus, convMode;
            Native.SendMessageTimeout(imeWnd, Native.WM_IME_CONTROL, (IntPtr)Native.IMC_GETOPENSTATUS, IntPtr.Zero, Native.SMTO_ABORTIFHUNG, 50, out openStatus);
            if (openStatus == IntPtr.Zero)
                return ImeState.English;

            Native.SendMessageTimeout(imeWnd, Native.WM_IME_CONTROL, (IntPtr)Native.IMC_GETCONVERSIONMODE, IntPtr.Zero, Native.SMTO_ABORTIFHUNG, 50, out convMode);
            bool isNative = (((int)convMode.ToInt64()) & 1) != 0;
            return isNative ? ImeState.Chinese : ImeState.English;
        }

        private bool TryGetCaretScreenPos(IntPtr fgHwnd, bool hasGti, ref Native.GUITHREADINFO gti, IntPtr focusHwnd, bool allowUia, out int x, out int bottom) {
            x = 0; bottom = 0;

            Native.RECT fgRect;
            bool hasFgRect = Native.GetWindowRect(fgHwnd, out fgRect);

            if (hasGti && gti.hwndCaret != IntPtr.Zero) {
                int h = gti.rcCaret.Bottom - gti.rcCaret.Top;
                if (h > 0 && h < 300) {
                    // 修正 DPI-Unaware 舊視窗（96 DPI）在高 DPI 螢幕（如 125%）下 rcCaret 未縮放導致游標偏左的問題
                    var origin = new Native.POINT { X = 0, Y = 0 };
                    if (Native.ClientToScreen(gti.hwndCaret, ref origin)) {
                        float ratio = 1.0f;
                        try {
                            uint winDpi = Native.GetDpiForWindow(gti.hwndCaret);
                            uint sysDpi = Native.GetDpiForSystem();
                            if (winDpi > 0 && sysDpi > 0 && winDpi != sysDpi)
                                ratio = (float)sysDpi / winDpi;
                        } catch { }

                        int sx = origin.X + (int)Math.Round(gti.rcCaret.Left * ratio);
                        int sy = origin.Y + (int)Math.Round(gti.rcCaret.Bottom * ratio);
                        if (IsInsideFg(hasFgRect, ref fgRect, sx, sy)) {
                            x = sx;
                            bottom = sy;
                            return true;
                        }
                    }
                }
            }

            try {
                Guid iid = IID_IAccessible;
                Native.IAccessible acc;
                if (Native.AccessibleObjectFromWindow(focusHwnd, Native.OBJID_CARET, ref iid, out acc) == 0 && acc != null) {
                    bool visible = true;
                    int left = 0, top = 0, w = 0, h = 0;
                    try {
                        try {
                            object stObj = acc.get_accState(0);
                            if (stObj is int) {
                                int st = (int)stObj;
                                if ((st & (Native.STATE_SYSTEM_INVISIBLE | Native.STATE_SYSTEM_OFFSCREEN)) != 0)
                                    visible = false;
                            }
                        } catch { }

                        if (visible)
                            acc.accLocation(out left, out top, out w, out h, 0);
                    } finally {
                        Marshal.ReleaseComObject(acc);
                    }

                    if (visible && h > 0 && h < 300 && (left != 0 || top != 0)) {
                        int btm = top + h;
                        if (IsInsideFg(hasFgRect, ref fgRect, left, btm)) {
                            x = left;
                            bottom = btm;
                            return true;
                        }
                    }
                }
            } catch { }

            // 第 3 層備援：UIAutomation TextPattern.GetSelection（支援預設全選聚焦的網址列、搜尋框、現代視窗）
            if (allowUia && _uia != null) {
                int now = Environment.TickCount;
                if (unchecked(now - _lastUiaTick) >= 80) {
                    _lastUiaTick = now;
                    _lastUiaValid = TryGetCaretFromUia(hasFgRect, fgRect, out _lastUiaX, out _lastUiaBottom);
                }
                if (_lastUiaValid) {
                    x = _lastUiaX;
                    bottom = _lastUiaBottom;
                    return true;
                }
            }

            return false;
        }

        // 檢查 UIA 元件是否為可編輯的 Edit 控制項（排除網頁文章 Document / Text 及唯讀欄位）
        private static bool IsEditableEditControl(Native.IUIAutomationElement el) {
            if (el == null) return false;
            try {
                object ct;
                if (el.GetCurrentPropertyValue(UIA_ControlTypePropertyId, out ct) != 0 || !(ct is int) || (int)ct != UIA_EditControlTypeId)
                    return false;
                object ro;
                if (el.GetCurrentPropertyValue(UIA_ValueIsReadOnlyPropertyId, out ro) == 0 && ro is bool && (bool)ro)
                    return false;
                return true;
            } catch {
                return false;
            }
        }

        // 檢查 UIA 目前聚焦元件是否為標準可編輯輸入框（Edit），用於放行開新分頁自動聚焦網址列而不放行網頁殘影
        private bool IsFocusedElementEdit() {
            if (_uia == null) return false;
            Native.IUIAutomationElement focused = null;
            try {
                if (_uia.GetFocusedElement(out focused) != 0 || focused == null) return false;
                return IsEditableEditControl(focused);
            } catch {
            } finally {
                if (focused != null) Marshal.ReleaseComObject(focused);
            }
            return false;
        }

        private bool TryGetCaretFromUia(bool hasFgRect, Native.RECT fgRect, out int x, out int bottom) {
            x = 0; bottom = 0;
            Native.IUIAutomationElement focused = null;
            object patObj = null;
            Native.IUIAutomationTextRangeArray ranges = null;
            Native.IUIAutomationTextRange range = null;
            try {
                if (_uia.GetFocusedElement(out focused) != 0 || focused == null) return false;

                // 優先嘗試 TextPattern2.GetCaretRange（Win11 記事本等支援 CaretRange 的現代元件）
                Guid iid2 = IID_TextPattern2;
                if (focused.GetCurrentPatternAs(UIA_TextPattern2Id, ref iid2, out patObj) == 0 && patObj != null) {
                    var tp2 = patObj as Native.IUIAutomationTextPattern2;
                    int isActive;
                    if (tp2 != null) tp2.GetCaretRange(out isActive, out range);
                }

                // 若無 CaretRange，退回 TextPattern.GetSelection：
                // - 空範圍（無反白文字，rects 為空）：屬於真實閃爍游標（如 Windows Terminal），直接展開 1 字元取座標
                // - 非空選取（有反白文字，rects 非空）：僅針對「非唯讀 Edit 輸入框」（如預設全選網址列）放行，
                //   藉此過濾普通網頁文章與唯讀文字的滑鼠反白選取
                bool fromSelection = false;
                if (range == null) {
                    if (patObj != null) { Marshal.ReleaseComObject(patObj); patObj = null; }
                    Guid iid1 = IID_TextPattern;
                    if (focused.GetCurrentPatternAs(UIA_TextPatternId, ref iid1, out patObj) != 0 || patObj == null) return false;
                    var tp1 = patObj as Native.IUIAutomationTextPattern;
                    if (tp1 == null || tp1.GetSelection(out ranges) != 0 || ranges == null) return false;
                    int len;
                    if (ranges.get_Length(out len) != 0 || len <= 0) return false;
                    if (ranges.GetElement(len - 1, out range) != 0 || range == null) return false;
                    fromSelection = true;
                }

                double[] rects;
                bool expanded = false;
                if (range.GetBoundingRectangles(out rects) != 0 || rects == null || rects.Length < 4) {
                    // 退化空範圍（無選取文字時的閃爍游標）：展開 1 字元取得邊界座標
                    range.ExpandToEnclosingUnit(0);
                    expanded = true;
                    if (range.GetBoundingRectangles(out rects) != 0 || rects == null || rects.Length < 4) return false;
                } else if (fromSelection && !IsEditableEditControl(focused)) {
                    return false;
                }

                int i = rects.Length - 4;
                double left = rects[i], top = rects[i + 1], width = rects[i + 2], height = rects[i + 3];
                if (height > 0 && height < 300) {
                    int rx = (int)Math.Round(expanded ? left : (left + width));
                    int rb = (int)Math.Round(top + height);
                    if (IsInsideFg(hasFgRect, ref fgRect, rx, rb)) {
                        x = rx;
                        bottom = rb;
                        return true;
                    }
                }
            } catch {
            } finally {
                if (range != null) Marshal.ReleaseComObject(range);
                if (ranges != null) Marshal.ReleaseComObject(ranges);
                if (patObj != null) Marshal.ReleaseComObject(patObj);
                if (focused != null) Marshal.ReleaseComObject(focused);
            }
            return false;
        }

        private Icon LoadAppIcon() {
            try {
                Icon exeIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (exeIcon != null) return exeIcon;
            } catch { }

            using (var bmp = new Bitmap(16, 16))
            using (var g = Graphics.FromImage(bmp)) {
                g.Clear(Color.Transparent);
                using (var b = new SolidBrush(PaletteDarkBg[(int)ImeState.English]))
                    g.FillRectangle(b, 2, 2, 12, 12);
                _fallbackHIcon = bmp.GetHicon();
                return Icon.FromHandle(_fallbackHIcon);
            }
        }

        private void Cleanup() {
            if (_cleanedUp) return;
            _cleanedUp = true;
            _timer.Stop();
            if (_winEventHook != IntPtr.Zero) { Native.UnhookWinEvent(_winEventHook); _winEventHook = IntPtr.Zero; }
            if (_uia != null) { try { Marshal.ReleaseComObject(_uia); } catch { } _uia = null; }
            _bar.HideBar();
            _bar.Dispose();
            CursorRecolor.RestoreAndDispose();
            for (int i = 0; i < 3; i++) {
                if (_curDark[i]  != IntPtr.Zero) { Native.DestroyIcon(_curDark[i]);  _curDark[i]  = IntPtr.Zero; }
                if (_curLight[i] != IntPtr.Zero) { Native.DestroyIcon(_curLight[i]); _curLight[i] = IntPtr.Zero; }
            }
            _tray.Visible = false;
            _tray.Dispose();
            if (_fallbackHIcon != IntPtr.Zero) { Native.DestroyIcon(_fallbackHIcon); _fallbackHIcon = IntPtr.Zero; }
        }

        protected override void ExitThreadCore() {
            Cleanup();
            base.ExitThreadCore();
        }
    }

    static class Program {
        [STAThread]
        static void Main() {
            bool createdNew;
            using (var mutex = new Mutex(true, "Local\\Artin_ImeTip_SingleInstance", out createdNew)) {
                if (!createdNew) return;
                Native.SetProcessDPIAware();
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Application.Run(new AppContext());
            }
        }
    }
}
