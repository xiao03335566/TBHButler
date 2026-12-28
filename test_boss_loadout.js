// 运行：node --test test_boss_loadout.js
// 打 Boss 换装：进场前换上记下的那套，打完换回；换到一半不行就退回去；闪退后接着换回。取 tbh_butler.js 里那一段真代码，游戏用假的。
const test = require('node:test'), assert = require('node:assert'), fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, 'tbh_butler.js'), 'utf8');
const cut = (a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); assert.ok(i > 0 && j > i, a); return src.slice(i, j); };
const code = cut('// ==== TBH Butler: 打 Boss 换装 ====', '// ==== TBH Butler: 卡住的任务自己松开 ====');
const targets = cut('var AUTO_BOSS_TARGETS = {', 'var AUTO_BOSS_TARGET_PRIORITY');
const SEC = 1000, MIN = 60 * SEC, T0 = new Date(2026, 11, 28, 17, 0, 0).getTime();
const PLAGUE = { stageKey: 201420, stageType: 2 }, BOSS = { stageKey: 4310, stageType: 1 }, GUILD = { stageKey: 900001, stageType: 99 };
const ACCOUNT = 'steam:76561190000000001', FILE = 'E:\\小管家\\tbh_butler_worn_76561190000000001.json';
const row = (...uids) => Array.from({ length: 8 }, (_, i) => String(uids[i] || 0));
// 平时穿 A1、A2；Boss 套是 B1、B2
const SK = { 601: [1, 7, 8], 401: [4, 9, 6], 201: [10, 11, 12] }, SKB = { 601: [1, 2, 3], 401: [4, 5, 6], 201: [10, 11, 12] };
const wearing = n => Array.from({ length: 12 }, (_, i) => String(i < 10 ? n + i : 0)), GEAR = { 601: wearing(1600), 401: wearing(1400), 201: wearing(1200) };
const DAILY = { boxes: ['101', '102'], sockets: [row(11, 12, 13, 14, 15), row(21, 22, 23)], presets: { 601: 0, 401: 0, 201: 0 }, skills: SK, gear: GEAR };
const FIGHT = { boxes: ['201', '202'], sockets: [row(31, 32, 33), row(41, 42)], presets: { 601: 1, 401: 1, 201: 0 }, skills: SKB, gear: GEAR };
const plain = x => JSON.parse(JSON.stringify(x));

