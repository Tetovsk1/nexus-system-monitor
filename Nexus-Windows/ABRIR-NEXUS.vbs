' Abre o Nexus Pulse com a engine Nexus.
' Duplo clique: nao abre janela de consola e nao define variaveis de ambiente.
Option Explicit
Dim fso, shell, here, scriptPath, pyw
Dim candidates, candidate

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

here = fso.GetParentFolderName(WScript.ScriptFullName)
scriptPath = fso.BuildPath(here, "NexusPulse.pyw")

' Procura pythonw.exe: instalacoes por utilizador, por maquina (Program Files)
' e por fim o PATH. Aceita Python 3.11 a 3.15.
candidates = Array( _
    "%LOCALAPPDATA%\Programs\Python\Python315\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe", _
    "%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe", _
    "%ProgramFiles%\Python315\pythonw.exe", _
    "%ProgramFiles%\Python314\pythonw.exe", _
    "%ProgramFiles%\Python313\pythonw.exe", _
    "%ProgramFiles%\Python312\pythonw.exe", _
    "%ProgramFiles%\Python311\pythonw.exe")

pyw = ""
For Each candidate In candidates
    candidate = shell.ExpandEnvironmentStrings(candidate)
    If fso.FileExists(candidate) Then
        pyw = candidate
        Exit For
    End If
Next

If pyw = "" Then
    pyw = "pythonw.exe"
End If

shell.CurrentDirectory = here
shell.Run """" & pyw & """ """ & scriptPath & """", 1, False
