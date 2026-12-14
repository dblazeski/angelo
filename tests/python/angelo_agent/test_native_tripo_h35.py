# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tripo H3.5 from the agent's Studio catalog to the v3 request, with no provider access."""

import suite_isolation  # noqa: F401
import angelo_guard_twin
from host_waits import CAP_S

import base64
import hashlib
import json
import sys
import tempfile
import threading
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_native_studio import GLB, KEY, PNG, binding
from angelo_agent import api_connections, model_catalog_feed, studio_generation, studio_state
from angelo_agent.studio_agent import StudioAgent
from angelo_agent import approval_modes, context_folder_host, folder_rules, project_media, project_rules_host
from angelo_agent import studio_approvals
from angelo_agent.controller import Controller

MODEL = "v3.5-20261108"
DETAIL = {"geometry_quality": "detailed", "texture": True, "texture_quality": "detailed", "pbr": True}
BLOCK = "```angelo-3d\n" + json.dumps(dict(DETAIL, provider="tripo_api", model=MODEL, face_limit=None)) + "\n```"

IMAGE_BLOCK = BLOCK.replace("{", '{"reference_model":"gemini-nano-banana-3","image_background":"transparent",')


class ProjectTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.work = self.root / "project"
        self.work.mkdir()
        self.path = self.work / "AGENTS.md"
        self.path.write_text(BLOCK)
        self.chat = Controller(str(self.root / "state"))
        self.addCleanup(self.chat.close)
        self.chat.set_document(("fixture", 1))
        angelo_guard_twin.harness(context_folder_host.attach, self.chat, self.work)
        angelo_guard_twin.harness(approval_modes.choose, self.chat, approval_modes.ALL)
        self.ui = SimpleNamespace(bpy=SimpleNamespace(data=SimpleNamespace(texts=[])),
                                  state_directory=lambda: self.chat.store.directory)
        project_rules_host.apply(self.ui, self.chat)
        self.account = str(uuid.uuid4())
        self.binding = replace(binding("tripo_api"), connection_id=self.account)
        self.choice = dict(mode="tripo_api", id=MODEL, name="H3.5", ready=True, verified=True,
                           connection=self.account, account="Exact test account")
        self.library = studio_state.StudioLibrary(self.root / "library")
        self.calls = []
        self.jobs = studio_generation.StudioJobs(self.library, self.transport)
        self.addCleanup(self.jobs.close)
        self.agent = StudioAgent(self.library, self.jobs, lambda: [self.choice, dict(self.choice, id="P2-20260801")],
                                 lambda identity: self.binding, self.chat, mock.Mock(), lambda args: {"label": "Test"})
        self.args = dict(connection_id=self.account, model=MODEL, prompt="A painted ceramic teapot")

    def approve(self):
        store = project_rules_host.store(self.chat.store.directory)
        angelo_guard_twin.harness(store.decide, self.path.read_text(), True, folder=self.chat.folder_rules.folder)
        project_rules_host.apply(self.ui, self.chat)
        self.chat._turn_folder_rules = self.chat.folder_rules

    def transport(self, url, **kwargs):
        self.calls.append((url, kwargs.get("body")))
        if url.endswith("/files"):
            return b'{"code":0,"data":{"file_token":"image_fixture"}}'
        if kwargs.get("body"):
            return b'{"code":0,"data":{"task_id":"task_fixture"}}'
        if url.endswith("/tasks/task_fixture"):
            return b'{"code":0,"data":{"task_id":"task_fixture","status":"success","output":{"model_url":"https://cdn.example/model.glb"}}}'
        return GLB

    def test_approve_all_cannot_override_review_conflict_stale_rules_or_account(self):
        self.assertTrue(approval_modes.active(self.chat))
        with self.assertRaisesRegex(ValueError, "Review AGENTS.md"):
            self.agent.execute("angelo_studio_generate", self.args)
        self.approve()
        for fields in ({"model": "P2-20260801"}, {"options": {"polycount": 10000}},
                       {"options": {"polycount": 2000000}}, {"options": {"texture": False}}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.agent.execute("angelo_studio_generate", dict(self.args, **fields))
        original = self.binding
        for changes in (dict(mode="meshy_api"), dict(connection_id=str(uuid.uuid4())), dict(model_ids=()),
                        dict(verified=False), dict(mcp=True)):
            self.binding = replace(original, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.agent.execute("angelo_studio_generate", self.args)
        self.binding = original
        self.agent.precondition("angelo_studio_generate", self.args)
        self.path.write_text(BLOCK + "\nChanged.")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.agent.execute("angelo_studio_generate", self.args)
        self.assertEqual((self.calls, self.library.assets), ([], {}))

    def test_catalog_approval_wire_and_saved_evidence(self):
        self.approve()
        rows = self.agent.execute("angelo_studio_catalog", {})["models"]
        self.assertEqual([m["id"] for m in rows], [MODEL])
        self.assertNotIn("polycount", rows[0]["controls"])
        self.assertEqual(rows[0]["usd_estimates"], {"text_textured": 0.65, "one_image_textured": 0.65})
        label, route = self.agent.usage_details("angelo_studio_generate", self.args)
        body = studio_approvals.message("angelo_studio_generate", self.args, label, route)["body"]
        for value in ("Exact test account", "$0.65", "PBR", "adaptive"):
            self.assertIn(value, body)
        self.assertEqual(self.calls, [])
        job = self.agent.execute("angelo_studio_generate", self.args)
        deadline = time.monotonic() + CAP_S
        while time.monotonic() < deadline:
            result = job.poll()
            if result is not None:
                break
            time.sleep(0.01)
        self.assertIsNotNone(result)
        self.assertEqual(result["status"], "ready", result.get("error"))
        self.assertIn("unchecked", result["visual_check"])
        self.assertNotIn("views", result)
        self.assertEqual(json.loads(self.calls[0][1]), dict(DETAIL, model=MODEL, prompt=self.args["prompt"]))
        self.library.reload()
        asset = self.library.assets[job.asset_id]
        self.assertEqual(asset["price"], 0.65)
        self.assertEqual(asset["generation_receipt"], dict(settings=dict(DETAIL, model=MODEL), provider="tripo_api",
                         connection=self.account, task_id="task_fixture", sha256=hashlib.sha256(GLB).hexdigest()))
        args = {"asset_id": asset["id"]}
        self.agent.precondition("angelo_studio_import_3d", args)
        path = self.library.checked_file(asset, "model.glb")
        with self.assertRaisesRegex(ValueError, "different working folder"):
            project_media.verify_output(self.library, asset["id"], None)
        with mock.patch.object(studio_generation, "MAX_MODEL", len(GLB) - 1), self.assertRaises(ValueError):
            project_media.verify(self.chat, asset, path)
        import angelo_agent
        with mock.patch.object(angelo_agent, "studio", SimpleNamespace(library=lambda: self.library), create=True):
            project_media.verify_attachment(self.chat, hashlib.sha256(GLB).hexdigest())
            with self.assertRaisesRegex(ValueError, "generation record"):
                project_media.verify_attachment(self.chat, hashlib.sha256(b"another model").hexdigest())
        for fields in ({"options": {"polycount": 10000}}, {"generation_receipt": None}, {"task_id": "wrong"}):
            with self.assertRaises(ValueError):
                project_media.verify(self.chat, dict(asset, **fields), path)
        path.write_bytes(GLB + b"changed")
        with self.assertRaises(ValueError):
            self.agent.execute("angelo_studio_import_3d", args)
        self.agent.import_model.assert_not_called()

    def test_gemini_reference_and_model_each_need_a_visual_pass(self):
        image_model = "gemini-nano-banana-3"
        self.path.write_text(IMAGE_BLOCK)
        self.approve()
        row, = self.agent.execute("angelo_studio_catalog", {})["models"]
        self.assertEqual(row["controls"]["references_min"], 1)
        self.assertEqual(row["usd_estimates"], {"one_image_textured": 0.65})
        with self.assertRaisesRegex(ValueError, "Gemini"):
            self.agent.execute("angelo_studio_generate", self.args)
        self.assertEqual(self.calls, [])

        prompt = "A brass telescope with a red tripod"
        transparent = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAYAAAD0In+KAAAAD0lEQVR4AWNgAIJpKUb/AQTwAizBYacKAAAAAElFTkSuQmCC")
        check = mock.patch.object(studio_generation.studio_model_review, "check_transparency")
        transparency = check.start()
        self.addCleanup(check.stop)
        account = str(uuid.uuid4())
        gemini_binding = replace(binding("gemini_images_api"), connection_id=account)
        choice = dict(self.choice, kind="IMAGE", mode="gemini_images_api", id=image_model, connection=account)
        self.agent.catalog = lambda: [choice, self.choice]
        self.agent.binding = lambda identity: gemini_binding if identity == account else self.binding
        request = dict(connection_id=account, model=image_model, prompt=prompt)
        _, _, options, _ = self.agent.generation(request)
        self.assertEqual(options["background"], "transparent")
        with self.assertRaisesRegex(ValueError, "transparent"):
            self.agent.generation(dict(request, options={"background": "opaque"}))
        image = self.library.add("IMAGE", prompt, "Nano Banana 3", account, mode="gemini_images_api",
                                 model_id=image_model, options=options)
        directory = self.library.result_directory(image["id"])
        def gemini(url, **kwargs):
            self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/interactions")
            self.assertEqual(json.loads(kwargs["body"]), {"model": image_model, "store": False,
                "input": [{"type": "text", "text": prompt}],
                "response_format": {"type": "image", "mime_type": "image/png", "background": "transparent",
                                    "aspect_ratio": "1:1", "image_size": "2K"}})
            block = {"type": "image", "data": base64.b64encode(transparent).decode()}
            return json.dumps({"steps": [{"type": "model_output", "content": [block]}]}).encode()

        output = studio_generation.generate(gemini_binding, image_model, prompt, options, [], directory,
                                            lambda event: None, threading.Event(), transport=gemini)
        self.library.update(dict(image, **output))
        from angelo_agent import flow_prices
        self.assertEqual(flow_prices.estimate("gemini_images_api", image_model, {}, 0), 0.0504)
        args = dict(self.args, prompt="", references=[{"source": "ASSET", "id": image["id"]}])

        def inspect(identity, **fields):
            result = self.agent.execute("angelo_studio_asset", dict(asset_id=identity, **fields))
            self.chat.state["messages"].append(dict(role="activity", tool="angelo_studio_asset", status="completed", result=result))
            return result

        def review(result, verdict, evidence):
            return inspect(result["id"], review=dict(preview_id=result["preview_id"], verdict=verdict, evidence=evidence))

        first = inspect(image["id"])
        transparency.assert_called_once_with(directory / output["files"][0])
        self.assertEqual(first["prompt"], prompt)
        with self.assertRaisesRegex(ValueError, "visual pass"):
            self.agent.execute("angelo_studio_generate", args)
        latest = inspect(image["id"])
        with self.assertRaisesRegex(ValueError, "current asset"):
            review(first, "PASS", "Three red legs")
        self.chat.turn_options = {"model": "fixture"}
        with self.assertRaisesRegex(ValueError, "image-capable"):
            review(latest, "PASS", "Three legs")
        self.chat.models = [{"id": "fixture", "images": True}]
        review(latest, "ISSUE", "Missing leg")
        with self.assertRaisesRegex(ValueError, "visual pass"):
            self.agent.execute("angelo_studio_generate", args)
        self.assertEqual(self.calls, [])
        previous = review(latest, "PASS", "Three red legs and brass tube")
        previous["review_subject"] = {k: v for k, v in previous["review_subject"].items() if k != "background"}
        with self.assertRaisesRegex(ValueError, "visual pass"):
            self.agent.generation(args)
        review(latest, "PASS", "Three red legs and brass tube")
        _, _, options, refs = self.agent.generation(args)
        path = directory / output["files"][0]
        path.write_bytes(transparent + b"changed")
        with self.assertRaisesRegex(studio_generation.GenerationError, "Gemini"):
            studio_generation.generate(self.binding, MODEL, "", options, refs, self.root, lambda event: None,
                                       threading.Event(), transport=self.transport)
        self.assertEqual(self.calls, [])
        path.write_bytes(transparent)
        job = self.agent.execute("angelo_studio_generate", args)
        deadline = time.monotonic() + CAP_S
        while (result := job.poll()) is None and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(result["status"], "ready", result.get("error"))
        self.assertEqual(json.loads(self.calls[1][1]), dict(DETAIL, model=MODEL, input="image_fixture"))
        self.assertIn("unchecked", result["visual_check"])
        asset = self.library.assets[job.asset_id]
        self.assertEqual(asset["reference_image"], {"id": image["id"], "sha256": hashlib.sha256(transparent).hexdigest()})
        target = {"asset_id": job.asset_id}
        with self.assertRaisesRegex(ValueError, "visual pass"):
            self.agent.precondition("angelo_studio_import_3d", target)
        review_module = studio_generation.studio_model_review
        pictures = self.library.result_directory(job.asset_id)
        for name in review_module.ANGLES:
            (pictures / name).write_bytes(PNG)
        source = dict(stamp=review_module.source_stamp(pictures / "model.glb"), sha256=hashlib.sha256(GLB).hexdigest(),
                      pictures={name: hashlib.sha256(PNG).hexdigest() for name in review_module.ANGLES})
        self.library.update(dict(asset, review_source=source, review_views=list(review_module.ANGLES)))
        model = inspect(job.asset_id)
        self.assertEqual(model["prompt"], prompt)
        self.assertEqual(len(model["views"]), 3)
        review(model, "ISSUE", "One leg missing in rear view")
        with self.assertRaisesRegex(ValueError, "visual pass"):
            self.agent.precondition("angelo_studio_import_3d", target)
        review(model, "PASS", "All three legs match in both views")
        self.agent.precondition("angelo_studio_import_3d", target)
        self.agent.import_model.assert_not_called()
        (pictures / "review-back.png").write_bytes(PNG + b"changed")
        self.assertNotIn("preview_id", inspect(job.asset_id))
        with self.assertRaisesRegex(ValueError, "current asset"):
            review(model, "PASS", "Old pictures")
        with self.assertRaisesRegex(ValueError, "visual pass"):
            self.agent.precondition("angelo_studio_import_3d", target)

    def test_mismatched_task_stops_before_download(self):
        def transport(url, **kwargs):
            if url.endswith("/tasks/task_fixture"):
                return b'{"code":0,"data":{"task_id":"other","status":"success","output":{"model_url":"https://cdn.example/model.glb"}}}'
            return self.transport(url, **kwargs)

        with self.assertRaisesRegex(studio_generation.GenerationError, "task ID"):
            studio_generation.generate(self.binding, MODEL, "A wooden arch", DETAIL, [], self.root,
                                       lambda event: None, threading.Event(), transport, poll_interval=0)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse((self.root / "model.glb").exists())

    def test_independent_models_fill_slots_and_each_returns_review_pictures(self):
        self.approve()
        self.jobs.binary = "fixture"
        arrived = threading.Barrier(5, timeout=CAP_S)

        def transport(url, **kwargs):
            if kwargs.get("body"):
                arrived.wait()
            return self.transport(url, **kwargs)

        def render(binary, directory, result, cancel):
            for name in ("review-front.png", "review-back.png"):
                (directory / name).write_bytes(PNG)
            result["review_views"] = ["review-front.png", "review-back.png"]
            result["review_source"] = {"stamp": studio_generation.studio_model_review.source_stamp(directory / "model.glb"),
                                       "sha256": hashlib.sha256(GLB).hexdigest()}

        self.jobs.transport = transport
        with mock.patch.object(studio_generation.studio_model_review, "prepare", render):
            pending = [self.agent.execute("angelo_studio_generate", dict(self.args, prompt=prompt))
                       for prompt in ("Teapot", "Spoon", "Saucer", "Tray")]
            arrived.wait()
            self.assertEqual(self.agent.execute("angelo_studio_catalog", {})["available_jobs"], 0)
            with self.assertRaisesRegex(studio_generation.GenerationError, "four jobs"):
                self.agent.execute("angelo_studio_generate", self.args)
            deadline = time.monotonic() + CAP_S
            for job in pending:
                while (result := job.poll()) is None and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIsNotNone(result)
                self.assertEqual(result["id"], job.asset_id)
                self.assertEqual(len(result["views"]), 2)
                self.assertIn("Inspect", result["visual_check"])
            self.library.checked_file(result, "model.glb").write_bytes(GLB + b"changed")
            changed = self.agent.execute("angelo_studio_asset", {"asset_id": result["id"]})
            self.assertNotIn("views", changed)
            self.assertIn("unchecked", changed["visual_check"])
        self.assertEqual(self.agent.execute("angelo_studio_catalog", {})["available_jobs"], 4)
        self.assertEqual(len([body for _, body in self.calls if body]), 4)
        self.agent.import_model.assert_not_called()

    def test_paid_result_survives_stop_while_waiting_for_model_preview(self):
        self.approve()
        self.jobs.binary = "fixture"
        review = studio_generation.studio_model_review
        with review._renderer, mock.patch.object(review.subprocess, "Popen") as launch:
            job = self.agent.execute("angelo_studio_generate", self.args)
            deadline = time.monotonic() + CAP_S
            while time.monotonic() < deadline:
                self.agent.refresh()
                if self.library.assets[job.asset_id]["status"] == "finishing":
                    break
                time.sleep(.01)
            asset = self.library.assets[job.asset_id]
            self.assertEqual(asset["generation_receipt"]["sha256"], hashlib.sha256(GLB).hexdigest())
            self.assertIsNone(job.poll())
            self.assertEqual(job.stopped_result["status"], "ready")
            self.assertIn("unchecked", job.stopped_result["visual_check"])
            self.jobs.stop(job.asset_id)
            while (result := job.poll()) is None and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertIsNotNone(result)
            self.assertEqual(result["status"], "ready")
            self.assertIn("unchecked", result["visual_check"])
            launch.assert_not_called()
        self.assertEqual(len([body for _, body in self.calls if body]), 1)

    def test_provider_picture_alone_does_not_verify_a_model(self):
        asset = self.library.add("3D", "A blue clock", MODEL, status="ready")
        (self.library.result_directory(asset["id"]) / "preview.png").write_bytes(PNG)
        result = self.agent.describe_asset(dict(asset, thumbnail="preview.png"), preview=True)
        self.assertEqual(len(result["views"]), 1)
        self.assertIn("unchecked", result["visual_check"])

    def test_stop_during_upload_never_submits_the_paid_task(self):
        path = self.root / "input.png"
        path.write_bytes(PNG)
        stop = threading.Event()

        def transport(url, **kwargs):
            stop.set()
            return self.transport(url, **kwargs)

        with self.assertRaises(studio_generation.GenerationCancelled):
            studio_generation.generate(self.binding, MODEL, "", DETAIL, [{"path": str(path)}], self.root,
                                       lambda event: None, stop, transport, poll_interval=0)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0][0].endswith("/files"))

    def test_gemini_rechecks_rules_after_loading_references(self):
        self.path.write_text(IMAGE_BLOCK)
        self.approve()

        def download(url, **kwargs):
            self.calls.append(url)
            context_folder_host.detach(self.chat)
            return PNG

        source = "https://example.com/reference.png"
        with self.assertRaisesRegex(ValueError, "changed"):
            studio_generation.generate(binding("gemini_images_api"), "gemini-nano-banana-3", "A blue bowl",
                                       {"background": "transparent"}, [{"url": source}], self.root,
                                       lambda event: None, threading.Event(), transport=download,
                                       check=lambda: folder_rules.policy(self.chat))
        self.assertEqual(self.calls, [source])

    def test_image_wire_and_recheck_between_upload_and_charge(self):
        self.approve()
        path = self.root / "ref.png"
        path.write_bytes(PNG)
        options = self.agent.generation(self.args)[2]

        def generate(transport):
            return studio_generation.generate(self.binding, MODEL, "", options, [{"path": str(path)}], self.root,
                lambda event: None, threading.Event(), transport, poll_interval=0,
                check=lambda: folder_rules.policy(self.chat))

        generate(self.transport)
        self.assertTrue(self.calls[1][0].endswith("/image-to-model"))
        self.assertEqual(json.loads(self.calls[1][1]), dict(DETAIL, model=MODEL, input="image_fixture"))
        self.calls.clear()

        def revoke(url, **kwargs):
            context_folder_host.detach(self.chat)
            return self.transport(url, **kwargs)

        with self.assertRaisesRegex(ValueError, "changed"):
            generate(revoke)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0][0].endswith("/files"))

    def test_invalid_duplicate_or_partial_settings_never_become_defaults(self):
        for block in (BLOCK + "\n" + BLOCK, BLOCK.replace("null", "10000"), BLOCK.replace("true", "1"),
                      BLOCK.replace("{", '{"texture":true,'), BLOCK[:-4], BLOCK.replace(MODEL, "P2-20260801")):
            self.path.write_text(block)
            project_rules_host.apply(self.ui, self.chat)
            with self.assertRaises(ValueError):
                self.agent.execute("angelo_studio_generate", self.args)
        self.assertEqual(self.calls, [])

    def test_flow_price_and_settings_keep_the_nodes_approved_input(self):
        self.approve()
        from test_native_flow_run_approval import _bpy_modules
        import angelo_agent
        with mock.patch.dict(sys.modules, _bpy_modules()), mock.patch.object(
                angelo_agent, "ui", SimpleNamespace(generation_binding=lambda connection: self.binding), create=True):
            from angelo_agent import flow_tools
            line = dict(type="GENERATE_3D", connection_id=self.account, model=MODEL, mode="tripo_api",
                        account="Test", node="Vase", options={}, action="GENERATE", variants=1, count=1)
            with (mock.patch.object(flow_tools.flow_host, "catalog", return_value=self.choice),
                  mock.patch.object(flow_tools.flow_host, "library", return_value=self.library)):
                with self.assertRaisesRegex(ValueError, "Omit polycount"):
                    flow_tools._project_plan(self.chat, {"lines": [dict(line, options={"polycount": 10000})]}, {})
                from angelo_agent import flow_chat
                line["approval"] = dict(model=MODEL, options=line["options"], prompt="Vase", references=[])
                plan = {"digest": "original", "lines": [line]}
                flow_tools._project_plan(self.chat, plan, {})
                self.assertNotEqual(plan["digest"], "original")
                self.assertIn("geometry_quality", flow_chat.detail_text(line))
                self.assertEqual(line["approval"]["options"], {})
                self.assertEqual((line["price_each"], line["options"]), (0.65, DETAIL))
                with self.assertRaisesRegex(ValueError, "generation record"):
                    flow_tools._project_plan(self.chat, {"lines": [dict(line, options={}, action="REUSE", count=0)]},
                                             {"Vase": {"outputs": ["missing"]}})
        self.assertEqual(self.calls, [])


    def test_gemini_flow_prices_both_steps_and_keeps_the_image_review(self):
        import angelo_agent
        from angelo_agent import flow_graph, flow_templates, flow_prices
        from test_native_flow_run_approval import _bpy_modules
        self.path.write_text(IMAGE_BLOCK)
        self.approve()
        image = dict(self.choice, kind="IMAGE", mode="gemini_images_api", id="gemini-nano-banana-3",
                     connection=str(uuid.uuid4()))
        model = dict(self.choice, kind="3D")
        flow, missing = flow_templates.instantiate("gemini_to_tripo", [image, model])
        self.assertFalse(missing)
        flow["nodes"][0]["text"] = "A glazed bowl with a blue rim"
        def catalog(connection, name):
            return image if connection == image["connection"] else model
        states = flow_graph.evaluate(flow, flow_graph.LibraryIndex({}), catalog=catalog, model_options=DETAIL)
        with mock.patch.dict(sys.modules, _bpy_modules()), mock.patch.object(
                angelo_agent, "ui", SimpleNamespace(generation_binding=lambda connection: self.binding), create=True):
            from angelo_agent import flow_tools
            with mock.patch.object(flow_tools.flow_host, "catalog", catalog):
                plan = flow_graph.plan(flow, states, price=flow_prices.price)
                flow_tools._project_plan(self.chat, plan, states)
                chosen = flow_graph.select(plan, flow, stops={"Reference": False})
                self.assertEqual([line["node"] for line in chosen["now"]], ["Reference"])
                self.assertEqual([line["node"] for line in chosen["later"]], ["3D model"])
                self.assertEqual((chosen["total"], chosen["later_total"]), (0.0504, 0.65))
                estimate = flow_tools._estimate(flow, states, self.chat)
                self.assertEqual((estimate["first_card"], estimate["paid_generations"]), (1, 2))
                unspecified = flow_graph.plan(flow, states)
                unspecified["lines"][0]["options"] = {}
                with self.assertRaisesRegex(ValueError, "transparent"):
                    flow_tools._project_plan(self.chat, unspecified, states)
                image["verified"] = False
                with self.assertRaisesRegex(ValueError, "Gemini"):
                    flow_tools._project_plan(self.chat, flow_graph.plan(flow, states), states)
        self.assertEqual(self.calls, [])

    def test_flow_detailed_and_standard_outputs_do_not_share_a_key(self):
        from angelo_agent.flow_graph import LibraryIndex, evaluate
        from angelo_agent.flow_spec import normalize
        from test_native_flows import generated
        flow = normalize({"nodes": [{"id": "Mesh", "type": "GENERATE_3D", "fields": {
            "model": MODEL, "connection_id": self.account, "prompt": "Clay mug"}}], "links": []})
        assets = {}

        def state(options):
            return evaluate(flow, LibraryIndex(assets), catalog=lambda *args: dict(self.choice, kind="3D"),
                            model_options=options)["Mesh"]

        standard = state(None)["key"]
        detailed = state(DETAIL)["key"]
        self.assertNotEqual(standard, detailed)
        identity = generated(assets, detailed, 0, node="Mesh")
        assets[identity]["kind"] = "3D"
        self.assertEqual(state(None)["outputs"], [])
        self.assertEqual(state(DETAIL)["outputs"], [identity])

    def test_detailed_price_date_and_mixed_flow_credit_totals(self):
        from angelo_agent import flow_approvals, flow_prices
        entry = model_catalog_feed.CatalogModel(MODEL, "Tripo H3.5", "tripo_api", "3D", price_per_output=0.41)
        model_catalog_feed.set_active_catalog(model_catalog_feed.Catalog(1, "", "", (entry,), as_of="2026-12-01"))
        self.addCleanup(model_catalog_feed.reset_active_catalog)
        self.assertEqual(flow_prices.estimate("tripo_api", MODEL, {}), 0.41)
        self.assertEqual(flow_prices.as_of("tripo_api", MODEL), "2026-12-01")
        self.assertEqual(flow_prices.estimate("tripo_api", MODEL, DETAIL), 0.65)
        self.assertEqual(flow_prices.as_of("tripo_api", MODEL, DETAIL), "2026-12-12")
        line = dict(price_each=None, count=2, credit_each=70)
        self.assertEqual(flow_approvals.step_cost(line), "≈ 140 Tripo credits")
        self.assertEqual(flow_approvals.price_text(0, 1, [line]), "≈ 140 Tripo credits")
        lines = [line, dict(price_each=0.65, count=1, model=MODEL, mode="tripo_api")]
        for label in (flow_approvals.price_text(0.65, 1, lines), flow_prices.describe(0.65, 1, lines=lines)):
            self.assertIn("140 Tripo credits", label)
            self.assertIn("$0.65", label)

    def test_subscription_approval_generation_and_export_evidence(self):
        from angelo_agent import mcp_media, mcp_sessions
        from test_native_mcp_providers import FakeTokens
        self.approve()
        self.choice["mcp"] = True
        self.binding = replace(self.binding, mode="tripo_mcp", mcp=True, _tokens=FakeTokens())
        settings = dict(DETAIL, family="hd", model_version=MODEL)
        fields = {
            "tripo_text_to_model": [*settings, "prompt_text", "idempotency_key", "face_limit"],
            "tripo_image_to_model": [*settings, "image_key", "idempotency_key", "face_limit"],
            "tripo_create_image_upload_grant": ["size_bytes", "content_type"],
            "tripo_get_model_task": ["task_id"],
            "tripo_export_model": ["source_model_id", "format", "idempotency_key"],
            "tripo_get_model_export": ["export_id"]}
        tools = [{"name": name, "inputSchema": {"properties": {k: {} for k in keys}}} for name, keys in fields.items()]
        calls, events = [], []
        export = dict(export_id="export", task_id="conversion", source_model_id="source", format="glb",
                      download_url="https://cdn.example/model.glb")

        def rpc(url, body, headers, **kwargs):
            request = json.loads(body)
            method = request["method"]
            if method == "notifications/initialized":
                return 202, {}, b""
            if method == "initialize":
                result = {"protocolVersion": "2025-03-26"}
            elif method == "tools/list":
                result = {"tools": tools}
            else:
                name, args = request["params"]["name"], request["params"]["arguments"]
                calls.append((name, args))
                if name == "tripo_create_image_upload_grant":
                    payload = {"upload_grant": {"object_key": "upload", "upload_url": "https://cdn.example/ref",
                                                "required_headers": {"Content-Type": "image/png"}}}
                elif name == "tripo_get_model_task":
                    task = dict(task_id=args["task_id"], status="success")
                    if args["task_id"] == "creation":
                        task.update(model_family="hd", model_version=MODEL, model_ids=["source"])
                    else:
                        task.update(export_id="export")
                    payload = {"task": task}
                elif name == "tripo_get_model_export":
                    payload = {"export": export}
                else:
                    payload = {"task": {"task_id": "conversion" if name == "tripo_export_model" else "creation"}}
                result = {"structuredContent": payload}
            return 200, {"content-type": "application/json"}, json.dumps(
                {"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()

        def generate(refs):
            return mcp_media.generate(self.binding, "3D", MODEL, self.args["prompt"], DETAIL, refs, self.root,
                                      events.append, threading.Event(), transport=self.transport, mcp_transport=rpc,
                                      poll_interval=0, check=lambda: folder_rules.policy(self.chat))

        with mock.patch.object(mcp_sessions, "cached_tools", return_value=tools):
            row, = self.agent.execute("angelo_studio_catalog", {})["models"]
            self.assertEqual(row["credit_estimates"]["one_image_textured"], 70)
            self.assertNotIn("usd_estimates", row)
            label, route = self.agent.usage_details("angelo_studio_generate", self.args)
            message = studio_approvals.message("angelo_studio_generate", self.args, label, route)
            self.assertIn("70 credits", message["body"])
            self.assertIn("subscription (MCP)", message["warning"])
            self.assertNotIn("$", message["body"])
            with self.assertRaisesRegex(ValueError, "Omit polycount"):
                self.agent.generation(dict(self.args, options={"polycount": 10000}))
        path = self.root / "input.png"
        path.write_bytes(PNG)
        refs = [{"path": str(path)}]
        props = tools[1]["inputSchema"]["properties"]
        props["geometry_quality"] = {"enum": ["standard"]}
        with self.assertRaises(ValueError):
            generate(refs)
        self.assertEqual((calls, self.calls), ([], []))
        props["geometry_quality"] = {"enum": ["standard", "detailed"]}
        for inputs, expected in (([], {"prompt_text": self.args["prompt"]}), (refs, {"image_key": "upload"})):
            calls.clear()
            events.clear()
            result = generate(inputs)
            name, args = calls[1 if inputs else 0]
            self.assertEqual(name, "tripo_image_to_model" if inputs else "tripo_text_to_model")
            self.assertTrue(uuid.UUID(args.pop("idempotency_key")))
            self.assertEqual(args, dict(settings, **expected))
            self.assertEqual(result["generation_receipt"]["settings"], settings)
            asset = dict(kind="3D", model_id=MODEL, mode="tripo_api", connection=self.account, options=DETAIL)
            for event in events:
                asset.update(event)
            asset.update(result)
            project_media.verify(self.chat, asset, self.root / "model.glb")
        self.assertIn(("https://cdn.example/ref", PNG), self.calls)
        export["source_model_id"] = "other"
        self.calls.clear()
        with self.assertRaises(studio_generation.GenerationError):
            generate([])
        self.assertEqual(self.calls, [])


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

        library = SimpleNamespace(reload=lambda: None)
        agent = StudioAgent(library, studio_generation.StudioJobs(library),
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
