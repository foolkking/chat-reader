"""Versioned archive extension for non-executable Skill members and history."""
from __future__ import annotations

import hashlib
import io
import json
import re
import uuid

from app.models.skill_bundle import SkillBundleMember, SkillBundleRevision
from app.services.exporting.system_archive import SystemArchiveError, _decode_payload
from app.services.processing_quotas import get_settings, processing_quota
from app.services.skill_bundles import Bundle, _object, _parse_bundle, encode_bundle

BUNDLE_TABLES = {"skill_file_objects", "skill_bundle_revisions", "skill_bundle_members"}
_CHUNK = 1024**2


def bundle_table_models(models, manifest):
    version = manifest.get("skill_bundle_version")
    if version is not None and (type(version) is not int or version != 1 or not BUNDLE_TABLES <= models.keys()):
        raise SystemArchiveError("Unsupported Skill archive extension.")
    return {name: model for name, model in models.items() if version is not None or name not in BUNDLE_TABLES}


def _read_object(archive, row, *, verify_only=False):
    info = archive.archive.getinfo(row["archive_path"])
    size = row["byte_size"]
    settings = get_settings()
    if (info.file_size != size or size < 0 or size > settings.bundle_max_object_bytes
            or size > processing_quota("skill_member_mb") * 1024**2):
        raise SystemArchiveError("Archived Skill member failed size validation.")
    if not verify_only and size > settings.upload_heavy_threshold_mb * 1024**2:
        from app.services.uploads import require_analysis_memory_headroom
        require_analysis_memory_headroom(size)
    buffer = None if verify_only else io.BytesIO()
    digest, received = hashlib.sha256(), 0
    with archive.archive.open(info) as source:
        while chunk := source.read(min(_CHUNK, size - received + 1)):
            received += len(chunk)
            if received > size:
                raise SystemArchiveError("Archived Skill member failed size validation.")
            digest.update(chunk)
            if buffer is not None:
                buffer.write(chunk)
            if archive.heartbeat:
                archive.heartbeat()
    if received != size or digest.hexdigest() != row["sha256"]:
        raise SystemArchiveError("Archived Skill member failed checksum or size validation.")
    return buffer.getvalue() if buffer is not None else None


