"""Unified static tunnel-ban scanner for Kaggle, Colab, and Lane B payloads/scripts/notebooks."""

from __future__ import annotations

import re
from typing import Any

# Non-alphanumeric boundaries match tokens like "ngrok_auth_token" while avoiding
# false positives on normal words (e.g., "before", "boring", "keyboard", "format").
_BANNED_TUNNEL_REGEXES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ngrok", re.compile(r"(?<![A-Za-z0-9])ngrok(?![A-Za-z0-9])", re.IGNORECASE)),
    ("pyngrok", re.compile(r"(?<![A-Za-z0-9])pyngrok(?![A-Za-z0-9])", re.IGNORECASE)),
    ("cloudflared", re.compile(r"(?<![A-Za-z0-9])cloudflared(?![A-Za-z0-9])", re.IGNORECASE)),
    ("trycloudflare.com", re.compile(r"trycloudflare\.com", re.IGNORECASE)),
    ("localtunnel", re.compile(r"(?<![A-Za-z0-9])localtunnel(?![A-Za-z0-9])", re.IGNORECASE)),
    ("lt --port", re.compile(r"(?<![A-Za-z0-9])lt(?:[\s'\",]+)--port(?![A-Za-z0-9])", re.IGNORECASE)),
    (
        "bore",
        re.compile(
            r"(?<![A-Za-z0-9])bore(?:[\s'\",]+)(?:local|server)(?![A-Za-z0-9])|bore\.pub|bore-cli",
            re.IGNORECASE,
        ),
    ),
    (
        "reverse_ssh",
        re.compile(
            r"(?<![A-Za-z0-9])ssh(?![A-Za-z0-9])[^\r\n]*[\s'\",]-[A-Za-z]*R(?:\b|(?=\d|['\",:\s]))",
            re.IGNORECASE,
        ),
    ),
    ("autossh", re.compile(r"(?<![A-Za-z0-9])autossh(?![A-Za-z0-9])", re.IGNORECASE)),
    ("serveo.net", re.compile(r"serveo\.net", re.IGNORECASE)),
    ("localhost.run", re.compile(r"localhost\.run", re.IGNORECASE)),
)


def scan_text_for_banned_tunnels(text: str) -> str | None:
    """Return the matched banned tunnel label if text contains reverse-tunnel code, else None."""
    if not text:
        return None
    for label, pattern in _BANNED_TUNNEL_REGEXES:
        if pattern.search(text):
            return label
    return None


def scan_payload_for_banned_tunnels(payload: Any) -> str | None:
    """Recursively scan dict keys/values, lists, tuples, and strings for banned tunnel patterns."""
    if isinstance(payload, str):
        return scan_text_for_banned_tunnels(payload)
    if isinstance(payload, dict):
        for k, v in payload.items():
            key_hit = scan_text_for_banned_tunnels(str(k))
            if key_hit is not None:
                return key_hit
            val_hit = scan_payload_for_banned_tunnels(v)
            if val_hit is not None:
                return val_hit
    elif isinstance(payload, (list, tuple, set)):
        for item in payload:
            item_hit = scan_payload_for_banned_tunnels(item)
            if item_hit is not None:
                return item_hit
    return None


def scan_notebook_for_banned_tunnels(notebook: dict[str, Any]) -> str | None:
    """Scan all cell sources and metadata inside an nbformat v4 Jupyter notebook dict."""
    metadata_hit = scan_payload_for_banned_tunnels(notebook.get("metadata", {}))
    if metadata_hit is not None:
        return metadata_hit

    for cell in notebook.get("cells", []):
        if not isinstance(cell, dict):
            continue
        source = cell.get("source", "")
        text = "".join(str(line) for line in source) if isinstance(source, list) else str(source)
        hit = scan_text_for_banned_tunnels(text)
        if hit is not None:
            return hit
        cell_meta_hit = scan_payload_for_banned_tunnels(cell.get("metadata", {}))
        if cell_meta_hit is not None:
            return cell_meta_hit
    return None
