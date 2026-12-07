; Vorbix Clipper installer hooks (Tauri NSIS).
; After installing, ask once whether to set up the free local AI. The answer goes to local_ai.txt in the app's
; config folder; the app reads it on first launch and, on yes, downloads Ollama and a model with a progress bar
; (desktop/src-tauri/src/main.rs, engine/localai.py). Silent installs and later updates don't ask again.

!macro NSIS_HOOK_POSTINSTALL
  IfSilent vx_ai_done
  IfFileExists "$APPDATA\com.vorbixstudios.clipper\local_ai_asked" vx_ai_done
  CreateDirectory "$APPDATA\com.vorbixstudios.clipper"
  MessageBox MB_YESNO|MB_ICONQUESTION "Also set up free local AI?$\r$\n$\r$\nVorbix Clipper can use an AI model that runs on your own computer to grade clips and write their titles, captions and hashtags. Nothing is sent online and there's no account or key.$\r$\n$\r$\nIt downloads about 3.6 GB the first time you open the app. You can change this any time in Settings." IDYES vx_ai_yes
  FileOpen $0 "$APPDATA\com.vorbixstudios.clipper\local_ai.txt" w
  FileWrite $0 "no"
  FileClose $0
  Goto vx_ai_mark
  vx_ai_yes:
  FileOpen $0 "$APPDATA\com.vorbixstudios.clipper\local_ai.txt" w
  FileWrite $0 "yes"
  FileClose $0
  vx_ai_mark:
  FileOpen $0 "$APPDATA\com.vorbixstudios.clipper\local_ai_asked" w
  FileClose $0
  vx_ai_done:
!macroend
