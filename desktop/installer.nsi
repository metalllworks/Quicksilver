; Quicksilver for Windows: per-user install, no administrator needed.
Unicode true
!define APP "Quicksilver"
!ifndef VERSION
  !define VERSION "2.3.0"
!endif
!ifndef SRC
  !define SRC "dist\win-unpacked"
!endif
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP}"
Name "${APP}"
OutFile "dist\Quicksilver Setup ${VERSION}.exe"
InstallDir "$LOCALAPPDATA\Programs\${APP}"
InstallDirRegKey HKCU "${UNKEY}" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
Icon "dist\.icon-ico\icon.ico"
UninstallIcon "dist\.icon-ico\icon.ico"
Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section "Install"
  nsExec::Exec 'taskkill /im Quicksilver.exe /f'
  SetOutPath "$INSTDIR"
  File /r "${SRC}\*"
  WriteUninstaller "$INSTDIR\Uninstall Quicksilver.exe"
  CreateShortcut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\Quicksilver.exe"
  CreateShortcut "$DESKTOP\${APP}.lnk" "$INSTDIR\Quicksilver.exe"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "Metalworks"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\Quicksilver.exe"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall Quicksilver.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  Exec '"$INSTDIR\Quicksilver.exe"'
SectionEnd

Section "Uninstall"
  nsExec::Exec 'taskkill /im Quicksilver.exe /f'
  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${UNKEY}"
SectionEnd
