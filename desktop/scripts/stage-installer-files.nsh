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
  ; Only the pinned extractor's I/O drives this display. Its CRC checks
  ; and a zero exit status are mandatory regardless of the bar position.
  Var /GLOBAL maimiLiveText
  Var /GLOBAL maimiLiveBar
  Var /GLOBAL maimiLiveCount
  Var /GLOBAL maimiLivePhase
  Var /GLOBAL maimiLiveRetiring
  StrCpy $maimiLiveRetiring 0
  StrCpy $maimiLiveText 0
  StrCpy $maimiLiveBar 0
  !ifdef MAIMI_PAYLOAD_ENTRIES
    ; Freeze the phase budget before starting. Revalidation during commit
    ; may change maimiFreshInstall and must not make the bar go backwards.
    Var /GLOBAL maimiExtractLimit
    StrCpy $maimiExtractLimit 7000
    StrCmp $maimiFreshInstall 1 0 +2
      StrCpy $maimiExtractLimit 9500
  !endif
  !ifdef MAIMI_PAYLOAD_KIB
    IfSilent MaimiSilentExtract
    StrCpy $maimiLiveText $mui.InstFilesPage.Text
    SetDetailsPrint listonly
    StrCmp $maimiLiveText 0 MaimiSilentExtract
    ; NSIS 3 runs as x86, even though the application and 7za are x64.
    ; No inherited handles, shell, prompt, or elevation. Keep 7-Zip's
    ; original command and extract to the original same-volume stage.
    System::Store S
    System::Alloc 68
    Pop $0
    System::Alloc 16
    Pop $1
    StrCmp $0 0 MaimiNoMonitor
    StrCmp $1 0 MaimiNoMonitor
    System::Call '*$0(i 68,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0,i 0)'
    StrCpy $2 '"$PLUGINSDIR\maimi-7za.exe" x "${FILE}" "-o$maimiStage" -y -bd -bso0 -bsp0 -bse1'
    System::Call 'kernel32::CreateProcessW(w "$PLUGINSDIR\maimi-7za.exe", w r2, p 0, p 0, i 0, i 0x08000000, p 0, w "$PLUGINSDIR", p r0, p r1) i.r3'
    StrCmp $3 1 0 MaimiNoMonitor
    System::Call '*$1(p.r2, p.r3)'
    System::Call 'kernel32::CloseHandle(p r3)'
    System::Call 'kernel32::GetTickCount() i.r3'
    ; The stock NSIS bar counts script instructions and goes backwards
    ; inside loops. Put an independent native control in its exact bounds.
    System::Call 'user32::GetWindowRect(p $mui.InstFilesPage.ProgressBar, p r0) i.r4'
    StrCmp $4 1 0 MaimiLiveClock
    System::Call 'user32::MapWindowPoints(p 0,p $mui.InstFilesPage,p r0,i 2)'
    System::Call '*$0(i.r4,i.r5,i.r6,i.r7)'
    IntOp $6 $6 - $4
    IntOp $7 $7 - $5
    System::Call 'user32::CreateWindowExW(i 0,w "msctls_progress32",p 0,i 0x50000001,i r4,i r5,i r6,i r7,p $mui.InstFilesPage,p 11889,p 0,p 0) p.r8'
    StrCmp $8 0 MaimiLiveClock
    StrCpy $maimiLiveBar $8
    ShowWindow $mui.InstFilesPage.ProgressBar 0
    !ifdef MAIMI_PAYLOAD_ENTRIES
      ; The bar is per phase, not an estimate of time remaining. Keep room
      ; for the swap, previous installation and registration/shortcuts.
      SendMessage $maimiLiveBar 0x406 0 10000
    !else
      SendMessage $maimiLiveBar 0x406 0 ${MAIMI_PAYLOAD_KIB}
    !endif
    MaimiLiveClock:
    StrCpy $7 0
    StrCpy $8 0
    SendMessage $maimiLiveText 0x000C 0 "STR:正在展开并校验组件…"
    MaimiMonitorWait:
      System::Call 'kernel32::WaitForSingleObject(p r2, i 400) i.r4'
      StrCmp $4 0 MaimiMonitorDone
      StrCmp $4 258 0 MaimiMonitorLost
      System::Call 'kernel32::GetTickCount() i.r4'
      IntOp $4 $4 - $3
      IntOp $4 $4 / 1000
      System::Call 'kernel32::GetProcessIoCounters(p r2, p r0) i.r5'
      StrCmp $5 1 0 MaimiMonitorText
      System::Call '*$0(l,l.r8,l,l,l.r5,l)'
      System::Int64Op $5 / 1024
      Pop $6
      IntOp $7 $6 / 1024
      !ifdef MAIMI_PAYLOAD_ENTRIES
        ; Most entries are tiny. Weight write operations at 60% and volume
        ; at 40%, using the archive listing already generated by the build.
        ; A write is not a file: cap each part independently and reserve
        ; the end of this phase until the extractor has actually succeeded.
        System::Call 'kernel32::MulDiv(i r8, i 6000, i ${MAIMI_PAYLOAD_ENTRIES}) i.r9'
        IntCmp $9 6000 +2 +2 0
          StrCpy $9 6000
        System::Call 'kernel32::MulDiv(i r6, i 4000, i ${MAIMI_PAYLOAD_KIB}) i.r6'
        IntCmp $6 4000 +2 +2 0
          StrCpy $6 4000
        IntOp $6 $6 + $9
        System::Call 'kernel32::MulDiv(i r6, i $maimiExtractLimit, i 10000) i.r6'
        IntCmp $6 $maimiExtractLimit 0 +2 0
          IntOp $6 $maimiExtractLimit - 1
      !endif
      StrCmp $maimiLiveBar 0 +2
        SendMessage $maimiLiveBar 0x402 $6 0
    MaimiMonitorText:
      SendMessage $maimiLiveText 0x000C 0 "STR:正在展开并校验  ·  $7 MiB  ·  写入 $8 次  ·  $4 秒"
      Goto MaimiMonitorWait
    MaimiMonitorDone:
      System::Call 'kernel32::GetExitCodeProcess(p r2, *i.r4) i.r5'
      System::Call 'kernel32::CloseHandle(p r2)'
      StrCmp $5 1 +2
        StrCpy $4 "error"
      StrCpy $maimiLivePhase $4
      System::Free $0
      System::Free $1
      System::Store L
      StrCpy $R2 $maimiLivePhase
      StrCpy $R4 ""
      Goto MaimiCheckExtraction
    MaimiMonitorLost:
      ; Unknown completion must not trigger a second process or remove a
      ; directory still being written. Keep the existing recovery journal.
      System::Call 'kernel32::CloseHandle(p r2)'
      System::Free $0
      System::Free $1
      System::Store L
      StrCpy $maimiIssue "暂时无法确认组件写入结果。请稍后重新安装，原安装目录已保留。"
      Call MaimiNotifyFailure
    MaimiNoMonitor:
      System::Free $0
      System::Free $1
      System::Store L
    MaimiSilentExtract:
  !endif
  nsExec::ExecToStack '"$PLUGINSDIR\maimi-7za.exe" x "${FILE}" "-o$maimiStage" -y -bd -bso0 -bsp0 -bse1'
  Pop $R2
  Pop $R4
  !ifdef MAIMI_PAYLOAD_KIB
    MaimiCheckExtraction:
  !endif
  StrCpy $R4 $R4 220
  StrCpy $maimiIssue "安装包未能展开。请检查目标盘空间，或重新下载（解压程序返回 $R2）。$\r$\n$R4"
  StrCmp $R2 "0" 0 MaimiStageDiscard
  !ifdef MAIMI_PAYLOAD_KIB
    StrCmp $maimiLiveBar 0 +2
    !ifdef MAIMI_PAYLOAD_ENTRIES
      SendMessage $maimiLiveBar 0x402 $maimiExtractLimit 0
    !else
      SendMessage $maimiLiveBar 0x402 ${MAIMI_PAYLOAD_KIB} 0
    !endif
  !endif
  StrCmp $maimiLiveText 0 +2
    SendMessage $maimiLiveText 0x000C 0 "STR:正在检查主程序和办公组件…"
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
