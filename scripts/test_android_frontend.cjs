/* Offline checks for the Android emulator's front-end changes: node --test scripts/test_android_frontend.cjs
 * (docs/android-p6-frontend.md). Compiles the client's real modules with its installed TypeScript and runs them with
 * their imports stubbed; no client, no backend, no device, no game. Host-neutral: paths are joined with node:path,
 * sources are read as UTF-8, no wall clock is compared and no file is written.
 */
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');
const ts = require('../client/node_modules/typescript');

const SRC = resolve(__dirname, '..', 'client', 'src');
const read = (...parts) => readFileSync(resolve(SRC, ...parts), 'utf8');

function compile(path) {
  return ts.transpileModule(read(...path.split('/')), {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
    fileName: path,
  }).outputText;
}

/** A stand-in for any import a test does not care about: callable, constructible, every property another one. */
function anything() {
  const target = function stub() { return undefined; };
  return new Proxy(target, {
    get: (_, key) => (key === '__esModule' ? true : key === Symbol.toPrimitive ? () => '' : anything()),
    apply: () => undefined,
    construct: () => ({}),
  });
}

/** Runs one client module; `stubs` maps import names to objects, every other import is anything(). */
function load(path, stubs = {}, globals = {}) {
  const context = {
    exports: {}, Error, Promise, Map, Set, JSON, Object, Array, Number, String, Boolean, Symbol, Date, Math,
    setTimeout, clearTimeout, console, crypto: webcrypto,
    require: (id) => (Object.hasOwn(stubs, id) ? stubs[id] : anything()),
    ...globals,
  };
  vm.runInNewContext(compile(path), context, { filename: path });
  return context.exports;
}

const CONTROLLERS = [
  { name: 'win', type: 'Win32' },
  { name: 'mac', type: 'MacOS' },
  { name: 'nikki_android', type: 'Adb', attach_resource_path: ['./resource_android'] },
];

/** A small zustand-like store: setState notifies `subscribe(selector, listener)` listeners like the real store. */
function makeStore(initial) {
  const listeners = [];
  const store = {
    state: initial,
    getState: () => store.state,
    setState(patch) {
      const previous = store.state;
      store.state = { ...previous, ...(typeof patch === 'function' ? patch(previous) : patch) };
      for (const { selector, listener } of [...listeners]) {
        const next = selector(store.state);
        const before = selector(previous);
        if (next !== before) listener(next, before);
      }
    },
    subscribe(selector, listener) {
      const entry = listener ? { selector, listener } : { selector: (state) => state, listener: selector };
      listeners.push(entry);
      return () => listeners.splice(listeners.indexOf(entry), 1);
    },
  };
  return store;
}

function baseState(store, overrides = {}) {
  return {
    projectInterface: { agent: [{ child_exec: 'python' }], controller: CONTROLLERS, resource: [{ name: 'default' }], task: [] },
    instances: [],
    selectedController: {},
    selectedResource: {},
    instanceTaskStatus: {},
    instanceTaskRunStatus: {},
    maaTaskIdMapping: {},
    taskIdToName: {},
    runResultWebhook: '',
    updateInstance: (id, patch) => store.setState((s) => ({
      instances: s.instances.map((item) => (item.id === id ? { ...item, ...patch } : item)),
    })),
    setInstanceTaskStatus: (id, status) => store.setState((s) => ({
      instanceTaskStatus: { ...s.instanceTaskStatus, [id]: status },
    })),
    setInstanceCurrentTaskId() {},
    clearScheduleExecution() {},
    ...overrides,
  };
}

const helpersStubs = { '@/utils/optionHelpers': { findSwitchCase() {} } };
const loadHelpers = () => load('stores/helpers.ts', helpersStubs);

/**
 * The real taskStopService with its imports stubbed. Every Map it creates records its reads and writes (module order:
 * stopPromises, then the Android start watches). Backend stop replies wait for stop.release() unless already released.
 */
/** A clock the stop service runs on instead of the wall clock: time moves only when a test advances it. */
function fakeClock() {
  let now = 0;
  let next = 1;
  const timers = new Map();
  class FakeDate extends Date { static now() { return now; } }
  return {
    globals: {
      Date: FakeDate,
      setTimeout: (fn, ms = 0) => { const id = next++; timers.set(id, { at: now + ms, fn }); return id; },
      clearTimeout: (id) => { timers.delete(id); },
    },
    /** Moves time forward in steps, running due timers and letting promise callbacks settle in between. */
    async advance(ms, step = 50) {
      for (let passed = 0; passed < ms; passed += step) {
        now += step;
        for (const [id, timer] of [...timers]) {
          if (timer.at <= now) { timers.delete(id); timer.fn(); }
        }
        await settle(4);
      }
    },
  };
}

function loadStopService(store, { running = () => false, backend = { run: 0 }, clock } = {}) {
  const sent = [];
  const reached = [];  // the backend run each stop request reached
  const pending = [];
  const stop = {
    released: false,
    release() { stop.released = true; pending.splice(0).forEach((done) => done()); },
    releaseNext() { pending.shift()?.(); },
    pendingCount: () => pending.length,
  };
  const maaService = {
    stopTask: (id) => {
      sent.push(['stopTask', id]);
      reached.push(backend.run);
      return stop.released ? Promise.resolve() : new Promise((done) => { pending.push(done); });
    },
    isRunning: async (id) => running(id),
    stopAgent: async (id) => { sent.push(['stopAgent', id]); },
  };
  const maps = [];
  class RecordingMap extends Map {
    constructor(...args) { super(...args); this.accesses = []; maps.push(this); }
    get(key) { this.accesses.push(['get', key]); return super.get(key); }
    set(key, value) { this.accesses.push(['set', key]); return super.set(key, value); }
    has(key) { this.accesses.push(['has', key]); return super.has(key); }
    delete(key) { this.accesses.push(['delete', key]); return super.delete(key); }
  }
  const service = load('services/taskStopService.ts', {
    '@/types/interface': { normalizeAgentConfigs: (agent) => (agent ? [].concat(agent) : undefined) },
    '@/utils/logger': { loggers: { task: { info() {}, warn() {}, error() {}, debug() {} } } },
    '@/utils/paths': { isTauri: () => true },
    '@/stores/appStore': { useAppStore: store },
    '@/stores/helpers': loadHelpers(),
    './maaService': { maaService },
  }, { Map: RecordingMap, ...(clock ? clock.globals : {}) });
  return { service, sent, reached, stop, maaService, watches: maps[1] };
}

function stopFixture(selected) {
  const store = makeStore({});
  store.state = baseState(store, {
    instances: Object.keys(selected).map((id) => ({ id, name: id, isRunning: true, selectedTasks: [] })),
    selectedController: selected,
  });
  return store;
}

// ---------------------------------------------------------------------------------------------------------------
// taskStopService: the Android start watch (stop counter), the fresh stop, the cleanup order

test('a stop during a watched Android start is counted at once, before the stop itself is sent', async () => {
  const store = stopFixture({ A: 'nikki_android', B: 'nikki_android' });
  const { service, sent, stop } = loadStopService(store);
  const watch = service.watchAndroidStart('A');
  assert.equal(watch.stopped(), false);
  const first = service.stopInstanceTasks('A');
  assert.equal(watch.stopped(), true, 'counted synchronously, while the backend stop is still in flight');
  const other = service.watchAndroidStart('B');
  assert.equal(other.stopped(), false, 'per instance');
  stop.release();
  assert.equal(await first, true);
  watch.end();
  other.end();
  assert.deepEqual(sent.filter(([kind]) => kind === 'stopTask'), [['stopTask', 'A']]);
});

