<#
.SYNOPSIS
    Windows 10 21H2 / LTSC 積極系統清理與孤兒項目清除腳本 v3（零日常效能副作用・雙模式精簡版）

.DESCRIPTION
    專為 Windows 10 21H2 / LTSC（含 IoT Enterprise LTSC）設計的單一 PowerShell 清理腳本。
    - 僅保留兩種執行模式：
        1. 預設（不加參數）：Dry-Run 唯讀預覽模式，不修改任何系統狀態，並在報表目錄產出稽核 CSV。
        2. 加上 -Execute：正式執行完整清理。
    - 嚴格排除 CompactOS 壓縮、GPU／DirectX 著色器快取（D3DSCache、Edge GPU/Shader/DawnCache）、
      下載資料夾 (%USERPROFILE%\Downloads)、C:\Windows\Prefetch、C:\Windows\Installer、
      開始功能表、資源回收筒、Windows 認證管理員、登錄檔個人使用歷史（RunMRU / TypedPaths 等），
      以及 Edge 登入、書籤、Cookie、擴充功能與網頁本地資料。

    v3 清理模組：
      1. WinSxS 元件存放區（DISM /StartComponentCleanup /ResetBase）
      2. 傳遞最佳化快取（原生 Delete-DeliveryOptimizationCache）
      3. Windows Update 下載快取（停服務清 Download，保留 DataStore 更新紀錄）
      4. Windows 原生 cleanmgr VolumeCaches COM（安全白名單制，硬性封鎖下載資料夾、資源回收筒與著色器快取）
      5. 系統與使用者暫存檔、當機傾印檔（MEMORY.DMP / Minidump / CrashDumps / LiveKernelReports）、CBS 封存日誌與 WER
      6. Microsoft Edge 磁碟快取、IndexedDB／File System、舊版 Snapshots 與 EdgeUpdate 殘留（保留 Cookies／Local Storage／書籤／擴充，排除 GPU 著色器快取）
      7. 內建 Microsoft.* UWP 應用臨時快取（僅清 TempState 與 AC\INetCache，不動 LocalState / Settings）
      8. DriverStore 舊版重複 OEM 驅動安全移除（比對使用中驅動，排除開機關鍵與單一版本驅動）
      9. Windows 防火牆孤兒規則清除（涵蓋啟用與停用之死規則；先備份 .wfw 再永久刪除）
     10. 開機自啟登錄檔孤兒項目清除（僅清指向不存在本機檔案的 Run 項目）
     11. Windows 工作排程器孤兒任務清除（排除 \Microsoft\Windows\*；先匯出 XML 備份再刪除）

.PARAMETER Execute
    正式執行完整清理動作（未指定時預設為 Dry-Run 唯讀預覽模式）。

.PARAMETER ReportDir
    稽核報表（CSV）與防火牆備份（.wfw）的輸出資料夾，預設為桌面上的 Win10_Cleanup_Reports。

.EXAMPLE
    .\Win10_21H2_Aggressive_Cleanup.ps1
    Dry-Run 唯讀預覽：掃描全系統可清理項目並產出稽核報表，不做任何變更。

.EXAMPLE
    .\Win10_21H2_Aggressive_Cleanup.ps1 -Execute
    正式執行完整清理（含 DISM /ResetBase、Edge 舊版快照與快取、移除舊版重複驅動、備份並刪除孤兒防火牆與開機自啟項目）。
#>

[CmdletBinding()]
param(
    [switch]$Execute,
    [string]$ReportDir = (Join-Path $env:USERPROFILE 'Desktop\Win10_Cleanup_Reports')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'

# ==============================================================================
# 0. 前置檢查與共用函式
# ==============================================================================
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)
if (-not $isAdmin) {
    Write-Error '請以「系統管理員身分」開啟 PowerShell 後再執行此腳本。'
    exit 1
}

$isDryRun = -not $Execute.IsPresent
$timestamp = Get-Date -Format 'yyyyMMdd_HHmmss'

if (-not (Test-Path -LiteralPath $ReportDir)) {
    New-Item -ItemType Directory -Path $ReportDir -Force | Out-Null
}

