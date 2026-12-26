$WshShell = New-Object -ComObject WScript.Shell
$DesktopPath = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $DesktopPath "Sona.lnk"
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = "`"C:\Users\nubik\.gemini\antigravity\scratch\sona\start_sona.vbs`""
$Shortcut.WorkingDirectory = "C:\Users\nubik\.gemini\antigravity\scratch\sona"
$Shortcut.IconLocation = "C:\Users\nubik\.gemini\antigravity\scratch\sona\sona.ico, 0"
$Shortcut.Description = "Sona Music Player"
$Shortcut.Save()

# Notify Windows Explorer to refresh Desktop icon immediately
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class ShellNotify {
    [DllImport("shell32.dll")]
    public static extern void SHChangeNotify(int wEventId, int uFlags, IntPtr dwItem1, IntPtr dwItem2);
}
"@
[ShellNotify]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
Write-Output "Updated shortcut at: $ShortcutPath"