test('a watch only sees stops after it began, and an ended watch no longer counts', async () => {
  const store = stopFixture({ A: 'nikki_android' });
  const { service, stop, watches } = loadStopService(store);
  stop.release();
  await service.stopInstanceTasks('A');  // before any watch: nothing is recorded for it
  assert.equal(watches.size, 0);
  const watch = service.watchAndroidStart('A');
  assert.equal(watch.stopped(), false);
  watch.end();
  assert.equal(watches.size, 0);
  await service.stopInstanceTasks('A');
  assert.equal(watch.stopped(), false);
  // An old watch's end() never removes a newer watch of the same instance.
  const newer = service.watchAndroidStart('A');
  watch.end();
  await service.stopInstanceTasks('A');
  assert.equal(newer.stopped(), true);
  newer.end();
});

test('Win32 and native Mac stops never write the Android start watches', async () => {
  const store = stopFixture({ W: 'win', M: 'mac' });
  const { service, sent, stop, watches } = loadStopService(store);
  for (const id of ['W', 'M']) {
    const stopping = service.stopInstanceTasks(id);
    stop.release();
    assert.equal(await stopping, true);
  }
  assert.deepEqual(sent, [['stopTask', 'W'], ['stopAgent', 'W'], ['stopTask', 'M'], ['stopAgent', 'M']]);
  assert.equal(watches.size, 0);
  assert.deepEqual(watches.accesses.filter(([kind]) => kind !== 'get'), [], 'only a lookup that misses');
});

test('the compensating stop of an Android start reaches the backend while an earlier stop is pending', async () => {
  const store = stopFixture({ A: 'nikki_android' });
  const { service, sent, stop } = loadStopService(store);
  const watch = service.watchAndroidStart('A');
  const first = service.stopInstanceTasks('A');
  await Promise.resolve();
  assert.deepEqual(sent, [['stopTask', 'A']]);
  const compensating = service.stopInstanceTasks('A', { fresh: true });
  await Promise.resolve();
  assert.deepEqual(sent, [['stopTask', 'A'], ['stopTask', 'A']], 'the backend receives the second stop at once');
  assert.equal(service.androidStopPending('A'), true);
  stop.releaseNext();  // the earlier stop's reply: it waits, stops the agent and cleans up
  assert.equal(await first, true);
  assert.equal(service.androidStopPending('A'), true, 'still one pending operation until the fresh stop settled');
  stop.releaseNext();
  assert.equal(await compensating, true);
  assert.equal(service.androidStopPending('A'), false);
  watch.end();
  // The run had already ended when the earlier stop settled: no third backend stop.
  assert.equal(sent.filter(([kind]) => kind === 'stopTask').length, 2);
});

test('without a watched Android start a fresh stop joins the pending one (desktop and Adb alike)', async () => {
  for (const controller of ['win', 'mac', 'nikki_android']) {
    const store = stopFixture({ X: controller });
    const { service, sent, stop } = loadStopService(store);
    const pendingStop = service.stopInstanceTasks('X');
    const joined = service.stopInstanceTasks('X', { fresh: true });
    stop.release();
    assert.equal(await pendingStop, true);
    assert.equal(await joined, true);
    assert.deepEqual(sent.filter(([kind]) => kind === 'stopTask'), [['stopTask', 'X']], controller);
  }
});

function recordCleanup(store) {
  const order = [];
  const { updateInstance, setInstanceTaskStatus } = store.state;
  store.state.updateInstance = (id, patch) => { order.push(['isRunning', patch.isRunning]); updateInstance(id, patch); };
  store.state.setInstanceTaskStatus = (id, status) => { order.push(['status', status]); setInstanceTaskStatus(id, status); };
  return order;
}

test('stopping an Adb instance clears its status before isRunning flips; desktop keeps upstream order', async () => {
  for (const [controller, expected] of [
    ['nikki_android', [['status', null], ['isRunning', false], ['status', null]]],
    ['win', [['isRunning', false], ['status', null]]],
    ['mac', [['isRunning', false], ['status', null]]],
  ]) {
    const store = stopFixture({ X: controller });
    const order = recordCleanup(store);
    const { service, stop } = loadStopService(store);
    stop.release();
    assert.equal(await service.stopInstanceTasks('X'), true);
    assert.deepEqual(order, expected, controller);
  }
});

test('the start helpers: pre-actions and pretasks refuse an Android start; the run controller', () => {
  const { service } = loadStopService(stopFixture({}));
  const { androidStartRefusal, controllerForRun } = service;
  assert.equal(androidStartRefusal(undefined, false), null);
  assert.equal(androidStartRefusal([], false), null);
  assert.equal(androidStartRefusal([{ enabled: false, program: '/Applications/Game.app' }], false), null);
  assert.equal(androidStartRefusal([{ enabled: true, program: '   ' }], false), null);
  assert.match(androidStartRefusal([{ enabled: true, program: 'C:\\Game\\launcher.exe' }], false), /前置程序/);
  assert.match(androidStartRefusal([], true), /前置任务/);
  const adb = { name: 'nikki_android', type: 'Adb' };
  const win = { name: 'win', type: 'Win32' };
  const mac = { name: 'mac', type: 'MacOS' };
  assert.equal(controllerForRun(adb, win), 'nikki_android', 'scheduled Android target, desktop tab');
  assert.equal(controllerForRun(win, adb), 'win', 'scheduled desktop target, Android tab');
  assert.equal(controllerForRun(win, mac), 'mac', 'desktop target and tab: the tab, as upstream');
  assert.equal(controllerForRun(mac, mac), 'mac');
});

// ---------------------------------------------------------------------------------------------------------------
// maaService.startTasks: beforeSubmit

function maaHarness(native) {
  const snapshot = { instances: { A: { is_running: false, task_run_state: null } } };
  const order = [];
  const dataset = {};
  const invoke = async (command, args) => {
    order.push(command);
    if (command === 'maa_get_all_states') return snapshot;
    if (command === 'maa_start_tasks') return [5];
    throw new Error(`Unexpected invoke: ${command}`);
  };
  const service = load('services/maaService.ts', {
    '@tauri-apps/api/core': { invoke },
    '@/utils/logger': { loggers: { maa: { info() {}, debug() {}, warn() {}, error() {} } } },
    '@/utils/passwordOptionValues': { redactSecretsInText: (text) => text },
    '@/utils/paths': { isTauri: () => native },
    '@/utils/backendApi': {
      apiGet: async () => { order.push('maa_get_all_states'); return snapshot; },
      apiPost: async () => { order.push('maa_start_tasks'); return { taskIds: [5] }; },
    },
    '@/stores/appStore': { useAppStore: { getState: () => ({ devMode: false, projectInterface: { task: [] } }) } },
    '@/utils/developerTasks': { isDeveloperTask: () => false },
    '@/services/updateService': { isUpdateInstalledPendingRestart: () => false },
  }, { document: { documentElement: { dataset } } }).maaService;
  return { service, order, dataset };
}

const TASKS = [{ entry: 'MaaNikki_Android_Mailbox', pipeline_override: '{}' }];

for (const native of [true, false]) {
  const mode = native ? 'desktop' : 'browser';
  test(`${mode}: beforeSubmit runs after the running check and right before the request`, async () => {
    const h = maaHarness(native);
    const ids = await h.service.startTasks('A', TASKS, undefined, '.', false, undefined, undefined, undefined,
      () => h.order.push('beforeSubmit'));
    assert.deepEqual([...ids], [5]);
    assert.deepEqual(h.order, ['maa_get_all_states', 'beforeSubmit', 'maa_start_tasks']);
  });
  test(`${mode}: a beforeSubmit that throws sends nothing and clears the starting marks`, async () => {
    const h = maaHarness(native);
    await assert.rejects(h.service.startTasks('A', TASKS, undefined, '.', false, undefined, undefined, undefined,
      () => { throw new Error('stopped'); }), /stopped/);
    assert.deepEqual(h.order, ['maa_get_all_states']);
    assert.equal(h.dataset.maanikkiStarting, undefined);
    assert.equal(h.dataset.maanikkiStartingInstance, undefined);
  });
  test(`${mode}: without beforeSubmit (every non-Android start) the request goes out as before`, async () => {
    const h = maaHarness(native);
    await h.service.startTasks('A', TASKS);
    assert.deepEqual(h.order, ['maa_get_all_states', 'maa_start_tasks']);
  });
}

