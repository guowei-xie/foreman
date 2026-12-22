---
name: config
description: 用对话修改主动助理（foreman）的设置：信息源开关、简报板块和详略、推送时间、偏好、忽略规则、屏蔽的群、岗位职责、代码仓库。
argument-hint: "[想改什么]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), AskUserQuestion
---

下面 `FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`。用户想改：$ARGUMENTS

1. 运行 `FM config` 看现在的设置（全部是合并默认值之后的）。
2. 没说清要改什么，就用 AskUserQuestion 问改哪一类。可以改的：

| 用户的说法 | 配置 |
|---|---|
| 信息源开关 | 用 `FM setup sources <要开的全部名称…>`；不带名称是查看。新开的来源可能要补授权，见下 |
| 简报放哪些板块、什么顺序 | `brief.sections`（列表，按顺序） |
| 详略 | `brief.detail`：简要（只有标题）/ 标准 / 详细 |
| 每天最多几条新建议 | `brief.max_new` |
| 几点推送、哪几天 | `brief.time`、`brief.weekdays`（1~7 = 周一到周日） |
| 关注什么、少报什么、语气 | `brief.preference`（一段自由文字） |
| 哪类事不要再提 | `ignore_rules`（列表，整体替换，记得保留原有的） |
| 哪些群不看 | `chat_blacklist`（群名或群 ID，整体替换） |
| 岗位和职责 | `profile.role`、`profile.duties` |
| 登记代码仓库 | `FM setup repo <绝对路径> --base <基线分支> [--test-dir 子目录] -- <测试命令…>` |
| 自己的只读命令 | `readonly_commands`：[{"command": "/绝对路径/命令", "desc": "用途"}] |

   简报板块：new 新建议、self 要你亲自处理、revive 搁置后又有变化、updates 已有卡片进展、done 你已自己做完、merged 已合并的重复、hints 疑似重复、overview 全局概览。

3. 先预览：把改动写成只含要改部分的 JSON，运行 `FM config - <<'JSON'` … `JSON`，把显示的前后差异给用户看，确认后加 `--apply` 保存。
4. 改了简报就运行 `FM brief --sample` 给用户看新版式。
5. 新开了飞书来源：运行 `FM setup status` 看 `lark.missing`，非空就按 /foreman:setup 的「飞书授权」一步补授权。

登记「自己的只读命令」前要提醒：后台会话在出方案阶段就能随时运行它，必须确认它真的不会改数据。
