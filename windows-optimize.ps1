# windows-optimize.ps1 - 免管理員權限使用者最佳化腳本 (支援 irm | iex)
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）
# 所有項目僅寫入 HKCU，Windows 10 / Windows 11 通用，無需系統管理員權限
#
# 最佳化決策原則：僅納入「Windows 介面無開關、不會與手動設定互相干擾、且不造成介面殘影」的使用者層項目
#
# 已移交手動設定（不再由腳本處理，改由 Win + R 清單手動調整）：
#   - 桌面系統圖示、檔案總管檢視與隱私、滑鼠加速、Alt + Tab、開始選單精簡、輕鬆使用鍵盤與 PrintScreen、
#     螢幕最高刷新率、UWP 背景執行、系統推薦與提示 (ContentDeliveryManager)、GameDVR、使用者層隱私（廣告 ID／筆跡個人化／量身打造體驗）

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
            $folderPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\Bags\AllFolders\Shell"
            $curType = (Get-ItemProperty -Path $folderPath -Name "FolderType" -ErrorAction SilentlyContinue).FolderType
            if ($curType -eq "NotSpecified") {
                return @{ Skip = "已停用資料夾自動發現，跳過（保留現有資料夾視圖排版）。" }
            }

            $bagsPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\Bags"
            $bagMRUPath = "HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\Shell\BagMRU"
            if (Test-Path $bagsPath) { Remove-Item -Path $bagsPath -Recurse -Force }
            if (Test-Path $bagMRUPath) { Remove-Item -Path $bagMRUPath -Recurse -Force }

            if (-not (Test-Path $folderPath)) { New-Item -Path $folderPath -Force | Out-Null }
            Set-ItemProperty -Path $folderPath -Name "FolderType" -Value "NotSpecified" -Type String -Force -ErrorAction Stop
            "已清除舊資料夾視圖快取並停用自動發現"
        }
    }
    @{
        Name = '輸入法快捷鍵 (停用 Ctrl + Space 切換輸入法)'
        Run  = {
            # 停用繁中 (00000010) 與簡中 (00000070) 輸入法／非輸入法切換快捷鍵 Ctrl + Space（Windows 介面未提供此開關）
            foreach ($id in '00000010', '00000070') {
                $p = "HKCU:\Control Panel\Input Method\Hot Keys\$id"
                if (-not (Test-Path $p)) { New-Item -Path $p -Force | Out-Null }
                Set-ItemProperty -Path $p -Name "Key Modifiers" -Value ([byte[]](0x00,0xc0,0x00,0x00)) -Type Binary -Force -ErrorAction Stop
                Set-ItemProperty -Path $p -Name "Target IME" -Value ([byte[]](0x00,0x00,0x00,0x00)) -Type Binary -Force -ErrorAction Stop
                Set-ItemProperty -Path $p -Name "Virtual Key" -Value ([byte[]](0xff,0x00,0x00,0x00)) -Type Binary -Force -ErrorAction Stop
            }
            "已停用輸入法 Ctrl + Space 快捷鍵 (00000010 / 00000070，重登後生效)"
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
