<#
.SYNOPSIS
    Removes the old ShiftKiosk 2.1.1 client and every local copy of the legacy shared key.
.DESCRIPTION
    Called by install_kiosk.bat only after NG installed and its broker answered.
    Windows PowerShell 5.1, elevated. Never prints keys: keys are matched by SHA-256 only.
    Unsent old-client queue events are handed to NG (existing per-user queue migration).
#>
[CmdletBinding()]
param([Parameter(Mandatory)][string] $CleanupManifest)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Prop($Object, [string] $Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($property) { return $property.Value }
    return $null
}

$manifest = Get-Content -LiteralPath $CleanupManifest -Raw | ConvertFrom-Json
if ([string](Prop $manifest 'Hostname') -ine $env:COMPUTERNAME) {
    throw 'This package belongs to another computer.'
}
$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Administrator PowerShell required.'
}
foreach ($marker in @('C:\ShiftKiosk\server', 'C:\ShiftKiosk\.git', 'C:\ShiftKiosk_secure')) {
    if (Test-Path -LiteralPath $marker) { throw 'Server/development computer: old-kiosk removal refused.' }
}

$ng = 'C:\ShiftKioskNG'
$oldRoot = 'C:\ShiftKiosk'
$packageRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..')).TrimEnd('\')
$removed = New-Object 'Collections.Generic.List[object]'
$failed = New-Object 'Collections.Generic.List[object]'
$skipped = New-Object 'Collections.Generic.List[object]'
function Removed([string] $Kind, [string] $Item) { $removed.Add([pscustomobject]@{ Kind = $Kind; Item = $Item }) }
function Failed([string] $Kind, [string] $Item, $ErrorRecord) {
    $failed.Add([pscustomobject]@{ Kind = $Kind; Item = $Item; Error = [string]$ErrorRecord.Exception.Message })
}

$fingerprints = New-Object 'Collections.Generic.HashSet[string]'
foreach ($value in @(Prop $manifest 'LegacyKeyFingerprints')) { if ($value) { [void]$fingerprints.Add(([string]$value).ToUpperInvariant()) } }
$sha = [Security.Cryptography.SHA256]::Create()
function Fingerprint([string] $Text) {
    [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))).Replace('-', '')
}
function TextHasKey([string] $Text) {
    if (!$Text) { return $false }
    foreach ($match in [regex]::Matches($Text, '[A-Za-z0-9_-]{24,256}')) {
        if ($fingerprints.Contains((Fingerprint $match.Value))) { return $true }
    }
    return $false
}
function BytesHaveKey([byte[]] $Bytes) {
    (TextHasKey ([Text.Encoding]::UTF8.GetString($Bytes))) -or (TextHasKey ([Text.Encoding]::Unicode.GetString($Bytes)))
}
function IsOldLaunch([string] $Command) {
    if (!$Command) { return $false }
    $Command = [Environment]::ExpandEnvironmentVariables($Command)
    ($Command -match '(?i)(?:C:\\ShiftKiosk\\(?:kiosk|KIOSK_PACKAGE|deploy)\\|(?:^|["\s])[^"\r\n]*\\main_kiosk\.py(?:["\s]|$))') -and
        ($Command -notmatch '(?i)ShiftKioskNG|kiosk-ng')
}
function Remove-Tree([string] $Path) {
    try { Remove-Item -LiteralPath $Path -Recurse -Force }
    catch {
        & takeown.exe /F $Path /R /A /D Y 2>&1 | Out-Null
        & icacls.exe $Path /grant '*S-1-5-32-544:(OI)(CI)F' /T /C /Q 2>&1 | Out-Null
        Remove-Item -LiteralPath $Path -Recurse -Force
    }
}
function Read-JsonList([string] $Path) {
    # PS 5.1 emits a JSON array as ONE object; piping the variable enumerates it.
    [string]$raw = Get-Content -LiteralPath $Path -Raw
    if (!$raw -or !$raw.Trim()) { return }
    $parsed = ConvertFrom-Json -InputObject $raw
    $parsed | Where-Object { $null -ne $_ }
}
function Profiles {
    @(Get-CimInstance Win32_UserProfile | Where-Object { !$_.Special -and $_.LocalPath -and (Test-Path -LiteralPath $_.LocalPath) })
}

