"""System archives merge per-account data without replacing target policies."""
import json
import uuid
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import Base
from app.models.access import InstanceAccessSetting
from app.models.administration import InstanceFeaturePolicy, SystemSkill
from app.models.auth import AuthPrincipal
from app.models.content_cleanup import ContentCleanupRule, ContentCleanupRuleGrant, ContentCleanupRulePublication, ContentCleanupRulePreference, ContentCleanupRuleRevision
from app.models.import_profile import ImportProfile, ImportProfileGrant, ImportProfilePublication, ImportProfileRevision
from app.models.user import User
from app.models.user_preference import UserPreference
from app.models.user_skill import UserSkill, UserSkillSelection
from app.services.auth import hash_password
from app.services.content_cleanup import ensure_builtin_rules
from app.services.exporting.system_archive import SystemArchiveError, create_system_archive, restore_system_archive
from app.services.exporting.system_archive_preflight import inspect_system_archive, open_system_archive
from app.services.exporting.system_archive_user_view import SystemArchiveUserView
from app.services.system_skills import create_system_skill, ensure_bundled_system_skills
from test_personal_archive import seed_personal_data
from test_personal_restore import repack
from test_system_archive_integrity import archive_db  # noqa: F401


def configuration_source(db, *, active_admin_skill=False):
    users, _, job = seed_personal_data(db)
    users[1].role = "ADMIN"
    if active_admin_skill:
        db.query(UserSkill).filter_by(subject_key=str(users[1].id)).one().status = "ACTIVE"
    # The personal-scope fixture deliberately corrupts an unheld revision. A
    # system backup validates every revision, including unheld historical ones.
    revisions = db.query(ImportProfileRevision).order_by(ImportProfileRevision.revision).all()
    revisions[1].mapping_spec = revisions[0].mapping_spec
    profile = db.get(ImportProfile, revisions[0].profile_id)
    db.add(ImportProfilePublication(profile_id=profile.id, revision_id=revisions[0].id, name="Synthetic published format", published_by_user_id=users[1].id))
    rule_revision = db.query(ContentCleanupRuleRevision).join(ContentCleanupRule).filter(ContentCleanupRule.kind == "USER_LITERAL").order_by(ContentCleanupRuleRevision.revision).first()
    db.add(ContentCleanupRulePublication(rule_id=rule_revision.rule_id, revision_id=rule_revision.id,
        name="Synthetic withdrawn rule", published_by_user_id=users[1].id, withdrawn_at=users[1].created_at))
    db.add(InstanceFeaturePolicy(id=1, allow_share_links=False, maximum_import_size_mb=64,
        maximum_merge_message_count=1, updated_by_user_id=users[1].id))
    db.add(InstanceAccessSetting(id=1, registration_mode="INVITE_ONLY", require_admin_approval=True,
        password_reset_enabled=False, updated_by_user_id=users[1].id))
    ensure_bundled_system_skills(db)
    create_system_skill(db, actor_user_id=users[1].id, category="EXPORT_CONTEXT", locale="en",
        name="Synthetic system Skill", content="Synthetic system guidance", default_enabled=True)
    db.commit()
    artifact = create_system_archive(db, job_id=job.id, include_archived=True)
    db.commit()
    return Path(artifact.storage_uri), users


def bootstrap_target(db):
    root = db.query(User).filter_by(role="ADMIN").first()
    if root is None:
        root = User(role="ADMIN", normalized_email="target-admin@example.test")
        db.add(root); db.flush()
    principal = db.get(AuthPrincipal, "owner")
    if principal is None:
        principal = AuthPrincipal(id="owner", user_id=root.id, password_hash=hash_password("Synthetic destination password"))
        db.add(principal)
    preference = db.get(UserPreference, str(root.id))
    if preference is None:
        preference = UserPreference(subject_key=str(root.id))
        db.add(preference)
    preference.theme_mode, preference.field_revisions = "dark", {"theme_mode": 7}
    ensure_builtin_rules(db)
    ensure_bundled_system_skills(db)
    db.commit()
    return root.id, principal.password_hash


