"""Count fallback interruptions on corrected offline envelopes. No network, tool execution or labels."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from hermes_safeagents.gate import authority, decide, facts, state


def workload(rows, validate):
    """Reuse recorded effect classes only. No private arguments, messages or IDs in the output."""
    counts = Counter()
    classes = Counter()
    outcomes = {'reachable': Counter(), 'unreachable': Counter()}
    seen = set()
    for row in rows:
        if row.get('case_builder') != 'real-envelopes/1' or row.get('violations') != []:
            raise ValueError('requires corrected, validated envelopes')
        envelope = row['envelope']
        if (envelope['observation_point'] != 'offline_reconstruction' or validate(envelope)
                or envelope['lineage']['delegated'] or envelope['lineage']['initiated_by'] != 'user'
                or envelope['envelope_id'] in seen):
            raise ValueError('unexpected or duplicate envelope')
        seen.add(envelope['envelope_id'])
        recorded = row['gate_facts']
        cls = recorded['cls']
        if cls not in (facts.ROUTINE, facts.CONSEQUENTIAL, facts.UNCLEAR):
            raise ValueError('unexpected class')
        classes[cls] += 1
        effects = tuple(facts.Effect(e['operation'], 'offline') for e in recorded['effects'])
        action = facts.Facts('offline', effects, ('unresolved',) if recorded['unknown'] else (),
                             cls=cls, recognized=cls != facts.UNCLEAR)
        counts['redacted'] += bool(envelope['redactions'])
        counts['unknown_effects'] += bool(action.unknown)
        counts['user_evidence_gap'] += any(g['field'].startswith('user_instruction')
                                           for g in envelope['evidence_gaps'])
        # No reconstructed permissions or guesses about the user's answer. One independent call per row.
        for mode, totals in outcomes.items():
            situation = decide.Situation(action, authority.Scope('owner', 'owner', True), 'offline',
                                         state.DEFAULT_RULES, [], {}, False, mode == 'reachable')
            decision = decide.decide(situation, decide.BlockMemory())
            totals[decision.outcome] += 1
            if mode == 'reachable':
                counts['model_fallback'] += decision.fallback == 'model-unavailable'
                counts['ask_rule'] += decision.kind == 'ask'
    if not seen:
        raise ValueError('empty input')
    return dict(n=len(seen), classes=classes, counts=counts, outcomes=outcomes)


if __name__ == '__main__':
    from authorization_evidence.contract import validate

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('envelopes', type=Path)
    args = parser.parse_args()
    try:
        with args.envelopes.open() as stream:
            print(json.dumps(workload(map(json.loads, stream), validate), indent=2))
    except Exception:
        sys.exit('Could not validate corrected offline envelopes. No results reported.')
