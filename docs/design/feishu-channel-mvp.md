# 飞书渠道 MVP 方案（原型，不实施）

日期：2026-12-03
状态：提案（卡片预览见 `docs/design/prototype/index.html` 的「飞书渠道」页签）
配套：`docs/design/simple-mode-ui.md`、`docs/design/project-vs-chat-routing.md`

## 0. 结论

飞书只做**一个 Bot + 两类消息**：**卡片（出站）+ 消息事件（入站）**。
Web 仍是唯一事实源；飞书是**遥控器与通知器**，不承载状态。
MVP 五件事：新建任务、跟踪进度、追加需求、审批、通知。全部复用现有 Superagent 控制面（Source/Trigger/Ticket/Assignment）与审批链路，不新增状态机。

## 1. 为什么先飞书

- 事件模型完整：`im.message.receive_v1`（消息）、`card.action.trigger`（卡片按钮回调）、`im.chat.member.bot.added_v1`（入群）。
- 卡片能力匹配「决策卡」：交互按钮 + 表单 + 回调，天然承载审批。
- 企业内可用，open_id 可做白名单；不依赖公网个人号。
- 与「SuperAgent 事件驱动」同构：飞书消息 = 一个 Trigger 来源。

## 2. 范围（MVP / 非目标）

MVP：
1. **新建任务**：私聊或群里 @Bot 发一句话 → 创建 Lofri Thread（自动归属项目，规则见路由方案）；纯问答则一次性回复，不建任务。
2. **跟踪进度**：任务卡（可更新卡片）显示「正在做 / 需你决定 / 完成」；状态变化推送。
3. **追加需求**：在任务卡上回复/按钮 → 追加到同一任务（或关联新 Thread）。
4. **审批**：审批卡 = 决策卡；按钮「批准 / 拒绝 / 改成…」，回调走 `approval_id` 幂等。
5. **通知**：完成/失败/卡住三类，遵守「少打扰」。

非目标：
- 不做双向富文本同步、不做飞书云文档读写、不做多租户 SaaS 安装流程（先单租户自建应用）。
- 不在飞书里做项目管理（来源/触发器配置仍在 Web）。

## 3. 架构

```
飞书开放平台
   │  events (HTTP callback, 签名+加密)
   ▼
Lofri FastAPI  ── /api/v1/channels/feishu/events
   │  1. 验签 + 解密 + 去重(event_id 幂等表)
   │  2. Fast Path：白名单(chat_id/open_id)、机器人自身消息、非文本/非卡片 → 丢弃
   │  3. Slow Path：语义判定（复用 Router）→ 对话 / 新建任务 / 追加到任务
   ▼
Lofri 领域层（现有）
   ThreadService / Superagent Source→Trigger→Ticket→Assignment / approvals
   │
   ▼
出站 outbox（新表 channel_outbox）
   │  发送飞书卡片（message_id 回写，支持 patch 更新）
   ▼
飞书
```

关键设计：

- **不维护对话上下文**：每条入站消息独立路由；短回答 ≤100 字，状态只存在任务卡 / Thread 上。飞书聊天窗口只是传输层，不是记忆；用户不需要「接着上次说」。
- **入站幂等**：`event_id`（飞书事件头）唯一约束；卡片回调用 `approval_id + action + operator` 做幂等键。重投递不重复建任务、不重复审批。
- **出站 outbox**：所有通知先落库（状态=待发），再异步发送，成功后记录 `message_id`；失败重试（指数退避，上限）。进程重启不丢通知。
- **可更新卡片**：一个任务一张卡，用 `message_id` patch 更新进度，而不是每次发新消息（避免刷屏）。
- **凭据**：`FEISHU_APP_ID/APP_SECRET/VERIFICATION_TOKEN/ENCRYPT_KEY` 只在父进程环境变量；不写入线程、不进入模型上下文。与 AGENTS.md 第 8/9 条一致。
- **签名校验**：`X-Lark-Signature`（timestamp+nonce+body 的 HMAC-SHA256）必须校验；失败 401 且不落任何数据。

## 4. 消息 → 领域对象的映射

