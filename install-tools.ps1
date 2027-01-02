# install-tools.ps1 - 編譯並安裝工具（支援 irm | iex）
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）
#
#   執行：
#     irm https://raw.githubusercontent.com/Artin0123/windows-setup/refs/heads/main/install-tools.ps1 | iex
#
# 流程：
#   1. 下載 repo 壓縮檔，以 svg2ico 批次轉出 .ico，並以 csc-build.cmd / ahk2exe.cs 編譯成 exe（Python GUI 工具另將 .py 打包為同名 .zip）
#   2. 搬到 %USERPROFILE%\uwu\portable-tools（launcher.exe、smart-robocopy.exe、ime-tip.exe，及 rclone-operator、usnfind、scroll-fix、media-downloader、viewexif、agy-switch、rc）與 <scoop>\shims（ffmpeg、rc，動態偵測 Scoop 路徑）
#   3. 下載第三方免安裝工具至 %USERPROFILE%\uwu\portable-tools（jarfix.exe、Argus、ZoomIt64.exe、dwm-no-border、DiscordPhoenixPatcher、Ahk2Exe.exe、tinydroid）
#   4. 委派外部專案 Artin0123/key-dove 的 codex-proxy/install.ps1 安裝到 %USERPROFILE%\uwu\portable-tools\codex-proxy
#   5. 委派外部專案 Artin0123/airasr 的 client/build.ps1 編譯安裝到 %USERPROFILE%\uwu\portable-tools\airasr
#   6. 註冊一般權限開機排程：Rclone-Startup（launcher.exe）、Smart-Robocopy（smart-robocopy.exe）、Ime-Tip（ime-tip.exe）
#
# 選用環境變數：
#   INSTALL_STEPS   只跑部分步驟，逗號分隔：build,portable,codex-proxy,airasr,task（預設全部）
#   INSTALL_BRANCH  windows-setup 分支名稱（預設 main）
#   CODEX_BRANCH    key-dove 分支名稱（預設 master）
#   AIRASR_BRANCH   airasr 分支名稱（預設 master）

