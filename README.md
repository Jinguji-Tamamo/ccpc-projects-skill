# 中项网项目查询 MCP

为 AI 助手提供中项网会员项目查询能力。服务在本机运行，检查并尝试复用上次登录状态；需要重新登录时，由用户在专用 Chrome 窗口完成操作，再按当前需求查询项目。

本仓库从原有 Skill 升级为 **Python MCP 服务 + 配套 Skill**，仓库地址保持不变。MCP 负责浏览器与数据获取，Skill 提供查询流程。服务采用本地 stdio 连接，不提供远程 HTTP 地址。

## 工作流程

1. 用户说明地区、项目类型以及不需要的内容，AI 检查登录状态，必要时由用户手动登录。
2. AI 查询网站当前可用选项，使用地区、行业、阶段、投资额、发布时间等原生筛选条件。
3. 自动翻页获取精简候选列表，AI 根据名称、分类、摘要和地址评估相关性，记录入选或排除理由。
4. 只读取选中候选的详细建设内容、进展和参建单位，再判断是否真正符合要求。
5. 按用户需要读取项目联系人；电话如需点击查看，可显式启用正常查看操作，保留脱敏或无权限状态。

例如寻找某县资源循环利用项目时，可先按上级市和相关行业查询，用县名及地址核对位置，再挑选回收、再生利用、固废处理等候选读取详情。普通生产扩建项目可能使用再生原料，名称没有“循环”也应保留待核实，而不应仅凭名称一刀切。

登录、查询筛选选项和列表搜索都不会自动抓取全部详情。

## 环境与安装

需要 Python 3.10+、已安装的 Google Chrome、可访问中项网的网络以及具有相应权限的会员账号。浏览器以可见窗口运行，需要本地桌面环境。目前主要在 Windows 验证。

```shell
git clone https://github.com/Jinguji-Tamamo/ccpc-projects-skill.git
cd ccpc-projects-skill
python -m venv .venv
```

Windows 安装依赖：

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS / Linux 安装依赖：

```shell
.venv/bin/python -m pip install -r requirements.txt
```

程序使用本机 Chrome，无需另外下载 Playwright Chromium。依赖为官方 MCP Python SDK 1.x 与 Playwright。

## 配置 MCP

在支持本地 stdio MCP 的客户端中添加服务。以下是通用 JSON 示例，也可参考 `mcp-config.example.json`；不同客户端的配置入口及字段可能有所不同。

```json
{
  "mcpServers": {
    "ccpc-projects": {
      "command": "C:/tools/ccpc-projects-skill/.venv/Scripts/python.exe",
      "args": ["C:/tools/ccpc-projects-skill/ccpc_mcp.py"],
      "env": {"CCPC_DATA_DIR": "C:/private/ccpc-data"}
    }
  }
}
```

将路径替换为实际安装位置。`command` 必须指向安装过依赖的 Python；macOS / Linux 使用 `.venv/bin/python` 的绝对路径。`CCPC_DATA_DIR` 可省略，默认数据目录为 `~/.ccpc-projects`。

客户端会启动并管理服务，无需预先运行程序。手动运行 `python ccpc_mcp.py` 时，终端等待 MCP 协议输入而没有业务输出属于正常现象。不要向标准输出添加普通日志，以免破坏通信。

连接成功后，应能看到下面五个工具。可以向 AI 提出：

> 查询安义县与再生资源利用有关的项目，先列出候选项目，需要登录时提示我操作。

## MCP 工具

| 工具 | 主要参数 | 用途 |
| --- | --- | --- |
| `check_login` | 无 | 检查本机登录状态 |
| `open_login` | 无 | 显示专用 Chrome，立即返回等待用户登录 |
| `get_filter_options` | `kind`、`query`、`limit` | 查询网站实时可用的筛选名称、代码及完整路径 |
| `search_projects` | 地区、行业、关键词及分页/初筛条件 | 原生筛选后自动翻页，返回精简候选及续查游标 |
| `get_project_details` | `project_ids`、`reveal_contacts`、`max_contact_views` | 仅读取选中候选的详情与联系人 |

