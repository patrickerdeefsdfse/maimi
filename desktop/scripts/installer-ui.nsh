BrandingText "麦米办公助手"
!define MUI_INSTFILESPAGE_TITLE "正在安装麦米办公助手"
!define MUI_INSTFILESPAGE_TEXT "正在展开工作区与 Office 组件。请保持此窗口打开。"
!define MUI_FINISHPAGE_TITLE "麦米办公助手已安装"
!define MUI_FINISHPAGE_TEXT "可以从开始菜单打开麦米办公助手。"
!define MUI_FINISHPAGE_RUN_TEXT "现在打开麦米办公助手"
!define MUI_BGCOLOR "F3F7F9"
!define MUI_TEXTCOLOR "193A50"
!define MUI_HEADER_TRANSPARENT_TEXT
!macro customInstallMode
  StrCpy $isForceCurrentInstall "1"
!macroend

!ifndef BUILD_UNINSTALLER
  Var InstallerTheme
  !include "${__FILEDIR__}\restart-banner.nsh"
  ; The uninstaller owns this whole directory. Reuse the registered location,
  ; otherwise require a dedicated new or empty directory.
  !define /ifndef INSTALL_REGISTRY_KEY "Software\${APP_GUID}"
  !include LogicLib.nsh
  Var maimiDirectoryMessage
  Var maimiFreshInstall
  Var maimiIssue

  !macro MaimiCoreFile path
    System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR\${path}") i .r0 ?e'
    Pop $3
    ${If} $0 == -1
      StrCmp $3 2 +2
      StrCmp $3 3 0 destinationRejected
      IntOp $1 $1 + 1
      StrCpy $2 "${path}"
    ${Else}
      IntOp $0 $0 & 0x410
      StrCmp $0 0 0 destinationRejected
    ${EndIf}
  !macroend

  !macro MaimiCoreDirectory path
    System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR\${path}") i .r0 ?e'
    Pop $3
    ${If} $0 == -1
      StrCmp $3 2 +2
      StrCmp $3 3 0 destinationRejected
    ${Else}
      IntOp $0 $0 & 0x410
      StrCmp $0 16 0 destinationRejected
    ${EndIf}
  !macroend

  ; A missing folder on a fixed drive and an unassigned drive letter may
  ; both leave a stale registration. Never adopt an inaccessible volume.
  ; Never unregister anything while browsing or before a successful swap.
  Function MaimiMissingRegistration
    Exch $0
    Push $1
    Push $2
    Push $3
    Push $4
    StrCpy $1 $0 2 1
    StrCmp $1 ":\" 0 unknown
    StrLen $4 $0
    IntCmp $4 3 unknown unknown
    IntCmp $4 240 0 0 unknown
    System::Call 'kernel32::GetFullPathNameW(w r0, i 260, w .r1, p 0) i .r2'
    StrCmp $2 $4 0 unknown
    StrCmp $0 $1 0 unknown
    StrCpy $1 $0 3
    System::Call 'kernel32::GetDriveTypeW(w r1) i .r2'
    StrCmp $2 1 unassigned
    StrCmp $2 3 0 unknown
    System::Call 'kernel32::GetFileAttributesW(w r1) i .r2'
    IntOp $2 $2 & 0x410
    StrCmp $2 16 0 unknown
    StrCpy $1 3
    nextComponent:
      IntOp $1 $1 + 1
      IntCmp $1 $4 inspect 0 unknown
      StrCpy $2 $0 1 $1
      StrCmp $2 "\" 0 nextComponent
    inspect:
      StrCpy $2 $0 $1
      System::Call 'kernel32::GetFileAttributesW(w r2) i .r2 ?e'
      Pop $3
      StrCmp $2 -1 absent
      IntOp $2 $2 & 0x410
      StrCmp $2 16 nextComponent unknown
    absent:
      StrCmp $3 2 confirmed
      StrCmp $3 3 confirmed unknown
    unassigned:
      ; DRIVE_NO_ROOT_DIR can also mean a disconnected network mapping.
      ; Require an unused A-Z slot and no remembered share or DOS device.
      System::Call 'shlwapi::PathGetDriveNumberW(w r1) i .r2'
      IntCmp $2 0 +1 unknown +1
      IntCmp $2 25 +1 +1 unknown
      IntOp $2 1 << $2
      System::Call 'kernel32::GetLogicalDrives() i .r3'
      StrCmp $3 0 unknown
      IntOp $3 $3 & $2
      StrCmp $3 0 0 unknown
      StrCpy $3 $0 1
      ReadRegStr $2 HKCU "Network\$3" "RemotePath"
      StrCmp $2 "" 0 unknown
      StrCpy $1 $0 2
      System::Call 'kernel32::QueryDosDeviceW(w r1, w .r2, i 260) i .r3 ?e'
      Pop $4
      StrCmp $3 0 0 unknown
      StrCmp $4 2 confirmed unknown
    unknown:
      SetErrors
      Goto finish
    confirmed:
      ClearErrors
    finish:
      Pop $4
      Pop $3
      Pop $2
      Pop $1
      Pop $0
  FunctionEnd

  Function MaimiValidateDestination
    ; Presentation only. Every commit must still revalidate the target.
    StrCpy $maimiFreshInstall 0
    Push $0
    Push $1
    Push $2
    Push $3
    StrCpy $maimiDirectoryMessage "请选择本机磁盘上的专用文件夹，不能使用磁盘根目录或链接。"
    StrCpy $0 $INSTDIR 2 1
    StrCmp $0 ":\" 0 destinationRejected
    System::Call 'shlwapi::PathIsRootW(w "$INSTDIR") i .r0'
    StrCmp $0 0 0 destinationRejected
    StrCpy $0 $INSTDIR 3
    System::Call 'kernel32::GetDriveTypeW(w r0) i .r0'
    StrCmp $0 3 0 destinationRejected
    StrCpy $maimiDirectoryMessage "安装路径过长，请使用不超过 180 个字符的路径。已安装的用户请联系公司 IT。"
    StrLen $0 "$INSTDIR"
    IntCmp $0 180 0 0 destinationRejected

    ReadRegStr $1 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation
    StrCpy $maimiDirectoryMessage "已安装麦米。升级或修复请保留原位置。若需迁移，请先备份并卸载旧版本。"
    StrCmp $1 "" checkTarget
    StrCmp $1 $INSTDIR checkTarget
    Push $1
    Call MaimiMissingRegistration
    IfErrors destinationRejected
    ; A missing previous copy cannot confer permission to reuse a different
    ; nonempty directory, even if it contains files named like our payload.
    StrCpy $1 ""
    checkTarget:
    StrCpy $maimiDirectoryMessage "此位置无法访问，或为链接。请选择当前账号可写的本机专用文件夹。"
    System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR") i .r0 ?e'
    Pop $3
    ${If} $0 == -1
      StrCmp $3 2 newDestination
      StrCmp $3 3 newDestination destinationRejected
    ${EndIf}
    IntOp $0 $0 & 0x410
    StrCmp $0 16 0 destinationRejected
    System::Call 'shlwapi::PathIsDirectoryEmptyW(w "$INSTDIR") i .r0'
    StrCmp $0 0 0 newDestination
    StrCpy $maimiDirectoryMessage "此文件夹非空，且未登记为麦米目录。请另选专用空文件夹，原文件会保留。"
    StrCmp $1 "" destinationRejected
    ; Repair one missing component only in the registered location. Files
    ; and directories must have the expected kind and cannot be links.
    StrCpy $maimiDirectoryMessage "无法确认原目录中的麦米组件，文件已保留。请联系公司 IT 检查目录权限或链接。"
    StrCpy $1 0
    !insertmacro MaimiCoreDirectory "resources"
    !insertmacro MaimiCoreDirectory "resources\app"
    !insertmacro MaimiCoreDirectory "resources\app\lib"
    !insertmacro MaimiCoreDirectory "resources\app\dsh"
    !insertmacro MaimiCoreFile "Maimi.exe"
    !insertmacro MaimiCoreFile "Uninstall Maimi.exe"
    !insertmacro MaimiCoreFile "resources\app\package.json"
    !insertmacro MaimiCoreFile "resources\app\lib\main.js"
    !insertmacro MaimiCoreFile "resources\app\dsh\desktop-runtime.json"
    StrCpy $maimiDirectoryMessage "此目录缺少多项麦米组件，无法确认安装归属。已保留原文件，请联系公司 IT。"
    IntCmp $1 1 repairDestination 0 destinationRejected
    StrCpy $maimiDirectoryMessage "将在原位置更新麦米。如需更换目录，请先备份并卸载旧版本。"
    Goto destinationAccepted
    repairDestination:
      StrCpy $maimiDirectoryMessage "将修复原位置缺少的 $2 并更新麦米。请保留当前目录。"
      Goto destinationAccepted
    newDestination:
      StrCpy $maimiFreshInstall 1
      StrCpy $maimiDirectoryMessage "首次安装可以选择新文件夹或空文件夹。升级或修复请保留原位置。"
    destinationAccepted:
      ClearErrors
      Goto destinationReturn
    destinationRejected:
      SetErrors
    destinationReturn:
      Pop $3
      Pop $2
      Pop $1
      Pop $0
  FunctionEnd

  ; Verify both the directory name and its independent GUID marker. Support
  ; the older full-GUID name as well as the short name used for long paths.
  ; In: $1=root, $2=expected prefix. Out: $5=GUID, errors on mismatch.
  Function MaimiValidateStage
    StrLen $3 $2
    StrCpy $4 $1 $3
    StrCmp $4 $2 0 invalid
    StrCpy $4 $1 "" $3
    StrLen $3 $4
    StrCmp $3 28 +2
    StrCmp $3 38 0 invalid
    System::Call 'kernel32::GetFileAttributesW(w r1) i .r3'
    IntOp $3 $3 & 0x410
    StrCmp $3 16 0 invalid
    System::Call 'kernel32::GetFileAttributesW(w "$1\.maimi-stage.ini") i .r3'
    IntOp $3 $3 & 0x410
    StrCmp $3 0 0 invalid
    ReadINIStr $4 "$1\.maimi-stage.ini" "Maimi" "Stage"
    StrLen $3 $4
    StrCmp $3 38 0 invalid
    System::Call 'ole32::CLSIDFromString(w r4, g .r5) i .r3'
    StrCmp $3 0 0 invalid
    StrCmp $4 $5 0 invalid
    StrCmp $1 "$2$5" valid
    StrCpy $4 $5 28 1
    StrCmp $1 "$2$4" 0 invalid
    valid:
      ClearErrors
      Return
    invalid:
      SetErrors
  FunctionEnd

  ; Keep the previous pointer from older versions and index each snapshot
  ; separately. Registry value names may contain backslashes. Replaying an
  ; interrupted commit is idempotent; these paths are never deletion inputs.
  Function MaimiRememberPrevious
    Exch $6
    Push $7
    ReadRegStr $7 HKCU "${INSTALL_REGISTRY_KEY}" MaimiPreservedFiles
    ClearErrors
    StrCmp $7 "" remember
    StrCmp $7 $6 remember
    WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" "MaimiPreservedFiles:$7" "$7"
    IfErrors rememberFailed
    remember:
      WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" "MaimiPreservedFiles:$6" "$6"
      IfErrors rememberFailed
      WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" MaimiPreservedFiles "$6"
      IfErrors rememberFailed
      ClearErrors
      Goto rememberDone
    rememberFailed:
      SetErrors
    rememberDone:
      Pop $7
      Pop $6
  FunctionEnd

  ; A stage is journalled before extraction. Until the registry commit,
  ; prefer the previous snapshot. Never rename an unmarked live directory
  ; or replace an entry created by a different process.
  Function MaimiRecoverPending
    ReadRegStr $0 HKCU "${INSTALL_REGISTRY_KEY}" MaimiPendingLocation
    StrCmp $0 "" done
    ReadRegStr $1 HKCU "${INSTALL_REGISTRY_KEY}" MaimiPendingRoot
    StrCmp $1 "" blocked
    ReadRegStr $3 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation
    StrCmp $3 "" validatePending
    StrCmp $3 $0 validatePending
    ; During a first install at a new location the old registration still
    ; points to the absent directory until the registration step commits.
    Push $3
    Call MaimiMissingRegistration
    IfErrors blocked
    validatePending:
    StrCpy $3 $0 2 1
    StrCmp $3 ":\" 0 blocked
    System::Call 'shlwapi::PathIsRootW(w r0) i .r3'
    StrCmp $3 0 0 blocked
    StrCpy $2 "$0.maimi-"
    Call MaimiValidateStage
    IfErrors blocked
    ReadRegStr $3 HKCU "${INSTALL_REGISTRY_KEY}" MaimiCommittedRoot
    StrCmp $3 $1 committed
    System::Call 'kernel32::GetFileAttributesW(w "$1\previous") i .r3 ?e'
    Pop $4
    StrCmp $3 -1 0 havePrevious
    StrCmp $4 2 interrupted blocked
    havePrevious:
      IntOp $3 $3 & 0x410
      StrCmp $3 16 0 blocked
      System::Call 'kernel32::GetFileAttributesW(w r0) i .r3 ?e'
      Pop $4
      StrCmp $3 -1 0 inspectLive
      StrCmp $4 2 restore blocked
    inspectLive:
      IntOp $3 $3 & 0x410
      StrCmp $3 16 0 blocked
      System::Call 'kernel32::GetFileAttributesW(w "$0\.maimi-swap.ini") i .r3'
      IntOp $3 $3 & 0x410
      StrCmp $3 0 0 blocked
      ReadINIStr $3 "$0\.maimi-swap.ini" "Maimi" "Stage"
      StrCmp $3 $5 0 blocked
      System::Call 'kernel32::MoveFileExW(w r0, w "$1\new", i 8) i .r3'
      StrCmp $3 1 0 blocked
    restore:
      System::Call 'kernel32::MoveFileExW(w "$1\previous", w r0, i 8) i .r3'
      StrCmp $3 1 0 blocked
    interrupted:
      ClearErrors
      WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" MaimiInterruptedStage "$1"
      IfErrors blocked
      Call MaimiClearJournal
      Goto done
    committed:
      ; Registration already finished. Preserve the previous snapshot if
      ; cleanup was interrupted, without undoing the new registration.
      System::Call 'kernel32::GetFileAttributesW(w r0) i .r3'
      IntOp $3 $3 & 0x410
      StrCmp $3 16 0 blocked
      System::Call 'kernel32::GetFileAttributesW(w "$0\.maimi-swap.ini") i .r3 ?e'
      Pop $4
      StrCmp $3 -1 0 checkMarker
      StrCmp $4 2 keepPrevious blocked
    checkMarker:
      IntOp $3 $3 & 0x410
      StrCmp $3 0 0 blocked
      ReadINIStr $3 "$0\.maimi-swap.ini" "Maimi" "Stage"
      StrCmp $3 $5 0 blocked
      ClearErrors
      Delete "$0\.maimi-swap.ini"
      IfErrors blocked
    keepPrevious:
      System::Call 'kernel32::GetFileAttributesW(w "$1\previous") i .r3 ?e'
      Pop $4
      StrCmp $3 -1 0 savePrevious
      StrCmp $4 2 clearCommitted blocked
    savePrevious:
      IntOp $3 $3 & 0x410
      StrCmp $3 16 0 blocked
      ; An interrupted first install may have swapped an empty target.
      ; Only remove the empty directory in this verified committed stage.
      System::Call 'kernel32::RemoveDirectoryW(w "$1\previous") i .r3'
      StrCmp $3 1 clearCommitted
      Push "$1\previous"
      Call MaimiRememberPrevious
      IfErrors blocked
    clearCommitted:
      Call MaimiClearJournal
      Delete "$1\.maimi-stage.ini"
      RMDir "$1"
      Goto done
    blocked:
      StrCpy $maimiIssue "上次安装中断，无法安全恢复。原文件已保留，请关闭占用程序后重试或联系公司 IT。$\r$\n$1"
      Call MaimiNotifyFailure
    done:
      ClearErrors
  FunctionEnd

  Function .onVerifyInstDir
    Call MaimiValidateDestination
    IfErrors badDirectory
    Call MaimiDirectoryFeedback
    Return
    badDirectory:
      Call MaimiDirectoryFeedback
      Abort
  FunctionEnd

  ; Check the actual destination as the installing user before replacing
  ; an existing copy. Never truncate an existing file or change permissions.
  Function MaimiCheckWritable
    Push $0
    Push $1
    Push $2
    ClearErrors
    CreateDirectory "$INSTDIR"
    Call MaimiValidateDestination
    IfErrors maimiRejected
    System::Call 'kernel32::GetTempFileNameW(w "$INSTDIR", w "mmi", i 0, w .r1) i .r0 ?e'
    Pop $2
    StrCmp $0 0 maimiDenied
    System::Call 'kernel32::DeleteFileW(w r1) i .r0 ?e'
    Pop $2
    StrCmp $0 0 maimiDenied
    Pop $2
    Pop $1
    Pop $0
    ClearErrors
    Return
    maimiRejected:
      StrCpy $maimiIssue "$maimiDirectoryMessage$\r$\n$INSTDIR"
      Call MaimiNotifyFailure
    maimiDenied:
      StrCpy $maimiIssue "当前账号无法在此处创建或删除临时文件（Windows 错误 $2）。请联系公司 IT 检查目录权限。$\r$\n$INSTDIR"
      Call MaimiNotifyFailure
  FunctionEnd
