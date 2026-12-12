<div align="center">

<img src="frontend/public/favicon.svg" width="56" alt="">

# LATTICE × LabFlow

**从一个研究问题出发，沿着证据回到每一次决策。**

[快速开始](#快速开始)　·　[账号与密钥](#账号与密钥)　·　[第一次实验](#第一次实验)　·　[对话图谱](#对话图谱)　·　[常见问题](#常见问题)

<img src="assets/readme/labflow.png" alt="LabFlow 工作台，Gemini 4 Carbon 负责规划，Codex 负责执行" width="100%">

</div>

**如果提高分类阈值能减少误报，我们愿意为此漏掉多少个阳性样本？** 这个仓库里的小实验可以让你从讨论假设开始，跑完对照，再带着计数和复现命令回来做决定。

| 工作区 | 适合做什么 | 上下文由谁管理 |
| --- | --- | --- |
| **LabFlow** | 和 Planner 讨论方案，交给 Executor 写代码、做实验，Planner 复核和追问 | 各自的原生运行时 |
| **LATTICE 对话图谱** | 分叉讨论，合并多条思路，查看一轮回答实际引用的历史 | 图谱的父节点、路由和上下文预算 |

两者共用左侧切换入口。LabFlow 也能独立运行，研究对话无需经过图谱选点或压缩。

## 快速开始

以下命令使用 Linux、macOS 或 WSL 的 Bash。先安装 [Git](https://git-scm.com/downloads) 和 [Node.js](https://nodejs.org/en/download) 22（含 npm）。Python 由 [uv](https://docs.astral.sh/uv/getting-started/installation/) 准备。仅用终端时可跳过 Node.js 和前端构建。

**1 · 准备环境**

```bash
# 已有 uv 可跳过前两行
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

git clone https://github.com/bw-wang19/LATTICE.git
cd LATTICE
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e . -e ./labflow
(cd frontend && npm ci && npm run build)
```

**2 · 跑一次不消耗模型额度的实验**

```bash
.venv/bin/labflow demo
```

命令在临时目录模拟两个角色，使用真实的本地 MCP 通信和 Python 脚本。验证集选出阈值 `0.8`，再用测试集计算代价。

| 测试集 | 真阳性 | 误报 | 漏检 | 召回率 |
| --- | ---: | ---: | ---: | ---: |
| 基线阈值 0.5 | 4 | 3 | 0 | 100% |
| 候选阈值 0.8 | 3 | 1 | 1 | 75% |

少了两次误报，多了一次漏检。[查看数据、脚本和实验记录](labflow/examples/threshold-check/)

**3 · 打开工作台**

```bash
.venv/bin/lattice serve --config config.yaml --labflow-project labflow/examples/threshold-check
```

访问 [LabFlow](http://127.0.0.1:8000/#labflow)，点左下角 **离线实验示例**。切到 [对话图谱](http://127.0.0.1:8000/) 可探索内置分支示例。按 `Ctrl+C` 停止服务。

> [!NOTE]
> 图谱默认使用模拟模型。LabFlow 的普通「发送」会调用你选中的本机运行时，可能产生费用。先完成下面所需的账号配置，再重启服务。

## 账号与密钥

在**运行后端的机器**上安装并登录。只需要配置想用的两端，同一个运行时也能兼任两种角色。只装 Codex 就可以开始。

| 网页选项 | CLI 名称 | 怎样授权 | 作为 Executor 时 |
| --- | --- | --- | --- |
| Codex | `codex` | ChatGPT 账号或 OpenAI API Key | 工作区沙箱内读写、运行命令和实验 |
| Claude Code | `claude` | Claude Code 本机登录 | 查阅和编辑文件 |
| Claude Code · API | `claude-api` | `ANTHROPIC_API_KEY` | 受限文件操作 |
| Gemini | `claude-gemini` | Claude Code 客户端 + Google AI Studio API Key | 查阅和编辑文件 |

### Codex

安装 [Codex CLI](https://developers.openai.com/codex/cli/)，用浏览器完成 ChatGPT 授权。远程主机可以把第二行换成 `codex login --device-auth`。详见[登录方式](https://developers.openai.com/codex/auth/)。

```bash
npm install -g @openai/codex
codex login
codex login status
```

<details>
<summary>改用 OpenAI API Key</summary>

在 [OpenAI 平台](https://platform.openai.com/api-keys) 创建密钥。下面的命令会改变本机 Codex 的登录方式，API 用量单独计费。

```bash
read -rsp 'OpenAI API Key > ' key
echo
printf '%s' "$key" | codex login --with-api-key
unset key
codex login status
```

</details>

### Gemini

**网页中的 Gemini 走 Gemini API。** 安装 [Claude Code 客户端](https://code.claude.com/docs/en/quickstart)，然后用 Google 账号进入 [Google AI Studio](https://aistudio.google.com/apikey) 创建 [Gemini API Key](https://ai.google.dev/gemini-api/docs/api-key)。这条路径无需登录 Anthropic。

```bash
curl -fsSL https://claude.ai/install.sh | bash
export PATH="$HOME/.local/bin:$PATH"
claude --version

(
  umask 077
  dir="$HOME/.config/claude-gemini"
  mkdir -p "$dir" || exit 1
  read -rsp 'Gemini API Key > ' key
  echo
  test -n "$key" || exit 1
  tmp=$(mktemp "$dir/key.XXXXXX") || exit 1
  printf '%s\n' "$key" > "$tmp" && mv "$tmp" "$dir/gemini-api-key"
)

.venv/bin/labflow doctor --planner claude-gemini --executor codex
```

重复运行括号内的命令可替换旧密钥。检测到密钥文件后，新项目会优先选择 Gemini，默认模型为 `gemini-4-hydrogen`。已有对话保留原来的 Planner。你可以用 `LABFLOW_PLANNER` 指定其他默认运行时。

内置 Gemini 启动器只为本次调用配置回环网关，隔离 Claude Code 的用户、项目和本地设置，避免它们覆盖 Gemini 的地址、认证或模型。它保留原生对话历史和显式传入的 LabFlow 工具。缺少配置时请先修复启动器，工作台不会将已选的 Gemini 自动替换为其他运行时。

LabFlow 自带 `labflow-gemini` 启动器。首次调用由 uv 下载固定版本的 LiteLLM，随后通过回环地址为本次调用转换协议。`doctor` 检查本机依赖和配置，不验证上游可用额度。

<details>
<summary>我有 Google 个人订阅，怎样直接用 Google 账号登录？</summary>

Google 已将个人用户的终端入口[迁移到 Antigravity CLI](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/)。如果要单独使用它，按照 [Google 的安装说明](https://antigravity.google/docs/getting-started/?tab=cli) 启动后选 **Sign in with Google**，按提示在浏览器授权。

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
agy
```

这份登录只供 Google 自己的客户端使用。当前 LabFlow 的 Gemini 入口需要上面的 AI Studio 密钥，费用和配额取决于对应 API 项目。请勿将 `agy` 直接设为 `LABFLOW_CLAUDE_GEMINI`，两者的命令与消息格式不同。

</details>

### Claude Code

需要直接使用 Claude 模型时，安装上面的 Claude Code 客户端，再任选一种[认证方式](https://code.claude.com/docs/en/authentication)。

```bash
# 账号登录，网页选 Claude Code
claude auth login
claude auth status
```

```bash
# 或在将要运行服务的终端设置 API Key，网页选 Claude Code · API
read -rsp 'Anthropic API Key > ' ANTHROPIC_API_KEY
echo
export ANTHROPIC_API_KEY
.venv/bin/labflow doctor --planner claude-api --executor codex
```

[Anthropic Console](https://platform.claude.com/settings/keys) 可创建 API Key。账号模式和 API 模式建议分开用不同的终端环境，避免环境变量覆盖登录选择。

## 第一次实验

回到仓库根目录，在刚才配置好凭证的终端重启工作台。只想用 LabFlow 时可单独启动，访问 [本机 8077](http://127.0.0.1:8077/)。

```bash
.venv/bin/labflow ui -C labflow/examples/threshold-check
```

**选择搭档。** 点绿色 Planner 或紫色 Executor，分别指定运行时、模型和推理强度。模型菜单提供本地候选，也可以手填模型 ID。实际可用性取决于账号。新对话可用中间的双向箭头互换角色。

<details>
<summary>查看模型与推理强度菜单</summary>

![Planner 已选择 Gemini 4 Carbon，推理强度为高](assets/readme/roles.png)

</details>

**先讨论。** 可以把这句话发给 Planner。

> 读一下 LAB_NOTES.md。假设一次漏检的成本是一次误报的三倍，阈值 0.8 还值得用吗？先讨论，不运行实验。

**再派工。** 选 Codex 做 Executor，明确数据、验收标准和允许修改的范围。

> 现在请交给执行端复算。保持数据划分，只在验证集选阈值。给出两档测试集的混淆矩阵、代价和复现命令。把结果写到新的目录，保留原文件。你检查完再告诉我结论。

按这个代价定义，基线总成本是 `3`，候选总成本是 `4`。即使误报更少，候选也更贵。点右上角 **运行记录** 可以对照执行报告、证据和产物。

| 看到的控件 | 实际含义 |
| --- | --- |
| **3 轮 · 60 分钟** | 一次派工的总预算。首次执行、整批答疑后继续、补交各占一轮。等待 Planner 也计时，验收和停止不占轮次。平时聊天可以超过三轮。 |
| **原生问答** | 通过 Codex app-server 接收执行中的选项题。Planner 处理常规问题，关键决策再交给你。关闭后由执行报告提出问题。 |
| **本轮状态** | 显示当前角色、模型、推理强度、阶段和从发送起的耗时。未知配置标为运行时默认。收到重试事件时显示状态码和重试次数。 |
| **新建对话** | 原对话可继续运行。不同对话可同时讨论，同一项目同时只允许一个执行任务写入。同一 Planner 可随时在两条消息之间更换模型和强度。切换 Planner 运行时需新开对话。 |
| **AMADEUS** | 切换 14 张角色插画或原版网格，仅改变本地展示。 |

### 更喜欢终端

```bash
PROJECT="$PWD/labflow/examples/threshold-check"

# 两端都用 Codex
.venv/bin/labflow -C "$PROJECT" --planner codex --executor codex

# 或用 Gemini 讨论、Codex 执行，启用原生选项题
.venv/bin/labflow -C "$PROJECT" \
  --planner claude-gemini --planner-model gemini-4-carbon --planner-effort high \
  --executor codex --executor-effort medium --transport app-server
```

终端默认用 `exec` 收取结构化报告。想在派工和复核前手动确认，可加 `--confirm`。查看 [LabFlow 手册](labflow/README.md) 了解独立安装、迁移、个人偏好、多项目挂载和记录导出。

## 对话图谱

![LATTICE 内置示例，左侧展示问题分支与合流，右侧检查实际上下文](assets/readme/graph.png)

在一条分支评估误报，在另一条分支讨论漏检，再指定两个父节点，比较不同代价假设下的选择。点「上下文检查」查看这次模型实际读到了哪些节点。重新生成上游回答时，可以检查受影响的下游版本。

图谱默认离线运行。要接入模型 API，复制模板，修改 `models.answer.model` 和 `base_url`，在启动服务的终端设置 `api_key_env` 指定的变量。

```bash
cp -n configs/api.yaml configs/api.local.yaml
# 编辑 configs/api.local.yaml 后运行
read -rsp 'Model API Key > ' MODEL_API_KEY
echo
export MODEL_API_KEY
.venv/bin/lattice serve --config configs/api.local.yaml --labflow-project labflow/examples/threshold-check
```

| OpenAI 兼容端点 | `base_url` | `model` |
| --- | --- | --- |
| [OpenAI](https://platform.openai.com/docs/models) | `https://api.openai.com/v1` | 账号可用的 Chat Completions 模型 ID |
| [Gemini](https://ai.google.dev/gemini-api/docs/openai) | `https://generativelanguage.googleapis.com/v1beta/openai/` | 项目可用的 Gemini 模型 ID |

图谱使用独立的 API 配置。更多示例见 [OpenAI 兼容接口、Anthropic、vLLM 与上下文配置](configs/README.md)。

## 常见问题

**服务器上怎么打开网页？** 在服务器上运行 `labflow ui`，在自己的电脑上运行 `ssh -N -L 8077:127.0.0.1:8077 user@host`，然后访问本机 8077。集成入口将两个端口都换成 8000。

**第二轮失败还能继续吗？** 网页用保存的原生会话 ID 续聊。正文里的 `--resume` 只会作为文字发送。先查「运行记录」，避免重复派工，再点「放回输入框」修改后发送。若原生会话已失效，可新建对话并要求 Planner 从项目记录和产物恢复。

**怎样换成自己的课题？** 将 `-C` 或 `--labflow-project` 后的路径换成已有的课题目录。记录按项目绝对路径保存在 `~/.local/state/labflow/` 下。终端和网页使用同一状态目录时可共享执行记录。另有[文献与实验证据模板](labflow/examples/literature/README.md)可直接起步。

> [!IMPORTANT]
> 工作台面向可信的单用户环境，未提供多用户身份认证。保持本机监听，不要暴露到公网。网页默认允许 Planner 调用四个 LabFlow 工具，包括派工。仅挂载可信项目，先备份重要文件。密钥请留在服务端，避免放进聊天、截图或仓库。

## 开发与测试

在仓库根目录执行，假定已完成快速开始。

```bash
uv pip install --python .venv/bin/python -e '.[dev]' -e ./labflow
.venv/bin/python -m pytest -q
(cd labflow && uv sync --frozen --python 3.13 && uv run --frozen pytest -q)
(cd frontend && npm test && npx playwright install chromium --only-shell && npm run test:e2e)
```

前端修改后重新运行 `npm --prefix frontend run build` 并重启服务。图谱接口和开发调试见[图谱指南](configs/README.md)，独立网页打包见[LabFlow 手册](labflow/README.md)。
