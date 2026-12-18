"""What the plug's answers leave out (the room's plug, contract §7, §15.2 and §17).

Every function returns a new answer and never changes the one it is given. None of them adds anything that says
something was left out: a filtered answer has exactly the shape the engine gives when there was nothing to leave out,
or, for a booking's count of open payment cases and its receipt's payment facts, the shape the engine gives a team
member's key (070, security review 03 S-2 and S-7), which carries neither.

- The agency copy (the engine's `agency_sheet` resource and its record role `agency`) and the team's email copy of a
  booking notice (an item whose `recipient` is `agency` or `agency_sheet`, security review M1, RD-42) never reach a
  client role: `strip_agency` removes them from every answer built from `resource_connection_status`,
  `pending_resource_consents`, `company_sheet_status` (063's `plug_sheet_status`), 063's read helpers or part B's
  `site.state`, and `names_agency` tells the plug that a client request names the agency copy (refused `not_allowed`).
- `payments_only_with_payments`: a booking's payment facts only for a key with `payments.see`: a looked-up booking's
  payment observations and its count of open payment cases, and the payment facts of a booking's receipt (security
  review 03 S-7).
- `without_history`: no answer says who changed a booking, or that it was changed (RD-49): a booking's history is
  left out for every role, the master's included.
"""

AGENCY_RESOURCE = 'agency_sheet'
AGENCY_ROLE = 'agency'
AGENCY_RECIPIENTS = frozenset({AGENCY_ROLE, AGENCY_RESOURCE})
PAYMENTS = 'payments.see'
UNRESOLVED = 'unresolved_payments'
# The receipt's payment facts (`booking_receipt_facts`, 065:823), with no exceptions: what a payment was, when it was
# checked, its amounts and ids, `payment_state` (`needs_attention` while a payment case is open) and the payment order
# (`order_state`, `attempted_at`, `provider_order_id`, `resolution`, `resolved_at`). Its way of paying
# (`payment_method`), the amount to collect (`amount_due_paise`) and the direct note are the booking's own facts and stay.
RECEIPT_PAYMENTS = ('payment_state', 'captured_paise', 'refunded_paise', 'payment_checked_at', 'order_state',
                    'attempted_at', 'provider_order_id', 'resolution', 'resolved_at', 'paid_at', 'payment_reference')


def _is_agency(item):
    return isinstance(item, dict) and (item.get('resource') == AGENCY_RESOURCE or item.get('role') == AGENCY_ROLE
                                       or item.get('recipient') in AGENCY_RECIPIENTS)


def _without_agency(value):
    if isinstance(value, list):
        return [_without_agency(item) for item in value if not _is_agency(item)]
    if isinstance(value, dict):
        return {name: _without_agency(item) for name, item in value.items()}
    return value


def strip_agency(action, answer):
    """The answer with every item naming the agency copy or sent to the team's copy removed, at any depth. `action` is
    accepted so every action is asked the same way."""
    return _without_agency(answer)


def names_agency(action, body):
    """True when a request names the agency copy: a `resource` of `agency_sheet` or a record `role` of `agency`.
    `action` is accepted so every action is asked the same way."""
    return isinstance(body, dict) and (body.get('resource') == AGENCY_RESOURCE or body.get('role') == AGENCY_ROLE)


def payments_only_with_payments(answer, features):
    """A booking's payment facts only for the master (`features` None) or a key whose effective features hold
    `payments.see`; otherwise the same answer without them:

    - `bookings.find` by reference: no payment observations (`payments` answers `[]`, 060:805-821) and no count of open
      payment cases (`unresolved_payments`, security review 03 S-2);
    - `bookings.detail` and `bookings.find` by number: the `receipt` without `RECEIPT_PAYMENTS` (security review 03 S-7).

    A team member's key gets none of them from the database either (070)."""
    if features is None or PAYMENTS in features or not isinstance(answer, dict):
        return answer
    receipt = answer.get('receipt')
    paid = isinstance(receipt, dict) and any(name in receipt for name in RECEIPT_PAYMENTS)
    if not paid and 'payments' not in answer and UNRESOLVED not in answer:
        return answer
    left = {name: value for name, value in answer.items() if name != UNRESOLVED}
    if 'payments' in answer:
        left['payments'] = []
    if paid:
        left['receipt'] = {name: value for name, value in receipt.items() if name not in RECEIPT_PAYMENTS}
    return left


def without_history(answer):
    """A booking's answer without its `history` (who changed it and why, 060:446-470), for every role (RD-49): the
    record stays in the website's own database and is read only by the team's agent when the owner asks."""
    if not isinstance(answer, dict) or 'history' not in answer:
        return answer
    return {name: value for name, value in answer.items() if name != 'history'}
