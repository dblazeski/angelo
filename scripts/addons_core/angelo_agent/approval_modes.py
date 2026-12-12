# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A chat's approval mode held in C (grant_authority.APPROVAL_MODES; the C guard review, 2026-11-15, SHOULD-3/4).

Auto runs bounded edits without a card. Before C, whether a chat was in Auto was only its Python state, which an agent
script can write. Now Auto counts only while C holds it for the chat:

* the person's choice sets it (``set_options`` in a grant scope: controller_entries), and Ask or Read only narrows;
* a new chat starts in Auto (``held``, Angelo's own decision), and a chat read from Angelo's private session file gets
  the mode that file holds;
* the file is written with Auto only as C holds it (``as_held``), so a script's write to the chat's Python state
  never reaches what the next launch reads;
* the bounded-edit rule asks unless C holds Auto (auto_reasons.bounded_reason).
"""

import json
import uuid

from . import grant_authority
from .chat_settings import approval_refusal, stored_options

AUTO = "AUTO_BOUNDED"
ALL = "APPROVE_ALL"


def consent(state):
    value = grant_authority.value(grant_authority.APPROVE_ALL, state["id"])
    return json.loads(value) if value is not None else None


def held(state):
    """Hold ``state``'s saved or default mode in C for its chat (Angelo's own decision); returns ``state``."""
    options = stored_options(state.get("options"))
    mode = options["approval"]
    grant = consent(state)
    if grant is not None:
        state["options"] = dict(options, approval=ALL)
        mode = grant["approval"]
    elif mode == ALL:
        mode = "ASK"
        state["options"] = dict(options, approval=mode)
    grant_authority.mirror(grant_authority.APPROVAL_MODES, [(state["id"], AUTO if mode == AUTO else "ASK")])
    return state


def as_held(state):
    """``state``'s options to save: Auto only while C holds it for the chat, else Ask."""
    options = stored_options(state.get("options"))
    if options["approval"] == ALL:
        grant = consent(state)
        options["approval"] = grant["approval"] if grant is not None else "ASK"
    if options["approval"] == AUTO and not grant_authority.chat_in_auto(state.get("id", "")):
        options["approval"] = "ASK"
    return options


def record(state, mode):
    """The person's choice for the chat (a grant scope for Auto; Ask and Read only always narrow)."""
    chat_id = state["id"]
    if mode == ALL:
        if stored_options(state.get("options"))["approval"] != ALL or consent(state) is None:
            record_all(state, uuid.uuid4().hex)
        return
    grant_authority.record(grant_authority.APPROVAL_MODES, chat_id, AUTO if mode == AUTO else "ASK")
    grant_authority.forget(grant_authority.APPROVE_ALL, chat_id)


def record_all(state, nonce):
    from .chat_settings import planning
    previous = "ASK" if planning(state.get("options")) else as_held(state)["approval"]
    grant_authority.record(grant_authority.APPROVE_ALL, state["id"],
                           json.dumps({"approval": previous, "token": nonce}))


def active(controller):
    return token(controller) is not None


def token(controller):
    if ((controller.state.get("options") or {}).get("approval") != ALL or controller.document is None
            or controller.document_invalid or controller._closing or approval_refusal(ALL) is not None):
        return None
    grant = consent(controller.state)
    return grant["token"] if grant is not None else None


def choose(controller, mode):
    from . import planning_controls, worker_consent_lead
    from .display_text import Text
    refusal = approval_refusal(mode)
    if refusal is not None:
        raise RuntimeError(refusal)
    if mode == ALL:
        if controller.document is None or controller.document_invalid or controller._closing:
            raise RuntimeError(Text("The document changed; start a new chat"))
        if planning_controls.is_planning(controller):
            planning_controls.stop(controller)
    controller.set_options(approval=mode)
    worker_consent_lead.changed()


def end(controller):
    state = controller.state
    grant = consent(state)
    mode = stored_options(state.get("options"))["approval"]
    if grant is None and mode != ALL:
        return
    grant_authority.forget(grant_authority.APPROVE_ALL, state["id"])
    if mode == ALL:
        previous = grant["approval"] if grant is not None else "ASK"
        from .worker_mirror import hosted
        if hosted(controller) and not controller.document_invalid:
            grant_authority.automatic(controller.set_options, approval=previous)
        else:
            state["options"] = dict(stored_options(state.get("options")), approval=previous)
            if hosted(controller):
                from . import worker_mirror_pins
                worker_mirror_pins.unbound_approval(controller, previous)
            controller.version += 1
    from . import worker_trust
    worker_trust.approval_changed(controller)


def start_refusal(controller, call):
    if call.automatic and call.consent_kind == ALL and not covers(controller, call):
        from .worker_consent import CONSENT_REVOKED
        return CONSENT_REVOKED
    return None


def covers(controller, call):
    current = token(controller)
    return current is not None and call.consent_kind == ALL and call.approval_consent == current


def inherit_mode(controller, lead):
    """``controller``'s options are its lead's, and C holds the same approval mode for it: Auto only as C holds it for
    the lead, never the new chat's default Auto while it asks (a worker chat: worker_sessions)."""
    mode = as_held(lead.state)["approval"]
    controller.state["options"] = dict(lead.state.get("options") or {}, approval=mode)
    held(controller.state)


def inherit_all(controller, lead):
    nonce = token(lead)
    if nonce is None or token(controller) == nonce:
        return
    grant_authority.automatic(controller.set_options, approval=ALL)
    grant_authority.automatic(record_all, controller.state, nonce)
    controller._approve_all_lead = lead.state["id"]
