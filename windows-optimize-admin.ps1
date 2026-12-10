# Optimize-All.ps1 - 一键优化脚本 (支持 irm | iex 版)
# 編碼：必須為 UTF-8 無 BOM（irm | iex 執行時含 BOM 會使第一行註解失效報錯）

# --- 1. 自动提权逻辑 (修复版) ---
if (-NOT ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "正在请求管理员权限..." -ForegroundColor Yellow
    try {
        if ($PSCommandPath -and (Test-Path $PSCommandPath)) {
            # 模式A: 本地文件执行
            Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$PSCommandPath`""
        } else {
            # 模式B: irm | iex 执行，没有文件路径
            $tempFile = Join-Path $env:TEMP "Optimize-All.ps1"
            # 把当前内存中的脚本内容写入临时文件
            $MyInvocation.MyCommand.ScriptBlock.ToString() | Set-Content -Path $tempFile -Force -Encoding UTF8
            Start-Process powershell.exe -Verb RunAs -ArgumentList "-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$tempFile`""
        }
    } catch {
        Write-Host "已取消提权，脚本终止。: $($_.Exception.Message)" -ForegroundColor Red
        Read-Host "按 Enter 退出"
    }
    exit
}

Write-Host "已获得管理员权限，开始执行优化..." -ForegroundColor Cyan
Write-Host "----------------------------------------"

# --- 1. Defender 排除清單 (venv / 建置加速；可重複執行，不累積重複項) ---
try {
    $mp = Get-MpPreference -ErrorAction Stop
    $paths = @("$env:USERPROFILE\uwu") | Where-Object { $mp.ExclusionPath -notcontains $_ }
    if ($paths) {
        Add-MpPreference -ExclusionPath $paths -ErrorAction Stop
        Write-Host "[1/8] Defender 排除清單已更新 (path: $($paths -join ', '))" -ForegroundColor Green
    } else {
        Write-Host "[1/8] Defender 排除清單已是最新，跳過。" -ForegroundColor Yellow
    }
} catch {
    Write-Host "[1/8] Defender 排除設定失敗 (可能未安裝 Defender 或權限不足): $($_.Exception.Message)" -ForegroundColor Red
}

# --- 2. 禁用 Ndu 服务 ---
try {
    Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Services\Ndu" -Name "Start" -Value 4 -Type DWord -Force -ErrorAction Stop
    Write-Host "[2/8] 已禁用 Ndu 服务" -ForegroundColor Green
} catch {
    Write-Host "[2/8] Ndu 设置失败: $($_.Exception.Message)" -ForegroundColor Red
}

# --- 3. 关闭休眠---
try {
    powercfg /h off
    if ($LASTEXITCODE -eq 0) {
        Write-Host "[3/8] 已关闭休眠" -ForegroundColor Green
    } else {
        throw "powercfg 返回错误码 $LASTEXITCODE"
    }
} catch {
    Write-Host "[3/8] 关闭休眠失败: $($_.Exception.Message)" -ForegroundColor Red
}

# --- 4. 解锁 Boost Mode ---
$boostPath = "HKLM:\SYSTEM\CurrentControlSet\Control\Power\PowerSettings\54533251-82be-4824-96c1-47b60b740d00\be337238-0d82-4146-a960-4f3749d470c7"
if (Test-Path $boostPath) {
    Set-ItemProperty -Path $boostPath -Name "Attributes" -Value 2 -Type DWord -Force
    Write-Host "[4/8] 已解锁：处理器性能提升模式 (Boost Mode)" -ForegroundColor Green
}

# --- 5. 輸入法快捷鍵 (原 hotkey.reg，HKEY_USERS\.DEFAULT 需要管理員) ---
try {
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
    Write-Host "[5/8] 已套用輸入法快捷鍵 (hotkey)" -ForegroundColor Green
} catch {
    Write-Host "[5/8] hotkey 設定失敗: $($_.Exception.Message)" -ForegroundColor Red
}

# --- 6. Microsoft Edge 策略 (Policies) ---
try {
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
    Write-Host "[6/8] 已套用 Microsoft Edge 策略 ($($edgePolicies.Count) 項)" -ForegroundColor Green
} catch {
    Write-Host "[6/8] Microsoft Edge 策略設定失敗: $($_.Exception.Message)" -ForegroundColor Red
}

# --- 7. 系統隱私與原則設定 (WinUtil 精選) ---
try {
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
    Write-Host "[7/8] 已套用系統隱私與原則設定 ($($sysPolicies.Count) 項)" -ForegroundColor Green
} catch {
    Write-Host "[7/8] 系統原則設定失敗: $($_.Exception.Message)" -ForegroundColor Red
}

# --- 8. 停用非必要背景服務 ---
try {
    $disableServices = @('DiagTrack', 'SharedAccess', 'MapsBroker', 'CscService', 'SysMain', 'DusmSvc', 'WebClient', 'stisvc')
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

    # UserSvc 範本服務 (OneSyncSvc: Disabled=4)
    $userSvcTemplates = [ordered]@{
        OneSyncSvc = 4
    }
    foreach ($entry in $userSvcTemplates.GetEnumerator()) {
        $regPath = "HKLM:\SYSTEM\CurrentControlSet\Services\$($entry.Key)"
        if (Test-Path $regPath) {
            Set-ItemProperty -Path $regPath -Name "Start" -Value $entry.Value -Type DWord -Force -ErrorAction Stop
            if ($entry.Value -eq 4) {
                Get-Service -Name "$($entry.Key)_*" -ErrorAction SilentlyContinue |
                    Where-Object { $_.Status -eq 'Running' } |
                    Stop-Service -Force -ErrorAction SilentlyContinue
            }
            $changedCount++
        }
    }

    Write-Host "[8/8] 已套用服務最佳化 ($changedCount 項)" -ForegroundColor Green
} catch {
    Write-Host "[8/8] 服務最佳化失敗: $($_.Exception.Message)" -ForegroundColor Red
}

Write-Host "----------------------------------------"
Write-Host "全部完成！" -ForegroundColor Cyan
Read-Host "按 Enter 退出"