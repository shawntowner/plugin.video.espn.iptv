#!/usr/bin/env python3
"""Build the Kodi add-on repository served by GitHub Pages from docs/.

Generates, into docs/:
  - index.html + .nojekyll                        (Kodi File Manager HTTP directory listing)
  - addons.xml + addons.xml.md5                   (Kodi repository index and checksum)
  - <addon_id>/<addon_id>-<version>.zip (+ .md5)  (Kodi <datadir zip="true"> layout)
  - <repo_id>/<repo_id>-<version>.zip (+ .md5)    (self-updating repository add-on)
  - <repo_id>-<version>.zip & <addon_id>-<version>.zip at root for easy File Manager install
  - resources/icon.png, resources/fanart.png

Usage:
    python3 scripts/publish_repo.py
    git add docs dist && git commit -m "Publish Kodi repo" && git push

GitHub Pages must be configured to serve the /docs folder on the main branch.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone

ADDON_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ADDON_ROOT, "docs")
DIST_DIR = os.path.join(ADDON_ROOT, "dist")

REPO_OWNER = "shawntowner"
REPO_NAME = "plugin.video.espn.iptv"
PAGES_BASE = f"https://{REPO_OWNER}.github.io/{REPO_NAME}"

REPO_ADDON_ID = "repository.shawntowner"
REPO_ADDON_VERSION = "1.0.1"
REPO_ADDON_NAME = "ShawnTowner Kodi Repository"

XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'


def _md5_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_md5(path: str) -> str:
    digest = _md5_file(path)
    with open(path + ".md5", "w", encoding="utf-8") as f:
        f.write(digest + "\n")
    return digest


def _repo_addon_xml_text() -> str:
    return f"""{XML_DECL}<addon id="{REPO_ADDON_ID}" name="{REPO_ADDON_NAME}" version="{REPO_ADDON_VERSION}" provider-name="{REPO_OWNER}">
    <requires>
        <import addon="xbmc.addon" version="12.0.0"/>
    </requires>
    <extension point="xbmc.addon.repository" name="{REPO_ADDON_NAME}">
        <dir>
            <info compressed="false">{PAGES_BASE}/addons.xml</info>
            <checksum>{PAGES_BASE}/addons.xml.md5</checksum>
            <datadir zip="true">{PAGES_BASE}/</datadir>
        </dir>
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
    prefixes = (f"{addon_id}-", f"{REPO_ADDON_ID}-", "addons.xml", "index.html")
    for name in os.listdir(DOCS_DIR):
        path = os.path.join(DOCS_DIR, name)
        if os.path.isfile(path) and name.startswith(prefixes):
            os.remove(path)
    for sub in ("resources", addon_id, REPO_ADDON_ID):
        sub_path = os.path.join(DOCS_DIR, sub)
        if os.path.isdir(sub_path):
            shutil.rmtree(sub_path)


def write_addons_xml(addon_id: str) -> None:
    """Write docs/addons.xml (main add-on + repository add-on) and its MD5 checksum."""
    addon_root = ET.parse(os.path.join(ADDON_ROOT, "addon.xml")).getroot()
    repo_root = ET.fromstring(_repo_addon_xml_text())

    addons_root = ET.Element("addons")
    addons_root.append(addon_root)
    addons_root.append(repo_root)
    ET.indent(addons_root, space="    ")
    content = XML_DECL + ET.tostring(addons_root, encoding="unicode") + "\n"

    addons_path = os.path.join(DOCS_DIR, "addons.xml")
    with open(addons_path, "w", encoding="utf-8") as f:
        f.write(content)
    digest = hashlib.md5(content.encode("utf-8")).hexdigest()
    with open(addons_path + ".md5", "w", encoding="utf-8") as f:
        f.write(digest + "\n")
    print(f"  addons.xml (addons: {addon_id}, {REPO_ADDON_ID}) + addons.xml.md5")


