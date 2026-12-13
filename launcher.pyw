import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox


TITLE = "Obsidian Launcher"
DEFAULT_CONFIG = Path(__file__).with_name("config.json")
POLL_SECONDS = 0.075
CLI_RETRY_SECONDS = 0.25
CLI_WAIT_SECONDS = 0.10
ALIGN_SECONDS = 0.075
# Obsidian 1.15.1 can keep the startup snapshot visible after layoutReady becomes true.
WORKSPACE_READY_QUERY = (
    "app.workspace.layoutReady === true && "
    "!document.querySelector('.app-container.mod-loading, #startup-snapshot')"
)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
WindowCallback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
DisplayCallback = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
)


class MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("screen", wintypes.RECT),
        ("work", wintypes.RECT), ("flags", wintypes.DWORD),
    ]


def win_function(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


enum_windows = win_function(user32, "EnumWindows", wintypes.BOOL, WindowCallback, wintypes.LPARAM)
is_visible = win_function(user32, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
is_minimized = win_function(user32, "IsIconic", wintypes.BOOL, wintypes.HWND)
get_window = win_function(user32, "GetWindow", wintypes.HWND, wintypes.HWND, wintypes.UINT)
get_window_style = win_function(user32, "GetWindowLongW", wintypes.LONG, wintypes.HWND, ctypes.c_int)
window_process_id = win_function(
    user32, "GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
)
open_process = win_function(kernel32, "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
process_image = win_function(
    kernel32, "QueryFullProcessImageNameW", wintypes.BOOL,
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
)
close_handle = win_function(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
show_window_async = win_function(user32, "ShowWindowAsync", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
set_foreground_window = win_function(user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
get_key_state = win_function(user32, "GetAsyncKeyState", wintypes.SHORT, ctypes.c_int)
set_dpi_context = win_function(user32, "SetThreadDpiAwarenessContext", wintypes.HANDLE, wintypes.HANDLE)
enum_displays = win_function(
    user32, "EnumDisplayMonitors", wintypes.BOOL,
    wintypes.HDC, ctypes.POINTER(wintypes.RECT), DisplayCallback, wintypes.LPARAM,
)
get_monitor_info = win_function(
    user32, "GetMonitorInfoW", wintypes.BOOL, wintypes.HMONITOR, ctypes.POINTER(MonitorInfo)
)
get_ancestor = win_function(user32, "GetAncestor", wintypes.HWND, wintypes.HWND, wintypes.UINT)
get_window_rect = win_function(user32, "GetWindowRect", wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
dwm_window_attribute = win_function(
    dwmapi, "DwmGetWindowAttribute", wintypes.LONG, wintypes.HWND,
    wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
)
set_window_pos = win_function(
    user32, "SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
)

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x80
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SW_RESTORE = 9
VK_ESCAPE = 0x1B
GA_ROOT = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9
MONITORINFOF_PRIMARY = 1
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
DPI_UNAWARE = ctypes.c_void_p(-1)
DPI_PER_MONITOR_V2 = ctypes.c_void_p(-4)


@dataclass(frozen=True)
class Config:
    executable: Path
    timeout_ms: int

    @classmethod
    def load(cls, path):
        values = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(values, dict):
            raise ValueError("配置需要是一个 JSON 对象。")
        executable = values.get("obsidian_exe")
        if not isinstance(executable, str) or not Path(executable).is_absolute() or Path(executable).suffix.lower() != ".exe":
            raise ValueError("obsidian_exe 需要是 Windows 可执行文件的完整路径。")
        timeout_ms = values.get("timeout_ms", 20_000)
        if type(timeout_ms) is not int or timeout_ms <= 0:
            raise ValueError("timeout_ms 需要是大于 0 的整数。")
        return cls(Path(executable).resolve(), timeout_ms)


@dataclass(frozen=True)
class Display:
    screen: tuple[int, int, int, int]
    work: tuple[int, int, int, int]
    primary: bool = False


def rect_bounds(rect):
    return rect.left, rect.top, rect.right, rect.bottom


def displays():
    found = {}

    @DisplayCallback
    def collect(monitor, _dc, _rect, _data):
        info = MonitorInfo(ctypes.sizeof(MonitorInfo))
        if get_monitor_info(monitor, ctypes.byref(info)):
            found[monitor] = Display(rect_bounds(info.screen), rect_bounds(info.work), bool(info.flags & MONITORINFOF_PRIMARY))
        return True

    enum_displays(None, None, collect, 0)
    return found


def saved_window():
    roaming = os.environ.get("APPDATA")
    if not roaming:
        return None
    profile = Path(roaming) / "Obsidian"
    try:
        registry = json.loads((profile / "obsidian.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    vaults = registry.get("vaults") if isinstance(registry, dict) else None
    if not isinstance(vaults, dict):
        return None

    # A normal Obsidian start restores the vault entries marked open.
    for identifier, vault in vaults.items():
        if (not isinstance(vault, dict) or not vault.get("open") or not 16 <= len(identifier) <= 64
                or any(character not in "0123456789abcdefABCDEF" for character in identifier)):
            continue
        try:
            saved = json.loads((profile / f"{identifier}.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(saved, dict):
            continue
        coordinates = tuple(saved.get(key) for key in ("x", "y", "width", "height"))
        if not all(type(value) is int and abs(value) <= 32768 for value in coordinates):
            continue
        x, y, width, height = coordinates
        if width > 0 and height > 0:
            return (x, y, x + max(width, 300), y + max(height, 200)), saved.get("isMaximized") is True
    return None


def overlap_area(first, second):
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    return max(0, width) * max(0, height)


def scale_factors(physical, logical):
    return ((physical[2] - physical[0]) / (logical[2] - logical[0]),
            (physical[3] - physical[1]) / (logical[3] - logical[1]))


def starting_bounds(root, per_monitor):
    physical = displays()
    if not physical:
        screen = (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
        physical = {None: Display(screen, screen, True)}
    logical = physical
    if per_monitor:
        old_context = set_dpi_context(DPI_UNAWARE)
        if old_context:
            try:
                logical = displays()
            finally:
                set_dpi_context(old_context)
    logical = {monitor: logical.get(monitor, display) for monitor, display in physical.items()}

    saved = saved_window()
    if saved:
        bounds, maximized = saved
        monitor = max(logical, key=lambda key: overlap_area(logical[key].work, bounds))
        if overlap_area(logical[monitor].work, bounds) > 0:
            display = physical[monitor]
            if maximized:
                return display.work
            source = logical[monitor].screen
            x_scale, y_scale = scale_factors(display.screen, source)
            left = display.screen[0] + round((bounds[0] - source[0]) * x_scale)
            top = display.screen[1] + round((bounds[1] - source[1]) * y_scale)
            width = round((bounds[2] - bounds[0]) * x_scale)
            height = round((bounds[3] - bounds[1]) * y_scale)
            return left, top, left + width, top + height

    primary = next((key for key, display in physical.items() if display.primary), next(iter(physical)))
    display = physical[primary]
    x_scale, y_scale = scale_factors(display.screen, logical[primary].screen)
    left, top, right, bottom = display.work
    width = min(round(1024 * x_scale), right - left)
    height = min(round(800 * y_scale), bottom - top)
    x = left + (right - left - width) // 2
    y = top + (bottom - top - height) // 2
    return x, y, x + width, y + height


def window_bounds(hwnd, visible_frame=False):
    rect = wintypes.RECT()
    if visible_frame and dwm_window_attribute(
        hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
    ) == 0 and rect.right > rect.left and rect.bottom > rect.top:
        return rect_bounds(rect)
    if get_window_rect(hwnd, ctypes.byref(rect)) and rect.right > rect.left and rect.bottom > rect.top:
        return rect_bounds(rect)
    return None


def move_overlay(hwnd, bounds):
    left, top, right, bottom = bounds
    return set_window_pos(hwnd, None, left, top, right - left, bottom - top, SWP_NOZORDER | SWP_NOACTIVATE)


def image_for_pid(pid):
    process = open_process(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(32_768)
        size = wintypes.DWORD(len(buffer))
        if process_image(process, 0, buffer, ctypes.byref(size)):
            return os.path.normcase(buffer.value)
        return None
    finally:
        close_handle(process)


def find_window(executable, *, include_minimized=False, expected_pid=None):
    candidates = []

    @WindowCallback
    def collect(hwnd, _):
        if is_visible(hwnd) and (include_minimized or not is_minimized(hwnd)):
            if not get_window(hwnd, GW_OWNER) and not get_window_style(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                candidates.append(hwnd)
        return True

    enum_windows(collect, 0)

    current_pid = os.getpid()
    target_image = os.path.normcase(str(executable))
    images = {}
    for hwnd in candidates:
        pid = wintypes.DWORD()
        if not window_process_id(hwnd, ctypes.byref(pid)) or pid.value == current_pid:
            continue
        if expected_pid is not None and pid.value != expected_pid:
            continue
        if pid.value not in images:
            images[pid.value] = image_for_pid(pid.value)
        if images[pid.value] == target_image:
            return hwnd
    return None


def query_workspace(cli, target, stop, deadline):
    if stop.is_set() or target.poll() is not None or time.monotonic() >= deadline:
        return False
    helper = subprocess.Popen(
        [str(cli), "eval", f"code={WORKSPACE_READY_QUERY}"], cwd=cli.parent,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        while not stop.is_set() and target.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                output, _ = helper.communicate(timeout=min(CLI_WAIT_SECONDS, remaining))
            except subprocess.TimeoutExpired:
                continue
            return helper.returncode == 0 and output.strip() == "=> true"
        return False
    finally:
        if helper.poll() is None:
            # The short-lived CLI helper is the only process this launcher cancels.
            helper.kill()
            try:
                helper.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass


def monitor_target(config, stop, deadline, results, trace):
    try:
        process = subprocess.Popen(
            [str(config.executable)], cwd=config.executable.parent,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        results.put(("launch_failed", f"无法启动 {config.executable}\n{error}"))
        return

    trace("target_started", pid=process.pid)
    cli = config.executable.with_suffix(".com")
    window_seen = False
    cli_available = cli.is_file()
    if not cli_available:
        trace("workspace_probe_unavailable", reason="missing_cli")

    while not stop.is_set() and time.monotonic() < deadline:
        exit_code = process.poll()
        if exit_code is not None:
            if exit_code:
                results.put(("launch_failed", f"Obsidian 启动进程已退出，退出码为 {exit_code}。"))
            else:
                results.put(("target_exited", None))
            return

        # The CLI can start Obsidian by itself. Only query after our own process has a window.
        hwnd = find_window(config.executable, expected_pid=process.pid)
        if not hwnd:
            stop.wait(POLL_SECONDS)
            continue
        if not window_seen:
            trace("window_visible", hwnd=hwnd)
            results.put(("target_window", (hwnd, process.pid)))
            window_seen = True
        if not cli_available:
            stop.wait(CLI_RETRY_SECONDS)
            continue
        try:
            ready = query_workspace(cli, process, stop, deadline)
        except OSError:
            cli_available = False
            trace("workspace_probe_unavailable", reason="cli_start_failed")
            continue
        if (ready and not stop.is_set() and time.monotonic() < deadline and process.poll() is None
                and find_window(config.executable, expected_pid=process.pid)):
            trace("workspace_ready")
            results.put(("ready", None))
            return
        stop.wait(CLI_RETRY_SECONDS)


def make_trace(enabled):
    started = time.monotonic()
    lock = threading.Lock()

    def trace(event, **details):
        if enabled and sys.stdout is not None:
            with lock:
                elapsed_ms = round((time.monotonic() - started) * 1000)
                print(json.dumps({"event": event, "elapsed_ms": elapsed_ms, **details}), flush=True)

    return trace


def run_launcher(config, trace):
    existing = find_window(config.executable, include_minimized=True)
    if existing:
        if is_minimized(existing):
            show_window_async(existing, SW_RESTORE)
        trace("existing_window", hwnd=existing, foreground=bool(set_foreground_window(existing)))
        return 0

    old_context = set_dpi_context(DPI_PER_MONITOR_V2)
    try:
        return show_overlay(config, trace, bool(old_context))
    finally:
        if old_context:
            set_dpi_context(old_context)


def show_overlay(config, trace, per_monitor):
    from startup_animation import OVERLAY_BACKGROUND, StartupAnimation

    root = tk.Tk()
    root.withdraw()
    root.title(TITLE)
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    initial = starting_bounds(root, per_monitor)
    left, top, right, bottom = initial
    root.geometry(f"{right - left}x{bottom - top}+{left}+{top}")

    stop = threading.Event()
    root.configure(bg=OVERLAY_BACKGROUND)
    animation = StartupAnimation(root, stop, trace)

    results = queue.Queue()
    started = time.monotonic()
    deadline = started + config.timeout_ms / 1000
    escape_down = bool(get_key_state(VK_ESCAPE) & 0x8000)
    exit_code = 0
    tracked_window = None
    next_alignment = 0
    overlay_bounds = initial

    def align_to_target():
        nonlocal tracked_window, overlay_bounds
        hwnd, expected_pid = tracked_window
        pid = wintypes.DWORD()
        if (not window_process_id(hwnd, ctypes.byref(pid)) or pid.value != expected_pid
                or not is_visible(hwnd) or is_minimized(hwnd)):
            hwnd = find_window(config.executable, expected_pid=expected_pid)
            if not hwnd:
                return
            tracked_window = (hwnd, expected_pid)
        bounds = window_bounds(hwnd, visible_frame=per_monitor)
        if bounds and bounds != overlay_bounds and move_overlay(overlay_hwnd, bounds):
            overlay_bounds = bounds
            trace("overlay_aligned", bounds=bounds)

    def finish(reason, error=None):
        nonlocal exit_code
        if stop.is_set():
            return
        stop.set()
        root.withdraw()
        trace("overlay_closed", reason=reason)
        if error is not None:
            exit_code = 1
            messagebox.showerror(TITLE, error, parent=root)
        elif reason == "timeout":
            exit_code = 2
        root.destroy()

    def tick():
        nonlocal escape_down, tracked_window, next_alignment
        key_down = bool(get_key_state(VK_ESCAPE) & 0x8000)
        if key_down and not escape_down:
            finish("skipped")
            return
        escape_down = key_down

        try:
            reason, error = results.get_nowait()
        except queue.Empty:
            pass
        else:
            if reason == "target_window":
                tracked_window = error
                next_alignment = 0
            else:
                finish(reason, error)
                return

        now = time.monotonic()
        if now >= deadline:
            finish("timeout")
            return
        if tracked_window and now >= next_alignment:
            align_to_target()
            next_alignment = now + ALIGN_SECONDS

        animation.update(now, now - started, overlay_bounds)
        root.after(25, tick)

    root.bind("<Escape>", lambda event: finish("skipped"))
    root.protocol("WM_DELETE_WINDOW", lambda: finish("skipped"))
    root.update_idletasks()
    overlay_hwnd = get_ancestor(root.winfo_id(), GA_ROOT) or root.winfo_id()
    move_overlay(overlay_hwnd, initial)
    root.deiconify()
    root.update_idletasks()
    overlay_hwnd = get_ancestor(root.winfo_id(), GA_ROOT) or root.winfo_id()
    move_overlay(overlay_hwnd, initial)
    overlay_bounds = window_bounds(overlay_hwnd) or initial
    trace("overlay_shown", bounds=overlay_bounds)
    # Let the requested launch finish even if the overlay is immediately skipped.
    threading.Thread(target=monitor_target, args=(config, stop, deadline, results, trace)).start()
    animation.start(overlay_bounds)
    root.after(0, tick)
    root.mainloop()
    return exit_code


def main():
    parser = argparse.ArgumentParser(description="Obsidian 启动动画")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    trace = make_trace(args.trace)
    try:
        config = Config.load(args.config)
    except (OSError, ValueError) as error:
        trace("config_error")
        messagebox.showerror(TITLE, f"无法读取启动器配置。\n{error}")
        return 1
    return run_launcher(config, trace)


if __name__ == "__main__":
    sys.exit(main())
