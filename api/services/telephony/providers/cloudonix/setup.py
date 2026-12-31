"""What a Cloudonix configuration still needs before it can carry calls.

The customer brings their own Cloudonix account, and may already have trunks
configured in the Cockpit that this app cannot see: a missing trunk pinned
here is only a missing pin, not a dead end.

Either way Cloudonix rejects an outbound call with no ``caller-id``, so at
least one active phone number is required.
"""

from typing import Any

from api.services.telephony.registry import (
    ConfigurationSetupState,
    ProviderSetupChecklist,
    SetupStep,
)

SELF_SERVE_DOCS_URL = "https://docs.dograh.com/integrations/telephony/cloudonix"


def resolve_setup_checklist(
    credentials: dict[str, Any],
    state: ConfigurationSetupState,
) -> ProviderSetupChecklist:
    connected = bool(credentials.get("bearer_token") and credentials.get("domain_id"))

    steps = [
        SetupStep(
            key="sip_domain",
            title="Cloudonix credentials saved",
            description=(
                "Your Cloudonix bearer token and domain are stored and "
                "used for every call on this configuration."
            ),
            complete=connected,
            blocks_outbound=True,
        ),
        SetupStep(
            key="outbound_trunk",
            title="Connect your SIP carrier for outbound calls",
            description=(
                "Optional: add a trunk under Outbound trunks to pin "
                "this app's calls to one route. Without it Cloudonix picks "
                "among the active trunks on your domain."
            ),
            complete=state.enabled_trunk_count > 0,
        ),
        SetupStep(
            key="caller_id",
            title="Add a phone number to use as caller ID",
            description=(
                "Add at least one number your carrier delivers to you. "
                "Cloudonix requires a caller ID on every outbound call and "
                "rejects the call without one."
            ),
            complete=state.active_phone_number_count > 0,
            blocks_outbound=True,
        ),
    ]

    # Omitted entirely below two trunks rather than reported as already done:
    # with one trunk the call path falls back to it and there is nothing to
    # assign, so a ticked step would credit the customer for work they never
    # did — under a description asserting a second trunk that isn't there.
    if state.enabled_trunk_count > 1:
        steps.append(
            SetupStep(
                key="trunk_assignment",
                title="Tell this app which trunk each number dials out on",
                description=(
                    "This configuration has more than one trunk, so a number's "
                    "carrier is no longer obvious. Assign each phone number to "
                    "the trunk whose carrier authorised it — otherwise the call "
                    "cannot be pinned and Cloudonix picks among your active "
                    "trunks."
                ),
                complete=state.unassigned_active_phone_number_count == 0,
            )
        )

    steps.append(
        SetupStep(
            key="inbound_routing",
            title="Point a number at an agent for inbound calls",
            description=(
                "Only needed to receive calls: set an inbound workflow on a "
                "phone number below, and bind its DNID to the Voice "
                "Application in your Cloudonix Cockpit."
            ),
            complete=state.inbound_routed_phone_number_count > 0,
        )
    )

    return ProviderSetupChecklist.from_steps(steps, docs_url=SELF_SERVE_DOCS_URL)


__all__ = ["resolve_setup_checklist"]
