"""Package Sona-PC.zip and sync website/ assets (Sona.apk, icons) for hosting."""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent
WEBSITE = ROOT / "website"
WEBSITE.mkdir(parents=True, exist_ok=True)

INCLUDE_FILES = [
    "server.py",
    "metadata_engine.py",
    "launch_desktop.py",
    "generate_icons.py",
    "requirements.txt",
    "start_sona.bat",
    "start_sona.vbs",
    "create_desktop_shortcut.ps1",
    "sona.ico",
]


def main() -> None:
    # Copy circular icons & APK into website/
    shutil.copyfile(ROOT / "static" / "icons" / "icon-512.png", WEBSITE / "icon-512.png")
    shutil.copyfile(ROOT / "static" / "icons" / "icon.svg", WEBSITE / "icon.svg")
    apk_src = ROOT / "static" / "Sona.apk"
    if apk_src.is_file():
        shutil.copyfile(apk_src, WEBSITE / "Sona.apk")

    # Build portable Sona-PC.zip
    zip_path = WEBSITE / "Sona-PC.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in INCLUDE_FILES:
            p = ROOT / rel
            if p.is_file():
                zf.write(p, arcname=f"Sona/{rel}")
        static_dir = ROOT / "static"
        for p in static_dir.rglob("*"):
            if p.is_file() and p.name != "Sona.apk":
                zf.write(p, arcname=f"Sona/{p.relative_to(ROOT).as_posix()}")

    print("Packaged website release:", zip_path, f"({zip_path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
