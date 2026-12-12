# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tripo H3.5 from the agent's Studio catalog to the v3 request, with no provider access."""

import suite_isolation  # noqa: F401

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from test_native_studio import GLB, KEY, PNG, binding
from angelo_agent import api_connections, model_catalog_feed, studio_generation, studio_state
from angelo_agent.studio_agent import StudioAgent

MODEL = "v3.5-20261108"


class TripoTests(unittest.TestCase):
    def test_catalog_and_exact_account_with_unknown_feed_images(self):
        images = tuple(model_catalog_feed.CatalogModel("new-image", "Image", mode, "IMAGE")
                       for mode in ("higgsfield_api", "magnific_api", "fal_api", "model_studio_api"))
        model_catalog_feed.set_active_catalog(model_catalog_feed.Catalog(1, "", "", images))
        self.addCleanup(model_catalog_feed.reset_active_catalog)
        records = [{"id": "fixture", "mode": "tripo_api", "name": "Tripo"}]
        check = api_connections.check_connection("tripo_api", KEY, lambda request: {"data": {"balance_amount": 2}})

        def catalog():
            return [row for kind in studio_state.MEDIA_KINDS
                    for row in studio_state.model_options(kind, records, {"fixture": check})]

        agent = StudioAgent(SimpleNamespace(reload=lambda: None), SimpleNamespace(pump=lambda: None),
                            catalog, lambda identity: binding("tripo_api"), None, None, lambda args: {"label": "Test"})
        models = agent.execute("angelo_studio_catalog", {})["models"]
        self.assertNotIn("new-image", {m["id"] for m in models})
        tripo = {m["id"]: m for m in models if m["connection"] == "fixture"}
        self.assertTrue(tripo["P2-20260801"]["default"])
        self.assertTrue(tripo[MODEL]["ready"])
        self.assertEqual(tripo[MODEL]["controls"]["polycount"]["maximum"], 2000000)
        self.assertEqual(tripo[MODEL]["usd_estimates"], {
            "text_textured": 0.40, "text_untextured": 0.30, "one_image_textured": 0.40, "one_image_untextured": 0.30})
        args = {"connection_id": "fixture", "model": MODEL, "prompt": "An iron lantern"}
        self.assertEqual(agent.generation(args)[0]["id"], MODEL)
        check.models = [m for m in check.models if m["id"] != MODEL]
        with self.assertRaisesRegex(ValueError, "no billing fallback"):
            agent.generation(args)

    def test_exact_version_for_text_and_image(self):
        posts = []

        def transport(url, **kwargs):
            if url.endswith("/files"):
                return b'{"code":0,"data":{"file_token":"file_fixture"}}'
            if kwargs.get("body"):
                posts.append((url, json.loads(kwargs["body"])))
                return b'{"code":0,"data":{"task_id":"task_fixture"}}'
            if url.endswith("/tasks/task_fixture"):
                return b'{"code":0,"data":{"status":"success","output":{"model_url":"https://cdn.example/model.glb"}}}'
            return GLB

        for source in ("text", "image"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as root:
                posts.clear()
                refs = []
                if source == "image":
                    path = Path(root, "ref.png")
                    path.write_bytes(PNG)
                    refs.append({"path": str(path)})
                result = studio_generation.generate(
                    binding("tripo_api"), MODEL, "A vase", {"polycount": 2000000}, refs, Path(root),
                    lambda event: None, threading.Event(), transport, poll_interval=0)
                self.assertEqual(result["status"], "ready")
                self.assertEqual(len(posts), 1)
                url, body = posts[0]
                self.assertTrue(url.endswith("/v3/generation/" + source + "-to-model"))
                self.assertEqual(body["model"], MODEL)
                self.assertEqual(body["face_limit"], 2000000)
                self.assertEqual(body["input"] if refs else body["prompt"], "file_fixture" if refs else "A vase")
        with self.assertRaises(studio_generation.GenerationError):
            studio_generation.validate_generation("tripo_api", MODEL, "A vase", {"polycount": 2000001}, [])
