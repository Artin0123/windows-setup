// ==========================================================================
//  UsnFind — NTFS 高速掃描引擎（FileIdBothDirectoryInfo）與免提權 USN 同步引擎
//  Windows 內建 csc.exe 為 C# 5 編譯器，不使用 $"..."、?.、nameof 等語法。
// ==========================================================================
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

namespace UsnFind
{
    internal enum UsnSyncOutcome
    {
        NoChange,
        Updated,
        NeedsFullRescan,
        UsnUnavailable
    }

    internal static class NtfsEngine
    {
        private const uint FILE_LIST_DIRECTORY = 0x00000001;
        private const uint FILE_TRAVERSE = 0x00000020;
        private const uint FILE_READ_ATTRIBUTES = 0x00000080;
        private const uint FILE_SHARE_ALL = 0x00000007;
        private const uint OPEN_EXISTING = 3;
        private const uint FILE_FLAG_BACKUP_SEMANTICS = 0x02000000;

        private const uint FILE_ATTRIBUTE_HIDDEN = 0x00000002;
        private const uint FILE_ATTRIBUTE_DIRECTORY = 0x00000010;
        private const uint FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400;

        private const int FileIdBothDirectoryInfoClass = 10;
        private const int FileIdInfoClass = 18;

        private const uint FSCTL_QUERY_USN_JOURNAL = 0x000900f4;
        private const uint FSCTL_READ_UNPRIVILEGED_USN_JOURNAL = 0x000903ab;

        private const uint USN_REASON_RENAME_NEW_NAME = 0x00002000;

        private const int ERROR_JOURNAL_DELETE_IN_PROGRESS = 1178;
        private const int ERROR_JOURNAL_ENTRY_DELETED = 1181;

        private static readonly IntPtr INVALID_HANDLE_VALUE = new IntPtr(-1);

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern IntPtr CreateFileW(
            string lpFileName,
            uint dwDesiredAccess,
            uint dwShareMode,
            IntPtr lpSecurityAttributes,
            uint dwCreationDisposition,
            uint dwFlagsAndAttributes,
            IntPtr hTemplateFile);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandleEx(
            IntPtr hFile,
            int fileInformationClass,
            IntPtr lpFileInformation,
            uint dwBufferSize);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool DeviceIoControl(
            IntPtr hDevice,
            uint dwIoControlCode,
            IntPtr lpInBuffer,
            uint nInBufferSize,
            IntPtr lpOutBuffer,
            uint nOutBufferSize,
            out uint lpBytesReturned,
            IntPtr lpOverlapped);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        [StructLayout(LayoutKind.Sequential)]
        private struct USN_JOURNAL_DATA_V0
        {
            public ulong UsnJournalID;
            public long FirstUsn;
            public long NextUsn;
            public long LowestValidUsn;
            public long MaxUsn;
            public ulong MaximumSize;
            public ulong AllocationDelta;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct READ_USN_JOURNAL_DATA_V0
        {
            public long StartUsn;
            public uint ReasonMask;
            public uint ReturnOnlyOnClose;
            public ulong Timeout;
            public ulong BytesToWaitFor;
            public ulong UsnJournalID;
        }

        private sealed class ScanWorkItem
        {
            public char Drive;
            public ulong FolderId;
            public string FullPath;
        }

