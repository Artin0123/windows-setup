// ==========================================================================
//  UsnFind — 索引資料模型、二進位快取、設定檔與四欄排序搜尋引擎
//  Windows 內建 csc.exe 為 C# 5 編譯器，不使用 $"..."、?.、nameof 等語法。
// ==========================================================================
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading.Tasks;

namespace UsnFind
{
    internal enum SortColumn
    {
        Name = 0,
        Path = 1,
        Size = 2,
        Date = 3
    }

    internal struct VolumeFileKey : IEquatable<VolumeFileKey>
    {
        public readonly char Drive;
        public readonly ulong FileId;

        public VolumeFileKey(char drive, ulong fileId)
        {
            Drive = char.ToUpperInvariant(drive);
            FileId = fileId;
        }

        public bool Equals(VolumeFileKey other)
        {
            return Drive == other.Drive && FileId == other.FileId;
        }

        public override bool Equals(object obj)
        {
            return obj is VolumeFileKey && Equals((VolumeFileKey)obj);
        }

        public override int GetHashCode()
        {
            unchecked
            {
                return ((int)Drive * 397) ^ FileId.GetHashCode();
            }
        }
    }

    internal sealed class FolderNode
    {
        public VolumeFileKey Key;
        public ulong ParentFileId;
        public string Name;
        public bool IsIncludeRoot;
        public bool IsHidden;
        public long LastWriteTicks;

        // 快取完整路徑：在 IndexStore 中配合 CachedPathGen 失效；在不可變的 SearchSnapshot 中單次原子寫入即可
        public string CachedPath;
        public int CachedPathGen;

        public static string ResolvePath(Dictionary<VolumeFileKey, FolderNode> folders, FolderNode node, int gen, bool checkGen, int depth)
        {
            if (node == null || depth > 128) return "";
            string cached = node.CachedPath;
            if (cached != null && (!checkGen || node.CachedPathGen == gen))
                return cached;

            string full;
            if (node.IsIncludeRoot || node.ParentFileId == 0)
            {
                full = node.Name;
            }
            else
            {
                FolderNode parent;
                if (folders != null && folders.TryGetValue(new VolumeFileKey(node.Key.Drive, node.ParentFileId), out parent))
                {
                    string pp = ResolvePath(folders, parent, gen, checkGen, depth + 1);
                    if (pp.EndsWith("\\")) full = pp + node.Name;
                    else if (pp.Length > 0) full = pp + "\\" + node.Name;
                    else full = node.Name;
                }
                else
                {
                    full = node.Name;
                }
            }
            if (checkGen) node.CachedPathGen = gen;
            node.CachedPath = full;
            return full;
        }
    }

    internal struct FileRecord
    {
        public ulong FileId;
        public string Name;
        public long Size;
        public long LastWriteTicks;
        public bool IsHidden;
    }

    internal struct SearchItem
    {
        public char Drive;
        public ulong ParentFileId;
        public ulong FileId;
        public string Name;
        public long Size; // 資料夾為 -1
        public long LastWriteTicks;
        public bool IsDirectory;
        public bool IsHidden;
    }

    internal sealed class VolumeUsnState
    {
        public char Drive;
        public ulong UsnJournalId;
        public long NextUsn;
        public bool UsnAvailable;
        public string Note;
    }

    internal sealed class AppSettings
    {
        public List<string> IncludePaths = new List<string>();
        public List<string> ExcludePaths = new List<string>();
        public SortColumn SortCol = SortColumn.Name;
        public bool SortDesc = false;
        public bool ShowFolders = false;

        public static string NormalizePath(string raw)
        {
            if (string.IsNullOrWhiteSpace(raw)) return "";
            string p = raw.Trim().Trim('"');
            if (p.Length == 0) return "";
            // 命令列傳入 "C:\" 時，尾端 \" 會被 Windows 轉義成引號，Trim 後剩下 "C:"；
            // 必須在 Path.GetFullPath 之前補回反斜線，否則會被解析成當前工作目錄（如 System32）。
            if (p.Length == 2 && p[1] == ':') p = p + "\\";
            try
            {
                p = Path.GetFullPath(p);
            }
            catch
            {
                return "";
            }
            if (p.Length > 3) p = p.TrimEnd('\\');
            return p;
        }

        public List<string> GetEffectiveIncludePaths()
        {
            List<string> cleaned = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < IncludePaths.Count; i++)
            {
                string n = NormalizePath(IncludePaths[i]);
                if (n.Length >= 3 && seen.Add(n)) cleaned.Add(n);
            }
            // 按長度排序，若 B 已在 A 底下則不重複掃描 B
            cleaned.Sort(delegate(string a, string b) { return a.Length.CompareTo(b.Length); });
            List<string> result = new List<string>();
            for (int i = 0; i < cleaned.Count; i++)
            {
                string cand = cleaned[i];
                bool covered = false;
                for (int j = 0; j < result.Count; j++)
                {
                    if (IsSameOrChildPath(cand, result[j]))
                    {
                        covered = true;
                        break;
                    }
                }
                if (!covered) result.Add(cand);
            }
            return result;
        }

        public List<string> GetNormalizedExcludePaths()
        {
            List<string> res = new List<string>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            for (int i = 0; i < ExcludePaths.Count; i++)
            {
                string n = NormalizePath(ExcludePaths[i]);
                if (n.Length >= 3 && seen.Add(n)) res.Add(n);
            }
            return res;
        }

        public static bool IsSameOrChildPath(string path, string parent)
        {
            if (string.IsNullOrEmpty(path) || string.IsNullOrEmpty(parent)) return false;
            if (string.Equals(path, parent, StringComparison.OrdinalIgnoreCase)) return true;
            if (parent.EndsWith("\\"))
                return path.StartsWith(parent, StringComparison.OrdinalIgnoreCase);
            if (path.Length > parent.Length && path[parent.Length] == '\\')
                return path.StartsWith(parent, StringComparison.OrdinalIgnoreCase);
            return false;
        }

        public string ComputeFingerprint()
        {
            StringBuilder sb = new StringBuilder();
            List<string> inc = GetEffectiveIncludePaths();
            inc.Sort(StringComparer.OrdinalIgnoreCase);
            List<string> exc = GetNormalizedExcludePaths();
            exc.Sort(StringComparer.OrdinalIgnoreCase);
            sb.Append("INC:");
            for (int i = 0; i < inc.Count; i++) { sb.Append(inc[i].ToUpperInvariant()).Append('|'); }
            sb.Append("EXC:");
            for (int i = 0; i < exc.Count; i++) { sb.Append(exc[i].ToUpperInvariant()).Append('|'); }
            return sb.ToString();
        }

