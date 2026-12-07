; Custom NSIS install steps for Nexora Supplier Stock.
;
; 1. Display: set the highest available resolution and keep Display settings
;    ENABLED (clears the NoDispCPL lock that older installers set). The script
;    (packaged via build.extraResources) clears the current user without admin;
;    HKLM is cleared too when run elevated.
; 2. Nexora Device Controller: install/upgrade the SYSTEM service that lets HO
;    start/stop/update the Nexora apps on this PC and replaces the old
;    watchdogs. It enrolls itself the first time a user signs in to this app.
;    Left installed on uninstall: it also manages the Store Agent / HO backend.
;
; 3. Default install folder: D:\NexTech\SupplierStock on a PC with a fixed D:
;    drive (owner 2026-12-07: keep C: free). Fresh installs only: when this app
;    already has an install folder on record (upgrade, HO rollout, a folder the
;    user chose) it is left alone. No spaces in the path: the Device
;    Controller's silent update passes /D=<dir>, which NSIS cuts at a space.
!define NEXORA_D_DIR "D:\NexTech\SupplierStock"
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

!macro customInstall
  DetailPrint "Setting maximum display resolution..."
  nsExec::ExecToLog 'powershell -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\resources\tools\lock-display-resolution.ps1"'
  Pop $0
  DetailPrint "Display resolution step finished (exit $0)."

  IfFileExists "$INSTDIR\resources\controller\NexoraDeviceController.exe" 0 +4
    DetailPrint "Installing Nexora Device Controller..."
    nsExec::ExecToLog '"$INSTDIR\resources\controller\NexoraDeviceController.exe" install-service'
    Pop $0
  DetailPrint "Device Controller step finished (exit $0)."
!macroend