// ---------------------------------------------------------------------------------------------------------------
// Toolbar: the start path, driven through the schedule trigger (startTasksForInstance itself)

const PRETASK = '__MXU_PRETASK__launch';

/** Lets every pending promise callback and zero-delay timer run (no wall-clock wait). */
async function settle(rounds = 20) {
  for (let i = 0; i < rounds; i += 1) await new Promise((done) => setImmediate(done));
}

const EXPLORATION_ID = '__exploration__';

/** The real explorationService (its monitor and reserveDailyWindow) on the harness's store and stop service. */
function loadExploration(store, stopService, calls) {
  let created;
  const zustand = {
    create: (init) => {
      const listeners = [];
      const hook = {
        state: undefined,
        getState: () => hook.state,
        setState(patch) {
          const previous = hook.state;
          hook.state = { ...previous, ...(typeof patch === 'function' ? patch(previous) : patch) };
          for (const listener of [...listeners]) listener(hook.state, previous);
        },
        subscribe(listener) { listeners.push(listener); return () => listeners.splice(listeners.indexOf(listener), 1); },
      };
      hook.state = init(hook.setState, hook.getState);
      created = hook;
      return hook;
    },
  };
  const backendRunning = () => store.state.instances.filter((item) => item.isRunning).map((item) => item.id);
  const maaService = {
    getAllStates: async () => ({
      instances: Object.fromEntries([...backendRunning(), EXPLORATION_ID].map((id) => [id, {
        isRunning: id === EXPLORATION_ID ? calls.explorationRunning === true : true, taskRunState: null }])),
    }),
    findWin32Windows: async () => [{ handle: 1, window_name: '无限暖暖', class_name: 'game' }],
    isWorkstationLocked: async () => false,
    createInstance: async () => {},
    destroyInstance: async () => {},
    init: async () => {},
    connectController: async () => 9,
    loadResource: async () => [3],
    startTasks: async (id) => { calls.push(['explorationStart', id]); calls.explorationRunning = true; return [7]; },
  };
  const module = load('services/explorationService.ts', {
    zustand,
    sonner: { toast: { error() {} } },
    '@/stores/appStore': { useAppStore: store },
    '@/types/exploration': { EXPLORATION_INSTANCE_ID: EXPLORATION_ID, explorationFeatures: [{ key: 'collect' }] },
    '@/types/interface': { normalizeAgentConfigs: (agent) => (agent ? [].concat(agent) : undefined) },
    '@/utils/controller': {
      buildDesktopWindowControllerConfig: () => ({ type: 'MacOS' }),
      findGameWindowController: (list) => list?.find((item) => item.type === 'MacOS'),
      getDesktopWindowFilters: () => ({}),
    },
    '@/utils/resourcePath': { computeResourcePaths: () => ['resource'] },
    '@/utils/pipelineOverride': { generateTaskPipelineOverride: () => '{}' },
    '@/utils/piEnv': { buildPiEnvVars: () => ({}) },
    '@/i18n': { getInterfaceLangKey: () => 'zh_cn' },
    '@/utils/paths': { isTauri: () => true },
    '@/utils/logger': { loggers: { task: { info() {}, warn() {}, error() {}, debug() {} } } },
    '@/components/connection/callbackCache': {
      startGlobalCallbackListener: async () => {}, waitForCtrlResult: async () => 'succeeded',
      waitForResResult: async () => 'succeeded',
    },
    './maaService': { maaService },
    './taskStopService': stopService,
  }, {
    window: { setTimeout, clearTimeout, addEventListener() {}, removeEventListener() {} },
    document: { visibilityState: 'visible', addEventListener() {}, removeEventListener() {} },
  });
  return { module, store: created };
}

