# Floating Notes for Autodesk Fusion

A lightweight, floating sticky-notes palette for **Autodesk Fusion** that saves project-specific notes directly inside `.f3d` design files.

## Features

- **Per-project storage:** Notes are embedded directly inside the active 3D design (`design.attributes`), so they travel with your `.f3d` file across devices and cloud versions.
- **Auto-save to model:** Changes are automatically written to the active design 500 ms after you stop typing (remember to save the Fusion document with `Ctrl+S` / `Cmd+S` to persist changes to the cloud/disk).
- **Multi-document aware:** Automatically switches notes when you switch between open tabs/designs.
- **Non-intrusive floating window:** Roll up the palette using Fusion's native title-bar shade button (`–` / `+`), dock it, or toggle visibility anytime from the Quick Access Toolbar (top-left) or **Design > Utilities > Add-Ins**.
- **Persistent layout:** Remembers window position and size locally across sessions (`settings.json`).
- **Light & Dark theme support:** Automatically adapts to your system color scheme.

## Installation

1. Download or clone this repository into your Autodesk Fusion **AddIns** directory:
   - **Windows:** `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\`
   - **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/`
2. Ensure the folder is named `FloatingNotes` and contains:
   ```text
   FloatingNotes/
   ├── FloatingNotes.manifest
   ├── FloatingNotes.py
   ├── palette/
   │   └── notes.html
   └── resources/
       ├── 16x16.png
       └── 32x32.png