| 飞书输入 | Lofri 动作 | 复用 |
|---|---|---|
| 私聊/群里 @Bot 的文本 | Router 判定 → 对话 或 新建 Ticket/Thread | `superagent` Source/Trigger；`POST /threads` |
| 卡片按钮「批准/拒绝」 | `decide_approval(approval_id, decision, actor=open_id)` | 现有审批链路 |
| 卡片按钮「改成…」 | 拒绝 + 以新指令追加到任务 | 现有 decide + 追加 |
| 卡片按钮「再试一次」 | 新建 attempt（新 Thread 或 recover） | 现有 recover/重跑 |
| 回复某张任务卡 | 追加需求到该任务 | 任务 ↔ 卡片映射表 |
| 群消息（未 @） | 仅当该群被订阅为 Source 且命中策略才处理 | Source allowlist（现有） |

**任务 ↔ 卡片映射**：新表 `channel_task_card(channel, chat_id, thread_key, thread_id, message_id, updated_at)`。
`thread_key` 定义：私聊=open_id；群=chat_id；飞书话题=chat_id+thread_id（如有）。这张表同时是「sticky 归属」的存储（见路由方案）。

## 5. 卡片设计（五种）

1. **任务受理卡**（创建后立即回）
   > 收到：把上周交易数据做成周报。归属项目：cbot-v3（不确定时给「换个项目/只是聊聊」）
   > 状态：排队中 → 正在做
2. **进度卡**（同一张卡 patch）
   > 正在做：读数据 → 计算 → 写报告（进度 60%）
   > 预计还要 ~2 分钟 · [查看详情(Web)]
3. **审批决策卡**
   > 需要你决定：验证改动，将运行 `pytest tests/ -q`（只读，约 30 秒）
   > [批准] [拒绝] [改成只跑相关测试]
   > 为什么：改了 calculator.py
4. **完成卡**
   > 完成：周报已生成（12.8k tokens，3 分 12 秒）
   > 摘要：本周 42 笔交易，胜率 57%…
   > [打开产物] [在 Web 查看] [再加一列收益率]
5. **异常卡**
   > 没做成：数据文件缺少 `pnl` 列。原因：… [再试一次] [换个做法] [我来补充]

规范：
- 单条卡片正文 ≤ 100 词（对齐 SuperAgent「IM 只说结论」原则），细节放 Web。
- 同一任务同状态不重复推送；状态实质变化才 patch。
- @ 用户仅在「需要决定」时（审批/补充输入），完成后默认不 @（可配置）。

## 6. 安全与权限

- **身份**：`open_id` 白名单（配置项 `FEISHU_ALLOWED_OPEN_IDS` 或「与项目成员表关联」）；非白名单消息静默丢弃并记审计。
- **群范围**：只有被登记为 Source 的 chat_id 才会被处理；默认拒绝。
- **审批人**：审批卡只发给任务发起人或项目审批人；他人点击返回「无权处理」。
- **注入防护**：群消息属于不可信输入，直接进入 Router 前做长度/附件/链接策略；工具执行仍在父进程沙箱（fail-closed 不变）。
- **审计**：所有入站事件、路由决策、审批动作写 `audit` 与事件日志；飞书侧留 `message_id`。

## 7. 状态一致性

- **单一事实源**：Thread/Approval 状态只在 Lofri DB；卡片仅是渲染。
- **先库后发**：状态变更事务提交 → 写 outbox → 发送。卡片 patch 失败不回滚业务状态。
- **回调竞态**：审批卡按钮可能双击/重放 → `decide_approval` 本身有 parked 校验与幂等键；重复点击返回「已处理」。
- **停任务**：Web 上停止 → 出站一条「已停止」patch，卡片按钮全部失效（card 状态更新）。
- **过期审批**：D17 已实现的 `expired` 在卡片上显示「已失效」并禁用按钮。

## 8. 里程碑

| 阶段 | 内容 | 验收 |
|---|---|---|
| M0（1–2 天） | 事件回调 + 验签 + 幂等 + echo Bot（回显判定结果，不执行） | 重复投递只处理一次；签名错误 401 |
| M1（3–5 天） | 私聊一句话建任务 + 受理卡 + Web 链接 | 从飞书建的任务在 Web 可见、可跑完 |
| M2（3–5 天） | 审批决策卡 + 完成/失败通知 + outbox 重试 | 飞书批准 → 任务续跑；重启不丢通知 |
| M3（2–3 天） | 群里 @Bot + 追加需求 + 卡片 patch 进度 | 群内追加不新建任务；同卡更新不刷屏 |

