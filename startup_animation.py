"""Decode a local GIF and present it in the launcher's startup window."""

from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
import queue
import struct
import threading
import tkinter as tk


OVERLAY_BACKGROUND = "#211a2c"
ANIMATION_FILE = Path(__file__).with_name("assets") / "startup.gif"
GIF_MAX_BYTES = 10 * 1024 * 1024
GIF_MAX_EDGE = 1920
GIF_MAX_PIXELS = 1920 * 1080
GIF_MAX_FRAMES = 240
GIF_MIN_DELAY_MS = 25
DISPLAY_MAX_PIXELS = 16 * 1024 * 1024


class GifAssetError(ValueError):
    pass


def gif_details(data):
    if len(data) > GIF_MAX_BYTES:
        raise GifAssetError("limits")
    if len(data) < 14 or data[:6] not in (b"GIF87a", b"GIF89a"):
        raise GifAssetError("invalid")
    width, height = struct.unpack_from("<HH", data, 6)
    if not width or not height:
        raise GifAssetError("invalid")
    if max(width, height) > GIF_MAX_EDGE or width * height > GIF_MAX_PIXELS:
        raise GifAssetError("limits")

    flags = data[10]
    offset = 13 + ((3 << ((flags & 7) + 1)) if flags & 0x80 else 0)
    frames = 0
    # Count frame descriptors without decompressing their pixel data.
    while offset < len(data):
        block = data[offset]
        offset += 1
        if block == 0x3B and frames:
            return width, height, frames
        if block == 0:
            continue
        if block == 0x21:
            offset += 1  # Extension type; its data is stored as sub-blocks.
        elif block == 0x2C and offset + 9 < len(data):
            x, y, frame_width, frame_height, flags = struct.unpack_from("<HHHHB", data, offset)
            if not frame_width or not frame_height or x + frame_width > width or y + frame_height > height:
                raise GifAssetError("invalid")
            frames += 1
            if frames > GIF_MAX_FRAMES:
                raise GifAssetError("limits")
            offset += 10 + ((3 << ((flags & 7) + 1)) if flags & 0x80 else 0)
        else:
            break

        while offset < len(data):
            size = data[offset]
            offset += 1
            if not size:
                break
            offset += size
    raise GifAssetError("invalid")


def cover_frame(frame, size):
    """Scale uniformly, then crop around the center to fill the viewport."""
    from PIL import Image, ImageOps

    return ImageOps.fit(frame, size, method=Image.Resampling.BILINEAR)


@dataclass(frozen=True)
class RenderedFrame:
    index: int
    image: object
    delay: float


class GifDecoder:
    """Own file and Pillow work in a thread that never calls Tk."""

    def __init__(self, stop):
        self.stop = stop
        self.requests = queue.Queue(maxsize=1)
        self.frames = queue.Queue(maxsize=1)
        self.details = None
        self.failure = None
        self.photo_type = None

    def start(self):
        threading.Thread(target=self._decode, name="startup-gif", daemon=True).start()

    def _decode(self):
        try:
            with ANIMATION_FILE.open("rb") as handle:
                if os.fstat(handle.fileno()).st_size > GIF_MAX_BYTES:
                    raise GifAssetError("limits")
                data = handle.read(GIF_MAX_BYTES + 1)
            self.details = gif_details(data)
        except FileNotFoundError:
            self.failure = "missing"
            return
        except GifAssetError as error:
            self.failure = str(error)
            return
        except OSError:
            self.failure = "invalid"
            return

        if self.stop.is_set():
            return
        try:
            from PIL import Image, ImageTk
        except (ImportError, OSError):
            self.failure = "decoder_unavailable"
            return

        self.photo_type = ImageTk.PhotoImage
        try:
            with Image.open(BytesIO(data), formats=("GIF",)) as source:
                while not self.stop.is_set() and self.failure is None:
                    try:
                        index, size = self.requests.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if self.stop.is_set():
                        return
                    source.seek(index)
                    if source.size != self.details[:2]:
                        raise GifAssetError("invalid")
                    delay = max(GIF_MIN_DELAY_MS, source.info.get("duration", 100)) / 1000
                    image = cover_frame(source.convert("RGBA"), size)
                    if not self.stop.is_set():
                        self.frames.put_nowait(RenderedFrame(index, image, delay))
                    del image
        except (OSError, ValueError, EOFError, SyntaxError, MemoryError, Image.DecompressionBombError):
            self.failure = "invalid"


