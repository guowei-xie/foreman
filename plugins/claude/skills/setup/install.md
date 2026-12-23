# 首次安装

先运行 `FM setup status`（要十几秒），用一行列出已完成和未完成的步骤，从 `next` 开始往下做，已完成的跳过。每做完一步就继续下一步，不用重跑全部状态。
如果第一条命令输出 NEED_PYTHON，说明缺 Python：征得同意后，有 uv 就运行 `uv python install 3.12`，没有就请用户从 python.org 安装，再重来。

**Windows**：`FM` 只能用 Bash 工具运行，不要用 PowerShell。没有 Bash 工具，说明缺 Git for Windows：征得同意后用 PowerShell 运行 `winget install --id Git.Git -e`，装完请用户重开 Claude Code 再来。后台会话也靠它执行命令，不能跳过。

顺序：先聊几句定好偏好（profile、sources、brief、repos 一起），再做必须的接入（lark、board、notify、schedule）。

## env 运行环境
看 `env` 里哪项不行。缺 Git Bash（只有 Windows 会列出）：见上面。缺 lark-cli：征得同意后运行 `npm install -g @larksuite/cli`；没有 npm 就请用户先装 Node.js。

## consent 同意读取范围
原样说明这几点，再用 AskUserQuestion 问是否同意：
- 每个工作日会读取你勾选的来源（例如你能看到的群聊和私聊、会议纪要、日程、本机 Agent 会话），范围下一步自己选，随时能关。
- 这些内容会先去掉口令和密钥，再交给你自己的 Claude 账号处理；材料保存在本机 ~/.foreman/data，30 天后自动删除。
- 它不会代你发消息、审批或分享文档；只在你自己的看板上写卡片，往你指定的群里发通知。
同意才运行 `FM setup consent`；不同意就停下，不做后面的任何一步。

## 聊几句，拟好整套（对应 profile、sources、brief、repos 四步）
目的是让用户只说自己的工作，不用懂配置项。

1. 用 AskUserQuestion 一次问三件事，选项给常见答案，用户可以自己写：
   - 做什么工作、主要负责什么
   - 最怕漏掉什么（例如有人等回复、会议前没准备、项目进度变化）
   - 一般什么时候看消息、什么时候不想被打扰
   回答太笼统、会影响取舍时才追问，最多一轮。
2. 据此拟出整套设置。字段见同目录的 change.md，信息源清单用 `FM setup sources` 拿（先按用户的岗位存 profile，`recommended` 才准）。
   没有依据的不要替用户编，用默认值：工作日 8:30 一份、全部板块、标准详略。
3. 用一张表说给用户听：岗位和关注点、几点出什么、免打扰、不提哪些事、预出 plan（默认开：每条新建议先备好 plan，拖一次就执行；代价是简报晚一些、没采纳的也花了用量；不想要就在下一步的 JSON 里带上 `"preplan": false`）。**会读取哪些来源单独列清楚**，每个一行说明读什么，再请用户确认；用户没确认的来源不开。
   用户说自己不写代码，就不提代码仓库；写代码的，问一句要不要让后台帮忙改代码。
4. 确认后保存：
   - `FM config '<一行 JSON>' --apply` 写入 `profile`、`brief`、`rhythm`、`ignore_rules`；不需要代码仓库时带上 `"repos": []`。全用默认也要存一次 `{"brief": {"detail": "标准"}}`，表示这一步做过了。
   - `FM setup sources <勾选的 name…>`。「消息里的附件和云文档」必须和「飞书聊天」一起开。
   - 要登记仓库：`FM setup repo <仓库绝对路径> --base <基线分支> -- <测试命令…>`。说明清楚：后台只在单独的目录和新分支里改，只在本地提交，不推送、不合并。
5. 运行 `FM brief --sample` 给用户看样式，问要不要改。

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

## schedule 定时运行
说明会注册两个后台检查，每分钟看一眼到没到点，到点才干活；电脑关机时不运行，睡眠时错过的，当天醒来补最近一份。同意后运行 `FM setup schedule`。

## 收尾
运行 `FM doctor`，全部正常后告诉用户三件事，然后结束：
1. 看板怎么用：看完卡片上备好的 plan，想做就拖到「交给 agent」，它马上执行；写了「我的反馈」再拖，会带着反馈直接执行。没备好 plan 的（或关掉了预出 plan），拖了先出方案，你满意就再拖一次，要改就先写反馈再拖。
2. 只要记两个命令：/cards 看卡片、接管会话；/foreman:setup 改设置、查问题，直接说想怎样就行。
3. 要不要现在就看一份简报（`FM brief` 先预览）。
