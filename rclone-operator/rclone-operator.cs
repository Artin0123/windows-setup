// ==========================================================================
// csc-variant: rclone-transfer MODE_TRANSFER
// csc-variant: rclone-delete MODE_DELETE
//  RcloneOperator — rclone-transfer.exe / rclone-delete.exe 主視窗與進入點
//  編譯：csc-build.cmd rclone-operator.cs rclone-core.cs rclone-native.cs
//  Windows 內建 csc.exe 為 C# 5 編譯器，不使用 $"..."、?.、nameof 等語法。
// ==========================================================================
#if !MODE_TRANSFER && !MODE_DELETE
#define MODE_TRANSFER
#endif

using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace RcloneOperator
{
    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            NativeUi.EnableDpiAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            List<string> files = new List<string>();
            if (args != null)
            {
                foreach (string a in args)
                {
                    string t = RcloneCore.CleanPath(a);
                    if (t.Length > 0 && !t.StartsWith("-") && !t.StartsWith("/")) files.Add(t);
                }
            }
            using (MainForm form = new MainForm(files.ToArray()))
                Application.Run(form);
        }
    }

    internal sealed class MainForm : Form
    {
#if MODE_TRANSFER
        private const string AppTitle = "Rclone 傳輸";
        private const string HintIdle = "將檔案或資料夾拖曳到這個視窗\r\n\r\n遠端磁碟的項目　→　下載到本機\r\n本機磁碟的項目　→　上傳到遠端";
        private const string HintOver = "放開滑鼠即可開始傳輸";
#else
        private const string AppTitle = "Rclone 刪除";
        private const string HintIdle = "將「遠端磁碟」中的檔案或資料夾拖曳到這個視窗\r\n\r\n會直接從遠端永久刪除，不會經過資源回收筒";
        private const string HintOver = "放開滑鼠以選取要刪除的項目";
#endif

        private static readonly Color CForm = Color.FromArgb(24, 24, 27);
        private static readonly Color CConsole = Color.FromArgb(18, 18, 20);
        private static readonly Color CPanel = Color.FromArgb(30, 30, 34);
        private static readonly Color CInput = Color.FromArgb(42, 42, 48);
        private static readonly Color CBtnSub = Color.FromArgb(54, 54, 62);
        private static readonly Color CText = Color.FromArgb(228, 228, 232);
        private static readonly Color CDim = Color.FromArgb(150, 152, 160);
        private static readonly Color CHot = Color.FromArgb(126, 217, 158);
        private static readonly Color CWarn = Color.FromArgb(240, 200, 90);

        private readonly Config _cfg;
        private readonly RcloneCore _rclone;
        private readonly RichTextBox _console;
        private readonly Label _hint;
        private readonly Label _lblStatus;
#if MODE_TRANSFER
        private readonly TextBox _txtDownload;
        private readonly TextBox _txtUpload;
        private bool _updatingPath;
#endif
        private volatile bool _working;
        private ManualResetEvent _confirmEv;
        private bool? _confirmRes;
        private int _progressStart = -1;

        public MainForm(string[] initialFiles)
        {
            NativeUi.EnableDarkAppMode();

            Text = AppTitle;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(860, 560);
            MinimumSize = new Size(640, 420);
            BackColor = CForm;
            ForeColor = CText;
            Font = new Font("Microsoft YaHei", 11f, FontStyle.Regular);
            AllowDrop = true;
            KeyPreview = true;
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            string exeDir = "";
            try { exeDir = Path.GetDirectoryName(Application.ExecutablePath); } catch { }
            _cfg = Config.Load(exeDir, true);
            _rclone = new RcloneCore(Write);

            Panel mainArea = new Panel { Dock = DockStyle.Fill, BackColor = CConsole, Padding = new Padding(12, 10, 12, 10), AllowDrop = true };
            _console = new RichTextBox
            {
                Dock = DockStyle.Fill, ReadOnly = true, BorderStyle = BorderStyle.None,
                BackColor = CConsole, ForeColor = CText, Font = Font, DetectUrls = false,
                ScrollBars = RichTextBoxScrollBars.Vertical, WordWrap = true,
                HideSelection = false, AllowDrop = true, Visible = false
            };
            _console.HandleCreated += delegate { NativeUi.ApplyDarkScrollbar(_console.Handle); };

            _hint = new Label
            {
                Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter,
                BackColor = CConsole, ForeColor = CDim, Font = Font, Text = HintIdle, AllowDrop = true
            };
            mainArea.Controls.Add(_console);
            mainArea.Controls.Add(_hint);

            TableLayoutPanel bottom = new TableLayoutPanel
            {
                Dock = DockStyle.Bottom, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
                BackColor = CPanel, Padding = new Padding(16, 14, 16, 14)
            };
#if MODE_TRANSFER
            bottom.ColumnCount = 4;
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
#else
            bottom.ColumnCount = 1;
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
#endif

            int row = 0;
#if MODE_TRANSFER
            bottom.Controls.Add(MakeLabel("下載位置"), 0, row);
            bottom.Controls.Add(MakeBox(_cfg.DownloadDir, out _txtDownload), 1, row);
            bottom.Controls.Add(MakeSubButton("選取位置", delegate { PickDownloadDir(); }), 2, row);
            bottom.Controls.Add(MakeSubButton("開啟位置", delegate { OpenDir(_txtDownload, "下載位置"); }), 3, row);
            row++;

            bottom.Controls.Add(MakeLabel("上傳位置"), 0, row);
            bottom.Controls.Add(MakeBox(_cfg.UploadDir, out _txtUpload), 1, row);
            bottom.Controls.Add(MakeSubButton("選取位置", delegate { PickUploadDir(); }), 2, row);
            bottom.Controls.Add(MakeSubButton("開啟位置", delegate { OpenDir(_txtUpload, "上傳位置"); }), 3, row);
            row++;

            _txtDownload.TextChanged += delegate { OnPathChanged(_txtDownload); };
            _txtUpload.TextChanged += delegate { OnPathChanged(_txtUpload); };
            _txtDownload.Leave += delegate { SavePaths(); };
            _txtUpload.Leave += delegate { SavePaths(); };
#endif
            _lblStatus = new Label
            {
                Dock = DockStyle.Fill, Height = 30, TextAlign = ContentAlignment.MiddleLeft,
                Margin = new Padding(0, row > 0 ? 6 : 0, 0, 0)
            };
            bottom.Controls.Add(_lblStatus, 0, row);
            bottom.SetColumnSpan(_lblStatus, bottom.ColumnCount);

            Controls.Add(mainArea);
            Controls.Add(bottom);

            _lblStatus.ForeColor = CDim;
            _lblStatus.Text = "正在偵測執行中的 rclone mount…";
            foreach (Control c in new Control[] { this, mainArea, _hint, _console, bottom }) WireDrop(c);

            KeyDown += OnKeyDown;
            FormClosing += delegate
            {
#if MODE_TRANSFER
                SavePaths();
#endif
                _rclone.KillCurrent();
            };

            if (initialFiles != null && initialFiles.Length > 0)
            {
                _hint.Visible = false;
                _console.Visible = true;
                Shown += delegate { StartBatch(initialFiles); };
            }
            else
            {
                Shown += delegate { StartDetectMounts(); };
            }
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            NativeUi.ApplyDarkTitleBar(Handle);
        }

        private static Label MakeLabel(string text)
        {
            return new Label { Text = text, AutoSize = true, Anchor = AnchorStyles.Left, ForeColor = CDim, Margin = new Padding(0, 6, 14, 6) };
        }

        private static Panel MakeBox(string text, out TextBox tb)
        {
            Panel wrap = new Panel
            {
                Dock = DockStyle.Fill, AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink,
                MinimumSize = new Size(0, 38), BackColor = CInput, Padding = new Padding(10, 8, 10, 8),
                Margin = new Padding(0, 6, 0, 6), Cursor = Cursors.IBeam
            };
            TextBox box = new TextBox { Text = text ?? "", Dock = DockStyle.Top, BorderStyle = BorderStyle.None, BackColor = CInput, ForeColor = CText };
            wrap.Controls.Add(box);
            wrap.Click += delegate { box.Focus(); };
            tb = box;
            return wrap;
        }

        private static Button MakeSubButton(string text, EventHandler onClick)
        {
            Button btn = new Button
            {
                Text = text, Width = 116, Height = 38, Dock = DockStyle.Fill, FlatStyle = FlatStyle.Flat,
                BackColor = CBtnSub, ForeColor = CText, Cursor = Cursors.Hand, Margin = new Padding(8, 6, 0, 6)
            };
            btn.FlatAppearance.BorderSize = 0;
            btn.Click += onClick;
            return btn;
        }

        private void WireDrop(Control c)
        {
            c.AllowDrop = true;
            c.DragEnter += OnDragEnter;
            c.DragOver += OnDragEnter;
            c.DragLeave += delegate { if (_hint.Visible) { _hint.ForeColor = CDim; _hint.Text = HintIdle; } };
            c.DragDrop += OnDragDrop;
        }

        private void RefreshStatus(string note, bool isWarn)
        {
            string sum = _cfg.Summary();
            if (string.IsNullOrEmpty(sum))
            {
                _lblStatus.ForeColor = CWarn;
                _lblStatus.Text = "偵測不到執行中的 rclone mount，請先掛載遠端磁碟後重開";
                return;
            }
            _lblStatus.ForeColor = isWarn ? CWarn : (string.IsNullOrEmpty(note) ? CDim : CHot);
            _lblStatus.Text = string.IsNullOrEmpty(note) ? sum : sum + "　—　" + note;
        }

#if MODE_TRANSFER
        private void OnPathChanged(TextBox box)
        {
            if (_updatingPath) return;
            string raw = box.Text ?? "";
            string clean = RcloneCore.CleanPath(raw);
            if (raw.StartsWith("\"") || raw.EndsWith("\""))
            {
                _updatingPath = true;
                try
                {
                    box.Text = clean;
                    box.SelectionStart = clean.Length;
                }
                finally { _updatingPath = false; }
            }
        }

        private void SavePaths()
        {
            bool changed = false;
            string dl = RcloneCore.CleanPath(_txtDownload.Text);
            char d;
            if ((dl.Length == 0 || RcloneCore.TryGetDrive(RcloneCore.Expand(dl), out d)) && dl != _cfg.DownloadDir)
            { _cfg.DownloadDir = dl; changed = true; }

            string ul = RcloneCore.CleanPath(_txtUpload.Text);
            if ((ul.Length == 0 || (RcloneCore.TryGetDrive(RcloneCore.Expand(ul), out d) && (!_cfg.HasLiveMounts || _cfg.IsRemoteDrive(d)))) && ul != _cfg.UploadDir)
            { _cfg.UploadDir = ul; changed = true; }

            if (changed) _cfg.Save();
        }

        private void PickDownloadDir()
        {
            string picked = NativeFolder.Pick(Handle, "選取下載位置", RcloneCore.Expand(RcloneCore.CleanPath(_txtDownload.Text)));
            if (!string.IsNullOrEmpty(picked)) { _txtDownload.Text = picked; SavePaths(); RefreshStatus(null, false); }
        }

        private void PickUploadDir()
        {
            bool updated;
            if (_cfg.RefreshMounts(out updated) && updated)
            {
                _cfg.Save();
                if (!string.IsNullOrEmpty(_cfg.UploadDir) && _txtUpload.Text != _cfg.UploadDir)
                    _txtUpload.Text = _cfg.UploadDir;
            }

            char rd = _cfg.RemoteDriveChar();
            if (!_cfg.HasLiveMounts || rd == '\0') { RefreshStatus("尚未偵測到遠端掛載磁碟", true); return; }

            string root = rd + ":\\";
            string cur = RcloneCore.Expand(RcloneCore.CleanPath(_txtUpload.Text));
            string picked = NativeFolder.Pick(Handle, "選取遠端磁碟內的上傳位置",
                Directory.Exists(cur) ? cur : (Directory.Exists(root) ? root : ""));
            if (string.IsNullOrEmpty(picked)) return;

            char pickedDrive;
            if (!RcloneCore.TryGetDrive(picked, out pickedDrive) || !_cfg.IsRemoteDrive(pickedDrive))
            {
                RefreshStatus("請選取遠端掛載磁碟（" + _cfg.Summary() + "）內的資料夾", true);
                return;
            }
            _txtUpload.Text = Path.GetFullPath(picked);
            SavePaths();
            RefreshStatus(null, false);
        }

        private void OpenDir(TextBox box, string label)
        {
            string dir = RcloneCore.Expand(RcloneCore.CleanPath(box.Text));
            if (string.IsNullOrEmpty(dir)) { RefreshStatus("尚未設定" + label + "，請先選取位置", true); return; }
            if (!Directory.Exists(dir)) { RefreshStatus("資料夾不存在：" + dir, true); return; }
            if (!NativeFolder.OpenFast(dir)) RefreshStatus("無法開啟檔案總管", true);
        }
#endif

        // ------------------------------------------------------------ 拖曳與按鍵
        private void OnDragEnter(object sender, DragEventArgs e)
        {
            if (!_working && e.Data != null && e.Data.GetDataPresent(DataFormats.FileDrop))
            {
                e.Effect = DragDropEffects.Copy;
                if (_hint.Visible) { _hint.ForeColor = CHot; _hint.Text = HintOver; }
            }
            else e.Effect = DragDropEffects.None;
        }

        private void OnDragDrop(object sender, DragEventArgs e)
        {
            if (_hint.Visible) { _hint.ForeColor = CDim; _hint.Text = HintIdle; }
            if (_working) return;
            string[] files = e.Data == null ? null : e.Data.GetData(DataFormats.FileDrop) as string[];
            if (files != null && files.Length > 0) StartBatch(files);
        }

        private void OnKeyDown(object sender, KeyEventArgs e)
        {
            if (_confirmEv != null)
            {
                if (e.KeyCode == Keys.Enter || e.KeyCode == Keys.Escape)
                {
                    _confirmRes = (e.KeyCode == Keys.Enter);
                    ManualResetEvent ev = _confirmEv; _confirmEv = null;
                    if (ev != null) { try { ev.Set(); } catch (ObjectDisposedException) { } }
                    if (_confirmRes == false) Write("已取消。", OutKind.Warn);
                    e.Handled = true;
                }
                return;
            }
            if (ActiveControl is TextBox) return;

            if (e.KeyCode == Keys.Enter && _console.Visible && !_working)
            {
                _console.Clear();
                _progressStart = -1;
                _console.Visible = false;
                _hint.ForeColor = CDim;
                _hint.Text = HintIdle;
                _hint.Visible = true;
                e.Handled = true;
            }
        }

        private bool AskConfirm(string message)
        {
            ManualResetEvent ev = new ManualResetEvent(false);
            _confirmRes = null;
            _confirmEv = ev;
            Ui(delegate
            {
                _hint.Visible = false;
                _console.Visible = true;
                WriteNow("", OutKind.Normal);
                foreach (string line in (message ?? "").Replace("\r\n", "\n").Split('\n'))
                    if (line.Length > 0) WriteNow(line, OutKind.Normal);
                WriteNow("按 Enter 執行，Esc 取消", OutKind.Dim);
                try { _console.Focus(); Activate(); } catch { }
            });
            while (!ev.WaitOne(200))
            {
                try { if (IsDisposed || !IsHandleCreated) break; } catch { break; }
            }
            bool ok = (_confirmRes == true);
            _confirmEv = null; _confirmRes = null;
            ev.Set(); ev.Close();
            return ok;
        }

        // ------------------------------------------------------------ 執行流程
        private void StartDetectMounts()
        {
            Thread t = new Thread(delegate()
            {
                bool exists = File.Exists(_cfg.FilePath);
                bool updated;
                bool has = _cfg.RefreshMounts(out updated);
                if (has)
                {
                    if (updated || !exists) { _cfg.AutoDetected = updated; _cfg.Save(); }
                }
                else if (!exists)
                {
                    _cfg.Save();
                }
                Ui(delegate
                {
#if MODE_TRANSFER
                    if (updated && !string.IsNullOrEmpty(_cfg.UploadDir) && _txtUpload.Text != _cfg.UploadDir)
                        _txtUpload.Text = _cfg.UploadDir;
#endif
                    RefreshStatus(_cfg.AutoDetected ? "已自動偵測掛載並寫入設定檔" : null, false);
                });
            });
            t.IsBackground = true;
            t.Start();
        }

        private void StartBatch(string[] files)
        {
            if (_working) return;
            _working = true;
            Ui(delegate
            {
                _hint.Visible = false;
                _console.Visible = true;
                Text = AppTitle + "　—　處理中…";
                try { _console.Focus(); } catch { }
            });

            Thread t = new Thread(delegate()
            {
                try { ProcessBatch(files); }
                catch (Exception ex) { Write("未預期的錯誤：" + ex.Message, OutKind.Err); }
                finally
                {
                    _working = false;
                    Write("可繼續拖曳檔案，按 Enter 回到待機畫面", OutKind.Dim);
                    Ui(delegate { Text = AppTitle; });
                }
            });
            t.IsBackground = true;
            t.Start();
        }

        private void ProcessBatch(string[] paths)
        {
            bool updated;
            bool hasMounts = _cfg.RefreshMounts(out updated);
            if (updated)
            {
                _cfg.Save();
                Ui(delegate
                {
#if MODE_TRANSFER
                    if (!string.IsNullOrEmpty(_cfg.UploadDir) && _txtUpload.Text != _cfg.UploadDir)
                        _txtUpload.Text = _cfg.UploadDir;
#endif
                    RefreshStatus("已自動偵測掛載並寫入設定檔", false);
                });
            }
            else if (!hasMounts)
            {
                Ui(delegate { RefreshStatus(null, false); });
            }

            if (!hasMounts)
            {
                Write("尚未偵測到執行中的 rclone mount，請先啟動掛載後重試。", OutKind.Err);
                return;
            }

            string downloadDir = "", uploadDir = "";
#if MODE_TRANSFER
            UiSync(delegate
            {
                downloadDir = RcloneCore.CleanPath(_txtDownload.Text);
                uploadDir = RcloneCore.CleanPath(_txtUpload.Text);
                return true;
            });
#endif

            List<Plan> plans = new List<Plan>();
            foreach (string p in paths)
            {
                Plan plan; string err;
                if (RcloneCore.TryPlan(p, _cfg, downloadDir, uploadDir, out plan, out err)) plans.Add(plan);
                else Write(err, OutKind.Err);
            }
            if (plans.Count == 0) return;

#if MODE_DELETE
            StringBuilder sb = new StringBuilder();
            sb.Append("即將從遠端永久刪除以下 ").Append(plans.Count).Append(" 個項目：\n");
            for (int i = 0; i < plans.Count && i < 8; i++) sb.Append("• ").Append(plans[i].From).Append('\n');
            if (plans.Count > 8) sb.Append("…等共 ").Append(plans.Count).Append(" 項\n");
            sb.Append("不會經過 Windows 資源回收筒，無法還原。");
            if (!AskConfirm(sb.ToString())) return;
#endif

            int ok = 0, fail = 0;
            List<KeyValuePair<string, string>> pendingRefreshes = new List<KeyValuePair<string, string>>();
            HashSet<string> seenRefreshes = new HashSet<string>(StringComparer.Ordinal);
            foreach (Plan plan in plans)
            {
                if (Execute(plan))
                {
                    ok++;
                    if (plan.NeedsRefresh)
                    {
                        string normAddr = RcloneCore.NormalizeRcAddr(plan.RcAddr);
                        string normDir = RcloneCore.NormalizeRefreshDir(plan.RefreshDir);
                        string key = normAddr.ToUpperInvariant() + "\0" + normDir;
                        if (seenRefreshes.Add(key))
                            pendingRefreshes.Add(new KeyValuePair<string, string>(normAddr, normDir));
                    }
                }
                else
                {
                    fail++;
                }
            }

            if (pendingRefreshes.Count > 0)
            {
                Write("", OutKind.Normal);
                foreach (KeyValuePair<string, string> target in pendingRefreshes)
                    _rclone.RefreshMount(target.Value, target.Key);
            }

            Write("", OutKind.Normal);
            if (fail == 0) Write("全部完成，共 " + ok + " 個項目", OutKind.Ok);
            else Write("完成 " + ok + " 個，失敗 " + fail + " 個", OutKind.Warn);
        }

        private bool Execute(Plan p)
        {
            Write("", OutKind.Normal);
            Write(p.Direction + "　" + p.Describe, OutKind.Head);

            string args = p.Verb + " " + RcloneCore.Q(p.From)
                + (p.To.Length > 0 ? " " + RcloneCore.Q(p.To) : "")
                + ((p.Verb == "copy" || p.Verb == "copyto")
                    ? " --transfers 8 --stats 1s --stats-one-line --stats-log-level NOTICE --log-level NOTICE"
                    : "");

            int code = _rclone.Run(args);
            bool success = (code == 0);
            Write(success ? p.Direction + "完成：" + p.Name : p.Direction + "失敗（rclone 回傳 " + code + "）",
                success ? OutKind.Ok : OutKind.Err);

            return success;
        }

        // ----------------------------------------------------------- 輸出輔助
        private void Ui(Action a)
        {
            if (IsDisposed) return;
            try { if (InvokeRequired) BeginInvoke(a); else a(); } catch { }
        }

        private T UiSync<T>(Func<T> f)
        {
            if (IsDisposed || !IsHandleCreated) return default(T);
            if (!InvokeRequired) return f();
            object res = null;
            try { Invoke((MethodInvoker)delegate { res = f(); }); } catch { return default(T); }
            return (T)res;
        }

        private void Write(string text, OutKind kind) { Ui(delegate { WriteNow(text, kind); }); }

        private static Color ColorFor(OutKind k)
        {
            switch (k)
            {
                case OutKind.Head: return Color.FromArgb(130, 190, 255);
                case OutKind.Ok: return CHot;
                case OutKind.Warn: return CWarn;
                case OutKind.Err: return Color.FromArgb(255, 120, 110);
                case OutKind.Cmd: return Color.FromArgb(150, 150, 158);
                case OutKind.Dim: return CDim;
                case OutKind.Progress: return Color.FromArgb(110, 215, 215);
                default: return CText;
            }
        }

        private void WriteNow(string text, OutKind kind)
        {
            if (_console.IsDisposed) return;
            text = text ?? "";

            int savedStart = _console.SelectionStart, savedLen = _console.SelectionLength;
            bool keepSel = savedLen > 0;

            NativeUi.SetRedraw(_console.Handle, false);
            try
            {
                Color c = ColorFor(kind);
                if (kind == OutKind.Progress)
                {
                    if (_progressStart >= 0 && _progressStart <= _console.TextLength)
                    {
                        _console.Select(_progressStart, _console.TextLength - _progressStart);
                        _console.SelectionColor = c;
                        _console.SelectedText = text;
                    }
                    else
                    {
                        if (_console.TextLength > 0) AppendRaw("\r\n", CText);
                        _progressStart = _console.TextLength;
                        AppendRaw(text, c);
                    }
                }
                else
                {
                    if (_progressStart >= 0) { AppendRaw("\r\n", CText); _progressStart = -1; }
                    AppendRaw(text + "\r\n", c);
                }

                if (keepSel && savedStart + savedLen <= _console.TextLength)
                    _console.Select(savedStart, savedLen);
                else
                {
                    _console.SelectionStart = _console.TextLength;
                    _console.SelectionLength = 0;
                    _console.ScrollToCaret();
                }
            }
            finally
            {
                NativeUi.SetRedraw(_console.Handle, true);
                _console.Invalidate();
            }
        }

        private void AppendRaw(string s, Color c)
        {
            _console.SelectionStart = _console.TextLength;
            _console.SelectionLength = 0;
            _console.SelectionColor = c;
            _console.SelectedText = s;
            _console.SelectionColor = CText;
        }
    }
}
