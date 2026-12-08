# ProjectIQ

Creative project intelligence for **Blender**, **DaVinci Resolve** and **After Effects** — a Windows desktop app
that analyses projects, finds performance bottlenecks, applies safe optimisations to a copy, gives creative
recommendations, and organises your local asset library.

Built with Python + PySide6, packaged with PyInstaller and Inno Setup into `ProjectIQ_Setup.exe` by the
`Build & test ProjectIQ_Setup.exe` GitHub Actions workflow (windows-latest), which also installs the app,
launches it, runs a real Blender end-to-end analysis and optimisation, and uninstalls it.
