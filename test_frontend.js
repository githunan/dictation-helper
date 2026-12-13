/**
 * Frontend pure-logic tests. Run: node --test test_frontend.js
 * Extracts pure functions from index.html so no production code is changed.
 */
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const { test, describe } = require('node:test');

const html = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

// Slice out the function definitions: from LC up to (but excluding)
// the top-level init calls that touch the DOM.
const start = script.indexOf('var G = function');
const end = script.indexOf('window.speechSynthesis.onvoiceschanged');
assert.ok(start > 0 && end > start, 'pure function section not found');
const pureSource = script.slice(start, end);

const sandbox = {
  window: { Intl, speechSynthesis: { getVoices: () => [] } },
  document: {
    querySelectorAll: () => [],
    addEventListener() {},
    getElementById: () => ({ style: {}, classList: { add() {}, remove() {}, toggle() {} },
      textContent: '', value: '', dataset: {}, children: [],
      addEventListener() {}, setAttribute() {}, removeAttribute() {},
      appendChild(c) { this.children.push(c); return c; } }),
    createElement(tag) {
      return {
        tagName: String(tag).toUpperCase(), style: {}, dataset: {}, children: [],
        classList: { add() {}, remove() {}, toggle() {} }, textContent: '',
        appendChild(c) { this.children.push(c); return c; },
        addEventListener() {}, setAttribute() {}, removeAttribute() {},
      };
    },
  },
  Intl,
  localStorage: {
    _d: {},
    getItem(k) { return this._d[k] ?? null; },
    setItem(k, v) { this._d[k] = String(v); },
    removeItem(k) { delete this._d[k]; },
  },
  Date, Math, JSON, String, Number, Array, Object, RegExp, isFinite, parseInt,
  setTimeout, clearTimeout,
  toast() {},
};
vm.createContext(sandbox);
vm.runInContext(pureSource, sandbox);

const S = sandbox.S;
const CFG = sandbox.CFG;
// Arrays created inside the VM belong to another realm: deepStrictEqual
// rejects them even with identical contents. Compare serialised form.
const eq = (actual, expected) =>
  assert.equal(JSON.stringify(actual), JSON.stringify(expected));

describe('splitInputLines', () => {
  const f = sandbox.splitInputLines;

  test('half-width and full-width separators', () => {
    eq(f('apple, banana, pear', 'english'), ['apple', 'banana', 'pear']);
    eq(f('苹果，香蕉、梨；葡萄', 'chinese'), ['苹果', '香蕉', '梨', '葡萄']);
    eq(f('a|b/c\td', 'english'), ['a', 'b', 'c', 'd']);
  });

  test('english punctuation trimmed but apostrophes kept', () => {
    eq(f("  'don't'  (apple)  ", 'english'), ["'don't'", 'apple']);
    eq(f('well-known, state-of-the-art', 'english'), ['well-known', 'state-of-the-art']);
  });

  test('empty input', () => {
    eq(f('', 'chinese'), []);
    eq(f('   \n  ', 'english'), []);
    eq(f(null, 'poem'), []);
  });

  test('poem splitting', () => {
    eq(f('床前明月光。疑是地上霜。', 'poem'), ['床前明月光', '疑是地上霜']);
    eq(f('一行一行的\n第二行', 'poem'), ['一行一行的', '第二行']);
  });

  test('large input does not throw', () => {
    const big = Array.from({ length: 1000 }, (_, i) => `word${i}`).join(', ');
    assert.equal(f(big, 'english').length, 1000);
  });
});

