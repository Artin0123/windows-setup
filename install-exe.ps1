# install-exe.ps1 - 編譯並安裝 exe（支援 irm | iex）
#
#   執行：
#     irm https://raw.githubusercontent.com/Artin0123/windows-setup/refs/heads/main/install-exe.ps1 | iex
#
# 流程：
#   1. 下載 csc-build.cmd 與 .cs，編譯成 exe
#   2. 搬到 %USERPROFILE%\uwu\portable-exe（launcher 並註冊開機排程）與 <scoop>\shims（ffmpeg、viewexif，動態偵測 Scoop 路徑）
#   3. 獨立下載外部專案 Artin0123/key-dove 的 codex-proxy，自動生圖示、編譯並裝到 %USERPROFILE%\uwu\portable-exe\codex-proxy（找不到 python 或來源即略過）
#
# 選用環境變數：
#   INSTALL_STEPS   只跑部分步驟，逗號分隔：build,codex-proxy,task（預設全部）
#   INSTALL_BRANCH  windows-setup 分支名稱（預設 main）
#   CODEX_BRANCH    key-dove 分支名稱（預設 master）

function Invoke-InstallExe {
    $ErrorActionPreference = 'Stop'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

    $branchRaw = if ($env:INSTALL_BRANCH) { $env:INSTALL_BRANCH } elseif ($env:SETUP_BRANCH) { $env:SETUP_BRANCH } else { 'main' }
    $branch    = $branchRaw
    $baseUrl   = "https://raw.githubusercontent.com/Artin0123/windows-setup/refs/heads/$branch"
    $stepsRaw  = if ($env:INSTALL_STEPS) { $env:INSTALL_STEPS } elseif ($env:SETUP_STEPS) { $env:SETUP_STEPS } else { '' }
    $steps     = if ($stepsRaw) { $stepsRaw -split '[,\s]+' | Where-Object { $_ } } else { @('build', 'codex-proxy', 'task') }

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

    $portableDir = Join-Path $env:USERPROFILE 'uwu\portable-exe'
    $shimsDir    = Join-Path (Get-ScoopRoot) 'shims'
    $work        = Join-Path $env:TEMP 'windows-setup-install-exe'
    $buildDir    = Join-Path $work 'build'

    # 每次都重新建立乾淨的暫存資料夾
    if (Test-Path $work) { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Path $buildDir -Force | Out-Null

    function Get-Remote {
        param([string]$Name, [string]$Out)
        try {
            Invoke-WebRequest -Uri "$baseUrl/$Name" -OutFile $Out -UseBasicParsing
        } catch {
            throw "下載失敗：$Name $($_.Exception.Message)"
        }
    }

    function Build-Cs {
        param([string[]]$Cs, [string]$Target, [string[]]$Exes)
        $cscArgs = @('/nopause')
        if ($Target) { $cscArgs += $Target }
        foreach ($file in $Cs) {
            $csPath = Join-Path $buildDir (Split-Path $file -Leaf)
            Get-Remote $file $csPath      # 原始位元組直接落地（csc 以 /codepage:65001 讀取，不需要 BOM）
            $cscArgs += $csPath
        }
        & (Join-Path $buildDir 'csc-build.cmd') @cscArgs | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "編譯失敗：$($Cs -join ', ')" }
        foreach ($exe in $Exes) {
            if (-not (Test-Path (Join-Path $buildDir $exe))) { throw "編譯後找不到：$exe" }
        }
    }

    function Move-Exes {
        param([string[]]$Exes, [string]$DestDir)
        New-Item -ItemType Directory -Path $DestDir -Force | Out-Null      # 路徑不存在就自動建立
        foreach ($exe in $Exes) {
            try {
                Move-Item (Join-Path $buildDir $exe) (Join-Path $DestDir $exe) -Force
                Write-Host "  [OK] $DestDir\$exe" -ForegroundColor Green
            } catch {
                Write-Host "  [失敗] $exe 無法覆蓋（程式執行中？）：$($_.Exception.Message)" -ForegroundColor Red
            }
        }
    }

    function Ensure-CscBuild {
        $cmdPath = Join-Path $buildDir 'csc-build.cmd'
        if (Test-Path $cmdPath) { return $cmdPath }
        # csc-build.cmd 必須是「無 BOM + CRLF」：有 BOM 會讓第一行 @echo off 失效；LF 會讓 goto/label 解析異常
        Get-Remote 'csc-build.cmd' $cmdPath
        $cmdText = [IO.File]::ReadAllText($cmdPath, $utf8NoBom).TrimStart([char]0xFEFF) -replace "`r?`n", "`r`n"
        [IO.File]::WriteAllText($cmdPath, $cmdText, $utf8NoBom)
        return $cmdPath
    }

    # ---------------------------------------------------------------- 1 + 2. 編譯並搬移
    if ($steps -contains 'build') {
        Write-Host '=== [1/3] 編譯並搬移 exe ===' -ForegroundColor Cyan

        Ensure-CscBuild | Out-Null

        # launcher 必須用 winexe，否則開機會閃出黑色主控台視窗（csc-build 只會對含 WinForms 的原始碼自動判斷 winexe）
        $targets = @(
            @{ Cs = @('rclone-operator/rclone-operator.cs', 'rclone-operator/rclone-core.cs', 'rclone-operator/rclone-native.cs'); Target = ''; Exes = @('rclone-transfer.exe', 'rclone-delete.exe'); Dest = (Join-Path $portableDir 'rclone-operator') },
            @{ Cs = 'media-downloader.cs'; Target = '';       Exes = @('media-downloader.exe');                   Dest = (Join-Path $portableDir 'media-downloader') },
            @{ Cs = 'launcher.cs';          Target = 'winexe'; Exes = @('launcher.exe');                            Dest = $portableDir },
            @{ Cs = 'ffmpeg.cs';            Target = 'exe';    Exes = @('ffmpeg.exe');                              Dest = $shimsDir },
            @{ Cs = 'viewexif.cs';          Target = '';       Exes = @('viewexif.exe');                            Dest = $shimsDir }
        )
        foreach ($t in $targets) {
            Write-Host "-> $($t.Cs -join ', ')" -ForegroundColor Yellow
            Build-Cs -Cs $t.Cs -Target $t.Target -Exes $t.Exes
            Move-Exes -Exes $t.Exes -DestDir $t.Dest
        }
    }

    # ---------------------------------------------------------------- codex-proxy（外部專案：Artin0123/key-dove）
    if ($steps -contains 'codex-proxy') {
        Write-Host '=== [2/3] codex-proxy ===' -ForegroundColor Cyan

        # 偵測可用的 Python 3（逐一測試 PATH 中的 python.exe，自動跳過未安裝的 Microsoft Store 假捷徑）
        $pyExe = $null
        foreach ($cand in @(Get-Command python -All -ErrorAction SilentlyContinue | Where-Object { $_.CommandType -eq 'Application' })) {
            try {
                & $cand.Source -c 'import sys' 2>$null
                if ($LASTEXITCODE -eq 0) { $pyExe = $cand.Source; break }
            } catch {}
        }

        if (-not $pyExe) {
            Write-Host '  [略過] 找不到可用的 python，未安裝 codex-proxy' -ForegroundColor Yellow
        } else {
            try {
                $codexBranch = if ($env:CODEX_BRANCH) { $env:CODEX_BRANCH } else { 'master' }
                $zipUrl      = "https://github.com/Artin0123/key-dove/archive/refs/heads/$codexBranch.zip"
                $zipPath     = Join-Path $buildDir 'key-dove.zip'
                $extractDir  = Join-Path $buildDir 'key-dove-extract'
                $destDir     = Join-Path $portableDir 'codex-proxy'

                Write-Host "-> Artin0123/key-dove ($codexBranch)" -ForegroundColor Yellow
                Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath -UseBasicParsing
                Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force

                $topDir = Get-ChildItem $extractDir -Directory | Select-Object -First 1
                $srcDir = if ($topDir) { Join-Path $topDir.FullName 'codex-proxy' } else { $null }
                if (-not $srcDir -or -not (Test-Path $srcDir)) {
                    Write-Host '  [略過] 壓縮檔內找不到 codex-proxy 資料夾' -ForegroundColor Yellow
                } else {
                    # 1. 由 codex-proxy.svg 產生 codex-proxy.ico（編譯期嵌入 exe，執行期 gui.py 亦會載入）
                    $iconScript = Join-Path $srcDir 'build_icon.py'
                    if (Test-Path $iconScript) {
                        & $pyExe $iconScript | Out-Host
                        if ($LASTEXITCODE -ne 0) {
                            Write-Host '  [警告] build_icon.py 執行失敗，將不嵌入圖示' -ForegroundColor Yellow
                        }
                    }

                    # 2. 將 launcher.cs 複製為 codex-proxy.cs，交由 csc-build.cmd 自動輸出 codex-proxy.exe 並吃同名 .ico
                    $cscBuild = Ensure-CscBuild
                    $csCopy   = Join-Path $srcDir 'codex-proxy.cs'
                    Copy-Item (Join-Path $srcDir 'launcher.cs') $csCopy -Force
                    & $cscBuild /nopause winexe $csCopy | Out-Host
                    if ($LASTEXITCODE -ne 0) { throw '編譯失敗：codex-proxy.exe' }

                    $exePath = Join-Path $srcDir 'codex-proxy.exe'
                    if (-not (Test-Path $exePath)) { throw '編譯後找不到：codex-proxy.exe' }

                    # 3. 僅複製執行期所需檔案（保留既有的 config.json，不清空目標資料夾）
                    New-Item -ItemType Directory -Path $destDir -Force | Out-Null
                    $runtimeFiles = @()
                    $runtimeFiles += Get-ChildItem $srcDir -Filter '*.py' -File | Where-Object { $_.Name -ne 'build_icon.py' }
                    $runtimeFiles += Get-Item $exePath
                    $icoPath = Join-Path $srcDir 'codex-proxy.ico'
                    if (Test-Path $icoPath) { $runtimeFiles += Get-Item $icoPath }

                    foreach ($f in $runtimeFiles) {
                        try {
                            Copy-Item $f.FullName (Join-Path $destDir $f.Name) -Force
                        } catch {
                            Write-Host "  [失敗] $($f.Name) 無法覆蓋（程式執行中？）：$($_.Exception.Message)" -ForegroundColor Red
                        }
                    }
                    Write-Host "  [OK] $destDir\codex-proxy.exe（含 $($runtimeFiles.Count) 個執行期檔案）" -ForegroundColor Green
                }
            } catch {
                Write-Host "  [略過] codex-proxy 安裝失敗：$($_.Exception.Message)" -ForegroundColor Yellow
            }
        }
    }

    # ---------------------------------------------------------------- launcher 開機排程
    if ($steps -contains 'task') {
        Write-Host '=== [3/3] launcher 開機排程 ===' -ForegroundColor Cyan
        $launcher = Join-Path $portableDir 'launcher.exe'
        if (Test-Path $launcher) {
            try {
                $user      = "$env:USERDOMAIN\$env:USERNAME"
                $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
                $trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
                $settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
                $action    = New-ScheduledTaskAction -Execute $launcher
                # 沿用舊名稱，會直接取代 scoop.ps1 時代建立的排程
                Register-ScheduledTask -TaskName 'Scoop-Startup' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
                Write-Host '  [OK] 已註冊開機排程 Scoop-Startup' -ForegroundColor Green
            } catch {
                Write-Host "  [失敗] 註冊排程：$($_.Exception.Message)" -ForegroundColor Red
            }
        } else {
            Write-Host "  [略過] 找不到 $launcher，未註冊排程" -ForegroundColor Yellow
        }
    }

    # 編譯用的暫存檔不再需要
    Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue

    Write-Host 'exe 安裝完成。' -ForegroundColor Cyan
}

Invoke-InstallExe
