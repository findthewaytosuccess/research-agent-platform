"""文献库 FastAPI routes."""

import base64
import json
import re
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import APIRouter
from fastapi.responses import Response

from ..web import artifact_path
from . import models
from .common import Workspace, file_responses, reply

router = APIRouter(tags=["文献库"])


@router.get("/api/library")
def library(
    server: Workspace,
    collection: str | None = None,
    q: str = "",
    folder_id: str | None = None,
    unfiled: bool = False,
):
    try:
        papers = server.library.list(
            collection=collection or None, query=q, folder_id=folder_id, unfiled=unfiled
        )
        from ..paper_access import build_access_options

        for paper in papers:
            if not paper.get("access_options") and paper.get("metadata_origin") == "publication_metadata":
                paper["access_options"] = build_access_options(paper, paper.get("oa_locations", []))
        catalog = server.library.folders.list()
        return reply(
            200, {"papers": papers, "collections": [f["path"] for f in catalog["folders"]], **catalog}
        )
    except ValueError as exc:
        return reply(400, {"error": str(exc)})


@router.get(
    "/api/library/fulltext/{paper_id}",
    response_class=Response,
    responses=file_responses("application/pdf", "text/plain"),
)
def fulltext(server: Workspace, paper_id: str):
    try:
        title, suffix, data = server.library.download_fulltext(paper_id)
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title)[:120].strip(" .") or "paper"
        return reply(
            200,
            data,
            "application/pdf" if suffix == "pdf" else "text/plain; charset=utf-8",
            attachment=name + "." + suffix,
        )
    except (ValueError, OSError) as exc:
        return reply(404, {"error": str(exc)})


@router.get("/api/library/folders")
def library_folders(server: Workspace):
    return server.library.folders.list()


@router.post("/api/library/folders", status_code=201)
def create_folder(server: Workspace, payload: models.CreateFolder):
    return server.library.folders.create(payload.name, payload.parent_id)


@router.post("/api/library/folders/{folder_id}/rename")
def rename_folder(server: Workspace, folder_id: str, payload: models.FolderName):
    return server.library.folders.rename(folder_id, payload.name)


@router.post("/api/library/folders/{folder_id}/delete")
def delete_empty_folder(server: Workspace, folder_id: str):
    server.library.folders.delete_empty(folder_id, has_chats=server.chat_store.has_project_chats)
    return {"deleted": folder_id}


@router.post("/api/library/folders/{folder_id}/members")
def change_memberships(server: Workspace, folder_id: str, payload: models.FolderMembership):
    return server.library.folders.membership(
        folder_id, payload.paper_ids, payload.operation, payload.source_id
    )


@router.post("/api/library/attach-pdf")
def attach_pdf(server: Workspace, payload: models.AttachPDF):
    value = payload.model_dump(exclude_unset=True)
    if set(value) != {"paper_id", "content"} or not isinstance(value["content"], str):
        raise ValueError("请选择一条文献和一个 PDF。")
    try:
        raw = base64.b64decode(value["content"], validate=True)
    except ValueError as exc:
        raise ValueError("PDF 上传内容无效。") from exc
    record = server.library.attach_pdf(value["paper_id"], raw)
    return reply(200, {"paper_id": record["id"], "access_level": record["access_level"]})


@router.post("/api/library/save-research")
def save_research(server: Workspace, payload: models.SaveResearch):
    value = payload.model_dump(exclude_unset=True)
    if not value["job_id"]:
        raise ValueError("请选择已完成的文献检索。")
    chat = server.chat_store.get(value["chat_id"])
    message = next(
        (
            m
            for m in (chat or {}).get("messages", [])
            if m.get("job_id") == value["job_id"]
            and m["role"] == "assistant"
            and m.get("status") == "completed"
        ),
        {},
    )
    link = next(
        (
            a["url"]
            for a in message.get("artifacts", [])
            if a["name"] == "documents.json" and a["url"].startswith("/artifacts/")
        ),
        None,
    )
    if not link:
        raise ValueError("本轮没有可归档的文献检索结果。")
    from ..library import MAX_BATCH_BYTES

    source = artifact_path(server.out, unquote(link.removeprefix("/artifacts/")))
    if source.name != "documents.json" or source.stat().st_size > MAX_BATCH_BYTES:
        raise ValueError("文献记录超出单次归档上限。")
    documents = json.loads(source.read_text(encoding="utf-8"))
    from ..papers import PROVIDERS

    papers = [p for p in documents if p.get("provider") in PROVIDERS]
    if not papers:
        raise ValueError("本轮只有本地资料，没有在线检索的论文。")
    result = server.library.ingest(papers, payload.collection, folder_id=payload.folder_id)
    return reply(200, {key: result[key] for key in ("added", "updated", "unchanged", "collection")})


@router.post("/api/library/update")
def update_paper(server: Workspace, payload: models.LibraryUpdate):
    value = payload.model_dump(exclude_unset=True)
    if "paper_id" not in value or set(value) - {
        "paper_id",
        "tags",
        "reading_status",
        "notes",
        "collection",
    }:
        raise ValueError("文献更新字段无效。")
    return reply(
        200, server.library.update(value["paper_id"], **{k: v for k, v in value.items() if k != "paper_id"})
    )


@router.post("/api/library/export")
def export_library(server: Workspace, payload: models.ExportLibrary):
    value = payload.model_dump(exclude_unset=True)
    result = server.library.export(
        server.out, value.get("collection") or None, folder_id=payload.folder_id, unfiled=payload.unfiled
    )
    exports = [
        {
            "name": Path(result[k]).name,
            "url": "/artifacts/"
            + quote(Path(result[k]).relative_to(server.out).as_posix(), safe="/")
            + "?download=1",
        }
        for k in ("bibtex", "markdown", "csv", "json")
    ]
    return reply(200, {"exports": exports, "count": result["count"]})
