"""One local readiness projection for new intake; never probes a provider.

Saved orders retain their own credentials and recovery path. An unavailable
writer must not turn an uncertain online request into an at-clinic booking.
Settings format 3 (C5): checkout sends the database every provider's ready
record; the database picks hers, so no order can start on another account.
Chunk 03 (plan section 8.1): the installation's one merchant of versions 1 and 2
(`expected_merchant`) and version 2's `payment_availability` left with them.
"""
from .razorpay import RazorpayFailure, merchant_identity
from .storage import UnavailableStore
from .webhook import WebhookRegistry


def _fits(accounts, webhook, record, mode_rule):
    provider, merchant, mode, version, state = record
    return (provider is not None and state == 'active' and mode_rule is not None and mode_rule.allows(mode)
            and isinstance(webhook, WebhookRegistry) and webhook.holds(merchant, mode)
            and accounts.pinned(merchant, mode, version).creation_allowed is True)


def ready_accounts(accounts, webhook, ingress, *, mode_rule):
    """Every provider's active record that may create orders now, as the checkout's `p_expected`.

    It fits the mode rule, its merchant's notices can be authenticated, and the provider journal is
    configured (not probed). Version 1 records never enter the list; nothing is ready without accounts.
    """
    if accounts is None or ingress is None or isinstance(ingress, UnavailableStore):
        return []
    try:
        return [{'provider_id': provider, 'merchant_id': merchant, 'mode': mode, 'credential_version': version}
                for provider, merchant, mode, version, state in accounts.records()
                if _fits(accounts, webhook, (provider, merchant, mode, version, state), mode_rule)]
    except (KeyError, ValueError, TypeError, RazorpayFailure):
        return []


def usable_record(accounts, webhook, provider, merchant, mode, version, *, mode_rule):
    """Whether the host holds this provider's active record as `ready_accounts` would (journal aside)."""
    if accounts is None or type(provider) is not str:
        return False
    identity = merchant_identity(merchant)
    try:
        return any(record[:4] == (provider, identity, mode, version) and _fits(accounts, webhook, record, mode_rule)
                   for record in accounts.records())
    except (KeyError, ValueError, TypeError, RazorpayFailure):
        return False
