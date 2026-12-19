"""Generate the NEXUS icon set (obsidian tile + amber / cyan / emerald cores around a coordination hub).

Pure Pillow, deterministic. Run from the repo root:  python scripts/make_icon.py
Writes assets/nexus.ico and the PNG/ICO set Tauri's bundler expects under src-tauri/icons/.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OBSIDIAN = (7, 9, 13, 255)
EDGE = (36, 46, 62, 255)
AMBER, CYAN, EMERALD = (224, 138, 94), (56, 189, 248), (52, 211, 153)
HUB = (226, 232, 240)
S = 1024  # master canvas, downscaled with LANCZOS for every size


def _glow(base: Image.Image, center: tuple[float, float], radius: float, color: tuple[int, int, int], strength: int) -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([center[0] - radius, center[1] - radius, center[0] + radius, center[1] + radius], fill=color + (strength,))
    layer = layer.filter(ImageFilter.GaussianBlur(radius * 0.55))
    base.alpha_composite(layer)


def master() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad, rad = 36, 190
    d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=rad, fill=OBSIDIAN, outline=EDGE, width=14)
    # faint blueprint grid
    grid = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for k in range(1, 8):
        p = pad + k * (S - 2 * pad) / 8
        gd.line([(p, pad + 30), (p, S - pad - 30)], fill=(30, 40, 56, 90), width=3)
        gd.line([(pad + 30, p), (S - pad - 30, p)], fill=(30, 40, 56, 90), width=3)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([pad + 6, pad + 6, S - pad - 6, S - pad - 6], radius=rad - 6, fill=255)
    img.paste(grid, (0, 0), Image.composite(grid.split()[3], Image.new("L", (S, S), 0), mask))

    nodes = {"claude": ((250, 610), AMBER), "agy": ((512, 300), CYAN), "codex": ((774, 610), EMERALD)}
    hub = (512, 690)
    for (pos, color) in nodes.values():
        _glow(img, pos, 150, color, 70)
    d = ImageDraw.Draw(img)
    # conduits: hub -> each core, and the failover bus between the cores
    for (pos, color) in nodes.values():
        d.line([hub, pos], fill=color + (235,), width=26)
    d.line([nodes["claude"][0], nodes["agy"][0], nodes["codex"][0]], fill=(80, 96, 122, 200), width=10)
    # cores
    for (pos, color) in nodes.values():
        r = 96
        d.ellipse([pos[0] - r - 14, pos[1] - r - 14, pos[0] + r + 14, pos[1] + r + 14], fill=OBSIDIAN)
        d.ellipse([pos[0] - r, pos[1] - r, pos[0] + r, pos[1] + r], fill=color + (255,))
        d.ellipse([pos[0] - r * 0.45, pos[1] - r * 0.45, pos[0] + r * 0.45, pos[1] + r * 0.45], fill=(255, 255, 255, 70))
    # coordination hub
    _glow(img, hub, 120, HUB, 55)
    d = ImageDraw.Draw(img)
    d.ellipse([hub[0] - 92, hub[1] - 92, hub[0] + 92, hub[1] + 92], fill=OBSIDIAN)
    d.ellipse([hub[0] - 74, hub[1] - 74, hub[0] + 74, hub[1] + 74], fill=HUB + (255,))
    d.ellipse([hub[0] - 30, hub[1] - 30, hub[0] + 30, hub[1] + 30], fill=OBSIDIAN)
    # orbital ring on the hub
    d.arc([hub[0] - 130, hub[1] - 60, hub[0] + 130, hub[1] + 60], start=200, end=340, fill=(148, 163, 184, 230), width=10)
    return img


def main() -> None:
    m = master()
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = {n: m.resize((n, n), Image.LANCZOS) for n in sizes}
    ico_sizes = [(n, n) for n in sizes]
    (ROOT / "assets").mkdir(exist_ok=True)
    m.save(ROOT / "assets" / "nexus.ico", format="ICO", sizes=ico_sizes)
    icons = ROOT / "src-tauri" / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    m.save(icons / "icon.ico", format="ICO", sizes=ico_sizes)
    frames[32].save(icons / "32x32.png")
    frames[128].save(icons / "128x128.png")
    frames[256].save(icons / "128x128@2x.png")
    m.resize((512, 512), Image.LANCZOS).save(icons / "icon.png")
    m.resize((1024, 1024), Image.LANCZOS).save(ROOT / "assets" / "nexus-1024.png")
    print("wrote assets/nexus.ico + src-tauri/icons/*")


if __name__ == "__main__":
    main()
