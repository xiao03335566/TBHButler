// 运行：node --test test_boss_stone.js
// 自动打灵魂石 Boss：灵魂石有多才打，检查不过不进场，打完回原来的关卡。取 tbh_butler.js 里那一段真代码，游戏用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const cut = (a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); assert.ok(i > 0 && j > i, a); return src.slice(i, j); };
const boss = cut('// ==== TBH Butler: 自动打灵魂石 Boss ====', '// ==== TBH Butler: 打 Boss 换装 ====');
const altar = cut('// ==== TBH Butler: 公会祭坛 ====', '// ==== TBH Butler: 自动打灵魂石 Boss ====');
const back = cut('function liteFightBack(', '\nfunction liteAltarFightPoll(');
const limits = cut('var LITE_ALTAR_FIGHT = {', '\nfunction liteAltarFightBridge(');
const targets = cut('var AUTO_BOSS_TARGETS = {', 'var AUTO_BOSS_TARGET_PRIORITY') + cut('function autoBossStageMatches(', '\nfunction ');
const SEC = 1000, MIN = 60 * SEC, HOUR = 60 * MIN, T0 = new Date(2026, 11, 26, 14, 0, 0).getTime();
const NORMAL = { stageKey: 4309, stageType: 0, name: '折磨 3-9' }, OTHER = { stageKey: 4205, stageType: 0, name: '折磨 2-5' }, PLAGUE = { stageKey: 201420, stageType: 2, difficulty: 3, stageNo: 20, name: '瘟疫 20 层' };
const ON = { liteBoss: true, liteBossTargets: ['torment', 'tormentPlague', 'normal'], liteBossKeep: 0 };

