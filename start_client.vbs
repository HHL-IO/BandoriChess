' Double-click to launch Bandori Chess desktop control panel without a console.
Option Explicit
Dim fso, shell, root, pyw, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)

If fso.FileExists(root & "\.venv\Scripts\pythonw.exe") Then
  pyw = root & "\.venv\Scripts\pythonw.exe"
Else
  MsgBox "Python venv not found. Create .venv and install requirements.txt first.", 16, "Bandori Chess"
  WScript.Quit 1
End If

shell.CurrentDirectory = root
shell.Environment("PROCESS")("PYTHONUTF8") = "1"
cmd = """" & pyw & """ -B -X utf8 -m client"
shell.Run cmd, 0, False