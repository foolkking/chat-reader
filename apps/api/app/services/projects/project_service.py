import uuid
import hashlib
import json
from dataclasses import dataclass

from sqlalchemy import case, func, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.conversation import Conversation
from app.models.conversation_event import ConversationEvent
from app.services.conversation_revision import bump_offline_revision
from app.models.import_record import utc_now
from app.models.project import Project
from app.models.project_conversation import ProjectConversation
from app.models.recent_item import RecentItem
from app.models.user_preference import UserPreference
from app.services.navigation_order_lock import manual_append_step
from app.services.ownership import LEGACY_OWNERSHIP_SCOPE, LEGACY_OWNER_USER_ID, OwnershipScope, get_owned, owned_query

DEFAULT_PROJECT_NAME = "Inbox"
PLACEMENT_GAP = 1024


class ProjectServiceError(ValueError):
    pass


@dataclass(frozen=True)
class ProjectCounts:
    conversation_count: int
    pinned_count: int


@dataclass(frozen=True)
class ConversationPlacementResult:
    relation: ProjectConversation
    source_project_id: uuid.UUID | None
    target_project_id: uuid.UUID
    changed: bool


def ensure_default_project(
    db: Session,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> Project:
    project = owned_query(db, Project, ownership_scope).filter(Project.is_default.is_(True)).one_or_none()
    if project is not None:
        return project

    project = owned_query(db, Project, ownership_scope).filter(Project.name == DEFAULT_PROJECT_NAME).one_or_none()
    if project is not None:
        project.is_default = True
        project.is_archived = False
        project.archived_at = None
        db.flush()
        return project

    project = Project(
        id=uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        name=DEFAULT_PROJECT_NAME,
        description="Default inbox for committed conversations.",
        color="#0f172a",
        icon="inbox",
        is_default=True,
        sort_order=0,
    )
    try:
        # First login lists projects while first-create/import may initialize
        # the same Inbox. Roll back only this insert, preserving outer writes.
        with db.begin_nested():
            db.add(project)
            db.flush()
    except IntegrityError:
        winner = owned_query(db, Project, ownership_scope).filter(Project.is_default.is_(True)).one_or_none()
        if winner is None:
            raise
        return winner
    return project


def list_projects(
    db: Session,
    include_archived: bool = False,
    *,
    sort: str = "recent_read",
    direction: str = "desc",
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> list[Project]:
    ensure_default_project(db, ownership_scope)
    query = owned_query(db, Project, ownership_scope)
    if not include_archived:
        query = query.filter(Project.is_archived.is_(False))
    field = {
        "recent_read": Project.last_read_at,
        "updated": Project.updated_at,
        "created": Project.created_at,
        "title": func.lower(Project.name),
        "custom": Project.sort_order,
    }.get(sort)
    if sort == "conversation_count":
        field = (
            db.query(func.count(ProjectConversation.id))
            .join(Conversation, Conversation.id == ProjectConversation.conversation_id)
            .filter(
                ProjectConversation.project_id == Project.id,
                ownership_scope.predicate(Conversation),
                Conversation.deleted_at.is_(None),
                Conversation.status == "active",
            )
            .correlate(Project)
            .scalar_subquery()
        )
    assert field is not None
    ordered_field = field.asc() if direction == "asc" else field.desc()
    return query.order_by(
        Project.is_default.desc(),
        case((field.is_(None), 1), else_=0).asc(),
        ordered_field,
        Project.id.asc(),
    ).all()


def create_project(
    db: Session,
    *,
    name: str,
    description: str | None,
    color: str | None,
    icon: str | None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
    project_id: uuid.UUID | None = None,
) -> Project:
    from app.services.navigation_order_lock import lock_navigation_order
    lock_navigation_order(db.connection(), ownership_scope.owner_user_id)
    clean_name = name.strip()
    if owned_query(db, Project, ownership_scope).filter(Project.name == clean_name).first() is not None:
        raise ProjectServiceError("Project name already exists.")
    last_sort_order = (
        db.query(func.max(Project.sort_order))
        .filter(
            ownership_scope.predicate(Project),
            Project.is_default.is_(False),
            Project.is_archived.is_(False),
        )
        .scalar()
    )
    project = Project(
        id=project_id or uuid.uuid4(),
        owner_user_id=ownership_scope.owner_user_id,
        name=clean_name,
        description=description,
        color=color,
        icon=icon,
        sort_order=int(last_sort_order or 0) + PLACEMENT_GAP,
    )
    db.add(project)
    try:
        db.flush()
    except IntegrityError as exc:
        raise ProjectServiceError("Project name already exists.") from exc
    return project


def update_project(db: Session, project: Project, updates: dict) -> Project:
    if project.is_default and updates.get("is_archived") is True:
        raise ProjectServiceError("Default project cannot be archived.")

    if "name" in updates and updates["name"] is not None:
        duplicate = db.query(Project).filter(
            Project.owner_user_id == project.owner_user_id,
            Project.name == updates["name"],
            Project.id != project.id,
        ).first()
        if duplicate is not None:
            raise ProjectServiceError("Project name already exists.")

    for field in ("name", "sort_order"):
        if field in updates and updates[field] is not None:
            setattr(project, field, updates[field])
    # Omission keeps metadata; explicit null clears these nullable fields.
    for field in ("description", "color", "icon", "conversation_sort"):
        if field in updates:
            setattr(project, field, updates[field])
    if "conversation_sort" in updates:
        project.sort_revision += 1
    if "is_archived" in updates and updates["is_archived"] is not None:
        project.is_archived = updates["is_archived"]
        project.archived_at = utc_now() if project.is_archived else None
    project.updated_at = utc_now()
    if "name" in updates or "description" in updates or "is_archived" in updates:
        for relation in project.conversations:
            bump_offline_revision(relation.conversation)
    try:
        db.flush()
    except IntegrityError as exc:
        raise ProjectServiceError("Project name already exists.") from exc
    return project


def archive_project(db: Session, project: Project) -> Project:
    return update_project(db, project, {"is_archived": True})


def delete_archived_project(
    db: Session,
    project: Project,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> None:
    """Delete an archived project container without deleting its conversations."""
    from app.services.navigation_order_lock import lock_navigation_order
    lock_navigation_order(db.connection(), ownership_scope.owner_user_id)
    if project.is_default:
        raise ProjectServiceError("Default project cannot be deleted.")
    if not project.is_archived:
        raise ProjectServiceError("Project must be archived before deletion.")

    default_project = ensure_default_project(db, ownership_scope)
    relations = (
        db.query(ProjectConversation)
        .filter(ProjectConversation.project_id == project.id)
        .with_for_update()
        .order_by(ProjectConversation.sort_order.asc(), ProjectConversation.id.asc())
        .all()
    )
    next_order = _append_sort_order(db, default_project.id, False)
    unclassified_step = _manual_append_step(db, ownership_scope.owner_user_id, "unclassified")
    unclassified_edge = func.min if unclassified_step < 0 else func.max
    unclassified_order = (db.query(unclassified_edge(Conversation.unclassified_sort_order)).filter(
        ownership_scope.predicate(Conversation)).scalar() or 0) + unclassified_step
    project_step = _manual_append_step(db, default_project.owner_user_id, "project_default", default_project.conversation_sort)
    now = utc_now()
    for relation in relations:
        relation.project_id = default_project.id
        relation.sort_order = next_order
        relation.is_pinned = False
        relation.pinned_at = None
        relation.added_at = now
        relation.added_by = "project_delete"
        next_order += project_step

        conversation = relation.conversation
        conversation.unclassified_sort_order = unclassified_order
        unclassified_order += unclassified_step
        bump_offline_revision(conversation)
        conversation.updated_at = now
        recent = db.query(RecentItem).filter(RecentItem.conversation_id == conversation.id).one_or_none()
        if recent is not None:
            recent.project_id = None
        db.add(
            ConversationEvent(
                id=uuid.uuid4(),
                conversation_id=conversation.id,
                event_type="project_placement_changed",
                payload={
                    "source_project_id": str(project.id),
                    "target_project_id": None,
                    "target_section": "normal",
                    "sort_order": relation.sort_order,
                    "reason": "project_deleted",
                },
                created_by="user",
            )
        )

    db.query(RecentItem).filter(RecentItem.project_id == project.id).update(
        {RecentItem.project_id: None}, synchronize_session=False
    )
    db.flush()
    db.query(Project).filter(Project.id == project.id).delete(synchronize_session=False)
    db.flush()


def add_conversation_to_project(
    db: Session,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    added_by: str = "system",
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ProjectConversation:
    return move_conversation_to_project(
        db,
        conversation_id=conversation_id,
        project_id=project_id,
        added_by=added_by,
        ownership_scope=ownership_scope,
    )


def import_project_writer(db: Session, project_id: uuid.UUID, scope: OwnershipScope):
    """Append brand-new, private conversations in one atomic import transaction."""
    from app.services.navigation_order_lock import lock_navigation_order

    lock_navigation_order(db.connection(), scope.owner_user_id)
    project = owned_query(db, Project, scope).filter(Project.id == project_id).with_for_update().populate_existing().one_or_none()
    if project is None or project.is_archived:
        raise ProjectServiceError("Project not found.")
    transaction = db.get_transaction()
    position, step = _append_positions(db, project.id, False)

    def attach(conversation: Conversation) -> None:
        nonlocal position
        if (db.get_transaction() is not transaction or conversation.owner_user_id != scope.owner_user_id
                or conversation.status != "importing" or conversation.deleted_at is not None):
            raise ProjectServiceError("Conversation is not a new import for this project.")
        # An existing relation must fail the unique constraint, never be moved.
        db.add(ProjectConversation(
            project_id=project_id, conversation_id=conversation.id, added_by="system",
            sort_order=position, is_pinned=False,
        ))
        position += step

    return attach


def move_conversation_to_project(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    project_id: uuid.UUID | None,
    added_by: str = "user",
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ProjectConversation:
    from app.services.navigation_order_lock import lock_navigation_order
    lock_navigation_order(db.connection(), ownership_scope.owner_user_id)
    if project_id is None:
        project_id = ensure_default_project(db, ownership_scope).id
    project = get_owned(db, Project, project_id, ownership_scope)
    if project is None or project.is_archived:
        raise ProjectServiceError("Project not found.")
    conversation = get_owned(db, Conversation, conversation_id, ownership_scope)
    if conversation is None or conversation.deleted_at is not None:
        raise ProjectServiceError("Conversation not found.")

    current = (
        db.query(ProjectConversation)
        .filter(ProjectConversation.conversation_id == conversation_id)
        .one_or_none()
    )
    if current is not None and current.project_id == project_id:
        return current
    if conversation.status != "active":
        if added_by not in {"system", "archive"} or conversation.status not in {"importing", "processing"}:
            raise ProjectServiceError("Conversation not found or is not active.")
        if current is not None:
            current.project_id = project.id
            current.is_pinned = False
            current.pinned_at = None
            return current
        relation = ProjectConversation(
            id=uuid.uuid4(),
            project_id=project.id,
            conversation_id=conversation.id,
            added_by=added_by,
            sort_order=_append_sort_order(db, project.id, False),
            is_pinned=False,
        )
        db.add(relation)
        db.flush()
        return relation
    return place_conversation(
        db,
        conversation_id=conversation_id,
        target_project_id=None if project.is_default else project.id,
        target_section="normal",
        before_conversation_id=None,
        after_conversation_id=None,
        expected_offline_revision=None,
        added_by=added_by,
        ownership_scope=ownership_scope,
    ).relation


def place_conversation(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    target_project_id: uuid.UUID | None,
    target_section: str,
    before_conversation_id: uuid.UUID | None,
    after_conversation_id: uuid.UUID | None,
    expected_offline_revision: int | None,
    added_by: str = "user",
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ConversationPlacementResult:
    from app.services.navigation_order_lock import lock_navigation_order
    lock_navigation_order(db.connection(), ownership_scope.owner_user_id)
    conversation = (
        db.query(Conversation)
        .filter(ownership_scope.predicate(Conversation), Conversation.id == conversation_id)
        .with_for_update()
        .one_or_none()
    )
    if conversation is None or conversation.deleted_at is not None or conversation.status != "active":
        raise ProjectServiceError("Conversation not found or is not active.")
    if expected_offline_revision is not None and conversation.offline_revision != expected_offline_revision:
        raise ProjectServiceError("Conversation revision conflict.")
    if target_section not in {"pinned", "normal"}:
        raise ProjectServiceError("Invalid target section.")

    # An explicit destination must be eligible before Inbox initialization:
    # that repair can adopt and unarchive an old project named "Inbox".
    project = (
        get_owned(db, Project, target_project_id, ownership_scope)
        if target_project_id is not None else ensure_default_project(db, ownership_scope)
    )
    if project is None or project.is_archived:
        raise ProjectServiceError("Project not found.")
    if not project.is_default:
        ensure_default_project(db, ownership_scope)
    resolved_project_id = project.id

    relation = (
        db.query(ProjectConversation)
        .filter(ProjectConversation.conversation_id == conversation_id)
        .with_for_update()
        .one_or_none()
    )
    source_project_id = relation.project_id if relation is not None else None
    cross_project = source_project_id != resolved_project_id
    if cross_project and target_section == "pinned":
        raise ProjectServiceError("Cross-project moves must target the normal section.")
    desired_pinned = target_section == "pinned"

    if (
        relation is not None
        and not cross_project
        and not before_conversation_id
        and not after_conversation_id
    ):
        return ConversationPlacementResult(
            relation=relation,
            source_project_id=source_project_id,
            target_project_id=resolved_project_id,
            changed=False,
        )
    if relation is not None and not cross_project and relation.is_pinned != desired_pinned:
        raise ProjectServiceError("Pinned state must be changed with the pin action.")

    anchored = before_conversation_id is not None or after_conversation_id is not None
    if anchored:
        rank = _resolve_conversation_sort_order(
            db,
            project=project,
            is_pinned=conversation.is_global_pinned if project.is_default else desired_pinned,
            moving_conversation_id=conversation_id,
            before_conversation_id=before_conversation_id,
            after_conversation_id=after_conversation_id,
            ownership_scope=ownership_scope,
        )
    if project.is_default and anchored:
        # Inbox membership and unclassified navigation have distinct ordering columns.
        conversation.unclassified_sort_order = rank
    if not anchored or project.is_default:
        sort_order = _append_sort_order(db, resolved_project_id, desired_pinned)
    else:
        sort_order = rank
    if relation is None:
        relation = ProjectConversation(
            id=uuid.uuid4(),
            project_id=resolved_project_id,
            conversation_id=conversation_id,
            added_by=added_by,
            sort_order=sort_order,
            is_pinned=desired_pinned,
            pinned_at=utc_now() if desired_pinned else None,
        )
        db.add(relation)
    else:
        relation.project_id = resolved_project_id
        relation.sort_order = sort_order
        if cross_project:
            relation.is_pinned = False
            relation.pinned_at = None
            relation.added_at = utc_now()
            relation.added_by = added_by

    if cross_project and project.is_default and not anchored:
        step = _manual_append_step(db, ownership_scope.owner_user_id, "unclassified")
        edge = func.min if step < 0 else func.max
        conversation.unclassified_sort_order = (db.query(edge(Conversation.unclassified_sort_order)).filter(
            ownership_scope.predicate(Conversation), Conversation.id != conversation_id).scalar() or 0) + step

    recent = db.query(RecentItem).filter(RecentItem.conversation_id == conversation_id).one_or_none()
    if recent is not None:
        recent.project_id = None if project.is_default else project.id
    bump_offline_revision(conversation)
    conversation.updated_at = utc_now()
    db.add(
        ConversationEvent(
            id=uuid.uuid4(),
            conversation_id=conversation.id,
            event_type="project_placement_changed",
            payload={
                "source_project_id": str(source_project_id) if source_project_id else None,
                "target_project_id": None if project.is_default else str(project.id),
                "target_section": target_section,
                "sort_order": sort_order,
            },
            created_by=added_by,
        )
    )
    db.flush()
    return ConversationPlacementResult(
        relation=relation,
        source_project_id=source_project_id,
        target_project_id=resolved_project_id,
        changed=True,
    )


def remove_conversation_from_project(
    db: Session,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> None:
    relation = _get_relation(db, project_id, conversation_id, ownership_scope)
    if relation is None:
        raise ProjectServiceError("Project conversation relation not found.")
    default_project = ensure_default_project(db, ownership_scope)
    if relation.project_id == default_project.id:
        return
    move_conversation_to_project(
        db,
        conversation_id=conversation_id,
        project_id=default_project.id,
        added_by="user",
        ownership_scope=ownership_scope,
    )


def list_project_conversations(
    db: Session,
    project_id: uuid.UUID,
    *,
    limit: int,
    offset: int,
    sort: str = "recent_read",
    direction: str = "desc",
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> list[ProjectConversation]:
    if get_owned(db, Project, project_id, ownership_scope) is None:
        raise ProjectServiceError("Project not found.")
    query = project_member_query(db, project_id, sort, direction, ownership_scope)
    return query.options(
        selectinload(ProjectConversation.conversation).selectinload(Conversation.recent_item),
        selectinload(ProjectConversation.conversation)
        .selectinload(Conversation.project_links)
        .selectinload(ProjectConversation.project),
    ).offset(offset).limit(limit).all()


def project_member_query(db, project_id, sort, direction, ownership_scope):
    """Same active membership and ordering for the paged list and an export review."""
    query = (
        db.query(ProjectConversation)
        .join(ProjectConversation.conversation)
        .outerjoin(RecentItem, RecentItem.conversation_id == Conversation.id)
        .filter(
            ProjectConversation.project_id == project_id,
            ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
            Conversation.status == "active",
        )
    )
    field = {
        "recent_read": RecentItem.last_opened_at,
        "updated": Conversation.updated_at,
        "content_updated": func.coalesce(Conversation.sort_time, Conversation.imported_at),
        "created": Conversation.created_at,
        "imported": Conversation.imported_at,
        "title": func.lower(Conversation.display_title),
        "message_count": Conversation.message_count,
        "custom": ProjectConversation.sort_order,
    }[sort]
    ordered_field = field.asc() if direction == "asc" else field.desc()
    return query.order_by(*(
            (
                ProjectConversation.is_pinned.desc(),
                ordered_field,
                Conversation.id.asc(),
            )
            if sort == "custom"
            else (
                ProjectConversation.is_pinned.desc(),
                case((field.is_(None), 1), else_=0).asc(),
                ordered_field,
                Conversation.id.asc(),
            )
        ))


def record_project_recent(
    db: Session,
    project_id: uuid.UUID,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> Project:
    project = get_owned(db, Project, project_id, ownership_scope)
    if project is None or project.is_archived:
        raise ProjectServiceError("Project not found.")
    project.last_read_at = utc_now()
    db.flush()
    return project


def set_project_conversation_pin(
    db: Session,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    pinned: bool,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ProjectConversation:
    from app.services.navigation_order_lock import lock_navigation_order
    lock_navigation_order(db.connection(), ownership_scope.owner_user_id)
    relation = _get_relation(db, project_id, conversation_id, ownership_scope)
    if relation is None:
        raise ProjectServiceError("Project conversation relation not found.")
    relation.is_pinned = pinned
    relation.pinned_at = utc_now() if pinned else None
    db.flush()
    return relation


def project_counts(
    db: Session,
    project_id: uuid.UUID,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> ProjectCounts:
    if get_owned(db, Project, project_id, ownership_scope) is None:
        return ProjectCounts(conversation_count=0, pinned_count=0)
    conversation_count = (
        db.query(func.count(ProjectConversation.id))
        .join(Conversation, Conversation.id == ProjectConversation.conversation_id)
        .filter(
            ProjectConversation.project_id == project_id,
            ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
            Conversation.status == "active",
        )
        .scalar()
        or 0
    )
    pinned_count = (
        db.query(func.count(ProjectConversation.id))
        .join(Conversation, Conversation.id == ProjectConversation.conversation_id)
        .filter(
            ProjectConversation.project_id == project_id,
            ownership_scope.predicate(Conversation),
            ProjectConversation.is_pinned.is_(True),
            Conversation.deleted_at.is_(None),
            Conversation.status == "active",
        )
        .scalar()
        or 0
    )
    return ProjectCounts(conversation_count=conversation_count, pinned_count=pinned_count)


def project_counts_many(
    db: Session,
    project_ids: list[uuid.UUID],
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> dict[uuid.UUID, ProjectCounts]:
    """Load active conversation and pinned counts for several projects in one query."""
    if not project_ids:
        return {}
    rows = (
        db.query(
            ProjectConversation.project_id,
            func.count(ProjectConversation.id),
            func.count(case((ProjectConversation.is_pinned.is_(True), ProjectConversation.id))),
        )
        .join(Conversation, Conversation.id == ProjectConversation.conversation_id)
        .filter(
            ProjectConversation.project_id.in_(project_ids),
            ownership_scope.predicate(Conversation),
            Conversation.deleted_at.is_(None),
            Conversation.status == "active",
        )
        .group_by(ProjectConversation.project_id)
        .all()
    )
    counts = {
        project_id: ProjectCounts(conversation_count=int(conversation_count or 0), pinned_count=int(pinned_count or 0))
        for project_id, conversation_count, pinned_count in rows
    }
    return {
        project_id: counts.get(project_id, ProjectCounts(conversation_count=0, pinned_count=0))
        for project_id in project_ids
    }


def _get_relation(
    db: Session,
    project_id: uuid.UUID,
    conversation_id: uuid.UUID,
    ownership_scope: OwnershipScope,
) -> ProjectConversation | None:
    return (
        db.query(ProjectConversation)
        .join(Project, Project.id == ProjectConversation.project_id)
        .join(Conversation, Conversation.id == ProjectConversation.conversation_id)
        .filter(
            ProjectConversation.project_id == project_id,
            ProjectConversation.conversation_id == conversation_id,
            ownership_scope.predicate(Project),
            ownership_scope.predicate(Conversation),
        )
        .one_or_none()
    )


def _manual_append_step(db, owner_user_id, scope, override=None):
    preference = db.get(UserPreference, str(owner_user_id or LEGACY_OWNER_USER_ID))
    return manual_append_step(preference.navigation_sort if preference else None, scope, override)


def _append_sort_order(db: Session, project_id: uuid.UUID, is_pinned: bool) -> int:
    return _append_positions(db, project_id, is_pinned)[0]


def _append_positions(db: Session, project_id: uuid.UUID, is_pinned: bool) -> tuple[int, int]:
    project = db.get(Project, project_id)
    step = _manual_append_step(db, project.owner_user_id, "project_default", project.conversation_sort)
    edge = func.min if step < 0 else func.max
    current = db.query(edge(ProjectConversation.sort_order)).filter(
        ProjectConversation.project_id == project_id,
        ProjectConversation.is_pinned.is_(is_pinned),
    ).scalar()
    return int(current or 0) + step, step


def project_order_version(db, ownership_scope):
    rows = db.query(Project.id, Project.sort_order).filter(
        ownership_scope.predicate(Project), Project.is_default.is_(False),
        Project.is_archived.is_(False)).order_by(Project.id).all()
    return hashlib.sha256(json.dumps([(str(row.id), row.sort_order) for row in rows]).encode()).hexdigest()


def place_project(
    db: Session,
    *,
    project_id: uuid.UUID,
    before_project_id: uuid.UUID | None,
    after_project_id: uuid.UUID | None,
    expected_order_version: str | None = None,
    ownership_scope: OwnershipScope = LEGACY_OWNERSHIP_SCOPE,
) -> Project:
    from app.services.navigation_order_lock import lock_navigation_order
    lock_navigation_order(db.connection(), ownership_scope.owner_user_id, nowait=True)
    if expected_order_version is not None and expected_order_version != project_order_version(db, ownership_scope):
        from fastapi import HTTPException
        raise HTTPException(409, "Project ordering changed. Refresh before moving.")
    project = (
        owned_query(db, Project, ownership_scope)
        .filter(Project.id == project_id)
        .with_for_update()
        .one_or_none()
    )
    if project is None or project.is_default or project.is_archived:
        raise ProjectServiceError("Project not found or cannot be reordered.")
    project.sort_order = _resolve_project_sort_order(
        db,
        moving_project_id=project.id,
        before_project_id=before_project_id,
        after_project_id=after_project_id,
        ownership_scope=ownership_scope,
    )
    project.updated_at = utc_now()
    db.flush()
    return project


def _resolve_conversation_sort_order(
    db: Session,
    *,
    project: Project,
    is_pinned: bool,
    moving_conversation_id: uuid.UUID,
    before_conversation_id: uuid.UUID | None,
    after_conversation_id: uuid.UUID | None,
    ownership_scope: OwnershipScope,
) -> int:
    """Resolve a slot under the account navigation lock without loading every conversation."""
    identifier = Conversation.id
    rank = Conversation.unclassified_sort_order if project.is_default else ProjectConversation.sort_order
    rows = db.query(identifier, rank).select_from(Conversation).filter(
        ownership_scope.predicate(Conversation),
        identifier != moving_conversation_id,
        Conversation.status == "active",
        Conversation.deleted_at.is_(None),
    )
    if project.is_default:
        # Legacy unclassified rows can have no ProjectConversation at all.
        assigned = db.query(ProjectConversation.id).filter(
            ProjectConversation.conversation_id == identifier, ProjectConversation.project_id != project.id,
        ).exists()
        rows = rows.filter(~assigned, Conversation.is_global_pinned.is_(is_pinned))
    else:
        rows = rows.join(ProjectConversation, ProjectConversation.conversation_id == identifier).filter(
            ProjectConversation.project_id == project.id, ProjectConversation.is_pinned.is_(is_pinned),
        )

    def bounds():
        anchor_id = before_conversation_id or after_conversation_id
        anchor = rows.filter(identifier == anchor_id).with_for_update().one_or_none()
        if anchor is None:
            raise ProjectServiceError("Placement anchor is not in the target section.")
        position = tuple_(rank, identifier)
        if before_conversation_id is not None:
            previous = rows.filter(position < (anchor[1], anchor[0])).order_by(
                rank.desc(), identifier.desc(),
            ).with_for_update().first()
            if after_conversation_id is not None and (previous is None or previous[0] != after_conversation_id):
                raise ProjectServiceError("Placement anchors are no longer adjacent.")
            return previous[1] if previous else None, anchor[1]
        following = rows.filter(position > (anchor[1], anchor[0])).order_by(
            rank.asc(), identifier.asc(),
        ).with_for_update().first()
        return anchor[1], following[1] if following else None

    lower, upper = bounds()
    if lower is not None and upper is not None and upper - lower <= 1:
        # Only a dense gap needs normalization. Freeze the original order once,
        # including UUID tie breakers, before updating ranks in bounded batches.
        ordered = rows.order_by(rank.asc(), identifier.asc()).with_for_update().all()
        target = Conversation if project.is_default else ProjectConversation
        key = identifier if project.is_default else ProjectConversation.conversation_id
        for start in range(0, len(ordered), 250):
            ranks = {row[0]: index * PLACEMENT_GAP
                     for index, row in enumerate(ordered[start:start + 250], start=start + 1)}
            db.query(target).filter(key.in_(ranks)).update(
                {rank: case(ranks, value=key)}, synchronize_session=False,
            )
        lower, upper = bounds()
    return _order_between(lower, upper)


def _resolve_project_sort_order(
    db: Session,
    *,
    moving_project_id: uuid.UUID,
    before_project_id: uuid.UUID | None,
    after_project_id: uuid.UUID | None,
    ownership_scope: OwnershipScope,
) -> int:
    def rows() -> list[Project]:
        return (
            db.query(Project)
            .filter(
                ownership_scope.predicate(Project),
                Project.id != moving_project_id,
                Project.is_default.is_(False),
                Project.is_archived.is_(False),
            )
            .order_by(Project.sort_order.asc(), Project.id.asc())
            .with_for_update()
            .all()
        )

    ordered = rows()
    lower, upper = _anchor_bounds(
        ordered,
        before_id=before_project_id,
        after_id=after_project_id,
        id_getter=lambda row: row.id,
        order_getter=lambda row: row.sort_order,
    )
    if lower is not None and upper is not None and upper - lower <= 1:
        for index, row in enumerate(ordered, start=1):
            row.sort_order = index * PLACEMENT_GAP
        db.flush()
        ordered = rows()
        lower, upper = _anchor_bounds(
            ordered,
            before_id=before_project_id,
            after_id=after_project_id,
            id_getter=lambda row: row.id,
            order_getter=lambda row: row.sort_order,
        )
    return _order_between(lower, upper)


def _anchor_bounds(rows, *, before_id, after_id, id_getter, order_getter) -> tuple[int | None, int | None]:
    by_id = {id_getter(row): row for row in rows}
    if before_id is not None and before_id not in by_id:
        raise ProjectServiceError("Before anchor is not in the target section.")
    if after_id is not None and after_id not in by_id:
        raise ProjectServiceError("After anchor is not in the target section.")
    before_order = order_getter(by_id[before_id]) if before_id is not None else None
    after_order = order_getter(by_id[after_id]) if after_id is not None else None
    if before_order is not None and after_order is not None and after_order >= before_order:
        raise ProjectServiceError("Placement anchors are out of order.")
    if before_order is not None and after_order is None:
        earlier = [order_getter(row) for row in rows if order_getter(row) < before_order]
        after_order = max(earlier, default=None)
    if after_order is not None and before_order is None:
        later = [order_getter(row) for row in rows if order_getter(row) > after_order]
        before_order = min(later, default=None)
    if before_order is None and after_order is None and rows:
        after_order = max(order_getter(row) for row in rows)
    return after_order, before_order


def _order_between(lower: int | None, upper: int | None) -> int:
    if lower is None and upper is None:
        return PLACEMENT_GAP
    if lower is None:
        assert upper is not None
        return upper - PLACEMENT_GAP
    if upper is None:
        return lower + PLACEMENT_GAP
    if upper - lower <= 1:
        raise ProjectServiceError("Unable to allocate a stable sort position.")
    return lower + (upper - lower) // 2
