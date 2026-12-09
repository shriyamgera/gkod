"""A stand-in for an image-to-3D generator, started as:

  fake_generator.py <how> <source mesh> {image} {mesh}

It checks the picture is a clear-background PNG, prints progress the way the chosen generator would, and copies the
source mesh (a small closed figure the test made) to {mesh}. No model is run. Standard library only.

how: bars (tqdm bars ending in carriage returns, as Hunyuan3D-2's gen.py prints them), own (STEP lines),
silent (no progress, as the TRELLIS.2 wrapper), fail (an error and exit code 3), nomesh (exit 0, no mesh)."""

import shutil
import sys
import time


def png_has_alpha(path: str) -> bool:
    """True for a PNG whose colour type carries alpha (RGBA or grey with alpha)."""
    with open(path, "rb") as file:
        head = file.read(33)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        return False
    return head[25] in (4, 6)


def bar(desc: str, n: int, total: int) -> str:
    pct = round(100 * n / total)
    filled = "#" * (pct // 10)
    return f"\r{desc}: {pct:3d}%|{filled:<10}| {n}/{total} [00:0{n}<00:00, 1.00it/s]"


def main() -> int:
    how, source, image, mesh = sys.argv[1:5]
    if not png_has_alpha(image):
        print(f"not an RGBA PNG: {image}", file=sys.stderr)
        return 5
    print("[start] system free memory 60%", flush=True)
    if how == "bars":
        for n in range(0, 6):
            sys.stderr.write(bar("diffusion", n, 5))
            sys.stderr.flush()
            time.sleep(0.05)
        sys.stderr.write("\n")
        for n in range(0, 5):
            sys.stderr.write(bar("decode r385", n, 4))
            sys.stderr.flush()
        sys.stderr.write("\n")
    elif how == "own":
        for line in ("STEP shape 40", "STEP shape 100", "STEP surface 50"):
            print(line, flush=True)
    elif how == "silent":
        time.sleep(0.3)
    elif how == "fail":
        print("Traceback (most recent call last):", flush=True)
        print("RuntimeError: MPS backend out of memory", flush=True)
        return 3
    elif how == "nomesh":
        return 0
    shutil.copyfile(source, mesh)
    print('RESULT {"faces": 0}', flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
