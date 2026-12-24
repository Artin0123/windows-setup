# rime-update.ps1 - 小狼毫 (Weasel) 上游原版洋蔥純注音 + 萬象繁體語法模型 一鍵更新腳本
# 編碼：必須為 UTF-8 無 BOM（支援 irm | iex 與 Windows PowerShell 5.1 / PowerShell 7）
#
# 更新來源：
#   1. 上游原版洋蔥純注音方案、81 萬中文大詞庫 (phrases.chtp)、Lua 腳本：
#      https://github.com/oniondelta/Onion_Rime_Files
#   2. 萬象繁體八元語法模型 (wanxiang-lts-zh-hant.gram)：
#      https://github.com/amzxyz/rime-wanxiang-data (LTS release)
#
# 注意：本腳本不會覆蓋個人客製化設定檔：
#   - default.custom.yaml
#   - weasel.custom.yaml
#   - bopomo_onion.custom.yaml
#   - bopomo_onion_plus.dict.yaml

param(
    [switch]$ForceGram,
    [switch]$SkipGram,
    [switch]$SkipDeploy,
    [switch]$RestoreCustom,
    [string]$RimeDir = "$env:APPDATA\Rime"
)

$prevProgress = $ProgressPreference
$prevEAP = $ErrorActionPreference

