#Requires AutoHotkey v2.0
#NoTrayIcon

if DirExist("D:\")
    ExitApp()

if !(rDir := FindTargetDir(GetScoopRoot(), "rclone", "rclone.exe"))
    ExitApp()

try Run('"' rDir '\rclone.exe" mount "Google Drive": D: --vfs-cache-mode full --vfs-cache-max-size 2G --dir-cache-time 168h --poll-interval 10s --network-mode --no-console --rc --rc-no-auth', rDir, "Hide", &pid)
catch
    ExitApp()

Loop 150 {
    if DirExist("D:\") || !ProcessExist(pid)
        break
    Sleep(200)
}
ExitApp()

; --- helpers ---

IsFile(p) => (a := FileExist(p)) && !InStr(a, "D")

GetScoopRoot() {
    if (env := Trim(EnvGet("SCOOP"))) != ""
        return RTrim(StrReplace(env, "/", "\"), "\")

    Loop Parse, EnvGet("PATH"), ";" {
        dir := Trim(StrReplace(A_LoopField, "/", "\"), ' "\')
        if StrLen(dir) > 6 && SubStr(dir, -6) = "\shims" && IsFile(dir "\scoop.ps1")
            return SubStr(dir, 1, -6)
    }

    home := EnvGet("USERPROFILE")
    xdg := Trim(EnvGet("XDG_CONFIG_HOME"))
    cfg := (xdg = "" ? home "\.config" : RTrim(StrReplace(xdg, "/", "\"), "\")) "\scoop\config.json"
    try if IsFile(cfg) && RegExMatch(FileRead(cfg, "UTF-8"), '"root_path"\s*:\s*"((?:[^"\\]|\\.)+)"', &m) {
        rp := RTrim(StrReplace(StrReplace(StrReplace(Trim(m[1]), "\\", "\"), "\/", "\"), "/", "\"), "\")
        if rp != ""
            return rp
    }

    return home "\scoop"
}

; 版本號每段數字補零到 20 位再比較，避免溢位；無數字的資料夾一律排在版本號之後
VersionKey(name) {
    parts := "", pos := 1
    while RegExMatch(name, "\d+", &m, pos) {
        num := m[0]
        if StrLen(num) < 20
            num := SubStr("00000000000000000000", 1, 20 - StrLen(num)) num
        parts .= (parts != "" ? "." : "") num
        pos := m.Pos + m.Len
    }
    return parts != "" ? "1:" parts : "0:" name
}

FindTargetDir(scoopRoot, app, exe) {
    appRoot := scoopRoot "\apps\" app
    if IsFile(appRoot "\current\" exe)
        return appRoot "\current"
    if !DirExist(appRoot)
        return ""

    bestDir := "", bestKey := ""
    Loop Files, appRoot "\*", "D" {
        if A_LoopFileName = "current" || !IsFile(A_LoopFileFullPath "\" exe)
            continue
        key := VersionKey(A_LoopFileName)
        if bestKey = "" || StrCompare(key, bestKey, true) > 0
            bestKey := key, bestDir := A_LoopFileFullPath
    }
    return bestDir
}
