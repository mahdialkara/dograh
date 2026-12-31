from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from api.services.auth import depends as auth_depends


def _patch_get_user_dependencies(
    monkeypatch,
    *,
    stack_user,
    user,
    organization,
    org_was_created,
    group_calls,
    capture_calls,
    person_calls,
    user_was_created=False,
    membership_role="owner",
    joined_role="admin",
):
    monkeypatch.setattr(auth_depends, "AUTH_PROVIDER", "stack")
    monkeypatch.setattr(
        auth_depends.stackauth,
        "get_user",
        AsyncMock(return_value=stack_user),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "get_or_create_user_by_provider_id",
        AsyncMock(return_value=(user, user_was_created)),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "get_or_create_organization_by_provider_id",
        AsyncMock(return_value=(organization, org_was_created)),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "get_membership_role",
        AsyncMock(return_value=membership_role),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "join_organization",
        AsyncMock(return_value=joined_role),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "set_organization_name_if_changed",
        AsyncMock(),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "update_user_selected_organization",
        AsyncMock(),
    )
    monkeypatch.setattr(
        auth_depends,
        "identify_account",
        lambda *args, **kwargs: group_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        auth_depends,
        "capture_event",
        lambda *args, **kwargs: capture_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        auth_depends,
        "set_person_properties",
        lambda *args, **kwargs: person_calls.append((args, kwargs)),
    )


@pytest.mark.asyncio
async def test_get_user_identifies_the_group_of_an_existing_account(monkeypatch):
    """Accounts created before the group existed get it on their next request."""
    stack_user = {
        "id": "stack-user-1",
        "selected_team_id": "team-1",
        "primary_email_verified": False,
    }
    user = SimpleNamespace(
        id=7, email=None, provider_id="stack-user-1", selected_organization_id=42
    )
    group_calls = []
    capture_calls = []

    _patch_get_user_dependencies(
        monkeypatch,
        stack_user=stack_user,
        user=user,
        organization=SimpleNamespace(id=42, provider_id="team-1"),
        org_was_created=False,
        group_calls=group_calls,
        capture_calls=capture_calls,
        person_calls=[],
    )

    await auth_depends.get_user(authorization="Bearer token")

    assert group_calls == [(("team-1",), {"name": None, "distinct_id": "stack-user-1"})]
    assert capture_calls == []


@pytest.mark.asyncio
async def test_signed_up_names_the_team_and_deployment(monkeypatch):
    stack_user = {
        "id": "stack-user-1",
        "selected_team_id": "team-1",
        "primary_email_verified": False,
    }
    user = SimpleNamespace(
        id=7, email=None, provider_id="stack-user-1", selected_organization_id=42
    )
    capture_calls = []

    _patch_get_user_dependencies(
        monkeypatch,
        stack_user=stack_user,
        user=user,
        organization=SimpleNamespace(id=42, provider_id="team-1"),
        org_was_created=False,
        group_calls=[],
        capture_calls=capture_calls,
        person_calls=[],
        user_was_created=True,
    )

    await auth_depends.get_user(authorization="Bearer token")

    [(_, signed_up)] = capture_calls
    assert signed_up["event"] == auth_depends.PostHogEvent.SIGNED_UP
    assert signed_up["distinct_id"] == "stack-user-1"
    assert signed_up["properties"] == {
        "auth_provider": "stack",
        "organization_provider_id": "team-1",
        "deployment_id": auth_depends.DOGRAH_DEPLOYMENT_ID,
    }
    # Starts the welcome-email workflow, so it carries no $groups.
    assert "groups" not in signed_up


def _patch_oss_auth_dependencies(
    monkeypatch, *, user, membership_role="owner", memberships=()
):
    if user is not None:
        user.password_version = 0
    monkeypatch.setattr(auth_depends, "AUTH_PROVIDER", "local")
    monkeypatch.setattr(auth_depends, "decode_jwt_token", lambda token: {"sub": "7"})
    monkeypatch.setattr(
        auth_depends.db_client,
        "get_user_by_id",
        AsyncMock(return_value=user),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "get_membership_role",
        AsyncMock(return_value=membership_role),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "list_user_memberships",
        AsyncMock(return_value=list(memberships)),
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "update_user_selected_organization",
        AsyncMock(),
    )


@pytest.mark.asyncio
async def test_oss_auth_rejects_unknown_user(monkeypatch):
    _patch_oss_auth_dependencies(monkeypatch, user=None)

    with pytest.raises(HTTPException) as exc_info:
        await auth_depends.get_user(authorization="Bearer token")

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "User not found"


