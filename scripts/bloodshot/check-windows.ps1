# .\check-windows.ps1 [-Folder unpacked] [-Reference linux]
# Windows PowerShell 5.1 converts redirected output to text. Read the pipe as bytes.
param([string]$Folder = '.', [string]$Reference)
$ErrorActionPreference = 'Stop'
$program = if ($env:OS -eq 'Windows_NT') { 'film.exe' } else { 'film' }
if (!$PSBoundParameters.ContainsKey('Folder') -and !(Test-Path -LiteralPath "./$program")) {
    $Folder = $PSScriptRoot
}
$Folder = (Resolve-Path -LiteralPath $Folder).ProviderPath
$film = Join-Path $Folder $program
if ($Reference) {
    $Reference = (Resolve-Path -LiteralPath $Reference).ProviderPath
    if ($Reference -eq $Folder) { throw 'The Linux pictures need a separate folder.' }
}

# Check millions of numbers with the C# compiler built into PowerShell.
if (!('BloodshotCheck' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.IO;
public static class BloodshotCheck {
    const int Pixels = 320 * 180, Frames = 12;
    public const int Size = 4 + Frames * Pixels * 16;

    static float[] Read(byte[] bytes) {
        if (bytes.Length != Size) throw new Exception("The film returned the wrong number of bytes.");
        if (System.Text.Encoding.ASCII.GetString(bytes, 0, 4) != "cpu\n")
            throw new Exception("The film returned the wrong header.");
        var values = new float[Frames * Pixels * 4];
        Buffer.BlockCopy(bytes, 4, values, 0, Size - 4);
        return values;
    }

    public static void Check(byte[] bytes, string reference) {
        var actual = Read(bytes);
        var expected = String.IsNullOrEmpty(reference) ? null : Read(File.ReadAllBytes(reference));
        int i = 0;
        for (int frame = 1; frame <= Frames; frame++) {
            bool clear = false, solid = false, edge = false;
            var error = new double[4];
            for (int p = 0; p < Pixels; p++) {
                for (int c = 0; c < 4; c++, i++) {
                    float value = actual[i];
                    if (Single.IsNaN(value) || Single.IsInfinity(value))
                        throw new Exception("Frame " + frame + " contains a value that is not finite.");
                    if (expected != null) error[c] += Math.Abs((double)value - expected[i]);
                    if (c != 3) continue;
                    if (value < 0 || value > 1) throw new Exception("Frame " + frame + " has an invalid mask.");
                    clear |= value == 0;
                    solid |= value == 1;
                    edge |= value > 0 && value < 1;
                }
            }
            if (!clear || !solid || !edge) throw new Exception("Frame " + frame + " lacks a usable mask.");
            for (int c = 0; c < 4; c++)
                if (!(error[c] / Pixels <= (c == 3 ? 0.0001 : 0.001)))
                    throw new Exception("Frame " + frame + " differs from Linux in channel " +
                                        "RGBA"[c] + " by " + error[c] / Pixels + " on average.");
        }
    }
}
'@
}

function Test-BloodshotScene([string]$Scene, [string]$Numbers) {
    $start = [Diagnostics.ProcessStartInfo]::new($film, "--backend cpu --params-json $Numbers")
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $process = [Diagnostics.Process]::Start($start)
    $stream = [IO.MemoryStream]::new([byte[]]::new([BloodshotCheck]::Size + 1))
    try {
        $stream.SetLength(0)
        $copy = $process.StandardOutput.BaseStream.CopyToAsync($stream)
        if (!$copy.Wait(300000) -or !$process.WaitForExit(5000)) { throw "The $Scene scene timed out." }
        $timer.Stop()
        if ($process.ExitCode -ne 0) { throw "The $Scene scene exited with code $($process.ExitCode)." }
        $bytes = $stream.ToArray()
        $stream.Position = 0
        $hash = (Get-FileHash -InputStream $stream -Algorithm SHA256).Hash
    } finally {
        if (!$process.HasExited) { $process.Kill() }
        $process.Dispose()
        $stream.Dispose()
    }
    $baseline = if ($Reference) { Join-Path $Reference "$Scene.bin" }
    [BloodshotCheck]::Check($bytes, $baseline)
    $path = Join-Path $Folder "$Scene.bin"
    if (Test-Path -LiteralPath $path) {
        "The existing $Scene.bin was kept. The hash below is for the new pictures."
    } else {
        $output = [IO.File]::Open($path, [IO.FileMode]::CreateNew)
        try { $output.Write($bytes, 0, $bytes.Length) } finally { $output.Dispose() }
    }
    "$Scene rendered $($bytes.Length) bytes in $($timer.Elapsed.TotalSeconds) seconds. SHA256 $($hash.ToLowerInvariant())"
}

Test-BloodshotScene layers '[320,180,12,0.45,16764792,14018029,3957390]'
Test-BloodshotScene orbit '[320,180,12,10735359,13296383,15070207]'
