[CmdletBinding()]
param([string] $TokenPath)

$ErrorActionPreference = 'Stop'
$dir = 'C:\ShiftKioskNG'
$python = 'C:\Program Files\Python312\python.exe'
$pythonw = 'C:\Program Files\Python312\pythonw.exe'
$files = @('main_kiosk.py', 'broker.py', 'ngtransport.py', 'kiosk_runtime.py', 'kiosk_selfcheck.py',
           'theme.py', 'config.ini', 'uninstall_kiosk_ng.bat')
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run install_kiosk.bat from an administrator cmd window.'
}
$installedToken = Join-Path $dir 'device.token.json'
# Update mode: no token in the package, reuse this computer's installed device token.
$update = -not $TokenPath -or -not (Test-Path -LiteralPath $TokenPath -PathType Leaf)
if ($update) {
    if (-not (Test-Path -LiteralPath $installedToken -PathType Leaf)) {
        throw 'No device token in the package and NG is not installed on this computer.'
    }
    $TokenPath = $installedToken
}
foreach ($path in @($python, $pythonw, $TokenPath)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file missing: $path" }
}
function Assert-TransportTokenPath([string] $Source, [string] $Destination) {
    if ([IO.Path]::GetFullPath($Source).Equals($Destination, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Use a transport token copy, not the installed token; success deletes the input file.'
    }
}
if (-not $update) {
    Assert-TransportTokenPath (Resolve-Path -LiteralPath $TokenPath).ProviderPath $installedToken
}
$device = Get-Content -LiteralPath $TokenPath -Raw | ConvertFrom-Json
if (-not $device.device_id -or -not $device.device_token -or
    $device.hostname -ine $env:COMPUTERNAME) {
    throw 'Token must contain a device ID/token and match this computer hostname.'
}
foreach ($file in $files) {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $file) -PathType Leaf)) {
        throw "Package file missing: $file"
    }
}
& $python -E -s -c 'import tkinter, urllib.request, ctypes'
if ($LASTEXITCODE -ne 0) { throw 'Python/Tk prerequisite check failed.' }

