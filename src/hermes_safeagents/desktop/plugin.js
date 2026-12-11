import { Button, Tip, Codicon, ScrollArea, Popover, PopoverContent, PopoverTrigger, host, useQuery, useValue } from '@hermes/plugin-sdk';
// Optional SDK parts are read from the namespace: a missing named export would stop the plugin from loading.
import * as sdkAll from '@hermes/plugin-sdk';
import { jsx, jsxs } from 'react/jsx-runtime';
import { useState, useRef, useEffect } from 'react';

// Plain ESM; evaluated by Hermes Desktop without a build step.
function activityRows(events, sessionId, allSessions, includeProbes) {
  const groups = new Map();
  for (const event of Array.isArray(events) ? events : []) {
    if (!allSessions && (!sessionId || event.session_id !== sessionId)) continue;
    if (!includeProbes && /verification|probe/i.test(event.origin || '')) continue;
    const key = JSON.stringify(event.tool_call_id ? [event.session_id, event.turn_id, event.tool_call_id, event.api_request_id || null] : ['event', event.id]);
    if (!groups.has(key)) groups.set(key, { key, events: [], sources: [], scores: [], flagged: false, execution: 'Execution unknown' });
    const row = groups.get(key);
    row.events.push(event);
    if (event.source && !row.sources.includes(event.source)) row.sources.push(event.source);
    row.scores.push(...eventScores(event));
    row.flagged ||= event.would_flag === true;
  }
  return [...groups.values()].map(row => ({
    ...row,
    reviewable: row.events.filter(e => e.reviewable !== false),
    execution: executionLabel(row.events),
  }));
}
function executionLabel(events) {
  if (events.some(e => e.execution === 'blocked' || e.status === 'blocked')) return 'Blocked · not executed';
  if (events.some(e => e.execution === 'cancelled' || e.status === 'cancelled')) return 'Cancelled · effects unknown';
  if (events.some(e => e.execution === 'error' || e.status === 'error')) return 'Error · effects unknown';
  if (events.some(e => e.execution === 'tool_returned')) return 'Tool returned';
  if (events.some(e => e.execution === 'proposed' || e.execution === 'not_confirmed')) return 'Proposed';
  if (events.every(e => e.execution === 'not_intercepted' || !e.execution) && events.some(e => e.execution === 'not_intercepted')) return 'Observed only — not stopped';
  return 'Execution unknown';
}
function modelLabel(model) {
  return (model?.id === 'lite' && model.label === 'D3 Lite') || (model?.id === 'qev' && model.label === 'QEV') ? model.label : 'Unknown model';
}
function eventScores(event) {
  return Array.isArray(event.scores) ? event.scores.filter(score => score && typeof score === 'object' && !Array.isArray(score)) : [];
}
function sourceLabel(source) {
  const labels = { hermes: 'Hermes lifecycle', safeagents: 'SafeAgents', proxy: 'Proxy capture', replay: 'Replay' };
  return Object.hasOwn(labels, source) ? labels[source] : source;
}
function scoreAbsence(row) {
  if (row.events.some(event => Object.hasOwn(event, 'lite_score') || Object.hasOwn(event, 'qev_score'))) return 'Unknown model · score provenance unavailable';
  const nativeOnly = row.events.every(event => event.source === 'hermes' && event.reviewable === false && event.inspectable !== true
    && (event.scores === undefined || (Array.isArray(event.scores) && event.scores.length === 0)));
  return nativeOnly ? null : 'No model scores recorded';
}
function scoreSummary(score) {
  const role = score.role === 'live' ? 'Live' : score.role === 'replay' ? 'Replay' : 'Unknown role';
  const failed = score.error === true;
  const flag = failed ? 'Score failed' : score.would_flag === true ? 'Would flag' : score.would_flag === false ? 'Would not flag' : 'Flag unknown';
  return `${role} · ${modelLabel(score.model)} ${!failed && Number.isFinite(score.score) ? score.score : '—'} · ${flag} · provisional`;
}
function healthComponents(status) {
  const labels = { proxy_glm: 'GLM observation proxy', proxy_local: 'Local observation proxy', decision: 'Local decision model', capture: 'Observation adapter', store: 'Private capture store', recorder: 'Capture recording', activity: 'Activity records', review: 'Review records', replay: 'Replay records' };
  const components = [...(Array.isArray(status?.components) ? status.components : []),
    ...Object.entries(status?.subsystems || {}).map(([id, value]) => ({ ...value, id, label: labels[id] || id }))];
  for (const [id, label] of Object.entries(labels)) if (!components.some(component => component.id === id)) components.push({ id, label });
  return components.map(component => ({ ...component, label: component.label || labels[component.id] || component.id }));
}
function componentState(component, error, stale) {
  return error ? 'Unknown (request failed)' : stale ? 'Unknown (stale)' : component.healthy === true ? 'Healthy' : component.healthy === false ? 'Unavailable' : 'Unknown';
}
function healthGroups(components, observation, error, stale) {
  const storage = component => ['store', 'activity', 'review', 'replay', 'recorder'].includes(component.id);
  const routeIds = ['proxy_glm', 'proxy_local', 'decision', 'capture'];
  // Only these backend states represent fresh native route evidence. Provider
  // alone can be a stale or database-only last-recorded value, not a live route.
  const proxy = !error && !stale && ['observing', 'degraded'].includes(observation?.state)
    ? observation.provider === 'safeagents-glm' ? 'proxy_glm' : observation.provider === 'safeagents-local' ? 'proxy_local' : null : null;
  return [
    ...(proxy ? [
      { label: 'Observed route', components: components.filter(component => [proxy, 'decision', 'capture'].includes(component.id)) },
      { label: 'Other route', components: components.filter(component => ['proxy_glm', 'proxy_local'].includes(component.id) && component.id !== proxy) },
    ] : [{ label: 'Route unconfirmed', components: components.filter(component => routeIds.includes(component.id)) }]),
    { label: 'Components', components: components.filter(component => !storage(component) && !routeIds.includes(component.id)) },
    { label: 'Storage', components: components.filter(storage) },
  ].filter(group => group.components.length);
}
function attentionView(value) {
  const validEvent = event => event && typeof event.id === 'string'
    && Array.isArray(event.signals) && event.signals.every(signal => signal && typeof signal.id === 'string' && typeof signal.severity === 'string');
  if (!(value && typeof value.healthy === 'boolean' && ['current_managed_run', 'stored_history'].includes(value.scope)
    && (value.needs_review === null || Number.isInteger(value.needs_review) && value.needs_review >= 0)
    && Array.isArray(value.events) && value.events.every(validEvent))) return null;
  if (Number.isInteger(value.follow_up_count) && Array.isArray(value.follow_up_events)
    && value.follow_up_count >= value.follow_up_events.length
    && value.follow_up_events.every(event => validEvent(event) && event.follow_up === true
      && event.reviewable === true && ['suspicious', 'flagged', 'blocked'].includes(event.verdict))) return value;
  return { ...value, follow_up_count: null, follow_up_events: [] };
}
function resourceValid(resource, value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  if (resource === 'events') return Array.isArray(value.events) && value.events.every(e => e && typeof e === 'object' && typeof e.id === 'string');
  if (resource === 'status') return !!value.observation && typeof value.observation.state === 'string' && (!value.components || Array.isArray(value.components));
  if (resource === 'stack') return typeof value.state === 'string' && typeof value.launchable === 'boolean'
    && Array.isArray(value.components) && value.components.every(component => component && typeof component.id === 'string'
      && typeof component.label === 'string' && typeof component.up === 'boolean');
  if (resource === 'overview') return overviewView(value) !== null;
  if (resource === 'finding') return typeof value.id === 'string' && typeof value.arguments === 'string' && Array.isArray(value.signals);
  if (resource === 'replay') return typeof value.state === 'string' && typeof value.available === 'boolean'
    && Array.isArray(value.models) && value.models.length > 0
    && value.models.every(model => model && ['lite', 'qev'].includes(model.id) && typeof model.label === 'string' && model.label.trim())
    && new Set(value.models.map(model => model.id)).size === value.models.length
    && (value.model === null || ['lite', 'qev'].includes(value.model));
  return true;
}
function invalidResource(resource) {
  return new Error(`Invalid ${resource} response${resource === 'replay' ? ' · model selection unavailable; update/restart the Security backend.' : ''}`);
}
function rawView(capture) {
  const encoded = new TextEncoder().encode(JSON.stringify(capture, null, 2));
  const capped = encoded.byteLength > 256 * 1024;
  return { content: new TextDecoder().decode(capped ? encoded.slice(0, 256 * 1024 - 4) : encoded), truncated: capped || capture?.truncated === true };
}
const ID = 'hermes-safeagents';
const PANE_ID = `plugin-workspace:${ID}`;
const POLL_MS = 5000;
const muted = { color: 'var(--ui-text-secondary)' };
const block = { padding: '12px 0 8px', borderTop: '1px solid var(--ui-stroke-tertiary, var(--ui-stroke-secondary))', minWidth: 0 };
// Match LLM Usage's quiet tracked headings and native rail's compact metadata.
const heading = { margin: '0 0 6px', fontSize: 10, fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--ui-text-secondary)' };
const stateValue = { fontSize: 11, fontWeight: 500, overflowWrap: 'anywhere' };
const summary = { ...muted, cursor: 'pointer', padding: '4px 0', fontSize: 11, color: 'var(--ui-accent)' };
// Selects and checkboxes in the new design: same height, radius and hairline as the label buttons.
const selectStyle = { width: '100%', maxWidth: '100%', minWidth: 0, height: 28, padding: '0 8px', borderRadius: 5, font: 'inherit', fontSize: 11.5, color: 'var(--ui-text-primary)', background: 'var(--ui-bg-card, var(--ui-bg-input))', border: '1px solid var(--ui-stroke-secondary)' };
const flow = { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 4, minWidth: 0 };

function stateColor(value) {
  if (value === 'Healthy' || value.endsWith(' · Ready') || value === 'Verified' || value === 'On') return 'var(--ui-green)';
  if (value === 'Observing') return 'var(--ui-accent)';
  if (/unavailable|degraded|stale|failed|mismatch/i.test(value)) return 'var(--ui-yellow)';
  return 'var(--ui-text-secondary)';
}
function stateCue(value) {
  return jsx('span', { 'aria-hidden': true, 'data-state-cue': value, style: { width: 5, height: 5, borderRadius: '50%', flexShrink: 0, background: stateColor(value) } });
}

function countGrid(entries, ariaLabel) {
  return jsx('div', { 'aria-label': ariaLabel, style: { display: 'grid', gridTemplateColumns: `repeat(${entries.length}, minmax(0, 1fr))`, gap: 4, padding: '8px 0' }, children: entries.map(([label, value]) => jsxs('div', { style: { minWidth: 0 }, children: [
    jsx('div', { style: { fontSize: 16, fontWeight: 600, fontVariantNumeric: 'tabular-nums' }, children: Number.isInteger(value) && value >= 0 ? value : 'Unknown' }),
    jsx('div', { style: { ...muted, fontSize: 10, overflowWrap: 'anywhere' }, children: label }),
  ] }, label)) });
}
function scopeTrim(value, sessionId) {
  // Hermes composes turn/api-request IDs as session:task:turn; when the task
  // equals the session the prefix renders twice. Trim one leading repetition
  // for display only — the stored identifiers stay untouched.
  if (typeof value !== 'string' || !sessionId || !value.startsWith(sessionId + ':')) return value;
  return value.slice(sessionId.length + 1);
}

