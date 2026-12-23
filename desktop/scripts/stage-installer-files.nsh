  ; Keep the installed application intact while expanding the complete archive
  ; on the destination volume. Never merge a partial copy into the live tree.
  Var /GLOBAL maimiStage
  Var /GLOBAL maimiBackup
  Var /GLOBAL maimiRoot
  Var /GLOBAL maimiRestore
  Var /GLOBAL maimiAttempt
  ClearErrors
  SetOutPath "$PLUGINSDIR"
  File /oname=$PLUGINSDIR\maimi-7za.exe "@SEVEN_EXE@"
  StrCpy $maimiIssue "无法准备解压工具。请检查临时磁盘空间。"
  IfErrors MaimiStageInvalid
  ; A new sibling directory guarantees both renames are on the same volume.
  ; CreateDirectoryW, unlike CreateDirectory, must fail if the name exists.
  System::Call 'ole32::CoCreateGuid(g .r0) i .r1'
  StrCpy $maimiIssue "无法创建临时安装目录。请确认所选位置的上级文件夹可写。"
  StrCmp $1 0 0 MaimiStageInvalid
  StrCmp $0 "" MaimiStageInvalid
  ; The longest mandatory metadata path stays under MAX_PATH even
  ; with a 180-character destination. The complete GUID goes into the INI.
  StrCpy $1 $0 28 1
  StrCpy $maimiRoot "$INSTDIR.maimi-$1"
  System::Call 'kernel32::CreateDirectoryW(w "$maimiRoot", p 0) i .R2 ?e'
  Pop $R5
  StrCpy $maimiIssue "$maimiIssue（Windows 错误 $R5）"
  StrCmp $R2 1 0 MaimiStageInvalid
  StrCpy $maimiStage "$maimiRoot\new"
  StrCpy $maimiBackup "$maimiRoot\previous"
  ; Pair this run's GUID with its own directory. A stale registry entry
  ; alone must never authorize deleting files from a later installation.
  ClearErrors
  WriteINIStr "$maimiRoot\.maimi-stage.ini" "Maimi" "Stage" "$0"
  IfErrors MaimiStageInvalid
  System::Call 'kernel32::CreateDirectoryW(w "$maimiStage", p 0) i .R2'
  StrCmp $R2 1 0 MaimiStageInvalid
  StrCpy $maimiIssue "无法登记安装进度，请联系公司 IT 检查当前用户权限。"
  ClearErrors
  WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" MaimiPendingRoot "$maimiRoot"
  WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" MaimiPendingLocation "$INSTDIR"
  IfErrors MaimiStageDiscard
  nsExec::ExecToStack '"$PLUGINSDIR\maimi-7za.exe" x "${FILE}" "-o$maimiStage" -y -bd -bso0 -bsp0 -bse1'
  Pop $R2
  Pop $R4
  StrCpy $R4 $R4 220
  StrCpy $maimiIssue "安装包未能展开。请检查目标盘空间，或重新下载（解压程序返回 $R2）。$\r$\n$R4"
  StrCmp $R2 "0" 0 MaimiStageDiscard
  StrCpy $maimiIssue "安装组件未能完整写入，原版本已保留。请确认所选磁盘有足够的空间。"
  ClearErrors
  SetOutPath "$maimiStage\resources\licenses\7zip"
  IfErrors MaimiStageDiscard
  File /oname=License.txt "@SEVEN_LICENSE@"
  File /oname=7z2606-src.7z "@SEVEN_SOURCE@"
  IfErrors MaimiStageDiscard
  SetOutPath "$maimiStage"
  IfErrors MaimiStageDiscard
  !ifdef UNINSTALLER_ICON
    File /oname=uninstallerIcon.ico "${UNINSTALLER_ICON}"
  !endif
  File "/oname=${UNINSTALL_FILENAME}" "${UNINSTALLER_OUT_FILE}"
  IfErrors MaimiStageDiscard
  SetOutPath "$PLUGINSDIR"
  StrCpy $maimiIssue "未找到完整的主程序、运行组件或卸载工具，请重新下载安装包。"
  IfFileExists "$maimiStage\${APP_EXECUTABLE_FILENAME}" 0 MaimiStageDiscard
  IfFileExists "$maimiStage\resources\app\dsh\desktop-runtime.json" 0 MaimiStageDiscard
  IfFileExists "$maimiStage\resources\app\lib\main.js" 0 MaimiStageDiscard
  IfFileExists "$maimiStage\resources\app\package.json" 0 MaimiStageDiscard
  IfFileExists "$maimiStage\${UNINSTALL_FILENAME}" 0 MaimiStageDiscard
  ClearErrors
  ReadINIStr $0 "$maimiRoot\.maimi-stage.ini" "Maimi" "Stage"
  WriteINIStr "$maimiStage\.maimi-swap.ini" "Maimi" "Stage" "$0"
  IfErrors 0 MaimiStageComplete
  MaimiStageDiscard:
    SetOutPath "$PLUGINSDIR"
    Call MaimiClearJournal
    Call MaimiDiscardStage
  MaimiStageInvalid:
    StrCpy $maimiIssue "$maimiIssue$\r$\n安装未完成，原目录保持不变。"
    Call MaimiNotifyFailure
  MaimiStageComplete:
