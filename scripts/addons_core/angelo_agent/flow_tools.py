# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``angelo_flow_*`` agent tools, on the existing controller and executor path.

Edits (build, choose) are ordinary approved document changes with Undo. A run
is paid usage: its precondition plans the run and becomes the itemized
approval card, the user's unticks and review stops ride on the call
(``flow_selection``), and the result waits like a Studio generation
(``FlowPending``) until the run reaches a review stop or ends. Results carry
asset IDs and states, never file paths, and stay short because every byte is
model input.
"""

import bpy

from . import flow_host, flow_nodes, flow_prices, flow_steps, flow_templates, flow_tree, folder_rules, project_media
from .refusal_codes import RefusalError
from .flow_graph import _hash, check_selection, plan, select
from .flow_spec import FlowError, apply_edit, revision
from .flow_tool_spec import validate_flow_tool
from .studio_agent import StudioPending

RUN_STEP_SECONDS = 1300  # A 3D task's provider timeout plus margin, per dependent step.
MAX_RUN_SECONDS = 4 * 3600


class FlowReview:
    """A run's precondition: the plan the card shows. Equal when the plan is unchanged."""

    def __init__(self, tree_name, flow, run_plan, scopes=None):
        self.tree_name, self.flow, self.plan = tree_name, flow, run_plan
        self.digest = run_plan["digest"]
        # A fresh review needs its own draw even when it compares equal for the controller's recheck.
        self.disclosure_token = object()
        # Each generating step's binding scope when the card was made (runtime only): equal plans with a key replaced
        # on a connection since are not the approved run (as the Studio precondition), and the run checks each submit.
        self.scopes = dict(scopes or {})

    def __eq__(self, other):
        return isinstance(other, FlowReview) and other.digest == self.digest and other.scopes == self.scopes

    def __hash__(self):
        return hash((self.digest, tuple(sorted(self.scopes.items(), key=lambda item: item[0]))))

    def selection(self, choices=None):
        choices = choices or {}
        return select(self.plan, self.flow, excluded=choices.get("excluded", ()), stops=choices.get("stops"))


class FlowPending(StudioPending):
    """Deferred run result: the tool returns at a review stop or the end of the run."""

    def __init__(self, run, timeout):
        super().__init__(lambda: run.result() if run.finished else None, lambda: flow_host.stop_run(run.id, person=False))
        self.run_id, self.timeout = run.id, timeout


def _tree(name, required=True):
    tree = bpy.data.node_groups.get(name)
    if tree is not None and tree.bl_idname != flow_nodes.TREE:
        raise FlowError(f"'{name}' is a different kind of node group; choose another flow name")
    if tree is None and required:
        raise FlowError(f"There's no Generation Flow named '{name}'; list flows with angelo_flow_inspect")
    return tree


def _check_revision(tree, expected):
    current = revision(flow_tree.tree_flow(tree)) if tree else None
    if expected != current:
        raise FlowError(f"The flow changed (current revision {current}); inspect it again before editing"
                        if tree else "This flow doesn't exist yet; create it with expected_revision null",
                        code="STALE_REVISION")
    return current


def _compact_states(flow, states):
    """One short entry per node: type, state, and outputs for generators. Recipe steps name their Subflow."""
    result = []
    for node in flow["nodes"]:
        state = states.get(node["id"], {})
        entry = {"id": node["id"], "type": node["type"], "state": state.get("state")}
        if node.get("subflow"):
            entry["in"] = node["subflow"]
        if state.get("reason"):
            entry["reason"] = state["reason"]
        if state.get("outputs"):
            entry["outputs"] = state["outputs"]
            entry["chosen"] = state.get("chosen")
        result.append(entry)
    return result


