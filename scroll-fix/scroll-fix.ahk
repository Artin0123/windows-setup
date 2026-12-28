#Requires AutoHotkey v2.0
#SingleInstance Force
#MaxThreadsPerHotkey 1
A_MaxHotkeysPerInterval := 500

iniPath := A_ScriptDir "\scroll-fix.ini"
logPath := A_ScriptDir "\scroll-fix.log"
logBuf  := ""

reverseWindowMs   := 400
minFirstReverseMs := 40
firstNotchDelayMs := 60
sameDirDupMs      := 10
confirmNotches    := 3
logEnabled        := 0
MAX_LOG_BYTES     := 524288  ; 日誌上限 512 KB，超過自動清空重記避免暴增

DllCall("QueryPerformanceFrequency", "Int64*", &qpcFreq := 0)
NowMs() {
    global qpcFreq
    DllCall("QueryPerformanceCounter", "Int64*", &cnt := 0)
    return (cnt * 1000.0) / qpcFreq
}

lastDir         := 0
lastEmitTick    := 0
lastRawTick     := 0
lastRawUpTick   := 0
lastRawDownTick := 0
pendingDir      := 0
pendingCount    := 0
coldDir         := 0
blockedCount    := 0

LoadConfig()
SetupTray()
SetTimer(FlushLog, 500)
OnExit((*) => FlushLog())

$*WheelUp::HandleWheel(1)
$*WheelDown::HandleWheel(-1)

HandleWheel(dir) {
    global reverseWindowMs, minFirstReverseMs, firstNotchDelayMs, sameDirDupMs, confirmNotches
    global lastDir, lastEmitTick, lastRawTick, lastRawUpTick, lastRawDownTick
    global pendingDir, pendingCount, coldDir, blockedCount

    now := NowMs()
    dtRaw := lastRawTick ? Round(now - lastRawTick, 1) : -1
    dtEmit := lastEmitTick ? Round(now - lastEmitTick, 1) : -1
    lastSameTick := dir > 0 ? lastRawUpTick : lastRawDownTick
    dtSame := lastSameTick ? Round(now - lastSameTick, 1) : -1

    ; 1. 過濾同向極短雙擊雜訊（依各方向獨立計時，即使中間夾了 4ms 假反向也無法繞過）
    if dtSame >= 0 && dtSame < sameDirDupMs {
        blockedCount += 1
        WriteLog(now, dir, dtSame, dtEmit, "DROP_DUP")
        UpdateTip()
        return
    }
    lastRawTick := now
    if dir > 0
        lastRawUpTick := now
    else
        lastRawDownTick := now

    ; 1.5 停頓後首格觀察期（FirstNotchDelayMs）內收到第 2 格事件
    if coldDir != 0 {
        SetTimer(FlushCold, 0)
        prev := coldDir, coldDir := 0
        if dir = prev {
            EmitWheel(dir, 2)
            WriteLog(now, dir, dtRaw, dtEmit, "COLD_CONFIRM(x2)")
            lastDir := dir, lastEmitTick := now
        } else {
            ; 觀察期內出現相反脈衝（無法確定先假後真或先真後假）：兩者皆作廢且不鎖定方向，避免賭錯反彈
            blockedCount += 2
            UpdateTip()
            lastDir := 0, lastEmitTick := 0
            WriteLog(now, dir, dtRaw, dtEmit, "COLD_CANCEL_PAIR")
        }
        return
    }

    ; 2. 若已在等待同向確認且未停頓過久（dtRaw < reverseWindowMs），直接走確認分支，不可誤判為冷啟動
    if pendingDir = dir && dtRaw >= 0 && dtRaw < reverseWindowMs {
        pendingCount += 1
        if pendingCount >= confirmNotches {
            n := pendingCount
            pendingDir := 0, pendingCount := 0
            EmitWheel(dir, n)
            WriteLog(now, dir, dtRaw, dtEmit, "CONFIRM(x" n ")")
            lastDir := dir, lastEmitTick := now
        } else {
            WriteLog(now, dir, dtRaw, dtEmit, "HOLD(" pendingCount "/" confirmNotches ")")
        }
        return
    }

    ; 3. 首次滾動或停頓超過保護視窗：一律進入首格極短緩衝，防止停頓後起手先吐假脈衝
    if lastDir = 0 || dtEmit >= reverseWindowMs {
        stale := pendingCount
        if stale > 0 {
            blockedCount += stale
            pendingDir := 0, pendingCount := 0
            UpdateTip()
        }
        if firstNotchDelayMs > 0 {
            coldDir := dir
            SetTimer(FlushCold, -firstNotchDelayMs)
            WriteLog(now, dir, dtRaw, dtEmit, stale > 0 ? "COLD_HOLD+DROP_STALE(" stale ")" : "COLD_HOLD")
            return
        }
        EmitWheel(dir, 1)
        WriteLog(now, dir, dtRaw, dtEmit, stale > 0 ? "PASS_AFTER_PAUSE+DROP_STALE(" stale ")" : "PASS_AFTER_PAUSE")
        lastDir := dir, lastEmitTick := now
        return
    }

    ; 4. 保護視窗內與主方向一致：直接放行，並清除先前殘留的孤立反向雜訊
    if dir = lastDir {
        action := "PASS"
        if pendingCount > 0 {
            action := "PASS+DROP_ORPHAN(" pendingCount ")"
            blockedCount += pendingCount
            pendingDir := 0, pendingCount := 0
            UpdateTip()
        }
        EmitWheel(dir, 1)
        WriteLog(now, dir, dtRaw, dtEmit, action)
        lastDir := dir, lastEmitTick := now
        return
    }

    ; 5. 視窗內的第 1 格反向：極短間隔視為回彈直接丟棄，其餘暫存待確認
    if minFirstReverseMs > 0 && dtEmit < minFirstReverseMs {
        blockedCount += 1
        WriteLog(now, dir, dtRaw, dtEmit, "DROP_FAST_REV")
        UpdateTip()
        return
    }
    pendingDir := dir, pendingCount := 1
    if pendingCount >= confirmNotches {
        pendingDir := 0, pendingCount := 0
        EmitWheel(dir, 1)
        WriteLog(now, dir, dtRaw, dtEmit, "CONFIRM(x1)")
        lastDir := dir, lastEmitTick := now
    } else {
        WriteLog(now, dir, dtRaw, dtEmit, "HOLD(1/" confirmNotches ")")
    }
}

