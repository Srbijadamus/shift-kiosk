<#
.SYNOPSIS
    Assemble/enroll one host exclusively in C:\ShiftKiosk\PAKETI\<Hostname>.
.DESCRIPTION
    Never run for syntax verification. Configuration is explicit through environment:
    SHIFTKIOSK_CONFIG, SHIFTKIOSK_PACKAGE_URL, SHIFTKIOSK_PACKAGE_VERIFY_TLS (true/false),
    SHIFTKIOSK_PACKAGE_PYTHON (optional). Live enrollment also requires
    SHIFTKIOSK_PACKAGE_PRODUCTION=1, or use -Production for the standard live
    config/tunnel/TLS workflow. Existing host output is replaced. No secrets printed.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9-]{0,62}$')]
    [string] $Hostname,
    [string] $OutDir,
    [string] $TokenPath,
    [switch] $Production
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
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
    throw 'This single-package builder enrolls directly into its output; external token copies are not supported.'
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
if (Test-Path -LiteralPath $out) {
    foreach ($item in Get-ChildItem -LiteralPath $out -Recurse -Force) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Existing host package contains a junction/link; refusing removal.'
        }
    }
}
if ($out.StartsWith($repo.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Packages contain secrets and must be outside the repository.'
}
$sourceConfig = Get-Content -LiteralPath $config -Raw
$database = Read-IniValue $sourceConfig 'Database' 'database'
$apiKey = Read-IniValue $sourceConfig 'Server' 'api_key'
$production = $database -eq 'ShiftKioskDB'
if ($production -and -not $Production -and $env:SHIFTKIOSK_PACKAGE_PRODUCTION -ne '1') {
    throw 'Live enrollment requires explicit SHIFTKIOSK_PACKAGE_PRODUCTION=1.'
}
if (-not $production -and $database -ne 'ShiftKioskTest') {
    throw 'Only ShiftKioskTest or explicitly approved ShiftKioskDB enrollment is supported.'
}
$files = @('broker.py', 'main_kiosk.py', 'ngtransport.py', 'kiosk_runtime.py', 'kiosk_selfcheck.py', 'theme.py', 'config.ini',
           'install_kiosk_ng.bat', 'install_kiosk_ng.ps1', 'uninstall_kiosk_ng.bat', 'collect_laptop_facts.ps1')
$installer = Join-Path $client 'deploy\install_kiosk.bat'
$pythonInstaller = 'C:\ShiftKiosk\deploy\Files\python-3.12.10-amd64.exe'
foreach ($file in $files) {
    if (-not (Test-Path -LiteralPath (Join-Path $client $file) -PathType Leaf)) {
        throw "Missing client source: $file."
    }
}
foreach ($file in @($installer, $pythonInstaller, (Join-Path $PSScriptRoot 'admin_cli.py'))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing package prerequisite: $file." }
}

if (Test-Path -LiteralPath $out) { Remove-Item -LiteralPath $out -Recurse -Force }
New-Item -ItemType Directory -Path $out -Force | Out-Null
& icacls $out /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)(F)' '*S-1-5-18:(OI)(CI)(F)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Cannot restrict package ACL; enrollment was not attempted.' }
New-Item -ItemType Directory -Path (Join-Path $out 'kiosk-ng'), (Join-Path $out 'Files') | Out-Null
foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $client $file) -Destination (Join-Path $out 'kiosk-ng')
}
Copy-Item -LiteralPath $installer -Destination (Join-Path $out 'install_kiosk.bat')
Copy-Item -LiteralPath $pythonInstaller -Destination (Join-Path $out 'Files')

$packageConfig = Join-Path $out 'kiosk-ng\config.ini'
$text = Get-Content -LiteralPath $packageConfig -Raw
foreach ($setting in @(
    @{ Key = 'url'; Value = $url.TrimEnd('/') },
    @{ Key = 'verify_tls'; Value = $tls.ToLowerInvariant() },
    @{ Key = 'api_key'; Value = $apiKey }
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
[IO.File]::WriteAllText($packageConfig, $text, [Text.UTF8Encoding]::new($false))
$tokenFile = Join-Path $out "$Hostname.token.json"
$arguments = @((Join-Path $PSScriptRoot 'admin_cli.py'), '--config', $config)
if ($production) { $arguments += '--i-mean-production' }
$arguments += @('device', 'enroll', '--hostname', $Hostname, '--out', $tokenFile)
& $python @arguments
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $tokenFile -PathType Leaf)) {
    throw 'Enrollment failed. Package is incomplete; inspect device records before retrying. Do not distribute.'
}
& icacls $tokenFile /inheritance:r /grant:r '*S-1-5-32-544:(F)' '*S-1-5-18:(F)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Token ACL failed. Do not distribute; secure the package and revoke the enrolled device.' }
$operatorSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls $out /grant:r ("*" + $operatorSid + ':(OI)(CI)(RX)') | Out-Null
if ($LASTEXITCODE) { throw 'Cannot allow the building operator to transfer this package.' }
& icacls $tokenFile /grant:r ("*" + $operatorSid + ':(R)') | Out-Null
if ($LASTEXITCODE) { throw 'Cannot allow the building operator to transfer the host token.' }

Write-Host "Package: $out (database: $database)"
Get-ChildItem -LiteralPath $out -Recurse -File |
    ForEach-Object { Write-Host $_.FullName.Substring($out.Length + 1) }
Write-Host 'Checks before rollout:'
Write-Host '  Confirm hostname, server URL and TLS setting without displaying api_key or token.'
Write-Host '  Transfer securely to Downloads, never OneDrive; run install_kiosk.bat from elevated cmd.'
Write-Host '  Clean-machine acceptance is still required: UI Limited, code RX, per-user logs and NG shortcut.'
Write-Host '  Verify ON_SHIFT/PAUSE/ON_SHIFT/OFF and device_token HTTP 200 in server logs.'
Write-Host '  Laptop installer deletes its package token; cloud host folder remains the only cloud token location.'
Write-Host '  Remove the old client only after acceptance; revoke obsolete devices, not the new one.'