def _project_plan(controller, run_plan, states, *, tree=None):
    from . import ui
    settings = folder_rules.policy(controller) if controller else None
    if flow_templates.runs_in_chat(tree) and not (settings and settings.get("reference_model")):
        raise FlowError("Run this flow in a chat with the Gemini and Tripo AGENTS.md rules enabled.")
    if settings and settings.get("image_background"):
        for item in run_plan["lines"]:
            if item["type"] == "GENERATE_IMAGE":
                image = flow_host.catalog(item["connection_id"], item["model"])
                project_media.require_image(image, item["options"])
    lines = [line for line in run_plan["lines"] if line["type"] == "GENERATE_3D"]
    if not lines:
        return
    for line in lines:
        connection = line["connection_id"]
        if line["action"] == "REUSE" or line["count"] < line["variants"]:
            for identity in states[line["node"]].get("outputs", []):
                project_media.verify_output(flow_host.library(), identity, settings, connection, controller=controller)
        if not settings:
            continue
        choice = flow_host.catalog(connection, line["model"])
        if not project_media.eligible(choice):
            raise FlowError(project_media.REQUIRED)
        line["options"] = project_media.required_options(choice, ui.generation_binding(connection), line["options"])
        if settings.get("reference_model") and line["action"] == "GENERATE":
            references = line["approval"]["references"]
            if len(references) != 1:
                raise FlowError(project_media.REFERENCE_REQUIRED)
            kind, value = references[0]
            if kind == "asset":
                project_media.reviewed_image(controller, flow_host.library(), value)
            elif kind == "run":
                upstream = next(item for item in run_plan["lines"] if item["node"] == value)
                upstream["review_required"] = True
            else:
                raise FlowError(project_media.REFERENCE_REQUIRED)
        if choice.get("mcp"):
            from . import mcp_sessions, tripo_mcp
            if line["action"] == "GENERATE":
                tripo_mcp.require_tools(mcp_sessions.cached_tools(connection), line["approval"]["references"])
            line["credit_each"] = project_media.MCP_CREDITS
            line["price_each"] = None
        else:
            line["price_each"] = flow_prices.price(line)
        line["account"] += project_media.NOTE
    if settings:
        run_plan["digest"] = _hash([run_plan["digest"], [(l["node"], l["options"], l["price_each"], l.get("credit_each")) for l in lines]])


def _estimate(flow, states, controller, *, tree=None):
    run_plan = plan(flow, states, price=flow_prices.price)
    try:
        _project_plan(controller, run_plan, states, tree=tree)
    except RefusalError as error:
        return {"error": str(error)}
    selection = select(run_plan, flow, stops={})
    lines = selection["now"] + selection["later"]
    estimate = flow_prices.describe(selection["total"] + selection["later_total"],
                                    selection["unknown_prices"] + selection["later_unknown"],
                                    flow_prices.prices_as_of(lines), lines)
    return {"paid_generations": sum(line["count"] for line in lines), "estimate": estimate,
            "first_card": selection["count"]}


def precondition(window, name, arguments, *, controller=None):
    args = validate_flow_tool(name, arguments)
    if name == "angelo_flow_inspect":
        return None
    tree = _tree(args["flow"], required=name != "angelo_flow_build")
    current = _check_revision(tree, args.get("expected_revision"))
    if name == "angelo_flow_build":
        # Refuse an invalid edit before approval; saved recipes count, as execute copies them in.
        apply_edit(flow_tree.tree_flow(tree) if tree else {}, args, flow_steps.recipe_interfaces())
        return current
    if name == "angelo_flow_choose":
        state = flow_host.refresh(tree, model_options=project_media.flow_options(folder_rules.snapshot(controller)))["states"].get(args["node"]) or {}
        if args["asset_id"] not in state.get("outputs", []):
            raise FlowError(f"That asset isn't a current output of '{args['node']}'; inspect the flow")
        project_media.choose(controller, flow_host.library(), args["asset_id"])
        return current, args["asset_id"]
    from .flow_ui import build_plan
    flow, run_plan = build_plan(tree, window, args["scope"], args.get("node"), controller=controller)
    review = FlowReview(tree.name, flow, run_plan,
                        flow_host.binding_scopes([l for l in run_plan["lines"] if l["action"] == "GENERATE"]))
    check_selection(review.selection())
    return review


def usage_label(review):
    accounts = sorted({line["account"] for line in review.plan["lines"] if line["action"] == "GENERATE"})
    return " + ".join(accounts) + " · API billing"


def _run_timeout(lines):
    from .studio_generation import StudioJobs
    depth, nodes = {}, {line["node"]: line for line in lines}
    def level(name):
        if name not in depth:
            depth[name] = 1 + max((level(u) for u in nodes[name]["depends_on"] if u in nodes), default=0)
        return depth[name]
    waves, used = {}, {}
    for line in lines:
        stage = level(line["node"])
        if used.get(stage, 0) + line["count"] > StudioJobs.MAX_JOBS:
            used[stage] = 0
        if not used.get(stage):
            waves[stage] = waves.get(stage, 0) + 1
        used[stage] = used.get(stage, 0) + line["count"]
    return min(MAX_RUN_SECONDS, 300 + RUN_STEP_SECONDS * max(1, sum(waves.values())))


