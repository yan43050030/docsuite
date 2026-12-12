' Sunny pet installer - silent, no console window.
' Copies run-pet.vbs into the Startup folder as sunny-pet.vbs,
' removes the old sunny-pet.bat startup entry if present,
' then launches the pet right away.
Dim sh, fso, startup, src, dst, old
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
startup = sh.SpecialFolders("Startup")
src = fso.BuildPath(fso.GetParentFolderName(WScript.ScriptFullName), "run-pet.vbs")
dst = fso.BuildPath(startup, "sunny-pet.vbs")
old = fso.BuildPath(startup, "sunny-pet.bat")
If fso.FileExists(old) Then fso.DeleteFile old, True
fso.CopyFile src, dst, True
sh.Run "wscript.exe """ & src & """", 0, False
MsgBox "Sunny desktop pet installed. It will start automatically at logon.", vbInformation, "Sunny Pet"
