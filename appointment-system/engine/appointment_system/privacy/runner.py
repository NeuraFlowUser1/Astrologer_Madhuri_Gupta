"""One maintenance pass of the approved retention policies through the privacy journal.

Each target gets an operation id derived from the policy, the target and its hash, so an
interrupted pass resumes the same intent instead of recording a second one. Unapproved
policies are skipped; nothing is erased without its exported intent (engine.Retention).
"""
from uuid import UUID, uuid5
from .ledger import PrivacyError, checked_hash, checked_uuid

# The format 3 policies of migration 055, in the order a pass takes them: requests first; the
# message traces before the change record, so a pass cut short never leaves a consumed phone-code
# grant whose booking's first correction is already gone (backup invariant phone_grant_unbound).
# The change record and the traces go a whole UTC day at a time; records one at a time.
POLICIES = ('erasure-request-v1', 'consultation-record-v1', 'course-interest-v1', 'message-traces-v1', 'change-record-v1')
NAMESPACE = UUID('6a1f3c52-8d0e-5b7a-9c41-2e7d5f0a9b13')
MAXIMUM_TARGETS = 1000


def operation_id(policy, target, target_hash):
    """The same target with the same content always maps to the same journal operation."""
    if policy not in POLICIES:
        raise PrivacyError('privacy_policy_unknown')
    checked_uuid(target)
    checked_hash(target_hash)
    return str(uuid5(NAMESPACE, policy + ':' + target + ':' + target_hash))


def run_once(retention, *, policies=POLICIES, limit=100, budget=MAXIMUM_TARGETS):
    """Inspect, record and apply every due target of each approved policy, at most `budget` in all.

    Returns counts per policy: erased (applied), cancelled (changed under its own locks, offered
    again on a later pass) and skipped (policy not approved). Errors propagate with their code.
    """
    if type(limit) is not int or not 1 <= limit <= 100 or type(budget) is not int or not 1 <= budget <= MAXIMUM_TARGETS:
        raise PrivacyError('privacy_pass_invalid')
    summary = {}
    for policy in policies:
        counts = {'erased': 0, 'cancelled': 0, 'skipped': 0}
        summary[policy] = counts
        after = None
        while budget > 0:
            requested = min(limit, budget)
            found = retention.inspect(policy, limit=requested, after=after)
            if not isinstance(found, dict) or found.get('policy_id') != policy or type(found.get('approved')) is not bool:
                raise PrivacyError('privacy_inspection_invalid')
            if not found['approved']:
                counts['skipped'] = 1
                break
            targets = found.get('targets')
            if not isinstance(targets, list):
                raise PrivacyError('privacy_inspection_invalid')
            for target in targets:
                if not isinstance(target, dict) or set(target) != {'id', 'target_hash'}:
                    raise PrivacyError('privacy_inspection_invalid')
                operation = operation_id(policy, target['id'], target['target_hash'])
                retention.record_intent(operation, policy, target['id'], target['target_hash'])
                outcome = retention.apply(operation)
                counts['erased' if outcome.get('erased') else 'cancelled'] += 1
                budget -= 1
                after = target['id']
            if len(targets) < requested:
                break
        if budget <= 0:
            break
    return summary
