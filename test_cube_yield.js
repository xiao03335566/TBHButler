// 运行：node --test test_cube_yield.js
// 取 tbh_butler.js 里“魔方窗口开着时脚本让开”那一段真代码，外面的游戏接口用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const start = src.indexOf('// ==== TBH Butler: 魔方窗口开着时脚本让开 ====');
assert.ok(start > 0);
const section = src.slice(start, src.indexOf('// ==== TBH Butler: 公会祭坛 ====', start));
function realFunction(name) {
    const at = src.indexOf('\nfunction ' + name + '(');
    return src.slice(at, src.indexOf('\n}\n', at) + 3);
}

function world() {
    const w = { open: false, slots: [], recipe: 'synth', now: 1e6, calls: [], logs: [], broken: false };
    const c = vm.createContext({
        w, Date: { now: () => w.now }, emit() {}, log() {}, cycleLog: s => w.logs.push(s), chineseError: String,
        isBadPtr: p => !p,
        resolveSynthesisCubeUi() { if (w.broken) throw new Error('界面没了'); return 'ui'; },
        resolveCurrentTradeBridge: () => ({ componentGameObject: { fn: () => 'go' }, gameObjectActiveInHierarchy: { fn: () => w.open ? 1 : 0 } }),
        resolveSynthesisBridge: () => ({ reset: { fn: () => { w.calls.push('reset'); w.slots = []; } } }),
        readCubeSlotUids: () => w.slots, liteCraftStatic: () => w.recipe,
        g_synthesisEnabled: true, g_corrosionPending: null, g_corrosionQueued: false, g_liteCraft: { enabled: true, pending: null, queued: false, last: '' },
        g_pendingSynthesisSignature: '', g_synthesisBatchQueued: false, g_synthesisCleanupQueued: false, g_runCount: 0,
        g_lastResult: '', g_corrosionLastResult: '', g_lastDepositResult: '',
        clearPendingSynthesis() { c.g_pendingSynthesisSignature = ''; },
    });
    for (const n of ['runAutoPass', 'runAutoCorrosionPass', 'runAutoDepositPass', 'liteCraftPass',
        'processNativeSynthesisQueueItem', 'processCorrosionBatch', 'liteProcessCraft'])
        vm.runInContext(`function ${n}() { w.calls.push('${n}'); return '${n}'; }`, c);
    vm.runInContext(realFunction('liteSynthesisBusy') + realFunction('finishRecoverableSynthesisBatch') + section, c);
    w.c = c;
    w.passes = () => { w.calls = []; c.runAutoPass(); c.runAutoCorrosionPass(); c.runAutoDepositPass(); c.liteCraftPass(); return w.calls; };
    return w;
}

test('魔方关着：四项照常执行', () => assert.equal(world().passes().length, 4));

test('魔方开着：四项都停，不碰魔方；关上后恢复', () => {
    const w = world();
    w.open = true; w.slots = ['7']; w.recipe = 'extraction';
    assert.deepEqual(w.passes(), []);
    assert.deepEqual(w.slots, ['7']);
    w.open = false;
    assert.equal(w.passes().length, 4);
    assert.equal(w.logs.length, 2);
});

test('已排队但没动手的任务：丢掉，不清玩家的槽', () => {
    const w = world(), c = w.c;
    w.open = true; w.slots = ['7'];
    c.g_synthesisBatchQueued = c.g_corrosionQueued = c.g_liteCraft.queued = true; c.g_runCount = 3;
    c.processNativeSynthesisQueueItem({}); c.processCorrosionBatch({}); c.liteProcessCraft({});
    assert.deepEqual(w.calls, []);
    assert.deepEqual(w.slots, ['7']);
    assert.deepEqual([c.g_synthesisBatchQueued, c.g_corrosionQueued, c.g_liteCraft.queued, c.g_runCount], [false, false, false, 2]);
});

test('脚本材料已放进槽里：清一次再让开', () => {
    const w = world(), c = w.c;
    w.open = true; w.slots = ['1', '2']; c.g_synthesisBatchQueued = true; c.g_runCount = 1;
    c.processNativeSynthesisQueueItem({ initialized: true });
    assert.deepEqual(w.calls, ['reset']);
    assert.equal(c.g_synthesisBatchQueued, false);
});

test('已提交给服务器的合成、腐蚀、制作照常收尾', () => {
    const w = world(), c = w.c;
    w.open = true; c.g_pendingSynthesisSignature = 'x'; c.g_corrosionPending = {}; c.g_liteCraft.pending = {};
    assert.deepEqual(w.passes(), ['runAutoPass', 'runAutoCorrosionPass', 'liteCraftPass']);
});

test('5 分钟没动恢复干活；动过就重新计时；关上再开重新让开', () => {
    const w = world(), min = 60000;
    w.open = true;
    assert.equal(w.passes().length, 0);
    w.now += 4 * min; w.slots = ['7'];
    assert.equal(w.passes().length, 0);
    w.now += 4 * min;
    assert.equal(w.passes().length, 0);
    w.now += 1 * min;
    assert.equal(w.passes().length, 4);
    w.slots = ['8']; w.recipe = 'synth';   // 脚本自己干活改了槽位，不能又把自己停掉
    assert.equal(w.passes().length, 4);
    w.open = false; w.passes();
    w.open = true;
    assert.equal(w.passes().length, 0);
});

test('读不到窗口：照旧干活，只提示一次', () => {
    const w = world();
    w.broken = true;
    assert.equal(w.passes().length, 4);
    assert.equal(w.passes().length, 4);
    assert.equal(w.logs.length, 1);
});
