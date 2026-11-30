[CmdletBinding()]
param(
    [string]$Version,
    [string]$Prefix = (Join-Path $env:LOCALAPPDATA 'sysinfo'),
    [switch]$NoPath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

if ($env:OS -ne 'Windows_NT') { throw 'This installer requires Windows.' }
if ($Version -and $Version -cnotmatch '^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$') {
    throw 'Supply a version such as v0.1.3.'
}
try {
    $machine = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()
} catch {
    $machine = [Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE', 'Machine')
    if (!$machine) { $machine = $env:PROCESSOR_ARCHITEW6432 }
    if (!$machine) { $machine = $env:PROCESSOR_ARCHITECTURE }
}
switch ($machine) {
    'X64' { $arch = 'x64' }
    'AMD64' { $arch = 'x64' }
    'Arm64' { $arch = 'arm64' }
    default { throw "Unsupported Windows architecture: $machine" }
}

$repo = 'ahnafnafee/sysinfo'
$headers = @{ Accept = 'application/vnd.github+json'; 'User-Agent' = 'sysinfo-installer' }
$endpoint = if ($Version) { "tags/$Version" } else { 'latest' }
$release = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases/$endpoint" -Headers $headers
$tag = $release.tag_name
if ($tag -cnotmatch '^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$' -or
    $release.immutable -ne $true -or $release.draft -or $release.prerelease -or ($Version -and $tag -cne $Version)) {
    throw 'GitHub did not return the requested immutable stable release.'
}

$package = "sysinfo-$tag-windows-$arch"
$asset = $release.assets | Where-Object { $_.name -ceq "$package.zip" } | Select-Object -First 1
if (!$asset -or $asset.digest -notmatch '^sha256:[0-9a-f]{64}$') {
    throw "GitHub did not provide an archive and SHA-256 digest for Windows $arch."
}
$download = "https://github.com/$repo/releases/download/$tag/$package.zip"
if ($asset.browser_download_url -cne $download) { throw 'Unexpected release download URL.' }

$root = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Prefix)
$bin = Join-Path $root 'bin'
$target = Join-Path $bin 'sysinfo.exe'
$stage = Join-Path ([IO.Path]::GetTempPath()) ('sysinfo-' + [Guid]::NewGuid())
$pending = Join-Path $bin ('sysinfo-' + [Guid]::NewGuid() + '.exe')
try {
    New-Item -ItemType Directory -Path $stage | Out-Null
    $archive = Join-Path $stage "$package.zip"
    Invoke-WebRequest -Uri $download -OutFile $archive -UseBasicParsing
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash
    if ("sha256:$hash" -ne $asset.digest) { throw 'The archive checksum did not match the GitHub release.' }

    Expand-Archive -LiteralPath $archive -DestinationPath $stage
    $extracted = Join-Path $stage $package
    $binary = Join-Path $extracted 'sysinfo.exe'
    $installedVersion = & $binary --version
    if ($LASTEXITCODE -ne 0 -or $installedVersion -cne "sysinfo $tag") {
        throw 'The downloaded executable failed its version check.'
    }

    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    Copy-Item -LiteralPath (Join-Path $extracted 'LICENSE') -Destination $root -Force
    Copy-Item -LiteralPath (Join-Path $extracted 'third-party-licenses') -Destination $root -Recurse -Force
    # Publish the matching runtime before switching the executable. Older
    # single-file archives have no runtime directory.
    $runtimeName = "sysinfo-runtime-$tag"
    $runtime = Join-Path $extracted $runtimeName
    $installedRuntime = Join-Path $bin $runtimeName
    if ((Test-Path -LiteralPath $runtime -PathType Container) -and !(Test-Path -LiteralPath $installedRuntime)) {
        $stagedRuntime = Join-Path $bin ("runtime-stage-" + [Guid]::NewGuid())
        try {
            Copy-Item -LiteralPath $runtime -Destination $stagedRuntime -Recurse
            $retryDelay = 100
            for ($attempt = 0; ; $attempt++) {
                try {
                    [IO.Directory]::Move($stagedRuntime, $installedRuntime)
                    break
                } catch [IO.IOException], [UnauthorizedAccessException] {
                    if ([IO.Directory]::Exists($installedRuntime)) { break }
                    # Open handles can cause access denied, sharing, or lock violations.
                    $win32Error = $_.Exception.HResult -band 0xffff
                    if ($attempt -ge 6 -or $win32Error -notin 5, 32, 33) { throw }
                    Start-Sleep -Milliseconds $retryDelay
                    $retryDelay *= 2
                }
            }
        } finally {
            if (Test-Path -LiteralPath $stagedRuntime) {
                Remove-Item -LiteralPath $stagedRuntime -Recurse -Force -ErrorAction SilentlyContinue
            }
        }
    }
    Copy-Item -LiteralPath $binary -Destination $pending
    $pendingVersion = & $pending --version
    if ($LASTEXITCODE -ne 0 -or $pendingVersion -cne "sysinfo $tag") {
        throw 'The staged executable failed its version check.'
    }
    if ([IO.File]::Exists($target)) {
        [IO.File]::Replace($pending, $target, [NullString]::Value)
    } else {
        [IO.File]::Move($pending, $target)
    }

    if (!$NoPath) {
        $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
        if (($userPath -split ';') -notcontains $bin) {
            $updated = (@($userPath, $bin) | Where-Object { $_ }) -join ';'
            [Environment]::SetEnvironmentVariable('Path', $updated, 'User')
        }
        if (($env:Path -split ';') -notcontains $bin) { $env:Path = "$bin;$env:Path" }
    }
    Write-Output "Installed sysinfo $tag to $target"
} finally {
    if (Test-Path -LiteralPath $pending) { Remove-Item -LiteralPath $pending -Force }
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
