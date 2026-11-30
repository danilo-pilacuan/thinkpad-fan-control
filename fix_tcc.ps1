# fix_tcc.ps1 - Baja el offset TCC que impone la BIOS si es demasiado alto.
#
# Lenovo ThinkPad E590 (y similares): la BIOS flasheada pone TccActivationOffset=35,
# dejando el techo termico en TjMax-35 = 65C y matando el rendimiento sostenido.
# Este script lo baja a 15 (techo 85C). Se ejecuta en cada inicio de sesion, elevado,
# y es idempotente: solo escribe si el offset es mayor y el registro no esta bloqueado.
#
# Uso: powershell -ExecutionPolicy Bypass -File fix_tcc.ps1 [-Target 15]

param([int]$Target = 15)

$log = Join-Path $PSScriptRoot "fix_tcc.log"
function Log($m) { Add-Content -Path $log -Value ("{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) }

# target persistente: la GUI puede fijarlo en fix_tcc_target.txt
$tgtFile = Join-Path $PSScriptRoot "fix_tcc_target.txt"
if (Test-Path $tgtFile) {
    try {
        $t = [int]((Get-Content $tgtFile -Raw).Trim())
        if ($t -ge 0 -and $t -le 63) { $Target = $t }
    } catch {}
}
Log("target de inicio: $Target" + $(if (Test-Path $tgtFile) {' (fix_tcc_target.txt)'} else {' (defecto)'}))

try {
    # --- asegurar el driver WinRing0-compatible (LibreHardwareMonitor.sys) ---
    $sys = Join-Path $PSScriptRoot "LibreHardwareMonitor.sys"
    if (-not (Test-Path $sys)) { $sys = "C:\Users\danil\tpcc-fix\LibreHardwareMonitor.sys" }
    $svc = 'R0LibreHardwareMonitor'
    $state = (Get-Service $svc -ErrorAction SilentlyContinue).Status
    if ($state -ne 'Running') {
        if (-not (Get-Service $svc -ErrorAction SilentlyContinue)) {
            sc.exe create $svc type= kernel start= demand binPath= "$sys" | Out-Null
        }
        sc.exe start $svc | Out-Null
        Start-Sleep 1
    }

    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class Ring0 {
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern IntPtr CreateFileW([MarshalAs(UnmanagedType.LPWStr)] string name,
        uint access, uint share, IntPtr sec, uint disp, uint flags, IntPtr tmpl);
    [DllImport("kernel32.dll", SetLastError=true)]
    public static extern bool DeviceIoControl(IntPtr h, uint code, byte[] inBuf, uint inSize,
        byte[] outBuf, uint outSize, out uint ret, IntPtr ov);
    [DllImport("kernel32.dll")]
    public static extern bool CloseHandle(IntPtr h);
}
"@

    $h = [Ring0]::CreateFileW("\\.\WinRing0_1_2_0", [uint32]3758096384, 0, [IntPtr]::Zero, 3, 0, [IntPtr]::Zero)
    if ($h -eq [IntPtr](-1) -or $h -eq [IntPtr]::Zero) { Log("device open failed: $([Runtime.InteropServices.Marshal]::GetLastWin32Error())"); exit 1 }

    function Read-Msr([uint32]$addr) {
        $out = New-Object byte[] 8; $ret = [uint32]0
        $inb = [BitConverter]::GetBytes($addr)
        $ok = [Ring0]::DeviceIoControl($h, [uint32]2621448324, $inb, 4, $out, 8, [ref]$ret, [IntPtr]::Zero)
        if (-not $ok) { return $null }
        [BitConverter]::ToUInt64($out, 0)
    }
    function Write-Msr([uint32]$addr, [uint64]$val) {
        $ret = [uint32]0
        $inb = New-Object byte[] 12
        [BitConverter]::GetBytes($addr).CopyTo($inb, 0)
        [BitConverter]::GetBytes($val).CopyTo($inb, 4)
        [Ring0]::DeviceIoControl($h, [uint32]2621448328, $inb, 12, $null, 0, [ref]$ret, [IntPtr]::Zero)
    }

    $v = Read-Msr 0x1A2   # MSR_TEMPERATURE_TARGET
    if ($null -eq $v) { Log("rdmsr failed"); exit 1 }
    $tjmax = ($v -shr 16) -band 0xFF
    $off   = ($v -shr 24) -band 0x3F
    $lock  = ($v -shr 31) -band 1
    Log("read: TjMax=$tjmax offset=$off lock=$lock ceiling=$($tjmax-$off)C")

    if ($lock -eq 1) {
        Log("offset locked by firmware; not writing")
    } elseif ($off -gt $Target) {
        $newv = ($v -band (-bnot ([uint64]0x3F -shl 24))) -bor ([uint64]$Target -shl 24)
        Write-Msr 0x1A2 $newv | Out-Null
        $v2 = Read-Msr 0x1A2
        $off2 = ($v2 -shr 24) -band 0x3F
        Log("write -> offset=$off2 ceiling=$((($v2 -shr 16) -band 0xFF) - $off2)C " + $(if ($off2 -eq $Target) {'OK'} else {'FAILED'}))
    } else {
        Log("offset already <= $Target; nothing to do")
    }

    [Ring0]::CloseHandle($h) | Out-Null
} catch {
    Log("EXCEPTION: $_")
}
