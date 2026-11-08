"""Pure Win32 `ctypes` System Tray Icon Controller and Dynamic `.ico` Generator for Redroom (:5180).

Zero third-party GUI dependencies (`pystray` / `Pillow` not required). Uses `Shell_NotifyIconW`
on a dedicated Win32 message-pump thread with `TaskbarCreated` recovery, `uID = port` (`5180`),
native balloon notifications (`NIF_INFO`), and dynamic Idle (`#ef4444` Crimson) / Busy (`#f59e0b` Amber)
/ Error (`#dc2626`) state icons.
"""
import atexit
import ctypes
import ctypes.wintypes as wt
import math
import os
import struct
import subprocess
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from redroom import __version__
from redroom.core.shortcuts import get_icon_ico_path

APP_USER_MODEL_ID = "StreamItAll.Redroom"
MOTHER_SUPERVISOR_MUTEX_NAMES = (
    r"Global\Mother_Supervisor_Active",
    r"Local\Mother_Supervisor_Active",
)
ICONS_DIR = Path(__file__).resolve().parent / "static" / "icons"

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20

WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

NIIF_NONE = 0x00000000
NIIF_INFO = 0x00000001
NIIF_WARNING = 0x00000002

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_GRAYED = 0x00000001
MF_DISABLED = 0x00000002
MF_SEPARATOR = 0x00000800
MF_CHECKED = 0x00000008
MF_UNCHECKED = 0x00000000
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

CMD_OPEN_APP = 1001
CMD_OPEN_BROWSER = 1002
CMD_TOGGLE_WATCHER = 1003
CMD_CLEAN_TEMP = 1004
CMD_OPEN_LOGS = 1005
CMD_QUIT_ENGINE = 1006

if os.name == "nt":
    LRESULT = ctypes.c_ssize_t
    ULONG_PTR = ctypes.c_size_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wt.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON),
            ("hCursor", wt.HANDLE),
            ("hbrBackground", wt.HBRUSH),
            ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("hWnd", wt.HWND),
            ("uID", wt.UINT),
            ("uFlags", wt.UINT),
            ("uCallbackMessage", wt.UINT),
            ("hIcon", wt.HICON),
            ("szTip", wt.WCHAR * 128),
            ("dwState", wt.DWORD),
            ("dwStateMask", wt.DWORD),
            ("szInfo", wt.WCHAR * 256),
            ("uTimeoutOrVersion", wt.UINT),
            ("szInfoTitle", wt.WCHAR * 64),
            ("dwInfoFlags", wt.DWORD),
        ]


def _truncate_tip(text: str, limit: int = 127) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)] + "..."


def is_managed_by_mother() -> bool:
    """Returns True when Redroom is managed by Mother Supervisor (env var or active Win32 named mutex)."""
    env_val = (os.environ.get("REDROOM_MANAGED_BY_MOTHER") or os.environ.get("MANAGED_BY_MOTHER") or "").strip().lower()
    if env_val in ("1", "true", "yes", "on"):
        return True
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            SYNCHRONIZE = 0x00100000
            for mtx_name in MOTHER_SUPERVISOR_MUTEX_NAMES:
                h = kernel32.OpenMutexW(SYNCHRONIZE, False, mtx_name)
                if h:
                    kernel32.CloseHandle(h)
                    return True
        except Exception:
            pass
    return False


def _clamp_byte(val: float) -> int:
    return max(0, min(255, int(round(val))))


