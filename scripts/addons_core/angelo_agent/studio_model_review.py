# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Show the chat agent the downloaded model from opposite sides without importing it into the open file."""

import hashlib
import subprocess
import sys
import threading
import time
from pathlib import Path

ANGLES = {"review-front.png": (0.45, -1, 0.4), "review-back.png": (-0.45, 1, -0.2)}
_renderer = threading.Lock()  # Several high-poly downloads may land together. Only one occupies the GPU.


def provider_thumbnail(directory, url, transport):
    from .studio_generation import GenerationError, MAX_IMAGE, validated_image, write_private
    try:
        data = transport(url, limit=MAX_IMAGE, timeout=15)
        name = "preview" + validated_image(data)
        write_private(directory / name, data)
        return name
    except (GenerationError, ValueError, OSError) as error:
        print("Angelo: provider thumbnail unavailable:", type(error).__name__)
        return ""


def render(source, destination):
    """Run only inside the background Angelo."""
    import bpy
    sys.path.insert(0, str(Path(__file__).parent))
    import studio_assets_convert
    import studio_assets_mesh

    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = studio_assets_mesh.import_glb(source).objects
    bpy.context.view_layer.update()
    for name, direction in ANGLES.items():
        if not studio_assets_convert.render_preview(objects, str(destination / name), direction=direction, size=512):
            raise RuntimeError("No mesh preview was rendered")


