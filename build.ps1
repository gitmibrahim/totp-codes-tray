# build.ps1 - builds "TOTP Codes Tray" from TotpTray.cs
#
#   build.ps1                 build, install for yourself (autostart on) and start it
#   build.ps1 -Installer      build the shippable setup wizard:  dist\TOTPCodesTraySetup.exe
#   build.ps1 -Uninstall      remove the copy installed by this script
#
# Run it as:  powershell -ExecutionPolicy Bypass -File build.ps1 [-Installer]
#
# Uses the C# compiler that ships with Windows (.NET Framework 4), so nothing needs installing
# for the app itself. -Installer additionally uses Inno Setup (free); it is installed through
# winget automatically if it is missing.

param(
    [switch]$Installer,
    [switch]$Uninstall,
    [switch]$NoStart
)

$ErrorActionPreference = 'Stop'
$appName = 'TOTP Codes Tray'
$src     = Join-Path $PSScriptRoot 'TotpTray.cs'

if ($Installer) { $outDir = Join-Path $PSScriptRoot 'build' }
else            { $outDir = Join-Path $env:LOCALAPPDATA $appName }
$exe = Join-Path $outDir "$appName.exe"
$ico = Join-Path $outDir 'icon.ico'

function Stop-App {
    Get-Process -Name $appName -ErrorAction SilentlyContinue | ForEach-Object { $_.Kill(); [void]$_.WaitForExit(3000) }
}

if ($Uninstall) {
    Stop-App
    Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name $appName -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $outDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "Removed $appName. Your encrypted accounts are still in $env:APPDATA\$appName (delete that folder to remove them)."
    return
}

if (-not (Test-Path $src)) { throw "TotpTray.cs must be in the same folder as build.ps1 ($PSScriptRoot)" }

$csc = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) { $csc = Join-Path $env:windir 'Microsoft.NET\Framework\v4.0.30319\csc.exe' }
if (-not (Test-Path $csc)) { throw 'The .NET Framework 4 C# compiler (csc.exe) was not found.' }

if (-not $Installer) { Stop-App }
[void](New-Item -ItemType Directory -Path $outDir -Force)

$common = @(
    '/nologo', '/target:winexe', '/optimize+', '/debug-', '/utf8output',
    '/reference:System.dll', '/reference:System.Core.dll', '/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll', '/reference:System.Security.dll'
)

# Pass 1: build without an icon, then let the app draw its own icon file
& $csc @common "/out:$exe" $src
if ($LASTEXITCODE -ne 0) { throw 'Compile failed (see the errors above).' }
Start-Process -FilePath $exe -ArgumentList @('--write-ico', "`"$ico`"") -Wait
if (-not (Test-Path $ico)) { throw 'Could not create the icon file.' }

# Pass 2: build again with the icon embedded (shown by Task Manager, Explorer and the installer)
& $csc @common "/win32icon:$ico" "/out:$exe" $src
if ($LASTEXITCODE -ne 0) { throw 'Compile failed (see the errors above).' }
Write-Host "Built $exe"

if ($Installer) {
    $versionFile = Join-Path $PSScriptRoot 'VERSION'
    $version = '1.0.0'
    if (Test-Path $versionFile) { $version = (Get-Content -Raw $versionFile).Trim() }
    elseif ((Get-Content -Raw $src) -match 'AssemblyVersion\("([\d.]+)"\)') { $version = $Matches[1] }

    function Find-Iscc {
        $candidates = @(
            (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
            (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe'),
            (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
        )
        foreach ($c in $candidates) { if ($c -and (Test-Path $c)) { return $c } }
        return $null
    }

    $iscc = Find-Iscc
    if (-not $iscc) {
        if (Get-Command winget -ErrorAction SilentlyContinue) {
            Write-Host 'Installing Inno Setup (free installer builder) with winget...'
            winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements | Out-Host
            $iscc = Find-Iscc
        }
    }
    if (-not $iscc) { throw 'Inno Setup is needed to build the installer. Install it from https://jrsoftware.org/isdl.php and run this again.' }

    & $iscc "/DSourceDir=$outDir" "/DAppVersion=$version" (Join-Path $PSScriptRoot 'installer.iss')
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed (see the errors above).' }
    Write-Host "`nDone. Ship this file: $(Join-Path $PSScriptRoot 'dist\TOTPCodesTraySetup.exe')"
    return
}

# Personal install: clean up the earlier PowerShell version's leftovers, enable autostart, start
$startup = [Environment]::GetFolderPath('Startup')
foreach ($n in 'TOTP Codes Tray.lnk', 'TOTP Tray.lnk') { Remove-Item -LiteralPath (Join-Path $startup $n) -ErrorAction SilentlyContinue }
Remove-Item -LiteralPath (Join-Path $env:APPDATA "$appName\$appName.exe") -ErrorAction SilentlyContinue
Start-Process -FilePath $exe -ArgumentList @('--autostart', 'on') -Wait
if (-not $NoStart) { Start-Process -FilePath $exe }