// 自动地图那条路：开传送门选层进去。manual 才会在自动地图关着时也走
function plague(w, x, record) {
    assert.deepEqual([x.manual, x.difficulty, x.targetStageNo, x.expectedStageKey], [true, 3, 20, w.stage.stageKey]);
    w.c.g_autoPlagueSwitchQueued = false;
    w.returns.push(record);
    if (!w.stuck) w.stage = PLAGUE;
}
function world(cfg, opts) {
    const w = Object.assign({ now: T0, stage: PLAGUE, bag: {}, locked: [], unlocked: () => true, code: () => 0, enters: [], returns: [], logs: [], fightMs: 8 * SEC,
        chests: {}, drop: 2, uid: 1, other: false, passes: 0, maps: 0, opens: 0, altar: null, scans: 0, refuse: false, guarded: false, moving: false, cube: false, plagueOkAt: 0 }, opts);
    class D extends Date { constructor(...a) { a.length ? super(...a) : super(w.now); } static now() { return w.now; } }
    const caches = {};
    const c = vm.createContext({ LITE_FOREVER: 8e15,
        w, liteLoadoutWear: () => { w.wears = (w.wears || 0) + 1; }, Date: D, g_running: true, g_queue: [], channelLog: (k, s) => { assert.equal(k, '自动打Boss'); w.logs.push(s); }, chineseError: e => e.message, tbhNewBuild: () => true, ensureUpdateHook: () => true,
        automationCycleBusy: () => w.other || c.g_queue.length > 0, liteSynthesisBusy: () => false, sharedGameActionWaiting: () => false, bossReturnActionBusy: () => false, liteAltarOthersBusy: () => w.other,
        mapSwitchMutationBusy: () => false, liteMapSafeAt: () => (w.switchedAt || 0) + 10 * SEC, recordMapSwitchDispatch: () => { w.switchedAt = w.now; }, liteCubeHold: () => w.cube,
        runAutoPlagueMapPass: () => { w.maps++; if (c.g_autoPlagueMapEnabled) w.stage = PLAGUE; return true; }, enqueueBoxOpen: () => { w.opens++; if (w.onOpen) w.onOpen(); return 'queued'; },
        runAutomationCyclePass: () => { w.passes++; c.runAutoPlagueMapPass(); if (c.g_autoOpenBoxes) c.enqueueBoxOpen(); return 15000; }, startLoop: () => 'ok',
        liteAltarFightNext: () => w.altar, g_liteAltar: { wait: null }, liteAltarResolve: () => ({}), liteAltarStage: () => w.stage, liteStageName: s => s.name,
        g_instantKillEnabled: false, g_godModeEnabled: false, g_waveLockEnabled: false, g_autoPlagueMapEnabled: false, g_autoOpenBoxes: false, g_bossReturnDispatching: false,
        g_autoPlagueUiRoute: null, g_autoPlagueSwitchQueued: false, g_autoPlagueAwaitingStage: null, g_autoPlaguePortalCloseQueued: false, g_liteNormalRoute: null, g_liteNormalQueued: false, g_liteNormalAwait: null,
        isBadPtr: p => !p, il2cppString: p => p || '', nativeAutoBossEntryCallback: () => 'cb', readAutoBossStageInfo: x => x && x.info,
        liteCraftScan: () => { w.scans++; return Object.keys(w.bag).filter(k => w.bag[k] > 0).map(k => ({ itemKey: +k, locked: w.locked.includes(+k), sources: [{ source: '材料仓库', quantity: w.bag[k] }] })); },
        scanBoxSnapshot: () => ({ entries: Object.keys(w.chests).map(uid => ({ type: 2, contentType: 0, uniqueId: uid, quantity: w.chests[uid] })).concat({ type: 0, contentType: 0, uniqueId: 'x' + w.now, quantity: 5 }) }),
        resolveAutoBossStageBridge: () => ({ cacheByKey: { fn: k => caches[k] || k }, validatePlague: { fn: () => (w.now < w.plagueOkAt ? 7 : 0) }, returnScene: { fn: () => assert.fail('neg 进不了瘟疫') }, validateEnter: { fn: x => w.code(x.info.stageKey) },
            enterStage: { fn: (x, cb) => {
                assert.equal(cb, 'cb');
                const keys = x.stones.split(' ').map(Number).reverse(), key = keys.find(k => w.bag[k] > 0);   // 不可交易的先用
                assert.ok(key, '没有灵魂石还进场');
                w.bag[key]--;
                assert.equal(w.wears, w.enters.length + 1, '进场前没叫换装');
                w.enters.push({ stage: x.info.stageKey, key, at: w.now });
                if (w.refuse) return;
                w.stage = Object.assign({ name: 'Boss' }, x.info); w.fightEnd = w.now + w.fightMs;
            } } }),
    });
    vm.runInContext(targets + limits + back + boss, c);
    Object.values(c.AUTO_BOSS_TARGETS).forEach(t => {
        const stones = (t.itemKey + 5000) % 10 && `${t.itemKey + 5000} ${t.itemKey}`;
        caches[t.stageKey] = { info: { stageKey: t.stageKey, stageType: t.stageType, difficulty: t.difficulty, act: 3, stageNo: 10, soulStoneAmount: 1 }, stones,
            add: () => ({ readPointer: () => ({ add: () => ({ readPointer: () => stones }) }) }) };
    });
    c.liteBossGameBusy = () => w.guarded || w.moving;
    c.liteBossUnlocked = t => w.unlocked(t.name);
    assert.equal(c.startLoop(JSON.stringify(cfg || ON)), 'ok');
    w.c = c;
    w.run = ms => { const until = w.now + ms; for (;;) {
        if (w.fightEnd && w.now >= w.fightEnd) { w.fightEnd = 0; w.stage = NORMAL; if (w.drop) w.chests['b' + w.uid++] = w.drop; }
        const next = c.runAutomationCyclePass();
        while (c.g_queue.length) { const x = c.g_queue.shift(); if (x.action === 'autoPlagueStageSwitch') { plague(w, x, x.targetStageKey); continue; } assert.equal(x.action, 'liteBoss'); c.liteProcessBoss(x); }
        if (w.now + next > until) { w.now = until; return; }
        w.now += next; } };
    return w;
}

test('默认关着：有灵魂石也不碰', () => {
    const w = world({}, { bag: { 190004: 5 } });
    w.run(HOUR);
    assert.equal(w.enters.length, 0); assert.equal(w.scans, 0); assert.equal(w.logs.length, 0);
});

