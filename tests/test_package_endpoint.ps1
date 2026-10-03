$ErrorActionPreference = 'Stop'
$builder = Join-Path (Split-Path $PSScriptRoot -Parent) 'tools\build_kiosk_package.ps1'
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($builder, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Builder parser failed.' }
$function = $ast.Find({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] -and
                       $args[0].Name -eq 'Assert-ClientEndpoint' }, $true)
. ([scriptblock]::Create($function.Extent.Text))
$remote = 'DESKTOP-1302198'
if ($remote -ieq $env:COMPUTERNAME) { $remote = 'OTHER-TEST-LAPTOP' }
foreach ($url in @('http://127.0.0.1:8011', 'http://localhost:8011', 'http://[::1]:8011')) {
    $rejected = $false
    try { Assert-ClientEndpoint ([Uri]$url) $remote }
    catch {
        if ($_.Exception.Message -notlike 'A remote laptop cannot*') { throw }
        $rejected = $true
    }
    if (-not $rejected) { throw "Remote loopback was accepted: $url" }
}
Assert-ClientEndpoint ([Uri]'http://127.0.0.1:8011') $env:COMPUTERNAME
Assert-ClientEndpoint ([Uri]'http://test-server.invalid:8011') $remote
$installer = Join-Path (Split-Path $PSScriptRoot -Parent) 'kiosk-ng\install_kiosk_ng.ps1'
$ast = [Management.Automation.Language.Parser]::ParseFile($installer, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Installer parser failed.' }
$guard = $ast.Find({ $args[0] -is [Management.Automation.Language.FunctionDefinitionAst] -and
                    $args[0].Name -eq 'Assert-TransportTokenPath' }, $true)
if (-not $guard) { throw 'Installed-token input guard missing.' }
. ([scriptblock]::Create($guard.Extent.Text))
$dir = 'C:\ShiftKioskNG'
$TokenPath = 'c:\shiftkioskng\.\device.token.json'
$rejected = $false
try { Assert-TransportTokenPath $TokenPath (Join-Path $dir 'device.token.json') }
catch {
    if ($_.Exception.Message -notlike 'Use a transport token copy*') { throw }
    $rejected = $true
}
if (-not $rejected) { throw 'Installed token accepted as deletable transport input.' }
$TokenPath = 'C:\TestPackage\DESKTOP-1302198.token.json'
Assert-TransportTokenPath $TokenPath (Join-Path $dir 'device.token.json')
Write-Host 'PASS: remote loopback rejected; same-host loopback and remote address accepted. No enrollment/network/SQL.'
Write-Host 'PASS: installed token rejected before copy/deletion; separate transport path accepted. No files/ACL changed.'