try {
$ProgressPreference = 'SilentlyContinue' # PS 5 進度條會明顯拖慢 Invoke-WebRequest / Invoke-RestMethod
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$onionRawBase = 'https://raw.githubusercontent.com/oniondelta/Onion_Rime_Files/main/rimefiles'
$onionTreeApi = 'https://api.github.com/repos/oniondelta/Onion_Rime_Files/git/trees/main?recursive=1'
$wanxiangLtsApi = 'https://api.github.com/repos/amzxyz/rime-wanxiang-data/releases/tags/LTS'
$wanxiangGramName = 'wanxiang-lts-zh-hant.gram'
$wanxiangGramUrl = "https://github.com/amzxyz/rime-wanxiang-data/releases/download/LTS/$wanxiangGramName"

$onionFiles = @(
    'bopomo_onion.schema.yaml'
    'bopomo_onion.extended.dict.yaml'
    'bopomo_onion_symbols.yaml'
    'bopomo_onion_phrase.txt'
    'terra_pinyin_onion.dict.yaml'
    'terra_pinyin_onion_add.dict.yaml'
    'mixin_bpmf.dict.yaml'
    'phrases.chtp.dict.yaml'
    'essay-zh-hant-mc.txt'
    'rime.lua'
    'opencc/ocm_moedict_big5e_hkscs_jis.json'
    'opencc/ocm_moedict_big5e_hkscs_jis.txt'
)

function Invoke-DownloadFile {
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$OutFile,
        [switch]$ShowProgress
    )
    $parent = Split-Path -Parent $OutFile
    if ($parent -and -not (Test-Path $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $tmp = "$OutFile.download.tmp"
    if (Test-Path $tmp) { Remove-Item $tmp -Force }

    try {
        $curlCmd = Get-Command curl.exe -ErrorAction SilentlyContinue
        if ($curlCmd) {
            $curlArgs = @('-fL', '--retry', '3', '--retry-delay', '2', '-o', $tmp, $Url)
            if ($ShowProgress) {
                $curlArgs = @('--progress-bar') + $curlArgs
            } else {
                $curlArgs = @('-sS') + $curlArgs
            }
            & $curlCmd.Source @curlArgs
            if ($LASTEXITCODE -ne 0) {
                throw "curl 下載失敗 (exit $LASTEXITCODE): $Url"
            }
        } else {
            Invoke-WebRequest -Uri $Url -OutFile $tmp -UseBasicParsing
        }

        Move-Item -Path $tmp -Destination $OutFile -Force
    } finally {
        if (Test-Path $tmp) { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
    }
}

function Get-WeaselDeployerPath {
    $regPaths = @(
        'HKLM:\SOFTWARE\WOW6432Node\Rime\Weasel'
        'HKLM:\SOFTWARE\Rime\Weasel'
    )
    foreach ($rp in $regPaths) {
        $root = (Get-ItemProperty -Path $rp -Name 'WeaselRoot' -ErrorAction SilentlyContinue).WeaselRoot
        if ($root) {
            $exe = Join-Path $root 'WeaselDeployer.exe'
            if (Test-Path $exe) { return $exe }
        }
    }
    return $null
}

Write-Host "開始更新小狼毫 (Rime) 上游原版洋蔥純注音與語法模型..." -ForegroundColor Cyan
Write-Host "目標目錄: $RimeDir" -ForegroundColor DarkGray
Write-Host "----------------------------------------"

if (-not (Test-Path $RimeDir)) {
    New-Item -ItemType Directory -Path $RimeDir -Force | Out-Null
}

# 0. 若同目錄有 rime\ 個人設定備份，於目標缺檔（新電腦）或指定 -RestoreCustom 時自動複製
$localCustomDir = if ($PSScriptRoot) { Join-Path $PSScriptRoot 'rime' } else { $null }
if ($localCustomDir -and (Test-Path $localCustomDir)) {
    $copiedCustom = 0
    foreach ($cf in Get-ChildItem -Path $localCustomDir -File) {
        $dst = Join-Path $RimeDir $cf.Name
        if ($RestoreCustom -or (-not (Test-Path $dst))) {
            Copy-Item -Path $cf.FullName -Destination $dst -Force
            $copiedCustom++
        }
    }
    if ($copiedCustom -gt 0) {
        Write-Host "[0/4] 已從 rime\ 還原 $copiedCustom 個個人設定檔至 $RimeDir" -ForegroundColor Green
    }
}

# 1. 下載上游原版洋蔥核心檔案與詞庫
Write-Host "[1/4] 更新上游原版洋蔥方案與詞庫 (oniondelta/Onion_Rime_Files)..." -ForegroundColor Yellow
foreach ($rel in $onionFiles) {
    $url = "$onionRawBase/$rel"
    $dst = Join-Path $RimeDir $rel
    Write-Host "  下載 $rel..." -NoNewline
    Invoke-DownloadFile -Url $url -OutFile $dst
    $sizeKB = [math]::Round((Get-Item $dst).Length / 1KB, 1)
    Write-Host " OK ($sizeKB KB)" -ForegroundColor Green
}

# 2. 同步上游 lua/ 目錄（確保 rime.lua 內所有 require 皆可正常載入）
Write-Host "[2/4] 同步上游 lua/ 腳本目錄..." -ForegroundColor Yellow
$headers = @{ 'User-Agent' = 'rime-update-ps1' }
$tree = Invoke-RestMethod -Uri $onionTreeApi -Headers $headers
$luaEntries = $tree.tree | Where-Object { $_.type -eq 'blob' -and $_.path -like 'rimefiles/lua/*' }
$luaCount = 0
foreach ($entry in $luaEntries) {
    $relFromRime = $entry.path.Substring('rimefiles/'.Length)
    $dst = Join-Path $RimeDir ($relFromRime -replace '/', '\')
    $needDownload = $true
    if (Test-Path $dst) {
        if ((Get-Item $dst).Length -eq $entry.size) {
            $needDownload = $false
        }
    }
    if ($needDownload) {
        $url = "https://raw.githubusercontent.com/oniondelta/Onion_Rime_Files/main/$($entry.path)"
        Invoke-DownloadFile -Url $url -OutFile $dst
        $luaCount++
    }
}
Write-Host "  已檢查 $($luaEntries.Count) 個 Lua 檔案（更新 $luaCount 個）" -ForegroundColor Green

# 3. 檢查並下載萬象繁體語法模型 (wanxiang-lts-zh-hant.gram)
if ($SkipGram) {
    Write-Host "[3/4] 已指定 -SkipGram，跳過萬象語法模型檢查。" -ForegroundColor DarkYellow
} else {
    Write-Host "[3/4] 檢查萬象繁體語法模型 ($wanxiangGramName)..." -ForegroundColor Yellow
    $gramPath = Join-Path $RimeDir $wanxiangGramName
    $remoteSize = $null
    try {
        $release = Invoke-RestMethod -Uri $wanxiangLtsApi -Headers $headers
        $asset = $release.assets | Where-Object { $_.name -eq $wanxiangGramName } | Select-Object -First 1
        if ($asset) {
            $remoteSize = [long]$asset.size
            if ($asset.browser_download_url) { $wanxiangGramUrl = $asset.browser_download_url }
        }
    } catch {
        Write-Host "  無法查詢 GitHub Release 資訊，將直接以本地檔案狀態判斷。" -ForegroundColor DarkYellow
    }

    $needGram = $ForceGram -or (-not (Test-Path $gramPath))
    if (-not $needGram -and $remoteSize) {
        $localSize = (Get-Item $gramPath).Length
        if ($localSize -ne $remoteSize) {
            $needGram = $true
        }
    }

    if ($needGram) {
        Write-Host "  正在下載 $wanxiangGramName (約 367 MB，請稍候)..." -ForegroundColor Cyan
        Invoke-DownloadFile -Url $wanxiangGramUrl -OutFile $gramPath -ShowProgress
        $sizeMB = [math]::Round((Get-Item $gramPath).Length / 1MB, 2)
        Write-Host "  下載完成 ($sizeMB MB)" -ForegroundColor Green
    } else {
        $sizeMB = [math]::Round((Get-Item $gramPath).Length / 1MB, 2)
        Write-Host "  已是最新版 ($sizeMB MB)，跳過下載。" -ForegroundColor Green
    }
}

# 4. 觸發小狼毫重新部署
if ($SkipDeploy) {
    Write-Host "[4/4] 已指定 -SkipDeploy，略過重新部署。" -ForegroundColor DarkYellow
} else {
    Write-Host "[4/4] 執行小狼毫重新部署..." -ForegroundColor Yellow
    $deployer = Get-WeaselDeployerPath
    if ($deployer) {
        $proc = Start-Process -FilePath $deployer -ArgumentList '/deploy' -Wait -PassThru
        if ($proc.ExitCode -eq 0) {
            Write-Host "  重新部署完成！" -ForegroundColor Green
        } else {
            Write-Host "  WeaselDeployer 結束代碼: $($proc.ExitCode)" -ForegroundColor DarkYellow
        }
    } else {
        Write-Host "  找不到 WeaselDeployer.exe，請手動從右下角小狼毫圖示按「重新部署」。" -ForegroundColor DarkYellow
    }
}

Write-Host "----------------------------------------"
Write-Host "全部完成！" -ForegroundColor Cyan
} finally {
    $ProgressPreference = $prevProgress
    $ErrorActionPreference = $prevEAP
}
