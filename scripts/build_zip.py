#!/usr/bin/env python3
"""Build an installable Kodi add-on .zip archive in dist/."""

import os
import xml.etree.ElementTree as ET
import zipfile

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXCLUDE_DIRS = {".git", "__pycache__", "dist", "docs", "out", "tests", ".pytest_cache", "scripts"}
EXCLUDE_EXTS = {".pyc", ".pyo", ".zip"}


def build_zip() -> str:
    addon_xml_path = os.path.join(ADDON_ROOT, "addon.xml")
    root = ET.parse(addon_xml_path).getroot()
    addon_id = root.attrib["id"]
    version = root.attrib["version"]

    dist_dir = os.path.join(ADDON_ROOT, "dist")
    os.makedirs(dist_dir, exist_ok=True)
    zip_path = os.path.join(dist_dir, f"{addon_id}-{version}.zip")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for dirpath, dirnames, filenames in os.walk(ADDON_ROOT):
            dirnames[:] = [d for d in sorted(dirnames) if d not in EXCLUDE_DIRS]
            for filename in sorted(filenames):
                if any(filename.endswith(ext) for ext in EXCLUDE_EXTS):
                    continue
                if filename.startswith("."):
                    continue
                full_path = os.path.join(dirpath, filename)
                rel_path = os.path.relpath(full_path, ADDON_ROOT)
                arcname = os.path.join(addon_id, rel_path)
                zf.write(full_path, arcname)

    return zip_path


if __name__ == "__main__":
    out = build_zip()
    print(f"Built Kodi add-on zip: {out}")
