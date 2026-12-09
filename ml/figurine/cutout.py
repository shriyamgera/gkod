"""The cut-out step of a figurine: the subject on a transparent background, cropped and centred on a square.

engine.py imports it. It is also a script for any Python that has rembg (such as the image-to-3D model's own
environment), so GKOD_FIGURINE_CUTOUT can point at it (docs/figurine-bridge.md):

  <python with rembg> ml/figurine/cutout.py <picture> <cutout.png>

Only Pillow and numpy at the top, and no imports from this package, so the script runs on its own. rembg (MIT) with
the U2-Net model (Apache-2.0) is imported only when a background has to be removed; its model file is read from
U2NET_HOME. Never BRIA RMBG: its weights are non-commercial."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

# the square is this many times the subject's larger side, as in the 9 and 10 Dec Hunyuan trials
MARGIN = 1.15
# a picture counts as cut out when at least this share of it is clear and at least this share is kept
MIN_SHARE = 0.01
# pixels at least this opaque belong to the subject when cropping
SUBJECT_ALPHA = 16


def open_picture(path: str | Path) -> Image.Image:
    """The picture, turned the way the camera's EXIF tag says, fully read."""
    with Image.open(path) as image:
        image.load()
        return ImageOps.exif_transpose(image)


def alpha(image: Image.Image) -> np.ndarray | None:
    """The alpha channel, or None when the picture has none."""
    if "A" not in image.getbands() and not (image.mode == "P" and "transparency" in image.info):
        return None
    return np.asarray(image.convert("RGBA"))[:, :, 3]


def has_cutout(image: Image.Image) -> bool:
    """True when the picture already has a real transparent background: part of it clear and part of it kept."""
    a = alpha(image)
    if a is None:
        return False
    return float((a < 128).mean()) >= MIN_SHARE and float((a >= 128).mean()) >= MIN_SHARE


def centre(image: Image.Image, margin: float = MARGIN) -> Image.Image:
    """The subject cropped to its outline and centred on a clear square margin times its larger side.
    Raises ValueError when nothing is left of the subject."""
    rgba = image.convert("RGBA")
    a = np.asarray(rgba)[:, :, 3]
    ys, xs = np.nonzero(a >= SUBJECT_ALPHA)
    if len(xs) == 0:
        raise ValueError("No subject was found in the picture: the cut-out is empty.")
    subject = rgba.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    side = max(1, round(max(subject.size) * margin))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(subject, ((side - subject.width) // 2, (side - subject.height) // 2))
    return canvas


def rembg_available() -> bool:
    try:
        import rembg  # noqa: F401
    except ImportError:
        return False
    return True


def remove_background(image: Image.Image) -> Image.Image:
    """The subject cut out with rembg's U2-Net model (read from U2NET_HOME, default ~/.u2net)."""
    import rembg

    out = rembg.remove(image.convert("RGB"), session=rembg.new_session("u2net"))
    return out if isinstance(out, Image.Image) else Image.open(out)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: cutout.py <picture> <cutout.png>", file=sys.stderr)
        return 2
    source, target = argv
    try:
        picture = open_picture(source)
        if not has_cutout(picture):
            if not rembg_available():
                print("cutout.py: rembg is not installed in this Python, so the background cannot be removed.", file=sys.stderr)
                return 2
            picture = remove_background(picture)
        centre(picture).save(target, format="PNG")
    except (OSError, ValueError) as e:
        print(f"cutout.py: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