# Replace the entire DACL, including explicit write grants left by older installs.
function Set-CodeAcl([string] $Path, [bool] $Directory) {
    & takeown /F $Path /A | Out-Null
    if ($LASTEXITCODE) { throw 'Cannot take ownership of installed code.' }
    if ($Directory) { $acl = New-Object Security.AccessControl.DirectorySecurity }
    if (-not $Directory) { $acl = New-Object Security.AccessControl.FileSecurity }
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
    $inherit = [Security.AccessControl.InheritanceFlags]::None
    if ($Directory) {
        $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
    }
    foreach ($entry in @(
        @{ Sid = 'S-1-5-18'; Rights = 'FullControl' },
        @{ Sid = 'S-1-5-32-544'; Rights = 'FullControl' },
        @{ Sid = 'S-1-5-32-545'; Rights = 'ReadAndExecute' }
    )) {
        $sid = New-Object Security.Principal.SecurityIdentifier($entry.Sid)
        $rule = New-Object Security.AccessControl.FileSystemAccessRule(
            $sid, [Security.AccessControl.FileSystemRights]$entry.Rights, $inherit,
            [Security.AccessControl.PropagationFlags]::None,
            [Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
}

if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
if ((Get-Item -LiteralPath $dir).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Installation directory must not be a junction/link.'
}
foreach ($name in @('ShiftKioskNG-UI', 'ShiftKioskNG-Broker')) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($task) { Stop-ScheduledTask -InputObject $task }
}
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -in @('python.exe', 'pythonw.exe') -and
    $_.CommandLine -match '(?i)(?:^|["\s])C:\\ShiftKioskNG\\(?:broker|main_kiosk)\.py(?:$|["\s])'
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Set-CodeAcl $dir $true
# Include all old files/directories in the repair; never grant Users write on code.
$pending = New-Object 'Collections.Generic.Queue[string]'
$pending.Enqueue($dir)
while ($pending.Count) {
    foreach ($item in Get-ChildItem -LiteralPath $pending.Dequeue() -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Installed code contains a junction/link.'
        }
        if ($item.Name -ne 'device.token.json') {
            Set-CodeAcl $item.FullName $item.PSIsContainer
        }
        if ($item.PSIsContainer) { $pending.Enqueue($item.FullName) }
    }
}
$token = Join-Path $dir 'device.token.json'
if (-not (Test-Path -LiteralPath $token)) {
    New-Item -ItemType File -Path $token | Out-Null
}
$tokenAcl = New-Object Security.AccessControl.FileSecurity
$tokenAcl.SetAccessRuleProtection($true, $false)
$tokenAcl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
foreach ($sidText in @('S-1-5-18', 'S-1-5-32-544')) {
    $sid = New-Object Security.Principal.SecurityIdentifier($sidText)
    $rule = New-Object Security.AccessControl.FileSystemAccessRule(
        $sid, [Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow)
    $tokenAcl.AddAccessRule($rule)
}
& takeown /F $token /A | Out-Null
if ($LASTEXITCODE) { throw 'Cannot take ownership of installed token.' }
Set-Acl -LiteralPath $token -AclObject $tokenAcl
# Secure the destination before writing the bearer credential, including on reruns.
if (-not $update) { Copy-Item -LiteralPath $TokenPath -Destination $token -Force }
foreach ($file in $files) {
    $destination = Join-Path $dir $file
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $destination -Force
    Set-CodeAcl $destination $false
}
if (-not (Test-Path -LiteralPath (Join-Path $dir 'broker_queue.json'))) {
    [IO.File]::WriteAllText((Join-Path $dir 'broker_queue.json'), '[]')
}

$settings = New-ScheduledTaskSettingsSet -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$brokerAction = New-ScheduledTaskAction -Execute $pythonw `
    -Argument ('-E -s "' + $dir + '\broker.py"') -WorkingDirectory $dir
$brokerPrincipal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' `
    -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName 'ShiftKioskNG-Broker' -Action $brokerAction `
    -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $settings `
    -Principal $brokerPrincipal -Force | Out-Null
$trigger = New-ScheduledTaskTrigger -AtLogOn
$trigger.Delay = 'PT1M'
$uiAction = New-ScheduledTaskAction -Execute $pythonw `
    -Argument ('-E -s "' + $dir + '\main_kiosk.py"') -WorkingDirectory $dir
$uiPrincipal = New-ScheduledTaskPrincipal -GroupId 'S-1-5-32-545' -RunLevel Limited
Register-ScheduledTask -TaskName 'ShiftKioskNG-UI' -Action $uiAction -Trigger $trigger `
    -Settings $settings -Principal $uiPrincipal -Force | Out-Null

$shortcutPath = Join-Path $env:PUBLIC 'Desktop\ShiftKioskNG.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '-E -s "' + $dir + '\main_kiosk.py"'
$shortcut.WorkingDirectory = $dir
$shortcut.Description = 'ShiftKiosk NG'
$shortcut.Save()
if (-not (Test-Path -LiteralPath $shortcutPath)) { throw 'Desktop shortcut creation failed.' }

Start-ScheduledTask -TaskName 'ShiftKioskNG-Broker'
$ready = $false
for ($attempt = 0; $attempt -lt 10; $attempt++) {
    Start-Sleep -Seconds 2
    & $python -E -s (Join-Path $dir 'kiosk_selfcheck.py') --broker
    if ($LASTEXITCODE -eq 0) { $ready = $true; break }
}
if (-not $ready) {
    throw 'Broker did not start with a device token. Inspect C:\ShiftKioskNG\broker.log; installation not accepted.'
}
# Old client removal (tasks, autostart, files, legacy-key copies) is done by remove_old_kiosk.ps1.
if (-not $update) { Remove-Item -LiteralPath $TokenPath -Force }
$mode = if ($update) { 'updated (existing device token kept)' } else { 'installed (package token copy deleted)' }
Write-Host "ShiftKiosk NG $mode`: C:\ShiftKioskNG, broker ready, shortcut Public Desktop\ShiftKioskNG.lnk."
