# LLM 厂商与模型选项（M2.5）

> 目标：让 Lofri 的模型入口像成熟 Agent 一样可用——**选厂商、选模型、换 base_url、换 key、看能力、拉实时模型列表**，而不是只写死一个 OpenAI 兼容客户端。
> 代码：`lofri/llm/registry.py`（厂商/模型注册表）、`lofri/llm/client.py`（协议适配）、`lofri/llm/discovery.py`（模型发现）。

## 1. 参考了哪些 Agent 的做法

| 来源 | 借鉴点 |
| --- | --- |
| Cline / Continue | 厂商列表 + 每个厂商自带默认 base_url / key 环境变量；用户只选 vendor + model |
| LiteLLM | 统一"provider/model"路由与协议归一；但我们不引入其运行时（体量大、抽象泄漏，见复用地图） |
| OpenHands | 配置分层：provider → model → 可选 base_url；本地模型与云模型同一入口 |
| OpenRouter | 模型目录是动态的（`/models` 拉取）；模型 id 用 `vendor/model` 形式 |
| DeepSeek dsh-superagent | 配置尽量少、默认合理；模型层不绑定单一厂商 |

## 2. 协议族

| protocol | 覆盖 | 适配器 |
| --- | --- | --- |
| `openai` | 绝大多数厂商（OpenAI、DeepSeek、Gemini 兼容端点、Groq、Mistral、xAI、Moonshot、Qwen、GLM、SiliconFlow、OpenRouter、Together、Fireworks、Ollama、vLLM、LM Studio） | 官方 `openai` SDK |
| `anthropic` | Anthropic 原生 Messages API（工具调用/多轮/系统提示按 Anthropic 格式转换） | 官方 `anthropic` SDK |
| `azure` | Azure OpenAI（endpoint + deployment + api-version） | `openai.AzureOpenAI` |
| `scripted` | 离线确定性演示/测试 | 内置脚本回放 |

新增协议 = 新增一个 adapter，其余（消息、工具 schema、usage、事件）复用 OpenAI 形状。

## 3. 厂商清单

| id | 协议 | 默认模型 | API Key 环境变量 | Base URL |
| --- | --- | --- | --- | --- |
| openai | openai | gpt-4.1-mini | `OPENAI_API_KEY` | https://api.openai.com/v1 |
| anthropic | anthropic | claude-sonnet-4-20250514 | `ANTHROPIC_API_KEY` | https://api.anthropic.com |
| deepseek | openai | deepseek-chat | `DEEPSEEK_API_KEY` | https://api.deepseek.com/v1 |
| google | openai | gemini-2.5-flash | `GEMINI_API_KEY` / `GOOGLE_API_KEY` | https://generativelanguage.googleapis.com/v1beta/openai/ |
| groq | openai | llama-3.3-70b-versatile | `GROQ_API_KEY` | https://api.groq.com/openai/v1 |
| mistral | openai | mistral-large-latest | `MISTRAL_API_KEY` | https://api.mistral.ai/v1 |
| xai | openai | grok-3 | `XAI_API_KEY` | https://api.x.ai/v1 |
| moonshot | openai | moonshot-v1-32k | `MOONSHOT_API_KEY` | https://api.moonshot.cn/v1 |
| qwen | openai | qwen-plus | `DASHSCOPE_API_KEY` / `QWEN_API_KEY` | https://dashscope.aliyuncs.com/compatible-mode/v1 |
| zhipu | openai | glm-4-plus | `ZHIPUAI_API_KEY` | https://open.bigmodel.cn/api/paas/v4 |
| siliconflow | openai | deepseek-ai/DeepSeek-V3 | `SILICONFLOW_API_KEY` | https://api.siliconflow.cn/v1 |
| openrouter | openai | deepseek/deepseek-chat | `OPENROUTER_API_KEY` | https://openrouter.ai/api/v1 |
| opencode-go | openai | deepseek-v4.1-flash | `OPENCODE_GO_API_KEY` / `OPENCODE_API_KEY`（或 DSH 凭据桥） | https://opencode.ai/inference/go/v1 |
| together | openai | meta-llama/Llama-3.3-70B-Instruct-Turbo | `TOGETHER_API_KEY` | https://api.together.xyz/v1 |
| fireworks | openai | accounts/fireworks/models/llama-v3p3-70b-instruct | `FIREWORKS_API_KEY` | https://api.fireworks.ai/inference/v1 |
| ollama | openai | qwen2.5:14b | （无） | http://127.0.0.1:11434/v1 |
| vllm | openai | your-served-model | （无） | http://127.0.0.1:8000/v1 |
| lmstudio | openai | local-model | （无） | http://127.0.0.1:1234/v1 |
| azure | azure | your-deployment | `AZURE_OPENAI_API_KEY` + `AZURE_OPENAI_ENDPOINT` | endpoint 决定 |
| custom | openai | 任意 | `LOFRI_LLM_API_KEY`（可选） | `LOFRI_LLM_BASE_URL` |

