  ; The archive, license files and uninstaller have all been staged. The
  ; updates below never invoke the previous uninstaller. Moving the directory
  ; away also preserves unknown files without merging them into a new build.
  SetOutPath "$PLUGINSDIR"
  Call MaimiRetireInterruptedStage
  StrCpy $maimiAttempt 0
  MaimiTryCommit:
    IntOp $maimiAttempt $maimiAttempt + 1
    Call MaimiValidateDestination
    IfErrors MaimiTargetChanged
    System::Call 'kernel32::MoveFileExW(w "$INSTDIR", w "$maimiBackup", i 8) i .R2 ?e'
    Pop $R5
    StrCpy $maimiIssue "暂时不能切换安装目录（Windows 错误 $R5）。"
    StrCmp $R2 1 0 MaimiWriteRetry
    System::Call 'kernel32::MoveFileExW(w "$maimiStage", w "$INSTDIR", i 8) i .R2 ?e'
    Pop $R5
    StrCpy $maimiIssue "新版本无法写入安装位置（Windows 错误 $R5）。"
    StrCmp $R2 1 0 MaimiUndoSwap
    ; The user registry is applied last. The generated macro restores
    ; earlier successful writes if any one registration operation fails.
    ClearErrors
    !ifmacrodef registryAddInstallInfo
      !insertmacro registryAddInstallInfo
    !endif
    IfErrors MaimiRegistrationFailed
    Goto MaimiInstalledFiles
  MaimiRegistrationFailed:
    StrCpy $maimiIssue "无法登记当前用户的应用信息，请联系公司 IT。"
    System::Call 'kernel32::MoveFileExW(w "$INSTDIR", w "$maimiStage", i 8) i .R2'
    StrCmp $R2 1 0 MaimiRestoreFailed
  MaimiUndoSwap:
    ; Never overwrite an entry created at the destination by another process.
    StrCpy $maimiRestore 0
  MaimiUndoAttempt:
    System::Call 'kernel32::MoveFileExW(w "$maimiBackup", w "$INSTDIR", i 8) i .R2'
    StrCmp $R2 1 MaimiWriteRetry
    IntOp $maimiRestore $maimiRestore + 1
    IntCmp $maimiRestore 5 MaimiRestoreFailed
    Sleep 500
    Goto MaimiUndoAttempt
  MaimiRestoreFailed:
    ; Do not clean the snapshot or the stage if automatic restore is blocked.
    StrCpy $maimiIssue "$maimiIssue$\r$\n原目录已保留在 $maimiBackup。请关闭占用程序后重试。"
    Call MaimiNotifyFailure
  MaimiWriteRetry:
    ${If} $maimiAttempt < 3
      Sleep 650
      Goto MaimiTryCommit
    ${EndIf}
    IfSilent MaimiExtractFailed
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$maimiIssue$\r$\n原目录保持不变。请关闭占用麦米文件的程序并重试。$\r$\n$INSTDIR" IDRETRY MaimiTryCommit
    Call MaimiClearJournal
    Call MaimiDiscardStage
    SetErrorLevel 2
    Quit
  MaimiTargetChanged:
    StrCpy $maimiIssue "$maimiDirectoryMessage$\r$\n$INSTDIR"
  MaimiExtractFailed:
    Call MaimiClearJournal
    Call MaimiDiscardStage
    Call MaimiNotifyFailure
  MaimiInstalledFiles:
    Delete "$INSTDIR\.maimi-swap.ini"
    ; Retire only application entries also present in our verified payload.
    ; An unrecognised file or locked item remains in the previous folder.
    Push ""
    Call MaimiRetireTree
    ClearErrors
    RMDir "$maimiBackup"
    IfErrors 0 MaimiRetired
      WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" MaimiPreservedFiles "$maimiBackup"
      IfSilent +2
        MessageBox MB_OK|MB_ICONINFORMATION "升级完成。目录中的额外文件或占用中的文件已保留在$\r$\n$maimiBackup"
  MaimiRetired:
    Call MaimiClearJournal
    Delete "$maimiRoot\.maimi-stage.ini"
    RMDir "$maimiRoot"
    SetOutPath "$INSTDIR"
    ClearErrors
