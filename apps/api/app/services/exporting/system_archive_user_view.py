"""Account-scoped view over one validated system archive.

System archives contain the same portable account graph used by personal
archives, but interleaved across many owners. This view selects one source
account's graph without materializing the archive or changing the source ZIP.
"""
from __future__ import annotations

import hashlib

from sqlalchemy import inspect

from app.services.exporting.personal_archive import PERSONAL_TABLE_MODELS


def _owner(value):
    if value is None or value in {"owner", "local:default", "unowned"}:
        return "unowned"
    return str(value)


class SystemArchiveUserView:
    def __init__(self, archive, source_key: str, restore_digest: str):
        self.archive = archive.archive
        self.heartbeat = archive.heartbeat
        self.source = archive
        self.source_key = source_key
        self.content_digest = hashlib.sha256(
            f"system-archive-user-v1:{restore_digest}:{source_key}".encode("utf-8")
        ).hexdigest()
        self.table_models = {
            name: model for name, model in PERSONAL_TABLE_MODELS.items()
            if name in archive.table_models
        }
        # The validated system archive carries the same portable extensions.
        for name, model in archive.table_models.items():
            if name in {"user_features", "reading_baselines", "reading_baseline_messages",
                        "context_member_objects", "context_bindings", "continuation_revisions",
                        "continuation_states", "skill_bundle_revisions", "skill_bundle_members",
                        "skill_file_objects", "support_requests", "support_messages"}:
                self.table_models[name] = model
        self._selected: dict[str, set] = {name: set() for name in self.table_models}
        self.ids: dict[str, set] = {name: set() for name in self.table_models}
        self.parents = {name: {} for name in ("messages", "message_versions", "attachments", "annotations", "notebooks")}
        self._select_graph()
        self.counts = {name: len(self._selected[name]) for name in self.table_models}

    @staticmethod
    def _row_key(name, model, row):
        primary = [inspect(model).get_property_by_column(column).key for column in inspect(model).primary_key]
        key = row["id"] if "id" in row else row[primary[0]] if len(primary) == 1 else tuple(row[field] for field in primary)
        return key

    def _select(self, name, predicate):
        if name not in self.table_models:
            return set()
        model = self.table_models[name]
        selected = self._selected[name]
        for row in self.source.rows(name):
            if predicate(row):
                key = self._row_key(name, model, row)
                selected.add(key)
                self.ids[name].add(key)
                if name in self.parents:
                    self.parents[name][row["id"]] = (
                        row["message_id"] if name == "message_versions" else row["conversation_id"]
                    )
        return selected

    def _select_graph(self):
        source = self.source_key
        projects = self._select("projects", lambda row: _owner(row.get("owner_user_id")) == source)
        project_ids = {key for key in projects}
        conversations = self._select("conversations", lambda row: _owner(row.get("owner_user_id")) == source)
        conversation_ids = {key for key in conversations}
        messages = self._select("messages", lambda row: row.get("conversation_id") in conversation_ids)
        message_ids = {key for key in messages}
        versions = self._select("message_versions", lambda row: row.get("message_id") in message_ids)
        version_ids = {key for key in versions}
        attachments = self._select("attachments", lambda row: row.get("conversation_id") in conversation_ids)
        attachment_ids = {key for key in attachments}
        asset_ids = {
            row.get("asset_object_id") for row in self.source.rows("attachments")
            if row.get("id") in attachment_ids and row.get("asset_object_id")
        }

        self._select("project_conversations", lambda row:
                     row.get("project_id") in project_ids and row.get("conversation_id") in conversation_ids)
        self._select("attachment_occurrences", lambda row:
                     row.get("message_version_id") in version_ids and row.get("attachment_id") in attachment_ids)
        self._select("source_refs", lambda row: row.get("message_id") in message_ids)
        self._select("asset_objects", lambda row: row.get("id") in asset_ids)

        for name in ("annotations", "notebooks", "reading_positions"):
            self._select(name, lambda row: row.get("conversation_id") in conversation_ids
                         and _owner(row.get("subject_key")) == source)

        self._select("preferences", lambda row: _owner(row.get("subject_key")) == source)
        self._select("user_features", lambda row: _owner(row.get("subject_key")) == source)
        baseline_ids = self._select("reading_baselines", lambda row:
                                    _owner(row.get("subject_key")) == source
                                    and row.get("conversation_id") in conversation_ids)
        self._select("reading_baseline_messages", lambda row:
                     row.get("baseline_id") in baseline_ids and row.get("message_id") in message_ids)

        # Personal import formats and noise rules are selected through this
        # account's grants/preferences/exceptions, including shared revisions.
        profile_grants = self._select("profile_grants", lambda row: _owner(row.get("user_id")) == source)
        profile_grant_revisions = {
            row.get("revision_id") for row in self.source.rows("profile_grants")
            if self._row_key("profile_grants", self.table_models["profile_grants"], row) in profile_grants
        }
        profile_preferences = self._select("profile_preferences", lambda row: _owner(row.get("user_id")) == source)
        preferred_profile_ids = {
            row.get("profile_id") for row in self.source.rows("profile_preferences")
            if self._row_key("profile_preferences", self.table_models["profile_preferences"], row) in profile_preferences
        }
        # An account's own profiles must carry their full immutable revision
        # history even when the owner never granted a revision to themselves.
        # Revisions granted by another account remain scoped to that grantee.
        owned_profile_ids = {
            row["id"] for row in self.source.rows("profiles")
            if _owner(row.get("owner_user_id")) == source
        }
        profile_revisions = self._select("profile_revisions", lambda row:
                                         row.get("id") in profile_grant_revisions
                                         or row.get("profile_id") in owned_profile_ids)
        profile_ids = preferred_profile_ids | owned_profile_ids
        profile_ids.update(
            row.get("profile_id") for row in self.source.rows("profile_revisions")
            if self._row_key("profile_revisions", self.table_models["profile_revisions"], row) in profile_revisions
        )
        profile_aliases = self._select("profile_aliases", lambda row: row.get("old_profile_id") in profile_ids)
        profile_ids.update(
            row.get("canonical_profile_id") for row in self.source.rows("profile_aliases")
            if self._row_key("profile_aliases", self.table_models["profile_aliases"], row) in profile_aliases
        )
        self._select("profiles", lambda row: row.get("id") in profile_ids
                     or _owner(row.get("owner_user_id")) == source)

        rule_grants = self._select("rule_grants", lambda row: _owner(row.get("user_id")) == source)
        rule_grant_revisions = {
            row.get("revision_id") for row in self.source.rows("rule_grants")
            if self._row_key("rule_grants", self.table_models["rule_grants"], row) in rule_grants
        }
        rule_preferences = self._select("rule_preferences", lambda row: _owner(row.get("user_id")) == source)
        preferred_rule_ids = {
            row.get("rule_id") for row in self.source.rows("rule_preferences")
            if self._row_key("rule_preferences", self.table_models["rule_preferences"], row) in rule_preferences
        }
        preferred_rule_revisions = {
            row.get("current_revision_id") for row in self.source.rows("rule_preferences")
            if self._row_key("rule_preferences", self.table_models["rule_preferences"], row) in rule_preferences
            and row.get("current_revision_id")
        }
        # Preserve revision history for account-owned rules as well as the
        # revisions explicitly granted to this account. Do not expose another
        # owner's unheld history merely because a shared revision was granted.
        owned_rule_ids = {
            row["id"] for row in self.source.rows("rules")
            if _owner(row.get("owner_user_id")) == source
        }
        rule_exceptions = self._select("rule_exceptions", lambda row: _owner(row.get("owner_user_id")) == source)
        exception_revisions = {
            row.get("rule_revision_id") for row in self.source.rows("rule_exceptions")
            if self._row_key("rule_exceptions", self.table_models["rule_exceptions"], row) in rule_exceptions
        }
        builtin_rule_ids = {
            row["id"] for row in self.source.rows("rules")
            if row.get("id") in preferred_rule_ids and row.get("kind") == "BUILTIN"
        }
        rule_revisions = self._select("rule_revisions", lambda row:
                                      row.get("id") in rule_grant_revisions | exception_revisions
                                      or row.get("id") in preferred_rule_revisions
                                      or row.get("rule_id") in owned_rule_ids | builtin_rule_ids)
        rule_ids = preferred_rule_ids | owned_rule_ids
        rule_ids.update(
            row.get("rule_id") for row in self.source.rows("rule_revisions")
            if self._row_key("rule_revisions", self.table_models["rule_revisions"], row) in rule_revisions
        )
        rule_aliases = self._select("rule_aliases", lambda row: row.get("old_rule_id") in rule_ids)
        rule_ids.update(
            row.get("canonical_rule_id") for row in self.source.rows("rule_aliases")
            if self._row_key("rule_aliases", self.table_models["rule_aliases"], row) in rule_aliases
        )
        self._select("rules", lambda row: row.get("id") in rule_ids
                     or _owner(row.get("owner_user_id")) == source)

        skills = self._select("skills", lambda row: _owner(row.get("subject_key")) == source)
        skill_ids = {key for key in skills}
        self._select("skill_selections", lambda row: _owner(row.get("subject_key")) == source)
        bundle_revisions = self._select("skill_bundle_revisions", lambda row:
                                        row.get("user_skill_id") in skill_ids)
        bundle_revision_ids = {key for key in bundle_revisions}
        members = self._select("skill_bundle_members", lambda row:
                               row.get("revision_id") in bundle_revision_ids)
        object_hashes = {
            row.get("object_sha256") for row in self.source.rows("skill_bundle_members")
            if self._row_key("skill_bundle_members", self.table_models["skill_bundle_members"], row) in members
        }
        self._select("skill_file_objects", lambda row: row.get("sha256") in object_hashes)

        requests = self._select("support_requests", lambda row: _owner(row.get("owner_user_id")) == source)
        request_ids = {key for key in requests}
        self._select("support_messages", lambda row: row.get("request_id") in request_ids)

        context_revisions = self._select("continuation_revisions", lambda row:
                                         row.get("conversation_id") in conversation_ids)
        context_revision_ids = {key for key in context_revisions}
        context_states = self._select("continuation_states", lambda row:
                                      row.get("conversation_id") in conversation_ids)
        self._select("context_bindings", lambda row: row.get("conversation_id") in conversation_ids)
        context_hashes = set()
        for row in self.source.rows("continuation_revisions"):
            if self._row_key("continuation_revisions", self.table_models["continuation_revisions"], row) in context_revision_ids:
                context_hashes.update(value for value in (row.get("current_sha256"), row.get("index_sha256")) if value)
        self._select("context_member_objects", lambda row: row.get("sha256") in context_hashes)

        # A personal archive intentionally redacts another account's support
        # identity. Keep that boundary when viewing a system archive.

    def rows(self, name):
        if name not in self.table_models:
            return ()
        model = self.table_models[name]
        selected = self._selected[name]
        for row in self.source.rows(name):
            if self._row_key(name, model, row) not in selected:
                continue
            if name == "support_messages" and row.get("author_user_id") not in {None, self.source_key}:
                row = {**row, "author_user_id": None}
            yield row

    def preview(self):
        missing = {row["id"] for row in self.rows("asset_objects") if not row.get("archive_path")}
        unbacked = sum(not row.get("asset_object_id") for row in self.rows("attachments"))
        return {"counts": self.counts, "missing_assets": len(missing) + unbacked}
