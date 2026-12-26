"""Draw the ExcelWorks application icon and write packaging/excelworks.ico (+ PNG preview).

Pure Qt painting (no image files needed); the ICO holds PNG frames at 16..256 px, which Windows 7+ and
PyInstaller accept.  Usage: python tools/make_icon.py [output_dir]
"""
from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
SIZES = (16, 24, 32, 48, 64, 128, 256)


def draw(size: int):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen

    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    m = size * 0.04
    body = QRectF(m, m, size - 2 * m, size - 2 * m)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0, QColor("#2A86D6"))
    grad.setColorAt(1, QColor("#0F6CBD"))
    path = QPainterPath()
    path.addRoundedRect(body, size * 0.2, size * 0.2)
    p.fillPath(path, grad)
    # grid lines (a hint of a spreadsheet)
    if size >= 32:
        pen = QPen(QColor(255, 255, 255, 70), max(1.0, size / 64))
        p.setPen(pen)
        for i in (1, 2):
            y = body.top() + body.height() * i / 3
            p.drawLine(int(body.left() + size * 0.1), int(y), int(body.right() - size * 0.1), int(y))
    p.setPen(QColor("white"))
    font = QFont("Segoe UI", 1)
    font.setBold(True)
    font.setPixelSize(max(8, int(size * 0.62)))
    p.setFont(font)
    p.drawText(body, Qt.AlignmentFlag.AlignCenter, "E")
    p.end()
    return img


def png_bytes(img) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


def build_ico(frames: list[tuple[int, bytes]]) -> bytes:
    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries, blobs = b"", b""
    for size, data in frames:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset + len(blobs))
        blobs += data
    return header + entries + blobs


def main(argv: list[str]) -> int:
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)  # noqa: F841 - fonts need an app object
    out = Path(argv[0]) if argv else ROOT / "packaging"
    out.mkdir(parents=True, exist_ok=True)
    frames = [(s, png_bytes(draw(s))) for s in SIZES]
    (out / "excelworks.ico").write_bytes(build_ico(frames))
    (out / "excelworks.png").write_bytes(frames[-1][1])
    print(f"wrote {out / 'excelworks.ico'} ({len(SIZES)} sizes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
