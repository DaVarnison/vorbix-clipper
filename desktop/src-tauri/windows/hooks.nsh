; Vorbix Clipper installer hooks (Tauri NSIS). Both questions are skipped on silent installs and in-app updates.
;
; 1. Where to keep files: videos, clips and the AI model can take tens of GB, so offer another folder (a bigger
;    drive). Asked unless a storage folder is already set and exists. The choice goes to data_dir.txt in the app's
;    config folder, which the app reads on start (desktop/src-tauri/src/main.rs); Settings > Storage can change it.
; 2. Free local AI: asked once. The answer goes to local_ai.txt; the app reads it on first launch and, on yes,
;    downloads Ollama and a model with a progress bar (engine/localai.py).

!define VX_CFG "$APPDATA\com.vorbixstudios.clipper"

!macro NSIS_HOOK_POSTINSTALL
  IfSilent vx_done
  CreateDirectory "${VX_CFG}"

  ; ---- 1. storage folder
  StrCpy $1 ""
  IfFileExists "${VX_CFG}\data_dir.txt" 0 vx_ask_storage
  ; data_dir.txt is UTF-16LE with a BOM (written here and by Settings) so any folder name survives
  FileOpen $0 "${VX_CFG}\data_dir.txt" r
  FileSeek $0 2 SET
  FileReadUTF16LE $0 $1
  FileClose $0
  ; strip a trailing newline
  StrCpy $2 $1 1 -1
  StrCmp $2 "$\n" 0 +2
  StrCpy $1 $1 -1
  StrCpy $2 $1 1 -1
  StrCmp $2 "$\r" 0 +2
  StrCpy $1 $1 -1
  StrCmp $1 "" vx_ask_storage
  IfFileExists "$1\*.*" vx_storage_done
  vx_ask_storage:
  MessageBox MB_YESNO|MB_ICONQUESTION "Where should Vorbix Clipper keep your videos, clips and AI model?$\r$\n$\r$\nThese can take tens of GB. The default folder is:$\r$\n$LOCALAPPDATA\com.vorbixstudios.clipper\data$\r$\n$\r$\nYes: use the default folder.$\r$\nNo: choose another folder (for example on a bigger drive).$\r$\n$\r$\nYou can change this later in Settings." IDYES vx_storage_default
  nsDialogs::SelectFolderDialog "Choose where Vorbix Clipper keeps its files (a 'Vorbix Clipper' folder is made inside)" "$PROFILE"
  Pop $1
  StrCmp $1 "error" vx_storage_default
  StrCmp $1 "" vx_storage_default
  StrCpy $1 "$1\Vorbix Clipper"
  CreateDirectory "$1"
  FileOpen $0 "${VX_CFG}\data_dir.txt" w
  FileWriteUTF16LE /BOM $0 "$1"
  FileClose $0
  Goto vx_storage_done
  vx_storage_default:
  Delete "${VX_CFG}\data_dir.txt"
  vx_storage_done:

  ; ---- 2. free local AI
  IfFileExists "${VX_CFG}\local_ai_asked" vx_done
  MessageBox MB_YESNO|MB_ICONQUESTION "Also set up free local AI?$\r$\n$\r$\nVorbix Clipper can use an AI model that runs on your own computer to grade clips and write their titles, captions and hashtags. Nothing is sent online and there's no account or key.$\r$\n$\r$\nIt downloads about 3.6 GB the first time you open the app. You can change this any time in Settings." IDYES vx_ai_yes
  FileOpen $0 "${VX_CFG}\local_ai.txt" w
  FileWrite $0 "no"
  FileClose $0
  Goto vx_ai_mark
  vx_ai_yes:
  FileOpen $0 "${VX_CFG}\local_ai.txt" w
  FileWrite $0 "yes"
  FileClose $0
  vx_ai_mark:
  FileOpen $0 "${VX_CFG}\local_ai_asked" w
  FileClose $0
  vx_done:
!macroend