!endif

!ifndef BUILD_UNINSTALLER
  ; Let the client exit gracefully. Do not stop processes based on a path
  ; prefix or a shared executable name. This probe writes no data.
  !macro customCheckAppRunning
    Call MaimiValidateDestination
    IfErrors 0 +3
      StrCpy $maimiIssue "$maimiDirectoryMessage$\r$\n$INSTDIR"
      Call MaimiNotifyFailure
    Call MaimiCheckWritable
    MaimiStartExitWait:
      StrCpy $R0 0
    MaimiWaitForExit:
      IfFileExists "$INSTDIR\Maimi.exe" 0 MaimiExitReady
      System::Call 'kernel32::CreateFileW(w "$INSTDIR\Maimi.exe", i 0x40000000, i 0, p 0, i 3, i 0x80, p 0) p .R1 ?e'
      Pop $R2
      StrCmp $R1 -1 0 MaimiReleaseProbe
      ; Only an explicit read-only flag makes waiting for another process pointless.
      ${If} $R2 == 5
        System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR\Maimi.exe") i .R1'
        ${If} $R1 != -1
          IntOp $R1 $R1 & 1
          ${If} $R1 != 0
            StrCpy $maimiIssue "现有麦米程序为只读，无法覆盖安装（Windows 错误 5）。原文件已保留，请联系公司 IT 检查文件属性或管理策略。"
            Goto MaimiPromptRetry
          ${EndIf}
        ${EndIf}
      ${EndIf}
      IntOp $R0 $R0 + 1
      ${If} $R0 < 20
        !ifdef MAIMI_PAYLOAD_ENTRIES
          ${IfNot} ${Silent}
            SendMessage $mui.InstFilesPage.Text 0x000C 0 "STR:等待麦米退出  ·  请保存工作并完全退出麦米（$R0/20）"
          ${EndIf}
        !endif
        Sleep 500
        Goto MaimiWaitForExit
      ${EndIf}
      StrCpy $maimiIssue "麦米仍在使用中或无法写入（Windows 错误 $R2）。请保存工作，完全退出麦米后重试。"
    MaimiPromptRetry:
      IfSilent MaimiWaitFailed
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$maimiIssue" IDRETRY MaimiStartExitWait
      SetErrorLevel 2
      Quit
    MaimiWaitFailed:
      Call MaimiNotifyFailure
    MaimiReleaseProbe:
      System::Call 'kernel32::CloseHandle(p R1)'
    MaimiExitReady:
    ClearErrors
  !macroend
