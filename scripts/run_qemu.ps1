# scripts/run_qemu.ps1
<#
.SYNOPSIS
    Launches a 4-vCPU QNX 8.0 Target Image in QEMU (qemu-system-x86_64) booting directly
    from disk (QNX v1.2d Boot Loader) with multi-threaded 4-core TCG on Windows (KVM on Linux),
    serial console output, and SSH host port forwarding (tcp::2222-:22).
#>
[CmdletBinding()]
param(
    [string]$ImagePath = $env:QNX_QEMU_IMAGE,

    [string]$SdpPath = "C:\QNX",

    [string]$QemuBin = "qemu-system-x86_64",

    [int]$SmpCores = 4,

    [int]$MemoryMb = 2048,

    [int]$SshPort = 2222,

    [ValidateSet("auto", "tcg", "kvm", "whpx")]
    [string]$Accel = "auto",

    [switch]$Headless,

    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-FailLoud {
    param(
        [string]$Operation,
        [string]$Detail
    )
    [Console]::Error.WriteLine("[FAIL_LOUD] component=run_qemu op=$Operation detail=`"$Detail`"")
    exit 1
}

function Find-DefaultQnxTargetImage {
    param([string]$SearchRoot)

    if ([string]::IsNullOrWhiteSpace($SearchRoot) -or -not (Test-Path -LiteralPath $SearchRoot)) {
        return $null
    }

    $discovered = Get-ChildItem -Path $SearchRoot -Recurse -File -Include "*.vmdk", "*.qcow2", "*.img" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.FullName -notlike "*\QNX Software Center\*" -and
            $_.FullName -notlike "*\host\common\mkqnximage\*"
        } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1

    if ($null -ne $discovered) {
        return $discovered.FullName
    }
    return $null
}

if ($SmpCores -lt 4) {
    Write-FailLoud `
        -Operation "validate_smp_cores" `
        -Detail "Law 5 Hardware Polarization requires at least 4 vCPUs (Core 0 Central, Core 1 Critical, Cores 2-3 Cognitive); got SmpCores=$SmpCores"
}

if ([string]::IsNullOrWhiteSpace($ImagePath)) {
    $autoImg = Find-DefaultQnxTargetImage -SearchRoot $SdpPath
    if ($null -ne $autoImg) {
        $ImagePath = $autoImg
        Write-Host "[RUN_QEMU] Auto-discovered QNX 8.0 target image under ${SdpPath}: $ImagePath"
    } else {
        Write-FailLoud `
            -Operation "validate_image_path" `
            -Detail "No .vmdk, .qcow2, or .img QNX 8.0 target image found under '$SdpPath'. Pass -ImagePath C:\QNX\images\output\disk-qemu.vmdk or set QNX_QEMU_IMAGE"
    }
}

if (-not (Test-Path -LiteralPath $ImagePath)) {
    Write-FailLoud `
        -Operation "verify_image_exists" `
        -Detail "QNX 8.0 target disk image not found at '$ImagePath'"
}

$qemuCmd = Get-Command $QemuBin -ErrorAction SilentlyContinue
if ($null -eq $qemuCmd) {
    $winDefaultQemu = "C:\Program Files\qemu\qemu-system-x86_64.exe"
    if (Test-Path -LiteralPath $winDefaultQemu) {
        $QemuBin = $winDefaultQemu
    } else {
        Write-FailLoud `
            -Operation "locate_qemu" `
            -Detail "Could not find '$QemuBin' in PATH or 'C:\Program Files\qemu\'"
    }
} else {
    $QemuBin = $qemuCmd.Source
}

$resolvedAccel = $Accel
if ($Accel -eq "auto") {
    $accelHelp = & $QemuBin -accel help 2>&1 | Out-String
    if ($accelHelp -match "\bkvm\b") {
        $resolvedAccel = "kvm"
    } else {
        # Default to deterministic multi-threaded TCG on Windows/macOS because WHPX stalls
        # during QNX v1.2d Boot Loader / startup-x86 real-to-long-mode transition.
        $resolvedAccel = "tcg"
    }
}

$accelArg = switch ($resolvedAccel) {
    "tcg"  { "tcg,thread=multi" }
    "whpx" { "whpx,kernel-irqchip=off" }
    default { $resolvedAccel }
}
$cpuModel = if ($resolvedAccel -eq "kvm") { "host" } elseif ($resolvedAccel -eq "whpx") { "qemu64" } else { "max" }

$ext = [System.IO.Path]::GetExtension($ImagePath).ToLowerInvariant()
$driveFormat = switch ($ext) {
    ".qcow2" { "qcow2" }
    ".vmdk"  { "vmdk" }
    default  { "raw" }
}

# Boot directly from partitioned QNX disk (Intel PIIX3 IDE for devb-eide on .vmdk/.img)
$machineType = if ($ext -eq ".vmdk") { "pc" } else { "pc" }
$driveIf     = "ide"

$qemuArgs = @(
    "-machine", $machineType,
    "-accel", $accelArg,
    "-cpu", $cpuModel,
    "-smp", "cores=$SmpCores,threads=1,sockets=1",
    "-m", "${MemoryMb}M",
    "-boot", "order=c",
    "-drive", "file=$ImagePath,if=$driveIf,format=$driveFormat,id=drv0",
    "-netdev", "user,id=qnxnet0,hostfwd=tcp::${SshPort}-:22",
    "-device", "virtio-net-pci,netdev=qnxnet0,romfile=,csum=off,guest_csum=off,gso=off,guest_tso4=off,guest_tso6=off,guest_ecn=off,guest_ufo=off"
)

if ($Headless) {
    $qemuArgs += @("-nographic", "-serial", "mon:stdio")
} else {
    $qemuArgs += @("-serial", "stdio")
}

Write-Host "=============================================================================="
Write-Host "QNX 8.0 4-vCPU POLARIZED QEMU LAUNCHER"
Write-Host "  QEMU Binary : $QemuBin"
Write-Host "  SDP Root    : $SdpPath"
Write-Host "  Target Image: $ImagePath ($driveFormat, if=$driveIf, direct MBR boot)"
Write-Host "  Topology    : $SmpCores vCPUs (Core 0: Central | Core 1: Critical | Cores 2-3: Cognitive)"
Write-Host "  Accelerator : $accelArg"
Write-Host "  SSH Forward : tcp://127.0.0.1:$SshPort -> guest:22"
Write-Host "=============================================================================="

if ($DryRun) {
    Write-Host "[RUN_QEMU] DryRun Command: `"$QemuBin`" $($qemuArgs -join ' ')"
    exit 0
}

& $QemuBin @qemuArgs
if ($LASTEXITCODE -ne 0) {
    Write-FailLoud -Operation "qemu_exec" -Detail "QEMU exited with non-zero status code $LASTEXITCODE"
}
