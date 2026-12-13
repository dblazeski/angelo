# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The angelo-3d block of a reviewed working folder and its Studio generation evidence."""

import hashlib
import json
import re

from . import folder_rules, project_rules
from .refusal_codes import RefusalError

MODEL = "v3.5-20261108"
PROVIDER = "tripo_api"
REFERENCE_MODEL = "gemini-nano-banana-3"
REFERENCE_REQUIRED = ("AGENTS.md requires one transparent PNG from the Gemini Images API using gemini-nano-banana-3. "
                      "Generate it from the prompt, inspect it with angelo_studio_asset, then submit only the "
                      "passing ASSET as the reference. Tripo receives the image alone.")
DETAILED = {"geometry_quality": "detailed", "texture": True, "texture_quality": "detailed", "pbr": True}
SETTINGS = {"provider": PROVIDER, "model": MODEL, **DETAILED, "face_limit": None}
NOTE = " · Detailed geometry and 4K textures · PBR · adaptive faces"
MCP_SETTINGS = {"family": "hd", "model_version": MODEL, **DETAILED}
MCP_CREDITS = 70  # HD 3.5 (30), detailed geometry (15), 4K texture (20), PBR (5).
INVALID = "Use one valid angelo-3d block in AGENTS.md"
REQUIRED = "AGENTS.md requires a verified Tripo connection with v3.5-20261108. No substitution."
MISMATCH = "This model or its generation record doesn't match the working folder's AGENTS.md"


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise project_rules.RulesError(INVALID)
    return result


