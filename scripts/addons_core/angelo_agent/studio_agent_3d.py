# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo_studio_*``'s 3D prices: the catalog's estimates per model and the approval card's price.

The agent chooses a 3D model knowing what it costs (``usd_estimates`` in ``angelo_studio_catalog``: from a prompt
or from one image, with and without textures), and the person approves the generation with its price in the
approval card (``model_price_note``), the same ``flow_prices`` rows Media Studio shows under Generate
(``studio_3d_price``). An unknown price is "price unknown", never $0. No Blender dependency.
"""

from . import flow_prices, folder_rules, project_media
from .refusal_codes import RefusalError
from .studio_agent_video import kind_of


def model_price(choice, options, refs):
    """Estimated USD for one 3D generation of ``choice`` with ``options`` and ``refs`` images, or None."""
    if choice.get("mcp") and options == project_media.DETAILED:
        return None
    return flow_prices.estimate(choice["mode"], choice["id"], options, len(refs))


def model_metadata(choice, options, refs):
    record = {"price": model_price(choice, options, refs)}
    if refs and "reference_image" in refs[0]:
        record["reference_image"] = refs[0]["reference_image"]
    return record


def model_price_note(choice, options, refs):
    """' · ≈ $1.40' for the approval card (kept English, as the rest of its label)."""
    usd = model_price(choice, options, refs)
    from .media_disclosure import amount
    note = project_media.NOTE if options == project_media.DETAILED else ""
    if note and choice.get("mcp"):
        return f" · ≈ {project_media.MCP_CREDITS} credits" + note
    return " · " + ("≈ $" + amount(usd) if usd is not None else "price unknown") + note


def catalog_models(controller, entries):
    from . import model_routes
    from .studio_controls import capabilities
    result = {"models": []}
    try:
        settings = folder_rules.policy(controller)
    except RefusalError as error:
        result["3d_unavailable"] = str(error)
        settings = None
    for entry in entries:
        kind = kind_of(entry["mode"], entry["id"])
        if kind == "IMAGE" and settings and settings.get("image_background"):
            if project_media.eligible_image(entry):
                controls = capabilities(entry["mode"], entry["id"])
                controls["background"] = ["transparent"]
                result["models"].append(dict(entry, default=True, controls=controls, **model_routes.catalog_metadata(entry)))
            continue
        if kind == "3D":
            if "3d_unavailable" in result:
                continue
            if settings:
                if not project_media.eligible(entry):
                    continue
                if entry.get("mcp"):
                    price = project_media.MCP_CREDITS
                    estimates = {"credit_estimates": {"text_textured": price, "one_image_textured": price}}
                else:
                    price = model_price(entry, project_media.DETAILED, [])
                    estimates = {"usd_estimates": {"text_textured": price, "one_image_textured": price},
                                 "prices_as_of": flow_prices.as_of(entry["mode"], entry["id"], project_media.DETAILED)}
                controls = {"texture": [True], "references_max": 1}
                if settings.get("reference_model"):
                    controls["references_min"] = 1
                    result["reference_image"] = project_media.REFERENCE_REQUIRED
                    estimates["credit_estimates" if entry.get("mcp") else "usd_estimates"].pop("text_textured")
                result["models"].append(dict(entry, default=True, required_settings=settings.copy(),
                    controls=controls, **model_routes.catalog_metadata(entry), **estimates))
                continue
        result["models"].append(dict(entry, controls=capabilities(entry["mode"], entry["id"]),
                                     **model_prices(entry), **model_routes.catalog_metadata(entry)))
    if settings and not any("required_settings" in row for row in result["models"]):
        result["3d_unavailable"] = project_media.REQUIRED
    return result


def image_price_note(choice, options, refs):
    """' · ≈ $0.10' for an image's approval card, from the row Studio's dialog and Flows read (kept English)."""
    from .media_disclosure import amount
    usd = flow_prices.estimate(choice["mode"], choice["id"], options, len(refs))
    return " · " + ("≈ $" + amount(usd) if usd is not None else "price unknown")


def model_prices(entry):
    """``{"usd_estimates": ..., "prices_as_of": ...}`` for a 3D catalog entry; nothing for other kinds."""
    if kind_of(entry["mode"], entry["id"]) != "3D":
        return {}
    from .studio_controls import capabilities
    controls, table = capabilities(entry["mode"], entry["id"]), {}
    for source, references in (("text", 0), ("one_image", 1)):   # Only what the model takes (its controls).
        if not controls.get("references_min", 0) <= references <= controls.get("references_max", 1):
            continue
        for label, texture in (("textured", True), ("untextured", False)):
            if texture in controls.get("texture", [True]):
                table[f"{source}_{label}"] = flow_prices.estimate(entry["mode"], entry["id"], {"texture": texture},
                                                                  references)
    return {"usd_estimates": table, "prices_as_of": flow_prices.as_of(entry["mode"], entry["id"])}
