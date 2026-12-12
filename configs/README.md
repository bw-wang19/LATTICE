# LATTICE · 对话图谱与模型配置

[返回首页](../README.md) · [离线试跑](#离线试跑) · [接入模型](#接入模型) · [上下文与版本](#上下文与版本) · [HTTP API](#http-api) · [开发与调试](#开发与调试)

LATTICE 把每轮问答保存为一个节点，用有向无环图（DAG）记录回答之间的依赖。你可以沿着一个问题分支讨论，也可以在另一轮把多个分支合起来，检查模型实际读到了哪些历史。

本页只配置 **LATTICE 图谱**。LabFlow 的 Planner 和 Executor 各自使用所选运行时的登录与配置。两者共用网页入口，LabFlow 的消息不会经过图谱选点或压缩。运行时登录请看[首页](../README.md)。

## 离线试跑

以下命令均从仓库根目录执行。图谱后端要求 Python 3.11 及以上，示例使用 uv 和 Python 3.13。已有环境可跳过前两行。

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e . -e ./labflow
.venv/bin/lattice demo --config config.yaml
```

`demo` 会向 SQLite 写入四轮示例问答。观察合并分支的最后一轮，`parent_ids` 列出直接依赖，`context_nodes` 列出模型实际读到的历史。演示仅接受 mock 回答模型和 `heuristic` 路由。默认 mock 每轮调用一次只读工具，返回带有 `[MOCK]` 标记的占位回答，整个过程无需模型账号。

要在网页中查看刚才的会话，先用 Node.js 和 npm 构建界面，再启动后端。

```bash
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/lattice serve --config config.yaml
```

打开 <http://127.0.0.1:8000/>，从会话列表选择 **LATTICE offline DAG demo**。网页内置的「交互示例」是另一份只读数据，不写入 SQLite。后端只在启动时检查 `frontend/dist/index.html`，首次构建完成后需重启已运行的服务。未构建前端也可以使用 [API 文档](http://127.0.0.1:8000/docs)。

只用命令行时，第一轮返回的 `conversation_id` 可以用来继续追问。

```bash
.venv/bin/lattice chat '比较图检索和向量检索。' --config config.yaml
.venv/bin/lattice chat '它们的部署成本呢？' --config config.yaml \
  --conversation-id '替换为上一轮返回的 conversation_id'
```

## 接入模型

| 运行方式 | 起始配置 | 密钥 |
| --- | --- | --- |
| 离线 mock | [config.yaml](../config.yaml) | 无需密钥 |
| OpenAI-compatible Chat Completions | [api.yaml](api.yaml) | `MODEL_API_KEY` |
| Anthropic Messages | 复制 [api.yaml](api.yaml) 后替换模型段 | `ANTHROPIC_API_KEY` |
| 本机 vLLM | [vllm.yaml](vllm.yaml) | 未开启认证时使用 `EMPTY` |

### 配置文件与 .env

命令行 `--config` 优先，其次是 `LATTICE_CONFIG`，最后使用根目录的 `config.yaml`。如希望省略 `--config`，可在根目录 `.env` 设置 `LATTICE_CONFIG=configs/api.local.yaml`。配置修改后重启服务。

从根目录启动时，进程优先使用已有的环境变量，再读根目录 `.env`，最后用所选 YAML 同目录的 `.env` 补齐缺失项。只在首次配置时复制模板，已有 `.env` 时直接编辑。

```bash
cp -n .env.example .env
chmod 600 .env
```

按需取消 [模板](../.env.example) 中对应变量的注释并替换占位值。`.env` 和 `*.local.yaml` 已加入 Git 忽略规则。真实密钥请只放在后端环境变量或本地 `.env` 中。YAML 的 `api_key_env` 填变量名。若同时设置 `api_key`，程序会优先使用字面值。

**切换模型前先检查存储路径。** `storage.database_path` 相对于 YAML 所在目录解析，三个示例都指向根目录的 `data/lattice.sqlite3`。用真实模型继续旧会话时，被选中的历史内容可能发给服务商。需要隔离时，可在 `configs/` 下的本地副本中将路径改为 `../data/experiment.sqlite3`，然后新建会话。

### OpenAI-compatible

复制模板，在 `.env` 填写 `MODEL_API_KEY`。

```bash
cp -n configs/api.yaml configs/api.local.yaml
```

在 `configs/api.local.yaml` 中修改 `models` 段，保留其余配置。填写服务商提供的模型 ID 和 API 根地址，通常以 `/v1` 结尾。适配器使用 Chat Completions，地址中无需追加 `/chat/completions`。

```yaml
models:
  answer:
    provider: openai_compatible
    model: your-model-id
    base_url: https://api.openai.com/v1
    api_key_env: MODEL_API_KEY
    max_tokens: 1024
    timeout: 60
    max_retries: 1
  selector: null
```

```bash
.venv/bin/lattice serve --config configs/api.local.yaml
```

若省略 `api_key_env`，此适配器会查找 `OPENAI_API_KEY`。不接受温度参数的模型请省略 `temperature`。特定服务的附加参数可以写入 `extra_body`。

### 原生 Anthropic

安装可选依赖，在 `.env` 填写 `ANTHROPIC_API_KEY`。

```bash
uv pip install --python .venv/bin/python -e '.[anthropic]'
cp -n configs/api.yaml configs/anthropic.local.yaml
```

将 `configs/anthropic.local.yaml` 中整个 `models` 段替换为以下内容，填写账号可用的模型 ID。使用原生服务时省略原模板的 `base_url`，此适配器也不支持 `extra_body`。

```yaml
models:
  answer:
    provider: anthropic
    model: your-anthropic-model-id
    api_key_env: ANTHROPIC_API_KEY
    max_tokens: 1024
  selector: null
```

```bash
.venv/bin/lattice serve --config configs/anthropic.local.yaml
```

### 本机 vLLM

先独立启动兼容 Chat Completions 的 vLLM 服务。示例使用 `http://127.0.0.1:8001/v1`，图谱服务使用 8000 端口。可以先查看实际提供的模型 ID，再编辑本地副本。

```bash
curl -fsS http://127.0.0.1:8001/v1/models
cp -n configs/vllm.yaml configs/vllm.local.yaml
```

将 `models.answer.model` 设为服务返回的模型 ID，按需修改 `base_url`。开启认证时删除 `api_key: EMPTY`，换为 `api_key_env: VLLM_API_KEY` 并在 `.env` 填写密钥。上面的无认证请求仅适用于未启用认证的环境。

```bash
.venv/bin/lattice serve --config configs/vllm.local.yaml
```

两个真实模型模板均关闭 `agent.enable_context_tool`。确认服务、模型、对话模板和工具解析配置都支持工具调用后再开启。关闭此工具仍能自动选择父节点。

## 上下文与版本

LangGraph 编排一轮处理，LangChain 的 `create_agent` 负责回答和工具调用。保存在 SQLite 里的图记录跨轮次的历史依赖。

```text
读取会话历史 → 选择直接父节点 → 展开祖先并分配预算 → 生成回答 → 保存节点、依赖与上下文快照
```

在网页中打开「从图中选择」可以勾选父节点。API 使用相同的三种模式。

| 界面 | `parent_mode` | 直接父节点 |
| --- | --- | --- |
| 自动判断 | `auto` | 由选择器决定，省略 `parent_ids` |
| 自动 + 指定 | `augment` | 保留指定节点，合并自动结果并去重 |
| 仅指定 | `manual` | 跳过选择器，严格使用指定集合，空数组开启独立话题 |

**选了谁？** 默认 `routing.strategy: heuristic` 按英文词和中文相邻字符的重合程度召回历史，最多取 24 个候选、3 个自动父节点。缺乏匹配时，有指代线索的追问可以回退到最近一轮。改为 `llm` 后，选择器会把问题和候选片段发给模型，可能增加调用费用。`models.selector: null` 复用回答模型，也可按 `models.answer` 的结构单独配置。选择失败或返回非法节点时回退到启发式策略，可在 `selection.fallback_reason` 查看原因。

**模型读到了什么？** 先为直接父节点分配空间，再按广度优先展开祖先并去重。默认最多考虑 32 个节点。先尝试完整问答，放不下时改用截取片段，最终按拓扑顺序发送。`context.items` 记录原文或摘录、节点 ID 和来源版本，`context.omitted_node_ids` 记录省略项。选点与摘录都是可替换的研究基线。

| 配置 | 控制范围 |
| --- | --- |
| `routing.max_input_tokens` | 选择器的独立输入预算，候选片段按预算裁剪 |
| `context.max_input_tokens` | 回答输入预算，包含系统提示、当前问题和历史 |
| `agent.context_reserve_tokens` | 启用只读 `context_manifest` 工具时预留的输入空间，每次调用前还会检查工具定义和消息 |
| `context.summary_max_chars` | 摘录的字符上限，默认 500 |
| `models.answer.max_tokens` | 回答模型的输出上限 |

输入预算按 UTF-8 字节数及消息开销保守估算，与实际计费 token 有差异。请为输入和输出合计预留足够的模型上下文窗口。

**修改上游会怎样？** 重新生成沿用原问题、节点 ID 和轮次，替换当前回答与入边，保留旧版本和出边。下游节点会标记为 `stale`，仍展示当时使用的上下文。按依赖顺序重新生成即可更新。不能将自身、下游、其他会话或已过期节点设为父节点。较晚创建但无依赖冲突的节点可以选用。打开旧版 SQLite 数据库时，后端会自动补建版本表和会话修订字段。

## HTTP API

先检查当前加载的服务商和路由策略。健康检查不调用模型。以下第二条请求会新建会话并调用当前回答模型。

```bash
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"question":"比较图检索和向量检索的适用场景。"}'
```

继续会话时，在请求体中加入返回的 `conversation_id`。下面的示例指定第一轮返回的 `id` 作为唯一直接父节点。

```json
{
  "conversation_id": "替换为会话 ID",
  "question": "它们的部署成本呢？",
  "parent_mode": "manual",
  "parent_ids": ["替换为节点 ID"]
}
```

| 方法与路径 | 用途 |
| --- | --- |
| `GET /healthz` | 查看服务状态、回答模型提供方和路由策略 |
| `POST /api/chat` | 提问，省略 `conversation_id` 时新建会话 |
| `GET /api/conversations` | 列出会话 |
| `POST /api/conversations` | 创建会话，可传 `title` 和 `instructions` |
| `GET /api/conversations/{id}/graph` | 读取完整图，边从父节点 `source` 指向子节点 `target` |
| `GET /api/conversations/{id}/turns` | 按轮次读取问答 |
| `POST /api/conversations/{id}/turns` | 在指定会话中提问，可传 `parent_mode` 和 `parent_ids` |
| `GET /api/turns/{id}` | 查看问答、依赖、上下文和运行指标 |
| `POST /api/turns/{id}/regenerate` | 重新生成并返回完整图，可传父节点设置和 `expected_revision` |
| `GET /api/turns/{id}/versions` | 按版本升序读取历史和当前问答 |

图谱接口在回答完成后一次返回 JSON。服务默认仅监听本机，图谱接口未内置身份认证，请勿直接暴露到公网。

## 开发与调试

| 现象 | 建议检查 |
| --- | --- |
| 看见 `[MOCK]` | 检查 `/healthz` 中的 `answer_provider`，确认启动命令选择了正确的 YAML |
| 启动时提示缺少凭据 | 核对 `api_key_env` 的变量名、环境变量和 `.env` 所在目录 |
| HTTP 404 | 确认会话、节点和所用 SQLite 路径。若仅首页不可用，先构建前端并重启后端 |
| HTTP 409 | 同一会话有并发更新或版本过期，刷新图谱后再提交 |
| HTTP 422 | 检查请求字段、父节点合法性、当前问题和系统提示的输入预算 |
| HTTP 502 | 检查上游地址、模型 ID、凭据、超时及工具支持 |

开发时让后端保持运行，在第二个终端执行 `npm --prefix frontend run dev`，打开 <http://127.0.0.1:5173/>。Vite 默认向本机 8000 端口转发 API 请求。若已在 YAML 中把后端端口改为 8002，可使用以下命令。

```bash
LATTICE_API_TARGET=http://127.0.0.1:8002 npm --prefix frontend run dev
```

研究选点策略可从 [routing.py](../src/lattice/routing.py) 开始，预算与压缩见 [context.py](../src/lattice/context.py)。[service.py](../src/lattice/service.py) 负责单轮编排，[models.py](../src/lattice/models.py) 负责模型适配，[storage.py](../src/lattice/storage.py) 保存会话和版本。

安装开发依赖并运行检查。若要复现 Python 3.13 下图谱后端的依赖版本，可在安装命令中追加 `-c requirements.lock`。该文件不锁定 LabFlow 和可选的 Anthropic 依赖。

```bash
uv pip install --python .venv/bin/python -e '.[dev]' -e ./labflow
.venv/bin/pytest tests
.venv/bin/ruff check src tests
npm --prefix frontend test
npm --prefix frontend run build
```

浏览器测试使用临时数据库和离线模型，会自行启动 8021 端口的后端与 4173 端口的前端。请先确保这两个端口空闲。已安装兼容浏览器时，可设置 `LATTICE_CHROMIUM_PATH` 指向其可执行文件并跳过第一行。

```bash
frontend/node_modules/.bin/playwright install chromium --only-shell
npm --prefix frontend run test:e2e
```
