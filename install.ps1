[CmdletBinding()]
param(
    [string]$Prefix = (Join-Path $env:LOCALAPPDATA 'sysinfo'),
    [switch]$AddToPath,
    [string]$Python = 'python.exe'
)

$ErrorActionPreference = 'Stop'
$pythonPath = (Get-Command $Python -CommandType Application | Select-Object -First 1).Source
& $pythonPath -c 'import sys; sys.exit(sys.version_info < (3, 9))'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.9 or newer is required.' }

$root = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Prefix)
$bin = Join-Path $root 'bin'
$app = Join-Path $root 'share/sysinfo'
$vendor = Join-Path $app 'vendor'
$stage = Join-Path ([IO.Path]::GetTempPath()) ('sysinfo-' + [Guid]::NewGuid())
try {
    $uv = Get-Command uv.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $requirements = Join-Path $PSScriptRoot 'requirements.txt'
    if ($uv) {
        & $uv.Source pip install --python $pythonPath --target $stage --requirement $requirements
    } else {
        & $pythonPath -m pip install --disable-pip-version-check --no-input --target $stage --requirement $requirements
    }
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    New-Item -ItemType Directory -Force -Path $bin, $app, $vendor | Out-Null
    Copy-Item (Join-Path $stage '*') $vendor -Recurse -Force
    Copy-Item (Join-Path $PSScriptRoot 'sysinfo_platform.py') $vendor -Force
    Copy-Item (Join-Path $PSScriptRoot 'sysinfo') $app -Force

    $launcher = Join-Path $bin 'sysinfo.cmd'
    $appPath = (Join-Path $app 'sysinfo').Replace('%', '%%')
    $exePath = $pythonPath.Replace('%', '%%')
    @(
        '@echo off'
        'setlocal DisableDelayedExpansion'
        '"{0}" "{1}" %*' -f $exePath, $appPath
    ) | Set-Content -LiteralPath $launcher -Encoding Oem
    Write-Output "Installed $launcher"

    if ($AddToPath) {
        $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
        if (($userPath -split ';') -notcontains $bin) {
            $newPath = (@($userPath, $bin) | Where-Object { $_ }) -join ';'
            [Environment]::SetEnvironmentVariable('Path', $newPath, 'User')
        }
        if (($env:Path -split ';') -notcontains $bin) { $env:Path += ";$bin" }
    } else {
        Write-Output "Add $bin to PATH or rerun with -AddToPath."
    }
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
