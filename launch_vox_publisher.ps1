$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$serverPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$stopScript = Join-Path $projectRoot "stop_vox_publisher.ps1"
$dataDir = Join-Path $projectRoot "data"
if (-not (Test-Path -LiteralPath $dataDir)) { New-Item -ItemType Directory -Path $dataDir | Out-Null }

Add-Type -AssemblyName PresentationFramework

function Test-LocalPort([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    $async = $null
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(700)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        if ($async -and $async.AsyncWaitHandle) { $async.AsyncWaitHandle.Close() }
        $client.Close()
    }
}

function Show-Message([string]$Message, [string]$Icon = "Information") {
    $img = [System.Windows.MessageBoxImage]::$Icon
    [System.Windows.MessageBox]::Show(
        $Message,
        "Vox Publisher",
        [System.Windows.MessageBoxButton]::OK,
        $img
    ) | Out-Null
}

try {
    $isUp = Test-LocalPort 4390

    if ($isUp) {
        $choice = [System.Windows.MessageBox]::Show(
            "Vox Publisher يعمل حالياً.`n`n• نعم (Yes): إيقاف الأداة بالكامل`n• لا (No): فتح لوحة التحكم في المتصفح`n• إلغاء (Cancel): رجوع",
            "Vox Publisher — تشغيل / إيقاف",
            [System.Windows.MessageBoxButton]::YesNoCancel,
            [System.Windows.MessageBoxImage]::Question
        )
        if ($choice -eq [System.Windows.MessageBoxResult]::Yes) {
            if (Test-Path -LiteralPath $stopScript) {
                & powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $stopScript | Out-Null
            }
            Show-Message "تم إيقاف Vox Publisher بالكامل." "Information"
            exit 0
        } elseif ($choice -eq [System.Windows.MessageBoxResult]::No) {
            Start-Process "http://127.0.0.1:4390"
            exit 0
        } else {
            exit 0
        }
    }

    if (-not (Test-Path -LiteralPath $serverPython)) {
        throw "لم يتم العثور على بيئة Python في: $serverPython"
    }

    Start-Process -FilePath $serverPython `
        -ArgumentList @("run.py", "--no-browser") `
        -WorkingDirectory $projectRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $dataDir "publisher.log") `
        -RedirectStandardError (Join-Path $dataDir "publisher-error.log")

    $ready = $false
    for ($i = 0; $i -lt 25; $i++) {
        if (Test-LocalPort 4390) { $ready = $true; break }
        Start-Sleep -Milliseconds 500
    }

    if (-not $ready) {
        throw "تعذر تشغيل Vox Publisher على المنفذ 4390. راجع data\publisher-error.log"
    }

    Start-Process "http://127.0.0.1:4390"
} catch {
    Show-Message $_.Exception.Message "Error"
    exit 1
}