class StartupAnimation:
    """Lay out a full-window canvas and schedule at most one outstanding frame."""

    def __init__(self, parent, stop, trace):
        self.trace = trace
        self.decoder = GifDecoder(stop)
        self.viewport = None
        self.display_size = None
        self.display_index = None
        self.next_frame_at = 0
        self.pending = False
        self.prepared = None
        self.photo = None
        self.fallback = None
        self.dot_index = None

        self.canvas = tk.Canvas(parent, bg=OVERLAY_BACKGROUND, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.picture = self.canvas.create_image(0, 0, anchor="nw", state="hidden")
        self.dots = [
            self.canvas.create_oval(0, 0, 0, 0, outline="", state="hidden")
            for _ in range(3)
        ]
        self.status = self._badge("正在启动 Obsidian", "nw")
        self.skip = self._badge("Esc 跳过", "se")

    def _badge(self, text, anchor):
        backdrop = self.canvas.create_rectangle(0, 0, 0, 0, fill=OVERLAY_BACKGROUND, outline="")
        label = self.canvas.create_text(0, 0, text=text, anchor=anchor, fill="#f7f2ff")
        return backdrop, label

    def _place_badge(self, badge, x, y, font_px):
        backdrop, label = badge
        self.canvas.itemconfigure(label, font=("Segoe UI", -font_px))
        self.canvas.coords(label, x, y)
        left, top, right, bottom = self.canvas.bbox(label)
        self.canvas.coords(backdrop, left - 8, top - 4, right + 8, bottom + 4)

    def _layout(self, bounds):
        left, top, right, bottom = bounds
        size = max(1, right - left), max(1, bottom - top)
        if size == self.viewport:
            return
        self.viewport = size
        width, height = size
        inset = min(30, max(12, min(width, height) // 35))
        font_px = min(22, max(14, height // 62))
        self._place_badge(self.status, inset, inset, font_px)
        self._place_badge(self.skip, width - inset, height - inset, font_px)
        for offset, dot in zip((-16, 0, 16), self.dots):
            x, y = width // 2 + offset, height // 2
            self.canvas.coords(dot, x - 4, y - 4, x + 4, y + 4)

    def start(self, bounds):
        self._layout(bounds)
        self.decoder.start()

    def _collect(self):
        if self.pending:
            try:
                self.prepared = self.decoder.frames.get_nowait()
            except queue.Empty:
                return
            self.pending = False
        if self.prepared is not None and self.prepared.image.size != self.viewport:
            self.prepared = None

    def _paint(self, frame, now):
        photo = self.decoder.photo_type(frame.image, master=self.canvas)
        self.canvas.itemconfigure(self.picture, image=photo, state="normal")
        size = frame.image.size
        if self.display_index is None:
            width, height, count = self.decoder.details
            self.trace(
                "animation_asset", format="gif", width=width, height=height, frames=count,
                display_width=size[0], display_height=size[1], mode="cover",
            )
        elif size != self.display_size:
            self.trace("animation_resized", display_width=size[0], display_height=size[1])
        if frame.index != self.display_index:
            self.next_frame_at = now + frame.delay
        self.display_index, self.display_size = frame.index, size
        self.photo = photo

    def _advance(self, now):
        frame = self.prepared
        if frame is not None and (self.display_index is None or frame.index == self.display_index
                                  or now >= self.next_frame_at):
            self._paint(frame, now)
            self.prepared = None

        if self.pending or self.prepared is not None or self.decoder.details is None:
            return
        frame_count = self.decoder.details[2]
        if self.display_index is None:
            index = 0
        elif self.display_size != self.viewport:
            index = self.display_index
        elif frame_count > 1:
            index = (self.display_index + 1) % frame_count
        else:
            return
        self.decoder.requests.put_nowait((index, self.viewport))
        self.pending = True

    def update(self, now, elapsed, bounds):
        self._layout(bounds)
        self._collect()
        reason = self.decoder.failure
        if self.viewport[0] * self.viewport[1] > DISPLAY_MAX_PIXELS:
            reason = reason or "display_limits"
        if reason:
            self._show_dots(elapsed, reason)
            return
        if self.fallback:
            for dot in self.dots:
                self.canvas.itemconfigure(dot, state="hidden")
            self.fallback = None
            self.dot_index = None
        try:
            self._advance(now)
        except (tk.TclError, MemoryError):
            self.decoder.failure = "invalid"
            self._show_dots(elapsed, self.decoder.failure)

    def _show_dots(self, elapsed, reason):
        if reason != self.fallback:
            self.canvas.itemconfigure(self.picture, image="", state="hidden")
            self.photo = None
            self.display_size = None
            self.prepared = None
            self.trace("animation_fallback", reason=reason)
            self.fallback = reason
        active = int(elapsed / 0.16) % len(self.dots)
        if active != self.dot_index:
            for index, dot in enumerate(self.dots):
                self.canvas.itemconfigure(dot, fill="#d7b1ff" if index == active else "#604e74", state="normal")
            self.dot_index = active
