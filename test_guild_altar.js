// 运行：node --test test_guild_altar.js
// 公会祭坛：定时看、没打过的带助战去打、到点后 1 分钟领。取 tbh_butler.js 里那一段真代码，祭坛数据用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const start = src.indexOf('// ==== TBH Butler: 公会祭坛 ====');
const end = src.indexOf('// ==== TBH Butler: 自动打灵魂石 Boss ====', start);
assert.ok(start > 0 && end > start);
const MIN = 60000, HOUR = 60 * MIN, T0 = new Date(2026, 11, 24, 14, 0, 0).getTime();

const NORMAL = { stageKey: 4309, stageType: 0, name: '折磨 3-9' }, PLAGUE = { stageKey: 9020, stageType: 2, difficulty: 3, stageNo: 20, name: '瘟疫 20 层' }, BOSS = { stageKey: 193001, stageType: 9, name: '祭坛' };
// 自动地图那条路：开传送门选层进去。manual 才会在自动地图关着时也走
function plague(w, x, record) {
    assert.deepEqual([x.manual, x.difficulty, x.targetStageNo, x.expectedStageKey], [true, 3, 20, w.stage.stageKey]);
    w.c.g_autoPlagueSwitchQueued = false;
    w.returns.push(record);
    if (!w.stuck) w.stage = PLAGUE;
}
function world(cfg, opts) {
    const w = Object.assign({ stage: NORMAL, settling: false, helpers: [], helpStatus: 2, allow: 1, enterCode: 0, party: [601, 401, 201], challenges: [],
        guildReady: true, guildLoads: 0, guildAnswers: true, helpLoads: 0, fightMs: 2 * MIN, reserving: 0, plagueOkAt: 0, returns: [], record: true, passes: 0, now: T0, logs: [], sent: [], stones: [], busyByte: 0, claiming: 0, loadedAt: T0 - HOUR, loads: 0, claims: [], inGuild: 1,
        guild: 'g1', objects: true, other: false, autoLoad: true, newBuild: true, skew: 0, toast: null }, opts);
    class D extends Date { constructor(...a) { a.length ? super(...a) : super(w.now); } static now() { return w.now; } }
    const c = vm.createContext({ liteLoadoutWear: () => { w.wears = (w.wears || 0) + 1; },
        rpc: { exports: {} }, w, Date: D, g_running: true, g_queue: [], channelLog: (k, s) => w.logs.push(s), chineseError: e => e.message,
        tbhNewBuild: () => w.newBuild, ensureUpdateHook: () => true, automationCycleBusy: () => w.other, liteSynthesisBusy: () => false,
        sharedGameActionWaiting: () => false, runAutomationCyclePass: () => { w.passes++; return 15000; }, startLoop: () => 'ok', il2cppString: p => p || '',
        enqueueBoxOpen: () => 'queued', bossReturnActionBusy: () => w.settling, Memory: { alloc: () => ({ writeS32() {} }) }, ptr: x => x,
        g_instantKillEnabled: false, g_godModeEnabled: false, g_waveLockEnabled: false, g_autoPlagueMapEnabled: false, g_bossReturnDispatching: false, g_autoPlagueUiRoute: null, g_autoPlagueSwitchQueued: false, g_autoPlaguePortalCloseQueued: false, liteMapSafeAt: () => 0,
        currentAutoBossStage: () => w.stage, liteStageName: s => s.name, resolveAutoBossStageBridge: () => ({ cacheByKey: { fn: k => k },
            validatePlague: { fn: () => (w.now < w.plagueOkAt ? 7 : 0) }, returnScene: { fn: () => assert.fail('neg 进不了瘟疫') } }),
        isBadPtr: p => !p, Interceptor: { attach: (p, cb) => {
            if (cb.onLeave) { w.hooks = (w.hooks || 0) + 1; w.grant = rows => cb.onLeave(rows); } else w.toast = t => cb.onEnter([t]);
            return {}; } },
        send: p => w.sent.push(p), readListObjects: rows => rows.map(([key, n]) => ({ add: o => ({ readS32: () => o === 0x10 ? key : o === 0x20 ? n : assert.fail('读错位置') }) })),
    });
    vm.runInContext(src.slice(start, end), c);
    const at = o => ({ readU8: () => o === 0x10 ? w.busyByte : o === 0xb0 ? w.reserving : w.claiming, off: o });
    c.liteAltarObjects = () => w.objects ? { presenter: { add: at }, model: { add: at } } : null;
    c.liteAltarResolve = () => { if (w.noReward) throw new Error('签名不匹配'); return { granted: { ptr: 'pus' } }; };
    c.liteAltarDate = () => w.loadedAt;
    c.liteAltarStones = () => w.stones.map(s => ({ ...s, ptr: 'p' + s.id }));
    const m = fn => ({ fn, mi: 0, ptr: 0 });
    c.liteAltarBridge = () => ({ inGuild: m(() => w.inGuild), guildId: m(() => w.guild), toast: m(),
        load: m((p, g) => { w.loads++; assert.equal(g, 'g1'); if (w.autoLoad) w.loadedAt = w.now + w.skew; }),
        claim: m((p, slot, id) => { w.claims.push([slot, id, w.now]); if (w.onClaim) w.onClaim(); }) });
    c.liteAltarHelpers = (m, id) => ({ status: w.helpStatus, rows: id === w.helpFor ? w.helpers : [] });
    c.liteAltarSheet = () => w.sheet || null;
    c.liteAltarSheetAt = () => String(w.sheetAt || 0);
    c.liteAltarAmounts = slot => ({ fight: 1, owner: 1, downed: slot === 3 ? 1 : 0, help: slot === 3 ? 0 : 1 });
    c.liteAltarMembers = () => ({ full: true, rows: w.members || [] });
    c.liteAltarGuildReady = () => w.guildReady;
    c.liteAltarGuildLoad = () => { w.guildLoads++; if (w.guildAnswers) w.guildReady = true; return true; };
    c.liteAltarParty = () => ({ array: w.party.slice(), keys: w.party });
    c.liteAltarFightBridge = () => ({ allowHelper: m(() => w.allow), helpList: m((p, slot) => { assert.ok(w.guildReady, '公会信息没读就去读名单'); w.helpLoads++; w.helpFor = w.stones.find(s => s.slot === slot).id; }),
        inBossFlag: { readU8: () => 0 }, stageGroup: m(slot => 193000 + slot), precheck: m((id, group) => { assert.ok(group > 193000);  const x = w.enterCode; if (typeof x === 'function') return x(); return x; }),
        challenge: m((p, slot, helper, index, party) => {
            assert.equal(w.wears, w.challenges.length + 1, '进场前没叫换装');
            w.challenges.push({ slot, helper, index, party, at: w.now });
            if (w.refuse) { w.toast(w.refuse); return; }
            const from = w.stage; w.stage = BOSS; w.fightEnd = w.now + w.fightMs;
            w.onEnd = () => { w.stage = from.stageType === 2 ? NORMAL : from; if (w.record) w.stones.find(s => s.slot === slot).joined = true; };
        }) });
    assert.equal(c.startLoop(JSON.stringify(cfg || { liteAltar: true, liteAltarIntervalMinutes: 90 })), 'ok');
    w.c = c;
    // 按脚本自己给的间隔往前走，和真实的周期一样
    w.run = ms => { const until = w.now + ms; for (;;) {
        if (w.stage === BOSS && w.now >= w.fightEnd) w.onEnd();
        const next = c.runAutomationCyclePass();
        while (c.g_queue.length) { const x = c.g_queue.shift(); x.action === 'autoPlagueStageSwitch' ? plague(w, x, [x.targetStageKey, w.now]) : c.liteProcessAltar(x); }
        if (w.now + next > until) { w.now = until; return; }
        w.now += next; } };
    return w;
}
const stone = (o) => ({ id: 's1', slot: 1, owner: '甲', readyAt: T0 + 8 * HOUR, joined: true, claimed: false, ...o });