function toolbarHarness({ instances, active, selected, tasks = [], pretask = [], exploration = false }) {
  const store = makeStore({});
  const calls = [];
  const logs = [];
  const projectInterface = {
    agent: [{ child_exec: 'python' }], controller: CONTROLLERS, resource: [{ name: 'default' }],
    task: [
      { name: 'mailbox', entry: 'MaaNikki_Android_Mailbox', controller: ['nikki_android'] },
      { name: 'daily', entry: 'MaaNikki_Daily', controller: ['win', 'mac'] },
      ...tasks,
    ],
    pretask,
  };
  store.state = baseState(store, {
    projectInterface,
    instances,
    activeInstanceId: active,
    selectedController: selected,
    selectedResource: {},
    instanceConnectionStatus: Object.fromEntries(instances.map((i) => [i.id, 'Connected'])),
    instanceResourceLoaded: Object.fromEntries(instances.map((i) => [i.id, true])),
    instanceLogs: {},
    interfaceTranslations: {},
    instanceTaskRunStatus: {},
    scheduleExecutions: {},
    globalOptionValues: {},
    preActionConnectDelaySec: 0,
    devMode: false,
    language: 'zh-CN',
    basePath: '/app',
    addLog: (id, entry) => logs.push([id, entry.type, entry.message]),
    collapseAllTasks() {}, selectAllTasks() {}, setInstanceConnectionStatus() {}, setInstanceResourceLoaded() {},
    setScheduleExecution() {}, registerCtrlIdName() {}, registerResIdName() {}, registerResBatch() {},
    registerTaskIdName() {}, registerEntryTaskName() {}, setShowAddTaskPanel() {}, setRightPanelCollapsed() {},
    explorationSettings: { collect: true }, maaInitialized: true, maaVersion: '5', tcpCompatMode: false,
    setExplorationEnabledPreference() {},
  });
  const backend = { run: 0 };
  const stopper = loadStopService(store, { backend });
  stopper.stop.release();
  // Every time isRunning is published for an instance (the exploration monitor wakes on it).
  const published = [];
  store.subscribe((state) => state.instances, (now) => {
    for (const item of now) if (item.isRunning) published.push(item.id);
  });
  // What happens while the start is prepared or the request is "on the way": tests set these.
  const during = { prepare: async () => {}, beforeSubmit: async () => {}, afterSubmit: async () => {} };
  let prepared = false;
  const maaService = {
    getInstanceState: async () => {
      if (!prepared) { prepared = true; await during.prepare(); }
      return { connectionStatus: 'Connected', resourceLoaded: true };
    },
    isRunning: async () => false,
    stopAgent: async (id) => calls.push(['stopAgent', id]),
    setPreActionStop: async (id, value) => calls.push(['setPreActionStop', id, value]),
    runAction: async (id, program) => { calls.push(['runAction', program]); throw new Error('no such program'); },
    runPretask: async (id, exec) => { calls.push(['runPretask', exec]); return { exitCode: 0 }; },
    isProcessRunning: async () => false,
    isWorkstationLocked: async () => false,
    startTasks: async (id, taskConfigs, agents, cwd, tcp, piEnvs, controllerInfo, secrets, beforeSubmit) => {
      calls.push(['startTasks', id, { taskConfigs, piEnvs, controllerInfo, beforeSubmit: typeof beforeSubmit }]);
      await during.beforeSubmit();
      beforeSubmit?.();
      backend.run += 1;
      calls.push(['submitted', id, backend.run]);
      await during.afterSubmit();
      return [11];
    },
  };
  // The stop service shares this maaService for its backend stop.
  Object.assign(stopper.maaService, { isRunning: async () => false });
  const triggers = {};
  const realPretasks = { isPretaskName: (name) => name.startsWith('__MXU_PRETASK__') };
  const stubs = {
    react: {
      useState: (init) => [typeof init === 'function' ? init() : init, () => {}],
      useRef: (value) => ({ current: value }),
      useCallback: (fn) => fn,
      useMemo: (fn) => fn(),
      useEffect: (fn) => { fn(); },
    },
    'react/jsx-runtime': { jsx: () => null, jsxs: () => null, Fragment: 'Fragment' },
    'react-i18next': { useTranslation: () => ({ t: (key) => key }) },
    '@/stores/appStore': { useAppStore: Object.assign((selector) => (selector ? selector(store.state) : store.state), store) },
    'zustand/react/shallow': { useShallow: (fn) => fn },
    '@/stores/helpers': loadHelpers(),
    '@/services/maaService': { maaService, TaskStartRejectedError: class TaskStartRejectedError extends Error {} },
    '@/services/telemetryService': { buildTaskOptionSummary: () => ({}) },
    '@/utils/passwordOptionValues': { collectPasswordPlaintextsFromRunnableTasks: () => [] },
    '@/utils': {
      loggers: { task: { info() {}, warn() {}, error() {}, debug() {} } },
      generateTaskPipelineOverride: (selectedTask, pi, controllerName) => JSON.stringify({ controller: controllerName }),
      computeResourcePaths: () => [],
      requiresUnlockedWorkstation: () => false,
    },
    '@/types/specialTasks': { getMxuSpecialTask: () => undefined },
    '@/types/pretasks': {
      ...realPretasks,
      getPretaskItem: (pi, name) => (realPretasks.isPretaskName(name)
        ? (pi?.pretask ?? []).find((item) => `__MXU_PRETASK__${item.name}` === name) : undefined),
      buildPretaskArgs: () => [],
      buildPretaskDef: (item) => ({ name: `__MXU_PRETASK__${item.name}`, entry: 'MXU_PRETASK', controller: item.controller }),
      resolveCompatTaskDef: (pi, name) => (realPretasks.isPretaskName(name)
        ? { name, controller: (pi?.pretask ?? []).find((item) => `__MXU_PRETASK__${item.name}` === name)?.controller }
        : pi?.task.find((def) => def.name === name)),
    },
    '@/types/interface': { normalizeAgentConfigs: (agent) => (agent ? [].concat(agent) : undefined) },
    '@/utils/controller': { isDesktopWindowControllerType: () => true },
    '@/services/contentResolver': { resolveI18nText: (text) => text },
    '@/components/connection/callbackCache': { startGlobalCallbackListener: async () => {}, waitForResResult: async () => 'succeeded' },
    '@/services/scheduleService': {
      scheduleService: { setTriggerCallback: (cb) => { triggers.schedule = cb; }, start() {}, stop() {} },
    },
    '@/services/taskStopService': stopper.service,
    '@/services/taskStartService': { taskStartService: { setHandler: (cb) => { triggers.handler = cb; } } },
    '@/services/explorationService': exploration ? undefined : {
      reserveDailyWindow: async () => { calls.push(['reserveDailyWindow']); return () => calls.push(['releaseExploration']); },
      explorationOwnsWindow: () => false,
      useExplorationStore: { getState: () => ({ enabled: false, status: 'off' }) },
    },
    '@/services/updateService': { isUpdateInstalledPendingRestart: () => false },
    '@/services/wardrobeService': { wardrobeBusy: () => false },
    '@/services/fishingService': { fishingBusy: () => false },
    '@/utils/taskRunFilter': {
      isTaskSelectedForRun: (task) => task.enabled,
      filterTasksForRun: (list) => list.filter((task) => task.enabled),
    },
    '@/utils/developerTasks': { isTaskAvailable: () => true },
    '@/utils/paths': { isTauri: () => true },
    '@/utils/piEnv': { buildPiEnvVars: ({ controllerName }) => ({ PI_CONTROLLER: controllerName }) },
    '@/utils/checkboxOptionValidation': { validateInstanceCheckboxCounts: () => [], formatCheckboxCountViolation: () => '' },
  };
  const real = exploration ? loadExploration(store, stopper.service, calls) : undefined;
  if (real) stubs['@/services/explorationService'] = real.module;
  const handlers = {};
  const events = {
    addEventListener: (type, handler) => { handlers[type] = handler; }, removeEventListener() {}, dispatchEvent() {},
  };
  const document = { ...events, documentElement: { dataset: {} }, getElementById: () => null };
  const toolbar = load('components/Toolbar.tsx', stubs, { document, window: { ...events, document } });
  toolbar.Toolbar({ showAddPanel: false, onToggleAddPanel() {} });
  assert.equal(typeof triggers.schedule, 'function', 'the schedule trigger is registered');
  assert.equal(typeof handlers['mxu-stop-tasks'], 'function', 'the stop hotkey handler is registered');
  const startScheduled = (id) => triggers.schedule(store.state.instances.find((i) => i.id === id), 'policy', '08:00');
  /** The stop hotkey (F11 or the configured one), through the toolbar's own handler. */
  const stopHotkey = () => handlers['mxu-stop-tasks']({ detail: { source: 'hotkey', combo: 'F11' } });
  /** React renders again after a store change (the start reads the selection captured by the render). */
  const rerender = () => toolbar.Toolbar({ showAddPanel: false, onToggleAddPanel() {} });
  return {
    store, calls, logs, during, stopper, backend, published, startScheduled, stopHotkey, rerender, exploration: real,
    kinds: () => calls.map(([kind]) => kind),
  };
}

function inst(id, { preActions = [], tasks = [{ id: `${id}-1`, taskName: 'mailbox', enabled: true }] } = {}) {
  return { id, name: id, isRunning: false, selectedTasks: tasks, preActions, savedDevice: undefined };
}

const DAILY = (id) => [{ id: `${id}-1`, taskName: 'daily', enabled: true }];
const PRE_ACTION = [{ id: 'p1', enabled: true, program: '/Applications/Launcher.app', args: '', waitForExit: true }];

test('an Android start with pre-actions is refused before anything runs and leaves exploration assist alone', async () => {
  const h = toolbarHarness({ instances: [inst('A', { preActions: PRE_ACTION })], active: 'A', selected: { A: 'nikki_android' } });
  assert.equal(await h.startScheduled('A'), false);
  assert.deepEqual(h.calls, [], 'no exploration reservation, no pre-action control, no program, no start request');
  assert.ok(h.logs.some(([, type, message]) => type === 'error' && /前置程序/.test(message)));
  assert.equal(h.stopper.watches.size, 0, 'no watch is left behind');
});

test('an Android start with an enabled pretask is refused the same way', async () => {
  const pretask = [{ name: 'launch', exec: 'launcher', controller: undefined }];
  const tasks = [{ id: 'A-0', taskName: PRETASK, enabled: true }, { id: 'A-1', taskName: 'mailbox', enabled: true }];
  const h = toolbarHarness({ instances: [inst('A', { tasks })], active: 'A', selected: { A: 'nikki_android' }, pretask });
  assert.equal(await h.startScheduled('A'), false);
  assert.deepEqual(h.calls, []);
  assert.ok(h.logs.some(([, type, message]) => type === 'error' && /前置任务/.test(message)));
});

test('an Android start without pre-actions skips the exploration reservation and passes beforeSubmit', async () => {
  const h = toolbarHarness({ instances: [inst('A')], active: 'A', selected: { A: 'nikki_android' } });
  assert.equal(await h.startScheduled('A'), true);
  assert.deepEqual(h.kinds(), ['startTasks', 'submitted']);
  assert.equal(h.calls[0][2].beforeSubmit, 'function');
  assert.equal(h.stopper.watches.size, 0, 'the watch ends with the start');
});

