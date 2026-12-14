"""Normalise the downloaded news imagery for the decks (crop / convert)."""
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"


def crop_top(src: str, dst: str, height: int = 880, width: int = 1280) -> None:
    path = ASSETS / src
    image = Image.open(path).convert("RGB")
    box = (0, 0, image.width, min(height, image.height))
    cropped = image.crop(box)
    if cropped.width != width:
        ratio = width / cropped.width
        cropped = cropped.resize((width, int(cropped.height * ratio)), Image.LANCZOS)
    cropped.save(ASSETS / dst, quality=88)
    print(f"{dst}: {cropped.width}x{cropped.height}")


def to_png(src: str, dst: str) -> None:
    image = Image.open(ASSETS / src).convert("RGB")
    image.save(ASSETS / dst)
    print(f"{dst}: {image.width}x{image.height}")


if __name__ == "__main__":
    crop_top("_nfp_full.png", "nfp-40pc.jpg", height=900)
    to_png("dailytrust-silos.jpg", "dailytrust-silos.png")
    print("done")
