# windows-optimize.ps1 - 免管理員權限使用者最佳化腳本 (支援 irm | iex)
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）
# 所有項目僅寫入 HKCU，Windows 10 / Windows 11 通用，無需系統管理員權限
#
# 最佳化決策原則：僅納入「有更好替代方案」或「純冗餘無副作用」，且「不造成介面異常／鎖死」的項目

Write-Host "開始執行使用者層級最佳化 (免管理員權限)..." -ForegroundColor Cyan
Write-Host "----------------------------------------"

# 共用 Win32 P/Invoke 輔助類別（單次編譯，避免重複呼叫 Add-Type 拖慢啟動速度）
if (-not ([System.Management.Automation.PSTypeName]'Win32.NativeApi').Type) {
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace Win32 {
    [StructLayout(LayoutKind.Sequential)]
    public struct STICKYKEYS { public uint cbSize; public uint dwFlags; }
    [StructLayout(LayoutKind.Sequential)]
    public struct TOGGLEKEYS { public uint cbSize; public uint dwFlags; }
    [StructLayout(LayoutKind.Sequential)]
    public struct FILTERKEYS {
        public uint cbSize; public uint dwFlags;
        public uint iWaitMSec; public uint iDelayMSec; public uint iRepeatMSec; public uint iBounceMSec;
    }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DEVMODE {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
        public ushort dmSpecVersion; public ushort dmDriverVersion; public ushort dmSize; public ushort dmDriverExtra;
        public uint dmFields;
        public int dmPositionX; public int dmPositionY; public uint dmDisplayOrientation; public uint dmDisplayFixedOutput;
        public short dmColor; public short dmDuplex; public short dmYResolution; public short dmTTOption; public short dmCollate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
        public ushort dmLogPixels; public uint dmBitsPerPel; public uint dmPelsWidth; public uint dmPelsHeight;
        public uint dmDisplayFlags; public uint dmDisplayFrequency;
        public uint dmICMMethod; public uint dmICMIntent; public uint dmMediaType; public uint dmDitherType;
        public uint dmReserved1; public uint dmReserved2; public uint dmPanningWidth; public uint dmPanningHeight;
    }
    public static class NativeApi {
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SystemParametersInfo(int uAction, int uParam, int[] lpvParam, int fuWinIni);
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SystemParametersInfo(uint uiAction, uint uiParam, ref STICKYKEYS pvParam, uint fWinIni);
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SystemParametersInfo(uint uiAction, uint uiParam, ref TOGGLEKEYS pvParam, uint fWinIni);
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SystemParametersInfo(uint uiAction, uint uiParam, ref FILTERKEYS pvParam, uint fWinIni);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern bool EnumDisplaySettings(string deviceName, int modeNum, ref DEVMODE devMode);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        private static extern int ChangeDisplaySettingsEx(string lpszDeviceName, ref DEVMODE lpDevMode, IntPtr hwnd, uint dwflags, IntPtr lParam);

        public static void DisableMouseAccel() {
            SystemParametersInfo(4, 0, new int[] { 0, 0, 0 }, 3);
        }
        public static void DisableAccessHotkeys() {
            var sk = new STICKYKEYS { cbSize = (uint)Marshal.SizeOf(typeof(STICKYKEYS)), dwFlags = 506 };
            SystemParametersInfo(0x003B, sk.cbSize, ref sk, 3);
            var tk = new TOGGLEKEYS { cbSize = (uint)Marshal.SizeOf(typeof(TOGGLEKEYS)), dwFlags = 58 };
            SystemParametersInfo(0x0035, tk.cbSize, ref tk, 3);
            var fk = new FILTERKEYS { cbSize = (uint)Marshal.SizeOf(typeof(FILTERKEYS)), dwFlags = 122, iWaitMSec = 1000, iDelayMSec = 1000, iRepeatMSec = 500, iBounceMSec = 0 };
            SystemParametersInfo(0x0033, fk.cbSize, ref fk, 3);
        }
        public static string SetMaxRefreshRate() {
            var cur = new DEVMODE { dmSize = (ushort)Marshal.SizeOf(typeof(DEVMODE)) };
            if (!EnumDisplaySettings(null, -1, ref cur)) return "SKIP:無法讀取目前顯示模式";
            uint bestHz = cur.dmDisplayFrequency;
            var bestMode = cur;
            var mode = new DEVMODE { dmSize = (ushort)Marshal.SizeOf(typeof(DEVMODE)) };
            for (int i = 0; EnumDisplaySettings(null, i, ref mode); i++) {
                if (mode.dmPelsWidth == cur.dmPelsWidth && mode.dmPelsHeight == cur.dmPelsHeight &&
                    mode.dmBitsPerPel == cur.dmBitsPerPel && mode.dmDisplayFrequency > bestHz) {
                    bestHz = mode.dmDisplayFrequency;
                    bestMode = mode;
                }
            }
            if (bestHz <= cur.dmDisplayFrequency) return string.Format("SKIP:目前已是最高刷新率 ({0}Hz)", cur.dmDisplayFrequency);
            int rc = ChangeDisplaySettingsEx(null, ref bestMode, IntPtr.Zero, 0x00000001 | 0x40000000, IntPtr.Zero);
            if (rc != 0) throw new Exception("ChangeDisplaySettingsEx 失敗，錯誤碼: " + rc);
            return string.Format("已將螢幕刷新率從 {0}Hz 切換為 {1}Hz（已立即生效）", cur.dmDisplayFrequency, bestHz);
        }
    }
}
'@
}

