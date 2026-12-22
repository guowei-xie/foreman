---
name: setup
description: 安装和配置主动助理（foreman）：检查环境、飞书授权、选信息源、建看板、接通知、设简报、注册定时任务。首次使用，或想重新配置某一步时使用；中断后重跑会接着做。
argument-hint: "[想重做的步骤]"
disable-model-invocation: true
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), AskUserQuestion
---

你在带一位同事安装主动助理。对方可能不是技术人员：每步先用一句话说清要做什么、为什么，再动手；不要一次抛出一堆问题。

下面 `FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`。用户指定要重做的步骤：$ARGUMENTS

先运行 `FM setup status`（要十几秒），用一行列出已完成和未完成的步骤，然后从 `next` 开始往下做，已完成的跳过。每做完一步就继续下一步，不用重跑全部状态。
如果第一条命令输出 NEED_PYTHON，说明缺 Python：征得同意后，有 uv 就运行 `uv python install 3.12`，没有就请用户从 python.org 安装，再重来。

## env 运行环境
看 `env` 里哪项不行。缺 lark-cli：征得同意后运行 `npm install -g @larksuite/cli`；没有 npm 就请用户先装 Node.js。

## consent 同意读取范围
原样说明这几点，再用 AskUserQuestion 问是否同意：
- 每个工作日会读取你勾选的来源（例如你能看到的群聊和私聊、会议纪要、日程、本机 Agent 会话），范围下一步自己选，随时能关。
- 这些内容会先去掉口令和密钥，再交给你自己的 Claude 账号处理；材料保存在本机 ~/.foreman/data，30 天后自动删除。
- 它不会代你发消息、审批或分享文档；只在你自己的看板上写卡片，往你指定的群里发通知。
同意才运行 `FM setup consent`；不同意就停下，不做后面的任何一步。

## profile 岗位和职责
问用户的岗位，以及主要负责什么、哪些事最要紧（一两句话）。用于判断什么事和他有关。用标准输入保存，避免引号问题：
`FM config - --apply <<'JSON'` 换行 `{"profile": {"role": "…", "duties": "…"}}` 换行 `JSON`
再问一句有没有「不要再提」的事（例如审批提醒、某类系统通知），有就写进 `ignore_rules` 列表。

## sources 选择信息源
运行 `FM setup sources` 拿到清单。用 AskUserQuestion（multiSelect）让用户勾选：选项超过 4 个就分成两题（飞书类 / 本机类），`recommended` 为 true 的在名字后标「(推荐)」，说明用 `desc`。
然后 `FM setup sources <勾选的 name…>` 保存。「消息里的附件和云文档」必须和「飞书聊天」一起开。

## lark 飞书授权
看 `FM setup status` 里的 `lark.need`：
- `config`：还没有飞书应用。运行 `lark-cli config init --new`（放后台运行，它会一直等到用户完成），把输出里的链接给用户，请他在浏览器里按提示创建自己的应用。
- `login`：缺权限。运行 `lark-cli auth login --scope "<lark.missing 用空格连接>" --no-wait --json`，把 `verification_url` 原样给用户，**结束这一轮**，等用户说完成了，再运行 `lark-cli auth login --device-code <device_code>`。
  某项权限要管理员审批的：告诉用户哪个来源用到它，可以先关掉那个来源继续装，以后再开。
授权后再看一次状态，确认 `lark.ok` 是 true。不要申请清单以外的权限。

## board 建看板
说明会在用户自己的飞书云空间新建一个多维表格「主动助理」，只有他能看。同意后运行 `FM setup board`，把返回的链接给用户。中途失败直接重跑，会接着做。

## notify 通知机器人
请用户在飞书建一个只有自己的群（名字随意，如「主动助理通知」），群设置 → 群机器人 → 添加机器人 → 自定义机器人，复制 webhook 地址；安全设置建议选「签名校验」并把密钥也发来。
地址等同口令：告诉用户不要发给别人。用标准输入传（一行一个：地址，密钥），不要写进命令参数：
`FM setup notify <<'EOF'` 换行 地址 换行 密钥（没有就省略）换行 `EOF`
然后问用户群里有没有收到测试消息。

## brief 简报设置
运行 `FM brief --sample`，把标准样式给用户看，问：就用这个，还是调整？要调整再按 /foreman:config 里的说明改板块、顺序、详略、条数、时间，以及一段自由文字偏好（例如「多关注客户 A，少报技术细节」）。
选「就用这个」也要保存一次：`{"brief": {"detail": "标准"}}`，表示这一步做过了。

## repos 代码仓库（可选）
只有用户想让后台帮忙改代码时才需要；非技术岗位直接跳过，保存 `{"repos": []}`。
登记：`FM setup repo <仓库绝对路径> --base <基线分支> -- <测试命令…>`。说明清楚：后台只在单独的目录和新分支里改，只在本地提交，不推送、不合并。

## schedule 定时运行
说明会注册两个后台任务：每 2 分钟看一次看板，每个工作日按设定时间出简报；电脑关机时不运行，睡眠时错过的醒来后补。同意后运行 `FM setup schedule`。

## 收尾
运行 `FM doctor`，全部正常后告诉用户三件事，然后结束：
1. 看板怎么用：想做的建议拖到「交给 agent」；它先出方案，你满意就再拖一次，要改就先写「我的反馈」再拖。
2. 常用命令：/cards 打开面板看和接管会话（打不开就用 /foreman:sessions），/foreman:config 改设置，/foreman:brief 立即出一份。
3. 要不要现在就出第一份简报（`FM brief` 先预览）。
