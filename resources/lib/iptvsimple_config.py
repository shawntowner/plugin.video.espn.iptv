"""Kodi-independent helpers for merging PVR IPTV Simple Client playlists.

The add-on never edits a user's original M3U or XMLTV file. Instead it writes
merged copies into its own data directory and points each existing IPTV Simple
instance at those copies. XML settings are edited in place so other instances
and their settings remain intact.
"""

import hashlib
import os
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Sequence, Tuple

_M3U_EPG_ATTR_RE = re.compile(
    r"\s+(?:url-tvg|x-tvg-url)\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s]+)",
    re.IGNORECASE,
)
_TVG_ID_RE = re.compile(r"\btvg-id\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s]+))", re.IGNORECASE)


def discover_config_paths(profile_dir: str) -> List[str]:
    """Return existing IPTV Simple settings files, including multi-instances."""
    if not profile_dir or not os.path.isdir(profile_dir):
        return []
    names = [name for name in os.listdir(profile_dir) if name.lower().endswith(".xml")]

    def priority(name: str) -> Tuple[int, str]:
        lower = name.lower()
        if lower.startswith("instance-settings-"):
            return (0, name)
        if lower.startswith("instance-"):
            return (1, name)
        if lower == "settings.xml":
            return (2, name)
        return (3, name)

    return [os.path.join(profile_dir, name) for name in sorted(names, key=priority)]


def _find_setting(root: ET.Element, setting_id: str) -> Optional[ET.Element]:
    for element in root.iter("setting"):
        if element.attrib.get("id") == setting_id:
            return element
    return None


