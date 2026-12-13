; Use tools/distribute.py to compile. No network access is needed at install time.
Unicode True
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID zlib
SetDatablockOptimize on
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\SVG2ASS"
!define MUI_ICON "..\build\SVG2ASS.ico"
!define MUI_UNICON "..\build\SVG2ASS.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装 SVG2ASS"
!define MUI_WELCOMEPAGE_TEXT "本程序将为当前 Windows 用户安装 SVG2ASS ${VERSION}。$\r$\n$\r$\n将位图转换为可编辑的矢量路径，手绘图形并生成 ASS 字幕绘图代码。所有转换均可离线完成。$\r$\n$\r$\n程序会在开始菜单中添加快捷方式。安装前请先关闭正在运行的 SVG2ASS。"
!define MUI_FINISHPAGE_RUN "$INSTDIR\SVG2ASS.exe"
!define MUI_FINISHPAGE_RUN_TEXT "打开 SVG2ASS"
!define MUI_FINISHPAGE_SHOWREADME ""
!define MUI_FINISHPAGE_SHOWREADME_TEXT "创建桌面快捷方式"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION DesktopIcon
Name "SVG2ASS ${VERSION}"
OutFile "${DEST}"
InstallDir "$LOCALAPPDATA\Programs\SVG2ASS"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "SVG2ASS"
VIAddVersionKey "FileDescription" "SVG2ASS 安装程序"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "SVG2ASS • Third party notices are included"
BrandingText "SVG2ASS  /  ${VERSION}"
ShowInstDetails nevershow
ShowUninstDetails nevershow
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Var portable

Function .onInit
  SetShellVarContext current
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "此版本需要 64 位 Windows。" /SD IDOK
    Abort
  ${EndIf}
  StrCpy $portable "0"
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PORTABLE" $1
  ${IfNot} ${Errors}
    StrCpy $portable "1"
    StrCpy $INSTDIR "$EXEDIR\SVG2ASS"
    SetSilent silent
  ${EndIf}
FunctionEnd

Function DesktopIcon
  SetOutPath "$INSTDIR"
  CreateShortCut "$DESKTOP\SVG2ASS.lnk" "$INSTDIR\SVG2ASS.exe"
FunctionEnd

Section "SVG2ASS" SEC_APP
  SetOutPath "$INSTDIR"
  SetOverwrite on
  File /r "${SOURCE}\*.*"
  ${If} $portable == "0"
    SetOutPath "$INSTDIR"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    CreateDirectory "$SMPROGRAMS\SVG2ASS"
    CreateShortCut "$SMPROGRAMS\SVG2ASS\SVG2ASS.lnk" "$INSTDIR\SVG2ASS.exe"
    CreateShortCut "$SMPROGRAMS\SVG2ASS\卸载 SVG2ASS.lnk" "$INSTDIR\Uninstall.exe"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "SVG2ASS"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\SVG2ASS.exe"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "${UNINSTALL_KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
    WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
    WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
    WriteRegDWORD HKCU "${UNINSTALL_KEY}" "EstimatedSize" ${SIZE_KB}
  ${EndIf}
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$SMPROGRAMS\SVG2ASS\SVG2ASS.lnk"
  Delete "$SMPROGRAMS\SVG2ASS\卸载 SVG2ASS.lnk"
  RMDir "$SMPROGRAMS\SVG2ASS"
  Delete "$DESKTOP\SVG2ASS.lnk"
  DeleteRegKey HKCU "${UNINSTALL_KEY}"
  ; Enumerated build files only. Preserve projects, preferences and user-added files.
  !include "${DELETE_LIST}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
