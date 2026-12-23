# foreman 主动助理

每天早上读一遍你勾选的信息源（飞书聊天、会议纪要、日程、本机 Agent 会话等），挑出「可以交给 agent 做」的事放到你的飞书看板上，并发一份简报。每条建议都先备好方案（plan），你看完把卡片拖到「交给 agent」就开始执行，做完把产物交回看板。任何一张卡的会话都可以随时人工接管，改完再交还给后台。

它不会代你发消息、审批、分享文档，也不会推送或合并代码。

> 支持 macOS 和 Windows，配合 Claude Code 和飞书使用。WSL 用户请装在 Windows 本体。

## 核心功能

### 简报：今天有什么值得做

到点读一遍信息源，主要告诉你三类事：可以交给 agent 的、要你亲自处理的、已有卡片的新进展。你已经回复过或做完的会自动去掉，点标题直达对应卡片。时间、份数、板块和详略都能改。

<img src="docs/images/brief.png" width="560" alt="飞书群里收到的每日简报卡片">

### 看板：拖一下卡片，agent 就开工

建议先进「建议」泳道，卡片上附着备好的 plan；拖到「交给 agent」才会动手，做完把产物交回来。有补充要求就先写「我的反馈」再拖，它会带着反馈直接执行；做完想改，也是写反馈再拖一次。想改成拖了再出方案、审过才执行，可以关掉[「预出 plan」](#预出-plan)。手机上也能操作。

<img src="docs/images/board.png" width="820" alt="四个泳道的飞书看板：建议、交给 agent、等我处理、完成">

### 接管：随时进到任何一张卡的会话里

`/cards` 列出所有卡片会话，选一张就能打开它的完整对话，自己接着聊。接管期间后台不碰这张卡。

<img src="docs/images/cards-list.png" width="720" alt="/cards 面板：卡片会话列表">

做完后交还给后台，可以直接交付、按你改的继续，或重新出方案；没改什么也可以直接恢复原状。

<img src="docs/images/cards-actions.png" width="720" alt="/cards 面板：一张已接管的卡能做的事">

> 图中内容均为虚构；简报和看板为示意图，以飞书里的实际样式为准。

## 安装

在 Claude Code 里：

```
/plugin marketplace add https://github.com/guowei-xie/foreman.git
/plugin install foreman@foreman
/foreman:setup
```

也可以让 Agent 帮你装，把这段话发给 Claude Code：

```
帮我安装 foreman 插件（https://github.com/guowei-xie/foreman）：
1. 运行 claude plugin marketplace add https://github.com/guowei-xie/foreman.git
2. 运行 claude plugin install foreman@foreman
3. 装好后提醒我输入 /reload-plugins，再带我走 /foreman:setup 向导
需要我决定、授权或提供信息时先问我，不要替我选。
```

向导会带你完成环境检查、飞书授权、选信息源、建看板、接通知、设简报和定时任务。中断了重新运行 `/foreman:setup` 会接着做。

需要：Python 3.10+、[lark-cli](https://www.npmjs.com/package/@larksuite/cli)、Claude Code；Windows 还需要 [Git for Windows](https://git-scm.com/downloads/win)，后台会话靠它执行命令。引擎只用 Python 标准库。

## 升级

默认不会自动升级。有新版本时：

1. 在终端运行：
   ```
   claude plugin marketplace update foreman
   claude plugin update foreman@foreman
   ```
2. 在已经打开的 Claude Code 会话里输入 `/reload-plugins`，或重开 Claude Code。
3. 运行一次 `/foreman:setup`，把后台同步到新版本。**这一步不能省**：定时任务用的是 `~/.foreman` 里的一份拷贝，只更新插件，后台仍在跑旧版。后台正在处理卡片或出简报时会先不换，过一会儿再运行一次。

配置、看板和卡片都会保留，不用重新安装。

想自动更新插件：输入 `/plugin`，进入 Marketplaces，选 foreman，打开自动更新。插件更新后仍要做第 2、3 步。

从 0.4 或更早的版本升级：新建议默认会先备好 plan，拖一次就直接执行；升级后的第一份简报会提醒一次。想保持原来的流程，见[「预出 plan」](#预出-plan)。

## 命令

| 命令 | 作用 |
|---|---|
| `/cards` | 打开面板：看卡片会话，接管、交还，看方案和产物（不经过模型） |
| `/foreman:setup` | 安装、改设置、排查。直接说想怎样，例如 `/foreman:setup 简报改到 9 点` |
| `/foreman:handback` | 在接管的会话里交还：已完成 / 按我改的继续 / 重新出方案 |

其他事直接说就行，例如「现在出一份简报」「看看卡片会话」。

## 修改定时

用 `/foreman:setup` 说出你想要的节奏，Agent 会翻译成规则，列出接下来几次的时间，你确认后生效：

```
/foreman:setup 工作日早上 8:30 出完整版，下班前 18:30 只说还没处理的，
周五下午 5 点来份周回顾，晚上 10 点到早上 8 点别打扰
```

- **简报**：份数不限，每份可以有自己的时间、日期（每周几、每月几号、隔周）、板块、详略和偏好；可以设成没内容就不发。
- **看板**：默认每 2 分钟看一次，可以改。
- **免打扰**：期间不启动新任务，正在做的会做完，通知留到结束后再发；你设定好时间的简报照发。
- **暂停**：「下周休假，暂停到 18 号」「先停掉，等我说恢复」。

设的是开始采集的时间，推送会晚几分钟（开着预出 plan 会更晚一些）。电脑睡眠时错过的，当天醒来补最近的一份；关机期间不运行。

## 看板怎么用

唯一的触发动作是把卡片拖到「交给 agent」：

| 卡片在哪一步 | 写了「我的反馈」再拖 | 直接拖 |
|---|---|---|
| 建议（plan 已备好） | 带着反馈直接执行 | 批准，开始执行 |
| 建议（没有备好的 plan） | 出方案，反馈当补充要求 | 出方案 |
| 审核 plan | 按意见改方案 | 批准，开始执行 |
| 回答问题 | 带着回答继续 | 按它推荐的继续 |
| 出错 | 带着说明重试 | 重试 |
| 完成 | 按意见返工 | 退回，提示先写反馈 |

### 预出 plan

默认开启：每份简报发出前，先给每条新建议各跑一次只读会话，把 plan 写到卡片上，拖一次就执行。

- 代价：简报会晚一些，每条建议多几分钟（满 30 分钟就不再开新的）；没采纳的建议也花了用量。条数可以用「每份最多几条新建议」控制。
- plan 还没备好就拖了：出完先给你审核，不会执行你没看过的方案。没备成的卡，拖了再出方案。
- plan 里「待你定」的点，直接拖就按它推荐的做；执行中遇到大事仍会停下来问你。
- 关掉：`/foreman:setup 关掉预出 plan`。之后的新建议恢复成「拖一次出方案，审核后再拖一次才执行」。

## 数据与权限

- 所有数据在本机 `~/.foreman`：配置、口令（仅本人可读）、材料（30 天后删除）、卡片产物。材料先脱敏再落盘，由你自己的 Claude 账号处理。
- 后台会话不加载你的全局权限设置，只能用清单里的命令：出方案阶段只读；执行阶段只能写这张卡自己的目录，以及在你的飞书云空间新建文档、修改这张卡自己建的文档（不会分享给别人）；代码只能改登记过的仓库的独立 worktree。
- 执行阶段放行了 `python3`，理论上能绕过命令清单，所以请认真审方案。
- 人工接管打开的会话用的是你自己的 Claude 权限设置，不受这份清单约束。

## 结构

```
plugins/claude/   Claude 外壳：斜杠命令和向导，不含业务逻辑
foreman/core/     卡片流转、接管、采集、简报、台账
foreman/agents/   Agent 适配器（目前只有 claude）
foreman/boards/   看板适配器（目前只有飞书多维表格）
foreman/notify/   通知适配器（目前只有飞书群机器人）
foreman/sources/  信息源
foreman/osal/     操作系统差异：定时、锁、进程、终端
foreman/prompts/  提示词模板
```

接入另一个 Agent：实现 `foreman/agents/base.py` 的 `Agent`，在 `agents/__init__.py` 登记，再给它写一层命令外壳。核心只传「需要哪些能力」（`Caps`）；不能在程序层面限制权限的 Agent 要把 `enforces_caps` 设为 `False`，这样它只会出方案、不会执行。

## 开发

```
git config core.hooksPath .githooks     # 提交前自动做隐私检查
python -m pytest -q
python scripts/check_private.py --history
```

推送和 PR 的自动测试在 Linux 和 Windows 上跑，会跳过 macOS 专属用例。改了 `foreman/osal/macos.py` 要在 macOS 本机跑一遍测试，或在 GitHub Actions 里手动触发 `macos`。

仓库里不得出现任何公司或个人信息。自己的公司名、人名等词写进本机的 `.private-words`（每行一个，已忽略），检查时会一起拦。

## 许可证

[MIT](LICENSE)
