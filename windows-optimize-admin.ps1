# windows-optimize-admin.ps1 - 統一系統最佳化腳本 (支援 irm | iex)
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）
#
# 最佳化決策五原則：
#   1. 介面無開關且不干擾（優先交給手動）：凡可透過「設定／檔案總管／控制台／Edge 設定」手動調整，或寫入後會與介面設定互相干擾／鎖死者，一律移交手動清單（唯一特例：Edge DoH DNS 因受其他策略連動鎖定，改由策略統一接管）
#   2. 保守可替代性（看本質目標）：停用功能後，光靠 Windows 原生手動操作即可達成相同本質目標者才停用；若停用後 Windows 原生將失去同等能力，一律保留預設
#   3. 純冗餘無副作用：僅處理純遙測、錯誤回報、無對應前端 App 的殘留服務（如 LTSC 的 MapsBroker／OneSyncSvc）或過時快取（SysMain）
#   4. 非預期介面零殘影與保留外接能力（一票否決）：停用後會在「非預期的地方」出現警告條、黃字鎖死、裝置管理員黃色驚嘆號／灰色停用標記，或影響實體外接周邊者，一律保留（如 WSearch、lfsvc、Spooler、CertPropSvc、stisvc、WbioSrvc、SharedAccess、AMD Crash Defender）；若黃字僅自然出現在該功能自身頁面且無互斥覆蓋問題，則不在此限
#   5. 配對完整收乾淨：停用服務時同步處理配對的核心驅動、每使用者範本服務、系統原則與工作排程，不留半套殘留
#
# 已移交手動或刻意移除項目（避免重複、衝突或介面殘影）：
#   - 移交手動設定（原則 1）：自動睡眠、遠端桌面 (RDP)、HAGS、虛擬記憶體、搜尋索引範圍、系統保護、SecurityHealthSystray 開機圖示、
#     Edge 啟動增強／背景執行／個人化活動紀錄、系統活動歷程記錄、傳遞最佳化 (DODownloadMode)、裝置中繼資料、GameDVR、網路探索與共用（維持公用網路預設）
#   - 移至使用者層：輸入法 Ctrl + Space 快捷鍵（移至 windows-optimize.ps1，僅改 HKCU 免管理員權限）
#   - 避免介面衝突與非預期殘影（原則 1 & 4）：AllowTelemetry（設為 0 會使診斷資料兩選項皆未選，日後在設定頁點選「必要」會互相覆蓋衝突）、DisableWindowsConsumerFeatures（在 LTSC 無消費推廣 App，卻會在開始選單頁出現非預期的「由組織管理」黃字）、
#     UserFeedbackAllowed（會鎖定 Edge 外觀「自訂工具列」內的意見反應開關並顯示「由組織管理」；純屬主動觸發入口，不涉及背景遙測，故改交手動決定是否隱藏按鈕）、
#     GenAILocalFoundationalModelSettings（新版 Edge 已在設定頁提供「裝置上的 AI」原生開關，改由手動關閉，避免鎖死介面並顯示「由組織管理」）、
#     AMD Crash Defender（停用 amdfendr／amdfendrmgr 會使裝置管理員 ROOT\AMDLOG\0000 出現代碼 32 黃色驚嘆號）
#   - 保留原生不可替代能力（原則 2）：WebClient（+ MRxDAV）、CDPSvc（+ CDPUserSvc）、SSDPSRV（+ upnphost）
#   - 保持腳本純粹（不介入一般第三方軟體）：Firefox Default Browser Agent 排程（僅保留 Windows 本身、硬體驅動與 Microsoft 生態如 Office）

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
        Name = 'Boost Mode 設定'
        Run  = {
            $boostPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Power\PowerSettings\54533251-82be-4824-96c1-47b60b740d00\be337238-0d82-4146-a960-4f3749d470c7"
            if (-not (Test-Path $boostPath)) { return @{ Skip = "找不到 Boost Mode 電源登錄機碼，跳過。" } }
            Set-ItemProperty -Path $boostPath -Name "Attributes" -Value 2 -Type DWord -Force -ErrorAction Stop
            "已解鎖：處理器效能提升模式 (Boost Mode)"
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
                # 唯一特例（原則 1）：只要 Edge 存在任何 Policy，設定頁內的自訂 DNS 會被鎖定，故由策略統一接管 DoH（secure 模式避免降級回 ISP 明文 DNS）
                DnsOverHttpsMode                              = 'secure'
                DnsOverHttpsTemplates                         = 'https://8lowgtazs2.cloudflare-gateway.com/dns-query{?dns}'
                SpotlightExperiencesAndRecommendationsEnabled = 0
                DiagnosticData                                = 0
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
            # WinUtil 精選（原則 1 & 3：僅保留介面無開關且不會與手動設定衝突、不產生非預期介面殘影的底層原則）
            $sysPolicies = @(
                @{ Path = "HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager"; Name = "DisableWpbtExecution"; Value = 1 },
                # 原則 3 & 5：配對 WerSvc，程式當機時不向微軟傳送錯誤報告，並免除無用回報視窗
                @{ Path = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting"; Name = "Disabled"; Value = 1 },
                # SearchApp 登錄檔瘦身（配對使用者層 BingSearchEnabled = 0）：停用網頁搜尋、搜尋精選與搜尋框網路建議（保留 WSearch 避免搜尋框出現黃條提示）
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
            # 刻意保留：DusmSvc（+ Ndu 驅動）：實測整組僅佔約 7MB（核心池 < 10KB），在 30 天按程式流量統計的系統佔用上沒有更好的第三方替代選擇；
            #          WebClient（+ MRxDAV）、CDPSvc（+ CDPUserSvc）、SSDPSRV（+ upnphost）：關掉後 Windows 原生無法達成同等能力（WebDAV 掛載／藍牙鄰近分享／DLNA 投放），維持預設手動
            $disableServices = @(
                'DiagTrack'       # [原則 3] 純微軟遙測診斷回傳，停用無功能損失
                'SysMain'         # [原則 3] 機械硬碟時代的預讀快取，現代 SSD 不需要且白耗磁碟 I/O 與記憶體
                'MapsBroker'      # [原則 2 & 3] 內建離線地圖下載管理，網頁地圖完全取代（LTSC 無前端 App 但服務預設仍會啟動）
                'CscService'      # [原則 2 & 5] 企業網域離線檔案同步（配對 Csc 驅動），本機直接複製即可取代
                'TrkWks'          # [原則 2] 僅用於目標檔案搬家時透過 NTFS 物件 ID 自動修復舊捷徑，手動修改捷徑路徑即可
                'PcaSvc'          # [原則 2 & 5] 舊程式安裝失敗時自動彈出相容性建議視窗；手動右鍵設定相容性模式完全正常，不需常駐監控
                'DPS'             # [原則 2 & 5] 內建一鍵自動疑難排解精靈引擎；可用手動指令（ipconfig/netsh/重啟服務）與事件檢視器更精準排查
                'WdiServiceHost'  # [原則 5] 配對 DPS 的診斷服務主機
                'WdiSystemHost'   # [原則 5] 配對 DPS 的診斷系統主機
                'WerSvc'          # [原則 3 & 5] Windows 錯誤報告服務（配對 WER 原則與排程），免除程式當機時的無用回報流程
                'wercplsupport'   # [原則 5] 配對 WerSvc 的問題報告控制台支援
                'lmhosts'         # [原則 2] 舊式 NetBIOS 廣播名稱解析；現代區網已由固定 IP、路由器 DNS、hosts 與 mDNS 完整取代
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
                'OneSyncSvc'  # [原則 2 & 3] 僅供微軟內建郵件／行事曆／連絡人 UWP App 同步（LTSC 無前端 App 但服務預設仍會啟動）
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
            # [原則 3 & 5] 防止系統定時在背景喚醒 CompatTelRunner.exe 等遙測程式，並收乾淨已停用服務的殘留排程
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
        Name = '硬體與 Microsoft 元件按需最佳化'
        Run  = {
            # 僅在偵測到對應硬體驅動服務／Microsoft 元件排程存在時才處理，不存在則靜默略過，維持腳本跨機通用
            # 刻意保留：NVDisplay.ContainerLocalSystem（NVIDIA 控制面板）、AMD External Events Utility（AMD 內顯輸出／FreeSync／熱鍵）、
            #          AMD Crash Defender Service（含 amdfendr／amdfendrmgr 驅動；原則 4：停用驅動會使裝置管理員 ROOT\AMDLOG\0000 出現黃色驚嘆號，停用裝置亦會留下灰色停用標記）、
            #          RtkAudioUniversalService（Realtek 3.5mm 插孔偵測與音效控制台）、ClickToRunSvc（Office 啟動核心）
            $changed = [System.Collections.Generic.List[string]]::new()

            # --- 1. NVIDIA 按需停用 ---
            $nvServices = @(
                'NVWMI'                 # [原則 3] NVIDIA 企業級 WMI 遠端顯卡資產監控介面（常駐 2 個 nvWmi64.exe），個人機用不到，不影響驅動、CUDA 與控制面板
                'NvTelemetryContainer'  # [原則 3] NVIDIA 完整版驅動／NVIDIA App 附帶的純遙測回傳服務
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
                # [原則 3 & 5] 配對 NVIDIA 遙測排程
                Disable-ScheduledTask -TaskPath $_.TaskPath -TaskName $_.TaskName -ErrorAction Stop | Out-Null
                $changed.Add("排程:$($_.TaskName)")
            }

            # --- 2. Microsoft 殘留與 Office 遙測排程按需停用 ---
            $exactSoftwareTasks = @(
                # [原則 3] Xbox 雲端存檔殘留排程（未安裝 Xbox 環境下純屬冗餘）
                '\Microsoft\XblGameSave\XblGameSaveTask'
                # [原則 3] Office 純效能遙測回報排程（保留 ClickToRunSvc 與更新排程，不影響 Office 運作）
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

            if ($changed.Count -eq 0) {
                return @{ Skip = "未偵測到需要處理的硬體或 Microsoft 元件項目，跳過。" }
            }
            "已套用硬體與 Microsoft 元件按需最佳化 ($($changed.Count) 項：$($changed -join ', '))"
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
