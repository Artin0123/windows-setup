# UsnFind end-to-end tests: FullScan, Excludes, Hierarchy Cleanup, Unprivileged USN Sync, Cache, Quoted Path Search
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$exePath = Join-Path $repoRoot "usnfind\usnfind.exe"
if (-not (Test-Path $exePath)) {
    throw "Missing compiled binary: $exePath"
}

Add-Type -TypeDefinition "public static class UsnFindTestCancel { public static bool Never() { return false; } }"
$asm = [System.Reflection.Assembly]::LoadFrom($exePath)
$tSettings = $asm.GetType("UsnFind.AppSettings")
$tStore = $asm.GetType("UsnFind.IndexStore")
$tNtfs = $asm.GetType("UsnFind.NtfsEngine")
$tSearch = $asm.GetType("UsnFind.SearchEngine")
$tCol = $asm.GetType("UsnFind.SortColumn")

function Assert-True($cond, [string]$msg) {
    if (-not $cond) { throw "ASSERT FAILED: $msg" }
    Write-Host "[PASS] $msg" -ForegroundColor Green
}

# 1. Default settings & parent-child hierarchy pruning
$def = $tSettings.GetMethod("CreateDefaults").Invoke($null, @())
Assert-True ($def.IncludePaths.Count -ge 1) "CreateDefaults sets default UserProfile include path"
Assert-True ($def.ExcludePaths.Count -ge 4) "CreateDefaults sets built-in auto-growing exclude paths"

