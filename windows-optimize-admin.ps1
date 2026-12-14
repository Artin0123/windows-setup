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
        Name = 'Ndu 設定'
        Run  = {
            Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Services\Ndu" -Name "Start" -Value 4 -Type DWord -Force -ErrorAction Stop
            "已禁用 Ndu 服務"
        }
    }
    @{
        Name = '關閉休眠'
        Run  = {
            powercfg /h off
            if ($LASTEXITCODE -ne 0) { throw "powercfg 返回錯誤碼 $LASTEXITCODE" }
            "已關閉休眠"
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
                @{ Path = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager"; Name = "DisableWpbtExecution"; Value = 1 }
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
                'DiagTrack', 'WSearch', 'SysMain', 'DPS', 'DusmSvc', 'stisvc', 'MapsBroker',
                'CscService', 'SharedAccess', 'WebClient', 'TrkWks', 'PcaSvc', 'WdiServiceHost'
            )
            $changedCount = 0
            foreach ($svcName in $disableServices) {
                $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
                if ($svc) {
                    # DPS 執行中 Stop-Service 容易卡在 Stop Pending，僅設 Disabled 待重開機生效
                    if ($svc.Status -eq 'Running' -and $svcName -ne 'DPS') {
                        Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue
                    }
                    Set-Service -Name $svcName -StartupType Disabled -ErrorAction Stop
                    $changedCount++
                }
            }

            # UserSvc 範本服務 (Disabled=4；保留 WpnUserService 系統通知與 CDPUserSvc 跨裝置共用)
            $userSvcTemplates = @('OneSyncSvc', 'PimIndexMaintenanceSvc', 'UnistoreSvc', 'UserDataSvc')
            foreach ($svcKey in $userSvcTemplates) {
                $regPath = "HKLM:\SYSTEM\CurrentControlSet\Services\$svcKey"
                if (Test-Path $regPath) {
                    Set-ItemProperty -Path $regPath -Name "Start" -Value 4 -Type DWord -Force -ErrorAction Stop
                    Get-Service -Name "${svcKey}_*" -ErrorAction SilentlyContinue |
                        Where-Object { $_.Status -eq 'Running' } |
                        Stop-Service -Force -ErrorAction SilentlyContinue
                    $changedCount++
                }
            }
            "已套用服務最佳化 ($changedCount 項)"
        }
    }
    @{
        Name = 'SearchApp.exe 停用'
        Run  = {
            # 改名為 .bak 釋放 ~260MB 背景預載
            $searchDir = Get-ChildItem -Path "$env:SystemRoot\SystemApps" -Directory -Filter "Microsoft.Windows.Search_*" -ErrorAction SilentlyContinue | Select-Object -First 1
            if (-not $searchDir) { return @{ Skip = "找不到 Microsoft.Windows.Search 目錄，跳過。" } }

            $searchExe = Join-Path $searchDir.FullName "SearchApp.exe"
            $searchBak = Join-Path $searchDir.FullName "SearchApp.exe.bak"
            if (Test-Path $searchExe) {
                takeown /F $searchDir.FullName /A | Out-Null
                icacls $searchDir.FullName /grant "*S-1-5-32-544:F" | Out-Null
                takeown /F $searchExe /A | Out-Null
                icacls $searchExe /grant "*S-1-5-32-544:F" | Out-Null
                Stop-Process -Name "SearchApp" -Force -ErrorAction SilentlyContinue
                Start-Sleep -Milliseconds 300
                if (Test-Path $searchBak) { Remove-Item $searchBak -Force -ErrorAction SilentlyContinue }
                Rename-Item -Path $searchExe -NewName "SearchApp.exe.bak" -Force -ErrorAction Stop
                "已停用 SearchApp.exe (改名為 .bak)"
            } elseif (Test-Path $searchBak) {
                @{ Skip = "SearchApp.exe 已停用，跳過。" }
            } else {
                @{ Skip = "找不到 SearchApp.exe，跳過。" }
            }
        }
    }
    @{
        Name = '資料夾自動發現設定'
        Run  = {
            # 此項實際免提權，寫入 HKCU
            $bagsPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\Bags"
            $bagMRUPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\BagMRU"
            if (Test-Path $bagsPath) { Remove-Item -Path $bagsPath -Recurse -Force }
            if (Test-Path $bagMRUPath) { Remove-Item -Path $bagMRUPath -Recurse -Force }

            $folderPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\Bags\AllFolders\Shell"
            if (-not (Test-Path $folderPath)) { New-Item -Path $folderPath -Force | Out-Null }
            Set-ItemProperty -Path $folderPath -Name "FolderType" -Value "NotSpecified" -Type String -Force
            "已清除舊資料夾視圖快取並禁用自動發現 (免提權項目)"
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
