# shell-env.ps1 - 寫入 Bash (~/.bashrc) 與 PowerShell ($PROFILE) 的環境設定（含 venv 自動啟動）
# 執行：
#   irm https://raw.githubusercontent.com/Artin0123/windows-setup/refs/heads/main/shell-env.ps1 | iex
# 以標記區塊管理，可重複執行（已存在就原地更新，不會重複寫入）。
# 前提：標記區塊只由本腳本維護、不手動編輯；唯一要人填的是個人金鑰與憑證路徑（EXA_API_KEY、KEENABLE_API_KEY、GOOGLE_APPLICATION_CREDENTIALS）。
#
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯；本機請用 pwsh 執行）

# CurrentUserCurrentHost profile：WindowsPowerShell (PS5) 一律設定；pwsh (PowerShell 7+) 則在偵測到環境中有安裝時才加入
$docDir = [Environment]::GetFolderPath('MyDocuments')
$hasPwsh = ($PSVersionTable.PSEdition -eq 'Core') -or
    [bool](Get-Command pwsh -ErrorAction SilentlyContinue) -or
    ($env:ProgramFiles -and [IO.File]::Exists([IO.Path]::Combine($env:ProgramFiles, 'PowerShell\7\pwsh.exe')))

$psTargets = @(
    if ($hasPwsh) { (Join-Path $docDir 'PowerShell\Microsoft.PowerShell_profile.ps1') }
    (Join-Path $docDir 'WindowsPowerShell\Microsoft.PowerShell_profile.ps1')
)

# 無頭判定：profile 的 SHELL_ENV 區塊（檔頭）與 NATIVE_VENV 區塊（檔尾）各內嵌一份，
# 在區塊字串裡放一行 __HEADLESS_SNIPPET__ 再 .Replace 即可。產出變數 $__isHeadless。
$HeadlessSnippet = (@'
# === 無頭判定 ===
# 輸出被重導，或以 -NonInteractive / -EncodedCommand / -File / -Command 啟動者視為無頭（不畫 prompt、不註冊熱鍵）。
# 例外：帶 -NoExit 者一定是互動——VSCode/Cursor 終端就是以「-NoExit -Command 注入 shell integration」啟動，
# 以此判斷，不必依賴 TERM_PROGRAM 這類宿主專屬的環境變數。
$__cl = [Environment]::GetCommandLineArgs()
$__isHeadless = [Console]::IsOutputRedirected -or [bool]($__cl -match '^-(NonI|NonInteractive)$') -or
    (-not [bool]($__cl -match '^-noe') -and [bool]($__cl -match '^-(c|command|e|ec|encodedcommand|f|file)$'))
'@ -replace "`r`n", "`n").Trim("`n")

$utf8Bom   = New-Object System.Text.UTF8Encoding($true)
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

function Read-Utf8Text {
    param([string]$Path)
    if (-not (Test-Path $Path)) { return "" }
    # 明確以 UTF-8 讀取（5.1 的 Get-Content 會把無 BOM 的 UTF-8 當 ANSI，中文變亂碼）
    return ([System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8) -replace "`r`n", "`n" -replace "`r", "`n")
}

# $Text 與 $Inner 皆為 LF 換行。回傳更新後的文字。
function Set-ManagedBlock {
    param(
        [string]$Text,
        [string]$StartMarker,
        [string]$EndMarker,
        [string]$Inner,
        [switch]$Append                    # 新區塊放檔尾而非檔頭（venv 的 prompt 包裝必須在其他設定之後）
    )
    # 設計前提：這些檔案的標記區塊一律由本腳本自動維護、不手動編輯，
    # 所以不處理「沒有標記的舊內容」或「標記被改壞」的情況。
    $block = $StartMarker + "`n" + $Inner.Trim("`n") + "`n" + $EndMarker

    # 1. 已有標記區塊：第一個原地更新，其餘重複的移除（不用 [regex]::Replace，避免 $_ 之類被展開）
    $pattern = '(?s)' + [regex]::Escape($StartMarker) + '.*?' + [regex]::Escape($EndMarker)
    $found = [regex]::Matches($Text, $pattern)
    if ($found.Count -gt 0) {
        $sb = New-Object System.Text.StringBuilder
        $pos = 0
        $first = $true
        foreach ($m in $found) {
            [void]$sb.Append($Text.Substring($pos, $m.Index - $pos))
            if ($first) { [void]$sb.Append($block); $first = $false }
            $pos = $m.Index + $m.Length
        }
        [void]$sb.Append($Text.Substring($pos))
        return $sb.ToString()
    }

    # 2. 全新：預設放在檔案最前面；-Append 放檔尾
    if ([string]::IsNullOrWhiteSpace($Text)) { return $block + "`n" }
    if ($Append) { return $Text.TrimEnd("`n") + "`n`n" + $block + "`n" }
    return $block + "`n`n" + $Text.TrimStart("`n")
}

# ------------------------------------------------------------------------------
# 1. Bash (~/.bashrc)
# ------------------------------------------------------------------------------
$bashrcPath = Join-Path $HOME ".bashrc"
$bashInner = @'
export TERM=xterm-256color
export EDITOR=notepad.exe
shopt -s histappend
export HISTCONTROL=ignoreboth
# 關閉 MSYS 自動路徑轉換：原因與影響見 ./docs/msys-no-pathconv.md
export MSYS_NO_PATHCONV=1
# bash -c 時 TMPDIR 為空，"$TMPDIR/x" 會落到 /x（git 安裝目錄）；改用 LOCALAPPDATA 避免 MSYS_NO_PATHCONV=1 下 /tmp 不轉換
if [ -n "$LOCALAPPDATA" ]; then export TMPDIR="${LOCALAPPDATA//\\//}/Temp"; fi
# cmd 開關修復（argv 層）：依 MSYS_NO_PATHCONV 是否存在決定補/削斜線，只處理第一個 /c、/k 之前的開關區（含 cmd /cver）；
# 不涵蓋 env/timeout/command/完整路徑/$COMSPEC 等間接呼叫。
_cmdsw() { local a=() sw=1 x
  for x in "$@"; do
    if [ $sw = 1 ]; then
      if [ -n "${MSYS_NO_PATHCONV+x}" ]; then case "$x" in //[A-Za-z]*) x="${x#/}";; esac
      else case "$x" in /[A-Za-z]*) x="/$x";; esac; fi
      case "${x#/}" in [cCkK]*) sw=0;; esac
    fi
    a+=("$x")
  done; command cmd "${a[@]}"; }