def test_associate_user_with_posthog_org_uses_selected_provider_id(monkeypatch):
    user = SimpleNamespace(
        id=7,
        email="user@example.com",
        provider_id="stack-user-1",
        selected_organization_id=99,
    )
    organization = SimpleNamespace(id=42, provider_id="team-1")
    person_calls = []
    capture_calls = []

    monkeypatch.setattr(
        auth_depends,
        "set_person_properties",
        lambda *args, **kwargs: person_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        auth_depends,
        "capture_event",
        lambda *args, **kwargs: capture_calls.append((args, kwargs)),
    )

    auth_depends._associate_user_with_posthog_organization(
        user=user,
        organization=organization,
        user_distinct_id="stack-user-1",
        org_was_created=False,
        selected_organization_provider_id="team-99",
    )

    assert person_calls == [
        (
            (
                "stack-user-1",
                {
                    "user_provider_id": "stack-user-1",
                    "selected_organization_provider_id": "team-99",
                    "email": "user@example.com",
                },
            ),
            {},
        )
    ]

    assert len(capture_calls) == 1
    _, capture_kwargs = capture_calls[0]
    assert capture_kwargs["distinct_id"] == "stack-user-1"
    assert (
        capture_kwargs["event"]
        == auth_depends.PostHogEvent.ORGANIZATION_USER_ASSOCIATED
    )
    assert capture_kwargs["groups"] == {"account": "team-1"}
    assert capture_kwargs["properties"] == {
        "organization_provider_id": "team-1",
        "auth_provider": "stack",
        "organization_was_created": False,
        "deployment_id": auth_depends.DOGRAH_DEPLOYMENT_ID,
    }
    assert "backfilled" not in capture_kwargs["properties"]


def test_sync_created_organization_to_posthog_with_provider_id(monkeypatch):
    organization = SimpleNamespace(id=42, provider_id="team-1")
    capture_calls = []

    monkeypatch.setattr(
        auth_depends,
        "capture_event",
        lambda *args, **kwargs: capture_calls.append((args, kwargs)),
    )

    auth_depends._sync_created_organization_to_posthog(
        organization=organization,
        created_by_provider_id="stack-user-1",
    )

    _, capture_kwargs = capture_calls[0]
    assert capture_kwargs["distinct_id"] == "stack-user-1"
    assert capture_kwargs["groups"] == {"account": "team-1"}
    assert capture_kwargs["properties"] == {
        "organization_provider_id": "team-1",
        "auth_provider": "stack",
        "created_by_provider_id": "stack-user-1",
        "deployment_id": auth_depends.DOGRAH_DEPLOYMENT_ID,
    }


def test_sync_created_organization_without_provider_id_sends_no_group(
    monkeypatch,
):
    capture_calls = []
    monkeypatch.setattr(
        auth_depends,
        "capture_event",
        lambda *args, **kwargs: capture_calls.append((args, kwargs)),
    )

    auth_depends._sync_created_organization_to_posthog(
        organization=SimpleNamespace(id=42, provider_id=None),
        created_by_provider_id="stack-user-1",
    )

    assert capture_calls[0][1]["groups"] == {}


@pytest.mark.parametrize("restriction", ["is_restricted", "restricted_by_admin"])
@pytest.mark.asyncio
async def test_restricted_stack_identity_cannot_authenticate(monkeypatch, restriction):
    from unittest.mock import MagicMock

    from api.services.auth import stack_auth

    monkeypatch.setenv("STACK_AUTH_API_URL", "https://auth.example")
    session = MagicMock()
    session.__aenter__.return_value = session
    session.get.return_value.__aenter__.return_value.json = AsyncMock(
        return_value={"id": "restricted", restriction: True}
    )
    monkeypatch.setattr(stack_auth.aiohttp, "ClientSession", lambda: session)
    assert await stack_auth.StackAuth().get_user("Bearer test") is None


# ---------------------------------------------------------------------------
# Membership and role resolution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_oss_auth_loads_the_role_of_the_selected_workspace(monkeypatch):
    user = SimpleNamespace(id=7, provider_id="oss-user-1", selected_organization_id=42)
    _patch_oss_auth_dependencies(
        monkeypatch, user=user, membership_role="viewer"
    )

    result = await auth_depends.get_user(authorization="Bearer token")

    assert result.organization_role == "viewer"
    auth_depends.db_client.update_user_selected_organization.assert_not_awaited()


