' Sunny pet silent launcher - no console window.
Dim sh, fso, pyw
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
pyw = "C:\Python314\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"
sh.Run """" & pyw & """ ""D:\sunny\pet\sunny-pet.py""", 0, False