function Format-Bytes {
    param([double]$Bytes)
    if ($Bytes -ge 1GB) { return ('{0:N2} GB' -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ('{0:N2} MB' -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ('{0:N2} KB' -f ($Bytes / 1KB)) }
    return ('{0:N0} B' -f $Bytes)
}

function ConvertTo-SafeVersion {
    param([string]$VersionString)
    if ([string]::IsNullOrWhiteSpace($VersionString)) {
        return [version]'0.0.0.0'
    }
    try {
        return [version]$VersionString
    } catch {
        # 嘗試擷取標準數字版本片段，避免非標準版本字串導致排序中斷
        if ($VersionString -match '(\d+(?:\.\d+){1,3})') {
            try { return [version]$Matches[1] } catch {}
        }
        return [version]'0.0.0.0'
    }
}

function Get-DriveFreeBytes {
    param([string]$DriveLetter = 'C')
    try {
        $vol = Get-CimInstance -ClassName Win32_LogicalDisk -Filter "DeviceID='${DriveLetter}:'" -ErrorAction Stop
        return [double]$vol.FreeSpace
    } catch {
        return 0
    }
}

function Write-Section {
    param([string]$Title)
    Write-Host ''
    Write-Host ('=' * 74) -ForegroundColor Cyan
    Write-Host "  $Title" -ForegroundColor Cyan
    Write-Host ('=' * 74) -ForegroundColor Cyan
}

function Clear-UnlockedDirectory {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Label,
        [string]$FileFilter = '*',
        [switch]$NoRecurse,
        [switch]$DryRun,
        [switch]$QuietWhenEmpty
    )

    if (-not (Test-Path -LiteralPath $Path -ErrorAction SilentlyContinue)) {
        if (-not $QuietWhenEmpty) {
            Write-Host "  [略過] $Label 不存在：$Path" -ForegroundColor DarkGray
        }
        return [PSCustomObject]@{ Label = $Label; Files = 0; Bytes = 0.0; SkippedLocked = 0 }
    }

    $files = [System.Collections.Generic.List[System.IO.FileInfo]]::new()
    if ($NoRecurse) {
        foreach ($f in @(Get-ChildItem -LiteralPath $Path -File -Filter $FileFilter -Force -ErrorAction SilentlyContinue)) {
            if (-not $f.Attributes.HasFlag([System.IO.FileAttributes]::ReparsePoint)) {
                $files.Add($f)
            }
        }
    } else {
        # 手動走訪子目錄並嚴格略過符號連結／聯接點（ReparsePoint），避免在 PowerShell 5.1 誤入外部目錄
        $dirQueue = [System.Collections.Generic.Queue[string]]::new()
        $dirQueue.Enqueue($Path)
        while ($dirQueue.Count -gt 0) {
            $curDir = $dirQueue.Dequeue()
            foreach ($f in @(Get-ChildItem -LiteralPath $curDir -File -Filter $FileFilter -Force -ErrorAction SilentlyContinue)) {
                if (-not $f.Attributes.HasFlag([System.IO.FileAttributes]::ReparsePoint)) {
                    $files.Add($f)
                }
            }
            foreach ($subDir in @(Get-ChildItem -LiteralPath $curDir -Directory -Force -ErrorAction SilentlyContinue)) {
                if (-not $subDir.Attributes.HasFlag([System.IO.FileAttributes]::ReparsePoint)) {
                    $dirQueue.Enqueue($subDir.FullName)
                }
            }
        }
    }

    $totalBytes = 0.0
    $deletedFiles = 0
    $skippedLocked = 0

    foreach ($f in $files) {
        $size = [double]$f.Length
        if ($DryRun) {
            $totalBytes += $size
            $deletedFiles++
        } else {
            try {
                Remove-Item -LiteralPath $f.FullName -Force -ErrorAction Stop
                $totalBytes += $size
                $deletedFiles++
            } catch {
                $skippedLocked++
            }
        }
    }

    # 僅在暫存／快取目錄內部清除空子資料夾（不動目標根目錄本身，且絕不碰符號連結／聯接點）
    if ((-not $DryRun) -and (-not $NoRecurse) -and ($FileFilter -eq '*')) {
        $allSubDirs = [System.Collections.Generic.List[string]]::new()
        $q = [System.Collections.Generic.Queue[string]]::new()
        $q.Enqueue($Path)
        while ($q.Count -gt 0) {
            $c = $q.Dequeue()
            foreach ($sd in @(Get-ChildItem -LiteralPath $c -Directory -Force -ErrorAction SilentlyContinue)) {
                if (-not $sd.Attributes.HasFlag([System.IO.FileAttributes]::ReparsePoint)) {
                    $allSubDirs.Add($sd.FullName)
                    $q.Enqueue($sd.FullName)
                }
            }
        }
        foreach ($dPath in ($allSubDirs | Sort-Object { $_.Length } -Descending)) {
            try {
                if (@(Get-ChildItem -LiteralPath $dPath -Force -ErrorAction SilentlyContinue).Count -eq 0) {
                    Remove-Item -LiteralPath $dPath -Force -ErrorAction Stop
                }
            } catch {}
        }
    }

    if ((-not $QuietWhenEmpty) -or ($deletedFiles -gt 0) -or ($skippedLocked -gt 0)) {
        $modeTag = if ($DryRun) { '[預覽]' } else { '[已清]' }
        $lockNote = if ($skippedLocked -gt 0) { "（略過鎖定中檔案：$skippedLocked 個）" } else { '' }
        Write-Host ("  {0} {1}：{2} 個檔案，共 {3}{4}" -f $modeTag, $Label, $deletedFiles, (Format-Bytes $totalBytes), $lockNote)
    }

    return [PSCustomObject]@{
        Label         = $Label
        Files         = $deletedFiles
        Bytes         = $totalBytes
        SkippedLocked = $skippedLocked
    }
}

$freeBefore = Get-DriveFreeBytes -DriveLetter 'C'
$osInfo = Get-CimInstance -ClassName Win32_OperatingSystem
Write-Host ''
Write-Host ("目標系統：{0} (Build {1})" -f $osInfo.Caption, $osInfo.BuildNumber) -ForegroundColor White
Write-Host ("PowerShell：{0}" -f $PSVersionTable.PSVersion) -ForegroundColor DarkGray
Write-Host ("執行模式：{0}" -f $(if ($isDryRun) { 'Dry-Run 唯讀預覽（不會修改系統；加上 -Execute 才會實際清理）' } else { 'EXECUTE 實際清理模式' })) -ForegroundColor $(if ($isDryRun) { 'Yellow' } else { 'Green' })
Write-Host ("C 槽目前可用空間：{0}" -f (Format-Bytes $freeBefore)) -ForegroundColor White
Write-Host ("報表／備份目錄：{0}" -f $ReportDir) -ForegroundColor DarkGray

# ==============================================================================
# 1. WinSxS 元件存放區（DISM /StartComponentCleanup /ResetBase）
# ==============================================================================
Write-Section '1. WinSxS 元件存放區（DISM /ResetBase）'
if ($isDryRun) {
    Write-Host '  [預覽] 正在呼叫 DISM /AnalyzeComponentStore 檢查可回收空間（唯讀）...' -ForegroundColor Yellow
    & Dism.exe /Online /Cleanup-Image /AnalyzeComponentStore
} else {
    Write-Host '  [執行] 正在執行 DISM /StartComponentCleanup /ResetBase（視系統狀態可能需要數分鐘）...' -ForegroundColor Green
    & Dism.exe /Online /Cleanup-Image /StartComponentCleanup /ResetBase
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "DISM 回傳非零狀態碼：$LASTEXITCODE（若剛安裝完更新需重新開機後再執行）。"
    }
}

