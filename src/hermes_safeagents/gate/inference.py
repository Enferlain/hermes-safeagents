"""Owner-selected loopback protocol and routing. No model or cache management."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ChatRoute:
    """A model-list check identifies an advertised route, not the underlying weights."""
    port: int
    alias: str
    probe = '/v1/models'

    def __post_init__(self):
        if (type(self.port) is not int or not 1 <= self.port <= 65535
                or type(self.alias) is not str or not self.alias or self.alias != self.alias.strip()
                or not self.alias.isprintable()):
            raise ValueError('invalid inference route')

    def matches(self, reply):
        models = reply.get('data') if isinstance(reply, dict) else None
        return isinstance(models, list) and any(
            isinstance(item, dict) and item.get('id') == self.alias for item in models)

    def identity(self):
        return [self.probe, self.port, self.alias]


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
    if value.keys() == keys and value['interface'] == 'chat':
        return 'chat', ChatRoute(value['port'], value['model'])
    if value.keys() == keys | {'llama_cpp'} and value['interface'] in ('chat', 'decision'):
        pin = value['llama_cpp']
        if isinstance(pin, dict) and pin.keys() == {'model_path', 'build', 'context'}:
            return value['interface'], Runtime(value['port'], value['model'], **pin)
    raise ValueError('invalid inference settings')