### 原生筛选

`get_filter_options.kind` 支持 `region`、`industry`、`stage`、`investment`、`topic`、`key_project`。建议提供 `query` 缩小选项范围；返回名称、代码、路径和是否可用。重名时使用完整路径，服务不会猜测或悄悄放宽条件。

搜索参数：

| 参数 | 说明 |
| --- | --- |
| `keyword` | 本次关键词，可为空；关键词、地区、行业至少提供一种 |
| `regions` / `industries` | 网站原生地区与行业名称、代码或完整路径列表 |
| `stages` | 项目阶段，如“规划构思”“施工图设计” |
| `investment_bands` | 网站投资区间，如“1亿~5亿”，使用选项原文 |
| `topics` / `key_projects` | 网站热门专题、重点项目等级 |
| `start_date` / `end_date` | 发布时间，YYYY-MM-DD；未指定默认近一年，返回实际采用日期 |
| `exclude_reference` | 是否排除网站参考项目，默认 false |
| `max_pages` / `limit` | 每次最多翻页数和返回候选数，默认 5 页/100 条，上限 20 页/500 条 |
| `start_page` / `start_offset` | 续查页码与该页已处理行数，初次使用 1 / 0 |
| `title_include` | 标题软线索，未命中仍保留为 `needs_review` |
| `title_exclude` | 用户明确指定的标题排除词，排除项会返回理由 |

县区不一定出现在网站选项中。例如实测江西选项到地级市，安义县查询采用“南昌市”原生条件加“安义”关键词，再核对地址。服务不编造县级代码。

示例调用顺序（由 AI 按用户当次要求调用，不自动执行）：

```json
{"kind":"region","query":"南昌市"}
```

```json
{"keyword":"安义","regions":["南昌市"],"max_pages":3,"limit":150,"title_include":["回收","再生","资源化"]}
```

AI 先审查候选，再把选中的 ID 传入详情工具：

```json
{"project_ids":["从候选列表取得的项目ID"],"reveal_contacts":true,"max_contact_views":2}
```

### 自动翻页和返回范围

列表输出包括 `projects`、`native_filters`、`total`、`scanned_unique`、`pages_fetched`、`complete`、`stop_reason`。每个候选带项目 ID、标题、地区、地址、投资额（万元）、阶段、业主、发布时间、行业和摘要。程序跨页按 ID 去重。

`total` 是网站报告数，可能与实际返回数不同。达到数量或页数上限不等于抓取全部结果；此时可使用返回的 `next_page` 和 `next_offset` 原样续查，其他条件保持一致。空页、总数边界、重复页面或请求异常都会停止；异常发生在后续页时返回 `partial` 并保留已经得到的候选。

### 详情和联系人

`get_project_details` 每批接受 1–10 个选中 ID；为防止误读其他项目，只接受当前服务已经搜索得到的 ID，重启后需重新搜索。返回来源链接、结构化事实字段、页面详情正文、联系人卡片及电话状态。拟在建项目可读取账号可见的详情。原始项目仅提供列表信息，候选记录标记为 `detail_available=false`。传入这类 ID 会直接返回 `detail_unavailable`，跳过详情页和联系人查看。

`reveal_contacts` 默认 false，只读取已有可见信息。设为 true 时，可通过网站正常“点击查看”读取账号允许的电话，可能消耗查看次数；`max_contact_views` 默认 5、上限 20，控制本批实际点击次数。服务不解密受限字段，不接受付费或确认弹窗。联系方式仅从项目联系人卡片读取，不会把页头客服误算为项目联系人。

常见状态：`authenticated`（已登录）、`needs_login`（需登录）、`unknown`（未能确认）、`waiting_for_user`（等待手动操作）、`invalid_filter`（筛选项不可用或有歧义）、`partial`（部分完成）。联系人会单独标注 `visible`、`masked_or_unavailable`、`confirmation_required` 或 `not_listed`。

### 提示重新登录时怎么判断