test('desktop starts run pretasks, pre-actions and the exploration reservation exactly as upstream', async () => {
  for (const controller of ['win', 'mac']) {
    const pretask = [{ name: 'launch', exec: 'launcher', controller: ['win', 'mac'] }];
    const tasks = [{ id: 'W-0', taskName: PRETASK, enabled: true }, ...DAILY('W')];
    const h = toolbarHarness({
      instances: [inst('W', { preActions: PRE_ACTION, tasks })], active: 'W', selected: { W: controller }, pretask,
    });
    assert.equal(await h.startScheduled('W'), true, controller);
    assert.deepEqual(h.kinds(), [
      'reserveDailyWindow', 'setPreActionStop', 'runPretask', 'setPreActionStop', 'setPreActionStop', 'runAction',
      'setPreActionStop', 'startTasks', 'submitted', 'releaseExploration',
    ], controller);
    assert.equal(h.calls.find(([kind]) => kind === 'startTasks')[2].beforeSubmit, 'undefined', 'no Android check');
    assert.equal(h.stopper.watches.size, 0);
    assert.deepEqual(h.stopper.watches.accesses.filter(([kind]) => kind === 'set'), [], 'never watched');
  }
});

test('a stop pressed after Start but before the request is sent cancels the Android start', async () => {
  const h = toolbarHarness({ instances: [inst('A')], active: 'A', selected: { A: 'nikki_android' } });
  h.during.beforeSubmit = async () => { await h.stopper.service.stopInstanceTasks('A'); };
  assert.equal(await h.startScheduled('A'), false);
  assert.deepEqual(h.kinds(), ['startTasks'], 'never submitted, no exploration reservation');
  assert.deepEqual(h.stopper.sent, [['stopTask', 'A'], ['stopAgent', 'A']], 'the stop itself went through');
  assert.equal(h.store.state.instances[0].isRunning, false);
  assert.equal(h.store.state.instanceTaskStatus.A, null, 'cancelled, not failed');
  assert.ok(!h.logs.some(([, type]) => type === 'error'), 'no failure is reported');
});

test('a stop pressed after the request left but before the backend answered sends a fresh stop', async () => {
  const h = toolbarHarness({ instances: [inst('A')], active: 'A', selected: { A: 'nikki_android' } });
  // The earlier stop's backend reply stays pending, as when it reached an idle slot.
  const stopper = h.stopper;
  stopper.stop.released = false;
  let earlier;
  h.during.afterSubmit = async () => { earlier = stopper.service.stopInstanceTasks('A'); };
  assert.equal(await h.startScheduled('A'), true);
  await Promise.resolve();
  assert.deepEqual(stopper.sent.filter(([kind]) => kind === 'stopTask'), [['stopTask', 'A'], ['stopTask', 'A']],
    'the compensating stop went out while the earlier one was still pending');
  stopper.stop.release();
  assert.equal(await earlier, true);
});

test('a desktop stop during a desktop start does not cancel it (upstream behaviour)', async () => {
  const h = toolbarHarness({ instances: [inst('W', { tasks: DAILY('W') })], active: 'W', selected: { W: 'win' } });
  h.during.beforeSubmit = async () => { await h.stopper.service.stopInstanceTasks('W'); };
  assert.equal(await h.startScheduled('W'), true);
  assert.ok(h.kinds().includes('submitted'));
  assert.equal(h.stopper.sent.filter(([kind]) => kind === 'stopTask').length, 1, 'no compensating stop');
  assert.deepEqual(h.stopper.watches.accesses.filter(([kind]) => kind === 'set'), []);
});

test('an Android start is refused while the exploration assist runs, before isRunning is published (real monitor)', { timeout: 60000 }, async () => {
  const h = toolbarHarness({ instances: [inst('A')], active: 'A', selected: { A: 'nikki_android' }, exploration: true });
  const { module, store: assist } = h.exploration;
  module.setExplorationEnabled(true);
  await settle();
  assert.equal(assist.getState().status, 'running', 'the assist is up with its own task');
  assert.equal(module.explorationOwnsWindow(), true);
  const stopMonitor = module.monitorExploration();
  try {
    assert.equal(await h.startScheduled('A'), false);
    await settle();
    assert.deepEqual(h.published, [], 'isRunning never published: the monitor never woke');
    assert.equal(assist.getState().status, 'running', 'the assist was never paused');
    assert.deepEqual(h.stopper.sent, [], 'nothing stopped the assist');
    assert.ok(!h.kinds().includes('startTasks'));
    assert.ok(h.logs.some(([, type, message]) => type === 'error' && /辅助功能正在运行/.test(message)));
  } finally {
    stopMonitor();  // its timers would keep the process alive
  }
});

test('a desktop start still pauses the exploration assist through reserveDailyWindow (upstream behaviour)', async () => {
  const h = toolbarHarness({
    instances: [inst('M', { tasks: DAILY('M') })], active: 'M', selected: { M: 'mac' }, exploration: true,
  });
  const { module, store: assist } = h.exploration;
  module.setExplorationEnabled(true);
  await settle();
  assert.equal(assist.getState().status, 'running');
  assert.equal(await h.startScheduled('M'), true);
  assert.deepEqual(h.stopper.sent.slice(0, 1), [['stopTask', EXPLORATION_ID]], 'the assist is stopped first');
  assert.equal(assist.getState().status, 'paused');
});

for (const active of ['A', 'W']) {
  test(`the stop hotkey cancels a watched Android start during preparation (${active === 'A' ? 'its own tab' : 'scheduled from another tab'})`, async () => {
    const h = toolbarHarness({
      instances: [inst('W', { tasks: DAILY('W') }), inst('A')], active, selected: { W: 'win', A: 'nikki_android' },
    });
    h.during.prepare = async () => { await h.stopHotkey(); };  // while the connection is being checked
    assert.equal(await h.startScheduled('A'), false);
    assert.deepEqual(h.stopper.sent.filter(([kind]) => kind === 'stopTask'), [['stopTask', 'A']]);
    assert.ok(!h.kinds().includes('startTasks'), 'nothing submitted');
    assert.deepEqual(h.published, [], 'never shown as running');
    assert.equal(h.store.state.instanceTaskStatus.A, null, 'cancelled, not failed');
    assert.ok(!h.logs.some(([, type]) => type === 'error'));
  });
}

test('the stop hotkey during a desktop start\'s preparation does nothing, as upstream', async () => {
  const h = toolbarHarness({ instances: [inst('W', { tasks: DAILY('W') })], active: 'W', selected: { W: 'win' } });
  h.during.prepare = async () => { await h.stopHotkey(); };
  assert.equal(await h.startScheduled('W'), true);
  assert.deepEqual(h.stopper.sent, []);
  assert.ok(h.kinds().includes('submitted'));
});

test('the compensating stop and its cleanup hold off a restart, so its stops reach only run 1 (Codex runs 1,1,2)', async () => {
  const h = toolbarHarness({ instances: [inst('A')], active: 'A', selected: { A: 'nikki_android' } });
  const { stopper } = h;
  stopper.stop.released = false;  // every backend stop's reply waits until released one by one
  let earlier;
  h.during.afterSubmit = async () => { earlier = stopper.service.stopInstanceTasks('A'); };
  assert.equal(await h.startScheduled('A'), true);  // run 1; the compensating stop goes out after the reply
  await settle();
  assert.deepEqual(stopper.reached, [1, 1]);
  stopper.stop.releaseNext();  // the first stop ends run 1 and cleans up: Start shows again
  assert.equal(await earlier, true);
  assert.equal(h.store.state.instances[0].isRunning, false);
  assert.equal(await h.startScheduled('A'), false, 'refused while the compensating stop is pending');
  assert.ok(h.logs.some(([, type, message]) => type === 'error' && /上一次停止还没结束/.test(message)));
  stopper.stop.releaseNext();
  await settle();
  assert.equal(stopper.service.androidStopPending('A'), false);
  stopper.stop.released = true;
  h.during.afterSubmit = async () => {};  // nobody presses Stop this time
  assert.equal(await h.startScheduled('A'), true, 'run 2');
  await settle();
  assert.equal(h.backend.run, 2);
  assert.deepEqual(stopper.reached, [1, 1], 'no stop reached run 2');
});