function world(opts) {
    const w = Object.assign({ now: T0, stage: PLAGUE, inBoss: false, wear: plain(DAILY), files: {}, logs: [], sent: [], moves: 0, refuse: () => '', bag: ['201', '202', 31, 32, 33, 41, 42].map(String).concat(Array(20).fill('0')),
        saved: { '601:1': [1, 2, 3], '401:1': [4, 5, 6] }, skills: plain(SK), gear: plain(GEAR), picked: 201, loads: [], hooks: [], cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: FIGHT } }, account: ACCOUNT, boss: null, altar: null, busy: false }, opts);
    class D extends Date { constructor(...a) { a.length ? super(...a) : super(w.now); } static now() { return w.now; } }
    const get = (t, i) => t === 7 ? w.wear.boxes[i] : t === 8 ? w.wear.sockets[i >> 3][i & 7] : t === 5 ? w.gear[w.picked][i] : w.bag[i];
    const set = (t, i, v) => { if (t === 7) w.wear.boxes[i] = v; else if (t === 8) w.wear.sockets[i >> 3][i & 7] = v; else if (t === 5) w.gear[w.picked][i] = v; else w.bag[i] = v; };
    w.load = () => {
        w.hooks = [];
        const c = vm.createContext({
            w, Date: D, g_running: true, g_queue: [], rpc: { exports: {} }, send: x => w.sent.push(plain(x)), channelLog: (k, s) => { assert.equal(k, 'Boss换装'); w.logs.push(s); }, chineseError: e => e.message,
            tbhNewBuild: () => true, ensureUpdateHook: () => true, tradeShipAccountKey: () => w.account, mapSwitchMutationBusy: () => w.busy || !!w.c.g_corrosionPending, g_corrosionPending: null, tbhName: x => x, liteAltarResolve: () => ({}),
            liteAltarStage: () => w.stage, liteAltarInBoss: () => w.inBoss, liteAltarParty: () => ({ keys: w.party || [601, 401, 201] }), g_liteBoss: { get wait() { return w.boss; } }, liteAltarFightWait: () => w.altar,
            corrosionCandidate: () => true, autoDepositCandidate: () => true, currentFullBackpackDepositCandidate: () => true, autoTradeShipBaseEligible: () => true, runAutomationCyclePass: () => 15000, startLoop: () => 'ok', stopLoop: () => 'ok',
            findStaticSingleton: () => 'manager', classInfo: () => ({}), resolveAutoDepositBridge: () => ({ moveRequest: { fn: (_, q) => { assert.ok(q[0] < 7 && q[2] < 7); const x = get(q[0], q[1]); set(q[0], q[1], get(q[2], q[3])); set(q[2], q[3], x); } } }), resolveMoveResultCallback: () => 'cb', isBadPtr: p => !p, ptr: () => null, createNativeMoveRequest: (a, t, i) => [a.slotType, a.index, t, i],
            File: { writeAllText: (f, t) => { if (w.diskFull) throw new Error('磁盘满了'); w.files[f] = t + (w.files[f] || '').slice(t.length); }, readAllText: f => { if (!(f in w.files)) throw new Error('No such file'); return w.files[f]; } },
            Interceptor: { attach: (p, cb) => { w.hooks.push([p, cb]); return {}; } }, resolveAutoBossStageBridge: () => ({ enterStage: { ptr: 'ndu' } }), liteAltarFightBridge: () => ({ challenge: { ptr: 'psg' } }), readAutoBossStageInfo: x => x,
        });
        vm.runInContext(targets + code, c);
        const real = c.liteLoadoutBridge;
        c.liteLoadoutBridge = () => ({
            findPreset: { fn: (_, hero, i) => (w.saved[hero + ':' + i] ? { keys: w.saved[hero + ':' + i], add: () => ({ readPointer: () => 1 }) } : null) },
            savePreset: { fn: (_, zx, i) => { w.saved[zx.hero + ':' + i] = w.skills[zx.hero].slice(); } }, loadPreset: { fn: (_, zx, i) => { assert.ok(w.saved[zx.hero + ':' + i], '读了空预设，技能会清光'); w.loads.push([zx.hero, i]); w.skills[zx.hero] = [...w.saved[zx.hero + ':' + i].slice(0, 2), -1]; } },   // 游戏自己会漏第 3 个
            skillAttr: { fn: (hero, key) => ({ hero, key }) }, takeSkill: { fn: a => { const i = w.skills[a.hero].indexOf(a.key); assert.ok(i > 0, '普攻不能取'); w.skills[a.hero][i] = -1; } },
            equipSkill: { fn: a => { const s = w.skills[a.hero], i = s.indexOf(-1); if (i < 0 || w.noEquip || s.includes(a.key)) return 0; s[i] = a.key; return 1; } }, setPresetIndex: { fn: (zx, i) => { w.wear.presets[zx.hero] = i; } } });
        assert.ok(real);
        c.liteLoadoutPresetKeys = r => r.keys;
        c.liteLoadoutHero = key => ({ hero: Number(key), equals: o => o.hero === Number(key) });
        c.liteLoadoutHeroName = zx => ({ 601: '杀手', 401: '牧师', 201: '游侠' })[zx.hero];
        c.liteLoadoutPicked = () => c.liteLoadoutHero(w.picked);
        c.liteLoadoutPick = zx => { if (!w.stuckPick) w.picked = zx.hero; };
        c.liteLoadoutGear = zx => w.gear[zx.hero].slice();
        c.liteLoadoutSkills = zx => w.skills[zx.hero].slice();
        c.liteLoadoutPreset = zx => w.wear.presets[zx.hero];
        c.liteLoadoutWorn = (t, i) => get(t, i);
        c.liteLoadoutSlots = () => w.bag.map((uid, i) => ({ type: 1, index: i, uid, open: true }));
        c.liteLoadoutMove = (ft, fi, tt, ti) => {
            w.moves++;
            assert.ok(!(ft >= 7 && tt >= 7), '孔到孔没核对过');
            const uid = get(ft, fi), old = get(tt, ti), why = w.refuse(uid, tt, ti);
            if (why) return why;
            if (tt === 7 && old !== '0') { // 旧匣子里的圣物倒进空格
                const inside = w.wear.sockets[ti].filter(x => x !== '0'), free = w.bag.map((x, i) => i).filter(i => w.bag[i] === '0');
                if (free.length < inside.length) return '游戏不让换（没有空格）';
                inside.forEach((x, i) => { w.bag[free[i]] = x; }); w.wear.sockets[ti] = row();
            }
            if (ft === 7) { assert.fail('测试里不取匣子'); }
            if (tt === 8) assert.ok(uid === '0' || (w.wear.boxes[ti >> 3] !== '0'));
            set(tt, ti, uid); set(ft, fi, '0');
            if (old !== '0') set(1, tt === 7 ? w.bag.indexOf('0') : fi, old);   // 换下来的匣子进第一个空格，不回来源那格
            return '';
        };
        w.c = c;
        w.start = cfg => assert.equal(c.startLoop(JSON.stringify(cfg || w.cfg)), 'ok');
        w.start();
    };
    w.run = ms => { const until = w.now + ms; for (;;) {
        const next = w.c.runAutomationCyclePass();
        while (w.c.g_queue.length) { const x = w.c.g_queue.shift(); assert.equal(x.action, 'liteLoadout'); w.c.liteProcessLoadout(x); }
        if (w.now + next > until) { w.now = until; return; }
        w.now += next; } };
    w.click = stage => { w.hooks.find(h => h[0] === 'ndu')[1].onEnter([stage]); w.stage = stage; };
    w.load();
    return w;
}
const same = (w, want) => assert.equal(w.c.liteLoadoutSame({ ...plain(w.wear), skills: plain(w.skills), gear: plain(w.gear) }, want), true, JSON.stringify(w.gear) + JSON.stringify(w.wear) + '\n' + w.logs.join('\n'));

