"""Alt+S saves a screenshot, Alt+1 starts/stops a screen recording. Close the window to quit."""
import ctypes
import ctypes.wintypes
import io
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path

import imageio_ffmpeg
import keyboard
from PIL import ImageGrab

OUT_DIR = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home() / "Pictures" / "Screenshots")
SHOT_KEY, RECORD_KEY = "alt+s", "alt+1"
FPS = 15
# PyInstaller unpacks bundled files into _MEIPASS; fall back to the script folder when run from source
ICON = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "icon.ico"
# real pixel coordinates, otherwise display scaling (125%, 150%) makes the work-area crop wrong
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except (AttributeError, OSError):  # shcore.dll missing before Windows 8.1
    ctypes.windll.user32.SetProcessDPIAware()


def active_window_title():
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    # strip characters Windows forbids in file names
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", buf.value).strip(" .")
    return title[:100] or "screenshot"


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", ctypes.wintypes.RECT),
                ("rcWork", ctypes.wintypes.RECT), ("dwFlags", ctypes.c_ulong)]


def active_work_area():
    """Bounds of the monitor holding the active window, minus the taskbar."""
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.restype = ctypes.c_void_p
    user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MONITORINFO)]
    mon = user32.MonitorFromWindow(user32.GetForegroundWindow(), 2)  # MONITOR_DEFAULTTONEAREST
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(mon, ctypes.byref(info))
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def new_path(ext):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # timestamp suffix so repeated captures of the same window don't overwrite
    return OUT_DIR / f"{active_window_title()}_{datetime.now():%Y%m%d_%H%M%S}.{ext}"


def snap():
    path = new_path("png")
    img = ImageGrab.grab(bbox=active_work_area(), all_screens=True)
    img.save(path)  # save first so a clipboard failure never loses the shot
    copy_to_clipboard(img)
    notify("Screenshot saved", path.name)
    return path


def copy_to_clipboard(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]  # CF_DIB = BMP without its 14-byte file header
    k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
    # 64-bit handles: without these ctypes truncates pointers to int
    k32.GlobalAlloc.restype = k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    h = k32.GlobalAlloc(0x0042, len(data))  # GMEM_MOVEABLE | GMEM_ZEROINIT
    ctypes.memmove(k32.GlobalLock(h), data, len(data))
    k32.GlobalUnlock(h)
    if not u32.OpenClipboard(None):
        raise OSError("clipboard is busy")
    try:
        u32.EmptyClipboard()
        u32.SetClipboardData(8, h)  # CF_DIB; Windows owns h from here
    finally:
        u32.CloseClipboard()


class Recorder:
    """Screen recording done by the ffmpeg binary bundled with imageio-ffmpeg (gdigrab, no audio)."""

    def __init__(self):
        self.proc = self.path = None

    def start(self):
        left, top, right, bottom = active_work_area()
        w, h = (right - left) // 2 * 2, (bottom - top) // 2 * 2  # H.264 needs even dimensions
        self.path = new_path("mp4")
        self.proc = subprocess.Popen(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y",
             "-f", "gdigrab", "-framerate", str(FPS), "-offset_x", str(left), "-offset_y", str(top),
             "-video_size", f"{w}x{h}", "-i", "desktop",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(self.path)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def stop(self):
        proc, self.proc = self.proc, None
        proc.stdin.write(b"q")  # graceful stop so ffmpeg finalises the mp4
        proc.stdin.close()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        if proc.returncode != 0 or not self.path.exists():
            raise RuntimeError(f"recording failed (ffmpeg exit {proc.returncode})")
        notify("Recording saved", self.path.name)
        return self.path


# Tray balloon via PowerShell, no extra dependency; text passed by env vars so it's never parsed as code.
NOTIFY_PS = (
    "Add-Type -AssemblyName System.Windows.Forms;"
    "$n=New-Object System.Windows.Forms.NotifyIcon;"
    "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
    "$n.ShowBalloonTip(3000,$env:SNAP_TITLE,$env:SNAP_FILE,'Info');"
    "Start-Sleep 4;$n.Dispose()"
)


def notify(title, name):
    subprocess.Popen(
        ["powershell", "-NoProfile", "-Command", NOTIFY_PS],
        env={**os.environ, "SNAP_TITLE": title, "SNAP_FILE": name},
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def on_shot():
    try:
        events.put(f"Saved: {snap().name}")
    except Exception as e:
        events.put(f"Error: {e}")


def on_record():
    with record_lock:  # a second Alt+1 waits instead of racing start/stop
        try:
            if recorder.proc:
                events.put(f"Recording saved: {recorder.stop().name}")
            else:
                recorder.start()
                events.put(f"Recording... press {RECORD_KEY.title()} again to stop")
        except Exception as e:
            events.put(f"Error: {e}")


def in_thread(fn):
    # stopping ffmpeg takes a moment; keep it off keyboard's hook thread so typing never lags
    return lambda: threading.Thread(target=fn, daemon=True).start()


def poll():
    # hotkeys fire on other threads; tkinter must only be touched from the main thread
    while not events.empty():
        status.set(events.get())
    root.after(200, poll)


def quit_app():
    with record_lock:
        if recorder.proc:
            recorder.stop()  # finalise an in-progress recording instead of leaving a broken file
    root.destroy()


events = queue.Queue()
recorder, record_lock = Recorder(), threading.Lock()
root = tk.Tk()
root.title("Screenshot Hotkey")
root.iconbitmap(ICON)
root.resizable(False, False)
root.protocol("WM_DELETE_WINDOW", quit_app)
tk.Label(root, text=f"{SHOT_KEY.title()}: screenshot    {RECORD_KEY.title()}: start / stop recording").pack(padx=16, pady=(14, 4))
tk.Label(root, text=f"Folder: {OUT_DIR}", fg="gray").pack(padx=16)
status = tk.StringVar(value="Waiting...")
tk.Label(root, textvariable=status, fg="#2563eb", wraplength=420).pack(padx=16, pady=8)
tk.Button(root, text="Quit", width=10, command=quit_app).pack(pady=(0, 14))

keyboard.add_hotkey(SHOT_KEY, on_shot)
keyboard.add_hotkey(RECORD_KEY, in_thread(on_record))
poll()
root.mainloop()
