# 听写助手（Dictation Helper）

> **关键词**：听写、听写助手、小学听写、语文听写、英语单词听写、古诗听写、报听写、iPad 听写工具、指读、家长工具

> 给小学生做听写用的极简工具：孩子在 iPad / iPhone 上打开，选好栏目、输入内容，点一下「开始听写」，剩下的交给它。
> 纯 Python 标准库 + 单文件前端，没有构建步骤，没有 npm，没有数据库服务，跑起来只要一条命令。

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.9%2B-3776ab.svg)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen.svg)
![PWA](https://img.shields.io/badge/PWA-iOS%20%2F%20iPadOS-black.svg)
![Release](https://img.shields.io/github/v/release/githunan/dictation-helper?label=release)

---

## 为什么做这个

网上的听写工具要么要装 App，要么强制注册，要么把音频外包给浏览器语音合成（iPad 上经常卡顿、口音飘）。
这个项目是给自家孩子做的，目标是三件事：

1. **打开就能用** —— 加到 iPad / iOS 主屏幕，像原生 App 一样全屏运行。
2. **读得自然** —— 服务端用神经语音合成并缓存，不用浏览器那套时好时坏的语音，也不用「一个字一个字往外蹦」的词典发音。
3. **只输诗名就能听写古诗** —— 家长不用提前抄诗句。
4. **不想抄词也行** —— 生字听写按册抽课本词语，选好学期就能开听。

---

## 功能

| 模块 | 说明 |
|---|---|
| **语文** | 粘贴多个词语（空格 / 逗号 / 换行都行），自动整理成一行一条；另有「生字听写」按册抽词 |
| **英语** | 同上；逐词朗读，**只读单词、不读释义**（听写要的是拼写）；查词 + 拼写检查 |
| **古诗** | **只输诗名**（如「静夜思」），自动取诗句并朗读；也可直接粘贴整首诗句 |
| **生字听写** | 选起止**册**（二上–六下，学期可独立选），按册分层随机抽 10 个课本词语；单词可换、整组可重抽 |
| **朗读设置** | 遍数 1–3、间隔 3 秒–2 分钟、语速 慢/中/快、自动/手动逐词 |
| **拼写检查** | 离线词表 10.2 万词，误拼给出候选词、支持「一键替换」 |
| **查词** | 有道 / Google / dictionaryapi 多源回退，带本地缓存与出站并发上限 |
| **历史记录** | **不限条数**，保存在服务器（换设备不丢），**只显示当前栏目**；名称默认取内容摘要，可自行改名 |
| **PWA** | 可加到 iOS / iPadOS 主屏幕，全屏无地址栏，已适配刘海与主屏幕指示条 |

### 界面

| 首页（三个栏目各自记住自己的内容） | 英语查词与拼写提示 |
|---|---|
| ![首页](docs/screenshots/01-home.png) | ![英语](docs/screenshots/02-words.png) |

| 生字听写：按册抽 10 个课本词语 | 古诗：只输诗名就取到诗句 |
|---|---|
| ![生字](docs/screenshots/05-shengzi.png) | ![古诗](docs/screenshots/03-poem.png) |

| 听写完成的收尾页 |
|---|
| ![完成](docs/screenshots/04-done.png) |

---

## 数据文件

| 文件 | 内容 |
|---|---|
| `ciyu.json` | 2–6 年级课本词语表，10 册 2196 词，按册归集 |
| `poems_extra.json` | 71 首课本通行版古诗，优先于语料库版本 |
| `history.json` | 历史记录（运行时生成，不含在仓库里）；浏览器只是缓存，这里才是持久化 |

`ciyu.json` 各册词数：

| 二上 | 二下 | 三上 | 三下 | 四上 | 四下 | 五上 | 五下 | 六上 | 六下 |
|---|---|---|---|---|---|---|---|---|---|
| 236 | 266 | 250 | 247 | 238 | 191 | 237 | 141 | 229 | 161 |

两点口径说明：

- **只按「册」分组，不含课次**。原始资料的多册版式不统一（有的册字在页首、有的在块末），课次无法可靠切分，因此不做猜测。
- **是并集而非单一来源**。两个独立整理各有缺漏（同一册数量相同但重合只有 41%），取并集能互相补齐。只认「词语表」条目，课文里的用词（如「井沿」「八角楼」）不算。

## 快速开始

```bash
git clone https://github.com/githunan/dictation-helper.git
cd dictation-helper

# 1) 可选：生成离线词表（拼写检查用，约 10 万词）
sudo apt install wamerican        # Debian/Ubuntu；macOS 自带 /usr/share/dict/words
python3 tools/make_wordlist.py

# 2) 可选：构建诗句库（古诗「只输诗名」用，首次需联网下载一次）
python3 build_poems.py            # 约 27.5 万首，生成 poems.db（~170MB）

# 3) 可选但强烈建议：朗读用微软神经语音（约 15MB，装到 ./vendor）
python3 -m pip install --target vendor edge-tts

# 4) 启动
python3 server.py                 # 默认监听 0.0.0.0:2111
```

打开 `http://<本机内网IP>:2111` 即可。

> 没有词表也能跑：拼写检查会静默跳过。
> 没有 `poems.db` 也能跑：古诗栏退化成「粘贴诗句」模式，`/api/poem` 返回 503。
> 没有 `vendor/edge-tts` 也能跑：朗读自动降级到 Google / 有道 / 百度。

> **更新已有部署时不要覆盖 `poems.db`。** 它不在版本库里，构建规模取决于
> `.poems_cache/` 里已经下到的语料：用一份半途的缓存重跑 `build_poems.py`
> 只会得到几万甚至几千首，把线上 27.5 万首的库盖掉后，`春晓`、`望庐山瀑布`
> 这类课本诗会直接查不到。只同步 `server.py`、`index.html`、`sw.js`，
> 需要重建诗库时先确认 `/api/health` 里的 `poems` 数字没有变小。

### 加到 iPad / iOS 主屏幕

1. Safari 打开 `http://<内网IP>:2111`
2. 分享 → **添加到主屏幕**
3. 从桌面图标启动即为全屏

已适配：刘海/圆角/底部指示条安全区、状态栏半透明、长按不出菜单、双击不缩放、输入框字号 ≥16px（避免聚焦时页面放大）。

> ⚠️ 用 `http://` 内网地址时 iOS 不允许注册 Service Worker，因此**没有离线缓存**，需要服务器在线。
> 想要离线可用，请给服务配一张受信任的 https 证书（自签证书需在设备上安装描述文件才被信任）。

---

## 生字听写

不想手打词语时的入口，在语文栏点「🅰 生字听写」。

1. 选**起止册**：二上 → 六下共 10 册，学期可独立选，能精确到单册（如只练「四年级下册」）
2. 自动抽 10 个课本词语，显示为可点选的标签
3. 单个词不满意点「换」；整组不满意点「重抽」；改范围会立即按新范围重抽
4. 点「用这 10 个词」进入听写；想改回手打点「✕ 不用了，我手输」

抽取规则（`pickWords`，纯函数，有单测）：

- **按册分层配额**：用最大余数法把 10 个名额按各册词量比例分配，不会 10 个词全来自同一册
- **避开最近 30 个已抽词**：范围太小导致不够用时自动降级为「尽力避重」
- **数量不足**：范围内不足 10 个就全给，并在统计行如实报数

范围与最近抽过的词存在 `localStorage`，下次打开直接抽，不再追问。旧版本存的是「几年级到几年级」的数字，载入时自动迁移成上/下册区间。

## 架构

```mermaid
graph LR
  A[iPad Safari / PWA] -->|HTTP| B[server.py :2111]
  B --> C[静态资源<br/>index.html / sw.js / 图标]
  B --> D[/api/lookup/]
  B --> E[/api/spell/]
  B --> F[/api/poem/]
  B --> G[/api/tts/]
  B --> H[ciyu.json<br/>2196 词 / 10 册]
  B --> I[/api/history/]
  I --> I1[(history.json<br/>历史记录)]
  D --> D1[(释义缓存<br/>600 条)]
  D --> X[有道 / Google / dictionaryapi]
  G --> G1[(音频缓存<br/>400 条 / 7 天 / 单飞去重)]
  G --> G2[微软神经语音<br/>失败则 Google → 有道 → 百度]
  E --> E1[wordlist.txt<br/>10.2 万词]
  F --> F1[(poems.db<br/>27.5 万首)]
```

**为什么这样分层**：音频必须由服务端生成并缓存，否则 iPad 每次都要现合成、换词还卡；而词表与诗句库放本地，是为了断网也能查、也不受第三方接口变动影响。

### 关键实现

- **`server.py`**：`ThreadingHTTPServer` + 静态白名单（源码与数据库不对外），`/api/*` 全部做参数校验、体积上限与按客户端限流。
- **`poems.py`**：SQLite 只读 + 线程内连接复用；`PRAGMA case_sensitive_like=ON` 让前缀匹配走索引（实测 0.099s → 0.0005s）；查询结果 LRU 缓存。
- **`spellcheck.py`**：Damerau-Levenshtein（换位算一次编辑）+ 词表自建 bigram 排序 + 置信门槛，避免把生僻词误报成拼写错误。
- **`index.html`**：单文件前端（无框架、无构建），DOM 只用 `textContent` 渲染，天然规避 XSS；TTS 播放前并发预取下一词。
- **`sw.js`**：核心资源预缓存 + 查词结果缓存（带 `no-cache` 的响应不落盘，避免固化过期释义）。

---

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/lookup?word=apple` | 查词，返回 `{word, meaning, source, via, alternatives}` |
| `GET/POST` | `/api/spell` | 拼写检查，`{"words": ["aple", ...]}` → `{results: {aple: {status, suggestion, suggestions}}}`；**单次最多 200 词** |
| `GET/POST` | `/api/poem` | 按诗名取诗句，`{"titles": ["静夜思"]}` → `{results: [{title, matches: [{title, author, dynasty, lines, src}]}]}`；**单次最多 20 个标题** |
| `GET` | `/api/tts?text=苹果&lang=zh-CN&v=v2` | 合成音频（`audio/mpeg`），服务端缓存；`v` 只是客户端缓存版本号，服务端忽略 |
| `GET` | `/api/history` | 读取历史记录，`{items: [...], count: n}` |
| `POST` | `/api/history` | 覆盖写入历史记录，`{"items": [...]}`；服务端会剔除空正文、非法栏目与超长字段 |
| `GET` | `/api/health` | 健康检查：`spell_words`、`poems`、`history`、`tts_engine`（`edge` / `http`）、缓存规模 |
| `GET` | `/ciyu.json` | 静态词语表（10 册 2196 词），生字听写直接从浏览器取 |

**限流**（单客户端每分钟）：查词 600、拼写 120、诗句 120、朗读 900、历史 180；超限返回 `429`。

> 批量接口是按上限**截断**而非拒收，所以前端必须自己分批：拼写每 200 词一批、诗句每 20 个标题一批（`CFG.spellBatch` / `CFG.poemBatch`）。不分批会让后半段静默丢失结果。

### `src` 字段

`textbook` 表示该首来自**课本通行版**（`poems_extra.json`），查询时优先且会屏蔽语料库的旧版/异体字版本；`corpus` 表示来自原始语料库。

---

## 配置

前端常量集中在 `index.html` 顶部的 `CFG`：

| 项 | 默认 | 说明 |
|---|---|---|
| `historyMax` | 0 | 每栏历史条数上限，`0` = 不限 |
| `historyMaxBytes` | 2000000 | 历史总占用字符上限，超出后从最旧的开始丢 |
| `dictCacheMax` | 600 | 浏览器本地释义缓存条数 |
| `maxResultRows` | 300 | 查词结果最多渲染行数 |
| `spellCacheMax` / `poemCacheMax` | 2000 / 300 | 会话内拼写、诗句缓存上限 |
| `prefetchMax` | 40 | 音频预取上限 |
| `SZ_N` | 10 | 生字听写每轮抽取个数 |
| `SZ_BOOKS` | 二上…六下 | 可选的册顺序表（10 本） |

服务端常量在 `server.py` 顶部：`LOOKUP_MAX_OUTBOUND`（出站并发 4）、`TTS_CACHE_MAX`（400）、`TTS_CACHE_TTL`（7 天）、`TTS_DEGRADED_TTL`（降级音频只缓存 10 分钟）、`TTS_SYNTH_TIMEOUT`（6 秒，失败重试一次）、`RATE_LIMITS`、`CONNECTION_TIMEOUT`（15s）、`EDGE_VOICE_ZH` / `EDGE_VOICE_EN`（可用环境变量覆盖）。

---

## 朗读音色

朗读默认走**微软神经语音**（`zh-CN-XiaoxiaoNeural` / `en-US-JennyNeural`），装在 `./vendor`，缺失时自动降级，不影响启动。

```bash
python3 -m pip install --target vendor edge-tts   # 装完重启服务生效
```

| 音源 | 顺序 | 实测 |
|---|---|---|
| 微软神经语音 | 首选 | 两字词约 1.2 秒，有连读和语调；服务器连续 10 词全部成功 |
| Google translate_tts | 备用 1 | 约 1.1 秒 |
| 有道词典发音 | 备用 2 | **逐字等时**，两字词固定 0.648 秒，机械 |
| 百度翻译 | 备用 3 | 约 1.15 秒 |

`/api/health` 的 `tts_engine` 字段报告当前实际引擎（`edge` 或 `http`）。

换音色（例如男声）：

```bash
DICT_TTS_VOICE_ZH=zh-CN-YunxiNeural DICT_TTS_VOICE_EN=en-US-GuyNeural python3 server.py
```

**为什么不再用词典发音**：有道词典音频是逐字等时合成的（每个两字词恰好 0.648 秒），听感是一个字一个字往外蹦；而且它对部分词直接返回 500（例如「高傲」），一旦降级，同一批听写里就会混进另一种音色。现在的策略是：神经语音优先 → 失败重试一次 → 才降级；降级结果只缓存 10 分钟，主音源恢复后自动换回。启动时有一次预热，避免第一个词等太久。

客户端音频 URL 带 `v=v2` 版本号，绕开浏览器 7 天缓存，换音源后不会继续播旧音频。

## 部署（systemd）

```ini
# /etc/systemd/system/dictation-app.service
[Unit]
Description=Dictation helper
After=network.target

[Service]
Type=simple
User=you
WorkingDirectory=/home/you/dictation-helper
ExecStart=/usr/bin/python3 server.py
Restart=always
RestartSec=1

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now dictation-app
journalctl -u dictation-app -f
```

---

## 测试

```bash
python3 -m unittest test_lru test_poems test_server test_spell   # 后端 89 项
node --test test_frontend.js                                     # 前端 73 项
```

| 测试文件 | 项数 | 覆盖 |
|---|---|---|
| `test_poems.py` | 15 | 别名匹配、课本版唯一、繁简转换、正文去重、分句规则 |
| `test_server.py` | 43 | 接口 200/400/429/500/503、限流窗口、日志净化、LIKE 转义、TTS 音源优先级与重试、降级缓存时长 |
| `test_spell.py` | 17 | 误报（假阳性）与漏报（假阴性）双向验证 |
| `test_lru.py` | 5 | 淘汰顺序、空值与假值、容量下限 |
| `test_frontend.js` | 54 | 输入整理、抽词算法与配额、册范围与迁移、朗读链路静态守卫、PWA 要求、缓存上限、音源版本号 |

最后一类「静态守卫」值得说明：它直接读 `index.html` 源码断言某些行为（例如「全页只能有一处『开始听写』」「脚本里不得再出现 `readMeaning`」「TTS 请求必须带版本号」），用于防止改代码时把这些约定悄悄改回去。

---

## 设计取舍

- **英语只读单词、不读释义**：听写考的是拼写，念出中文会把答案送到孩子耳朵里。
- **古诗只保留课本版**：同一诗名常有多个版本，《春晓》会命中元稹的；保留课本版并去掉语料库旧版，避免读错诗。
- **古音按教材注音**：如「风吹草低见牛羊」的「见」读 xiàn、「京口瓜洲一水间」的「间」读 jiàn。做法是**只改朗读发音、不改屏幕文字**（`SAY_FIX` 表）。
- **整词/整句送 TTS**：单字送合成会丢失上下文，多音字更容易读错。
- **不做账号体系**：这是家用局域网工具，多用户只会增加攻击面。

---

## 已知限制

- **没有鉴权**，默认监听 `0.0.0.0`，只适合**内网**使用。若要做公网访问，建议前置 Nginx + IP 白名单或加一层 token。
- 查词与朗读依赖外部服务（微软神经语音 / Google / 有道 / 百度），断网时只有拼写检查与诗句库可用。
- 古诗古音覆盖有限，仅收录教材明确注音且无争议的少数几处。
- `poems.db` 约 170MB，不入仓库，需要自行构建。
- **词语表是第三方整理**：`ciyu.json` 来自两个公开整理项目的并集，各册 141–266 词，可能与某一版教材的附录页有出入。发现某个词不对时改对应册的数组即可，不需要改代码。
- **生字听写只按册、不按课**：整理资料的版式不统一，课次无法可靠切分，所以不做猜测。
- 神经语音依赖微软的在线服务；它不可用时自动降级，音色会变成备用音源。
- 历史条数不设上限：记录写在服务器的 `history.json`，浏览器只做缓存；两边总量都有预算，超出时从最旧的一条开始丢弃，标题括号里的数字就是当前条数。
- **历史没有多用户隔离**：谁能打开这个内网地址，看到的就是同一份历史。这适合家庭共用，不适合多人分账。

---

## 数据与许可

本项目代码以 **MIT** 发布（见 `LICENSE`）。第三方数据：

| 资源 | 用途 | 许可 |
|---|---|---|
| [chinese-poetry/chinese-poetry](https://github.com/chinese-poetry/chinese-poetry) | 唐诗、宋诗、宋词、诗经语料（`build_poems.py` 下载） | MIT |
| [BYVoid/OpenCC](https://github.com/BYVoid/OpenCC) | 繁→简转换表（`t2s.json`） | Apache-2.0 |
| Debian `wamerican` / SCOWL | 英文词表（`tools/make_wordlist.py` 从本机生成，不入仓库） | 见系统包版权说明 |
| [7jul/yuwen_words](https://github.com/7jul/yuwen_words) | 课本词语表主体（二下～六下） | 见原仓库 |
| [mairyu520-alt/pinyin-worksheet](https://github.com/mairyu520-alt/pinyin-worksheet) | 二年级上册词语表 | MIT |
| [Longliveping/yuwen](https://github.com/Longliveping/yuwen) | 早期词语来源（已弃用，仅作交叉校验） | Apache-2.0 |
| 微软 Edge 神经语音（`edge-tts`） | 朗读音频合成 | 服务条款归微软 |
| 拼音/释义 | `/api/lookup` 实时查询有道等公开接口 | 归各服务方 |

`poems_extra.json`（71 首课本通行版）由本项目管理，诗作本身属公有领域。

---

## 目录结构

```
dictation-helper/
├── index.html            # 单文件前端（HTML + CSS + JS，无构建）
├── server.py             # HTTP 服务、API 路由、TTS/查词/限流
├── poems.py              # 诗句库查询（SQLite 只读 + 别名 + LRU）
├── spellcheck.py         # 离线拼写检查
├── lru.py                # 小型 LRU 缓存
├── build_poems.py        # 构建 poems.db（下载语料 + 繁简转换）
├── poems_extra.json      # 课本通行版诗句（优先于语料库）
├── ciyu.json             # 2–6 年级课本词语表（10 册 2196 词）
├── history.json          # 历史记录（运行时生成，不入仓库）
├── make_icons.py         # 生成应用图标（1024/512/192/180）
├── tools/make_wordlist.py# 从系统词表生成 wordlist.txt
├── sw.js                 # Service Worker（离线缓存）
├── manifest.webmanifest # PWA 清单
├── docs/screenshots/     # README 截图
├── vendor/               # 可选依赖（edge-tts，不入仓库）
├── LICENSE               # MIT
├── .gitignore
└── test_*.py, test_frontend.js
```

---

## 贡献

欢迎 issue 与 PR。请保持两条底线：

1. **默认路径保持零依赖**：`python3 server.py` 在没有任何第三方包时也必须能跑起来。可选增强（如 `vendor/edge-tts`）只能做成「装了就用、没装就降级」，不得成为启动前提。
2. 新增逻辑要有对应测试，`python3 -m unittest` 与 `node --test` 必须全绿。

## 致谢

- 语料来自 [chinese-poetry](https://github.com/chinese-poetry/chinese-poetry) 与 [OpenCC](https://github.com/BYVoid/OpenCC)。
- 图标与界面为自绘/自写，参考了 iOS 系统应用的视觉习惯。