FlushCold() {
    global coldDir, lastDir, lastEmitTick
    if coldDir = 0
        return
    d := coldDir, coldDir := 0
    EmitWheel(d, 1)
    now := NowMs()
    lastDir := d, lastEmitTick := now
    WriteLog(now, d, -1, -1, "COLD_PASS")
}

EmitWheel(dir, count) {
    key := dir > 0 ? "WheelUp" : "WheelDown"
    Send("{Blind}{" key (count > 1 ? " " count : "") "}")
}

WriteLog(tick, dir, dtRaw, dtEmit, action) {
    global logEnabled, logBuf
    if !logEnabled
        return
    ts := FormatTime(, "yyyy-MM-dd HH:mm:ss") "." Format("{:03}", A_MSec)
    dStr := dir > 0 ? "UP  " : "DOWN"
    logBuf .= Format("{} | tick={:.1f} | dir={} | dt_raw={}ms | dt_emit={}ms | {}`n", ts, tick, dStr, dtRaw, dtEmit, action)
}

FlushLog() {
    global logBuf, logPath, MAX_LOG_BYTES
    if logBuf = ""
        return
    chunk := logBuf
    logBuf := ""
    try {
        if FileExist(logPath) && FileGetSize(logPath) >= MAX_LOG_BYTES
            FileDelete(logPath)
        FileAppend(chunk, logPath, "UTF-8")
    }
}