## 9. 明确不做（本期）

- 飞书日历/文档/多维表格集成；语音消息；多机器人。
- 在飞书内配置项目/沙箱/模型。
- 无签名的内网直连模式（默认必须验签）。

## 10. 风险

| 风险 | 缓解 |
|---|---|
| 回调公网可达性 | 先内网穿透/反代；文档化部署要求 |
| 卡片更新频率限制 | 仅状态跃迁 patch，合并 1s 内变更 |
| 群消息噪音/成本 | Fast Path 白名单 + 仅订阅群；Slow Path 批量（Router 批处理已有实践） |
| 凭据泄露 | 只在父进程；日志脱敏；不在卡片回显 |

## 11. 实施状态（2026-12-03）

已落地：

- 入站：`POST /api/v1/webhooks/feishu`；验签 `sha256(timestamp + nonce + secret + raw_body)`，5 分钟重放窗口；URL 验证返回 challenge；加密事件返回 501（fail-closed）。
- 配置：`LOFRI_FEISHU_WEBHOOK_SECRET`（≥16 字符，未配置时 503）、可选 `LOFRI_FEISHU_VERIFICATION_TOKEN`。
- Source：`kind=feishu`；`config.chat_id` / `config.allowed_chat_ids` 限定可处理的 `oc_` 会话；`config.channel_dry_run` 默认 `true`；`config.project` 指定执行项目。
- 准入：Source policy 的 `allowed` 填发送者 `open_id`；policy `mode=auto` 才会自动受理（`observe` 只记录）。
- 出站：`sa_outbound_messages` + `sa_effects`，按 1s 轮询执行；`lark-cli im +messages-send --as bot --chat-id … --idempotency-key lofri-<sha> --format json [--dry-run]`，argv 列表、`shell=False`、最小环境变量。
- 幂等：同一 `message_id` 重复投递返回 `duplicate:true`，不新建 ticket/outbound；回复按 `dedupe_key` 去重。
- 审批：飞书内文本「批准/通过」或「拒绝」；破坏性操作需附「确认」，否则回复提示。
- Web 配置（2026-12-03）：Superagent → 设置 →「飞书渠道」展示 Webhook URL、密钥/Verification Token 是否配置、lark-cli 是否可用；可一键检测 `lark-cli --version`，并创建飞书 Source（chat_id/allowed_chat_ids、执行项目、open_id 白名单、dry-run）。App Secret 仍由 lark-cli 管理，Web 不保存。
- 扫码绑定（2026-12-03，优先）：`POST /api/v1/superagent/channels/feishu/login/start` 发起 lark-cli 设备授权（`--domain im --scope im:chat:read`），返回授权链接与 PNG 二维码（data URL，服务端临时目录生成）；`POST .../login/poll` 轮询后台任务，授权成功后 `POST .../chats` 列出单聊/群聊（`--types p2p,group`），选择会话后自动带入 Source 表单。设备码只在服务端内存保存，不返回前端；关闭弹窗即停止轮询。
- App Key 绑定（2026-12-03）：`POST /api/v1/superagent/channels/feishu/bind` 校验 App ID / Secret / profile 名，调用 `lark-cli profile add --app-secret-stdin`，Secret 只经 stdin 传入；返回 profile 名，不落库、不回显。
- Windows 兼容：lark-cli 的 `.cmd` shim 会经 cmd.exe 重新解析命令行，含 `&` 的授权链接与消息文本会被截断或注入。实现优先解析 shim 背后的原生 `lark-cli.exe`（`LARK_CLI_RUNTIME_EXECUTABLE`、`~/.qoder(-cn)/bin`、插件安装目录），二维码 URL 另以 stdin 传给 `auth qrcode -`。
- 接口：`GET /api/v1/superagent/channels/feishu`（状态，不返回密钥）；`POST /api/v1/superagent/channels/feishu/test`（lark-cli 探测）；`POST /api/v1/superagent/sources` 增加 feishu 配置校验（至少一个 `oc_` 会话 + project，拒绝 secret 字段）。
- 验证：独立实例上完成 challenge、错误签名 401、真实事件 → Ticket → dry-run 回复（outbound `status=dry_run`）、重复事件幂等；`lark-cli --dry-run` 实测可用。