def source_stamp(path):
    from . import change_clock
    from .studio_generation import MAX_MODEL
    if path.is_symlink() or not path.is_file():
        raise ValueError("The local model is missing or invalid")
    stat = change_clock.settle(path.stat())
    if stat.st_size > MAX_MODEL:
        raise ValueError("The local model exceeds the size limit")
    return [stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def prepare(binary, directory, result, cancel):
    """In the generation worker. A failed preview never loses or resubmits a paid result."""
    from . import app_launch, owned_paths, private_roots
    from .studio_generation import validated_image, write_private

    deadline = time.monotonic() + 150
    while not _renderer.acquire(timeout=.25):
        if cancel.is_set() or time.monotonic() >= deadline:
            return
    try:
        with private_roots.TemporaryDirectory("angelo-assets-") as scratch:
            if cancel.is_set() or time.monotonic() >= deadline:
                return
            source = directory / "model.glb"
            stamp = source_stamp(source)
            with source.open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
            if result.get("generation_receipt", {}).get("sha256", digest) != digest:
                raise ValueError("The local model does not match its generation receipt")
            command = [owned_paths.require_runnable(binary), "-b", "--factory-startup", "--disable-autoexec",
                       "--python-exit-code", "1", "--python", __file__, "--", str(source), scratch]
            with subprocess.Popen(command, cwd=scratch, env=app_launch.child_environment(None, binary),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT) as child:
                while child.poll() is None:
                    if cancel.wait(.25) or time.monotonic() >= deadline:
                        child.kill()
                        child.wait()
                        return
                if child.returncode or cancel.is_set() or source_stamp(source) != stamp:
                    return
            pictures = {}
            for name in ANGLES:
                data = (Path(scratch) / name).read_bytes()
                pictures[name] = hashlib.sha256(data).hexdigest()
                validated_image(data)
                write_private(directory / name, data)
            result["review_views"] = list(ANGLES)
            result["review_source"] = {"stamp": stamp, "sha256": digest, "pictures": pictures}
            if not result.get("thumbnail"):
                result["thumbnail"] = next(iter(ANGLES))
    except (OSError, ValueError, RuntimeError) as error:
        print("Angelo: the model was saved without review views:", error)
    finally:
        _renderer.release()


def _results(controller, identity):
    for row in reversed(controller.state["messages"]):
        if (row.get("role") == "activity" and row.get("status") == "completed"
                and row.get("tool") in {"angelo_studio_generate", "angelo_studio_asset"}):
            result = row.get("result") or {}
            if result.get("id") == identity:
                if result.get("preview_note"):
                    return
                yield result


def _subject(asset):
    if asset["kind"] == "IMAGE":
        return {"sha256": asset["reference_sha256"], "prompt": asset["prompt"], "background": "transparent"}
    return {"sha256": asset["review_source"]["sha256"], "reference_image": asset["reference_image"],
            "background": "transparent"}


def verdict(controller, asset, review):
    from .chat_settings import selected_model
    from .refusal_codes import RefusalError
    result = next((item for item in _results(controller, asset["id"]) if item.get("preview_id")), None)
    if (not result or result["preview_id"] != review["preview_id"] or asset["status"] != "ready"
            or result["review_subject"] != _subject(asset)):
        raise RefusalError("Inspect the current asset with angelo_studio_asset before reviewing it.", code="VALIDATION")
    model = selected_model(controller, controller.turn_options)
    if (not model or not model["images"]) and review["verdict"] != "UNCHECKED":
        raise RefusalError("Select an image-capable model to review the pictures.", code="VALIDATION")
    return {"id": asset["id"], "kind": asset["kind"], "prompt": result["prompt"],
            "verdict": review["verdict"], "evidence": review["evidence"], "review_subject": result["review_subject"]}


def require_pass(controller, asset):
    from .refusal_codes import RefusalError
    latest = next((item for item in _results(controller, asset["id"]) if item.get("verdict")), None)
    if not latest or latest["verdict"] != "PASS" or latest["review_subject"] != _subject(asset):
        raise RefusalError("A visual pass is required. Inspect this asset with angelo_studio_asset and "
                           "report the verdict and visible evidence before use.", code="VALIDATION")


def check_transparency(path):
    from .studio_tile_previews import decode
    if path.suffix.lower() != ".png":
        raise ValueError("The image is not a PNG")
    pixels, _, _ = decode(path)
    alpha = pixels[3::4]
    if alpha.min() != 0 or alpha.max() <= 0:
        raise ValueError("The image needs a visible subject and a transparent background")


def _picture(agent, asset, name, digest):
    from .studio_generation import MAX_IMAGE
    path = agent.library.checked_file(asset, name)
    stamp = source_stamp(path)
    with path.open("rb") as handle:
        if stamp[1] > MAX_IMAGE or hashlib.file_digest(handle, "sha256").hexdigest() != digest:
            raise ValueError("The picture changed after generation")
    if asset["kind"] == "IMAGE":
        check_transparency(path)
    views = agent.preview(path)
    if source_stamp(path) != stamp:
        raise ValueError("The picture changed during preview")
    return views


def _comparison(agent, asset, result):
    reference = asset.get("reference_image")
    image = agent.library.assets.get(reference["id"]) if reference else asset
    if not image or not image.get("files") or (reference and reference["sha256"] != image.get("reference_sha256")):
        raise ValueError("The reference image is unavailable")
    views = _picture(agent, image, image["files"][0], image["reference_sha256"])
    if reference:
        source = asset["review_source"]
        for name in ANGLES:
            views.extend(_picture(agent, asset, name, source["pictures"][name]))
    result.update(prompt=image["prompt"], views=views, preview_id=views[0]["id"], review_subject=_subject(asset))
    target = "both rendered views against the first image and its prompt" if reference else "the image against its prompt"
    result["visual_check"] = (
        f"Inspect {target}. Check shape, parts, proportions, colors and materials. "
        "Reject a painted backdrop, fake checkerboard or cropped subject in the reference. "
        "Call angelo_studio_asset with asset_id and review {preview_id, verdict, evidence}. "
        "Use PASS for a match, ISSUE for visible defects, UNCHECKED if the pictures are missing or unclear. "
        "Report visible evidence per asset in chat. Only use passes. Never retry a paid job automatically.")


def preview(agent, asset, result):
    """Attach checked pictures to the existing Studio tool result. Only the agent can judge the pictures."""
    model = asset["kind"] == "3D"
    filename = (asset.get("files") or [""])[0] if asset["kind"] == "IMAGE" else asset.get("thumbnail")
    names = None
    try:
        if model and asset.get("review_views") == list(ANGLES):
            source = asset.get("review_source") or {}
            if source.get("stamp") != source_stamp(agent.library.checked_file(asset, "model.glb")):
                raise ValueError("The model changed after rendering")
            names = list(ANGLES)
        if asset.get("reference_sha256") or asset.get("reference_image"):
            if model and (not names or not source.get("pictures")):
                raise ValueError("The rendered views are incomplete")
            _comparison(agent, asset, result)
            return
        if names or filename:
            result["views"] = [view for name in names or [filename]
                               for view in agent.preview(agent.library.checked_file(asset, name))]
    except (ValueError, OSError, RuntimeError):
        result["preview_note"] = "Preview unavailable or exceeds chat image bounds; saved output is retained"
        if asset.get("reference_sha256"):
            result["visual_check"] = ("Transparent PNG with a visible subject could not be verified. "
                                      "Report the image as visually unchecked. Do not upload or regenerate it.")
    if model:
        result["visual_check"] = (
            "Inspect every picture against the prompt and references before use. Report visible defects or mismatches "
            "in shape, parts, proportions and materials per model in chat. Give each model a pass, issue or unchecked "
            "verdict with visible evidence. Say what you cannot verify. If the pictures are "
            "not visible, report unchecked. Never retry a paid generation automatically."
            if names and len(result.get("views", ())) == len(ANGLES)
            else "The local views are incomplete. A thumbnail alone cannot verify the model. "
                 "Report it as visually unchecked. Do not regenerate.")


if __name__ == "__main__":
    render(*map(Path, sys.argv[sys.argv.index("--") + 1:]))
