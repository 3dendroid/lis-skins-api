# Build with: pyinstaller skin_watcher.spec
a = Analysis(
    ["skin_watcher/__main__.py"],
    pathex=["."],
    datas=[("skin_watcher/assets/images.json.gz", "skin_watcher/assets")],
)
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, name="SkinWatcher", console=False)