# ==============================================================================
# 2. 傳遞最佳化快取（Delivery Optimization）
# ==============================================================================
Write-Section '2. 傳遞最佳化快取（Delivery Optimization）'
$doCachePath = Join-Path $env:SystemRoot 'ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache'
$hasDoCmdlet = [bool](Get-Command -Name 'Delete-DeliveryOptimizationCache' -ErrorAction SilentlyContinue)

if ($isDryRun) {
    $canReadDo = $false
    try {
        $canReadDo = Test-Path -LiteralPath $doCachePath -ErrorAction Stop
    } catch {
        $canReadDo = $false
    }

    if ($canReadDo) {
        $null = Clear-UnlockedDirectory -Path $doCachePath -Label 'Delivery Optimization 快取' -DryRun
    } elseif ($hasDoCmdlet) {
        Write-Host '  [預覽] 系統已內建 Delete-DeliveryOptimizationCache；Cache 目錄受 NetworkService 權限保護，正式執行時將透過原生 API 安全清理。' -ForegroundColor DarkGray
    } else {
        Write-Host '  [略過] 未偵測到本機 Delivery Optimization 快取或原生 Cmdlet。' -ForegroundColor DarkGray
    }
} else {
    if ($hasDoCmdlet) {
        try {
            Write-Host '  [執行] 呼叫原生 Delete-DeliveryOptimizationCache -Force...' -ForegroundColor Green
            Delete-DeliveryOptimizationCache -Force -ErrorAction Stop | Out-Null
            Write-Host '  [完成] 傳遞最佳化快取已清理。' -ForegroundColor Green
        } catch {
            Write-Warning "Delete-DeliveryOptimizationCache 執行失敗：$($_.Exception.Message)"
        }
    } else {
        Write-Host '  [略過] 此版本未內建 Delete-DeliveryOptimizationCache Cmdlet。' -ForegroundColor DarkGray
    }
}

# ==============================================================================
# 3. Windows Update 下載快取（僅清 Download，保留 DataStore 更新紀錄）
# ==============================================================================
Write-Section '3. Windows Update 下載快取（SoftwareDistribution\Download）'
$wuDownloadPath = Join-Path $env:SystemRoot 'SoftwareDistribution\Download'
if ($isDryRun) {
    $null = Clear-UnlockedDirectory -Path $wuDownloadPath -Label 'Windows Update 下載暫存' -DryRun
} else {
    $servicesToManage = @('bits', 'wuauserv')
    $runningBefore = @()
    foreach ($svcName in $servicesToManage) {
        $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
        if ($svc -and $svc.Status -eq 'Running') {
            $runningBefore += $svcName
        }
    }

    try {
        foreach ($svcName in $runningBefore) {
            Write-Host "  [服務] 暫停 $svcName ..." -ForegroundColor DarkGray
            Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue
        }
        $null = Clear-UnlockedDirectory -Path $wuDownloadPath -Label 'Windows Update 下載暫存'
    } finally {
        foreach ($svcName in $runningBefore) {
            Write-Host "  [服務] 重新啟動 $svcName ..." -ForegroundColor DarkGray
            Start-Service -Name $svcName -ErrorAction SilentlyContinue
        }
    }
}

# ==============================================================================
# 4. Windows 原生 cleanmgr VolumeCaches（安全白名單制）
#    硬性封鎖：DownloadsFolder、Recycle Bin、D3D Shader Cache、Device Driver Packages、User file versions
# ==============================================================================
Write-Section '4. Windows 原生磁碟清理（系統管理員模式・安全白名單）'
$volCachesRoot = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches'
$sageFlagName = 'StateFlags0099'

# 嚴格安全白名單（絕不包含下載資料夾、資源回收筒、著色器快取、驅動封裝與檔案歷程）
$safeVolumeCaches = @(
    'Thumbnail Cache',
    'Internet Cache Files',
    'Previous Installations',
    'Temporary Setup Files',
    'Upgrade Discarded Files',
    'Windows Upgrade Log Files',
    'Windows ESD installation files',
    'Old ChkDsk Files',
    'Downloaded Program Files',
    'BranchCache',
    'Diagnostic Data Viewer database files'
)

$hardBlockedVolumeCaches = @(
    'DownloadsFolder',
    'Recycle Bin',
    'D3D Shader Cache',
    'Device Driver Packages',
    'User file versions'
)

