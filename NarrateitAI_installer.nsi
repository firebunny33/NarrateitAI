; NarrateitAI NSIS Installer Script
; Current-user install (no admin/UAC required)
; Build with: makensis NarrateitAI_installer.nsi
;
; Prerequisites:
;   - NSIS installed: https://nsis.sourceforge.io/Download
;   - dist\NarrateitAI\ folder present (from PyInstaller build)
;   - assets\icon.ico present

; ============================================================
; General Settings
; ============================================================
Name                "NarrateitAI"
OutFile             "NarrateitAI_Setup_1.0.0.exe"
InstallDir          "$LOCALAPPDATA\NarrateitAI"   ; C:\Users\<you>\AppData\Local\NarrateitAI
InstallDirRegKey    HKCU "Software\NarrateitAI" "InstallPath"
RequestExecutionLevel user                         ; NO UAC prompt

; Compression
SetCompressor       /SOLID lzma
SetCompressorDictSize 64

; Installer icon
Icon                "assets\icon.ico"
UninstallIcon       "assets\icon.ico"

; ============================================================
; Version Info (shows in installer file properties)
; ============================================================
VIProductVersion    "1.0.0.0"
VIAddVersionKey     "ProductName"       "NarrateitAI"
VIAddVersionKey     "ProductVersion"    "1.0.0"
VIAddVersionKey     "FileDescription"   "NarrateitAI Installer"
VIAddVersionKey     "FileVersion"       "1.0.0.0"
VIAddVersionKey     "LegalCopyright"    "Copyright © 2025 NarrateitAI"
VIAddVersionKey     "CompanyName"       "NarrateitAI"

; ============================================================
; Modern UI
; ============================================================
!include "MUI2.nsh"

!define MUI_ICON                    "assets\icon.ico"
!define MUI_UNICON                  "assets\icon.ico"
!define MUI_ABORTWARNING

; Welcome page
!define MUI_WELCOMEPAGE_TITLE       "Welcome to NarrateitAI Setup"
!define MUI_WELCOMEPAGE_TEXT        "This will install NarrateitAI v1.0.0 on your computer.$\r$\n$\r$\nNarrateitAI reads on-screen text aloud using OCR and AI text-to-speech.$\r$\n$\r$\nClick Next to continue."
!insertmacro MUI_PAGE_WELCOME

; Licence page (optional — comment out if you don't have a licence file)
; !insertmacro MUI_PAGE_LICENSE "LICENSE.txt"

; Install directory page
!insertmacro MUI_PAGE_DIRECTORY

; Install progress page
!insertmacro MUI_PAGE_INSTFILES

; Finish page
!define MUI_FINISHPAGE_RUN          "$INSTDIR\NarrateitAI.exe"
!define MUI_FINISHPAGE_RUN_TEXT     "Launch NarrateitAI"
!insertmacro MUI_PAGE_FINISH

; Uninstaller pages
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

; Language
!insertmacro MUI_LANGUAGE "English"

; ============================================================
; Installer Section
; ============================================================
Section "NarrateitAI" SecMain

  SectionIn RO   ; required section, cannot be deselected

  SetOutPath "$INSTDIR"

  ; Copy everything from the PyInstaller dist folder
  File /r "dist\NarrateitAI\*.*"

  ; ---- Registry: remember install path ----
  WriteRegStr HKCU "Software\NarrateitAI" "InstallPath" "$INSTDIR"
  WriteRegStr HKCU "Software\NarrateitAI" "Version"     "1.0.0"

  ; ---- Add/Remove Programs entry (current user) ----
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "DisplayName"          "NarrateitAI"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "DisplayVersion"       "1.0.0"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "Publisher"            "NarrateitAI"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "DisplayIcon"          "$INSTDIR\NarrateitAI.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "UninstallString"      "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "InstallLocation"      "$INSTDIR"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "NoModify"             1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI" \
              "NoRepair"             1

  ; ---- Start Menu shortcut ----
  CreateDirectory "$SMPROGRAMS\NarrateitAI"
  CreateShortcut  "$SMPROGRAMS\NarrateitAI\NarrateitAI.lnk" \
                  "$INSTDIR\NarrateitAI.exe" "" \
                  "$INSTDIR\NarrateitAI.exe" 0

  ; ---- Desktop shortcut ----
  CreateShortcut  "$DESKTOP\NarrateitAI.lnk" \
                  "$INSTDIR\NarrateitAI.exe" "" \
                  "$INSTDIR\NarrateitAI.exe" 0

  ; ---- Write uninstaller ----
  WriteUninstaller "$INSTDIR\Uninstall.exe"

SectionEnd

; ============================================================
; Uninstaller Section
; ============================================================
Section "Uninstall"

  ; Remove installed files
  RMDir /r "$INSTDIR"

  ; Remove Start Menu shortcut
  Delete "$SMPROGRAMS\NarrateitAI\NarrateitAI.lnk"
  RMDir  "$SMPROGRAMS\NarrateitAI"

  ; Remove Desktop shortcut
  Delete "$DESKTOP\NarrateitAI.lnk"

  ; Remove registry entries
  DeleteRegKey HKCU "Software\NarrateitAI"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\NarrateitAI"

  ; Note: %APPDATA%\NarrateitAI (logs, lock file) is intentionally
  ; left behind so users don't lose crash logs.
  ; If you want to remove it too, uncomment the line below:
  ; RMDir /r "$APPDATA\NarrateitAI"

SectionEnd
