; Quicksilver for Windows: per-user install, no administrator needed.
Unicode true
!define APP "Quicksilver"
!ifndef VERSION
  !define VERSION "3.0.0"
!endif
!ifndef SRC
  !define SRC "dist\win\Quicksilver"
!endif
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APP}"
Name "${APP}"
OutFile "dist\Quicksilver-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\${APP}"
InstallDirRegKey HKCU "${UNKEY}" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
Icon "build\win\app.ico"
UninstallIcon "build\win\app.ico"
Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section "Install"
  nsExec::Exec 'taskkill /im Quicksilver.exe /f'
  ; files left by the Electron builds (2.x)
  RMDir /r "$INSTDIR\resources"
  RMDir /r "$INSTDIR\locales"
  Delete "$INSTDIR\*.pak"
  Delete "$INSTDIR\icudtl.dat"
  Delete "$INSTDIR\snapshot_blob.bin"
  Delete "$INSTDIR\v8_context_snapshot.bin"
  Delete "$INSTDIR\ffmpeg.dll"
  Delete "$INSTDIR\d3dcompiler_47.dll"
  Delete "$INSTDIR\vk_swiftshader.dll"
  Delete "$INSTDIR\vk_swiftshader_icd.json"
  Delete "$INSTDIR\vulkan-1.dll"
  Delete "$INSTDIR\LICENSES.chromium.html"
  Delete "$INSTDIR\LICENSE.electron.txt"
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
  !include "build\win\uninstall-files.nsh"
  Delete "$INSTDIR\Uninstall Quicksilver.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNKEY}"
SectionEnd