def execute(controller, window, name, arguments):
    args = validate_flow_tool(name, arguments)
    if name == "angelo_flow_inspect":
        return _inspect(args.get("flow"), controller)
    if name == "angelo_flow_build":
        tree = _tree(args["flow"], required=False)
        _check_revision(tree, args["expected_revision"])
        imported = [flow_steps.import_recipe(name).name for name in flow_steps.missing_recipes(args)]
        flow = apply_edit(flow_tree.tree_flow(tree) if tree else {}, args, flow_steps.recipe_interfaces())
        created = tree is None
        if created:
            tree = bpy.data.node_groups.new(args["flow"], flow_nodes.TREE)
            if tree.name != args["flow"]:
                bpy.data.node_groups.remove(tree)
                raise FlowError("Angelo couldn't use that flow name; choose another")
        flow_tree.write_flow(tree, flow)
        entry = flow_host.refresh(tree, model_options=project_media.flow_options(folder_rules.snapshot(controller)))
        result = {"flow": tree.name, "revision": revision(entry["definition"]), "created": created,
                  "nodes": _compact_states(entry["flow"], entry["states"]), "generated": 0, "blender_undoable": True}
        if created:
            result["note"] = "The user can open it in a Node Editor set to Generation Flow"
        if imported:
            result["recipes_copied_into_file"] = imported
        return result
    tree = _tree(args["flow"])
    if name == "angelo_flow_choose":
        _check_revision(tree, args["expected_revision"])
        from .flow_ui import choose
        project_media.choose(controller, flow_host.library(), args["asset_id"])
        choose(tree, args["node"], args["asset_id"])
        entry = flow_host.refresh(tree, model_options=project_media.flow_options(folder_rules.snapshot(controller)))
        return {"flow": tree.name, "revision": revision(entry["definition"]), "node": args["node"], "chosen": args["asset_id"],
                "nodes": _compact_states(entry["flow"], entry["states"]), "generated": 0, "blender_undoable": True}
    # angelo_flow_run: the controller re-checked this precondition after approval.
    call = getattr(controller, "executing_call", None)
    review = getattr(call, "precondition", None)
    if call is None or not isinstance(review, FlowReview) or call.name != name:
        raise FlowError("A flow run needs the approval card from this chat; nothing ran")
    selection = review.selection(getattr(call, "flow_selection", None))
    check_selection(selection)
    run = flow_host.start_run(tree, selection, owner="chat:" + call.id, scopes=review.scopes, controller=controller)
    return FlowPending(run, _run_timeout(selection["now"]))


def _inspect(name, controller=None):
    if not name:
        flows = []
        for tree in flow_host.flow_trees()[:50]:
            entry = flow_host.refresh(tree, model_options=project_media.flow_options(folder_rules.snapshot(controller)))
            definition = entry["definition"]
            item = {"flow": tree.name, "revision": revision(definition) if definition else None,
                    "nodes": len(definition["nodes"]) if definition else 0,
                    "running": bool(flow_host.active_runs(tree.name)), "error": entry["error"]}
            interface = flow_tree.recipe_interface(tree)
            if interface:
                item["recipe"] = interface
            flows.append(item)
        result = {"flows": flows}
        in_file = {tree.name for tree in flow_host.flow_trees()}
        saved = sorted((n, i) for n, i in flow_steps.saved_interfaces().items() if n not in in_file)
        if saved:
            result["saved_recipes"] = [dict(interface, name=n) for n, interface in saved[:50]]
        return result
    tree = _tree(name)
    entry = flow_host.refresh(tree, model_options=project_media.flow_options(folder_rules.snapshot(controller)))
    if entry["error"]:
        return {"flow": tree.name, "error": entry["error"]}
    flow, definition = entry["flow"], entry["definition"]
    compact = dict(zip((n["id"] for n in flow["nodes"]), _compact_states(flow, entry["states"])))
    nodes = []
    for node in definition["nodes"]:
        fields = {k: v for k, v in node.items() if k not in {"id", "type", "location", "chosen"}}
        if node["type"] != "SUBFLOW" or node["id"] in compact:  # A Subflow left unexpanded has a problem.
            nodes.append(dict(compact[node["id"]], fields=fields))
            continue
        summary = entry["subflows"].get(node["id"]) or {}
        steps = [{k: v for k, v in step.items() if k != "in"} for step in compact.values() if step.get("in") == node["id"]]
        nodes.append({"id": node["id"], "type": "SUBFLOW", "state": summary.get("state"), "fields": fields,
                      "steps": steps, **({"reason": summary["reason"]} if summary.get("reason") else {})})
    result = {"flow": tree.name, "revision": revision(definition), "nodes": nodes,
              "links": [f"{l['from']} -> {l['to']}.{l['input']}" for l in definition["links"]],
              "running": [run.id for run in flow_host.active_runs(tree.name)],
              "cost": _estimate(flow, entry["states"], controller, tree=tree)}
    if definition.get("recipe"):
        result["recipe"] = definition["recipe"]
    return result
