!macro MaimiInstallHelpers
  Function MaimiNotifyFailure
    ; Release the temporary working directory before NSIS removes its plugins.
    SetOutPath "$TEMP"
    ; Preserve unattended /S for IT. Interactive updates also use /S, but
    ; their parent application has already exited, even on older releases.
    ${If} ${Silent}
      ${If} ${isUpdated}
        ${If} $RestartStatusJob != ""
        ${AndIf} $RestartStatusJob != 0
          System::Call 'kernel32::CloseHandle(p $RestartStatusJob)'
          StrCpy $RestartStatusJob 0
        ${EndIf}
        System::Call 'user32::MessageBoxW(p 0, w "$maimiIssue$\r$\n$\r$\n请重新运行安装包。若仍失败，请联系公司 IT。", w "麦米办公助手更新未完成", i 0x50010) i'
      ${EndIf}
    ${Else}
      MessageBox MB_OK|MB_ICONSTOP "$maimiIssue"
    ${EndIf}
    SetErrorLevel 2
    Quit
  FunctionEnd

  Function MaimiClearJournal
    DeleteRegValue HKCU "${INSTALL_REGISTRY_KEY}" MaimiPendingLocation
    DeleteRegValue HKCU "${INSTALL_REGISTRY_KEY}" MaimiPendingRoot
    DeleteRegValue HKCU "${INSTALL_REGISTRY_KEY}" MaimiCommittedRoot
    ClearErrors
  FunctionEnd

  ; The only recursive discard is the new private staging directory we
  ; created for this run. Never clear INSTDIR or an old install recursively.
  Function MaimiDiscardStage
    StrCmp $maimiRoot "" done
    StrCmp $maimiStage "$maimiRoot\new" 0 done
    System::Call 'kernel32::GetFileAttributesW(w "$maimiRoot") i .r0'
    IntOp $0 $0 & 0x410
    StrCmp $0 16 0 done
    System::Call 'kernel32::GetFileAttributesW(w "$maimiStage") i .r0'
    IntOp $0 $0 & 0x410
    IntCmp $0 16 0 done done
    RMDir /r "\\?\$maimiStage"
    ClearErrors
    System::Call 'kernel32::GetFileAttributesW(w "$maimiStage") i .r0'
    StrCmp $0 -1 0 queued
    Delete "$maimiRoot\.maimi-stage.ini"
    RMDir "$maimiRoot"
    Goto done
    queued:
    WriteRegStr HKCU "${INSTALL_REGISTRY_KEY}" MaimiInterruptedStage "$maimiRoot"
    done:
    ClearErrors
  FunctionEnd

  ; A forced exit or a persistent directory lock can leave a complete stage
  ; behind. Retire only names in the freshly verified payload, on the next
  ; install to this same location. Never recursively remove a recovered path.
  Function MaimiRetireInterruptedStage
    ReadRegStr $1 HKCU "${INSTALL_REGISTRY_KEY}" MaimiInterruptedStage
    StrCmp $1 "" done
    StrCmp $1 $maimiRoot done
    StrCpy $2 "$INSTDIR.maimi-"
    Call MaimiValidateStage
    IfErrors done
    System::Call 'kernel32::GetFileAttributesW(w "$1\new") i .r3'
    IntOp $3 $3 & 0x410
    StrCmp $3 16 0 done
    System::Call 'kernel32::GetFileAttributesW(w "$1\previous") i .r3'
    StrCmp $3 -1 0 done
    Push $maimiBackup
    Push $INSTDIR
    StrCpy $maimiBackup "$1\new"
    StrCpy $INSTDIR $maimiStage
    StrCpy $maimiLivePhase "正在核对上次未完成的安装"
    StrCpy $maimiLiveCount 0
    Push ""
    Call MaimiRetireTree
    Pop $INSTDIR
    Pop $maimiBackup
    ClearErrors
    RMDir "$1\new"
    IfErrors done
    Delete "$1\.maimi-stage.ini"
    RMDir "$1"
    IfErrors done
    DeleteRegValue HKCU "${INSTALL_REGISTRY_KEY}" MaimiInterruptedStage
    done:
      ClearErrors
  FunctionEnd

  ; Walk the previous snapshot using the new application as a whitelist.
  ; Do not traverse junctions, follow symlinks or remove unmatched paths.
  ; Extended paths are needed for packaged Node dependencies on Windows.
  Function MaimiRetireTree
    Exch $0
    Push $1
    Push $2
    Push $3
    Push $4
    Push $5
    StrCpy $5 "\\?\$maimiBackup$0"
    ClearErrors
    FindFirst $1 $2 "$5\*"
    IfErrors done
    next:
      StrCmp $2 "" close
      StrCmp $2 "." advance
      StrCmp $2 ".." advance
      StrCmp $maimiLiveText 0 MaimiRetireNoUpdate
      IntOp $maimiLiveCount $maimiLiveCount + 1
      IntOp $3 $maimiLiveCount & 127
      StrCmp $3 0 0 MaimiRetireNoUpdate
        SendMessage $maimiLiveText 0x000C 0 "STR:$maimiLivePhase  ·  已检查 $maimiLiveCount 项"
        !ifdef MAIMI_PAYLOAD_ENTRIES
          ; Do not count a previous interrupted stage twice. The old tree
          ; can contain more files than the new one, so cap this phase.
          StrCmp $maimiLiveBar 0 MaimiRetireNoUpdate
          StrCmp $maimiLiveRetiring 1 0 MaimiRetireNoUpdate
          StrCpy $3 $maimiLiveCount
          IntCmp $3 ${MAIMI_PAYLOAD_ENTRIES} +2 +2 0
            StrCpy $3 ${MAIMI_PAYLOAD_ENTRIES}
          System::Call 'kernel32::MulDiv(i r3, i 2300, i ${MAIMI_PAYLOAD_ENTRIES}) i.r3'
          IntOp $3 $3 + 7500
          SendMessage $maimiLiveBar 0x402 $3 0
        !endif
      MaimiRetireNoUpdate:
      System::Call 'kernel32::GetFileAttributesW(w "$5\$2") i .r3'
      System::Call 'kernel32::GetFileAttributesW(w "\\?\$INSTDIR$0\$2") i .r4'
      IntOp $3 $3 & 0x410
      IntOp $4 $4 & 0x410
      StrCmp $3 $4 0 advance
      StrCmp $3 0 removeFile
      StrCmp $3 16 0 advance
      Push "$0\$2"
      Call MaimiRetireTree
      System::Call 'kernel32::RemoveDirectoryW(w "$5\$2") i'
      Goto advance
      removeFile:
        System::Call 'kernel32::DeleteFileW(w "$5\$2") i'
      advance:
        FindNext $1 $2
        Goto next
    close:
      FindClose $1
    done:
    Pop $5
    Pop $4
    Pop $3
    Pop $2
    Pop $1
    Pop $0
    ClearErrors
  FunctionEnd
!macroend
