#Requires AutoHotkey v2.0
#SingleInstance Force
#MaxThreadsPerHotkey 5

global THRESHOLD      := 10
global ROBO_THREADS   := 8
global MAX_CONFLICT   := 100
global START_TICK     := A_TickCount
global DEBUG_LOG_PATH := A_ScriptDir "\smart-robocopy.log"

A_IconTip := "Smart Robocopy"
if !A_IsCompiled && FileExist(A_ScriptDir "\smart-robocopy.ico")
    TraySetIcon(A_ScriptDir "\smart-robocopy.ico")

InitDebugTray()
OnExit(HandleDebugExit)
OnError(HandleDebugError)
if (msgTaskbar := DllCall("RegisterWindowMessageW", "Str", "TaskbarCreated", "UInt"))
    OnMessage(msgTaskbar, HandleTaskbarCreated)
WriteDebugLog("START", "pid=" ProcessExist() " admin=" A_IsAdmin " compiled=" A_IsCompiled " bootSec=" Round(A_TickCount / 1000.0, 1) " explorerPid=" ProcessExist("explorer.exe"))

#HotIf IsExplorerPasteContext()
$^v::HandleSmartPaste()
#HotIf

IsExplorerPasteContext() {
    hwnd := WinActive("A")
    if !hwnd
        return false

    cls := WinGetClass(hwnd)
    if (cls = "WorkerW") {
        try {
            if !ControlGetHwnd("SHELLDLL_DefView1", hwnd)
                return false
        } catch {
            return false
        }
    } else if (cls != "CabinetWClass" && cls != "ExploreWClass" && cls != "Progman") {
        return false
    }

    try {
        focused := ControlGetFocus(hwnd)
        if focused {
            ctrlClass := ControlGetClassNN(focused, hwnd)
            if RegExMatch(ctrlClass, "i)^(Edit|RichEdit|ComboBox|DirectUIHWND.*Edit)")
                return false
        }
    }

    return DllCall("IsClipboardFormatAvailable", "UInt", 15, "Int") != 0
}