def _lerp_color(c0: Tuple[int, int, int], c1: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    tc = max(0.0, min(1.0, t))
    return (
        _clamp_byte(c0[0] + (c1[0] - c0[0]) * tc),
        _clamp_byte(c0[1] + (c1[1] - c0[1]) * tc),
        _clamp_byte(c0[2] + (c1[2] - c0[2]) * tc),
    )


def _rounded_rect_sdf(px: float, py: float, cx: float, cy: float, half_w: float, half_h: float, radius: float) -> float:
    qx = abs(px - cx) - (half_w - radius)
    qy = abs(py - cy) - (half_h - radius)
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    inside = min(max(qx, qy), 0.0)
    return outside + inside - radius


def _sample_redroom_icon_rgba(nx: float, ny: float, mode: str) -> Tuple[int, int, int, int]:
    bg_dist = _rounded_rect_sdf(nx, ny, 256.0, 256.0, 244.0, 244.0, 108.0)
    if bg_dist > 1.0:
        return (0, 0, 0, 0)

    diag_t = (nx + ny) / 1024.0
    r, g, b = _lerp_color((127, 29, 29), (15, 23, 42), diag_t)

    ring_dist = abs(_rounded_rect_sdf(nx, ny, 256.0, 256.0, 206.0, 206.0, 80.0))
    if ring_dist <= 6.0:
        ring_alpha = max(0.0, 1.0 - (ring_dist / 6.0)) * 0.45
        r = _clamp_byte(r * (1.0 - ring_alpha) + 239 * ring_alpha)
        g = _clamp_byte(g * (1.0 - ring_alpha) + 68 * ring_alpha)
        b = _clamp_byte(b * (1.0 - ring_alpha) + 68 * ring_alpha)

    # Center crimson aperture / play-iris motif
    center_dist = math.hypot(nx - 256.0, ny - 256.0)
    if 64.0 <= center_dist <= 118.0:
        r, g, b = _lerp_color((248, 113, 113), (239, 68, 68), diag_t)
    elif center_dist < 42.0:
        r, g, b = (239, 68, 68)

    # Top-right status badge dot: Crimson (#ef4444) when idle, Amber (#fbbf24) when busy, Bright Red/White when error
    dot_cx, dot_cy = (380.0, 138.0) if mode in ("busy", "error") else (368.0, 148.0)
    dot_radius = 52.0 if mode in ("busy", "error") else 32.0
    dot_dist = math.hypot(nx - dot_cx, ny - dot_cy)
    if mode == "busy" and dot_dist <= dot_radius + 14.0:
        if dot_dist <= dot_radius:
            r, g, b = _lerp_color((253, 224, 71), (245, 158, 11), dot_dist / dot_radius)
        else:
            halo_t = max(0.0, 1.0 - (dot_dist - dot_radius) / 14.0) * 0.75
            r = _clamp_byte(r * (1.0 - halo_t) + 15 * halo_t)
            g = _clamp_byte(g * (1.0 - halo_t) + 23 * halo_t)
            b = _clamp_byte(b * (1.0 - halo_t) + 42 * halo_t)
    elif mode == "error" and dot_dist <= dot_radius + 14.0:
        if dot_dist <= dot_radius:
            r, g, b = (255, 255, 255) if dot_dist <= 18.0 else (220, 38, 38)
        else:
            halo_t = max(0.0, 1.0 - (dot_dist - dot_radius) / 14.0) * 0.85
            r = _clamp_byte(r * (1.0 - halo_t) + 15 * halo_t)
            g = _clamp_byte(g * (1.0 - halo_t) + 23 * halo_t)
            b = _clamp_byte(b * (1.0 - halo_t) + 42 * halo_t)
    elif mode == "idle" and dot_dist <= dot_radius:
        r, g, b = (239, 68, 68)

    edge_alpha = 255
    if bg_dist > -1.0:
        edge_alpha = _clamp_byte((1.0 - (bg_dist + 1.0) / 2.0) * 255.0)
    return (r, g, b, edge_alpha)


def _build_ico_bytes(mode: str, sizes: Tuple[int, ...] = (16, 32)) -> bytes:
    frames = []
    for size in sizes:
        scale = 512.0 / float(size)
        xor_buf = bytearray(size * size * 4)
        and_stride = ((size + 31) // 32) * 4
        and_buf = bytearray(and_stride * size)
        for py in range(size):
            dib_row = (size - 1) - py
            row_offset = dib_row * size * 4
            and_row_offset = dib_row * and_stride
            for px in range(size):
                sr, sg, sb, sa = _sample_redroom_icon_rgba((px + 0.5) * scale, (py + 0.5) * scale, mode)
                if sa == 0:
                    and_buf[and_row_offset + (px >> 3)] |= 0x80 >> (px & 7)
                idx = row_offset + px * 4
                xor_buf[idx] = sb
                xor_buf[idx + 1] = sg
                xor_buf[idx + 2] = sr
                xor_buf[idx + 3] = sa
        bmi = struct.pack(
            "<IIIHHIIIIII",
            40,
            size,
            size * 2,
            1,
            32,
            0,
            len(xor_buf) + len(and_buf),
            0,
            0,
            0,
            0,
        )
        frames.append((size, bmi + bytes(xor_buf) + bytes(and_buf)))

    header = struct.pack("<HHH", 0, 1, len(frames))
    dir_entries = []
    offset = 6 + 16 * len(frames)
    payloads = []
    for sz, data in frames:
        b_sz = 0 if sz >= 256 else sz
        dir_entries.append(struct.pack("<BBBBHHII", b_sz, b_sz, 0, 0, 1, 32, len(data), offset))
        payloads.append(data)
        offset += len(data)
    return header + b"".join(dir_entries) + b"".join(payloads)


def ensure_tray_state_icons() -> Tuple[Path, Path, Path]:
    """Ensures `redroom-idle.ico`, `redroom-active.ico`, and `redroom-error.ico` exist on disk."""
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    idle_p = ICONS_DIR / "redroom-idle.ico"
    busy_p = ICONS_DIR / "redroom-active.ico"
    err_p = ICONS_DIR / "redroom-error.ico"
    base_ico = get_icon_ico_path()
    try:
        if not idle_p.exists():
            if base_ico.exists():
                idle_p.write_bytes(base_ico.read_bytes())
            else:
                idle_p.write_bytes(_build_ico_bytes("idle"))
        if not busy_p.exists():
            busy_p.write_bytes(_build_ico_bytes("busy"))
        if not err_p.exists():
            err_p.write_bytes(_build_ico_bytes("error"))
    except OSError:
        pass
    return idle_p, busy_p, err_p


class RedroomSystemTray:
    """Native Windows notification-area icon and context menu for the Redroom daemon."""

    def __init__(
        self,
        port: int,
        on_open_app: Callable[[], None],
        is_watcher_active: Callable[[], bool],
        on_toggle_watcher: Callable[[], None],
        on_clean_temp: Callable[[], None],
        get_log_dir: Callable[[], Path],
        on_shutdown: Callable[[], None],
        get_live_status: Optional[Callable[[], Dict[str, Any]]] = None,
        uid: Optional[int] = None,
        poll_interval_seconds: float = 2.0,
    ) -> None:
        self.port = int(port)
        self.uid = int(uid if uid is not None else self.port)
        self.on_open_app = on_open_app
        self.is_watcher_active = is_watcher_active
        self.on_toggle_watcher = on_toggle_watcher
        self.on_clean_temp = on_clean_temp
        self.get_log_dir = get_log_dir
        self.on_shutdown = on_shutdown
        self.get_live_status = get_live_status
        self.poll_interval_seconds = max(0.5, float(poll_interval_seconds))

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self._hwnd: Optional[int] = None
        self._nid: Optional[Any] = None
        self._icon_added = False
        self._wm_taskbar_created = 0
        self._hicon_idle: Optional[Any] = None
        self._hicon_active: Optional[Any] = None
        self._hicon_error: Optional[Any] = None
        self._current_mode = "idle"
        self._current_tip = f"Redroom (:{self.port}) | Idle"
        self._menu_status_line = "Status: Online — Idle"
        self._thread: Optional[threading.Thread] = None
        self._monitor_thread: Optional[threading.Thread] = None
        self._wndproc_ref = None
        self._running = False

    def start(self) -> bool:
        if os.name != "nt" or self._running:
            return False
        ensure_tray_state_icons()
        self._stop_event.clear()
        self._ready_event.clear()
        self._running = True
        self._thread = threading.Thread(target=self._run_win32_loop, daemon=True, name="rr-win32-tray")
        self._thread.start()
        self._ready_event.wait(timeout=2.5)
        if not self._hwnd:
            self._running = False
            return False
        atexit.register(self.stop)
        self._monitor_thread = threading.Thread(target=self._run_status_monitor, daemon=True, name="rr-tray-monitor")
        self._monitor_thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        if os.name != "nt":
            return
        with self._lock:
            hwnd = self._hwnd
        if hwnd:
            try:
                ctypes.windll.user32.PostMessageW(wt.HWND(hwnd), WM_CLOSE, 0, 0)
            except Exception:
                pass

    def show_balloon(self, title: str, message: str, warning: bool = False) -> bool:
        """Displays a non-intrusive Windows tray notification balloon (`NIF_INFO`)."""
        if os.name != "nt":
            return False
        with self._lock:
            if not self._running or self._nid is None or not self._hwnd or not self._icon_added:
                return False
            self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_INFO
            self._nid.hIcon = self._select_hicon(self._current_mode)
            self._nid.szTip = _truncate_tip(self._current_tip, 127)
            self._nid.szInfoTitle = _truncate_tip(title, 63)
            self._nid.szInfo = _truncate_tip(message, 255)
            self._nid.dwInfoFlags = NIIF_WARNING if warning else NIIF_INFO
            try:
                return bool(ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid)))
            except Exception:
                return False
            finally:
                self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
                self._nid.szInfo = ""
                self._nid.szInfoTitle = ""

    def _select_hicon(self, mode: str) -> Any:
        if mode == "error" and self._hicon_error:
            return self._hicon_error
        if mode == "busy" and self._hicon_active:
            return self._hicon_active
        return self._hicon_idle

    def _compute_status_summary(self) -> Tuple[str, str, str]:
        if self.get_live_status is not None:
            try:
                st = self.get_live_status() or {}
                mode = str(st.get("mode") or ("busy" if st.get("busy") else "idle")).lower()
                if mode not in ("idle", "busy", "error"):
                    mode = "busy" if st.get("busy") else "idle"
                detail = str(st.get("detail") or "").strip()
                if detail:
                    tip = f"Redroom (:{self.port}) — {detail}"
                    return mode, _truncate_tip(tip, 127), _truncate_tip(f"Status: {detail}", 78)
            except Exception:
                pass
        w_txt = "Watcher ON" if self.is_watcher_active() else "Idle"
        tip = f"Redroom v{__version__} (:{self.port}) | {w_txt}"
        return ("busy" if self.is_watcher_active() else "idle"), _truncate_tip(tip, 127), f"Status: {w_txt}"

    def _run_status_monitor(self) -> None:
        while not self._stop_event.wait(self.poll_interval_seconds):
            if not self._running:
                break
            mode, tip, menu_line = self._compute_status_summary()
            with self._lock:
                self._menu_status_line = menu_line
                if mode == self._current_mode and tip == self._current_tip:
                    continue
                self._current_mode = mode
                self._current_tip = tip
                if self._nid is not None and self._hwnd and self._icon_added:
                    self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
                    self._nid.hIcon = self._select_hicon(mode)
                    self._nid.szTip = tip
                    try:
                        ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid))
                    except Exception:
                        pass

    def _show_context_menu(self, hwnd: int) -> None:
        user32 = ctypes.windll.user32
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        try:
            mode, tip, menu_line = self._compute_status_summary()
            with self._lock:
                self._current_mode = mode
                self._current_tip = tip
                self._menu_status_line = menu_line

            watcher_flag = MF_CHECKED if self.is_watcher_active() else MF_UNCHECKED
            user32.AppendMenuW(menu, MF_STRING | MF_DISABLED | MF_GRAYED, 0, f"Redroom v{__version__} (:{self.port})")
            user32.AppendMenuW(menu, MF_STRING | MF_DISABLED | MF_GRAYED, 0, menu_line)
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, CMD_OPEN_APP, f"Open Redroom Dashboard (:{self.port})")
            user32.AppendMenuW(menu, MF_STRING, CMD_OPEN_BROWSER, "Open in Default Browser")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING | watcher_flag, CMD_TOGGLE_WATCHER, "Auto Watcher")
            user32.AppendMenuW(menu, MF_STRING, CMD_CLEAN_TEMP, "Clean Temp Scratch Files")
            user32.AppendMenuW(menu, MF_STRING, CMD_OPEN_LOGS, "Open Logs Folder")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, CMD_QUIT_ENGINE, "Shut Down Redroom Engine")
            user32.SetMenuDefaultItem(menu, CMD_OPEN_APP, 0)

            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                menu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            user32.PostMessageW(hwnd, 0, 0, 0)
            if cmd:
                self._dispatch_command(int(cmd))
        finally:
            user32.DestroyMenu(menu)

    def _dispatch_command(self, cmd: int) -> None:
        if cmd == CMD_OPEN_APP:
            threading.Thread(target=self.on_open_app, daemon=True).start()
        elif cmd == CMD_OPEN_BROWSER:
            threading.Thread(target=lambda: webbrowser.open(f"http://127.0.0.1:{self.port}"), daemon=True).start()
        elif cmd == CMD_TOGGLE_WATCHER:
            threading.Thread(target=self.on_toggle_watcher, daemon=True).start()
        elif cmd == CMD_CLEAN_TEMP:
            threading.Thread(target=self.on_clean_temp, daemon=True).start()
        elif cmd == CMD_OPEN_LOGS:
            log_dir = self.get_log_dir()
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
                subprocess.Popen(["explorer.exe", str(log_dir)])
            except Exception:
                pass
        elif cmd == CMD_QUIT_ENGINE:
            self.stop()
            threading.Thread(target=self.on_shutdown, daemon=True).start()

    def _load_hicon(self, user32: Any, ico_path: Path) -> Any:
        hicon = None
        if ico_path.exists():
            hicon = user32.LoadImageW(
                None,
                str(ico_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
        if not hicon:
            hicon = user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wt.LPCWSTR))
        return hicon

    def _register_notify_icon(self, shell32: Any) -> bool:
        if self._nid is None:
            return False
        self._nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self._nid.hIcon = self._select_hicon(self._current_mode)
        self._nid.szTip = _truncate_tip(self._current_tip, 127)
        added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid)))
        self._icon_added = added
        return added

    def _run_win32_loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
        user32.RegisterWindowMessageW.restype = wt.UINT
        self._wm_taskbar_created = int(user32.RegisterWindowMessageW("TaskbarCreated") or 0)

        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                ev = int(lparam) & 0xFFFF
                if ev == WM_LBUTTONDBLCLK:
                    self._dispatch_command(CMD_OPEN_APP)
                    return 0
                if ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_context_menu(hwnd)
                    return 0
            elif self._wm_taskbar_created and msg == self._wm_taskbar_created:
                with self._lock:
                    if self._nid is not None:
                        self._register_notify_icon(shell32)
                return 0
            elif msg == WM_CLOSE:
                with self._lock:
                    if self._nid is not None and self._icon_added:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    self._nid = None
                    self._icon_added = False
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wnd_proc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"RedroomTrayWnd_{os.getpid()}_{id(self)}"

        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(
            0, cls_name, "Redroom Engine Tray", 0, 0, 0, 0, 0, None, None, hinst, None
        )
        if not hwnd:
            self._running = False
            self._ready_event.set()
            return

        idle_p, busy_p, err_p = ensure_tray_state_icons()
        self._hicon_idle = self._load_hicon(user32, idle_p)
        self._hicon_active = self._load_hicon(user32, busy_p)
        self._hicon_error = self._load_hicon(user32, err_p)

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = self.uid
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon_idle
        nid.szTip = _truncate_tip(f"Redroom v{__version__} (:{self.port}) — Click to open", 127)

        with self._lock:
            self._hwnd = int(hwnd)
            self._nid = nid
            self._register_notify_icon(shell32)

        self._ready_event.set()

        msg = wt.MSG()
        try:
            while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            with self._lock:
                if self._nid is not None and self._icon_added:
                    try:
                        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                    except Exception:
                        pass
                self._nid = None
                self._icon_added = False
                self._hwnd = None
                self._running = False