test('a pending Android compensation holds off every start of the instance, also on Mac (Codex r2 #4: runs 1,1,2)', async () => {
  const tasks = [{ id: 'A-1', taskName: 'mailbox', enabled: true }, { id: 'A-2', taskName: 'daily', enabled: true }];
  const h = toolbarHarness({ instances: [inst('A', { tasks })], active: 'A', selected: { A: 'nikki_android' } });
  const { stopper } = h;
  stopper.stop.released = false;
  let earlier;
  h.during.afterSubmit = async () => { earlier = stopper.service.stopInstanceTasks('A'); };
  assert.equal(await h.startScheduled('A'), true);  // Android run 1
  await settle();
  assert.deepEqual(stopper.reached, [1, 1]);
  stopper.stop.releaseNext();
  assert.equal(await earlier, true);
  h.during.afterSubmit = async () => {};
  h.store.setState((s) => ({ selectedController: { ...s.selectedController, A: 'mac' } }));  // switched to Mac
  h.rerender();
  assert.equal(await h.startScheduled('A'), false, 'the Mac start waits for the Android compensation');
  assert.equal(h.backend.run, 1);
  stopper.stop.releaseNext();
  await settle();
  assert.equal(stopper.service.androidCompensationPending('A'), false);
  stopper.stop.released = true;
  assert.equal(await h.startScheduled('A'), true, 'Mac run 2');
  await settle();
  assert.equal(h.backend.run, 2);
  assert.equal(h.calls.filter(([kind]) => kind === 'startTasks').pop()[2].controllerInfo.type, 'MacOS');
  assert.deepEqual(stopper.reached, [1, 1], 'only run 1 was stopped');
});

test('a desktop instance without an Android compensation starts as before', async () => {
  const h = toolbarHarness({ instances: [inst('W', { tasks: DAILY('W') })], active: 'W', selected: { W: 'win' } });
  assert.equal(h.stopper.service.androidCompensationPending('W'), false);
  assert.equal(await h.startScheduled('W'), true);
});

test('Android run names are captured by selected_task_id: a refused first post does not shift them (Codex r2 #5)', async () => {
  const tasks = [{ id: 'A-1', taskName: 'mailbox', enabled: true, customName: 'First' },
    { id: 'A-2', taskName: 'mailbox', enabled: true, customName: 'Second' }];
  const h = toolbarHarness({ instances: [inst('A', { tasks })], active: 'A', selected: { A: 'nikki_android' } });
  assert.equal(await h.startScheduled('A'), true);
  // The backend posted only the second task (ID 11); the toolbar's positional naming gave ID 11 the first name.
  h.store.setState((s) => ({
    instanceTaskStatus: { ...s.instanceTaskStatus, A: 'Failed' },
    instanceTaskRunStatus: { A: { 'A-1': 'failed', 'A-2': 'failed' } },
    maaTaskIdMapping: { A: { 11: 'A-2' } },
    taskIdToName: { 11: 'First' },
  }));
  const end = h.stopper.service.androidRunEnd('A', 'A');
  assert.equal(end.title, 'MaaNikki：2 个任务未完成');
  assert.match(end.content, /未完成：First、Second$/);
});

test('a compensating stop after the first stop already settled is registered too (Codex reply order: runs 1,1,2)', async () => {
  const tasks = [{ id: 'A-1', taskName: 'mailbox', enabled: true }, { id: 'A-2', taskName: 'daily', enabled: true }];
  const h = toolbarHarness({ instances: [inst('A', { tasks })], active: 'A', selected: { A: 'nikki_android' } });
  const { stopper } = h;
  stopper.stop.released = false;
  h.during.afterSubmit = async () => {
    // The first stop reaches the backend and settles completely before the start's reply arrives.
    stopper.stop.released = true;
    assert.equal(await stopper.service.stopInstanceTasks('A'), true);
    stopper.stop.released = false;
  };
  assert.equal(await h.startScheduled('A'), true);  // Android run 1; then the compensating stop, nothing pending
  await settle();
  assert.deepEqual(stopper.reached, [1, 1]);
  assert.equal(stopper.service.androidCompensationPending('A'), true, 'registered although no earlier stop was pending');
  h.during.afterSubmit = async () => {};
  h.store.setState((s) => ({ selectedController: { ...s.selectedController, A: 'mac' } }));
  h.rerender();
  assert.equal(await h.startScheduled('A'), false, 'refused until the compensation settled');
  stopper.stop.releaseNext();
  await settle();
  assert.equal(stopper.service.androidCompensationPending('A'), false);
  stopper.stop.released = true;
  assert.equal(await h.startScheduled('A'), true, 'Mac run 2');
  await settle();
  assert.equal(h.backend.run, 2);
  assert.deepEqual(stopper.reached, [1, 1], 'only run 1 was stopped');
});

test('an Android compensation whose backend reply never comes clears after its limit, and the late reply does nothing', async () => {
  const clock = fakeClock();
  const backend = { run: 1 };
  const store = stopFixture({ A: 'nikki_android' });
  const stopper = loadStopService(store, { backend, clock, running: () => true });
  const watch = stopper.service.watchAndroidStart('A');
  const compensation = stopper.service.stopInstanceTasks('A', { fresh: true });  // its reply never comes
  watch.end();
  await clock.advance(15000);
  assert.equal(stopper.service.androidCompensationPending('A'), true, 'still within the limit');
  await clock.advance(1100);  // past twice the 8 s polling deadline
  assert.equal(stopper.service.androidCompensationPending('A'), false, 'the gate cleared');
  assert.equal(await compensation, false);
  // A later run of the instance starts; then the outstanding reply arrives.
  backend.run = 2;
  stopper.stop.release();
  await clock.advance(3000);
  assert.deepEqual(stopper.sent, [['stopTask', 'A']], 'nothing more was sent: no repost, no agent stop');
  assert.deepEqual(stopper.reached, [1]);
  assert.equal(store.state.instances[0].isRunning, true, 'and nothing was cleaned up');
});

test('the limit also clears a compensation that waits for an earlier stop whose reply never comes', async () => {
  const clock = fakeClock();
  const store = stopFixture({ A: 'nikki_android' });
  const stopper = loadStopService(store, { clock, running: () => true });
  const watch = stopper.service.watchAndroidStart('A');
  void stopper.service.stopInstanceTasks('A');
  const compensation = stopper.service.stopInstanceTasks('A', { fresh: true });
  watch.end();
  await clock.advance(16100);
  assert.equal(stopper.service.androidCompensationPending('A'), false);
  assert.equal(await compensation, false);
});

function startArgs(h) {
  const [, , args] = h.calls.find(([kind]) => kind === 'startTasks');
  // Plain values: objects made inside the module's context have that context's prototypes.
  return JSON.parse(JSON.stringify({
    override: JSON.parse(args.taskConfigs[0].pipeline_override).controller,
    info: args.controllerInfo,
    env: args.piEnvs.PI_CONTROLLER,
  }));
}

