"""Admins giving people access: accounts, roles and password resets.

Covers the self-hosted membership operations in
``api.services.membership.service`` with the database client mocked.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from api.services import entitlements
from api.services.authz.context import AuthContext
from api.services.authz.permissions import Role, permissions_for_role
from api.services.entitlements import ERROR_CODE_HEADER, Feature
from api.services.membership import service
from api.utils.auth import hash_password, verify_password

ORG = 7


def _context(role: str = "owner", user_id: int = 1) -> AuthContext:
    return AuthContext(
        user=SimpleNamespace(id=user_id),
        organization_id=ORG,
        role=role,
        permissions=permissions_for_role(role),
    )


@pytest.fixture
def local_auth(monkeypatch):
    monkeypatch.setattr(service, "AUTH_PROVIDER", "local")
    monkeypatch.setattr(service, "audit", Mock())


@pytest.fixture
def db(monkeypatch):
    """A fake database client recording what each call was asked to do."""
    fake = SimpleNamespace(
        get_organization_by_id=AsyncMock(
            return_value=SimpleNamespace(id=ORG, default_member_role="editor")
        ),
        get_user_by_email=AsyncMock(return_value=None),
        get_user_by_id=AsyncMock(return_value=None),
        create_user_with_email=AsyncMock(
            return_value=SimpleNamespace(
                id=42, email="new@example.com", selected_organization_id=None
            )
        ),
        add_organization_member=AsyncMock(return_value=True),
        update_user_selected_organization=AsyncMock(),
        get_membership_role=AsyncMock(return_value=None),
        set_member_role=AsyncMock(return_value="editor"),
        change_user_password=AsyncMock(return_value=1),
        list_user_memberships=AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(service, "db_client", fake)
    return fake


async def _error(callable_) -> HTTPException:
    with pytest.raises(HTTPException) as caught:
        await callable_()
    return caught.value


# ---------------------------------------------------------------------------
# Creating an account, or adding an existing one
# ---------------------------------------------------------------------------


async def test_a_new_email_gets_an_account_in_the_default_role(local_auth, db):
    created = await service.create_local_member(
        _context(), email="New@Example.com", name="New", password="long-pass-1", role=None
    )

    assert created.account_created is True
    assert (created.user_id, created.email, created.role) == (42, "new@example.com", "editor")
    service.audit.assert_called_once()
    assert service.audit.call_args.args[0] == "member_created"
    stored_hash = db.create_user_with_email.await_args.kwargs["password_hash"]
    assert verify_password("long-pass-1", stored_hash)
    db.add_organization_member.assert_awaited_once_with(42, ORG, "editor")
    db.update_user_selected_organization.assert_awaited_once_with(42, ORG)


async def test_an_explicit_role_wins_over_the_default(local_auth, db):
    created = await service.create_local_member(
        _context(), email="new@example.com", name=None, password="long-pass-1", role="viewer"
    )

    assert created.role == "viewer"
    db.add_organization_member.assert_awaited_once_with(42, ORG, "viewer")


async def test_a_new_account_needs_a_password(local_auth, db):
    error = await _error(
        lambda: service.create_local_member(
            _context(), email="new@example.com", name=None, password=None, role=None
        )
    )

    assert error.status_code == 400
    db.create_user_with_email.assert_not_awaited()


async def test_a_short_password_is_refused_before_anything_is_stored(local_auth, db):
    error = await _error(
        lambda: service.create_local_member(
            _context(), email="new@example.com", name=None, password="short", role=None
        )
    )

    assert error.status_code == 400
    db.create_user_with_email.assert_not_awaited()
    db.add_organization_member.assert_not_awaited()


async def test_adding_an_existing_account_never_replaces_its_password(local_auth, db):
    existing = SimpleNamespace(id=9, email="known@example.com", selected_organization_id=3)
    db.get_user_by_email.return_value = existing

    error = await _error(
        lambda: service.create_local_member(
            _context(), email="known@example.com", name=None, password="their-pass-1", role=None
        )
    )

    assert error.status_code == 409
    assert error.headers[ERROR_CODE_HEADER] == "account_exists"
    db.create_user_with_email.assert_not_awaited()
    db.add_organization_member.assert_not_awaited()


async def test_an_existing_account_is_added_without_a_password(local_auth, db):
    existing = SimpleNamespace(id=9, email="known@example.com", selected_organization_id=3)
    db.get_user_by_email.return_value = existing

    added = await service.create_local_member(
        _context(), email="known@example.com", name=None, password=None, role=None
    )

    assert added.account_created is False
    assert added.user_id == 9
    db.create_user_with_email.assert_not_awaited()
    # It keeps whichever workspace it already had selected.
    db.update_user_selected_organization.assert_not_awaited()


async def test_someone_already_in_the_workspace_is_reported(local_auth, db):
    db.get_user_by_email.return_value = SimpleNamespace(
        id=9, email="known@example.com", selected_organization_id=ORG
    )
    db.add_organization_member.return_value = False

    error = await _error(
        lambda: service.create_local_member(
            _context(), email="known@example.com", name=None, password=None, role=None
        )
    )

    assert error.status_code == 409
    assert error.headers[ERROR_CODE_HEADER] == "already_a_member"


async def test_an_admin_cannot_hand_out_the_owner_role(local_auth, db):
    error = await _error(
        lambda: service.create_local_member(
            _context("admin"),
            email="new@example.com",
            name=None,
            password="long-pass-1",
            role="owner",
        )
    )

    assert error.status_code == 403
    db.create_user_with_email.assert_not_awaited()


async def test_an_unknown_role_is_rejected(local_auth, db):
    error = await _error(
        lambda: service.create_local_member(
            _context(), email="new@example.com", name=None, password="long-pass-1", role="boss"
        )
    )

    assert error.status_code == 422


# ---------------------------------------------------------------------------
# Changing a role
# ---------------------------------------------------------------------------


async def test_a_role_change_is_recorded_with_the_previous_role(local_auth, db):
    db.get_membership_role.return_value = "viewer"

    await service.change_member_role(_context(), 9, Role.EDITOR)

    db.set_member_role.assert_awaited_once_with(ORG, 9, "editor")


async def test_an_admin_cannot_change_the_role_of_an_owner(local_auth, db):
    db.get_membership_role.return_value = "owner"

    error = await _error(lambda: service.change_member_role(_context("admin"), 9, Role.EDITOR))

    assert error.status_code == 403
    db.set_member_role.assert_not_awaited()


async def test_someone_outside_the_workspace_cannot_be_changed(local_auth, db):
    error = await _error(lambda: service.change_member_role(_context(), 9, Role.EDITOR))

    assert error.status_code == 404


async def test_the_last_owner_cannot_be_demoted(local_auth, db):
    db.get_membership_role.return_value = "owner"
    db.set_member_role.side_effect = service.LastOwnerError()

    error = await _error(lambda: service.change_member_role(_context(), 9, Role.EDITOR))

    assert error.status_code == 409


# ---------------------------------------------------------------------------
# Resetting a password
# ---------------------------------------------------------------------------


async def test_a_reset_stores_a_new_hash_and_bumps_the_session_version(
    local_auth, db
):
    db.get_membership_role.return_value = "editor"
    db.get_user_by_id.return_value = SimpleNamespace(
        id=9,
        password_hash=hash_password("their-old-pass"),
        password_version=3,
    )

    await service.reset_member_password(_context(), 9, "their-new-pass")

    stored_hash = db.change_user_password.await_args.args[1:]
    assert stored_hash[0] == 3, "the reset must build on the version it read"
    assert verify_password("their-new-pass", stored_hash[1])


async def test_nobody_resets_their_own_password_this_way(local_auth, db):
    db.get_membership_role.return_value = "owner"

    error = await _error(lambda: service.reset_member_password(_context(), 1, "their-new-pass"))

    assert error.status_code == 400
    db.change_user_password.assert_not_awaited()


async def test_an_admin_cannot_reset_an_owners_password(local_auth, db):
    db.get_membership_role.return_value = "owner"

    error = await _error(lambda: service.reset_member_password(_context("admin"), 9, "their-new-pass"))

    assert error.status_code == 403
    db.change_user_password.assert_not_awaited()


async def test_a_lose_race_to_change_the_password_is_reported(local_auth, db):
    db.get_membership_role.return_value = "editor"
    db.get_user_by_id.return_value = SimpleNamespace(
        id=9, password_hash="hash", password_version=3
    )
    db.change_user_password.return_value = None

    error = await _error(lambda: service.reset_member_password(_context(), 9, "their-new-pass"))

    assert error.status_code == 409


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------


async def test_accounts_are_only_managed_where_this_app_owns_sign_in(db, monkeypatch):
    # Hosted sign-in (Stack) owns membership there, so accounts are not ours to make.
    monkeypatch.setattr(service, "AUTH_PROVIDER", "stack")
    error = await _error(
        lambda: service.create_local_member(
            _context(), email="new@example.com", name=None, password="long-pass-1", role=None
        )
    )

    assert error.status_code == 409
    db.get_user_by_email.assert_not_awaited()


async def test_a_self_hosted_install_can_hand_out_access_without_a_licence(monkeypatch):
    monkeypatch.setattr(entitlements, "DEPLOYMENT_MODE", "oss")
    monkeypatch.setattr(entitlements, "license_status", AsyncMock(
        return_value=entitlements.LicenseStatus()
    ))

    features = await entitlements.enabled_features(ORG)

    assert {Feature.MEMBER_INVITES, Feature.ROLE_ASSIGNMENT} <= features
    assert Feature.MULTI_WORKSPACE not in features


# ---------------------------------------------------------------------------
# Signing in
# ---------------------------------------------------------------------------


async def test_an_account_removed_from_its_last_workspace_cannot_sign_in(
    local_auth, db, monkeypatch
):
    from api.routes import auth
    from api.schemas.auth import LoginRequest

    for name in ("get_user_by_email", "list_user_memberships"):
        monkeypatch.setattr(auth.db_client, name, getattr(db, name))
    db.get_user_by_email.return_value = SimpleNamespace(
        id=9,
        email="gone@example.com",
        provider_id="oss_9",
        password_hash=hash_password("their-pass-1"),
        password_version=0,
        selected_organization_id=None,
    )
    error = await _error(
        lambda: auth.login(LoginRequest(email="gone@example.com", password="their-pass-1"))
    )

    assert error.status_code == 403
    assert "workspace admin" in error.detail


async def test_an_account_still_in_a_workspace_signs_in_normally(local_auth, db, monkeypatch):
    from api.routes import auth
    from api.schemas.auth import LoginRequest

    for name in ("get_user_by_email", "list_user_memberships"):
        monkeypatch.setattr(auth.db_client, name, getattr(db, name))
    monkeypatch.setattr(auth, "capture_event", Mock())
    monkeypatch.setattr(auth, "tenant_properties", AsyncMock(return_value={}))
    db.get_user_by_email.return_value = SimpleNamespace(
        id=9,
        email="kept@example.com",
        provider_id="oss_9",
        password_hash=hash_password("their-pass-1"),
        password_version=0,
        selected_organization_id=ORG,
    )
    db.list_user_memberships.return_value = [SimpleNamespace(organization_id=ORG)]

    session = await auth.login(LoginRequest(email="kept@example.com", password="their-pass-1"))

    assert session.user.email == "kept@example.com"