@pytest.mark.asyncio
async def test_oss_auth_moves_a_removed_member_to_another_workspace(monkeypatch):
    """A valid token must not keep someone in a workspace they were removed from."""
    user = SimpleNamespace(id=7, provider_id="oss-user-1", selected_organization_id=42)
    other = SimpleNamespace(organization_id=9, role="editor")
    _patch_oss_auth_dependencies(
        monkeypatch,
        user=user,
        membership_role=None,
        memberships=[other],
    )

    result = await auth_depends.get_user(authorization="Bearer token")

    assert result.selected_organization_id == 9
    assert result.organization_role == "editor"
    auth_depends.db_client.update_user_selected_organization.assert_awaited_once_with(
        7, 9
    )


@pytest.mark.asyncio
async def test_oss_auth_leaves_a_removed_member_with_no_workspace(monkeypatch):
    user = SimpleNamespace(id=7, provider_id="oss-user-1", selected_organization_id=42)
    _patch_oss_auth_dependencies(
        monkeypatch, user=user, membership_role=None
    )

    result = await auth_depends.get_user(authorization="Bearer token")

    assert result.selected_organization_id is None
    assert result.organization_role is None


def _patch_api_key_auth(monkeypatch, *, user, membership_role):
    monkeypatch.setattr(
        auth_depends.db_client,
        "validate_api_key",
        AsyncMock(
            return_value=SimpleNamespace(
                created_by=user.id, organization_id=42, key_prefix="dgr_test"
            )
        ),
    )
    monkeypatch.setattr(
        auth_depends.db_client, "get_user_by_id", AsyncMock(return_value=user)
    )
    monkeypatch.setattr(
        auth_depends.db_client,
        "get_membership_role",
        AsyncMock(return_value=membership_role),
    )


@pytest.mark.asyncio
async def test_api_key_acts_with_its_creators_current_role(monkeypatch):
    user = SimpleNamespace(id=7, email=None, selected_organization_id=3)
    _patch_api_key_auth(monkeypatch, user=user, membership_role="editor")

    result = await auth_depends.get_user(x_api_key="dgr_key")

    assert result.selected_organization_id == 42
    assert result.organization_role == "editor"
    auth_depends.db_client.get_membership_role.assert_awaited_once_with(7, 42)


@pytest.mark.asyncio
async def test_api_key_stops_working_when_its_creator_leaves(monkeypatch):
    user = SimpleNamespace(id=7, email=None, selected_organization_id=3)
    _patch_api_key_auth(monkeypatch, user=user, membership_role=None)

    with pytest.raises(HTTPException) as exc:
        await auth_depends.get_user(x_api_key="dgr_key")

    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_stack_member_seen_for_the_first_time_gets_a_membership(monkeypatch):
    stack_user = {
        "id": "stack-user-2",
        "selected_team_id": "team-1",
        "selected_team": {"id": "team-1", "display_name": "Acme"},
        "primary_email_verified": False,
    }
    user = SimpleNamespace(
        id=8, provider_id="stack-user-2", selected_organization_id=42, email=None
    )
    organization = SimpleNamespace(
        id=42, provider_id="team-1", name="Old name", default_member_role="viewer"
    )
    _patch_get_user_dependencies(
        monkeypatch,
        stack_user=stack_user,
        user=user,
        organization=organization,
        org_was_created=False,
        group_calls=[],
        capture_calls=[],
        person_calls=[],
        membership_role=None,
        joined_role="viewer",
    )

    result = await auth_depends.get_user(authorization="Bearer token")

    assert result.organization_role == "viewer"
    auth_depends.db_client.join_organization.assert_awaited_once_with(
        8, 42, default_role="viewer", verified_email=None
    )
    # Stack owns the team name; ours follows it.
    auth_depends.db_client.set_organization_name_if_changed.assert_awaited_once_with(
        42, "Acme"
    )


@pytest.mark.parametrize("status", [401, 429, 503, 200])
async def test_stack_rejects_failed_or_incomplete_responses(monkeypatch, status):
    from unittest.mock import MagicMock

    import aiohttp

    from api.services.auth import stack_auth

    monkeypatch.setenv("STACK_AUTH_API_URL", "https://auth.example")
    session = MagicMock()
    session.__aenter__.return_value = session
    response = session.get.return_value.__aenter__.return_value
    response.status = status
    if status >= 400:
        response.raise_for_status.side_effect = aiohttp.ClientResponseError(
            None, (), status=status
        )
    response.json = AsyncMock(return_value={})
    monkeypatch.setattr(stack_auth.aiohttp, "ClientSession", lambda: session)
    if status == 401:
        assert await stack_auth.StackAuth().get_user("Bearer test") is None
    else:
        with pytest.raises(HTTPException) as error:
            await stack_auth.StackAuth().get_user("Bearer test")
        assert error.value.status_code == 503
    assert session.get.call_args.kwargs["timeout"].total == 3
