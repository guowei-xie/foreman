---
name: doctor
description: 给主动助理（foreman）做体检：环境、飞书授权、看板、通知、定时任务、最近的错误。简报没来、卡片不动、报错时使用。
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman:*), Read
---

下面 `FM` 指 `"${CLAUDE_PLUGIN_ROOT}/plugins/claude/bin/foreman"`。

1. 运行 `FM doctor`，有 ❌ 的逐项说明原因和怎么修。
2. 用户说了具体现象时，再看数据目录（默认 ~/.foreman）下的 state/foreman.log 最后 100 行：
   - 「权限拒绝」：后台想用清单外的命令。确实是只读且需要的，建议用 /foreman:config 登记成只读命令，不要建议放宽全部权限。
   - 「没取到」：某个信息源失败，下次会自动补上；连续失败多半是缺授权。
   - 「没按格式输出」：会话跑完但结果不完整，卡片目录里有原始输出。
3. 修复动作（重新授权、重新注册定时任务等）先告诉用户要做什么，同意后再做。

日志里可能有聊天内容，只摘和问题有关的行，不要整段贴出来。
