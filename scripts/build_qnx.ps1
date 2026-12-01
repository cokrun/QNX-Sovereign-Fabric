# scripts/build_qnx.ps1
<#
.SYNOPSIS
    Cross-compiles QNX Sovereign Multi-Variable Fabric binaries (central_sovereign and critical_cell)
    using QNX SDP 8.0 qcc for x86_64 or aarch64 targets (default SDP root: C:\QNX).
#>
[CmdletBinding()]
param(
    [ValidateSet("x86_64", "aarch64")]
    [string]$Arch = "x86_64",

    [string]$SdpPath = "C:\QNX",

    [switch]$EnableHam,

    [switch]$Clean
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$WorkspaceRoot = Split-Path -Parent $PSScriptRoot

function Write-FailLoud {
    param(
        [string]$Operation,
        [string]$Detail
    )
    [Console]::Error.WriteLine("[FAIL_LOUD] component=build_qnx op=$Operation detail=`"$Detail`"")
    exit 1
}

function Resolve-QnxSdpEnvBat {
    param([string]$RootPath)

    if (-not (Test-Path -LiteralPath $RootPath)) {
        Write-FailLoud `
            -Operation "locate_sdp_root" `
            -Detail "SDP root '$RootPath' does not exist. Install QNX Software Development Platform 8.0 inside C:\QNX via 'C:\QNX\QNX Software Center\qnxsoftwarecenter.exe'"
    }

    $directBat = Join-Path $RootPath "qnxsdp-env.bat"
    if (Test-Path -LiteralPath $directBat) {
        return $directBat
    }

    $nestedCandidate = Get-ChildItem -LiteralPath $RootPath -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne "QNX Software Center" } |
        ForEach-Object { Join-Path $_.FullName "qnxsdp-env.bat" } |
        Where-Object { Test-Path -LiteralPath $_ } |
        Sort-Object -Descending |
        Select-Object -First 1

    if ($null -ne $nestedCandidate) {
        return $nestedCandidate
    }

    Write-FailLoud `
        -Operation "source_qnxsdp_env" `
        -Detail "qnxsdp-env.bat not found in '$RootPath' or '$RootPath\*'. Install QNX Software Development Platform 8.0 inside C:\QNX via 'C:\QNX\QNX Software Center\qnxsoftwarecenter.exe'"
}

function Import-QnxSdpEnvironment {
    param([string]$RootPath)

    $envBat = Resolve-QnxSdpEnvBat -RootPath $RootPath
    Write-Host "[BUILD_QNX] Sourcing QNX SDP 8.0 environment from: $envBat"

    $cmdLine = "`"$envBat`" >nul && set"
    $envLines = & cmd.exe /c $cmdLine
    if ($LASTEXITCODE -ne 0) {
        Write-FailLoud -Operation "cmd_qnxsdp_env" -Detail "qnxsdp-env.bat exited with code $LASTEXITCODE"
    }

    foreach ($line in $envLines) {
        $eqIdx = $line.IndexOf("=")
        if ($eqIdx -gt 0) {
            $varName  = $line.Substring(0, $eqIdx)
            $varValue = $line.Substring($eqIdx + 1)
            [System.Environment]::SetEnvironmentVariable($varName, $varValue, "Process")
        }
    }
}

$callerOriginalPath = $env:PATH

$needEnvImport = $PSBoundParameters.ContainsKey("SdpPath") -or
                 [string]::IsNullOrWhiteSpace($env:QNX_HOST) -or
                 [string]::IsNullOrWhiteSpace($env:QNX_TARGET)

if ($needEnvImport -and -not [string]::IsNullOrWhiteSpace($SdpPath)) {
    Import-QnxSdpEnvironment -RootPath $SdpPath
}

$postSdpPath = $env:PATH

# Temporarily strip Windows Store App Execution Alias directory (Microsoft\WindowsApps)
# during Cygwin /usr/bin/sh GNU make execution so sh never hits Error 126 on stub reparse points.
$sanitizedPathEntries = ($env:PATH -split ";") |
    Where-Object {
        -not [string]::IsNullOrWhiteSpace($_) -and
        $_ -notlike "*\Microsoft\WindowsApps*" -and
        $_ -notlike "*/Microsoft/WindowsApps*"
    }
$env:PATH = $sanitizedPathEntries -join ";"

if ([string]::IsNullOrWhiteSpace($env:QNX_HOST) -or [string]::IsNullOrWhiteSpace($env:QNX_TARGET)) {
    Write-FailLoud `
        -Operation "validate_qnx_env" `
        -Detail "QNX_HOST and/or QNX_TARGET environment variables are unset. Install QNX SDP 8.0 inside C:\QNX via 'C:\QNX\QNX Software Center\qnxsoftwarecenter.exe' or pass -SdpPath <C:\QNX>"
}

if (-not (Test-Path -LiteralPath $env:QNX_HOST)) {
    Write-FailLoud -Operation "validate_qnx_host" -Detail "QNX_HOST directory does not exist: $($env:QNX_HOST)"
}
if (-not (Test-Path -LiteralPath $env:QNX_TARGET)) {
    Write-FailLoud -Operation "validate_qnx_target" -Detail "QNX_TARGET directory does not exist: $($env:QNX_TARGET)"
}

$qccCmd = Get-Command "qcc" -ErrorAction SilentlyContinue
if ($null -eq $qccCmd) {
    $candidateQcc = Join-Path $env:QNX_HOST "usr\bin\qcc.exe"
    if (Test-Path -LiteralPath $candidateQcc) {
        $env:PATH = "$(Join-Path $env:QNX_HOST 'usr\bin');$env:PATH"
        $qccCmd   = Get-Command "qcc" -ErrorAction SilentlyContinue
    }
}
if ($null -eq $qccCmd) {
    Write-FailLoud -Operation "locate_qcc" -Detail "qcc compiler not found in PATH or QNX_HOST\usr\bin"
}

$makeExe = $null
foreach ($candidate in @("make", (Join-Path $env:QNX_HOST "usr\bin\make.exe"), "mingw32-make")) {
    $found = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($null -ne $found) {
        $makeExe = $found.Source
        break
    }
}
if ($null -eq $makeExe) {
    Write-FailLoud -Operation "locate_make" -Detail "GNU make utility not found in QNX_HOST\usr\bin or PATH"
}

Push-Location $WorkspaceRoot
try {
    if ($Clean) {
        Write-Host "[BUILD_QNX] Cleaning previous build artifacts..."
        & $makeExe clean
        if ($LASTEXITCODE -ne 0) {
            Write-FailLoud -Operation "make_clean" -Detail "make clean failed with exit code $LASTEXITCODE"
        }
    }

    $hamFlag = if ($EnableHam) { "1" } else { "0" }
    Write-Host "[BUILD_QNX] Building QNX SDP 8.0 targets for ARCH=$Arch (ENABLE_HAM=$hamFlag)..."

    & $makeExe "ARCH=$Arch" common
    if ($LASTEXITCODE -ne 0) {
        Write-FailLoud -Operation "build_common" -Detail "Root common library build failed with code $LASTEXITCODE"
    }

    & $makeExe -C "src/central" "ARCH=$Arch" "ENABLE_HAM=$hamFlag" all
    if ($LASTEXITCODE -ne 0) {
        Write-FailLoud -Operation "build_central_sovereign" -Detail "central_sovereign build failed with code $LASTEXITCODE"
    }

    & $makeExe -C "src/critical_cell" "ARCH=$Arch" "ENABLE_HAM=$hamFlag" all
    if ($LASTEXITCODE -ne 0) {
        Write-FailLoud -Operation "build_critical_cell" -Detail "critical_cell build failed with code $LASTEXITCODE"
    }

    $expectedBinaries = @(
        (Join-Path $WorkspaceRoot "build\qnx\$Arch\central_sovereign"),
        (Join-Path $WorkspaceRoot "build\qnx\$Arch\critical_cell")
    )

    foreach ($binPath in $expectedBinaries) {
        if (-not (Test-Path -LiteralPath $binPath)) {
            Write-FailLoud -Operation "verify_elf_exists" -Detail "Expected output binary missing: $binPath"
        }
        $bytes = [System.IO.File]::ReadAllBytes($binPath)
        if ($bytes.Length -lt 16 -or $bytes[0] -ne 0x7F -or $bytes[1] -ne 0x45 -or $bytes[2] -ne 0x4C -or $bytes[3] -ne 0x46) {
            Write-FailLoud -Operation "verify_elf_magic" -Detail "Output binary is not a valid QNX ELF executable: $binPath"
        }
        Write-Host "[BUILD_QNX] [PASS] Verified QNX ELF binary: $binPath ($($bytes.Length) bytes)"
    }

    Write-Host "[BUILD_QNX] Build completed successfully for QNX SDP 8.0 ($Arch)."
}
finally {
    # Restore caller PATH entries alongside QNX SDP 8.0 PATH so interactive PowerShell
    # retains both QNX toolchain (qcc) and host Python after build_qnx.ps1 completes.
    $env:PATH = "$postSdpPath;$callerOriginalPath"
    Pop-Location
}