test('没有 Boss：每 90 分钟看一次，同样的话只记一次日志', () => {
    const w = world();
    w.run(10 * HOUR);
    assert.ok(w.loads >= 6 && w.loads <= 7, String(w.loads));
    assert.equal(w.logs.length, 1);
    assert.match(w.logs[0], /没有 Boss/);
});

test('打过的 Boss：到领奖时间后 1 分钟领，只领一次', () => {
    const w = world(null, { stones: [stone()] });
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(12 * HOUR);
    assert.equal(w.claims.length, 1);
    const [slot, id, at] = w.claims[0];
    assert.deepEqual([slot, id], [1, 'ps1']);
    const late = at - (T0 + 8 * HOUR);
    assert.ok(late >= MIN && late < MIN + 5000, String(late));
    assert.match(w.logs[0], /22:00 可领，22:01 自动领/);
    assert.equal(w.c.g_liteAltar.count, 1);
});

test('有 Boss 但自己没打：只提醒，不领', () => {
    const w = world(null, { stones: [stone({ joined: false })] });
    w.run(12 * HOUR);
    assert.equal(w.claims.length, 0);
    assert.match(w.logs[0], /你还没打/);
});

test('刚启动就有过期没领的：读到后就领；已经领过的不再领', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR }), stone({ id: 's2', slot: 2, readyAt: T0 - HOUR, claimed: true })] });
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(5 * MIN);
    assert.deepEqual(w.claims.map(x => x[1]), ['ps1']);
});