$steps = @(
    @{
        Name = '停用 Bing 線上搜尋'
        Run  = {
            $searchPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Search"
            if (-not (Test-Path $searchPath)) { New-Item -Path $searchPath -Force | Out-Null }
            Set-ItemProperty -Path $searchPath -Name "BingSearchEnabled" -Value 0 -Type DWord -Force -ErrorAction Stop
            "已停用 Bing 線上搜尋"
        }
    }
    @{
        Name = '資料夾自動發現設定'
        Run  = {
            $bagsPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\Bags"
            $bagMRUPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\BagMRU"
            if (Test-Path $bagsPath) { Remove-Item -Path $bagsPath -Recurse -Force }
            if (Test-Path $bagMRUPath) { Remove-Item -Path $bagMRUPath -Recurse -Force }

            $folderPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\Bags\AllFolders\Shell"
            if (-not (Test-Path $folderPath)) { New-Item -Path $folderPath -Force | Out-Null }
            Set-ItemProperty -Path $folderPath -Name "FolderType" -Value "NotSpecified" -Type String -Force -ErrorAction Stop
            "已清除舊資料夾視圖快取並停用自動發現"
        }
    }
    @{
        Name = '桌面系統圖示全部隱藏'
        Run  = {
            $iconPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\HideDesktopIcons\NewStartPanel"
            if (-not (Test-Path $iconPath)) { New-Item -Path $iconPath -Force | Out-Null }
            $icons = @(
                "{20D04FE0-3AEA-1069-A2D8-08002B30309D}", # 本機
                "{645FF040-5081-101B-9F08-00AA002F954E}", # 資源回收筒
                "{59031a47-3f72-44a7-89c5-5595fe6b30ee}", # 使用者檔案
                "{5399E694-6CE5-4D6C-8FCE-1D8870FDCBA0}", # 控制台
                "{F02C1A0D-BE21-4350-88B0-7367FC96EF3C}"  # 網路
            )
            foreach ($guid in $icons) {
                Set-ItemProperty -Path $iconPath -Name $guid -Value 1 -Type DWord -Force -ErrorAction Stop
            }
            "已隱藏全部桌面系統圖示 ($($icons.Count) 項)"
        }
    }
    @{
        Name = '檔案總管檢視與隱私設定'
        Run  = {
            $explorerPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer"
            $advancedPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
            Set-ItemProperty -Path $explorerPath -Name "ShowRecent" -Value 0 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $explorerPath -Name "ShowFrequent" -Value 0 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $advancedPath -Name "Hidden" -Value 1 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $advancedPath -Name "HideFileExt" -Value 0 -Type DWord -Force -ErrorAction Stop
            "已關閉快速存取最近檔案/常用資料夾，並開啟顯示隱藏項目與副檔名"
        }
    }
    @{
        Name = '關閉滑鼠加速'
        Run  = {
            $mousePath = "HKCU:\Control Panel\Mouse"
            Set-ItemProperty -Path $mousePath -Name "MouseSpeed" -Value "0" -Type String -Force -ErrorAction Stop
            Set-ItemProperty -Path $mousePath -Name "MouseThreshold1" -Value "0" -Type String -Force -ErrorAction Stop
            Set-ItemProperty -Path $mousePath -Name "MouseThreshold2" -Value "0" -Type String -Force -ErrorAction Stop
            [Win32.NativeApi]::DisableMouseAccel()
            "已關閉滑鼠加速（已立即生效）"
        }
    }
    @{
        Name = 'Alt + Tab 僅顯示開啟的視窗'
        Run  = {
            $advancedPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
            Set-ItemProperty -Path $advancedPath -Name "MultiTaskingAltTabFilter" -Value 3 -Type DWord -Force -ErrorAction Stop
            "已設定 Alt + Tab 為僅顯示開啟的視窗"
        }
    }
    @{
        Name = '開始選單精簡（僅保留顯示應用程式清單）'
        Run  = {
            # [原則 2] 對應「設定 → 個人化 → 開始」：關閉最常使用、最近新增、最近開啟項目與推薦（SystemPaneSuggestionsEnabled 已於下方統一關閉），僅保留應用程式清單
            $advancedPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
            $startPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Start"
            if (-not (Test-Path $startPath)) { New-Item -Path $startPath -Force | Out-Null }
            Set-ItemProperty -Path $advancedPath -Name "Start_TrackProgs" -Value 0 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $advancedPath -Name "Start_TrackDocs" -Value 0 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $startPath -Name "ShowRecentList" -Value 0 -Type DWord -Force -ErrorAction Stop
            "已精簡開始選單顯示項目（僅保留應用程式清單，重啟總管後立即生效）"
        }
    }
    @{
        Name = '輕鬆使用鍵盤快捷鍵全關與開啟 PrintScreen 截圖'
        Run  = {
            # [原則 2] 對應「設定 → 輕鬆使用 → 鍵盤」：關閉相黏鍵／切換鍵／篩選鍵快捷鍵觸發（避免誤觸跳窗），並開啟 PrintScreen 鍵截圖
            # Flags 數值已對齊實機：506(StickyKeys)、58(ToggleKeys)、122(FilterKeys) 皆為清除 0x04 (HOTKEYACTIVE) 位元
            Set-ItemProperty -Path "HKCU:\Control Panel\Accessibility\StickyKeys" -Name "Flags" -Value "506" -Type String -Force -ErrorAction Stop
            Set-ItemProperty -Path "HKCU:\Control Panel\Accessibility\ToggleKeys" -Name "Flags" -Value "58" -Type String -Force -ErrorAction Stop
            Set-ItemProperty -Path "HKCU:\Control Panel\Accessibility\Keyboard Response" -Name "Flags" -Value "122" -Type String -Force -ErrorAction Stop
            Set-ItemProperty -Path "HKCU:\Control Panel\Keyboard" -Name "PrintScreenKeyForSnippingEnabled" -Value 1 -Type DWord -Force -ErrorAction Stop

            # 透過 SystemParametersInfo 立即刷新輔助鍵盤狀態（免重登）
            [Win32.NativeApi]::DisableAccessHotkeys()
            "已關閉相黏鍵／切換鍵／篩選鍵快捷鍵並開啟 PrintScreen 截圖（已立即生效）"
        }
    }
    @{
        Name = '螢幕切換至目前解析度最高刷新率'
        Run  = {
            # 對應「設定 → 系統 → 螢幕 → 進階顯示設定」：透過 Win32 ChangeDisplaySettingsEx 立即切換至支援的最高刷新率（免重登）
            $msg = [Win32.NativeApi]::SetMaxRefreshRate()
            if ($msg.StartsWith('SKIP:')) { return @{ Skip = $msg.Substring(5) } }
            $msg
        }
    }
    @{
        Name = '禁止 UWP 應用程式在背景執行'
        Run  = {
            # [原則 2 & 3] 防止 UWP 商店 App 在未開啟時偷跑常駐（不影響前景正常開啟）
            # 同時寫入兩個 HKCU 機碼以完全對齊「設定 → 隱私權 → 背景應用程式」手動關閉總開關的行為；
            # 刻意不使用 HKLM AppPrivacy 群組原則，避免設定頁出現紅字鎖死並保留日後手動微調彈性
            $bgPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\BackgroundAccessApplications"
            $searchPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Search"
            if (-not (Test-Path $bgPath)) { New-Item -Path $bgPath -Force | Out-Null }
            if (-not (Test-Path $searchPath)) { New-Item -Path $searchPath -Force | Out-Null }
            Set-ItemProperty -Path $bgPath -Name "GlobalUserDisabled" -Value 1 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $searchPath -Name "BackgroundAppGlobalToggle" -Value 0 -Type DWord -Force -ErrorAction Stop
            "已禁止 UWP 應用程式背景執行（與手動關閉總開關一致，重登後全面生效）"
        }
    }
    @{
        Name = '關閉系統推薦與靜默安裝 App'
        Run  = {
            # [原則 2] 純廣告推送與微軟靜默安裝推廣 App，關閉後無任何功能副作用
            $cdmPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
            if (-not (Test-Path $cdmPath)) { New-Item -Path $cdmPath -Force | Out-Null }
            $cdmKeys = @(
                'SystemPaneSuggestionsEnabled'       # 開始選單推薦
                'SoftLandingEnabled'                 # Windows 提示與技巧通知
                'SilentInstalledAppsEnabled'         # 背景自動靜默安裝推廣 App
                'OemPreInstalledAppsEnabled'         # OEM 預載推廣 App
                'PreInstalledAppsEnabled'            # 系統預載推廣 App
                'SubscribedContent-338388Enabled'    # 開始選單建議內容
                'SubscribedContent-338389Enabled'    # Windows 技巧與建議
                'SubscribedContent-338393Enabled'    # 設定頁推薦內容
                'SubscribedContent-353694Enabled'    # 設定頁推薦內容
                'SubscribedContent-353696Enabled'    # 設定頁推薦內容
            )
            foreach ($k in $cdmKeys) {
                Set-ItemProperty -Path $cdmPath -Name $k -Value 0 -Type DWord -Force -ErrorAction Stop
            }
            "已關閉系統推薦、技巧通知與靜默安裝 ($($cdmKeys.Count) 項)"
        }
    }
    @{
        Name = '使用者層級關閉 GameDVR'
        Run  = {
            # [原則 1] 錄影與截圖已有 OBS／顯卡驅動等更可控工具取代，與 admin 腳本互補讓免權限環境也能生效
            $gcsPath = "HKCU:\System\GameConfigStore"
            $dvrPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\GameDVR"
            if (-not (Test-Path $gcsPath)) { New-Item -Path $gcsPath -Force | Out-Null }
            if (-not (Test-Path $dvrPath)) { New-Item -Path $dvrPath -Force | Out-Null }
            Set-ItemProperty -Path $gcsPath -Name "GameDVR_Enabled" -Value 0 -Type DWord -Force -ErrorAction Stop
            Set-ItemProperty -Path $dvrPath -Name "AppCaptureEnabled" -Value 0 -Type DWord -Force -ErrorAction Stop
            "已於使用者層級關閉 GameDVR 遊戲錄製"
        }
    }
    @{
        Name = '使用者層級隱私瘦身'
        Run  = {
            # [原則 2] 關閉廣告追蹤識別碼、筆跡／輸入個人化隱式蒐集與診斷量身打造體驗，無功能副作用
            $privacySettings = @(
                @{ Path = "HKCU:\Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo"; Name = "Enabled"; Value = 0 }
                @{ Path = "HKCU:\Software\Microsoft\InputPersonalization"; Name = "RestrictImplicitInkCollection"; Value = 1 }
                @{ Path = "HKCU:\Software\Microsoft\InputPersonalization"; Name = "RestrictImplicitTextCollection"; Value = 1 }
                @{ Path = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Privacy"; Name = "TailoredExperiencesWithDiagnosticDataEnabled"; Value = 0 }
            )
            foreach ($item in $privacySettings) {
                if (-not (Test-Path $item.Path)) { New-Item -Path $item.Path -Force | Out-Null }
                Set-ItemProperty -Path $item.Path -Name $item.Name -Value $item.Value -Type DWord -Force -ErrorAction Stop
            }
            "已套用使用者層級隱私瘦身 ($($privacySettings.Count) 項)"
        }
    }
    @{
        Name = '重啟檔案總管與搜尋介面套用設定'
        Run  = {
            # 重啟 explorer 立即套用桌面與總管設定；同步結束 SearchApp/SearchHost 讓 Bing 搜尋停用立即生效（免重登）
            Stop-Process -Name "SearchApp", "SearchHost" -Force -ErrorAction SilentlyContinue
            Stop-Process -Name "explorer" -Force -ErrorAction SilentlyContinue
            "已重啟檔案總管並刷新搜尋介面，介面與搜尋設定已立即生效"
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
