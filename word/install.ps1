# Registers the LitManager add-in for Word for the current Windows user (no administrator rights needed).
param([switch]$Uninstall)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$appDir = Split-Path -Parent $here
$dll = Join-Path $here 'LitManagerWord.dll'
$codeBase = 'file:///' + ($dll -replace '\\', '/')
$asm = if (Test-Path $dll) { [Reflection.AssemblyName]::GetAssemblyName($dll).FullName } else { '' }
$classes = @(
    @{ Clsid = '{3E9F2A61-5C7B-4D18-A0E4-9B6C1D2F7A35}'; ProgId = 'LitManager.WordAddin'; Class = 'LitManager.Word.Connect' },
    @{ Clsid = '{6B1F5C3E-8D2A-4F47-9E61-2C8A7B0D4E11}'; ProgId = 'LitManager.WordPane';  Class = 'LitManager.Word.Pane' }
)
$roots = @('HKCU:\Software\Classes', 'HKCU:\Software\Classes\Wow6432Node')
$addinKey = 'HKCU:\Software\Microsoft\Office\Word\Addins\LitManager.WordAddin'

function Set-Default($path, $value) {
    if (-not (Test-Path $path)) { New-Item -Path $path -Force | Out-Null }
    Set-Item -Path $path -Value $value
}
function Set-Value($path, $name, $value, $type = 'String') {
    if (-not (Test-Path $path)) { New-Item -Path $path -Force | Out-Null }
    New-ItemProperty -Path $path -Name $name -Value $value -PropertyType $type -Force | Out-Null
}

if ($Uninstall) {
    foreach ($c in $classes) {
        foreach ($r in $roots) { Remove-Item -Path "$r\CLSID\$($c.Clsid)" -Recurse -Force -ErrorAction SilentlyContinue }
        Remove-Item -Path "HKCU:\Software\Classes\$($c.ProgId)" -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item -Path $addinKey -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host 'LitManager add-in removed from Word.'
    exit 0
}

if (-not (Test-Path $dll)) { throw "Missing $dll" }

foreach ($c in $classes) {
    foreach ($r in $roots) {
        $k = "$r\CLSID\$($c.Clsid)"
        Set-Default $k $c.Class
        foreach ($ip in @("$k\InprocServer32", "$k\InprocServer32\1.0.0.0")) {
            if ($ip -eq "$k\InprocServer32") {
                Set-Default $ip 'mscoree.dll'
                Set-Value $ip 'ThreadingModel' 'Both'
            } elseif (-not (Test-Path $ip)) { New-Item -Path $ip -Force | Out-Null }
            Set-Value $ip 'Class' $c.Class
            Set-Value $ip 'Assembly' $asm
            Set-Value $ip 'RuntimeVersion' 'v4.0.30319'
            Set-Value $ip 'CodeBase' $codeBase
        }
        Set-Default "$k\ProgId" $c.ProgId
        if (-not (Test-Path "$k\Implemented Categories\{62C8FE65-4EBB-45e7-B440-6E39B2CDBF29}")) {
            New-Item -Path "$k\Implemented Categories\{62C8FE65-4EBB-45e7-B440-6E39B2CDBF29}" -Force | Out-Null
        }
    }
    Set-Default "HKCU:\Software\Classes\$($c.ProgId)" $c.Class
    Set-Default "HKCU:\Software\Classes\$($c.ProgId)\CLSID" $c.Clsid
}

Set-Value $addinKey 'FriendlyName' 'LitManager'
Set-Value $addinKey 'Description' 'Citations from your LitManager library'
Set-Value $addinKey 'LoadBehavior' 3 'DWord'

# Word turns off add-ins that failed once; clear that for this one
foreach ($v in Get-ChildItem 'HKCU:\Software\Microsoft\Office' -ErrorAction SilentlyContinue | Where-Object { $_.PSChildName -match '^\d+\.\d+$' }) {
    $dis = "$($v.PSPath)\Word\Resiliency\DisabledItems"
    if (Test-Path $dis) {
        $props = Get-ItemProperty $dis
        foreach ($p in $props.PSObject.Properties) {
            if ($p.Value -is [byte[]]) {
                $text = [System.Text.Encoding]::Unicode.GetString($p.Value)
                if ($text -match 'LitManager') { Remove-ItemProperty -Path $dis -Name $p.Name -ErrorAction SilentlyContinue }
            }
        }
    }
}

Set-Value 'HKCU:\Software\LitManager' 'InstallDir' $appDir
Write-Host 'LitManager add-in installed. It appears as a LitManager tab the next time Word starts.'
