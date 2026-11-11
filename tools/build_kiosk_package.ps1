<#
.SYNOPSIS
    Assemble/enroll one host exclusively in C:\ShiftKiosk\PAKETI\<Hostname>.
.DESCRIPTION
    Never run for syntax verification. Configuration is explicit through environment:
    SHIFTKIOSK_CONFIG, SHIFTKIOSK_PACKAGE_URL, SHIFTKIOSK_PACKAGE_VERIFY_TLS (true/false),
    SHIFTKIOSK_PACKAGE_PYTHON (optional). Live enrollment also requires
    SHIFTKIOSK_PACKAGE_PRODUCTION=1, or use -Production for the standard live
    config/tunnel/TLS workflow. Packages never contain the legacy shared key.
    One command on the target (admin PowerShell 5.1): & "C:\<Hostname>\install_kiosk.bat"
    installs NG and removes the old kiosk plus local legacy-key copies.
    Existing output is refused; use -NoEnroll to refresh code/scripts of an existing package
    (keeps its token file, or builds an update-only package for a host with NG installed).
    No secrets printed.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^(?![0-9]+$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,13}[A-Za-z0-9])?$')]
    [string] $Hostname,
    [string] $OutDir,
    [string] $TokenPath,
    [switch] $Production,
    [switch] $NoEnroll
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Hostname = $Hostname.ToUpperInvariant()
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run the builder from elevated cloud pwsh 7.'
}
$repo = Split-Path $PSScriptRoot -Parent
$client = Join-Path $repo 'kiosk-ng'
$config = $env:SHIFTKIOSK_CONFIG
$url = $env:SHIFTKIOSK_PACKAGE_URL
$tls = $env:SHIFTKIOSK_PACKAGE_VERIFY_TLS
$python = $env:SHIFTKIOSK_PACKAGE_PYTHON
if (-not $python) { $python = 'C:\Users\S69307\AppData\Local\Programs\Python\Python312-32\python.exe' }
if ($Production) {
    $config = 'C:\ShiftKiosk\server\server_config.ini'
    $url = 'https://ssr7tm2l-8000.euw.devtunnels.ms'
    $tls = 'true'
}
$expectedOutput = Join-Path 'C:\ShiftKiosk\PAKETI' $Hostname
if ($OutDir -and [IO.Path]::GetFullPath($OutDir).TrimEnd('\') -ine $expectedOutput) {
    throw 'Output is exclusively C:\ShiftKiosk\PAKETI\<Hostname>.'
}
$OutDir = $expectedOutput
if ($TokenPath) {
    throw 'The builder enrolls directly into its output; external token copies are not supported.'
}

function Assert-SafeOutputPath([string] $Path) {
    if ($Path -match '(?i)(^|\\)OneDrive[^\\]*(\\|$)') {
        throw 'OutDir must not be under OneDrive.'
    }
    foreach ($root in @($env:OneDrive, $env:OneDriveCommercial, $env:OneDriveConsumer)) {
        if ($root) {
            $fullRoot = [IO.Path]::GetFullPath($root).TrimEnd('\')
            if ($Path.Equals($fullRoot, [StringComparison]::OrdinalIgnoreCase) -or
                $Path.StartsWith($fullRoot + '\', [StringComparison]::OrdinalIgnoreCase)) {
                throw 'OutDir must not be under a OneDrive sync root.'
            }
        }
    }
    $ancestor = $Path
    while ($ancestor) {
        if (Test-Path -LiteralPath $ancestor) {
            $item = Get-Item -LiteralPath $ancestor -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'OutDir must not traverse a junction or symbolic link.'
            }
        }
        $ancestor = Split-Path $ancestor -Parent
    }
}

function Read-IniValue([string] $Text, [string] $Section, [string] $Key) {
    $sectionPattern = '(?ms)^\s*\[' + [regex]::Escape($Section) + '\]\s*\r?\n(.*?)(?=^\s*\[|\z)'
    $block = [regex]::Match($Text, $sectionPattern)
    if (-not $block.Success) { throw "Missing configuration section [$Section]." }
    $keyPattern = '(?m)^\s*' + [regex]::Escape($Key) + '\s*=\s*([^\r\n]*)'
    $value = [regex]::Match($block.Groups[1].Value, $keyPattern)
    if (-not $value.Success -or -not $value.Groups[1].Value.Trim()) {
        throw "Missing configuration setting [$Section] $Key."
    }
    return $value.Groups[1].Value.Trim()
}

function Assert-ClientEndpoint([Uri] $Endpoint, [string] $ClientHostname) {
    if ($Endpoint.IsLoopback -and $ClientHostname -ine $env:COMPUTERNAME) {
        throw 'A remote laptop cannot use the cloud PC loopback URL. Supply its reachable test/server address.'
    }
}

# Protected ACL: SYSTEM + Administrators full, optional reader (the building operator, for transfer).
function Set-PackageAcl([string] $Path, [string] $ReaderSid = '') {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Package ACL repair refuses links.' }
    $acl = if ($item.PSIsContainer) { New-Object Security.AccessControl.DirectorySecurity } else { New-Object Security.AccessControl.FileSecurity }
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner((New-Object Security.Principal.SecurityIdentifier('S-1-5-32-544')))
    $inherit = if ($item.PSIsContainer) { [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit' } else { [Security.AccessControl.InheritanceFlags]::None }
    foreach ($entry in @(
        @{Sid='S-1-5-18';Rights='FullControl'},
        @{Sid='S-1-5-32-544';Rights='FullControl'},
        @{Sid=$ReaderSid;Rights='ReadAndExecute'}
    )) {
        if (!$entry.Sid) { continue }
        $sid = New-Object Security.Principal.SecurityIdentifier($entry.Sid)
        $rule = New-Object Security.AccessControl.FileSystemAccessRule($sid,
            [Security.AccessControl.FileSystemRights]$entry.Rights,$inherit,
            [Security.AccessControl.PropagationFlags]::None,[Security.AccessControl.AccessControlType]::Allow)
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
}

if (-not $config -or -not (Test-Path -LiteralPath $config -PathType Leaf)) {
    throw 'Set SHIFTKIOSK_CONFIG to an explicit server config file.'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Python executable not found.' }
if ($tls -notin @('true', 'false')) { throw 'Set SHIFTKIOSK_PACKAGE_VERIFY_TLS to true or false.' }
$uri = $null
if (-not [Uri]::TryCreate($url, [UriKind]::Absolute, [ref] $uri) -or
    $uri.Scheme -notin @('http', 'https') -or $uri.UserInfo -or $uri.Query -or $uri.Fragment) {
    throw 'Set SHIFTKIOSK_PACKAGE_URL to an absolute HTTP(S) base URL without credentials/query/fragment.'
}
if ($uri.Scheme -eq 'https' -and $tls -ne 'true') {
    throw 'HTTPS packages must use verify_tls=true.'
}
Assert-ClientEndpoint $uri $Hostname
$out = [IO.Path]::GetFullPath($OutDir).TrimEnd('\')
Assert-SafeOutputPath $out
if ($out.StartsWith($repo.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Packages contain secrets and must be outside the repository.'
}
$tokenFile = Join-Path $out "$Hostname.token.json"
if ((Test-Path -LiteralPath $out) -and -not $NoEnroll) {
    throw 'Package already exists (this host is enrolled). Use -NoEnroll to refresh it without a new enrollment.'
}
if (Test-Path -LiteralPath $out) {
    foreach ($item in @(Get-Item -LiteralPath $out -Force) + @(Get-ChildItem -LiteralPath $out -Recurse -Force)) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Existing host package contains a junction/link; refusing changes.'
        }
    }
}
$sourceConfig = Get-Content -LiteralPath $config -Raw
$database = Read-IniValue $sourceConfig 'Database' 'database'
$production = $database -eq 'ShiftKioskDB'
if ($production -and -not $Production -and $env:SHIFTKIOSK_PACKAGE_PRODUCTION -ne '1') {
    throw 'Live enrollment requires explicit SHIFTKIOSK_PACKAGE_PRODUCTION=1.'
}
if (-not $production -and $database -ne 'ShiftKioskTest') {
    throw 'Only ShiftKioskTest or explicitly approved ShiftKioskDB enrollment is supported.'
}
$files = @('broker.py', 'main_kiosk.py', 'ngtransport.py', 'kiosk_runtime.py', 'kiosk_selfcheck.py', 'theme.py', 'config.ini',
           'install_kiosk_ng.bat', 'install_kiosk_ng.ps1', 'uninstall_kiosk_ng.bat', 'remove_old_kiosk.ps1')
$installer = Join-Path $client 'deploy\install_kiosk.bat'
$steps = Join-Path $PSScriptRoot 'PILOT_STEPS.txt'
$pythonInstaller = 'C:\ShiftKiosk\deploy\Files\python-3.12.10-amd64.exe'
foreach ($file in $files) {
    if (-not (Test-Path -LiteralPath (Join-Path $client $file) -PathType Leaf)) {
        throw "Missing client source: $file."
    }
}
foreach ($file in @($installer, $steps, $pythonInstaller, (Join-Path $PSScriptRoot 'admin_cli.py'))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing package prerequisite: $file." }
}

$adminCli = @((Join-Path $PSScriptRoot 'admin_cli.py'), '--config', $config)
if ($production) { $adminCli += '--i-mean-production' }
if (-not $NoEnroll) {
    # Refuse before creating anything when the host already has an active device.
    $null = & $python @adminCli device check --hostname $Hostname 2>&1
    if ($LASTEXITCODE -eq 3) { throw "Hostname $Hostname already has an active device. Nothing changed." }
    if ($LASTEXITCODE -ne 0) { throw 'Device check failed (database unreachable?). Nothing changed.' }
}

# Legacy-key fingerprint (SHA-256 only) lets the target find and delete every local copy.
$legacyValue = Read-IniValue $sourceConfig 'Server' 'api_key'
$hasher = [Security.Cryptography.SHA256]::Create()
try { $legacyFingerprint = [BitConverter]::ToString($hasher.ComputeHash([Text.Encoding]::UTF8.GetBytes($legacyValue))).Replace('-', '') }
finally { $hasher.Dispose() }

if (Test-Path -LiteralPath $out) {
    # Refresh: drop everything except this host's unused enrollment token.
    foreach ($item in @(Get-ChildItem -LiteralPath $out -Force)) {
        if ($item.FullName -ine $tokenFile) { Remove-Item -LiteralPath $item.FullName -Recurse -Force }
    }
    $createdOut = $false
} else {
    New-Item -ItemType Directory -Path $out -Force | Out-Null
    $createdOut = $true
}
Set-PackageAcl $out
New-Item -ItemType Directory -Path (Join-Path $out 'kiosk-ng'), (Join-Path $out 'Files') | Out-Null
foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $client $file) -Destination (Join-Path $out 'kiosk-ng')
}
Copy-Item -LiteralPath $installer -Destination (Join-Path $out 'install_kiosk.bat')
Copy-Item -LiteralPath $steps -Destination (Join-Path $out 'PILOT_STEPS.txt')
Copy-Item -LiteralPath $pythonInstaller -Destination (Join-Path $out 'Files')

# Device-only client config: no legacy key, no legacy fallback.
$packageConfig = Join-Path $out 'kiosk-ng\config.ini'
$text = Get-Content -LiteralPath $packageConfig -Raw
foreach ($setting in @(
    @{ Key = 'url'; Value = $url.TrimEnd('/') },
    @{ Key = 'verify_tls'; Value = $tls.ToLowerInvariant() }
)) {
    $pattern = '(?m)^' + [regex]::Escape($setting.Key) + '\s*=[^\r\n]*'
    if ([regex]::Matches($text, $pattern).Count -ne 1) {
        throw "Expected exactly one client setting: $($setting.Key)."
    }
    $replacement = $setting.Key + ' = ' + $setting.Value
    $text = [regex]::Replace($text, $pattern, [Text.RegularExpressions.MatchEvaluator] {
        param($match)
        return $replacement
    })
}
$text = [regex]::Replace($text, '(?m)^;[^\r\n]*(?:\r?\n;[^\r\n]*)*\r?\n(?=api_key\s*=)', '')
$text = [regex]::Replace($text, '(?m)^api_key\s*=[^\r\n]*\r?\n?', '')
$text = [regex]::Replace($text, '(?m)^legacy_fallback\s*=[^\r\n]*\r?\n?', '')
$text = [regex]::Replace($text, '(?m)^\[Server\][ \t]*\r?$', "[Server]`r`n; Device token only (no legacy shared key).`r`nlegacy_fallback = false")
if ($text -notmatch '(?m)^legacy_fallback = false' -or $text -match '(?m)^api_key') { throw 'Device-only config generation failed.' }
[IO.File]::WriteAllText($packageConfig, $text, (New-Object Text.UTF8Encoding($false)))
[ordered]@{ Hostname = $Hostname; LegacyKeyFingerprints = @($legacyFingerprint) } |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $out 'cleanup.json') -Encoding ASCII

if ($NoEnroll) {
    $enrolled = 'no (refresh)'
} else {
    & $python @adminCli device enroll --hostname $Hostname --out $tokenFile
    $enrollExit = $LASTEXITCODE
    if ($enrollExit -ne 0 -or -not (Test-Path -LiteralPath $tokenFile -PathType Leaf)) {
        if ($createdOut -and -not (Test-Path -LiteralPath $tokenFile)) { Remove-Item -LiteralPath $out -Recurse -Force }
        if ($enrollExit -eq 3) { throw "Hostname $Hostname already has an active device. Nothing changed." }
        throw 'Enrollment failed; incomplete package removed. Check the device list before retrying.'
    }
    $enrolled = 'yes'
}

# No package file may contain the legacy key.
foreach ($file in Get-ChildItem -LiteralPath $out -Recurse -File -Force) {
    if ($file.Length -gt 64MB -or $file.Extension -eq '.exe') { continue }
    $bytes = [IO.File]::ReadAllBytes($file.FullName)
    if ([Text.Encoding]::UTF8.GetString($bytes).Contains($legacyValue) -or [Text.Encoding]::Unicode.GetString($bytes).Contains($legacyValue)) {
        throw "Legacy key found in package file $($file.Name). Do not distribute."
    }
}
$legacyValue = $null

$operatorSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
Set-PackageAcl $out $operatorSid
foreach ($item in Get-ChildItem -LiteralPath $out -Recurse -Force) { Set-PackageAcl $item.FullName $operatorSid }

# --- Keep the latest package in PAKETI\_POSLEDNJI\<Hostname> (same folder name, so the
#     install command stays identical). _POSLEDNJI is not a package: it is never written
#     to SPISAK and the "package already exists" check never sees it (a hostname cannot
#     contain an underscore). It keeps PAKETI's own (open) ACL; the copied package keeps
#     its restricted ACL so the device token stays SYSTEM/Administrators-only. ---
$lastDir = Join-Path 'C:\ShiftKiosk\PAKETI' '_POSLEDNJI'
$lastHost = Join-Path $lastDir $Hostname
if (Test-Path -LiteralPath $lastDir) {
    if ((Get-Item -LiteralPath $lastDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw '_POSLEDNJI is a junction/link; refusing changes.'
    }
    foreach ($item in @(Get-ChildItem -LiteralPath $lastDir -Force)) {
        Remove-Item -LiteralPath $item.FullName -Recurse -Force
    }
} else {
    New-Item -ItemType Directory -Path $lastDir -Force | Out-Null
}
Copy-Item -LiteralPath $out -Destination $lastHost -Recurse -Force
foreach ($item in @(Get-Item -LiteralPath $lastHost -Force) + @(Get-ChildItem -LiteralPath $lastHost -Recurse -Force)) {
    Set-PackageAcl $item.FullName $operatorSid
}

$hasToken = Test-Path -LiteralPath $tokenFile -PathType Leaf
Write-Host "Package: $out (database: $database, new enrollment: $enrolled)"
Write-Host "  Latest copy kept at: C:\ShiftKiosk\PAKETI\_POSLEDNJI\$Hostname"
if ($hasToken) {
    Write-Host '  Contains this host''s device token: first install or replacement of the old kiosk.'
} else {
    Write-Host '  No token: update-only package; works only where NG is already installed.'
}
Write-Host "  Copy the folder to C:\$Hostname on $Hostname (not OneDrive) and run in administrator PowerShell 5.1:"
Write-Host "      & `"C:\$Hostname\install_kiosk.bat`""
if ($hasToken) { Write-Host '  The token is deleted from the package after a successful install.' }
Write-Host '  After exit code 0 delete the package folder on the target.'