"""Win32 GDI glyph bitmaps for OCR clothing-name matching (moved from wardrobe/glyph_match.py).

Reached through host.glyph_renderer_class(); wardrobe/glyph_match.py keeps the matching rules.
"""
from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
import sys
import threading

import cv2
import numpy as np


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class _GdiGlyphRenderer:
    """Thread-safe Windows GDI glyph bitmap renderer for CJK visual similarity."""

    def __init__(self, size: int = 32, font_px: int = 24, face: str = "Microsoft YaHei"):
        self.size = size
        self._lock = threading.Lock()
        self._glyph_cache: dict[str, np.ndarray] = {}
        self._pair_cache: dict[tuple[str, str], float] = {}
        self._ready = False
        self._hdc = None
        self._hbmp = None
        self._hfont = None
        self._old_bmp = None
        self._old_font = None
        self._bits_ptr = 0
        if sys.platform != "win32":
            return
        try:
            gdi32 = ctypes.windll.gdi32
            gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
            gdi32.CreateCompatibleDC.restype = wintypes.HDC
            gdi32.CreateDIBSection.argtypes = [
                wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
                ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
            ]
            gdi32.CreateDIBSection.restype = wintypes.HBITMAP
            gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
            gdi32.CreateFontW.restype = wintypes.HFONT
            gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
            gdi32.SelectObject.restype = wintypes.HGDIOBJ
            gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
            gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
            gdi32.GetTextExtentPoint32W.argtypes = [
                wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(_SIZE),
            ]
            gdi32.TextOutW.argtypes = [
                wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_int,
            ]
            gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
            gdi32.DeleteDC.argtypes = [wintypes.HDC]

            hdc = gdi32.CreateCompatibleDC(0)
            if not hdc:
                return
            bmi = _BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = size
            bmi.bmiHeader.biHeight = -size
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bits = ctypes.c_void_p()
            hbmp = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), 0, 0)
            hfont = gdi32.CreateFontW(-font_px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, face)
            if not hbmp or not hfont or not bits.value:
                if hfont:
                    gdi32.DeleteObject(hfont)
                if hbmp:
                    gdi32.DeleteObject(hbmp)
                gdi32.DeleteDC(hdc)
                return
            self._gdi32 = gdi32
            self._hdc = hdc
            self._hbmp = hbmp
            self._hfont = hfont
            self._bits_ptr = int(bits.value)
            self._old_bmp = gdi32.SelectObject(hdc, hbmp)
            self._old_font = gdi32.SelectObject(hdc, hfont)
            gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
            gdi32.SetTextColor(hdc, 0x00FFFFFF)
            self._ready = True
            atexit.register(self.close)
        except Exception:
            self._ready = False

    def close(self) -> None:
        with self._lock:
            if not self._ready:
                return
            self._ready = False
            try:
                if self._old_bmp:
                    self._gdi32.SelectObject(self._hdc, self._old_bmp)
                if self._old_font:
                    self._gdi32.SelectObject(self._hdc, self._old_font)
                if self._hfont:
                    self._gdi32.DeleteObject(self._hfont)
                if self._hbmp:
                    self._gdi32.DeleteObject(self._hbmp)
                if self._hdc:
                    self._gdi32.DeleteDC(self._hdc)
            except Exception:
                pass

    def _render_locked(self, ch: str) -> np.ndarray | None:
        cached = self._glyph_cache.get(ch)
        if cached is not None:
            return cached
        if not self._ready:
            return None
        s = self.size
        ctypes.memset(self._bits_ptr, 0, s * s * 4)
        sz = _SIZE()
        self._gdi32.GetTextExtentPoint32W(self._hdc, ch, len(ch), ctypes.byref(sz))
        x = (s - sz.cx) // 2
        y = (s - sz.cy) // 2
        self._gdi32.TextOutW(self._hdc, x, y, ch, len(ch))
        buf = (ctypes.c_uint8 * (s * s * 4)).from_address(self._bits_ptr)
        gray = np.frombuffer(buf, dtype=np.uint8).reshape(s, s, 4)[:, :, 1].astype(np.float32)
        blur = cv2.GaussianBlur(gray, (3, 3), 0.9)
        norm = blur - float(blur.mean())
        denom = float(np.sqrt((norm ** 2).sum()))
        if denom < 1e-6:
            return None
        vec = norm / denom
        self._glyph_cache[ch] = vec
        return vec

    def similarity(self, a: str, b: str) -> float:
        if a == b:
            return 1.0
        if not a or not b:
            return 0.0
        key = (a, b) if a <= b else (b, a)
        with self._lock:
            cached = self._pair_cache.get(key)
            if cached is not None:
                return cached
            va = self._render_locked(a)
            vb = self._render_locked(b)
            if va is None or vb is None:
                return 0.0
            s = self.size
            best = -1.0
            for dy in (-1, 0, 1):
                y0a, y1a = max(0, dy), min(s, s + dy)
                y0b, y1b = max(0, -dy), min(s, s - dy)
                for dx in (-1, 0, 1):
                    x0a, x1a = max(0, dx), min(s, s + dx)
                    x0b, x1b = max(0, -dx), min(s, s - dx)
                    sc = float((va[y0a:y1a, x0a:x1a] * vb[y0b:y1b, x0b:x1b]).sum())
                    if sc > best:
                        best = sc
            self._pair_cache[key] = best
            return best
