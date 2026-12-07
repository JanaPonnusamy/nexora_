; Custom NSIS steps for NexTech MediQ Workspace (package.json build.nsis.include).
;
; Default install folder: D:\NexTech\MediQWorkspace on a PC with a fixed D:
; drive (owner 2026-12-07: keep C: free). Fresh installs only: when this app
; already has an install folder on record (upgrade, a folder the user chose) it
; is left alone. No spaces in the path (a silent update's /D=<dir> is cut at a
; space). Same macro as desktop/supplier-stock-client/build/installer.nsh.
!define NEXORA_D_DIR "D:\NexTech\MediQWorkspace"
!macro preInit
  SetRegView 64
  ReadRegStr $0 HKLM "${INSTALL_REGISTRY_KEY}" InstallLocation
  SetRegView 32
  ReadRegStr $1 HKLM "${INSTALL_REGISTRY_KEY}" InstallLocation
  ReadRegStr $2 HKCU "${INSTALL_REGISTRY_KEY}" InstallLocation
  StrCmp "$0$1$2" "" 0 nexora_ddrive_done
  System::Call 'kernel32::GetDriveType(t "D:\") i .r3'
  ; 3 = DRIVE_FIXED (not a DVD / USB stick / network drive).
  IntCmp $3 3 0 nexora_ddrive_done nexora_ddrive_done
  SetRegView 64
  WriteRegExpandStr HKLM "${INSTALL_REGISTRY_KEY}" InstallLocation "${NEXORA_D_DIR}"
  SetRegView 32
  WriteRegExpandStr HKLM "${INSTALL_REGISTRY_KEY}" InstallLocation "${NEXORA_D_DIR}"
  nexora_ddrive_done:
!macroend