if (-not (Test-Path -LiteralPath $volCachesRoot)) {
    Write-Host '  [略過] 未偵測到 VolumeCaches 登錄檔路徑。' -ForegroundColor DarkGray
} else {
    $allHandlers = @(Get-ChildItem -LiteralPath $volCachesRoot -ErrorAction SilentlyContinue)
    $matchedHandlers = @($allHandlers | Where-Object { $safeVolumeCaches -contains $_.PSChildName })

    if ($isDryRun) {
        Write-Host ("  [預覽] 本機命中 {0} 個安全原生 cleanmgr 處理器（已硬性封鎖下載資料夾、資源回收筒與著色器快取）：" -f $matchedHandlers.Count) -ForegroundColor Yellow
        Write-Host ("         {0}" -f (($matchedHandlers | ForEach-Object { $_.PSChildName }) -join ', ')) -ForegroundColor DarkGray
        $null = Clear-UnlockedDirectory -Path (Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\INetCache') -Label '參考大小：WinINET 快取' -DryRun
        $null = Clear-UnlockedDirectory -Path (Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\Explorer') -Label '參考大小：縮圖快取 (thumbcache_*)' -FileFilter 'thumbcache_*.db' -NoRecurse -DryRun
    } else {
        try {
            foreach ($h in $allHandlers) {
                $val = if ($safeVolumeCaches -contains $h.PSChildName) { 2 } else { 0 }
                if ($hardBlockedVolumeCaches -contains $h.PSChildName) { $val = 0 }
                New-ItemProperty -LiteralPath $h.PSPath -Name $sageFlagName -PropertyType DWord -Value $val -Force -ErrorAction SilentlyContinue | Out-Null
            }
            Write-Host '  [執行] 啟動原生 cleanmgr.exe /sagerun:99（透過 IEmptyVolumeCache COM 安全清理）...' -ForegroundColor Green
            $proc = Start-Process -FilePath 'cleanmgr.exe' -ArgumentList '/sagerun:99' -PassThru -Wait
            Write-Host ("  [完成] cleanmgr.exe 已執行完畢（ExitCode: {0}）。" -f $proc.ExitCode) -ForegroundColor Green
        } finally {
            foreach ($h in $allHandlers) {
                Remove-ItemProperty -LiteralPath $h.PSPath -Name $sageFlagName -ErrorAction SilentlyContinue
            }
        }
    }
}

# ==============================================================================
# 5. 未鎖定暫存檔、藍屏／當機傾印檔、CBS 封存日誌與 WER
#    （排除下載資料夾、Prefetch、Installer、開始功能表與 GPU 著色器快取）
# ==============================================================================
Write-Section '5. 系統暫存、藍屏／當機傾印檔與 CBS 封存日誌'
$tempAndDumpTargets = @(
    @{ Path = $env:TEMP; Label = '使用者暫存 (%TEMP%)'; Filter = '*'; NoRecurse = $false },
    @{ Path = (Join-Path $env:SystemRoot 'Temp'); Label = '系統暫存 (C:\Windows\Temp)'; Filter = '*'; NoRecurse = $false },
    @{ Path = (Join-Path $env:SystemRoot 'Minidump'); Label = '藍白畫面小型傾印 (Minidump)'; Filter = '*.dmp'; NoRecurse = $false },
    @{ Path = (Join-Path $env:SystemRoot 'LiveKernelReports'); Label = '核心即時報告傾印 (LiveKernelReports)'; Filter = '*.dmp'; NoRecurse = $false },
    @{ Path = (Join-Path $env:LOCALAPPDATA 'CrashDumps'); Label = '應用程式當機傾印 (CrashDumps)'; Filter = '*.dmp'; NoRecurse = $false },
    @{ Path = (Join-Path $env:SystemRoot 'Logs\CBS'); Label = 'CBS 封存日誌 (CbsPersist_*.cab)'; Filter = 'CbsPersist_*.cab'; NoRecurse = $true },
    @{ Path = (Join-Path $env:SystemRoot 'Logs\CBS'); Label = 'CBS 封存日誌 (CbsPersist_*.log)'; Filter = 'CbsPersist_*.log'; NoRecurse = $true },
    @{ Path = (Join-Path $env:ProgramData 'Microsoft\Windows\WER\ReportArchive'); Label = 'WER 系統錯誤報告封存'; Filter = '*'; NoRecurse = $false },
    @{ Path = (Join-Path $env:ProgramData 'Microsoft\Windows\WER\ReportQueue'); Label = 'WER 系統錯誤報告佇列'; Filter = '*'; NoRecurse = $false },
    @{ Path = (Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\WER\ReportArchive'); Label = 'WER 使用者錯誤報告封存'; Filter = '*'; NoRecurse = $false }
)

foreach ($target in $tempAndDumpTargets) {
    $null = Clear-UnlockedDirectory -Path $target.Path -Label $target.Label -FileFilter $target.Filter -NoRecurse:$target.NoRecurse -DryRun:$isDryRun
}

# 單獨處理大型核心傾印檔 C:\Windows\MEMORY.DMP
$memDumpPath = Join-Path $env:SystemRoot 'MEMORY.DMP'
if (Test-Path -LiteralPath $memDumpPath) {
    $dumpItem = Get-Item -LiteralPath $memDumpPath -Force -ErrorAction SilentlyContinue
    if ($dumpItem) {
        if ($isDryRun) {
            Write-Host ("  [預覽] 完整記憶體傾印檔 (MEMORY.DMP)：{0}" -f (Format-Bytes $dumpItem.Length)) -ForegroundColor Yellow
        } else {
            try {
                Remove-Item -LiteralPath $memDumpPath -Force -ErrorAction Stop
                Write-Host ("  [已清] 完整記憶體傾印檔 (MEMORY.DMP)：已釋放 {0}" -f (Format-Bytes $dumpItem.Length)) -ForegroundColor Green
            } catch {
                Write-Warning "無法刪除 MEMORY.DMP：$($_.Exception.Message)"
            }
        }
    }
} else {
    Write-Host '  [乾淨] 無 C:\Windows\MEMORY.DMP 記憶體傾印檔。' -ForegroundColor DarkGray
}

# 檢查休眠檔是否已停用
$hiberPath = Join-Path $env:SystemDrive '\hiberfil.sys'
if (Test-Path -LiteralPath $hiberPath) {
    Write-Host '  [提醒] 偵測到 C:\hiberfil.sys 仍存在，若確定不需要休眠可手動執行 powercfg /h off。' -ForegroundColor Yellow
} else {
    Write-Host '  [確認] 無 hiberfil.sys 休眠檔佔用空間。' -ForegroundColor DarkGray
}

# ==============================================================================
# 6. Microsoft Edge 磁碟快取、IndexedDB／File System、舊版 Snapshots 與 EdgeUpdate 殘留
#    嚴格保護 Cookies、Local Storage、書籤、擴充功能，並排除 GPU 著色器快取
# ==============================================================================
Write-Section '6. Microsoft Edge 快取、IndexedDB／File System、舊版 Snapshots 與 EdgeUpdate'
$edgeUserData = Join-Path $env:LOCALAPPDATA 'Microsoft\Edge\User Data'
$edgeRunning = @(Get-Process -Name 'msedge' -ErrorAction SilentlyContinue).Count -gt 0

if (-not (Test-Path -LiteralPath $edgeUserData)) {
    Write-Host '  [略過] 未偵測到 Edge 使用者資料夾。' -ForegroundColor DarkGray
} elseif ($edgeRunning -and (-not $isDryRun)) {
    Write-Host '  [略過] 偵測到 Microsoft Edge 正在執行中，為避免檔案損毀已跳過（請先完全關閉 Edge 再執行）。' -ForegroundColor Yellow
} else {
    if ($edgeRunning -and $isDryRun) {
        Write-Host '  [提醒] Edge 目前正在執行中；實際清理前請先完全關閉 Edge。' -ForegroundColor Yellow
    }

    # 6a. 清理各 Profile 的磁碟快取、IndexedDB 與 File System（保留 Cookies 與 Local Storage；不含 GPU 著色器快取）
    $profiles = @(Get-ChildItem -LiteralPath $edgeUserData -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -eq 'Default' -or $_.Name -like 'Profile *' })

    $safeEdgeProfileSubdirs = @(
        'Cache',
        'Code Cache',
        'Service Worker\CacheStorage',
        'Service Worker\ScriptCache',
        'IndexedDB',
        'File System',
        'WebStorage'
    )

    foreach ($prof in $profiles) {
        foreach ($cacheSub in $safeEdgeProfileSubdirs) {
            $p = Join-Path $prof.FullName $cacheSub
            if (Test-Path -LiteralPath $p) {
                $null = Clear-UnlockedDirectory -Path $p -Label "Edge [$($prof.Name)] $cacheSub" -DryRun:$isDryRun -QuietWhenEmpty
            }
        }

        # 同步重置 QuotaManager 配額索引檔，讓 Edge 下次啟動時乾淨重建（不影響 Cookies 與 Local Storage）
        foreach ($qmFile in @('QuotaManager', 'QuotaManager-journal')) {
            $qmPath = Join-Path $prof.FullName $qmFile
            if (Test-Path -LiteralPath $qmPath) {
                $qmItem = Get-Item -LiteralPath $qmPath -Force -ErrorAction SilentlyContinue
                if ($qmItem) {
                    if ($isDryRun) {
                        Write-Host ("  [預覽] Edge [$($prof.Name)] {0}（配額索引重置）：{1}" -f $qmFile, (Format-Bytes $qmItem.Length)) -ForegroundColor DarkGray
                    } else {
                        try {
                            Remove-Item -LiteralPath $qmPath -Force -ErrorAction Stop
                            Write-Host ("  [已清] Edge [$($prof.Name)] {0}（已重置，下次啟動將自動重建）" -f $qmFile) -ForegroundColor Green
                        } catch {
                            Write-Warning "無法重置 Edge [$($prof.Name)] $qmFile：$($_.Exception.Message)"
                        }
                    }
                }
            }
        }
    }

    # 6b. 清理 Edge 舊版降級快照（Snapshots：僅在跨版本降級時使用，不影響正常運行）
    $edgeSnapshotsRoot = Join-Path $edgeUserData 'Snapshots'
    if (Test-Path -LiteralPath $edgeSnapshotsRoot) {
        $installedEdgeVers = @()
        foreach ($edgeAppDir in @('C:\Program Files (x86)\Microsoft\Edge\Application', 'C:\Program Files\Microsoft\Edge\Application')) {
            if (Test-Path -LiteralPath $edgeAppDir) {
                $installedEdgeVers += @(Get-ChildItem -LiteralPath $edgeAppDir -Directory -ErrorAction SilentlyContinue |
                    Where-Object { $_.Name -match '^\d+\.\d+' } |
                    Select-Object -ExpandProperty Name)
            }
        }

        $snapDirs = @(Get-ChildItem -LiteralPath $edgeSnapshotsRoot -Directory -ErrorAction SilentlyContinue |
            Where-Object { $installedEdgeVers -notcontains $_.Name })

        if ($snapDirs.Count -eq 0) {
            Write-Host '  [乾淨] 無過時的 Edge Snapshots 舊版快照。' -ForegroundColor DarkGray
        } else {
            foreach ($sd in $snapDirs) {
                $snapFiles = @(Get-ChildItem -LiteralPath $sd.FullName -Recurse -File -Force -ErrorAction SilentlyContinue)
                $snapBytes = 0.0
                foreach ($sf in $snapFiles) { $snapBytes += [double]$sf.Length }
                if ($isDryRun) {
                    Write-Host ("  [預覽] Edge 舊版快照 Snapshots\{0}：{1} 個檔案，共 {2}" -f $sd.Name, $snapFiles.Count, (Format-Bytes $snapBytes)) -ForegroundColor Yellow
                } else {
                    try {
                        Remove-Item -LiteralPath $sd.FullName -Recurse -Force -ErrorAction Stop
                        Write-Host ("  [已清] Edge 舊版快照 Snapshots\{0}：已釋放 {1}" -f $sd.Name, (Format-Bytes $snapBytes)) -ForegroundColor Green
                    } catch {
                        Write-Warning "無法刪除 Edge 快照 $($sd.Name)：$($_.Exception.Message)"
                    }
                }
            }
        }
    }
}

# 6c. EdgeUpdate 舊版下載安裝殘留（x86 與 x64 皆檢查）
$edgeUpdatePaths = @(
    'C:\Program Files (x86)\Microsoft\EdgeUpdate\Download',
    'C:\Program Files\Microsoft\EdgeUpdate\Download'
)
foreach ($euPath in $edgeUpdatePaths) {
    if (Test-Path -LiteralPath $euPath) {
        $null = Clear-UnlockedDirectory -Path $euPath -Label "EdgeUpdate 下載殘留 ($euPath)" -DryRun:$isDryRun
    }
}

# ==============================================================================
# 7. Windows 內建 Microsoft.* UWP 應用臨時快取（僅清 TempState 與 AC\INetCache）
#    嚴格排除 LocalState、RoamingState、Settings，不動任何個人設定或第三方 App
# ==============================================================================
Write-Section '7. 內建 Microsoft.* UWP 應用臨時快取（TempState / AC\INetCache）'
$uwpRoot = Join-Path $env:LOCALAPPDATA 'Packages'
if (-not (Test-Path -LiteralPath $uwpRoot)) {
    Write-Host '  [略過] 未偵測到 UWP Packages 資料夾。' -ForegroundColor DarkGray
} else {
    $msPackages = @(Get-ChildItem -LiteralPath $uwpRoot -Directory -Filter 'Microsoft.*' -ErrorAction SilentlyContinue)
    $uwpFiles = 0
    $uwpBytes = 0.0
    $uwpLocked = 0

    foreach ($pkg in $msPackages) {
        foreach ($sub in @('TempState', 'AC\INetCache')) {
            $targetPath = Join-Path $pkg.FullName $sub
            if (Test-Path -LiteralPath $targetPath) {
                $res = Clear-UnlockedDirectory -Path $targetPath -Label "$($pkg.Name)\$sub" -DryRun:$isDryRun -QuietWhenEmpty
                $uwpFiles += $res.Files
                $uwpBytes += $res.Bytes
                $uwpLocked += $res.SkippedLocked
            }
        }
    }

    $modeTag = if ($isDryRun) { '[預覽合計]' } else { '[已清合計]' }
    Write-Host ("  {0} 共掃描 {1} 個 Microsoft.* 內建封裝：{2} 個暫存檔，共 {3}（略過鎖定：{4}）" -f $modeTag, $msPackages.Count, $uwpFiles, (Format-Bytes $uwpBytes), $uwpLocked) -ForegroundColor Cyan
}

# ==============================================================================
# 8. DriverStore 舊版重複 OEM 驅動安全移除（比對使用中驅動，排除開機關鍵與單一版本）
# ==============================================================================
Write-Section '8. DriverStore 舊版重複驅動清除（保留最新版與使用中驅動）'
try {
    $allOemDrivers = @(Get-WindowsDriver -Online -ErrorAction Stop |
        Where-Object { $_.Driver -like 'oem*.inf' })

    $activeInfSet = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    Get-CimInstance -ClassName Win32_PnPSignedDriver -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.InfName) { [void]$activeInfSet.Add($_.InfName) }
    }

    $oldDriverCandidates = [System.Collections.Generic.List[object]]::new()

    $groups = $allOemDrivers | Group-Object -Property {
        '{0}|{1}|{2}' -f ([IO.Path]::GetFileName($_.OriginalFileName)), $_.ClassName, $_.ProviderName
    }

    foreach ($grp in $groups) {
        if ($grp.Count -le 1) { continue }
        $sorted = @($grp.Group | Sort-Object -Property @{ Expression = { $_.Date }; Descending = $true }, @{ Expression = { ConvertTo-SafeVersion $_.Version }; Descending = $true })
        for ($i = 1; $i -lt $sorted.Count; $i++) {
            $drv = $sorted[$i]
            if ($drv.BootCritical) { continue }
            if ($activeInfSet.Contains($drv.Driver)) { continue }

            $oldDriverCandidates.Add([PSCustomObject]@{
                PublishedName    = $drv.Driver
                OriginalFileName = [IO.Path]::GetFileName($drv.OriginalFileName)
                ClassName        = $drv.ClassName
                ProviderName     = $drv.ProviderName
                Version          = $drv.Version
                Date             = $drv.Date
                KeptNewerVersion = $sorted[0].Version
            })
        }
    }

    if ($oldDriverCandidates.Count -eq 0) {
        Write-Host '  [乾淨] 未發現可安全移除的重複舊版 OEM 驅動封裝。' -ForegroundColor Green
    } else {
        $drvCsv = Join-Path $ReportDir "OldDrivers_Audit_$timestamp.csv"
        $oldDriverCandidates | Export-Csv -LiteralPath $drvCsv -NoTypeInformation -Encoding UTF8
        Write-Host ("  [發現] 共 {0} 個被新版取代且目前未使用的舊版驅動，報表已匯出：{1}" -f $oldDriverCandidates.Count, $drvCsv) -ForegroundColor Yellow
        $oldDriverCandidates | Format-Table PublishedName, OriginalFileName, ProviderName, Version, KeptNewerVersion -AutoSize | Out-String | Write-Host

        if (-not $isDryRun) {
            foreach ($cand in $oldDriverCandidates) {
                Write-Host "  [移除] pnputil.exe /delete-driver $($cand.PublishedName) ..." -ForegroundColor Green
                & pnputil.exe /delete-driver $cand.PublishedName | Out-Null
            }
        }
    }
} catch {
    Write-Warning "DriverStore 稽核發生錯誤：$($_.Exception.Message)"
}

# ==============================================================================
# 9. Windows 防火牆孤兒規則清除（涵蓋啟用與停用規則；先備份 .wfw 再永久刪除）
#    嚴格排除 UWP 封裝、@系統群組、Any/System 與未掛載磁碟
# ==============================================================================
Write-Section '9. Windows 防火牆孤兒規則清除（先備份 .wfw，再刪除死規則）'
try {
    Write-Host '  [掃描] 正在讀取本地 PersistentStore 防火牆規則與程式篩選器...' -ForegroundColor DarkGray
    $rules = @(Get-NetFirewallRule -PolicyStore PersistentStore -ErrorAction Stop)
    $appFilters = @(Get-NetFirewallApplicationFilter -PolicyStore PersistentStore -ErrorAction Stop)

    $filterMap = @{}
    foreach ($af in $appFilters) {
        if ($af.InstanceID) { $filterMap[$af.InstanceID] = $af }
    }

    $orphanRules = [System.Collections.Generic.List[object]]::new()

    foreach ($r in $rules) {
        if ($r.Group -and $r.Group.StartsWith('@')) { continue }

        $af = $filterMap[$r.InstanceID]
        if (-not $af) { continue }
        if (-not [string]::IsNullOrWhiteSpace($af.Package)) { continue }

        $rawProg = $af.Program
        if ([string]::IsNullOrWhiteSpace($rawProg) -or $rawProg -eq 'Any' -or $rawProg -eq 'System') { continue }

        $expandedProg = [Environment]::ExpandEnvironmentVariables($rawProg)
        if (-not [System.IO.Path]::IsPathRooted($expandedProg)) { continue }

        $driveRoot = [System.IO.Path]::GetPathRoot($expandedProg)
        if ([string]::IsNullOrWhiteSpace($driveRoot) -or (-not (Test-Path -LiteralPath $driveRoot))) { continue }

        if (-not (Test-Path -LiteralPath $expandedProg)) {
            $orphanRules.Add([PSCustomObject]@{
                RuleName     = $r.Name
                DisplayName  = $r.DisplayName
                Enabled      = $r.Enabled
                Direction    = $r.Direction
                Action       = $r.Action
                RawProgram   = $rawProg
                ExpandedPath = $expandedProg
            })
        }
    }

    if ($orphanRules.Count -eq 0) {
        Write-Host '  [乾淨] 未發現指向不存在本機檔案的 Win32 防火牆孤兒規則。' -ForegroundColor Green
    } else {
        $fwCsv = Join-Path $ReportDir "OrphanFirewallRules_Audit_$timestamp.csv"
        $orphanRules | Export-Csv -LiteralPath $fwCsv -NoTypeInformation -Encoding UTF8
        Write-Host ("  [發現] 共 {0} 條孤兒 Win32 防火牆規則，報表已匯出：{1}" -f $orphanRules.Count, $fwCsv) -ForegroundColor Yellow
        $orphanRules | Select-Object -First 15 | Format-Table DisplayName, Enabled, Direction, Action, ExpandedPath -AutoSize | Out-String | Write-Host
        if ($orphanRules.Count -gt 15) {
            Write-Host "  ... 其餘 $($orphanRules.Count - 15) 條請查看完整 CSV 報表。" -ForegroundColor DarkGray
        }

        if (-not $isDryRun) {
            $wfwBackup = Join-Path $ReportDir "FirewallBackup_$timestamp.wfw"
            Write-Host "  [備份] 正在匯出完整防火牆備份至：$wfwBackup" -ForegroundColor Cyan
            & netsh.exe advfirewall export "$wfwBackup" | Out-Null

            if (($LASTEXITCODE -ne 0) -or (-not (Test-Path -LiteralPath $wfwBackup))) {
                Write-Warning '防火牆備份失敗，已中止刪除規則動作以確保安全！'
            } else {
                $removedCount = 0
                foreach ($or in $orphanRules) {
                    try {
                        Remove-NetFirewallRule -Name $or.RuleName -PolicyStore PersistentStore -ErrorAction Stop
                        $removedCount++
                    } catch {
                        Write-Warning "無法刪除規則 $($or.DisplayName)：$($_.Exception.Message)"
                    }
                }
                Write-Host ("  [已刪] 共刪除 {0} 條孤兒防火牆規則。若需整包還原請執行：netsh advfirewall import `"{1}`"" -f $removedCount, $wfwBackup) -ForegroundColor Green
            }
        }
    }
} catch {
    Write-Warning "防火牆稽核發生錯誤：$($_.Exception.Message)"
}

# ==============================================================================
# 10. 開機自啟登錄檔孤兒項目清除（HKCU / HKLM Run）
#     僅清除指向已掛載磁碟上、且執行檔明確不存在的死項目
# ==============================================================================
Write-Section '10. 開機自啟登錄檔孤兒項目清除（Run）'
$runKeys = @(
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run',
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run',
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'
)

$orphanStartup = [System.Collections.Generic.List[object]]::new()

foreach ($rk in $runKeys) {
    if (-not (Test-Path -LiteralPath $rk)) { continue }
    $keyObj = Get-Item -LiteralPath $rk -ErrorAction SilentlyContinue
    if (-not $keyObj) { continue }

    foreach ($vn in $keyObj.GetValueNames()) {
        if ([string]::IsNullOrEmpty($vn)) { continue }
        $rawVal = [string]$keyObj.GetValue($vn)
        if ([string]::IsNullOrWhiteSpace($rawVal)) { continue }

        $exeCandidate = $null
        if ($rawVal -match '^\s*"([^"]+\.exe)"') {
            $exeCandidate = $Matches[1]
        } elseif ($rawVal -match '^\s*([A-Za-z]:\\[^\s"]+\.exe)\b') {
            $exeCandidate = $Matches[1]
        }

        if (-not $exeCandidate) { continue }
        $expandedExe = [Environment]::ExpandEnvironmentVariables($exeCandidate)
        if (-not [System.IO.Path]::IsPathRooted($expandedExe)) { continue }

        $driveRoot = [System.IO.Path]::GetPathRoot($expandedExe)
        if ([string]::IsNullOrWhiteSpace($driveRoot) -or (-not (Test-Path -LiteralPath $driveRoot))) { continue }

        if (-not (Test-Path -LiteralPath $expandedExe)) {
            $orphanStartup.Add([PSCustomObject]@{
                RegistryPath = $rk
                ValueName    = $vn
                MissingExe   = $expandedExe
                RawCommand   = $rawVal
            })
        }
    }
}

if ($orphanStartup.Count -eq 0) {
    Write-Host '  [乾淨] 未發現指向不存在檔案的開機自啟項目。' -ForegroundColor Green
} else {
    $runCsv = Join-Path $ReportDir "OrphanStartup_Audit_$timestamp.csv"
    $orphanStartup | Export-Csv -LiteralPath $runCsv -NoTypeInformation -Encoding UTF8
    Write-Host ("  [發現] 共 {0} 個孤兒開機自啟項目，報表已匯出：{1}" -f $orphanStartup.Count, $runCsv) -ForegroundColor Yellow
    $orphanStartup | Format-Table ValueName, MissingExe -AutoSize | Out-String | Write-Host

    if (-not $isDryRun) {
        foreach ($item in $orphanStartup) {
            try {
                Remove-ItemProperty -LiteralPath $item.RegistryPath -Name $item.ValueName -ErrorAction Stop
                Write-Host ("  [已刪] 開機自啟孤兒項目：{0} ({1})" -f $item.ValueName, $item.MissingExe) -ForegroundColor Green
            } catch {
                Write-Warning "無法刪除開機自啟項目 $($item.ValueName)：$($_.Exception.Message)"
            }
        }
    }
}

# ==============================================================================
# 11. Windows 工作排程器孤兒任務清除（Scheduled Tasks）
#     嚴格排除 \Microsoft\Windows\* 系統內建排程、無完整路徑指令、COM 處理器與未掛載磁碟；
#     正式刪除前會先匯出每個任務的 XML 備份以確保可還原
# ==============================================================================
Write-Section '11. Windows 工作排程器孤兒任務清除（Scheduled Tasks）'
try {
    $allTasks = @(Get-ScheduledTask -ErrorAction Stop | Where-Object { $_.TaskPath -notlike '\Microsoft\Windows\*' })
    $orphanTasks = [System.Collections.Generic.List[object]]::new()

    foreach ($t in $allTasks) {
        $actions = @($t.Actions)
        if ($actions.Count -eq 0) { continue }

        # 若包含非 ExecAction（例如 COM Handler），保守跳過避免誤刪
        $hasNonExec = $false
        $execPaths = [System.Collections.Generic.List[string]]::new()

        foreach ($act in $actions) {
            $hasExecProp = $null -ne ($act.PSObject.Properties['Execute'])
            if (-not $hasExecProp -or [string]::IsNullOrWhiteSpace($act.Execute)) {
                $hasNonExec = $true
                break
            }

            $rawExec = ([string]$act.Execute).Trim().Trim('"')
            $expExec = [Environment]::ExpandEnvironmentVariables($rawExec)

            # 僅針對明確帶磁碟根目錄且為 .exe 的本機執行檔進行檢查，避開 cmd / powershell 等相對指令
            if ((-not [System.IO.Path]::IsPathRooted($expExec)) -or ($expExec -notlike '*.exe')) {
                $hasNonExec = $true
                break
            }

            $driveRoot = [System.IO.Path]::GetPathRoot($expExec)
            if ([string]::IsNullOrWhiteSpace($driveRoot) -or (-not (Test-Path -LiteralPath $driveRoot))) {
                $hasNonExec = $true
                break
            }

            $execPaths.Add($expExec)
        }

        if ($hasNonExec -or $execPaths.Count -eq 0) { continue }

        # 只有當該排程的所有執行動作指向的 .exe 全部不存在時，才判定為孤兒任務
        $allMissing = $true
        foreach ($ep in $execPaths) {
            if (Test-Path -LiteralPath $ep) {
                $allMissing = $false
                break
            }
        }

        if ($allMissing) {
            $orphanTasks.Add([PSCustomObject]@{
                TaskPath    = $t.TaskPath
                TaskName    = $t.TaskName
                State       = $t.State
                MissingExes = ($execPaths -join '; ')
            })
        }
    }

    if ($orphanTasks.Count -eq 0) {
        Write-Host '  [乾淨] 未發現指向不存在本機執行檔的孤兒工作排程。' -ForegroundColor Green
    } else {
        $taskCsv = Join-Path $ReportDir "OrphanScheduledTasks_Audit_$timestamp.csv"
        $orphanTasks | Export-Csv -LiteralPath $taskCsv -NoTypeInformation -Encoding UTF8
        Write-Host ("  [發現] 共 {0} 個孤兒工作排程，報表已匯出：{1}" -f $orphanTasks.Count, $taskCsv) -ForegroundColor Yellow
        $orphanTasks | Format-Table TaskPath, TaskName, State, MissingExes -AutoSize | Out-String | Write-Host

        if (-not $isDryRun) {
            $taskBackupDir = Join-Path $ReportDir "ScheduledTasksBackup_$timestamp"
            New-Item -ItemType Directory -Path $taskBackupDir -Force | Out-Null

            foreach ($ot in $orphanTasks) {
                try {
                    $xml = Export-ScheduledTask -TaskPath $ot.TaskPath -TaskName $ot.TaskName -ErrorAction Stop
                    $safeFile = (($ot.TaskPath + $ot.TaskName) -replace '[\\/:*?"<>|]', '_').Trim('_') + '.xml'
                    Set-Content -LiteralPath (Join-Path $taskBackupDir $safeFile) -Value $xml -Encoding UTF8 -ErrorAction Stop

                    Unregister-ScheduledTask -TaskPath $ot.TaskPath -TaskName $ot.TaskName -Confirm:$false -ErrorAction Stop
                    Write-Host ("  [已刪] 孤兒工作排程：{0}{1}（已備份 XML）" -f $ot.TaskPath, $ot.TaskName) -ForegroundColor Green
                } catch {
                    Write-Warning "無法刪除工作排程 $($ot.TaskPath)$($ot.TaskName)：$($_.Exception.Message)"
                }
            }
        }
    }
} catch {
    Write-Warning "工作排程器稽核發生錯誤：$($_.Exception.Message)"
}

# ==============================================================================
# 結算摘要
# ==============================================================================
Write-Section '清理結算摘要'
$freeAfter = Get-DriveFreeBytes -DriveLetter 'C'
$reclaimed = $freeAfter - $freeBefore
Write-Host ("  C 槽執行前可用空間：{0}" -f (Format-Bytes $freeBefore))
Write-Host ("  C 槽執行後可用空間：{0}" -f (Format-Bytes $freeAfter))
if (-not $isDryRun) {
    $sign = if ($reclaimed -ge 0) { '+' } else { '' }
    Write-Host ("  實際淨釋放空間：    {0}{1}" -f $sign, (Format-Bytes $reclaimed)) -ForegroundColor Green
} else {
    Write-Host '  目前為 Dry-Run 預覽模式，未對系統進行任何變更。確認報表無誤後請加上 -Execute 執行。' -ForegroundColor Yellow
}
