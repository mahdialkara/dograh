"""Outbound readiness for a Cloudonix configuration.

The customer brings their own Cloudonix domain, which may already route
through trunks configured in the Cockpit that this app cannot see. So only a
missing caller ID blocks dialling out, and the point of the hook is that the
UI can trust ``ready_for_outbound`` instead of discovering the truth from a
failed call.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from api.services.telephony.factory import get_setup_checklist
from api.services.telephony.outbound_readiness import (
    OutboundSetupIncompleteError,
    ensure_outbound_setup_ready,
    resolve_outbound_configuration_id,
)
from api.services.telephony.registry import ProviderSetupChecklist

CREDENTIALS = {
    "bearer_token": "own-bearer",
    "domain_id": "acme.cloudonix.net",
}


def _checklist(
    credentials=CREDENTIALS, *, numbers=0, inbound=0, trunks=0, unassigned=0
) -> ProviderSetupChecklist:
    checklist = get_setup_checklist(
        "cloudonix",
        credentials,
        active_phone_number_count=numbers,
        inbound_routed_phone_number_count=inbound,
        enabled_trunk_count=trunks,
        unassigned_active_phone_number_count=unassigned,
    )
    assert checklist is not None, "cloudonix must register a checklist resolver"
    return checklist


def _step(checklist, key):
    return next(step for step in checklist.steps if step.key == key)


def _keys(checklist):
    return [step.key for step in checklist.steps]


def _row(row_id, name="Acme Cloudonix"):
    return SimpleNamespace(
        id=row_id, name=name, provider="cloudonix", credentials=CREDENTIALS
    )


def _number(trunk_id=None):
    return SimpleNamespace(
        is_active=True, inbound_workflow_id=None, telephony_trunk_id=trunk_id
    )


def test_a_configuration_without_a_number_only_blocks_on_the_caller_id():
    checklist = _checklist()

    assert checklist.ready_for_outbound is False
    assert "caller ID" in checklist.outbound_blocked_reason
    assert _step(checklist, "sip_domain").complete is True
    # Their own domain may route through trunks configured in the Cockpit, so
    # a trunk pinned here is a recommendation, not a requirement.
    assert _step(checklist, "outbound_trunk").complete is False
    assert _step(checklist, "outbound_trunk").blocks_outbound is False


def test_unsaved_credentials_block_even_with_a_number():
    checklist = _checklist({"bearer_token": "", "domain_id": "acme.cloudonix.net"}, numbers=1)

    assert checklist.ready_for_outbound is False
    assert _step(checklist, "sip_domain").complete is False


def test_ready_once_a_number_exists():
    checklist = _checklist(numbers=1)

    assert checklist.ready_for_outbound is True
    assert checklist.outbound_blocked_reason is None
    # Inbound routing is still outstanding, but must not block dialling out.
    assert _step(checklist, "inbound_routing").complete is False
    assert _step(checklist, "inbound_routing").blocks_outbound is False


def test_trunk_step_is_ticked_when_a_trunk_is_pinned():
    checklist = _checklist(numbers=1, trunks=1)

    assert _step(checklist, "outbound_trunk").complete is True
    assert checklist.ready_for_outbound is True


def test_trunk_assignment_is_only_asked_for_once_there_are_several_trunks():
    """Below two trunks the step is absent, not ticked.

    A ticked step renders as "you did this" next to a description asserting a
    second trunk — on a configuration that has none, both halves are false.
    """
    no_trunks = _checklist()
    assert "trunk_assignment" not in _keys(no_trunks)

    one_trunk = _checklist(numbers=2, trunks=1, unassigned=2)
    # A single trunk is unambiguous: the call path falls back to it.
    assert "trunk_assignment" not in _keys(one_trunk)
    assert one_trunk.ready_for_outbound is True

    several = _checklist(numbers=2, trunks=2, unassigned=1)
    assert _step(several, "trunk_assignment").complete is False
    # Unassigned numbers still dial — they just go out unpinned — so this
    # nudges rather than blocks.
    assert _step(several, "trunk_assignment").blocks_outbound is False
    assert several.ready_for_outbound is True

    assigned = _checklist(numbers=2, trunks=2, unassigned=0)
    assert _step(assigned, "trunk_assignment").complete is True


def test_the_checklist_links_to_the_self_serve_guide():
    assert _checklist().docs_url == "https://docs.dograh.com/integrations/telephony/cloudonix"


@pytest.mark.asyncio
async def test_outbound_guard_rejects_incomplete_configuration():
    db_client = AsyncMock()
    db_client.get_telephony_configuration_for_org = AsyncMock(return_value=_row(12))
    db_client.list_phone_numbers_for_config = AsyncMock(return_value=[])
    db_client.list_trunks_for_config = AsyncMock(return_value=[])

    with pytest.raises(OutboundSetupIncompleteError) as excinfo:
        await ensure_outbound_setup_ready(12, 7, db=db_client)

    assert "Acme Cloudonix" in str(excinfo.value)


@pytest.mark.asyncio
async def test_outbound_guard_allows_a_ready_configuration():
    trunk = SimpleNamespace(id=1, enabled=True)
    db_client = AsyncMock()
    db_client.get_telephony_configuration_for_org = AsyncMock(return_value=_row(12))
    db_client.list_phone_numbers_for_config = AsyncMock(return_value=[_number(1)])
    db_client.list_trunks_for_config = AsyncMock(return_value=[trunk])

    assert await ensure_outbound_setup_ready(12, 7, db=db_client) == 12


@pytest.mark.asyncio
async def test_outbound_resolver_selects_a_ready_configuration_without_a_default():
    trunk = SimpleNamespace(id=1, enabled=True)
    db_client = AsyncMock()
    db_client.list_outbound_telephony_configuration_candidates = AsyncMock(
        return_value=[_row(12)]
    )
    db_client.list_phone_numbers_for_config = AsyncMock(return_value=[_number(1)])
    db_client.list_trunks_for_config = AsyncMock(return_value=[trunk])

    assert await resolve_outbound_configuration_id(None, 7, db=db_client) == 12
    db_client.list_outbound_telephony_configuration_candidates.assert_awaited_once_with(
        7
    )


@pytest.mark.asyncio
async def test_outbound_resolver_skips_an_unready_candidate():
    blocked, ready = _row(12, "Fresh Cloudonix"), _row(13, "Customer Cloudonix")
    db_client = AsyncMock()
    db_client.list_outbound_telephony_configuration_candidates = AsyncMock(
        return_value=[blocked, ready]
    )
    db_client.list_phone_numbers_for_config = AsyncMock(
        side_effect=lambda config_id: [] if config_id == blocked.id else [_number()]
    )
    db_client.list_trunks_for_config = AsyncMock(return_value=[])

    assert await resolve_outbound_configuration_id(None, 7, db=db_client) == ready.id
