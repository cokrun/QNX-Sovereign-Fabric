# scripts/deploy_and_verify.ps1
<#
.SYNOPSIS
    Deploys compiled QNX 8.0 sovereign binaries, Python cognitive micro-agents, and
    domain profiles via SCP/SSH to a running QNX 8.0 target, launches Zones 0, 1, and 2-3,
    and captures live pidin polarization and /dev/sovereign/fabric verification evidence.
#>
[CmdletBinding()]
param(
    [string]$TargetHost = "127.0.0.1",

    [int]$SshPort = 2222,

    [string]$TargetUser = "root",

    [ValidateSet("x86_64", "aarch64")]
    [string]$Arch = "x86_64",

    [string]$Profile = "profiles/robotics_medical.json",

    [string]$RemoteDir = "/tmp/sovereign"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$WorkspaceRoot = Split-Path -Parent $PSScriptRoot

function Write-FailLoud {
    param(
        [string]$Operation,
        [string]$Detail
    )
    [Console]::Error.WriteLine("[FAIL_LOUD] component=deploy_and_verify op=$Operation detail=`"$Detail`"")
    exit 1
}

foreach ($tool in @("ssh", "scp")) {
    if ($null -eq (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-FailLoud -Operation "locate_$tool" -Detail "OpenSSH '$tool' client not found in PATH"
    }
}

$centralBin  = Join-Path $WorkspaceRoot "build\qnx\$Arch\central_sovereign"
$criticalBin = Join-Path $WorkspaceRoot "build\qnx\$Arch\critical_cell"
$cogFiles    = @(
    (Join-Path $WorkspaceRoot "src\cognitive\qnx_bridge.py"),
    (Join-Path $WorkspaceRoot "src\cognitive\open_variable_engine.py"),
    (Join-Path $WorkspaceRoot "src\cognitive\observer_agent.py"),
    (Join-Path $WorkspaceRoot "src\cognitive\synthesizer_agent.py"),
    (Join-Path $WorkspaceRoot "src\cognitive\auditor_agent.py"),
    (Join-Path $WorkspaceRoot "src\cognitive\run_cognitive_cell.py")
)
$profFiles   = @(
    (Join-Path $WorkspaceRoot "profiles\open_variables.json"),
    (Join-Path $WorkspaceRoot "profiles\robotics_medical.json"),
    (Join-Path $WorkspaceRoot "profiles\sdv_mobility.json")
)

foreach ($reqFile in (@($centralBin, $criticalBin) + $cogFiles + $profFiles)) {
    if (-not (Test-Path -LiteralPath $reqFile)) {
        Write-FailLoud `
            -Operation "verify_local_artifact" `
            -Detail "Required deployment artifact missing: '$reqFile'. Run .\scripts\build_qnx.ps1 -Arch $Arch first"
    }
}

$sshCommonOpts = @(
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=no",
    "-o", "MACs=hmac-sha2-256",
    "-o", "ConnectTimeout=10"
)
$defaultIdent = Join-Path $env:USERPROFILE ".ssh\id_ed25519"
if (Test-Path -LiteralPath $defaultIdent) {
    $sshCommonOpts += @("-i", $defaultIdent)
}
& ssh-keygen -R "[${TargetHost}]:${SshPort}" 2>$null | Out-Null
$remoteTarget = "${TargetUser}@${TargetHost}"
$profileLeaf  = Split-Path -Leaf $Profile

Write-Host "[DEPLOY] Preparing $RemoteDir hierarchy on $remoteTarget (port $SshPort)..."
& ssh @sshCommonOpts -p $SshPort $remoteTarget `
    "slay -9 central_sovereign critical_cell python3 2>/dev/null || true; rm -f $RemoteDir/lib/libsqlite3.so.1; mkdir -p $RemoteDir/bin $RemoteDir/cognitive $RemoteDir/profiles $RemoteDir/lib"
if ($LASTEXITCODE -ne 0) {
    Write-FailLoud -Operation "ssh_prepare_dirs" -Detail "SSH connection to ${remoteTarget}:${SshPort} failed"
}

$qnxArchDir = if ($Arch -eq "aarch64") { "aarch64le" } else { "x86_64" }
$sqliteLibCandidates = @(@(
    $(if ($env:QNX_TARGET) { Join-Path $env:QNX_TARGET "$qnxArchDir\usr\lib\libsqlite3-noicu.so.1" }),
    "C:\QNX\qnx800\target\qnx\$qnxArchDir\usr\lib\libsqlite3-noicu.so.1",
    "C:\QNX\target\qnx\$qnxArchDir\usr\lib\libsqlite3-noicu.so.1"
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) })
if ($sqliteLibCandidates.Count -gt 0) {
    Write-Host "[DEPLOY] Uploading QNX 8.0 native libsqlite3 runtime ($($sqliteLibCandidates[0]))..."
    & scp @sshCommonOpts -P $SshPort $sqliteLibCandidates[0] "${remoteTarget}:${RemoteDir}/lib/libsqlite3.so.1"
    if ($LASTEXITCODE -ne 0) {
        Write-FailLoud -Operation "scp_libsqlite3" -Detail "Failed to upload libsqlite3.so.1 via SCP"
    }
}

Write-Host "[DEPLOY] Uploading Zone 0 & Zone 1 QNX 8.0 ELF binaries..."
& scp @sshCommonOpts -P $SshPort $centralBin $criticalBin "${remoteTarget}:${RemoteDir}/bin/"
if ($LASTEXITCODE -ne 0) {
    Write-FailLoud -Operation "scp_binaries" -Detail "Failed to upload ELF binaries via SCP"
}

Write-Host "[DEPLOY] Uploading Zone 2-3 Python cognitive micro-agents..."
& scp @sshCommonOpts -P $SshPort @cogFiles "${remoteTarget}:${RemoteDir}/cognitive/"
if ($LASTEXITCODE -ne 0) {
    Write-FailLoud -Operation "scp_cognitive" -Detail "Failed to upload cognitive Python files via SCP"
}

Write-Host "[DEPLOY] Uploading domain profiles..."
& scp @sshCommonOpts -P $SshPort @profFiles "${remoteTarget}:${RemoteDir}/profiles/"
if ($LASTEXITCODE -ne 0) {
    Write-FailLoud -Operation "scp_profiles" -Detail "Failed to upload domain JSON profiles via SCP"
}

$launchAndVerifyScript = @"
set -e
export PATH=/proc/boot:/system/bin:/bin:/usr/bin:/sbin:/usr/sbin:`$PATH
export LD_LIBRARY_PATH=$RemoteDir/lib:/proc/boot:/lib:/usr/lib:/lib/dll:/system/lib:/system/lib/dll:`$LD_LIBRARY_PATH

chmod +x $RemoteDir/bin/central_sovereign $RemoteDir/bin/critical_cell

if command -v ham >/dev/null 2>&1; then
    pidin | grep -q '\bham\b' || ham </dev/null >/dev/null 2>&1
fi

$RemoteDir/bin/central_sovereign </dev/null > $RemoteDir/central.log 2>&1 &
sleep 1

$RemoteDir/bin/critical_cell </dev/null > $RemoteDir/critical.log 2>&1 &
sleep 1

if command -v python3 >/dev/null 2>&1; then
    LD_PRELOAD=libz.so.2 python3 $RemoteDir/cognitive/run_cognitive_cell.py \
        --profile $RemoteDir/profiles/$profileLeaf \
        </dev/null > $RemoteDir/cognitive.log 2>&1 &
    sleep 4
else
    echo "[INFO] python3 binary not installed on guest image; Zone 0 and Zone 1 running with Cognitive Cell in OFFLINE_STANDBY"
fi

echo "=== QNX 8.0 KERNEL & POLARIZED THREAD VERIFICATION (pidin) ==="
uname -a
pidin -F "%a %b %N %p %J" | grep -E "PID|central_sovereign|critical_cell|python3" || pidin | grep -E "pid|central_sovereign|critical_cell|python" || true

echo ""
echo "=== LIVE /dev/sovereign/fabric TELEMETRY ==="
cat /dev/sovereign/fabric

echo ""
echo "=== LIVE /dev/sovereign/plant TELEMETRY ==="
cat /dev/sovereign/plant
"@

$normalizedScript = $launchAndVerifyScript -replace "`r`n", "`n"
Write-Host "[DEPLOY] Launching polarized zones and capturing live QNX 8.0 telemetry..."
& ssh @sshCommonOpts -p $SshPort $remoteTarget $normalizedScript
if ($LASTEXITCODE -ne 0) {
    Write-FailLoud -Operation "ssh_launch_verify" -Detail "Remote launch and verification sequence returned exit code $LASTEXITCODE"
}

Write-Host "[DEPLOY] Deployment and live QNX 8.0 verification succeeded."
