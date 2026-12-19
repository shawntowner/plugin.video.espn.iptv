#!/usr/bin/env python3
"""Build the Kodi add-on repository served by GitHub Pages from docs/.

Generates, into docs/:
  - <addon_id>-<version>.zip            (the installable add-on, rebuilt from source)
  - addons.xml + addons.xml.md5         (Kodi repository index and its checksum)
  - repository.shawntowner-1.0.0.zip    (the one-time "Install from zip" repository add-on)
  - resources/icon.png, resources/fanart.png (used by absolute icon URLs in addons.xml)

Usage:
    python3 scripts/publish_repo.py
    git add docs && git commit -m "Publish Kodi repo" && git push

GitHub Pages must be configured to serve the /docs folder on the main branch.
"""

import hashlib
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ADDON_ROOT, "docs")
DIST_DIR = os.path.join(ADDON_ROOT, "dist")

REPO_OWNER = "shawntowner"
REPO_NAME = "plugin.video.espn.iptv"
PAGES_BASE = f"https://{REPO_OWNER}.github.io/{REPO_NAME}"

REPO_ADDON_ID = "repository.shawntowner"
REPO_ADDON_VERSION = "1.0.0"
REPO_ADDON_NAME = "ShawnTowner Kodi Repository"

XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def build_addon_zip() -> str:
    """Rebuild the add-on zip from source and return its path."""
    subprocess.run(
        [sys.executable, os.path.join(ADDON_ROOT, "scripts", "build_zip.py")],
        check=True,
        cwd=ADDON_ROOT,
    )
    addon_xml = ET.parse(os.path.join(ADDON_ROOT, "addon.xml")).getroot()
    zip_name = f"{addon_xml.attrib['id']}-{addon_xml.attrib['version']}.zip"
    return os.path.join(DIST_DIR, zip_name)


def clean_docs(addon_id: str) -> None:
    """Remove previously generated repository files from docs/."""
    os.makedirs(DOCS_DIR, exist_ok=True)
    prefixes = (f"{addon_id}-", f"{REPO_ADDON_ID}-", "addons.xml")
    for name in os.listdir(DOCS_DIR):
        path = os.path.join(DOCS_DIR, name)
        if os.path.isfile(path) and name.startswith(prefixes):
            os.remove(path)
    resources = os.path.join(DOCS_DIR, "resources")
    if os.path.isdir(resources):
        for name in os.listdir(resources):
            os.remove(os.path.join(resources, name))


def write_addons_xml(addon_id: str) -> None:
    """Write docs/addons.xml (single latest entry) and its MD5 checksum."""
    addon_root = ET.parse(os.path.join(ADDON_ROOT, "addon.xml")).getroot()

    # Absolute icon/fanart URLs so the Kodi repository browser can display them
    for tag in ("icon", "fanart"):
        el = addon_root.find(f"extension[@point='xbmc.addon.metadata']/assets/{tag}")
        if el is not None and el.text:
            el.text = f"{PAGES_BASE}/resources/{os.path.basename(el.text)}"

    addons_root = ET.Element("addons")
    addons_root.append(addon_root)
    ET.indent(addons_root, space="    ")
    content = XML_DECL + ET.tostring(addons_root, encoding="unicode") + "\n"

    addons_path = os.path.join(DOCS_DIR, "addons.xml")
    with open(addons_path, "w", encoding="utf-8") as f:
        f.write(content)
    digest = hashlib.md5(content.encode("utf-8")).hexdigest()
    with open(addons_path + ".md5", "w", encoding="utf-8") as f:
        f.write(digest + "\n")
    print(f"  addons.xml (addon: {addon_id}) + addons.xml.md5")


def write_repository_addon() -> str:
    """Build the one-time-install repository add-on zip; return its docs path."""
    addon_xml = f"""{XML_DECL}<addon id="{REPO_ADDON_ID}" name="{REPO_ADDON_NAME}" version="{REPO_ADDON_VERSION}" provider-name="{REPO_OWNER}">
    <extension point="xbmc.addon.repository" name="{REPO_ADDON_NAME}">
        <info compressed="false">{PAGES_BASE}/addons.xml</info>
        <checksum>{PAGES_BASE}/addons.xml.md5</checksum>
        <datadir zip="true">{PAGES_BASE}</datadir>
    </extension>
    <extension point="xbmc.addon.metadata">
        <summary lang="en_GB">Personal Kodi add-on repository</summary>
        <description lang="en_GB">Hosts SportsDB Live Sports PVR and future add-ons by {REPO_OWNER}.</description>
        <platform>all</platform>
        <license>MIT</license>
        <assets>
            <icon>icon.png</icon>
        </assets>
    </extension>
</addon>
"""
    zip_name = f"{REPO_ADDON_ID}-{REPO_ADDON_VERSION}.zip"
    docs_zip = os.path.join(DOCS_DIR, zip_name)
    with tempfile.TemporaryDirectory() as tmp:
        stage = os.path.join(tmp, REPO_ADDON_ID)
        os.makedirs(stage)
        with open(os.path.join(stage, "addon.xml"), "w", encoding="utf-8") as f:
            f.write(addon_xml)
        with open(os.path.join(ADDON_ROOT, "resources", "icon.png"), "rb") as src:
            with open(os.path.join(stage, "icon.png"), "wb") as dst:
                dst.write(src.read())
        with zipfile.ZipFile(docs_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(os.listdir(stage)):
                zf.write(os.path.join(stage, name), f"{REPO_ADDON_ID}/{name}")
    # Convenience copy next to the add-on zip for local installs
    with open(docs_zip, "rb") as src:
        with open(os.path.join(DIST_DIR, zip_name), "wb") as dst:
            dst.write(src.read())
    print(f"  {zip_name} (also copied to dist/)")
    return docs_zip


def main() -> int:
    addon_zip = build_addon_zip()
    addon_id = ET.parse(os.path.join(ADDON_ROOT, "addon.xml")).getroot().attrib["id"]

    clean_docs(addon_id)

    # Add-on zip + artwork referenced by addons.xml
    dest_zip = os.path.join(DOCS_DIR, os.path.basename(addon_zip))
    with open(addon_zip, "rb") as src, open(dest_zip, "wb") as dst:
        dst.write(src.read())
    print(f"  {os.path.basename(dest_zip)}")
    docs_resources = os.path.join(DOCS_DIR, "resources")
    os.makedirs(docs_resources, exist_ok=True)
    for art in ("icon.png", "fanart.png"):
        with open(os.path.join(ADDON_ROOT, "resources", art), "rb") as src:
            with open(os.path.join(docs_resources, art), "wb") as dst:
                dst.write(src.read())

    write_addons_xml(addon_id)
    write_repository_addon()

    print(f"\nKodi repository written to {DOCS_DIR}")
    print(f"Published base URL (after Pages deploy): {PAGES_BASE}/")
    print("\nTo publish:")
    print("  git add docs && git commit -m 'Publish Kodi repo' && git push")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