test('领不到：带上游戏提示，隔 5、15、60 分钟再试，不连着点', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR })] });
    w.onClaim = () => w.toast('背包空间不足');
    w.run(3 * HOUR);
    const gaps = w.claims.slice(1).map((x, i) => Math.round((x[2] - w.claims[i][2]) / MIN));
    assert.deepEqual(gaps.slice(0, 3), [5, 15, 60]);
    assert.ok(w.logs.some(s => /背包空间不足；5 分钟后再试/.test(s)));
    assert.equal(w.c.g_liteAltar.count, 0);
});

test('回包慢：领取标记没落下前一直等，不重复点；等的时候别的活先停', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR })] });
    w.onClaim = () => { w.claiming = 1; };
    w.run(50000);
    assert.equal(w.claims.length, 1);
    assert.equal(w.c.automationCycleBusy(), true);
    w.claiming = 0; w.stones[0].claimed = true;
    w.run(10000);
    assert.equal(w.claims.length, 1);
    assert.equal(w.c.g_liteAltar.count, 1);
    assert.equal(w.c.automationCycleBusy(), false);
});

test('别的活在忙时先不领，忙完再领', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR })], other: true });
    w.run(10 * MIN);
    assert.equal(w.claims.length, 0);
    w.other = false;
    w.run(MIN);
    assert.equal(w.claims.length, 1);
});

test('电脑时钟和服务器差 10 分钟：按服务器时间领', () => {
    const w = world(null, { stones: [stone()], skew: -10 * MIN });
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(12 * HOUR);
    const late = w.claims[0][2] - 10 * MIN - (T0 + 8 * HOUR);
    assert.ok(late >= MIN && late < MIN + 5000, String(late));
});

test('读不出来、没进公会、还没加载好：隔一阵再看，不刷日志', () => {
    let w = world(null, { autoLoad: false });
    w.run(HOUR);
    assert.ok(w.loads >= 5 && w.loads <= 6, String(w.loads));
    assert.equal(w.logs.length, 1);
    w = world(null, { inGuild: 0 });
    w.run(4 * HOUR);
    assert.equal(w.loads, 0);
    assert.equal(w.logs.length, 2);   // 先当成还没读到，多看几次才认定没加入
    w = world(null, { inGuild: 0 });
    w.run(MIN);
    w.inGuild = 1;                    // 刚登录时读成没加入，2 分钟后就好
    w.run(4 * MIN);
    assert.equal(w.loads, 1);
    w = world(null, { objects: false });
    w.run(HOUR);
    assert.equal(w.logs.length, 1);
    w.objects = true;
    w.run(10 * MIN);
    assert.equal(w.loads, 1);
});

