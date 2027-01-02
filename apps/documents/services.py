"""Document storage, path resolution, streaming response, and cleanup helpers."""

from __future__ import annotations

import logging
import mimetypes
import re
import uuid
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import FileResponse
from rest_framework import status
from rest_framework.response import Response

from apps.documents.models import Document

logger = logging.getLogger(__name__)

_REQUEST_PATH_PREFIX = "requests/"
_UNSAFE_FOLDER_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


def get_request_media_folder(request_obj) -> str:
    """Return a filesystem-safe folder name derived from ``request_number``."""
    raw_number = (getattr(request_obj, "request_number", None) or "").strip()
    if not raw_number:
        raise ValueError("Cannot build document storage path without request_number.")

    sanitized = _UNSAFE_FOLDER_CHARS_RE.sub("_", raw_number)
    while ".." in sanitized:
        sanitized = sanitized.replace("..", "_")
    sanitized = sanitized.strip("._")
    if not sanitized:
        raise ValueError(
            f"Request number {raw_number!r} produced an empty folder name."
        )
    return sanitized


def build_request_document_path(request_obj, original_filename: str) -> str:
    """Build a unique storage path under ``requests/{request_number}/``."""
    folder = get_request_media_folder(request_obj)
    extension = Path(original_filename or "").suffix.lower()
    return f"{_REQUEST_PATH_PREFIX}{folder}/{uuid.uuid4().hex}{extension}"


def save_request_document_file(
    request_obj, original_filename: str, content: bytes
) -> str:
    """Persist uploaded document bytes under ``requests/{request_number}/``."""
    stored_name = build_request_document_path(request_obj, original_filename)
    return default_storage.save(stored_name, ContentFile(content))


def _counterpart_storage_path(document: Document) -> str | None:
    """
    If ``document.file_path`` uses ``requests/<id>/...`` or
    ``requests/<request_number>/...``, return the alternate folder path so
    access/deletion continues working if DB and storage are out of sync.
    """
    stored_path = (document.file_path or "").replace("\\", "/")
    if not stored_path.startswith(_REQUEST_PATH_PREFIX):
        return None

    remainder = stored_path[len(_REQUEST_PATH_PREFIX) :]
    parts = remainder.split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None

    folder, relative_name = parts
    request_obj = getattr(document, "request_id", None)
    if request_obj is None:
        return None

    id_folder = str(request_obj.pk)
    try:
        request_number_folder = get_request_media_folder(request_obj)
    except ValueError:
        return None

    if request_number_folder == id_folder:
        return None

    if folder == id_folder:
        return f"{_REQUEST_PATH_PREFIX}{request_number_folder}/{relative_name}"
    if folder == request_number_folder:
        return f"{_REQUEST_PATH_PREFIX}{id_folder}/{relative_name}"
    return None


def resolve_document_storage_path(document: Document) -> str | None:
    """
    Resolve an existing storage path for ``document``.

    Checks ``document.file_path`` first (supporting both newly stored
    ``request_number`` paths and legacy ID-based paths), then falls back to
    its counterpart folder if the stored path is missing on storage.
    """
    stored_path = document.file_path
    if not stored_path:
        return None

    if default_storage.exists(stored_path):
        return stored_path

    fallback_path = _counterpart_storage_path(document)
    if fallback_path and default_storage.exists(fallback_path):
        logger.warning(
            "Document id=%s file missing at '%s'; serving fallback '%s'.",
            document.pk,
            stored_path,
            fallback_path,
        )
        return fallback_path

    return None


def delete_stored_file(path: str | None) -> None:
    """Best-effort physical file removal from ``default_storage``; never raises."""
    if not path:
        return
    try:
        default_storage.delete(path)
    except Exception:
        logger.exception("Failed to delete stored document file '%s'.", path)


def collect_document_storage_paths(document: Document) -> list[str]:
    """Return unique candidate storage paths associated with ``document``."""
    paths: list[str] = []
    if document.file_path:
        paths.append(document.file_path)
    counterpart = _counterpart_storage_path(document)
    if counterpart and counterpart not in paths:
        try:
            if default_storage.exists(counterpart):
                paths.append(counterpart)
        except Exception:
            logger.exception("Failed to inspect counterpart path '%s'.", counterpart)
    return paths


def delete_document_files(document: Document) -> None:
    """Best-effort removal of all storage files associated with ``document``."""
    for path in collect_document_storage_paths(document):
        delete_stored_file(path)


def build_document_file_response(request_obj, doc_id, *, as_attachment: bool):
    """Stream a request document inline or as an attachment with safe headers."""
    try:
        document = Document.objects.get(pk=doc_id, request_id=request_obj)
    except Document.DoesNotExist:
        return Response(
            {"detail": "Document not found for this request."},
            status=status.HTTP_404_NOT_FOUND,
        )

    # Attach the already-loaded request to avoid an extra query on fallback.
    document.request_id = request_obj
    storage_path = resolve_document_storage_path(document)
    if not storage_path:
        return Response(
            {"detail": "Document file is unavailable."},
            status=status.HTTP_404_NOT_FOUND,
        )

    try:
        file_obj = default_storage.open(storage_path, "rb")
    except FileNotFoundError:
        return Response(
            {"detail": "Document file is unavailable."},
            status=status.HTTP_404_NOT_FOUND,
        )

    filename = Path(storage_path).name
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    response = FileResponse(
        file_obj,
        as_attachment=as_attachment,
        filename=filename,
        content_type=content_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response
