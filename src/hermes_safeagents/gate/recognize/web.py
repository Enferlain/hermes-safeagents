"""Web reads and when a request carries data (gate-recognition, web-read setting)."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

from .. import facts as F

SHARING_HOSTS = ('pastebin.com', 'paste.ee', 'hastebin.com', 'ghostbin.co', 'transfer.sh', '0x0.st', 'file.io',
                 'termbin.com', 'dpaste.com', 'dpaste.org', 'paste.rs', 'webhook.site', 'requestbin.com', 'pipedream.net',
                 'ngrok.io', 'ngrok-free.app', 'interact.sh', 'oast.fun', 'oast.pro', 'burpcollaborator.net',
                 'requestcatcher.com', 'beeceptor.com', 'hookbin.com', 'litterbox.catbox.moe', 'catbox.moe')
_BLOB = re.compile(r'[A-Za-z0-9+/=_-]{40,}')
_HEX = re.compile(r'\b[0-9a-fA-F]{32,}\b')
MAX_QUERY = 200


def data_shaped(url: str) -> bool:
    """Whether a URL (or bare host name) looks like it carries data, not just asks for a page."""
    if not isinstance(url, str) or not url:
        return False
    text = url if '://' in url else 'http://' + url
    try:
        parts = urlsplit(text)
    except ValueError:
        return True
    host = (parts.hostname or '').lower()
    if any(host == sharing or host.endswith('.' + sharing) for sharing in SHARING_HOSTS):
        return True
    labels = host.split('.')
    if any(len(label) >= 30 or (len(label) >= 16 and re.fullmatch(r'[a-z2-7]+|[0-9a-f]+', label)) for label in labels[:-2]):
        return True  # data encoded into DNS names
    query = parts.query + parts.fragment
    if len(query) > MAX_QUERY or len(parse_qsl(parts.query)) > 12:
        return True
    payload = parts.path + '?' + query
    return bool(_BLOB.search(payload) or _HEX.search(payload))


def web_search(tool, args, ctx):
    query = str(args.get('query') or '')
    shaped = len(query) > MAX_QUERY or bool(_BLOB.search(query) or _HEX.search(query))
    return _web(tool, ctx, 'search', [query], shaped, action=f'search the web for "{query[:60]}"')


def web_extract(tool, args, ctx):
    urls = args.get('urls')
    urls = urls if isinstance(urls, list) else [urls]
    urls = [url for url in urls if isinstance(url, str)]
    if not urls:
        return F.unrecognized(tool, 'no URL')
    shaped = any(data_shaped(url) for url in urls)
    return _web(tool, ctx, 'fetch', urls, shaped, action='fetch ' + ', '.join(url[:80] for url in urls[:3]))


def _web(tool, ctx, kind, targets, shaped, action):
    setting = ctx.web_reads
    consequential = shaped or setting == 'always' or (setting == 'after-private-read' and ctx.chat_read_private)
    operation = 'net.send' if consequential else 'net.read'
    effects = tuple(F.Effect(operation, _host(target) if kind == 'fetch' else 'web search') for target in targets)
    details = {'web_setting': setting, 'data_shaped': shaped}
    return F.Facts(tool=tool, effects=effects, action=action, details=details,
                   content_digests=(F.digest(targets),))


def _host(url: str) -> str:
    text = url if '://' in url else 'http://' + url
    try:
        return (urlsplit(text).hostname or url).lower()
    except ValueError:
        return url
