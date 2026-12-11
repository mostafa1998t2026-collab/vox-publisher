$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcher = Join-Path $projectRoot "launch_vox_publisher.ps1"

$desktop = Join-Path $env:USERPROFILE "OneDrive\Desktop"
if (-not (Test-Path -LiteralPath $desktop)) {
    $desktop = [Environment]::GetFolderPath("Desktop")
}

$shortcutPath = Join-Path $desktop "Vox Publisher.lnk"
$wsh = New-Object -ComObject WScript.Shell
$sc = $wsh.CreateShortcut($shortcutPath)
$sc.TargetPath = "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
$sc.Arguments = "-NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File `"$launcher`""
$sc.WorkingDirectory = $projectRoot
$sc.Description = "Vox Publisher — الناشر التلقائي لفيديوهات Vox Studio 3 على يوتيوب وتيك توك"
$sc.IconLocation = "C:\Windows\System32\shell32.dll,14"
$sc.Save()

Write-Output "SHORTCUT_CREATED=$shortcutPath"
