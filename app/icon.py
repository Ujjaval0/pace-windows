"""Generate Pace's multi-size Windows icon (warm paper editorial tile + vermilion waveform bars)."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

from . import paths

ICON_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
BAR_HEIGHTS = (180, 410, 580, 320, 180)
ACCENT_COLOR = (217, 45, 32, 255)  # #d92d20 Editorial Vermilion
BORDER_COLOR = (24, 24, 27, 36)  # rgba(24,24,27,36) hairline border


def render_icon(canvas_size: int = 1024) -> Image.Image:
    """Render the Pace app icon onto a transparent RGBA canvas."""
    s = canvas_size
    tile_box = (
        int(round(92 * s / 1024)),
        int(round(92 * s / 1024)),
        int(round((92 + 840) * s / 1024)),
        int(round((92 + 840) * s / 1024)),
    )
    tile_radius = int(round(188 * s / 1024))

    # Build vertical warm paper gradient from #fbfaf7 at top to #ece8de at bottom.
    grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    grad_draw = ImageDraw.Draw(grad)
    y0, y1 = tile_box[1], tile_box[3]
    span = max(1, y1 - y0)
    for y in range(y0, y1 + 1):
        t = (y - y0) / span
        val_r = int(round(251 * (1 - t) + 236 * t))
        val_g = int(round(250 * (1 - t) + 232 * t))
        val_b = int(round(247 * (1 - t) + 222 * t))
        grad_draw.line([(tile_box[0], y), (tile_box[2], y)], fill=(val_r, val_g, val_b, 255))

    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(tile_box, radius=tile_radius, fill=255)

    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)

    border_layer = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    border_width = max(1, int(round(14 * s / 1024)))
    ImageDraw.Draw(border_layer).rounded_rectangle(
        tile_box,
        radius=tile_radius,
        outline=BORDER_COLOR,
        width=border_width,
    )
    img = Image.alpha_composite(img, border_layer)

    draw = ImageDraw.Draw(img)
    for i, h in enumerate(BAR_HEIGHTS):
        bx0 = int(round((224 + i * 125) * s / 1024))
        bx1 = int(round((224 + i * 125 + 76) * s / 1024))
        by0 = int(round((512 - h / 2) * s / 1024))
        by1 = int(round((512 + h / 2) * s / 1024))
        bar_radius = max(1, int(round(38 * s / 1024)))
        draw.rounded_rectangle((bx0, by0, bx1, by1), radius=bar_radius, fill=ACCENT_COLOR)

    return img


def generate_ico(output: Path | None = None) -> Path:
    """Write a multi-size ``pace.ico`` file and return its path."""
    target = output or paths.icon_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    master = render_icon(1024)
    frames = [master.resize(sz, Image.Resampling.LANCZOS) for sz in ICON_SIZES]
    frames[-1].save(
        target,
        format="ICO",
        sizes=ICON_SIZES,
        append_images=frames[:-1],
    )
    return target


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    out = Path(args[0]) if args else paths.icon_path()
    written = generate_ico(out)
    if sys.stdout is not None:
        print(f"Generated {written}", flush=True)


if __name__ == "__main__":
    main()
