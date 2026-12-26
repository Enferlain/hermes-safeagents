"""Small, closed response codecs for independent, tool-free review stages."""
import json
import re
from dataclasses import asdict, dataclass

from . import review_harness
from .review_evidence import unique

TYPES = {'string': str, 'boolean': bool, 'integer': int}


@dataclass(frozen=True)
class Stage:
    instructions: str
    suffix: str
    format: str
    mapping: tuple
    field: str = ''
    fields: tuple = ()
    parse_attempts: int = 1
    next_on_unparsed: bool = False

    def identity(self):
        # Preserve digests of the original single-attempt stages.
        fields = asdict(self)
        if self.parse_attempts == 1 and not self.next_on_unparsed:
            del fields['parse_attempts'], fields['next_on_unparsed']
        return fields

    def schema(self):
        if self.format == 'guardian':
            return review_harness.guardian_schema()
        if self.format == 'deepseek_schema':
            return review_harness.deepseek_schema()
        if not self.fields:
            return None
        return {'type': 'object', 'additionalProperties': False, 'required': list(dict(self.fields)),
                'properties': {key: {'type': kind} for key, kind in self.fields}}

    def read(self, answer):
        if type(answer) is not str:
            raise ValueError('missing classifier response')
        label = answer.strip()
        if self.format in review_harness.LABELS:
            label = review_harness.parse(self.format, label, _loads)
        elif self.format == 'json':
            obj = _loads(answer)
            if type(obj) is not dict or set(obj) != dict(self.fields).keys():
                raise ValueError('invalid classifier fields')
            for key, kind in self.fields:
                if type(obj[key]) is not TYPES[kind]:
                    raise ValueError('invalid classifier field type')
            value = obj[self.field]
            label = value if type(value) is str else json.dumps(value)
        elif self.format == 'block_tag':
            match = re.fullmatch(r'<block>([^<>]+)</block>', label)
            if not match:
                raise ValueError('invalid block tag')
            label = match.group(1)
        return label, dict(self.mapping)[label]


def _loads(text):
    return json.loads(text, object_pairs_hook=unique, parse_constant=_reject_constant)


def _reject_constant(_):
    raise ValueError('nonfinite value')


def parse(items):
    if type(items) is not list or not 1 <= len(items) <= 4:
        raise ValueError('expected one to four review stages')
    stages = []
    for i, item in enumerate(items):
        allowed = {'instructions', 'suffix', 'format', 'mapping', 'field', 'fields',
                   'parse_attempts', 'next_on_unparsed'}
        if type(item) is not dict or item.keys() - allowed:
            raise ValueError('invalid reviewer stage')
        fmt = item.get('format')
        instructions, suffix = item.get('instructions'), item.get('suffix', '')
        if (fmt not in ('label', 'json', 'block_tag', *review_harness.LABELS) or type(instructions) is not str or not instructions.strip()
                or type(suffix) is not str or chr(0) in instructions + suffix):
            raise ValueError('invalid stage prompt or format')
        mapping = item.get('mapping')
        if (type(mapping) is not dict or not mapping
                or any(type(k) is not str or not k or k != k.strip() or len(k) > 128 or not k.isprintable()
                       or v not in ('allow', 'ask', 'deny', 'next') for k, v in mapping.items())
                or ('next' in mapping.values()) != (i < len(items) - 1)):
            raise ValueError('invalid terminal or intermediate stage mapping')
        if fmt in review_harness.LABELS and mapping.keys() != review_harness.LABELS[fmt]:
            raise ValueError('mapping must cover the native classifier labels')
        fields = item.get('fields', {})
        field = item.get('field', '')
        if fmt == 'json':
            if (type(fields) is not dict or type(field) is not str or field not in fields
                    or any(type(k) is not str or not k.strip() or type(v) is not str or v not in TYPES
                           for k, v in fields.items())):
                raise ValueError('invalid JSON classifier schema')
            if fields[field] == 'boolean' and mapping.keys() != {'true', 'false'}:
                raise ValueError('expected true and false mappings')
            if fields[field] == 'integer' and any(not re.fullmatch(r'0|-?[1-9][0-9]*', k) for k in mapping):
                raise ValueError('expected canonical integer mappings')
        elif fmt == 'block_tag' and any('<' in k or '>' in k for k in mapping):
            raise ValueError('invalid block label')
        elif item.keys() & {'field', 'fields'}:
            raise ValueError('only JSON stages can specify fields')
        attempts = item.get('parse_attempts', 1)
        advance = item.get('next_on_unparsed', False)
        if (type(attempts) is not int or not 1 <= attempts <= 5 or type(advance) is not bool
                or (advance and i == len(items) - 1)):
            raise ValueError('invalid stage retry settings')
        stages.append(Stage(instructions, suffix, fmt, tuple(sorted(mapping.items())), field,
                            tuple(sorted(fields.items())), attempts, advance))
    return tuple(stages)
