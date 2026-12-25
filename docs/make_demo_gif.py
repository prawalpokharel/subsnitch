"""Rebuild docs/demo.gif from the real output of `subsnitch --demo`.

Needs Pillow, which the tool itself does not:

    pip install pillow
    python docs/make_demo_gif.py

The statement shown is the made-up one from `subsnitch --demo`.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_PATHS = ["/System/Library/Fonts/Menlo.ttc", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
              "C:/Windows/Fonts/consola.ttf"]
FALLBACK_PATHS = ["/System/Library/Fonts/Apple Symbols.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                  "C:/Windows/Fonts/seguisym.ttf"]
SIZE, LINE_H, PAD, BAR = 15, 20, 22, 34
BG, FG, DIM_FG = (13, 17, 28), (226, 230, 240), (120, 130, 155)
COLOURS = {"31": (255, 120, 120), "32": (61, 220, 151), "33": (245, 190, 85), "35": (200, 150, 255),
           "36": (110, 200, 235)}
ANSI = re.compile(r"\033\[([0-9;]*)m")


def first(paths):
    for p in paths:
        if os.path.exists(p):
            return p
    sys.exit("No suitable font found. Edit FONT_PATHS at the top of this script.")


def parse(line):
    """Split one line of ANSI text into (text, colour, bold) runs."""
    runs, pos, colour, bold = [], 0, FG, False
    for m in ANSI.finditer(line):
        if m.start() > pos:
            runs.append((line[pos:m.start()], colour, bold))
        codes = [c for c in m.group(1).split(";") if c]
        if not codes or "0" in codes:
            colour, bold = FG, False
        for c in codes:
            if c == "1":
                bold = True
            elif c == "2":
                colour = DIM_FG
            elif c in COLOURS:
                colour = COLOURS[c]
        pos = m.end()
    if pos < len(line):
        runs.append((line[pos:], colour, bold))
    return runs


def main():
    env = dict(os.environ, FORCE_COLOR="1", PYTHONIOENCODING="utf-8", PYTHONPATH=os.path.join(HERE, "..", "src"))
    env.pop("NO_COLOR", None)
    work = tempfile.mkdtemp()
    out = subprocess.run([sys.executable, "-m", "subsnitch", "--demo", "--no-report"], cwd=work, env=env,
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    lines = out.rstrip("\n").split("\n")

    regular = ImageFont.truetype(first(FONT_PATHS), SIZE, index=0)
    try:
        bold = ImageFont.truetype(first(FONT_PATHS), SIZE, index=1)
    except OSError:
        bold = regular
    fallback = ImageFont.truetype(first(FALLBACK_PATHS), SIZE)
    cell = regular.getlength("M")
    missing = regular.getmask("\U0010ffff").getbbox()

    def has(ch):
        return ord(ch) < 0x250 or regular.getmask(ch).getbbox() != missing

    cols = max(len(ANSI.sub("", ln)) for ln in lines) + 1
    width = int(PAD * 2 + cols * cell)
    width += width % 2
    command = "subsnitch --demo"
    prompt = [("~ ", (110, 200, 235), True), ("$ ", DIM_FG, False)]
    height = BAR + PAD * 2 + LINE_H * (len(lines) + 1)
    height += height % 2

    def frame(typed, shown, cursor):
        img = Image.new("RGB", (width, height), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, width, BAR], fill=(24, 30, 46))
        for i, c in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
            d.ellipse([16 + i * 22, 11, 28 + i * 22, 23], fill=c)
        rows = [prompt + [(typed, FG, False)]] + [parse(ln) for ln in lines[:shown]]
        for r, runs in enumerate(rows):
            x, y = PAD, BAR + PAD + r * LINE_H
            for text, colour, is_bold in runs:
                for ch in text:
                    if ch == "\u2588":
                        d.rectangle([x, y, x + cell, y + LINE_H - 1], fill=colour)
                    elif ch != " ":
                        font = (bold if is_bold else regular) if has(ch) else fallback
                        d.text((x, y + 1), ch, font=font, fill=colour)
                    x += cell
            if r == 0 and cursor:
                d.rectangle([x + 1, y + 2, x + cell - 1, y + LINE_H - 3], fill=FG)
        return img

    frames = [(frame("", 0, True), 0.9)]
    for i in range(1, len(command) + 1):
        frames.append((frame(command[:i], 0, True), 0.07 if command[i - 1] != " " else 0.16))
    frames.append((frame(command, 0, False), 0.45))
    for n in range(1, len(lines) + 1):
        frames.append((frame(command, n, False), 0.035))
    hold = 8.0

    frames[-1] = (frames[-1][0], hold)
    target = os.path.join(HERE, "demo.gif")
    palette = frames[-1][0].quantize(colors=255, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    images = [img.quantize(palette=palette, dither=Image.Dither.NONE) for img, _ in frames]
    images[0].save(target, save_all=True, append_images=images[1:], loop=0, optimize=False,
                   duration=[int(secs * 1000) for _, secs in frames], disposal=1)
    for i in (0, len(command) // 2, len(command) + 1, len(frames) - 1):
        frames[i][0].save(os.path.join(work, f"check{i:04d}.png"))
    print(target, os.path.getsize(target), "bytes;", round(sum(s for _, s in frames), 1), "seconds; frames in", work)


if __name__ == "__main__":
    main()
