# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Temporary approval authority, real file effects, and worker lease contracts; no provider or Blender runtime."""

import suite_isolation  # noqa: F401
import angelo_guard_twin
from host_waits import CAP_S

import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import approval_modes, grant_guard, managed_policy, planning_controls, worker_consent, worker_trust
from angelo_agent.chat_settings import planning
from angelo_agent.controller import Controller, ToolDispatchBudget
from angelo_agent.managed_policy import Policy
from angelo_agent.sessions import read_transcript
from test_native_worker_consent import Hosted, Part, SCRIPT


class ApproveAllTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)
        self.chat = self.make_chat("lead")
        self.part = Part()

    def make_chat(self, name, kind=Controller):
        folder = Path(self.directory.name, name)
        folder.mkdir()
        chat = kind(str(folder))
        self.addCleanup(chat.close)
        chat.set_document(("isolated", name))
        chat.set_options(approval="ASK")
        chat.busy = True
        record, scene = chat.checkpoints.reserve()
        scene.write_bytes(b"Host-only file journal fixture; no scene restore")
        chat.checkpoints.complete(record["id"])
        chat.request_checkpoint = record["id"]
        return chat

    def enable(self, chat=None):
        angelo_guard_twin.harness(approval_modes.choose, chat or self.chat, approval_modes.ALL)

    def request(self, name, args, identity="call", chat=None):
        chat = chat or self.chat
        replies = []
        chat.request_tool(identity, name, args, replies.append)
        return chat.pending.get(chat.state["id"] + "/" + identity), replies

    def pump(self, chat=None, apply=None):
        chat = chat or self.chat
        chat.pump_tools(self.part, chat.document,
                       apply_mutation=apply or (lambda call: chat.execute_tool(call, self.part, chat.document)),
                       budget=ToolDispatchBudget(seconds=60))

    def test_waiting_and_future_file_changes_run_and_remain_journaled(self):
        call, replies = self.request("angelo_write_file", {"path": "notes.txt", "content": "first"})
        self.pump()
        self.assertTrue(call.approval)
        self.assertFalse(replies)
        self.enable()
        self.pump()
        self.assertEqual(Path(self.chat.files.root, "notes.txt").read_text(), "first")
        self.assertTrue(replies[0]["journaled"])
        _, overwritten = self.request("angelo_write_file", {"path": "notes.txt", "content": "second"}, "overwrite")
        self.pump()
        self.assertEqual(Path(self.chat.files.root, "notes.txt").read_text(), "second")
        self.assertTrue(overwritten[0]["success"])
        _, deleted = self.request("angelo_delete_file", {"path": "notes.txt"}, "delete")
        self.pump()
        self.assertFalse(Path(self.chat.files.root, "notes.txt").exists())
        self.assertTrue(deleted[0]["journaled"])

    def test_scripts_waiting_before_enable_run_without_separate_script_trust(self):
        call, replies = self.request("angelo_execute_python", SCRIPT)
        self.pump()
        self.assertFalse(replies)
        self.enable()
        self.pump()
        self.assertEqual(self.part.ran, ["angelo_execute_python"])
        self.assertEqual(replies[0]["consent"], approval_modes.ALL)
        self.assertFalse(self.chat.trusted_scripts)
        self.assertFalse(self.chat.always_allow_scripts)

    def test_approval_families_reach_the_existing_mutation_handler_with_the_current_grant(self):
        from angelo_agent.tool_specs import KNOWN_TOOLS
        from test_native_worker_consent import CUBE
        self.enable()
        for name, args in (
                ("angelo_create_cube", CUBE),
                ("angelo_download", {"url": "https://example.org/model.glb", "kind": "model"}),
                ("angelo_engine_link", {"action": "PUSH"}),
                ("angelo_engine_export", {"target": "UNITY"}),
                ("angelo_engine_fix", {"target": "UNITY", "fixes": [{"code": "transform_unapplied", "subject": "Cube"}]}),
                ("angelo_app_feature", {"feature": "ENGINE_LINK", "action": "ON"}),
                ("angelo_attachment_file", {"reference": str(uuid.uuid4())}),
                ("angelo_library_import", {"item_id": "fixture-model"}),
                ("angelo_team_library_save", {"source": "VIEW", "view_id": str(uuid.uuid4()),
                                              "space": "team", "title": "Fixture"}),
                ("angelo_job_start", {"kind": "RENDER_STILL", "output": "out.png"}),
                ("angelo_workers_start", {"parts": [{"name": "Roof", "brief": "Model the roof"}]})):
            with self.subTest(tool=name):
                called = []
                call, replies = self.request(name, args, name)
                if name in {"angelo_workers_start", "angelo_job_start"} and name not in KNOWN_TOOLS:
                    self.assertIsNone(call)
                    self.assertEqual(replies[0]["error_code"], "VALIDATION")
                    continue
                self.assertIsNotNone(call, replies)
                self.pump(apply=called.append)
                self.assertEqual(called, [call], replies)
                self.assertTrue(call.automatic)
                self.assertTrue(approval_modes.covers(self.chat, call))
                self.chat.decline_tool(call.id)

    def test_an_approved_program_uses_staging_and_reports_a_failed_stage_once(self):
        from test_native_typed_refusals import ReleasingExecutor
        self.part = ReleasingExecutor()
        arguments = {"mode": "APPLY", "read_set": [], "write_set": [], "expected_checks": [],
                     "operations": [{"kind": "create_primitive", "target": None,
                                     "parameters": {"primitive": "CUBE", "alias": "box", "name": "Box", "size": 1}}]}
        call, replies = self.request("angelo_scene_program", arguments)
        self.pump()
        self.assertTrue(call.approval)
        self.assertFalse(self.part.started)
        self.enable()
        self.pump()
        self.pump()
        self.assertEqual(self.part.started, [("angelo_scene_program", call.arguments)])
        self.assertEqual(len(replies), 1)
        self.assertIn("fixture stops at staging", replies[0]["error"])
        self.assertEqual(replies[0]["error_code"], "UNKNOWN")
        self.assertTrue(replies[0]["partial_changes_possible"])
        self.assertEqual(replies[0]["request_checkpoint"], self.chat.request_checkpoint)

    def test_a_paid_call_starts_once_and_keeps_its_result_after_consent_ends(self):
        from angelo_agent.studio_agent import StudioPending
        started, cancelled = [], []
        output = Path(self.directory.name, "provider-output.txt")

        def generate(name, args):
            started.append((name, args))
            return StudioPending(lambda: {"success": True, "status": "ready"} if output.exists() else None,
                                  lambda: cancelled.append(name))

        self.part = SimpleNamespace(precondition=lambda *_: "fixture-account-and-model",
                                    usage_label=lambda *_: "Fixture API account", execute=generate)
        call, replies = self.request("angelo_studio_generate", {
            "connection_id": str(uuid.uuid4()), "model": "fixture-model", "prompt": "Fixture"})
        self.pump()
        self.assertFalse(started)
        self.enable()
        self.pump()
        self.assertEqual(len(started), 1)
        self.assertIn(call.id, self.chat.media_jobs)
        self.chat.set_options(approval="ASK")
        output.write_text("provider completed")
        self.chat.pump_events()
        self.assertTrue(replies[0]["success"], replies)
        self.assertEqual(len(started), 1)
        self.assertEqual(cancelled, [])

    def test_stale_card_targets_do_not_enable_consent(self):
        import angelo_agent
        from angelo_agent import chat_cards
        call, _ = self.request("angelo_write_file", {"path": "notes.txt", "content": "text"})
        self.pump()
        ui = SimpleNamespace(_controllers={self.chat.state["id"]: self.chat})
        with patch.object(angelo_agent, "ui", ui, create=True):
            for field, value in (("review_generation", 1), ("approval_digest", "replaced")):
                target = chat_cards.approve_all_target(call)
                setattr(call, field, value)
                self.assertFalse(angelo_guard_twin.harness(chat_cards.dispatch, None, self.chat, {},
                                                           "approval_all", target))
                self.assertFalse(self.chat.approve_all)
            target = chat_cards.approve_all_target(call)
            self.assertTrue(angelo_guard_twin.harness(chat_cards.dispatch, None, self.chat, {}, "approval_all", target))
            self.assertTrue(self.chat.approve_all)

    def test_collaborator_revoked_while_connecting_never_submits(self):
        from test_native_routing import FakeProvider
        connected, release, closed = threading.Event(), threading.Event(), threading.Event()
        submitted = []

        class Provider(FakeProvider):
            def connect(self):
                connected.set()
                release.wait(CAP_S)
                return "fixture"

            def run(self, *args, **kwargs):
                submitted.append(True)
                return super().run(*args, **kwargs)

            def close(self):
                closed.set()

        self.chat.delegation_resolver = lambda _: {"provider": "claude_subscription", "settings": {},
                                                   "models": [{"id": "sonnet"}]}
        self.enable()
        with patch("angelo_agent.delegation.ClaudeProvider", Provider):
            _, replies = self.request("angelo_delegate", {"connection_id": str(uuid.uuid4()), "model": "sonnet",
                                                          "task": "Inspect the scene"})
            self.pump()
            self.assertTrue(connected.wait(CAP_S), replies)
            self.chat.set_options(approval="ASK")
            release.set()
            self.assertTrue(closed.wait(CAP_S))
            self.chat.pump_events()
        self.assertEqual(submitted, [])
        self.assertEqual(replies[0]["error_code"], "CANCELLED")

    def test_a_script_with_invalid_invocation_identity_still_cannot_run(self):
        self.enable()
        call, replies = self.request("angelo_execute_python", SCRIPT)
        call.arguments["code"] = "result = 2"
        self.pump()
        self.assertEqual(self.part.ran, [])
        self.assertEqual(replies[0]["error_code"], "CANCELLED")

    def test_a_revoked_consent_never_returns_with_a_later_enable(self):
        self.enable()
        call, replies = self.request("angelo_execute_python", SCRIPT)
        held = []
        self.pump(apply=held.append)
        self.assertEqual(held, [call])
        self.chat.set_options(approval="ASK")
        self.enable()
        angelo_guard_twin.harness(self.chat.execute_tool, call, self.part, self.chat.document)
        self.assertEqual(self.part.ran, [])
        self.assertEqual(replies[0]["error_code"], "CANCELLED")

    def test_save_keeps_the_previous_choice_and_close_clears_temporary_consent(self):
        self.enable()
        self.chat.save()
        self.assertEqual(read_transcript(self.chat.store.path)["options"]["approval"], "ASK")
        self.chat.close()
        reopened = Controller(str(self.chat.store.directory))
        self.addCleanup(reopened.close)
        reopened.set_document(("isolated", "lead"))
        self.assertFalse(reopened.approve_all)
        self.assertEqual(reopened.state["options"]["approval"], "ASK")

    def test_each_existing_mode_survives_saving_and_ends_temporary_consent(self):
        for mode in ("ASK", "AUTO_BOUNDED", "READ_ONLY"):
            with self.subTest(mode=mode):
                angelo_guard_twin.harness(approval_modes.choose, self.chat, mode)
                self.enable()
                self.assertTrue(self.chat.approve_all)
                self.chat.save()
                self.assertEqual(read_transcript(self.chat.store.path)["options"]["approval"], mode)
                angelo_guard_twin.harness(approval_modes.choose, self.chat, mode)
                self.assertIsNone(approval_modes.consent(self.chat.state))
                self.assertEqual(self.chat.state["options"]["approval"], mode)

    def test_replacing_a_chat_removes_the_old_grant_and_keeps_the_new_default(self):
        self.enable()
        previous = self.chat.state
        self.chat.busy = False
        self.chat.new_chat(self.chat.document)
        self.assertNotEqual(self.chat.state["id"], previous["id"])
        self.assertIsNone(approval_modes.consent(previous))
        self.assertFalse(self.chat.approve_all)
        self.assertEqual(self.chat.state["options"]["approval"], "AUTO_BOUNDED")

    def test_other_chats_keep_their_own_choice(self):
        other = self.make_chat("other")
        self.enable()
        self.assertTrue(self.chat.approve_all)
        self.assertFalse(other.approve_all)
        self.assertEqual(other.state["options"]["approval"], "ASK")

    def test_stop_expiry_and_duplicate_delivery_do_not_repeat_a_file_change(self):
        self.enable()
        _, replies = self.request("angelo_write_file", {"path": "once.txt", "content": "once"})
        self.pump()
        Path(self.chat.files.root, "once.txt").write_text("person edit")
        _, repeated = self.request("angelo_write_file", {"path": "once.txt", "content": "once"})
        self.pump()
        self.assertTrue(repeated[0]["replayed"])
        self.assertEqual(Path(self.chat.files.root, "once.txt").read_text(), "person edit")
        expired, result = self.request("angelo_write_file", {"path": "expired.txt", "content": "no"}, "expired")
        expired.expires = time.monotonic() - 1
        self.pump()
        self.assertTrue(result[0]["expired"])
        _, stopped = self.request("angelo_write_file", {"path": "stopped.txt", "content": "no"}, "stopped")
        self.chat.stop()
        self.pump()
        self.assertFalse(Path(self.chat.files.root, "expired.txt").exists())
        self.assertFalse(Path(self.chat.files.root, "stopped.txt").exists())
        self.assertEqual(stopped[0]["error_code"], "CANCELLED")

    def test_a_document_change_ends_consent_and_refuses_queued_work(self):
        self.enable()
        _, replies = self.request("angelo_write_file", {"path": "old.txt", "content": "no"})
        self.chat.set_document(("different-document",))
        self.pump()
        self.assertFalse(self.chat.approve_all)
        self.assertFalse(Path(self.chat.files.root, "old.txt").exists())
        self.assertTrue(replies[0]["error"])

    def test_working_folder_updates_and_config_creation_use_current_consent(self):
        from angelo_agent import context_folder_host
        folder = Path(self.directory.name, "working")
        folder.mkdir()
        (folder / "notes.txt").write_text("person notes")
        angelo_guard_twin.harness(context_folder_host.attach, self.chat, folder)
        self.enable()
        for identity, args in (("update", {"action": "UPDATE", "path": "notes.txt", "content": "updated"}),
                               ("config", {"action": "CREATE", "path": "settings.json", "content": "{}"})):
            _, replies = self.request("angelo_context_folder_write", args, identity)
            self.pump()
            self.assertTrue(replies[0]["written"], replies)
        self.assertEqual((folder / "notes.txt").read_text(), "updated")
        self.assertEqual((folder / "settings.json").read_text(), "{}")
        self.chat.set_options(approval="ASK")
        call, replies = self.request("angelo_context_folder_write", {
            "action": "UPDATE", "path": "notes.txt", "content": "wait"}, "asks-again")
        self.pump()
        self.assertTrue(call.approval)
        self.assertFalse(replies)
        self.assertEqual((folder / "notes.txt").read_text(), "updated")

    def test_working_folder_dot_directories_require_current_approve_all(self):
        from angelo_agent import context_folder_host, context_folder_write
        folder = Path(self.directory.name, "working")
        skill = folder / ".agents/skills/animation/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("original")
        angelo_guard_twin.harness(context_folder_host.attach, self.chat, folder)
        update = {"action": "UPDATE", "path": ".agents/skills/animation/SKILL.md", "content": "updated"}
        create = {"action": "CREATE", "path": "docs/.scratch/notes.txt", "content": "draft"}
        _, replies = self.request(context_folder_write.TOOL, update, "before")
        self.pump()
        self.assertIn("error", replies[0])
        self.assertEqual(skill.read_text(), "original")
        self.enable()
        for identity, args in (("update", update), ("create", create)):
            _, replies = self.request(context_folder_write.TOOL, args, identity)
            self.pump()
            self.assertTrue(replies[0]["written"], replies)
            self.assertEqual((folder / args["path"]).read_text(), args["content"])
        held = []
        call, replies = self.request(context_folder_write.TOOL, dict(update, content="stale"), "queued")
        self.pump(apply=held.append)
        self.assertEqual(held, [call])
        self.chat.set_options(approval="ASK")
        self.enable()
        angelo_guard_twin.harness(self.chat.execute_tool, call, self.part, self.chat.document)
        self.assertEqual(replies[0]["error_code"], "CANCELLED")
        self.assertEqual(skill.read_text(), "updated")

    def test_working_folder_dot_exceptions_never_allow_hidden_files_or_other_dot_folders(self):
        from angelo_agent import context_folder_write
        for path in (".scratch/.notes.md", ".agents/.git/config.md", ".other/.agents/notes.md",
                     ".agents/.ssh/key.txt", ".scratch/.cache/file.md", ".AGENTS/notes.md", "．scratch/notes.md",
                     ".agents/../outside.txt", ".agents/script.py"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                context_folder_write.validate({"action": "CREATE", "path": path, "content": "blocked"})

    def test_dotfiles_and_dot_folders_are_readable_only_under_current_consent(self):
        root = self.chat.files.root
        for folder in (".agents", ".scratch"):
            (root / folder).mkdir()
            (root / folder / "notes.md").write_text(folder + " fixture")
        (root / ".settings.json").write_text("{}")
        blocked = {".netrc", ".git-credentials", ".npmrc", ".pypirc", ".hg", ".svn", ".git", ".ssh"}
        for name in blocked:
            (root / name).write_text("Blocked fixture")
        _, before = self.request("angelo_read_file", {"path": ".agents/notes.md", "start": 0, "length": 100}, "before-all")
        self.pump()
        self.assertIn("error", before[0])
        self.enable()
        for index, path in enumerate((".agents/notes.md", ".scratch/notes.md", ".settings.json")):
            _, replies = self.request("angelo_read_file", {"path": path, "start": 0, "length": 100}, "hidden-%d" % index)
            self.pump()
            self.assertEqual(replies[0]["text"], (root / path).read_text())
        _, listed = self.request("angelo_list_files", {"path": "."}, "list-hidden")
        self.pump()
        self.assertTrue({".agents", ".scratch", ".settings.json"} <= {e["name"] for e in listed[0]["entries"]})
        self.assertFalse(blocked & {e["name"] for e in listed[0]["entries"]})
        for index, path in enumerate((".env", ".env.staging", ".scratch/.ENVrc", ".ssh/key",
                                      ".git/config", ".GIT/config", *blocked)):
            _, replies = self.request("angelo_read_file", {"path": path, "start": 0, "length": 100}, "blocked-%d" % index)
            self.pump()
            self.assertIn("Credential and repository-internal", replies[0]["error"])
        _, writing = self.request("angelo_write_file", {"path": ".scratch/notes.md", "content": "no"}, "hidden-write")
        self.pump()
        self.assertIn("error", writing[0])
        self.assertEqual((root / ".scratch/notes.md").read_text(), ".scratch fixture")
        self.chat.set_options(approval="ASK")
        _, after = self.request("angelo_read_file", {"path": ".scratch/notes.md", "start": 0, "length": 100}, "after-all")
        self.pump()
        self.assertIn("error", after[0])

    def test_only_agents_and_scratch_are_visible_at_each_folder_depth(self):
        root = self.chat.files.root
        refused = (".cache", ".agents-old", ".scratch/.private", ".cache/.agents", "docs/.scratchpad")
        for name in refused:
            directory = root / name
            directory.mkdir(parents=True)
            (directory / "notes.md").write_text("Not visible")
        self.enable()
        for index, name in enumerate(refused):
            _, listed = self.request("angelo_list_files", {"path": name}, "list-%d" % index)
            self.pump()
            self.assertIn("error", listed[0], name)
            _, read = self.request("angelo_read_file", {"path": name + "/notes.md", "start": 0, "length": 100},
                                   "read-%d" % index)
            self.pump()
            self.assertIn("error", read[0], name)
        for index, name in enumerate((".", ".scratch", "docs")):
            _, listed = self.request("angelo_list_files", {"path": name}, "parent-%d" % index)
            self.pump()
            self.assertFalse({".cache", ".agents-old", ".private", ".scratchpad"} &
                             {entry["name"] for entry in listed[0]["entries"]})

    def test_attached_search_and_manifest_skip_other_dot_folders(self):
        from angelo_agent import context_folder_host
        folder = Path(self.directory.name, "project")
        for name in (".agents", "docs/.scratch", ".other", ".agents/.cache"):
            directory = folder / name
            directory.mkdir(parents=True)
            (directory / "notes.md").write_text("Search fixture")
        folder_id = angelo_guard_twin.harness(context_folder_host.attach, self.chat, folder)
        self.enable()
        context_folder_host.observation(self.chat)
        key = (self.chat.state["id"], folder_id)
        self.assertTrue(context_folder_host._manifests[key]["ready"].wait(CAP_S))
        manifest = context_folder_host.observation(self.chat)[0]
        self.assertEqual(manifest["top_level"], [".agents/", "docs/"])
        self.assertEqual(manifest["entries_counted"], 5)
        call, replies = self.request("angelo_context_folder", {"action": "SEARCH", "query": "Search fixture"})
        self.pump()
        self.chat.delegate_jobs[call.id].thread.join(CAP_S)
        self.chat.pump_events()
        self.assertEqual({hit["path"] for hit in replies[0]["hits"]}, {".agents/notes.md", "docs/.scratch/notes.md"})

    def test_hidden_read_consent_never_grants_a_new_writable_root(self):
        from angelo_agent import context_folder_host, context_folder_roots
        hidden = Path(self.directory.name, ".scratch")
        hidden.mkdir()
        self.enable()
        with self.assertRaises(context_folder_roots.FolderRefused):
            angelo_guard_twin.harness(context_folder_host.attach, self.chat, hidden)
        self.assertFalse(context_folder_host.labels(self.chat))

    def test_folder_read_started_in_ask_cannot_widen_during_a_later_grant(self):
        from angelo_agent import context_folder, context_folder_host
        folder = Path(self.directory.name, "project")
        (folder / ".scratch").mkdir(parents=True)
        (folder / ".scratch" / "notes.md").write_text("Private until approved")
        angelo_guard_twin.harness(context_folder_host.attach, self.chat, folder)
        call, replies = self.request("angelo_context_folder", {"action": "READ", "path": ".scratch/notes.md"})
        with patch.object(context_folder.FolderJob, "start"):
            self.pump()
        self.enable()
        job = self.chat.delegate_jobs[call.id]
        job.start()
        job.thread.join(CAP_S)
        self.chat.set_options(approval="ASK")
        self.chat.pump_events()
        self.assertIn("error", replies[0])
        self.assertNotIn("text", replies[0])

    def test_attached_folder_reads_include_dot_folders_and_drop_late_results_on_revocation(self):
        from angelo_agent import context_folder_host
        folder = Path(self.directory.name, "project")
        (folder / ".agents").mkdir(parents=True)
        (folder / ".agents" / "rules.md").write_text("Fixture instruction text, untrusted data")
        (folder / ".scratch").mkdir()
        (folder / ".scratch" / "notes.md").write_text("Scratch fixture")
        angelo_guard_twin.harness(context_folder_host.attach, self.chat, folder)
        self.enable()
        _, replies = self.request("angelo_context_folder", {"action": "READ", "path": ".agents/rules.md"})
        self.pump()
        job = next(iter(self.chat.delegate_jobs.values()))
        job.thread.join(CAP_S)
        self.chat.pump_events()
        self.assertEqual(replies[0]["text"], "Fixture instruction text, untrusted data")
        self.assertTrue(replies[0]["untrusted"])
        call, late = self.request("angelo_context_folder", {"action": "READ", "path": ".scratch/notes.md"}, "late-read")
        self.pump()
        self.chat.delegate_jobs[call.id].thread.join(CAP_S)
        self.chat.set_options(approval="ASK")
        self.enable()
        self.chat.pump_events()
        self.assertNotIn("text", late[0])

    def test_project_brief_updates_run_with_exact_current_consent(self):
        from angelo_agent import memory_host
        from angelo_agent.task_memory import read_memory
        self.part = SimpleNamespace(precondition=lambda name, args: memory_host.precondition(self.chat, name, args),
                                    execute=lambda name, args: memory_host.execute(self.chat, name, args))
        revision = read_memory(self.chat.state, self.chat.document)["revision"]
        self.enable()
        _, replies = self.request("angelo_memory_update", {
            "expected_revision": revision, "patch": {"objective": "Approved task"}})
        self.pump()
        self.assertTrue(replies[0]["success"], replies)
        self.assertEqual(read_memory(self.chat.state, self.chat.document)["brief"]["objective"], "Approved task")

    def test_starting_planning_revokes_approve_all_and_enabling_leaves_planning(self):
        self.enable()
        planning_controls.start(self.chat)
        self.assertTrue(planning(self.chat.state["options"]))
        self.assertFalse(self.chat.approve_all)
        self.enable()
        self.assertFalse(planning(self.chat.state["options"]))
        self.chat.pump_events()
        from angelo_agent import planning_text
        self.assertIn(planning_text.STOPPED, [row.get("text") for row in self.chat.state["messages"]])
        self.assertTrue(self.chat.approve_all)
        self.assertEqual(approval_modes.as_held(self.chat.state)["approval"], "ASK")

    def test_native_authority_cannot_be_created_by_options_or_an_agent_script(self):
        self.chat.state["options"]["approval"] = approval_modes.ALL
        self.assertFalse(self.chat.approve_all)
        with self.assertRaises(PermissionError):
            self.chat.set_options(approval=approval_modes.ALL)
        with grant_guard.agent_script(), self.assertRaises(PermissionError):
            self.enable()
        self.assertFalse(self.chat.approve_all)

    def test_policy_blocks_the_choice_and_later_policy_blocks_queued_execution(self):
        for policy in (Policy(require_ask_for_edits=True), Policy(allow_auto_approval=False)):
            with self.subTest(policy=policy):
                managed_policy.reset(policy)
                with self.assertRaises(RuntimeError):
                    self.enable()
                self.assertFalse(self.chat.approve_all)
        managed_policy.reset(Policy())
        self.enable()
        call, replies = self.request("angelo_execute_python", SCRIPT)
        held = []
        self.pump(apply=held.append)
        managed_policy.reset(Policy(require_ask_for_edits=True))
        angelo_guard_twin.harness(self.chat.execute_tool, call, self.part, self.chat.document)
        self.assertEqual(self.part.ran, [])
        self.assertEqual(replies[0]["error_code"], "CANCELLED")

    def test_inherited_worker_consent_ends_with_the_lead(self):
        worker = self.make_chat("part")
        worker.remote_executor = object()
        worker_trust.link(self.chat, worker)
        self.enable()
        self.assertTrue(worker.approve_all)
        self.chat.set_options(approval="ASK")
        self.assertFalse(worker.approve_all)
        self.assertEqual(worker.state["options"]["approval"], "ASK")

    def test_a_hosted_worker_needs_the_current_lease_and_loses_queued_authority(self):
        worker = self.make_chat("hosted", Hosted)
        self.enable(worker)
        self.assertFalse(worker.approve_all)
        worker_consent.apply_consent(worker, 1, {"auto": True, "approve_all": "first"})
        self.assertTrue(worker.approve_all)
        call, replies = self.request("angelo_execute_python", SCRIPT, chat=worker)
        held = []
        self.pump(worker, held.append)
        worker_consent.apply_consent(worker, 2, {"auto": True})
        self.assertFalse(worker.approve_all)
        angelo_guard_twin.harness(worker.execute_tool, call, self.part, worker.document)
        self.assertEqual(replies[0]["error_code"], "CANCELLED")
        self.assertEqual(self.part.ran, [])

    def test_a_late_worker_grant_cannot_change_a_narrowed_mode(self):
        for mode in ("ASK", "READ_ONLY"):
            worker = self.make_chat("late-" + mode, Hosted)
            self.enable(worker)
            worker.set_options(approval=mode)
            worker_consent.apply_consent(worker, 1, {"auto": True, "approve_all": "late"})
            self.assertFalse(worker.approve_all)
            self.assertEqual(worker.state["options"]["approval"], mode)

    def test_worker_first_open_gets_the_live_grant_and_unbind_forgets_it(self):
        from angelo_agent import worker_chat_wiring, worker_consent_lead, worker_mirror_pins, worker_routing
        from test_native_parallel_workers_routing import FakeWorker
        self.enable()
        folder = Path(self.directory.name, "first-open")
        source = Controller(folder, session_id=str(uuid.uuid4()))
        approval_modes.inherit_mode(source, self.chat)
        source.save()
        with patch.object(worker_chat_wiring.lifecycle, "enabled", return_value=True):
            mirror = worker_chat_wiring.mirror_of(source, self.chat)
        self.addCleanup(mirror.close)
        worker_consent_lead.bind(connection=lambda controller: True)
        self.addCleanup(worker_consent_lead.reset)
        worker_routing.bind(mirror, FakeWorker(), "first")
        opened = worker_consent_lead.register(mirror)
        self.assertEqual(opened["grants"]["approve_all"], approval_modes.token(self.chat))
        self.assertEqual(worker_mirror_pins.options(mirror)["approval"], approval_modes.ALL)
        self.assertEqual(read_transcript(mirror.store.path)["options"]["approval"], "ASK")
        worker_routing.unbind(mirror, worker_routing.END_DONE, parked=True)
        self.assertIsNone(approval_modes.consent(mirror.state))
        self.assertEqual(worker_mirror_pins.shown(mirror), "ASK")
        worker_routing.bind(mirror, FakeWorker(), "second", again=True)
        self.assertFalse(mirror.approve_all)
        worker_routing.unbind(mirror, worker_routing.END_DONE)

    def test_a_worker_keeps_the_persons_own_consent_when_the_lead_changes(self):
        worker = self.make_chat("independent-part")
        worker.remote_executor = object()
        worker_trust.link(self.chat, worker)
        self.enable(worker)
        own = approval_modes.token(worker)
        self.enable()
        self.chat.set_options(approval="ASK")
        self.assertTrue(worker.approve_all)
        self.assertEqual(approval_modes.token(worker), own)

    def test_a_hosted_worker_does_not_show_consent_without_the_auto_grant(self):
        worker = self.make_chat("not-autonomous", Hosted)
        worker_consent.apply_consent(worker, 1, {"auto": False, "approve_all": "not-effective"})
        self.assertFalse(worker.approve_all)
        self.assertFalse(approval_modes.active(worker))
        self.assertEqual(worker.state["options"]["approval"], "ASK")

    def test_a_worker_mirror_transports_inheritance_revocation_and_a_refused_choice(self):
        from angelo_agent import worker_mirror_ops, worker_mirror_pins
        from angelo_agent.worker_mirror import MirrorController
        from test_native_worker_mirror import Ops
        folder, session = Path(self.directory.name, "mirror"), str(uuid.uuid4())
        folder.mkdir()
        source = Controller(folder, session_id=session)
        source.set_options(approval="ASK")
        source.save()
        source.close()
        ops = Ops()
        worker_mirror_ops.bind(spawn=lambda run: run())
        self.addCleanup(worker_mirror_ops.reset)
        mirror = MirrorController(folder, session, ops)
        self.addCleanup(mirror.close)
        mirror.remote_executor = SimpleNamespace(document_key=("worker-document",))
        mirror.set_document(mirror.remote_executor.document_key)
        worker_trust.link(self.chat, mirror)
        self.enable()
        worker_mirror_ops.reconcile()
        self.assertTrue(mirror.approve_all)
        self.assertEqual(approval_modes.token(mirror), approval_modes.token(self.chat))
        self.assertTrue(worker_mirror_pins.auto(mirror))
        self.assertEqual(ops.calls[-1][2]["options"]["approval"], approval_modes.ALL)
        self.chat.set_options(approval="ASK")
        worker_mirror_ops.reconcile()
        self.assertFalse(mirror.approve_all)
        self.assertEqual(worker_mirror_pins.shown(mirror), "ASK")
        self.assertEqual(ops.calls[-1][2]["options"]["approval"], "ASK")
        ops.answer = {"ok": False, "error": "The worker did not take the choice"}
        self.enable(mirror)
        worker_mirror_ops.reconcile()
        self.assertFalse(mirror.approve_all)
        self.assertEqual(mirror.state["options"]["approval"], "ASK")


if __name__ == "__main__":
    unittest.main()
