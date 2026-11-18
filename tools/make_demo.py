"""Render docs/demo.gif: a motion-graphics walkthrough built from SayKey's real Qt widgets.

Usage: python tools/make_demo.py path/to/speech.wav
The waveform is driven by the loudness of the given recording, so the bars move like real speech.
"""
from pathlib import Path
import random
import sys
import wave

import numpy as np
from PIL import Image
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from saykey import ui  # noqa: E402

W, H, FPS = 960, 540, 20
OUT_W = 800  # README width; rendered larger, then downscaled for crisp text
TRANSCRIPT = ("Remember to send the hackathon slides to the team before Friday, "
              "and book the meeting room for 10:30.")
OUT = Path(__file__).resolve().parent.parent / "docs" / "demo.gif"

# Storyboard, in seconds.
TITLE, KEYS, REC, BUSY, DONE, PASTE, END = 0.0, 1.8, 3.2, 7.0, 8.2, 10.0, 12.0
TOTAL = 14.2


def ease(x):  # easeOutCubic
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def spring(x):  # easeOutBack: a small overshoot for things that land
    x = min(1.0, max(0.0, x))
    c = 1.9
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2


def window(t, start, length):
    return min(1.0, max(0.0, (t - start) / length))


class Owner:
    """Stands in for the SayKey app object: the demo drives the widgets directly."""

    def __getattr__(self, _):
        return lambda *a, **k: None


def loudness(path):
    with wave.open(str(path)) as file:
        rate = file.getframerate()
        audio = np.frombuffer(file.readframes(file.getnframes()), np.int16).astype(np.float32) / 32768
    step = rate // FPS
    return [float(np.sqrt(np.mean(audio[i:i + step] ** 2))) for i in range(0, len(audio) - step, step)]


def backdrop(t):
    image = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    sky = QLinearGradient(0, 0, W, H)
    sky.setColorAt(0, QColor(10, 14, 24))
    sky.setColorAt(1, QColor(20, 18, 34))
    p.fillRect(image.rect(), sky)
    blobs = [((0.22, 0.30), ui.SKY, 300, 0.0), ((0.80, 0.70), ui.RED, 260, 2.1),
             ((0.62, 0.18), QColor("#8B7CFF"), 220, 4.0)]
    recording = window(t, REC, 0.4) * (1 - window(t, BUSY, 0.6))
    for (x, y), color, radius, _ in blobs:
        cx, cy = W * x, H * y  # still light: a static backdrop keeps the GIF small
        glow = QRadialGradient(QPointF(cx, cy), radius * (1 + 0.25 * recording * (color == ui.RED)))
        inner = QColor(color)
        inner.setAlpha(int(70 + 60 * recording * (color == ui.RED)))
        glow.setColorAt(0, inner)
        glow.setColorAt(1, QColor(0, 0, 0, 0))
        p.setBrush(glow)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(cx, cy), radius * 1.4, radius * 1.4)
    p.end()
    return add_grain(image)


GRAIN = np.random.default_rng(7).integers(-5, 6, size=(H, W, 1), dtype=np.int16)


def add_grain(image):
    image = image.convertToFormat(QImage.Format_RGB888)
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(H, image.bytesPerLine())[:, :W * 3]
    noisy = np.clip(pixels.reshape(H, W, 3).astype(np.int16) + GRAIN, 0, 255).astype(np.uint8)
    noisy = np.ascontiguousarray(noisy)
    return QImage(noisy.data, W, H, W * 3, QImage.Format_RGB888).copy().convertToFormat(
        QImage.Format_ARGB32_Premultiplied)


def blurred(image, factor=14):
    small = image.scaled(W // factor, H // factor, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return small.scaled(W, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def keycap(p, rect, label, pressed, glow=0.0):
    depth = 2 if pressed else 7
    body = QRectF(rect).translated(0, 7 - depth)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 120))
    p.drawRoundedRect(QRectF(rect).translated(0, 7), 16, 16)
    face = QLinearGradient(body.topLeft(), body.bottomLeft())
    face.setColorAt(0, QColor(58, 66, 84))
    face.setColorAt(1, QColor(38, 44, 58))
    p.setBrush(face)
    edge = QColor(ui.SKY)
    edge.setAlphaF(0.25 + 0.75 * glow)
    p.setPen(QPen(edge, 2))
    p.drawRoundedRect(body, 16, 16)
    p.setPen(ui.TEXT)
    p.setFont(QFont("Segoe UI Variable Display", 26, QFont.DemiBold))
    p.drawText(body, Qt.AlignCenter, label)


