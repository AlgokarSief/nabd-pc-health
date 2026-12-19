# Nabd PC Health — نبض الجهاز

A small Windows desktop utility (Python + Qt) that shows what is eating your PC: disk
space, safe cleanup targets, and live CPU / RAM / GPU readings. Arabic UI, dark theme.

## Download

Grab **NabdPCHealth.exe** from the [Releases](../../releases) page and double-click it.
No installation and no Python needed. Windows SmartScreen may warn about an unsigned
app: *More info → Run anyway*.

## What it does

| Screen | Shows |
|---|---|
| **Drives** — الأقراص | Every drive with total / used / free, a bar, and a warning when free space drops below 15% |
| **Cleanup** — التنضيف | Sizes of the safe-to-clear locations (user temp, Windows temp, Recycle Bin, browser caches, Windows update leftovers) before anything is touched. You tick what to remove and confirm; nothing is ever deleted on its own |
| **Health** — صحة الجهاز | GPU temperature / usage / VRAM / power through `nvidia-smi`, CPU and RAM usage with live graphs, the processes using the most memory, and which programs are using the graphics card (per-process GPU share from the Windows *GPU Engine* performance counters, not `nvidia-smi`) |

Some cleanup locations (Windows Temp, Windows Update leftovers) need administrator rights.
The app marks those rows and offers a "run as administrator" button in the sidebar.

## Safety

- Only the listed locations are touched, and a guard refuses drive roots and system folders.
- Deleting needs a tick plus a confirmation dialog that shows every path and size.
- Files in use are skipped instead of forced.
- The Recycle Bin is emptied through the Windows API, not by deleting files by hand.

## Run from source

```bat
pip install -r requirements.txt
python nabd.py
```

The Windows exe is built by GitHub Actions (`windows-latest`, PyInstaller one-file) on every
push to `main` and attached to the release automatically. The build also bundles the
IBM Plex Sans Arabic font so the Arabic renders the same everywhere.