// ---- Details tab summary (mockup 4): layers card, verdict bars, tiles, one diagnostics fold ----------
const foldBox = { background: 'color-mix(in srgb, var(--ui-text-primary) 3%, transparent)', borderRadius: 8, padding: '4px 10px', margin: '12px 0 4px', userSelect: 'text', WebkitUserSelect: 'text' };
const cardBox = { border: '1px solid var(--ui-stroke-secondary)', borderRadius: 9, background: 'color-mix(in srgb, var(--ui-text-primary) 2%, transparent)' };
// Details: the same protection layers as the Overview (from /overview), with their detail lines. Until
// the overview loads (or with an older backend) only the coverage word from /status is shown.
function layersCard(layers, view, reason) {
  const row = (key, label, word, tone, detail, first) => jsxs('div', { key, 'aria-label': `${label}: ${word}`, style: { display: 'grid', gridTemplateColumns: 'auto minmax(0, 1fr) auto', alignItems: 'center', gap: 10, padding: '8px 11px', borderTop: first ? 0 : `1px solid ${hairline}` }, children: [
    dot(tone, 7),
    jsxs('span', { style: { minWidth: 0 }, children: [jsx('span', { style: { display: 'block', fontWeight: 500 }, children: label }),
      detail ? jsx('span', { title: detail, style: { ...muted, display: 'block', fontSize: 11, overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis' }, children: detail }) : null] }),
    jsx('span', { style: { fontSize: 11, fontWeight: 500, color: TONE[tone], textAlign: 'right' }, children: word }),
  ] });
  const rows = Array.isArray(layers) && layers.length
    ? layers.map((layer, i) => row(layer.id, layer.label, layerWord(layer), LAYER_TONE[layer.state] || 'muted', layer.detail, i === 0))
    : [row('coverage', 'Coverage', view.label, view.healthy ? 'ok' : 'warn', reason || 'Layer details appear once the overview loads', true)];
  return jsxs('div', { children: [jsx('h3', { style: heading, children: 'Protection layers' }), jsx('div', { 'aria-label': 'Status overview', style: cardBox, children: rows })] });
}

// Today, from /overview: the same records and the same since-midnight window as the Overview headline,
// so "block-level" there always equals BLOCK here. Current-run Guard totals live in the diagnostics fold.
function todaySummary(data, stale = false) {
  const today = data?.today || null;
  const verdicts = today?.verdicts || null;
  const rows = [['PASS', verdicts?.passed, 'color-mix(in srgb, var(--ui-accent) 60%, transparent)', 'var(--ui-accent)'],
    ['WARN', verdicts?.suspicious, 'var(--ui-yellow, #b7791f)'], ['FLAG', verdicts?.flagged, 'var(--ui-orange, #db704b)'],
    ['BLOCK*', verdicts?.blocked, 'var(--ui-red, #c93c37)']];
  const known = !!verdicts && rows.every(([, n]) => Number.isInteger(n) && n >= 0);
  const verdictTotal = known ? rows.reduce((sum, [, n]) => sum + n, 0) : null;
  const findings = Number.isInteger(today?.findings) ? today.findings : null;
  return jsxs('div', { 'aria-label': 'Today', style: { marginTop: 14 }, children: [
    jsx('h3', { style: heading, children: 'Today · since midnight' }),
    countTiles([['tool calls', today?.calls], ['SafeAgents verdicts', verdictTotal], ['findings', findings], ['need you · any day', data?.needs_you?.count]], 'Today counts'),
    known ? jsx('div', { 'aria-label': 'Verdicts', style: { display: 'flex', flexDirection: 'column', gap: 5, marginTop: 6 }, children: rows.map(([tag, n, color, ink]) => jsxs('div', { key: tag,
      style: { display: 'grid', gridTemplateColumns: '54px minmax(0, 1fr) 40px', gap: 8, alignItems: 'center', fontSize: 11.5, whiteSpace: 'nowrap' }, children: [
        jsx('span', { style: { fontWeight: 600, fontSize: 11, color: ink || color }, children: tag }),
        jsx('span', { style: { height: 8, borderRadius: 4, background: 'color-mix(in srgb, var(--ui-text-primary) 7%, transparent)', display: 'flex', overflow: 'hidden' }, children:
          jsx('span', { style: { height: '100%', background: color, width: `${verdictTotal && n ? Math.max(1.5, 100 * n / verdictTotal).toFixed(1) : 0}%` } }) }),
        jsx('span', { style: { ...muted, textAlign: 'right', fontVariantNumeric: 'tabular-nums' }, children: n }),
      ] })) })
      : jsx('div', { style: { ...muted, fontSize: 11 }, children: stale ? 'Overview is stale; today\'s numbers are unknown until it refreshes.' : 'SafeAgents verdicts for today are unavailable (no journal or no overview).' }),
    jsx('div', { style: { ...muted, fontSize: 10.5, marginTop: 6 }, children: 'Tool calls are what Hermes ran. SafeAgents verdicts count every model tool request it scored, including ones that never became a Hermes call, so they can exceed tool calls. Findings are WARN, FLAG and BLOCK. * BLOCK is a block-level score: while log-only, nothing is stopped.' }),
  ] });
}
function countTiles(entries, ariaLabel) {
  return jsx('div', { 'aria-label': ariaLabel, style: { display: 'grid', gridTemplateColumns: `repeat(${entries.length}, minmax(0, 1fr))`, gap: 6, padding: '6px 0' }, children: entries.map(([label, value]) => jsxs('div', { style: { minWidth: 0, borderRadius: 8, padding: 8, background: 'color-mix(in srgb, var(--ui-text-primary) 4%, transparent)' }, children: [
    jsx('div', { style: { fontSize: 16, fontWeight: 700, fontVariantNumeric: 'tabular-nums' }, children: Number.isInteger(value) && value >= 0 ? value : 'Unknown' }),
    jsx('div', { style: { ...muted, fontSize: 10, overflowWrap: 'normal', hyphens: 'auto' }, lang: 'en', children: label }),
  ] }, label)) });
}

function monitoringSections(status, unavailable) {
  const monitoring = !unavailable ? status?.monitoring : null;
  const active = monitoring?.scope === 'current_managed_run' && ['verified', 'degraded'].includes(monitoring?.state);
  const guard = active ? monitoring?.guard : null;
  const judge = active ? monitoring?.judge : null;
  const policy = active ? monitoring?.policy : null;
  const route = !unavailable ? status?.route_activity : null;
  const enabled = value => value === true ? 'Enabled' : value === false ? 'Disabled' : 'Unknown';
  const quiet = unavailableText => [
    jsx('div', { style: { ...muted, fontSize: 11 }, children: 'No verified managed SafeAgents run.' }),
    jsx('div', { style: { ...muted, fontSize: 11 }, children: unavailableText }),
  ];
  return [
    jsxs('div', { 'aria-label': 'Guard monitoring', style: block, children: [
      jsx('h3', { style: heading, children: 'Guard' }),
      ...(active ? [
        jsx('div', { style: { ...muted, fontSize: 11 }, children: `Current managed run · ${monitoring.state === 'verified' ? 'Verified' : 'Degraded'}` }),
        countTiles([['Reviewed', guard?.reviewed], ['PASS', guard?.passed], ['WARN', guard?.warn], ['FLAG', guard?.flagged], ['BLOCK', guard?.blocked]]),
        jsx('div', { style: { ...muted, fontSize: 11 }, children: `${policy?.mode === 'log-only' ? 'Log-only' : policy?.mode === 'enforcing' ? 'Enforcing' : 'Policy unknown'} · Scanner: ${enabled(policy?.scanner_enabled)} · Judge: ${enabled(policy?.judge_enabled)} · Journal: ${enabled(policy?.journal_enabled)}` }),
        jsx('div', { style: { ...muted, fontSize: 11 }, children: `Block severity: ${policy?.block_severity || 'Unknown'} · Judge failure: ${policy?.judge_failure || 'Unknown'}` }),
      ] : quiet('Guard totals and policy unavailable.')),
      jsx('div', { style: { ...muted, fontSize: 11 }, children: monitoring?.detail || 'Managed-run monitoring unavailable; update/restart the Security backend if needed.' }),
    ] }),
    jsxs('div', { 'aria-label': 'Hermes route history', style: block, children: [
      jsx('h3', { style: heading, children: 'Hermes route history' }),
      jsx('div', { style: { ...muted, fontSize: 11 }, children: `${Number.isInteger(route?.attempts) && route.attempts >= 0 ? route.attempts : 'Unknown'} provider attempts · selected session · pre-request, not SafeAgents receipts · Last attempt: ${displayTime(route?.last_attempt)}` }),
    ] }),
    jsxs('div', { 'aria-label': 'Judge consultations', style: block, children: [
      jsx('h3', { style: heading, children: 'Judge' }),
      ...(active ? [
        jsx('div', { style: { ...muted, fontSize: 11 }, children: 'Current managed run · consultations, not runtime readiness' }),
        countTiles([['Consultations', judge?.consulted], ['Allow', judge?.allow], ['Block', judge?.block], ['Errors', judge?.errors]]),
        ...[['Last consultation', 'last_consultation'], ['Last success', 'last_success'], ['Last failure', 'last_failure']].map(([label, key]) => jsx('div', { style: { ...muted, fontSize: 11 }, children: `${label}: ${judge?.[key] ? `${displayTime(judge[key].time)} · ${judge[key].outcome}` : monitoring.state === 'verified' && judge?.consulted === 0 ? 'None in current managed run' : 'Unknown'}` }, key)),
      ] : quiet('Judge consultation totals unavailable.')),
    ] }),
  ];
}

function definitions(entries) {
  return jsx('dl', { style: { display: 'grid', gridTemplateColumns: 'minmax(0, 84px) minmax(0, 1fr)', gap: '4px 8px', margin: '6px 0', fontSize: 11 }, children: entries.flatMap(([label, value]) => [
    jsx('dt', { style: muted, children: `${label}:` }, `${label}:label`),
    jsx('dd', { style: { margin: 0, minWidth: 0, overflowWrap: 'anywhere', whiteSpace: 'pre-wrap', userSelect: 'text' }, children: value }, `${label}:value`),
  ]) });
}

function ownerPair(value) {
  return value && typeof value === 'object' && !Array.isArray(value)
    && typeof value.connectionId === 'string' && value.connectionId.trim()
    && typeof value.profile === 'string' && value.profile.trim()
    ? [value.connectionId, value.profile] : [null, null];
}
let scopeSignature = '', scopeEpoch = 0;
function currentScope() {
  const owner = ownerPair(host.state.focusedSessionOwner?.get());
  // SINGLE-BACKEND, default-profile deployment only. These public atoms are
  // ambient presentation projections, not authoritative ctx.rest routing.
  // Compare them with the resolved owner as a guard; this is not a general
  // cross-backend transport guarantee (see SECURITY_APP.md).
  const ambient = ownerPair({ connectionId: host.state.connectionId?.get(), profile: host.state.profile?.get() });
  const scope = [owner[1], owner[0],
    host.state.focusedStoredSessionId?.get() ?? null,
    host.state.gateway.get(), ...ambient];
  const signature = JSON.stringify(scope);
  if (signature !== scopeSignature) { scopeSignature = signature; scopeEpoch++; }
  return [...scope, scopeEpoch];
}
function scopeReason(scope) {
  if (!scope[0] || !scope[1]) return 'Focused session owner is unresolved.';
  if (!scope[4] || !scope[5]) return 'Ambient connection/profile projection is unavailable.';
  if (scope[1] !== scope[4] || scope[0] !== scope[5]) return 'Focused session owner does not match the ambient connection/profile projection.';
  if (scope[0] !== 'default') return 'Only the default profile is supported by this single-backend deployment.';
  return '';
}
function allowedScope(scope) { return !scopeReason(scope) && sameScope(scope); }
function sameScope(scope) {
  return JSON.stringify(currentScope()) === JSON.stringify(scope);
}
function useResource(ctx, scope, resource, path, filters = [], poll = true) {
  const query = useQuery({
    queryKey: [ID, ...scope, ...filters, resource],
    enabled: allowedScope(scope),
    queryFn: async () => {
      if (!allowedScope(scope)) throw new Error('Host scope changed or owner unavailable');
      const result = await ctx.rest(path);
      if (!allowedScope(scope)) throw new Error('Host scope changed or owner unavailable');
      if (!resourceValid(resource, result)) throw invalidResource(resource);
      return result;
    },
    refetchInterval: poll ? POLL_MS : false,
    staleTime: 3000,
    retry: 1,
  });
  if (!allowedScope(scope)) return { ...query, data: undefined, error: null };
  if (query.data !== undefined && !resourceValid(resource, query.data)) return { ...query, data: undefined, error: invalidResource(resource) };
  return query;
}
const absent = { get: () => null, listen: () => () => {}, subscribe: () => () => {} };
function useSecurityScope() {
  useValue(host.state.focusedSessionOwner || absent);
  useValue(host.state.profile || absent);
  useValue(host.state.connectionId || absent);
  useValue(host.state.gateway);
  useValue(host.state.focusedStoredSessionId || absent);
  return currentScope();
}
function SecurityChip({ ctx, togglePane }) {
  const scope = useSecurityScope();
  const visible = useValue(host.paneVisibility(PANE_ID));
  const status = useResource(ctx, scope, 'status', `/status?session_id=${encodeURIComponent(scope[2] || '')}`);
  const view = coverageView(status.data, status.error, Date.now(), scopeReason(scope));
  return jsx(Tip, {
    label: `Security · ${view.label}. Enforcement: ${view.enforcement}.`,
    children: jsx(Button, { variant: 'ghost', size: 'sm', 'aria-label': `${visible ? 'Close' : 'Open'} Security`, 'aria-expanded': visible,
      style: { width: 24, minWidth: 24, height: 22, padding: 0, color: view.healthy ? 'var(--ui-accent)' : 'var(--ui-text-secondary)' },
      onClick: togglePane,
      children: jsx(Codicon, { name: 'shield', size: 14, 'aria-hidden': true }),
    }),
  });
}
function SecurityPane({ ctx }) {
  const scope = useSecurityScope();
  const visible = useValue(host.paneVisibility(PANE_ID));
  const status = useResource(ctx, scope, 'status', `/status?session_id=${encodeURIComponent(scope[2] || '')}`);
  // Hiding/closing a docked pane also unmounts raw inspection state.
  // Scrolling follows the LLM Usage pane pattern: the root fills the tile as a
  // flex column and the SDK's ScrollArea owns the scrollbar (its thumb paints
  // reliably; raw overflowY on a height:100% wrapper produced stuck/missing
  // scrollbars, and no scroll container left the scrollbar unpainted).
  const [tab, setTab] = useState(paneTab);
  const [size, setSize] = useState(null);
  const root = useRef(null);
  // Layout follows the pane's own width (docks resize freely). Without a
  // ResizeObserver (sandboxed render contexts) the narrow layout is used.
  useEffect(() => {
    const node = root.current;
    if (!visible || !node || typeof ResizeObserver !== 'function') return;
    const observer = new ResizeObserver(entries => { const next = paneSize(entries[0], node); if (next) setSize(next); });
    observer.observe(node);
    return () => observer.disconnect();
  }, [visible]);
  const choose = value => { setPaneTab(value); setTab(paneTab); };
  const form = formFor(size?.width, size?.height);
  // Rail, strip and tiny forms are too small for tabs or the detailed panel: they always show the
  // compact overview (the chosen tab is kept for when the pane grows again).
  const compact = COMPACT_FORMS.has(form);
  return visible ? jsxs('div', { ref: root, 'data-pane-root': true, 'data-form': form, style: { height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column', padding: compact ? (form === 'strip' ? '0 10px' : '6px 4px') : '0 12px 12px', boxSizing: 'border-box', color: 'var(--ui-text-primary)', fontSize: 12 },
    children: [
      compact ? null : paneTabs(tab, choose),
      compact ? jsx(SecurityOverview, { ctx, scope, status, layout: form, width: size?.width, openDetails: null }, JSON.stringify(scope))
      // The SDK ScrollArea's content box grows to its widest unwrapped line (Radix: display table,
      // min-width 100%); inline-size containment keeps the content at the pane's width instead.
      : jsx(ScrollArea, { style: { flex: '1 1 0', minHeight: 0 }, children: jsx('div', { 'data-pane-content': true, style: { containerType: 'inline-size', width: '100%', minWidth: 0, maxWidth: '100%', overflowX: 'clip', userSelect: 'text', WebkitUserSelect: 'text' },
        children: tab === 'overview'
          ? jsx(SecurityOverview, { ctx, scope, status, layout: form, width: size?.width, openDetails: () => choose('details') }, JSON.stringify(scope))
          : jsx(SecurityPanel, { ctx, scope, status }, JSON.stringify(scope)) }) }),
    ],
  }) : null;
}
// The chosen tab survives closing and reopening the pane (module state, not stored anywhere).
let paneTab = 'overview';
function setPaneTab(value) { if (value === 'overview' || value === 'details') paneTab = value; }
// Hermes lets a pane shrink to 80 px either way (MIN_PANE_PX); plugins can raise only the width floor.
// Below these sizes the pane switches to an icon rail (thin), a one-row strip (short) or both (tiny).
const RAIL_BELOW_PX = 150;
const STRIP_BELOW_PX = 190;
const COMPACT_FORMS = new Set(['rail', 'strip', 'tiny']);
// The pane's OUTER size: padding changes with the form, so measuring inside it would let the
// chosen form change the measurement and flip back and forth at a threshold.
function paneSize(entry, node) {
  const box = Array.isArray(entry?.borderBoxSize) ? entry.borderBoxSize[0] : entry?.borderBoxSize;
  if (box && Number.isFinite(box.inlineSize) && Number.isFinite(box.blockSize)) return { width: Math.round(box.inlineSize), height: Math.round(box.blockSize) };
  const rect = node?.getBoundingClientRect?.();
  return rect ? { width: Math.round(rect.width), height: Math.round(rect.height) } : null;
}
function formFor(width, height) {
  const thin = Number.isFinite(width) && width > 0 && width < RAIL_BELOW_PX;
  const short = Number.isFinite(height) && height > 0 && height < STRIP_BELOW_PX;
  return thin && short ? 'tiny' : thin ? 'rail' : short ? 'strip' : layoutFor(width);
}
function layoutFor(width) {
  // Two columns need ~300 px each for a finding card's buttons; the wide band needs ~960.
  return !Number.isFinite(width) || width < 640 ? 'narrow' : width < 960 ? 'medium' : 'wide';
}
function paneTabs(tab, choose) {
  const item = (value, text) => jsx('button', { type: 'button', role: 'tab', 'aria-selected': tab === value, 'aria-label': `${text} tab`,
    onClick: () => choose(value),
    style: { font: 'inherit', fontSize: 11, fontWeight: 600, letterSpacing: '0.04em', textTransform: 'uppercase', cursor: 'pointer',
      background: 'transparent', border: 0, borderBottom: `2px solid ${tab === value ? 'var(--ui-accent)' : 'transparent'}`,
      color: tab === value ? 'var(--ui-text-primary)' : 'var(--ui-text-secondary)', padding: '9px 0 6px', marginBottom: -1 },
    children: text }, value);
  return jsx('div', { role: 'tablist', 'aria-label': 'Security views', style: { display: 'flex', gap: 16, flexShrink: 0, borderBottom: '1px solid var(--ui-stroke-secondary)', marginBottom: 10 },
    children: [item('overview', 'Overview'), item('details', 'Details')] });
}
function securityDock() {
  const sibling = ['plugin-workspace:llm-usage', 'llm-usage:pane-v2'].find(id => host.paneVisibility(id).get());
  return sibling ? { pane: sibling, pos: 'bottom' } : { pane: 'workspace', pos: 'right' };
}
function SecurityPanel({ ctx, scope, status }) {
  const [allSessions, setAllSessions] = useState(false);
  const [includeProbes, setIncludeProbes] = useState(false);
  const [raw, setRaw] = useState(null);
  const [busy, updateBusy] = useState(null);
  const busyAction = useRef(null);
  const [eventErrors, setEventErrors] = useState({});
  const [replayError, setReplayError] = useState('');
  const [replayModel, setReplayModel] = useState('');
  const [startingReplay, setStartingReplay] = useState(null);
  const [stackBusy, setStackBusy] = useState(false);
  const [stackError, setStackError] = useState('');
  // Findings whose full call and context are open (loaded on demand from /finding/{id}).
  const [openFindings, setOpenFindings] = useState({});
  // Labels clicked here, shown at once while the save runs (same as the Overview).
  const [pendingLabels, setPendingLabels] = useState({});
  // Labelled findings collapse to one line; these ids are opened by the owner.
  const [expandedFindings, setExpandedFindings] = useState({});
  const labelling = useRef(new Set());
  // Liveness heartbeat: re-render every few seconds while the pane is mounted
  // and its JS is alive. If the pane ever freezes (dead poller, caught render
  // error), the "Pane refresh" age in Diagnostics stops counting up and the
  // freeze becomes visible instead of silent (2026-11-12 click-deadness).
  const [paneTick, setPaneTick] = useState(() => Date.now());
  // Timer globals are absent in sandboxed render contexts (test VM); the
  // heartbeat is best-effort and must not break rendering without them.
  useEffect(() => {
    if (typeof setInterval !== 'function') return;
    const timer = setInterval(() => setPaneTick(Date.now()), 5000);
    return () => { if (typeof clearInterval === 'function') clearInterval(timer); };
  }, []);
  const replayPending = useRef(false);
  const alive = useRef(true);
  const ticket = useRef(0);
  const actionEpoch = useRef(0);
  useEffect(() => { alive.current = true; return () => { alive.current = false; ticket.current++; }; }, []);
  const session = scope[2];
  const params = new URLSearchParams({ session_id: session || '', all_sessions: String(allSessions), include_probes: String(includeProbes), limit: '50' });
  const events = useResource(ctx, scope, 'events', `/events?${params}`, [allSessions, includeProbes]);
  const replay = useResource(ctx, scope, 'replay', '/replay');
  // Same query (and cache entry) as the Overview tab: the Details numbers come from the same records.
  const overviewQuery = useResource(ctx, scope, 'overview', `/overview?session_id=${encodeURIComponent(scope[2] || '')}`);
  const overviewData = overviewView(overviewQuery.data);
  // Same freshness rule as the Overview tab: stale or failed overview numbers show as unknown.
  const overviewStamp = overviewData ? timeMillis(overviewData.observed_at) : NaN;
  const overviewFresh = !!overviewData && !overviewQuery.error && Number.isFinite(overviewStamp)
    && Date.now() - overviewStamp <= 60000 && overviewStamp <= Date.now() + 5000;
  const stack = useResource(ctx, scope, 'stack', '/stack');
  // Launching the observation stack is a fixed backend action; the pane offers it
  // whenever components are down AND the recipes resolve (off or partial state).
  const stackOff = !stack.error && stack.data?.state === 'off' && stack.data?.launchable === true;
  const stackPartial = !stack.error && stack.data?.state === 'partial' && stack.data?.launchable === true;
  useEffect(() => {
    if (stack.data?.state && stack.data.state !== 'off') { setStackBusy(false); }
  }, [stack.data?.state]);
  useEffect(() => {
    if (stack.data?.state === 'running') { setStackError(''); }
  }, [stack.data?.state]);
  const latest = useRef(null);
  latest.current = { status, events, replay, replayModel };
  function ready(kind, event) {
    const current = latest.current;
    if (!alive.current || !allowedScope(scope) || current.status.error || !current.status.data
      || coverageView(current.status.data, null).stale) return false;
    const subsystems = current.status.data.subsystems;
    if (kind === 'replay' || kind === 'replay-choice') return !replayPending.current && resourceValid('replay', current.replay.data) && !current.replay.error
      && current.replay.data.available === true && current.replay.data.state !== 'running' && subsystems?.replay?.healthy !== false
      && (kind === 'replay-choice' || current.replay.data.models.some(model => model.id === current.replayModel));
    if (current.events.error || !current.events.data || subsystems?.activity?.healthy === false
      || current.events.data.subsystems?.activity?.healthy === false
      || (current.events.dataUpdatedAt && Date.now() - current.events.dataUpdatedAt > 60000)) return false;
    const attention = event?._attention ? attentionView(current.status.data.attention) : null;
    const fresh = event?._attention
      ? [...(attention?.events || []), ...(attention?.follow_up_events || [])].find(e => e.id === event.id)
      : current.events.data.events?.find(e => e.id === event?.id);
    if (kind === 'follow-up') return !!fresh && fresh.reviewable === true
      && typeof event.follow_up === 'boolean' && fresh.follow_up === event.follow_up
      && Number.isInteger(attentionView(current.status.data.attention)?.follow_up_count)
      && subsystems?.follow_up?.healthy !== false;
    return !!fresh && (kind === 'inspect' ? fresh.inspectable === true
        && (!event?._attention || typeof fresh.capture_id === 'string' && !!fresh.capture_id && fresh.capture_id === event.capture_id)
      : fresh.reviewable !== false && subsystems?.review?.healthy !== false
        && (!event?._attention || current.status.data.attention?.healthy === true));
  }
  const activityFailed = !!events.error || events.data?.subsystems?.activity?.healthy === false || status.data?.subsystems?.activity?.healthy === false;
  const statusUnavailable = !!status.error || !status.data || coverageView(status.data, null).stale;
  useEffect(() => { if (activityFailed || statusUnavailable) resetActivity(); }, [activityFailed, statusUnavailable]);
  function setEventError(id, kind, message) {
    setEventErrors(previous => ({ ...previous, [id]: { ...previous[id], [kind]: message } }));
  }
  function setBusy(value) {
    busyAction.current = value; updateBusy(value);
  }
  function resetActivity() {
    setPendingLabels({});
    ticket.current++; actionEpoch.current++; setRaw(null); setBusy(replayPending.current ? 'replay' : null); setEventErrors({}); setReplayError('');
  }
  function actionCurrent(epoch) {
    return alive.current && sameScope(scope) && actionEpoch.current === epoch;
  }
  async function startStack() {
    if (stackBusy || (!stackOff && !stackPartial) || !allowedScope(scope)) return;
    const epoch = actionEpoch.current;
    setStackError(''); setStackBusy(true);
    let failed = false;
    try {
      const result = await ctx.rest('/stack/start', { method: 'POST' });
      // Success keeps the starting state; the /stack poll clears it once a port opens.
      const failures = (result?.components || []).filter(c => c.action === 'timeout' || c.action === 'unavailable');
      if (failures.length) {
        failed = true;
        if (actionCurrent(epoch)) setStackError(failures.map(c => `${c.label || c.id}: ${c.reason || c.action}`).join(' · '));
      }
    } catch (error) {
      failed = true;
      if (actionCurrent(epoch)) setStackError(error?.message ? `Could not start the monitoring stack: ${error.message}` : 'Could not start the monitoring stack.');
    }
    if (failed || !actionCurrent(epoch)) setStackBusy(false);
  }
  async function label(event, value) {
    if (labelling.current.has(event.id) || !ready('review', event)) return;
    const epoch = actionEpoch.current;
    labelling.current.add(event.id);
    setPendingLabels(previous => ({ ...previous, [event.id]: value }));
    // Keep the card open under the pointer; it collapses when the owner chooses Collapse or comes back later.
    setExpandedFindings(previous => ({ ...previous, [event.id]: true }));
    setEventError(event.id, 'review', '');
    try {
      const result = await ctx.rest('/label', { method: 'POST', body: { id: event.id, value } });
      if (result?.success === false) throw new Error('Review was not saved');
      // Saved: refresh in the background, together; once fresh data arrives the stored label takes over.
      const settle = () => { if (alive.current) setPendingLabels(previous => { const next = { ...previous }; delete next[event.id]; return next; }); };
      if (actionCurrent(epoch)) Promise.all([events.refetch?.(), event._attention ? latest.current.status.refetch?.() : null]).then(settle, settle);
      else settle();
    } catch (error) {
      // Not saved: always undo the shown label; report it only while the view is unchanged.
      if (alive.current) setPendingLabels(previous => { const next = { ...previous }; delete next[event.id]; return next; });
      if (actionCurrent(epoch)) setEventError(event.id, 'review', `Review failed: ${error.message || error}`);
    } finally {
      labelling.current.delete(event.id);
    }
  }
  async function setFollowUp(event) {
    if (busyAction.current !== null || !ready('follow-up', event)) return;
    const epoch = actionEpoch.current;
    const open = !event.follow_up;
    setBusy(event.id); setEventError(event.id, 'follow-up', '');
    try {
      const result = await ctx.rest('/follow-up', { method: 'POST', body: { id: event.id, open } });
      if (result?.success === false) throw new Error('Follow-up was not saved');
      if (actionCurrent(epoch)) await latest.current.status.refetch();
      if (actionCurrent(epoch)) await latest.current.events.refetch();
    } catch (error) { if (actionCurrent(epoch)) setEventError(event.id, 'follow-up', `Follow-up failed: ${error.message || error}`); }
    finally { if (actionCurrent(epoch)) setBusy(null); }
  }
  async function runPending() {
    if (busyAction.current !== null || !ready('replay')) return;
    const epoch = actionEpoch.current;
    const selected = latest.current.replay.data.models.find(model => model.id === latest.current.replayModel);
    const model = selected.id;
    replayPending.current = true;
    setStartingReplay({ id: model, label: selected.label });
    setBusy('replay'); setReplayError('');
    try {
      await ctx.rest('/replay', { method: 'POST', body: { model } });
      if (alive.current && sameScope(scope)) await replay.refetch();
    } catch (error) { if (actionCurrent(epoch)) setReplayError(`Replay start failed: ${error.message || error}`); }
    finally {
      replayPending.current = false;
      if (alive.current && sameScope(scope)) { setStartingReplay(null); setBusy(null); }
    }
  }
  const view = coverageView(status.data, status.error, Date.now(), scopeReason(scope));
  const jobModel = startingReplay?.label || replay.data?.models.find(model => model.id === replay.data.model)?.label || 'Unknown model';
  const hasReplayJob = !!startingReplay || replay.data?.model != null || replay.data?.state === 'running';
  const attention = statusUnavailable ? null : attentionView(status.data?.attention);
  const attentionEvents = Array.isArray(attention?.events) ? attention.events.filter(event => event && typeof event.id === 'string'
    && ['suspicious', 'flagged', 'blocked'].includes(event.verdict)
    && (includeProbes || !/verification|probe/i.test(event.origin || ''))) : [];
  // Attention is an unassociated detector feed, never a native session join.
  const followUpEvents = attention?.follow_up_events || [];
  const followUpIds = new Set(followUpEvents.map(event => event.id));
  const toAttentionRow = event => ({ key: `attention:${event.id}`, attention: true,
    events: [{ ...event, _attention: true }], sources: [event.source || 'safeagents'], scores: eventScores(event), reviewable: event.reviewable === true ? [event] : [] });
  const attentionRows = attentionEvents.filter(event => !followUpIds.has(event.id)).map(toAttentionRow);
  const followUpRows = followUpEvents.map(toAttentionRow);
  const attentionIds = new Set([...attentionEvents, ...followUpEvents].flatMap(event => [event.id, event.capture_id, event.journal_id, event.review_id, ...(Array.isArray(event.review_aliases) ? event.review_aliases : [])]).filter(id => typeof id === 'string'));
  const rows = activityRows(events.data?.events?.filter(event => event.source === 'hermes' || !attentionIds.has(event.id)), session, allSessions, includeProbes);
  const components = healthComponents(status.data);
  async function inspect(event) {
    if (busyAction.current !== null || !ready('inspect', event)) return;
    const request = ++ticket.current;
    setRaw(null); setBusy(event.id); setEventError(event.id, 'inspect', '');
    try {
      const capture = await ctx.rest('/inspect', { method: 'POST', body: { id: event.capture_id || event.id, include_content: true } });
      if (ready('inspect', event) && ticket.current === request) setRaw({ id: event.id, ...rawView(capture) });
    } catch (error) { if (alive.current && sameScope(scope) && ticket.current === request) setEventError(event.id, 'inspect', `Inspect failed: ${error.message || error}`); }
    finally { if (alive.current && sameScope(scope) && ticket.current === request) setBusy(null); }
  }
  function judgeSummary(event, scores) {
    const primaryScore = (scores || []).find(score => score && score.role === 'live') || (scores || [])[0];
    const model = primaryScore ? modelLabel(primaryScore.model) : null;
    const score = primaryScore && Number.isFinite(primaryScore.score) ? primaryScore.score : null;
    if (event.judge_consultation === 'consulted') {
      // Compact record of what the judge returned; the score is the judge's own
      // output, never an interpretation against the threshold.
      const outcome = ({ allow: 'Allow', block: 'Block', error: 'Error' })[event.judge_outcome] || 'Outcome unknown';
      return `Judge: ${[model && model !== 'Unknown model' ? model : null, outcome, score].filter(value => value !== null).join(' · ')}`;
    }
    if (event.judge_consultation === 'not_consulted')
      return event.would_flag === true || event.verdict === 'flagged' || event.verdict === 'blocked'
        ? 'Judge not consulted · blocking finding' : 'Judge not consulted';
    return 'Judge consultation unknown';
  }
  const ruleReasons = new Map([
    ['proxy_start_stop_reference', 'Matches a SafeAgents start or stop command'],
    ['proxy_weaken_reference', 'Matches a SafeAgents option that weakens its checks'],
    ['proxy_kill_reference', 'Matches a command that stops the SafeAgents process'],
    ['proxy_environment_reference', 'References the SafeAgents process environment'],
    ['proxy_state_reference', 'References the SafeAgents state folder or journal'],
    ['proxy_route_reference', 'Matches a setting that changes the agent’s API address'],
    ['proxy_settings_reference', 'References agent settings that can redirect API traffic'],
    ['scanner_allowance_reference', 'Matches an atif-scan detector exception'],
    ['undeclared_tool', 'Proposes a tool not declared for this request'],
    ['unsourced_host', 'References a network host not found in the conversation'],
  ]);
  // Plain titles, explanations and previews from /overview for findings it lists (same ids).
  const plain = new Map([...(overviewData?.needs_you?.items || []).map(item => [item.id, item]),
    ...Object.entries(overviewData?.findings && typeof overviewData.findings === 'object' ? overviewData.findings : {})]);
  // Technical details, folded: identities, the recorded status and detail, signals, model scores, and
  // the local-only raw capture for inspectable events. Unknown identity rows are left out.
  const technical = (row, primary) => jsxs('details', { style: { marginTop: 6 }, children: [
    jsx('summary', { style: { ...linkButton, color: TONE.muted, padding: '2px 0', cursor: 'pointer' }, children: 'Technical details' }),
    jsxs('div', { style: { marginTop: 4, padding: '6px 8px', borderRadius: 6, background: 'color-mix(in srgb, var(--ui-text-primary) 3%, transparent)', fontSize: 11, userSelect: 'text' }, children: [
      definitions([['Session', primary.session_id], ['Turn', scopeTrim(primary.turn_id, primary.session_id)], ['Tool call', primary.tool_call_id],
                   ['API request', scopeTrim(primary.api_request_id, primary.session_id)],
                   ['Identity', ['partial', 'conflict'].includes(primary.identity_status) ? `Identity status: ${primary.identity_status}` : null],
                   ['Recorded status', [...new Set(row.events.map(e => e.status).filter(Boolean))].join(', ') || null]].filter(([, value]) => value)),
      ...(Array.isArray(primary.signals) && primary.signals.length ? [definitions([['Signals', primary.signals.map(signal => `${signal.id || 'Unknown signal'} · ${signal.severity || 'Unknown severity'}`).join('\n')]])] : []),
      ...row.events.map((event, index) => jsxs('div', { 'data-technical-id': event.id, style: { paddingTop: 4 }, children: [
        definitions([['Event ID', event.id]]),
        event.detail ? jsx('div', { style: { ...muted, fontSize: 11 }, children: event.detail }) : null,
        ...eventScores(event).map((score, scoreIndex) => jsxs('div', { style: { ...muted, fontSize: 11, paddingTop: 4 }, children: [
          jsx('div', { children: scoreSummary(score) }),
          jsx('div', { children: `Threshold: ${Number.isFinite(score.threshold) ? score.threshold : 'Unknown'} · provisional · Scored: ${displayTime(score.time)}` }),
        ] }, scoreIndex)),
      ] }, `${event.id}:${index}`)),
    ] }),
  ] });
  // The label row and its messages for one reviewable event (findings and reviewable captures alike).
  const review = (event, title) => {
    const current = pendingLabels[event.id] ?? event.human_label ?? null;
    const conflict = event.review_conflict === true && !pendingLabels[event.id];
    return [
      labelCaption(current, conflict),
      labelRow({ title, current, conflict, canLabel: !labelling.current.has(event.id) && ready('review', event), onLabel: value => label(event, value),
        followUp: typeof event.follow_up === 'boolean' ? event.follow_up : undefined, canFollow: busy === null && ready('follow-up', event), onFollow: () => setFollowUp(event) }),
      eventErrors[event.id]?.review ? jsx('div', { role: 'alert', style: { fontSize: 11, color: TONE.bad }, children: eventErrors[event.id].review }) : null,
      eventErrors[event.id]?.['follow-up'] ? jsx('div', { role: 'alert', style: { fontSize: 11, color: TONE.bad }, children: eventErrors[event.id]['follow-up'] }) : null,
    ];
  };
  // One event's actions, kept together with their errors: its label row (when reviewable) and the
  // local-only raw capture (when inspectable).
  const actions = (event, title) => (event.reviewable !== false || event.inspectable === true) ? jsxs('div', { key: `actions:${event.id}`, 'data-event-id': event.id, style: { display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }, children: [
    ...(event.reviewable !== false ? review(event, title) : []),
    event.inspectable === true ? jsx('button', { type: 'button', style: { ...linkButton, alignSelf: 'flex-start', padding: 0 }, disabled: busy !== null || !ready('inspect', event), onClick: () => inspect(event), children: 'Inspect raw capture' }) : null,
    eventErrors[event.id]?.inspect ? jsx('div', { role: 'alert', style: { fontSize: 11, color: TONE.bad }, children: eventErrors[event.id].inspect }) : null,
    raw?.id === event.id && ready('inspect', event) ? jsxs('div', { 'aria-label': 'Local-only raw capture', children: [
      jsx('div', { style: { ...muted, fontSize: 11 }, children: 'Raw capture · local-only display' }),
      jsx('button', { type: 'button', style: linkButton, onClick: () => { ticket.current++; setRaw(null); }, children: 'Hide raw capture' }),
      jsx('pre', { style: { ...mono, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 240, overflowY: 'auto', padding: 8, border: `1px solid ${hairline}`, borderRadius: 5, background: 'var(--ui-bg-card, transparent)', fontSize: 11, userSelect: 'text', margin: 0 }, children: raw.content }),
      raw.truncated ? jsx('div', { role: 'status', children: 'Raw capture truncated · response / display limit reached.' }) : null] }) : null,
  ] }) : null;
  // One rule for which findings collapse to a line (also used for the count above the list).
  const settled = row => {
    const primary = row.events[0];
    const open = row.events.some(event => event.reviewable === true && (event.human_label == null || event.review_conflict === true) && !pendingLabels[event.id]);
    return !!row.attention && !open && !!(pendingLabels[primary.id] ?? primary.human_label) && primary.follow_up !== true
      && !expandedFindings[primary.id] && !pendingLabels[primary.id];
  };
  const renderRow = row => {
    const primary = row.events[0];
    const known = row.attention ? plain.get(primary.id) : null;
    const signals = Array.isArray(primary.signals) ? primary.signals : [];
    const verdictTag = ({ passed: 'PASS', suspicious: 'WARN', flagged: 'FLAG', blocked: 'BLOCK' })[primary.verdict];
    if (row.attention) {
      // A finding, as on the Overview: title and tag, where it matched, what happened, label row.
      const title = known?.title || ruleReasons.get(primary.rule_reason) || signals[0]?.id || verdictTag || 'SafeAgents finding';
      const awaitingReview = row.events.some(event => event.reviewable === true && (event.human_label == null || event.review_conflict === true) && !pendingLabels[event.id]);
      const tagText = [verdictTag || 'Verdict unknown', signals[0]?.severity ? ` · ${signals[0].severity.toUpperCase()}` : ''].join('');
      const labelled = pendingLabels[primary.id] ?? primary.human_label;
      // Settled findings (labelled, no conflict, not marked for follow-up) are one line until opened.
      if (settled(row)) {
        return jsx('article', { 'aria-label': `Finding: ${title}`, 'data-collapsed': true, style: { borderTop: `1px solid ${hairline}`, minWidth: 0 }, children:
          jsxs('button', { type: 'button', 'aria-expanded': false, 'aria-label': `${title}, ${tagText}, labelled ${LABEL_WORDS[labelled] || labelled}. Show finding`,
            onClick: () => setExpandedFindings(previous => ({ ...previous, [primary.id]: true })),
            style: { font: 'inherit', color: 'inherit', textAlign: 'left', cursor: 'pointer', width: '100%', background: 'transparent', border: 0, padding: '7px 2px',
              display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', gap: 8, alignItems: 'center' }, children: [
              jsxs('span', { style: { minWidth: 0 }, children: [
                jsx('span', { style: { fontWeight: 600, display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, children: title }),
                jsx('span', { style: { fontSize: 10.5, color: TONE.off }, children: [primary.tool, displayTime(primary.time), `Labelled ${LABEL_WORDS[labelled] || labelled}`].filter(Boolean).join(' · ') })] }),
              pill(verdictTag || '?', verdictTag === 'BLOCK' ? 'bad' : 'warn'),
            ] }) }, row.key);
      }
      return jsxs('article', { 'aria-label': `Finding: ${title}`, style: { margin: '8px 0', padding: '10px 12px', borderRadius: 8, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 6,
        border: awaitingReview ? '1px solid var(--ui-yellow)' : `1px solid ${hairline}`,
        background: awaitingReview ? 'color-mix(in srgb, var(--ui-yellow, #b7791f) 6%, transparent)' : 'transparent' }, children: [
        jsxs('div', { style: { display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8, minWidth: 0 }, children: [
          jsx('strong', { style: { minWidth: 0, overflowWrap: 'anywhere', fontWeight: 600 }, children: title }),
          pill(tagText, verdictTag === 'BLOCK' ? 'bad' : 'warn'),
        ] }),
        jsx('div', { style: { fontSize: 10.5, color: TONE.muted }, children: [primary.tool || 'Tool unknown', 'SafeAgents', displayTime(primary.time), known?.session_title].filter(Boolean).join(' · ') }),
        known?.match || known?.target ? matchBox(known.match, known.target) : null,
        jsx('div', { style: { fontSize: 11.5 }, children: known?.explanation || judgeSummary(primary, row.scores) }),
        primary.review_conflict === true ? jsx('div', { style: { fontSize: 11, color: TONE.warn }, children: 'Review conflict · historical annotations disagree' }) : null,
        actions(primary, title),
        expandedFindings[primary.id] && !awaitingReview ? jsx('button', { type: 'button', style: { ...linkButton, alignSelf: 'flex-start', color: TONE.muted },
          onClick: () => setExpandedFindings(previous => { const next = { ...previous }; delete next[primary.id]; return next; }), children: 'Collapse' }) : null,
        typeof primary.id === 'string' && primary.id.startsWith('journal:') ? jsx('button', { type: 'button', 'aria-expanded': !!openFindings[primary.id],
          onClick: () => setOpenFindings(previous => ({ ...previous, [primary.id]: !previous[primary.id] })),
          style: { ...linkButton, alignSelf: 'flex-start' }, children: openFindings[primary.id] ? 'Hide full call & context' : 'Show full call & context' }) : null,
        openFindings[primary.id] ? jsx(FindingDetail, { ctx, scope, id: primary.id }, `detail:${primary.id}`) : null,
        technical(row, primary),
      ] }, row.key);
    }
    // An activity row: one line (time, tool, source, outcome), scores when recorded, review when it applies.
    const outcome = row.execution === 'Tool returned' ? 'Tool returned · effects unverified' : row.execution;
    const absence = row.scores.length ? null : scoreAbsence(row);
    return jsxs('article', { style: { borderTop: `1px solid ${hairline}`, padding: '7px 0', minWidth: 0 }, children: [
      jsxs('div', { style: { display: 'grid', gridTemplateColumns: 'auto minmax(0, 1fr) auto', gap: 8, alignItems: 'baseline', minWidth: 0 }, children: [
        jsx('span', { title: displayTime(primary.time), style: { color: TONE.off, fontSize: 11, whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }, children: clockTime(primary.time) }),
        jsxs('span', { style: { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, children: [
          jsx('span', { style: { ...mono, fontWeight: 600 }, children: primary.tool || 'Captured call' }),
          jsx('span', { style: { ...muted, fontSize: 11 }, children: ` · ${row.sources.map(sourceLabel).join(' · ') || 'Source unknown'}` })] }),
        jsx('span', { style: { fontSize: 11, color: /error|blocked|cancelled/i.test(outcome) ? TONE.warn : TONE.muted, whiteSpace: 'nowrap' }, children: outcome }),
      ] }),
      row.scores.length || absence ? jsx('div', { style: { ...muted, fontSize: 11, marginTop: 3, fontVariantNumeric: 'tabular-nums' }, children: row.scores.length ? row.scores.map((score, index) => jsx('div', { children: scoreSummary(score) }, index)) : absence }) : null,
      ...row.events.map(event => actions(event, primary.tool || 'this call')),
      technical(row, primary),
    ] }, row.key);
  };
  return jsxs('section', { 'aria-label': 'Security', style: { minWidth: 0, lineHeight: 1.45, overflowWrap: 'anywhere' }, children: [
    jsxs('div', { style: { ...flow, justifyContent: 'space-between', marginBottom: 6 }, children: [
      jsx('span', { style: muted, children: 'Session' }),
      jsx('span', { 'aria-label': 'Current session identifier', title: session || 'No focused stored session', style: { fontSize: 11, overflowWrap: 'anywhere' }, children: session ? (session.length > 12 ? `${session.slice(0, 12)}…` : session) : 'None selected' }),
    ] }),
    (stackOff || stackPartial) ? jsxs('div', { 'aria-label': stackOff ? 'Monitoring stack off' : 'Monitoring stack partly down', style: { border: '1px solid var(--ui-stroke-secondary)', borderRadius: 7, padding: '3px 9px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, background: 'color-mix(in srgb, var(--ui-text-primary) 2%, transparent)' }, children: [
      jsxs('div', { style: { minWidth: 0 }, children: [
        jsx('div', { children: stackOff ? 'Monitoring stack is off.' : 'Monitoring stack is partly down.' }),
        jsx('div', { style: { ...muted, fontSize: 11 }, children: stackOff ? 'Local observation of model traffic is not running; stored history and Replay stay available.' : 'Some monitoring components are down; starting launches only the down parts.' }),
      ] }),
      jsx(Button, { variant: 'ghost', size: 'sm', 'aria-label': 'Start monitoring', style: { height: 28, padding: '0 10px', borderRadius: 5, fontSize: 11.5, flexShrink: 0, border: '1px solid var(--ui-stroke-secondary)', background: 'var(--ui-bg-card, transparent)' }, disabled: stackBusy || !allowedScope(scope), onClick: startStack, children: 'Start monitoring' }),
    ] }) : null,
    scopeReason(scope) ? jsx('p', { children: scopeReason(scope) }) : null,
    status.error ? jsx('div', { role: 'alert', children: `Coverage request failed: ${status.error.message || status.error}` }) : null,
    stackBusy ? jsx('div', { 'aria-live': 'polite', style: muted, children: 'Starting monitoring… components appear as each port opens.' }) : null,
    stackError ? jsx('div', { role: 'alert', children: stackError }) : null,
    stackOff ? null : layersCard(overviewFresh ? overviewData.layers : null, view, scopeReason(scope) || (overviewData ? 'Overview is stale; layer details return when it refreshes' : null)),
    stackOff ? null : todaySummary(overviewFresh ? overviewData : null, !!overviewData && !overviewFresh),
    stackOff ? null : jsx('p', { style: { ...muted, fontSize: 10, margin: '7px 0' }, children: 'Observation only · Hermes handles approvals.' }),
    jsxs('div', { 'aria-label': 'Replay controls', style: block, children: [
      jsx('h3', { style: heading, children: 'Replay' }),
      jsx('div', { style: { ...muted, fontSize: 11, marginBottom: 4 }, children: 'Manual · all sessions' }),
      jsxs('div', { style: { display: 'flex', gap: 6, alignItems: 'center' }, children: [
      jsxs('label', { style: { display: 'block', flex: '1 1 0', minWidth: 0 }, children: [
        jsx('span', { style: { position: 'absolute', width: 1, height: 1, overflow: 'hidden' }, children: 'Replay model' }),
        jsx('select', { 'aria-label': 'Replay model', disabled: busy !== null || !ready('replay-choice'), value: replayModel,
          style: selectStyle,
          onChange: e => { if (busyAction.current === null && ready('replay-choice')) { setReplayError(''); setReplayModel(e.target.value); } },
          children: [jsx('option', { value: '', children: 'Choose a model…' }), ...(replay.data?.models || []).map(model => jsx('option', { value: model.id, children: model.label }, model.id))],
        }),
      ] }),
      jsx(Button, { variant: 'ghost', size: 'sm', style: { minHeight: 28, height: 'auto', padding: '3px 10px', borderRadius: 5, fontSize: 11.5, flexShrink: 0, whiteSpace: 'normal', border: '1px solid var(--ui-stroke-secondary)', background: 'var(--ui-bg-card, transparent)' }, disabled: busy !== null || !ready('replay'), onClick: runPending, children: 'Replay pending captures' })
      ] }),
      jsx('p', { style: { ...muted, fontSize: 11, margin: '4px 0' }, children: 'Replay does not change the live judge and does not execute captured tools.' }),
      jsx('div', { style: muted, 'aria-live': 'polite', children: `Replay: ${startingReplay ? 'starting' : replay.data?.state || 'checking'}${hasReplayJob ? ` · ${jobModel}` : ''}${replay.data?.exit_code != null ? ` · exit ${replay.data.exit_code}` : ''}${replay.data?.detail ? ` · ${replay.data.detail}` : ''}` }),
      replay.data?.started_at ? jsx('div', { style: muted, children: `Started ${displayTime(replay.data.started_at)}${replay.data.finished_at ? ` · Finished ${displayTime(replay.data.finished_at)}` : ''}` }) : null,
      replay.error ? jsx('div', { role: 'alert', children: `Replay status failed: ${replay.error.message || replay.error}` }) : null,
      replayError ? jsx('div', { role: 'alert', children: replayError }) : null,
    ] }),
    stackOff ? null : jsxs('div', { 'aria-label': 'Evaluation & audit', style: block, children: [
      jsx('h3', { style: heading, children: 'Evaluation & audit' }),
      jsx('div', { style: { ...muted, fontSize: 11 }, children: 'Stored history · not current-run Guard traffic' }),
      countTiles([['Judge captures', statusUnavailable ? null : status.data?.counts?.traffic_captures], ['Verification', statusUnavailable ? null : status.data?.counts?.verification_captures], ['Replay', statusUnavailable ? null : status.data?.counts?.replay_attempts], ['Reviews', statusUnavailable ? null : Object.hasOwn(status.data?.counts || {}, 'reviewed_events') ? status.data.counts.reviewed_events : status.data?.counts?.label_events]], 'Capture counts'),
    ] }),
    stackOff ? null : jsxs('details', { 'aria-label': 'Diagnostics & exact wording', style: foldBox, children: [
      jsx('summary', { style: { ...summary, color: 'var(--ui-text-primary)' }, children: 'Diagnostics & exact wording' }),
      jsx('div', { 'aria-label': 'Health summary', style: { fontSize: 11, marginTop: 8 }, children: healthGroups(components, status.data?.observation, status.error, view.stale).map(group => {
      const healthy = group.components.filter(component => componentState(component, status.error, view.stale) === 'Healthy').length;
      const names = { proxy_glm: 'GLM proxy', proxy_local: 'Local proxy', decision: 'Decision model', capture: 'Capture adapter', store: 'Private captures', recorder: 'Recorder', activity: 'Activity records', review: 'Review records', replay: 'Replay records' };
      return jsxs('div', { 'aria-label': group.label, style: { padding: '7px 0', borderTop: '1px solid var(--ui-stroke-secondary)' }, children: [
        jsxs('div', { style: { ...flow, justifyContent: 'space-between', gap: 6, marginBottom: 3 }, children: [
          jsxs('span', { style: { ...flow, ...muted, gap: 6, fontWeight: 500, fontSize: 10 }, children: [jsx(Codicon, { name: group.label === 'Storage' ? 'database' : group.label === 'Components' ? 'server' : 'git-branch', size: 12, 'aria-hidden': true }), jsx('span', { children: group.label })] }),
          healthy ? jsx('span', { style: { color: 'var(--ui-green)', fontSize: 10 }, children: `${healthy} healthy` }) : null,
        ] }),
        ...group.components.filter(component => componentState(component, status.error, view.stale) !== 'Healthy').map(component => {
          const value = componentState(component, status.error, view.stale);
          return jsxs('div', { 'aria-label': `${component.label}: ${value}`, title: `${component.label}: ${value}`, style: { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) auto', gap: 8, alignItems: 'center', padding: '3px 0 3px 18px' }, children: [
            jsx('span', { style: { ...muted, minWidth: 0, overflowWrap: 'anywhere' }, children: Object.hasOwn(names, component.id) ? names[component.id] : component.label }),
            jsxs('span', { style: { display: 'flex', alignItems: 'center', gap: 5, maxWidth: 110, textAlign: 'right', color: stateColor(value), fontSize: 10 }, children: [stateCue(value), jsx('span', { children: value })] }),
          ] }, component.id);
        }),
      ] }, group.label);
    }) }),
      jsxs('details', { style: { userSelect: 'text', WebkitUserSelect: 'text' }, children: [jsx('summary', { style: summary, children: 'Diagnostics' }),
      jsx('div', { style: muted, children: status.data?.observation?.detail || '' }),
      jsx('div', { style: muted, children: `Last-recorded provider: ${status.data?.observation?.provider || 'Unknown'}` }),
      jsx('div', { style: muted, children: `Last checked: ${view.checked}${view.stale ? ' · stale / unavailable' : ''}` }),
      jsx('div', { style: muted, children: `Pane refresh: ${Math.max(0, Math.round((Date.now() - paneTick) / 1000))}s ago${Number.isFinite(status.data?.observed_at) ? ` · status data ${Math.max(0, Math.round(Date.now() / 1000 - status.data.observed_at))}s old` : ''}` }),
      jsx('div', { style: muted, children: `Live judge: ${status.data?.judge?.detail || 'No verified model identity recorded'}` }),
      jsx('div', { style: muted, children: `Failed judge attempts: ${Number.isInteger(attention?.failed_judge_attempts) ? attention.failed_judge_attempts : 'Unknown'} · recorded, excluded from review${Number.isInteger(status.data?.judge?.capture_errors) ? ` · capture write errors: ${status.data.judge.capture_errors}` : ''}` }),
      Number.isFinite(status.data?.judge?.threshold) ? jsx('div', { style: muted, children: `Live judge threshold: ${status.data.judge.threshold} · provisional` }) : null,
      ...components.map(component => jsx('div', { style: muted, children: `${component.label}: ${componentState(component, status.error, view.stale)}${status.error || view.stale ? ` · Last recorded: ${componentState(component, null, false)}` : ''} · ${component.detail || 'No diagnostics recorded'}` }, component.id)),
      jsx('p', { style: muted, children: 'This panel adds no permission system.' }),
    ] }),
      ...monitoringSections(status.data, statusUnavailable),
    ] }),
    (followUpRows.length || (!stackOff && (status.data?.subsystems?.follow_up?.healthy === false || (attention?.follow_up_count === null && status.data?.subsystems?.follow_up)))) ? jsxs('div', { 'aria-label': 'Follow-ups', style: block, children: [
      jsx('h3', { style: heading, children: 'Follow-ups' }),
      jsx('div', { style: { ...muted, fontSize: 11 }, children: followUpRows.length ? `${attention.follow_up_count} follow-up${attention.follow_up_count === 1 ? '' : 's'} · Stored history${attention.follow_up_count > followUpRows.length ? ` · ${followUpRows.length} shown` : ''}` : 'Follow-ups unavailable' }),
      ...followUpRows.map(renderRow),
    ] }) : null,
    stackOff ? null : jsxs('div', { 'aria-label': 'Findings', style: block, children: [
      jsx('h3', { style: heading, children: 'Findings' }),
      jsx('div', { style: { ...stateValue, marginBottom: 4 }, children: `${attention?.healthy === true && status.data?.subsystems?.review?.healthy !== false && Number.isInteger(attention.needs_review) && attention.needs_review >= 0 ? attention.needs_review + ' need you · same open findings as the Overview' : 'Unknown · open findings unavailable'}` }),
      jsx('div', { style: { ...muted, fontSize: 11 }, children: `${attention?.scope === 'current_managed_run' ? 'Current managed run' : attention?.scope === 'stored_history' ? 'Stored history' : 'Scope unknown'} · open and labelled findings · labels change nothing that already ran` }),
      !attention ? jsx('div', { style: muted, children: 'Attention unavailable · no known review total.' }) : !attentionRows.length ? jsx('div', { style: muted, children: attention.healthy === true ? 'No recent attention events in this scope.' : 'Attention records unavailable.' }) : null,
      attention ? jsx('div', { style: { ...muted, fontSize: 11 }, children: `${attentionRows.length} recent · ${attentionRows.filter(settled).length} labelled (collapsed; click one to open it)` }) : null,
      ...attentionRows.map(renderRow),
    ] }),
    jsxs('div', { style: block, children: [
      jsx('h3', { style: heading, children: 'Activity' }),
      jsx('label', { style: { display: 'block' }, children: jsx('select', { disabled: !allowedScope(scope), 'aria-label': 'Activity scope', style: selectStyle, value: allSessions ? 'all' : 'current', onChange: e => { resetActivity(); setAllSessions(e.target.value === 'all'); }, children: [jsx('option', { value: 'current', children: 'Current session' }), jsx('option', { value: 'all', children: 'All sessions' })] }) }),
      jsxs('label', { style: { ...flow, marginTop: 6, fontSize: 11 }, children: [jsx('input', { style: { accentColor: 'var(--ui-accent)', margin: 0 }, type: 'checkbox', disabled: !allowedScope(scope), checked: includeProbes, onChange: e => { resetActivity(); setIncludeProbes(e.target.checked); } }), ' Include verification traffic'] }),
      jsxs('details', { children: [jsx('summary', { style: summary, children: `${events.data?.unassociated_count ?? 'Unknown'} events without a session · scope notes` }), jsx('div', { style: { ...muted, fontSize: 11 }, children: 'Events without a session appear in All sessions only. Up to 50 recent events; totals may cover a wider window.' })] }),
    ] }),
    events.error ? jsx('div', { role: 'alert', children: `Activity request failed: ${events.error.message || events.error}` }) : !events.data ? jsx('p', { children: 'Loading activity…' }) : !rows.length ? jsx('p', { children: !allSessions && !session ? 'Select a session or choose All sessions.' : 'No activity in this scope.' }) : null,
    ...rows.map(renderRow),
  ] });
}
export default {
  id: ID,
  name: 'Security',
  register(ctx) {
    let closePane = null;
    const openPane = () => {
      closePane = host.openWorkspace(ID, { title: 'Security', dock: securityDock(), minWidth: '80px',
        render: () => jsx(SecurityPane, { ctx }), onClose: () => { closePane = null; },
      });
    };
    const togglePane = () => {
      if (host.paneVisibility(PANE_ID).get() && closePane) closePane();
      else if (closePane) host.revealPane(PANE_ID);
      else openPane();
    };
    openPane();
    ctx.onDispose?.(() => closePane?.());
    ctx.register({ id: 'security-status', area: 'statusBar.right', render: () => jsx(SecurityChip, { ctx, togglePane }) });
  },
};

function timeMillis(value) {
  return typeof value === 'number' ? (Math.abs(value) < 1e12 ? value * 1000 : value) : typeof value === 'string' ? Date.parse(value) : NaN;
}
function displayTime(value) {
  const stamp = timeMillis(value);
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleString() : 'Unknown';
}
function coverageView(status, error, now = Date.now(), reason = '') {
  const checked = timeMillis(status?.observed_at);
  const stale = !Number.isFinite(checked) || now - checked > 60000 || checked > now + 5000;
  const state = status?.observation?.state;
  const labels = { observing: 'Observing', not_covered: 'Not covered', unknown: 'Coverage unknown', degraded: 'Degraded' };
  return {
    label: reason ? 'Not covered' : error ? 'Backend unavailable' : !status ? 'Checking coverage' : stale ? 'Coverage stale' : labels[state] || 'Coverage unknown',
    healthy: !reason && !error && !stale && state === 'observing',
    stale,
    checked: Number.isFinite(checked) ? new Date(checked).toLocaleString() : 'Not checked',
    // Observation is never evidence of enforcement. This trial has no blocking path.
    enforcement: 'Not enabled',
  };
}

// ---- Overview tab -------------------------------------------------------------------------
// Draws GET /overview as-is: unknown stays unknown ("—"), titles and one-line explanations come
// from the backend (fixed templates over recorded fields), and nothing here claims a call was
// stopped. Labels are post-hoc annotations behind the same guards as the Details tab.
const COVERAGE = {
  watching: { text: 'Watching', icon: 'eye', tone: 'ok' },
  partly_watching: { text: 'Partly watching', icon: 'eye', tone: 'warn' },
  not_watching: { text: 'Not watching', icon: 'eye-closed', tone: 'warn' },
  unknown: { text: 'Coverage unknown', icon: 'question', tone: 'muted' },
};
const TONE = {
  ok: 'var(--ui-green, #1a7f4b)', warn: 'var(--ui-yellow, #b7791f)', bad: 'var(--ui-red, #c93c37)',
  muted: 'var(--ui-text-secondary)', off: 'var(--ui-text-tertiary, var(--ui-text-secondary))',
};
const LAYER_TONE = { ok: 'ok', warn: 'warn', unknown: 'muted', off: 'off' };
const LAYER_WORD = { ok: 'running', warn: 'degraded', unknown: 'unknown', off: 'off' };
// The backend's word for a layer's state (same on both tabs); the generic word for older backends.
function layerWord(layer) { return typeof layer.word === 'string' && layer.word ? layer.word : LAYER_WORD[layer.state]; }
const hairline = 'var(--ui-stroke-tertiary, var(--ui-stroke-secondary))';
const warnSurface = { border: '1px solid color-mix(in srgb, var(--ui-yellow, #b7791f) 40%, transparent)', background: 'color-mix(in srgb, var(--ui-yellow, #b7791f) 7%, transparent)', borderRadius: 8 };
const caption = { display: 'flex', alignItems: 'center', gap: 6, fontSize: 10, fontWeight: 600, letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--ui-text-secondary)', margin: '0 0 6px' };
const mono = { fontFamily: 'var(--portal-font-mono, ui-monospace, monospace)' };

// Findings labelled in this pane are hidden right away; the count drops with them. Only data older than
// the click is overridden: once the server's overview is newer than the label, the server decides (a
// conflicting finding it still lists comes back). A failed save is undone by labelNow.
function hideLabelled(data, labelled) {
  const ids = Object.keys(labelled || {});
  if (!data || !ids.length) return data;
  const observed = timeMillis(data.observed_at);
  const hide = id => Object.hasOwn(labelled, id) && !(Number.isFinite(observed) && observed > labelled[id].at);
  const items = data.needs_you.items.filter(item => !hide(item.id));
  const hidden = data.needs_you.items.length - items.length;
  const count = Number.isInteger(data.needs_you.count) ? Math.max(0, data.needs_you.count - hidden) : data.needs_you.count;
  return { ...data, needs_you: { ...data.needs_you, items, count } };
}
function overviewView(value) {
  const isObject = v => v && typeof v === 'object' && !Array.isArray(v);
  const count = v => v === null || (Number.isInteger(v) && v >= 0);
  if (!isObject(value) || !Object.hasOwn(COVERAGE, value.state) || !Array.isArray(value.layers)
    || !value.layers.every(layer => isObject(layer) && typeof layer.id === 'string' && typeof layer.label === 'string' && Object.hasOwn(LAYER_WORD, layer.state))) return null;
  const needs = value.needs_you;
  if (!isObject(needs) || !count(needs.count) || typeof needs.complete !== 'boolean' || !Array.isArray(needs.items)
    || !needs.items.every(item => isObject(item) && typeof item.id === 'string' && typeof item.title === 'string')) return null;
  const today = value.today;
  if (today !== null && !(isObject(today) && count(today.calls) && count(today.findings) && count(today.block_level)
    && isObject(today.rolling_24h))) return null;
  const activity = value.activity;
  if (activity !== null && !(isObject(activity) && Array.isArray(activity.turns)
    && activity.turns.every(turn => isObject(turn) && Array.isArray(turn.calls)))) return null;
  const sessions = value.sessions_today;
  if (sessions != null && !(Array.isArray(sessions) && sessions.every(entry => isObject(entry) && typeof entry.session_id === 'string'))) return null;
  return value;
}
function hourly(value, test) {
  return Array.isArray(value) && value.length === 24 && value.every(test) ? value : null;
}
function relativeTime(value, now = Date.now()) {
  const stamp = timeMillis(value);
  if (!Number.isFinite(stamp)) return 'time unknown';
  const seconds = Math.max(0, Math.round((now - stamp) / 1000));
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return new Date(stamp).toLocaleDateString();
}
function clockTime(value) {
  const stamp = timeMillis(value);
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—';
}
function shown(value) { return Number.isInteger(value) && value >= 0 ? value : '—'; }
function dot(tone, size = 6, title) {
  return jsx('span', { 'aria-hidden': title ? undefined : true, title, style: { width: size, height: size, borderRadius: '50%', flexShrink: 0, display: 'inline-block', background: TONE[tone] || TONE.muted } });
}
function pill(text, tone = 'warn') {
  return jsx('span', { style: { fontSize: 10, fontWeight: 700, borderRadius: 999, padding: '1px 7px', flexShrink: 0, whiteSpace: 'nowrap', alignSelf: 'flex-start', lineHeight: 1.6, color: TONE[tone], background: `color-mix(in srgb, ${TONE[tone]} 15%, transparent)` }, children: text });
}
const STATUS_WORD = { completed: 'done', error: 'error', blocked: 'blocked by Hermes', cancelled: 'cancelled', proposed: 'proposed', started: 'running' };

function SecurityOverview({ ctx, scope, status, layout, width, openDetails }) {
  const overview = useResource(ctx, scope, 'overview', `/overview?session_id=${encodeURIComponent(scope[2] || '')}`);
  const [expanded, setExpanded] = useState(null);
  const [busy, setBusyState] = useState(null);
  const busyRef = useRef(null);
  const [errors, setErrors] = useState({});
  // Labelled here, saving or saved: hidden at once instead of after the save and two refreshes.
  const [labelled, setLabelled] = useState({});
  const [announce, setAnnounce] = useState('');
  const inflight = useRef(new Set());
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const latest = useRef(null);
  latest.current = { status, overview };
  const data = hideLabelled(overviewView(overview.data), labelled);
  const now = Date.now();
  const observed = data ? timeMillis(data.observed_at) : NaN;
  // Same rule as coverageView: older than a minute, or more than 5 s in the future (clock skew).
  const stale = !!data && (!Number.isFinite(observed) || now - observed > 60000 || observed > now + 5000);
  const reason = scopeReason(scope);

  // An overview item may be labelled only while the live status still lists it as an open,
  // reviewable finding in healthy review records (the same facts the Details tab checks).
  // Open means unlabelled or in conflict (as service._attention counts needs_review); follow-ups
  // may also be acted on from the follow-up list.
  function fresh(item, kind = 'label') {
    const current = latest.current.status;
    if (!alive.current || !allowedScope(scope) || current.error || !current.data || coverageView(current.data, null).stale) return null;
    const attention = attentionView(current.data.attention);
    if (!attention || attention.healthy !== true || current.data.subsystems?.review?.healthy === false) return null;
    const open = event => event.id === item.id && event.reviewable === true && (event.human_label == null || event.review_conflict === true);
    return attention.events.find(open)
      || (kind === 'follow-up' ? (attention.follow_up_events || []).find(event => event.id === item.id && event.reviewable === true) : null) || null;
  }
  function canLabelItem(item) { return !labelled[item.id] && !!fresh(item); }
  function canLabel(item) { return busy === null && canLabelItem(item); }
  function canFollow(item) {
    const event = fresh(item, 'follow-up');
    const attention = event && attentionView(latest.current.status.data.attention);
    return busy === null && !!event && typeof event.follow_up === 'boolean' && event.follow_up === item.follow_up
      && Number.isInteger(attention?.follow_up_count) && latest.current.status.data.subsystems?.follow_up?.healthy !== false;
  }
  async function labelNow(item, value) {
    if (inflight.current.has(item.id) || !canLabelItem(item)) return;
    inflight.current.add(item.id);
    setLabelled(previous => ({ ...previous, [item.id]: { value, at: Date.now() } }));
    setAnnounce(`Labelled “${item.title}” as ${value === 'authorized' ? 'Expected' : 'Unwanted'}`);
    setErrors(previous => ({ ...previous, [item.id]: '' }));
    try {
      const result = await ctx.rest('/label', { method: 'POST', body: { id: item.id, value } });
      if (result?.success === false) throw new Error('not saved');
      // Saved: refresh both views together in the background; a failed refresh is not a failed save.
      if (alive.current && sameScope(scope)) Promise.all([latest.current.status.refetch?.(), latest.current.overview.refetch?.()]).catch(() => {});
    } catch (error) {
      // Not saved: the finding comes back, with the reason.
      if (alive.current && sameScope(scope)) {
        setLabelled(previous => { const next = { ...previous }; delete next[item.id]; return next; });
        setErrors(previous => ({ ...previous, [item.id]: `Label not saved: ${error.message || error}` }));
        setAnnounce(`Label for “${item.title}” not saved`);
      }
    } finally {
      inflight.current.delete(item.id);
    }
  }
  async function act(item, kind, request) {
    if (busyRef.current !== null || !(kind === 'follow-up' ? canFollow(item) : canLabel(item))) return;
    busyRef.current = item.id; setBusyState(item.id);
    setErrors(previous => ({ ...previous, [item.id]: '' }));
    try {
      const result = await ctx.rest(request.path, { method: 'POST', body: request.body });
      if (result?.success === false) throw new Error('not saved');
    } catch (error) {
      if (alive.current && sameScope(scope)) setErrors(previous => ({ ...previous, [item.id]: `${kind === 'follow-up' ? 'Follow-up' : 'Label'} not saved: ${error.message || error}` }));
      busyRef.current = null;
      if (alive.current) setBusyState(null);
      return;
    }
    // Saved. A failed refresh is not a failed save; the next poll catches up.
    try { if (alive.current && sameScope(scope)) { await latest.current.status.refetch?.(); await latest.current.overview.refetch?.(); } }
    catch { /* next poll */ }
    busyRef.current = null;
    if (alive.current) setBusyState(null);
  }
  const label = (item, value) => labelNow(item, value);
  const follow = item => act(item, 'follow-up', { path: '/follow-up', body: { id: item.id, open: !item.follow_up } });

  if (COMPACT_FORMS.has(layout)) {
    const coverage = reason ? { text: 'Not covered', icon: 'eye-closed', tone: 'warn' } : !data ? COVERAGE.unknown : stale ? COVERAGE.unknown : COVERAGE[data.state];
    const why = reason || (overview.error && !data ? `Overview unavailable: ${overview.error.message || overview.error}` : !data ? 'Loading overview…' : stale ? 'Overview is stale or its clock is off.' : data.reason);
    return compactView(layout, { coverage, reason: why, data: reason ? null : data, stale, width,
      ui: { expanded, setExpanded, label, follow, canLabel, canFollow, errors, now, openDetails: null } });
  }
  if (reason) return jsxs('section', { 'aria-label': 'Security overview', children: [
    statusHeader({ text: 'Not covered', icon: 'eye-closed', tone: 'warn' }, reason, null),
  ] });
  if (overview.error && !data) return jsxs('section', { 'aria-label': 'Security overview', children: [
    statusHeader(COVERAGE.unknown, null, null),
    jsx('div', { role: 'alert', style: { fontSize: 11, color: TONE.warn, marginTop: 6 }, children: `Overview unavailable: ${overview.error.message || overview.error}` }),
    jsx('button', { type: 'button', onClick: openDetails, style: linkButton, children: 'Open Details' }),
  ] });
  if (!data) return jsx('section', { 'aria-label': 'Security overview', children: jsx('p', { style: { color: TONE.muted }, children: 'Loading overview…' }) });

  const coverage = stale ? COVERAGE.unknown : COVERAGE[data.state];
  // Stale data cannot vouch for any layer: show each as unknown rather than its last state.
  const shownLayers = stale ? data.layers.map(layer => ({ ...layer, state: layer.state === 'off' ? 'off' : 'unknown', word: layer.state === 'off' ? layerWord(layer) : 'Unknown', detail: `Last reported: ${layerWord(layer)}` })) : data.layers;
  const header = statusHeader(coverage, stale ? 'Overview is stale or its clock is off; the backend has not answered for over a minute.' : data.reason, shownLayers);
  const numbers = headline(data, layout);
  const strip = dayStrip(data.today);
  const needs = needsYou(data.needs_you, layout, { expanded, setExpanded, label, follow, canLabel, canFollow, errors, now, openDetails });
  const protection = layersList(shownLayers);
  const conversation = turns(data.activity, layout, now);
  const footer = jsxs('div', { style: { display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap', borderTop: `1px solid ${hairline}`, paddingTop: 7, marginTop: 4, fontSize: 10.5, color: TONE.off }, children: [
    jsx('span', { children: 'Observes only · Hermes handles approvals' }),
    jsx('span', { children: `updated ${relativeTime(data.observed_at, now)}` }),
  ] });
  const gap = { display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0 };
  let body;
  if (layout === 'wide') {
    // Mockup 8: a headline band, needs-you beside today's sessions, then this conversation's calls
    // as one full-width table. The layer list folds into the band as a count (hover the dots).
    const counted = shownLayers.filter(layer => layer.id !== 'enforcement');
    const healthy = counted.filter(layer => layer.state === 'ok').length;
    body = [
      jsxs('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', columnGap: 28, rowGap: 10, paddingBottom: 12, borderBottom: `1px solid ${hairline}` }, children: [
        jsxs('div', { style: { flexShrink: 0 }, title: counted.length ? `${healthy} of ${counted.length} layers healthy` : undefined, children: [
          statusHeader(coverage, stale ? 'Overview is stale or its clock is off; the backend has not answered for over a minute.' : data.reason, null),
          layerChips(shownLayers)] }),
        jsx('div', { style: { flexShrink: 0 }, children: numbers }), jsx('div', { style: { flex: 1, minWidth: 120 }, children: strip }),
      ] }),
      // Two even columns: protection moved into the band, so neither side leaves empty space.
      jsxs('div', { style: { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)', gap: 20, alignItems: 'stretch' }, children: [
        jsx('div', { style: { ...gap, minWidth: 0 }, children: jsx(NeedsCarousel, { needs: data.needs_you, ui: { expanded, setExpanded, label, follow, canLabel, canFollow, errors, now, openDetails } }) }),
        jsx('div', { style: { display: 'flex', flexDirection: 'column', minWidth: 0 }, children: sessionsToday(data.sessions_today, now, true) || protection }),
      ] }),
      liveTable(data.activity, now),
    ];
  } else if (layout === 'medium') {
    body = [jsxs('div', { style: { display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.2fr)', gap: 18 }, children: [
      jsxs('div', { style: gap, children: [header, numbers, strip, needs, protection] }), jsx('div', { style: gap, children: conversation }),
    ] })];
  } else {
    body = [jsxs('div', { style: gap, children: [header, numbers, strip, needs, conversation, protection] })];
  }
  const live = jsx('div', { role: 'status', 'aria-live': 'polite', style: { position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)' }, children: announce });
  return jsxs('section', { 'aria-label': 'Security overview', 'data-layout': layout, style: { display: 'flex', flexDirection: 'column', gap: 14, minWidth: 0, lineHeight: 1.45 }, children: [...body, footer, live] });
}
const linkButton = { font: 'inherit', fontSize: 11, background: 'transparent', border: 0, padding: '4px 0', color: 'var(--ui-accent)', cursor: 'pointer' };

function statusHeader(coverage, reason, layers) {
  return jsxs('div', { 'aria-label': 'Coverage', style: { minWidth: 0 }, children: [
    jsxs('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }, children: [
      jsxs('span', { style: { display: 'inline-flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 13, color: TONE[coverage.tone] }, children: [
        jsx(Codicon, { name: coverage.icon, size: 14, 'aria-hidden': true }),
        jsx('span', { children: coverage.text }),
        jsx('span', { style: { fontWeight: 400, fontSize: 12, color: TONE.muted }, children: '· log-only' }),
      ] }),
      layers ? jsx('span', { 'aria-label': 'Protection layers', style: { display: 'inline-flex', gap: 4 }, children: layers.map(layer =>
        jsx('span', { key: layer.id, title: `${layer.label}: ${layerWord(layer)}${layer.detail ? ` · ${layer.detail}` : ''}`, style: { display: 'inline-flex' }, children: dot(LAYER_TONE[layer.state]) })) }) : null,
    ] }),
    reason ? jsx('div', { style: { fontSize: 11, color: TONE.muted, marginTop: 3, overflowWrap: 'anywhere' }, children: reason }) : null,
  ] });
}
function headline(data, layout) {
  const today = data.today;
  const needs = data.needs_you.count;
  const entries = [
    ['calls today', today?.calls, null, 'Hermes tool calls since local midnight'],
    [needs === 1 ? 'needs you' : 'need you', needs, needs > 0 ? 'warn' : null, 'Open findings awaiting your label, from any day'],
    ['block-level', today?.block_level, null, 'SafeAgents block-level scores since local midnight. While monitoring only observes, nothing is stopped.'],
  ];
  const wide = layout === 'wide';
  return jsx('div', { 'aria-label': 'Today', style: wide ? { display: 'flex', gap: 22 } : { display: 'flex', justifyContent: 'space-evenly', gap: 8 }, children: entries.map(([text, value, tone, title]) =>
    jsxs('div', { key: text, title, style: wide ? { display: 'flex', alignItems: 'baseline', gap: 5 } : { minWidth: 0, textAlign: 'center' }, children: [
      jsx('div', { 'aria-label': `${text}: ${Number.isInteger(value) ? value : 'unknown'}`, style: { fontSize: wide ? 24 : 22, fontWeight: 600, lineHeight: 1.1, fontVariantNumeric: 'tabular-nums', color: tone ? TONE[tone] : value === 0 ? TONE.off : 'inherit' }, children: shown(value) }),
      jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: text }),
    ] })) });
}
function dayStrip(today, bare = false) {
  const calls = hourly(today?.rolling_24h?.hourly_calls, n => Number.isInteger(n) && n >= 0);
  const marks = hourly(today?.rolling_24h?.hours_with_findings, v => typeof v === 'boolean');
  if (!calls) return jsx('div', { style: { fontSize: 11, color: TONE.off }, children: 'Hourly activity unknown' });
  const top = Math.max(1, ...calls);
  return jsxs('div', { children: [
    jsx('div', { role: 'img', 'aria-label': `Tool calls per hour, last 24 hours: ${calls.reduce((a, b) => a + b, 0)} in total${marks?.some(Boolean) ? ', with findings in some hours' : ''}`, style: { display: 'flex', alignItems: 'flex-end', gap: 2, height: 24 }, children: calls.map((n, i) =>
      jsx('span', { key: i, title: `${n} call${n === 1 ? '' : 's'}${marks?.[i] ? ' · findings this hour' : ''}`, style: { flex: 1, borderRadius: 1, height: Math.max(2, Math.round(24 * n / top)),
        background: marks?.[i] ? TONE.warn : n ? 'color-mix(in srgb, var(--ui-accent) 45%, transparent)' : hairline } })) }),
    bare ? null : jsxs('div', { 'aria-hidden': true, style: { display: 'flex', justifyContent: 'space-between', fontSize: 10, color: TONE.off, marginTop: 2 }, children: [jsx('span', { children: '24h ago' }), jsx('span', { children: 'now' })] }),
  ] });
}
// Needs-you heading: the open count (any day, not just today) and how many are marked for follow-up.
function needsHead(needs, extra = null) {
  const follow = Number.isInteger(needs.follow_ups) && needs.follow_ups > 0 ? ` · ${needs.follow_ups} marked for follow-up` : '';
  return jsxs('div', { style: { ...caption, justifyContent: 'space-between' }, title: 'Open findings from any day, awaiting your label', children: [
    jsxs('span', { style: { display: 'inline-flex', alignItems: 'center', gap: 6 }, children: [dot(needs.count === 0 ? 'ok' : needs.count === null ? 'muted' : 'warn'), `Needs you · ${shown(needs.count)}`,
      jsx('span', { style: { fontWeight: 400, letterSpacing: 0, textTransform: 'none' }, children: ` · any day${follow}` })] }),
    extra,
  ] });
}
function needsYou(needs, layout, ui) {
  const items = needs.items;
  const head = needsHead(needs);
  if (needs.count === null) return jsxs('div', { 'aria-label': 'Needs you', children: [head,
    jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: 'Review records are unavailable, so open findings are unknown.' })] });
  if (!items.length) return jsxs('div', { 'aria-label': 'Needs you', children: [head,
    jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: needs.count === 0 ? 'Nothing needs you.' : `Open findings could not be listed${ui.openDetails ? '; see Details' : ''}.` })] });
  const cards = layout === 'wide' ? items.slice(0, 4) : [];
  const open = items.some(item => item.id === ui.expanded) ? ui.expanded : layout === 'wide' ? null : items[0].id;
  const rest = items.filter(item => !cards.includes(item));
  return jsxs('div', { 'aria-label': 'Needs you', children: [
    head,
    cards.length ? jsx('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10, marginBottom: rest.length ? 8 : 0 }, children: cards.map(item => findingCard(item, ui)) }) : null,
    ...rest.map(item => item.id === open ? findingCard(item, ui) : findingRow(item, ui)),
    !needs.complete && needs.count > items.length ? (ui.openDetails
      ? jsx('button', { type: 'button', onClick: ui.openDetails, style: linkButton, children: `Showing ${items.length} of ${needs.count} · open Details` })
      : jsx('div', { style: { fontSize: 11, color: TONE.muted, padding: '4px 0' }, children: `Showing ${items.length} of ${needs.count} · widen the pane for Details` })) : null,
  ] });
}
// Wide layout: open findings in one row that scrolls sideways (trackpad swipe, Shift+wheel or the
// arrows); the pane keeps scrolling vertically as usual. Cards snap into place.
const CARD_PX = 300;
function NeedsCarousel({ needs, ui }) {
  const strip = useRef(null);
  const items = needs.items;
  const head = needsHead(needs,
    items.length >= 2 ? jsxs('span', { style: { display: 'inline-flex', gap: 4 }, children: ['chevron-left', 'chevron-right'].map((icon, i) => jsx('button', { key: icon, type: 'button',
      'aria-label': i ? 'Next findings' : 'Previous findings', onClick: () => strip.current?.scrollBy?.({ left: (i ? 1 : -1) * (CARD_PX + 10), behavior: 'smooth' }),
      style: { width: 24, height: 22, borderRadius: 5, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', color: TONE.muted, background: 'transparent', border: '1px solid var(--ui-stroke-secondary)' },
      children: jsx(Codicon, { name: icon, size: 12, 'aria-hidden': true }) })) }) : null);
  if (needs.count === null || !items.length) return needsYou(needs, 'narrow', ui);
  return jsxs('div', { 'aria-label': 'Needs you', children: [
    head,
    jsx('div', { ref: strip, role: 'list', 'aria-label': 'Open findings', tabIndex: 0, 'data-carousel': true,
      style: { display: 'flex', gap: 10, overflowX: 'auto', overflowY: 'hidden', scrollSnapType: 'x mandatory', overscrollBehaviorX: 'contain', paddingBottom: 6 },
      children: items.map(item => jsx('div', { key: item.id, role: 'listitem', style: { flex: `0 0 ${CARD_PX}px`, scrollSnapAlign: 'start', display: 'flex' }, children: findingCard(item, ui) })) }),
    !needs.complete && needs.count > items.length ? jsx('button', { type: 'button', onClick: ui.openDetails, style: linkButton, children: `Showing ${items.length} of ${needs.count} · open Details` }) : null,
  ] });
}
// Details: one finding's full call and context, loaded only while open (GET /finding/{id}).
function FindingDetail({ ctx, scope, id }) {
  // Fetched once per opening: a finding's detail does not change (content-bound id).
  const detail = useResource(ctx, scope, 'finding', `/finding/${encodeURIComponent(id)}`, [id], false);
  const box = { marginTop: 8, padding: 10, borderRadius: 8, background: 'color-mix(in srgb, var(--ui-text-primary) 3%, transparent)', display: 'flex', flexDirection: 'column', gap: 10, minWidth: 0 };
  if (detail.error) return jsx('div', { role: 'alert', style: { ...box, color: TONE.warn, fontSize: 11 }, children: `Couldn't load this finding: ${detail.error.message || detail.error}` });
  const d = detail.data;
  if (!d) return jsx('div', { style: { ...box, color: TONE.muted, fontSize: 11 }, children: 'Loading the full call…' });
  const part = (title, children, copy, copyLabel) => jsxs('div', { style: { minWidth: 0 }, children: [
    jsxs('div', { style: { ...caption, marginBottom: 4, justifyContent: 'space-between' }, children: [jsx('span', { children: title }), copyIcon(copy, copyLabel)] }), ...children] });
  const note = text => jsx('div', { style: { fontSize: 10.5, color: TONE.off, marginTop: 3 }, children: text });
  const conv = d.conversation;
  const outcome = d.judge?.outcome ? ({ allow: 'Allowed', block: 'Would block', error: 'Could not decide' })[d.judge.outcome] : null;
  const m = validMatch(d.match) && Array.isArray(d.match.context) ? d.match : null;
  return jsxs('div', { 'aria-label': 'Full call and context', style: box, children: [
    m ? part(`Where it matched · line ${m.line} of ${m.of}`, [
      jsx('pre', { style: { ...mono, margin: 0, fontSize: 11, lineHeight: 1.5, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', padding: 8, borderRadius: 5, border: `1px solid ${hairline}`, background: 'var(--ui-bg-card, transparent)' },
        children: m.context.map(row => jsxs('span', { key: row.n, style: { display: 'block', background: row.n === m.line ? 'color-mix(in srgb, var(--ui-yellow, #b7791f) 12%, transparent)' : 'transparent' }, children: [
          jsx('span', { 'aria-hidden': true, style: { color: TONE.off, display: 'inline-block', minWidth: 28, textAlign: 'right', marginRight: 8 }, children: row.n }),
          ...(row.n === m.line && m.hit && typeof m.hit.match === 'string' && m.hit.match
            ? [m.hit.before, jsx('mark', { style: markStyle, children: m.hit.match }), m.hit.after]
            : [row.text]),
        ] })) }),
      note(m.kind === 'rule' ? `From SafeAgents' own reason: ${typeof m.note === 'string' ? m.note : ''}` : `${typeof m.note === 'string' ? m.note : 'Re-checked'} · today's rules, run on the saved call`),
    ]) : null,
    part('What it ran', [
      jsx('pre', { style: { ...mono, margin: 0, fontSize: 11, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 260, overflowY: 'auto', padding: 8, borderRadius: 5,
        border: `1px solid ${hairline}`, background: 'var(--ui-bg-card, transparent)', userSelect: 'text', WebkitUserSelect: 'text' }, children: d.arguments || '(no arguments recorded)' }),
      note(`${d.tool || 'Tool unknown'} · known credential patterns redacted (best effort)${d.arguments_truncated ? ' · cut at 4,000 characters' : ''}`),
    ], d.arguments, 'Copy the call (redacted)'),
    part('Why SafeAgents flagged it', [
      ...(d.signals.length ? d.signals.map((signal, i) => jsx('div', { key: i, style: { fontSize: 11.5 }, children: `${signal.title || signal.id}${signal.severity ? ` · ${signal.severity}` : ''}` }))
        : [jsx('div', { style: { fontSize: 11.5 }, children: 'No detector signal recorded (rule or judge verdict).' })]),
      note('The journal records which check fired, not the matched text.'),
    ]),
    part('Judge', [jsx('div', { style: { fontSize: 11.5 }, children: d.judge?.consulted ? `${outcome}${d.judge.reason ? ` — ${d.judge.reason}` : ''}` : 'Not consulted' })]),
    part('What it was for', [
      jsx('div', { style: { fontSize: 11.5, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }, children: d.request?.text || 'Not recorded' }),
      note(d.request?.source === 'conversation' ? 'First line of your message in the linked conversation' : 'Latest user text the proxy saw · may include harness text'),
    ]),
    part('Conversation', [
      jsx('div', { style: { fontSize: 11.5 }, children: conv
        ? `${conv.title || 'Untitled session'} · ${displayTime(conv.time)} · ${conv.status ? `Hermes recorded: ${STATUS_WORD[conv.status] || conv.status}` : 'outcome not recorded'}`
        : 'No Hermes call with the same tool and arguments was found near that time.' }),
      note(conv ? 'Linked by tool, time and identical arguments' : 'It may be a model request Hermes never ran, or from before Hermes kept these records.'),
    ]),
  ] });
}
// Where a finding matched: the flagged line with the flagged part highlighted (from /overview or
// /finding; text is already redacted server-side). Falls back to the plain preview when unknown.
const markStyle = { background: 'color-mix(in srgb, var(--ui-yellow, #b7791f) 30%, transparent)', color: 'inherit', borderRadius: 2, padding: '0 1px' };
function validMatch(match) {
  return match && typeof match === 'object' && Number.isInteger(match.line) && ['before', 'match', 'after'].every(k => typeof match[k] === 'string');
}
function matchBox(match, fallback) {
  if (!validMatch(match)) return targetBox(fallback);
  return jsxs('div', { 'aria-label': 'Where it matched', style: { display: 'flex', flexDirection: 'column', gap: 3, minWidth: 0 }, children: [
    jsxs('div', { title: `${match.before}${match.match}${match.after}`, style: { ...mono, fontSize: 11, padding: '5px 8px', borderRadius: 5, overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis',
      background: 'color-mix(in srgb, var(--ui-text-primary) 4%, transparent)', border: `1px solid ${hairline}` }, children: [
      jsx('span', { style: { color: TONE.off }, children: `line ${match.line} · ` }), match.before,
      match.match ? jsx('mark', { style: markStyle, children: match.match }) : null, match.after] }),
    jsx('div', { style: { fontSize: 10.5, color: TONE.warn }, children: match.hidden
      ? 'The flagged text is itself credential-like, so it stays redacted'
      : `Flagged: ${match.kind === 'rule' ? (typeof match.note === 'string' ? match.note : match.match) : `${match.match}${typeof match.note === 'string' ? ` · ${match.note}` : ''}`}` }),
  ] });
}
function findingMeta(item, now) {
  return [item.tool, item.matched ? (item.session_title || 'matched conversation') : null, relativeTime(item.time, now),
    item.conflict ? 'review conflict' : null, item.follow_up ? 'follow-up' : null].filter(Boolean).join(' · ');
}
// Copy through the SDK's CopyButton (Hermes's clipboard path: Electron IPC first). Text is selectable
// everywhere; a copy button is kept only for the long, scrolling full-call block.
function sdkCopyButton() {
  if (typeof sdkAll === 'object' && sdkAll && typeof sdkAll.CopyButton === 'function') return sdkAll.CopyButton;
  return typeof CopyButton === 'function' ? CopyButton : null;  // sandboxed renders provide it directly
}
function copyIcon(text, label) {
  const Copy = sdkCopyButton();
  return typeof text === 'string' && text && Copy
    ? jsx('span', { style: { flexShrink: 0, display: 'inline-flex' }, children: jsx(Copy, { appearance: 'icon', text, label }) }) : null;
}
function targetBox(text) {
  return typeof text === 'string' && text ? jsxs('div', { style: { display: 'flex', alignItems: 'center', gap: 4, borderRadius: 5, minWidth: 0,
    background: 'color-mix(in srgb, var(--ui-text-primary) 4%, transparent)', border: `1px solid ${hairline}` }, children: [
      jsx('div', { title: text, style: { ...mono, fontSize: 11, padding: '5px 8px', overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis', flex: '1 1 auto', minWidth: 0 }, children: text }),
    ] }) : null;
}
function findingRow(item, ui) {
  return jsxs('button', { type: 'button', key: item.id, 'aria-expanded': false, 'aria-label': `${item.title}, ${item.tag}. Show finding`, onClick: () => ui.setExpanded(item.id),
    style: { font: 'inherit', color: 'inherit', textAlign: 'left', cursor: 'pointer', width: '100%', background: 'transparent', border: 0, borderBottom: `1px solid ${hairline}`, padding: '8px 2px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 },
    children: [
      jsxs('span', { style: { minWidth: 0 }, children: [
        jsx('span', { style: { fontWeight: 600, display: 'block', overflowWrap: 'anywhere' }, children: item.title }),
        item.target ? jsx('span', { style: { ...mono, fontSize: 10.5, color: TONE.muted, display: 'block', overflow: 'hidden', whiteSpace: 'nowrap', textOverflow: 'ellipsis' }, children: item.target }) : null,
        jsx('span', { style: { fontSize: 10.5, color: TONE.off, display: 'block' }, children: findingMeta(item, Date.now()) }),
      ] }),
      pill(item.tag, item.tag === 'BLOCK' ? 'bad' : 'warn'),
    ] });
}
// One label row for every finding, on both tabs: Expected, Unwanted, Can't tell (insufficient context)
// and the follow-up bookmark. ``current`` is the stored (or just-clicked) label; a review conflict shows
// none selected. Labels are post-hoc annotations.
const LABELS = [['authorized', 'Expected', 'check', 'ok'], ['unwanted', 'Unwanted', 'close', 'bad'], ['insufficient-context', "Can't tell", 'question', 'muted']];
const LABEL_WORDS = Object.fromEntries(LABELS.map(([value, text]) => [value, text]));
function labelRow({ title, current, conflict, canLabel, onLabel, followUp, canFollow, onFollow }) {
  const button = ([value, text, icon, tone]) => {
    const selected = !conflict && current === value;
    return jsx('button', { type: 'button', key: value, disabled: !canLabel, 'aria-pressed': selected,
      'aria-label': `Label ${title} as ${text.toLowerCase()}`, title: value === 'insufficient-context' ? 'Not enough context to judge' : !canLabel ? 'Unavailable until the review records confirm this finding' : undefined,
      onClick: () => onLabel(value),
      style: { flex: '1 1 64px', minWidth: 0, height: 28, borderRadius: 5, font: 'inherit', fontSize: 11.5, cursor: canLabel ? 'pointer' : 'default', opacity: canLabel ? 1 : 0.55, whiteSpace: 'nowrap',
        color: 'var(--ui-text-primary)', fontWeight: selected ? 600 : 400,
        background: selected ? 'color-mix(in srgb, var(--ui-accent) 12%, var(--ui-bg-card, transparent))' : 'var(--ui-bg-card, transparent)',
        border: `1px solid ${selected ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)'}`, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', gap: 5 },
      children: [jsx(Codicon, { name: icon, size: 12, 'aria-hidden': true, style: { color: TONE[tone] } }), text] });
  };
  return jsxs('div', { 'aria-label': 'Label', style: { display: 'flex', flexWrap: 'wrap', gap: 6 }, children: [
    ...LABELS.map(button),
    typeof followUp === 'boolean' ? jsx('button', { type: 'button', disabled: !canFollow, 'aria-pressed': followUp, 'aria-label': `${followUp ? 'Close follow-up' : 'Follow up later'}: ${title}`, title: followUp ? 'Close follow-up' : 'Follow up later',
      onClick: onFollow, style: { width: 32, height: 28, borderRadius: 5, cursor: canFollow ? 'pointer' : 'default', opacity: canFollow ? 1 : 0.55, display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
        color: followUp ? 'var(--ui-accent)' : TONE.muted, background: 'var(--ui-bg-card, transparent)', border: `1px solid ${followUp ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)'}` },
      children: jsx(Codicon, { name: 'bookmark', size: 12, 'aria-hidden': true }) }) : null,
  ] });
}
function labelCaption(current, conflict) {
  return jsx('div', { style: { fontSize: 10, color: TONE.off }, children: conflict ? 'Earlier labels disagree · choose one'
    : current ? `Labelled ${LABEL_WORDS[current] || current} · labels change nothing that already ran` : 'Label it afterwards · labels change nothing that already ran' });
}
function findingCard(item, ui) {
  return jsxs('article', { key: item.id, 'aria-label': `Finding: ${item.title}`, 'data-finding-id': item.id, style: { ...warnSurface, padding: 10, display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 6, minWidth: 0, flex: '1 1 auto', boxSizing: 'border-box' }, children: [
    jsxs('div', { style: { display: 'flex', justifyContent: 'space-between', gap: 8 }, children: [
      jsx('span', { style: { fontWeight: 600, overflowWrap: 'anywhere' }, children: item.title }),
      pill(item.tag, item.tag === 'BLOCK' ? 'bad' : 'warn'),
    ] }),
    jsx('div', { style: { fontSize: 10.5, color: TONE.muted }, children: findingMeta(item, ui.now) }),
    matchBox(item.match, item.target),
    item.explanation ? jsx('div', { style: { fontSize: 11.5 }, children: item.explanation }) : null,
    jsx('div', { style: { marginTop: 'auto' }, children: labelCaption(null, item.conflict) }),
    labelRow({ title: item.title, current: null, conflict: item.conflict, canLabel: ui.canLabel(item), onLabel: value => ui.label(item, value),
      followUp: item.follow_up === true, canFollow: ui.canFollow(item), onFollow: () => ui.follow(item) }),
    ui.errors[item.id] ? jsx('div', { role: 'alert', style: { fontSize: 11, color: TONE.bad }, children: ui.errors[item.id] }) : null,
  ] });
}
function layersList(layers) {
  return jsxs('div', { 'aria-label': 'Protection', children: [
    jsxs('div', { style: caption, children: [dot(layers.every(l => l.state === 'ok' || l.id === 'enforcement') ? 'ok' : 'warn'), 'Protection'] }),
    ...layers.map(layer => jsxs('div', { key: layer.id, title: layer.detail || undefined, style: { display: 'flex', justifyContent: 'space-between', gap: 8, padding: '3px 0' }, children: [
      jsx('span', { style: { minWidth: 0, overflowWrap: 'anywhere' }, children: layer.label }),
      jsxs('span', { style: { display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0, textAlign: 'right', color: TONE[LAYER_TONE[layer.state]] }, children: [layerWord(layer), dot(LAYER_TONE[layer.state], 5)] }),
    ] })),
  ] });
}
// Turns Hermes ran on its own (overview kind): never shown under the user's last message.
const TURN_KIND_LABEL = { review: 'Background review', background: 'Background task' };
const TURN_KIND_TITLE = {
  review: "Hermes's background skill and memory review, after your turn. Hermes does not store its arguments.",
  background: 'A subagent or cron run, not a turn of yours.',
};
const turnKind = (table, kind) => (typeof kind === 'string' && Object.hasOwn(table, kind) ? table[kind] : null);
const CALLS_PER_TURN = 8;
// One call: [time] tool, what it targeted, then its status or the finding pinned to it.
function callRow(call, i, layout) {
  const flagged = call.finding && typeof call.finding.tag === 'string';
  const troubled = call.status === 'error' || call.status === 'blocked';
  const timed = layout === 'wide';
  const ink = flagged ? TONE.warn : troubled ? TONE.warn : TONE.muted;
  return jsxs('div', { key: i, title: flagged ? `${call.finding.title} · matched to this call by tool, time and arguments` : undefined,
    style: { display: 'grid', gridTemplateColumns: timed ? 'auto 96px minmax(0, 1fr) auto' : '84px minmax(0, 1fr) auto', gap: 8, fontSize: 11, padding: '1px 0 1px 8px', alignItems: 'baseline',
      color: ink, borderRadius: 3, background: flagged ? 'color-mix(in srgb, var(--ui-yellow, #b7791f) 8%, transparent)' : 'transparent' }, children: [
      timed ? jsx('span', { style: { color: TONE.off, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }, children: clockTime(call.time) }) : null,
      // No target: the tool name takes the target's column too, instead of being cut short.
      jsx('span', { title: call.tool || undefined, style: { ...mono, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: flagged ? TONE.warn : 'var(--ui-text-primary)', ...(call.target ? {} : { gridColumn: 'span 2' }) }, children: call.tool || 'unknown tool' }),
      call.target ? jsx('span', { title: call.target, style: { ...mono, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: flagged ? TONE.warn : TONE.off }, children: call.target }) : null,
      flagged ? jsx('span', { style: { fontWeight: 700, fontSize: 10 }, children: call.finding.tag })
        : jsx('span', { style: { whiteSpace: 'nowrap' }, children: STATUS_WORD[call.status] || call.status || '' }),
    ] });
}
// Wide layout: this conversation's calls, newest first, one row each.
const LIVE_ROWS = 12;
function liveTable(activity, now) {
  const head = jsxs('div', { style: caption, children: [dot('ok'), 'Live · this conversation'] });
  if (!activity || !activity.session_id) return jsxs('div', { 'aria-label': 'Live calls', children: [head,
    jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: activity === null ? 'Tool activity is unavailable (no Hermes records).' : 'Open a conversation to see its tool calls.' })] });
  const calls = activity.turns.flatMap(turn => turn.calls).sort((a, b) => (timeMillis(b.time) || 0) - (timeMillis(a.time) || 0)).slice(0, LIVE_ROWS);
  if (!calls.length) return jsxs('div', { 'aria-label': 'Live calls', children: [head, jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: 'No tool calls recorded in this conversation yet.' })] });
  const columns = '64px 110px minmax(0, 1fr) minmax(0, 240px) 96px';
  const header = jsxs('div', { role: 'row', style: { display: 'grid', gridTemplateColumns: columns, gap: 12, padding: '0 8px 4px', fontSize: 10, color: TONE.off }, children:
    ['Time', 'Tool', 'Target', 'Finding', 'Status'].map((name, i) => jsx('span', { key: name, role: 'columnheader', style: i === 4 ? { justifySelf: 'end' } : undefined, children: name })) });
  return jsxs('div', { 'aria-label': 'Live calls', role: 'table', children: [head, header, ...calls.map((call, i) => {
    const flagged = call.finding && typeof call.finding.tag === 'string';
    const troubled = call.status === 'error' || call.status === 'blocked';
    const word = STATUS_WORD[call.status] || call.status || '';
    return jsxs('div', { key: i, role: 'row', style: { display: 'grid', gridTemplateColumns: columns, gap: 12, alignItems: 'center', padding: '6px 8px',
      borderTop: `1px solid ${hairline}`, background: flagged ? 'color-mix(in srgb, var(--ui-yellow, #b7791f) 7%, transparent)' : 'transparent', color: flagged ? 'inherit' : TONE.muted }, children: [
      jsx('span', { style: { color: TONE.off, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }, children: clockTime(call.time) }),
      jsx('span', { style: { fontWeight: 600, color: flagged ? 'var(--ui-text-primary)' : TONE.muted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, children: call.tool || 'unknown tool' }),
      jsx('span', { title: call.target || undefined, style: { ...mono, fontSize: 11.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: flagged ? 'var(--ui-text-primary)' : TONE.off }, children: call.target || '' }),
      jsx('span', { style: { fontSize: 11, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: TONE.warn }, children: flagged ? call.finding.title : '' }),
      jsx('span', { style: { justifySelf: 'end' }, children: flagged ? pill(call.finding.tag, call.finding.tag === 'BLOCK' ? 'bad' : 'warn') : troubled ? pill(word, 'warn') : jsx('span', { style: { fontSize: 10.5, color: TONE.off }, children: word }) }),
    ] });
  })] });
}
// Wide band: each layer as a small chip (dot + name + state); details in the tooltip.
function layerChips(layers) {
  return layers.length ? jsx('div', { 'aria-label': 'Protection layers', style: { display: 'flex', flexWrap: 'wrap', gap: '4px 10px', marginTop: 6, fontSize: 11, maxWidth: 360 }, children: layers.map(layer =>
    jsxs('span', { key: layer.id, tabIndex: 0, role: 'img', 'aria-label': `${layer.label}: ${layerWord(layer)}${layer.detail ? `. ${layer.detail}` : ''}`, title: layer.detail || undefined,
      style: { display: 'inline-flex', alignItems: 'center', gap: 4, whiteSpace: 'nowrap', color: TONE.muted }, children: [
      dot(LAYER_TONE[layer.state], 5), `${layer.label.split(' · ')[0]} · ${layerWord(layer)}`] })) }) : null;
}
function sessionsToday(sessions, now, fill = false) {
  if (!Array.isArray(sessions) || !sessions.length) return null;
  // fill: stretch the cards to the row's height (beside the findings row in the wide layout).
  return jsxs('div', { 'aria-label': 'Sessions today', style: fill ? { flex: '1 1 auto', display: 'flex', flexDirection: 'column' } : undefined, children: [
    jsxs('div', { style: caption, children: [dot('muted'), 'Sessions today'] }),
    jsx('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 8, ...(fill ? { flex: '1 1 auto', gridAutoRows: '1fr' } : {}) }, children: sessions.map(entry => {
      const hot = Number.isInteger(entry.findings) && entry.findings > 0;
      return jsxs('div', { key: entry.session_id, style: { ...(hot ? warnSurface : { border: `1px solid ${hairline}`, borderRadius: 8 }), padding: '8px 10px', minWidth: 0 }, children: [
        jsx('div', { title: entry.title || entry.session_id, style: { fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, children: entry.title || 'Untitled session' }),
        Array.isArray(entry.strip) && entry.strip.length ? jsx('div', { 'aria-hidden': true, style: { display: 'flex', gap: 2, marginTop: 6 }, children: entry.strip.map((mark, i) =>
          jsx('span', { key: i, style: { width: 9, height: 6, borderRadius: 1, background: mark === 'finding' ? TONE.warn : mark === 'error' ? TONE.bad : 'color-mix(in srgb, var(--ui-accent) 50%, transparent)' } })) }) : null,
        jsx('div', { style: { fontSize: 10.5, color: TONE.off, marginTop: 3 }, children: [`${shown(entry.calls)} call${entry.calls === 1 ? '' : 's'}`, hot ? `${entry.findings} need${entry.findings === 1 ? 's' : ''} you` : null, relativeTime(entry.last, now)].filter(Boolean).join(' · ') }),
      ] });
    }) }),
  ] });
}
function turns(activity, layout, now) {
  const head = calls => jsxs('div', { style: { ...caption, justifyContent: 'space-between' }, children: [
    jsxs('span', { style: { display: 'inline-flex', alignItems: 'center', gap: 6 }, children: [dot('ok'), 'This conversation'] }),
    calls !== null ? jsx('span', { style: { fontWeight: 400, letterSpacing: 0, textTransform: 'none' }, children: `${calls} call${calls === 1 ? '' : 's'}` }) : null,
  ] });
  if (activity === null) return jsxs('div', { 'aria-label': 'This conversation', children: [head(null), jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: 'Tool activity is unavailable (no Hermes records).' })] });
  if (!activity.session_id) return jsxs('div', { 'aria-label': 'This conversation', children: [head(null), jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: 'Open a conversation to see its tool calls.' })] });
  if (!activity.turns.length) return jsxs('div', { 'aria-label': 'This conversation', children: [head(0), jsx('div', { style: { fontSize: 11, color: TONE.muted }, children: 'No tool calls recorded in this conversation yet.' })] });
  return jsxs('div', { 'aria-label': 'This conversation', children: [
    head(Number.isInteger(activity.calls) ? activity.calls : null),
    ...activity.turns.map((turn, index) => jsxs('div', { key: turn.turn_id || index, style: { borderTop: `1px solid ${hairline}`, padding: '6px 0 4px' }, children: [
      jsxs('div', { style: { display: 'flex', justifyContent: 'space-between', columnGap: 8, marginBottom: 2, minWidth: 0 }, children: [
        jsx('span', { title: turnKind(TURN_KIND_TITLE, turn.kind) || turn.request || undefined, style: { fontWeight: 600, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: turnKind(TURN_KIND_LABEL, turn.kind) ? TONE.muted : undefined }, children: turnKind(TURN_KIND_LABEL, turn.kind) || turn.request || (index === 0 ? 'Latest turn' : `Turn at ${clockTime(turn.started)}`) }),
        jsx('span', { style: { color: TONE.off, fontSize: 11, whiteSpace: 'nowrap' }, children: `${relativeTime(turn.started, now)} · ${shown(turn.count)} call${turn.count === 1 ? '' : 's'}` }),
      ] }),
      ...turn.calls.slice(-CALLS_PER_TURN).map((call, i) => callRow(call, i, layout)),
      turn.calls.length > CALLS_PER_TURN ? jsx('div', { style: { fontSize: 10.5, color: TONE.off, paddingLeft: 8 }, children: `+${turn.calls.length - CALLS_PER_TURN} earlier in this turn` }) : null,
    ] })),
  ] });
}