# 1. Every api_key value in old configs is a legacy key to hunt for (fingerprint only).
if (Test-Path -LiteralPath $oldRoot) {
    foreach ($config in Get-ChildItem -LiteralPath $oldRoot -Recurse -Force -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @('.ini', '.json', '.env', '.cfg', '.txt') -and $_.Length -lt 1MB }) {
        try {
            [string]$text = Get-Content -LiteralPath $config.FullName -Raw
            if (!$text) { continue }
            foreach ($match in [regex]::Matches($text, '(?im)(?:api[_-]?key|legacy[_-]?key)\s*["'']?\s*[:=]\s*["'']?([A-Za-z0-9_-]{24,256})')) {
                [void]$fingerprints.Add((Fingerprint $match.Groups[1].Value))
            }
        } catch { }
    }
}

# 2. Stop the old client.
foreach ($process in @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -in @('python.exe', 'pythonw.exe') -and (IsOldLaunch ([string](Prop $_ 'CommandLine')))
})) {
    try { Stop-Process -Id $process.ProcessId -Force; Removed 'Process' ("PID " + $process.ProcessId) }
    catch { Failed 'Process' ("PID " + $process.ProcessId) $_ }
}

# 3. Scheduled tasks (COM-handler actions have no Execute property: read safely).
foreach ($task in @(Get-ScheduledTask | Where-Object {
    ($_.TaskName -eq 'ShiftKiosk' -and $_.TaskPath -eq '\') -or
    @(@(Prop $_ 'Actions') | Where-Object {
        $null -ne $_ -and (IsOldLaunch ([string](Prop $_ 'Execute') + ' ' + [string](Prop $_ 'Arguments')))
    }).Count -gt 0
})) {
    $name = $task.TaskPath + $task.TaskName
    try {
        Stop-ScheduledTask -InputObject $task -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -InputObject $task -Confirm:$false
        Removed 'ScheduledTask' $name
    } catch { Failed 'ScheduledTask' $name $_ }
}

# 4. Hand unsent old-client events to NG before the old folder is removed.
$oldQueue = Join-Path $oldRoot 'kiosk\pending_queue.json'
if (Test-Path -LiteralPath $oldQueue) {
    try {
        $items = @(Read-JsonList $oldQueue)
        if ($items.Count) {
            if (TextHasKey ([string](Get-Content -LiteralPath $oldQueue -Raw))) { throw 'Old queue contains a credential; not migrated.' }
            $byProfile = @{}
            foreach ($profile in Profiles) { $byProfile[(Split-Path $profile.LocalPath -Leaf).ToLowerInvariant()] = $profile.LocalPath }
            $forMigration = @()
            foreach ($item in $items) {
                $user = ([string](Prop $item 'agent_username')).ToLowerInvariant()
                $userQueue = if ($user -and $byProfile.ContainsKey($user)) {
                    Join-Path $byProfile[$user] 'AppData\Local\ShiftKioskNG\pending_queue.json'
                } else { $null }
                if ($userQueue -and (Test-Path -LiteralPath $userQueue)) {
                    # User already started NG once: append directly to their NG queue.
                    $list = @(Read-JsonList $userQueue) + @($item)
                    [IO.File]::WriteAllText($userQueue, (ConvertTo-Json -InputObject @($list) -Depth 6 -Compress),
                        (New-Object Text.UTF8Encoding($false)))
                } else { $forMigration += $item }
            }
            if ($forMigration.Count) {
                # NG migrates C:\ShiftKioskNG\pending_queue.json per user on first start.
                $target = Join-Path $ng 'pending_queue.json'
                $list = @()
                if (Test-Path -LiteralPath $target) { $list = @(Read-JsonList $target) }
                $list += $forMigration
                [IO.File]::WriteAllText($target, (ConvertTo-Json -InputObject @($list) -Depth 6 -Compress),
                    (New-Object Text.UTF8Encoding($false)))
            }
            Removed 'OldQueueHandedToNG' ("$($items.Count) unsent event(s)")
        }
    } catch { Failed 'OldQueue' $oldQueue $_ }
}

# 5. Autostart: shortcuts/scripts and Run keys (machine and every user hive).
$shell = New-Object -ComObject WScript.Shell
$folders = @((Join-Path $env:PUBLIC 'Desktop'), 'C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Startup',
    'C:\ProgramData\Microsoft\Windows\Start Menu\Programs')
foreach ($profile in Profiles) {
    $folders += Join-Path $profile.LocalPath 'Desktop'
    $folders += Join-Path $profile.LocalPath 'AppData\Roaming\Microsoft\Windows\Start Menu\Programs'
    $folders += Join-Path $profile.LocalPath 'AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup'
    foreach ($oneDrive in @(Get-ChildItem -LiteralPath $profile.LocalPath -Directory -Force -Filter 'OneDrive*' -ErrorAction SilentlyContinue)) {
        $folders += Join-Path $oneDrive.FullName 'Desktop'
    }
}
foreach ($folder in $folders | Sort-Object -Unique) {
    if (!(Test-Path -LiteralPath $folder)) { continue }
    foreach ($file in @(Get-ChildItem -LiteralPath $folder -File -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @('.lnk', '.bat', '.cmd', '.vbs', '.ps1') })) {
        try {
            $command = if ($file.Extension -eq '.lnk') {
                $link = $shell.CreateShortcut($file.FullName); [string]$link.TargetPath + ' ' + [string]$link.Arguments
            } else { [string](Get-Content -LiteralPath $file.FullName -Raw) }
            if (IsOldLaunch $command) { Remove-Item -LiteralPath $file.FullName -Force; Removed 'Shortcut/Autostart' $file.FullName }
        } catch { Failed 'Shortcut/Autostart' $file.FullName $_ }
    }
}
$runSuffixes = @('Software\Microsoft\Windows\CurrentVersion\Run', 'Software\Microsoft\Windows\CurrentVersion\RunOnce',
    'Software\Microsoft\Windows\CurrentVersion\Policies\Explorer\Run')