test('自己点进 3-10：进场前就换好，打完换回来，东西一件不少', () => {
    const w = world(), all = w.bag.concat(w.wear.boxes, ...w.wear.sockets).filter(x => x !== '0').sort();
    w.run(MIN);
    assert.equal(w.moves, 0);
    w.hooks.find(h => h[0] === 'ndu')[1].onEnter([BOSS]);
    same(w, FIGHT);
    w.stage = BOSS; w.run(30 * SEC); same(w, FIGHT);
    w.stage = PLAGUE; w.run(1 * SEC); same(w, FIGHT);
    w.run(5 * SEC); same(w, DAILY);
    assert.deepEqual(w.bag.concat(w.wear.boxes, ...w.wear.sockets).filter(x => x !== '0').sort(), all);
    assert.equal(w.c.g_liteLoadout.saved, null);
    assert.equal(JSON.parse(w.files[FILE].split('\n')[0]), null);
    assert.equal(w.logs.length, 2, w.logs.join('\n'));
});

test('换回后每件都在原来那格；那格被别的占了就对调', () => {
    const bag = ['0', '77', '202', '201', '0', ...[41, 42, 33, 32, 31].map(String), ...Array(20).fill('0')], w = world({ bag: bag.slice() }); w.run(MIN);
    w.click(BOSS); w.run(5 * SEC); w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY); assert.deepEqual(w.bag, bag);
    w.click(BOSS); w.run(5 * SEC); const i = w.bag[6] === '0' ? 6 : w.bag.indexOf('0'); w.bag[i] = '88';
    w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY);
    [2, 3, 5, 6, 7, 8, 9].forEach(k => assert.equal(w.bag[k], bag[k])); assert.ok(w.bag.includes('88') && w.bag.includes('77'));
});

