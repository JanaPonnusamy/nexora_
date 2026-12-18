# Daily roll for logs\backend.log (written by start_ho.bat with >>).
# Copies the day's log to backend.<date>.log, empties the live file, deletes rotated files older than $KeepDays.
param([int]$KeepDays = 3)

$dir  = "E:\Nexora\backend\logs"
$live = Join-Path $dir "backend.log"
if (-not (Test-Path $live)) { exit 0 }

$dest = Join-Path $dir ("backend.{0}.log" -f (Get-Date).AddDays(-1).ToString("yyyy-MM-dd"))
try {
    $in = [IO.File]::Open($live, 'Open', 'ReadWrite', 'ReadWrite')   # fails while the server holds the file
    try {
        $out = [IO.File]::Create($dest)
        try { $in.CopyTo($out) } finally { $out.Dispose() }
        $in.SetLength(0)   # the server keeps appending to the same handle
    } finally { $in.Dispose() }
} catch {
    Remove-Item $dest -Force -ErrorAction SilentlyContinue   # no stray copy if the live file could not be emptied
}

Get-ChildItem $dir -Filter "backend.????-??-??.log" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
    Remove-Item -Force

# Any other log in the folder (restart logs, old prod logs) that has not been written for $KeepDays days is stale: remove it.
Get-ChildItem (Join-Path $dir "*") -File -Include *.log,*.txt -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -ne "backend.log" -and $_.Name -notlike "backend.????-??-??.log" -and $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
    Remove-Item -Force -ErrorAction SilentlyContinue
