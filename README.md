# ProjectIQ

Creative project intelligence for **Blender**, **DaVinci Resolve** and **After Effects**: a Windows desktop app
that analyses projects, finds performance bottlenecks, applies safe optimisations to a copy, gives creative
recommendations, and organises your local asset library.

Built with Python + PySide6, packaged with PyInstaller and Inno Setup into `ProjectIQ_Setup.exe` by the
`Build & test ProjectIQ_Setup.exe` GitHub Actions workflow (windows-latest). The workflow also installs the app,
launches it, profiles the hardware, runs a real Blender end-to-end analysis and optimisation, and uninstalls it.

**Installer:** every successful build publishes the tested `ProjectIQ_Setup.exe` (with `BUILD_INFO.txt`,
the Windows screenshot, the Blender analysis/optimisation results and an exported HTML report) to the
`release` branch of this repository. It is also attached to each workflow run as the `ProjectIQ_Setup` artifact.

## Architecture

| Area | Module |
|---|---|
| Desktop interface | `projectiq/ui` (pages per workspace, shared widgets, theme) |
| Analysis pipeline | `projectiq/core/analysis.py`, `rules_blender.py`, `rules_video.py`, `findings.py` |
| Reporting | `core/inventory.py` (tables), `core/coverage.py` (inspected/estimated/unavailable), `core/reporting.py` (HTML) |
| Optimisation engine | `core/optimizer.py` + `integrations/blender/optimise_blend.py` |
| Application adapters | `integrations/blender`, `integrations/resolve`, `integrations/aftereffects`, `core/apps.py` |
| Library | `core/library.py` |
| Hardware | `core/hardware.py` |
| Licensing | `core/licensing.py` (public key only; the signing key is never in this repository) |
| Storage | SQLite + settings in `%LOCALAPPDATA%\ProjectIQ`; optimised copies in `Documents\ProjectIQ Optimised` |

## Feature status

**Implemented and tested on Windows**
- Install, desktop and Start-menu shortcuts, first launch, every workspace including Settings, uninstall.
- Blender analysis through Blender itself (background process, auto-run scripts disabled): objects, meshes,
  triangles after modifiers, subdivision levels, Geometry Nodes, particles, duplicate meshes, render-time
  instances, materials and shader complexity, textures and texture memory, image dependencies, lights and
  shadows, volumes, world, engine, samples, denoising, bounces, resolution and other render settings.
- Five-level severities (informational, low, medium, high, critical), health score, hardware-aware bottleneck
  (GPU memory, system memory, compute, decoding, effects, storage speed), and an explicit statement of what was
  inspected, what is estimated and what could not be accessed.
- Smart Optimizer for Blender: writes a separate optimised copy (original verified unchanged by hash), with
  change log and before/after render comparison.
- Hardware profiling: CPU, GPUs and VRAM, RAM, drives (with SSD/HDD/bus type where Windows reports it).

**Implemented, tested with sample files on Linux only (the host applications are not available in CI)**
- DaVinci Resolve `.drp` analysis. Element counts come from the project XML and are labelled as estimates.
- Resolve live analysis via the scripting API (needs Resolve Studio with external scripting enabled).
- After Effects `.aepx` and `.aep` analysis. `.aep` is binary; composition sizes are best-effort and labelled.
  `ProjectIQ_Export.jsx`, run inside After Effects, gives exact data.
- Proxy generation for Resolve and After Effects footage with the bundled FFmpeg.
- Library indexing (read-only), thumbnails, material sets and sphere previews, 3D model viewer, tags,
  favourites, collections, duplicates, dependency inspection.

**Experimental**
- AI Scene Doctor online critique: uses the user's own Anthropic API key and sends data only when the user
  clicks "Ask AI". The built-in visual inspection works offline.

**Limitations**
- Pro licence keys can only be issued with the private signing key that matches the public key in
  `core/licensing.py`. Issuing keys and a storefront are not part of this repository.
- Drive type detection depends on Windows reporting it; virtual machines often report "Unspecified".