def parse(text):
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if re.match(r"\s*(?:`{3,}|~{3,})\s*angelo-3d", line, re.I)]
    if not starts:
        return None
    start = starts[0]
    if len(starts) != 1 or lines[start].strip() != "```angelo-3d":
        raise project_rules.RulesError(INVALID)
    try:
        end = lines.index("```", start + 1)
        settings = json.loads("\n".join(lines[start + 1:end]), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise project_rules.RulesError(INVALID) from None
    if (settings not in (SETTINGS, dict(SETTINGS, reference_model=REFERENCE_MODEL, image_background="transparent"))
            or settings["texture"] is not True or settings["pbr"] is not True):
        raise project_rules.RulesError(INVALID)
    return settings


def reviewed_image(controller, library, identity):
    from . import studio_model_review
    asset = library.assets.get(identity)
    if (not asset or asset.get("kind") != "IMAGE" or asset.get("status") != "ready"
            or asset.get("mode") != "gemini_images_api" or asset.get("model_id") != REFERENCE_MODEL
            or not asset.get("files") or not asset.get("reference_sha256")):
        raise RefusalError(REFERENCE_REQUIRED, code="VALIDATION")
    studio_model_review.require_pass(controller, asset)
    return {"id": identity, "sha256": asset["reference_sha256"]}


def eligible_image(choice):
    return (choice and choice["mode"] == "gemini_images_api" and choice["id"] == REFERENCE_MODEL
            and choice["ready"] and choice["verified"] and not choice.get("team"))


def require_image(choice, options):
    if not eligible_image(choice) or options.get("background") != "transparent":
        raise RefusalError(REFERENCE_REQUIRED, code="VALIDATION")


def eligible(choice):
    return (choice and choice["mode"] == PROVIDER and choice["id"] == MODEL and choice["ready"]
            and choice["verified"])


def flow_options(rules):
    return DETAILED if rules and rules.state == "applied" and rules.policy else None


def required_options(choice, binding, supplied):
    if (not eligible(choice) or binding.service != PROVIDER or not binding.verified
            or binding.mcp != bool(choice.get("mcp")) or (binding.mcp and binding.mode != "tripo_mcp")
            or binding.connection_id != choice["connection"] or MODEL not in binding.model_ids
            or bool(choice.get("team")) != binding.team):
        raise RefusalError(REQUIRED, code="UNSUPPORTED")
    if set(supplied) - {"texture"} or supplied.get("texture", True) is not True:
        raise RefusalError("AGENTS.md requires detailed textures and adaptive geometry. Omit polycount and "
                           "leave texture on.", code="VALIDATION")
    return DETAILED.copy()


def start(jobs, controller, asset, binding, options, references):
    rules = folder_rules.snapshot(controller)
    if controller is not None and (asset["kind"] == "3D" or
            (asset["kind"] == "IMAGE" and rules and rules.policy and rules.policy.get("image_background"))):
        def check():
            folder_rules.check(controller, rules)
        return jobs.start(asset, binding, options, references, check=check)
    return jobs.start(asset, binding, options, references)


def receipt(binding, body, task, data):
    return {"connection": binding.connection_id, "provider": binding.service, "task_id": task,
            "settings": {k: v for k, v in body.items() if k not in {"input", "prompt"}},
            "sha256": hashlib.sha256(data).hexdigest()}


def verify(controller, asset, path):
    if asset["kind"] == "3D" and (settings := folder_rules.policy(controller)):
        verify_file(asset, path)
        verify_review(controller, asset, settings)


def verify_review(controller, asset, settings):
    if settings.get("reference_model"):
        from . import studio_model_review
        if not asset.get("reference_image"):
            raise RefusalError(REFERENCE_REQUIRED, code="VALIDATION")
        studio_model_review.require_pass(controller, asset)


def verify_output(library, identity, settings, connection=None, *, controller=None):
    asset = library.assets.get(identity)
    if not asset or (connection and (asset["connection"] != connection or asset["kind"] != "3D")):
        raise RefusalError(MISMATCH, code="VALIDATION")
    if asset["kind"] != "3D":
        return
    if settings:
        if not asset.get("files"):
            raise RefusalError(MISMATCH, code="VALIDATION")
        verify_file(asset, library.checked_file(asset, asset["files"][0]))
        verify_review(controller, asset, settings)
    elif asset.get("options") == DETAILED:
        raise RefusalError("This output used a different working folder's detailed 3D settings.", code="VALIDATION")


def choose(controller, library, identity):
    asset = library.assets.get(identity)
    if asset and asset["kind"] == "3D":
        verify_output(library, identity, folder_rules.policy(controller), controller=controller)


def verify_file(asset, path):
    from .studio_generation import MAX_MODEL
    expected = recorded_digest(asset)
    if not expected or path.stat().st_size > MAX_MODEL:
        raise RefusalError(MISMATCH, code="VALIDATION")
    digest = hashlib.sha256()
    remaining = MAX_MODEL
    with path.open("rb") as handle:
        while chunk := handle.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(chunk)
            if remaining < 0:
                raise RefusalError(MISMATCH, code="VALIDATION")
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise RefusalError(MISMATCH, code="VALIDATION")


def recorded_digest(asset):
    record = asset.get("generation_receipt")
    handle = asset.get("mcp_task")
    if handle is not None and (not isinstance(handle, dict) or handle.get("mode") != "tripo_mcp"
            or handle.get("task_id") != asset.get("task_id") or handle.get("settings") != MCP_SETTINGS
            or handle.get("connection") != asset.get("connection")):
        return None
    if (asset["kind"] == "3D" and asset["status"] == "ready" and asset.get("mode") == PROVIDER
            and asset.get("model_id") == MODEL and asset.get("connection") and asset.get("task_id")
            and asset.get("options") == DETAILED and isinstance(record, dict) and record.get("provider") == PROVIDER
            and record.get("connection") == asset["connection"] and record.get("task_id") == asset["task_id"]
            and record.get("settings") == (MCP_SETTINGS if handle else {"model": MODEL, **DETAILED})):
        return record.get("sha256")
    return None


def verify_attachment(controller, digest):
    settings = folder_rules.policy(controller)
    if not settings:
        return
    from . import studio
    library = studio.library()
    library.reload()
    for asset in library.assets.values():
        if recorded_digest(asset) == digest:
            verify_review(controller, asset, settings)
            return
    raise RefusalError(MISMATCH, code="VALIDATION")