HandleSmartPaste() {
    files := GetClipboardFiles()
    if (files.Length = 0) {
        SendInput("^v")
        return
    }

    dstDir := GetActiveExplorerPath()
    if (dstDir = "" || !DirExist(dstDir)) {
        SendInput("^v")
        return
    }
    dstDir := NormalizeDir(dstDir)

    if (CountTotalFiles(files, THRESHOLD) <= THRESHOLD) {
        SendInput("^v")
        return
    }

    isMove := IsClipboardMove()
    dstDrive := GetDriveRoot(dstDir)
    allSameDrive := (dstDrive != "")

    for p in files {
        if !FileExist(p)
            continue
        pNorm := NormalizeDir(p)
        parentDir := NormalizeDir(GetParentDir(pNorm))

        ; 同資料夾複製、資料夾貼入自身、同槽剪下貼上 -> 忽略，交回原生處理
        if (StrCompare(parentDir, dstDir, false) = 0) {
            SendInput("^v")
            return
        }
        if InStr(FileGetAttrib(pNorm), "D") {
            if (StrCompare(pNorm, dstDir, false) = 0 || InStr(dstDir "\", pNorm "\", false) = 1) {
                SendInput("^v")
                return
            }
        }
        if (allSameDrive && StrCompare(GetDriveRoot(pNorm), dstDrive, false) != 0)
            allSameDrive := false
    }

    if (isMove && allSameDrive) {
        SendInput("^v")
        return
    }

    conflicts := FindConflicts(files, dstDir, MAX_CONFLICT)

    mode := "skip"
    if (conflicts.Count > 0) {
        mode := ShowConflictDialog(conflicts)
        if (mode = "cancel")
            return
    }

    opText := isMove ? "移動" : "複製"
    ToolTip(opText "中...")

    result := RunRobocopyJobs(files, dstDir, isMove, mode)

    ToolTip()
    DllCall("shell32\SHChangeNotify", "UInt", 0x00001000, "UInt", 0x1005, "Str", dstDir, "Ptr", 0)

    if (result.HasError) {
        ShowErrorDialog(result.LogText)
    } else if (isMove) {
        A_Clipboard := ""
    }
}

ShowConflictDialog(conflicts) {
    choice := "cancel"
    done := false
    countText := conflicts.Truncated ? (MAX_CONFLICT "+") : String(conflicts.Count)

    g := Gui("+AlwaysOnTop -MinimizeBox -MaximizeBox", "同名檔案衝突")
    g.SetFont("s10", "Microsoft JhengHei UI")
    g.MarginX := 16
    g.MarginY := 14

    g.AddText("w440", "已有 " countText " 個同名檔案：")

    g.SetFont("s9", "Consolas")
    g.AddListBox("w440 r10 y+8 +HScroll", SortNatural(conflicts.Items))

    g.SetFont("s10", "Microsoft JhengHei UI")
    btnSkip := g.AddButton("w212 h32 y+12 Default", "全部忽略")
    btnOverwrite := g.AddButton("w212 h32 x+16", "全部覆蓋")

    Finish(val) {
        choice := val
        done := true
        g.Destroy()
    }

    btnSkip.OnEvent("Click", (*) => Finish("skip"))
    btnOverwrite.OnEvent("Click", (*) => Finish("overwrite"))
    g.OnEvent("Escape", (*) => Finish("cancel"))
    g.OnEvent("Close", (*) => Finish("cancel"))

    g.Show("AutoSize Center")
    while !done
        Sleep(20)

    return choice
}

ShowErrorDialog(logText) {
    done := false
    g := Gui("+AlwaysOnTop -MinimizeBox", "複製錯誤")
    g.SetFont("s9", "Consolas")
    g.MarginX := 14
    g.MarginY := 12

    g.AddEdit("w580 r16 +ReadOnly +HScroll +VScroll", logText)

    g.SetFont("s10", "Microsoft JhengHei UI")
    btnClose := g.AddButton("w100 h30 y+10 Default", "關閉")

    CloseWin(*) {
        done := true
        g.Destroy()
    }

    btnClose.OnEvent("Click", CloseWin)
    g.OnEvent("Escape", CloseWin)
    g.OnEvent("Close", CloseWin)

    g.Show("AutoSize Center")
    while !done
        Sleep(20)
}

RunRobocopyJobs(paths, dstDir, isMove, mode) {
    logFile := A_Temp "\smart_robocopy_" A_TickCount "_" Random(1000, 9999) ".log"
    try FileDelete(logFile)

    modeFlags := (mode = "overwrite") ? "/IS /IT" : "/XC /XN /XO"
    commonFlags := "/MT:" ROBO_THREADS " /SJ /SL /R:2 /W:2 /NP /NDL /NJH /NJS /UNILOG+:" QuoteRoboArg(logFile) " " modeFlags

    filesByDir := Map()
    folders := []

    for p in paths {
        if !FileExist(p)
            continue
        pNorm := NormalizeDir(p)
        if InStr(FileGetAttrib(pNorm), "D") {
            folders.Push(pNorm)
        } else {
            SplitPath(pNorm, &name, &dir)
            dirKey := NormalizeDir(dir)
            if !filesByDir.Has(dirKey)
                filesByDir[dirKey] := []
            filesByDir[dirKey].Push(name)
        }
    }

    hasError := false
    fileMoveFlag := isMove ? " /MOV" : ""

    for srcDir, nameList in filesByDir {
        batch := ""
        for name in nameList {
            quoted := ' "' name '"'
            if (StrLen(batch) + StrLen(quoted) > 20000 && batch != "") {
                cmd := "robocopy.exe " QuoteRoboDir(srcDir) " " QuoteRoboDir(dstDir) batch fileMoveFlag " " commonFlags
                if (RunWait(cmd, , "Hide") >= 8)
                    hasError := true
                batch := ""
            }
            batch .= quoted
        }
        if (batch != "") {
            cmd := "robocopy.exe " QuoteRoboDir(srcDir) " " QuoteRoboDir(dstDir) batch fileMoveFlag " " commonFlags
            if (RunWait(cmd, , "Hide") >= 8)
                hasError := true
        }
    }

    folderFlags := isMove ? " /E /MOVE" : " /E"
    for srcFolder in folders {
        SplitPath(srcFolder, &folderName)
        targetSub := dstDir "\" folderName
        cmd := "robocopy.exe " QuoteRoboDir(srcFolder) " " QuoteRoboDir(targetSub) folderFlags " " commonFlags
        if (RunWait(cmd, , "Hide") >= 8)
            hasError := true
    }

    logText := ""
    if (hasError && FileExist(logFile)) {
        try logText := FileRead(logFile, "UTF-16")
    }
    try FileDelete(logFile)

    return { HasError: hasError, LogText: logText }
}

CountTotalFiles(paths, stopAfter) {
    total := 0
    for p in paths {
        if !FileExist(p)
            continue
        attr := ""
        try attr := FileGetAttrib(p)
        if InStr(attr, "D") && !InStr(attr, "L") {
            subCount := 0
            try {
                Loop Files, NormalizeDir(p) "\*.*", "FR" {
                    subCount += 1
                    if (total + subCount > stopAfter)
                        return total + subCount
                }
            }
            total += (subCount > 0 ? subCount : 1)
        } else {
            total += 1
        }
        if (total > stopAfter)
            return total
    }
    return total
}

FindConflicts(paths, dstDir, maxItems := 100) {
    items := []
    count := 0
    truncated := false

    for p in paths {
        if !FileExist(p)
            continue
        pNorm := NormalizeDir(p)
        attr := ""
        try attr := FileGetAttrib(pNorm)

        if InStr(attr, "D") && !InStr(attr, "L") {
            SplitPath(pNorm, &folderName)
            targetBase := dstDir "\" folderName
            if !DirExist(targetBase)
                continue

            prefixLen := StrLen(pNorm) + 2
            try {
                Loop Files, pNorm "\*.*", "FR" {
                    rel := SubStr(A_LoopFileFullPath, prefixLen)
                    if FileExist(targetBase "\" rel) {
                        count += 1
                        if (items.Length < maxItems) {
                            items.Push(folderName "\" rel)
                        } else {
                            truncated := true
                            break
                        }
                    }
                }
            }
        } else {
            SplitPath(pNorm, &fileName)
            if FileExist(dstDir "\" fileName) {
                count += 1
                if (items.Length < maxItems)
                    items.Push(fileName)
                else
                    truncated := true
            }
        }

        if (truncated)
            break
    }

    return { Count: count, Items: items, Truncated: truncated }
}

GetClipboardFiles() {
    files := []
    if !DllCall("IsClipboardFormatAvailable", "UInt", 15, "Int")
        return files
    if !DllCall("OpenClipboard", "Ptr", 0, "Int")
        return files
    try {
        hDrop := DllCall("GetClipboardData", "UInt", 15, "Ptr")
        if (hDrop) {
            count := DllCall("shell32\DragQueryFileW", "Ptr", hDrop, "UInt", 0xFFFFFFFF, "Ptr", 0, "UInt", 0, "UInt")
            Loop count {
                idx := A_Index - 1
                len := DllCall("shell32\DragQueryFileW", "Ptr", hDrop, "UInt", idx, "Ptr", 0, "UInt", 0, "UInt")
                buf := Buffer((len + 1) * 2, 0)
                DllCall("shell32\DragQueryFileW", "Ptr", hDrop, "UInt", idx, "Ptr", buf, "UInt", len + 1, "UInt")
                files.Push(StrGet(buf, "UTF-16"))
            }
        }
    } finally {
        DllCall("CloseClipboard")
    }
    return files
}

IsClipboardMove() {
    static cfDropEffect := DllCall("RegisterClipboardFormatW", "Str", "Preferred DropEffect", "UInt")
    if !DllCall("IsClipboardFormatAvailable", "UInt", cfDropEffect, "Int")
        return false
    if !DllCall("OpenClipboard", "Ptr", 0, "Int")
        return false
    isMove := false
    try {
        hMem := DllCall("GetClipboardData", "UInt", cfDropEffect, "Ptr")
        if (hMem) {
            pMem := DllCall("GlobalLock", "Ptr", hMem, "Ptr")
            if (pMem) {
                effect := NumGet(pMem, 0, "UInt")
                isMove := (effect & 2) != 0
                DllCall("GlobalUnlock", "Ptr", hMem)
            }
        }
    } finally {
        DllCall("CloseClipboard")
    }
    return isMove
}

GetActiveExplorerPath() {
    hwnd := WinActive("A")
    if !hwnd
        return ""

    cls := WinGetClass(hwnd)
    if (cls = "Progman" || cls = "WorkerW")
        return A_Desktop

    if (cls != "CabinetWClass" && cls != "ExploreWClass")
        return ""

    activeTab := 0
    try activeTab := ControlGetHwnd("ShellTabWindowClass1", hwnd)

    shell := ComObject("Shell.Application")
    fallbackPath := ""

    for win in shell.Windows {
        try {
            if (win.HWND != hwnd)
                continue

            if (activeTab) {
                static SID_STopLevelBrowser := "{4C96BE40-915C-11CF-99D3-00AA004AE837}"
                static IID_IShellBrowser    := "{000214E2-0000-0000-C000-000000000046}"

                shellBrowser := ComObjQuery(win, SID_STopLevelBrowser, IID_IShellBrowser)
                tabHwnd := 0
                ComCall(3, shellBrowser, "Ptr*", &tabHwnd)
                if (tabHwnd != activeTab)
                    continue
            }

            path := win.Document.Folder.Self.Path
            if (path != "")
                return path
        } catch {
            try {
                if (fallbackPath = "")
                    fallbackPath := win.Document.Folder.Self.Path
            }
        }
    }

    return fallbackPath
}

NormalizeDir(p) {
    p := RTrim(p, "\")
    if RegExMatch(p, "^[A-Za-z]:$")
        return p "\"
    return p
}

GetParentDir(p) {
    p := RTrim(p, "\")
    SplitPath(p, , &dir)
    return dir
}

GetDriveRoot(p) {
    if RegExMatch(p, "^([A-Za-z]:)", &m)
        return StrUpper(m[1])
    if RegExMatch(p, "^(\\\\[^\\]+\\[^\\]+)", &m)
        return StrUpper(m[1])
    return ""
}

QuoteRoboDir(p) {
    p := RTrim(p, "\")
    if RegExMatch(p, "^[A-Za-z]:$")
        return '"' p '\."'
    return '"' p '"'
}

QuoteRoboArg(p) {
    return '"' p '"'
}

SortNatural(arr) {
    out := arr.Clone()
    n := out.Length
    Loop n - 1 {
        i := A_Index + 1
        key := out[i]
        j := i - 1
        while (j >= 1 && DllCall("shlwapi\StrCmpLogicalW", "Str", out[j], "Str", key, "Int") > 0) {
            out[j + 1] := out[j]
            j -= 1
        }
        out[j + 1] := key
    }
    return out
}

IsDebugLogEnabled() => FileExist(DEBUG_LOG_PATH) != ""

InitDebugTray() {
    A_TrayMenu.Insert("1&", "除錯日誌", ToggleDebugLog)
    A_TrayMenu.Insert("2&")
    SyncDebugTrayMenu()
    OnMessage(0x0404, HandleTrayIconMsg)
    OnMessage(0x0117, HandleMenuInit)
}

HandleTrayIconMsg(wParam, lParam, *) {
    if (lParam = 0x0204 || lParam = 0x0205 || lParam = 0x007B)
        SyncDebugTrayMenu()
}

HandleMenuInit(*) {
    SyncDebugTrayMenu()
}

SyncDebugTrayMenu() {
    if IsDebugLogEnabled()
        A_TrayMenu.Check("除錯日誌")
    else
        A_TrayMenu.Uncheck("除錯日誌")
}

ToggleDebugLog(*) {
    if IsDebugLogEnabled() {
        try FileDelete(DEBUG_LOG_PATH)
    } else {
        ts := FormatTime(, "yyyy-MM-dd HH:mm:ss") "." A_MSec
        try FileAppend(ts " [DEBUG_ON] pid=" ProcessExist() " log=" DEBUG_LOG_PATH "`r`n", DEBUG_LOG_PATH, "UTF-8")
    }
    SyncDebugTrayMenu()
}

WriteDebugLog(event, detail := "") {
    if !IsDebugLogEnabled()
        return
    ts := FormatTime(, "yyyy-MM-dd HH:mm:ss") "." A_MSec
    line := ts " [" event "]" (detail != "" ? " " detail : "") "`r`n"
    try FileAppend(line, DEBUG_LOG_PATH, "UTF-8")
}

HandleTaskbarCreated(*) {
    WriteDebugLog("TASKBAR_CREATED", "explorerPid=" ProcessExist("explorer.exe"))
    ; 開機搶在工作列就緒前啟動時，初始 NIM_ADD 會失敗且 AHK 不一定會自動補回圖示；強制重建系統匣圖示
    A_IconHidden := true
    A_IconHidden := false
}

HandleDebugExit(exitReason, exitCode) {
    runSec := Round((A_TickCount - START_TICK) / 1000.0, 1)
    WriteDebugLog("EXIT", "reason=" exitReason " code=" exitCode " runSec=" runSec)
}

HandleDebugError(err, mode) {
    msg := StrReplace(StrReplace(err.Message, "`r", " "), "`n", " ")
    WriteDebugLog("ERROR", "mode=" mode " what=" err.What " line=" err.Line " msg=" msg)
}