test('关掉或游戏版本不对：什么都不做；间隔限制在 30～720 分钟', () => {
    for (const [cfg, o] of [[{ liteAltar: false }, {}], [{ liteAltar: true }, { newBuild: false }]]) {
        const w = world(cfg, o);
        w.run(5 * HOUR);
        assert.equal(w.loads, 0);
        assert.equal(w.logs.length, 0);
    }
    assert.equal(world({ liteAltar: true, liteAltarIntervalMinutes: 1 }).c.g_liteAltar.intervalMs, 30 * MIN);
    assert.equal(world({ liteAltar: true, liteAltarIntervalMinutes: 9999 }).c.g_liteAltar.intervalMs, 720 * MIN);
    assert.equal(world({ liteAltar: true }).c.g_liteAltar.intervalMs, 90 * MIN);
});

// ---- 自动打 Boss ----
const FIGHT = { liteAltar: true, liteAltarFight: true, liteAltarIntervalMinutes: 90 };
const fresh = o => stone({ joined: false, ...o });
const helper = o => ({ idPtr: 'h1', name: '乙', hero: 201, level: 101, state: 0, ready: true, ...o });

test('打 Boss：带助战进场，打完记上，到点再领奖，只打一次', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper()] });
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(12 * HOUR);
    assert.equal(w.challenges.length, 1);
    const { slot, helper: h, index, party } = w.challenges[0];
    assert.deepEqual([slot, h, index, [...party]], [1, 'h1', 2, [601, 401, 201]]); // 换下同职业的第 3 位，上阵数组照原样交
    assert.ok(w.logs.some(s => /带 乙 的助战（101 级，站第 3 位）/.test(s)), w.logs.join('\n'));
    assert.ok(w.logs.some(s => /打完了第 1 格.*22:00 可领，22:01 自动领/.test(s)));
    assert.ok(w.logs.some(s => /已回到 折磨 3-9/.test(s)));
    assert.equal(w.claims.length, 1);
    assert.equal(w.c.g_liteAltar.fought, 1);
});

test('开关关着：只提醒，不打', () => {
    const w = world({ ...FIGHT, liteAltarFight: false }, { stones: [fresh()], helpers: [helper()] });
    w.run(9 * HOUR);
    assert.equal(w.challenges.length, 0);
    assert.equal(w.helpLoads, 0);
});

test('挑助战：跳过已助战、被占用、没有英雄数据的；等级高的优先，同等级优先同职业', () => {
    const c = world(FIGHT).c, pick = (rows, party) => { const p = c.liteAltarPickHelper(rows, party); return p && [p.row.name, p.index]; };
    const party = [601, 401, 201];
    c.g_liteAltar.want = [];
    assert.equal(pick([helper({ state: 1 }), helper({ state: 2 }), helper({ ready: false })], party), null);
    assert.deepEqual(pick([helper({ name: '低', level: 90, hero: 601 }), helper({ name: '高', hero: 101 })], party), ['高', 2]);
    for (let i = 0; i < 30; i++)
        assert.deepEqual(pick([helper({ name: '异', hero: 101 }), helper({ name: '同', hero: 401 })], party), ['同', 1]);
    assert.deepEqual(pick([helper({ hero: 101 })], [601, -1, 201]), ['乙', 1]);
});

test('打 Boss 时别的活全停，打完恢复；打太久 15 分钟后先恢复', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper()], fightMs: 40 * MIN });
    w.run(3 * MIN);
    assert.equal(w.stage, BOSS);
    const n = w.passes;
    assert.equal(w.c.automationCycleBusy(), true);
    assert.match(w.c.enqueueBoxOpen(), /正在打公会 Boss/);
    w.run(8 * MIN);
    assert.equal(w.passes, n);
    w.run(10 * MIN);
    assert.ok(w.passes > n);
    assert.equal(w.c.enqueueBoxOpen(), 'queued');
    w.run(30 * MIN);
    assert.equal(w.c.automationCycleBusy(), false);
    assert.equal(w.c.g_liteAltar.fought, 1);
});

test('没有能用的助战：下一轮再看；离结束不到 2 小时就自己打', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper({ state: 2 })] });
    w.run(5.9 * HOUR);
    assert.equal(w.challenges.length, 0);
    assert.ok(w.helpLoads >= 3 && w.helpLoads <= 6, String(w.helpLoads));
    w.run(0.5 * HOUR);
    assert.equal(w.challenges.length, 1);
    assert.deepEqual([w.challenges[0].helper, w.challenges[0].index], [0, -1]);
});

