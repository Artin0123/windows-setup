// ==========================================================================
//  UsnFind — 免提權 NTFS 即時檔案搜尋工具（FileIdBothDirectoryInfo + 免權限 USN）
//  編譯：..\csc-build.cmd /nopause usnfind.cs usnfind-index.cs usnfind-ntfs.cs usnfind-native.cs
//  Windows 內建 csc.exe 為 C# 5 編譯器，不使用 $"..."、?.、nameof 等語法。
// ==========================================================================
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace UsnFind
{
    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            NativeUi.EnableDpiAware();
            NativeUi.EnableDarkAppMode();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string initialScope = "";
            if (args != null && args.Length > 0)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    string p = AppSettings.NormalizePath(args[i]);
                    if (p.Length >= 3 && Directory.Exists(p))
                    {
                        initialScope = p;
                        break;
                    }
                }
            }

            using (MainForm form = new MainForm(initialScope))
                Application.Run(form);
        }
    }

    internal sealed class MainForm : Form
    {
        private const string AppTitle = "UsnFind";

        // 深色模式調色盤（與 Rclone Operator 風格一致）
        private static readonly Color CForm = Color.FromArgb(24, 24, 27);
        private static readonly Color CSurface = Color.FromArgb(18, 18, 20);
        private static readonly Color CPanel = Color.FromArgb(30, 30, 34);
        private static readonly Color CInput = Color.FromArgb(38, 38, 44);
        private static readonly Color CBtn = Color.FromArgb(48, 48, 56);
        private static readonly Color CBtnHover = Color.FromArgb(62, 62, 72);
        private static readonly Color CBorder = Color.FromArgb(56, 56, 64);
        private static readonly Color CText = Color.FromArgb(228, 228, 232);
        private static readonly Color CDim = Color.FromArgb(150, 152, 160);
        private static readonly Color CDir = Color.FromArgb(132, 188, 255);
        private static readonly Color CAccent = Color.FromArgb(96, 165, 250);
        private static readonly Color CSelect = Color.FromArgb(52, 54, 64);
        private static readonly Color CSelectUnfocused = Color.FromArgb(40, 42, 48);
        private static readonly Color CWarn = Color.FromArgb(240, 195, 85);

        private static readonly string[] BaseColumnTitles = new string[]
        {
            "名稱", "路徑", "大小", "修改時間"
        };

        private readonly string _exePath;
        private readonly string _exeDir;
        private readonly string _settingsPath;
        private readonly string _cachePath;

        private readonly string _initialScope;
        private readonly AppSettings _settings;
        private readonly IndexStore _store = new IndexStore();

        // 固定尺寸分頁列與頁面容器
        private readonly Panel _tabBar;
        private readonly Panel _tabBtnSearch;
        private readonly Panel _tabBtnSettings;
        private readonly Label _tabLblSearch;
        private readonly Label _tabLblSettings;
        private readonly Panel _tabLineSearch;
        private readonly Panel _tabLineSettings;
        private readonly Panel _pageSearch;
        private readonly Panel _pageSettings;
        private bool _isSearchTabActive = true;

        // 搜尋分頁控制項
        private readonly TextBox _txtSearch;
        private readonly BufferedListView _listView;
        private readonly ImageList _rowHeightShim;
        private readonly Label _lblStatusLeft;
        private readonly Label _lblStatusRight;

        // 設定分頁控制項
        private readonly ListBox _lstInclude;
        private readonly ListBox _lstExclude;
        private readonly CheckBox _chkContextMenu;
        private readonly CheckBox _chkShowFolders;
        private readonly Label _lblContextStatus;
        private readonly Button _btnRebuild;
        private readonly Label _lblIndexStats;
        private readonly Label _lblSettingsTime;

        // 搜尋結果狀態
        private SearchSnapshot _activeSnapshot;
        private bool _isPreviewSnapshot;
        private bool _showHidden;
        private int[] _matchedIndices = new int[0];
        private int _searchGen;
        private SortColumn _displayedSortCol;
        private bool _displayedSortDesc;
        private bool _fittingColumns;
        private int _lastListClientWidth;
        private readonly int[] _minColWidths = new int[4];

        // 掃描與定時 USN 輪詢狀態
        private readonly System.Windows.Forms.Timer _usnTimer;
        private volatile bool _closing;
        private volatile bool _cancelScan;
        private volatile bool _rescanPending;
        private int _scanRunning;
        private int _usnRunning;
        private int _searchRunning;
        private int _usnDirtyUpdatesSinceSave;
        private DateTime _lastCacheSaveUtc = DateTime.UtcNow;
        private bool _syncingUi;
        private string _engineStatusNote = "";

        public MainForm(string initialScope)
        {
            _exePath = Application.ExecutablePath;
            _exeDir = Path.GetDirectoryName(_exePath) ?? AppDomain.CurrentDomain.BaseDirectory;
            _settingsPath = Path.Combine(_exeDir, "settings.ini");
            _cachePath = Path.Combine(_exeDir, "index.bin");

            _settings = AppSettings.Load(_settingsPath);
            _initialScope = initialScope ?? "";
            _showHidden = NativeUi.IsExplorerShowingHidden();
            _displayedSortCol = _settings.SortCol;
            _displayedSortDesc = _settings.SortDesc;
            _activeSnapshot = _store.GetSnapshot();

            Text = AppTitle;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(940, 600);
            MinimumSize = new Size(680, 440);
            BackColor = CForm;
            ForeColor = CText;
            Font = new Font("Microsoft YaHei", 11f, FontStyle.Regular);
            KeyPreview = true;
            try { Icon = Icon.ExtractAssociatedIcon(_exePath); } catch { }

            // 固定尺寸分頁列
            _tabBar = new Panel
            {
                Dock = DockStyle.Top,
                Height = 46,
                BackColor = CPanel
            };
            Panel tabDivider = new Panel
            {
                Dock = DockStyle.Bottom,
                Height = 1,
                BackColor = CBorder
            };

            _tabBtnSearch = CreateFixedTabButton("搜尋", 0, 116, 45, true, out _tabLblSearch, out _tabLineSearch);
            _tabBtnSettings = CreateFixedTabButton("設定", 116, 116, 45, false, out _tabLblSettings, out _tabLineSettings);
            _tabBar.Controls.Add(_tabBtnSearch);
            _tabBar.Controls.Add(_tabBtnSettings);
            _tabBar.Controls.Add(tabDivider);

            Panel pageHost = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = CForm
            };

            _pageSearch = new Panel { Dock = DockStyle.Fill, BackColor = CForm, Padding = new Padding(12, 10, 12, 10), Visible = true };
            _pageSettings = new Panel { Dock = DockStyle.Fill, BackColor = CForm, Padding = new Padding(14), Visible = false };

            // ==============================================================
            //  分頁一：搜尋（固定灰框深色搜尋列 + 原生深色表格）
            // ==============================================================
            Panel searchBorder = new Panel
            {
                Dock = DockStyle.Top,
                Height = 36,
                BackColor = CBorder,
                Padding = new Padding(1)
            };
            Panel searchWrap = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = CInput,
                Padding = new Padding(10, 4, 10, 4)
            };

            _txtSearch = new TextBox
            {
                Dock = DockStyle.Fill,
                BorderStyle = BorderStyle.None,
                BackColor = CInput,
                ForeColor = CText,
                Font = Font,
                TabIndex = 0
            };
            if (!string.IsNullOrEmpty(initialScope))
            {
                _txtSearch.Text = "\"" + initialScope + "\" ";
            }
            _txtSearch.HandleCreated += delegate { NativeUi.SetCueBanner(_txtSearch, "輸入檔名關鍵字（可貼上 \"路徑\" 後空格繼續搜尋）"); };
            _txtSearch.TextChanged += delegate { TriggerSearchAsync(); };
            _txtSearch.KeyDown += OnSearchBoxKeyDown;
            searchWrap.Controls.Add(_txtSearch);
            searchBorder.Controls.Add(searchWrap);

            Panel searchGap = new Panel { Dock = DockStyle.Top, Height = 8, BackColor = CForm };

            // 原生深色虛擬清單（固定 1px 灰框 + 深色捲軸）
            Panel listBorder = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = CBorder,
                Padding = new Padding(1)
            };
            _listView = new BufferedListView
            {
                Dock = DockStyle.Fill,
                View = View.Details,
                VirtualMode = true,
                OwnerDraw = true,
                FullRowSelect = true,
                HideSelection = false,
                MultiSelect = false,
                GridLines = false,
                BorderStyle = BorderStyle.None,
                BackColor = CSurface,
                ForeColor = CText,
                Font = Font
            };
            _rowHeightShim = new ImageList { ImageSize = new Size(1, 30) };
            _listView.SmallImageList = _rowHeightShim;

            int sizeMinW = Math.Max(
                TextRenderer.MeasureText("999.9 MB", Font).Width,
                TextRenderer.MeasureText("大小 ▼", Font).Width) + 22;
            int dateMinW = Math.Max(
                TextRenderer.MeasureText("12-23 22:45", Font).Width,
                TextRenderer.MeasureText("修改時間 ▼", Font).Width) + 22;
            int nameMinW = TextRenderer.MeasureText("名稱 ▼", Font).Width + 60;
            int pathMinW = TextRenderer.MeasureText("路徑 ▼", Font).Width + 100;

            _minColWidths[0] = nameMinW;
            _minColWidths[1] = pathMinW;
            _minColWidths[2] = sizeMinW;
            _minColWidths[3] = dateMinW;

            _listView.Columns.Add(BaseColumnTitles[0], Math.Max(200, nameMinW + 40));
            _listView.Columns.Add(BaseColumnTitles[1], 440);
            _listView.Columns.Add(BaseColumnTitles[2], sizeMinW, HorizontalAlignment.Right);
            _listView.Columns.Add(BaseColumnTitles[3], dateMinW);

            _listView.HandleCreated += delegate
            {
                NativeUi.ApplyDarkTheme(_listView.Handle, "DarkMode_Explorer");
                _listView.AttachDarkHeader(CPanel);
            };
            _listView.RetrieveVirtualItem += OnRetrieveVirtualItem;
            _listView.DrawColumnHeader += OnDrawColumnHeader;
            _listView.DrawItem += OnDrawItem;
            _listView.DrawSubItem += OnDrawSubItem;
            _listView.ColumnClick += OnColumnClick;
            _listView.ColumnWidthChanging += OnColumnWidthChanging;
            _listView.SizeChanged += OnListViewSizeChanged;
            _listView.DoubleClick += delegate { OpenSelectedItem(); };
            _listView.KeyDown += OnListViewKeyDown;
            _listView.ContextMenuStrip = BuildResultContextMenu();
            listBorder.Controls.Add(_listView);

            // 搜尋分頁底部狀態列：左邊放項目數與短暫狀態，右邊靠右對齊放更新時間
            Panel statusBar = new Panel
            {
                Dock = DockStyle.Bottom,
                Height = 32,
                BackColor = CForm,
                Padding = new Padding(2, 6, 2, 0)
            };
            _lblStatusLeft = new Label
            {
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleLeft,
                ForeColor = CDim,
                BackColor = CForm,
                AutoEllipsis = true,
                Text = "準備就緒"
            };
            _lblStatusRight = new Label
            {
                Dock = DockStyle.Right,
                AutoSize = true,
                TextAlign = ContentAlignment.MiddleRight,
                ForeColor = CDim,
                BackColor = CForm,
                Text = ""
            };
            statusBar.Controls.Add(_lblStatusLeft);
            statusBar.Controls.Add(_lblStatusRight);

            // Dock 順序：Fill 先加，再 Top（由下往上），最後 Bottom
            _pageSearch.Controls.Add(listBorder);
            _pageSearch.Controls.Add(searchGap);
            _pageSearch.Controls.Add(searchBorder);
            _pageSearch.Controls.Add(statusBar);

            // ==============================================================
            //  分頁二：設定
            // ==============================================================
            TableLayoutPanel settingsLayout = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                BackColor = CForm,
                ColumnCount = 1,
                RowCount = 4
            };
            settingsLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 45f));
            settingsLayout.RowStyles.Add(new RowStyle(SizeType.Percent, 45f));
            settingsLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            settingsLayout.RowStyles.Add(new RowStyle(SizeType.AutoSize));

            settingsLayout.Controls.Add(
                BuildPathListSection("要索引的路徑", out _lstInclude, OnAddIncludePath, OnRemoveIncludePath),
                0, 0);

            settingsLayout.Controls.Add(
                BuildPathListSection("排除的路徑", out _lstExclude, OnAddExcludePath, OnRemoveExcludePath),
                0, 1);

            // 右鍵選單與資料夾顯示開關
            FlowLayoutPanel shellFlow = new FlowLayoutPanel
            {
                Dock = DockStyle.Top,
                AutoSize = true,
                BackColor = CForm,
                FlowDirection = FlowDirection.LeftToRight,
                WrapContents = true,
                Margin = new Padding(2, 10, 0, 10)
            };
            _chkContextMenu = new CheckBox
            {
                Text = "整合到檔案總管右鍵選單",
                AutoSize = true,
                FlatStyle = FlatStyle.Standard,
                ForeColor = CText,
                BackColor = CForm,
                Margin = new Padding(0, 4, 24, 4)
            };
            _chkContextMenu.CheckedChanged += OnContextMenuToggleChanged;

            _chkShowFolders = new CheckBox
            {
                Text = "搜尋結果包含資料夾",
                AutoSize = true,
                FlatStyle = FlatStyle.Standard,
                ForeColor = CText,
                BackColor = CForm,
                Checked = _settings.ShowFolders,
                Margin = new Padding(0, 4, 16, 4)
            };
            _chkShowFolders.CheckedChanged += delegate
            {
                if (_syncingUi) return;
                _settings.ShowFolders = _chkShowFolders.Checked;
                _settings.Save(_settingsPath);
                TriggerSearchAsync();
            };

            _lblContextStatus = new Label
            {
                AutoSize = true,
                ForeColor = CWarn,
                BackColor = CForm,
                Margin = new Padding(0, 6, 0, 4)
            };
            shellFlow.Controls.Add(_chkContextMenu);
            shellFlow.Controls.Add(_chkShowFolders);
            shellFlow.Controls.Add(_lblContextStatus);
            settingsLayout.Controls.Add(shellFlow, 0, 2);

            // 底部列：左側已索引數量、中間靠右對齊更新時間、最右側按鈕固定與上方切齊，三者嚴格垂直置中
            TableLayoutPanel actionBar = new TableLayoutPanel
            {
                Dock = DockStyle.Top,
                Height = 44,
                BackColor = CForm,
                ColumnCount = 3,
                RowCount = 1,
                Margin = new Padding(0, 6, 0, 0)
            };
            actionBar.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
            actionBar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            actionBar.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 148f));
            actionBar.RowStyles.Add(new RowStyle(SizeType.Percent, 100f));

            _lblIndexStats = new Label
            {
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleLeft,
                AutoEllipsis = true,
                ForeColor = CDim,
                BackColor = CForm,
                Margin = new Padding(2, 0, 8, 0),
                Text = "已索引 0 項"
            };
            _lblSettingsTime = new Label
            {
                AutoSize = true,
                Anchor = AnchorStyles.Right,
                TextAlign = ContentAlignment.MiddleRight,
                ForeColor = CDim,
                BackColor = CForm,
                Margin = new Padding(8, 0, 6, 0),
                Text = ""
            };
            _btnRebuild = MakeDarkButton("重建索引", 132, 36);
            _btnRebuild.Anchor = AnchorStyles.Right;
            _btnRebuild.Margin = new Padding(10, 0, 6, 0);
            _btnRebuild.Click += delegate { StartFullScanAsync(); };

            actionBar.Controls.Add(_lblIndexStats, 0, 0);
            actionBar.Controls.Add(_lblSettingsTime, 1, 0);
            actionBar.Controls.Add(_btnRebuild, 2, 0);
            settingsLayout.Controls.Add(actionBar, 0, 3);

            _pageSettings.Controls.Add(settingsLayout);

            pageHost.Controls.Add(_pageSearch);
            pageHost.Controls.Add(_pageSettings);

            Controls.Add(pageHost);
            Controls.Add(_tabBar);

            // 每 5 秒輪詢免權限 USN
            _usnTimer = new System.Windows.Forms.Timer { Interval = 5000 };
            _usnTimer.Tick += delegate { TriggerUsnPollAsync(); };

            RefreshPathListBoxes();
            RefreshContextMenuCheckboxFromRegistry();

            ActiveControl = _txtSearch;
            Load += OnFormLoad;
            Shown += OnFormShown;
            Activated += OnFormActivated;
            FormClosing += OnFormClosing;
            KeyDown += OnFormKeyDown;
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            NativeUi.ApplyDarkTitleBar(Handle);
        }

        private Button MakeDarkButton(string text, int width, int height)
        {
            Button btn = new Button
            {
                Text = text,
                Width = width,
                Height = height,
                FlatStyle = FlatStyle.Flat,
                BackColor = CBtn,
                ForeColor = CText,
                Font = Font,
                Cursor = Cursors.Hand
            };
            btn.FlatAppearance.BorderColor = CBorder;
            btn.FlatAppearance.BorderSize = 1;
            btn.FlatAppearance.MouseOverBackColor = CBtnHover;
            btn.FlatAppearance.MouseDownBackColor = CSelect;
            return btn;
        }

        private Panel CreateFixedTabButton(string text, int left, int width, int height, bool active, out Label lblOut, out Panel lineOut)
        {
            Panel box = new Panel
            {
                Size = new Size(width, height),
                Location = new Point(left, 0),
                BackColor = active ? CForm : CPanel,
                Cursor = Cursors.Hand
            };
            Panel line = new Panel
            {
                Dock = DockStyle.Bottom,
                Height = 3,
                BackColor = CAccent,
                Visible = active
            };
            Label lbl = new Label
            {
                Dock = DockStyle.Fill,
                Text = text,
                TextAlign = ContentAlignment.MiddleCenter,
                Cursor = Cursors.Hand,
                Font = Font,
                BackColor = active ? CForm : CPanel,
                ForeColor = active ? CText : CDim
            };

            EventHandler onClick = delegate { SelectTab(box == _tabBtnSearch); };
            box.Click += onClick;
            lbl.Click += onClick;

            EventHandler onEnter = delegate
            {
                bool isThisActive = (box == _tabBtnSearch) ? _isSearchTabActive : !_isSearchTabActive;
                if (!isThisActive) { box.BackColor = CInput; lbl.BackColor = CInput; }
            };
            EventHandler onLeave = delegate
            {
                bool isThisActive = (box == _tabBtnSearch) ? _isSearchTabActive : !_isSearchTabActive;
                if (!isThisActive) { box.BackColor = CPanel; lbl.BackColor = CPanel; }
            };
            box.MouseEnter += onEnter;
            lbl.MouseEnter += onEnter;
            box.MouseLeave += onLeave;
            lbl.MouseLeave += onLeave;

            box.Controls.Add(lbl);
            box.Controls.Add(line);
            lblOut = lbl;
            lineOut = line;
            return box;
        }

        private void SelectTab(bool showSearch)
        {
            _isSearchTabActive = showSearch;
            _pageSearch.Visible = showSearch;
            _pageSettings.Visible = !showSearch;

            _tabBtnSearch.BackColor = showSearch ? CForm : CPanel;
            _tabLblSearch.BackColor = showSearch ? CForm : CPanel;
            _tabLblSearch.ForeColor = showSearch ? CText : CDim;
            _tabLineSearch.Visible = showSearch;

            _tabBtnSettings.BackColor = !showSearch ? CForm : CPanel;
            _tabLblSettings.BackColor = !showSearch ? CForm : CPanel;
            _tabLblSettings.ForeColor = !showSearch ? CText : CDim;
            _tabLineSettings.Visible = !showSearch;

            if (showSearch)
                _txtSearch.Focus();
            else
                RefreshContextMenuCheckboxFromRegistry();
        }

        private Panel BuildPathListSection(string title, out ListBox listBox, EventHandler onAdd, EventHandler onRemove)
        {
            Panel section = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = CForm,
                Padding = new Padding(0, 0, 0, 10)
            };

            Label lblTitle = new Label
            {
                Dock = DockStyle.Top,
                Height = 28,
                Text = title,
                ForeColor = CText,
                BackColor = CForm,
                TextAlign = ContentAlignment.MiddleLeft
            };

            TableLayoutPanel tbl = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                BackColor = CForm,
                ColumnCount = 2,
                RowCount = 1
            };
            tbl.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100f));
            tbl.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 148f));

            Panel lbBorder = new Panel
            {
                Dock = DockStyle.Fill,
                BackColor = CBorder,
                Padding = new Padding(1)
            };
            ListBox lb = new ListBox
            {
                Dock = DockStyle.Fill,
                IntegralHeight = false,
                HorizontalScrollbar = true,
                BorderStyle = BorderStyle.None,
                BackColor = CSurface,
                ForeColor = CText,
                Font = Font
            };
            lb.HandleCreated += delegate { NativeUi.ApplyDarkTheme(lb.Handle, "DarkMode_Explorer"); };
            lbBorder.Controls.Add(lb);
            listBox = lb;

            FlowLayoutPanel btnCol = new FlowLayoutPanel
            {
                Dock = DockStyle.Fill,
                BackColor = CForm,
                FlowDirection = FlowDirection.TopDown,
                WrapContents = false,
                Padding = new Padding(10, 0, 0, 0)
            };
            Button btnAdd = MakeDarkButton("加入資料夾", 132, 36);
            btnAdd.Margin = new Padding(0, 0, 0, 8);
            Button btnDel = MakeDarkButton("移除選取", 132, 36);
            btnDel.Margin = new Padding(0);
            btnAdd.Click += onAdd;
            btnDel.Click += onRemove;

            btnCol.Controls.Add(btnAdd);
            btnCol.Controls.Add(btnDel);

            tbl.Controls.Add(lbBorder, 0, 0);
            tbl.Controls.Add(btnCol, 1, 0);

            section.Controls.Add(tbl);
            section.Controls.Add(lblTitle);
            return section;
        }

        private ContextMenuStrip BuildResultContextMenu()
        {
            ContextMenuStrip cms = new ContextMenuStrip();
            cms.Font = Font;
            cms.BackColor = CPanel;
            cms.ForeColor = CText;
            cms.ShowImageMargin = false;
            cms.Renderer = new DarkMenuRenderer();

            AddMenuItem(cms, "開啟", delegate { OpenSelectedItem(); });
            AddMenuItem(cms, "在檔案總管中顯示", delegate { RevealSelectedItem(); });
            cms.Items.Add(new ToolStripSeparator());
            AddMenuItem(cms, "複製完整路徑", delegate { CopySelectedText(true); });
            AddMenuItem(cms, "複製檔名", delegate { CopySelectedText(false); });
            return cms;
        }

        private void AddMenuItem(ContextMenuStrip cms, string text, EventHandler onClick)
        {
            ToolStripMenuItem item = new ToolStripMenuItem(text, null, onClick);
            item.Font = Font;
            item.ForeColor = CText;
            cms.Items.Add(item);
        }

        // ------------------------------------------------------------------
        //  自動欄寬、深色表頭與列繪製、點擊標頭排序
        // ------------------------------------------------------------------
        private void FitPathColumnWidthInitial()
        {
            if (_fittingColumns || _listView == null || !_listView.IsHandleCreated || _listView.Columns.Count < 4)
                return;
            _fittingColumns = true;
            try
            {
                int avail = _listView.ClientSize.Width;
                if (avail <= 0) return;
                int otherWidth = _listView.Columns[0].Width + _listView.Columns[2].Width + _listView.Columns[3].Width;
                int pathWidth = Math.Max(_minColWidths[1], avail - otherWidth - 2);
                _listView.Columns[1].Width = pathWidth;
                _lastListClientWidth = avail;
            }
            finally
            {
                _fittingColumns = false;
            }
        }

        private void OnColumnWidthChanging(object sender, ColumnWidthChangingEventArgs e)
        {
            if (e.ColumnIndex < 0 || e.ColumnIndex >= _minColWidths.Length) return;
            int minW = _minColWidths[e.ColumnIndex];
            if (e.NewWidth < minW)
            {
                e.NewWidth = minW;
                e.Cancel = true;
            }
        }

        private void OnListViewSizeChanged(object sender, EventArgs e)
        {
            if (_fittingColumns || _listView == null || !_listView.IsHandleCreated || _listView.Columns.Count < 4)
                return;
            int avail = _listView.ClientSize.Width;
            if (avail <= 0) return;
            if (_lastListClientWidth <= 0)
            {
                FitPathColumnWidthInitial();
                return;
            }
            int delta = avail - _lastListClientWidth;
            _lastListClientWidth = avail;
            if (delta == 0) return;

            _fittingColumns = true;
            try
            {
                int nextPath = Math.Max(_minColWidths[1], _listView.Columns[1].Width + delta);
                _listView.Columns[1].Width = nextPath;
            }
            finally
            {
                _fittingColumns = false;
            }
        }

        private void OnColumnClick(object sender, ColumnClickEventArgs e)
        {
            if (e.Column < 0 || e.Column > 3) return;
            SortColumn clicked = (SortColumn)e.Column;
            if (_settings.SortCol == clicked)
            {
                _settings.SortDesc = !_settings.SortDesc;
            }
            else
            {
                _settings.SortCol = clicked;
                _settings.SortDesc = (clicked == SortColumn.Date || clicked == SortColumn.Size);
            }
            _lblStatusLeft.Text = string.Format("{0:N0} 項　排序中...", _matchedIndices != null ? _matchedIndices.Length : 0);
            TriggerSearchAsync();
        }

        private void OnDrawColumnHeader(object sender, DrawListViewColumnHeaderEventArgs e)
        {
            using (SolidBrush bg = new SolidBrush(CPanel))
                e.Graphics.FillRectangle(bg, e.Bounds);

            using (Pen borderPen = new Pen(CBorder))
            {
                e.Graphics.DrawLine(borderPen, e.Bounds.Left, e.Bounds.Bottom - 1, e.Bounds.Right, e.Bounds.Bottom - 1);
                e.Graphics.DrawLine(borderPen, e.Bounds.Right - 1, e.Bounds.Top + 4, e.Bounds.Right - 1, e.Bounds.Bottom - 5);
            }

            string title = BaseColumnTitles[e.ColumnIndex];
            bool isSortCol = ((int)_displayedSortCol == e.ColumnIndex);
            if (isSortCol)
                title = title + (_displayedSortDesc ? " ▼" : " ▲");

            TextFormatFlags flags = TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix;
            flags |= (e.ColumnIndex == 2) ? TextFormatFlags.Right : TextFormatFlags.Left;

            Rectangle textRect = new Rectangle(e.Bounds.X + 8, e.Bounds.Y, Math.Max(0, e.Bounds.Width - 16), e.Bounds.Height);
            TextRenderer.DrawText(e.Graphics, title, Font, textRect, isSortCol ? CAccent : CText, flags);
        }

        private void OnDrawItem(object sender, DrawListViewItemEventArgs e)
        {
            // 留空，統一交由 OnDrawSubItem 逐格繪製，避免滑鼠經過覆蓋子欄位。
        }

        private void OnDrawSubItem(object sender, DrawListViewSubItemEventArgs e)
        {
            Color rowBg = CSurface;
            if (e.Item.Selected)
                rowBg = _listView.Focused ? CSelect : CSelectUnfocused;

            using (SolidBrush br = new SolidBrush(rowBg))
                e.Graphics.FillRectangle(br, e.Bounds);

            Color fg = CText;
            if (e.ColumnIndex == 0 && e.Item.ForeColor == CDir)
                fg = CDir;
            else if (e.ColumnIndex == 3)
                fg = e.Item.Selected ? CText : CDim;

            TextFormatFlags flags = TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix;
            flags |= (e.ColumnIndex == 2) ? TextFormatFlags.Right : TextFormatFlags.Left;

            Rectangle textRect = new Rectangle(e.Bounds.X + 8, e.Bounds.Y, Math.Max(0, e.Bounds.Width - 16), e.Bounds.Height);
            TextRenderer.DrawText(e.Graphics, e.SubItem.Text, Font, textRect, fg, flags);
        }

        // ------------------------------------------------------------------
        //  視窗啟動與關閉生命週期
        // ------------------------------------------------------------------
        private void OnFormShown(object sender, EventArgs e)
        {
            Activate();
            _txtSearch.Focus();
            _txtSearch.SelectionStart = _txtSearch.TextLength;
            _txtSearch.SelectionLength = 0;
        }

        private void OnFormActivated(object sender, EventArgs e)
        {
            bool curHidden = NativeUi.IsExplorerShowingHidden();
            if (curHidden != _showHidden)
            {
                _showHidden = curHidden;
                TriggerSearchAsync();
            }
        }

        private void OnFormLoad(object sender, EventArgs e)
        {
            FitPathColumnWidthInitial();

            if (_settings.GetEffectiveIncludePaths().Count == 0)
            {
                _engineStatusNote = "尚未設定路徑，請到「設定」加入資料夾";
                UpdateStatusLabel();
                return;
            }

            _engineStatusNote = "載入中...";
            UpdateStatusLabel();

            string initialQuery = _txtSearch.Text;
            string quickScope = _initialScope;
            int fullReady = 0;

            // 階段一（路徑快速預覽）與階段二（全量快取＋USN）平行起跑，先完成者先呈現
            if (quickScope.Length >= 3 && IsPathWithinIndexScope(quickScope))
            {
                ThreadPool.QueueUserWorkItem(delegate
                {
                    SearchSnapshot previewSnap = NtfsEngine.QuickScanFolderPreview(
                        quickScope,
                        _settings.GetNormalizedExcludePaths(),
                        delegate { return _closing || Thread.VolatileRead(ref fullReady) != 0; });

                    if (previewSnap == null || _closing || Thread.VolatileRead(ref fullReady) != 0)
                        return;

                    int[] previewRes = SearchEngine.Query(
                        previewSnap,
                        initialQuery,
                        _settings.SortCol,
                        _settings.SortDesc,
                        _settings.ShowFolders,
                        _showHidden);

                    if (_closing || Thread.VolatileRead(ref fullReady) != 0)
                        return;

                    BeginInvoke(new Action(delegate
                    {
                        if (_closing || Thread.VolatileRead(ref fullReady) != 0) return;
                        _activeSnapshot = previewSnap;
                        _isPreviewSnapshot = true;
                        if (string.Equals(_txtSearch.Text, initialQuery, StringComparison.Ordinal))
                        {
                            _matchedIndices = previewRes;
                            _displayedSortCol = _settings.SortCol;
                            _displayedSortDesc = _settings.SortDesc;
                            _listView.VirtualListSize = previewRes.Length;
                            NativeUi.InvalidateListViewHeader(_listView.Handle);
                            _listView.Invalidate();
                            UpdateStatusLabel();
                        }
                    }));
                });
            }

            ThreadPool.QueueUserWorkItem(delegate
            {
                // 階段二：背景載入完整快取與 USN 追補，完成後立即標記 fullReady 並無縫接手
                string fp = _settings.ComputeFingerprint();
                bool loaded = _store.TryLoadCache(_cachePath, fp, false);
                if (loaded)
                {
                    UsnSyncOutcome syncRes = NtfsEngine.SyncAllVolumes(_settings, _store);
                    if (syncRes == UsnSyncOutcome.NeedsFullRescan)
                    {
                        Interlocked.Exchange(ref fullReady, 1);
                        RunFullScanCore();
                    }
                    else
                    {
                        if (syncRes != UsnSyncOutcome.Updated)
                            _store.EnsureSnapshot();

                        RefreshUsnStatusNote();
                        if (!_closing)
                        {
                            SearchSnapshot readySnap = _store.GetSnapshot();
                            int[] firstResults = SearchEngine.Query(
                                readySnap,
                                initialQuery,
                                _settings.SortCol,
                                _settings.SortDesc,
                                _settings.ShowFolders,
                                _showHidden);

                            Interlocked.Exchange(ref fullReady, 1);

                            if (!_closing)
                            {
                                BeginInvoke(new Action(delegate
                                {
                                    if (_closing) return;
                                    _activeSnapshot = readySnap;
                                    _isPreviewSnapshot = false;
                                    if (string.Equals(_txtSearch.Text, initialQuery, StringComparison.Ordinal))
                                    {
                                        _matchedIndices = firstResults;
                                        _displayedSortCol = _settings.SortCol;
                                        _displayedSortDesc = _settings.SortDesc;
                                        _listView.VirtualListSize = firstResults.Length;
                                        NativeUi.InvalidateListViewHeader(_listView.Handle);
                                        _listView.Invalidate();
                                        UpdateStatusLabel();
                                    }
                                    else
                                    {
                                        TriggerSearchAsync();
                                    }
                                    _usnTimer.Start();
                                }));

                                PrewarmSnapshotAsync(readySnap, 400);
                            }
                        }
                    }
                }
                else
                {
                    Interlocked.Exchange(ref fullReady, 1);
                    RunFullScanCore();
                }
            });
        }

        private void PrewarmSnapshotAsync(SearchSnapshot snap, int delayMs)
        {
            if (snap == null || _closing) return;
            ThreadPool.QueueUserWorkItem(delegate
            {
                if (delayMs > 0) Thread.Sleep(delayMs);
                if (_closing) return;
                snap.GetOrderByDateDesc();
                if (_closing) return;
                snap.GetOrderBySizeDesc();
                if (_closing) return;
                snap.GetOrderByNameAsc();
                if (_closing) return;
                snap.GetOrderByPathAsc();
            });
        }

        private void OnFormClosing(object sender, FormClosingEventArgs e)
        {
            _closing = true;
            _cancelScan = true;
            _rescanPending = false;
            _usnTimer.Stop();
            if (_rowHeightShim != null)
            {
                try { _rowHeightShim.Dispose(); } catch { }
            }
        }

        // ------------------------------------------------------------------
        //  全量掃描與定時 USN 輪詢
        // ------------------------------------------------------------------
        private void StartFullScanAsync()
        {
            if (_closing) return;
            // 若當前正在掃描中，先標記重掃並取消舊掃描，確保連續增減路徑不會遺漏最後一次設定
            if (Thread.VolatileRead(ref _scanRunning) != 0)
            {
                _rescanPending = true;
                _cancelScan = true;
                return;
            }
            ThreadPool.QueueUserWorkItem(delegate { RunFullScanCore(); });
        }

        private void RunFullScanCore()
        {
            if (Interlocked.CompareExchange(ref _scanRunning, 1, 0) != 0)
            {
                _rescanPending = true;
                _cancelScan = true;
                return;
            }

            _cancelScan = false;
            _rescanPending = false;
            try
            {
                if (!_closing)
                {
                    BeginInvoke(new Action(delegate
                    {
                        _usnTimer.Stop();
                        _btnRebuild.Enabled = false;
                        _engineStatusNote = "掃描中...";
                        UpdateStatusLabel();
                    }));
                }

                NtfsEngine.FullScan(
                    _settings,
                    _store,
                    delegate { return _cancelScan || _closing; },
                    delegate(int count)
                    {
                        if (_closing) return;
                        try
                        {
                            BeginInvoke(new Action(delegate
                            {
                                _engineStatusNote = string.Format("掃描中... {0:N0} 項", count);
                                UpdateStatusLabel();
                            }));
                        }
                        catch { }
                    });

                if (_closing || _cancelScan) return;

                NtfsEngine.SyncAllVolumes(_settings, _store);
                RefreshUsnStatusNote();

                if (!_closing)
                {
                    SearchSnapshot readySnap = _store.GetSnapshot();
                    BeginInvoke(new Action(delegate
                    {
                        _activeSnapshot = readySnap;
                        _isPreviewSnapshot = false;
                        _btnRebuild.Enabled = true;
                        TriggerSearchAsync();
                        if (_settings.GetEffectiveIncludePaths().Count > 0)
                            _usnTimer.Start();
                    }));

                    ThreadPool.QueueUserWorkItem(delegate
                    {
                        if (!_closing)
                        {
                            _store.SaveCacheIfDirty(_cachePath);
                            _usnDirtyUpdatesSinceSave = 0;
                            _lastCacheSaveUtc = DateTime.UtcNow;
                        }
                    });
                    PrewarmSnapshotAsync(readySnap, 400);
                }
            }
            finally
            {
                Interlocked.Exchange(ref _scanRunning, 0);
                if (!_closing && _rescanPending)
                {
                    _rescanPending = false;
                    StartFullScanAsync();
                }
                else if (!_closing)
                {
                    try { BeginInvoke(new Action(delegate { _btnRebuild.Enabled = true; })); }
                    catch { }
                }
            }
        }

        private void TriggerUsnPollAsync()
        {
            if (_closing || Thread.VolatileRead(ref _scanRunning) != 0 || Thread.VolatileRead(ref _searchRunning) != 0)
                return;
            if (Interlocked.CompareExchange(ref _usnRunning, 1, 0) != 0) return;

            ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    UsnSyncOutcome res = NtfsEngine.SyncAllVolumes(_settings, _store);
                    if (_closing) return;

                    if (res == UsnSyncOutcome.NeedsFullRescan)
                    {
                        StartFullScanAsync();
                    }
                    else if (res == UsnSyncOutcome.Updated)
                    {
                        RefreshUsnStatusNote();
                        BeginInvoke(new Action(delegate
                        {
                            _activeSnapshot = _store.GetSnapshot();
                            TriggerSearchAsync();
                        }));

                        int dirtyBatches = Interlocked.Increment(ref _usnDirtyUpdatesSinceSave);
                        if (dirtyBatches >= 30 && (DateTime.UtcNow - _lastCacheSaveUtc).TotalMinutes >= 5.0)
                        {
                            _usnDirtyUpdatesSinceSave = 0;
                            _lastCacheSaveUtc = DateTime.UtcNow;
                            ThreadPool.QueueUserWorkItem(delegate
                            {
                                if (!_closing) _store.SaveCacheIfDirty(_cachePath);
                            });
                        }
                    }
                }
                finally
                {
                    Interlocked.Exchange(ref _usnRunning, 0);
                }
            });
        }

        private void RefreshUsnStatusNote()
        {
            if (_settings.GetEffectiveIncludePaths().Count == 0)
            {
                _engineStatusNote = "尚未設定路徑，請到「設定」加入資料夾";
                return;
            }

            Dictionary<char, VolumeUsnState> vols = _store.CloneVolumeStates();
            List<string> notes = new List<string>();
            foreach (KeyValuePair<char, VolumeUsnState> kv in vols)
            {
                if (!kv.Value.UsnAvailable && !string.IsNullOrEmpty(kv.Value.Note))
                    notes.Add(kv.Value.Note);
            }

            _engineStatusNote = notes.Count > 0 ? string.Join("；", notes.ToArray()) : "";
        }

        // ------------------------------------------------------------------
        //  背景非同步搜尋與虛擬清單渲染
        // ------------------------------------------------------------------
        private void TriggerSearchAsync()
        {
            if (_closing) return;
            int myGen = Interlocked.Increment(ref _searchGen);
            SearchSnapshot snap = _store.GetSnapshot();
            string query = _txtSearch.Text;
            SortColumn sortCol = _settings.SortCol;
            bool sortDesc = _settings.SortDesc;
            bool includeFolders = _settings.ShowFolders;
            bool includeHidden = _showHidden;

            ThreadPool.QueueUserWorkItem(delegate
            {
                Interlocked.Increment(ref _searchRunning);
                try
                {
                    int[] results = SearchEngine.Query(snap, query, sortCol, sortDesc, includeFolders, includeHidden);
                    if (_closing || Thread.VolatileRead(ref _searchGen) != myGen) return;

                    BeginInvoke(new Action(delegate
                    {
                        if (_closing || Thread.VolatileRead(ref _searchGen) != myGen) return;
                        _activeSnapshot = snap;
                        _matchedIndices = results;
                        bool sortChanged = (_displayedSortCol != sortCol || _displayedSortDesc != sortDesc);
                        _displayedSortCol = sortCol;
                        _displayedSortDesc = sortDesc;
                        _listView.VirtualListSize = results.Length;
                        if (sortChanged)
                            NativeUi.InvalidateListViewHeader(_listView.Handle);
                        _listView.Invalidate();
                        UpdateStatusLabel();
                    }));
                }
                catch { }
                finally
                {
                    Interlocked.Decrement(ref _searchRunning);
                }
            });
        }

        private void OnRetrieveVirtualItem(object sender, RetrieveVirtualItemEventArgs e)
        {
            SearchSnapshot snap = _activeSnapshot;
            int[] matched = _matchedIndices;
            if (snap == null || snap.Items == null || matched == null || e.ItemIndex < 0 || e.ItemIndex >= matched.Length)
            {
                e.Item = new ListViewItem(new string[] { "", "", "", "" });
                return;
            }

            int idx = matched[e.ItemIndex];
            if (idx < 0 || idx >= snap.Items.Length)
            {
                e.Item = new ListViewItem(new string[] { "", "", "", "" });
                return;
            }

            SearchItem it = snap.Items[idx];
            string displayName = it.Name;
            string parentPath = snap.GetItemParentPath(it);
            string sizeText = it.IsDirectory ? "" : FormatSize(it.Size);
            string dateText = it.LastWriteTicks > 0 ? new DateTime(it.LastWriteTicks).ToString("MM-dd HH:mm") : "";

            ListViewItem lvi = new ListViewItem(displayName);
            lvi.SubItems.Add(parentPath);
            lvi.SubItems.Add(sizeText);
            lvi.SubItems.Add(dateText);
            if (it.IsDirectory) lvi.ForeColor = CDir;
            e.Item = lvi;
        }

        private static string FormatSize(long bytes)
        {
            if (bytes < 0) return "";
            if (bytes < 1024) return bytes.ToString() + " B";
            double kb = bytes / 1024.0;
            if (kb < 1024.0) return kb.ToString("0.0") + " KB";
            double mb = kb / 1024.0;
            if (mb < 1024.0) return mb.ToString("0.0") + " MB";
            double gb = mb / 1024.0;
            return gb.ToString("0.00") + " GB";
        }

        private bool IsPathWithinIndexScope(string path)
        {
            List<string> includes = _settings.GetEffectiveIncludePaths();
            bool covered = false;
            for (int i = 0; i < includes.Count; i++)
            {
                if (AppSettings.IsSameOrChildPath(path, includes[i]))
                {
                    covered = true;
                    break;
                }
            }
            if (!covered) return false;

            List<string> excludes = _settings.GetNormalizedExcludePaths();
            for (int i = 0; i < excludes.Count; i++)
            {
                if (AppSettings.IsSameOrChildPath(path, excludes[i]))
                    return false;
            }
            return true;
        }

        private void UpdateStatusLabel()
        {
            SearchSnapshot snap = _activeSnapshot;
            int totalAll = (snap != null && snap.Items != null) ? snap.Items.Length : 0;
            int folderCount = snap != null ? snap.FolderCount : 0;
            int fileCount = snap != null ? snap.FileCount : 0;
            string timeText = (!_isPreviewSnapshot && snap != null && snap.LastIndexTimeTicks > 0)
                ? new DateTime(snap.LastIndexTimeTicks).ToString("MM-dd HH:mm")
                : "";

            string timePart = timeText.Length > 0 ? ("更新於 " + timeText) : "";

            if (_isPreviewSnapshot)
            {
                _lblIndexStats.Text = "索引載入中...";
            }
            else
            {
                _lblIndexStats.Text = totalAll > 0
                    ? string.Format("已索引 {0:N0} 項（檔案 {1:N0}、資料夾 {2:N0}）", totalAll, fileCount, folderCount)
                    : "已索引 0 項";
            }
            _lblSettingsTime.Text = timePart;
            _lblStatusRight.Text = timePart;

            int shown = _matchedIndices != null ? _matchedIndices.Length : 0;

            if (_settings.GetEffectiveIncludePaths().Count == 0)
            {
                _lblStatusLeft.Text = _engineStatusNote;
                return;
            }

            if (totalAll == 0 && !string.IsNullOrEmpty(_engineStatusNote))
            {
                _lblStatusLeft.Text = _engineStatusNote;
                return;
            }

            string leftText = string.Format("{0:N0} 項", shown);
            if (!string.IsNullOrEmpty(_engineStatusNote))
                leftText = leftText + "　" + _engineStatusNote;
            _lblStatusLeft.Text = leftText;
        }

        // ------------------------------------------------------------------
        //  設定分頁：路徑管理與防呆右鍵選單核取方塊
        // ------------------------------------------------------------------
        private void RefreshPathListBoxes()
        {
            _lstInclude.BeginUpdate();
            _lstInclude.Items.Clear();
            for (int i = 0; i < _settings.IncludePaths.Count; i++)
                _lstInclude.Items.Add(_settings.IncludePaths[i]);
            _lstInclude.EndUpdate();

            _lstExclude.BeginUpdate();
            _lstExclude.Items.Clear();
            for (int i = 0; i < _settings.ExcludePaths.Count; i++)
                _lstExclude.Items.Add(_settings.ExcludePaths[i]);
            _lstExclude.EndUpdate();
        }

        private void OnAddIncludePath(object sender, EventArgs e)
        {
            AddPathToList(_settings.IncludePaths, "選擇要加入索引的資料夾", true);
        }

        private void OnRemoveIncludePath(object sender, EventArgs e)
        {
            RemoveSelectedPath(_lstInclude, _settings.IncludePaths, true);
        }

        private void OnAddExcludePath(object sender, EventArgs e)
        {
            AddPathToList(_settings.ExcludePaths, "選擇要排除的資料夾", false);
        }

        private void OnRemoveExcludePath(object sender, EventArgs e)
        {
            RemoveSelectedPath(_lstExclude, _settings.ExcludePaths, false);
        }

        private void AddPathToList(List<string> list, string dialogTitle, bool alwaysScan)
        {
            string picked = NativeFolder.Pick(Handle, dialogTitle);
            if (!AppSettings.AddPathWithHierarchyCleanup(list, picked))
                return;

            _settings.Save(_settingsPath);
            RefreshPathListBoxes();
            if (alwaysScan || _settings.GetEffectiveIncludePaths().Count > 0)
                StartFullScanAsync();
        }

        private void RemoveSelectedPath(ListBox listBox, List<string> list, bool alwaysScan)
        {
            int idx = listBox.SelectedIndex;
            if (idx < 0 || idx >= list.Count) return;

            list.RemoveAt(idx);
            _settings.Save(_settingsPath);
            RefreshPathListBoxes();
            if (alwaysScan || _settings.GetEffectiveIncludePaths().Count > 0)
                StartFullScanAsync();
        }

        private void RefreshContextMenuCheckboxFromRegistry()
        {
            ExplorerContextMenu.Status st = ExplorerContextMenu.QueryStatus(_exePath);
            _syncingUi = true;
            try
            {
                _chkContextMenu.Checked = (st == ExplorerContextMenu.Status.Enabled);
                _lblContextStatus.Text = (st == ExplorerContextMenu.Status.PartialOrMoved)
                    ? "偵測到舊路徑或殘缺項目，勾選即可修復"
                    : "";
            }
            finally
            {
                _syncingUi = false;
            }
        }

        private void OnContextMenuToggleChanged(object sender, EventArgs e)
        {
            if (_syncingUi) return;
            try
            {
                if (_chkContextMenu.Checked)
                    ExplorerContextMenu.Register(_exePath);
                else
                    ExplorerContextMenu.Unregister();
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "更新右鍵選單失敗：" + ex.Message, AppTitle, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            RefreshContextMenuCheckboxFromRegistry();
        }

        // ------------------------------------------------------------------
        //  清單操作與鍵盤快捷鍵
        // ------------------------------------------------------------------
        private bool TryGetSelectedItem(out SearchItem item, out string fullPath)
        {
            item = default(SearchItem);
            fullPath = "";
            if (_listView.SelectedIndices.Count == 0) return false;
            int sel = _listView.SelectedIndices[0];
            if (_matchedIndices == null || sel < 0 || sel >= _matchedIndices.Length) return false;
            if (_activeSnapshot == null || _activeSnapshot.Items == null) return false;
            int idx = _matchedIndices[sel];
            if (idx < 0 || idx >= _activeSnapshot.Items.Length) return false;
            item = _activeSnapshot.Items[idx];
            fullPath = _activeSnapshot.GetItemFullPath(item);
            return !string.IsNullOrEmpty(fullPath);
        }

        private void OpenSelectedItem()
        {
            SearchItem it;
            string full;
            if (TryGetSelectedItem(out it, out full))
                ShellOpen.OpenItem(full);
        }

        private void RevealSelectedItem()
        {
            SearchItem it;
            string full;
            if (TryGetSelectedItem(out it, out full))
                ShellOpen.RevealInExplorer(full);
        }

        private void CopySelectedText(bool fullPath)
        {
            SearchItem it;
            string full;
            if (TryGetSelectedItem(out it, out full))
            {
                try { Clipboard.SetText(fullPath ? full : it.Name); }
                catch { }
            }
        }

        private void OnSearchBoxKeyDown(object sender, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Down && _listView.VirtualListSize > 0)
            {
                _listView.Focus();
                _listView.SelectedIndices.Clear();
                _listView.SelectedIndices.Add(0);
                _listView.EnsureVisible(0);
                e.Handled = true;
            }
            else if (e.KeyCode == Keys.Escape && _txtSearch.TextLength > 0)
            {
                _txtSearch.Clear();
                e.Handled = true;
                e.SuppressKeyPress = true;
            }
        }

        private void OnListViewKeyDown(object sender, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Enter)
            {
                OpenSelectedItem();
                e.Handled = true;
            }
            else if (e.KeyCode == Keys.C && e.Control)
            {
                CopySelectedText(true);
                e.Handled = true;
            }
        }

        private void OnFormKeyDown(object sender, KeyEventArgs e)
        {
            if (e.Control && (e.KeyCode == Keys.F || e.KeyCode == Keys.L))
            {
                SelectTab(true);
                _txtSearch.Focus();
                _txtSearch.SelectAll();
                e.Handled = true;
            }
        }
    }
}
