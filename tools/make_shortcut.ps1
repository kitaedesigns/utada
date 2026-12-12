<#
Make "Diva Video Player" shortcuts on the desktop and in the Start menu that
run the app from this source folder (no console window), then try to pin it to
Start. Run once: .\tools\make_shortcut.ps1

Windows 10 lets programs add to the Start menu's app list but no longer lets
them pin: if the pin step can't, right-click Diva in the Start menu, Pin to Start.

The shortcut carries the app's icon and its taskbar ID ("Diva.VideoPlayer",
the same one mosaicplayer/__main__.py sets), so the running window shows the
Diva icon on the taskbar instead of Python's, and pinning it pins Diva.
#>
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "No .venv found: run .\tools\dev.ps1 setup first." }
$desktop = [Environment]::GetFolderPath('Desktop')
$programs = [Environment]::GetFolderPath('Programs')  # the Start menu's app list
$links = @((Join-Path $desktop 'Diva Video Player.lnk'), (Join-Path $programs 'Diva Video Player.lnk'))
$shell = New-Object -ComObject WScript.Shell
foreach ($link in $links) {
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '"' + (Join-Path $root 'tools\diva.pyw') + '"'
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = (Join-Path $root 'packaging\windows\mosaicplayer.ico') + ',0'
$shortcut.Description = 'Diva Video Player (from source)'
$shortcut.Save()
}

# Put the app's AppUserModelID on the shortcut (WScript.Shell can't).
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class DivaShortcut {
    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore {
        int GetCount(out uint count);
        int GetAt(uint index, out PropertyKey key);
        int GetValue(ref PropertyKey key, out PropVariant value);
        int SetValue(ref PropertyKey key, ref PropVariant value);
        int Commit();
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    public struct PropertyKey { public Guid fmtid; public uint pid; }

    [StructLayout(LayoutKind.Explicit)]
    public struct PropVariant {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr pointer;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHGetPropertyStoreFromParsingName(
        string path, IntPtr bindContext, int flags, ref Guid iid,
        [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);

    [DllImport("ole32.dll")]
    static extern int PropVariantClear(ref PropVariant value);

    public static void SetAppId(string link, string appId) {
        Guid iid = typeof(IPropertyStore).GUID;
        IPropertyStore store;
        SHGetPropertyStoreFromParsingName(link, IntPtr.Zero, 2 /* GPS_READWRITE */, ref iid,
                                          out store);
        PropertyKey key = new PropertyKey {
            fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
        PropVariant value = new PropVariant {
            vt = 31 /* VT_LPWSTR */, pointer = Marshal.StringToCoTaskMemUni(appId) };
        try {
            Marshal.ThrowExceptionForHR(store.SetValue(ref key, ref value));
            Marshal.ThrowExceptionForHR(store.Commit());
        } finally {
            PropVariantClear(ref value);
            Marshal.ReleaseComObject(store);
        }
    }
}
'@
foreach ($link in $links) {
    [DivaShortcut]::SetAppId($link, 'Diva.VideoPlayer')
    Write-Output "Shortcut: $link"
}

# Pin to Start, where Windows still offers the verb to scripts.
$item = (New-Object -ComObject Shell.Application).Namespace($programs).ParseName('Diva Video Player.lnk')
$pin = $item.Verbs() | Where-Object { ($_.Name -replace '&', '') -match '^Pin to Start' }
$pinned = $false
if ($pin) { try { $pin.DoIt(); $pinned = $true } catch { } }  # Windows 10 answers "access denied"
if ($pinned) { Write-Output 'Pinned to Start.' }
else { Write-Output 'In the Start menu app list. To pin it: Start, right-click Diva Video Player, Pin to Start.' }
