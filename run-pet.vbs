' Sunny pet silent launcher + watchdog (v3.2).
' Launches sunny-pet.py hidden (no console window). If the pet
' exits abnormally (exit code <> 0), it is restarted after 10 s,
' up to 3 consecutive failures; then the watchdog gives up and
' leaves a note in pet-watchdog.log. A clean exit (code 0, e.g.
' the user closed the pet) is never restarted.
' Optional args (used by tests only):
'   run-pet.vbs <script-path> <log-path>
Dim sh, fso, pyw, target, logf, fails, code
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
pyw = "C:\Python314\pythonw.exe"
If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"
target = "D:\sunny\pet\sunny-pet.py"
logf = "D:\sunny\pet\pet-watchdog.log"
If WScript.Arguments.Count >= 1 Then target = WScript.Arguments(0)
If WScript.Arguments.Count >= 2 Then logf = WScript.Arguments(1)
fails = 0
Do
  code = sh.Run("""" & pyw & """ """ & target & """", 0, True)
  If code = 0 Then Exit Do
  fails = fails + 1
  LogLine "pet exited code=" & code & " consecutive_fail=" & fails
  If fails >= 3 Then
    LogLine "watchdog giving up after 3 consecutive failures"
    Exit Do
  End If
  WScript.Sleep 10000
Loop

Sub LogLine(m)
  Dim f
  Set f = fso.OpenTextFile(logf, 8, True)
  f.WriteLine Now & " " & m
  f.Close
End Sub
