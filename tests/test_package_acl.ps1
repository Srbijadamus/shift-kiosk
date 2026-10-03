$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$batch = Get-Content -LiteralPath (Join-Path $root 'kiosk-ng\deploy\install_kiosk.bat')
$line = $batch | Where-Object { $_ -like 'powershell *-Command*' }
if (@($line).Count -ne 1) { throw 'Expected one package ACL bootstrap.' }
$start = $line.IndexOf('-Command "') + 10
$script = $line.Substring($start, $line.Length - $start - 1)
$tokens = $null
$errors = $null
[Management.Automation.Language.Parser]::ParseInput($script, [ref]$tokens, [ref]$errors) | Out-Null
if ($errors.Count) { throw 'Bootstrap syntax invalid.' }
$temporary = Join-Path $PSScriptRoot ('acl-test-' + [Guid]::NewGuid().ToString('N'))
$previous = $env:KIOSK_PACKAGE_ROOT
try {
    New-Item -ItemType Directory -Path $temporary | Out-Null
    $child = Join-Path $temporary 'kiosk-ng'
    New-Item -ItemType Directory -Path $child | Out-Null
    $file = Join-Path $child 'dummy.txt'
    Set-Content -LiteralPath $file -Value 'offline-acl-fixture'
    $empty = New-Object Security.AccessControl.FileSecurity
    $empty.SetAccessRuleProtection($true, $false)
    Set-Acl -LiteralPath $file -AclObject $empty
    $emptyDirectory = New-Object Security.AccessControl.DirectorySecurity
    $emptyDirectory.SetAccessRuleProtection($true, $false)
    Set-Acl -LiteralPath $child -AclObject $emptyDirectory
    $env:KIOSK_PACKAGE_ROOT = $temporary
    & ([scriptblock]::Create($script))
    if ((Get-Content -LiteralPath $file).Trim() -ne 'offline-acl-fixture') {
        throw 'Fixture unreadable after repair.'
    }
    foreach ($path in @($temporary, $child, $file)) {
        $acl = Get-Acl -LiteralPath $path
        $sids = @($acl.Access | ForEach-Object {
            $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
        })
        if (-not $acl.AreAccessRulesProtected -or
            @($sids | Where-Object { $_ -notin @('S-1-5-18', 'S-1-5-32-544') }).Count -or
            $sids -notcontains 'S-1-5-18' -or $sids -notcontains 'S-1-5-32-544') {
            throw 'Incorrect repaired package DACL.'
        }
    }
    Write-Host 'PASS: empty child/file ACL repaired; only SYSTEM/Admin, dummy content intact; no live data.'
} finally {
    $env:KIOSK_PACKAGE_ROOT = $previous
    if (Test-Path -LiteralPath $temporary) {
        Remove-Item -LiteralPath $temporary -Recurse -Force
    }
}
