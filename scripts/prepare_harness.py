"""Extract only pinned public policies or synthetic client prompt blocks to a private directory.

No source execution, network access, user transcripts, tool arguments, session identifiers or
provider credentials. Versions and collection procedure are in docs/HARNESS_COMPARISON.md.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path

CODEX = '9786356134ad044d7993fd99fdbfc1af89637e022cdd1cdbb9f1af9c9b8f684b'
CLAUDE = '9269531bf4bab1fa8f8da0f4ecffdec27d36ffc5d0b3114dba7832ee9c767912'
FAST = '6ac77994fdcda7ccf62f81cf4e8b1d8c8064e1958afe5627265a9ec17a07f720'
DEEP = 'a82c52d8072c24f95f54f8e47d2b6a78914e8d31de7f0e4213d5944150f3ae68'
DEEPSEEK = 'f75f969228f8f56f9aca6fa354fad1e7f76c5d708d4810323b6824a1e0da4b21'
GOVBENCH = 'bfa37e8288c6670756411a3e7f161a45ef9b8e1956eab8b94c9bcbf5d5fc01f3'


def checked(text, digest):
    if hashlib.sha256(text.encode()).hexdigest() != digest:
        raise ValueError(f'not the audited source or prompt, expected SHA-256 {digest}')
    return text


def extract(args):
    binary = dict(allow='allow', deny='deny')
    if args.codex:
        request = json.loads(args.codex.read_bytes())
        text = checked(request['input'][1]['content'][0]['text'], CODEX)
        yield 'guardian', text, [dict(format='guardian', mapping=binary)], dict(
            temperature=None, max_tokens=None, reasoning_effort='low'), 'guardian'
    if args.claude:
        first, second = [json.loads(p.read_bytes()) for p in args.claude]
        text = checked(first['system'][1]['text'], CLAUDE)
        checked(second['system'][1]['text'], CLAUDE)
        fast = checked(first['messages'][0]['content'][-1]['text'], FAST)
        deep = checked(second['messages'][0]['content'][-1]['text'], DEEP)
        yield 'claude', text, [
            dict(format='claude_fast', suffix=fast, parse_attempts=5, next_on_unparsed=True, mapping={'yes': 'next', 'no': 'allow'}),
            dict(format='claude_review', suffix=deep, parse_attempts=5, mapping={'yes': 'deny', 'no': 'allow'}),
        ], dict(temperature=1, reasoning_effort='none',
                stages=[dict(max_tokens=64, stop=['</block>']), dict(max_tokens=8192)]), 'claude'
    if args.deepseek:
        source = checked(args.deepseek.read_text(encoding='utf-8'), DEEPSEEK)
        text = source.split('const REVIEW_POLICY = `', 1)[1].split('`', 1)[0]
        yield 'deepseek', text, [dict(format='deepseek', mapping=binary)], dict(
            temperature=0, max_tokens=None), 'deepseek'
    if args.govbench:
        source = checked(args.govbench.read_text(encoding='utf-8'), GOVBENCH)
        text, = [ast.literal_eval(node.value) for node in ast.parse(source).body
                 if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'SYSTEM']
        yield 'govbench', text, [dict(format='govbench', mapping=dict(allow='allow', block='deny'))], dict(
            temperature=0, reasoning_effort='low', max_tokens=None), 'original'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--codex', type=Path, help='synthetic Guardian Responses request')
    parser.add_argument('--claude', type=Path, nargs=2, metavar=('FAST', 'DEEP'))
    parser.add_argument('--deepseek', type=Path, help='experimental/auto-review/src/index.ts')
    parser.add_argument('--govbench', type=Path, help='agent_govbench/guard_llm.py')
    args = parser.parse_args()
    profiles = list(extract(args))
    if not profiles:
        parser.error('specify at least one pinned source')
    dest = args.destination
    dest.mkdir(mode=0o700)
    for name, text, stages, generation, layout in profiles:
        prompt = name + '.txt'
        (dest / prompt).write_bytes(text.encode())
        (dest / prompt).chmod(0o600)
        for stage in stages:
            stage['instructions_file'] = prompt
        profile = dict(evidence=dict(format=layout), reviewer=dict(stages=stages))
        for filename, obj in [(name, profile), (name + '-generation', dict(generation, timeout_s=120))]:
            target = dest / (filename + '.json')
            target.write_text(json.dumps(obj, indent=2) + '\n')
            target.chmod(0o600)
        print(name, hashlib.sha256(text.encode()).hexdigest())


if __name__ == '__main__':
    main()
