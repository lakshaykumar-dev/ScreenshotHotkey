# ScreenshotHotkey

A small Windows tool for screenshots and screen recordings from a hotkey.

| Hotkey | Action |
|---|---|
| **Alt+S** | Screenshot: saved as PNG and copied to the clipboard |
| **Alt+1** | Start recording; press again to stop and save as MP4 |

- Captures the monitor the active window is on, without the taskbar. Works with any resolution, taskbar position or display scaling.
- Files are named after the active window plus a timestamp, e.g. `Untitled - Notepad_20261208_101500.png`.
- Saved to `Pictures\Screenshots` by default. A Windows notification confirms each save.
- Recordings are video only (15 fps, no audio).

## Download

Get `ScreenshotHotkey.exe` from the [latest release](https://github.com/lakshaykumar-dev/ScreenshotHotkey/releases/latest) and double-click it. Nothing else to install.

To save somewhere else, pass a folder:

```
ScreenshotHotkey.exe D:\Shots
```

Close the window or click **Quit** to stop. A recording in progress is saved first.

## Run from source

Requires Python 3.10+ on Windows.

```
pip install -r requirements.txt
python snap.py
```

## Build the exe

```
pip install pyinstaller
python -m PyInstaller --noconfirm ScreenshotHotkey.spec
```

The exe lands in `dist\`.

## Notes

- Hotkeys don't fire while an app running as administrator is focused, unless this tool is also run as administrator.
- Some antivirus tools flag the exe because it listens for key presses.