test('两种灵魂石加起来数，一种一种打完，最后回瘟疫', () => {
    const w = world(null, { bag: { 190004: 1, 195004: 1, 190104: 1 } });
    w.run(5 * MIN);
    assert.deepEqual(w.enters.map(x => [x.stage, x.key]), [[4310, 190004], [4310, 195004], [4319, 190104]]);
    assert.ok(w.enters.slice(1).every((x, i) => x.at - w.enters[i].at >= 18 * SEC));
    assert.deepEqual(w.returns, [201420]);
    assert.equal(w.stage, PLAGUE); assert.equal(w.c.g_liteBoss.wait, null); assert.equal(w.c.g_liteBoss.count, 3);
    assert.ok(w.logs.some(s => /打完 折磨 3-10，掉了 2 个章节首领宝箱，还剩 1 个/.test(s)), w.logs.join('\n'));
    assert.ok(w.logs.some(s => /已回到 瘟疫 20 层/.test(s)));
});

test('每种留 3 个：打到剩 3 个为止', () => {
    const w = world({ ...ON, liteBossKeep: 3 }, { bag: { 190004: 2, 195004: 3, 190001: 3 } });
    w.run(10 * MIN);
    assert.equal(w.enters.length, 2);
    assert.equal(w.bag[190004] + w.bag[195004], 3); assert.equal(w.bag[190001], 3);
});

test('没选的难度、锁住的灵魂石不用', () => {
    const w = world({ ...ON, liteBossTargets: ['normal'] }, { bag: { 190004: 2, 190001: 1 }, locked: [190001] });
    w.run(10 * MIN);
    assert.equal(w.enters.length, 0);
});

test('没解锁的难度只说一次，接着看下一种', () => {
    const w = world(null, { bag: { 190004: 2, 190001: 1 }, unlocked: n => n === 'normal' });
    w.run(HOUR);
    assert.deepEqual(w.enters.map(x => x.stage), [1310]);
    assert.equal(w.logs.filter(s => /还没解锁/.test(s)).length, 1);
});

test('宝箱格子满：不进场不扣灵魂石；开着自动开箱就等它腾地方', () => {
    let full = true;
    const w = world(null, { bag: { 190004: 1 }, code: () => (full ? 3 : 0) });
    w.run(4 * MIN);
    assert.equal(w.enters.length, 0); assert.equal(w.bag[190004], 1); assert.equal(w.c.g_liteBoss.wait, null);
    w.c.g_autoOpenBoxes = true; w.onOpen = () => { full = false; };
    w.run(10 * MIN);
    assert.equal(w.enters.length, 1);
});

test('没进去：灵魂石已经扣了，30 分钟后再试一次就停', () => {
    const w = world(null, { bag: { 190004: 9 }, refuse: true });
    w.run(5 * HOUR);
    assert.equal(w.enters.length, 2);
    assert.ok(w.enters[1].at - w.enters[0].at >= 30 * MIN);
    assert.equal(w.c.g_liteBoss.enabled, false); assert.equal(w.c.automationCycleBusy(), false);
});

test('连着 2 次没掉箱子：这一种停 1 小时，别的照打', () => {
    const w = world(null, { bag: { 190004: 9, 190001: 1 }, drop: 0 });
    w.run(30 * MIN);
    assert.deepEqual(w.enters.map(x => x.stage), [4310, 4310, 1310]);
    w.drop = 2; w.run(HOUR);
    assert.equal(w.bag[190004], 0);
});

test('箱子掉下来马上被你点开，也算掉了', () => {
    const w = world(null, { bag: { 190004: 1 }, fightMs: 9 * MIN });
    w.run(MIN); w.chests.b9 = 1; w.run(3 * SEC); delete w.chests.b9; w.drop = 0;
    w.run(15 * MIN);
    assert.ok(w.logs.some(s => /掉了 1 个/.test(s)), w.logs.join('\n'));
});

test('打的时候别的活停下、不切地图；打完自动地图开着就交给它', () => {
    const w = world(null, { bag: { 190004: 1 }, fightMs: 2 * MIN });
    w.c.g_autoPlagueMapEnabled = true; w.c.g_autoOpenBoxes = true;
    w.run(MIN);
    assert.equal(w.stage.stageKey, 4310);
    const { passes, maps, opens } = w;
    assert.equal(w.c.automationCycleBusy(), true); assert.match(w.c.enqueueBoxOpen(), /正在打 Boss/);
    w.run(MIN);
    assert.deepEqual([w.passes, w.maps, w.opens], [passes, maps, opens]);
    w.run(3 * MIN);
    assert.equal(w.returns.length, 0); assert.equal(w.stage, PLAGUE); assert.ok(w.maps > maps);
});

