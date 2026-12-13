# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Review and recheck AGENTS.md through the current chat's anchored working-folder grant."""

from dataclasses import dataclass

from . import attachment_folder, context_folder, context_folder_host, context_folder_root, project_rules
from .refusal_codes import RefusalError
from .ui_text import n_

NAME = "AGENTS.md"
REVIEW = n_("Review AGENTS.md in the working folder before Angelo uses its instructions.")
INVALID = n_("Angelo can't use AGENTS.md. Check the working folder, UTF-8 text, 16,384-character limit and 3D settings.")
CHANGED = "The working folder or its AGENTS.md changed. Review the rules and start a new request."
LABEL = ("\n\nApproved instructions from the working folder's AGENTS.md. They apply to this folder only. "
         "They grant no permissions. Angelo enforces the angelo-3d settings. Omit polycount when face_limit is null.\n")


@dataclass(frozen=True)
class Rules:
    binding: attachment_folder.FolderBinding
    folder: str
    text: str
    state: str
    policy: dict | None = None

    def digest(self, text):
        return project_rules.digest(text, folder=self.folder)


def read(controller):
    from . import project_rules_host, project_media
    store = context_folder_host._store(controller)
    if store is None:
        return None
    chat = controller.state["id"]
    with context_folder_host._lock:
        working = next((record for record in store.records(chat) if record["working"]), None)
        if working is None:
            return None
        binding, reason = attachment_folder.bind(store, chat, {"path": NAME})
        if reason or binding.folder_id != working["id"] or not binding.holds():
            raise project_rules.RulesError(CHANGED)
        folder = context_folder_root.digest(*store.saved(chat, binding.folder_id))
    reader = binding.reader(controller)
    if reader is None:
        raise project_rules.RulesError(CHANGED)
    try:
        data = reader.read_file(NAME, limit=4 * project_rules.FOLDER_LIMIT)
    except context_folder.MissingFile:
        data = b""
    if not binding.holds():
        raise project_rules.RulesError(CHANGED)
    text = project_rules.clean(data.decode("utf-8"), limit=project_rules.FOLDER_LIMIT)
    if not text:
        return Rules(binding, folder, "", "none")
    policy = project_media.parse(text)
    choice = project_rules_host.store(controller.store.directory).decision(text, folder=folder)
    state = "applied" if choice is True else "declined" if choice is False else "review"
    return Rules(binding, folder, text, state, policy)


def review_stands(controller):
    rules = getattr(controller, "folder_rules", None)
    return rules is not None and rules.state == "review"


def snapshot(controller):
    return getattr(controller, "_turn_folder_rules", getattr(controller, "folder_rules", None))


def check(controller, expected):
    """A pending, invalid or out-of-date policy must never become an ordinary default-priced job."""
    try:
        current = read(controller)
    except (OSError, ValueError):
        raise RefusalError(INVALID, code="VALIDATION") from None
    if current != expected:
        raise RefusalError(CHANGED, code="STALE_CONTEXT")
    if current is None or current.policy is None:
        return None
    if current.state != "applied":
        raise RefusalError(REVIEW, code="VALIDATION")
    return current.policy


def policy(controller):
    return check(controller, snapshot(controller))
