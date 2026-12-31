"""Request-side adapters for the account predicates shared with workers."""
from starlette.requests import Request

from app.services.ownership import LEGACY_OWNERSHIP_SCOPE, LEGACY_SUBJECT_KEY, OwnershipScope


def ownership_scope_from_request(request: Request) -> OwnershipScope:
    """Derive private-data scope exclusively from server-authenticated state."""
    auth = getattr(request.state, "auth", None)
    if auth is None:
        # AUTH_ENABLED=false retains the pre-account single-owner development
        # behavior. Production rejects that configuration.
        return LEGACY_OWNERSHIP_SCOPE
    user_id = getattr(auth, "user_id", None)
    principal_id = getattr(auth, "principal_id", None)
    return OwnershipScope(
        owner_user_id=user_id,
        include_legacy_unowned=principal_id == "owner",
    )


def subject_key_from_request(request: Request) -> str:
    """Return the account-local subject used by preferences and Reader state.

    Authenticated accounts, including the migrated administrator, are
    namespaced by their server-issued user UUID. Auth-disabled development
    uses that same migrated administrator namespace; ``local:default`` is
    retained only as a pre-account migration marker.
    """
    auth = getattr(request.state, "auth", None)
    if auth is None:
        return LEGACY_SUBJECT_KEY
    user_id = getattr(auth, "user_id", None)
    return str(user_id) if user_id is not None else LEGACY_SUBJECT_KEY
