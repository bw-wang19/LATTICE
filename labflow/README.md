# LabFlow 0.6.0

[从零安装与账号配置](../README.md#账号与密钥) · [运行时](#选择运行时和凭证) · [网页](#两种网页入口) · [派工与复核](#派工答疑与验收) · [迁移与开发](#记录迁移与开发)

LabFlow 把科研讨论和执行分成两个角色。你和 **Planner（规划端）** 讨论假设、决定实验范围、核对证据。你授权后，Planner 把任务交给 **Executor（执行端）**，处理执行中的问题，检查结果并按需要求补交。

两个角色可以分别选运行时和模型。检测到 Gemini 密钥文件时默认由 Gemini 规划，否则由 Claude Code 规划。默认执行端是 Codex，也可以让 Codex 规划、Claude Code 编辑文件，或两端使用同一运行时。**需要运行命令、测试或训练时，执行端选 Codex。**

## 从终端开始

独立 CLI 需要 Python 3.10 及以上。在仓库的 `labflow/` 子目录运行以下命令。可编辑安装会沿用当前源码，也方便独立网页找到前端构建产物。

```bash
uv tool install --editable .
labflow demo
labflow doctor
```

`demo` 在临时目录用模拟两端、真实本地 MCP 和 Python 验证一组阈值对照，无需模型账号。`doctor` 检查所选启动器是否存在、API 模式是否设置了密钥。登录和模型额度要在各自运行时确认。

直接运行 `labflow` 会在当前目录打开规划端的原生交互界面。`-C` 指定已有的可信课题目录，也支持没有 Git 的目录。以下示例从 `labflow/` 运行，每次任选一条。

```bash
labflow -C examples/threshold-check
labflow --planner codex --executor claude -C examples/threshold-check
labflow --planner claude-gemini --executor codex --transport app-server -C examples/threshold-check
```

可以先说“读一下 LAB_NOTES.md。提高阈值少了几次误报，又多了几次漏检？只讨论，先别跑。”选择 Codex 执行后再说“保持数据划分，复算两档阈值，给出完整计数和复现命令。把结果放在新目录，保留原文件。”

## 选择运行时和凭证

下列四个选项都可用于 `--planner` 和 `--executor`。网页也从这四项中选择。启动器和凭证都配置在运行服务的机器上。

| 选项 | 实际启动方式 | 用作执行端时 |
| --- | --- | --- |
| `codex` | `codex`，使用本机 Codex CLI 配置和登录 | 在工作区沙箱内读写文件、运行命令和实验 |
| `claude` | `claude`，使用本机 Claude Code 配置 | 仅检查、编辑项目文件 |
| `claude-api` | Claude Code 加 `--bare`，从启动进程的环境读取 `ANTHROPIC_API_KEY`，可指定 `ANTHROPIC_BASE_URL` | 仅文件操作，可用工具受 `--bare` 限制 |
| `claude-gemini` | 内置 `labflow-gemini` 通过 Claude Code 和本地 LiteLLM 接入 Gemini API | 仅检查、编辑项目文件 |

本机 Claude Code 2.1.346 在 `claude-api` 规划模式下提供 Read 和四个 LabFlow 工具，未开放内置的网页搜索。三种 Claude Code 执行方式都要求 CLI 支持 `--restricted` 和结构化输出，均不开放 Shell 或 MCP。

### Gemini 适配器

按[账号与密钥](../README.md#gemini)安装 Claude Code 和 uv，用权限为 `600` 的普通文件 `~/.config/claude-gemini/gemini-api-key` 保存 AI Studio 密钥。启动器按次在本机临时端口拉起 LiteLLM，首次使用需要下载依赖。代理配置见[网络连接](#网络连接)。网关退出后释放端口。内置启动器只在本轮加载临时路由设置，排除 Claude Code 的 user、project 和 local 设置来源。模型与网关地址在启动时显式指定，原生历史和 LabFlow MCP 仍然可用。默认模型为 `gemini-4-hydrogen`。Google 客户端的账号登录和这个 API 入口相互独立。

显式指定的 `LABFLOW_CLAUDE_GEMINI` 优先。已有密钥文件时自动用内置适配器，否则也可沿用 PATH 中的 `claude-gemini`。外部启动器需要转发 Claude Code 参数和消息，实际模型和推理强度支持由它决定。

### 覆盖默认设置

- 用 `LABFLOW_CODEX`、`LABFLOW_CLAUDE`、`LABFLOW_CLAUDE_GEMINI` 指定对应可执行文件。终端还支持 `--codex` 指定 Codex 路径，`--planner` 也接受自备的 Claude Code 兼容启动器路径。
- 终端用 `--planner-model` 和 `--executor-model` 分别指定模型，兼容旧参数 `--model` 和 `--codex-model`。留空时沿用运行时默认模型。推理强度用 `--planner-effort` 与 `--executor-effort`，或对应的 `LABFLOW_PLANNER_EFFORT` 与 `LABFLOW_EXECUTOR_EFFORT`。终端默认值可用 `LABFLOW_PLANNER`、`LABFLOW_EXECUTOR`、`LABFLOW_PLANNER_MODEL`、`LABFLOW_EXECUTOR_MODEL` 调整，Codex 执行端也兼容 `LABFLOW_CODEX_MODEL`。
- 将凭证放在对应 CLI 的登录配置或启动进程的环境中。网页无需填写密钥。聊天、任务和项目记录可能持久保存，请勿粘贴密钥。个人研究偏好可写入 `~/.config/labflow/planner.md`（支持 `XDG_CONFIG_HOME`），内容会进入 Planner 提示词。

### 网络连接

内置 Gemini 网关和 Codex（Planner、Executor 的 app-server 和 exec）优先使用启动进程里的 `HTTPS_PROXY` 或 `ALL_PROXY`，也支持小写形式。都未设置时，LabFlow 尝试从 `~/.config/claude-gemini/proxy-port` 读取本机 HTTP 代理端口。只用 Codex 时无需 Gemini 密钥。没有端口文件时保留原来的网络设置。设置代理后，本机回环连接会绕过代理。

在启动工作台的终端运行 `labflow doctor`，查看代理来源。它会检查端口文件配置的本机代理是否在监听，不会输出代理凭据。若提示网络超时，请先检查代理服务和当前终端的环境变量。只有明确的认证错误才需要检查 `codex login status`。每次派工都会重新读取端口文件，修改启动环境变量则要重启网页服务。

## 两种网页入口

两种入口共用 `frontend/dist`。先在 **LATTICE 仓库根目录** 用 Node.js 和 npm 构建前端，前端更新后重新构建并重启服务。只用终端可跳过这一步。

```bash
cd frontend
npm ci
npm run build
cd ..
```

### 独立启动一个项目

如果已在 `labflow/` 做过可编辑安装，从 LATTICE 根目录执行以下命令。

```bash
labflow ui -C labflow/examples/threshold-check
```

打开 <http://127.0.0.1:8077/>，服务会进入 `#labflow` 页面。端口可用 `--port` 修改。独立入口无需启动 LATTICE 后端。

构建好前端后，在 `labflow/` 下运行 `python build_ui.py` 可生成包含网页的 wheel，安装后即可直接运行 `labflow ui`。若选择普通 `uv build --wheel` 或普通非可编辑安装，另行准备构建好的 `dist` 目录并用 `--frontend` 指定。以下命令仍从仓库根目录运行。

```bash
labflow ui -C labflow/examples/threshold-check --frontend frontend/dist
```

### 在 LATTICE 中打开多个项目

在 **LATTICE 仓库根目录** 将两个包安装到同一个 Python 3.11 及以上环境。若还没有 `.venv`，先运行 `uv venv --python 3.11 .venv`。

```bash
uv pip install --python .venv/bin/python -e . -e ./labflow
.venv/bin/lattice serve --labflow-project labflow/examples/threshold-check \
  --labflow-project labflow/examples/literature
```

使用仓库默认配置时，打开 <http://127.0.0.1:8000/#labflow>。每个 `--labflow-project` 注册一个可信目录，可只传一项，也可重复指定。浏览器只能选择服务端已注册的项目。启用 LabFlow 时服务仅支持本机监听地址。

### 阅读长对话

左栏保留项目、对话列表和新建入口。聊天区用浅蓝色标记你的提问，薄荷绿标记 Planner，紫色标记 Executor。左边的刻度与消息一一对应。悬停可预览原问题和回复摘要，点击跳到原文。键盘聚焦后用 ↑ / ↓ 或 Home / End 选择，按 Enter 跳转。翻阅旧消息时，流式输出会继续更新，滚回底部后恢复跟随。

新建页选择的角色会延续到聊天页，世界线变动率显示在右下角。空间不足时自动收起装饰，优先保证正文可读。

每轮按北京时间显示开始时间，并按角色和模型列出 token 用量。悬停在用量上查看输入和输出，左栏分别汇总该对话的 Planner 和 Executor。统计以运行时返回的计数为准，缓存和推理用量只计一次。Token 数不等同于账单金额。

- **未调用** 表示该轮没有调用这个角色。
- **未上报** 或 **本轮用量未记录** 表示没有可靠数据。旧对话仅显示已有的时间和用量。
- **≥** 表示部分调用缺少计数，显示值为已知下限。

### 首页展示角色

在「新建对话」首页点角色名或插画，可以切换 14 张静态插画，也可以选「原版曲面」恢复 LATTICE 网格。按 Esc 关闭选择器。

冈部伦太郎和凤凰院凶真各有一张插画，共用 Labmem 001。牧濑红莉栖为 Labmem 004。默认展示穿白大褂、闭眼微微低头的 AMADEUS。旧版红色数字侧影的选择会自动沿用。AMADEUS 和金属乌帕只显示名字。

浏览器按站点保存外观偏好，同一站点下的项目共用。插画随前端打包，选择时无需访问外部服务或调用模型。展示角色和辉光管数字只用于装饰，不改变运行时、提示词或对话历史。

### 网页如何续聊

- 第一次使用可点“离线实验示例”查看合成对照结果。正常发送消息会调用所选运行时，即使 LATTICE 对话图谱仍使用默认的模拟模型，也可能产生费用。
- 点击薄荷绿色的 Planner 或淡紫色的 Executor 节点，分别选择运行时、模型和推理强度。支持下拉候选和自定义模型 ID。新建对话时可点中间的双向箭头，连同模型一起交换。点输入框下方的建议只会填入草稿。
- **在两条消息之间可直接切换 Planner 模型和推理强度。** 下一轮将沿用当前原生会话。切换 Planner 运行时需要新建对话。同一对话也可在下一轮切换 Executor 或其模型。更换执行运行时后，引用上一轮的 `run_id` 和产物发起新任务，原执行端会话无法跨运行时续接。
- LabFlow Web 在本地保存自己的消息历史。续聊时，后端用原生会话 ID 恢复 Planner，只向它提交当前消息。上下文由对应 CLI 管理，网页不会重发整段聊天，也不使用 LATTICE 的对话 DAG、上下文压缩或模型路由。原生会话失效时，可新建对话并让 Planner 查项目记录。
- 运行中可切换或新建对话，原对话继续运行。每个对话同一时间运行一个 Planner，可在运行中追加引导。进度区显示角色、模型、推理强度、当前阶段与本轮耗时。失败时可将问题放回输入框，检查后自行提交。停止本轮或中断服务后，已完成的文件改动会保留。再次派工前先检查执行记录和产物。
- 回复支持行内 `$…$`、独立 `$$…$$`、`\(…\)` 和 `\[…\]` 数学公式，代码块和行内代码保留原文。

### 实时输出与追加引导

网页会按时间顺序显示两端的公开文本。Executor 的中间结果直接送往浏览器，标注「中间输出 · 未验收」。结构化报告按摘要、证据、产物、阻碍和问题展示。报告校验和 Planner 验收仍照常进行。网页不会把原始工具参数、内部推理或运行时错误日志当成回复展示。公开回复可能包含项目内容，会随对话保存在本机。

输入新要求后按 **Enter** 或点击 **追加引导**，用 **Shift + Enter** 换行。队列按对话隔离，最多等待 10 条。切换页面再回来可以继续查看。引导只交给 Planner，已经开始的 Executor 任务不会因此自动停止或回滚。

| Planner 启动方式 | 运行中如何处理引导 |
| --- | --- |
| 内置 Codex | 通过 app-server 的 `turn/steer` 送入当前轮次。 |
| 内置 Claude Code、Claude Code · API 和 Gemini | 通过 Claude Code 的双向 `stream-json` 输入发送，等运行时回传确认。模型可能在下一次请求时才处理。 |
| 通过 `LABFLOW_CODEX`、`LABFLOW_CLAUDE` 或 `LABFLOW_CLAUDE_GEMINI` 自定义对应启动器 | 保留单次标准输入方式，未送达的引导在本轮成功后按顺序续发。Codex exec 按完整消息更新。 |

「引导已排队」表示等待转交。原生运行时确认接收后，引导会出现在消息流中。未确认的内容在本轮成功后续发，可能产生额外模型用量。停止或出错时不会自动重试，可点「放回输入框」。需要立即中断任务时，使用「停止本轮」。

浏览器使用同源 NDJSON 流，断开或长时间无响应时退回进度轮询。执行端通过本轮私有目录里的 Unix 套接字传送文本和审批请求。使用 Linux、macOS 或 WSL 启动网页服务。Codex 默认的原生问答使用 app-server 增量输出，关掉后使用 exec，按 CLI 返回的消息更新。

## 派工、答疑与验收

LabFlow 为本次 Planner 会话加载本地 stdio MCP。Planner 用 `history` 回顾记录，用 `checkpoint` 保存已决定的方向，用 `delegate` 派工，用 `review` 答疑、要求补交、验收或停止并交给你决定。报告中标记 `requires_user` 的问题需要本人决定。

默认每项任务 **最多 3 轮，合计 60 分钟**。首次派工、一次整批答疑、一次补交各占一轮，验收和停止不占轮次。等待 Planner 答复也计时。终端可用 `--rounds 5 --minutes 240` 调整，也支持 `LABFLOW_ROUNDS` 和 `LABFLOW_MINUTES`。两端按各自服务计费，限制时间和轮次无法限制总费用。

终端默认使用 `--transport exec`，执行端在结构化报告中提出问题。Codex 执行端还可用 `--transport app-server` 接收执行中的原生选项题，需兼容的 CLI 和模型。网页默认对 Codex 开启原生问答，终端可设置 `LABFLOW_TRANSPORT`。原生答疑沿用本轮编号，报告式答疑和补交会生成新 `run_id`，并用 `resume_run` 关联前一轮。

网页在输入框下方的盾牌按钮和「工作流设置」提供三种权限。两次发送之间可调整，进行中的任务沿用启动时的选择。

- **自动派工** 为默认值。Planner 可直接使用四个 LabFlow 工具。升级前的会话默认沿用这一行为。
- **每次确认** 在派工、回答执行端问题和要求补交时等待你批准一次。拒绝后本轮不再派工。记录决策、接受报告和交给你拍板无需额外批准。批准的是本次任务，执行端内部的每条命令仍由其运行时和沙箱控制。等待确认不会暂停已有的任务倒计时。
- **仅讨论** 只开放 LabFlow 的 `history`，可以查阅项目与已有记录。此模式不启动 Executor，也不要求它已安装或登录。网页仍保存聊天历史。

终端使用 `labflow --confirm` 让规划端按自身规则确认。Claude Code 规划端只接入 LabFlow MCP。Codex 规划端使用只读沙箱，网页内置 app-server 禁用其他本地 MCP。如有同名 `labflow` 服务，请先消除命名冲突。终端和自定义 Codex 启动器还需自行核对本机 MCP 设置。

同一项目同一时刻只运行一个 LabFlow 执行任务。Codex 执行端使用 `workspace-write`，网络、设备和工作区外写入受本机沙箱配置影响。LabFlow 检查报告结构、证据字段和列出的项目文件，实验结论仍需结合数据划分与评测协议复核。

## 记录、迁移与开发

| 操作 | 终端命令 |
| --- | --- |
| 从当前规划端的原生会话列表恢复讨论 | `labflow --resume` |
| 查近期决策和各轮状态 | `labflow history` |
| 查指定轮次的任务、证据、产物和用量 | `labflow history <run_id>` |
| 导出本项目的 Markdown 记录 | `labflow journal` |
| 使用真实模型联调一次，消耗账号额度 | `labflow smoke --executor codex` |

项目记录按绝对路径区分，默认根目录是 `~/.local/state/labflow/`，支持 `XDG_STATE_HOME` 或用 `LABFLOW_HOME` 直接指定。每轮记录在项目对应目录的 `<run_id>/run.json`，网页对话在 `web/`。不超过 8 MiB 的产物会记录 SHA-256。终端和网页使用相同的项目路径及状态目录时可以查看同一批执行记录。

迁移时，在课题目录运行 `labflow journal > LAB_NOTES.md`，注意这会覆盖同名文件。将笔记、源码和产物一起带到新机器，重新配置运行时后让 Planner 读取笔记。导出的研究记录不含网页聊天全文、原生会话 ID 或登录配置。可参考[合成实验记录](examples/threshold-check/LAB_NOTES.md)和[文献与实验证据模板](examples/literature/README.md)。

在 `labflow/` 子目录运行测试和构建。离线演示和真实联调各自使用独立的临时目录，校验验证集选出的阈值和两档测试计数。真实联调只派工一次，执行端最多运行 5 分钟。

```bash
uv sync --frozen
uv run --frozen pytest -q
uv run --frozen labflow demo
uv build --wheel
# 如需包含网页，先在仓库根目录构建前端，再在 labflow 运行
uv run --frozen python build_ui.py
```

将 wheel 带到其他机器后，在存放它的目录运行 `uv tool install ./personal_labflow-0.6.0-py3-none-any.whl`。卸载用 `uv tool uninstall personal-labflow`，项目产物和研究记录会保留。
