<div align="center">

<img src="frontend/public/favicon.svg" width="56" alt="">

# LATTICE × LabFlow

**从一个研究问题出发，沿着证据回到每一次决策。**

[快速开始](#快速开始)　·　[账号与密钥](#账号与密钥)　·　[环境变量](#环境变量)　·　[第一次实验](#第一次实验)　·　[对话图谱](#对话图谱)　·　[常见问题](#常见问题)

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

在**运行后端的机器**上配置凭证。只换浏览器时无需重复配置。换到另一台机器运行后端时，`git pull` 不会带上密钥、登录状态或环境变量。

**用 Gemini 规划、Codex 执行**，依次完成 [Codex 登录](#codex) → [保存 Gemini API Key](#gemini) → [设置环境变量并检查启动器](#环境变量)。这个组合无需 Anthropic 账号或 `ANTHROPIC_API_KEY`。只想用 Codex 时，两端都选 Codex 即可。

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

LabFlow 用 [Claude Code](https://code.claude.com/docs/en/quickstart) 管理会话和工具，由内置启动器将模型请求送到 Gemini API。先安装客户端，已安装时只需检查版本。

```bash
curl -fsSL https://claude.ai/install.sh | bash
export PATH="$HOME/.local/bin:$PATH"
claude --version
```

登录 [Google AI Studio](https://aistudio.google.com/apikey) 创建 [Gemini API Key](https://ai.google.dev/gemini-api/docs/api-key)。复制下面整段到 Bash，出现提示后再粘贴密钥并回车。输入时屏幕不会显示密钥。

```bash
(
  umask 077
  dir="$HOME/.config/claude-gemini"
  mkdir -p "$dir" || exit 1
  read -rsp 'Gemini API Key > ' key || exit 1
  echo
  test -n "$key" || exit 1
  tmp=$(mktemp "$dir/key.XXXXXX") || exit 1
  printf '%s\n' "$key" > "$tmp" && mv "$tmp" "$dir/gemini-api-key"
)
```

内置启动器从 `~/.config/claude-gemini/gemini-api-key` 读取密钥。该文件只放一行密钥，权限为 `600`。重复执行上面的命令可替换旧密钥。仅设置 `GEMINI_API_KEY` 或 `GOOGLE_API_KEY` 不会配置这个启动器。保存后直接前往[环境变量](#环境变量)。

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

## 环境变量

以下示例使用内置 Gemini 启动器和 PATH 中的 `claude`、`codex`。在仓库根目录、**准备启动服务的同一个 Bash 终端**执行。第一行只清除当前终端里的自定义启动器路径，保留你原有的 Claude Code 配置文件。

```bash
unset LABFLOW_CLAUDE_GEMINI LABFLOW_CLAUDE LABFLOW_CODEX
export LABFLOW_PLANNER=claude-gemini
export LABFLOW_EXECUTOR=codex

.venv/bin/labflow doctor
codex login status
```

确认 `doctor` 的 Planner 路径以 **`.venv/bin/labflow-gemini`** 结尾，两端均显示「可用」，再[启动工作台](#第一次实验)。`doctor` 只检查本机配置，无法验证 API 密钥是否有效或剩余额度。

```text
Planner  Gemini · …/.venv/bin/labflow-gemini · 可用
Executor  Codex · codex · 可用
```

> [!IMPORTANT]
> 未指定 `LABFLOW_PLANNER` 时，有 Gemini 密钥文件就默认选 Gemini，缺少该文件时默认选 Claude Code。网页会优先沿用当前项目保存的选择，已有对话保留原 Planner。发送前确认绿色卡片显示 Gemini，紫色卡片显示 Codex。

| 设置 | 何时使用 |
| --- | --- |
| `LABFLOW_PLANNER` | 指定终端和网页新项目的默认 Planner。终端聊天时 `--planner` 优先，网页启动命令 `labflow ui --planner ...` 不会更改网页默认值。 |
| `LABFLOW_EXECUTOR` | 指定终端默认 Executor，可用 `--executor` 覆盖。网页在紫色卡片上选择。 |
| `LABFLOW_PLANNER_MODEL`、`LABFLOW_EXECUTOR_MODEL` | 指定终端两端的模型，例如 `export LABFLOW_PLANNER_MODEL=gemini-4-carbon`。内置 Gemini 默认用 `gemini-4-hydrogen`。 |
| `LABFLOW_PLANNER_EFFORT`、`LABFLOW_EXECUTOR_EFFORT` | 指定终端推理强度，例如 `export LABFLOW_PLANNER_EFFORT=high`。网页的模型与强度在各自卡片上设置。 |
| `LABFLOW_CLAUDE_GEMINI` | 设置后优先使用指定的外部启动器。留空且有密钥文件时使用内置版。缺少密钥文件时可能找到 PATH 中的旧 `claude-gemini`。 |
| `LABFLOW_CLAUDE`、`LABFLOW_CODEX` | 仅在需要指定客户端可执行文件路径时设置。 |
| `HTTPS_PROXY` | 需要代理时填实际代理地址。未设置 `HTTPS_PROXY` 或 `ALL_PROXY`（含小写）时，内置 Gemini 和 Codex 均可从 `~/.config/claude-gemini/proxy-port` 读取本机 HTTP 代理端口。 |

**Gemini 能回答，Codex 派工却超时？** 在启动网页服务的机器上运行 `labflow doctor` 查看代理来源。如果已给 Gemini 配置 `proxy-port`，从 0.5.1 起 Codex 也会自动使用该端口。端口文件只填本机 HTTP 代理的数字端口，无需重复配置或重新登录。详见[网络连接](labflow/README.md#网络连接)。

**配置生效范围**　`export` 只影响当前终端及其后续启动的进程。长期使用时可把上面两行 `export` 放进 `~/.bashrc`。修改后在同一终端重启服务。

- 独立的 `labflow` 和 `labflow ui` 不会自动加载仓库的 `.env`。
- 集成入口 `lattice serve` 会加载 `.env` 并保留终端已有的变量。用内置 Gemini 时，也要检查 `.env` 里是否还有旧的 `LABFLOW_CLAUDE_GEMINI` 路径。
- [对话图谱](#对话图谱)使用的 `MODEL_API_KEY` 与 LabFlow 的 Gemini 密钥分别配置。

**从旧版升级**　`git pull` 后按[快速开始](#快速开始)重新执行可编辑安装和前端构建，重启服务。使用 `.venv/bin/labflow` 可避免调用全局旧版本。从 0.4.1 起，内置启动器隔离 Claude Code 的用户、项目和本地路由设置，首次调用时由 uv 下载 LiteLLM。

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

**选择派工权限。** 在输入框下方点盾牌图标，或打开左侧 **工作流设置**。已有对话可以在两次发送之间调整。

| 权限 | Planner 可以做什么 |
| --- | --- |
| **自动派工**（默认） | 直接派工、答疑和要求补交，沿用升级前的行为。 |
| **每次确认** | 启动 Executor、回复它的问题或要求补交前，先展示任务，等你选「允许一次」或「拒绝」。拒绝后本轮停止派工。 |
| **仅讨论** | 查阅项目和实验记录。关闭派工、复核和研究决策写入，不需要配置 Executor。 |

这里控制的是派工。允许一次任务后，Executor 在原有权限范围内工作，网页不会逐条审批 Shell 命令。Codex 使用工作区写入沙箱，Claude Code 和 Gemini 执行端只读写项目文件。

**先讨论。** 选「仅讨论」，把这句话发给 Planner。

> 读一下 LAB_NOTES.md。假设一次漏检的成本是一次误报的三倍，阈值 0.8 还值得用吗？先讨论，不运行实验。

**再派工。** 切到「每次确认」，选 Codex 做 Executor，明确数据、验收标准和允许修改的范围。

> 现在请交给执行端复算。保持数据划分，只在验证集选阈值。给出两档测试集的混淆矩阵、代价和复现命令。把结果写到新的目录，保留原文件。你检查完再告诉我结论。

按这个代价定义，基线总成本是 `3`，候选总成本是 `4`。即使误报更少，候选也更贵。点右上角 **运行记录** 可以对照执行报告、证据和产物。

**边看边调整。** 网页按 Planner 和 Executor 分段显示公开回复。Executor 的「中间输出 · 未验收」会先出现，之后 Planner 再复核。需要改变方向时，在运行中的输入框写下新要求，按 Enter 或点 **追加引导**。

> 先只报告两档混淆矩阵，暂缓下一组实验。

引导发给 Planner。正在排队时，页面会显示待转交的文字。支持中途接收的运行时会在当前会话处理，其他情况等本轮成功结束后自动续发。引导不会撤销已经派出的命令。要立即中断，请点 **停止本轮**。更多细节见[实时输出与追加引导](labflow/README.md#实时输出与追加引导)。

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
