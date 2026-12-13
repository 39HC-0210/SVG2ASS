# -*- mode: python ; coding: utf-8 -*-
"""Build both executables with one shared, replaceable set of Qt DLLs."""
from pathlib import Path
import sys

root = Path(SPECPATH).parent
src = root / 'src'
sys.path.insert(0, str(src))
from svg2ass import VERSION
from PyInstaller.utils.win32.versioninfo import (
    VSVersionInfo, FixedFileInfo, StringFileInfo, StringTable, StringStruct, VarFileInfo, VarStruct)

def info(name, description):
    version = tuple(int(n) for n in VERSION.split('.')) + (0,)
    fields = {'FileDescription':description, 'OriginalFilename':name+'.exe','InternalName':name,
              'FileVersion': VERSION, 'ProductVersion':VERSION, 'ProductName':'SVG2ASS'}
    return VSVersionInfo(ffi=FixedFileInfo(filevers=version,prodvers=version,mask=0x3f,
              flags=2,OS=0x40004,fileType=1,subtype=0,date=(0,0)),
              kids=[StringFileInfo([StringTable('080404B0',[StringStruct(k,v) for k,v in fields.items()])]),
                    VarFileInfo([VarStruct('Translation',[2052,1200])])])

a = Analysis([str(src/'main.py'),str(src/'console.py')],
    pathex=[str(src)], binaries=[],
    datas=[],
    hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['PyQt5','PyQt6','PySide2','scipy','matplotlib','PIL','psutil','yaml','charset_normalizer',
              'PySide6.QtNetwork','PySide6.QtQml','PySide6.QtQuick','tkinter'],
    noarchive=False, optimize=0)

def keep(entry):
    f = entry[0].lower().replace('\\','/')
    # Windows 10/11 already provide the Universal CRT and API-set shims.
    if f.startswith('api-ms-win-') or f=='ucrtbase.dll':
        return False
    if f.startswith('pyside6/plugins/'):
        return (f.split('/')[-1] in {'qgif.dll','qico.dll','qjpeg.dll','qsvg.dll','qtga.dll',
            'qtiff.dll','qwebp.dll','qsvgicon.dll','qwindows.dll','qoffscreen.dll',
            'qminimal.dll','qmodernwindowsstyle.dll'})
    if f.startswith('pyside6/translations/'):
        return f.endswith(('qtbase_zh_cn.qm','qt_zh_cn.qm'))
    if f.startswith('pyside6/qt6') and f.endswith('.dll'):
        return f.split('/')[-1] in {'qt6core.dll','qt6gui.dll','qt6widgets.dll','qt6svg.dll'}
    return f != 'pyside6/opengl32sw.dll'

a.datas = [item for item in a.datas if keep(item)]
a.binaries = [item for item in a.binaries if keep(item)]
pyz = PYZ(a.pure)
def executable(name, script, description, console):
    other = {'main','console'} - {script}
    scripts = [item for item in a.scripts if item[0] not in other]
    assert scripts[-1][0] == script, scripts
    return EXE(pyz,scripts,[],exclude_binaries=True,name=name,debug=False,
        bootloader_ignore_signals=False,strip=False,upx=False,console=console,
        icon=str(root/'build'/'SVG2ASS.ico'),version=info(name,description))

gui = executable('SVG2ASS','main','SVG2ASS 矢量绘图与位图描摹', False)
cli = executable('SVG2ASS-CLI','console','SVG2ASS 批量转换工具', True)
coll = COLLECT(gui,cli,a.binaries,a.datas,strip=False,upx=False, name='SVG2ASS')