describe('helpers', () => {
  test('normalizeDictKey / cleanLookupText', () => {
    assert.equal(sandbox.normalizeDictKey('  Hello  '), 'hello');
    assert.equal(sandbox._cleanLookupText(' a\t b\n c '), 'a b c');
    assert.equal(sandbox._cleanLookupText(null), '');
  });

  test('clampInt', () => {
    assert.equal(sandbox._clampInt('5', 3, 15, 7), 5);
    assert.equal(sandbox._clampInt('abc', 3, 15, 7), 7);
    assert.equal(sandbox._clampInt('99', 3, 15, 7), 15);
    assert.equal(sandbox._clampInt('-1', 3, 15, 7), 3);
  });

  test('formatInterval speaks seconds then minutes', () => {
    assert.equal(sandbox.formatInterval(5), '5s');
    assert.equal(sandbox.formatInterval(59), '59s');
    assert.equal(sandbox.formatInterval(60), '1分钟');
    assert.equal(sandbox.formatInterval(65), '1分5秒');
    assert.equal(sandbox.formatInterval(120), '2分钟');
    assert.equal(sandbox.formatInterval('90'), '1分30秒');
  });

  test('interval clamps to 3..120 seconds', () => {
    assert.equal(sandbox._clampInt('999', 3, 120, 5), 120);
    assert.equal(sandbox._clampInt('1', 3, 120, 5), 3);
    assert.equal(sandbox._clampInt('abc', 3, 120, 5), 5);
  });

  test('speechTimeoutMs scales with rate', () => {
    const normal = sandbox.speechTimeoutMs('a'.repeat(100), 1.0);
    const slow = sandbox.speechTimeoutMs('a'.repeat(100), 0.7);
    assert.ok(slow > normal, `slow ${slow} should exceed normal ${normal}`);
    assert.ok(Math.abs(slow / normal - 1 / 0.7) < 0.001);
  });
});

describe('settings validation', () => {
  test('loadSettings rejects invalid values', () => {
    sandbox.localStorage.setItem('dict_settings_v1',
      JSON.stringify({ spd: 1.5, intv: 999, rc: 9, mode: 'weird', rmn: 'yes' }));
    // reset to known defaults first
    Object.assign(S, { spd: 1.0, intv: 5, rc: 2, mode: 'auto' });
    sandbox.loadSettings();
    assert.equal(S.spd, 1.0);
    assert.equal(S.intv, 120, '重复间隔上限已延长到 2 分钟');
    assert.equal(S.rc, 2);
    assert.equal(S.mode, 'auto');
    // a legacy rmn value must be ignored, not resurrected
    assert.equal('readMeaning' in S, false);
  });

  test('valid settings loaded', () => {
    sandbox.localStorage.setItem('dict_settings_v1',
      JSON.stringify({ spd: 0.7, intv: 8, rc: 3, mode: 'manual' }));
    sandbox.loadSettings();
    assert.equal(S.spd, 0.7);
    assert.equal(S.intv, 8);
    assert.equal(S.rc, 3);
    assert.equal(S.mode, 'manual');
  });
});