test('不许带助战的那一档：直接自己打；助战名单读不出来：10 分钟后再试', () => {
    let w = world(FIGHT, { stones: [fresh({ slot: 3 })], helpers: [helper()], allow: 0 });
    w.run(5 * MIN);
    assert.equal(w.helpLoads, 0);
    assert.equal(w.challenges[0].helper, 0);
    w = world(FIGHT, { stones: [fresh()], helpers: [helper()], helpStatus: 3 });
    w.run(5 * MIN);
    assert.equal(w.challenges.length, 0);
    w.helpStatus = 2;
    w.run(10 * MIN);
    assert.equal(w.challenges.length, 1);
});

test('没点开过公会界面：先让游戏读公会信息，再读助战名单，照样带助战去打', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper()], guildReady: false });
    w.run(5 * MIN);
    assert.equal(w.guildLoads, 1);
    assert.equal(w.helpLoads, 1);
    assert.equal(w.challenges.length, 1);
    assert.notEqual(w.challenges[0].helper, 0);
});

test('公会信息读不出来：每次都写明原因，10 分钟后再试；快结束了就自己打', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper()], guildReady: false, guildAnswers: false });
    w.run(25 * MIN);
    assert.equal(w.challenges.length, 0);
    assert.equal(w.helpLoads, 0);
    assert.ok(w.guildLoads >= 2 && w.guildLoads <= 3, String(w.guildLoads));
    assert.equal(w.logs.filter(s => /公会信息没读出来；10 分钟后再试/.test(s)).length, w.guildLoads);
    w.run(6.5 * HOUR);
    assert.equal(w.challenges.length, 1);
    assert.equal(w.challenges[0].helper, 0);
});

test('游戏不让进：带上原因，隔 10 分钟再试，一共只试 2 次', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper()], refuse: '该助战已被使用' });
    w.run(7 * HOUR);
    assert.equal(w.challenges.length, 2);
    const gap = w.challenges[1].at - w.challenges[0].at;
    assert.ok(gap >= 10 * MIN && gap < 12 * MIN, String(gap));
    assert.ok(w.logs.some(s => /该助战已被使用；10 分钟后再试/.test(s)));
    assert.ok(w.logs.some(s => /已经试了 2 次，不再自动打/.test(s)));
    assert.equal(w.c.automationCycleBusy(), false);
});

test('关卡正在切换或手头的活没收尾：等一下再进，不算次数；来不及了就不进', () => {
    let left = 5;
    let w = world(FIGHT, { stones: [fresh()], helpers: [helper()], enterCode: () => (left-- > 0 ? 2 : 0) });
    w.run(3 * MIN);
    assert.equal(w.challenges.length, 1);
    w = world(FIGHT, { stones: [fresh()], helpers: [helper()], settling: true });
    w.run(2 * MIN);
    assert.equal(w.challenges.length, 0);
    assert.ok(w.passes > 3); // 手头的活要能跑完
    w.settling = false;
    w.run(MIN);
    assert.equal(w.challenges.length, 1);
    w = world(FIGHT, { stones: [fresh()], helpers: [helper()], enterCode: 4 });
    w.run(5 * HOUR);
    assert.equal(w.challenges.length, 0);
    assert.ok(w.logs.some(s => /来不及打；不再自动打/.test(s)));
    w = world(FIGHT, { stones: [fresh({ readyAt: T0 + 4 * MIN })], helpers: [helper()] });
    w.run(10 * MIN);
    assert.equal(w.challenges.length, 0);
});