$pruned = $tSettings.GetMethod("AddPathWithHierarchyCleanup").Invoke($null, @($def.IncludePaths, "C:\"))
Assert-True ($pruned -and $def.IncludePaths.Count -eq 1 -and $def.IncludePaths[0] -eq "C:\") "Adding C:\ automatically prunes child UserProfile path"

$dupChild = $tSettings.GetMethod("AddPathWithHierarchyCleanup").Invoke($null, @($def.IncludePaths, $env:USERPROFILE))
Assert-True (-not $dupChild -and $def.IncludePaths.Count -eq 1) "Adding child path under existing parent is ignored"

$normDriveEscaped = $tSettings.GetMethod("NormalizePath").Invoke($null, @('C:"'))
Assert-True ($normDriveEscaped -eq "C:\") "NormalizePath turns escaped drive root arg (C:`") into C:\ instead of CWD"

# 2. Live NTFS FullScan + Exclude + Quoted Path Search + Unprivileged USN Sync + Binary Cache
$testRoot = Join-Path $env:TEMP ("usnfind_test_" + [Guid]::NewGuid().ToString("N"))
$dirWithSpace = Join-Path $testRoot "My Project"
$dirExcluded = Join-Path $testRoot "Ignored"
$dirHidden = Join-Path $testRoot "HiddenBox"
New-Item -ItemType Directory -Path $dirWithSpace, $dirExcluded, $dirHidden -Force | Out-Null
[IO.File]::SetAttributes($dirHidden, [IO.FileAttributes]::Directory -bor [IO.FileAttributes]::Hidden)
[IO.File]::WriteAllText((Join-Path $dirWithSpace "alpha.txt"), "hello")
[IO.File]::WriteAllText((Join-Path $dirWithSpace "beta_large.log"), ("x" * 4096))
$hiddenFile = Join-Path $dirWithSpace "ghost.txt"
[IO.File]::WriteAllText($hiddenFile, "hidden")
[IO.File]::SetAttributes($hiddenFile, [IO.FileAttributes]::Hidden)
[IO.File]::WriteAllText((Join-Path $dirHidden "inside_hidden.txt"), "inside hidden dir")
[IO.File]::WriteAllText((Join-Path $dirExcluded "secret.txt"), "excluded")

try {
    $settings = [Activator]::CreateInstance($tSettings)
    $settings.IncludePaths.Add($testRoot)
    $settings.ExcludePaths.Add($dirExcluded)
    $store = [Activator]::CreateInstance($tStore)
    $neverCancel = [Delegate]::CreateDelegate([Func[bool]], [UsnFindTestCancel].GetMethod("Never"))

    $tNtfs.GetMethod("FullScan").Invoke($null, @($settings, $store, $neverCancel, $null))
    $snap = $store.GetSnapshot()

    $colName = [Enum]::Parse($tCol, "Name")
    $colSize = [Enum]::Parse($tCol, "Size")
    $colPath = [Enum]::Parse($tCol, "Path")

    $rAllFiles = $tSearch.GetMethod("Query").Invoke($null, @($snap, "", $colName, $false, $false, $false))
    Assert-True ($rAllFiles.Length -eq 2) "FullScan finds 2 visible files when ShowFolders=false and ShowHidden=false"

    $rWithHidden = $tSearch.GetMethod("Query").Invoke($null, @($snap, "", $colName, $false, $false, $true))
    Assert-True ($rWithHidden.Length -eq 4) "ShowHidden=true reveals hidden file and file inside hidden folder"

    $rAllWithDirs = $tSearch.GetMethod("Query").Invoke($null, @($snap, "", $colName, $false, $true, $false))
    Assert-True ($rAllWithDirs.Length -eq 4) "ShowFolders=true instantaneously reveals visible folders without rescan"

    $rSecret = $tSearch.GetMethod("Query").Invoke($null, @($snap, "secret", $colName, $false, $false, $true))
    Assert-True ($rSecret.Length -eq 0) "Excluded directory files do not appear in search"

    $rSizeDesc = $tSearch.GetMethod("Query").Invoke($null, @($snap, "", $colSize, $true, $false, $false))
    Assert-True ($snap.Items[$rSizeDesc[0]].Name -eq "beta_large.log") "Size descending puts largest file first"

    # Everything-style quoted path with space + keyword
    $qQuoted = '"' + $dirWithSpace + '" alpha'
    $rQuoted = $tSearch.GetMethod("Query").Invoke($null, @($snap, $qQuoted, $colPath, $false, $false, $false))
    Assert-True ($rQuoted.Length -eq 1 -and $snap.Items[$rQuoted[0]].Name -eq "alpha.txt") "Quoted path with spaces + keyword matches accurately"

    # Unprivileged USN Sync: nested folder creation
    $nestedDir = Join-Path $dirWithSpace "Sub1\Sub2"
    New-Item -ItemType Directory -Path $nestedDir -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $nestedDir "usn_live.txt"), "usn")

    $out1 = $tNtfs.GetMethod("SyncAllVolumes").Invoke($null, @($settings, $store))
    $snap2 = $store.GetSnapshot()
    $rLive = $tSearch.GetMethod("Query").Invoke($null, @($snap2, "usn_live", $colName, $false, $false, $false))
    Assert-True ("$out1" -eq "Updated" -and $rLive.Length -eq 1) "Unprivileged USN sync detects newly created nested folder tree"

    # Unprivileged USN Sync: folder rename updates descendant path in O(1)
    Rename-Item -Path $dirWithSpace -NewName "Renamed Project"
    $out2 = $tNtfs.GetMethod("SyncAllVolumes").Invoke($null, @($settings, $store))
    $snap3 = $store.GetSnapshot()
    $rLive2 = $tSearch.GetMethod("Query").Invoke($null, @($snap3, "usn_live", $colName, $false, $false, $false))
    $newFull = $snap3.GetItemFullPath($snap3.Items[$rLive2[0]])
    Assert-True ("$out2" -eq "Updated" -and $newFull -like "*\Renamed Project\Sub1\Sub2\usn_live.txt") "Unprivileged USN sync updates descendant paths on parent folder rename"

    # Unprivileged USN Sync: subtree deletion prunes descendants
    Remove-Item -Path (Join-Path $testRoot "Renamed Project\Sub1") -Recurse -Force
    $out3 = $tNtfs.GetMethod("SyncAllVolumes").Invoke($null, @($settings, $store))
    $snap4 = $store.GetSnapshot()
    $rLive3 = $tSearch.GetMethod("Query").Invoke($null, @($snap4, "usn_live", $colName, $false, $false, $false))
    Assert-True ("$out3" -eq "Updated" -and $rLive3.Length -eq 0) "Unprivileged USN sync prunes deleted folder subtree"

    # Binary cache save + reload (3-arg TryLoadCache + EnsureSnapshot)
    $cacheFile = Join-Path $testRoot "cache.bin"
    $store.SaveCacheIfDirty($cacheFile)
    $store2 = [Activator]::CreateInstance($tStore)
    $loaded = $store2.TryLoadCache($cacheFile, $settings.ComputeFingerprint(), $false)
    $store2.EnsureSnapshot()
    $snap5 = $store2.GetSnapshot()
    Assert-True ($loaded -and $snap5.FileCount -eq 4) "Binary cache round-trip preserves indexed items including hidden flag"
}
finally {
    Remove-Item -Path $testRoot -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host "`nAll UsnFind tests passed." -ForegroundColor Cyan
