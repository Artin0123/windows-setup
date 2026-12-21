# launcher.test.ps1 - 驗證 launcher.ahk 與 install-tools.ps1 的核心邏輯與邊界情境
# 用法：pwsh -NoProfile -File C:\Users\artin\Sync\coding\windows-setup\tests\launcher.test.ps1

$ErrorActionPreference = 'Stop'

$repoRoot    = Split-Path $PSScriptRoot -Parent
$installPs1  = Join-Path $repoRoot 'install-tools.ps1'
$launcherAhk = Join-Path $repoRoot 'launcher.ahk'
$ahk2exeCs   = Join-Path $repoRoot 'ahk2exe.cs'
$cscExe      = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'

$passed = 0
$failed = 0

function Assert-True {
    param([string]$Name, [bool]$Condition, [string]$Detail = '')
    if ($Condition) {
        Write-Host "[PASS] $Name" -ForegroundColor Green
        $script:passed++
    } else {
        Write-Host "[FAIL] $Name" -ForegroundColor Red
        if ($Detail) { Write-Host "       $Detail" -ForegroundColor DarkRed }
        $script:failed++
    }
}

Write-Host '=== 1. install-tools.ps1 編碼、語法與 ahk2exe.cs 編譯偵測 ===' -ForegroundColor Cyan

$psBytes = [IO.File]::ReadAllBytes($installPs1)
$hasBom  = ($psBytes.Length -ge 3 -and $psBytes[0] -eq 0xEF -and $psBytes[1] -eq 0xBB -and $psBytes[2] -eq 0xBF)
Assert-True -Name 'install-tools.ps1 為 UTF-8 無 BOM（避免 irm | iex 首行失效）' `
    -Condition (-not $hasBom) `
    -Detail "HasBOM=$hasBom"

$tokens = $null
$parseErrors = $null
[System.Management.Automation.Language.Parser]::ParseFile($installPs1, [ref]$tokens, [ref]$parseErrors) | Out-Null
Assert-True -Name 'install-tools.ps1 PowerShell 語法零錯誤' `
    -Condition ($parseErrors.Count -eq 0) `
    -Detail (($parseErrors | ForEach-Object { $_.Message }) -join '; ')