test('从瘟疫进场：打完退到普通关卡，冷却过了自己回瘟疫；你换了关或开着自动地图就不动', () => {
    let w = world(FIGHT, { stage: PLAGUE, stones: [fresh()], helpers: [helper()], plagueOkAt: T0 + 8 * MIN });
    w.run(20 * MIN);
    assert.equal(w.returns.length, 1);
    assert.ok(w.returns[0][1] >= T0 + 8 * MIN);
    assert.ok(w.logs.some(s => /已回到 瘟疫 20 层/.test(s)));
    w = world(FIGHT, { stage: PLAGUE, stones: [fresh()], helpers: [helper()], plagueOkAt: T0 + 20 * MIN });
    w.run(8 * MIN);
    w.stage = { stageKey: 4101, stageType: 0, name: '折磨 1-1' };
    w.run(30 * MIN);
    assert.equal(w.returns.length, 0);
    w = world(FIGHT, { stage: PLAGUE, stones: [fresh()], helpers: [helper()] });
    w.c.g_autoPlagueMapEnabled = true;
    w.run(30 * MIN);
    assert.equal(w.returns.length, 0);
});

test('打完没记上：重新读一遍祭坛再决定，最多打 2 次', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper()], record: false });
    w.run(7 * HOUR);
    assert.equal(w.challenges.length, 2);
    const loads = w.loads;
    assert.ok(loads >= 6, String(loads));
    assert.ok(w.logs.some(s => /祭坛里还没记上/.test(s)));
});

test('在别的关卡、开着改战斗的功能：不进场', () => {
    let w = world(FIGHT, { stage: { stageKey: 1, stageType: 5, name: '裂隙' }, stones: [fresh()], helpers: [helper()] });
    w.run(HOUR);
    assert.equal(w.challenges.length, 0);
    assert.equal(w.logs.filter(s => /进不了 Boss/.test(s)).length, 1);
    w = world(FIGHT, { stones: [fresh()], helpers: [helper()] });
    w.c.g_instantKillEnabled = true;
    w.run(HOUR);
    assert.equal(w.challenges.length, 0);
});

test('自动打的入口对不上：只关掉打 Boss，领奖照常', () => {
    const w = world(FIGHT, { stones: [fresh({ readyAt: T0 + 3 * HOUR }), stone({ id: 's2', slot: 2, readyAt: T0 - HOUR })] });
    w.c.liteAltarFightBridge = () => { throw new Error('签名不匹配'); };
    w.onClaim = () => { w.stones[1].claimed = true; };
    w.run(HOUR);
    assert.equal(w.claims.length, 1);
    assert.equal(w.logs.filter(s => /自动打 Boss 用不了，先关掉/.test(s)).length, 1);
});

test('领到了什么：回包里的物品发给助手写日志，只说一次', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR })] });
    w.onClaim = () => { w.grant([[134001, 1], [160205, 2]]); w.stones[0].claimed = true; };
    w.run(3 * HOUR);
    assert.equal(w.hooks, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(w.sent)), [{ type: 'lite_altar_reward', account: '', text: '已领取第 1 格（甲 献祭）的奖励', made: [{ itemKey: 134001, count: 1 }, { itemKey: 160205, count: 2 }],
        ref: 's1', stone: { id: 's1', slot: 1, owner: '甲' } }]);
    assert.ok(!w.logs.some(s => /已领取/.test(s)));
    assert.equal(w.c.g_liteAltar.count, 1);
});

test('你自己点领取的也记下来；上一次的内容不会算到下一次头上', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 + HOUR })] });
    w.run(MIN);
    w.grant([[132001, 1]]);
    assert.match(w.sent[0].text, /你自己领了/);
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(2 * HOUR);
    assert.equal(w.sent.length, 1);
    assert.ok(w.logs.some(s => /已领取第 1 格.*没读到领到了什么/.test(s)), w.logs.join('\n'));
});

test('读领奖内容的入口对不上：说一次，领奖照常', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR })], noReward: true });
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(4 * HOUR);
    assert.equal(w.claims.length, 1);
    assert.equal(w.logs.filter(s => /读不到领奖内容/.test(s)).length, 1);
    assert.equal(w.c.g_liteAltar.count, 1);
});

// ---- 指定助战 ----
const PICK = (busy, ...names) => ({ ...FIGHT, liteAltarHelpers: names.map(n => ({ id: 'id-' + n, name: n })), liteAltarHelperBusy: busy });
const who = (name, o) => helper({ id: 'id-' + name, idPtr: 'p-' + name, name, ...o });

