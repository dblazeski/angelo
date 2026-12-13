# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact detailed Tripo Studio requests and their task, export and file evidence."""

import uuid

from . import mcp_media, mcp_media_args, project_media
from .fal_video import _write
from .refusal_codes import RefusalError
from .studio_generation import MAX_MODEL, checked_glb, load_references, task_identity
from .studio_http import GenerationCancelled, GenerationError, public_url
from .ui_text import n_


def require_tools(tools, references):
    name = "tripo_image_to_model" if references else "tripo_text_to_model"
    fields = {"image_key" if references else "prompt_text", "idempotency_key", *project_media.MCP_SETTINGS}
    needed = {name: fields, "tripo_get_model_task": {"task_id"}, "tripo_get_model_export": {"export_id"},
              "tripo_export_model": {"idempotency_key", "source_model_id", "format"}}
    if references:
        needed["tripo_create_image_upload_grant"] = {"content_type", "size_bytes"}
    for tool_name, args in needed.items():
        tool = mcp_media._tool_named(tools, tool_name)
        schema = tool.get("inputSchema", {}) if tool else {}
        if not args.issubset(schema.get("properties", {})) or set(schema.get("required", ())) - args:
            raise RefusalError(project_media.REQUIRED, code="UNSUPPORTED")
    tool = mcp_media._tool_named(tools, name)
    if mcp_media_args.fit_arguments(tool, project_media.MCP_SETTINGS) != project_media.MCP_SETTINGS:
        raise RefusalError(project_media.REQUIRED, code="UNSUPPORTED")
    return name


def _upload(client, references, transport, cancel, check):
    (data, mime), = load_references(references, transport, cancel=cancel)
    if check:
        check()
    response = client.call_tool("tripo_create_image_upload_grant", {"size_bytes": len(data), "content_type": mime},
                                cancel=cancel, timeout=30)
    grant = (response["structured"] or {}).get("upload_grant", {})
    headers = grant.get("required_headers")
    if not grant.get("object_key") or not grant.get("upload_url") or not isinstance(headers, dict):
        raise GenerationError("Tripo did not return an image upload grant")
    if any(k.lower() == "content-type" and v != mime for k, v in headers.items()):
        raise GenerationError("Tripo's upload grant requires a different image type")
    public_url(grant["upload_url"])
    if check:
        check()
    transport(grant["upload_url"], method="PUT", headers=headers, body=data, service=False, accept=(200, 201, 204))
    return grant["object_key"]


def generate(client, binding, model, prompt, references, directory, emit, cancel, transport, poll_interval, timeout, check):
    if binding.mode != "tripo_mcp" or not binding.verified or model != project_media.MODEL or len(references) > 1:
        raise GenerationError(project_media.REQUIRED)
    tools = client.list_tools()
    name = require_tools(tools, references)
    args = dict(project_media.MCP_SETTINGS, idempotency_key=str(uuid.uuid4()))
    if references:
        args["image_key"] = _upload(client, references, transport, cancel, check)
    else:
        args["prompt_text"] = prompt
    emit({"status": "submitting"})
    if check:
        check()
    if cancel.is_set():
        raise GenerationCancelled(n_("Stopped locally before submission"))
    response = client.call_tool(name, args, cancel=cancel, timeout=min(300, timeout))
    task = (response["structured"] or {}).get("task", {})
    tid = task_identity(task.get("task_id"))
    record = {"task_id": tid, "mode": binding.mode, "kind": "3D", "connection": binding.connection_id,
              "creation_tool": name, "idempotency_key": args["idempotency_key"],
              "settings": {key: args[key] for key in project_media.MCP_SETTINGS}}
    emit({"mcp_task": record, "task_id": tid, "status": "queued"})
    return follow(client, tools, binding, record, directory, emit, cancel, transport, poll_interval, timeout)


def follow(client, tools, binding, record, directory, emit, cancel, transport, poll_interval, timeout):
    if (binding.mode != "tripo_mcp" or binding.mode != record.get("mode") or record.get("connection") != binding.connection_id
            or record["settings"] != project_media.MCP_SETTINGS):
        raise GenerationError(project_media.MISMATCH)
    status = mcp_media._tool_named(tools, "tripo_get_model_task")
    if status is None:
        raise GenerationError(project_media.REQUIRED)

    def completed(identity):
        result = mcp_media._poll_task(client, tools, binding.service, "3D", "Tripo", identity, "", "", status, None,
                                      directory, emit, cancel, transport, poll_interval, timeout, stage_done=True)
        task = (result["structured"] or {}).get("task", {})
        if task.get("task_id") != identity or task.get("status") != "success":
            raise GenerationError(project_media.MISMATCH)
        return task

    tid = task_identity(record["task_id"])
    task = completed(tid)
    ids = task.get("model_ids")
    if (task.get("model_version") != record["settings"]["model_version"] or task.get("model_family") != "hd"
            or not isinstance(ids, list) or len(ids) != 1):
        raise GenerationError(project_media.MISMATCH)
    source = task_identity(ids[0])
    emit({"status": "finishing", "progress": 0})
    args = {"idempotency_key": str(uuid.uuid5(uuid.NAMESPACE_URL, tid + "/glb")), "source_model_id": source, "format": "glb"}
    response = client.call_tool("tripo_export_model", args, cancel=cancel, timeout=60)
    export_task = task_identity((response["structured"] or {}).get("task", {}).get("task_id"))
    eid = task_identity(completed(export_task).get("export_id"))
    result = client.call_tool("tripo_get_model_export", {"export_id": eid}, cancel=cancel, timeout=30)
    export = (result["structured"] or {}).get("export", {})
    if (export.get("source_model_id") != source or export.get("task_id") != export_task
            or export.get("export_id") != eid or export.get("format") != "glb" or not export.get("download_url")):
        raise GenerationError(project_media.MISMATCH)
    public_url(export["download_url"])
    emit({"status": "downloading", "progress": 0})
    data = checked_glb(mcp_media._fetch_media(transport, export["download_url"], MAX_MODEL))
    receipt = project_media.receipt(binding, record["settings"], tid, data)
    receipt.update(source_model_id=source, export_id=eid, export_task_id=export_task)
    _write(directory, "model.glb", data, tid)
    return {"status": "ready", "progress": 100, "files": ["model.glb"], "thumbnail": "", "generation_receipt": receipt}
