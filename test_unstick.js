// 运行：node --test test_unstick.js
// 任务丢了标记要能自己放下、存仓重试不挡别的活、回普通图做到一半被打断要收尾。取 tbh_butler.js 里的真代码。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const start = src.indexOf('// ==== TBH Butler: 卡住的任务自己松开 ====');
const end = src.indexOf('// [新版兼容] 新版只放开自动开箱', start);
assert.ok(start > 0 && end > start);
const fn = name => { const at = src.indexOf('\nfunction ' + name + '('); assert.ok(at > 0, name); return src.slice(at, src.indexOf('\n}\n', at) + 3); };

function world() {
    const w = { now: 1e9, logs: [], restored: 0, map: [] };
    const c = vm.createContext({
        w, Date: { now: () => w.now }, cycleLog: s => w.logs.push(s), channelLog() {}, chineseError: String,
        repairAutomationProgress: () => 'orig', ensureUpdateHook: () => true, g_running: true, g_activeAutomationAction: '', g_queue: [],
        startLoop() { c.g_queue = []; c.g_running = true; return '已启动'; }, stopLoop() { c.g_queue = []; c.g_running = false; return '已停止'; },
        g_liteCraft: { queued: false }, g_liteAltar: { queued: false }, g_liteBoss: { queued: false }, g_liteLoadout: { queued: false }, g_liteSweep: { queued: false }, g_liteNormalQueued: false, g_liteNormalRoute: null,
        g_corrosionQueued: false, g_corrosionFinishQueued: false, g_corrosionPending: null, g_depositQueued: false, g_depositPending: null,
        g_depositRetryAt: 0, g_fullBackpackDepositRetryAt: 0, g_autoDepositUnsynthable: true, g_lastServerRequestAt: 0, g_liteNormalNextCheckAt: 0,
        g_synthesisBatchQueued: false, g_synthesisCleanupQueued: false, g_pendingSynthesisSignature: '', g_boxOpenInFlight: false, g_boxResultTimer: null,
        g_boxOpenDispatching: false, g_bossStageQueued: false, g_fullBackpackDepositActive: false, g_tradeShipQueued: false, g_tradeShipPending: null,
        g_tradeShipReleasePending: null, g_liteMapPollution: 1, plagueUiActive: () => false, plagueUiView: () => ({}), restorePlagueUiMask: () => w.restored++,
        liteSetMapResult: s => w.map.push(s), liteStageName: () => '3-9',
    });
    vm.runInContext(fn('automationCycleBusy') + fn('liteQueueNormalRoute') + fn('liteFinishNormalRoute') + src.slice(start, end), c);
    w.c = c;
    w.minute = () => { w.now += 60000; return c.repairAutomationProgress(); };
    return w;
}

test('标记立着、队列里没有任务：连着两次才松开，并写日志', () => {
    const w = world(), c = w.c;
    c.g_liteCraft.queued = c.g_liteAltar.queued = c.g_liteBoss.queued = c.g_liteLoadout.queued = c.g_liteSweep.queued = c.g_liteNormalQueued = c.g_corrosionQueued = c.g_depositQueued = true;
    assert.equal(w.minute(), 'orig');
    assert.ok(c.g_liteCraft.queued);
    w.minute();
    assert.deepEqual([c.g_liteCraft.queued, c.g_liteAltar.queued, c.g_liteBoss.queued, c.g_liteLoadout.queued, c.g_liteSweep.queued, c.g_liteNormalQueued, c.g_corrosionQueued, c.g_depositQueued], Array(8).fill(false));
    assert.match(w.logs.join(), /制作、公会祭坛、自动打 Boss、Boss 换装、材料箱、回普通图、腐蚀、存仓/);
});

test('任务还在队列里、正在执行、中间好过一次：都不动', () => {
    const w = world(), c = w.c;
    c.g_depositQueued = true; c.g_depositPending = {}; c.g_queue = [{ action: 'depositVerify' }];
    for (let i = 0; i < 5; i++) w.minute();
    assert.ok(c.g_depositQueued && c.g_depositPending);
    c.g_queue = []; c.g_activeAutomationAction = 'depositItem';
    for (let i = 0; i < 5; i++) w.minute();
    assert.ok(c.g_depositQueued);
    c.g_activeAutomationAction = '';
    w.minute(); c.g_depositQueued = false; c.g_depositPending = null; w.minute(); c.g_depositQueued = true; w.minute();
    assert.ok(c.g_depositQueued);
    assert.equal(w.logs.length, 0);
});

test('存仓等着重试时，不算别的活在忙；真在存仓时照旧算', () => {
    const w = world(), c = w.c;
    c.g_depositRetryAt = c.g_fullBackpackDepositRetryAt = w.now + 300000;
    assert.equal(c.automationCycleBusy(), false);
    assert.equal(c.g_depositRetryAt, w.now + 300000);
    assert.equal(c.g_fullBackpackDepositRetryAt, w.now + 300000);
    c.g_depositQueued = true;
    assert.equal(c.automationCycleBusy(), true);
});

for (const how of ['startLoop', 'stopLoop']) test('回普通图做到一半时 ' + how + '：收尾后能再切图', () => {
    const w = world(), c = w.c, route = { closeAttempts: 0, openedByHelper: true, stage: {} };
    c.g_liteNormalRoute = route; c.g_queue = [{ action: 'liteNormalUiRoute', context: route }];
    c[how]();
    assert.deepEqual(c.g_queue.map(x => [x.action, x.phase]), [['liteNormalUiRoute', 'finalize']]);
    c.liteFinishNormalRoute(route);
    assert.equal(c.g_liteNormalRoute, null);
    assert.equal(w.restored, 1);
    assert.equal(c.g_liteNormalNextCheckAt, w.now + 10000);
    assert.deepEqual(w.map, []);
});

test('合成等确认超时只丢合成自己的任务', () => {
    const pass = fn('runAutoPass');
    assert.match(pass, /item\.action !== 'synthesisBatch' && item\.action !== 'synthesisCleanup'/);
});

test('腐蚀有回包但收尾一直出错：3 分钟后放开', () => {
    const w = world(), c = w.c;
    Object.assign(c, { queueCorrosionFinish() {}, corrosionLog: s => w.logs.push(s), emit() {}, markSharedGameAction() {},
        g_corrosionMinimumIntervalMs: 300000, resolveCorrosionBridge: () => { throw new Error('x'); } });
    vm.runInContext(fn('maintainCorrosionPending'), c);
    c.g_corrosionPending = { at: w.now, response: {}, eventId: '1' };
    w.now += 170000; c.maintainCorrosionPending();
    assert.ok(c.g_corrosionPending);
    w.now += 20000; c.maintainCorrosionPending();
    assert.equal(c.g_corrosionPending, null);
});