test('游戏读预设会漏第 3 个技能：换上、换回都补齐；补不上就说', () => {
    const w = world(), mine = plain(w.skills); w.run(MIN); w.click(BOSS);
    assert.deepEqual(plain(w.skills), { 601: [1, 2, 3], 401: [4, 5, 6], 201: [10, 11, 12] });
    w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); assert.deepEqual(plain(w.skills), mine);
    assert.ok(!w.logs.some(s => /少装/.test(s)));
    w.noEquip = true; w.click(BOSS); assert.ok(w.logs.some(s => /少装了 [12] 个技能/.test(s)), w.logs.join('\n'));
});

test('没用预设，在同一套里换了一个技能：照样换上、换回', () => {
    const boss = { ...plain(FIGHT), presets: { 601: 0, 401: 0, 201: 0 }, skills: { ...SK, 201: [10, 11, 20] } };
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } } }); w.run(MIN);
    w.click(BOSS); assert.deepEqual(plain(w.skills[201]), [10, 11, 20]); assert.equal(w.loads.length, 0);
    w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); assert.deepEqual(plain(w.skills), SK); same(w, DAILY);
    w.click(BOSS); w.run(5 * SEC); w.skills[201] = [10, 30, 20]; w.stage = PLAGUE; w.run(MIN);
    assert.deepEqual(plain(w.skills[201]), [10, 30, 20], '打的时候自己换过的不动'); assert.ok(w.logs.some(s => /技能你自己换过/.test(s)));
});

test('以前记的那套没有具体技能：圣物照换，技能不动', () => {
    const boss = plain(FIGHT); delete boss.skills; boss.presets = { 601: 0, 401: 0, 201: 0 };
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } } }); w.run(MIN);
    w.click(BOSS); assert.deepEqual(plain(w.skills), SK); w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); same(w, DAILY);
});

// 换装备的那几个测试：只有装备不一样，圣物和技能都一样
const geared = (change, opts) => {
    const boss = { ...plain(DAILY), gear: plain(GEAR) }; change(boss.gear);
    const mine = Object.values(GEAR).flat(), extra = Object.values(boss.gear).flat().filter(x => x !== '0' && !mine.includes(x));
    const w = world({ bag: ['0', ...extra, ...Array(4).fill('0')], cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } }, ...opts });
    w.boss1 = boss; w.run(MIN); return w;
};

test('三个英雄的装备、饰品：只动不一样的，换完各回各格，选中的英雄不变', () => {
    const w = geared(g => { g[601][0] = '9001'; g[401][8] = '9002'; g[201][9] = '9003'; g[201][6] = '9004'; }), bag = w.bag.slice();
    w.click(BOSS); same(w, w.boss1); assert.equal(w.moves, 4); assert.equal(w.picked, 201); assert.equal(w.bag.filter(x => x === '0').length, 5);
    w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); same(w, DAILY); assert.deepEqual(w.bag, bag); assert.equal(w.picked, 201); assert.equal(w.moves, 8);
});

test('同一件在两个英雄之间借来借去、有一格要空着，也换得对', () => {
    const w = geared(g => { g[601][8] = GEAR[401][8]; g[401][8] = GEAR[601][8]; g[201][7] = '0'; }), bag = w.bag.slice();
    w.click(BOSS); same(w, w.boss1); w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); same(w, DAILY); assert.deepEqual(w.bag, bag);
});

test('有一件穿不上：全退回原样，说清是谁的哪件', () => {
    const w = geared(g => { g[601][0] = '9001'; g[401][8] = '9002'; }, { refuse: uid => (uid === '9002' ? '游戏不让换' : '') }), bag = w.bag.slice();
    w.click(BOSS); same(w, DAILY); assert.deepEqual(w.bag, bag); assert.equal(w.c.g_liteLoadout.saved, null); assert.equal(w.picked, 201);
    assert.ok(w.logs.some(s => /牧师的戒指：游戏不让换；已经换回原样/.test(s)), w.logs.join('\n'));
});

test('选不中英雄就不换，免得穿到别人身上', () => {
    const w = geared(g => { g[601][0] = '9001'; }, { stuckPick: true }); w.click(BOSS);
    assert.deepEqual(plain(w.gear), GEAR); assert.equal(w.moves, 0); assert.ok(w.logs.some(s => /选不中/.test(s)));
});