def text(p, rect, value, size, color, weight=QFont.Normal, align=Qt.AlignCenter, alpha=1.0):
    c = QColor(color)
    c.setAlphaF(alpha)
    p.setPen(c)
    p.setFont(QFont("Segoe UI Variable Display", size, weight))
    p.drawText(QRectF(*rect), align, value)


def main(wav_path):
    app = QApplication(sys.argv)
    ui.ICONS.update(idle=ui.make_icon(ui.SKY), live=ui.make_icon(ui.RED))
    popup = ui.Popup(Owner())
    popup.subtitle.setText("Deepgram, English")
    popup.adjustSize()
    popup.resize(popup.width(), popup.sizeHint().height())
    levels = loudness(wav_path)
    random.seed(4)
    frames = []
    for index in range(int(TOTAL * FPS)):
        t = index / FPS
        bg = backdrop(t)
        frame = QImage(bg)
        p = QPainter(frame)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        # 1. Title
        a = ease(window(t, TITLE, 0.8)) * (1 - ease(window(t, KEYS - 0.3, 0.4)))
        if a > 0:
            rise = 24 * (1 - ease(window(t, TITLE, 0.8)))
            text(p, (0, 170 + rise, W, 110), "SayKey", 64, ui.TEXT, QFont.DemiBold, alpha=a)
            text(p, (0, 270 + rise, W, 50), "Press a key. Talk. Paste.", 22, ui.MUTED, alpha=a)

        # 2. The hotkey lands, key by key, then presses down together
        k = window(t, KEYS, 0.2) * (1 - ease(window(t, REC - 0.25, 0.35)))
        if k > 0:
            labels, widths = ["Ctrl", "Alt", "O"], [130, 110, 96]
            gap, x = 22, (W - (sum(widths) + 2 * 22)) / 2
            press = KEYS + 0.95
            for i, (label, width) in enumerate(zip(labels, widths)):
                land = spring(window(t, KEYS + i * 0.14, 0.45))
                y = 210 - 40 * (1 - land)
                p.setOpacity(min(1.0, land) * k)
                keycap(p, QRectF(x, y, width, 96), label, t >= press, glow=1 - window(t, press, 0.5))
                x += width + gap
            p.setOpacity(1)
            if t >= press:  # one ripple when the shortcut fires
                r = ease(window(t, press, 0.6))
                ring = QColor(ui.SKY)
                ring.setAlphaF(0.6 * (1 - r))
                p.setPen(QPen(ring, 3))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(W / 2, 258), 120 + 260 * r, 50 + 150 * r)
            text(p, (0, 340, W, 40), "Anywhere in Windows", 18, ui.MUTED, alpha=k)

        # 3-5. The real popup
        if t >= REC - 0.2:
            rel = t - REC
            if t < BUSY:
                popup.wave.mode = "recording"
                popup.mic.live = True
                popup.mic.pulse = (rel * 0.7) % 1.0
                popup.title.setText(f"0:{int(rel):02d}")
                popup.wave.levels.append(min(1.0, (levels[min(len(levels) - 1, int(rel * FPS))] * 9) ** 0.7)
                                         if rel * FPS < len(levels) else random.random() * 0.03)
                popup.keys.set_hints([(["Ctrl", "Alt", "O"], "Stop"), (["Esc"], "Discard")])
                popup.editor.setPlainText("")
                popup.copy.setEnabled(False)
                popup.save.setEnabled(False)
            elif t < DONE:
                popup.wave.mode = "processing"
                popup.mic.live = False
                popup.mic.setEnabled(False)
                popup.title.setText("Transcribing…")
                popup.wave.phase = ((t - BUSY) * 1.1) % 1.4
                popup.keys.set_hints([(["Esc"], "Keep working, it copies when done")])
            else:
                popup.wave.mode = "ready"
                popup.mic.setEnabled(True)
                shown = int(len(TRANSCRIPT) * ease(window(t, DONE, 0.7)))
                popup.editor.setPlainText(TRANSCRIPT[:shown])
                popup.title.setText("Copied to clipboard" if t > DONE + 0.7 else "Transcribing…")
                popup.copy.setEnabled(t > DONE + 0.7)
                popup.save.setEnabled(t > DONE + 0.7)
                popup.keys.set_hints([(["Ctrl", "C"], "Copy all"), (["Ctrl", "S"], "Save"), (["Esc"], "Close")])
            shot = popup.grab().toImage()
            enter = spring(window(t, REC - 0.2, 0.55))
            leave = ease(window(t, END - 0.4, 0.5))
            scale = 0.92 + 0.08 * enter - 0.06 * leave
            pw, ph = shot.width() / shot.devicePixelRatio(), shot.height() / shot.devicePixelRatio()
            x, y = (W - pw * scale) / 2, (H - ph * scale) / 2 + 30 * (1 - enter) - 20 * leave
            rect = QRectF(x, y, pw * scale, ph * scale)
            p.setOpacity(min(1.0, enter) * (1 - leave))
            glass = QPainterPath()
            glass.addRoundedRect(rect, 16 * scale, 16 * scale)
            p.save()
            p.setClipPath(glass)  # frosted glass: the blurred backdrop shows through the panel
            p.drawImage(0, 0, blurred(bg))
            p.fillPath(glass, QColor(18, 23, 34, 150))
            p.restore()
            shadow = QColor(0, 0, 0, 90)
            p.setPen(QPen(shadow, 1))
            p.drawImage(rect, shot)
            p.setOpacity(1)

        # 6. Paste beat
        q = window(t, PASTE, 0.3) * (1 - ease(window(t, END - 0.4, 0.4)))
        if q > 0 and t < END:
            labels, widths = ["Ctrl", "V"], [110, 84]
            x = (W - (sum(widths) + 18)) / 2
            for label, width in zip(labels, widths):
                p.setOpacity(q)
                keycap(p, QRectF(x, 440 - 12 * (1 - spring(window(t, PASTE, 0.4))), width, 72), label,
                       t > PASTE + 0.7, glow=1 - window(t, PASTE + 0.7, 0.5))
                x += width + 18
            p.setOpacity(1)

        # 7. End card: the three facts that matter
        e = window(t, END, 0.3)
        if e > 0:
            text(p, (0, 110, W, 80), "SayKey", 52, ui.TEXT, QFont.DemiBold, alpha=ease(e))
            facts = [("1.4 s", "from stop to text"), ("Offline", "falls back to Whisper"),
                     ("2 MB", "of memory while idle")]
            for i, (big, small) in enumerate(facts):
                f = spring(window(t, END + 0.25 + i * 0.18, 0.5))
                cx = W / 2 + (i - 1) * 270
                p.setOpacity(min(1.0, max(0.0, f)))
                card = QRectF(cx - 120, 240 + 20 * (1 - f), 240, 130)
                p.setPen(QPen(QColor(255, 255, 255, 40), 1))
                p.setBrush(QColor(255, 255, 255, 14))
                p.drawRoundedRect(card, 18, 18)
                text(p, (card.x(), card.y() + 18, card.width(), 56), big, 34, ui.SKY, QFont.DemiBold)
                text(p, (card.x() + 12, card.y() + 76, card.width() - 24, 40), small, 13, ui.MUTED)
            p.setOpacity(ease(window(t, END + 1.0, 0.5)))
            text(p, (0, 420, W, 40), "Free and open source for Windows", 17, ui.MUTED)
            p.setOpacity(1)
        p.end()

        rgb = frame.convertToFormat(QImage.Format_RGB888)
        buffer = rgb.constBits()
        image = Image.frombuffer("RGB", (W, H), bytes(buffer), "raw", "RGB", rgb.bytesPerLine(), 1)
        frames.append(image.resize((OUT_W, OUT_W * H // W), Image.LANCZOS))

    OUT.parent.mkdir(exist_ok=True)
    # One shared palette, learned from a strip of frames across every scene, avoids flicker between frames.
    picks = frames[::4]
    w, h = picks[0].size
    strip = Image.new("RGB", (w, h * len(picks)))
    for i, image in enumerate(picks):
        strip.paste(image, (0, h * i))
    palette = strip.quantize(colors=256, method=Image.Quantize.MEDIANCUT, kmeans=3)
    quantized = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    durations = [1000 // FPS] * (len(quantized) - 1) + [2200]  # hold the end card
    quantized[0].save(OUT, save_all=True, append_images=quantized[1:], duration=durations, loop=0,
                      optimize=True, disposal=1)
    print(f"{OUT} {len(frames)} frames {OUT.stat().st_size / 1e6:.1f} MB")
    app.quit()


if __name__ == "__main__":
    main(sys.argv[1])
