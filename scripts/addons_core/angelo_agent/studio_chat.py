# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Studio output previews inside the chat transcript, without opening Studio."""

from .legacy_names import current_tool_name
from .ui_text import iface_


def generation_title(title, message, result):
    from .studio_assets import asset_name
    from .studio_state import KIND_LABELS, STATUS_TITLES
    kind = KIND_LABELS.get(result.get("kind"))
    if result.get("verdict"):
        title = iface_("{verdict} · {evidence}", verdict=result["verdict"], evidence=result["evidence"])
    if message.get("status") == "running" and result.get("status") in {"queued", "finishing", "downloading"}:
        title = iface_(STATUS_TITLES[result["status"]])
    if kind:
        title = iface_("{action} · {kind}", action=title, kind=iface_(kind))
    subject = asset_name(result.get("prompt") or (message.get("arguments") or {}).get("prompt"))
    if not subject and result.get("reference_names"):
        subject = asset_name(result["reference_names"][0])
    return iface_("{action} · {name}", action=title, name=subject) if subject else title


def standalone(message):
    name = current_tool_name(message.get("tool", ""))
    return (message.get("role") == "activity" and message.get("status") in {"running", "completed", "failed", "stopped"}
            and (name == "angelo_studio_generate" or (name == "angelo_studio_asset" and "verdict" in message.get("result", {}))))


def has_preview(message):
    # Chats saved before the rename record pre-rename tool names.
    return bool(message.get("role") == "activity" and current_tool_name(message.get("tool", "")).startswith("angelo_studio_")
        and message.get("result", {}).get("views") and message.get("result", {}).get("id"))


def draw_preview(message, rect):
    """Generated media as a framed, rounded tile in the card language (``ui_tokens``), the picture contained."""
    from . import chat_view, studio_media_tiles, studio_tile_previews, ui, ui_tokens
    views = message["result"]["views"]
    x, y, w, h = rect
    chat_view.shape(x, y, w, h, ui_tokens.EDGE, ui_tokens.RADIUS_PANEL)
    chat_view.shape(x + 1, y + 1, w - 2, h - 2, ui_tokens.PANEL, ui_tokens.RADIUS_PANEL - 1)
    width = (w - 6) / len(views) - 6
    for index, view in enumerate(views):
        if isinstance(view, dict) and view.get("kind") == "image" and view.get("path"):
            snapshot = studio_tile_previews.Snapshot(ui._controller.references, view["path"])
            studio_media_tiles.picture(snapshot, (x + 6 + index * (width + 6), y + 6, width, h - 12), fit="contain")