test('打的时候自己换过一个英雄的装备：他的不动，别人的照样换回', () => {
    const w = geared(g => { g[601][0] = '9001'; g[401][8] = '9002'; }); w.click(BOSS); w.run(5 * SEC);
    w.gear[401][9] = '8888'; w.stage = PLAGUE; w.run(MIN);
    assert.deepEqual(plain(w.gear[601]), GEAR[601]); assert.equal(w.gear[401][8], '9002'); assert.equal(w.gear[401][9], '8888'); assert.ok(w.logs.some(s => /装备你自己换过/.test(s)));
});

test('记的时候在队里、现在不在的英雄：装备和技能都不碰', () => {
    const w = geared(g => { g[601][0] = '9001'; g[401][8] = '9002'; }, { party: [601, 201] }); w.click(BOSS);
    assert.equal(w.gear[601][0], '9001'); assert.deepEqual(plain(w.gear[401]), GEAR[401]); w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); assert.deepEqual(plain(w.gear), GEAR);
});

test('换着装备时闪退：重开后接着换回', () => {
    const w = geared(g => { g[601][0] = '9001'; g[201][5] = '9002'; }); w.click(BOSS); same(w, w.boss1);
    w.load(); w.stage = PLAGUE; w.run(2 * MIN); same(w, DAILY);
});

test('1.0.28 以前记的没有装备：装备不动', () => {
    const boss = plain(FIGHT); delete boss.gear; const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } } }); w.run(MIN);
    w.click(BOSS); assert.deepEqual(plain(w.gear), GEAR); assert.deepEqual(plain(w.wear.boxes), FIGHT.boxes); w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); same(w, DAILY);
});

test('还没认出账号：设置里记过的先护着，不拿去合成、腐蚀', () => {
    const w = geared(g => { g[601][0] = '9001'; }, { account: '' }); assert.equal(w.c.liteLoadoutKept('9001'), true); assert.equal(w.c.liteLoadoutKept('9999'), false);
});

test('点按钮穿上 Boss 套来改：不自己换回；改好记下，过几秒换回平时的', () => {
    const w = geared(g => { g[601][0] = '9001'; }), bag = w.bag.concat('9100'), press = x => assert.equal(w.c.rpc.exports.liteloadout(x), '');
    press('hold'); w.run(SEC); same(w, w.boss1); w.run(30 * MIN); same(w, w.boss1);
    w.click(BOSS); w.run(5 * SEC); w.stage = PLAGUE; w.run(5 * MIN); same(w, w.boss1);          // 顺手打了一次也不换回
    w.load(); w.run(5 * MIN); same(w, w.boss1);                                                 // 重开小管家也记得
    w.bag.push('9100'); const i = w.bag.indexOf('9100'); w.bag[i] = w.gear[401][2]; w.gear[401][2] = '9100';
    press('capture'); w.run(SEC); assert.equal(w.sent.at(-1).back, true); assert.equal(w.sent.at(-1).boss.gear[401][2], '9100'); same(w, w.sent.at(-1).boss);
    w.run(20 * SEC); same(w, DAILY); assert.deepEqual(w.bag, bag); assert.equal(w.c.g_liteLoadout.hold, false);
    w.click(BOSS); assert.equal(w.gear[401][2], '9100'); w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); same(w, DAILY);
});

test('穿上后不改了，点“换回平时的”；没记过、关着时说清楚', () => {
    const w = geared(g => { g[601][0] = '9001'; }); w.c.rpc.exports.liteloadout('hold'); w.run(SEC); same(w, w.boss1);
    w.c.rpc.exports.liteloadout('release'); w.run(20 * SEC); same(w, DAILY);
    w.c.rpc.exports.liteloadout('release'); w.run(SEC); assert.ok(w.logs.some(s => /不用换回/.test(s)));
    const none = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\', bossLoadouts: {} } }); none.c.rpc.exports.liteloadout('hold'); none.run(SEC); assert.ok(none.logs.some(s => /还没记过/.test(s)));
    const off = world({ cfg: { liteLoadout: false, liteLoadoutDir: 'E:\\', bossLoadouts: { [ACCOUNT]: FIGHT } } }); assert.match(off.c.rpc.exports.liteloadout('hold'), /先勾选/);
});