cmd() { _cmdsw "$@"; }; cmd.exe() { _cmdsw "$@"; }
# 具名工具單斜線旗標修復：只處理單一段、字母或 ? 開頭的 token（不動 //server/share 與 /tmp/x）；
# 採具名白名單而非 DEBUG trap（trap 屬輸入端 lexer，易誤傷）。
_sf() { local t="$1"; shift; local a=() x
  for x in "$@"; do
    if [ -n "${MSYS_NO_PATHCONV+x}" ]; then case "$x" in //[A-Za-z?]*) [[ "${x#//}" != */* ]] && x="${x#/}";; esac
    else case "$x" in /[A-Za-z?]*) [[ "${x#/}" != */* ]] && x="/$x";; esac; fi
    a+=("$x")
  done; command "$t" "${a[@]}"; }
taskkill() { _sf taskkill "$@"; }; tasklist() { _sf tasklist "$@"; }; findstr() { _sf findstr "$@"; }
'@ -replace "`r`n", "`n"

$bashOld = Read-Utf8Text $bashrcPath
$bashNew = Set-ManagedBlock -Text $bashOld -StartMarker '# === SHELL_ENV_START ===' -EndMarker '# === SHELL_ENV_END ===' -Inner $bashInner
if ($bashNew -ne $bashOld) {
    [System.IO.File]::WriteAllText($bashrcPath, $bashNew, $utf8NoBom)    # bashrc：UTF-8 無 BOM + LF
    Write-Host "[Bash] 已更新 $bashrcPath 的環境變數區塊。" -ForegroundColor Green
} else {
    Write-Host "[Bash] 環境變數區塊已是最新，跳過。" -ForegroundColor Yellow
}


# ------------------------------------------------------------------------------
# 2. PowerShell ($PROFILE)
# ------------------------------------------------------------------------------
$psInner = @'
# 效能原則：此檔每個新 pwsh 行程都會執行，熱路徑一律用 .NET BCL（[IO.*]、::new）而非 cmdlet 或 New-Object，
# 避免觸發模組自動載入（實測每次啟動可省 ~150ms+）。
#
# ⚠️ 刻意不用 scoop 的 current junction（scoop\apps\git\current\bin），改用版本目錄掃描：
# junction 路徑會被外部程式快取或寫入登錄，scoop 更新換版後會指錯失效（見 v2rayN #5759）。
# 掃描成本幾乎全來自首次呼叫 .NET 型別初始化（非磁碟 I/O），快取+驗證或 C# shim 實測反而更慢，故維持現狀。
$__scoop = if (-not [string]::IsNullOrWhiteSpace($env:SCOOP)) { $env:SCOOP.Trim().Replace('/', '\').TrimEnd('\') }
if (-not $__scoop -and $env:PATH) {
    foreach ($__p in ($env:PATH -split ';')) {
        $__d = $__p.Replace('/', '\').Trim(' ', '"', '\')
        if ($__d.Length -gt 6 -and $__d.EndsWith('\shims', [StringComparison]::OrdinalIgnoreCase) -and [IO.File]::Exists("$__d\scoop.ps1")) {
            $__scoop = $__d.Substring(0, $__d.Length - 6); break
        }
    }
}
if (-not $__scoop) {
    $__cfg = [IO.Path]::Combine($(if ([string]::IsNullOrWhiteSpace($env:XDG_CONFIG_HOME)) { "$HOME\.config" } else { $env:XDG_CONFIG_HOME }), 'scoop\config.json')
    if ([IO.File]::Exists($__cfg)) {
        try {
            $__m = [regex]::Match([IO.File]::ReadAllText($__cfg, [Text.Encoding]::UTF8), '"root_path"\s*:\s*"((?:[^"\\]|\\.)+)"')
            if ($__m.Success) { $__scoop = [regex]::Unescape($__m.Groups[1].Value).Trim().Replace('/', '\').TrimEnd('\') }
        } catch { }
    }
}
if (-not $__scoop) { $__scoop = "$HOME\scoop" }

$GitBashBin = $null
$gitApps = "$__scoop\apps\git"
if ([IO.Directory]::Exists($gitApps)) {
    $bestName = $null; $bestVer = $null
    foreach ($d in [IO.Directory]::EnumerateDirectories($gitApps)) {
        $n = [IO.Path]::GetFileName($d)
        if ($n -notmatch '^\d+(\.\d+)+') { continue }
        if (-not [IO.File]::Exists([IO.Path]::Combine($d, 'bin\bash.exe'))) { continue }
        # 只取開頭的數字版本：scoop 目錄名可能帶 .windows.1 之類後綴，直接轉 [version] 會丟例外，讓每個新視窗都報錯
        $v = [version][regex]::Match($n, '^\d+(\.\d+){1,3}').Value
        if ($null -eq $bestVer -or $v -gt $bestVer) { $bestName = $n; $bestVer = $v }
    }
    if ($bestName) { $GitBashBin = [IO.Path]::Combine($gitApps, $bestName, 'bin') }
}

if ($GitBashBin -and (($env:Path -split ';') -notcontains $GitBashBin)) {
    $env:Path = "$GitBashBin;$env:Path"
}

# Console 編碼（stdin／stdout 雙向）：PS5 與 pwsh 7 都要設，
# 因為 IDE／工具無頭啟動 pwsh 7 時會建隱藏 console，code page 會回落系統 OEM（如 936）導致亂碼。
[console]::InputEncoding = [console]::OutputEncoding = [System.Text.Encoding]::UTF8

# 以下兩項僅 PS5 需要（pwsh 7 預設已是 UTF-8 無 BOM）；PS5 餵給 native 程式 stdin 必須用無 BOM 的 UTF-8
if ($PSVersionTable.PSVersion.Major -le 5) {
    $PSDefaultParameterValues['*:Encoding'] = 'utf8'
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
}

# 未手動指定 GOOGLE_CLOUD_PROJECT 時，自動從 GOOGLE_APPLICATION_CREDENTIALS JSON 讀取 project_id
if ([string]::IsNullOrWhiteSpace($env:GOOGLE_CLOUD_PROJECT) -and
    -not [string]::IsNullOrWhiteSpace($env:GOOGLE_APPLICATION_CREDENTIALS) -and
    [IO.File]::Exists($env:GOOGLE_APPLICATION_CREDENTIALS)) {
    try {
        $__gacText = [IO.File]::ReadAllText($env:GOOGLE_APPLICATION_CREDENTIALS, [System.Text.Encoding]::UTF8)
        $__gacMatch = [regex]::Match($__gacText, '"project_id"\s*:\s*"([^"]+)"')
        if ($__gacMatch.Success) { $env:GOOGLE_CLOUD_PROJECT = $__gacMatch.Groups[1].Value }
    } catch { }
}

__HEADLESS_SNIPPET__
# 互動熱鍵（Alt+`）：僅在輸入列為空（或全空白）時觸發，避免覆蓋正在打字的指令，也防 PS5 升級預填後連按第二下誤執行。
# - PS5：送出帶一次性標記的 "Clear-Host; pwsh -NoLogo" 升級至 pwsh 7（繼承 cwd 與 PATH/.venv，不顯示版本橫幅），並在 pwsh 退出後清掉標記以免污染後續手動 pwsh。
# - pwsh 7：一般互動直接填入服務啟動指令並按 Enter；若帶有 PS5 升級標記，則先清空啟動期間殘留的鍵盤緩衝（防連按誤觸），
#   再透過 Reflection.Emit 呼叫 WriteConsoleInputW（~25ms，避開 Add-Type 觸發 Roslyn 耗時 ~450ms）注入一次合成 Alt+` 讓 ReadLine 預填指令但不按 Enter。
# 效能：一般 pwsh 7 啟動不經 Reflection.Emit（0ms 額外開銷）；無頭行程立刻清除殘留標記且不註冊熱鍵。
if ($PSVersionTable.PSVersion.Major -le 5 -and -not $__isHeadless) {
    try {
        Set-PSReadLineKeyHandler -Chord 'Alt+`' -BriefDescription 'UpgradeToPwsh' `
            -Description 'Clear screen and start pwsh with prefilled command (empty line only)' -ScriptBlock {
            $line = $null; $cursor = $null
            [Microsoft.PowerShell.PSConsoleReadLine]::GetBufferState([ref]$line, [ref]$cursor)
            if (-not [string]::IsNullOrWhiteSpace($line)) { return }
            [Microsoft.PowerShell.PSConsoleReadLine]::RevertLine()
            [Microsoft.PowerShell.PSConsoleReadLine]::Insert(' [Environment]::SetEnvironmentVariable("__PWSH_PREFILL","1"); Clear-Host; try { pwsh -NoLogo } finally { [Environment]::SetEnvironmentVariable("__PWSH_PREFILL",$null) }')
            [Microsoft.PowerShell.PSConsoleReadLine]::AcceptLine()
        }
    } catch { }
} elseif ($PSVersionTable.PSVersion.Major -ge 7) {
    # 無論是否無頭，一律先讀出並清除 __PWSH_PREFILL，防止洩漏給子程序（python / git / 巢狀 pwsh）
    $__fromPs5 = [Environment]::GetEnvironmentVariable('__PWSH_PREFILL') -eq '1'
    if ($__fromPs5) { [Environment]::SetEnvironmentVariable('__PWSH_PREFILL', $null) }
    $global:__pwshPrefillPending = $false

    if (-not $__isHeadless) {
        $__hotkeyBound = $false
        try {
            Set-PSReadLineKeyHandler -Chord 'Alt+`' -BriefDescription 'StartLocalServer' `
                -Description 'Start local server (empty line only; prefill only when upgraded from PS5)' -ScriptBlock {
                $pending = $global:__pwshPrefillPending
                $global:__pwshPrefillPending = $false
                $line = $null; $cursor = $null
                [Microsoft.PowerShell.PSConsoleReadLine]::GetBufferState([ref]$line, [ref]$cursor)
                if (-not [string]::IsNullOrWhiteSpace($line)) { return }

                $cmd = '$env:ANTIGRAVITY_CDE = ''true''; $env:AGY_CLI_DISABLE_AUTO_UPDATE = ''true''; $env:AGY_METRICS_OPEN_BROWSER = ''1''; python "$env:USERPROFILE\.gemini\config\plugins\agy-metrics\server.py"'
                # $cmd = '$env:OPENCODE_PASSWORD = " "; opencode serve --hostname 0.0.0.0'
                # $cmd = 'pi-web -H 0.0.0.0 --no-open'

                [Microsoft.PowerShell.PSConsoleReadLine]::RevertLine()
                [Microsoft.PowerShell.PSConsoleReadLine]::Insert(" $cmd")
                if (-not $pending) {
                    [Microsoft.PowerShell.PSConsoleReadLine]::AcceptLine()
                }
            }
            $__hotkeyBound = $true
        } catch { }

        # 僅在熱鍵註冊成功、從 PS5 升級而來且 stdin 為真實主控台時，以 Reflection.Emit 備妥後清空殘留按鍵並注入一次合成 Alt+` 觸發預填
        if ($__hotkeyBound -and $__fromPs5 -and -not [Console]::IsInputRedirected) {
            try {
                if (-not $global:__k32InjectType) {
                    $__ab = [Reflection.Emit.AssemblyBuilder]::DefineDynamicAssembly([Reflection.AssemblyName]::new('__PwshK32'), [Reflection.Emit.AssemblyBuilderAccess]::Run)
                    $__tb = $__ab.DefineDynamicModule('M').DefineType('K32', 'Public,Abstract,Sealed')
                    $__tb.DefinePInvokeMethod('GetStdHandle', 'kernel32.dll', 'Public,Static,PinvokeImpl', 'Standard', [IntPtr], @([int]), 'Winapi', 'Unicode').SetImplementationFlags('PreserveSig')
                    $__tb.DefinePInvokeMethod('WriteConsoleInputW', 'kernel32.dll', 'Public,Static,PinvokeImpl', 'Standard', [bool], @([IntPtr], [byte[]], [uint32], [uint32].MakeByRefType()), 'Winapi', 'Unicode').SetImplementationFlags('PreserveSig')
                    $global:__k32InjectType = $__tb.CreateType()
                }
                $__h = $global:__k32InjectType::GetStdHandle(-10)
                if ($__h -ne [IntPtr]::Zero -and $__h -ne [IntPtr]::new(-1)) {
                    # 兩筆 20-byte Win32 INPUT_RECORD（KeyDown + KeyUp）：EventType=1, bKeyDown=1/0, Repeat=1, VK_OEM_3=0xC0, Scan=0x29, Char='`'(0x60), LEFT_ALT=2
                    $__buf = [byte[]]::new(40)
                    $__buf[0] = 1; $__buf[4] = 1; $__buf[8] = 1; $__buf[10] = 0xC0; $__buf[12] = 0x29; $__buf[14] = 0x60; $__buf[16] = 2
                    [Buffer]::BlockCopy($__buf, 0, $__buf, 20, 20); $__buf[24] = 0
                    $__written = [uint32]0
                    while ([Console]::KeyAvailable) { $null = [Console]::ReadKey($true) }
                    if ($global:__k32InjectType::WriteConsoleInputW($__h, $__buf, [uint32]2, [ref]$__written) -and $__written -eq 2) {
                        $global:__pwshPrefillPending = $true
                    }
                }
            } catch { }
        }
    }
}

# 無頭且 stdin 被重導時的 rg 防呆：無路徑且非管線輸入時補 '.'，避免等未送 EOF 的管道卡死；互動終端零介入。
# 已知限制／刻意的取捨：
#   1. 函式不把 exit code 透傳成 $?／||／&& 的成敗（原生 rg 會）；判斷成敗請用 $LASTEXITCODE（有正確透傳）。
#   2. '< 檔案' 重導的 stdin 也會被本防呆改成搜尋 cwd：無頭下繼承 stdin 幾乎都是意外，
#      且與 rg 對不可讀 stdin 的 './' 回退語意一致（rg --debug 可見此 heuristic）。
#   3. 吃值選項白名單需在 rg 升級時對照 rg --help 同步（rg 15.2 已核對）。漏列時有兜底：誤判只會退化為
#      「rg 讀到空 stdin、exit 1」而非卡死；白名單僅影響結果品質（能否補 '.' 搜 cwd），不是正確性關鍵。
#   4. 僅 Windows：'rg.exe' + ';' 分隔的 PATH 掃描是平台專屬，非 Windows 下不介入。
if ($env:OS -eq 'Windows_NT' -and $__isHeadless -and [Console]::IsInputRedirected) {
    function global:rg {
        if ($global:__rgPathKey -ne $env:PATH -or -not $global:__rgExe) {
            $global:__rgPathKey = $env:PATH; $global:__rgExe = $null
            foreach ($d in ($env:PATH -split ';')) {
                if (-not $d) { continue }
                $c = [IO.Path]::Combine($d.Trim('"'), 'rg.exe')
                if ([IO.File]::Exists($c)) { $global:__rgExe = $c; break }
            }
        }
        if (-not $global:__rgExe) { throw [System.Management.Automation.CommandNotFoundException]::new("The term 'rg' is not recognized.") }
        if ($MyInvocation.ExpectingInput) { $input | & $global:__rgExe @args; return }

        $pos = 0; $hasPat = $false; $skipNext = $false; $literal = $false; $sawStdin = $false
        foreach ($a in $args) {
            $s = [string]$a
            if ($skipNext) { $skipNext = $false; continue }
            if ($literal)  { if ($s -eq '-') { $sawStdin = $true }; $pos++; continue }
            if ($s -eq '--') { $literal = $true; continue }
            if ($s -eq '-') { $sawStdin = $true; $pos++; continue }
            if (-not $s.StartsWith('-')) { $pos++; continue }
            if ($s.StartsWith('--')) {
                if ($s -cmatch '^--(?:regexp|file)(?:=.*)?$|^--files$') { $hasPat = $true }
                if ($s -cmatch '^--(?:after-context|before-context|colors?|context(?:-separator)?|dfa-size-limit|encoding|engine|field-(?:context|match)-separator|file|ignore-file|i?glob|hostname-bin|hyperlink-format|max-(?:columns|count|depth|filesize)|path-separator|pre(?:-glob)?|regex(?:-size-limit|p)|replace|sortr?|threads|type(?:-(?:add|clear|not))?)$') {
                    $skipNext = $true
                }
                continue
            }
            if ($s -cmatch '^-[^-ABCEefgjMmdrtT]*[ef]') { $hasPat = $true }
            if ($s -cmatch '^-[^-ABCEefgjMmdrtT]*[ABCEefgjMmdrtT]$') { $skipNext = $true }
        }

        # $skipNext 掃完仍為 true = 結尾吃值選項缺值，rg 必然自行報錯，不可補 '.'（會被吃成選項值、仍無路徑而卡死）；
        # --version／--help／-V／-h 等資訊旗標不需特判：rg 在處理路徑前即退出，補 '.' 無害或自然 pass-through。
        if (-not $skipNext -and (($hasPat -and $pos -eq 0) -or (-not $hasPat -and $pos -eq 1))) {
            $a2 = @($args) + '.'; & $global:__rgExe @a2
        } elseif ($sawStdin) {
            & $global:__rgExe @args          # 明確 '-' 路徑 = 使用者指名要繼承的 stdin，原樣轉發
        } else {
            # 兜底（閉集合關鍵）：以空管線切斷繼承的 stdin。白名單漏列／未來 rg 新語法造成的誤判，
            # rg 只會讀到立即 EOF 的空 stdin（exit 1）而非卡死在未送 EOF 的繼承管道；
            # 有明確路徑時 rg 本就不讀 stdin，此舉零副作用。
            $null | & $global:__rgExe @args
        }
    }
}
'@ -replace "`r`n", "`n"

# 兩個 profile 內容相同（版本差異用內部 gate 處理）
$psInner = $psInner.Replace('__HEADLESS_SNIPPET__', $HeadlessSnippet)
foreach ($psProfilePath in $psTargets) {
    $psDir = Split-Path $psProfilePath
    if (-not (Test-Path $psDir)) { New-Item -ItemType Directory -Force -Path $psDir | Out-Null }

    $psOld = Read-Utf8Text $psProfilePath
    $psNew = Set-ManagedBlock -Text $psOld -StartMarker '# === SHELL_ENV_START ===' -EndMarker '# === SHELL_ENV_END ===' -Inner $psInner
    if ($psNew -ne $psOld) {
        # $PROFILE：UTF-8 含 BOM + CRLF
        [System.IO.File]::WriteAllText($psProfilePath, ($psNew -replace "`n", "`r`n"), $utf8Bom)
        Write-Host "[PowerShell] 已更新 $psProfilePath 的環境設定區塊。" -ForegroundColor Green
    } else {
        Write-Host "[PowerShell] 環境設定區塊已是最新，跳過：$psProfilePath" -ForegroundColor Yellow
    }
}

# 環境變數占位（EXA_API_KEY、KEENABLE_API_KEY、GOOGLE_APPLICATION_CREDENTIALS 空值占位；GOOGLE_CLOUD_LOCATION 強制覆蓋為 'global'；GOOGLE_CLOUD_PROJECT 由 SHELL_ENV 自動從憑證 JSON 讀取）：
# 只放 pwsh 的 $PROFILE 最前面（USER_ENV → SHELL_ENV → NATIVE_VENV_AUTO_ACTIVATE）；
# 一般項目門檻是「檔案裡有沒有賦值行」——使用者填過值之後，此段永遠不會再動它；標記 Force = $true 者則會強制更新為指定值。
#
# ※ 不設定 AGENT_BROWSER_EXECUTABLE_PATH（不指向 msedge.exe）的原因：
#    Windows 上的 msedge.exe 啟動後會將工作交接給子程序或背景程序，並立刻讓父程序以 exit code 0 結束；
#    agent-browser 會監控自己啟動的父程序，在 DevToolsActivePort 寫入前看到 exit code 0 就會判定閃退而失敗
#    （即使搭配獨立 --profile / --session 亦然）。改以 `agent-browser install` 安裝獨立的 Chrome for Testing 即可正常自動啟動。
$envPlaceholders = @(
    @{ Name = 'EXA_API_KEY';                    Line = "`$env:EXA_API_KEY = ''" }
    @{ Name = 'KEENABLE_API_KEY';               Line = "`$env:KEENABLE_API_KEY = ''" }
    @{ Name = 'GOOGLE_CLOUD_LOCATION';          Line = "`$env:GOOGLE_CLOUD_LOCATION = 'global'"; Force = $true }
    @{ Name = 'GOOGLE_APPLICATION_CREDENTIALS'; Line = "`$env:GOOGLE_APPLICATION_CREDENTIALS = ''" }
)
foreach ($psProfilePath in ($psTargets | Where-Object { $_ -notmatch 'WindowsPowerShell' })) {
    $psCur = Read-Utf8Text $psProfilePath
    $startMarker = '# === USER_ENV_START ==='
    $endMarker   = '# === USER_ENV_END ==='
    $userEnvPattern = '(?s)' + [regex]::Escape($startMarker) + '\n?(.*?)\n?' + [regex]::Escape($endMarker)
    $m = [regex]::Match($psCur, $userEnvPattern)
    $cleanedCount = 0

    if ($m.Success) {
        $rawLines   = @($m.Groups[1].Value -split "`n" | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
        $validLines = @($rawLines | Where-Object { $_ -match '^\s*\$(?:env:[A-Za-z_][A-Za-z0-9_]*|\{env:[^}]+\})\s*=' })
        $cleanedCount = $rawLines.Count - $validLines.Count
        $inner = if ($validLines.Count -gt 0) { ($validLines -join "`n") + "`n" } else { "" }
        $psNew = $psCur.Substring(0, $m.Index) + $startMarker + "`n" + $inner + $endMarker + $psCur.Substring($m.Index + $m.Length)
    } else {
        $psNew = $psCur
    }

    $forcedNames = @()
    foreach ($entry in ($envPlaceholders | Where-Object { $_.Force })) {
        $linePat = '(?m)^\s*\$env:' + [regex]::Escape($entry.Name) + '\s*=.*$'
        $targetLine = $entry.Line
        $psUpdated = [regex]::Replace($psNew, $linePat, { param($match)
            if ($match.Value.Trim() -ne $targetLine) { return $targetLine }
            return $match.Value
        })
        if ($psUpdated -ne $psNew) {
            $psNew = $psUpdated
            $forcedNames += $entry.Name
        }
    }

    $missing = @($envPlaceholders | Where-Object { $psNew -notmatch ('(?m)^\s*\$env:' + [regex]::Escape($_.Name) + '\s*=') })
    if ($missing.Count -gt 0) {
        $addLines = ($missing | ForEach-Object { $_.Line }) -join "`n"
        $endIdx = $psNew.IndexOf($endMarker)
        if ($endIdx -ge 0) {
            $before = $psNew.Substring(0, $endIdx)
            if (-not $before.EndsWith("`n")) { $before += "`n" }
            $psNew = $before + $addLines + "`n" + $psNew.Substring($endIdx)
        } else {
            # 全新時插在檔頭（SHELL_ENV 之前），讓需要手動填寫的設定在最上方一目了然
            $envBlock = $startMarker + "`n" + $addLines + "`n" + $endMarker
            $psNew = if ([string]::IsNullOrWhiteSpace($psNew)) { $envBlock + "`n" } else { $envBlock + "`n`n" + $psNew.TrimStart("`n") }
        }
    }

    if ($psNew -ne $psCur) {
        [System.IO.File]::WriteAllText($psProfilePath, ($psNew -replace "`n", "`r`n"), $utf8Bom)
        if ($cleanedCount -gt 0) {
            Write-Host "[PowerShell] 已清理 USER_ENV 區塊內 $cleanedCount 行非變數語句。" -ForegroundColor Yellow
        }
        if ($forcedNames.Count -gt 0) {
            Write-Host "[PowerShell] 已將 $($forcedNames -join ', ') 覆蓋為預設值。" -ForegroundColor Yellow
        }
        if ($missing.Count -gt 0) {
            Write-Host "[PowerShell] 已補上 $(($missing | ForEach-Object { $_.Name }) -join ', ') 環境變數設定。" -ForegroundColor Yellow
        }
    }
}

# ------------------------------------------------------------------------------
# 3. venv 自動啟動：PowerShell 引擎（寫入兩個 profile 的檔尾）
# ------------------------------------------------------------------------------
# 區塊必須放檔尾：prompt 函式要包住前面所有設定留下的 prompt。
# PS5 不做任何轉導：期待 5.1 的呼叫端得到真 5.1 語意；互動的「升級到 7」由上面的 Alt+` 熱鍵處理（巢狀，非轉導）。
$venvPsInner = @'
__HEADLESS_SNIPPET__

# 1. 歷史紀錄與提示色最佳化（僅互動：避免無頭行程載入 PSReadLine 模組）
if (-not $__isHeadless) {
    Set-PSReadLineOption -HistoryNoDuplicates -AddToHistoryHandler {
        param([string]$line)
        if ([string]::IsNullOrWhiteSpace($line)) { return $false }
        if ($line.StartsWith(" ")) { return $false }
        return $true
    }
    # 補全提示改用 256 色中性灰 244（#808080）：避開預設 238（#444444）在 Zed 深色主題下幾乎隱形，
    # 也避開 ANSI Dim（2m）在 Win10 舊版 ConPTY（如 Cursor/VS Code 預設）被剝除退回亮白的問題，深淺主題皆穩定辨識；
    # 並將 Parameter 改為 Gray（37m）讓「已輸入（含參數）vs 補全提示」皆清晰區分；
    # 獨立 try/catch 避免全新 Windows 的 PS 5.1（舊版 PSReadLine 2.0 無 InlinePrediction）報錯並連累歷史設定。
    try {
        Set-PSReadLineOption -Colors @{
            Parameter        = 'Gray'
            InlinePrediction = "$([char]27)[38;5;244m"
        }
    } catch { }
}

# 2. 虛擬環境自動切換（僅認 PATH[0]，避免只有 VIRTUAL_ENV 或被其他工具插隊的半啟動）
function global:_Venv-Is-Live {
    param([string]$venvPath, [string]$binDir)
    if ([string]::IsNullOrEmpty($venvPath)) { return $false }
    if ($env:VIRTUAL_ENV -ne $venvPath) { return $false }
    $newBin = [IO.Path]::Combine($venvPath, $binDir)
    $sep = [IO.Path]::PathSeparator
    $first = ($env:PATH -split $sep)[0]
    if ($first -eq $newBin) { return $true }
    try {
        return ([IO.Path]::GetFullPath($first) -eq [IO.Path]::GetFullPath($newBin))
    } catch {
        return $false
    }
}

# 函式掛 global，以 _Venv- / Auto- 前綴避開衝突
function global:Auto-Activate-Venv {
    $current = $PWD.Path
    $venvPath = $null
    $binDir = "Scripts"
    $exeName = "python.exe"
    $sep = [IO.Path]::PathSeparator
    $dirSep = [IO.Path]::DirectorySeparatorChar

    # 快速路徑僅限 cwd 在 venv 目錄內（若放寬到專案根，巢狀 venv 會判錯）
    if (_Venv-Is-Live -venvPath $env:VIRTUAL_ENV -binDir $binDir) {
        if ($PWD.Path -eq $env:VIRTUAL_ENV -or
            $PWD.Path.StartsWith("$env:VIRTUAL_ENV$dirSep", [StringComparison]::OrdinalIgnoreCase)) { return }
    }

    while (![string]::IsNullOrEmpty($current)) {
        if ([IO.File]::Exists([IO.Path]::Combine($current, ".venv/$binDir/$exeName"))) {
            $venvPath = [IO.Path]::Combine($current, '.venv'); break
        }
        if ([IO.File]::Exists([IO.Path]::Combine($current, "venv/$binDir/$exeName"))) {
            $venvPath = [IO.Path]::Combine($current, 'venv'); break
        }
        $parent = [IO.Path]::GetDirectoryName($current)
        if ($null -eq $parent -or $parent -eq $current) { break }
        $current = $parent
    }

    if (_Venv-Is-Live -venvPath $venvPath -binDir $binDir) { return }

    if ($env:VIRTUAL_ENV) {
        $oldBin = [IO.Path]::Combine($env:VIRTUAL_ENV, $binDir)
        $paths = foreach ($p in ($env:PATH -split $sep)) {
            if ($p.TrimEnd('\') -ine $oldBin.TrimEnd('\')) { $p }
        }
        $env:PATH = $paths -join $sep
        $env:VIRTUAL_ENV = $null
    }

    if ($venvPath) {
        $env:VIRTUAL_ENV = $venvPath
        $newBin = [IO.Path]::Combine($venvPath, $binDir)
        $env:PATH = "$newBin$sep$env:PATH"
    }
}

# 3. Prompt
if (-not $global:_venv_original_prompt) {
    if ($function:prompt) { $global:_venv_original_prompt = $function:prompt }
    else { $global:_venv_original_prompt = { "PS $($executionContext.SessionState.Path.CurrentLocation)> " } }
}

function global:prompt {
    Auto-Activate-Venv

    if ($env:VIRTUAL_ENV) {
        Write-Host -NoNewline -ForegroundColor Green "($([IO.Path]::GetFileName($env:VIRTUAL_ENV))) "
    }

    & $global:_venv_original_prompt
}

# Profile 載入時直接執行一次（非互動式 / Agent 終端不會畫 prompt）
Auto-Activate-Venv
'@ -replace "`r`n", "`n"
$venvPsInner = $venvPsInner.Replace('__HEADLESS_SNIPPET__', $HeadlessSnippet)

foreach ($psProfilePath in $psTargets) {
    $psOld = Read-Utf8Text $psProfilePath
    $psNew = Set-ManagedBlock -Append -Text $psOld -StartMarker '# === NATIVE_VENV_AUTO_ACTIVATE_START ===' -EndMarker '# === NATIVE_VENV_AUTO_ACTIVATE_END ===' -Inner $venvPsInner
    if ($psNew -ne $psOld) {
        [System.IO.File]::WriteAllText($psProfilePath, ($psNew -replace "`n", "`r`n"), $utf8Bom)
        Write-Host "[PowerShell] 已更新 $psProfilePath 的 venv 自動啟動區塊。" -ForegroundColor Green
    } else {
        Write-Host "[PowerShell] venv 區塊已是最新，跳過：$psProfilePath" -ForegroundColor Yellow
    }
}

# ------------------------------------------------------------------------------
# 4. venv 自動啟動：Bash 引擎（~/.bashrc 檔尾）
# ------------------------------------------------------------------------------
$venvBashInner = @'
# 僅認 python 實際來自指定 venv（避免只有 VIRTUAL_ENV 的半啟動）
_venv_is_live() {
    local venv="$1"
    local py
    [ -n "$venv" ] || return 1
    [ "$VIRTUAL_ENV" = "$venv" ] || return 1
    py="$(command -v python 2>/dev/null || command -v python3 2>/dev/null)" || return 1
    case "$py" in
        "$venv"/*) return 0 ;;
        *) return 1 ;;
    esac
}
auto_activate_venv() {
    local target_dir="$PWD"
    local venv_path=""
    local activate_script=""
    # Windows 磁碟根（C:/ → C: → .）不會縮短到 "/"，需額外檢查 "." 與 "$prev" 防無限迴圈
    while [ -n "$target_dir" ] && [ "$target_dir" != "/" ] && [ "$target_dir" != "." ]; do
        if [ -f "$target_dir/.venv/Scripts/activate" ]; then
            venv_path="$target_dir/.venv"
            activate_script="$target_dir/.venv/Scripts/activate"
            break
        elif [ -f "$target_dir/.venv/bin/activate" ]; then
            venv_path="$target_dir/.venv"
            activate_script="$target_dir/.venv/bin/activate"
            break
        elif [ -f "$target_dir/venv/Scripts/activate" ]; then
            venv_path="$target_dir/venv"
            activate_script="$target_dir/venv/Scripts/activate"
            break
        elif [ -f "$target_dir/venv/bin/activate" ]; then
            venv_path="$target_dir/venv"
            activate_script="$target_dir/venv/bin/activate"
            break
        fi
        local prev="$target_dir"
        target_dir="${target_dir%/*}"
        # forkless dirname（省去 MSYS 每次 fork ~20ms）
        [ "$target_dir" = "$prev" ] && break
    done
    if [ -n "$VIRTUAL_ENV" ] && [ "$VIRTUAL_ENV" != "$venv_path" ]; then
        if declare -f deactivate >/dev/null; then
            deactivate
        else
            unset VIRTUAL_ENV
        fi
    fi
    if [ -n "$venv_path" ] && ! _venv_is_live "$venv_path"; then
        # 半啟動時 deactivate 可能不存在，先清掉以免 activate 誤判
        if [ -n "$VIRTUAL_ENV" ] && ! declare -f deactivate >/dev/null; then
            unset VIRTUAL_ENV
        fi
        source "$activate_script"
    fi
}
_venv_prompt_command() {
    history -a
    history -n
    auto_activate_venv
}
# bash 5.1+ PROMPT_COMMAND 可為陣列；此處僅偵測字串形式（陣列時最壞僅重複註冊）
if [[ ";;$PROMPT_COMMAND;" != *";_venv_prompt_command;"* ]]; then
    PROMPT_COMMAND="_venv_prompt_command${PROMPT_COMMAND:+;$PROMPT_COMMAND}"
fi
# 非互動式 shell（如 AI agent 的 bash 工具）不跑 PROMPT_COMMAND，載入時主動觸發一次
auto_activate_venv
'@ -replace "`r`n", "`n"

$bashOld = Read-Utf8Text $bashrcPath
$bashNew = Set-ManagedBlock -Append -Text $bashOld -StartMarker '# === BASH_VENV_AUTO_ACTIVATE_START ===' -EndMarker '# === BASH_VENV_AUTO_ACTIVATE_END ===' -Inner $venvBashInner
if ($bashNew -ne $bashOld) {
    [System.IO.File]::WriteAllText($bashrcPath, $bashNew, $utf8NoBom)    # bashrc：UTF-8 無 BOM + LF
    Write-Host "[Bash] 已更新 $bashrcPath 的 venv 自動啟動區塊。" -ForegroundColor Green
} else {
    Write-Host "[Bash] venv 區塊已是最新，跳過。" -ForegroundColor Yellow
}

# ------------------------------------------------------------------------------
# 5. 確保 login shell 讀得到 ~/.bashrc
#     bash 的 login shell 只讀 ~/.bash_profile / ~/.bash_login / ~/.profile 三者的第一個，
#     不會直接讀 ~/.bashrc（Git Bash 僅在三者皆不存在時才 fallback 到 .bashrc）。
#     若存在其中之一且未 source .bashrc，自動啟用會在登入 shell 中靜默失效。
# ------------------------------------------------------------------------------
$loginProfilePath = $null
foreach ($name in '.bash_profile', '.bash_login', '.profile') {
    $candidate = Join-Path $HOME $name
    if (Test-Path $candidate) { $loginProfilePath = $candidate; break }
}
if ($loginProfilePath) {
    # 啟發式：內容提及 bashrc 即視為已處理，避免落入過於複雜的二次 source 判斷
    $loginContent = Read-Utf8Text $loginProfilePath
    if ($loginContent -notmatch 'bashrc') {
        $loginInner = @'
# 由 shell-env.ps1 加入：讓 login shell（Git Bash 預設）載入 ~/.bashrc
if [ -f "$HOME/.bashrc" ]; then . "$HOME/.bashrc"; fi
'@ -replace "`r`n", "`n"
        $loginUpdated = Set-ManagedBlock -Append -Text $loginContent -StartMarker '# === BASH_LOGIN_SOURCE_BASHRC_START ===' -EndMarker '# === BASH_LOGIN_SOURCE_BASHRC_END ===' -Inner $loginInner
        [System.IO.File]::WriteAllText($loginProfilePath, $loginUpdated, $utf8NoBom)
        Write-Host "[Bash] 已附加 source ~/.bashrc 至 $loginProfilePath。" -ForegroundColor Green
    } else {
        Write-Host "[Bash] $loginProfilePath 已載入 ~/.bashrc，跳過。" -ForegroundColor Yellow
    }
}

# ------------------------------------------------------------------------------
# 6. 設定 BASH_ENV 使用者環境變數
#    非互動式 bash（如 AI agent 的 bash 工具）不讀 ~/.bashrc，
#    只有在環境變數 BASH_ENV 指向本檔時才會載入
# ------------------------------------------------------------------------------
$currentBashEnv = [Environment]::GetEnvironmentVariable('BASH_ENV', 'User')

if ($currentBashEnv -ne $bashrcPath) {
    if (-not [string]::IsNullOrEmpty($currentBashEnv)) {
        Write-Host "[環境變數] 注意：使用者原有的 BASH_ENV = $currentBashEnv 已被覆蓋。" -ForegroundColor Yellow
    }
    [Environment]::SetEnvironmentVariable('BASH_ENV', $bashrcPath, 'User')
    Write-Host "[環境變數] 已設定 BASH_ENV = $bashrcPath（僅對之後新誕生的程序生效）" -ForegroundColor Green
    Write-Host "         所有非互動式 bash（腳本、hooks、cron）都會載入 .bashrc 並依 cwd 自動切換 venv。" -ForegroundColor Gray
} else {
    Write-Host "[環境變數] BASH_ENV 已正確指向 ~/.bashrc，跳過。" -ForegroundColor Yellow
}

Write-Host "`n安裝完成！請完整重開 PowerShell 與 Git Bash（若有終端機宿主如 VSCodium 也需整個重啟）即刻生效。" -ForegroundColor Cyan
