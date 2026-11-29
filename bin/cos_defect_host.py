"""Host boundary for defect events in the existing fenced coordination ledger.

The resolver and dispatcher are trusted host integrations, not model functions.
A resolver must actually read claim/build/test sources; a ticket comment, model
answer, successful process exit or repair-author self-check is not that proof.
Without a supported resolver this returns pending. It never invents a repair,
worker, deployment route, grant, or consent bypass.
"""
import copy
from cos_learning import event_digest


def defect_task_id(resource, cases=None):
    """One barrier per origin/repository/record, across all acceptance edits.

    Cases are validated when supplied, but never fork the issue ownership key.
    Original cases remain immutable lifecycle evidence until explicit resolution.
    """
    if type(resource) is not dict or set(resource) != {'origin','repository','record_id'}:
        raise ValueError('canonical_resource_required')
    if not all(type(v) is str and v.strip() == v and v for v in resource.values()):
        raise ValueError('canonical_resource_required')
    if cases is None:return 'chief-of-staff:defect:'+event_digest(resource)
    if type(cases) is not list or not cases:
        raise ValueError('original_cases_required')
    normalized = []
    for row in cases:
        if type(row) is not dict or not all(type(row.get(k)) is str and row[k] for k in ('case_id','input_digest','expected_digest')):
            raise ValueError('case_identity_required')
        normalized.append({k:row[k] for k in ('case_id','input_digest','expected_digest')})
    if len({c['case_id'] for c in normalized}) != len(normalized):
        raise ValueError('case_identity_duplicate')
    return 'chief-of-staff:defect:' + event_digest(resource)


class DefectHost:
    def __init__(self, coordinator, *, surface, owner_id, roster_reader, receipt_reader=None):
        self.coordinator = coordinator
        self.surface, self.owner_id = surface, owner_id
        self.roster_reader, self.receipt_reader = roster_reader, receipt_reader

    def advance(self, task_id, claim, event):
        """Resolve the event's proof IDs independently, then atomically admit it.

        Caller retains the stable workflow claim throughout active work. A timeout
        or missing proof never releases it as failed; explicit reconciliation is
        required. Returned actions are requests for existing dispatchers only.
        """
        pending = dict(status='pending', accepted=False, execute=False,
                       claim_retained=True, task_id=task_id, gaps=[])
        if not callable(self.receipt_reader):
            return dict(pending,gaps=['defect_readback_capability_unavailable'])
        if (type(claim) is not dict or claim.get('accepted') is not True or
            claim.get('task_id') != task_id or claim.get('surface') != self.surface or
            claim.get('owner_id') != self.owner_id or not claim.get('receipt_id')):
            return dict(pending,gaps=['defect_claim_binding_invalid'])
        if type(event) is not dict or type(event.get('receipt_ids')) is not list:
            return dict(pending,gaps=['defect_event_invalid'])
        try:
            # Resolver owns the tools, source authenticity and actual observation.
            # It receives IDs, never a model-provided proof object to rubber-stamp.
            proofs = self.receipt_reader(tuple(event['receipt_ids']))
            roster = self.roster_reader()
            if type(proofs) is not list or {p.get('receipt_id') for p in proofs if type(p) is dict} != set(event['receipt_ids']):
                return dict(pending,gaps=['defect_readback_incomplete'])
            result = self.coordinator.defect_transition(task_id,self.surface,self.owner_id,claim['receipt_id'],
                event=copy.deepcopy(event), roster=roster, trusted_receipts=proofs)
            if result.get('accepted') is True:
                by_id={p['receipt_id']:p for p in proofs}
                digest=event_digest([event,[by_id[rid] for rid in event['receipt_ids']]])
                history=(result.get('workflow') or {}).get('events',[])
                if not any(type(row) is dict and row.get('event_id')==event.get('event_id') and row.get('digest')==digest for row in history):
                    return dict(pending,gaps=['defect_authority_readback_differs'])
        except Exception:
            return dict(pending,gaps=['defect_readback_unavailable'])
        result['claim_retained'] = True
        return result

    def snapshot(self, task_id, claim):
        return self.coordinator.defect_snapshot(task_id,self.surface,self.owner_id,claim.get('receipt_id'))