def write_repository_addon() -> str:
    """Build the repository add-on zip into docs/ (root + datadir subdir) and dist/."""
    addon_xml = _repo_addon_xml_text()
    zip_name = f"{REPO_ADDON_ID}-{REPO_ADDON_VERSION}.zip"
    docs_root_zip = os.path.join(DOCS_DIR, zip_name)
    repo_subdir = os.path.join(DOCS_DIR, REPO_ADDON_ID)
    os.makedirs(repo_subdir, exist_ok=True)
    docs_datadir_zip = os.path.join(repo_subdir, zip_name)

    with tempfile.TemporaryDirectory() as tmp:
        stage = os.path.join(tmp, REPO_ADDON_ID)
        os.makedirs(stage)
        with open(os.path.join(stage, "addon.xml"), "w", encoding="utf-8") as f:
            f.write(addon_xml)
        shutil.copyfile(
            os.path.join(ADDON_ROOT, "resources", "icon.png"),
            os.path.join(stage, "icon.png"),
        )
        with zipfile.ZipFile(docs_root_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(os.listdir(stage)):
                zf.write(os.path.join(stage, name), f"{REPO_ADDON_ID}/{name}")

    shutil.copyfile(docs_root_zip, docs_datadir_zip)
    _write_md5(docs_datadir_zip)
    shutil.copyfile(
        os.path.join(ADDON_ROOT, "resources", "icon.png"),
        os.path.join(repo_subdir, "icon.png"),
    )

    # Remove stale repository zip versions from dist/ and copy latest
    for existing in os.listdir(DIST_DIR):
        if existing.startswith(f"{REPO_ADDON_ID}-") and existing.endswith(".zip"):
            os.remove(os.path.join(DIST_DIR, existing))
    shutil.copyfile(docs_root_zip, os.path.join(DIST_DIR, zip_name))
    print(f"  {zip_name} (root, {REPO_ADDON_ID}/ + .md5, and dist/)")
    return docs_root_zip


def write_kodi_directory_index(zip_filenames: list) -> None:
    """Generate an Apache/Nginx-style index.html so Kodi File Manager can browse the URL."""
    now_str = datetime.now(timezone.utc).strftime("%d-%b-%Y %H:%M")
    rows = []
    for fname in zip_filenames:
        size = os.path.getsize(os.path.join(DOCS_DIR, fname))
        rows.append(f'<a href="{fname}">{fname}</a>{" " * max(2, 44 - len(fname))}{now_str}   {size}')

    html = (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        f"  <title>Index of /{REPO_NAME}/</title>\n"
        "</head>\n"
        "<body>\n"
        f"  <h1>Index of /{REPO_NAME}/</h1>\n"
        "  <hr>\n"
        "  <pre>\n"
        + "\n".join(rows)
        + "\n  </pre>\n"
        "  <hr>\n"
        "</body>\n"
        "</html>\n"
    )
    with open(os.path.join(DOCS_DIR, "index.html"), "w", encoding="utf-8") as f:
        f.write(html)
    # Disable Jekyll processing on GitHub Pages so raw XML/MD5/ZIP files serve untouched
    with open(os.path.join(DOCS_DIR, ".nojekyll"), "w", encoding="utf-8") as f:
        f.write("")
    print("  index.html (Kodi File Manager source) + .nojekyll")


def main() -> int:
    addon_zip = build_addon_zip()
    addon_id = ET.parse(os.path.join(ADDON_ROOT, "addon.xml")).getroot().attrib["id"]
    addon_zip_name = os.path.basename(addon_zip)

    clean_docs(addon_id)

    # 1. Place main add-on zip in Kodi <datadir zip="true"> subdir (<addon_id>/<zip> + .md5)
    #    and also at docs/ root for direct File Manager install
    addon_subdir = os.path.join(DOCS_DIR, addon_id)
    addon_sub_res = os.path.join(addon_subdir, "resources")
    os.makedirs(addon_sub_res, exist_ok=True)
    datadir_zip = os.path.join(addon_subdir, addon_zip_name)
    root_zip = os.path.join(DOCS_DIR, addon_zip_name)
    shutil.copyfile(addon_zip, datadir_zip)
    _write_md5(datadir_zip)
    shutil.copyfile(addon_zip, root_zip)
    print(f"  {addon_zip_name} (root and {addon_id}/ + .md5)")

    # 2. Artwork in both <addon_id>/resources/ (datadir relative) and docs/resources/
    docs_resources = os.path.join(DOCS_DIR, "resources")
    os.makedirs(docs_resources, exist_ok=True)
    for art in ("icon.png", "fanart.png"):
        src_art = os.path.join(ADDON_ROOT, "resources", art)
        shutil.copyfile(src_art, os.path.join(addon_sub_res, art))
        shutil.copyfile(src_art, os.path.join(docs_resources, art))

    # 3. Repository add-on zip, master addons.xml + md5, and Kodi File Manager index.html
    repo_zip = write_repository_addon()
    write_addons_xml(addon_id)
    write_kodi_directory_index([os.path.basename(repo_zip), addon_zip_name])

    print(f"\nKodi repository written to {DOCS_DIR}")
    print(f"Published base URL (after Pages deploy): {PAGES_BASE}/")
    print("\nTo publish:")
    print("  git add docs dist && git commit -m 'Publish Kodi repo' && git push")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
