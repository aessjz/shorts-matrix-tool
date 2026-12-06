Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
Set ws = CreateObject("WScript.Shell")
ws.Run "cmd /c cd /d """ & dir & """ && python app.py > data\server.log 2>&1", 0, False
WScript.Sleep 2500
ws.Run "http://127.0.0.1:8787", 1, False
