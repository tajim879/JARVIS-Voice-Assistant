# PyInstaller spec -> dist/JARVIS-PC-Agent.exe   (windowed, no console). NOT built in the audit sandbox.
# Build:  pip install pyinstaller cryptography  &&  pyinstaller jarvis_pc_desktop.spec
block_cipher = None
a = Analysis(['main.py'], pathex=['.', '../shared', '../jsr'], binaries=[],
             datas=[('../jsr/jarvis_jsr/runner.js', 'jarvis_jsr')],   # the JavaScript sandbox runner must ship with the exe
             hiddenimports=['tkinter', 'tkinter.ttk', 'tkinter.messagebox', 'tkinter.filedialog',
                            'cryptography.hazmat.primitives.asymmetric.rsa', 'cryptography.x509'],
             hookspath=[], runtime_hooks=[], excludes=[], cipher=block_cipher)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, a.binaries, a.zipfiles, a.datas, name='JARVIS-PC-Agent',
          debug=False, strip=False, upx=False, console=False)
