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
        Name = '右鍵選單常駐「複製路徑」與「開啟 PowerShell」'
        Run  = {
            $hkcu = [Microsoft.Win32.Registry]::CurrentUser
            $setReg = {
                param([string]$SubKey, [hashtable]$Values)
                $k = $hkcu.CreateSubKey($SubKey)
                try {
                    foreach ($entry in $Values.GetEnumerator()) {
                        if ($entry.Value -is [int]) {
                            $k.SetValue($entry.Key, $entry.Value, [Microsoft.Win32.RegistryValueKind]::DWord)
                        } else {
                            $k.SetValue($entry.Key, $entry.Value, [Microsoft.Win32.RegistryValueKind]::String)
                        }
                    }
                } finally {
                    $k.Close()
                }
            }

            # 1. 複製路徑：檔案／資料夾常駐（系統原生多語言；需保留原廠 CopyAsPathMenu 供 CommandStateHandler 呼叫，否則會變灰）
            & $setReg 'Software\Classes\AllFilesystemObjects\shell\windows.copyaspath' @{
                'AppliesTo'                = 'NOT System.FileName:~=":"'
                'CanonicalName'            = '{707C7BC6-685A-4A4D-A275-3966A5A3EFAA}'
                'CommandStateHandler'      = '{3B1599F9-E00A-4BBF-AD3E-B3F99FA87779}'
                'CommandStateSync'         = ''
                'Description'              = '@shell32.dll,-30336'
                'Icon'                     = 'imageres.dll,-5302'
                'InvokeCommandOnSelection' = 1
                'MUIVerb'                  = '@shell32.dll,-30329'
                'VerbHandler'              = '{f3d06e7c-1e45-4a26-847e-f9fcdee59be0}'
                'VerbName'                 = 'copyaspath'
            }

            # 2. 資料夾空白處：複製當前資料夾路徑（帶雙引號，套用系統多語言名稱與圖示）
            & $setReg 'Software\Classes\Directory\Background\shell\CopyCurrentPath' @{
                'AppliesTo'          = 'NOT System.FileName:~=":"'
                'MUIVerb'            = '@shell32.dll,-30329'
                'Icon'               = 'imageres.dll,-5302'
                'NoWorkingDirectory' = ''
            }
            & $setReg 'Software\Classes\Directory\Background\shell\CopyCurrentPath\command' @{
                '' = 'conhost.exe --headless powershell.exe -NoProfile -Command "Set-Clipboard -Value ([char]34 + ''%V'' + [char]34)"'
            }

            # 3. 開啟 PowerShell：資料夾空白處／資料夾／檔案常駐（套用系統多語言名稱），並於 HKCU 隱藏原廠 Shift 專用項
            $psTargets = @(
                @{ Key = 'Software\Classes\Directory\Background\shell\OpenPowerShellHere'; Cmd = 'powershell.exe -NoExit -Command "Set-Location -LiteralPath ''%V''"'; Single = $false; FolderOnly = $true  }
                @{ Key = 'Software\Classes\Directory\shell\OpenPowerShellHere';            Cmd = 'powershell.exe -NoExit -Command "Set-Location -LiteralPath ''%V''"'; Single = $true;  FolderOnly = $true  }
                @{ Key = 'Software\Classes\*\shell\OpenPowerShellHere';                    Cmd = 'powershell.exe -NoExit -Command "Set-Location -LiteralPath (Split-Path -LiteralPath ''%V'')"'; Single = $true; FolderOnly = $false }
            )
            foreach ($t in $psTargets) {
                $props = @{
                    ''                   = '@shell32.dll,-8508'
                    'Icon'               = 'powershell.exe,0'
                    'NoWorkingDirectory' = ''
                }
                if ($t.Single)     { $props['MultiSelectModel'] = 'Single' }
                if ($t.FolderOnly) { $props['AppliesTo']        = 'NOT System.FileName:~=":"' }
                & $setReg $t.Key $props
                & $setReg "$($t.Key)\command" @{ '' = $t.Cmd }
            }
            & $setReg 'Software\Classes\Directory\Background\shell\Powershell' @{ 'ProgrammaticAccessOnly' = '' }
            & $setReg 'Software\Classes\Directory\shell\Powershell'            @{ 'ProgrammaticAccessOnly' = '' }

            "已於右鍵選單常駐「複製路徑」與「開啟 PowerShell」（空白處／資料夾／檔案，僅寫入 HKCU）"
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