别名：`gemini→google`、`claude→anthropic`、`kimi→moonshot`、`dashscope→qwen`、`glm→zhipu`、`grok→xai`、`local→ollama`、`opencode→opencode-go`、`azure-openai→azure`。

### 3.1 本机 DSH 凭据桥（2026-11-05 实测）

若本机安装了 DeepSeek Harness，`~/.dsh/.credentials.yaml` 的 `refs` 中通常已有 `OPENCODE_GO_API_KEY` / `DEEPSEEK_API_KEY`。`opencode-go` 提供商标记 `dsh_credentials=true`：

- 解析顺序：`LOFRI_LLM_API_KEY` → 厂商 env → **DSH refs**（仅当该厂商允许）。
- `lofri llm info` 会显示 `key_src=dsh`；Key 不落盘、不打印、不写事件。
- 关闭：`LOFRI_DSH_CREDENTIALS=0`。
- 本机实测：`opencode-go` + `deepseek-v4.1-flash`（base_url `https://opencode.ai/inference/go/v1`，需 `x-opencode-session`，客户端每个实例自动生成）。
- DSH 自身 profile 的模型映射（`~/.dsh/profiles/desktop/cordis.patch.yml`）：provider `opencode-go`、model `deepseek-v4.1-flash`。

## 4. 选择顺序（优先级从高到低）

1. **命令行参数**：`lofri run --provider deepseek --model deepseek-reasoner`
2. **环境变量**：`LOFRI_LLM_PROVIDER` / `LOFRI_LLM_MODEL` / `LOFRI_LLM_BASE_URL` / `LOFRI_LLM_API_KEY`
3. **持久化偏好**：`lofri llm use <provider> [--model] [--base-url]` → `<LOFRI_HOME>/llm.json`
4. **厂商默认**：registry 里的 default model + base_url + key 环境变量

API Key 解析：`LOFRI_LLM_API_KEY` → 厂商自己的环境变量（如 `DEEPSEEK_API_KEY`）→ 无（本地模型允许无 key）。
**Key 永不写入 llm.json、事件或日志；只有父进程持有。**

## 5. 常用命令

```bash
# 看全部厂商
uv run lofri llm providers

# 看某厂商的内置模型（带 ctx / max_out / tools / vision）
uv run lofri llm models --provider deepseek

# 从厂商拉实时模型列表（写入本地缓存，24h 内复用）
uv run lofri llm models --provider openai --refresh

# 选择并持久化
uv run lofri llm use deepseek --model deepseek-reasoner
uv run lofri llm use custom --base-url http://127.0.0.1:9000/v1 --model my-model

# 查看当前解析结果（provider/protocol/model/base/key 状态/来源）
uv run lofri llm info

# 连通性测试
uv run lofri llm test
```

## 6. 模型发现与缓存

- OpenAI 兼容厂商：`GET {base_url}/models`
- Anthropic：`GET https://api.anthropic.com/v1/models`（`x-api-key` + `anthropic-version`）
- Azure：不提供模型目录，直接填 deployment 名
- 缓存位置：`<LOFRI_HOME>/models/<provider>.json`，TTL 24h；`--refresh` 强制刷新
- 离线时：使用内置 seed 列表 + 上次缓存；任何 `--model` 字符串都可直接使用（注册表不是白名单）

## 7. 能力与限制

- `tools` / `vision` / `context_window` 为**提示性元数据**，以厂商文档为准；模型 id 可任意覆盖。
- 未在注册表中的模型 id 同样可用（显示为 `-` 能力）；建议用 `--model` 显式指定。
- Anthropic 适配器把 OpenAI 风格的消息（assistant tool_calls / tool results）转换为 Messages API 的 content blocks；`max_tokens` 取注册表 `max_output`，否则 4096。
- OpenAI 兼容厂商对 `tool_choice`、并行工具调用、流式的实现不一致；当前统一为非流式 + `tool_choice=auto`，后续按厂商探测降级。
- 本地模型（Ollama/vLLM/LM Studio）需先启动服务；`vllm` 的 model 必须是 `--served-model-name`。

## 8. 如何新增一个厂商

1. 在 `lofri/llm/registry.py` 的 `PROVIDERS` 加一条 `ProviderSpec`（id/label/protocol/base_url/default_model/key env/docs/models）。
2. 若协议是 OpenAI 兼容 → 无需改客户端；若新协议 → 在 `lofri/llm/client.py` 加 adapter（消息/工具/usage 归一到 `LLMResponse`）。
3. 加注册表用例（`tests/test_registry.py` 的完整性测试会自动覆盖）。
4. 跑 `ruff` / `mypy` / `pytest`，更新本文件与 README。

## 9. 参考

- [LiteLLM](https://github.com/BerriAI/litellm)（未采用，见 `docs/reuse-map.md` 评估留档）
- [OpenRouter Models API](https://openrouter.ai/docs/api-reference/list-available-models)
- [OpenAI Python SDK](https://github.com/openai/openai-python)、[Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python)
- [Cline provider 配置](https://docs.cline.bot/provider-config/overview)、[Continue model providers](https://docs.continue.dev/customize/model-providers/overview)