function Invoke-InstallTools {
    $prevProgress = $ProgressPreference
    $prevEAP = $ErrorActionPreference
    $ProgressPreference = 'SilentlyContinue' # PS 5 的進度條會嚴重拖慢 Invoke-WebRequest / Expand-Archive
    $ErrorActionPreference = 'Stop'
    try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $branchRaw = if ($env:INSTALL_BRANCH) { $env:INSTALL_BRANCH } elseif ($env:SETUP_BRANCH) { $env:SETUP_BRANCH } else { 'main' }
    $branch    = $branchRaw
    $baseUrl   = "https://raw.githubusercontent.com/Artin0123/windows-setup/refs/heads/$branch"
    $stepsRaw  = if ($env:INSTALL_STEPS) { $env:INSTALL_STEPS } elseif ($env:SETUP_STEPS) { $env:SETUP_STEPS } else { '' }
    $steps     = if ($stepsRaw) { $stepsRaw -split '[,\s]+' | Where-Object { $_ } } else { @('build', 'portable', 'codex-proxy', 'airasr', 'task') }

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)

    function Get-ScoopRoot {
        if (-not [string]::IsNullOrWhiteSpace($env:SCOOP)) {
            return $env:SCOOP.Trim().Replace('/', '\').TrimEnd('\')
        }
        foreach ($raw in ($env:PATH -split ';')) {
            $dir = $raw.Replace('/', '\').Trim(' ', '"', '\')
            if ($dir.Length -gt 6 -and $dir.EndsWith('\shims', [StringComparison]::OrdinalIgnoreCase) -and [IO.File]::Exists("$dir\scoop.ps1")) {
                return $dir.Substring(0, $dir.Length - 6)
            }
        }
        $cfg = [IO.Path]::Combine($(if ([string]::IsNullOrWhiteSpace($env:XDG_CONFIG_HOME)) { "$env:USERPROFILE\.config" } else { $env:XDG_CONFIG_HOME }), 'scoop\config.json')
        if ([IO.File]::Exists($cfg)) {
            try {
                $m = [regex]::Match([IO.File]::ReadAllText($cfg, $utf8NoBom), '"root_path"\s*:\s*"((?:[^"\\]|\\.)+)"')
                if ($m.Success) {
                    $rp = [regex]::Unescape($m.Groups[1].Value).Trim().Replace('/', '\').TrimEnd('\')
                    if ($rp) { return $rp }
                }
            } catch {}
        }
        return "$env:USERPROFILE\scoop"
    }

    $portableDir = Join-Path $env:USERPROFILE 'uwu\portable-tools'
    $shimsDir    = Join-Path (Get-ScoopRoot) 'shims'
    $work        = Join-Path $env:TEMP 'windows-setup-install-tools'
    $buildDir    = Join-Path $work 'build'

    # 每次都重新建立乾淨的暫存資料夾
    if (Test-Path $work) { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Path $buildDir -Force | Out-Null

    function Move-Exes {
        param([string[]]$Exes, [string]$SrcDir, [string]$DestDir)
        New-Item -ItemType Directory -Path $DestDir -Force | Out-Null      # 路徑不存在就自動建立
        foreach ($exe in $Exes) {
            try {
                Move-Item (Join-Path $SrcDir $exe) (Join-Path $DestDir $exe) -Force
                Write-Host "  [OK] $DestDir\$exe" -ForegroundColor Green
            } catch {
                Write-Host "  [失敗] $exe 無法覆蓋（程式執行中？）：$($_.Exception.Message)" -ForegroundColor Red
            }
        }
    }

    function New-PyZip {
        param([string]$SrcDir, [string]$ZipPath)
        Add-Type -AssemblyName System.IO.Compression
        $pyFiles = @(Get-ChildItem $SrcDir -Filter '*.py' -File)
        if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
        $fs = [IO.File]::Open($ZipPath, [IO.FileMode]::Create)
        try {
            $za = New-Object System.IO.Compression.ZipArchive($fs, [System.IO.Compression.ZipArchiveMode]::Create, $false)
            try {
                foreach ($py in $pyFiles) {
                    $e = $za.CreateEntry($py.Name, [System.IO.Compression.CompressionLevel]::Optimal)
                    $s = $e.Open()
                    try {
                        $b = [IO.File]::ReadAllBytes($py.FullName)
                        $s.Write($b, 0, $b.Length)
                    } finally { $s.Dispose() }
                }
                $me = $za.CreateEntry('__main__.py', [System.IO.Compression.CompressionLevel]::Optimal)
                $ms = $me.Open()
                try {
                    $mb = $utf8NoBom.GetBytes("import main`nraise SystemExit(main.main())`n")
                    $ms.Write($mb, 0, $mb.Length)
                } finally { $ms.Dispose() }
            } finally { $za.Dispose() }
        } finally { $fs.Dispose() }
        return $pyFiles.Count
    }

    function Normalize-CscBuild {
        param([string]$SrcPath, [string]$DstPath)
        # csc-build.cmd 必須是「無 BOM + CRLF」：有 BOM 會讓第一行 @echo off 失效；LF 會讓 goto/label 解析異常
        $cmdText = [IO.File]::ReadAllText($SrcPath, $utf8NoBom).TrimStart([char]0xFEFF) -replace "`r?`n", "`r`n"
        [IO.File]::WriteAllText($DstPath, $cmdText, $utf8NoBom)
    }

    # ---------------------------------------------------------------- 1 + 2. 編譯並搬移
    if ($steps -contains 'build') {
        Write-Host '=== [1/5] 下載原始碼、生成圖示並編譯搬移 ===' -ForegroundColor Cyan

        $repoZip     = Join-Path $work 'windows-setup.zip'
        $repoExtract = Join-Path $work 'windows-setup-extract'
        $repoZipUrl  = "https://github.com/Artin0123/windows-setup/archive/refs/heads/$branch.zip"
        Write-Host "-> 下載 Artin0123/windows-setup ($branch)" -ForegroundColor Yellow
        Invoke-WebRequest -Uri $repoZipUrl -OutFile $repoZip -UseBasicParsing
        Expand-Archive -Path $repoZip -DestinationPath $repoExtract -Force

        $repoTop = Get-ChildItem $repoExtract -Directory | Select-Object -First 1
        if (-not $repoTop) { throw '解壓 windows-setup.zip 後找不到根目錄' }
        $repoDir = $repoTop.FullName

        $cscBuild = Join-Path $buildDir 'csc-build.cmd'
        Normalize-CscBuild -SrcPath (Join-Path $repoDir 'csc-build.cmd') -DstPath $cscBuild

        # 編譯 svg2ico 並一次批次轉出所有子資料夾的 .ico，供 csc-build.cmd 自動嵌入
        Write-Host '-> svg2ico.cs（批次生成 .ico）' -ForegroundColor Yellow
        $svg2icoCs = Join-Path $repoDir 'svg2ico.cs'
        & $cscBuild /nopause exe $svg2icoCs | Out-Host
        if ($LASTEXITCODE -ne 0) { throw '編譯失敗：svg2ico.cs' }
        $svg2icoExe = Join-Path $repoDir 'svg2ico.exe'
        if (-not (Test-Path $svg2icoExe)) { throw '編譯後找不到：svg2ico.exe' }
        & $svg2icoExe $repoDir | Out-Host
        if ($LASTEXITCODE -ne 0) { Write-Host '  [警告] svg2ico 執行異常，部分圖示可能未更新' -ForegroundColor Yellow }

        $targets = @(
            @{ Cs = @('rclone-operator\rclone-operator.cs', 'rclone-operator\rclone-core.cs', 'rclone-operator\rclone-native.cs'); Target = ''; Exes = @('rclone-transfer.exe', 'rclone-delete.exe'); Dest = (Join-Path $portableDir 'rclone-operator'); PyZip = '' },
            @{ Cs = @('usnfind\usnfind.cs', 'usnfind\usnfind-index.cs', 'usnfind\usnfind-ntfs.cs', 'usnfind\usnfind-native.cs'); Target = ''; Exes = @('usnfind.exe'); Dest = (Join-Path $portableDir 'usnfind'); PyZip = '' },
            @{ Cs = @('ime-tip\ime-tip.cs');                   Target = '';       Exes = @('ime-tip.exe');                            Dest = $portableDir;                               PyZip = ''; StopBeforeMove = $true },
            @{ Cs = @('media-downloader\media-downloader.cs'); Target = '';       Exes = @('media-downloader.exe');                   Dest = (Join-Path $portableDir 'media-downloader'); PyZip = 'media-downloader.zip' },
            @{ Cs = @('viewexif\viewexif.cs');                 Target = '';       Exes = @('viewexif.exe');                           Dest = (Join-Path $portableDir 'viewexif');         PyZip = 'viewexif.zip' },
            @{ Cs = @('agy-switch\agy-switch.cs');             Target = '';       Exes = @('agy-switch.exe');                         Dest = (Join-Path $portableDir 'agy-switch');       PyZip = 'agy-switch.zip' },
            @{ Cs = @('ffmpeg.cs');                            Target = 'exe';    Exes = @('ffmpeg.exe');                             Dest = $shimsDir;                                 PyZip = '' },
            @{ Cs = @('rc\rc.cs');                             Target = 'exe';    Exes = @('rc.exe');                                 Dest = $shimsDir;                                 PyZip = '' }
        )
        foreach ($t in $targets) {
            Write-Host "-> $($t.Cs -join ', ')" -ForegroundColor Yellow
            $csPaths = @($t.Cs | ForEach-Object { Join-Path $repoDir $_ })
            $cscArgs = @('/nopause')
            if ($t.Target) { $cscArgs += $t.Target }
            $cscArgs += $csPaths
            & $cscBuild @cscArgs | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "編譯失敗：$($t.Cs -join ', ')" }

            $srcDir = Split-Path $csPaths[0] -Parent
            foreach ($exe in $t.Exes) {
                if (-not (Test-Path (Join-Path $srcDir $exe))) { throw "編譯後找不到：$exe" }
                if ($t.StopBeforeMove) {
                    $procName = [IO.Path]::GetFileNameWithoutExtension($exe)
                    Get-Process -Name $procName -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
                    Start-Sleep -Milliseconds 200
                }
            }
            Move-Exes -Exes $t.Exes -SrcDir $srcDir -DestDir $t.Dest

            if ($t.PyZip) {
                $zipOut = Join-Path $t.Dest $t.PyZip
                $pyCount = New-PyZip -SrcDir $srcDir -ZipPath $zipOut
                Write-Host "  [OK] $zipOut（已打包 $pyCount 個 .py 檔）" -ForegroundColor Green
            }
        }

        # 透過獨立建置工具 ahk2exe.cs 將 AHK v2 腳本打包為單檔 exe
        $ahkTargets = @(
            @{ Src = 'launcher.ahk';                       Exe = 'launcher.exe';       Icon = '';                                  Dest = $portableDir;                         StopBeforeMove = $false },
            @{ Src = 'smart-robocopy\smart-robocopy.ahk';  Exe = 'smart-robocopy.exe'; Icon = 'smart-robocopy\smart-robocopy.ico'; Dest = $portableDir;                         StopBeforeMove = $true  },
            @{ Src = 'scroll-fix\scroll-fix.ahk';          Exe = 'scroll-fix.exe';     Icon = 'scroll-fix\scroll-fix.ico';         Dest = (Join-Path $portableDir 'scroll-fix'); StopBeforeMove = $true  }
        )
        $ahk2exeCs = Join-Path $repoDir 'ahk2exe.cs'
        if (Test-Path $ahk2exeCs) {
            Write-Host '-> ahk2exe.cs（打包 AHK v2 腳本為單檔 exe）' -ForegroundColor Yellow
            & $cscBuild /nopause exe $ahk2exeCs | Out-Host
            $ahk2exeExe = Join-Path $repoDir 'ahk2exe.exe'
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path $ahk2exeExe)) {
                Write-Host '  [失敗] 編譯 ahk2exe.cs 失敗，略過打包 AHK exe' -ForegroundColor Red
            } else {
                foreach ($a in $ahkTargets) {
                    $ahkSrc = Join-Path $repoDir $a.Src
                    if (-not (Test-Path $ahkSrc)) { continue }
                    Write-Host "-> $($a.Src)（打包為 $($a.Exe)）" -ForegroundColor Yellow
                    $ahkOut  = Join-Path $buildDir $a.Exe
                    $ahkArgs = @($ahkSrc, $ahkOut)
                    if ($a.Icon) {
                        $icoPath = Join-Path $repoDir $a.Icon
                        if (Test-Path $icoPath) { $ahkArgs += @('--icon', $icoPath) }
                    }
                    & $ahk2exeExe @ahkArgs | Out-Host
                    if ($LASTEXITCODE -eq 0) {
                        if ($a.StopBeforeMove) {
                            $procName = [IO.Path]::GetFileNameWithoutExtension($a.Exe)
                            Get-Process -Name $procName -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
                            Start-Sleep -Milliseconds 200
                        }
                        Move-Exes -Exes @($a.Exe) -SrcDir $buildDir -DestDir $a.Dest
                    } elseif ($LASTEXITCODE -eq 2) {
                        Write-Host "  [略過] 找不到 AutoHotkey v2（AutoHotkey64.exe），略過編譯 $($a.Exe)" -ForegroundColor Yellow
                        break
                    } else {
                        Write-Host "  [失敗] 打包 $($a.Exe) 失敗（exit $LASTEXITCODE）" -ForegroundColor Red
                    }
                }
            }
        }

        # 部署 rc（Python + Web 設定介面，rc.exe shim 已由上方編譯至 shims）
        $rcSrc  = Join-Path $repoDir 'rc'
        $rcDest = Join-Path $portableDir 'rc'
        if (Test-Path $rcSrc) {
            Write-Host '-> rc（同步腳本與網頁介面）' -ForegroundColor Yellow
            New-Item -ItemType Directory -Path $rcDest -Force | Out-Null
            Get-ChildItem $rcSrc -File | Where-Object { $_.Extension -ne '.cs' } | ForEach-Object {
                Copy-Item $_.FullName (Join-Path $rcDest $_.Name) -Force
            }
            $rcWebSrc = Join-Path $rcSrc 'web'
            if (Test-Path $rcWebSrc) {
                $rcWebDest = Join-Path $rcDest 'web'
                New-Item -ItemType Directory -Path $rcWebDest -Force | Out-Null
                Get-ChildItem $rcWebSrc -File | Where-Object { $_.Extension -ne '.ico' } | ForEach-Object {
                    Copy-Item $_.FullName (Join-Path $rcWebDest $_.Name) -Force
                }
            }
            Write-Host "  [OK] $rcDest" -ForegroundColor Green
        }
    }

    # ---------------------------------------------------------------- 第三方免安裝工具
    if ($steps -contains 'portable') {
        Write-Host '=== [2/5] 第三方免安裝工具 ===' -ForegroundColor Cyan
        New-Item -ItemType Directory -Path $portableDir -Force | Out-Null

        # 1. jarfix.exe
        try {
            $jarfixOut = Join-Path $portableDir 'jarfix.exe'
            Write-Host '-> jarfix.exe' -ForegroundColor Yellow
            Invoke-WebRequest -Uri 'https://johann.loefflmann.net/downloads/jarfix.exe' -OutFile $jarfixOut -UseBasicParsing
            Write-Host "  [OK] $jarfixOut" -ForegroundColor Green
        } catch {
            Write-Host "  [略過] jarfix.exe 下載失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        }

        # 2. Argus（從官網下載頁動態抓最新免安裝 x64 直連，保留原檔名並清除舊版）
        try {
            Write-Host '-> Argus（查詢最新免安裝 x64 版本）' -ForegroundColor Yellow
            $argusHtml = (Invoke-WebRequest -Uri 'https://argustask.com/zh-TW/download/' -UseBasicParsing).Content
            $argusUrl  = [regex]::Matches($argusHtml, 'https://dl\.argustask\.com/[^"''\\\s]+_x64\.exe') |
                         ForEach-Object { $_.Value } |
                         Where-Object { $_ -notlike '*-setup.exe' } |
                         Select-Object -First 1
            if (-not $argusUrl) { throw '找不到免安裝 x64 下載連結' }
            $argusName = [IO.Path]::GetFileName(([Uri]$argusUrl).AbsolutePath)
            $argusTmp  = Join-Path $work $argusName
            $argusOut  = Join-Path $portableDir $argusName
            Write-Host "   $argusUrl" -ForegroundColor DarkGray
            Invoke-WebRequest -Uri $argusUrl -OutFile $argusTmp -UseBasicParsing
            Get-ChildItem $portableDir -Filter 'Argus*_x64.exe' -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
            Remove-Item (Join-Path $portableDir 'Argus.exe') -Force -ErrorAction SilentlyContinue
            Move-Item $argusTmp $argusOut -Force
            Write-Host "  [OK] $argusOut" -ForegroundColor Green
        } catch {
            Write-Host "  [略過] Argus 下載失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        }

        # 3. ZoomIt（下載 ZoomIt.zip 並解壓 ZoomIt64.exe 至 portable-tools 根路徑）
        try {
            Write-Host '-> ZoomIt.zip（解壓 ZoomIt64.exe）' -ForegroundColor Yellow
            $zoomZip = Join-Path $work 'ZoomIt.zip'
            $zoomExt = Join-Path $work 'ZoomIt-extract'
            Invoke-WebRequest -Uri 'https://download.sysinternals.com/files/ZoomIt.zip' -OutFile $zoomZip -UseBasicParsing
            Expand-Archive -Path $zoomZip -DestinationPath $zoomExt -Force
            $zoom64 = Join-Path $zoomExt 'ZoomIt64.exe'
            if (-not (Test-Path $zoom64)) { throw '壓縮檔中找不到 ZoomIt64.exe' }
            $zoomOut = Join-Path $portableDir 'ZoomIt64.exe'
            Copy-Item $zoom64 $zoomOut -Force
            Write-Host "  [OK] $zoomOut" -ForegroundColor Green
        } catch {
            Write-Host "  [略過] ZoomIt 下載失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        }

        # 4. dwm-no-border（從 GitHub Releases 抓取最新壓縮檔並解壓至 portable-tools\dwm-no-border，僅下載不執行）
        try {
            Write-Host '-> dwm-no-border（查詢最新 Release）' -ForegroundColor Yellow
            $dwmRelease = Invoke-RestMethod -Uri 'https://api.github.com/repos/V-Conet/dwm-no-border/releases/latest' -Headers @{ 'User-Agent' = 'windows-setup' } -UseBasicParsing
            $dwmAsset   = $dwmRelease.assets | Where-Object { $_.name -like '*.zip' } | Select-Object -First 1
            if (-not $dwmAsset -or -not $dwmAsset.browser_download_url) { throw '找不到 .zip 發行檔' }
            $dwmZip  = Join-Path $work $dwmAsset.name
            $dwmExt  = Join-Path $work 'dwm-no-border-extract'
            $dwmDest = Join-Path $portableDir 'dwm-no-border'
            Write-Host "   $($dwmAsset.browser_download_url)" -ForegroundColor DarkGray
            Invoke-WebRequest -Uri $dwmAsset.browser_download_url -OutFile $dwmZip -UseBasicParsing
            Expand-Archive -Path $dwmZip -DestinationPath $dwmExt -Force
            $dwmItems = @(Get-ChildItem $dwmExt)
            $dwmSrc   = if ($dwmItems.Count -eq 1 -and $dwmItems[0].PSIsContainer) { $dwmItems[0].FullName } else { $dwmExt }
            New-Item -ItemType Directory -Path $dwmDest -Force | Out-Null
            Copy-Item (Join-Path $dwmSrc '*') $dwmDest -Recurse -Force
            Write-Host "  [OK] $dwmDest（僅下載，未執行 setup.cmd）" -ForegroundColor Green
        } catch {
            Write-Host "  [略過] dwm-no-border 下載失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        }

        # 5. DiscordPhoenixPatcher（無 Releases，直接下載 main.zip 並解壓至 portable-tools\DiscordPhoenixPatcher，並產生雙擊即可執行的 patch-desktop.cmd）
        try {
            Write-Host '-> DiscordPhoenixPatcher（下載 main.zip）' -ForegroundColor Yellow
            $dppZip  = Join-Path $work 'DiscordPhoenixPatcher.zip'
            $dppExt  = Join-Path $work 'DiscordPhoenixPatcher-extract'
            $dppDest = Join-Path $portableDir 'DiscordPhoenixPatcher'
            Invoke-WebRequest -Uri 'https://github.com/Vendicated/DiscordPhoenixPatcher/archive/refs/heads/main.zip' -OutFile $dppZip -UseBasicParsing
            Expand-Archive -Path $dppZip -DestinationPath $dppExt -Force
            $dppTop = Get-ChildItem $dppExt -Directory | Select-Object -First 1
            $dppSrc = if ($dppTop) { $dppTop.FullName } else { $dppExt }
            New-Item -ItemType Directory -Path $dppDest -Force | Out-Null
            Copy-Item (Join-Path $dppSrc '*') $dppDest -Recurse -Force
            $dppCmd = @(
                '@echo off'
                'chcp 65001 >nul'
                'cd /d "%~dp0"'
                'where node >nul 2>&1 || ('
                '    echo 找不到 node，請先安裝 Node.js 24 以上版本。'
                '    pause'
                '    exit /b 1'
                ')'
                'node "%~dp0scripts\patchDesktop.ts" --output "%~dp0..\discord-phoenix" --force %*'
                'echo.'
                'pause'
            ) -join "`r`n"
            [IO.File]::WriteAllText((Join-Path $dppDest 'patch-desktop.cmd'), "$dppCmd`r`n", $utf8NoBom)
            Write-Host "  [OK] $dppDest（已產生 patch-desktop.cmd，未自動執行）" -ForegroundColor Green
        } catch {
            Write-Host "  [略過] DiscordPhoenixPatcher 下載失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        }

        # 6. Ahk2Exe（從 GitHub Releases 抓取最新 .zip 並解壓 Ahk2Exe.exe 至 portable-tools 根路徑）
        try {
            Write-Host '-> Ahk2Exe（查詢最新 Release）' -ForegroundColor Yellow
            $ahkRel   = Invoke-RestMethod -Uri 'https://api.github.com/repos/AutoHotkey/Ahk2Exe/releases/latest' -Headers @{ 'User-Agent' = 'windows-setup' } -UseBasicParsing
            $ahkAsset = $ahkRel.assets | Where-Object { $_.name -like 'Ahk2Exe*.zip' } | Select-Object -First 1
            if (-not $ahkAsset) { $ahkAsset = $ahkRel.assets | Where-Object { $_.name -like '*.zip' } | Select-Object -First 1 }
            if (-not $ahkAsset -or -not $ahkAsset.browser_download_url) { throw '找不到 .zip 發行檔' }
            $ahkZip = Join-Path $work $ahkAsset.name
            $ahkExt = Join-Path $work 'Ahk2Exe-extract'
            Write-Host "   $($ahkAsset.browser_download_url)" -ForegroundColor DarkGray
            Invoke-WebRequest -Uri $ahkAsset.browser_download_url -OutFile $ahkZip -UseBasicParsing
            Expand-Archive -Path $ahkZip -DestinationPath $ahkExt -Force
            $ahkExe = Get-ChildItem $ahkExt -Filter 'Ahk2Exe.exe' -File -Recurse | Select-Object -First 1
            if (-not $ahkExe) { throw '壓縮檔中找不到 Ahk2Exe.exe' }
            $ahkOut = Join-Path $portableDir 'Ahk2Exe.exe'
            Copy-Item $ahkExe.FullName $ahkOut -Force
            Write-Host "  [OK] $ahkOut" -ForegroundColor Green
        } catch {
            Write-Host "  [略過] Ahk2Exe 下載失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        }

        # 7. tinydroid（從 GitHub Releases 抓取最新 Windows 完整版 .zip，排除 -check.zip，解壓至 portable-tools\tinydroid）
        try {
            Write-Host '-> tinydroid（查詢最新 Release）' -ForegroundColor Yellow
            $tdRel   = Invoke-RestMethod -Uri 'https://api.github.com/repos/zhinea/tinydroid/releases/latest' -Headers @{ 'User-Agent' = 'windows-setup' } -UseBasicParsing
            $tdAsset = $tdRel.assets | Where-Object { $_.name -like 'tinydroid-*.zip' -and $_.name -notlike '*-check.zip' } | Select-Object -First 1
            if (-not $tdAsset -or -not $tdAsset.browser_download_url) { throw '找不到 Windows 完整版 .zip 發行檔' }
            $tdZip  = Join-Path $work $tdAsset.name
            $tdExt  = Join-Path $work 'tinydroid-extract'
            $tdDest = Join-Path $portableDir 'tinydroid'
            Write-Host "   $($tdAsset.browser_download_url)" -ForegroundColor DarkGray
            Invoke-WebRequest -Uri $tdAsset.browser_download_url -OutFile $tdZip -UseBasicParsing
            Expand-Archive -Path $tdZip -DestinationPath $tdExt -Force
            $tdItems = @(Get-ChildItem $tdExt)
            $tdSrc   = if ($tdItems.Count -eq 1 -and $tdItems[0].PSIsContainer) { $tdItems[0].FullName } else { $tdExt }
            New-Item -ItemType Directory -Path $tdDest -Force | Out-Null
            Copy-Item (Join-Path $tdSrc '*') $tdDest -Recurse -Force
            Write-Host "  [OK] $tdDest" -ForegroundColor Green
        } catch {
            Write-Host "  [略過] tinydroid 下載失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        }
    }

    # ---------------------------------------------------------------- codex-proxy（外部專案：Artin0123/key-dove）
    if ($steps -contains 'codex-proxy') {
        Write-Host '=== [3/5] codex-proxy ===' -ForegroundColor Cyan
        New-Item -ItemType Directory -Path $portableDir -Force | Out-Null
        Push-Location $portableDir
        try {
            $codexBranch = if ($env:CODEX_BRANCH) { $env:CODEX_BRANCH } else { 'master' }
            $codexUrl    = "https://raw.githubusercontent.com/Artin0123/key-dove/refs/heads/$codexBranch/codex-proxy/install.ps1"
            Write-Host "-> Artin0123/key-dove ($codexBranch)" -ForegroundColor Yellow
            Invoke-Expression (Invoke-WebRequest -Uri $codexUrl -UseBasicParsing).Content
        } catch {
            Write-Host "  [略過] codex-proxy 安裝失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        } finally {
            Pop-Location
        }
    }

    # ---------------------------------------------------------------- airasr（外部專案：Artin0123/airasr）
    if ($steps -contains 'airasr') {
        Write-Host '=== [4/5] airasr ===' -ForegroundColor Cyan
        New-Item -ItemType Directory -Path $portableDir -Force | Out-Null
        Push-Location $portableDir
        try {
            $airasrBranch = if ($env:AIRASR_BRANCH) { $env:AIRASR_BRANCH } else { 'master' }
            $airasrUrl    = "https://raw.githubusercontent.com/Artin0123/airasr/refs/heads/$airasrBranch/client/build.ps1"
            Write-Host "-> Artin0123/airasr ($airasrBranch)" -ForegroundColor Yellow
            Invoke-Expression (Invoke-WebRequest -Uri $airasrUrl -UseBasicParsing).Content
        } catch {
            Write-Host "  [略過] airasr 安裝失敗：$($_.Exception.Message)" -ForegroundColor Yellow
        } finally {
            Pop-Location
        }
    }

    # ---------------------------------------------------------------- 開機排程
    if ($steps -contains 'task') {
        Write-Host '=== [5/5] 開機排程 ===' -ForegroundColor Cyan
        $user      = "$env:USERDOMAIN\$env:USERNAME"
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
        $trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
        $settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)

        $tasks = @(
            @{ Name = 'Rclone-Startup'; Exe = 'launcher.exe' },
            @{ Name = 'Smart-Robocopy'; Exe = 'smart-robocopy.exe' },
            @{ Name = 'Ime-Tip';        Exe = 'ime-tip.exe' }
        )
        foreach ($tk in $tasks) {
            $exePath = Join-Path $portableDir $tk.Exe
            if (Test-Path $exePath) {
                try {
                    $action = New-ScheduledTaskAction -Execute $exePath
                    Register-ScheduledTask -TaskName $tk.Name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
                    Write-Host "  [OK] 已註冊開機排程 $($tk.Name)" -ForegroundColor Green
                } catch {
                    Write-Host "  [失敗] 註冊排程 $($tk.Name)：$($_.Exception.Message)" -ForegroundColor Red
                }
            } else {
                Write-Host "  [略過] 找不到 $exePath，未註冊排程（若尚未安裝 AutoHotkey v2，安裝後再重新執行即可）" -ForegroundColor Yellow
            }
        }
    }

    # 編譯用的暫存檔不再需要
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue

    Write-Host '工具安裝完成。' -ForegroundColor Cyan
    } finally {
        $ProgressPreference = $prevProgress
        $ErrorActionPreference = $prevEAP
    }
}

Invoke-InstallTools