def _validate_revision(archive, revision, members, objects):
    # Bundle.digest hashes the sorted (path, SHA-256) manifest. Object bytes
    # have already been checked once, including objects shared across paths.
    manifest = sorted(members.items())
    root = revision["root_name"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", root):
        raise SystemArchiveError("Unsafe Skill Bundle root.")
    canonical = json.dumps([root, manifest], separators=(",", ":")).encode()
    if hashlib.sha256(canonical).hexdigest() != revision["digest"]:
        raise SystemArchiveError("Archive Skill version failed integrity validation.")

    # Reuse the upload validator for the complete file tree and frontmatter.
    # Opaque members need only their paths here. Recompressing their contents
    # would inflate memory and impose a second, synthetic upload-size limit.
    text_paths = {"SKILL.md"}
    if revision["source_kind"] == "LEGACY_MARKDOWN":
        text_paths.add("references/legacy-instructions.md")
    if not text_paths <= members.keys():
        raise SystemArchiveError("Archive Skill version is missing its instruction file.")
    tree = dict.fromkeys(members, b"")
    for path in text_paths:
        obj = objects[members[path]]
        if obj["byte_size"] > processing_quota("skill_text_kib") * 1024:
            raise SystemArchiveError("Archived Skill text exceeds the configured quota.")
        tree[path] = _read_object(archive, obj)
    bundle = Bundle(root, tree, revision["source_kind"])
    encoded = encode_bundle(bundle)
    _parse_bundle(encoded, "archive.zip", max_upload=len(encoded))
    return bundle.content


def validate_bundle_archive(archive):
    skills = {("user", row["id"]): row for row in archive.rows("skills")}
    skills.update({("system", row["id"]): row for row in archive.rows("system_skills")})
    if "skill_bundle_revisions" not in archive.table_models:
        if any(row.get("bundle_revision", 0) or row.get("bundle_digest") for row in skills.values()):
            raise SystemArchiveError("Archive has Skill version pointers but no Bundle history.")
        return set()
    objects = {row["sha256"]: row for row in archive.rows("skill_file_objects")}
    for digest, row in objects.items():
        if (not re.fullmatch(r"[0-9a-f]{64}", digest)
                or row.get("archive_path") != f"skills/objects/{digest[:2]}/{digest}"):
            raise SystemArchiveError("Archive contains invalid Skill object metadata.")
    max_members = processing_quota("skill_members")
    max_expanded = processing_quota("skill_expanded_mb") * 1024**2
    members, expanded = {}, {}
    used = set()
    for row in archive.rows("skill_bundle_members"):
        revision_id, digest = row["revision_id"], row["object_sha256"]
        if digest not in objects:
            raise SystemArchiveError("Archive contains a missing Skill object.")
        entries = members.setdefault(revision_id, {})
        path = row["path"]
        # ZipInfo can truncate NUL or normalize backslashes on Windows.
        if not path or path.endswith("/") or "\x00" in path or "\\" in path or path in entries:
            raise SystemArchiveError("Unsafe Skill Bundle member path.")
        expanded[revision_id] = expanded.get(revision_id, 0) + objects[digest]["byte_size"]
        if len(entries) >= max_members or expanded[revision_id] > max_expanded:
            raise SystemArchiveError("Archive Skill version exceeds the configured resource limits.")
        entries[path] = digest
        used.add(digest)
    if used != set(objects):
        raise SystemArchiveError("Archive contains unreferenced or missing Skill objects.")
    for obj in objects.values():
        _read_object(archive, obj, verify_only=True)
        if archive.heartbeat:
            archive.heartbeat()
    revisions, seen = {}, set()
    for row in archive.rows("skill_bundle_revisions"):
        if bool(row.get("user_skill_id")) == bool(row.get("system_skill_id")):
            raise SystemArchiveError("Archive Skill revision requires exactly one owner.")
        owner = ("user", row["user_skill_id"]) if row.get("user_skill_id") else ("system", row["system_skill_id"])
        key = (*owner, row["revision"])
        if owner not in skills or row["revision"] < 1 or key in seen or row["source_kind"] not in {"BUNDLE", "LEGACY_MARKDOWN"}:
            raise SystemArchiveError("Archive contains invalid Skill version ownership.")
        seen.add(key)
        if expanded.get(row["id"]) != row["byte_size"]:
            raise SystemArchiveError("Archive Skill version failed size validation.")
        revision_members = members.pop(row["id"], None)
        if revision_members is None:
            raise SystemArchiveError("Archive Skill version has no members.")
        content = _validate_revision(archive, row, revision_members, objects)
        owner_skill = skills[owner]
        if owner_skill.get("bundle_revision", 0) == row["revision"] and content != owner_skill.get("content"):
            raise SystemArchiveError("Archive Skill current content does not match its revision.")
        revisions[key] = row
        if archive.heartbeat:
            archive.heartbeat()
    for owner, skill in skills.items():
        current = skill.get("bundle_revision", 0)
        if not current:
            if skill.get("bundle_digest"):
                raise SystemArchiveError("Archive Skill digest has no selected revision.")
            continue
        selected = revisions.get((*owner, current))
        if selected is None:
            raise SystemArchiveError("Archive Skill current content does not match its revision.")
        expected = selected["digest"] if selected["source_kind"] == "BUNDLE" else None
        if owner[0] == "user" and skill.get("bundle_digest") != expected:
            raise SystemArchiveError("Archive Skill identity does not match its Bundle.")
    return {row["archive_path"] for row in objects.values()}


def restore_bundle_history(db, archive, user_targets, *, system_targets=None, preserve_current=()):
    """Merge immutable history; remap revision numbers only where the target conflicts."""
    if "skill_bundle_revisions" not in archive.table_models:
        return
    from app.models.user_skill import UserSkill
    from app.models.administration import SystemSkill
    system_targets = system_targets or {}
    objects = {row["sha256"]: row for row in archive.rows("skill_file_objects")}
    members = {}
    for row in archive.rows("skill_bundle_members"):
        members.setdefault(row["revision_id"], []).append(row)
    current = {(False, row["id"]): row.get("bundle_revision", 0) for row in archive.rows("skills")}
    current.update({(True, row["id"]): row.get("bundle_revision", 0) for row in archive.rows("system_skills")})
    restored_objects = set()
    for raw in sorted(archive.rows("skill_bundle_revisions"), key=lambda row: row["revision"]):
        system = raw.get("system_skill_id") is not None
        source = raw["system_skill_id" if system else "user_skill_id"]
        target = (system_targets if system else user_targets)[source]
        model = SystemSkill if system else UserSkill
        item = db.get(model, target)
        column = SkillBundleRevision.system_skill_id if system else SkillBundleRevision.user_skill_id
        existing = db.query(SkillBundleRevision).filter(column == target, SkillBundleRevision.digest == raw["digest"],
                                                       SkillBundleRevision.source_kind == raw["source_kind"]).first()
        if existing is None:
            latest = db.query(SkillBundleRevision).filter(column == target).order_by(SkillBundleRevision.revision.desc()).first()
            number = max(raw["revision"], (latest.revision + 1) if latest else 1)
            values = _decode_payload(SkillBundleRevision, raw)
            values.update(id=uuid.uuid4(), user_skill_id=None if system else target,
                          system_skill_id=target if system else None, revision=number)
            existing = SkillBundleRevision(**values)
            db.add(existing)
            db.flush()
            for member in members[raw["id"]]:
                digest = member["object_sha256"]
                if digest not in restored_objects:
                    _object(db, _read_object(archive, objects[digest]))
                    restored_objects.add(digest)
                db.add(SkillBundleMember(revision_id=existing.id, path=member["path"], object_sha256=digest))
            db.flush()
        if current[(system, source)] == raw["revision"] and target not in preserve_current:
            item.bundle_revision = existing.revision
        if archive.heartbeat:
            archive.heartbeat()
    db.flush()
