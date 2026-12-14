# windows-optimize.ps1 - 免管理員權限使用者最佳化腳本 (支援 irm | iex)
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）
# 所有項目僅寫入 HKCU，Windows 10 / Windows 11 通用，無需系統管理員權限

Write-Host "開始執行使用者層級最佳化 (免管理員權限)..." -ForegroundColor Cyan
Write-Host "----------------------------------------"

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
            if (-not ([System.Management.Automation.PSTypeName]'Win32.Win32Mouse').Type) {
                Add-Type -MemberDefinition '[DllImport("user32.dll")] public static extern bool SystemParametersInfo(int uAction, int uParam, int[] lpvParam, int fuWinIni);' -Name "Win32Mouse" -Namespace "Win32"
            }
            [Win32.Win32Mouse]::SystemParametersInfo(4, 0, @(0, 0, 0), 3) | Out-Null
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
        Name = '重啟檔案總管套用介面設定'
        Run  = {
            Stop-Process -Name "explorer" -Force -ErrorAction SilentlyContinue
            "已重啟檔案總管，桌面與總管設定已立即生效"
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
