# ============================================
# FIX: Bash fork failure (0xC0000142) na Cloud PC
# Uzrok: Mandatory ASLR (ForceRelocateImages ON) razbija
#        Cygwin/MSYS fork mehanizam u Git Bash
# Fix:   ASLR izuzetak za sve Git/MSYS executables + node
# Kada koristiti: ako Claude Code bash tool padne sa
#        "dofork: child died unexpectedly, exit code 0xC0000142"
#        (npr. nakon Intune policy sync ili Windows updatea)
# Pokrenuti KAO ADMINISTRATOR
# Kreirana: 15.07.2026 | Masina: CPCS69307-SSJE1
# ============================================

#Requires -RunAsAdministrator

Write-Host "=== Provjera sistemskog ASLR stanja ===" -ForegroundColor Cyan
$aslr = Get-ProcessMitigation -System | Select-Object -ExpandProperty ASLR
Write-Host "ForceRelocateImages (system): $($aslr.ForceRelocateImages)"

Write-Host ""
Write-Host "=== Dodajem ASLR izuzetke za Git/MSYS executables ===" -ForegroundColor Cyan
$folders = @(
    "C:\Program Files\Git\usr\bin",
    "C:\Program Files\Git\bin",
    "C:\Program Files\Git\mingw64\bin",
    "C:\Program Files\Git\cmd"
)

$count = 0
foreach ($folder in $folders) {
    if (Test-Path $folder) {
        Get-ChildItem $folder -Filter "*.exe" | ForEach-Object {
            Set-ProcessMitigation -Name $_.Name -Disable ForceRelocateImages -ErrorAction SilentlyContinue
            $count++
        }
    } else {
        Write-Host "  Preskacem (ne postoji): $folder" -ForegroundColor Yellow
    }
}
Set-ProcessMitigation -Name node.exe -Disable ForceRelocateImages -ErrorAction SilentlyContinue
$count++
Write-Host "Dodano/osvjezeno izuzetaka: $count" -ForegroundColor Green

Write-Host ""
Write-Host "=== FORK TESTOVI ===" -ForegroundColor Cyan
$bash = "C:\Program Files\Git\bin\bash.exe"
if (-not (Test-Path $bash)) {
    Write-Host "GRESKA: $bash ne postoji!" -ForegroundColor Red
    exit 1
}

$t1 = & $bash -c 'ls / > /dev/null 2>&1 && echo OK' 2>&1 | Out-String
$t2 = & $bash -c 'echo x | grep x > /dev/null 2>&1 && echo OK' 2>&1 | Out-String
$t3 = & $bash -c 'uname -s > /dev/null 2>&1 && echo OK' 2>&1 | Out-String

$pass = ($t1 -match "OK") -and ($t2 -match "OK") -and ($t3 -match "OK") -and
        (($t1+$t2+$t3) -notmatch "died unexpectedly")

Write-Host "Test 1 (ls):    $(if ($t1 -match 'OK') {'PASS'} else {'FAIL'})" -ForegroundColor $(if ($t1 -match 'OK') {'Green'} else {'Red'})
Write-Host "Test 2 (pipe):  $(if ($t2 -match 'OK') {'PASS'} else {'FAIL'})" -ForegroundColor $(if ($t2 -match 'OK') {'Green'} else {'Red'})
Write-Host "Test 3 (uname): $(if ($t3 -match 'OK') {'PASS'} else {'FAIL'})" -ForegroundColor $(if ($t3 -match 'OK') {'Green'} else {'Red'})

Write-Host ""
if ($pass) {
    Write-Host "=== BASH FORK RADI ===" -ForegroundColor Green
    Write-Host "Zatvori sve terminale, otvori novi PowerShell," -ForegroundColor White
    Write-Host "cd C:\ShiftKiosk, pokreni claude" -ForegroundColor White
} else {
    Write-Host "=== FORK I DALJE PADA ===" -ForegroundColor Red
    Write-Host "Provjeri da li je Git instaliran na novoj lokaciji," -ForegroundColor Yellow
    Write-Host "ili je policy dodao novu mitigaciju — pokreni:" -ForegroundColor Yellow
    Write-Host "Get-ProcessMitigation -System" -ForegroundColor Gray
}
