<#
.SYNOPSIS
  Every month on the 12th at 10:00, write what last month's release still needs to data\ops\status.txt.
.DESCRIPTION
  The task runs "python run_pipeline.py --release <last month> status". That command only reads: nothing is downloaded,
  filed or built. Fund houses must publish by the 10th. If the computer is off at 10:00, the task runs once it is on.

    powershell -ExecutionPolicy Bypass -File scripts\schedule_refresh.ps1            add or update the task
    powershell -ExecutionPolicy Bypass -File scripts\schedule_refresh.ps1 -Remove    remove it
    powershell -ExecutionPolicy Bypass -File scripts\schedule_refresh.ps1 -Run       what the task itself runs

  Checked with PowerShell 7 on Linux (syntax, the task it registers, the command it runs), never on Windows itself.
  Check it once after adding it:
    Start-ScheduledTask -TaskName 'Closet indexing status'
    Get-Content data\ops\status.txt
#>
param([switch]$Remove, [switch]$Run)

$ErrorActionPreference = 'Stop'
$taskName = 'Closet indexing status'
$root = Split-Path -Parent $PSScriptRoot

if ($Run) {
    Set-Location $root
    New-Item -ItemType Directory -Force 'data\ops' | Out-Null
    $release = (Get-Date).AddMonths(-1).ToString('yyyy-MM')
    $python = if (Test-Path '.venv\Scripts\python.exe') { '.venv\Scripts\python.exe' } else { 'python' }
    $env:PYTHONUTF8 = '1'
    # cmd writes the program's bytes as they are; PowerShell 5's own ">" would turn them into UTF-16
    cmd /c "$python run_pipeline.py --release $release status > data\ops\status.txt 2>&1"
    exit $LASTEXITCODE
}

if ($Remove) {
    Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
    Write-Output "Removed the scheduled task '$taskName'."
    exit 0
}

# New-ScheduledTaskTrigger has no monthly option, so the task is described in Task Scheduler's own XML.
$months = 'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
          'November', 'December' | ForEach-Object { "<$_ />" }
$arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""$PSCommandPath"" -Run"
$arguments = [Security.SecurityElement]::Escape($arguments)
$xml = @"
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$(Get-Date -Format 'yyyy-MM')-01T10:00:00</StartBoundary>
      <ScheduleByMonth><DaysOfMonth><Day>12</Day></DaysOfMonth><Months>$months</Months></ScheduleByMonth>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <StartWhenAvailable>true</StartWhenAvailable>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
  </Settings>
  <Actions><Exec><Command>powershell.exe</Command><Arguments>$arguments</Arguments></Exec></Actions>
</Task>
"@
Register-ScheduledTask -TaskName $taskName -Xml $xml -Force | Out-Null
Write-Output "Added the scheduled task '$taskName': the 12th of each month at 10:00. Result: data\ops\status.txt"
