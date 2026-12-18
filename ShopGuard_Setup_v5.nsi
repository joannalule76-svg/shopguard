Unicode true
Name "ShopGuard"
OutFile "D:\shopguard\ShopGuard_Setup_v5.exe"
InstallDir "$LOCALAPPDATA\Programs\ShopGuard"
RequestExecutionLevel user

Page directory
Page instfiles

UninstPage uninstConfirm
UninstPage instfiles

Section "ShopGuard"
    SetOutPath "$INSTDIR"
    File /r "D:\shopguard\dist_v5\ShopGuard\*.*"

    CreateShortcut "$SMPROGRAMS\ShopGuard.lnk" "$INSTDIR\ShopGuard.exe"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
SectionEnd

Section "Uninstall"
    Delete "$SMPROGRAMS\ShopGuard.lnk"
    Delete "$INSTDIR\ShopGuard.exe"
    RMDir /r "$INSTDIR\_internal"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd



