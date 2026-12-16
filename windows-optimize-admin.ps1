# windows-optimize-admin.ps1 - 統一系統最佳化腳本 (支援 irm | iex)
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）
#
# 最佳化決策五原則：
#   1. 可替代性：有第三方工具、現代標準協定或手動方式可達到同等或更好效果
#   2. 純冗餘無副作用：純遙測、推廣、錯誤回報、殘留排程／驅動或純裝飾性圖示
#   3. 介面零殘影（一票否決）：停用後會在系統介面產生警告條、紅字鎖死或異常灰掉者一律保留（如 WSearch、lfsvc）
#   4. 保留外接周邊能力（一票否決）：插上實體外接裝置可能用到者一律保留（如 Spooler、CertPropSvc、stisvc、WbioSrvc、SharedAccess）
#   5. 配對完整收乾淨：停用服務時同步處理配對的核心驅動、每使用者範本服務、群組原則與工作排程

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
            # WinUtil 精選（原則 1 & 2：關閉遙測、活動紀錄、廣告與重複性內建功能）
            $sysPolicies = @(
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection"; Name = "AllowTelemetry"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\System"; Name = "PublishUserActivities"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\System"; Name = "UploadUserActivities"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization"; Name = "DODownloadMode"; Value = 0 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Device Metadata"; Name = "PreventDeviceMetadataFromNetwork"; Value = 1 },
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\CloudContent"; Name = "DisableWindowsConsumerFeatures"; Value = 1 },
                @{ Path = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager"; Name = "DisableWpbtExecution"; Value = 1 },
                # 原則 1：遊戲錄影與截圖已有 OBS／顯卡驅動等更可控工具取代
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\GameDVR"; Name = "AllowGameDVR"; Value = 0 },
                # 原則 2：配對 WerSvc，程式當機時不向微軟傳送錯誤報告，並免除無用回報視窗
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting"; Name = "Disabled"; Value = 1 },
                # SearchApp 登錄檔瘦身：僅停用網頁搜尋、搜尋精選與搜尋框網路建議（保留 WSearch 避免搜尋框出現黃條提示）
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
        Name = '服務與配對驅動最佳化'
        Run  = {
            # --- 1. 一般系統服務 ---
            # 刻意保留：DusmSvc（+ Ndu 驅動）：實測整組僅佔約 7MB（核心池 < 10KB），在 30 天按程式流量統計的系統佔用上沒有更好的第三方替代選擇
            $disableServices = @(
                'DiagTrack'       # [原則 2] 純微軟遙測診斷回傳，停用無功能損失
                'SysMain'         # [原則 2] 機械硬碟時代的預讀快取，現代 SSD 不需要且白耗磁碟 I/O 與記憶體
                'MapsBroker'      # [原則 1] 內建離線地圖下載管理，網頁地圖完全取代
                'CscService'      # [原則 1] 企業網域離線檔案同步，個人環境已有雲端／rclone 等更好工具
                'TrkWks'          # [原則 1] 僅用於目標檔案搬家時透過 NTFS 物件 ID 自動修復舊捷徑（移動捷徑本身不受影響），日常不依賴此自動追蹤
                'PcaSvc'          # [原則 1] 舊程式安裝失敗時自動彈出相容性建議視窗；手動右鍵設定相容性模式完全正常，不需常駐監控
                'WebClient'       # [原則 1 & 5] 系統內建 WebDAV 掛載（配對 MRxDAV 驅動）；已有 rclone 等更穩定快速的替代工具，並可減少內網攻擊面
                'DPS'             # [原則 1 & 5] 內建一鍵自動疑難排解精靈引擎；可用手動指令（ipconfig/netsh/重啟服務）與事件檢視器更精準排查
                'WdiServiceHost'  # [原則 5] 配對 DPS 的診斷服務主機
                'WdiSystemHost'   # [原則 5] 配對 DPS 的診斷系統主機
                'WerSvc'          # [原則 2 & 5] Windows 錯誤報告服務（配對 WER 原則與排程），免除程式當機時的無用回報流程
                'wercplsupport'   # [原則 5] 配對 WerSvc 的問題報告控制台支援
                'CDPSvc'          # [原則 1 & 5] 微軟跨裝置連線平台／鄰近分享（配對 CDPUserSvc），第三方方案更成熟且不影響本機 Win+V 剪貼簿歷史
                'SSDPSRV'         # [原則 2] 區網 UPnP／DLNA 媒體自動探索，不影響正常上網與手動連線（保留 FDResPub/fdPHost 不傷區網芳鄰）
                'upnphost'        # [原則 5] 配對 SSDPSRV 的 UPnP 裝置主機
                'lmhosts'         # [原則 1] 舊式 NetBIOS 廣播名稱解析；現代區網已由固定 IP、路由器 DNS、hosts 與 mDNS 完整取代
            )
            $svcCount = 0
            foreach ($svcName in $disableServices) {
                $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
                if ($svc) {
                    if ($svc.Status -eq 'Running') {
                        Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue
                    }
                    Set-Service -Name $svcName -StartupType Disabled -ErrorAction Stop
                    $svcCount++
                }
            }

            # --- 2. 配對核心／檔案系統驅動（Start = 4 為 Disabled，重開機後完全不載入）---
            $disableDrivers = @(
                'Csc'     # [原則 5] 配對 CscService 的離線檔案核心驅動
                'MRxDAV'  # [原則 5] 配對 WebClient 的 WebDAV 檔案系統重新導向驅動
            )
            $drvCount = 0
            foreach ($drv in $disableDrivers) {
                $drvPath = "HKLM:\SYSTEM\CurrentControlSet\Services\$drv"
                if (Test-Path $drvPath) {
                    Set-ItemProperty -Path $drvPath -Name "Start" -Value 4 -Type DWord -Force -ErrorAction Stop
                    $drvCount++
                }
            }

            # --- 3. 配對每使用者範本服務（需修改範本 Start = 4，避免登入後自動生成隨機後綴實例）---
            $disablePerUserServices = @(
                'CDPUserSvc'  # [原則 1 & 5] 配對 CDPSvc 的跨裝置使用者服務（不影響本機 Win+V 剪貼簿）
                'OneSyncSvc'  # [原則 1 & 2] 僅供微軟內建郵件／行事曆／連絡人 UWP App 同步，網頁版與第三方客戶端完全取代
            )
            $userSvcCount = 0
            foreach ($baseName in $disablePerUserServices) {
                Get-Service -Name "${baseName}_*" -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Running' } | ForEach-Object {
                    Stop-Service -Name $_.Name -Force -ErrorAction SilentlyContinue
                }
                $tplPath = "HKLM:\SYSTEM\CurrentControlSet\Services\$baseName"
                if (Test-Path $tplPath) {
                    Set-ItemProperty -Path $tplPath -Name "Start" -Value 4 -Type DWord -Force -ErrorAction Stop
                    $userSvcCount++
                }
            }

            "已停用系統服務 $svcCount 項、配對驅動 $drvCount 項、每使用者範本服務 $userSvcCount 項"
        }
    }
    @{
        Name = '停用遙測與配對殘留工作排程'
        Run  = {
            # [原則 2 & 5] 防止系統定時在背景喚醒 CompatTelRunner.exe 等遙測程式，並收乾淨已停用服務的殘留排程
            $disableTasks = @(
                # 應用程式體驗與相容性（含 CompatTelRunner.exe 及已停用 PcaSvc 的配對排程）
                '\Microsoft\Windows\Application Experience\Microsoft Compatibility Appraiser'
                '\Microsoft\Windows\Application Experience\ProgramDataUpdater'
                '\Microsoft\Windows\Application Experience\MareBackup'
                '\Microsoft\Windows\Application Experience\StartupAppTask'
                '\Microsoft\Windows\Application Experience\PcaPatchDbTask'
                '\Microsoft\Windows\Application Experience\PcaWallpaperAppDetect'
                # 客戶體驗改善計畫與意見反應（配對 DiagTrack）
                '\Microsoft\Windows\Customer Experience Improvement Program\Consolidator'
                '\Microsoft\Windows\Customer Experience Improvement Program\UsbCeip'
                '\Microsoft\Windows\Feedback\Siuf\DmClient'
                '\Microsoft\Windows\Feedback\Siuf\DmClientOnScenarioDownload'
                # 離線地圖排程（配對已停用的 MapsBroker）
                '\Microsoft\Windows\Maps\MapsToastTask'
                '\Microsoft\Windows\Maps\MapsUpdateTask'
                # 自動診斷與電源效率分析（配對已停用的 DPS）
                '\Microsoft\Windows\Diagnosis\Scheduled'
                '\Microsoft\Windows\Diagnosis\RecommendedTroubleshootingScanner'
                '\Microsoft\Windows\Power Efficiency Diagnostics\AnalyzeSystem'
                # 錯誤報告與網路／磁碟遙測（配對 WerSvc / DiagTrack）
                '\Microsoft\Windows\Windows Error Reporting\QueueReporting'
                '\Microsoft\Windows\NetTrace\GatherNetworkInfo'
                '\Microsoft\Windows\Autochk\Proxy'
            )
            $taskCount = 0
            foreach ($fullPath in $disableTasks) {
                $idx = $fullPath.LastIndexOf('\')
                $tPath = $fullPath.Substring(0, $idx + 1)
                $tName = $fullPath.Substring($idx + 1)
                $task = Get-ScheduledTask -TaskPath $tPath -TaskName $tName -ErrorAction SilentlyContinue
                if ($task -and $task.State -ne 'Disabled') {
                    Disable-ScheduledTask -TaskPath $tPath -TaskName $tName -ErrorAction Stop | Out-Null
                    $taskCount++
                }
            }
            "已停用遙測與配對工作排程 ($taskCount 項)"
        }
    }
    @{
        Name = '移除多餘開機常駐圖示'
        Run  = {
            # [原則 2] 僅移除工作列右下角 SecurityHealthSystray.exe 盾牌圖示（省約 12MB 記憶體）
            # 不影響 Windows Defender 防毒引擎、防火牆與從開始選單開啟「Windows 安全性」介面
            $runPath = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run"
            $prop = Get-ItemProperty -Path $runPath -Name "SecurityHealth" -ErrorAction SilentlyContinue
            $proc = Get-Process -Name "SecurityHealthSystray" -ErrorAction SilentlyContinue
            if (-not $prop -and -not $proc) { return @{ Skip = "開機啟動項與常駐程序皆已無 SecurityHealthSystray，跳過。" } }
            if ($prop) {
                Remove-ItemProperty -Path $runPath -Name "SecurityHealth" -Force -ErrorAction Stop
            }
            if ($proc) {
                Stop-Process -Name "SecurityHealthSystray" -Force -ErrorAction SilentlyContinue
            }
            "已移除並立即結束 SecurityHealthSystray 常駐圖示（防毒本體維持正常運作）"
        }
    }
    @{
        Name = '硬體與第三方軟體按需最佳化'
        Run  = {
            # 僅在偵測到對應硬體服務／驅動／軟體排程存在時才處理，不存在則靜默略過，維持腳本跨機通用
            # 刻意保留：NVDisplay.ContainerLocalSystem（NVIDIA 控制面板）、AMD External Events Utility（AMD 內顯輸出／FreeSync／熱鍵）、
            #          RtkAudioUniversalService（Realtek 3.5mm 插孔偵測與音效控制台）、ClickToRunSvc（Office 啟動核心）
            $changed = [System.Collections.Generic.List[string]]::new()

            # --- 1. NVIDIA 按需停用 ---
            $nvServices = @(
                'NVWMI'                 # [原則 2] NVIDIA 企業級 WMI 遠端顯卡資產監控介面（常駐 2 個 nvWmi64.exe），個人機用不到，不影響驅動、CUDA 與控制面板
                'NvTelemetryContainer'  # [原則 2] NVIDIA 完整版驅動／NVIDIA App 附帶的純遙測回傳服務
            )
            foreach ($svcName in $nvServices) {
                $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
                if ($svc) {
                    if ($svc.Status -eq 'Running') {
                        Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue
                    }
                    Set-Service -Name $svcName -StartupType Disabled -ErrorAction Stop
                    $changed.Add("服務:$svcName")
                }
            }
            Get-ScheduledTask -TaskName 'NvTmRep*' -ErrorAction SilentlyContinue | Where-Object { $_.State -ne 'Disabled' } | ForEach-Object {
                # [原則 2 & 5] 配對 NVIDIA 遙測排程
                Disable-ScheduledTask -TaskPath $_.TaskPath -TaskName $_.TaskName -ErrorAction Stop | Out-Null
                $changed.Add("排程:$($_.TaskName)")
            }

            # --- 2. AMD 按需停用 ---
            $amdSvc = Get-Service -Name 'AMD Crash Defender Service' -ErrorAction SilentlyContinue
            if ($amdSvc) {
                # [原則 1 & 2] AMD 自家顯示驅動崩潰攔截與診斷回報；停用後 Windows 原生 TDR 驅動恢復機制仍正常運作，無介面殘影
                if ($amdSvc.Status -eq 'Running') {
                    Stop-Service -Name 'AMD Crash Defender Service' -Force -ErrorAction SilentlyContinue
                }
                Set-Service -Name 'AMD Crash Defender Service' -StartupType Disabled -ErrorAction Stop
                $changed.Add("服務:AMD Crash Defender Service")

                # [原則 5] 配對 AMD Crash Defender Service 的兩個底層驅動（Start = 4 為 Disabled）
                foreach ($drv in @('amdfendr', 'amdfendrmgr')) {
                    $drvPath = "HKLM:\SYSTEM\CurrentControlSet\Services\$drv"
                    if (Test-Path $drvPath) {
                        Set-ItemProperty -Path $drvPath -Name "Start" -Value 4 -Type DWord -Force -ErrorAction Stop
                        $changed.Add("驅動:$drv")
                    }
                }
            }

            # --- 3. 第三方與殘留軟體遙測排程按需停用 ---
            $exactSoftwareTasks = @(
                # [原則 2] Xbox 雲端存檔殘留排程（未安裝 Xbox 環境下純屬冗餘）
                '\Microsoft\XblGameSave\XblGameSaveTask'
                # [原則 2] Office 純效能遙測回報排程（保留 ClickToRunSvc 與更新排程，不影響 Office 運作）
                '\Microsoft\Office\Office Performance Monitor'
            )
            foreach ($fullPath in $exactSoftwareTasks) {
                $idx = $fullPath.LastIndexOf('\')
                $tPath = $fullPath.Substring(0, $idx + 1)
                $tName = $fullPath.Substring($idx + 1)
                $task = Get-ScheduledTask -TaskPath $tPath -TaskName $tName -ErrorAction SilentlyContinue
                if ($task -and $task.State -ne 'Disabled') {
                    Disable-ScheduledTask -TaskPath $tPath -TaskName $tName -ErrorAction Stop | Out-Null
                    $changed.Add("排程:$tName")
                }
            }

            # [原則 2] Firefox 預設瀏覽器背景檢查與遙測排程（保留 Firefox Background Update 以維持正常更新）
            Get-ScheduledTask -TaskPath '\Mozilla\' -ErrorAction SilentlyContinue | Where-Object {
                $_.TaskName -like 'Firefox Default Browser Agent*' -and $_.State -ne 'Disabled'
            } | ForEach-Object {
                Disable-ScheduledTask -TaskPath $_.TaskPath -TaskName $_.TaskName -ErrorAction Stop | Out-Null
                $changed.Add("排程:$($_.TaskName)")
            }

            if ($changed.Count -eq 0) {
                return @{ Skip = "未偵測到需要處理的硬體或第三方軟體項目，跳過。" }
            }
            "已套用硬體與第三方軟體按需最佳化 ($($changed.Count) 項：$($changed -join ', '))"
        }
    }
    @{
        Name = '啟用遠端桌面 (RDP)'
        Run  = {
            # 對應「設定 → 系統 → 遠端桌面 → 啟用」：同步開啟登錄檔、NLA 驗證、防火牆規則群組與 TermService，設定頁立即同步亮起
            $tsPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server"
            $nlaPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp"
            Set-ItemProperty -Path $tsPath -Name "fDenyTSConnections" -Value 0 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $nlaPath -Name "UserAuthentication" -Value 1 -Type DWord -Force -ErrorAction Stop
            # 使用語言無關的防火牆資源群組 ID（繁中／簡中／英文通用）
            Enable-NetFirewallRule -Group "@FirewallAPI.dll,-28752" -ErrorAction Stop
            Set-Service -Name "TermService" -StartupType Manual -ErrorAction SilentlyContinue
            Start-Service -Name "TermService" -ErrorAction SilentlyContinue
            "已啟用遠端桌面 (含 NLA、防火牆規則與 TermService，已立即生效)"
        }
    }
    @{
        Name = '啟用網路發現與檔案和印表機共用'
        Run  = {
            # 對應進階共用設定：使用語言無關的防火牆資源群組 ID 開啟網路發現與檔案印表機共用，並確保探索服務可正常運作
            Enable-NetFirewallRule -Group "@FirewallAPI.dll,-32752" -ErrorAction Stop
            Enable-NetFirewallRule -Group "@FirewallAPI.dll,-28502" -ErrorAction Stop
            foreach ($svcName in @('fdPHost', 'FDResPub')) {
                $svc = Get-Service -Name $svcName -ErrorAction SilentlyContinue
                if ($svc) {
                    if ($svc.StartType -eq 'Disabled') {
                        Set-Service -Name $svcName -StartupType Manual -ErrorAction SilentlyContinue
                    }
                    if ($svc.Status -ne 'Running') {
                        Start-Service -Name $svcName -ErrorAction SilentlyContinue
                    }
                }
            }
            "已啟用網路發現與檔案和印表機共用（已立即生效）"
        }
    }
    @{
        Name = '開啟硬體加速 GPU 排程 (HAGS)'
        Run  = {
            # 對應「設定 → 系統 → 螢幕 → 圖形設定 → 硬體加速 GPU 排程 → 開啟」（2 = 開啟, 1 = 關閉；需重開機生效，不支援 WDDM 2.7+ 之舊卡會自動安全忽略）
            $gfxPath = "HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
            if (-not (Test-Path $gfxPath)) { New-Item -Path $gfxPath -Force -ErrorAction Stop | Out-Null }
            Set-ItemProperty -Path $gfxPath -Name "HwSchMode" -Value 2 -Type DWord -Force -ErrorAction Stop
            "已開啟硬體加速 GPU 排程 (HwSchMode = 2，重開機後生效)"
        }
    }
    @{
        Name = '設定虛擬記憶體 (1024MB / 4096MB)'
        Run  = {
            # 關閉系統自動管理所有磁碟機分頁檔，固定系統槽分頁檔為初始 1024MB / 最大 4096MB（核心限制：需重開機生效）
            $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
            if ($cs.AutomaticManagedPagefile) {
                $cs | Set-CimInstance -Property @{ AutomaticManagedPagefile = $false } -ErrorAction Stop
            }
            $mmPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"
            $sysDrive = $env:SystemDrive.ToLower()
            Set-ItemProperty -Path $mmPath -Name "PagingFiles" -Value ([string[]]@("$sysDrive\pagefile.sys 1024 4096")) -Type MultiString -Force -ErrorAction Stop
            "已設定 $env:SystemDrive 虛擬記憶體為 1024MB / 4096MB（重開機後生效）"
        }
    }
    @{
        Name = '精簡 Windows 搜尋索引範圍並重建'
        Run  = {
            # [原則 2] 對應「索引選項 → 修改 → 僅勾選 %AppData%\Microsoft\Windows\Start Menu → 進階 → 重建」
            # 保留 WSearch 避免 SearchApp 出現黃條提示（原則 3），同時透過官方 COM API 把索引範圍縮到最小、省去全使用者資料夾掃描 I/O
            $wsearch = Get-Service -Name 'WSearch' -ErrorAction SilentlyContinue
            if (-not $wsearch -or $wsearch.Status -ne 'Running') {
                return @{ Skip = "WSearch 服務未執行，跳過索引範圍調整。" }
            }
            if (-not ([System.Management.Automation.PSTypeName]'Win32.SearchScopeHelper').Type) {
                Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
namespace Win32 {
    [ComImport, Guid("AB310581-AC80-11D1-8DF3-00C04FB6EF69"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface ISearchManager {
        void GetIndexerVersionStr([MarshalAs(UnmanagedType.LPWStr)] out string ppszVersionString);
        void GetIndexerVersion(out uint pdwMajor, out uint pdwMinor);
        void GetParameter([MarshalAs(UnmanagedType.LPWStr)] string pszName, out IntPtr ppValue);
        void SetParameter([MarshalAs(UnmanagedType.LPWStr)] string pszName, IntPtr pValue);
        [return: MarshalAs(UnmanagedType.LPWStr)] string get_ProxyName();
        [return: MarshalAs(UnmanagedType.LPWStr)] string get_BypassList();
        void SetProxy(int sUseProxy, int fLocalByPassProxy, uint dwPortNumber, [MarshalAs(UnmanagedType.LPWStr)] string pszProxyName, [MarshalAs(UnmanagedType.LPWStr)] string pszByPassList);
        [return: MarshalAs(UnmanagedType.Interface)] ISearchCatalogManager GetCatalog([MarshalAs(UnmanagedType.LPWStr)] string pszCatalog);
    }
    [ComImport, Guid("AB310581-AC80-11D1-8DF3-00C04FB6EF50"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface ISearchCatalogManager {
        [return: MarshalAs(UnmanagedType.LPWStr)] string get_Name();
        void GetParameter([MarshalAs(UnmanagedType.LPWStr)] string pszName, out IntPtr ppValue);
        void SetParameter([MarshalAs(UnmanagedType.LPWStr)] string pszName, IntPtr pValue);
        void GetCatalogStatus(out int pStatus, out int pPausedReason);
        void Reset();
        void Reindex();
        void ReindexMatchingURLs([MarshalAs(UnmanagedType.LPWStr)] string pszPattern);
        void ReindexSearchRoot([MarshalAs(UnmanagedType.LPWStr)] string pszRootURL);
        void get_ConnectTimeout(out uint pdwConnectTimeout);
        void put_ConnectTimeout(uint dwConnectTimeout);
        void get_DataTimeout(out uint pdwDataTimeout);
        void put_DataTimeout(uint dwDataTimeout);
        void NumberOfItems(out int plCount);
        void NumberOfItemsToIndex(out int plIncrementalCount, out int plNotificationQueue, out int plHighPriorityQueue);
        [return: MarshalAs(UnmanagedType.LPWStr)] string URLBeingIndexed();
        void GetURLIndexingState([MarshalAs(UnmanagedType.LPWStr)] string pszURL, out uint pdwState);
        void GetPersistentItemsChangedSink(out IntPtr ppISearchPersistentItemsChangedSink);
        void RegisterViewForNotification([MarshalAs(UnmanagedType.LPWStr)] string pszView, IntPtr pViewChangedSink, out uint pdwCookie);
        void GetItemsChangedSink(IntPtr pISearchNotifyInlineSite, ref Guid riid, out IntPtr ppv, out Guid pGUIDCatalogResetSignature, out Guid pGUIDCheckPointSignature, out uint pdwLastCheckPointNumber);
        void UnregisterViewForNotification(uint dwCookie);
        void SetExtensionClusion([MarshalAs(UnmanagedType.LPWStr)] string pszExtension, int fExclude);
        void EnumerateExcludedExtensions(out IntPtr ppExtensions);
        void GetQueryHelper(out IntPtr ppSearchQueryHelper);
        void put_DiacriticSensitivity(int fDiacriticSensitive);
        void get_DiacriticSensitivity(out int pfDiacriticSensitive);
        [return: MarshalAs(UnmanagedType.Interface)] ISearchCrawlScopeManager GetCrawlScopeManager();
    }
    [ComImport, Guid("AB310581-AC80-11D1-8DF3-00C04FB6EF55"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface ISearchCrawlScopeManager {
        void AddDefaultScopeRule([MarshalAs(UnmanagedType.LPWStr)] string pszURL, int fInclude, uint fFollowFlags);
        void AddRoot(IntPtr pSearchRoot);
        void RemoveRoot([MarshalAs(UnmanagedType.LPWStr)] string pszURL);
        void EnumerateRoots(out IntPtr ppSearchRoots);
        void AddHierarchicalScope([MarshalAs(UnmanagedType.LPWStr)] string pszURL, int fInclude, int fDefault, int fOverrideChildren);
        void AddUserScopeRule([MarshalAs(UnmanagedType.LPWStr)] string pszURL, int fInclude, int fOverrideChildren, uint fFollowFlags);
        void RemoveScopeRule([MarshalAs(UnmanagedType.LPWStr)] string pszRule);
        void EnumerateScopeRules(out IEnumSearchScopeRules ppSearchScopeRules);
        void HasParentScopeRule([MarshalAs(UnmanagedType.LPWStr)] string pszURL, out int pfHasParentRule);
        void HasChildScopeRule([MarshalAs(UnmanagedType.LPWStr)] string pszURL, out int pfHasChildRule);
        void IncludedInCrawlScope([MarshalAs(UnmanagedType.LPWStr)] string pszURL, out int pfIsIncluded);
        void IncludedInCrawlScopeEx([MarshalAs(UnmanagedType.LPWStr)] string pszURL, out int pfIsIncluded, out int pReason);
        void RevertToDefaultScopes();
        void SaveAll();
        void GetParentScopeVersionId([MarshalAs(UnmanagedType.LPWStr)] string pszURL, out int plScopeId);
        void RemoveDefaultScopeRule([MarshalAs(UnmanagedType.LPWStr)] string pszURL);
    }
    [ComImport, Guid("AB310581-AC80-11D1-8DF3-00C04FB6EF54"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IEnumSearchScopeRules {
        [PreserveSig] int Next(uint celt, [MarshalAs(UnmanagedType.Interface)] out ISearchScopeRule rgelt, out uint pceltFetched);
        void Skip(uint celt);
        void Reset();
        void Clone(out IEnumSearchScopeRules ppenum);
    }
    [ComImport, Guid("AB310581-AC80-11D1-8DF3-00C04FB6EF53"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface ISearchScopeRule {
        [return: MarshalAs(UnmanagedType.LPWStr)] string get_PatternOrURL();
        int get_IsIncluded();
        int get_IsDefault();
        uint get_FollowFlags();
    }
    public static class SearchScopeHelper {
        public static string KeepOnlyStartMenu(string startMenuDir) {
            string targetUrl = "file:///" + startMenuDir.TrimEnd('\\') + "\\";
            var t = Type.GetTypeFromCLSID(new Guid("7D096C5F-AC08-4F1F-BEB7-5C22C517CE39"));
            var mgr = (ISearchManager)Activator.CreateInstance(t);
            var cat = mgr.GetCatalog("SystemIndex");
            var csm = cat.GetCrawlScopeManager();

            var toExclude = new List<string>();
            bool hasTarget = false;
            IEnumSearchScopeRules en;
            csm.EnumerateScopeRules(out en);
            ISearchScopeRule r; uint f;
            while (en.Next(1, out r, out f) == 0 && f == 1) {
                string url = r.get_PatternOrURL();
                if (r.get_IsIncluded() != 0 && url.StartsWith("file:///", StringComparison.OrdinalIgnoreCase)) {
                    if (string.Equals(url, targetUrl, StringComparison.OrdinalIgnoreCase)) {
                        hasTarget = true;
                    } else {
                        toExclude.Add(url);
                    }
                }
            }

            if (hasTarget && toExclude.Count == 0) {
                return "SKIP:搜尋索引範圍已僅保留 Start Menu，無需重建。";
            }
            foreach (var u in toExclude) {
                csm.RemoveScopeRule(u);
                csm.AddUserScopeRule(u, 0, 1, 0);
            }
            csm.AddUserScopeRule(targetUrl, 1, 1, 0);
            csm.SaveAll();
            cat.Reindex();
            return string.Format("已排除 {0} 個預設索引路徑、僅保留 Start Menu 並已觸發重建索引", toExclude.Count);
        }
    }
}
'@
            }
            $startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu"
            $msg = [Win32.SearchScopeHelper]::KeepOnlyStartMenu($startMenu)
            if ($msg.StartsWith('SKIP:')) { return @{ Skip = $msg.Substring(5) } }
            $msg
        }
    }
    @{
        Name = '停用系統保護並刪除還原點'
        Run  = {
            $sysRoot = "$($env:SystemDrive)\"
            Disable-ComputerRestore -Drive $sysRoot -ErrorAction Stop
            $vssText = (vssadmin delete shadows /all /quiet 2>&1 | Out-String)
            # vssadmin 在沒有任何還原點時也會返回非 0，僅在非「找不到項目」錯誤時拋出
            if ($LASTEXITCODE -ne 0 -and ($vssText -notmatch '找不到|No items found')) {
                throw "vssadmin 返回錯誤碼 $LASTEXITCODE`: $($vssText.Trim())"
            }
            "已停用 $env:SystemDrive 系統保護並清除現有還原點"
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