test('a scheduled Android run on another tab takes its own controller for overrides and telemetry', async () => {
  const h = toolbarHarness({
    instances: [inst('W', { tasks: DAILY('W') }), inst('A')], active: 'W', selected: { W: 'win', A: 'nikki_android' },
  });
  assert.equal(await h.startScheduled('A'), true);
  assert.deepEqual(startArgs(h), { override: 'nikki_android', info: { name: 'nikki_android', type: 'Adb' }, env: 'nikki_android' });
});

test('a scheduled desktop run while an Android tab is open takes the desktop controller', async () => {
  const h = toolbarHarness({
    instances: [inst('W', { tasks: DAILY('W') }), inst('A')], active: 'A', selected: { W: 'win', A: 'nikki_android' },
  });
  assert.equal(await h.startScheduled('W'), true);
  assert.deepEqual(startArgs(h), { override: 'win', info: { name: 'win', type: 'Win32' }, env: 'win' });
});

test('desktop target and desktop tab keep upstream\'s choice (the current tab\'s controller)', async () => {
  const h = toolbarHarness({
    instances: [inst('W', { tasks: DAILY('W') }), inst('M', { tasks: DAILY('M') })],
    active: 'W', selected: { W: 'win', M: 'mac' },
  });
  assert.equal(await h.startScheduled('M'), true);
  // (Upstream's own mix: the agent's PI_CONTROLLER is the target's, overrides and telemetry the tab's.)
  assert.deepEqual(startArgs(h), { override: 'win', info: { name: 'win', type: 'Win32' }, env: 'mac' });
});

// ---------------------------------------------------------------------------------------------------------------
// The run-result notifier (useRunResultNotifier.ts)

function notifierHarness(controller, { observedStart = false } = {}) {
  const store = makeStore({});
  store.state = baseState(store, {
    instances: [{ id: 'X', name: 'X', isRunning: !observedStart,
      selectedTasks: [{ id: 's1', taskName: 'mailbox' }, { id: 's2', taskName: 'monthly', customName: '奇迹之旅' }] }],
    selectedController: { X: controller },
    instanceTaskStatus: { X: 'Running' },
    maaTaskIdMapping: { X: { 1: 's1', 2: 's2' } },
    taskIdToName: { 1: '邮箱检查' },
    runResultWebhook: 'https://example.invalid/push?t={title}&c={content}',
  });
  const pushes = [];
  let callback;
  const stopper = loadStopService(store);
  stopper.stop.release();
  load('utils/useRunResultNotifier.ts', {
    react: { useEffect: (fn) => { fn(); } },
    '@tauri-apps/api/core': { invoke: async (command, args) => { pushes.push(decodeURIComponent(args.url)); } },
    '@/services/maaService': { maaService: { onCallback: (cb) => { callback = cb; return Promise.resolve(() => {}); } } },
    '@/services/taskStopService': stopper.service,
    '@/stores/appStore': { useAppStore: store },
    '@/utils/logger': { loggers: { app: { warn() {} } } },
    '@/utils/paths': { isTauri: () => true },
  }).useRunResultNotifier();
  if (observedStart) {  // the run starts while the notifier is mounted (the toolbar publishes isRunning)
    store.state.updateInstance('X', { isRunning: true });
    store.state.setInstanceTaskStatus('X', 'Running');
  }
  // The first task of the batch finished before the stop.
  callback('Tasker.Task.Succeeded', { task_id: 1, entry: 'MaaNikki_Android_Mailbox' });
  /**
   * The backend snapshot (appStore.restoreBackendStates): isRunning, the whole overall-status map and the per-task
   * statuses in one set().
   */
  const snapshot = (status, statuses = { s1: 'succeeded', s2: 'idle' }) => store.setState((s) => ({
    instances: s.instances.map((item) => ({ ...item, isRunning: false })),
    instanceTaskStatus: status === undefined ? {} : { X: status },
    instanceTaskRunStatus: { X: statuses },
  }));
  const titles = () => pushes.map((url) => url.split('t=')[1].split('&c=')[0]);
  return { store, pushes, stopper, snapshot, callback, titles };
}

test('stopping a partially completed Android batch sends no push, on the local and on the snapshot path', async () => {
  const local = notifierHarness('nikki_android');
  assert.equal(await local.stopper.service.stopInstanceTasks('X'), true);
  assert.deepEqual(local.pushes, []);
  const snapshot = notifierHarness('nikki_android');
  snapshot.snapshot(undefined);  // a user stop leaves overall_status empty: the entry is absent
  assert.deepEqual(snapshot.pushes, []);
});

test('an Android run that ends with a result is pushed from its terminal snapshot', async () => {
  const ok = notifierHarness('nikki_android', { observedStart: true });
  ok.callback('Tasker.Task.Succeeded', { task_id: 2, entry: 'MaaNikki_Android_Monthly' });
  ok.snapshot('Succeeded', { s1: 'succeeded', s2: 'succeeded' });
  assert.deepEqual(ok.titles(), ['MaaNikki：任务已完成']);
  assert.match(ok.pushes[0], /完成 2 个/);
  const failed = notifierHarness('nikki_android', { observedStart: true });
  failed.callback('Tasker.Task.Failed', { task_id: 2, entry: 'MaaNikki_Android_Monthly' });
  failed.snapshot('Failed', { s1: 'succeeded', s2: 'failed' });
  assert.deepEqual(failed.titles(), ['MaaNikki：1 个任务未完成']);
});

test('a stop whose touch stayed unconfirmed (Failed, no second callback) is reported as not completed', async () => {
  // android_run.rs apply_unconfirmed: the stopped task 'idle' -> 'failed', overall Failed; no end callback reaches the
  // UI for the cancelled task. Codex P6 r1 #5 saw 「任务已完成」 here.
  const h = notifierHarness('nikki_android', { observedStart: true });
  h.snapshot('Failed', { s1: 'succeeded', s2: 'failed' });
  assert.deepEqual(h.titles(), ['MaaNikki：1 个任务未完成']);
  assert.match(h.pushes[0], /未完成：奇迹之旅/);
  assert.match(h.pushes[0], /完成 1 个/);
});

test('the run\'s controller is captured at its start: a selection changed to Mac mid-run keeps a stopped Android run silent', async () => {
  for (const path of ['snapshot', 'local stop']) {
    const h = notifierHarness('nikki_android', { observedStart: true });
    h.store.setState((s) => ({ selectedController: { ...s.selectedController, X: 'mac' } }));  // a tab-config import
    if (path === 'snapshot') h.snapshot(undefined);
    else assert.equal(await h.stopper.service.stopInstanceTasks('X'), true);
    assert.deepEqual(h.pushes, [], path);
  }
});

test('desktop notifications are exactly upstream\'s: undefined pushes, null is silent, results as before', async () => {
  for (const controller of ['win', 'mac']) {
    const absent = notifierHarness(controller);
    absent.snapshot(undefined);
    assert.equal(absent.pushes.length, 1, `${controller}: a run ending with no status still pushes`);
    const silent = notifierHarness(controller);
    silent.snapshot(null);
    assert.deepEqual(silent.pushes, [], `${controller}: null stays silent`);
    const succeeded = notifierHarness(controller);
    succeeded.snapshot('Succeeded');
    assert.deepEqual(succeeded.titles(), ['MaaNikki：任务已完成']);
    const failed = notifierHarness(controller);
    failed.callback('Tasker.Task.Failed', { task_id: 2, entry: 'MaaNikki_Daily' });
    failed.snapshot('Failed');
    assert.deepEqual(failed.titles(), ['MaaNikki：1 个任务未完成']);
    // Upstream's local stop flips isRunning before it clears the status, so a desktop stop still pushes.
    const stopped = notifierHarness(controller);
    assert.equal(await stopped.stopper.service.stopInstanceTasks('X'), true);
    assert.equal(stopped.pushes.length, 1, `${controller}: upstream's local-stop behaviour is kept`);
    // A desktop run whose start was observed: still upstream's callback-based summary (one success, a Failed
    // snapshot: upstream says 任务已完成, unchanged).
    const observed = notifierHarness(controller, { observedStart: true });
    observed.snapshot('Failed', { s1: 'succeeded', s2: 'failed' });
    assert.deepEqual(observed.titles(), ['MaaNikki：任务已完成'], `${controller}: upstream's summary`);
  }
});