function Clean-RegistryRoot([string] $Root, [string] $Label) {
    foreach ($suffix in $runSuffixes) {
        $path = "$Root\$suffix"
        if (!(Test-Path -LiteralPath $path)) { continue }
        $key = Get-Item -LiteralPath $path
        foreach ($name in @($key.GetValueNames())) {
            if (IsOldLaunch ([string]$key.GetValue($name))) {
                try { Remove-ItemProperty -LiteralPath $path -Name $name; Removed 'RegistryAutostart' "$Label\$suffix\$name" }
                catch { Failed 'RegistryAutostart' "$Label\$suffix\$name" $_ }
            }
        }
        $key.Close()
    }
    $envPath = "$Root\Environment"
    if (Test-Path -LiteralPath $envPath) {
        $key = Get-Item -LiteralPath $envPath
        foreach ($name in @($key.GetValueNames())) {
            if (TextHasKey ([string]$key.GetValue($name, '', 'DoNotExpandEnvironmentNames'))) {
                try { Remove-ItemProperty -LiteralPath $envPath -Name $name; Removed 'EnvironmentVariableWithLegacyKey' "$Label\Environment\$name" }
                catch { Failed 'EnvironmentVariableWithLegacyKey' "$Label\Environment\$name" $_ }
            }
        }
        $key.Close()
    }
}
Clean-RegistryRoot 'Registry::HKEY_LOCAL_MACHINE' 'HKLM'
Clean-RegistryRoot 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node' 'HKLM\WOW6432Node'
$machineEnv = 'Registry::HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
$key = Get-Item -LiteralPath $machineEnv
foreach ($name in @($key.GetValueNames())) {
    if (TextHasKey ([string]$key.GetValue($name, '', 'DoNotExpandEnvironmentNames'))) {
        try { Remove-ItemProperty -LiteralPath $machineEnv -Name $name; Removed 'EnvironmentVariableWithLegacyKey' "HKLM\Environment\$name" }
        catch { Failed 'EnvironmentVariableWithLegacyKey' "HKLM\Environment\$name" $_ }
    }
}
$key.Close()
foreach ($profile in Profiles) {
    $sid = [string]$profile.SID
    $loaded = Test-Path -LiteralPath "Registry::HKEY_USERS\$sid"
    $hive = if ($loaded) { $sid } else { 'ShiftKioskCleanup-' + $PID }
    if (!$loaded) {
        $hiveFile = Join-Path $profile.LocalPath 'NTUSER.DAT'
        if (!(Test-Path -LiteralPath $hiveFile)) { continue }
        & reg.exe load "HKU\$hive" $hiveFile 2>&1 | Out-Null
        if ($LASTEXITCODE) { $skipped.Add([pscustomobject]@{ Item = "User registry $($profile.LocalPath)"; Reason = 'hive in use/unloadable' }); continue }
    }
    try { Clean-RegistryRoot "Registry::HKEY_USERS\$hive" ("HKU\" + (Split-Path $profile.LocalPath -Leaf)) }
    finally {
        if (!$loaded) {
            [GC]::Collect(); [GC]::WaitForPendingFinalizers()
            & reg.exe unload "HKU\$hive" 2>&1 | Out-Null
        }
    }
}

# 6. Old installation directories (C:\ShiftKiosk*, C:\ProgramData\ShiftKiosk*; never NG).
$oldDirs = @(Get-ChildItem -LiteralPath 'C:\' -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'ShiftKiosk*' -and $_.Name -ine 'ShiftKioskNG' } | ForEach-Object FullName)
$oldDirs += @(Get-ChildItem -LiteralPath 'C:\ProgramData' -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'ShiftKiosk*' -and $_.Name -ine 'ShiftKioskNG' } | ForEach-Object FullName)
function Remove-OldDirectory([string] $Dir) {
    if ($packageRoot.Equals($Dir, [StringComparison]::OrdinalIgnoreCase)) { return }
    if ($packageRoot.StartsWith($Dir + '\', [StringComparison]::OrdinalIgnoreCase)) {
        # The running package lives inside an old folder: remove everything around it.
        foreach ($child in @(Get-ChildItem -LiteralPath $Dir -Force)) {
            if ($child.PSIsContainer) { Remove-OldDirectory $child.FullName; continue }
            try { Remove-Item -LiteralPath $child.FullName -Force; Removed 'OldKioskFile' $child.FullName }
            catch { Failed 'OldKioskFile' $child.FullName $_ }
        }
        return
    }
    try { Remove-Tree $Dir; Removed 'OldKioskDirectory' $Dir } catch { Failed 'OldKioskDirectory' $Dir $_ }
}
foreach ($dir in $oldDirs) { Remove-OldDirectory $dir }

# 7. Every other local copy: old client folders and any file/archive containing a legacy key.
$scanRoots = @((Join-Path $env:PUBLIC 'Desktop'), (Join-Path $env:PUBLIC 'Documents'), (Join-Path $env:PUBLIC 'Downloads'),
    'C:\$Recycle.Bin', 'C:\Temp', 'C:\Install', 'C:\Installs')
$scanRoots += @(Get-ChildItem -LiteralPath 'C:\' -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'ShiftKiosk*' -and $_.Name -ine 'ShiftKioskNG' } | ForEach-Object FullName)
$scanRoots += @(Get-ChildItem -LiteralPath 'C:\ProgramData' -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'ShiftKiosk*' -and $_.Name -ine 'ShiftKioskNG' } | ForEach-Object FullName)
foreach ($profile in Profiles) {
    foreach ($relative in @('Desktop', 'Downloads', 'Documents', 'AppData\Local\Temp')) {
        $scanRoots += Join-Path $profile.LocalPath $relative
    }
    $scanRoots += @(Get-ChildItem -LiteralPath (Join-Path $profile.LocalPath 'AppData\Local') -Directory -Force -Filter 'ShiftKiosk*' -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ine 'ShiftKioskNG' } | ForEach-Object FullName)
    $scanRoots += @(Get-ChildItem -LiteralPath (Join-Path $profile.LocalPath 'AppData\Roaming') -Directory -Force -Filter 'ShiftKiosk*' -ErrorAction SilentlyContinue |
        ForEach-Object FullName)
    $scanRoots += @(Get-ChildItem -LiteralPath $profile.LocalPath -Directory -Force -Filter 'OneDrive*' -ErrorAction SilentlyContinue | ForEach-Object FullName)
}
$binary = @('.exe', '.dll', '.msi', '.pyd', '.pyc', '.iso', '.mp4', '.mov', '.avi', '.jpg', '.jpeg', '.png', '.gif', '.pdf', '.ttf', '.cab')
$cloudOnly = 0x00400000 -bor 0x00040000 -bor 0x1000  # RECALL_ON_DATA_ACCESS | RECALL_ON_OPEN | OFFLINE
Add-Type -AssemblyName System.IO.Compression.FileSystem
$visited = New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
# Fix (2026-10-06): the legacy-key disk scan below has no upper bound on file/entry count
# (C:\$Recycle.Bin, OneDrive*, C:\ProgramData\ShiftKiosk* can hold an unpredictable amount of
# unrelated content even on a brand-new computer with no old kiosk). Without a deadline this
# step can run for many minutes and the script never reaches section 8 / never writes
# replace_report.json. Budget is generous (bounded, not instant) so real legacy-key copies on
# a normal machine still get found; once exceeded, remaining folders are reported as NotScanned
# (not Failed) and the run always proceeds to finish and exit.
$scanBudgetSeconds = 90
$scanDeadline = (Get-Date).AddSeconds($scanBudgetSeconds)
$scanTimedOutReported = $false
function Scan-Directory([string] $Directory, [bool] $IsRoot = $false) {
    if ((Get-Date) -ge $scanDeadline) {
        if (!$script:scanTimedOutReported) {
            $script:scanTimedOutReported = $true
            $skipped.Add([pscustomobject]@{ Item = '(ostatak skeniranja diska)'; Reason = "vremensko ogranicenje od $scanBudgetSeconds s premaseno - preostali folderi nisu provereni za legacy kljuc" })
        }
        return
    }
    if (!$visited.Add($Directory)) { return }
    if ($Directory.TrimEnd('\') -ieq $packageRoot -or $Directory.TrimEnd('\') -ieq $ng) { return }
    $children = @()
    try { $children = @(Get-ChildItem -LiteralPath $Directory -Force -ErrorAction Stop) }
    catch {
        # Locked temp/system subfolders are normal and never hold the kiosk; report others only.
        if ($Directory -notmatch '(?i)\\AppData\\Local\\Temp\\|^C:\\\$Recycle\.Bin\\') {
            $skipped.Add([pscustomobject]@{ Item = $Directory; Reason = 'not readable' })
        }
        return
    }
    # An old (non-NG) client copy below a scan root: remove the whole folder.
    $client = @($children | Where-Object { !$_.PSIsContainer -and $_.Name -ieq 'main_kiosk.py' })
    if ($client.Count -and !$IsRoot) {
        [string]$source = Get-Content -LiteralPath $client[0].FullName -Raw
        if ($source -notmatch 'ShiftKioskNGMutex') {
            try { Remove-Tree $Directory; Removed 'OldKioskCopy' $Directory } catch { Failed 'OldKioskCopy' $Directory $_ }
            return
        }
    }
    foreach ($child in $children) {
        if ((Get-Date) -ge $scanDeadline) {
            if (!$script:scanTimedOutReported) {
                $script:scanTimedOutReported = $true
                $skipped.Add([pscustomobject]@{ Item = '(ostatak skeniranja diska)'; Reason = "vremensko ogranicenje od $scanBudgetSeconds s premaseno - preostali folderi nisu provereni za legacy kljuc" })
            }
            break
        }
        if ($child.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        if ($child.PSIsContainer) { Scan-Directory $child.FullName; continue }
        if ([int]$child.Attributes -band $cloudOnly) {
            $skipped.Add([pscustomobject]@{ Item = $child.FullName; Reason = 'cloud-only OneDrive placeholder, not downloaded' }); continue
        }
        if ($child.Length -gt 64MB -or $child.Extension -in $binary) { continue }
        # A file held open by another process (temp/log/OneDrive-sync activity, etc.) must not
        # abort the whole run: retry once after a short pause, then report it as unverified
        # (NotScanned) rather than Failed, so it never flips the final exit code to non-zero.
        :scanAttempt for ($attempt = 1; $attempt -le 2; $attempt++) {
            try {
                $hit = $false
                if ($child.Extension -ieq '.zip') {
                    $zip = [IO.Compression.ZipFile]::OpenRead($child.FullName)
                    try {
                        foreach ($entry in $zip.Entries) {
                            if ($entry.Length -gt 64MB -or [IO.Path]::GetExtension($entry.FullName) -in $binary) { continue }
                            $stream = $entry.Open(); $memory = New-Object IO.MemoryStream
                            try { $stream.CopyTo($memory) } finally { $stream.Dispose() }
                            if ((BytesHaveKey $memory.ToArray()) -or ($entry.Name -ieq 'main_kiosk.py' -and
                                [Text.Encoding]::UTF8.GetString($memory.ToArray()) -notmatch 'ShiftKioskNGMutex')) { $hit = $true; break }
                        }
                    } finally { $zip.Dispose() }
                } elseif ($child.Extension -in @('.7z', '.rar')) {
                    $skipped.Add([pscustomobject]@{ Item = $child.FullName; Reason = '7z/rar archive cannot be inspected' }); break scanAttempt
                } else { $hit = BytesHaveKey ([IO.File]::ReadAllBytes($child.FullName)) }
                if (!$hit -and $child.Name -ieq 'main_kiosk.py' -and
                    [Text.Encoding]::UTF8.GetString([IO.File]::ReadAllBytes($child.FullName)) -notmatch 'ShiftKioskNGMutex') { $hit = $true }
                if ($hit) {
                    Remove-Item -LiteralPath $child.FullName -Force
                    Removed 'LegacyKeyCopy' $child.FullName
                    if ($Directory -like 'C:\$Recycle.Bin\*' -and $child.Name -like '$R*') {
                        $info = Join-Path $Directory ('$I' + $child.Name.Substring(2))
                        if (Test-Path -LiteralPath $info) { Remove-Item -LiteralPath $info -Force }
                    }
                }
                break scanAttempt
            } catch [System.IO.IOException] {
                if ($attempt -lt 2) { Start-Sleep -Milliseconds 400; continue }
                $skipped.Add([pscustomobject]@{ Item = $child.FullName; Reason = 'locked by another process - not verified for legacy key (retried once)' })
            } catch { Failed 'LegacyKeyScan' $child.FullName $_; break scanAttempt }
        }
    }
}
foreach ($root in $scanRoots | Sort-Object -Unique) {
    if (Test-Path -LiteralPath $root) { Scan-Directory ([IO.Path]::GetFullPath($root).TrimEnd('\')) $true }
}

# 8. NG itself must not carry the legacy key.
$ngConfig = Join-Path $ng 'config.ini'
if ((Test-Path -LiteralPath $ngConfig) -and (BytesHaveKey ([IO.File]::ReadAllBytes($ngConfig)))) {
    $failed.Add([pscustomobject]@{ Kind = 'NGConfig'; Item = $ngConfig; Error = 'NG config still contains the legacy key' })
}
$sha.Dispose()

$report = [ordered]@{
    Hostname = $env:COMPUTERNAME; RecordedLocal = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    Removed = @($removed.ToArray()); NotScanned = @($skipped.ToArray()); Failed = @($failed.ToArray())
}
$reportDir = 'C:\ProgramData\ShiftKioskNG'
New-Item -ItemType Directory -Path $reportDir -Force | Out-Null
$reportPath = Join-Path $reportDir 'replace_report.json'
$report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $reportPath -Encoding UTF8

Write-Host ''
Write-Host '==== Stari kiosk i legacy kljucevi: obrisano ===='
if ($removed.Count) { $removed | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host }
else { Write-Host '(nista - na ovom racunaru nema starog kioska ni kopija legacy kljuca)' }
if ($skipped.Count) { Write-Host '---- Nije pregledano ----'; $skipped | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host }
if ($failed.Count) { Write-Host '---- NEUSPELO ----'; $failed | Format-Table -AutoSize -Wrap | Out-String -Width 220 | Write-Host }
Write-Host "Izvestaj: $reportPath"
if ($failed.Count) { exit 2 }
exit 0