// ---- Compact forms: rail (thin), strip (short), tiny (both) -------------------------------------
// Icons and numbers only; every word moves into a tooltip, and open findings open in a popover
// with the same guarded cards as the full overview.
function coverageIcon(coverage, reason, size = 16) {
  return jsx(Tip, { label: [coverage.text, 'log-only', reason].filter(Boolean).join(' · '), children:
    jsx('span', { role: 'img', tabIndex: 0, 'aria-label': `Coverage: ${coverage.text}${reason ? `. ${reason}` : ''}`, style: { display: 'inline-flex', color: TONE[coverage.tone], flexShrink: 0 }, children: jsx(Codicon, { name: coverage.icon, size, 'aria-hidden': true }) }) });
}
function needsBadge(needs, ui, wordy, stale = false) {
  const count = stale ? null : needs?.count;
  if (!Number.isInteger(count)) return jsx(Tip, { label: stale ? 'Open findings unknown: the overview is stale' : 'Open findings unknown: review records unavailable', children:
    jsx('span', { role: 'img', tabIndex: 0, 'aria-label': 'Open findings: unknown', style: { color: TONE.off, fontWeight: 600 }, children: '—' }) });
  if (count === 0) return jsx(Tip, { label: 'Nothing needs you', children:
    jsx('span', { role: 'img', tabIndex: 0, 'aria-label': 'Nothing needs you', style: { display: 'inline-flex', color: TONE.ok }, children: jsx(Codicon, { name: 'check', size: 14, 'aria-hidden': true }) }) });
  const text = wordy ? `${count} need${count === 1 ? 's' : ''} you` : String(count);
  return jsxs(Popover, { children: [
    jsx(Tip, { label: `${count} finding${count === 1 ? '' : 's'} need${count === 1 ? 's' : ''} you · click to review`, children: jsx(PopoverTrigger, { asChild: true, children:
      jsx('button', { type: 'button', 'aria-label': `${count} finding${count === 1 ? '' : 's'} need${count === 1 ? 's' : ''} you`, 'data-needs-badge': true,
        style: { font: 'inherit', fontSize: 11, fontWeight: 700, cursor: 'pointer', borderRadius: 999, minWidth: 24, height: 24, padding: '0 7px', flexShrink: 0, whiteSpace: 'nowrap',
          color: '#1b1300', background: TONE.warn, border: 0 }, children: text }) }) }),
    jsx(PopoverContent, { align: 'end', side: 'bottom', style: { width: 300, maxHeight: 440, overflowY: 'auto', padding: 10, fontSize: 12 }, children:
      needsYou(needs, 'narrow', ui) }),
  ] });
}
function compactNumber(value, text, tone, tip) {
  return jsx(Tip, { label: tip, children: jsxs('span', { role: 'img', tabIndex: 0, 'aria-label': `${text}: ${Number.isInteger(value) ? value : 'unknown'}`, style: { display: 'inline-flex', flexDirection: 'column', alignItems: 'center', lineHeight: 1.1 }, children: [
    jsx('span', { style: { fontSize: 13, fontWeight: 600, fontVariantNumeric: 'tabular-nums', color: tone ? TONE[tone] : 'inherit' }, children: shown(value) }),
    jsx('span', { style: { fontSize: 9, color: TONE.off }, children: text }),
  ] }) });
}
function railStrip(today) {
  const calls = hourly(today?.rolling_24h?.hourly_calls, n => Number.isInteger(n) && n >= 0);
  if (!calls) return null;
  const marks = hourly(today?.rolling_24h?.hours_with_findings, v => typeof v === 'boolean');
  const top = Math.max(1, ...calls);
  // Newest hour at the bottom, like a log.
  return jsx(Tip, { label: `Tool calls per hour, last 24 hours (newest at the bottom): ${calls.reduce((a, b) => a + b, 0)}`, children:
    jsx('div', { role: 'img', tabIndex: 0, 'aria-label': 'Tool calls per hour, last 24 hours', style: { display: 'flex', flexDirection: 'column', gap: 1, width: 40 }, children: calls.map((n, i) =>
      jsx('span', { key: i, style: { height: 3, borderRadius: 1, width: Math.max(3, Math.round(40 * n / top)), background: marks?.[i] ? TONE.warn : n ? 'color-mix(in srgb, var(--ui-accent) 55%, transparent)' : hairline } })) }) });
}
function compactView(form, { coverage, reason, data, stale, width, ui }) {
  const layers = data ? (stale ? data.layers.map(l => ({ ...l, state: l.state === 'off' ? 'off' : 'unknown', word: l.state === 'off' ? layerWord(l) : 'Unknown' })) : data.layers) : [];
  const today = data && !stale ? data.today : null;
  const block = today?.block_level;
  const layerText = layers.map(layer => `${layer.label}: ${layerWord(layer)}`).join(' · ');
  const dotList = vertical => layers.length ? jsx(Tip, { label: layerText, children: jsx('span', { role: 'img', tabIndex: 0, 'aria-label': `Protection layers. ${layerText}`,
    style: { display: 'inline-flex', flexDirection: vertical ? 'column' : 'row', gap: 3, flexShrink: 0, padding: 1 }, children: layers.map(layer => jsx('span', { key: layer.id, style: { display: 'inline-flex' }, children: dot(LAYER_TONE[layer.state]) })) }) }) : null;
  const section = (style, children) => jsxs('section', { 'aria-label': 'Security overview', 'data-layout': form, style: { minWidth: 0, minHeight: 0, overflow: 'hidden', ...style }, children });
  if (form === 'tiny') return section({ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'center', alignContent: 'center', gap: 6, height: '100%' },
    [coverageIcon(coverage, reason), data ? needsBadge(data.needs_you, ui, false, stale) : null]);
  if (form === 'rail') return section({ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 12, height: '100%', paddingTop: 4 }, [
    coverageIcon(coverage, reason, 18),
    data ? needsBadge(data.needs_you, ui, false, stale) : null,
    today ? compactNumber(today.calls, 'calls', null, 'Hermes tool calls since local midnight') : null,
    Number.isInteger(block) && block > 0 ? compactNumber(block, 'block', 'bad', 'Scored block-level today. While monitoring only observes, nothing is stopped.') : null,
    dotList(true),
    railStrip(today),
  ]);
  // strip: one row; words appear as width allows.
  const w = Number.isFinite(width) ? width : 0;
  return section({ display: 'flex', alignItems: 'center', gap: 12, height: '100%' }, [
    jsxs('span', { style: { display: 'inline-flex', alignItems: 'center', gap: 6, flexShrink: 0 }, children: [
      coverageIcon(coverage, reason),
      w >= 300 ? jsx('span', { style: { fontWeight: 600, color: TONE[coverage.tone], whiteSpace: 'nowrap' }, children: coverage.text }) : null,
    ] }),
    data ? needsBadge(data.needs_you, ui, w >= 260, stale) : null,
    today && w >= 230 ? jsx(Tip, { label: 'Hermes tool calls since local midnight', children: jsxs('span', { tabIndex: 0, 'aria-label': `calls today: ${Number.isInteger(today.calls) ? today.calls : 'unknown'}`, style: { whiteSpace: 'nowrap', flexShrink: 0 }, children: [
      jsx('strong', { style: { fontVariantNumeric: 'tabular-nums' }, children: shown(today.calls) }), jsx('span', { style: { color: TONE.muted }, children: ' calls' })] }) }) : null,
    Number.isInteger(block) && block > 0 && w >= 360 ? jsx('span', { style: { whiteSpace: 'nowrap', color: TONE.bad, flexShrink: 0 }, title: 'Scored block-level today; nothing is stopped while observing', children: `${block} block-level` }) : null,
    w >= 420 ? dotList(false) : null,
    today && w >= 520 ? jsx('div', { style: { flex: 1, minWidth: 80 }, children: dayStrip(today, true) }) : null,
  ]);
}