test('指定助战：按顺序带第一个能用的，等级低、不同职业也带他；改了名字照样认得', () => {
    let w = world(PICK('wait', '丙', '丁'), { stones: [fresh()], helpers: [who('乙'), who('丁', { level: 90 }), who('丙', { level: 80, hero: 501, name: '丙改名' })] });
    w.run(5 * MIN);
    assert.deepEqual([w.challenges[0].helper, w.challenges[0].index], ['p-丙', 2]);
    w = world(PICK('wait', '丙', '丁'), { stones: [fresh()], helpers: [who('乙'), who('丙', { state: 2 }), who('丁', { level: 90 })] });
    w.run(5 * MIN);
    assert.equal(w.challenges[0].helper, 'p-丁');
    w = world({ ...PICK('wait'), liteAltarHelpers: [{ id: '', name: '丁' }] }, { stones: [fresh()], helpers: [who('乙'), who('丁', { level: 90 })] });
    w.run(5 * MIN);
    assert.equal(w.challenges[0].helper, 'p-丁');   // 自己填的名字
});

test('指定的都用不了，选“带别人”：马上带别人打', () => {
    const w = world(PICK('random', '丙'), { stones: [fresh()], helpers: [who('乙'), who('丙', { state: 2 })] });
    w.run(5 * MIN);
    assert.equal(w.challenges[0].helper, 'p-乙');
});

test('选“先等”：不打、日志只说一次；空出来就带他', () => {
    const w = world(PICK('wait', '丙'), { stones: [fresh()], helpers: [who('乙'), who('丙', { state: 1 })] });
    w.run(65 * MIN);
    assert.equal(w.challenges.length, 0);
    assert.ok(w.helpLoads >= 5 && w.helpLoads <= 8, String(w.helpLoads));   // 被占着的 10 分钟看一次
    assert.equal(w.logs.filter(s => /指定的助战用不了（丙 正被别人占着），先不打，等到 20:00 还不行就带别人打/.test(s)).length, 1, w.logs.join('\n'));
    assert.equal(w.logs.filter(s => /先找助战/.test(s)).length, 1);
    w.helpers = [who('乙'), who('丙')];
    w.run(12 * MIN);
    assert.equal(w.challenges[0].helper, 'p-丙');
});

test('选“先等”：剩 2 小时还不行就带别人；没有别人就自己打', () => {
    for (const [others, want] of [[[who('乙')], 'p-乙'], [[], 0]]) {
        const w = world(PICK('wait', '丙'), { stones: [fresh()], helpers: [who('丙', { state: 2 }), ...others] });
        w.run(5.9 * HOUR);
        assert.equal(w.challenges.length, 0);
        assert.equal(w.helpLoads, 1);   // 已经用掉的不会再空出来，不反复去问
        assert.ok(w.logs.filter(s => /你还没打/.test(s)).slice(1).every(s => /在等指定的助战/.test(s)));
        w.run(0.3 * HOUR);
        assert.equal(w.challenges.length, 1, w.logs.join('\n'));
        assert.equal(w.challenges[0].helper, want);
    }
});

test('选“不打”：用掉了就不打这个 Boss；只是被占着会接着等，到结束也不带别人', () => {
    let w = world(PICK('skip', '丙'), { stones: [fresh()], helpers: [who('乙'), who('丙', { state: 2 })] });
    w.run(9 * HOUR);
    assert.equal(w.challenges.length, 0);
    assert.equal(w.helpLoads, 1);
    assert.ok(w.logs.some(s => /丙 已经帮别人打过这个 Boss），按设置不打这个 Boss/.test(s)));
    w = world(PICK('skip', '丙'), { stones: [fresh()], helpers: [who('乙'), who('丙', { state: 1 })] });
    w.run(9 * HOUR);
    assert.equal(w.challenges.length, 0);
    assert.ok(w.helpLoads > 20);
    w = world(PICK('skip', '丙'), { stones: [fresh()], helpers: [who('丙')], helpStatus: 3 });
    w.run(9 * HOUR);
    assert.equal(w.challenges.length, 0);   // 名单读不出来也不自己打
});

