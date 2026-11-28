<#
.SYNOPSIS
    Shrinks SQL Server transaction log (.ldf) files for the Nexora databases.

.DESCRIPTION
    A log file can only be shrunk once SQL Server no longer needs its contents.
    In SIMPLE recovery the log is truncated automatically at each checkpoint, so
    a CHECKPOINT followed by DBCC SHRINKFILE reclaims the space. In FULL or
    BULK_LOGGED recovery the log keeps growing until a log backup is taken; pass
    -SetSimple to switch those databases to SIMPLE first (this gives up
    point-in-time restore, which a local/dev copy does not need).

    Dry run by default: prints current log sizes and what it would do.
    Re-run with -Execute to apply.

.EXAMPLE
    .\scripts\clear-sql-logs.ps1                          # preview
    .\scripts\clear-sql-logs.ps1 -Execute -SetSimple      # shrink now
    .\scripts\clear-sql-logs.ps1 -RegisterTask            # weekly, Sunday 02:00
    .\scripts\clear-sql-logs.ps1 -UnregisterTask
#>
[CmdletBinding()]
param(
    [string]$Server = 'localhost\SQLEXPRESS',
    [string[]]$Databases = @('NEXORA_PLATFORM', 'OrderNMC'),
    # Size (MB) to shrink each log file down to.
    [int]$TargetMB = 64,
    # SQL login; omit both to use Windows authentication.
    [string]$User,
    [string]$Password,
    [switch]$SetSimple,
    [switch]$Execute,
    [switch]$RegisterTask,
    [switch]$UnregisterTask
)

$ErrorActionPreference = 'Stop'
$taskName = 'Nexora SQL log cleanup'

if ($UnregisterTask) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed scheduled task '$taskName' (if it existed)."
    return
}

if ($RegisterTask) {
    # Runs as the current user with Windows authentication, so no password is
    # stored in the task. That user must be a sysadmin on $Server.
    $argLine = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Execute -SetSimple " +
               "-Server `"$Server`" -TargetMB $TargetMB -Databases " + (($Databases | ForEach-Object { "`"$_`"" }) -join ',')
    $action  = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $argLine
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At '02:00'
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
        -Description 'Shrinks Nexora SQL Server transaction logs (scripts\clear-sql-logs.ps1).' -Force | Out-Null
    Write-Host "Registered scheduled task '$taskName' (weekly, Sunday 02:00, runs as $env:USERDOMAIN\$env:USERNAME)."
    return
}

$connStr = if ($User) {
    "Server=$Server;Database=master;User Id=$User;Password=$Password;Connect Timeout=15"
} else {
    "Server=$Server;Database=master;Integrated Security=True;Connect Timeout=15"
}

function Invoke-Sql([string]$Sql, [string]$Database = 'master') {
    $conn = New-Object System.Data.SqlClient.SqlConnection $connStr
    $conn.Open()
    try {
        $conn.ChangeDatabase($Database)
        $cmd = $conn.CreateCommand()
        $cmd.CommandTimeout = 0
        $cmd.CommandText = $Sql
        $table = New-Object System.Data.DataTable
        $table.Load($cmd.ExecuteReader())
        , $table
    } finally { $conn.Close() }
}

function Get-LogInfo([string]$Db) {
    $q = "SELECT d.recovery_model_desc AS RecoveryModel, d.log_reuse_wait_desc AS LogReuseWait, " +
         "mf.name AS LogFile, CAST(mf.size * 8 / 1024.0 AS decimal(12,1)) AS SizeMB " +
         "FROM sys.databases d JOIN sys.master_files mf ON mf.database_id = d.database_id " +
         "WHERE d.name = N'$($Db.Replace("'", "''"))' AND mf.type_desc = 'LOG' AND d.state_desc = 'ONLINE'"
    (Invoke-Sql $q).Rows
}

foreach ($db in $Databases) {
    $info = Get-LogInfo $db
    if (-not $info) { Write-Warning "$db : not found or not ONLINE, skipped."; continue }

    foreach ($row in $info) {
        $before = $row.SizeMB
        $model = $row.RecoveryModel
        $plan = if ($model -eq 'SIMPLE' -or $SetSimple) { "shrink to $TargetMB MB" } else { 'skip (recovery is ' + $model + '; use -SetSimple)' }
        Write-Host ("{0,-18} {1,-14} log {2,-28} {3,10:N1} MB  reuse-wait {4,-14} -> {5}" -f $db, $model, $row.LogFile, $before, $row.LogReuseWait, $plan)
        if (-not $Execute) { continue }

        if ($model -ne 'SIMPLE') {
            if (-not $SetSimple) { continue }
            Invoke-Sql "ALTER DATABASE [$($db.Replace(']', ']]'))] SET RECOVERY SIMPLE WITH NO_WAIT" | Out-Null
        }
        $logName = $row.LogFile.Replace("'", "''")
        Invoke-Sql "CHECKPOINT; DBCC SHRINKFILE (N'$logName', $TargetMB) WITH NO_INFOMSGS;" $db | Out-Null

        $after = (Get-LogInfo $db | Where-Object LogFile -eq $row.LogFile).SizeMB
        Write-Host ("{0,-18} shrunk {1:N1} MB -> {2:N1} MB" -f $db, $before, $after)
    }
}

if (-not $Execute) { Write-Host "`nDry run only. Re-run with -Execute (and -SetSimple for FULL-recovery databases) to apply." }
