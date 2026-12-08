# rg-headless-guard.test.ps1 - 驗證 $PROFILE 中無頭模式 rg 防呆函式的正確性與邊界情境
# 用法：pwsh -NoProfile -File C:\Users\artin\Sync\coding\windows-setup\tests\rg-headless-guard.test.ps1

$ErrorActionPreference = 'Stop'

$apiTestDir = 'C:\Users\artin\Sync\coding\api-test'
if (-not (Test-Path $apiTestDir)) {
    throw "測試目標目錄不存在：$apiTestDir"
}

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

# 以子程序啟動無頭 shell 並設定 timeout，避免回歸時永久卡死
function Invoke-HeadlessShell {
    param(
        [string]$Exe,
        [string]$Command,
        [string]$WorkDir = $apiTestDir,
        [int]$TimeoutMs = 8000
    )
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $Exe
    $psi.WorkingDirectory = $WorkDir
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    # 故意不傳 -NoProfile，以載入 shell-env.ps1 寫入的 $PROFILE；尾端補 exit $LASTEXITCODE 讓退出碼如實回傳
    $fullCmd = "$Command; exit `$LASTEXITCODE"
    $psi.Arguments = "-Command `"$($fullCmd -replace '"', '\"')`""

    $proc = [System.Diagnostics.Process]::Start($psi)
    # 刻意不關閉 StandardInput（模擬 AI Agent 保持管道開啟但未送 EOF 的情境）
    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()

    $exited = $proc.WaitForExit($TimeoutMs)
    if (-not $exited) {
        try { $proc.Kill($true) } catch { try { $proc.Kill() } catch { } }
        return [pscustomobject]@{ TimedOut = $true; ExitCode = -1; Stdout = ''; Stderr = 'TIMEOUT' }
    }

    return [pscustomobject]@{
        TimedOut = $false
        ExitCode = $proc.ExitCode
        Stdout   = $stdoutTask.GetAwaiter().GetResult()
        Stderr   = $stderrTask.GetAwaiter().GetResult()
    }
}

Write-Host "=== 1. pwsh 7 無頭防呆實測（模擬開啟未送 EOF 的 stdin 管道）===" -ForegroundColor Cyan

# Case 1: 使用者原始命令（帶 --glob 且無路徑）
$r1 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg -n "font-mono|font-family|--font-mono|mono" --glob "*.{css,scss,ts,tsx,js,jsx,html}"'
Assert-True -Name 'pwsh: 原命令無路徑 + --glob 不卡死且有結果' `
    -Condition (-not $r1.TimedOut -and $r1.ExitCode -eq 0 -and $r1.Stdout -match 'style\.css' -and $r1.Stdout -match 'index\.html') `
    -Detail "TimedOut=$($r1.TimedOut) Exit=$($r1.ExitCode) Err=$($r1.Stderr)"

# Case 2: 管線輸入（必須走 stdin，不可補 '.'）
$r2 = Invoke-HeadlessShell -Exe 'pwsh' -Command '"alpha`nbeta`ngamma" | rg "beta"'
Assert-True -Name 'pwsh: 管線輸入原樣透傳，不誤掃目錄' `
    -Condition (-not $r2.TimedOut -and $r2.ExitCode -eq 0 -and $r2.Stdout.Trim() -eq 'beta') `
    -Detail "TimedOut=$($r2.TimedOut) Exit=$($r2.ExitCode) Out=$($r2.Stdout)"

# Case 3: 空管線輸入（應回傳 exit 1 且無輸出，不可補 '.'）
$r3 = Invoke-HeadlessShell -Exe 'pwsh' -Command '"" | rg "font-mono"'
Assert-True -Name 'pwsh: 空管線輸入回傳無匹配 (exit 1)，不誤掃目錄' `
    -Condition (-not $r3.TimedOut -and $r3.ExitCode -eq 1 -and [string]::IsNullOrWhiteSpace($r3.Stdout)) `
    -Detail "TimedOut=$($r3.TimedOut) Exit=$($r3.ExitCode) Out=$($r3.Stdout)"

# Case 4: 已指定明確檔案路徑（不可重複補 '.'）
$r4 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg -n "mono" public/style.css'
Assert-True -Name 'pwsh: 已指定路徑時不補 "."（只命中 style.css）' `
    -Condition (-not $r4.TimedOut -and $r4.ExitCode -eq 0 -and $r4.Stdout -match '--mono' -and $r4.Stdout -notmatch 'index\.html') `
    -Detail "TimedOut=$($r4.TimedOut) Exit=$($r4.ExitCode) Out=$($r4.Stdout)"

# Case 5: -e 模式旗標 + 無路徑（應補 '.'）
$r5 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg -e "mono" --glob "*.css"'
Assert-True -Name 'pwsh: -e 旗標無路徑時自動補 "."' `
    -Condition (-not $r5.TimedOut -and $r5.ExitCode -eq 0 -and $r5.Stdout -match 'style\.css') `
    -Detail "TimedOut=$($r5.TimedOut) Exit=$($r5.ExitCode) Err=$($r5.Stderr)"

# Case 6: -e 模式旗標 + 已有路徑（不可補 '.'）
$r6 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg -e "mono" public/style.css'
Assert-True -Name 'pwsh: -e 旗標已有路徑時不補 "."' `
    -Condition (-not $r6.TimedOut -and $r6.ExitCode -eq 0 -and $r6.Stdout -match '--mono' -and $r6.Stdout -notmatch 'index\.html') `
    -Detail "TimedOut=$($r6.TimedOut) Exit=$($r6.ExitCode) Out=$($r6.Stdout)"

# Case 7: --files 無路徑（應補 '.'）
$r7 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg --files --glob "*.html"'
Assert-True -Name 'pwsh: --files 無路徑時自動補 "."' `
    -Condition (-not $r7.TimedOut -and $r7.ExitCode -eq 0 -and $r7.Stdout -match 'index\.html') `
    -Detail "TimedOut=$($r7.TimedOut) Exit=$($r7.ExitCode) Err=$($r7.Stderr)"

# Case 8: --version 資訊查詢（不可補 '.'）
$r8 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg --version'
Assert-True -Name 'pwsh: --version 正常輸出不報錯' `
    -Condition (-not $r8.TimedOut -and $r8.ExitCode -eq 0 -and $r8.Stdout -match '^ripgrep ') `
    -Detail "TimedOut=$($r8.TimedOut) Exit=$($r8.ExitCode) Out=$($r8.Stdout)"

# Case 9: 短旗標連寫 + 帶值參數（-ng "*.css" -C 1）且無路徑
$r9 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg -ng "*.css" -C 1 "mono"'
Assert-True -Name 'pwsh: 短旗標連寫 (-ng "*.css" -C 1) 正確識別無路徑並補 "."' `
    -Condition (-not $r9.TimedOut -and $r9.ExitCode -eq 0 -and $r9.Stdout -match 'style\.css') `
    -Detail "TimedOut=$($r9.TimedOut) Exit=$($r9.ExitCode) Err=$($r9.Stderr)"

# Case 10: -- 雙短橫線分隔符（PowerShell 需引號保留 '--' 才不會被函式綁定器吃掉）
$r10 = Invoke-HeadlessShell -Exe 'pwsh' -Command "rg -F '--' '--mono'"
Assert-True -Name 'pwsh: -- 後接以 - 開頭的搜尋字串正確補 "."' `
    -Condition (-not $r10.TimedOut -and $r10.ExitCode -eq 0 -and $r10.Stdout -match 'style\.css') `
    -Detail "TimedOut=$($r10.TimedOut) Exit=$($r10.ExitCode) Err=$($r10.Stderr)"

# Case 11: -- 雙短橫線 + 明確路徑
$r11 = Invoke-HeadlessShell -Exe 'pwsh' -Command "rg -F '--' '--mono' public/style.css"
Assert-True -Name 'pwsh: -- 後接搜尋字串與路徑時不重複補 "."' `
    -Condition (-not $r11.TimedOut -and $r11.ExitCode -eq 0 -and $r11.Stdout -match '--mono' -and $r11.Stdout -notmatch 'style-modals\.css') `
    -Detail "TimedOut=$($r11.TimedOut) Exit=$($r11.ExitCode) Out=$($r11.Stdout)"

# Case 12: --generate 資訊生成旗標（不可補 '.'）
$r12 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg --generate complete-powershell'
Assert-True -Name 'pwsh: --generate 旗標不補 "." 且正常輸出' `
    -Condition (-not $r12.TimedOut -and $r12.ExitCode -eq 0 -and $r12.Stdout -match 'Register-ArgumentCompleter') `
    -Detail "TimedOut=$($r12.TimedOut) Exit=$($r12.ExitCode) Err=$($r12.Stderr)"

# Case 13: -g "*.html"（值含 'h'）與 -g "*.md"（值尾含 'd'）不可誤判
$r13 = Invoke-HeadlessShell -Exe 'pwsh' -Command 'rg -g "*.html" "input-mono"'
Assert-True -Name 'pwsh: -g "*.html" 正常補 "." 並命中 index.html' `
    -Condition (-not $r13.TimedOut -and $r13.ExitCode -eq 0 -and $r13.Stdout -match 'index\.html') `
    -Detail "TimedOut=$($r13.TimedOut) Exit=$($r13.ExitCode) Out=$($r13.Stdout)"

Write-Host "`n=== 2. Windows PowerShell 5.1 相容性實測 ===" -ForegroundColor Cyan
$rPs5 = Invoke-HeadlessShell -Exe 'powershell.exe' -Command 'rg -n "mono" --glob "*.css"'
Assert-True -Name 'PS 5.1: 無頭載入與 rg 防呆正常運作' `
    -Condition (-not $rPs5.TimedOut -and $rPs5.ExitCode -eq 0 -and $rPs5.Stdout -match 'style\.css') `
    -Detail "TimedOut=$($rPs5.TimedOut) Exit=$($rPs5.ExitCode) Err=$($rPs5.Stderr)"

Write-Host "`n=== 3. 非無頭狀態不應註冊包裝函式 ===" -ForegroundColor Cyan
$tmpProbe = [IO.Path]::GetTempFileName()
try {
    # 不重導 stdout/stdin（模擬真正互動式終端 -NoExit），將結果寫入暫存檔檢查
    $pInt = Start-Process -FilePath 'pwsh' -WindowStyle Hidden -PassThru -Wait `
        -ArgumentList @('-NoExit', '-Command', "(Get-Command rg).CommandType | Out-File -FilePath '$tmpProbe' -Encoding utf8; exit")
    $cmdType = (Get-Content -Path $tmpProbe -Raw).Trim()
    Assert-True -Name '非無頭 (-NoExit 且無重導) 時 rg 維持 Application 原生命令' `
        -Condition ($cmdType -eq 'Application') `
        -Detail "CommandType=$cmdType"
} finally {
    Remove-Item -Path $tmpProbe -ErrorAction SilentlyContinue
}

Write-Host "`n測試結果：$passed 通過，$failed 失敗" -ForegroundColor $(if ($failed -eq 0) { 'Green' } else { 'Red' })
if ($failed -gt 0) { exit 1 }
