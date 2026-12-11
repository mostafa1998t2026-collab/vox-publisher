$ErrorActionPreference = "SilentlyContinue"
$conns = Get-NetTCPConnection -LocalPort 4390 -State Listen
foreach ($c in $conns) {
    if ($c.OwningProcess -gt 0) {
        Stop-Process -Id $c.OwningProcess -Force
    }
}
