<#
Make a "Diva Video Player" shortcut on the desktop that runs the app from this
source folder (no console window). Run once: .\tools\make_shortcut.ps1
#>
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "No .venv found: run .\tools\dev.ps1 setup first." }
$desktop = [Environment]::GetFolderPath('Desktop')
$link = Join-Path $desktop 'Diva Video Player.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '"' + (Join-Path $root 'tools\diva.pyw') + '"'
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = (Join-Path $root 'packaging\windows\mosaicplayer.ico') + ',0'
$shortcut.Description = 'Diva Video Player (from source)'
$shortcut.Save()
Write-Output "Shortcut: $link"
