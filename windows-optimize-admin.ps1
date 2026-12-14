# windows-optimize-admin.ps1 - 統一系統最佳化腳本 (支援 irm | iex)
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）

# --- 自動提權邏輯 ---
if (-NOT ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "正在請求管理員權限..." -ForegroundColor Yellow
    try {
        if ($PSCommandPath -and (Test-Path $PSCommandPath)) {
            # 模式 A: 本地檔案執行
            Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`""
        } else {
            # 模式 B: irm | iex 執行，沒有檔案路徑
            $tempFile = Join-Path $env:TEMP "windows-optimize-admin.ps1"
            $MyInvocation.MyCommand.ScriptBlock.ToString() | Set-Content -Path $tempFile -Force -Encoding UTF8
            Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$tempFile`""
        }
    } catch {
        Write-Host "已取消提權，腳本終止。: $($_.Exception.Message)" -ForegroundColor Red
        Read-Host "按 Enter 退出"
    }
    exit
}

Write-Host "已獲得管理員權限，開始執行最佳化..." -ForegroundColor Cyan
Write-Host "----------------------------------------"

$steps = @(
    @{
        Name = '關閉休眠'
        Run  = {
            powercfg /h off
            if ($LASTEXITCODE -ne 0) { throw "powercfg 返回錯誤碼 $LASTEXITCODE" }
            "已關閉休眠"
        }
    }
    @{
        Name = '關閉自動睡眠'
        Run  = {
            powercfg /change standby-timeout-ac 0
            if ($LASTEXITCODE -ne 0) { throw "powercfg (AC) 返回錯誤碼 $LASTEXITCODE" }
            powercfg /change standby-timeout-dc 0
            if ($LASTEXITCODE -ne 0) { throw "powercfg (DC) 返回錯誤碼 $LASTEXITCODE" }
            "已將電源睡眠設為從不 (插電 / 電池)"
        }
    }
    @{
        Name = 'Boost Mode 設定'
        Run  = {
            $boostPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Power\PowerSettings\54533251-82be-4824-96c1-47b60b740d00\be337238-0d82-4146-a960-4f3749d470c7"
            if (-not (Test-Path $boostPath)) { return @{ Skip = "找不到 Boost Mode 電源登錄機碼，跳過。" } }
            Set-ItemProperty -Path $boostPath -Name "Attributes" -Value 2 -Type DWord -Force -ErrorAction Stop
            "已解鎖：處理器效能提升模式 (Boost Mode)"
        }
    }
    @{
        Name = '輸入法快捷鍵 (hotkey)'
        Run  = {
            # 原 hotkey.reg，HKEY_USERS\.DEFAULT 需要管理員
            foreach ($id in '00000010', '00000070') {
                $p = "Registry::HKEY_CURRENT_USER\Control Panel\Input Method\Hot Keys\$id"
                if (-not (Test-Path $p)) { New-Item -Path $p -Force | Out-Null }
                Set-ItemProperty -Path $p -Name "Key Modifiers" -Value ([byte[]](0x00,0xc0,0x00,0x00)) -Type Binary -Force
                Set-ItemProperty -Path $p -Name "Virtual Key" -Value ([byte[]](0xff,0x00,0x00,0x00)) -Type Binary -Force

                $p = "Registry::HKEY_USERS\.DEFAULT\Control Panel\Input Method\Hot Keys\$id"
                if (-not (Test-Path $p)) { New-Item -Path $p -Force | Out-Null }
                Set-ItemProperty -Path $p -Name "Key Modifiers" -Value ([byte[]](0x02,0xc0,0x00,0x00)) -Type Binary -Force
                Set-ItemProperty -Path $p -Name "Target IME" -Value ([byte[]](0x00,0x00,0x00,0x00)) -Type Binary -Force
                Set-ItemProperty -Path $p -Name "Virtual Key" -Value ([byte[]](0xff,0x00,0x00,0x00)) -Type Binary -Force
            }
            "已套用輸入法快捷鍵 (hotkey)"
        }
    }
    @{
        Name = 'Microsoft Edge 策略'
        Run  = {
            $edgePolicyPath = "HKLM:\SOFTWARE\Policies\Microsoft\Edge"
            if (-not (Test-Path $edgePolicyPath)) {
                New-Item -Path $edgePolicyPath -Force -ErrorAction Stop | Out-Null
            }
            $edgePolicies = [ordered]@{
                HideFirstRunExperience                        = 1
                DefaultBrowserSettingsCampaignEnabled         = 0
                DefaultBrowserSettingEnabled                  = 0
                DnsOverHttpsMode                              = 'automatic'
                DnsOverHttpsTemplates                         = 'https://8lowgtazs2.cloudflare-gateway.com/dns-query{?dns}'
                PersonalizationReportingEnabled               = 0
                SpotlightExperiencesAndRecommendationsEnabled = 0
                UserFeedbackAllowed                           = 0
                DiagnosticData                                = 0
                GenAILocalFoundationalModelSettings           = 1
                SearchbarAllowed                              = 0
                StandaloneHubsSidebarEnabled                  = 0
                StartupBoostEnabled                           = 0
                BackgroundModeEnabled                         = 0
            }
            foreach ($entry in $edgePolicies.GetEnumerator()) {
                $type = if ($entry.Value -is [int]) { 'DWord' } else { 'String' }
                Set-ItemProperty -Path $edgePolicyPath -Name $entry.Key -Value $entry.Value -Type $type -Force -ErrorAction Stop
            }
            "已套用 Microsoft Edge 策略 ($($edgePolicies.Count) 項)"
        }
    }
    @{
        Name = '系統隱私與原則設定'
        Run  = {
            # WinUtil 精選
            $sysPolicies = @(
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection"; Name = "AllowTelemetry"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\System"; Name = "PublishUserActivities"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\System"; Name = "UploadUserActivities"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization"; Name = "DODownloadMode"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Device Metadata"; Name = "PreventDeviceMetadataFromNetwork"; Value = 1 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent"; Name = "DisableWindowsConsumerFeatures"; Value = 1 },
                @{ Path = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager"; Name = "DisableWpbtExecution"; Value = 1 },
                # 群組原則：停用 Windows 遊戲錄製和廣播
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\GameDVR"; Name = "AllowGameDVR"; Value = 0 },
                # SearchApp 登錄檔瘦身：停用網頁搜尋、搜尋精選與搜尋框網路建議
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Search"; Name = "DisableWebSearch"; Value = 1 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Search"; Name = "ConnectedSearchUseWeb"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Search"; Name = "EnableDynamicContentInWSB"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Explorer"; Name = "DisableSearchBoxSuggestions"; Value = 1 }
            )
            foreach ($item in $sysPolicies) {
                if (-not (Test-Path $item.Path)) {
                    New-Item -Path $item.Path -Force -ErrorAction Stop | Out-Null
                }
                Set-ItemProperty -Path $item.Path -Name $item.Name -Value $item.Value -Type DWord -Force -ErrorAction Stop
            }
            "已套用系統隱私與原則設定 ($($sysPolicies.Count) 項)"
        }
    }
    @{
        Name = '服務最佳化'
        Run  = {
            $disableServices = @(
                'DiagTrack', 'WSearch', 'SysMain', 'MapsBroker',
                'CscService', 'TrkWks', 'PcaSvc'
            )
            $changedCount = 0
            foreach ($svcName in $disableServices) {
                $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
                if ($svc) {
                    if ($svc.Status -eq 'Running') {
                        Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue
                    }
                    Set-Service -Name $svcName -StartupType Disabled -ErrorAction Stop
                    $changedCount++
                }
            }
            "已套用服務最佳化 ($changedCount 項)"
        }
    }
    @{
        Name = '清除 Windows 搜尋索引檔'
        Run  = {
            # WSearch 已停用，直接清空既有的索引資料庫釋放空間（相容 Win10 Windows.edb 與 Win11 Windows.db）
            $indexDir = Join-Path $env:ProgramData "Microsoft\Search\Data\Applications\Windows"
            if (-not (Test-Path $indexDir)) { return @{ Skip = "找不到搜尋索引目錄，跳過。" } }

            $targets = Get-ChildItem -Path $indexDir -File -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match '^(Windows\.(edb|db.*)|.*\.(jrs|log|chk))$' }
            if (-not $targets) { return @{ Skip = "搜尋索引檔已清空，跳過。" } }

            $freedBytes = ($targets | Measure-Object -Property Length -Sum).Sum
            $targets | Remove-Item -Force -ErrorAction Stop
            $freedMB = [math]::Round($freedBytes / 1MB, 1)
            "已清除搜尋索引檔 ($($targets.Count) 個檔案，釋放 ${freedMB} MB)"
        }
    }
    @{
        Name = '停用系統保護並刪除還原點'
        Run  = {
            Disable-ComputerRestore -Drive "C:\" -ErrorAction Stop
            $vssOut = vssadmin delete shadows /all /quiet 2>&1
            # vssadmin 在沒有任何還原點時也會返回非 0，僅在非「找不到項目」錯誤時拋出
            if ($LASTEXITCODE -ne 0 -and ($vssOut -notmatch '找不到|No items found')) {
                throw "vssadmin 返回錯誤碼 $LASTEXITCODE`: $vssOut"
            }
            "已停用 C 槽系統保護並清除現有還原點"
        }
    }
)

$total = $steps.Count
for ($i = 0; $i -lt $total; $i++) {
    $tag = "[$($i + 1)/$total]"
    try {
        $res = & $steps[$i].Run
        if ($res -is [hashtable] -and $res.ContainsKey('Skip')) {
            Write-Host "$tag $($res.Skip)" -ForegroundColor Yellow
        } else {
            Write-Host "$tag $res" -ForegroundColor Green
        }
    } catch {
        Write-Host "$tag $($steps[$i].Name)失敗: $($_.Exception.Message)" -ForegroundColor Red
    }
}

Write-Host "----------------------------------------"
Write-Host "全部完成！" -ForegroundColor Cyan
Read-Host "按 Enter 退出"
