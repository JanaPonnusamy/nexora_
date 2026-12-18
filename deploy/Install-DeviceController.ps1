<#
  Installs the Nexora Device Controller on this PC, off the C: drive.
  Run once, from any folder next to NexoraDeviceController.exe:
    powershell -ExecutionPolicy Bypass -File Install-DeviceController.ps1 -Ho http://HO-IP:8000 -Code ENROLL-CODE
  -Code is optional: without it the controller enrolls when the Stock Client signs in.
  Safe to run again: an existing install is left running and only enrolled/updated.
#>
param(
    [Parameter(Mandatory)][string]$Ho,
    [string]$Code = "",
    [string]$Exe = (Join-Path $PSScriptRoot "NexoraDeviceController.exe")
)
$ErrorActionPreference = "Stop"

# elevate
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole("Administrators")
if (-not $admin) {
    $a = @("-NoProfile","-ExecutionPolicy","Bypass","-File","`"$PSCommandPath`"","-Ho",$Ho,"-Exe","`"$Exe`"")
    if ($Code) { $a += @("-Code",$Code) }
    Start-Process powershell -Verb RunAs -Wait -ArgumentList $a
    exit
}
if (-not (Test-Path $Exe)) { throw "NexoraDeviceController.exe not found at $Exe" }

# data drive: first fixed non-system drive with 2 GB free (D: first)
$sys = $env:SystemDrive
$drive = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" |
    Where-Object { $_.DeviceID -ne $sys -and $_.FreeSpace -gt 2GB } | Sort-Object DeviceID | Select-Object -First 1
if (-not $drive) { Write-Warning "No other fixed drive with 2 GB free: installing on $sys." }
else {
    # keep the state folder on that drive, behind a link at the path the code expects
    $state = Join-Path $env:ProgramData "Nexora\DeviceController"
    $real  = "$($drive.DeviceID)\NexoraData\DeviceController"
    New-Item -ItemType Directory -Force -Path $real, (Split-Path $state) | Out-Null
    if (-not (Test-Path $state)) { cmd /c mklink /J "`"$state`"" "`"$real`"" | Out-Null }
}

$args = @("setup","--ho",$Ho)
if ($Code) { $args += @("--code",$Code) }
& $Exe @args
if ($LASTEXITCODE -ne 0) { throw "setup failed ($LASTEXITCODE)" }

# check: service running and a status file written
$ok = $false
foreach ($i in 1..24) {
    Start-Sleep 5
    if ((Get-Service NexoraDeviceController).Status -eq "Running" -and (Test-Path (Join-Path $env:ProgramData "Nexora\DeviceController\status.json"))) { $ok = $true; break }
}
$bin = (Get-CimInstance Win32_Service -Filter "Name='NexoraDeviceController'").PathName
if ($ok) { Write-Host "Device Controller running from $bin" -ForegroundColor Green } else { Write-Error "Installed but not healthy yet: check $env:ProgramData\Nexora\DeviceController\controller.log" }