// ---------------------------------------------------------------------------------------------------------------
// AddTaskPanel

/** Every element of a rendered tree (jsx() records type and props; function components are not called). */
function* walk(node) {
  if (Array.isArray(node)) { for (const item of node) yield* walk(item); return; }
  if (!node || typeof node !== 'object') return;
  yield node;
  yield* walk(node.props?.children);
}

function renderPanel(controller, { pretask = [] } = {}) {
  const projectInterface = {
    controller: CONTROLLERS, resource: [{ name: 'default' }], pretask,
    task: [
      { name: 'daily', label: '日常', entry: 'MaaNikki_Daily', controller: ['win', 'mac'] },
      { name: 'open', label: '无限制', entry: 'MaaNikki_Open' },
      { name: 'mailbox', label: '邮箱检查（预览）', entry: 'MaaNikki_Android_Mailbox', controller: ['nikki_android'] },
      { name: 'both', label: '两边都能跑', entry: 'MaaNikki_Both', controller: ['mac', 'nikki_android'] },
    ],
  };
  const instance = { id: 'X', name: 'X', controllerName: controller, isRunning: false, selectedTasks: [] };
  const state = {
    projectInterface, devMode: false, getActiveInstance: () => instance, resolveI18nText: (text) => text || '',
    language: 'zh-CN', basePath: '/app', newTaskNames: [], addTaskPanelHeight: 400, interfaceTranslations: {},
  };
  const react = {
    useState: (init) => [typeof init === 'function' ? init() : init, () => {}],
    useMemo: (fn) => fn(), useCallback: (fn) => fn, useRef: (value) => ({ current: value }), useEffect() {},
  };
  const jsx = (type, props) => ({ type, props });
  const panel = load('components/AddTaskPanel.tsx', {
    react,
    'react/jsx-runtime': { jsx, jsxs: jsx, Fragment: 'Fragment' },
    'react-i18next': { useTranslation: () => ({ t: (key) => key }) },
    '@/stores/appStore': { useAppStore: Object.assign(() => state, { getState: () => state }) },
    '@/stores/helpers': loadHelpers(),
    '@/utils/developerTasks': { isTaskAvailable: () => true, isDeveloperTask: () => false },
    '@/types/specialTasks': {
      getAllMxuSpecialTasks: () => [{ taskName: '__MXU_SLEEP__', taskDef: { label: 'specialTask.sleep' } }],
      MXU_WEBHOOK_TASK_NAME: '__MXU_WEBHOOK__',
    },
    '@/types/pretasks': {
      getPretaskItems: (pi) => pi?.pretask ?? [], pretaskName: (item) => `__MXU_PRETASK__${item.name}`,
      pretaskItemId: (item) => item.name, buildPretaskDef: (item) => ({ name: item.name, label: item.name, controller: item.controller }),
    },
    '@/i18n': { getInterfaceLangKey: () => 'zh_cn' },
  });
  const tree = panel.AddTaskPanel();
  const nodes = [...walk(tree)];
  const shown = nodes.filter((node) => node.props?.task && node.props.onClick).map((node) => node.props.task.name);
  const text = JSON.stringify(nodes.map((node) => Object.values(node.props ?? {}).filter((v) => typeof v === 'string')));
  return { panel, shown, text };
}

test('with the Android emulator selected the panel lists only its tasks, no pretasks, no special-task area', () => {
  const pretask = [{ name: 'launch', controller: ['win', 'mac'] }];
  const { shown, text } = renderPanel('nikki_android', { pretask });
  assert.deepEqual(shown, ['open', 'mailbox', 'both']);
  assert.ok(!text.includes('addTaskPanel.specialTasks'), 'no special-task area');
  assert.ok(!text.includes('addTaskPanel.pretasks'), 'no pretask section');
  assert.ok(!text.includes('action.preAction'), 'no pre-action button');
});

test('with a desktop controller the panel only loses the tasks limited to the Android emulator', () => {
  for (const controller of ['win', 'mac']) {
    const pretask = [{ name: 'launch', controller: ['win', 'mac'] }];
    const { shown, text } = renderPanel(controller, { pretask });
    // Upstream greys out incompatible tasks rather than hiding them: 'daily' or 'both' stay listed either way.
    assert.deepEqual(shown, ['daily', 'open', 'both', 'launch'], controller);
    assert.ok(text.includes('addTaskPanel.specialTasks'), 'the special-task area is there');
    assert.ok(text.includes('action.preAction'), 'the pre-action button is there');
  }
});

test('hiddenInAddTaskPanel: the rule itself', () => {
  const { hiddenInAddTaskPanel } = renderPanel('win').panel;
  const desktop = { controller: ['win', 'mac'] };
  const android = { controller: ['nikki_android'] };
  const open = {};
  const empty = { controller: [] };
  for (const type of ['Win32', 'MacOS', undefined]) {
    assert.equal(hiddenInAddTaskPanel(desktop, 'win', type), false);
    assert.equal(hiddenInAddTaskPanel(open, 'win', type), false);
    assert.equal(hiddenInAddTaskPanel(empty, 'win', type), false);
    assert.equal(hiddenInAddTaskPanel(android, 'win', type), true);
    assert.equal(hiddenInAddTaskPanel({ controller: ['mac', 'nikki_android'] }, 'mac', type), false);
  }
  assert.equal(hiddenInAddTaskPanel(desktop, 'nikki_android', 'Adb'), true);
  assert.equal(hiddenInAddTaskPanel(android, 'nikki_android', 'Adb'), false);
  assert.equal(hiddenInAddTaskPanel(open, 'nikki_android', 'Adb'), false, 'an unrestricted task stays (as upstream)');
});

// ---------------------------------------------------------------------------------------------------------------
// The package version (scripts/android/package_android.py) against the front end's real isDebugVersion

test('the real isDebugVersion treats the Android package version as a debug build, as the Python port says', () => {
  const semver = require('../client/node_modules/semver');
  const { isDebugVersion } = load('services/updateService.ts', { semver });
  const upstream = JSON.parse(readFileSync(resolve(__dirname, '..', 'interface.json'), 'utf8').replace(/^﻿/, '')).version;
  assert.equal(isDebugVersion(`${upstream}-android.1`), true);
  // The same cases as the front-end column of scripts/test_android_package.py (ts_is_debug_version).
  const cases = {
    '': false, DEBUG_VERSION: true, '0.9.44': false, 'v0.9.44': false, 'V1.0.0': false, '0.9.44-beta.1': false,
    '0.9.44-rc.2': false, '1.0.0-x.beta': false, '0.9.44-ci.123': true, '0.9.44-alpha.1': true,
    '0.9.44-android.1': true, 'v0.9.44-android.3': true, 'vv0.9.44-android.1': true, '0.9.44-betas.1': true,
    '0.9.44-android.1+build.5': true, '0.9': false, garbage: false, '0.9.44-': false, '01.2.3-android.1': false,
    '18446744073709551616.0.0-android.1': false, '18446744073709551615.0.0-android.1': false,
    '9007199254740992.0.0-android.1': false, '9007199254740991.0.0-android.1': true,
    '1\uff12.0.0-android.1': false, '0.9.44-android.\u0661': false, '0.9.44-android.1\nx': false,
  };
  for (const [version, debug] of Object.entries(cases)) assert.equal(isDebugVersion(version), debug, version);
});
