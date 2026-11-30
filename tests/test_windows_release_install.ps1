[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Archive,
    [Parameter(Mandatory)][string]$Version
)

$ErrorActionPreference = 'Stop'
$testArchive = Get-Item -LiteralPath $Archive
$repo = 'ahnafnafee/sysinfo'
$releaseUri = "https://api.github.com/repos/$repo/releases/tags/$Version"
$downloadUri = "https://github.com/$repo/releases/download/$Version/$($testArchive.Name)"
$testRelease = @{
    tag_name = $Version
    immutable = $true
    assets = @(@{
        name = $testArchive.Name
        digest = 'sha256:' + (Get-FileHash -LiteralPath $testArchive.FullName -Algorithm SHA256).Hash
        browser_download_url = $downloadUri
    })
}

function Invoke-RestMethod {
    param($Uri, $Headers)
    if ($Uri -cne $script:releaseUri) { throw "Unexpected release endpoint: $Uri" }
    $script:testRelease
}

function Invoke-WebRequest {
    param($Uri, $OutFile, [switch]$UseBasicParsing)
    if ($Uri -cne $script:downloadUri) { throw "Unexpected download URL: $Uri" }
    [IO.File]::Copy($script:testArchive.FullName, $OutFile)
}

function Copy-Item {
    param($LiteralPath, $Destination, [switch]$Recurse, [switch]$Force)
    Microsoft.PowerShell.Management\Copy-Item @PSBoundParameters
    if ([IO.Path]::GetFileName($Destination) -like 'runtime-stage-*') {
        # Hold a runtime file open without delete sharing so Windows rejects the rename.
        $script:runtimeHandle = [IO.File]::OpenRead((Join-Path $Destination 'base_library.zip'))
    }
}

function Start-Sleep {
    param([int]$Milliseconds)
    if ($script:runtimeHandle) {
        $script:runtimeHandle.Dispose()
        $script:runtimeHandle = $null
        $script:retriedRuntimeMove = $true
    }
    Microsoft.PowerShell.Utility\Start-Sleep -Milliseconds $Milliseconds
}

$runtimeHandle = $null
$retriedRuntimeMove = $false
$prefix = Join-Path ([IO.Path]::GetTempPath()) ('sysinfo install test-' + [Guid]::NewGuid())
$installer = [scriptblock]::Create((Get-Content -LiteralPath "$PSScriptRoot/../install-release.ps1" -Raw))
try {
    & $installer -Version $Version -Prefix $prefix -NoPath
    if (!$retriedRuntimeMove) { throw 'Installation did not retry the blocked runtime rename.' }

    & $installer -Version $Version -Prefix $prefix -NoPath
    $bin = Join-Path $prefix 'bin'
    $installed = & (Join-Path $bin 'sysinfo.exe') --version
    if ($LASTEXITCODE -ne 0 -or $installed -cne "sysinfo $Version") {
        throw 'The installed executable did not run with its packaged runtime.'
    }
    if (Get-ChildItem -LiteralPath $bin -Filter 'runtime-stage-*') {
        throw 'Installation left behind a staged runtime.'
    }
} finally {
    if ($runtimeHandle) { $runtimeHandle.Dispose() }
    if (Test-Path -LiteralPath $prefix) { Remove-Item -LiteralPath $prefix -Recurse -Force }
}
