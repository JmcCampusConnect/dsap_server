"""Management command to migrate request media folders from ID to request_number."""

from __future__ import annotations

import hashlib
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.documents.models import Document
from apps.documents.services import delete_stored_file, get_request_media_folder


class Command(BaseCommand):
    """Relocate request documents from requests/<id>/ to requests/<request_number>/."""

    help = (
        "Relocate request documents from ID-based folders (requests/<id>/...) "
        "to request_number-based folders (requests/<request_number>/...) and "
        "update Document.file_path."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be migrated without changing files or DB records.",
        )
        parser.add_argument(
            "--cleanup-empty-dirs",
            action="store_true",
            help="Remove empty legacy requests/<id>/ directories after migration.",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        cleanup_empty_dirs: bool = options["cleanup_empty_dirs"]

        stats = {
            "migrated": 0,
            "already_migrated": 0,
            "missing": 0,
            "skipped": 0,
            "errors": 0,
        }
        candidate_id_folders: set[str] = set()

        queryset = Document.objects.select_related("request_id").order_by("id")
        for doc in queryset.iterator():
            old_path = (doc.file_path or "").replace("\\", "/")
            id_folder = str(doc.request_id_id)
            id_prefix = f"requests/{id_folder}/"

            try:
                target_folder = get_request_media_folder(doc.request_id)
            except ValueError as exc:
                stats["errors"] += 1
                self.stderr.write(
                    f"[ERROR] Document id={doc.pk}: invalid request_number ({exc})"
                )
                continue

            if target_folder == id_folder:
                stats["already_migrated"] += 1
                continue

            target_prefix = f"requests/{target_folder}/"
            if old_path.startswith(target_prefix):
                stats["already_migrated"] += 1
                candidate_id_folders.add(id_folder)
                continue

            if not old_path.startswith(id_prefix):
                stats["skipped"] += 1
                continue

            rel_name = old_path[len(id_prefix) :]
            if not rel_name:
                stats["skipped"] += 1
                continue

            target_path = f"{target_prefix}{rel_name}"

            if dry_run:
                if default_storage.exists(old_path) or default_storage.exists(target_path):
                    stats["migrated"] += 1
                    self.stdout.write(
                        f"[DRY-RUN] Document id={doc.pk}: {old_path} -> {target_path}"
                    )
                else:
                    stats["missing"] += 1
                    self.stderr.write(
                        f"[DRY-RUN MISSING] Document id={doc.pk}: {old_path}"
                    )
                continue

            try:
                outcome = self._migrate_single_document(doc.pk, id_prefix, target_path)
            except Exception as exc:
                stats["errors"] += 1
                self.stderr.write(f"[ERROR] Document id={doc.pk}: {exc}")
                continue

            stats[outcome] += 1
            if outcome == "migrated":
                candidate_id_folders.add(id_folder)
                self.stdout.write(
                    f"[MIGRATED] Document id={doc.pk}: {old_path} -> {target_path}"
                )
            elif outcome == "missing":
                self.stderr.write(
                    f"[MISSING] Document id={doc.pk}: source file not found at {old_path}"
                )

        if cleanup_empty_dirs and not dry_run:
            removed = self._cleanup_empty_id_dirs(candidate_id_folders)
            self.stdout.write(f"Removed {removed} empty legacy directory(s).")

        mode_label = "DRY-RUN " if dry_run else ""
        self.stdout.write(
            f"{mode_label}Summary: "
            f"migrated={stats['migrated']}, "
            f"already_migrated={stats['already_migrated']}, "
            f"missing={stats['missing']}, "
            f"skipped={stats['skipped']}, "
            f"errors={stats['errors']}"
        )

    def _migrate_single_document(
        self, doc_id: int, id_prefix: str, target_path: str
    ) -> str:
        """Copy file to target_path, update DB row atomically, then delete old file."""
        with transaction.atomic():
            doc = (
                Document.objects.select_for_update()
                .select_related("request_id")
                .get(pk=doc_id)
            )
            old_path = (doc.file_path or "").replace("\\", "/")
            if not old_path.startswith(id_prefix):
                return "already_migrated" if old_path == target_path else "skipped"

            if default_storage.exists(old_path):
                with default_storage.open(old_path, "rb") as src:
                    content = src.read()

                source_hash = hashlib.sha256(content).hexdigest()
                if doc.file_hash and source_hash != doc.file_hash:
                    raise ValueError(
                        f"Checksum mismatch for '{old_path}': expected {doc.file_hash}, got {source_hash}."
                    )

                final_path = self._ensure_target_file(target_path, content, source_hash)
                Document.objects.filter(pk=doc.pk).update(file_path=final_path)
                transaction.on_commit(lambda p=old_path: delete_stored_file(p))
                return "migrated"

            if default_storage.exists(target_path):
                with default_storage.open(target_path, "rb") as existing:
                    target_hash = hashlib.sha256(existing.read()).hexdigest()
                if doc.file_hash and target_hash != doc.file_hash:
                    raise ValueError(
                        f"Target '{target_path}' checksum mismatch and source '{old_path}' missing."
                    )
                Document.objects.filter(pk=doc.pk).update(file_path=target_path)
                return "migrated"

            return "missing"

    @staticmethod
    def _ensure_target_file(
        target_path: str, content: bytes, source_hash: str
    ) -> str:
        """Write target_path unless an identical file already exists there."""
        if default_storage.exists(target_path):
            with default_storage.open(target_path, "rb") as existing:
                existing_hash = hashlib.sha256(existing.read()).hexdigest()
            if existing_hash == source_hash:
                return target_path
            raise FileExistsError(
                f"Target path '{target_path}' already exists with different content."
            )

        saved_path = default_storage.save(target_path, ContentFile(content))
        if not default_storage.exists(saved_path):
            raise OSError(f"Failed to verify saved target file '{saved_path}'.")
        return saved_path

    @staticmethod
    def _cleanup_empty_id_dirs(id_folders: set[str]) -> int:
        """Remove empty legacy requests/<id>/ directories on local filesystem storage."""
        removed = 0
        for id_folder in sorted(id_folders):
            try:
                local_dir = Path(default_storage.path(f"requests/{id_folder}"))
            except (NotImplementedError, AttributeError):
                return removed
            if local_dir.is_dir() and not any(local_dir.iterdir()):
                local_dir.rmdir()
                removed += 1
        return removed