LoadConfig() {
    global iniPath, reverseWindowMs, minFirstReverseMs, firstNotchDelayMs, sameDirDupMs, confirmNotches, logEnabled
    if !FileExist(iniPath) {
        defaultIni := "; ScrollFix AHK 設定檔（修改後點托盤右鍵「重新載入設定」即時生效）`r`n"
            . "[Filter]`r`n"
            . "; 反向保護視窗 (ms)：停頓超過此時間再反向進入首格極短緩衝`r`n"
            . "ReverseWindowMs=400`r`n"
            . "; 第 1 格反向最小間隔 (ms)：小於此值直接丟棄，設 0 可關閉`r`n"
            . "MinFirstReverseMs=40`r`n"
            . "; 停頓後首格觀察緩衝 (ms)：防止停頓完第一下先吐假反向，設 0 可關閉`r`n"
            . "FirstNotchDelayMs=60`r`n"
            . "; 同向雙擊過濾 (ms)：攔截極短同向重複觸發（QPC 精準計時），設 0 可關閉`r`n"
            . "SameDirDupMs=10`r`n"
            . "; 視窗內連續幾格反向即確認換向並補發（建議 2，編碼器老化嚴重可設 3）`r`n"
            . "ConfirmNotches=3`r`n"
            . "; 是否記錄滾輪事件日誌 (0=關, 1=開)`r`n"
            . "LogEnabled=0`r`n"
        FileAppend(defaultIni, iniPath, "UTF-8")
    }
    reverseWindowMs   := ReadIntIni("ReverseWindowMs", 400, 0)
    minFirstReverseMs := ReadIntIni("MinFirstReverseMs", 40, 0)
    firstNotchDelayMs := ReadIntIni("FirstNotchDelayMs", 60, 0)
    sameDirDupMs      := ReadIntIni("SameDirDupMs", 10, 0)
    confirmNotches    := ReadIntIni("ConfirmNotches", 3, 1)
    logEnabled        := ReadIntIni("LogEnabled", 0, 0) ? 1 : 0
}

ReadIntIni(key, fallback, minVal) {
    global iniPath
    try {
        v := Integer(IniRead(iniPath, "Filter", key, fallback))
        return v < minVal ? minVal : v
    } catch {
        return fallback
    }
}

ResetState() {
    global lastDir, lastEmitTick, lastRawTick, lastRawUpTick, lastRawDownTick, pendingDir, pendingCount, coldDir
    SetTimer(FlushCold, 0)
    lastDir := 0, lastEmitTick := 0
    lastRawTick := 0, lastRawUpTick := 0, lastRawDownTick := 0
    pendingDir := 0, pendingCount := 0, coldDir := 0
}

SetupTray() {
    global logEnabled
    A_TrayMenu.Delete()
    A_TrayMenu.Add("啟用滾輪防回彈", ToggleFilter)
    A_TrayMenu.Check("啟用滾輪防回彈")
    A_TrayMenu.Add("記錄事件日誌 (Log)", ToggleLog)
    if logEnabled
        A_TrayMenu.Check("記錄事件日誌 (Log)")
    A_TrayMenu.Add()
    A_TrayMenu.Add("開啟設定檔 (ini)", (*) => Run('notepad.exe "' iniPath '"'))
    A_TrayMenu.Add("重新載入設定", ReloadConfig)
    A_TrayMenu.Add("開啟日誌 (log)", OpenLog)
    A_TrayMenu.Add()
    A_TrayMenu.Add("結束", (*) => ExitApp())
    UpdateTip()
    if (msgTaskbar := DllCall("RegisterWindowMessageW", "Str", "TaskbarCreated", "UInt"))
        OnMessage(msgTaskbar, RestoreTrayIcon)
}

RestoreTrayIcon(*) {
    ; 工作列晚於程式就緒或 Explorer 重啟時，強制重建系統匣圖示並恢復提示文字
    A_IconHidden := true
    A_IconHidden := false
    UpdateTip()
}

ToggleFilter(itemName, *) {
    ResetState()
    Suspend(-1)
    A_IsSuspended ? A_TrayMenu.Uncheck(itemName) : A_TrayMenu.Check(itemName)
    UpdateTip()
}

ToggleLog(itemName, *) {
    global logEnabled, iniPath
    if logEnabled
        FlushLog()
    logEnabled := logEnabled ? 0 : 1
    IniWrite(logEnabled, iniPath, "Filter", "LogEnabled")
    logEnabled ? A_TrayMenu.Check(itemName) : A_TrayMenu.Uncheck(itemName)
    UpdateTip()
}

ReloadConfig(*) {
    global logEnabled
    ResetState()
    LoadConfig()
    logEnabled ? A_TrayMenu.Check("記錄事件日誌 (Log)") : A_TrayMenu.Uncheck("記錄事件日誌 (Log)")
    UpdateTip()
}

OpenLog(*) {
    global logPath
    FlushLog()
    if !FileExist(logPath)
        FileAppend("", logPath, "UTF-8")
    Run('notepad.exe "' logPath '"')
}

UpdateTip() {
    global blockedCount, logEnabled
    status := A_IsSuspended ? "（已暫停）" : (logEnabled ? "（日誌開啟）" : "")
    A_IconTip := "ScrollFix AHK" status "｜已攔截：" blockedCount
}
