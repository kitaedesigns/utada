<#
Fetch what Smooth motion (mosaicplayer/smooth.py, docs/SMOOTH-MOTION.md) needs, SHA-256 checked:

- VapourSynth R82's Python wheel, installed into the app's own .venv: its vsscript.dll joins
  the Python already running in the app (libmpv loads it in-process), so the process keeps
  one Python. (A separate Python inside the process would clash over python3.dll.)
- The VapourSynth-RIFE-ncnn-Vulkan plugin r9_mod_v33 (MIT) and its rife-v4.6 model, into
  vendor\rife (the plugin finds models\ next to itself).

vendor\ is not committed. Run from anywhere: tools\get_smooth.ps1
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$vsDir = Join-Path $root 'vendor\vapoursynth\wheel'
$rifeDir = Join-Path $root 'vendor\rife'
$modelDir = Join-Path $rifeDir 'models\rife-v4.6_ensembleFalse'

$files = @(
    @{ Url = 'https://github.com/vapoursynth/vapoursynth/releases/download/R82/VapourSynth64-Portable-R82.zip'
       Out = Join-Path $root 'vendor\vapoursynth\VapourSynth64-Portable-R82.zip'; Sha = '' },
    @{ Url = 'https://github.com/styler00dollar/VapourSynth-RIFE-ncnn-Vulkan/releases/download/r9_mod_v33/librife_windows_x86-64.dll'
       Out = Join-Path $rifeDir 'librife_windows_x86-64.dll'; Sha = '36A25B471BE88E6F915320C818022DC8657DD9BEAC22A8C3158BD7F4260CC410' },
    @{ Url = 'https://raw.githubusercontent.com/styler00dollar/VapourSynth-RIFE-ncnn-Vulkan/master/models/rife-v4.6_ensembleFalse/flownet.bin'
       Out = Join-Path $modelDir 'flownet.bin'; Sha = '03393CF14FE6D0AF015D24D93BAE1E5925F2828CB3B6555300A132643C617AA5' },
    @{ Url = 'https://raw.githubusercontent.com/styler00dollar/VapourSynth-RIFE-ncnn-Vulkan/master/models/rife-v4.6_ensembleFalse/flownet.param'
       Out = Join-Path $modelDir 'flownet.param'; Sha = 'AE9B08AF43FBA97E27AA2C40C04C35B1A75F637B2D2B01A941FA94361AB25CBD' },
    @{ Url = 'https://raw.githubusercontent.com/styler00dollar/VapourSynth-RIFE-ncnn-Vulkan/master/LICENSE'
       Out = Join-Path $rifeDir 'LICENSE'; Sha = '' }
)
$wheel = Join-Path $vsDir 'vapoursynth-82-cp312-abi3-win_amd64.whl'
$wheelSha = 'DBDE9930D4E85DE4EB220E05A0314EDB7469B9016C5C58A279844B90DA4A32B1'

New-Item -ItemType Directory -Force $vsDir, $modelDir | Out-Null
$ProgressPreference = 'SilentlyContinue'
foreach ($f in $files) {
    if ($f.Out -like '*Portable*' -and (Test-Path $wheel)) { continue }  # only needed for the wheel
    if (-not (Test-Path $f.Out)) { Invoke-WebRequest $f.Url -OutFile $f.Out }
    if ($f.Sha -and (Get-FileHash $f.Out -Algorithm SHA256).Hash -ne $f.Sha) {
        Remove-Item $f.Out; throw "Checksum mismatch: $($f.Out)"
    }
}
if (-not (Test-Path $wheel)) {
    $zip = Join-Path $root 'vendor\vapoursynth\VapourSynth64-Portable-R82.zip'
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $entry = $archive.Entries | Where-Object { $_.Name -like 'VapourSynth-82-*.whl' } | Select-Object -First 1
        [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $wheel, $true)
    } finally { $archive.Dispose() }
    Remove-Item $zip
}
if ((Get-FileHash $wheel -Algorithm SHA256).Hash -ne $wheelSha) { Remove-Item $wheel; throw 'Checksum mismatch: VapourSynth wheel' }
& $python -m pip install --no-warn-script-location $wheel
if ($LASTEXITCODE -ne 0) { throw 'pip install of the VapourSynth wheel failed' }
# Tell VapourSynth's vsscript.dll which Python to use (%APPDATA%\vapoursynth\vapoursynth.toml);
# without it libmpv's filter fails and mpv plays on without it. (The app also does this.)
& $python -m vapoursynth config
"Smooth motion ready: VapourSynth in .venv, RIFE in $rifeDir"
