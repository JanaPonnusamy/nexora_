# One-time: between 07:30 and 08:00, wait for the Nexora DB (192.168.10.73:1433), then publish the store agent release.
param([string]$Version = "2026.12.06.1", [int]$StopHour = 8)

$log = "E:\Nexora\backend\logs\publish_when_connected.log"
function Log($m) { Add-Content $log ("[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m) }

Set-Location E:\Nexora
Log "started, waiting for 192.168.10.73:1433 until $StopHour:00"
while ((Get-Date).Hour -lt $StopHour) {
    if (Test-NetConnection 192.168.10.73 -Port 1433 -WarningAction SilentlyContinue -InformationLevel Quiet) {
        Log "DB reachable, publishing $Version"
        $out = & "E:\Nexora\.venv37w7\Scripts\python.exe" -m store_agent_setup.publish_release $Version --notes "Logs: day-rolling, keep 3 days, 20MB/file cap; oversized legacy logs cleared on first start" 2>&1 | Out-String
        Log $out
        if ($LASTEXITCODE -eq 0) {
            Log "agent published OK; publishing device controller 1.0.9 (moves controller + store agent off C:)"
            $c = & "E:\Nexora\.venv37w7\Scripts\python.exe" -m store_agent_setup.publish_controller_release --notes "1.0.9: 3-day rolling log; migrate-drive moves controller and store agent to D:/E: with verified switch and rollback" 2>&1 | Out-String
            Log $c
            exit 0
        }
        Log "publish failed, will retry"
    }
    Start-Sleep -Seconds 30
}
Log "window closed without publishing"
exit 1