        private static string ToExtendedPath(string path)
        {
            if (string.IsNullOrEmpty(path) || path.StartsWith(@"\\?\")) return path;
            return @"\\?\" + path;
        }

        private static bool TryQueryUsnJournal(IntPtr hVol, out USN_JOURNAL_DATA_V0 jd)
        {
            jd = default(USN_JOURNAL_DATA_V0);
            int sz = Marshal.SizeOf(typeof(USN_JOURNAL_DATA_V0));
            IntPtr buf = Marshal.AllocHGlobal(sz);
            try
            {
                uint ret;
                if (!DeviceIoControl(hVol, FSCTL_QUERY_USN_JOURNAL, IntPtr.Zero, 0, buf, (uint)sz, out ret, IntPtr.Zero))
                    return false;
                jd = (USN_JOURNAL_DATA_V0)Marshal.PtrToStructure(buf, typeof(USN_JOURNAL_DATA_V0));
                return true;
            }
            finally
            {
                Marshal.FreeHGlobal(buf);
            }
        }

        private static long FileTimeToLocalTicks(long fileTime)
        {
            if (fileTime <= 0) return 0;
            try { return DateTime.FromFileTime(fileTime).Ticks; }
            catch { return 0; }
        }

        public static bool TryGetDirectoryFileId(string fullPath, out ulong fileId, out long lastWriteTicks)
        {
            fileId = 0;
            lastWriteTicks = 0;
            IntPtr h = CreateFileW(
                ToExtendedPath(fullPath),
                FILE_READ_ATTRIBUTES,
                FILE_SHARE_ALL,
                IntPtr.Zero,
                OPEN_EXISTING,
                FILE_FLAG_BACKUP_SEMANTICS,
                IntPtr.Zero);

            if (h == INVALID_HANDLE_VALUE) return false;
            try
            {
                IntPtr buf = Marshal.AllocHGlobal(24);
                try
                {
                    if (!GetFileInformationByHandleEx(h, FileIdInfoClass, buf, 24))
                        return false;
                    fileId = (ulong)Marshal.ReadInt64(buf, 8);
                }
                finally
                {
                    Marshal.FreeHGlobal(buf);
                }
                try { lastWriteTicks = Directory.GetLastWriteTime(fullPath).Ticks; }
                catch { lastWriteTicks = 0; }
                return fileId != 0;
            }
            finally
            {
                CloseHandle(h);
            }
        }

        public static VolumeUsnState QueryVolumeUsnState(char drive)
        {
            char d = char.ToUpperInvariant(drive);
            VolumeUsnState st = new VolumeUsnState
            {
                Drive = d,
                UsnAvailable = false,
                Note = ""
            };

            IntPtr hVol = CreateFileW(
                @"\\.\" + d + ":",
                FILE_TRAVERSE,
                FILE_SHARE_ALL,
                IntPtr.Zero,
                OPEN_EXISTING,
                0,
                IntPtr.Zero);

            if (hVol == INVALID_HANDLE_VALUE)
            {
                int err = Marshal.GetLastWin32Error();
                st.Note = d + ": 無法開啟磁碟控制代碼 (錯誤 " + err + ")";
                return st;
            }

            try
            {
                USN_JOURNAL_DATA_V0 jd;
                if (!TryQueryUsnJournal(hVol, out jd))
                {
                    st.Note = d + ": 需手動重建";
                    return st;
                }
                st.UsnJournalId = jd.UsnJournalID;
                st.NextUsn = jd.NextUsn;
                st.UsnAvailable = true;
                st.Note = "";
                return st;
            }
            finally
            {
                CloseHandle(hVol);
            }
        }

        /// <summary>
        /// 單一資料夾列舉：使用 FileIdBothDirectoryInfo 一次取回所有子檔案與子資料夾（含 FileId）。
        /// </summary>
        public static bool EnumerateDirectoryOnce(
            char drive,
            ulong parentFolderId,
            string fullPath,
            List<string> normalizedExcludes,
            out List<FileRecord> files,
            out List<FolderNode> subFolders)
        {
            files = new List<FileRecord>();
            subFolders = new List<FolderNode>();

            IntPtr hDir = CreateFileW(
                ToExtendedPath(fullPath),
                FILE_LIST_DIRECTORY,
                FILE_SHARE_ALL,
                IntPtr.Zero,
                OPEN_EXISTING,
                FILE_FLAG_BACKUP_SEMANTICS,
                IntPtr.Zero);

            if (hDir == INVALID_HANDLE_VALUE) return false;

            const int BufSize = 65536;
            IntPtr buf = Marshal.AllocHGlobal(BufSize);
            try
            {
                bool trailingSlash = fullPath.EndsWith("\\");
                while (GetFileInformationByHandleEx(hDir, FileIdBothDirectoryInfoClass, buf, (uint)BufSize))
                {
                    int offset = 0;
                    while (true)
                    {
                        IntPtr entry = IntPtr.Add(buf, offset);
                        int nextOffset = Marshal.ReadInt32(entry, 0);
                        long lastWriteFt = Marshal.ReadInt64(entry, 24);
                        long endOfFile = Marshal.ReadInt64(entry, 40);
                        uint attrs = (uint)Marshal.ReadInt32(entry, 56);
                        int nameLenBytes = Marshal.ReadInt32(entry, 60);
                        ulong fileId = (ulong)Marshal.ReadInt64(entry, 96);

                        if (nameLenBytes > 0)
                        {
                            string name = Marshal.PtrToStringUni(IntPtr.Add(entry, 104), nameLenBytes / 2);
                            if (name != "." && name != "..")
                            {
                                string childFull = trailingSlash ? (fullPath + name) : (fullPath + "\\" + name);
                                bool isDir = (attrs & FILE_ATTRIBUTE_DIRECTORY) != 0;
                                bool isReparse = (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0;
                                bool isHidden = (attrs & FILE_ATTRIBUTE_HIDDEN) != 0;

                                if (isDir)
                                {
                                    // 跳過排除路徑與重解析點（避免 Junction 迴圈或觸發 OneDrive 下載）
                                    if (!isReparse && !IsExcludedPath(childFull, normalizedExcludes))
                                    {
                                        subFolders.Add(new FolderNode
                                        {
                                            Key = new VolumeFileKey(drive, fileId),
                                            ParentFileId = parentFolderId,
                                            Name = name,
                                            IsIncludeRoot = false,
                                            IsHidden = isHidden,
                                            LastWriteTicks = FileTimeToLocalTicks(lastWriteFt)
                                        });
                                    }
                                }
                                else
                                {
                                    files.Add(new FileRecord
                                    {
                                        FileId = fileId,
                                        Name = name,
                                        Size = endOfFile,
                                        LastWriteTicks = FileTimeToLocalTicks(lastWriteFt),
                                        IsHidden = isHidden
                                    });
                                }
                            }
                        }

                        if (nextOffset == 0) break;
                        offset += nextOffset;
                    }
                }
                return true;
            }
            finally
            {
                Marshal.FreeHGlobal(buf);
                CloseHandle(hDir);
            }
        }

        private static bool IsExcludedPath(string fullPath, List<string> normalizedExcludes)
        {
            if (normalizedExcludes == null || normalizedExcludes.Count == 0) return false;
            for (int i = 0; i < normalizedExcludes.Count; i++)
            {
                if (AppSettings.IsSameOrChildPath(fullPath, normalizedExcludes[i])) return true;
            }
            return false;
        }

        /// <summary>
        /// 動作 1：多執行緒全量掃描（掃描前先記錄每顆磁碟的 UsnJournalID + NextUsn）。
        /// </summary>
        public static void FullScan(
            AppSettings settings,
            IndexStore store,
            Func<bool> isCancelled,
            Action<int> onProgress)
        {
            List<string> includes = settings.GetEffectiveIncludePaths();
            List<string> excludes = settings.GetNormalizedExcludePaths();
            string fingerprint = settings.ComputeFingerprint();

            if (includes.Count == 0)
            {
                store.Clear(fingerprint);
                return;
            }

            // 1. 掃描開始「之前」先查詢每顆涉及磁碟的 UsnJournalID + NextUsn，避免漏掉掃描期間的新檔案
            Dictionary<char, VolumeUsnState> volumes = new Dictionary<char, VolumeUsnState>();
            for (int i = 0; i < includes.Count; i++)
            {
                char d = char.ToUpperInvariant(includes[i][0]);
                if (!volumes.ContainsKey(d))
                    volumes[d] = QueryVolumeUsnState(d);
            }

            ConcurrentDictionary<VolumeFileKey, FolderNode> folders = new ConcurrentDictionary<VolumeFileKey, FolderNode>();
            ConcurrentDictionary<VolumeFileKey, List<FileRecord>> filesByFolder = new ConcurrentDictionary<VolumeFileKey, List<FileRecord>>();
            ConcurrentQueue<ScanWorkItem> queue = new ConcurrentQueue<ScanWorkItem>();

            for (int i = 0; i < includes.Count; i++)
            {
                string rootPath = includes[i];
                if (!Directory.Exists(rootPath)) continue;
                if (IsExcludedPath(rootPath, excludes)) continue;

                ulong rootId;
                long rootTicks;
                if (!TryGetDirectoryFileId(rootPath, out rootId, out rootTicks)) continue;

                char drive = char.ToUpperInvariant(rootPath[0]);
                VolumeFileKey rk = new VolumeFileKey(drive, rootId);
                folders[rk] = new FolderNode
                {
                    Key = rk,
                    ParentFileId = 0,
                    Name = rootPath,
                    IsIncludeRoot = true,
                    LastWriteTicks = rootTicks
                };
                queue.Enqueue(new ScanWorkItem { Drive = drive, FolderId = rootId, FullPath = rootPath });
            }

            int workerCount = Math.Max(2, Math.Min(6, Environment.ProcessorCount));
            int activeWorkers = 0;
            int scannedCount = 0;

            if (queue.IsEmpty)
            {
                store.ReplaceAll(
                    new Dictionary<VolumeFileKey, FolderNode>(folders),
                    new Dictionary<VolumeFileKey, List<FileRecord>>(filesByFolder),
                    volumes,
                    fingerprint);
                return;
            }

            using (ManualResetEventSlim doneEv = new ManualResetEventSlim(false))
            {
                Thread[] threads = new Thread[workerCount];
                for (int w = 0; w < workerCount; w++)
                {
                    threads[w] = new Thread(delegate()
                    {
                        while (!isCancelled())
                        {
                            ScanWorkItem item;
                            if (queue.TryDequeue(out item))
                            {
                                Interlocked.Increment(ref activeWorkers);
                                try
                                {
                                    List<FileRecord> flist;
                                    List<FolderNode> slist;
                                    if (EnumerateDirectoryOnce(item.Drive, item.FolderId, item.FullPath, excludes, out flist, out slist))
                                    {
                                        VolumeFileKey pk = new VolumeFileKey(item.Drive, item.FolderId);
                                        if (flist.Count > 0) filesByFolder[pk] = flist;

                                        bool slash = item.FullPath.EndsWith("\\");
                                        for (int s = 0; s < slist.Count; s++)
                                        {
                                            FolderNode sub = slist[s];
                                            if (folders.TryAdd(sub.Key, sub))
                                            {
                                                string subPath = slash ? (item.FullPath + sub.Name) : (item.FullPath + "\\" + sub.Name);
                                                queue.Enqueue(new ScanWorkItem
                                                {
                                                    Drive = item.Drive,
                                                    FolderId = sub.Key.FileId,
                                                    FullPath = subPath
                                                });
                                            }
                                        }

                                        int totalNow = Interlocked.Add(ref scannedCount, flist.Count + slist.Count);
                                        if (onProgress != null && (totalNow % 2000 < flist.Count + slist.Count))
                                            onProgress(totalNow);
                                    }
                                }
                                finally
                                {
                                    if (Interlocked.Decrement(ref activeWorkers) == 0 && queue.IsEmpty)
                                        doneEv.Set();
                                }
                            }
                            else
                            {
                                if (Thread.VolatileRead(ref activeWorkers) == 0 && queue.IsEmpty)
                                {
                                    doneEv.Set();
                                    break;
                                }
                                Thread.Sleep(2);
                            }
                        }
                        doneEv.Set();
                    });
                    threads[w].IsBackground = true;
                    threads[w].Start();
                }

                doneEv.Wait();
                for (int w = 0; w < workerCount; w++)
                {
                    try { threads[w].Join(2000); } catch { }
                }
            }

            if (isCancelled()) return;

            store.ReplaceAll(
                new Dictionary<VolumeFileKey, FolderNode>(folders),
                new Dictionary<VolumeFileKey, List<FileRecord>>(filesByFolder),
                volumes,
                fingerprint);
        }

        private static void ScanSubtree(
            char drive,
            FolderNode rootFolder,
            string rootPath,
            List<string> excludes,
            Dictionary<VolumeFileKey, FolderNode> outFolders,
            Dictionary<VolumeFileKey, List<FileRecord>> outFiles)
        {
            Queue<ScanWorkItem> q = new Queue<ScanWorkItem>();
            outFolders[rootFolder.Key] = rootFolder;
            q.Enqueue(new ScanWorkItem { Drive = drive, FolderId = rootFolder.Key.FileId, FullPath = rootPath });

            while (q.Count > 0)
            {
                ScanWorkItem cur = q.Dequeue();
                List<FileRecord> flist;
                List<FolderNode> slist;
                if (!EnumerateDirectoryOnce(drive, cur.FolderId, cur.FullPath, excludes, out flist, out slist))
                    continue;

                outFiles[new VolumeFileKey(drive, cur.FolderId)] = flist;
                bool slash = cur.FullPath.EndsWith("\\");
                for (int i = 0; i < slist.Count; i++)
                {
                    FolderNode sub = slist[i];
                    if (!outFolders.ContainsKey(sub.Key))
                    {
                        outFolders[sub.Key] = sub;
                        string subPath = slash ? (cur.FullPath + sub.Name) : (cur.FullPath + "\\" + sub.Name);
                        q.Enqueue(new ScanWorkItem { Drive = drive, FolderId = sub.Key.FileId, FullPath = subPath });
                    }
                }
            }
        }

        /// <summary>
        /// 對指定路徑做快速預覽掃描（可由 isCancelled 隨時中止）。
        /// </summary>
        public static SearchSnapshot QuickScanFolderPreview(string folderPath, List<string> normalizedExcludes, Func<bool> isCancelled)
        {
            string root = AppSettings.NormalizePath(folderPath);
            if (root.Length < 3 || !Directory.Exists(root)) return null;

            char drive = char.ToUpperInvariant(root[0]);
            ulong rootId;
            long rootTicks;
            if (!TryGetDirectoryFileId(root, out rootId, out rootTicks)) return null;

            Dictionary<VolumeFileKey, FolderNode> folders = new Dictionary<VolumeFileKey, FolderNode>();
            List<SearchItem> items = new List<SearchItem>(256);
            Queue<ScanWorkItem> q = new Queue<ScanWorkItem>();

            VolumeFileKey rk = new VolumeFileKey(drive, rootId);
            FolderNode rootNode = new FolderNode
            {
                Key = rk,
                ParentFileId = 0,
                Name = root,
                IsIncludeRoot = true,
                LastWriteTicks = rootTicks,
                CachedPath = root
            };
            folders[rk] = rootNode;
            items.Add(new SearchItem
            {
                Drive = drive,
                ParentFileId = 0,
                FileId = rootId,
                Name = root,
                Size = -1,
                LastWriteTicks = rootTicks,
                IsDirectory = true
            });
            q.Enqueue(new ScanWorkItem { Drive = drive, FolderId = rootId, FullPath = root });

            int fileCount = 0;
            while (q.Count > 0)
            {
                if (isCancelled != null && isCancelled()) return null;

                ScanWorkItem cur = q.Dequeue();
                List<FileRecord> flist;
                List<FolderNode> slist;
                if (!EnumerateDirectoryOnce(drive, cur.FolderId, cur.FullPath, normalizedExcludes, out flist, out slist))
                    continue;

                FolderNode curNode;
                bool curHidden = folders.TryGetValue(new VolumeFileKey(drive, cur.FolderId), out curNode) && curNode.IsHidden;

                for (int i = 0; i < flist.Count; i++)
                {
                    FileRecord fr = flist[i];
                    items.Add(new SearchItem
                    {
                        Drive = drive,
                        ParentFileId = cur.FolderId,
                        FileId = fr.FileId,
                        Name = fr.Name,
                        Size = fr.Size,
                        LastWriteTicks = fr.LastWriteTicks,
                        IsDirectory = false,
                        IsHidden = curHidden || fr.IsHidden
                    });
                    fileCount++;
                }

                bool slash = cur.FullPath.EndsWith("\\");
                for (int i = 0; i < slist.Count; i++)
                {
                    FolderNode sub = slist[i];
                    if (folders.ContainsKey(sub.Key)) continue;
                    string subPath = slash ? (cur.FullPath + sub.Name) : (cur.FullPath + "\\" + sub.Name);
                    sub.CachedPath = subPath;
                    sub.IsHidden = curHidden || sub.IsHidden;
                    folders[sub.Key] = sub;
                    items.Add(new SearchItem
                    {
                        Drive = drive,
                        ParentFileId = cur.FolderId,
                        FileId = sub.Key.FileId,
                        Name = sub.Name,
                        Size = -1,
                        LastWriteTicks = sub.LastWriteTicks,
                        IsDirectory = true,
                        IsHidden = sub.IsHidden
                    });
                    q.Enqueue(new ScanWorkItem { Drive = drive, FolderId = sub.Key.FileId, FullPath = subPath });
                }
            }

            if (isCancelled != null && isCancelled()) return null;

            return new SearchSnapshot
            {
                Items = items.ToArray(),
                FolderCount = folders.Count,
                FileCount = fileCount,
                LastIndexTimeTicks = DateTime.Now.Ticks,
                Folders = folders
            };
        }

        /// <summary>
        /// 動作 2：免權限 USN 增量追補（啟動追補與定時輪詢共用同一函式）。
        /// </summary>
        public static UsnSyncOutcome SyncAllVolumes(AppSettings settings, IndexStore store)
        {
            Dictionary<char, VolumeUsnState> vols = store.CloneVolumeStates();
            if (vols.Count == 0) return UsnSyncOutcome.NoChange;

            List<string> excludes = settings.GetNormalizedExcludePaths();
            bool anyUpdated = false;
            bool anyUsnAvailable = false;

            foreach (KeyValuePair<char, VolumeUsnState> kv in vols)
            {
                VolumeUsnState vs = kv.Value;
                if (!vs.UsnAvailable) continue;
                anyUsnAvailable = true;

                UsnSyncOutcome res = SyncSingleVolume(vs, excludes, store);
                if (res == UsnSyncOutcome.NeedsFullRescan)
                    return UsnSyncOutcome.NeedsFullRescan;
                if (res == UsnSyncOutcome.Updated)
                    anyUpdated = true;
            }

            if (anyUpdated)
                store.CommitSnapshot();

            if (!anyUsnAvailable) return UsnSyncOutcome.UsnUnavailable;
            return anyUpdated ? UsnSyncOutcome.Updated : UsnSyncOutcome.NoChange;
        }

        private static UsnSyncOutcome SyncSingleVolume(
            VolumeUsnState savedState,
            List<string> normalizedExcludes,
            IndexStore store)
        {
            char drive = savedState.Drive;
            IntPtr hVol = CreateFileW(
                @"\\.\" + drive + ":",
                FILE_TRAVERSE,
                FILE_SHARE_ALL,
                IntPtr.Zero,
                OPEN_EXISTING,
                0,
                IntPtr.Zero);

            if (hVol == INVALID_HANDLE_VALUE) return UsnSyncOutcome.UsnUnavailable;

            try
            {
                // 先查詢目前 USN Journal 邊界，檢查是否過期或重建
                USN_JOURNAL_DATA_V0 currentJd;
                if (!TryQueryUsnJournal(hVol, out currentJd))
                    return UsnSyncOutcome.UsnUnavailable;

                if (currentJd.UsnJournalID != savedState.UsnJournalId || savedState.NextUsn < currentJd.FirstUsn)
                    return UsnSyncOutcome.NeedsFullRescan;

                if (savedState.NextUsn >= currentJd.NextUsn)
                    return UsnSyncOutcome.NoChange;

                HashSet<ulong> dirtyParents = new HashSet<ulong>();
                HashSet<ulong> movedFolderIds = new HashSet<ulong>();

                long cursorUsn = savedState.NextUsn;
                int inSize = Marshal.SizeOf(typeof(READ_USN_JOURNAL_DATA_V0));
                IntPtr inBuf = Marshal.AllocHGlobal(inSize);
                const int OutBufSize = 65536;
                IntPtr outBuf = Marshal.AllocHGlobal(OutBufSize);

                try
                {
                    while (true)
                    {
                        READ_USN_JOURNAL_DATA_V0 req = new READ_USN_JOURNAL_DATA_V0
                        {
                            StartUsn = cursorUsn,
                            ReasonMask = 0xFFFFFFFFu,
                            ReturnOnlyOnClose = 0,
                            Timeout = 0,
                            BytesToWaitFor = 0,
                            UsnJournalID = savedState.UsnJournalId
                        };
                        Marshal.StructureToPtr(req, inBuf, false);

                        uint bytesReturned;
                        if (!DeviceIoControl(hVol, FSCTL_READ_UNPRIVILEGED_USN_JOURNAL, inBuf, (uint)inSize, outBuf, (uint)OutBufSize, out bytesReturned, IntPtr.Zero))
                        {
                            int err = Marshal.GetLastWin32Error();
                            if (err == ERROR_JOURNAL_ENTRY_DELETED || err == ERROR_JOURNAL_DELETE_IN_PROGRESS)
                                return UsnSyncOutcome.NeedsFullRescan;
                            break;
                        }

                        if (bytesReturned < 8) break;
                        long nextUsn = Marshal.ReadInt64(outBuf, 0);

                        if (bytesReturned == 8)
                        {
                            cursorUsn = nextUsn;
                            break;
                        }

                        int pos = 8;
                        while (pos + 4 <= (int)bytesReturned)
                        {
                            IntPtr rec = IntPtr.Add(outBuf, pos);
                            int recLen = Marshal.ReadInt32(rec, 0);
                            if (recLen <= 0 || pos + recLen > (int)bytesReturned) break;

                            // 使用 READ_USN_JOURNAL_DATA_V0 只會回傳 NTFS V2 記錄
                            ushort majorVer = (ushort)Marshal.ReadInt16(rec, 4);
                            if (majorVer == 2 && recLen >= 60)
                            {
                                ulong fileRef = (ulong)Marshal.ReadInt64(rec, 8);
                                ulong parentRef = (ulong)Marshal.ReadInt64(rec, 16);
                                uint reason = (uint)Marshal.ReadInt32(rec, 40);
                                uint attrs = (uint)Marshal.ReadInt32(rec, 52);

                                if (parentRef != 0)
                                    dirtyParents.Add(parentRef);

                                if ((attrs & FILE_ATTRIBUTE_DIRECTORY) != 0 && (reason & USN_REASON_RENAME_NEW_NAME) != 0 && fileRef != 0)
                                    movedFolderIds.Add(fileRef);
                            }

                            pos += recLen;
                        }

                        if (nextUsn <= cursorUsn) break;
                        cursorUsn = nextUsn;
                    }
                }
                finally
                {
                    Marshal.FreeHGlobal(inBuf);
                    Marshal.FreeHGlobal(outBuf);
                }

                // 檢查有多少變動資料夾落在使用者的索引範圍內
                bool anyIndexedFolderChanged = false;
                List<FolderNode> newlyDiscovered = new List<FolderNode>();

                foreach (ulong parentId in dirtyParents)
                {
                    VolumeFileKey pk = new VolumeFileKey(drive, parentId);
                    string folderPath = store.GetFolderFullPath(pk);
                    if (string.IsNullOrEmpty(folderPath)) continue;
                    if (IsExcludedPath(folderPath, normalizedExcludes)) continue;

                    List<FileRecord> flist;
                    List<FolderNode> slist;
                    if (EnumerateDirectoryOnce(drive, parentId, folderPath, normalizedExcludes, out flist, out slist))
                    {
                        List<FolderNode> added = store.UpdateFolderChildren(pk, flist, slist, movedFolderIds);
                        if (added.Count > 0) newlyDiscovered.AddRange(added);
                        anyIndexedFolderChanged = true;
                    }
                }

                // 若發現全新的子資料夾（例如離線解壓縮／複製整個資料夾樹），對它做一次遞迴掃描
                if (newlyDiscovered.Count > 0)
                {
                    Dictionary<VolumeFileKey, FolderNode> subFolders = new Dictionary<VolumeFileKey, FolderNode>();
                    Dictionary<VolumeFileKey, List<FileRecord>> subFiles = new Dictionary<VolumeFileKey, List<FileRecord>>();
                    for (int i = 0; i < newlyDiscovered.Count; i++)
                    {
                        FolderNode nf = newlyDiscovered[i];
                        string nfPath = store.GetFolderFullPath(nf.Key);
                        if (string.IsNullOrEmpty(nfPath) || IsExcludedPath(nfPath, normalizedExcludes)) continue;
                        ScanSubtree(drive, nf, nfPath, normalizedExcludes, subFolders, subFiles);
                    }
                    store.MergeScannedSubtree(subFolders, subFiles);
                }

                savedState.NextUsn = cursorUsn;
                store.SetVolumeState(savedState, anyIndexedFolderChanged);

                return anyIndexedFolderChanged ? UsnSyncOutcome.Updated : UsnSyncOutcome.NoChange;
            }
            finally
            {
                CloseHandle(hVol);
            }
        }
    }
}