        public static AppSettings CreateDefaults()
        {
            AppSettings s = new AppSettings();
            string userProfile = NormalizePath(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile));
            if (userProfile.Length >= 3)
            {
                s.IncludePaths.Add(userProfile);
                string root = Path.GetPathRoot(userProfile);
                if (!string.IsNullOrEmpty(root))
                    AddPathWithHierarchyCleanup(s.ExcludePaths, Path.Combine(root, "$Recycle.Bin"));
            }

            AddPathWithHierarchyCleanup(s.ExcludePaths, Path.GetTempPath());

            string winDir = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
            if (!string.IsNullOrEmpty(winDir))
            {
                AddPathWithHierarchyCleanup(s.ExcludePaths, Path.Combine(winDir, "Temp"));
                AddPathWithHierarchyCleanup(s.ExcludePaths, Path.Combine(winDir, "WinSxS"));
                AddPathWithHierarchyCleanup(s.ExcludePaths, Path.Combine(winDir, "SoftwareDistribution"));
            }

            string progData = Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData);
            if (!string.IsNullOrEmpty(progData))
                AddPathWithHierarchyCleanup(s.ExcludePaths, Path.Combine(progData, "Package Cache"));

            return s;
        }

        /// <summary>
        /// 加入路徑時自動整理階層：
        /// - 若清單中已有相同或更大範圍的父層路徑，則不重複加入（回傳 false）。
        /// - 若新路徑是既有項目的父層，則自動移除底下所有已被涵蓋的子路徑並加入新路徑（回傳 true）。
        /// </summary>
        public static bool AddPathWithHierarchyCleanup(List<string> list, string rawPath)
        {
            string norm = NormalizePath(rawPath);
            if (norm.Length < 3) return false;

            for (int i = 0; i < list.Count; i++)
            {
                if (IsSameOrChildPath(norm, list[i]))
                    return false;
            }

            for (int i = list.Count - 1; i >= 0; i--)
            {
                if (IsSameOrChildPath(list[i], norm))
                    list.RemoveAt(i);
            }

            list.Add(norm);
            return true;
        }

        public static AppSettings Load(string path)
        {
            if (!File.Exists(path)) return CreateDefaults();
            AppSettings s = new AppSettings();
            try
            {
                string section = "";
                string[] lines = File.ReadAllLines(path, Encoding.UTF8);
                for (int i = 0; i < lines.Length; i++)
                {
                    string line = lines[i].Trim();
                    if (line.Length == 0 || line.StartsWith(";") || line.StartsWith("#")) continue;
                    if (line.StartsWith("[") && line.EndsWith("]"))
                    {
                        section = line.Substring(1, line.Length - 2).Trim().ToUpperInvariant();
                        continue;
                    }
                    if (section == "INCLUDE")
                    {
                        string n = NormalizePath(line);
                        if (n.Length > 0) s.IncludePaths.Add(n);
                    }
                    else if (section == "EXCLUDE")
                    {
                        string n = NormalizePath(line);
                        if (n.Length > 0) s.ExcludePaths.Add(n);
                    }
                    else if (section == "GENERAL")
                    {
                        int eq = line.IndexOf('=');
                        if (eq > 0)
                        {
                            string k = line.Substring(0, eq).Trim().ToUpperInvariant();
                            string v = line.Substring(eq + 1).Trim();
                            if (k == "SHOWFOLDERS")
                            {
                                s.ShowFolders = (v == "1" || string.Equals(v, "true", StringComparison.OrdinalIgnoreCase));
                            }
                        }
                    }
                }
            }
            catch { }
            return s;
        }

        public void Save(string path)
        {
            try
            {
                StringBuilder sb = new StringBuilder();
                sb.AppendLine("[General]");
                sb.AppendLine("ShowFolders=" + (ShowFolders ? "1" : "0"));
                sb.AppendLine();
                sb.AppendLine("[Include]");
                for (int i = 0; i < IncludePaths.Count; i++)
                    sb.AppendLine(IncludePaths[i]);
                sb.AppendLine();
                sb.AppendLine("[Exclude]");
                for (int i = 0; i < ExcludePaths.Count; i++)
                    sb.AppendLine(ExcludePaths[i]);

                string tmp = path + ".tmp";
                File.WriteAllText(tmp, sb.ToString(), new UTF8Encoding(false));
                if (File.Exists(path)) File.Delete(path);
                File.Move(tmp, path);
            }
            catch { }
        }
    }

    internal sealed class SearchSnapshot
    {
        public SearchItem[] Items;
        public int FolderCount;
        public int FileCount;
        public long LastIndexTimeTicks;
        private int[] _orderByDateDesc;
        private int[] _orderByNameAsc;
        private int[] _orderBySizeDesc;
        private int[] _orderByPathAsc;
        private readonly object _dateSortLock = new object();
        private readonly object _nameSortLock = new object();
        private readonly object _sizeSortLock = new object();
        private readonly object _pathSortLock = new object();
        public Dictionary<VolumeFileKey, FolderNode> Folders;

        public bool HasCachedOrder(SortColumn col)
        {
            if (col == SortColumn.Name) return _orderByNameAsc != null;
            if (col == SortColumn.Path) return _orderByPathAsc != null;
            if (col == SortColumn.Size) return _orderBySizeDesc != null;
            return _orderByDateDesc != null;
        }

        public int[] GetOrderByDateDesc()
        {
            if (_orderByDateDesc != null) return _orderByDateDesc;
            lock (_dateSortLock)
            {
                if (_orderByDateDesc == null) _orderByDateDesc = BuildLongDescOrder(false);
                return _orderByDateDesc;
            }
        }

        public int[] GetOrderBySizeDesc()
        {
            if (_orderBySizeDesc != null) return _orderBySizeDesc;
            lock (_sizeSortLock)
            {
                if (_orderBySizeDesc == null) _orderBySizeDesc = BuildLongDescOrder(true);
                return _orderBySizeDesc;
            }
        }

        private int[] BuildLongDescOrder(bool bySize)
        {
            int n = Items != null ? Items.Length : 0;
            int[] order = new int[n];
            long[] keys = new long[n];
            for (int i = 0; i < n; i++)
            {
                order[i] = i;
                keys[i] = bySize ? -Items[i].Size : -Items[i].LastWriteTicks;
            }
            Array.Sort(keys, order);
            return order;
        }

        public int[] GetOrderByNameAsc()
        {
            if (_orderByNameAsc != null) return _orderByNameAsc;
            lock (_nameSortLock)
            {
                if (_orderByNameAsc != null) return _orderByNameAsc;
                int n = Items != null ? Items.Length : 0;
                if (n == 0)
                {
                    _orderByNameAsc = new int[0];
                    return _orderByNameAsc;
                }

                // 依首字元（不區分大小寫）分桶後多核心平行排序，百萬筆字串排序快 4~5 倍
                // 桶 0..127 對應 ASCII（a-z 折疊到大寫 A-Z），桶 128 對應非 ASCII（中文等）
                const int Buckets = 129;
                int[] counts = new int[Buckets];
                byte[] itemBucket = new byte[n];
                for (int i = 0; i < n; i++)
                {
                    string name = Items[i].Name;
                    int b = 0;
                    if (!string.IsNullOrEmpty(name))
                    {
                        char c = name[0];
                        if (c >= 'a' && c <= 'z') c = (char)(c - 32);
                        b = (c < 128) ? (int)c : 128;
                    }
                    itemBucket[i] = (byte)b;
                    counts[b]++;
                }

                int[] offsets = new int[Buckets];
                int acc = 0;
                for (int b = 0; b < Buckets; b++)
                {
                    offsets[b] = acc;
                    acc += counts[b];
                }

                int[] order = new int[n];
                int[] cursor = new int[Buckets];
                Array.Copy(offsets, cursor, Buckets);
                for (int i = 0; i < n; i++)
                {
                    int b = itemBucket[i];
                    order[cursor[b]++] = i;
                }

                SearchItem[] itemsRef = Items;
                Parallel.For(0, Buckets, delegate(int b)
                {
                    int cnt = counts[b];
                    if (cnt <= 1) return;
                    int start = offsets[b];
                    string[] keys = new string[cnt];
                    int[] subOrder = new int[cnt];
                    for (int k = 0; k < cnt; k++)
                    {
                        int idx = order[start + k];
                        subOrder[k] = idx;
                        keys[k] = itemsRef[idx].Name;
                    }
                    Array.Sort(keys, subOrder, StringComparer.OrdinalIgnoreCase);
                    Array.Copy(subOrder, 0, order, start, cnt);
                });

                _orderByNameAsc = order;
                return order;
            }
        }

        public int[] GetOrderByPathAsc()
        {
            if (_orderByPathAsc != null) return _orderByPathAsc;
            lock (_pathSortLock)
            {
                if (_orderByPathAsc != null) return _orderByPathAsc;
                int n = Items != null ? Items.Length : 0;
                if (n == 0)
                {
                    _orderByPathAsc = new int[0];
                    return _orderByPathAsc;
                }

                // 1. 只針對資料夾集合做字串排序（數量僅檔案的 1/5），為每個資料夾賦予整數路徑排名
                int fCount = Folders != null ? Folders.Count : 0;
                VolumeFileKey[] fKeys = new VolumeFileKey[fCount];
                string[] fPaths = new string[fCount];
                int fi = 0;
                if (Folders != null)
                {
                    foreach (KeyValuePair<VolumeFileKey, FolderNode> kv in Folders)
                    {
                        fKeys[fi] = kv.Key;
                        fPaths[fi] = ResolveNodePath(kv.Value, 0);
                        fi++;
                    }
                }
                int[] fOrder = new int[fCount];
                for (int i = 0; i < fCount; i++) fOrder[i] = i;
                Array.Sort(fPaths, fOrder, StringComparer.OrdinalIgnoreCase);

                Dictionary<VolumeFileKey, int> folderRank = new Dictionary<VolumeFileKey, int>(fCount);
                for (int r = 0; r < fCount; r++)
                    folderRank[fKeys[fOrder[r]]] = r + 1;

                // 2. 用線性時間 O(N) 計數桶排把所有項目依父資料夾排名分桶
                int bucketCount = fCount + 1;
                int[] counts = new int[bucketCount];
                int[] itemBucket = new int[n];
                int[] nameOrder = GetOrderByNameAsc();
                for (int i = 0; i < n; i++)
                {
                    int idx = nameOrder[i];
                    SearchItem it = Items[idx];
                    int rank = 0;
                    if (it.ParentFileId != 0)
                        folderRank.TryGetValue(new VolumeFileKey(it.Drive, it.ParentFileId), out rank);
                    itemBucket[i] = rank;
                    counts[rank]++;
                }

                int[] offsets = new int[bucketCount];
                int acc = 0;
                for (int b = 0; b < bucketCount; b++)
                {
                    offsets[b] = acc;
                    acc += counts[b];
                }

                int[] result = new int[n];
                for (int i = 0; i < n; i++)
                {
                    int b = itemBucket[i];
                    result[offsets[b]++] = nameOrder[i];
                }

                _orderByPathAsc = result;
                return result;
            }
        }

        public string GetFolderPath(char drive, ulong folderId)
        {
            if (folderId == 0 || Folders == null) return "";
            FolderNode node;
            if (!Folders.TryGetValue(new VolumeFileKey(drive, folderId), out node)) return "";
            return ResolveNodePath(node, 0);
        }

        public string GetItemParentPath(SearchItem item)
        {
            if (item.ParentFileId == 0)
            {
                if (item.IsDirectory)
                {
                    string p = Path.GetDirectoryName(item.Name);
                    return p ?? "";
                }
                return "";
            }
            return GetFolderPath(item.Drive, item.ParentFileId);
        }

        public string GetItemFullPath(SearchItem item)
        {
            if (item.ParentFileId == 0) return item.Name;
            string parent = GetFolderPath(item.Drive, item.ParentFileId);
            if (parent.Length == 0) return item.Name;
            if (parent.EndsWith("\\")) return parent + item.Name;
            return parent + "\\" + item.Name;
        }

        private string ResolveNodePath(FolderNode node, int depth)
        {
            return FolderNode.ResolvePath(Folders, node, 0, false, depth);
        }
    }

    internal sealed class IndexStore
    {
        private const uint CacheMagic = 0x58494655; // "UFIX"
        private const int CacheVersion = 3;

        private readonly object _lock = new object();
        private Dictionary<VolumeFileKey, FolderNode> _folders = new Dictionary<VolumeFileKey, FolderNode>();
        private Dictionary<VolumeFileKey, List<FileRecord>> _filesByFolder = new Dictionary<VolumeFileKey, List<FileRecord>>();
        private Dictionary<VolumeFileKey, HashSet<ulong>> _childFolders = new Dictionary<VolumeFileKey, HashSet<ulong>>();
        private Dictionary<char, VolumeUsnState> _volumes = new Dictionary<char, VolumeUsnState>();

        private int _pathGen = 1;
        private long _lastIndexTimeTicks;
        private bool _isDirty;
        private string _fingerprint = "";
        private volatile SearchSnapshot _snapshot;

        public IndexStore()
        {
            _snapshot = BuildEmptySnapshot();
        }

        public SearchSnapshot GetSnapshot()
        {
            return _snapshot;
        }

        public Dictionary<char, VolumeUsnState> CloneVolumeStates()
        {
            lock (_lock)
            {
                Dictionary<char, VolumeUsnState> copy = new Dictionary<char, VolumeUsnState>();
                foreach (KeyValuePair<char, VolumeUsnState> kv in _volumes)
                {
                    copy[kv.Key] = new VolumeUsnState
                    {
                        Drive = kv.Value.Drive,
                        UsnJournalId = kv.Value.UsnJournalId,
                        NextUsn = kv.Value.NextUsn,
                        UsnAvailable = kv.Value.UsnAvailable,
                        Note = kv.Value.Note
                    };
                }
                return copy;
            }
        }

        public void SetVolumeState(VolumeUsnState state, bool markDirty)
        {
            if (state == null) return;
            lock (_lock)
            {
                char d = char.ToUpperInvariant(state.Drive);
                _volumes[d] = state;
                if (markDirty) _isDirty = true;
            }
        }

        public void ReplaceAll(
            Dictionary<VolumeFileKey, FolderNode> folders,
            Dictionary<VolumeFileKey, List<FileRecord>> filesByFolder,
            Dictionary<char, VolumeUsnState> volumes,
            string fingerprint)
        {
            lock (_lock)
            {
                _folders = folders ?? new Dictionary<VolumeFileKey, FolderNode>();
                _filesByFolder = filesByFolder ?? new Dictionary<VolumeFileKey, List<FileRecord>>();
                _volumes = volumes ?? new Dictionary<char, VolumeUsnState>();
                _fingerprint = fingerprint ?? "";
                RebuildChildFolderLinksLocked();
                _pathGen++;
                _lastIndexTimeTicks = (_folders.Count > 0 || _filesByFolder.Count > 0) ? DateTime.Now.Ticks : 0;
                _isDirty = true;
                _snapshot = BuildSnapshotLocked();
            }
        }

        public void Clear(string fingerprint)
        {
            ReplaceAll(
                new Dictionary<VolumeFileKey, FolderNode>(),
                new Dictionary<VolumeFileKey, List<FileRecord>>(),
                new Dictionary<char, VolumeUsnState>(),
                fingerprint);
        }

        public string GetFolderFullPath(VolumeFileKey key)
        {
            lock (_lock)
            {
                FolderNode node;
                if (!_folders.TryGetValue(key, out node)) return null;
                return FolderNode.ResolvePath(_folders, node, _pathGen, true, 0);
            }
        }

        /// <summary>
        /// USN 同步重列單一資料夾後，更新其直接子檔案與子資料夾：
        /// - 已存在的子資料夾 FileId：O(1) 更新名稱與父節點（支援改名與搬移，不重掃子樹）。
        /// - 新出現的子資料夾 FileId：回傳給呼叫端進行遞迴掃描。
        /// - 消失的子資料夾 FileId：若未搬移到其他位置，遞迴剪除整棵子樹。
        /// </summary>
        public List<FolderNode> UpdateFolderChildren(
            VolumeFileKey parentKey,
            List<FileRecord> newFiles,
            List<FolderNode> observedSubFolders,
            HashSet<ulong> movedElsewhereIds)
        {
            List<FolderNode> newlyDiscoveredFolders = new List<FolderNode>();
            lock (_lock)
            {
                if (!_folders.ContainsKey(parentKey)) return newlyDiscoveredFolders;

                _filesByFolder[parentKey] = newFiles ?? new List<FileRecord>();

                HashSet<ulong> oldChildren;
                if (!_childFolders.TryGetValue(parentKey, out oldChildren))
                {
                    oldChildren = new HashSet<ulong>();
                    _childFolders[parentKey] = oldChildren;
                }

                HashSet<ulong> seenNewIds = new HashSet<ulong>();
                bool structureOrNameChanged = false;

                if (observedSubFolders != null)
                {
                    for (int i = 0; i < observedSubFolders.Count; i++)
                    {
                        FolderNode obs = observedSubFolders[i];
                        seenNewIds.Add(obs.Key.FileId);

                        FolderNode existing;
                        if (_folders.TryGetValue(obs.Key, out existing))
                        {
                            // 資料夾已存在：檢查是否改名或從其他資料夾搬移過來
                            if (existing.ParentFileId != parentKey.FileId)
                            {
                                VolumeFileKey oldParentKey = new VolumeFileKey(existing.Key.Drive, existing.ParentFileId);
                                HashSet<ulong> oldParentSet;
                                if (_childFolders.TryGetValue(oldParentKey, out oldParentSet))
                                    oldParentSet.Remove(existing.Key.FileId);

                                existing.ParentFileId = parentKey.FileId;
                                structureOrNameChanged = true;
                            }
                            if (!string.Equals(existing.Name, obs.Name, StringComparison.Ordinal))
                            {
                                existing.Name = obs.Name;
                                structureOrNameChanged = true;
                            }
                            existing.LastWriteTicks = obs.LastWriteTicks;
                            existing.IsHidden = obs.IsHidden;
                            oldChildren.Add(existing.Key.FileId);
                        }
                        else
                        {
                            // 全新資料夾：加入樹並回傳給呼叫端遞迴掃描
                            obs.ParentFileId = parentKey.FileId;
                            _folders[obs.Key] = obs;
                            oldChildren.Add(obs.Key.FileId);
                            newlyDiscoveredFolders.Add(obs);
                            structureOrNameChanged = true;
                        }
                    }
                }

                // 找出從此父資料夾消失的子資料夾
                List<ulong> disappeared = null;
                foreach (ulong oldChildId in oldChildren)
                {
                    if (!seenNewIds.Contains(oldChildId))
                    {
                        if (disappeared == null) disappeared = new List<ulong>();
                        disappeared.Add(oldChildId);
                    }
                }

                if (disappeared != null)
                {
                    for (int i = 0; i < disappeared.Count; i++)
                    {
                        ulong childId = disappeared[i];
                        oldChildren.Remove(childId);

                        // 如果該資料夾在同批次 USN 中被搬移到別處，就不刪它的子樹
                        if (movedElsewhereIds != null && movedElsewhereIds.Contains(childId))
                            continue;

                        FolderNode childNode;
                        VolumeFileKey ck = new VolumeFileKey(parentKey.Drive, childId);
                        if (_folders.TryGetValue(ck, out childNode) && childNode.ParentFileId == parentKey.FileId)
                        {
                            PruneSubtreeLocked(ck);
                            structureOrNameChanged = true;
                        }
                    }
                }

                if (structureOrNameChanged) _pathGen++;
                _isDirty = true;
            }
            return newlyDiscoveredFolders;
        }

        public void MergeScannedSubtree(
            Dictionary<VolumeFileKey, FolderNode> subFolders,
            Dictionary<VolumeFileKey, List<FileRecord>> subFiles)
        {
            lock (_lock)
            {
                if (subFolders != null)
                {
                    foreach (KeyValuePair<VolumeFileKey, FolderNode> kv in subFolders)
                    {
                        _folders[kv.Key] = kv.Value;
                        if (kv.Value.ParentFileId != 0)
                        {
                            VolumeFileKey pk = new VolumeFileKey(kv.Key.Drive, kv.Value.ParentFileId);
                            HashSet<ulong> set;
                            if (!_childFolders.TryGetValue(pk, out set))
                            {
                                set = new HashSet<ulong>();
                                _childFolders[pk] = set;
                            }
                            set.Add(kv.Key.FileId);
                        }
                    }
                }
                if (subFiles != null)
                {
                    foreach (KeyValuePair<VolumeFileKey, List<FileRecord>> kv in subFiles)
                        _filesByFolder[kv.Key] = kv.Value;
                }
                _pathGen++;
                _isDirty = true;
            }
        }

        public void CommitSnapshot()
        {
            lock (_lock)
            {
                _lastIndexTimeTicks = DateTime.Now.Ticks;
                _snapshot = BuildSnapshotLocked();
            }
        }

        public void EnsureSnapshot()
        {
            lock (_lock)
            {
                _snapshot = BuildSnapshotLocked();
            }
        }

        private void PruneSubtreeLocked(VolumeFileKey rootKey)
        {
            Stack<VolumeFileKey> stack = new Stack<VolumeFileKey>();
            stack.Push(rootKey);
            while (stack.Count > 0)
            {
                VolumeFileKey cur = stack.Pop();
                _folders.Remove(cur);
                _filesByFolder.Remove(cur);
                HashSet<ulong> children;
                if (_childFolders.TryGetValue(cur, out children))
                {
                    foreach (ulong cid in children)
                        stack.Push(new VolumeFileKey(cur.Drive, cid));
                    _childFolders.Remove(cur);
                }
            }
        }

        private void RebuildChildFolderLinksLocked()
        {
            _childFolders = new Dictionary<VolumeFileKey, HashSet<ulong>>();
            foreach (KeyValuePair<VolumeFileKey, FolderNode> kv in _folders)
            {
                FolderNode n = kv.Value;
                if (n.ParentFileId == 0) continue;
                VolumeFileKey pk = new VolumeFileKey(n.Key.Drive, n.ParentFileId);
                HashSet<ulong> set;
                if (!_childFolders.TryGetValue(pk, out set))
                {
                    set = new HashSet<ulong>();
                    _childFolders[pk] = set;
                }
                set.Add(n.Key.FileId);
            }
        }

        private static SearchSnapshot BuildEmptySnapshot()
        {
            return new SearchSnapshot
            {
                Items = new SearchItem[0],
                Folders = new Dictionary<VolumeFileKey, FolderNode>()
            };
        }

        private bool IsFolderEffectivelyHiddenLocked(FolderNode node, Dictionary<VolumeFileKey, bool> memo, int depth)
        {
            if (node == null || depth > 128) return false;
            bool cached;
            if (memo.TryGetValue(node.Key, out cached)) return cached;

            bool hidden = node.IsHidden;
            if (!hidden && !node.IsIncludeRoot && node.ParentFileId != 0)
            {
                FolderNode parent;
                if (_folders.TryGetValue(new VolumeFileKey(node.Key.Drive, node.ParentFileId), out parent))
                    hidden = IsFolderEffectivelyHiddenLocked(parent, memo, depth + 1);
            }
            memo[node.Key] = hidden;
            return hidden;
        }

        private SearchSnapshot BuildSnapshotLocked()
        {
            int totalFiles = 0;
            foreach (KeyValuePair<VolumeFileKey, List<FileRecord>> kv in _filesByFolder)
                totalFiles += kv.Value.Count;

            int total = _folders.Count + totalFiles;
            SearchItem[] items = new SearchItem[total];
            Dictionary<VolumeFileKey, FolderNode> folderCopy = new Dictionary<VolumeFileKey, FolderNode>(_folders.Count);
            Dictionary<VolumeFileKey, bool> folderHiddenMemo = new Dictionary<VolumeFileKey, bool>(_folders.Count);

            int idx = 0;
            foreach (KeyValuePair<VolumeFileKey, FolderNode> kv in _folders)
            {
                FolderNode n = kv.Value;
                bool effHidden = IsFolderEffectivelyHiddenLocked(n, folderHiddenMemo, 0);
                folderCopy[kv.Key] = new FolderNode
                {
                    Key = n.Key,
                    ParentFileId = n.ParentFileId,
                    Name = n.Name,
                    IsIncludeRoot = n.IsIncludeRoot,
                    IsHidden = effHidden,
                    LastWriteTicks = n.LastWriteTicks
                };

                items[idx++] = new SearchItem
                {
                    Drive = n.Key.Drive,
                    ParentFileId = n.ParentFileId,
                    FileId = n.Key.FileId,
                    Name = n.Name,
                    Size = -1,
                    LastWriteTicks = n.LastWriteTicks,
                    IsDirectory = true,
                    IsHidden = effHidden
                };
            }

            foreach (KeyValuePair<VolumeFileKey, List<FileRecord>> kv in _filesByFolder)
            {
                char drive = kv.Key.Drive;
                ulong parentId = kv.Key.FileId;
                bool parentHidden;
                folderHiddenMemo.TryGetValue(kv.Key, out parentHidden);
                List<FileRecord> list = kv.Value;
                for (int i = 0; i < list.Count; i++)
                {
                    FileRecord r = list[i];
                    items[idx++] = new SearchItem
                    {
                        Drive = drive,
                        ParentFileId = parentId,
                        FileId = r.FileId,
                        Name = r.Name,
                        Size = r.Size,
                        LastWriteTicks = r.LastWriteTicks,
                        IsDirectory = false,
                        IsHidden = parentHidden || r.IsHidden
                    };
                }
            }

            // 排序索引表採按需建立與背景預熱
            return new SearchSnapshot
            {
                Items = items,
                FolderCount = _folders.Count,
                FileCount = totalFiles,
                LastIndexTimeTicks = _lastIndexTimeTicks,
                Folders = folderCopy
            };
        }

        // ------------------------------------------------------------------
        //  二進位快取讀寫（原子寫入 + 設定指紋驗證）
        // ------------------------------------------------------------------
        public bool TryLoadCache(string cachePath, string expectedFingerprint, bool buildSnapshot)
        {
            try
            {
                string staleTmp = cachePath + ".tmp";
                if (File.Exists(staleTmp)) File.Delete(staleTmp);
            }
            catch { }

            if (!File.Exists(cachePath)) return false;
            try
            {
                using (FileStream fs = new FileStream(cachePath, FileMode.Open, FileAccess.Read, FileShare.Read, 1048576))
                using (BinaryReader br = new BinaryReader(fs, Encoding.UTF8))
                {
                    if (br.ReadUInt32() != CacheMagic) return false;
                    if (br.ReadInt32() != CacheVersion) return false;
                    string fp = br.ReadString();
                    if (!string.Equals(fp, expectedFingerprint, StringComparison.Ordinal))
                        return false;
                    long lastIdxTicks = br.ReadInt64();

                    int volCount = br.ReadInt32();
                    Dictionary<char, VolumeUsnState> vols = new Dictionary<char, VolumeUsnState>(volCount);
                    for (int i = 0; i < volCount; i++)
                    {
                        VolumeUsnState vs = new VolumeUsnState();
                        vs.Drive = br.ReadChar();
                        vs.UsnJournalId = br.ReadUInt64();
                        vs.NextUsn = br.ReadInt64();
                        vs.UsnAvailable = br.ReadBoolean();
                        vs.Note = br.ReadString();
                        vols[vs.Drive] = vs;
                    }

                    int folderCount = br.ReadInt32();
                    Dictionary<VolumeFileKey, FolderNode> folders = new Dictionary<VolumeFileKey, FolderNode>(folderCount);
                    for (int i = 0; i < folderCount; i++)
                    {
                        char drive = br.ReadChar();
                        ulong fileId = br.ReadUInt64();
                        ulong parentId = br.ReadUInt64();
                        bool isRoot = br.ReadBoolean();
                        bool isHidden = br.ReadBoolean();
                        long mtime = br.ReadInt64();
                        string name = br.ReadString();
                        VolumeFileKey k = new VolumeFileKey(drive, fileId);
                        folders[k] = new FolderNode
                        {
                            Key = k,
                            ParentFileId = parentId,
                            IsIncludeRoot = isRoot,
                            IsHidden = isHidden,
                            LastWriteTicks = mtime,
                            Name = name
                        };
                    }

                    int bucketCount = br.ReadInt32();
                    Dictionary<VolumeFileKey, List<FileRecord>> filesByFolder = new Dictionary<VolumeFileKey, List<FileRecord>>(bucketCount);
                    for (int i = 0; i < bucketCount; i++)
                    {
                        char drive = br.ReadChar();
                        ulong parentId = br.ReadUInt64();
                        int fcount = br.ReadInt32();
                        List<FileRecord> list = new List<FileRecord>(fcount);
                        for (int j = 0; j < fcount; j++)
                        {
                            FileRecord fr = new FileRecord();
                            fr.FileId = br.ReadUInt64();
                            fr.Size = br.ReadInt64();
                            fr.LastWriteTicks = br.ReadInt64();
                            fr.IsHidden = br.ReadBoolean();
                            fr.Name = br.ReadString();
                            list.Add(fr);
                        }
                        filesByFolder[new VolumeFileKey(drive, parentId)] = list;
                    }

                    lock (_lock)
                    {
                        _folders = folders;
                        _filesByFolder = filesByFolder;
                        _volumes = vols;
                        _fingerprint = fp;
                        _lastIndexTimeTicks = lastIdxTicks;
                        RebuildChildFolderLinksLocked();
                        _pathGen++;
                        _isDirty = false;
                        if (buildSnapshot)
                            _snapshot = BuildSnapshotLocked();
                    }
                    return true;
                }
            }
            catch
            {
                return false;
            }
        }

        public void SaveCacheIfDirty(string cachePath)
        {
            lock (_lock)
            {
                if (!_isDirty) return;
                try
                {
                    string tmp = cachePath + ".tmp";
                    using (FileStream fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None, 1048576))
                    using (BinaryWriter bw = new BinaryWriter(fs, Encoding.UTF8))
                    {
                        bw.Write(CacheMagic);
                        bw.Write(CacheVersion);
                        bw.Write(_fingerprint ?? "");
                        bw.Write(_lastIndexTimeTicks);

                        bw.Write(_volumes.Count);
                        foreach (KeyValuePair<char, VolumeUsnState> kv in _volumes)
                        {
                            VolumeUsnState vs = kv.Value;
                            bw.Write(vs.Drive);
                            bw.Write(vs.UsnJournalId);
                            bw.Write(vs.NextUsn);
                            bw.Write(vs.UsnAvailable);
                            bw.Write(vs.Note ?? "");
                        }

                        bw.Write(_folders.Count);
                        foreach (KeyValuePair<VolumeFileKey, FolderNode> kv in _folders)
                        {
                            FolderNode n = kv.Value;
                            bw.Write(n.Key.Drive);
                            bw.Write(n.Key.FileId);
                            bw.Write(n.ParentFileId);
                            bw.Write(n.IsIncludeRoot);
                            bw.Write(n.IsHidden);
                            bw.Write(n.LastWriteTicks);
                            bw.Write(n.Name ?? "");
                        }

                        bw.Write(_filesByFolder.Count);
                        foreach (KeyValuePair<VolumeFileKey, List<FileRecord>> kv in _filesByFolder)
                        {
                            bw.Write(kv.Key.Drive);
                            bw.Write(kv.Key.FileId);
                            List<FileRecord> list = kv.Value;
                            bw.Write(list.Count);
                            for (int i = 0; i < list.Count; i++)
                            {
                                FileRecord fr = list[i];
                                bw.Write(fr.FileId);
                                bw.Write(fr.Size);
                                bw.Write(fr.LastWriteTicks);
                                bw.Write(fr.IsHidden);
                                bw.Write(fr.Name ?? "");
                            }
                        }
                    }

                    if (File.Exists(cachePath)) File.Delete(cachePath);
                    File.Move(tmp, cachePath);
                    _isDirty = false;
                }
                catch { }
            }
        }
    }

    internal static class SearchEngine
    {
        private static List<string> ParseTokens(string queryText)
        {
            List<string> tokens = new List<string>();
            if (string.IsNullOrWhiteSpace(queryText)) return tokens;

            int len = queryText.Length;
            int i = 0;
            while (i < len)
            {
                while (i < len && (queryText[i] == ' ' || queryText[i] == '\t')) i++;
                if (i >= len) break;

                if (queryText[i] == '"')
                {
                    i++;
                    int start = i;
                    while (i < len && queryText[i] != '"') i++;
                    string tok = queryText.Substring(start, i - start).Trim();
                    if (tok.Length > 0) tokens.Add(tok);
                    if (i < len && queryText[i] == '"') i++;
                }
                else
                {
                    int start = i;
                    while (i < len && queryText[i] != ' ' && queryText[i] != '\t') i++;
                    string tok = queryText.Substring(start, i - start);
                    if (tok.Length > 0) tokens.Add(tok);
                }
            }
            return tokens;
        }

        private static bool IsDrivePathToken(string token)
        {
            return token.Length >= 2 && char.IsLetter(token[0]) && token[1] == ':' &&
                   (token.Length == 2 || token[2] == '\\' || token[2] == '/');
        }

        private static HashSet<VolumeFileKey> FilterFolders(
            Dictionary<VolumeFileKey, FolderNode> allFolders,
            HashSet<VolumeFileKey> currentSet,
            Func<VolumeFileKey, string, bool> predicate)
        {
            HashSet<VolumeFileKey> result = new HashSet<VolumeFileKey>();
            if (currentSet != null)
            {
                foreach (VolumeFileKey fk in currentSet)
                {
                    FolderNode fn;
                    if (!allFolders.TryGetValue(fk, out fn)) continue;
                    string fp = FolderNode.ResolvePath(allFolders, fn, 0, false, 0);
                    if (predicate(fk, fp)) result.Add(fk);
                }
            }
            else
            {
                foreach (KeyValuePair<VolumeFileKey, FolderNode> kv in allFolders)
                {
                    string fp = FolderNode.ResolvePath(allFolders, kv.Value, 0, false, 0);
                    if (predicate(kv.Key, fp)) result.Add(kv.Key);
                }
            }
            return result;
        }

        private static void SortMatchedIndices(SearchSnapshot snap, List<int> matched, SortColumn sortCol, bool sortDesc)
        {
            int mCount = matched.Count;
            if (mCount <= 1) return;
            SearchItem[] items = snap.Items;
            int[] arr = matched.ToArray();

            if (sortCol == SortColumn.Date)
            {
                long[] keys = new long[mCount];
                for (int i = 0; i < mCount; i++) keys[i] = sortDesc ? -items[arr[i]].LastWriteTicks : items[arr[i]].LastWriteTicks;
                Array.Sort(keys, arr);
            }
            else if (sortCol == SortColumn.Size)
            {
                long[] keys = new long[mCount];
                for (int i = 0; i < mCount; i++) keys[i] = sortDesc ? -items[arr[i]].Size : items[arr[i]].Size;
                Array.Sort(keys, arr);
            }
            else if (sortCol == SortColumn.Path)
            {
                string[] keys = new string[mCount];
                for (int i = 0; i < mCount; i++) keys[i] = snap.GetItemParentPath(items[arr[i]]);
                Array.Sort(keys, arr, StringComparer.OrdinalIgnoreCase);
                if (sortDesc) Array.Reverse(arr);
            }
            else
            {
                string[] keys = new string[mCount];
                for (int i = 0; i < mCount; i++) keys[i] = items[arr[i]].Name;
                Array.Sort(keys, arr, StringComparer.OrdinalIgnoreCase);
                if (sortDesc) Array.Reverse(arr);
            }

            matched.Clear();
            matched.AddRange(arr);
        }

        public static int[] Query(SearchSnapshot snap, string queryText, SortColumn sortCol, bool sortDesc, bool includeFolders, bool includeHidden)
        {
            if (snap == null || snap.Items == null || snap.Items.Length == 0)
                return new int[0];

            List<string> rawTokens = ParseTokens(queryText);

            if (rawTokens.Count == 0 && includeFolders && includeHidden)
            {
                int[] fullOrder = GetOrderForColumn(snap, sortCol);
                bool fullRev = IsReverseForColumn(sortCol, sortDesc);
                if (!fullRev) return fullOrder;
                int[] revAll = new int[fullOrder.Length];
                for (int i = 0; i < fullOrder.Length; i++)
                    revAll[i] = fullOrder[fullOrder.Length - 1 - i];
                return revAll;
            }

            // 區分「完整磁碟路徑範圍詞」、「部分路徑詞（含 \ 或 :）」與「一般檔名關鍵字」
            List<string> scopePaths = null;
            List<string> pathContains = null;
            List<string> nameTokens = null;

            for (int i = 0; i < rawTokens.Count; i++)
            {
                string tok = rawTokens[i];
                if (IsDrivePathToken(tok))
                {
                    string norm = AppSettings.NormalizePath(tok.Replace('/', '\\'));
                    if (norm.Length >= 3)
                    {
                        if (scopePaths == null) scopePaths = new List<string>();
                        scopePaths.Add(norm);
                        continue;
                    }
                }
                if (tok.IndexOf('\\') >= 0 || tok.IndexOf(':') >= 0)
                {
                    if (pathContains == null) pathContains = new List<string>();
                    pathContains.Add(tok.Replace('/', '\\'));
                }
                else
                {
                    if (nameTokens == null) nameTokens = new List<string>();
                    nameTokens.Add(tok);
                }
            }

            // 以資料夾雜湊表預篩完整路徑與部分路徑，避免對全盤檔案逐一拼接完整路徑
            HashSet<VolumeFileKey> allowedFolders = null;
            List<string> exactFileScopes = null;
            if (scopePaths != null && snap.Folders != null)
            {
                for (int s = 0; s < scopePaths.Count; s++)
                {
                    string sp = scopePaths[s];
                    char spDrive = char.ToUpperInvariant(sp[0]);
                    HashSet<VolumeFileKey> matchedForThis = FilterFolders(snap.Folders, allowedFolders, delegate(VolumeFileKey fk, string fp)
                    {
                        return fk.Drive == spDrive && AppSettings.IsSameOrChildPath(fp, sp);
                    });

                    if (matchedForThis.Count > 0)
                    {
                        allowedFolders = matchedForThis;
                    }
                    else
                    {
                        // 單一檔案完整路徑：縮小到其父資料夾再精確比對
                        string parentDir = AppSettings.NormalizePath(Path.GetDirectoryName(sp));
                        allowedFolders = (parentDir.Length >= 3)
                            ? FilterFolders(snap.Folders, allowedFolders, delegate(VolumeFileKey fk, string fp)
                            {
                                return fk.Drive == spDrive && string.Equals(fp, parentDir, StringComparison.OrdinalIgnoreCase);
                            })
                            : new HashSet<VolumeFileKey>();

                        if (exactFileScopes == null) exactFileScopes = new List<string>();
                        exactFileScopes.Add(sp);
                    }

                    if (allowedFolders.Count == 0) return new int[0];
                }
            }

            if (pathContains != null && snap.Folders != null)
            {
                for (int p = 0; p < pathContains.Count; p++)
                {
                    string pc = pathContains[p];
                    int lastSlash = pc.LastIndexOf('\\');
                    string dirFragment = (lastSlash > 0) ? pc.Substring(0, lastSlash) : "";
                    if (dirFragment.Length == 0) continue;

                    allowedFolders = FilterFolders(snap.Folders, allowedFolders, delegate(VolumeFileKey fk, string fp)
                    {
                        return fp.IndexOf(dirFragment, StringComparison.OrdinalIgnoreCase) >= 0;
                    });
                    if (allowedFolders.Count == 0) return new int[0];
                }
            }

            // 有過濾條件且該欄尚未快取全量排序表時，先過濾再只排命中子集
            bool hasFilter = (rawTokens.Count > 0);
            bool useFilterFirst = hasFilter && !snap.HasCachedOrder(sortCol);

            int[] order = useFilterFirst ? null : GetOrderForColumn(snap, sortCol);
            bool reverse = !useFilterFirst && IsReverseForColumn(sortCol, sortDesc);

            SearchItem[] items = snap.Items;
            int count = useFilterFirst ? items.Length : order.Length;
            int initialCap = (rawTokens.Count == 0) ? Math.Max(16, snap.FileCount) : Math.Min(count, 4096);
            List<int> matched = new List<int>(initialCap);

            for (int step = 0; step < count; step++)
            {
                int idx = useFilterFirst ? step : (reverse ? order[count - 1 - step] : order[step]);
                SearchItem it = items[idx];

                if (!includeFolders && it.IsDirectory) continue;
                if (!includeHidden && it.IsHidden) continue;

                // O(1) 雜湊查詢父資料夾是否在指定範圍內，零字串配置
                if (allowedFolders != null)
                {
                    VolumeFileKey checkKey = it.IsDirectory
                        ? new VolumeFileKey(it.Drive, it.FileId)
                        : new VolumeFileKey(it.Drive, it.ParentFileId);
                    if (!allowedFolders.Contains(checkKey)) continue;
                }

                if (nameTokens != null)
                {
                    bool ok = true;
                    for (int t = 0; t < nameTokens.Count; t++)
                    {
                        if (it.Name.IndexOf(nameTokens[t], StringComparison.OrdinalIgnoreCase) < 0)
                        {
                            ok = false;
                            break;
                        }
                    }
                    if (!ok) continue;
                }

                if (exactFileScopes != null || pathContains != null)
                {
                    string full = snap.GetItemFullPath(it);
                    if (exactFileScopes != null)
                    {
                        bool exactOk = true;
                        for (int e = 0; e < exactFileScopes.Count; e++)
                        {
                            if (!string.Equals(full, exactFileScopes[e], StringComparison.OrdinalIgnoreCase))
                            {
                                exactOk = false;
                                break;
                            }
                        }
                        if (!exactOk) continue;
                    }

                    if (pathContains != null)
                    {
                        bool pathOk = true;
                        for (int p = 0; p < pathContains.Count; p++)
                        {
                            if (full.IndexOf(pathContains[p], StringComparison.OrdinalIgnoreCase) < 0)
                            {
                                pathOk = false;
                                break;
                            }
                        }
                        if (!pathOk) continue;
                    }
                }

                matched.Add(idx);
            }

            if (useFilterFirst)
                SortMatchedIndices(snap, matched, sortCol, sortDesc);

            return matched.ToArray();
        }

        private static int[] GetOrderForColumn(SearchSnapshot snap, SortColumn sortCol)
        {
            if (sortCol == SortColumn.Name) return snap.GetOrderByNameAsc();
            if (sortCol == SortColumn.Path) return snap.GetOrderByPathAsc();
            if (sortCol == SortColumn.Size) return snap.GetOrderBySizeDesc();
            return snap.GetOrderByDateDesc();
        }

        private static bool IsReverseForColumn(SortColumn sortCol, bool sortDesc)
        {
            if (sortCol == SortColumn.Name || sortCol == SortColumn.Path) return sortDesc;
            return !sortDesc;
        }
    }
}
