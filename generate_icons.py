"""Generate circular Sona app icons and sync Desktop & Android icons."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


def create_sona_icon(size: int = 512, shape: str = "circle") -> Image.Image:
    img = Image.new("RGBA", (size, size), (8, 6, 16, 255))

    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)

    for r in range(int(size * 0.7), 0, -4):
        alpha = int(62 * (1 - r / (size * 0.7)))
        gdraw.ellipse(
            [size * 0.14 - r, size * 0.14 - r, size * 0.14 + r, size * 0.14 + r],
            fill=(139, 92, 246, alpha),
        )

    for r in range(int(size * 0.65), 0, -4):
        alpha = int(52 * (1 - r / (size * 0.65)))
        gdraw.ellipse(
            [size * 0.85 - r, size * 0.86 - r, size * 0.85 + r, size * 0.86 + r],
            fill=(168, 85, 247, alpha),
        )

    for r in range(int(size * 0.42), 0, -3):
        alpha = int(80 * (1 - r / (size * 0.42)))
        gdraw.ellipse(
            [size * 0.5 - r, size * 0.5 - r, size * 0.5 + r, size * 0.5 + r],
            fill=(109, 40, 217, alpha),
        )

    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(2, size // 32)))
    img = Image.alpha_composite(img, glow)

    note_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    nd = ImageDraw.Draw(note_layer)

    cx = size * 0.44
    cy = size * 0.66
    rx = size * 0.115
    ry = size * 0.085
    stem_w = max(3, int(size * 0.068))
    stem_x = cx + rx * 0.55
    stem_top = size * 0.24
    stem_bot = cy

    note_glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ngd = ImageDraw.Draw(note_glow)
    ngd.ellipse([cx - rx * 1.3, cy - ry * 1.3, cx + rx * 1.3, cy + ry * 1.3], fill=(192, 132, 252, 125))
    ngd.rounded_rectangle(
        [stem_x - stem_w * 0.8, stem_top, stem_x + stem_w * 1.4, stem_bot],
        radius=stem_w // 2,
        fill=(192, 132, 252, 115),
    )
    note_glow = note_glow.filter(ImageFilter.GaussianBlur(radius=max(3, size // 22)))
    img = Image.alpha_composite(img, note_glow)

    head_color = (245, 240, 255, 255)
    nd.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=head_color)
    nd.rounded_rectangle(
        [stem_x - stem_w // 2, stem_top, stem_x + stem_w // 2 + (stem_w % 2), stem_bot],
        radius=stem_w // 2,
        fill=head_color,
    )
    flag_pts = [
        (stem_x - stem_w // 2, stem_top),
        (stem_x + size * 0.19, stem_top + size * 0.11),
        (stem_x + size * 0.20, stem_top + size * 0.24),
        (stem_x + size * 0.14, stem_top + size * 0.29),
        (stem_x + size * 0.13, stem_top + size * 0.18),
        (stem_x + stem_w // 2, stem_top + size * 0.10),
    ]
    nd.polygon(flag_pts, fill=(221, 214, 254, 255))

    img = Image.alpha_composite(img, note_layer)

    # Anti-aliased mask (circle for desktop/web, rounded-square for Android phone)
    mask = Image.new("L", (size * 4, size * 4), 0)
    mdraw = ImageDraw.Draw(mask)
    pad = 8
    if shape == "rounded_square":
        rad = int(size * 4 * 0.22)
        mdraw.rounded_rectangle([pad, pad, size * 4 - pad, size * 4 - pad], radius=rad, fill=255)
    else:
        mdraw.ellipse([pad, pad, size * 4 - pad, size * 4 - pad], fill=255)
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)

    shaped = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shaped.paste(img, (0, 0), mask)

    ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(ring)
    if shape == "rounded_square":
        rdraw.rounded_rectangle(
            [2, 2, size - 3, size - 3],
            radius=int(size * 0.22),
            outline=(167, 139, 250, 95),
            width=max(2, size // 128),
        )
    else:
        rdraw.ellipse(
            [2, 2, size - 3, size - 3],
            outline=(167, 139, 250, 95),
            width=max(2, size // 128),
        )
    return Image.alpha_composite(shaped, ring)


def sync_desktop_shortcut(root: Path) -> None:
    """Refresh Desktop shortcut so Windows displays the latest Sona icon immediately."""
    ps_script = root / "create_desktop_shortcut.ps1"
    if not ps_script.exists():
        return
    try:
        subprocess.run(
            ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(ps_script)],
            check=False,
            capture_output=True,
            timeout=10,
        )
    except Exception:
        pass


def main() -> None:
    root = Path(__file__).parent
    icons_dir = root / "static" / "icons"
    icons_dir.mkdir(parents=True, exist_ok=True)

    icon_512 = create_sona_icon(512)
    icon_512.save(icons_dir / "icon-512.png", format="PNG")

    icon_192 = icon_512.resize((192, 192), Image.Resampling.LANCZOS)
    icon_192.save(icons_dir / "icon-192.png", format="PNG")

    icon_512.save(
        icons_dir / "favicon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    icon_512.save(
        root / "sona.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    d_xxxhdpi = root / "android" / "app" / "src" / "main" / "res" / "mipmap-xxxhdpi"
    d_xxhdpi = root / "android" / "app" / "src" / "main" / "res" / "mipmap-xxhdpi"
    if (root / "android").exists():
        d_xxxhdpi.mkdir(parents=True, exist_ok=True)
        d_xxhdpi.mkdir(parents=True, exist_ok=True)
        phone_512 = create_sona_icon(512, shape="rounded_square")
        phone_192 = phone_512.resize((192, 192), Image.Resampling.LANCZOS)
        phone_512.save(d_xxxhdpi / "ic_launcher.png", format="PNG")
        phone_192.save(d_xxhdpi / "ic_launcher.png", format="PNG")

    sync_desktop_shortcut(root)
    print("Generated circular Sona icons and synced shortcuts.")


if __name__ == "__main__":
    main()