| 工具状态 | 触发条件 | 处理方式 |
| --- | --- | --- |
| `needs_login` | 登录框可见或服务端返回 401 | 在专用 Chrome 中手动登录，再调用 `check_login` |
| `access_denied` | 服务端返回 403 | 查看该账号能否访问此项内容 |
| `verification_required` | 网站业务码 608 | 暂停查询，由用户在网站处理验证 |
| `rate_limited` | 服务端返回 429 | 按 `retry_after_seconds` 等待，再从中断位置继续 |
| `unknown` | 页面未能确认登录状态 | 查看专用 Chrome 中的网站提示 |

调用方可从返回值或部分结果的 `error` 读取触发操作、HTTP 状态和已识别的业务码。翻页失败会报告页码。详情批次遇到访问限制会保留已完成的项目，返回出错项目及尚未处理的 `remaining_ids`。访问限制的诊断字段不含认证头、响应正文或电话号码。

自动查询可复用最近 120 秒内确认的登录状态。显式调用 `check_login` 会重新检查。同一服务将列表请求、详情打开及电话查看等主动操作串行调度，启动间隔至少 2 秒。收到 429 后，当前服务按网站的 `Retry-After` 冷却。缺少有效值时默认 60 秒。冷却期内查询直接返回剩余时间。

## 本地登录状态与数据

数据目录下 `private_profile/` 保存专用 Chrome 配置，包含 Cookie 和其他登录数据。普通 Chrome 与此配置相互独立，日常浏览器中登录不会自动同步到服务。

浏览器操作在独立线程中顺序执行，服务退出时关闭浏览器并保留配置。同一数据目录只运行一个服务。旧版测试程序用户可以将 `CCPC_DATA_DIR` 指向原来 `private_profile` 所在的父目录，程序仍会重新检查登录状态。

MCP 将项目数据直接返回客户端，不自动写入结果文件。仓库不含账号密码、Cookie、token、浏览器配置或会员查询结果；服务不向 AI 返回认证请求头。账号密码和验证码由用户在页面输入，访问范围取决于账号权限。

## Skill 与命令行

仅配置 MCP 即可使用。如需统一 AI 的查询流程，可将本仓库放入个人 skills 目录，文件夹命名为 `ccpc-projects`，加载根目录 `SKILL.md`。

命令行入口保留，调用相同后端：

```shell
python scripts/search.py check
python scripts/search.py login
python scripts/search.py search --keyword "本次查询词"
```

命令行登录需用户完成后按 Enter，再检查状态并退出；MCP 的 `open_login` 无需终端输入。命令行搜索直接输出 JSON，不再生成旧版结果文件。认证有效或搜索成功返回退出码 0，其余业务状态返回 2。不要与 MCP 同时使用同一数据目录。

## 验证与限制

2026-12-07 的本机实测：按“南昌市＋安义”自动读取 2 页，网站报告 98 条，实际取得 96 条去重候选；增加“规划构思＋1亿~5亿”原生条件后返回 1 条；选中项目的完整详情、2 位联系人及其中 1 个正常查看后的电话读取成功。会员数据和电话未加入仓库。

离线测试覆盖分页续查不漏行、短页继续翻页、跨页去重、重复页停止、部分失败保留结果、软标题线索、筛选歧义及脱敏号码。协议测试验证五个工具及无效参数不会触发查询：

```shell
python tests/test_query.py
python tests/test_access.py
python tests/test_protocol.py
```

网站改版、登录失效、权限、查看次数和验证提示可能影响结果。原生日期、阶段、行业等筛选由网站执行；AI 仍需判断项目语义相关性。项目名称和平台 AI 预测不能直接证明符合中央资金条件，政策资格需另核对官方文件与实际手续。

## 常见问题

**客户端无法启动服务**：检查 Python、脚本是否使用绝对路径，并确认该 Python 环境已经安装依赖。

**找不到 Chrome 或配置被占用**：确认已安装 Google Chrome，关闭使用相同配置目录的其他测试程序或服务后重试。

**登录后仍不能查询**：调用 `check_login` 查看状态，检查页面和账号权限。`unknown` 只表示检查失败，不一定是登录过期。

**换电脑后要求重新登录**：登录配置仅保存在本机，不随仓库分发。新环境需要用户重新登录。