// ---- 奖励明细 ----
const sheetOf = (id, made, o) => ({ id, slot: 1, downed: false, rows: [{ id: 'x', name: '别人', me: false, made: [], total: 1 },
    { id: 'me', name: '我', me: true, owner: false, helped: true, total: 2, made: made.map(([itemKey, count]) => ({ itemKey, count })), ...o }] });

test('领完再读奖励名单：说清打 Boss 几件、助战几件；等的时候别的活照做', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR })] });
    w.onClaim = () => { w.grant([[160206, 1], [161104, 1]]); w.stones[0].claimed = true; };
    w.run(35000);
    assert.equal(w.claims.length, 1);
    w.run(10000);
    assert.equal(w.c.g_liteAltar.wait.kind, 'sheet');
    assert.equal(w.c.automationCycleBusy(), false);
    w.sheet = sheetOf('s0', [[1, 1]]);   // 上一个 Boss 的，不算
    w.run(5000);
    assert.equal(w.sent.length, 1);
    w.sheet = sheetOf('s1', [[160206, 1], [161104, 1]]);
    w.run(5000);
    const d = JSON.parse(JSON.stringify(w.sent[1]));
    assert.deepEqual([d.type, d.ref, d.stone.id, d.parts, d.helped], ['lite_altar_detail', 's1', 's1', [['打 Boss', 1], ['助战', 1]], true]);
    assert.equal(w.c.g_liteAltar.wait, null);
});

test('名单一直读不到：等 45 秒就算了；件数对不上不乱说', () => {
    let w = world(null, { stones: [stone({ readyAt: T0 - HOUR })] });
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(3 * MIN);
    assert.equal(w.c.g_liteAltar.wait, null);
    assert.equal(w.sent.length, 0);
    w = world(null, { stones: [stone({ readyAt: T0 - HOUR })], sheet: sheetOf('s1', [[160206, 1]]) });
    w.onClaim = () => { w.stones[0].claimed = true; };
    w.run(3 * MIN);
    assert.deepEqual([...w.sent[0].parts], []);
    assert.equal(w.sent[0].made.length, 1);
});

test('你自己领的：等游戏换了新名单、东西一样，才认是哪个 Boss', () => {
    const w = world(null, { stones: [stone({ readyAt: T0 - HOUR, claimed: true })], sheet: sheetOf('s1', [[160205, 1]]), sheetAt: 1 });
    w.run(MIN);
    w.grant([[160205, 1]]);
    w.run(10000);
    assert.equal(w.sent.length, 1);
    w.sheetAt = 2;
    w.run(5000);
    assert.equal(w.sent[1].ref, w.sent[0].ref);
    assert.equal(w.sent[1].stone.owner, '甲');
});

test('打完发一条战绩；成员名单有变化才发', () => {
    const w = world(FIGHT, { stones: [fresh()], helpers: [helper()], members: [{ id: 'a', name: '乙' }] });
    w.run(3 * HOUR);
    const f = w.sent.filter(x => x.type === 'lite_altar_fight');
    assert.equal(f.length, 1);
    assert.deepEqual([f[0].helper, f[0].stone.id, f[0].readyAt], ['乙', 's1', T0 + 8 * HOUR]);
    assert.equal(w.sent.filter(x => x.type === 'lite_altar_members').length, 1);
});

test('没有 Boss 要打：也读一次助战名单给界面选；读不出来下次检查再试，不耽误别的活', () => {
    let w = world(FIGHT, { stones: [stone()], members: [{ id: 'a', name: '乙' }], guildReady: false });
    w.run(33000);
    assert.equal(w.c.automationCycleBusy(), false);
    w.run(5 * HOUR);
    assert.deepEqual([w.guildLoads, w.helpLoads, w.challenges.length], [1, 1, 0]);
    assert.equal(w.sent.filter(x => x.type === 'lite_altar_members').length, 1);
    w = world(FIGHT, { stones: [stone()], helpStatus: 3 });
    w.run(4 * HOUR);
    assert.ok(w.helpLoads >= 2 && w.helpLoads <= 3, String(w.helpLoads));
    assert.equal(w.c.g_liteAltar.wait, null);
    w = world(FIGHT, { stones: [stone({ slot: 3 })], allow: 0 });
    w.run(4 * HOUR);
    assert.equal(w.helpLoads, 0);
});
