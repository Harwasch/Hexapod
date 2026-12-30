"""Each row shows the context in sent order, then the corresponding result."""

from pathlib import Path

from PIL import Image, ImageDraw

from .plan import Pool, key


def sheet(pool: Pool, rows: list[dict], pictures: Path, output: Path) -> None:
    width, height = 208, 117
    cols = 4
    # One strip per distinct context, then all pictures using that strip.
    groups: dict[tuple, list[dict]] = {}
    for row in rows:
        groups.setdefault(tuple(row["photos"]), []).append(row)
    lines = 1 + sum(
        (len(order) + cols - 1) // cols + (len(group) + cols - 1) // cols
        for order, group in groups.items()
    )
    canvas = Image.new("RGB", (cols * width, lines * (height + 20)), "#202631")
    draw = ImageDraw.Draw(canvas)
    line = 0

    def tile(i: int, label: str, img: Image.Image | None) -> None:
        x, y = i % cols * width, (line + i // cols) * (height + 20)
        if img is not None:
            canvas.paste(img.resize((width, height)), (x, y))
        draw.text((x + 4, y + height + 2), label, font_size=13)

    for i, name in enumerate(("truth", "stale")):
        tile(i, name, Image.open(pool.folder / f"{name}.png"))
    draw.text((width * 2 + 10, 40), f"Simulated   {pool.folder.name}", font_size=22)
    line += 1
    for order, group in groups.items():
        for i, k in enumerate(order):
            tile(i, k, Image.fromarray(pool.photos[k].rgb))
        line += (len(order) + cols - 1) // cols
        for i, row in enumerate(group):
            file = pictures / f"{key(row)}.png"
            tile(
                i,
                f"{row['test']}  {row['variant']}  #{row['repeat']}",
                Image.open(file) if file.exists() else None,
            )
        line += (len(group) + cols - 1) // cols
    canvas.save(output, quality=90)