test('手头有活先等；只是在等腐蚀结算就不等', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC); w.stage = PLAGUE; w.busy = true; w.c.g_corrosionPending = { at: 1 };
    w.run(MIN); same(w, FIGHT); w.busy = false; w.run(5 * SEC); same(w, DAILY); assert.deepEqual(plain(w.c.g_corrosionPending), { at: 1 });
});

test('打完自己点去别的关：点的那一下就换回；自动连打、手头有活、按着不换时不抢着换', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC); w.click({ stageKey: 4309, stageType: 0 }); same(w, DAILY); w.run(MIN); assert.equal(w.logs.length, 2);
    w.click(BOSS); w.run(5 * SEC); w.boss = { kind: 'fight' }; w.click(PLAGUE); same(w, FIGHT); w.boss = null; w.run(5 * SEC); same(w, DAILY);
    w.click(BOSS); w.run(5 * SEC); w.busy = true; w.click(PLAGUE); same(w, FIGHT); w.busy = false; w.run(5 * SEC); same(w, DAILY);
    w.c.rpc.exports.liteloadout('hold'); w.run(SEC); w.click(PLAGUE); w.run(MIN); same(w, FIGHT);
});

test('穿着 Boss 套时，换下来的平时那套不存仓；换回后照旧', () => {
    const w = world(); w.run(MIN); const d = uid => [w.c.autoDepositCandidate({ uid }), w.c.currentFullBackpackDepositCandidate({ uid })];
    assert.deepEqual(d('11'), [true, true]); w.click(BOSS); assert.deepEqual(d('11'), [false, false]); assert.deepEqual(d('777'), [true, true]);
    w.run(5 * SEC); w.stage = PLAGUE; w.run(MIN); assert.deepEqual(d('11'), [true, true]);
});

test('点别的关卡不换', () => {
    const w = world(); w.run(MIN);
    w.click({ stageKey: 4309, stageType: 0 }); w.run(5 * MIN);
    assert.equal(w.moves, 0); assert.equal(w.logs.length, 0);
});

test('公会 Boss 点“挑战”也换；接着又打一个，中间不来回换', () => {
    const w = world(); w.run(MIN);
    w.hooks.find(h => h[0] === 'psg')[1].onEnter([]);
    same(w, FIGHT);
    w.stage = GUILD; w.inBoss = true; w.run(MIN);
    w.stage = PLAGUE; w.inBoss = false; w.altar = { kind: 'entering' };
    const n = w.moves; w.run(MIN); assert.equal(w.moves, n);
    w.altar = { kind: 'back' }; w.run(30 * SEC); same(w, DAILY);
});

test('没赶上进场：进去以后再换', () => {
    const w = world(); w.stage = BOSS; w.run(3 * SEC); same(w, FIGHT);
    w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY);
});

test('点了没进去：1 分钟后换回', () => {
    const w = world(); w.run(MIN);
    w.hooks.find(h => h[0] === 'ndu')[1].onEnter([BOSS]);
    w.run(40 * SEC); same(w, FIGHT);
    w.run(MIN); same(w, DAILY);
});

test('换到一半游戏不让：退回原样，这次不再折腾', () => {
    const w = world({ refuse: uid => (uid === '42' ? '游戏不让换' : '') }); w.run(MIN);
    w.click(BOSS); same(w, DAILY);
    assert.equal(w.c.g_liteLoadout.saved, null);
    const n = w.moves; w.c.liteLoadoutWear(); assert.equal(w.moves, n, '进场那个钩子紧跟着又来一次');
    w.run(5 * MIN);
    assert.ok(w.logs.some(s => /没换上.*换回原样/.test(s)), w.logs.join('\n'));
    assert.equal(w.c.g_liteLoadout.tries, 2);
    w.stage = PLAGUE; w.run(2 * MIN); same(w, DAILY);
});

test('没空格：不换，照样打', () => {
    const w = world({ bag: ['201', '202', '31', '32', '33', '41', '42'] }); w.run(MIN);
    w.click(BOSS); same(w, DAILY);
});