$tmpRoot = Join-Path $env:TEMP ("launcher-test-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmpRoot -Force | Out-Null
try {
    $ahk2exeBin = Join-Path $tmpRoot 'ahk2exe.exe'
    $cscOut = & $cscExe /nologo /target:exe /optimize+ "/out:$ahk2exeBin" $ahk2exeCs 2>&1 | Out-String
    Assert-True -Name 'ahk2exe.cs 透過 csc.exe 編譯成功' `
        -Condition ($LASTEXITCODE -eq 0 -and [IO.File]::Exists($ahk2exeBin)) `
        -Detail $cscOut.Trim()

    $ahkExe = (& $ahk2exeBin --find 2>$null | Out-String).Trim()
    $findCode = $LASTEXITCODE
    if ($findCode -eq 2 -or [string]::IsNullOrWhiteSpace($ahkExe)) {
        Write-Host '[SKIP] 本機未安裝 AutoHotkey v2，略過 launcher.ahk 與打包執行期測試' -ForegroundColor Yellow
    } else {
        Assert-True -Name "ahk2exe --find 偵測到有效檔案 ($ahkExe)" `
            -Condition ($findCode -eq 0 -and [IO.File]::Exists($ahkExe))

        Write-Host ''
        Write-Host '=== 2. launcher.ahk 核心函式與隔離夾具測試 ===' -ForegroundColor Cyan
        # 建立隔離的 Scoop apps 夾具，避免依賴本機環境或真的啟動 rclone
        $fakeScoopWithCurrent = Join-Path $tmpRoot 'scoop-a'
        New-Item -ItemType Directory -Path (Join-Path $fakeScoopWithCurrent 'apps\rclone\current') -Force | Out-Null
        New-Item -ItemType Directory -Path (Join-Path $fakeScoopWithCurrent 'apps\rclone\1.99.0') -Force | Out-Null
        Set-Content (Join-Path $fakeScoopWithCurrent 'apps\rclone\current\rclone.exe') '' -NoNewline
        Set-Content (Join-Path $fakeScoopWithCurrent 'apps\rclone\1.99.0\rclone.exe') '' -NoNewline

        $fakeScoopVersions = Join-Path $tmpRoot 'scoop-b'
        foreach ($ver in @('1.68.2', '1.100.0', 'nightly', '2.0.0-no-exe')) {
            New-Item -ItemType Directory -Path (Join-Path $fakeScoopVersions "apps\rclone\$ver") -Force | Out-Null
        }
        Set-Content (Join-Path $fakeScoopVersions 'apps\rclone\1.68.2\rclone.exe') '' -NoNewline
        Set-Content (Join-Path $fakeScoopVersions 'apps\rclone\1.100.0\rclone.exe') '' -NoNewline
        Set-Content (Join-Path $fakeScoopVersions 'apps\rclone\nightly\rclone.exe') '' -NoNewline

        # 抽離頂層主流程，僅載入 helpers 函式定義進行單元測試
        $src = [IO.File]::ReadAllText($launcherAhk, [Text.UTF8Encoding]::new($false))
        $lib = "#Requires AutoHotkey v2.0`n#NoTrayIcon`n" + ($src -split '; --- helpers ---', 2)[1]

        function Invoke-AhkSnippet {
            param([string]$TailCode, [hashtable]$EnvOverrides = @{})
            $scriptFile = Join-Path $tmpRoot ("run-" + [guid]::NewGuid().ToString('N') + '.ahk')
            $outFile    = Join-Path $tmpRoot ("out-" + [guid]::NewGuid().ToString('N') + '.txt')
            $body       = $lib + "`n" + $TailCode.Replace('__OUT__', $outFile)
            [IO.File]::WriteAllText($scriptFile, $body, [Text.UTF8Encoding]::new($false))

            $psi = [System.Diagnostics.ProcessStartInfo]::new()
            $psi.FileName = $ahkExe
            $psi.Arguments = "/ErrorStdOut `"$scriptFile`""
            $psi.UseShellExecute = $false
            $psi.RedirectStandardError = $true
            $psi.RedirectStandardOutput = $true
            foreach ($k in $EnvOverrides.Keys) {
                $psi.Environment[$k] = $EnvOverrides[$k]
            }
            $p = [System.Diagnostics.Process]::Start($psi)
            $stderr = $p.StandardError.ReadToEnd()
            $p.WaitForExit(10000) | Out-Null
            $result = if (Test-Path $outFile) { [IO.File]::ReadAllText($outFile, [Text.UTF8Encoding]::new($false)) } else { '' }
            return [pscustomobject]@{ ExitCode = $p.ExitCode; Stderr = $stderr; Output = $result }
        }

        # 2a. 純函式：VersionKey / FindTargetDir
        $pureTail = @'
lines := ""
lines .= "vk_cmp_num=" (StrCompare(VersionKey("1.100.0"), VersionKey("1.68.2"), true) > 0 ? "1" : "0") "`n"
lines .= "vk_cmp_nightly=" (StrCompare(VersionKey("1.68.2"), VersionKey("nightly"), true) > 0 ? "1" : "0") "`n"
lines .= "vk_bigint=" (StrCompare(VersionKey("123456789012345678901"), VersionKey("123456789012345678900"), true) > 0 ? "1" : "0") "`n"
lines .= "find_current=" FindTargetDir("__SCOOP_A__", "rclone", "rclone.exe") "`n"
lines .= "find_highest=" FindTargetDir("__SCOOP_B__", "rclone", "rclone.exe") "`n"
lines .= "find_missing=" FindTargetDir("__SCOOP_B__", "nonexistent", "x.exe") "`n"
FileAppend(lines, "__OUT__", "UTF-8-RAW")
ExitApp()
'@.Replace('__SCOOP_A__', $fakeScoopWithCurrent).Replace('__SCOOP_B__', $fakeScoopVersions)

        $rPure = Invoke-AhkSnippet -TailCode $pureTail
        Assert-True -Name 'launcher.ahk 語法與純函式執行零錯誤' `
            -Condition ($rPure.ExitCode -eq 0 -and [string]::IsNullOrWhiteSpace($rPure.Stderr)) `
            -Detail "Exit=$($rPure.ExitCode) Err=$($rPure.Stderr)"

        $kv = @{}
        foreach ($line in ($rPure.Output -split "`r?`n")) {
            if ($line -match '^([^=]+)=(.*)$') { $kv[$matches[1]] = $matches[2] }
        }

        Assert-True -Name 'VersionKey 正確排序多段數字版本（1.100.0 > 1.68.2）' `
            -Condition ($kv['vk_cmp_num'] -eq '1')

        Assert-True -Name 'VersionKey 將無數字資料夾（nightly）排在版本號之後' `
            -Condition ($kv['vk_cmp_nightly'] -eq '1')

        Assert-True -Name 'VersionKey 超過 20 位超長數字不溢位' `
            -Condition ($kv['vk_bigint'] -eq '1')

        Assert-True -Name 'FindTargetDir 優先選用 current 目錄' `
            -Condition ($kv['find_current'] -eq (Join-Path $fakeScoopWithCurrent 'apps\rclone\current')) `
            -Detail "Got=$($kv['find_current'])"

        Assert-True -Name 'FindTargetDir 無 current 時挑選最高版本並略過缺檔資料夾' `
            -Condition ($kv['find_highest'] -eq (Join-Path $fakeScoopVersions 'apps\rclone\1.100.0')) `
            -Detail "Got=$($kv['find_highest'])"

        Assert-True -Name 'FindTargetDir 找不到應用時回傳空字串' `
            -Condition ($kv['find_missing'] -eq '') `
            -Detail "Got=$($kv['find_missing'])"

        # 2b. GetScoopRoot 4 層優先權測試
        $scoopTail = @'
FileAppend(GetScoopRoot(), "__OUT__", "UTF-8-RAW")
ExitApp()
'@
        # Layer 1: SCOOP 環境變數
        $rL1 = Invoke-AhkSnippet -TailCode $scoopTail -EnvOverrides @{ SCOOP = 'C:/custom/scoop/' }
        Assert-True -Name 'GetScoopRoot 第 1 層：優先讀取 SCOOP 並正規化斜線' `
            -Condition ($rL1.Output -eq 'C:\custom\scoop') `
            -Detail "Got=$($rL1.Output)"

        # Layer 2: PATH 含 \shims\scoop.ps1
        $fakePathScoop = Join-Path $tmpRoot 'path-scoop'
        New-Item -ItemType Directory -Path (Join-Path $fakePathScoop 'shims') -Force | Out-Null
        Set-Content (Join-Path $fakePathScoop 'shims\scoop.ps1') '' -NoNewline
        $rL2 = Invoke-AhkSnippet -TailCode $scoopTail -EnvOverrides @{
            SCOOP = ''
            PATH  = "C:\Windows\System32;`"$(Join-Path $fakePathScoop 'shims')\`""
        }
        Assert-True -Name 'GetScoopRoot 第 2 層：從 PATH 的 \shims\scoop.ps1 推導根目錄' `
            -Condition ($rL2.Output -eq $fakePathScoop) `
            -Detail "Got=$($rL2.Output)"

        # Layer 3: XDG_CONFIG_HOME\scoop\config.json 的 root_path
        $fakeXdg = Join-Path $tmpRoot 'xdg-cfg'
        New-Item -ItemType Directory -Path (Join-Path $fakeXdg 'scoop') -Force | Out-Null
        [IO.File]::WriteAllText((Join-Path $fakeXdg 'scoop\config.json'), '{"root_path": "E:\\my-scoop\\"}', [Text.UTF8Encoding]::new($false))
        $rL3 = Invoke-AhkSnippet -TailCode $scoopTail -EnvOverrides @{
            SCOOP           = ''
            PATH            = 'C:\Windows\System32'
            XDG_CONFIG_HOME = $fakeXdg
        }
        Assert-True -Name 'GetScoopRoot 第 3 層：解析 scoop\config.json 的 root_path' `
            -Condition ($rL3.Output -eq 'E:\my-scoop') `
            -Detail "Got=$($rL3.Output)"

        # Layer 4: 兜底 %USERPROFILE%\scoop
        $fakeHome = Join-Path $tmpRoot 'fake-home'
        New-Item -ItemType Directory -Path $fakeHome -Force | Out-Null
        $rL4 = Invoke-AhkSnippet -TailCode $scoopTail -EnvOverrides @{
            SCOOP           = ''
            PATH            = 'C:\Windows\System32'
            XDG_CONFIG_HOME = (Join-Path $tmpRoot 'no-xdg')
            USERPROFILE     = $fakeHome
        }
        Assert-True -Name 'GetScoopRoot 第 4 層：兜底回傳 %USERPROFILE%\scoop' `
            -Condition ($rL4.Output -eq (Join-Path $fakeHome 'scoop')) `
            -Detail "Got=$($rL4.Output)"

        # 2c. ahk2exe.exe 打包獨立 .exe 並獨立執行驗證
        Write-Host ''
        Write-Host '=== 3. ahk2exe.exe 單檔打包與執行測試 ===' -ForegroundColor Cyan

        $packScript = Join-Path $tmpRoot 'pack-verify.ahk'
        $packOut    = Join-Path $tmpRoot 'pack-out.txt'
        $packExe    = Join-Path $tmpRoot 'launcher-packed.exe'
        $packBody   = $lib + "`n" + @'
FileAppend(VersionKey("1.2.3"), "__OUT__", "UTF-8-RAW")
ExitApp()
'@.Replace('__OUT__', $packOut)
        [IO.File]::WriteAllText($packScript, $packBody, [Text.UTF8Encoding]::new($false))

        $packStdOut = & $ahk2exeBin $packScript $packExe 2>&1 | Out-String
        $packCode = $LASTEXITCODE
        Remove-Item $packScript -Force
        Assert-True -Name 'ahk2exe.exe 成功產出單檔 exe' `
            -Condition ($packCode -eq 0 -and [IO.File]::Exists($packExe) -and (Get-Item $packExe).Length -gt 100KB) `
            -Detail "Exit=$packCode Out=$($packStdOut.Trim())"

        $psiPack = [System.Diagnostics.ProcessStartInfo]::new($packExe, '/ErrorStdOut')
        $psiPack.UseShellExecute = $false
        $psiPack.RedirectStandardError = $true
        $pPack = [System.Diagnostics.Process]::Start($psiPack)
        $packErr = $pPack.StandardError.ReadToEnd()
        $pPack.WaitForExit(10000) | Out-Null
        $packResult = if (Test-Path $packOut) { [IO.File]::ReadAllText($packOut, [Text.UTF8Encoding]::new($false)) } else { '' }
        Assert-True -Name '打包後的單檔 exe 可獨立執行嵌入式 AHK v2 腳本' `
            -Condition ($pPack.HasExited -and $pPack.ExitCode -eq 0 -and [string]::IsNullOrWhiteSpace($packErr) -and $packResult -eq '1:00000000000000000001.00000000000000000002.00000000000000000003') `
            -Detail "Exit=$($pPack.ExitCode) Err=$packErr Out=$packResult"
    }
} finally {
    Remove-Item $tmpRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
Write-Host "=== 結果：$passed passed, $failed failed ===" -ForegroundColor $(if ($failed -eq 0) { 'Green' } else { 'Red' })
if ($failed -gt 0) { exit 1 }
