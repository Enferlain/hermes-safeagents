"""Owner-selected loopback protocol and routing. No model or cache management."""
from __future__ import annotations

from dataclasses import dataclass

from .classifier import MIN_SECONDS


def _valid_name(name):
    return type(name) is str and bool(name) and name == name.strip() and name.isprintable()


@dataclass(frozen=True)
class ChatRoute:
    """A model-list check identifies an advertised route, not the underlying weights."""
    port: int
    alias: str
    probe = '/v1/models'

    def __post_init__(self):
        if type(self.port) is not int or not 1 <= self.port <= 65535 or not _valid_name(self.alias):
            raise ValueError('invalid inference route')

    @property
    def response_model(self):
        return self.alias

    def matches(self, reply):
        models = reply.get('data') if isinstance(reply, dict) else None
        return isinstance(models, list) and any(
            isinstance(item, dict) and item.get('id') == self.alias for item in models)

    def identity(self):
        return [self.probe, self.port, self.alias]


@dataclass(frozen=True)
class ProxiedChatRoute(ChatRoute):
    """Some routers advertise a qualified name but return the exact upstream model ID."""
    upstream: str

    def __post_init__(self):
        super().__post_init__()
        if not _valid_name(self.upstream):
            raise ValueError('invalid response model')

    @property
    def response_model(self):
        return self.upstream

    def identity(self):
        return [*super().identity(), self.upstream]


@dataclass(frozen=True)
class Runtime(ChatRoute):
    """Pinned llama.cpp runtime used by the existing comparison adapters."""
    model_path: str
    build: str
    context: int
    probe = '/props'

    def __post_init__(self):
        super().__post_init__()
        if (type(self.context) is not int or self.context <= 0
                or not all(type(v) is str and v.strip() for v in (self.model_path, self.build))):
            raise ValueError('invalid runtime identity')

    def matches(self, props):
        return (isinstance(props, dict) and props.get('model_alias') == self.alias
                and props.get('model_path') == self.model_path and props.get('build_info') == self.build
                and isinstance(props.get('default_generation_settings'), dict)
                and props['default_generation_settings'].get('n_ctx') == self.context)

    def identity(self):
        # Preserve the configuration fingerprints of previous pinned comparisons.
        return [self.model_path, self.build, self.context]


def parse(value) -> tuple[str, ChatRoute]:
    """Only these protocols can be selected. No arbitrary URLs, headers or payload overrides."""
    if not isinstance(value, dict):
        raise ValueError('expected inference settings')
    keys = {'interface', 'port', 'model'}
    if 'generation' in value:
        keys.add('generation')
    if value.keys() == keys and value['interface'] == 'chat':
        return 'chat', ChatRoute(value['port'], value['model'])
    if value.keys() == keys | {'response_model'} and value['interface'] == 'chat':
        return 'chat', ProxiedChatRoute(value['port'], value['model'], value['response_model'])
    if value.keys() == keys | {'llama_cpp'} and value['interface'] in ('chat', 'decision'):
        pin = value['llama_cpp']
        if isinstance(pin, dict) and pin.keys() == {'model_path', 'build', 'context'}:
            return value['interface'], Runtime(value['port'], value['model'], **pin)
    raise ValueError('invalid inference settings')


MAX_TOKENS = 65536


@dataclass(frozen=True)
class Generation:
    """Optional request settings independent of the classifier's vocabulary."""
    timeout_s: float | None = None
    options: tuple = ()
    stages: tuple = ()

    def for_stage(self, index):
        opts = dict(self.options)
        if self.stages:
            opts.update(self.stages[index])
        return opts


def _options(value, pinned):
    if type(value) is not dict or value.keys() - {'max_tokens', 'temperature', 'top_p', 'reasoning_effort', 'stop'}:
        raise ValueError('invalid chat generation options')
    if value.get('max_tokens') is not None and (type(value['max_tokens']) is not int or not 1 <= value['max_tokens'] <= MAX_TOKENS):
        raise ValueError('invalid max_tokens')
    for key, upper in [('temperature', 2), ('top_p', 1)]:
        if key == 'temperature' and value.get(key) is None:
            continue
        if key in value and (type(value[key]) not in (int, float) or not 0 <= value[key] <= upper):
            raise ValueError('invalid sampling option')
    if 'stop' in value:
        stops = value['stop']
        if (type(stops) is not list or not 1 <= len(stops) <= 4
                or any(type(s) is not str or not s or len(s.encode()) > 128 for s in stops)):
            raise ValueError('invalid stop sequences')
        value = dict(value, stop=tuple(stops))
    if 'reasoning_effort' in value:
        effort = value['reasoning_effort']
        if pinned or not _valid_name(effort) or len(effort) > 64:
            raise ValueError('invalid reasoning effort or pinned chat template')
    return tuple(sorted(value.items()))


def generation(value, count):
    options = value.get('generation', {})
    if type(options) is not dict:
        raise ValueError('expected generation settings')
    options = dict(options)
    timeout = options.pop('timeout_s', None)
    if 'timeout_s' in value.get('generation', {}) and (type(timeout) not in (int, float) or not MIN_SECONDS < timeout <= 600):
        raise ValueError('invalid inference timeout')
    stages = options.pop('stages', [])
    if type(stages) is not list or (stages and len(stages) != count):
        raise ValueError('expected one generation override per reviewer stage')
    if value['interface'] != 'chat' and (options or stages):
        raise ValueError('native decision does not accept chat options')
    pin = 'llama_cpp' in value
    return Generation(timeout, _options(options, pin), tuple(_options(s, pin) for s in stages))