!endif

!macro customInit
  Push $0
  ReadRegDWORD $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Themes\Personalize" "AppsUseLightTheme"
  StrCpy $InstallerTheme "light"
  ${If} $0 == "0"
    StrCpy $InstallerTheme "dark"
  ${EndIf}
  Pop $0
  ClearErrors
  ${If} ${Silent}
  ${AndIf} ${isUpdated}
  ${AndIf} ${isForceRun}
    InitPluginsDir
    File "/oname=$PLUGINSDIR\window-frame.dll" "$%MAIMI_WORK%\installer-ui\window-frame.dll"
    !insertmacro ShowRestartBanner
  ${EndIf}
!macroend

!macro customInstall
  ; Both the finish page and the updater use ExecShellAsUser. Launch the
  ; verified executable even when a Start Menu link exists but cannot open.
  StrCpy $launchLink "$appExe"
  !ifdef MAIMI_PAYLOAD_ENTRIES
    ; Shortcuts have been processed. Only now show completion.
    StrCmp $maimiLiveBar 0 +2
      SendMessage $maimiLiveBar 0x402 10000 0
  !endif
  ${If} $RestartStatusJob != ""
  ${AndIf} $RestartStatusJob != 0
    System::Call 'kernel32::CloseHandle(p $RestartStatusJob)'
    StrCpy $RestartStatusJob 0
  ${EndIf}
!macroend