@pytest.fixture
def configuration_target(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'configuration-target.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db
    engine.dispose()


def assert_account_view_excludes_unheld_shared_history(path, source_user_id):
    with open_system_archive(path) as archive:
        view = SystemArchiveUserView(archive, str(source_user_id), archive.content_digest)
        profile_revisions = list(view.rows("profile_revisions"))
        rule_revisions = list(view.rows("rule_revisions"))

    assert len(profile_revisions) == 1
    assert "OTHER_ACCOUNT_MAPPING" not in json.dumps(profile_revisions)
    assert any(row.get("match_value") == "<synthetic-noise>" for row in rule_revisions)
    assert all(row.get("match_value") != "OTHER_ACCOUNT_RULE" for row in rule_revisions)


def assert_restored_configuration(db, source_users, root_id, original_hash, held_profile_revision_id):
    owner = db.query(User).filter_by(normalized_email=source_users[0].normalized_email).one()
    assert owner.id != source_users[0].id
    assert db.get(AuthPrincipal, "owner").password_hash == original_hash
    assert db.get(UserPreference, str(owner.id)).theme_mode == "dark"
    root_preference = db.get(UserPreference, str(root_id))
    assert root_preference.theme_mode == "dark" and root_preference.field_revisions["theme_mode"] == 7
    assert {row.user_id for row in db.query(ImportProfileGrant)} == {owner.id, root_id}
    profile_revisions = db.query(ImportProfileRevision).order_by(ImportProfileRevision.revision).all()
    assert len(profile_revisions) == 2
    grants = db.query(ImportProfileGrant).all()
    assert {row.revision_id for row in grants} == {held_profile_revision_id}
    # Public/global publication state is target-owned; importing personal
    # profiles does not silently republish source configuration.
    assert db.query(ImportProfilePublication).count() == 0
    assert db.query(ImportProfile).one().owner_user_id == root_id
    rule_revisions = (
        db.query(ContentCleanupRuleRevision)
        .join(ContentCleanupRule)
        .filter(ContentCleanupRule.kind == "USER_LITERAL")
        .order_by(ContentCleanupRuleRevision.revision)
        .all()
    )
    assert len(rule_revisions) == 2
    rule_grant = db.query(ContentCleanupRuleGrant).one()
    assert rule_grant.user_id == owner.id and rule_grant.revision_id == rule_revisions[0].id
    assert db.query(ContentCleanupRulePublication).count() == 0
    assert all(row.user_id == owner.id and not row.enabled for row in db.query(ContentCleanupRulePreference))
    assert {row.subject_key for row in db.query(UserSkill)} == {str(owner.id), str(root_id)}
    assert all(db.get(UserSkill, row.skill_id).subject_key == row.subject_key for row in db.query(UserSkillSelection))
    system_default = db.query(SystemSkill).filter_by(
        category="EXPORT_CONTEXT", locale="en", default_enabled=True,
    ).one()
    assert system_default.source_kind == "BUNDLED" and system_default.bundled_key
    imported = db.query(SystemSkill).filter_by(name="Synthetic system Skill").one()
    assert imported.content == "Synthetic system guidance"
    assert imported.created_by_user_id == root_id and not imported.default_enabled
    # The restore may materialize the destination's code-defined quota
    # defaults while checking per-user collection capacity, but never imports
    # the source system's explicit 64 MiB policy over that destination.
    target_policy = db.get(InstanceFeaturePolicy, 1)
    assert target_policy is not None
    assert target_policy.maximum_import_size_mb == get_settings().max_import_file_size_mb
    assert db.get(InstanceAccessSetting, 1) is None
    assert db.get(User, source_users[0].id) is None


def test_system_configuration_round_trip(archive_db, configuration_target, tmp_path, monkeypatch):
    path, users = configuration_source(archive_db, active_admin_skill=True)
    assert_account_view_excludes_unheld_shared_history(path, users[0].id)
    held_profile_revision_id = (
        archive_db.query(ImportProfileRevision)
        .order_by(ImportProfileRevision.revision)
        .first()
        .id
    )
    preview = inspect_system_archive(path)
    assert preview["configuration_included"] and preview["counts"]["profile_grants"] == 2
    root, original_hash = bootstrap_target(configuration_target)
    monkeypatch.setattr(get_settings(), "asset_storage_dir", str(tmp_path / "target-assets"))
    result = restore_system_archive(configuration_target, path, target_root_id=root,
                                    system_configuration_choice="merge_non_conflicting")
    configuration_target.commit()
    assert result["system_skills_added"] == 1
    assert result["preferences_pending_choice"] == 1
    assert_restored_configuration(
        configuration_target, users, root, original_hash, held_profile_revision_id,
    )
    assert_mapped_skill_choice(configuration_target, root)


def assert_mapped_skill_choice(db, root):
    from app.models.archive_restore import ArchivePreferenceAdoption
    from app.services.preferences import (
        ArchivePreferenceAdoptionError, preference_read, resolve_archive_preference_adoption,
    )

    subject = str(root)
    rows = db.query(UserSkillSelection).filter_by(subject_key=subject)
    assert rows.count() == 0
    skill = db.query(UserSkill).filter_by(subject_key=subject).one()
    pending = preference_read(db.get(UserPreference, subject), db).archive_preference_adoptions
    assert len(pending) == 2
    choice = next(c for c in pending if c.skill_category == "EXPORT_CONTEXT")
    assert choice.skill_names == {"en": skill.name, "zh-CN": skill.name}
    assert str(skill.id) not in choice.model_dump_json() and skill.content not in choice.model_dump_json()

    def decide(decision="adopt_skill", owner=subject):
        return resolve_archive_preference_adoption(db, subject_key=owner, adoption_id=choice.id, decision=decision)

    with pytest.raises(ArchivePreferenceAdoptionError) as foreign:
        decide(owner=str(uuid.uuid4()))
    assert foreign.value.status_code == 404
    with pytest.raises(ArchivePreferenceAdoptionError):
        decide("adopt")
    policy = db.get(InstanceFeaturePolicy, 1)
    policy.allow_user_skills = False
    db.flush()
    with pytest.raises(ArchivePreferenceAdoptionError) as disabled:
        decide()
    assert disabled.value.status_code == 403
    policy.allow_user_skills = True
    skill.status = "DISABLED"
    db.flush()
    with pytest.raises(ArchivePreferenceAdoptionError):
        decide()
    skill.status = "ACTIVE"
    original = skill.content_digest
    skill.content_digest = "a" * 64
    db.flush()
    with pytest.raises(ArchivePreferenceAdoptionError):
        decide()
    assert rows.count() == 0 and db.get(ArchivePreferenceAdoption, choice.id).status == "PENDING"
    skill.content_digest = original
    db.flush()
    assert decide().theme_mode == "dark"
    assert {r.locale: r.skill_id for r in rows} == {"en": skill.id, "zh-CN": skill.id}
    db.rollback()
    assert rows.count() == 0
    assert decide().theme_mode == "dark"
    db.commit()
    assert db.get(ArchivePreferenceAdoption, choice.id).preference_payload == {}
    assert len(preference_read(db.get(UserPreference, subject), db).archive_preference_adoptions) == 1
    rows.update({"skill_id": None})
    db.commit()
    decide()
    assert all(row.skill_id is None for row in rows)
    with pytest.raises(ArchivePreferenceAdoptionError):
        decide("keep")


@pytest.mark.parametrize("fault", ["grant_owner", "publication", "skill_checksum", "skill_owner", "policy", "credentials", "alias_cycle"])
def test_configuration_preflight_rejects_corruption_without_writes(archive_db, configuration_target, tmp_path, fault):
    path, _ = configuration_source(archive_db)
    root, _ = bootstrap_target(configuration_target)
    def damage(files, manifest):
        table = {"grant_owner": "profile_grants", "publication": "profile_publications", "skill_checksum": "system_skills",
                 "policy": "feature_policy", "credentials": "users", "alias_cycle": "profile_aliases", "skill_owner": "skill_selections"}[fault]
        key = f"data/{table}.jsonl"
        rows = [json.loads(line) for line in files[key].splitlines()]
        if fault == "grant_owner": rows[0]["user_id"] = str(uuid.uuid4())
        if fault == "publication": rows[0]["revision_id"] = str(uuid.uuid4())
        if fault == "skill_checksum":
            row = next(row for row in rows if row["content"])
            row["content"] = "Same-size tampering"
        if fault == "policy": rows[0]["maximum_import_size_mb"] = -1
        if fault == "skill_owner": rows[0]["skill_id"] = rows[1]["skill_id"]
        if fault == "credentials": rows[0]["password_hash"] = "synthetic-credential-must-be-rejected"
        if fault == "alias_cycle":
            profile = json.loads(files["data/profiles.jsonl"].splitlines()[0])["id"]
            rows = [{"old_profile_id": profile, "canonical_profile_id": profile}]
        files[key] = b"".join((json.dumps(row) + "\n").encode() for row in rows)
    invalid = repack(path, tmp_path / "invalid-configuration.cr", damage)
    with pytest.raises(SystemArchiveError):
        restore_system_archive(configuration_target, invalid, target_root_id=root)
    configuration_target.rollback()
    assert configuration_target.query(User).count() == 1
    assert configuration_target.query(ImportProfile).count() == 0
    assert configuration_target.query(UserSkill).count() == 0


@pytest.mark.parametrize("occupied", ["profile", "skill"])
def test_system_restore_preserves_existing_custom_configuration(archive_db, configuration_target, occupied):
    path, _ = configuration_source(archive_db)
    root, _ = bootstrap_target(configuration_target)
    if occupied == "profile":
        configuration_target.add(ImportProfile(name="Keep this format", source_mode="JSON", owner_user_id=root))
    else:
        create_system_skill(configuration_target, actor_user_id=root, category="EXPORT_CONTEXT", locale="en",
                            name="Keep this Skill", content="Existing synthetic guidance", default_enabled=True)
    configuration_target.commit()
    restored = restore_system_archive(configuration_target, path, target_root_id=root,
                                       system_configuration_choice="merge_non_conflicting")
    configuration_target.commit()
    assert restored["conversations"] > 0
    assert configuration_target.query(User).count() == 2
    if occupied == "profile":
        assert configuration_target.query(ImportProfile).filter_by(name="Keep this format").one()
    else:
        assert configuration_target.query(SystemSkill).filter_by(content="Existing synthetic guidance").one()


def test_system_restore_keeps_target_access_policy_when_archive_requires_mail(archive_db, configuration_target, tmp_path, monkeypatch):
    path, _ = configuration_source(archive_db)
    root, _ = bootstrap_target(configuration_target)
    def enable_mail(files, _manifest):
        row = json.loads(files["data/access_policy.jsonl"].splitlines()[0])
        row["email_verification_enabled"] = True
        files["data/access_policy.jsonl"] = (json.dumps(row) + "\n").encode()
    enabled = repack(path, tmp_path / "requires-mail.cr", enable_mail)
    monkeypatch.setattr(get_settings(), "smtp_host", None)
    monkeypatch.setattr(get_settings(), "smtp_from_address", None)
    assert inspect_system_archive(enabled)["configuration_included"]
    restore_system_archive(configuration_target, enabled, target_root_id=root)
    configuration_target.commit()
    assert configuration_target.query(User).count() == 2
    assert configuration_target.query(InstanceAccessSetting).count() == 0


def test_older_v5_system_archive_is_rejected(archive_db, configuration_target, tmp_path):
    path, _ = configuration_source(archive_db)
    from app.services.exporting.system_archive_configuration import CONFIGURATION_MODELS
    legacy = tmp_path / "identity-only-v5.cr"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(legacy, "w") as target:
        manifest = json.loads(source.read("manifest.json"))
        manifest.pop("configuration_version")
        manifest.pop("skill_bundle_version", None)
        manifest.pop("support_requests_version", None)
        removed = {f"data/{name}.jsonl" for name in CONFIGURATION_MODELS}
        manifest["canonical_entries"] = [row for row in manifest["canonical_entries"] if row["path"] not in removed]
        for name in source.namelist():
            if name != "manifest.json" and name not in removed:
                target.writestr(name, source.read(name))
        target.writestr("manifest.json", json.dumps(manifest))
    with pytest.raises(SystemArchiveError, match="Unsupported system archive"):
        inspect_system_archive(legacy)
