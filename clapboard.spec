# PyInstaller recipe for Clapboard. Build with:  pyinstaller clapboard.spec --noconfirm
# The result is the folder dist/Clapboard/ (Clapboard.exe on Windows).
from PyInstaller.utils.hooks import collect_data_files

datas = [("static", "static"), ("default_workflows", "default_workflows"), ("LICENSE", ".")]
datas += collect_data_files("imageio_ffmpeg")  # the ffmpeg program that joins clips

a = Analysis(
    ["app.py"],
    pathex=["."],
    datas=datas,
    hiddenimports=["json_repair", "imageio_ffmpeg"],
    excludes=["tkinter", "tools", "resemblyzer", "torch", "numpy.tests"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Clapboard",
    console=True,  # keeps a small window open; closing it quits the app, and error messages stay visible
    icon="assets/clapboard.ico",
    upx=False,  # UPX-packed programs are flagged by antivirus far more often
)
coll = COLLECT(exe, a.binaries, a.datas, name="Clapboard", upx=False)
