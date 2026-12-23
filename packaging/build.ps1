<#
 ExcelWorks release build (Windows PowerShell 5.1+ / PowerShell 7).

 Usage (from the project folder, with the venv active):
   .\packaging\build.ps1                 # tests + icon + version info + PyInstaller + smoke test + portable zip + installer (if Inno Setup is installed)
   .\packaging\build.ps1 -SkipTests      # faster rebuild
   .\packaging\build.ps1 -NoInstaller    # stop after the portable zip

 Every step must succeed or the script stops with a clear message; nothing is published anywhere.
#>
param(
    [switch]$SkipTests,
    [switch]$NoInstaller
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Step($text) { Write-Host "`n=== $text ===" -ForegroundColor Cyan }
function Run($exe, [string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "'$exe $($arguments -join ' ')' failed with exit code $LASTEXITCODE" }
}

Step "Checking the environment"
$python = (Get-Command python -ErrorAction Stop).Source
Run $python @("--version")
Run $python @("-c", "import PySide6, polars, openpyxl, xlsxwriter, PyInstaller")
$version = (& $python main.py --version).Trim()
Write-Host "Building ExcelWorks $version"

Step "Release preflight (versions, icon, spec, docs)"
Run $python @("tools\release_check.py")

if (-not $SkipTests) {
    Step "Running the test suite"
    Run $python @("-m", "pytest", "-q", "tests")
}

Step "Generating icon, version info and user guide"
Run $python @("tools\make_icon.py")
Run $python @("tools\make_version_info.py")
Run $python @("tools\build_user_guide.py")

Step "Running PyInstaller"
if (Test-Path "build") { Remove-Item -Recurse -Force "build" }
if (Test-Path "dist\ExcelWorks") { Remove-Item -Recurse -Force "dist\ExcelWorks" }
Run $python @("-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", "dist", "--workpath", "build", "packaging\excelworks.spec")
$exe = Join-Path $root "dist\ExcelWorks\ExcelWorks.exe"
if (-not (Test-Path $exe)) { throw "PyInstaller finished but $exe was not created" }

Step "Smoke test of the built program"
$report = Join-Path $root "dist\smoke-report.json"
if (Test-Path $report) { Remove-Item $report }
$proc = Start-Process -FilePath $exe -ArgumentList @("--smoke-test", "`"$report`"") -Wait -PassThru
if (-not (Test-Path $report)) { throw "The built program did not write a smoke-test report (exit code $($proc.ExitCode))" }
$result = Get-Content $report -Raw | ConvertFrom-Json
foreach ($c in $result.checks) {
    $mark = if ($c.ok) { "ok  " } else { "FAIL" }
    Write-Host ("  [{0}] {1}: {2}" -f $mark, $c.name, $c.detail)
}
if ($proc.ExitCode -ne 0 -or -not $result.ok) { throw "Smoke test failed - see $report" }

Step "Portable zip"
$zip = Join-Path $root "dist\ExcelWorks-$version-portable.zip"
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path "dist\ExcelWorks" -DestinationPath $zip
Write-Host "Created $zip"

if (-not $NoInstaller) {
    Step "Installer (Inno Setup)"
    $iscc = Get-Command iscc -ErrorAction SilentlyContinue
    if (-not $iscc) {
        foreach ($p in @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe")) {
            if (Test-Path $p) { $iscc = Get-Item $p; break }
        }
    }
    if ($iscc) {
        $isccPath = if ($iscc.PSObject.Properties.Name -contains "Source") { $iscc.Source } else { $iscc.FullName }
        Run $isccPath @("/DAppVersion=$version", "packaging\installer.iss")
        Write-Host "Created dist\ExcelWorks-Setup-$version.exe"
    } else {
        Write-Warning "Inno Setup 6 (free, jrsoftware.org) was not found - skipping the installer. The portable zip is ready."
    }
}

Step "Done"
Get-ChildItem dist | Format-Table Name, Length -AutoSize
Write-Host "Next: walk through docs\RELEASE_CHECKLIST.md before handing the files to anyone."