def read_setting(path: str, setting_id: str) -> str:
    """Read a Kodi XML setting value, returning an empty string if absent."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return ""
    setting = _find_setting(root, setting_id)
    if setting is None:
        return ""
    value = setting.find("value")
    if value is not None:
        return (value.text or "").strip()
    if "value" in setting.attrib:
        return setting.attrib.get("value", "").strip()
    return (setting.text or "").strip()


def write_settings(path: str, values: Dict[str, str]) -> None:
    """Write Kodi XML settings without replacing any unrelated settings."""
    tree = ET.parse(path)
    root = tree.getroot()
    for setting_id, value in values.items():
        setting = _find_setting(root, setting_id)
        if setting is None:
            section = root.find("section")
            if section is None:
                section = ET.SubElement(root, "section", {"id": "pvr.iptvsimple"})
            group = section.find("group")
            if group is None:
                group = ET.SubElement(section, "group", {"id": "general"})
            setting = ET.SubElement(group, "setting", {"id": setting_id})
        value_element = setting.find("value")
        if value_element is None:
            value_element = ET.SubElement(setting, "value")
        value_element.text = str(value)
        # Also support the compact <setting id="..." value="..."/> form.
        if "value" in setting.attrib:
            setting.attrib["value"] = str(value)
    tree.write(path, encoding="utf-8", xml_declaration=True)


def _split_m3u(text: str) -> Tuple[List[str], List[List[str]]]:
    header: List[str] = []
    blocks: List[List[str]] = []
    current: Optional[List[str]] = None
    for line in (text or "").splitlines():
        if line.upper().startswith("#EXTINF:"):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is None:
            header.append(line)
        else:
            current.append(line)
    if current is not None:
        blocks.append(current)
    return header, blocks


def _block_channel_id(block: Sequence[str]) -> str:
    if not block:
        return ""
    match = _TVG_ID_RE.search(block[0])
    if not match:
        return ""
    return next((value for value in match.groups() if value is not None), "")


def _header_with_epg(header: Sequence[str], epg_path: str) -> List[str]:
    lines = list(header)
    header_index = next(
        (i for i, line in enumerate(lines) if line.upper().startswith("#EXTM3U")),
        None,
    )
    if header_index is None:
        lines.insert(0, "#EXTM3U")
        header_index = 0
    safe_epg = (epg_path or "").replace('"', "'").replace("\r", " ").replace("\n", " ")
    lines[header_index] = _M3U_EPG_ATTR_RE.sub("", lines[header_index])
    lines[header_index] += f' url-tvg="{safe_epg}" x-tvg-url="{safe_epg}"'
    return lines


def extract_m3u_epg_location(text: str) -> str:
    """Return the EPG URL/path declared by an M3U header, if present."""
    for line in (text or "").splitlines():
        if not line.upper().startswith("#EXTM3U"):
            continue
        match = re.search(
            r"(?:url-tvg|x-tvg-url)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s]+))",
            line,
            re.IGNORECASE,
        )
        if match:
            return next((value for value in match.groups() if value is not None), "")
    return ""


def merge_m3u_text(base_text: str, generated_text: str, epg_path: str) -> str:
    """Append generated sports entries while preserving the base playlist.

    Existing entries with the same tvg-id as a generated sports entry are
    replaced, making repeated syncs idempotent even without a marker file.
    """
    base_header, base_blocks = _split_m3u(base_text or "")
    generated_header, generated_blocks = _split_m3u(generated_text or "")
    generated_ids = {_block_channel_id(block) for block in generated_blocks}
    generated_ids.discard("")
    base_blocks = [
        block for block in base_blocks if _block_channel_id(block) not in generated_ids
    ]

    header = base_header if any(line.upper().startswith("#EXTM3U") for line in base_header) else generated_header
    if not header:
        header = ["#EXTM3U"]
    lines = _header_with_epg(header, epg_path)
    for block in base_blocks + generated_blocks:
        lines.extend(block)
    return "\n".join(line for line in lines if line.strip()) + "\n"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _programme_key(element: ET.Element) -> Tuple[str, str, str]:
    channel = element.attrib.get("channel", "")
    start = element.attrib.get("start", "")
    title = next((child.text or "" for child in element if _local_name(child.tag) == "title"), "")
    # A generated programme replaces an older programme in the same slot.
    return (channel, start, "" if start else title)


def merge_epg_text(base_text: str, generated_text: str) -> str:
    """Merge two XMLTV documents, preferring generated entries on collisions."""
    if not (base_text or "").strip():
        return generated_text or ""
    if not (generated_text or "").strip():
        return base_text or ""
    base_root = ET.fromstring(base_text)
    generated_root = ET.fromstring(generated_text)

    channels: Dict[str, ET.Element] = {}
    programmes: Dict[Tuple[str, str, str], ET.Element] = {}
    programme_order: List[Tuple[str, str, str]] = []
    for root in (base_root, generated_root):
        for child in list(root):
            name = _local_name(child.tag)
            if name == "channel":
                key = child.attrib.get("id") or ET.tostring(child, encoding="unicode")
                channels[key] = child
            elif name == "programme":
                key = _programme_key(child)
                if key not in programmes:
                    programme_order.append(key)
                programmes[key] = child

    result = ET.Element("tv", dict(base_root.attrib))
    for channel in channels.values():
        result.append(channel)
    for key in programme_order:
        result.append(programmes[key])
    body = ET.tostring(result, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE tv SYSTEM "xmltv.dtd">\n' + body + "\n"


def merged_output_paths(config_path: str, output_dir: str) -> Tuple[str, str]:
    """Return stable, per-instance merged M3U/EPG paths in the add-on data dir."""
    digest = hashlib.sha1(os.path.abspath(config_path).encode("utf-8")).hexdigest()[:10]
    stem = os.path.splitext(os.path.basename(config_path))[0]
    safe_stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem) or "instance"
    folder = os.path.join(output_dir, "iptvsimple_merged")
    return (
        os.path.join(folder, f"{safe_stem}-{digest}-channels.m3u8"),
        os.path.join(folder, f"{safe_stem}-{digest}-epg.xml"),
    )