test('游戏闪退、小管家重开：接着换回原来那套', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(10 * SEC); same(w, FIGHT);
    w.stage = PLAGUE; w.load(); w.run(30 * SEC); same(w, DAILY);
    assert.ok(w.logs.some(s => /上次还穿着/.test(s)));
});

test('改设置重新开始，不拿旧文件盖掉记着的', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC); w.start({ ...w.cfg, liteLoadout: false });
    w.stage = PLAGUE; w.run(30 * SEC); same(w, DAILY);
});

test('原来那套存不下来就不换', () => {
    const w = world({ diskFull: true }); w.run(MIN); w.click(BOSS);
    assert.equal(w.moves, 0); same(w, DAILY);
});

test('打的时候你自己换过圣物：不碰圣物，技能照样换回', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC);
    w.wear.sockets[0][2] = '0'; w.bag[w.bag.indexOf('0')] = '33';
    w.stage = PLAGUE; w.run(MIN);
    assert.deepEqual(plain(w.wear.boxes), FIGHT.boxes); assert.deepEqual(plain(w.wear.presets), DAILY.presets);
    assert.equal(w.c.g_liteLoadout.saved, null); assert.ok(w.logs.some(s => /圣物你自己换过/.test(s)));
});

test('空的技能预设不读，不然技能会清光', () => {
    const w = world({ saved: { '401:1': [4, 5, 6] } }); w.run(MIN); w.click(BOSS);
    assert.deepEqual(plain(w.wear.presets), { 601: 0, 401: 1, 201: 0 }); assert.ok(w.logs.some(s => /第 2 套技能是空的/.test(s)));
    w.stage = PLAGUE; w.run(2 * MIN); same(w, DAILY);
});

test('两套共用一个匣子、几件圣物：匣子不动，圣物挪位', () => {
    const boss = { boxes: ['201', '101'], sockets: [row(31, 14), row(12, 11, 13)], presets: {}, skills: {}, gear: {} };
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\小管家\\', bossLoadouts: { [ACCOUNT]: boss } } }); w.run(MIN);
    w.click(BOSS); same(w, boss); assert.equal(w.wear.boxes[0], '101');
    w.stage = PLAGUE; w.run(2 * MIN); same(w, DAILY);
});

test('换回时出岔子：1 分钟后接着换', () => {
    const w = world(); w.run(MIN); w.click(BOSS); w.run(5 * SEC);
    w.refuse = uid => (uid === '22' ? '游戏不让换' : ''); w.stage = PLAGUE; w.run(30 * SEC);
    assert.ok(w.c.g_liteLoadout.saved); w.refuse = () => ''; w.run(2 * MIN); same(w, DAILY);
});

test('没记过、关着、别的账号：什么都不做', () => {
    for (const x of [{ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\', bossLoadouts: {} } }, { cfg: { liteLoadout: false, liteLoadoutDir: 'E:\\', bossLoadouts: { [ACCOUNT]: FIGHT } } }, { account: 'steam:76561190000000002' }, { account: 'process:5' }]) {
        const w = world(x); w.stage = BOSS; w.run(MIN); w.stage = PLAGUE; w.run(MIN);
        assert.equal(w.moves, 0); assert.equal(w.logs.length, 0);
    }
});

test('按按钮记下现在穿的；两套里的都不腐蚀、不上交易船', () => {
    const w = world({ cfg: { liteLoadout: true, liteLoadoutDir: 'E:\\', bossLoadouts: {} } }); w.run(SEC);
    assert.equal(w.c.rpc.exports.liteloadout('capture'), ''); w.run(SEC);
    assert.deepEqual(w.sent, [{ type: 'lite_loadout_boss', account: ACCOUNT, boss: DAILY, back: false }]);
    for (const f of ['corrosionCandidate', 'autoTradeShipBaseEligible']) { assert.equal(w.c[f]({ uid: '13' }), false); assert.equal(w.c[f]({ uid: '31' }), true); }
    assert.equal(w.c.liteLoadoutKept('1603'), true); assert.equal(w.c.liteLoadoutKept('31'), false);
});