test('打了 15 分钟还没完：别的活先恢复，仍等它打完', () => {
    const w = world(null, { bag: { 190004: 1 }, fightMs: 30 * MIN });
    w.run(20 * MIN);
    assert.equal(w.c.automationCycleBusy(), false); assert.equal(w.c.g_liteBoss.wait.kind, 'fight');
    w.run(20 * MIN);
    assert.equal(w.c.g_liteBoss.count, 1);
});

test('正在切换、被防刷拦着、别的活没完：先不进场', () => {
    for (const key of ['guarded', 'moving', 'other', 'cube']) {
        const w = world(null, { bag: { 190004: 1 }, [key]: true });
        w.run(20 * MIN);
        assert.equal(w.enters.length, 0, key); assert.equal(w.bag[190004], 1);
        w[key] = false; w.run(10 * MIN);
        assert.equal(w.enters.length, 1, key);
    }
});

test('你自己在打 Boss 或活动关：不插手', () => {
    const w = world(null, { bag: { 190004: 1 }, stage: { stageKey: 4310, stageType: 1, name: 'Boss' } });
    w.run(20 * MIN);
    assert.equal(w.enters.length, 0); assert.equal(w.scans, 0);
});

test('两次之间你换了关卡：接着打，最后留在你换的那关', () => {
    const w = world(null, { bag: { 190004: 2 } });
    while (!w.c.g_liteBoss.count) w.run(SEC);
    w.stage = OTHER; w.run(14 * SEC);
    assert.equal(w.enters.length, 2);
    w.run(MIN);
    assert.equal(w.returns.length, 0);
});

test('正打着时保存设置、甚至关掉：盯到打完，回到原来的关卡，不再开新的', () => {
    const w = world(null, { bag: { 190004: 5 }, fightMs: 2 * MIN });
    w.run(MIN);
    w.c.startLoop(JSON.stringify({ ...ON, liteBoss: false }));
    w.run(10 * MIN);
    assert.equal(w.enters.length, 1); assert.equal(w.c.g_liteBoss.count, 1); assert.deepEqual(w.returns, [201420]);
    assert.equal(w.c.g_liteBoss.wait, null); assert.equal(w.c.automationCycleBusy(), false);
});

test('和祭坛互相让：祭坛在忙时不开打，这边在打时祭坛 Boss 等着', () => {
    const w = world(null, { bag: { 190004: 1 }, altar: { id: 's1' }, fightMs: 2 * MIN });
    w.c.g_liteAltar.wait = { kind: 'fight' };
    w.run(5 * MIN);
    assert.equal(w.enters.length, 0);
    w.c.g_liteAltar.wait = null; w.run(75 * SEC);
    assert.equal(w.enters.length, 1); assert.equal(w.c.liteAltarFightNext(), null);
    w.run(5 * MIN);
    assert.ok(w.c.liteAltarFightNext());
});

test('回瘟疫有冷却：等能进了再回', () => {
    const w = world(null, { bag: { 190004: 1 }, plagueOkAt: T0 + 6 * MIN });
    w.run(5 * MIN);
    assert.equal(w.returns.length, 0); assert.equal(w.stage, NORMAL);
    w.run(3 * MIN);
    assert.equal(w.stage, PLAGUE);
    assert.equal(w.logs.filter(s => /等瘟疫之地能进了/.test(s)).length, 1);
});

test('传送门一直进不去：试 3 次就说一声，不再占着', () => {
    const w = world(null, { bag: { 190004: 1 }, stuck: true });
    w.run(10 * MIN);
    assert.equal(w.returns.length, 3); assert.equal(w.c.g_liteBoss.wait, null);
    assert.ok(w.logs.some(s => /没能回到 瘟疫 20 层，现在在 折磨 3-9/.test(s)));
});

test('读取出错：不反复试，两次后停', () => {
    const w = world(null, { bag: { 190004: 1 } });
    w.c.liteCraftScan = () => { throw new Error('读不到'); };
    w.run(5 * HOUR);
    assert.equal(w.logs.filter(s => /出错：读不到/.test(s)).length, 2);
    assert.equal(w.c.g_liteBoss.enabled, false);
});

test('主线程认得这个任务，祭坛那段没引用这边', () => {
    assert.match(src, /item\.action === 'liteBoss'\) \{\s+liteProcessBoss\(\);/);
    assert.ok(!/g_liteBoss/.test(altar));
});
