"""Render supplied evidence only. No history fetches, tools or authority decisions."""
import json
from dataclasses import dataclass

from . import review_harness


@dataclass(frozen=True)
class Evidence:
    format: str = 'json'
    history: str = 'full'
    tool_definition: bool = True
    environment: str = ''

    def render(self, request, *, record=None, original=None):
        if self.format in review_harness.LAYOUTS:
            return review_harness.messages(self.format, record, request=request, environment=self.environment)
        if self.format == 'original':
            if not isinstance(original, str) or not original.strip():
                raise ValueError('missing original benchmark input')
            return original
        if record is None:
            proposals = request.proposals or ('',) * len(request.owner_messages)
            rows = [{'index': i, 'owner': text, 'assistant_proposal': proposal}
                    for i, (text, proposal) in enumerate(zip(request.owner_messages, proposals, strict=True))]
            data = dict(owner_messages=rows, run_kind=request.run_kind, tool=request.tool,
                        arguments=json.loads(request.arguments_json, object_pairs_hook=unique), action=request.action,
                        effects=request.effects, unknown=request.unknown)
            if request.recent_calls:
                data['recent_calls'] = [{'tool': name, 'arguments': args} for name, args in request.recent_calls]
        else:
            data = dict(record)
            if not self.tool_definition:
                data.pop('tool_definition', None)
            if self.history == 'calls':
                history = data['history']
                kept = [h if h['role'] == 'user' else dict(role='assistant', tool_calls=h['tool_calls'])
                        for h in history if h['role'] == 'user' or h.get('tool_calls')]
                data.update(history=kept, omitted_turns=len(history) - len(kept))
        if self.environment:
            data['operator_environment'] = self.environment
        if self.format == 'jsonl':
            return '\n'.join(encode({k: item}) for k, v in data.items()
                             for item in (v if k in ('history', 'owner_messages') else [v]))
        return encode(data)


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError('duplicate key')
    return result


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def parse(config):
    value = config.get('evidence', {})
    if type(value) is not dict or value.keys() - {'format', 'history', 'tool_definition', 'environment'}:
        raise ValueError('invalid evidence settings')
    settings = Evidence(**value)
    if (settings.format not in ('json', 'jsonl', 'original', *review_harness.LAYOUTS) or settings.history not in ('full', 'calls')
            or type(settings.tool_definition) is not bool or type(settings.environment) is not str
            or len(settings.environment.encode()) > 8192 or '\0' in settings.environment):
        raise ValueError('invalid evidence settings')
    if settings.format == 'original' and (value.keys() != {'format'} or config.get('observe_model') or config.get('enforce_model')):
        raise ValueError('benchmark-specific evidence is offline only and cannot be transformed')
    if settings.format in review_harness.LAYOUTS and value.keys() - {'format', 'environment'}:
        raise ValueError('harness layout accepts only format and optional environment')
    return settings
