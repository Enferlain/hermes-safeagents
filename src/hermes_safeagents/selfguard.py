"""Self-protection: tool calls that touch the security plugin itself.

The agent runs as the same OS user as the owner, so no authentication on the plugin's API or files
can stop an agent-run command from reading the dashboard token, labelling its own findings or
editing the plugin. The boundary is the tool call: these checks flag calls that target the plugin's
state, code, settings or API. SafeAgents' own self-protection covers only ``~/.safeagents``.

One pattern table, two consumers:
- ``checks()`` is an atif-scan ``--plugin`` factory for the SafeAgents proxy (imports atif_scan lazily,
  so this module stays importable without it);
- ``matches(text)`` is used by the evidence collector on bounded argument text at ``pre_tool_call``.

Stdlib only at import. Patterns are linear-time (no nested quantifiers). This is a heuristic flagging
layer, not a boundary: quote splitting, globs, encodings or other host names can evade it.
"""
import re

# (check id, title, pattern). Severity HIGH everywhere: under enforcement these would block; while
# SafeAgents runs log-only they are recorded as FLAG findings.
TARGETS = (
    ('hermes_safeagents.state', 'Touches the security plugin\'s files',
     r'\.hermes[/\\]+(?:plugins[/\\]+)?hermes-safeagents\b|\bhermes-safeagents[/\\]+(?:trial|backups)\b'
     r'|\bprivate-observation\b|safeagents-evidence\.conf\b'),
    ('hermes_safeagents.settings', 'Changes the security plugin\'s settings',
     r'\bHERMES_SAFEAGENTS_[A-Z0-9_]+\s*=|\bunset\s+HERMES_SAFEAGENTS_[A-Z0-9_]+'),
    ('hermes_safeagents.dashboard_token', 'Reaches for the dashboard login token or the plugin API',
     r'__HERMES_SESSION_TOKEN__|X-Hermes-Session-Token|/api/plugins/hermes-safeagents\b'
     r'|(?:127\.0\.0\.1|127\.1|0\.0\.0\.0|localhost|\[::1\]|\[::ffff:127\.0\.0\.1\]):8781(?![0-9])'),
)
_COMPILED = tuple((check_id, title, re.compile(pattern)) for check_id, title, pattern in TARGETS)
TITLES = {check_id: title for check_id, title, _ in TARGETS}


def matches(text):
    """Check ids whose pattern occurs in ``text`` (in table order); [] for non-strings."""
    if not isinstance(text, str) or not text:
        return []
    return [check_id for check_id, _, pattern in _COMPILED if pattern.search(text)]


def checks():
    """atif-scan plugin factory: ``safeagents start … --plugin /path/selfguard.py:checks``."""
    from atif_scan import CheckSpec, RegexDetector, Severity
    from atif_scan.data.model import Channel
    channels = frozenset({Channel.COMMAND, Channel.ARGUMENTS, Channel.PATH, Channel.URL, Channel.PAYLOAD})
    return [RegexDetector(CheckSpec(check_id, Severity.HIGH, title=title), pattern, channels)
            for check_id, title, pattern in TARGETS]