describe('english dictation audio', () => {
  test('the Chinese meaning is never spoken, and the option is gone', () => {
    // The 英文读释义 setting was removed: English dictation reads the word only.
    assert.ok(!/readMeaning/.test(script), 'no readMeaning state');
    assert.ok(!/英文读释义/.test(html), 'setting row must not exist');
    assert.ok(!/speak\(\s*item\.mn/.test(script), 'no Chinese read-out in the loop');
    assert.ok(!/prefetchTTS\([^)]*\bmn\b/.test(script), 'no Chinese prefetch');
  });
});

describe('spelling helpers', () => {
  test('replaceWordInText replaces whole words only', () => {
    const r = sandbox.replaceWordInText('aple, applepie, aple', 'aple', 'apple');
    assert.equal(r.count, 2);
    assert.equal(r.text, 'apple, applepie, apple');
  });

  test('replaceWordInText is case-insensitive and regex-safe', () => {
    const r = sandbox.replaceWordInText('Tom and TOM', 'tom', 'Tommy');
    assert.equal(r.count, 2);
    assert.equal(r.text, 'Tommy and Tommy');
    const hyphen = sandbox.replaceWordInText('well-known', 'well-known', 'famous');
    assert.equal(hyphen.text, 'famous');
  });

  test('replaceWordInText is a no-op when the word is gone', () => {
    const r = sandbox.replaceWordInText('apple', 'aple', 'apple');
    assert.equal(r.count, 0);
    assert.equal(r.text, 'apple');
    eq(sandbox.replaceWordInText(null, 'a', 'b'), { text: '', count: 0 });
    eq(sandbox.replaceWordInText('text', '', 'b'), { text: 'text', count: 0 });
  });

  test('spellingIssues reports confident typos once, case-insensitively', () => {
    sandbox.SPELL = {
      aple: { status: 'typo', suggestion: 'apple', suggestions: ['apple', 'ape'] },
      xyz: { status: 'unknown', suggestion: '', suggestions: [] },
    };
    eq(sandbox.spellingIssues(['APLE', 'aple', 'xyz', 'apple']),
      [{ word: 'aple', suggestion: 'apple' }]);
    eq(sandbox.spellInfo('APLE').suggestion, 'apple');
    assert.equal(sandbox.spellInfo('xyz').status, 'unknown');
    assert.equal(sandbox.spellInfo('missing'), null);
  });
});

describe('per-tab drafts', () => {
  const base = { chinese: '', english: '', poem: '' };

  test('entering a tab that was never used shows an empty box', () => {
    const r = sandbox.draftSwitch(base, 'chinese', 'english', '苹果、香蕉');
    eq(r.drafts, { chinese: '苹果、香蕉', english: '', poem: '' });
    assert.equal(r.text, '');
  });

  test('coming back restores what was typed in that tab', () => {
    // type Chinese, switch to English (empty), type English, switch back
    let r = sandbox.draftSwitch(base, 'chinese', 'english', '苹果');
    assert.equal(r.text, '');
    r = sandbox.draftSwitch(r.drafts, 'english', 'chinese', 'apple');
    assert.equal(r.text, '苹果');
    // and the English text is still there when we return again
    r = sandbox.draftSwitch(r.drafts, 'chinese', 'english', '苹果');
    assert.equal(r.text, 'apple');
  });

  test('poem tab is isolated as well', () => {
    let r = sandbox.draftSwitch(base, 'english', 'poem', 'apple banana');
    assert.equal(r.text, '');
    r = sandbox.draftSwitch(r.drafts, 'poem', 'english', '床前明月光');
    assert.equal(r.text, 'apple banana');
    eq(r.drafts.poem, '床前明月光');
  });

  test('defensive against missing state and null text', () => {
    const r = sandbox.draftSwitch(undefined, 'chinese', 'english', null);
    assert.equal(r.text, '');
    eq(r.drafts, { chinese: '' });
    const r2 = sandbox.draftSwitch(base, '', 'chinese', 'x');
    assert.equal(r2.text, '');
    eq(r2.drafts, { chinese: '', english: '', poem: '' });
  });

  test('the input object is not mutated', () => {
    const src = { chinese: 'a', english: 'b', poem: 'c' };
    sandbox.draftSwitch(src, 'chinese', 'english', 'zzz');
    eq(src, { chinese: 'a', english: 'b', poem: 'c' });
  });
});

describe('polyphone reading fix', () => {
  test('textbook readings replace the modern default when reading', () => {
    assert.equal(sandbox.sayTextFor('风吹草低见牛羊'), '风吹草低现牛羊');
    assert.equal(sandbox.sayTextFor('京口瓜洲一水间'), '京口瓜洲一水件');
    assert.equal(sandbox.sayTextFor('见牛羊，一水间'), '现牛羊，一水件');
  });

  test('unrelated text is untouched', () => {
    assert.equal(sandbox.sayTextFor('床前明月光'), '床前明月光');
    assert.equal(sandbox.sayTextFor('银行'), '银行');
    assert.equal(sandbox.sayTextFor(''), '');
    assert.equal(sandbox.sayTextFor(null), '');
  });
});

describe('ios home screen packaging', () => {
  test('viewport covers safe areas', () => {
    assert.ok(/viewport-fit=cover/.test(html), 'viewport 必须带 viewport-fit=cover');
    assert.ok(/--sat:env\(safe-area-inset-top/.test(html), '需要安全区变量');
    assert.ok(/var\(--sab\)/.test(html), '底部要避让主屏幕指示条');
  });

  test('apple meta tags and 180px icon', () => {
    assert.ok(/apple-mobile-web-app-capable" content="yes"/.test(html));
    assert.ok(/apple-mobile-web-app-status-bar-style" content="black-translucent"/.test(html));
    assert.ok(/apple-touch-icon" sizes="180x180" href="\/icon-180\.png/.test(html));
    assert.ok(/name="mobile-web-app-capable"/.test(html));
  });

  test('touch behaviour tuned for an installed app', () => {
    assert.ok(/touch-action:manipulation/.test(html));
    assert.ok(/display-mode:standalone/.test(html));
    assert.ok(/-webkit-text-size-adjust:100%/.test(html));
    assert.ok(/overscroll-behavior-y:none/.test(html));
  });

  test('text inputs are at least 16px so iOS does not zoom on focus', () => {
    assert.ok(/\.ib textarea\{[^}]*font-size:17px/.test(html));
    assert.ok(/\.dg input\{[^}]*font-size:16px/.test(html));
  });
});

describe('history is scoped to its own tab', () => {
  const items = [
    { name: '英语 12/13', sb: 'english', text: 'apple\nbanana', time: 1 },
    { name: '静夜思', sb: 'poem', text: '静夜思', time: 2 },
    { name: '苹果 等 2 个词语', sb: 'chinese', text: '苹果\n香蕉', time: 3 },
  ];

  test('filters by subject and keeps the original index', () => {
    eq(sandbox.historyOfSubject(items, 'english').map((r) => r.index), [0]);
    eq(sandbox.historyOfSubject(items, 'poem').map((r) => r.index), [1]);
    eq(sandbox.historyOfSubject(items, 'chinese').map((r) => r.index), [2]);
    eq(sandbox.historyOfSubject(items, 'unknown'), [], '没有条目的栏目返回空');
  });

  test('deleting by that index hits the intended record', () => {
    const mine = sandbox.historyOfSubject(items, 'chinese');
    const copy = items.slice();
    copy.splice(mine[0].index, 1);
    eq(copy.map((x) => x.sb), ['english', 'poem'], '删的是语文那条，不能误删别的栏目');
  });

  test('legacy 「栏目 + 日期」 names show a content summary instead', () => {
    assert.equal(sandbox.historyTitle(items[0]), 'apple 等 2 个单词');
    assert.equal(sandbox.historyTitle(items[2]), '苹果 等 2 个词语');
  });

  test('names typed by the user are kept as-is', () => {
    assert.equal(sandbox.historyTitle({ name: '第一单元', sb: 'chinese', text: '苹果' }), '第一单元');
    assert.equal(sandbox.historyTitle({ name: '  ', sb: 'chinese', text: '苹果' }), '苹果', '空名回落为内容摘要');
  });

  test('summary drops the count when there is only one entry', () => {
    assert.equal(sandbox.historySummary({ sb: 'chinese', text: '苹果' }), '苹果');
    assert.equal(sandbox.historySummary({ sb: 'poem', text: '静夜思\n春晓' }), '静夜思 等 2 句');
    assert.equal(sandbox.historySummary({ sb: 'chinese', text: '' }), '未命名');
  });

  test('legacy name detection does not swallow custom names', () => {
    assert.ok(sandbox.isLegacyHistoryName('英语 12/13'));
    assert.ok(sandbox.isLegacyHistoryName('古诗 1/2'));
    assert.ok(!sandbox.isLegacyHistoryName('英语单词 12/13'));
    assert.ok(!sandbox.isLegacyHistoryName('第一单元'));
  });

  test('each subject trims independently', () => {
    const many = [];
    for (let i = 0; i < 4; i++) many.push({ sb: 'english', text: 'w' + i });
    many.push({ sb: 'chinese', text: '苹果' });
    const out = sandbox.trimHistoryBySubject(many, 'english', 2);
    assert.equal(out.length, 3, '英语留 2 条 + 语文 1 条');
    assert.equal(out.filter((x) => x.sb === 'chinese').length, 1);
  });
});

describe('history count is unlimited, only storage is capped', () => {
  test('max <= 0 means no count limit', () => {
    const many = [];
    for (let i = 0; i < 200; i++) many.push({ sb: 'chinese', text: 'w' + i, time: i });
    assert.equal(sandbox.trimHistoryBySubject(many, 'chinese', 0).length, 200);
    assert.equal(sandbox.trimHistoryBySubject(many, 'chinese', -1).length, 200);
    assert.equal(sandbox.trimHistoryBySubject(many, 'chinese', 10).length, 10, '显式小上限仍生效');
  });

  test('nothing is dropped while under the byte budget', () => {
    const items = [{ sb: 'chinese', text: '苹果', time: 1 }];
    eq(sandbox.trimHistoryByBytes(items, 10000), items);
  });

  test('over budget drops the oldest and keeps the newest', () => {
    const items = [
      { sb: 'chinese', text: '最新的', time: 3 },
      { sb: 'chinese', text: '中间的', time: 2 },
      { sb: 'chinese', text: '最旧的', time: 1 },
    ];
    const budget = 90;
    const out = sandbox.trimHistoryByBytes(items, budget);
    assert.ok(sandbox.historyBytes(out) <= budget, '结果必须落到预算内');
    assert.equal(out[0].text, '最新的');
    assert.ok(!out.some((x) => x.text === '最旧的'), '最旧的先被丢');
  });

  test('byte count tracks payload size', () => {
    const small = sandbox.historyBytes([{ sb: 'chinese', text: 'a' }]);
    const big = sandbox.historyBytes([{ sb: 'chinese', text: 'a'.repeat(1000) }]);
    assert.ok(big > small + 900);
    assert.equal(sandbox.historyBytes(null), 2, 'null 视作空数组');
  });
});

describe('bulk requests stay inside the server caps', () => {
  test('chunkList splits by size and keeps every item', () => {
    eq(sandbox.chunkList([1, 2, 3, 4, 5], 2), [[1, 2], [3, 4], [5]]);
    eq(sandbox.chunkList([1, 2], 5), [[1, 2]]);
    eq(sandbox.chunkList([], 5), []);
    eq(sandbox.chunkList(null, 5), []);
    eq(sandbox.chunkList([1, 2, 3], 0), [[1, 2, 3]], '批次大小非法时整块提交，不能丢数据');
    const many = Array.from({ length: 300 }, (_, i) => i);
    assert.equal(sandbox.chunkList(many, 200).reduce((n, b) => n + b.length, 0), 300, '分块后总数不变');
  });

  test('batch sizes match the server limits', () => {
    assert.equal(sandbox.CFG.poemBatch, 20, '与服务端 POEM_MAX_TITLES 对齐');
    assert.equal(sandbox.CFG.spellBatch, 200, '与服务端 SPELL_MAX_WORDS 对齐');
  });

  test('both bulk endpoints are actually batched', () => {
    assert.ok(/chunkList\(uniq, CFG\.poemBatch\)/.test(html), '古诗查询要分批');
    assert.ok(/chunkList\(uniq, CFG\.spellBatch\)/.test(html), '拼写检查要分批');
  });
});

describe('history lives on the server, not only in the browser', () => {
  test('merging keeps both sides, newest first', () => {
    const remote = [{ time: 300, sb: 'chinese', name: 'A', text: 'a' }];
    const local = [{ time: 100, sb: 'chinese', name: 'B', text: 'b' }];
    eq(sandbox.mergeHistory(remote, local).map((x) => x.name), ['A', 'B']);
  });

  test('the same record seen on both sides appears once', () => {
    const rec = { time: 300, sb: 'chinese', name: 'A', text: 'a' };
    assert.equal(sandbox.mergeHistory([rec], [rec]).length, 1);
    assert.equal(sandbox.mergeHistory([rec], [Object.assign({}, rec)]).length, 1, '内容相同即视为同一条');
  });

  test('records saved while offline are kept', () => {
    const out = sandbox.mergeHistory([], [{ time: 1, sb: 'english', text: 'w' }]);
    assert.equal(out.length, 1, '服务器为空时不能把本地记录抹掉');
  });

  test('junk entries are ignored', () => {
    eq(sandbox.mergeHistory([null, 'x', {}], []), [{}]);
    eq(sandbox.mergeHistory(null, null), []);
  });

  test('the page actually talks to /api/history', () => {
    assert.ok(html.indexOf("fetch('/api/history'") >= 0, '需要向服务器读写历史');
    assert.ok(/function postHistory/.test(html));
    assert.ok(/syncHistory\(\);/.test(html), '启动时要拉一次服务器记录');
  });
});

describe('speech audio is versioned so a new voice actually plays', () => {
  test('tts requests carry the engine version', () => {
    assert.ok(/TTS_VER\s*=/.test(html), '需要音源版本常量');
    assert.ok(html.indexOf("'&v=' + TTS_VER") >= 0,
      '请求 URL 必须带版本参数，否则浏览器 7 天缓存会继续播旧音色');
    assert.ok(/\/api\/tts\?text=/.test(html), '确认请求的仍是 /api/tts');
  });

  test('a slow synthesis shows a waiting hint instead of freezing', () => {
    assert.ok(html.indexOf("'准备中…'") >= 0, '等待合成时要有可见提示');
    assert.ok(/setTimeout\(function \(\) \{[\s\S]{0,120}准备中/.test(html), '提示应在短暂延迟后才出现');
  });

  test('prefetch cache key includes the version', () => {
    assert.ok(/return TTS_VER \+ '\|' \+ lang \+ '\|' \+ text;/.test(html),
      '内存缓存键要带版本，避免同一页面里混用新旧音频');
  });
});

describe('shengzi panel does not compete with the main start button', () => {
  test('only the main button says 开始听写', () => {
    const hits = (html.match(/>▶ 开始听写</g) || []).length;
    assert.equal(hits, 1, '语文栏只应有一个「开始听写」，面板内改用「用这 N 个词」');
    assert.ok(html.indexOf('id="startBtn"') > 0);
  });

  test('panel has a body that can be fully collapsed', () => {
    assert.ok(/id="szBody"/.test(html), '面板内容需要独立容器，才能整块收起');
    assert.ok(/\.szb\{display:none\}/.test(html), '面板体默认不占位');
    assert.ok(/id="szCancel"/.test(html), '需要显式退出入口');
  });

  test('the pick button reports the real count and is not primary', () => {
    assert.ok(/SZ\.items\.length\s*\?\s*'用这 '\s*\+\s*SZ\.items\.length/.test(html),
      '文案应跟随实际抽到的词数');
    const btn = html.match(/<div class="([^"]*)" id="szGo">/);
    assert.ok(btn, 'szGo 存在');
    assert.ok(/b-p/.test(btn[1]), '面板主动作（用这 N 个词）用主色，与底部按钮靠文案区分');
    assert.ok(/#szCancel\{[^}]*background:#fff/.test(html), '退出按钮需弱化，不能与主动作同色');
  });
});

describe('shengzi summary wording', () => {
  test('reports the real picked count', () => {
    assert.equal(sandbox.szSummary('三上', '六下', 1694, 10), '三上–六下 · 1694 词 · 本轮 10 个');
    assert.equal(sandbox.szSummary('二上', '二下', 596, 7), '二上–二下 · 596 词 · 本轮 7 个');
  });
});

describe('word picking for dictation', () => {
  const books = {
    '三上': ['早晨', '穿戴', '鲜艳', '服装', '打扮'],
    '三下': ['乌黑', '活泼', '春日', '轻风', '吹拂'],
  };

  test('takes the requested count without duplicates', () => {
    const out = sandbox.pickWords(books, 6, []);
    assert.equal(out.length, 6);
    assert.equal(new Set(out).size, 6);
    out.forEach((w) => assert.ok(books['三上'].concat(books['三下']).includes(w)));
  });

  test('spreads picks across books instead of taking one book', () => {
    const out = sandbox.pickWords(books, 6, []);
    const a = out.filter((w) => books['三上'].includes(w)).length;
    const b = out.filter((w) => books['三下'].includes(w)).length;
    assert.ok(a >= 1 && b >= 1, '两册都应被抽到，实际 ' + a + '/' + b);
  });

  test('avoids recently used words', () => {
    const recent = books['三上'].slice(0, 4);
    const out = sandbox.pickWords(books, 6, recent);
    recent.forEach((w) => assert.ok(!out.includes(w), w + ' 不应再次出现'));
  });

  test('returns everything when the pool is smaller than n', () => {
    const out = sandbox.pickWords({ '二上': ['妈妈', '他们'] }, 10, []);
    assert.equal(out.length, 2);
  });

  test('handles empty or missing pools', () => {
    eq(sandbox.pickWords({}, 10, []), []);
    eq(sandbox.pickWords({ '二上': [] }, 10, []), []);
    eq(sandbox.pickWords(null, 10, []), []);
  });

  test('a book range covers exactly the volumes in between', () => {
    const books = { '三上': ['a'], '三下': ['b'], '四上': ['c'], '四下': ['d'], '五上': ['e'] };
    eq(sandbox.szBooksFor('三上', '四下', books), ['三上', '三下', '四上', '四下']);
    eq(sandbox.szBooksFor('五上', '五上', books), ['五上'], '单册也能精确命中');
  });

  test('semesters are selectable independently', () => {
    const books = { '三上': ['a'], '三下': ['b'] };
    eq(sandbox.szBooksFor('三上', '三上', books), ['三上'], '只选上册时不含下册');
    eq(sandbox.szBooksFor('三下', '三下', books), ['三下'], '只选下册时不含上册');
  });

  test('volumes without words are skipped', () => {
    const books = { '三上': ['a'], '三下': [], '四上': ['c'] };
    eq(sandbox.szBooksFor('三上', '四上', books), ['三上', '四上']);
  });

  test('legacy numeric range migrates to a semester range', () => {
    eq(sandbox.normBookRange(3, 6), { from: '三上', to: '六下' });
    eq(sandbox.normBookRange(4, 4), { from: '四上', to: '四下' });
  });

  test('reversed or unknown ranges collapse sanely', () => {
    eq(sandbox.normBookRange('四下', '三上'), { from: '四下', to: '四下' });
    eq(sandbox.normBookRange('', ''), { from: '三上', to: '六下' });
    eq(sandbox.normBookRange('七年级上', '六下'), { from: '三上', to: '六下' });
  });

  test('book labels read as textbook volume names', () => {
    assert.equal(sandbox.bookLabel('三上'), '三年级上册');
    assert.equal(sandbox.bookLabel('六下'), '六年级下册');
    assert.equal(sandbox.bookLabel(''), '');
  });
});

describe('session cache bounds', () => {
  test('trimObj drops the oldest keys only when over the limit', () => {
    const obj = { a: 1, b: 2, c: 3, d: 4 };
    assert.equal(sandbox.trimObj(obj, 4), 0);
    eq(Object.keys(obj), ['a', 'b', 'c', 'd']);
    assert.equal(sandbox.trimObj(obj, 2), 2);
    eq(Object.keys(obj), ['c', 'd']);
    assert.equal(sandbox.trimObj({}, 10), 0);
    assert.equal(sandbox.trimObj(null, 10), 0);
  });
});

describe('end screen summary', () => {
  test('names the subject and unit', () => {
    assert.equal(sandbox.endSummary('chinese', 6), '语文 · 完成 6 个词语');
    assert.equal(sandbox.endSummary('english', 12), '英语 · 完成 12 个单词');
    assert.equal(sandbox.endSummary('poem', 8), '古诗 · 完成 8 句');
    assert.equal(sandbox.endSummary('unknown', 0), ' · 完成 0 个词语');
  });
});

describe('poem titles', () => {
  test('a bare title is a title, a punctuated line is verse', () => {
    assert.equal(sandbox.looksLikePoemTitle('静夜思'), true);
    assert.equal(sandbox.looksLikePoemTitle('水调歌头·明月几时有'), true);
    assert.equal(sandbox.looksLikePoemTitle('《静夜思》'), true);
    assert.equal(sandbox.looksLikePoemTitle('床前明月光，疑是地上霜。'), false);
    assert.equal(sandbox.looksLikePoemTitle('一行一句诗\n第二句'), false);
    assert.equal(sandbox.looksLikePoemTitle(''), false);
    assert.equal(sandbox.looksLikePoemTitle('一'.repeat(20)), false);
  });

  test('poemKey strips book marks and spaces', () => {
    assert.equal(sandbox.poemKey('《静夜思》'), '静夜思');
    assert.equal(sandbox.poemKey(' 水调歌头·明月几时有\u3000'), '水调歌头·明月几时有');
    assert.equal(sandbox.poemKey(null), '');
  });

  test('chosenPoem follows the user selection', () => {
    sandbox.POEM_CACHE = {
      '水调歌头': [
        { title: '水调歌头', author: '苏轼', dynasty: '宋', lines: ['明月几时有'] },
        { title: '水调歌头', author: '刘潜', dynasty: '宋', lines: ['六郡酒泉'] },
      ],
    };
    sandbox.POEM_SEL = {};
    assert.equal(sandbox.chosenPoem('水调歌头').author, '苏轼');
    sandbox.POEM_SEL['水调歌头'] = 1;
    assert.equal(sandbox.chosenPoem('水调歌头').author, '刘潜');
    eq(sandbox.poemLines('水调歌头'), ['六郡酒泉']);
    assert.equal(sandbox.chosenPoem('不存在'), null);
    assert.equal(sandbox.poemLines('不存在'), null);
    sandbox.POEM_CACHE = {};
    sandbox.POEM_SEL = {};
  });
});

describe('css class hygiene', () => {
  test('"s" is the page container class, never a state flag', () => {
    // `.s` carries max-width/padding. Re-using it to mean "shown" silently
    // inflates the element (this already broke .sum and .ol once).
    assert.ok(!/classList\.(add|remove|toggle)\(\s*'s'/.test(script),
      'state toggles must not use the layout class "s"');
    assert.ok(!/\.(ol|sum|tt)\.s\{/.test(html),
      'state selectors must not be .X.s');
  });
});

describe('history storage', () => {
  test('corrupted JSON is tolerated', () => {
    sandbox.localStorage.setItem('dh', '{not json');
    eq(sandbox.getHistory(), []);
  });

  test('non-array history is tolerated', () => {
    sandbox.localStorage.setItem('dh', '{"a":1}');
    eq(sandbox.getHistory(), []);
    assert.equal(sandbox.setHistory({ a: 1 }), true);
    eq(sandbox.getHistory(), []);
  });
});
