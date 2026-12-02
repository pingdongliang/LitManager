# Builds the Windows installer: dist\LitManager-Setup-<version>.exe
#   powershell -NoProfile -ExecutionPolicy Bypass -File installer\build.ps1
# Steps: Word add-in DLL (.NET SDK) -> LitManager.exe (PyInstaller, build\venv) -> installer (Inno Setup).
# The version comes from litman\version.py.
# After a successful build the temporary build files (build\pyi, build\dist, build\word) are deleted;
# build\venv is kept so the next build does not download the Python packages again.
# -Keep: keep the temporary build files.
param([switch]$Keep)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

$version = [regex]::Match((Get-Content 'litman\version.py' -Raw), 'VERSION\s*=\s*"([^"]+)"').Groups[1].Value
if (-not $version) { throw 'VERSION not found in litman\version.py' }
Write-Host "LitManager $version"

# tools
# .NET: the first dotnet.exe that has an SDK (a runtime-only dotnet on PATH is skipped)
function Find-DotnetSdk {
    $ErrorActionPreference = 'Continue'
    $candidates = @()
    if ($env:DOTNET_ROOT) { $candidates += Join-Path $env:DOTNET_ROOT 'dotnet.exe' }
    $candidates += (Join-Path $env:LOCALAPPDATA 'Microsoft\dotnet-sdk\dotnet.exe'),
                   (Join-Path $env:LOCALAPPDATA 'Microsoft\dotnet\dotnet.exe'),
                   (Join-Path $env:USERPROFILE '.dotnet\dotnet.exe'),
                   (Join-Path $env:ProgramFiles 'dotnet\dotnet.exe')
    $candidates += @(Get-Command dotnet -All -ErrorAction SilentlyContinue | ForEach-Object { $_.Source })
    foreach ($d in ($candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique)) {
        try { $sdks = & $d --list-sdks 2>$null } catch { $sdks = $null }
        if ($sdks) { return $d }
    }
    return $null
}
$dotnet = Find-DotnetSdk
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
$py = Join-Path $root 'build\venv\Scripts\python.exe'
if (-not $iscc) { throw 'Inno Setup 6 not found' }
if (-not $dotnet) { throw '.NET SDK not found. Install it with: winget install Microsoft.DotNet.SDK.8' }
Write-Host ".NET SDK: $dotnet"
$env:DOTNET_ROOT = Split-Path -Parent $dotnet
if (-not (Test-Path $py)) {
    & (Join-Path $root 'env\python.exe') -m venv (Join-Path $root 'build\venv')
    & $py -m pip install --upgrade pip
    & $py -m pip install -r requirements.txt pyinstaller
    if ($LASTEXITCODE) { throw 'pip install failed' }
}

# 1. Word add-in
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'; $env:DOTNET_NOLOGO = '1'
& $dotnet build 'word\LitManagerWord.csproj' -c Release --nologo -v q
if ($LASTEXITCODE) { throw 'Word add-in build failed' }
$dll = Join-Path $root 'build\word\bin\Release\net48\LitManagerWord.dll'

# 2. LitManager.exe
# The build venv is based on the conda Python in env\, whose DLLs (ssl, sqlite3, ffi...) live in env\Library\bin.
$condaBin = Join-Path $root 'env\Library\bin'
if (Test-Path $condaBin) { $env:PATH = "$condaBin;$env:PATH" }
& $py -m PyInstaller 'installer\LitManager.spec' --noconfirm --clean --log-level WARN `
    --distpath (Join-Path $root 'build\dist') --workpath (Join-Path $root 'build\pyi')
if ($LASTEXITCODE) { throw 'PyInstaller failed' }
$asm = [Reflection.AssemblyName]::GetAssemblyName($dll).FullName

# 3. installer
# Inno Setup writes to a temporary name; the real name appears only after it finished without errors,
# so an interrupted build never leaves a broken LitManager-Setup-x.y.z.exe behind.
$out = Join-Path $root 'dist'
$final = Join-Path $out "LitManager-Setup-$version.exe"
$partial = "LitManager-Setup-$version-partial"
New-Item -ItemType Directory -Force $out | Out-Null
Remove-Item $final, (Join-Path $out "$partial.exe") -Force -ErrorAction SilentlyContinue
Write-Host 'Building the installer (several minutes)...'
& $iscc /Q "/DAppVersion=$version" "/DAddinAssembly=$asm" "/DAddinDll=$dll" `
    "/DAppSource=$(Join-Path $root 'build\dist\LitManager')" "/O$out" "/F$partial" 'installer\LitManager.iss'
if ($LASTEXITCODE) { throw 'Inno Setup failed' }
Rename-Item (Join-Path $out "$partial.exe") (Split-Path -Leaf $final)
$item = Get-Item $final
$hash = (Get-FileHash $final -Algorithm SHA256).Hash
Set-Content -Path "$final.sha256" -Value "$hash  $($item.Name)" -Encoding ascii
Write-Host "Installer: $final ($([math]::Round($item.Length / 1MB, 1)) MB)"
Write-Host "SHA256 $hash"

# 4. delete the temporary build files (only reached when everything above succeeded)
if (-not $Keep) {
    foreach ($d in 'build\pyi', 'build\dist', 'build\word') {
        Remove-Item (Join-Path $root $d) -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Host 'Temporary build files deleted.'
}
