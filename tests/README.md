# 分层回归

## 买方采购工作台 V1.1

按下文 AIX-08 的方法为每次运行新建独立的本机回环合成库、受限运行角色和测试扫描器。只在该库上应用到 `0022`。执行 `python -B -m tests.aix_buyer_workbench --settings <回环配置> --browser <Chrome路径> --output-dir <新的截图目录>`。该程序会创建合成账户、询价、订单和回单，并调整合成报价的期限。

检查五档宽度和中英文的列表、筛选、报价版本、订单切换、时段边界、折叠区、事件游标、附件与账单下载。在 320px 英文中额外检查文件拒绝、拖放、提交失败重试、重复点击、退回和接受有效报价。相关脚本及字段见[买方采购工作台 V1.1](../docs/AiX-买方采购工作台-V1.1.md)。

## 0022 受控接单与故障回归

以下命令均为 `python -B -m tests.模块名`。使用独立、带标记的本机合成库和隔离扫描服务，按 AIX-02 配置。完整测试会创建账户、交易、附件或修改试点开关，每个模块使用新实例。不要在共享服务、个人开发数据库或已有交易库上执行。

| 模块 | 通过条件 |
|---|---|
| `aix_release` | 纯文件测试。错误版本、未列出的程序文件、部分替换和摘要不一致都被拒绝。 |
| `aix_preflight` | 运行角色只读检查、发布摘要、岗位、扫描、市场与地区核验，数据库中断及连接池超时后读写反馈与恢复。合成配置应返回阻断，分支模拟通过后仍需现场复核。 |
| `aix_market_intake` | 单市场运行、暂停、历史操作、并发写入检查。 |
| `aix_operations` | 运营与财务分工、停用撤销、同一人切换岗位、领取、交接、超期和结案。 |
| `aix_region_review` | 严格地区、历史资料复核、主体隔离、版本冲突、商品和网关地区一致性，报价后才接入的模型仍需按订单核对推理地区。 |
| `aix_capacity_versions` | GPU 商品更新后旧资源复核、资源数量和在途占用保持一致。 |
| `aix_operations_browser`、`aix_network_browser` | 与 `aix_workspace_browser` 同样的 `--settings`、`--output-dir` 和 `--browser` 参数。覆盖职责、凭证、接单、复核和故障时的跳转、重试与退出。 |
| `aix22_recovery` | 配合隔离恢复流程保留旧版本订单、附件、账单和本版岗位、队列。按模块命令说明分阶段执行，禁止连接既有实例。 |

## 共享层、数据与页面

在项目根目录使用 Python 3.12 或以上版本，保留断言。依赖见[架构索引](../docs/AIX-分层架构与依赖.md)，物理结构见[数据库字典](../docs/AIX-数据库结构.md)。

- `python -B -m tests.aix_layers` 离线核对 Python 和 JavaScript 的依赖方向、循环引用、未声明的直接依赖、采购事务归属与页面复用边界。
- `python -B -m tests.aix_rules` 无需数据库，覆盖地区政策、GPU 相邻与重叠时段、报价舍入、计费日期及未注明到账日的退款。
- `python -B -m tests.aix_schema` 只读校验 `0022` 的运行角色、表集合、ORM 差异、服务端默认值及命名检查约束。仅使用下文 AIX-02 方式建立并授权的独立回环合成库。
- `python -B -m tests.aix_buyer_navigation --settings <本机测试配置> --browser <Chrome路径> --output-dir <新的证据目录>` 复用 AIX-08 浏览器环境，每次使用独立的本机合成库。点击买方六个菜单，逐页断言网址、选中项、标题和内容。覆盖重复点击、前进后退、刷新、脚本延迟、矮窗口、商品返回位置与中英文切换。脚本会创建合成数据，登录后只允许导航发起 GET 请求。
- 用同样的浏览器配置在新的合成库运行 `python -B -m tests.aix_page_actions --settings <本机测试配置> --browser <Chrome路径> --output-dir <新的证据目录>`。检查中英文桌面导航临界宽度、钱包加载与失败后的采购历史、商品返回路径、地区和租期、资料不可用提示、询价数量边界、供应方封面与预览按钮。脚本只上传合成图片。
- 同样的参数可运行 `python -B -m tests.aix_market_layout`。除五档宽度外，脚本还检查 515px 高度下的会话筛选与关联链接、英文标签的折行和履约状态选项的可读性。
- `python -B -m tests.aix_page_isolation --settings <本机测试配置> --browser <Chrome路径> --output-dir <新的证据目录>` 采用 AIX-08 的浏览器环境。该测试写入合成交易资料，使用独立实例。在订单、比较、解决方案脚本返回 503 时核对登录、浏览、切换与刷新恢复，断言没有重复提交。

原有接口回归继续覆盖权限、采购履约、附件、计量与并发。`aix07_web` 同时模拟第二个版本记录、连接池超时和恢复，`aix04_gateway` 额外检查不同订单与用量记录不能交叉结算。数据库版本异常用例只操作隔离测试库中的未提交事务并回滚。

# 买方工作台第二阶段

本版的 Alembic 单头为 `0022`。以下历史章节中的旧版本号仅用于回看当时的演练，当前回归在新建的本机独立合成库上升级到 `0022`，按原流程配置受限角色、回环测试服务和 ClamAV 测试签名。不要对既有实例运行测试或初始化脚本。

- 按下文 AIX-02 配置执行 `python -B -m tests.aix_buyer_catalog`。核对公开资料、同类排序、地区偏好及询价到成交的资格复核。
- 按下文 AIX-08 配置分别执行 `python -B -m tests.aix_buyer_browser`、`python -B -m tests.aix_buyer_fulfillment`、`python -B -m tests.aix_buyer_layout`，均追加 `--settings <本机测试配置> --browser <Chrome路径> --output-dir <新证据目录>`。每组使用独立测试库。最后一项生成 5 种宽度 × 2 种语言 × 32 种页面状态的截图和布局记录。
- 退款实退确认需传带时区的到账时间 `received_at`。账单夹具仅在合成库内构造跨月事件。核对恢复与升级路径见[第二阶段对照与复验](../docs/AIX-买方工作台第二阶段.md)。

# 采购与供应身份隔离回归

使用下文 AIX-02 的本机临时库和本机测试扫描器，迁移到 `0022` 并使用受限运行角色。执行 `python -B -m tests.aix_workspaces` 和 `python -B -m tests.aix_supplier_dashboard`，验证身份隔离、资源池归属、出租统计和预留边界。再按 AIX-08 的隔离配置执行 `python -B -m tests.aix_workspace_browser --settings <本机测试配置> --browser <Chrome路径> --output-dir <新的证据目录>`。该脚本在桌面和移动端分别验证三种注册路径、供应档案、开通第二身份、邀请、撤权、供应导航、设备租约与履约详情，生成合成数据、截图和 `evidence.json`。详见[权限表及验收结果](../docs/AIX-采购与供应身份隔离验收.md)。

## 会话、未读数和订单可读性

沿用上述隔离配置运行 `python -B -m tests.aix_supplier_v02`，检查同一对象的跨询价历史、分账号已读、自己的消息、系统通知、跨企业访问、重复确认及延迟到达的消息。再运行 `python -B -m tests.aix_supplier_v02_browser --settings <本机测试配置> --browser <Chrome路径> --output-dir <新的证据目录>`，核对买卖双方的未读数字、按原询价回复、模型用量分栏、订单步骤、报价与中英文切换。快捷筛选要覆盖旧响应晚到、旧响应失败和当前请求失败后手动重试。只对临时测试库运行。

# 商品封面回归

使用下节的隔离配置，升级到 `0022` 并应用 `ops/grant-runtime.sql`。ClamAV 使用本机 AIX 合成测试签名。运行 `python -B -m tests.aix_product_covers`，检查归属与访问、扫描前后身份、图片边界、替换失败保留、发布和暂停。用单独的源库、空库和空恢复库运行 `tests.aix_candidate_recovery`，对照 `products` 整表指纹及非空图片摘要。不要执行含降级的旧版恢复演练。

浏览器回归使用 `tests/aix_mobile_figma_smoke.py`、`tests/aix_market_filters.py`、`tests/aix_order_guidance.py` 和 `tests.aix08_browser` 的两种入口。每次调整界面都在 320、390、平板和桌面宽度检查市场、详情、供应商品、询价及订单，另测横屏、长文本和放大字体。上传时分别确认预览、取消、刷新后重新校验身份、替换和图片读取失败回退。浏览器模拟与手机真机分开记录。

# AIX-02 权限与授权回归

用 [AIX-01 回归说明](aix01/README.md) 准备隔离的 PostgreSQL 和 ClamAV。`pilot-prepare` 将独立测试库升级至当前 Alembic 版本。脚本在写入前核对回环地址、测试库 `aix`、角色 `aix_regression` 和本机测试实例标记 `aix_local_regression`。每轮新建合成业务记录并保留在测试库中。

在正式试点根目录，通过单独的 PowerShell 进程注入测试配置。`settings-final.json` 存在 E 盘测试目录，文件中的数据库密码仅用于独立测试环境。

```powershell
$settings = Get-Content -Raw -LiteralPath 'E:\AiX-QA\aix02\settings-final.json' | ConvertFrom-Json
Get-ChildItem Env: | Where-Object { $_.Name -like 'AIX_*' -or $_.Name -like 'PG*' } | Remove-Item
Remove-Item Env:PYTHONOPTIMIZE -ErrorAction SilentlyContinue
$env:AIX_ENV = 'pilot'
$env:DATABASE_URL = $settings.pilot
$env:AIX_CLAMD_PORT = [string]$settings.scanner
$env:AIX_TOKEN_PRODUCT_ID = 'dcf803d1-faf7-4d73-a2ce-c0f03d60381e'
$env:AIX_TOKEN_PROVIDER_URL = 'https://aix-regression.invalid/v1/chat/completions'
$env:AIX_TOKEN_PROVIDER_KEY = 'qa-unused-key'
$env:AIX_TOKEN_PROVIDER_MODEL = 'qa-text'
$env:AIX_TOKEN_PROVIDER_ID = 'qa-provider'
$env:AIX_TOKEN_PROVIDER_MODEL_VERSION = 'local-v1'
$env:AIX_TOKEN_PROVIDER_REGION = 'qa-data-region'
$env:AIX_TOKEN_PROVIDER_RATE_VERSION = 'qa-rates-v1'
$env:AIX_TOKEN_PROVIDER_CURRENCY = 'USD'
$env:AIX_TOKEN_INPUT_RATE_PER_MILLION = '1'
$env:AIX_TOKEN_OUTPUT_RATE_PER_MILLION = '2'
uv run --locked python -B -m tests.aix02_permissions
uv run --locked python -B -m tests.aix02_authorization
```

| 分类 | 用例 | 通过 | 失败 | 跳过 |
| --- | --- | --- | --- | --- |
| 企业权限 | 跨企业读取、供应侧通知、敏感凭证范围、同会话降权、撤权后的旧链接 | 5 | 0 | 0 |
| 商品授权 | 准入、目录和报价打开后过期、撤销与运营待办、新旧版本分离、Compute 撤销后禁止开通 | 5 | 0 | 0 |
| SVG 浏览器验证 | 不可交易商品与无权限订单的中文提示 | 2 | 0 | 0 |

回归使用合成账号、凭证和测试签名。现场仍需核验真实授权文件来源、交易地区及买家资格、真实到账、模型提供方、GPU 开通和正式扫描签名库。

## AIX-03 交易与账单

沿用上面的试点回归配置，将 `settings-final.json` 替换为本轮独立测试库和扫描端口的配置文件。在正式试点根目录运行以下命令。

```powershell
uv run --locked python -B -m tests.aix03_trade
```

覆盖并发接受相同和不同报价、合同确认前后的付款指引、独立到账凭证与流水校验、并发核验同一流水、回单重放及驳回后补证、两条交易流程结单。账单详情、账单列表、CSV 和运营待办交叉核对。模型响应使用测试替身，测试进程拦截真实上游 HTTP。扫描使用本机 ClamAV 与专用测试签名。

## AIX-04 单款文本模型网关

用本轮独立测试配置替换 `settings-final.json`，升级至当前 Alembic 版本后从正式试点根目录执行。

```powershell
uv run --locked python -B -m tests.aix04_gateway
```

使用 `httpx.MockTransport` 经过实际的上游响应解析，验证输入限制、同订单并发、重试、配置漂移、超时和异常响应复核，以及订单、审计、用量和预付 CSV 的追溯。所有上游 HTTP 传输由测试进程拦截。

## AIX-05 单个 GPU 池预留与交付

用本轮独立测试配置替换 `settings-final.json`，升级至当前 Alembic 版本后从正式试点根目录执行。

```powershell
uv run --locked python -B -m tests.aix05_compute
```

使用同一已核验合成 GPU 池与本机 ClamAV。覆盖权属和基准文件、同一窗口并发争用、相邻窗口、过期付款指引、独立到账后的容量复核、原窗显式恢复、开通证明、交付验收及 CSV 对账。测试中的 GPU、开通和款项均为合成记录。

## AIX-06 争议与退款

用本轮独立测试配置替换 `settings-final.json`，升级至 Alembic `0011` 后从正式试点根目录执行。

```powershell
uv run --locked python -B -m tests.aix06_after_sales
```

验证退款申请、审批和实退核验的状态与金额，检查同订单凭证、外部流水去重和精确重试。全额实退分别覆盖开通前释放和开通后人工复核，账单详情、列表与 CSV 逐项对账。另验证争议补证、重新交付以及未决 Token 用量对退款审批的拦截。运行使用合成交易和附件，Token 测试拦截外部传输。现场步骤见 [售后与运营异常处理](../docs/after-sales.md)。

## AIX-07 Web、暂停与恢复

在 E 盘生成 AIX-06 完整源码副本，包含当时未提交的后端、迁移和 SVG。新建三个标记为 `aix_local_regression` 的独立 PostgreSQL 实例，只监听回环地址。备份源用 `55508`，空恢复库用 `55509`，启动与权限回归用 `55510`。共用本机专用测试扫描器 `13327`。按 AIX-01 文档准备来源库和回归库并执行 `ops/grant-runtime.sql`。保持恢复库为空。

```powershell
$qa = 'E:\AiX-QA\aix07'
uv run --locked python -B -m tests.aix07_web --settings "$qa\settings-regression.json" `
    --fixture "$qa\aix01-regression\pilot-fixtures.json" --output-dir "$qa\web"
# 先按上文向测试进程注入 settings-regression.json 的运行角色和合成模型配置。
uv run --locked python -B -m tests.aix07_pause
uv run --locked python -B -m tests.aix07_recovery --source-settings "$qa\settings-source.json" `
    --restore-settings "$qa\settings-restore.json" --baseline-root "$qa\baseline" `
    --pg-bin 'E:\AiX-QA\aix02\pgsql\bin' --output-dir "$qa\recovery"
```

Web 回归启动实际回环服务，核对源 SVG、健康检查、运行角色、密钥文件和审计关联。暂停回归使用合成订单检查各范围暂停、恢复和运营权限。备份演练用原生 PostgreSQL 工具，核对数据库与读取接口的结果，在恢复副本上降级和重新升级。三项测试各自产物保留在工作树外。 [试点运行手册](../docs/pilot-operations.md)

## AIX-08 浏览器、Trust 与通知追踪

从正式试点工作树运行。浏览器套件需已安装的 Chrome 和单独放在 E 盘的 Playwright。准备回环 PostgreSQL `55511` 和 ClamAV `13328`，沿用 AIX-01 的独立实例标记、配置文件和运行角色授权。每次使用新的输出目录。浏览器登录买家、供应商和运营账号，打开实际 HTTP 提供的 SVG，提交表单和下载附件、账单。只有模型上游由测试内的模拟适配器响应。

```powershell
$qa = 'E:\AiX-QA\aix08'
$qaPython = 'E:\AiX\.venv\Scripts\python.exe'
uv pip install --python $qaPython --target "$qa\browser-deps" --cache-dir "$qa\uv-cache" playwright==1.65.3
$env:PYTHONPATH = "$qa\browser-deps"
& $qaPython -B -u -X utf8 -m tests.aix08_browser --settings "$qa\settings-browser.json" `
    --browser 'C:\Program Files\Google\Chrome\Application\chrome.exe' --output-dir "$qa\browser-complete"
```

Trust 和通知接口回归使用另一套独立 PostgreSQL。按本文开头的方式注入合成模型和受限运行角色，配置文件为 `settings-trust.json`，执行下列命令。通用权限、交易、网关、GPU 和售后回归使用 `api-regression\settings-regression.json`。

```powershell
& $qaPython -B -u -X utf8 -m tests.aix08_trust
foreach ($suite in @('permissions', 'authorization', 'trade', 'gateway', 'compute', 'after-sales', 'pause')) {
    pwsh -NoProfile -File "$qa\api-regression\Invoke-PilotQa.ps1" $suite
}
```

Docker 验收另用项目 `aix08-qa-20261207` 和回环端口 `55514`、`13329`。独立端口和数据卷的渲染配置已通过。此次实际 `up --wait` 等待本机 Docker 引擎超时，原生数据库和扫描器承担了上述功能验收。Docker 引擎恢复后可使用同一验收命令。

```powershell
pwsh -NoProfile -File "$qa\docker-acceptance\Invoke-DockerAcceptance.ps1"
```

本机 Chrome 真实浏览器验收 11 组通过，Trust 接口验收 5 组通过，AIX-02～07 回归 40 组通过。浏览器结单的 Token 核验实收 USD 15.00，Compute 核验实收 CNY 14.50、部分实退 CNY 2.00。截图、CSV 和对账结果保存在 `E:\AiX-QA\aix08\browser-complete`。

## AIX-09 续单与采购报表

用 `aix_local_regression` 标记的独立 PostgreSQL 和专用 ClamAV。此次原生实例使用回环端口 `55521` 和 `13333`，合成配置为 `settings-regression.json`。从试点仓库根目录执行。准备新测试库时，先以迁移角色升级至 `0013`，再应用 `ops/grant-runtime.sql`。测试账户、回单、交付及模型响应均为合成。

```powershell
$qa = 'E:\AiX-QA\aix09'
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" reorder
pwsh -NoProfile -File "$qa\Invoke-PurchasingQa.ps1" purchasing
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" trade
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" compute
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" trust
```

续单回归覆盖新询价与重新报价、商品规格和授权变更、GPU 全窗授权及同一时段竞争，共通过 3 组。采购报表回归核对权限、UTC 月份、两个币种、部分实退和 CSV，共通过 5 组。本机 Chrome 连接实际 Web 和独立 PostgreSQL，另通过 4 组，日志为 `E:\AiX-QA\aix09\svg-browser-live.log`。

```powershell
& 'E:\AiX\.venv\Scripts\python.exe' -B -u -X utf8 "$qa\svg-browser-live.py"
pwsh -NoProfile -File "$qa\docker-acceptance\Invoke-DockerAcceptance.ps1"
```

Docker 隔离项目创建了独立网络、卷和两个容器，PostgreSQL 通过容器内部健康检查。随后引擎接口返回 HTTP 500，宿主机到 PostgreSQL 和 ClamAV 的探测未通过。日志位于 `E:\AiX-QA\aix09\docker-acceptance`。

## AIX-10 文本流式

从正式试点工作树运行。使用回环 PostgreSQL `55524`、本机测试 ClamAV `13336` 和隔离配置 `settings-regression.json`，用迁移角色升级到 `0014` 并重新应用运行角色授权。流式验收启动实际回环 Uvicorn，使用异步 HTTP 模拟上游，验证多段文本、连接断开、终态不完整、超时、响应标识去重、运营复核和账单。测试拒绝真实上游 HTTP。

```powershell
$qa = 'E:\AiX-QA\aix10'
pwsh -NoProfile -File "$qa\Prepare-Pilot.ps1" regression
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" stream
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" gateway
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" trade
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" trust
```

Chrome 连接实际 Web 和独立数据库的测试通过 4 组，覆盖首段未计费、终态落账、停止后复核和账单下载。脚本及证据保留在 `E:\AiX-QA\aix10`。

```powershell
& 'E:\AiX\.venv\Scripts\python.exe' -B -u -X utf8 "$qa\svg-stream-live.py"
```

Docker 使用单独项目、数据卷及回环端口 `55523` 和 `13335`。ClamAV 使用容器内的合成签名，验证干净文件可用及命中签名的文件被识别。宿主 Web 使用已迁移的测试库和受限角色，通过 `/readyz` 及原 SVG 工作台检查。相同的流式回归在原生和 Docker PostgreSQL 上各通过 5 组。

```powershell
$dockerQa = Join-Path $qa 'docker-acceptance'
pwsh -NoProfile -File "$dockerQa\Invoke-DockerAcceptance.ps1" -TestSignatures
pwsh -NoProfile -File "$dockerQa\Verify-DockerRuntime.ps1"
pwsh -NoProfile -File "$dockerQa\Invoke-DockerPilotQa.ps1" stream
```

## AIX-10 第二款文本模型

本轮复用 Alembic `0014` 和原 SVG 工作台。在试点工作树执行，独立 PostgreSQL 和测试扫描器使用回环端口 `55525` 和 `13337`。测试角色和标记沿用 AIX-01，配置位于 `E:\AiX-QA\aix10-second\settings-regression.json`。测试为两款商品准备独立授权和报价，用两个合成 HTTPS 上游响应流式请求。

```powershell
$qa = 'E:\AiX-QA\aix10-second'
pwsh -NoProfile -File "$qa\Prepare-Pilot.ps1" regression
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" profiles
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" second-model
& 'E:\AiX\.venv\Scripts\python.exe' -B -u -X utf8 "$qa\svg-second-model-live.py"
```

启动测试验证单模型兼容、双模型完整配置和独立密钥文件轮换。交易测试验证订单路由、授权隔离、两套成本费率、终态流式用量及账单。浏览器通过工作台原有模型订单使用两款文本商品。

本轮启动配置通过 13 组，独立 PostgreSQL 双模型订单回归通过 5 组，真实 Chrome 工作台通过 3 组。日志分别为 `two-profile-startup.log`、`two-model-order-regression.log`、`svg-second-model-live.log`，均在本节的 E 盘测试目录中。

## AIX-10 按张计量的图片生成

从试点工作树执行。在 E 盘使用标记为 `aix_local_regression` 的独立 PostgreSQL `55526`、ClamAV `13338` 和合成配置 `settings-regression.json`，迁移至 `0014` 后应用运行角色授权。买方、供应方、运营、上游响应和到账凭证均为合成样例。程序在本机启动实际 HTTP 服务，通过模拟的 HTTPS 上游返回测试 PNG。

```powershell
$qa = 'E:\AiX-QA\aix10-image'
pwsh -NoProfile -File "$qa\Prepare-Pilot.ps1" regression
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" image-config
pwsh -NoProfile -File "$qa\Invoke-PilotQa.ps1" image-model
& 'E:\AiX\.venv\Scripts\python.exe' -B -u -X utf8 "$qa\svg-image-model-live.py"
```

图片验收检查供方证据、订单及模型类型路由、图片计量、超时和失败复核、重试幂等、额度、撤权，以及账单详情、列表、CSV 和采购报表。图片配置回归同时验证现有文本模型可独立启动，图片密钥和每张费率只用于绑定的商品。

本轮图片配置通过 10 组，图片 API 通过 5 组，Chrome 真实工作台通过 4 组。浏览器核对预览像素和下载文件，确认同键重试沿用原用量记录。对应日志为 `image-config.log`、`image-model.log` 和 `svg-image-model-live.log`。截图、下载的 PNG 和账单 CSV 均在同一测试目录。

## 移动 Web 与试点候选

本轮复用 E 盘 Python 运行环境、本机 Chrome 和 `E:\AiX-QA\aix08\browser-deps` 内的 Playwright。模拟上游由测试注入。回归库使用回环端口 `56141`，空库升级、现有桌面/移动双轨及暂停回归使用 `56142`，备份恢复和 Web 运行角色检查使用 `56143`。ClamAV 专用测试端口为 `13340`。三个 PostgreSQL 实例均标记为 `aix_local_regression`，使用受限运行角色。

复跑前，在新的 E 盘测试目录复制该候选 QA 目录的 `freeze_candidate.py`、`Initialize-LocalQa.ps1`、`Prepare-Pilot.ps1` 和 `Invoke-CandidateQa.ps1`。执行 `python freeze_candidate.py <工作树路径> <候选目录>` 生成快照。确认上述回环端口闲置后执行 `pwsh -NoProfile -File Initialize-LocalQa.ps1`，初始化三个独立库和扫描器。候选命令从冻结源码目录执行。 [试点候选放行](../docs/AIX-试点候选放行.md)

```powershell
$qa = 'E:\AiX-QA\aix-mobile-p0-20261207\final'
$python = 'E:\AiX\.venv\Scripts\python.exe'
Set-Location -LiteralPath "$qa\candidate-02\source"
& "$qa\Prepare-Pilot.ps1" regression
& $python -B -u -X utf8 -m tests.aix01.run pilot-verify --settings "$qa\settings-regression.json" --output-dir "$qa\aix01-regression"
& $python -B -u -X utf8 -m tests.aix_candidate_recovery --source-settings "$qa\settings-regression.json" `
    --empty-settings "$qa\settings-clean.json" --restore-settings "$qa\settings-restore.json" `
    --pg-bin 'E:\AiX-QA\aix02\pgsql\bin' --output-dir "$qa\recovery"
foreach ($suite in @('mobile-purchasing','mobile-stream','mobile-attachments','desktop-browser','mobile-browser')) {
    pwsh -NoProfile -File "$qa\Invoke-CandidateQa.ps1" $suite -Candidate candidate-02
}
foreach ($suite in @('permissions','authorization','trade','gateway','compute','after-sales','aix07-web','pause',
                     'trust','purchasing','reorder','stream','profiles','second-model','image-config','image-model')) {
    pwsh -NoProfile -File "$qa\Invoke-CandidateQa.ps1" $suite -Candidate candidate-02
}
```

`Prepare-Pilot.ps1` 和恢复测试需要新库或空库。上述路径是实际验收目录，复跑时改为自己的独立目录和冻结候选名。先完成迁移、隔离及恢复检查，再跑会写业务记录的套件。桌面和移动全流程与暂停套件会改测试库的全局暂停状态，应在同一库中顺序执行。`mobile-attachments` 是桌面 Chrome 的移动页面回归，真机按放行表另取证。

## 交易并发回归

| 场景 | `candidate-02` 的已有覆盖 | 本轮追加的验收 |
| --- | --- | --- |
| GPU 同窗口竞争 | AIX-05 初购在合同归档锁定容量，AIX-09 验证两笔续单竞争 | `gpu` 在同池同窗口用 2/4/8/16 个独立续单争用一张卡，核对唯一订单与预留、失败事务回滚、历史订单、审计和账单 |
| Token 超时同键重试 | AIX-04 网关覆盖在途幂等、超时和重放，AIX-10 覆盖流式中断、模型隔离和图片计量 | `token` 用独立模拟上游控制超时，分别在在途和终态重试，核对一次上游调用、同一条 `REVIEW_REQUIRED/TIMEOUT` 用量、审计以及零用量费用 |
| 资金凭证重复核验 | AIX-03 覆盖跨轨到账流水去重，AIX-06 覆盖实退分离和重复退款流水 | `money` 对同单到账、跨轨共用到账流水、同单实退和跨轨共用退款流水分别并发核验，检查双方状态、审计、GPU 预留和账单 |
| 成员与商品撤权 | AIX-02 验证旧会话、旧链接、商品授权到期及撤销后拒单 | `membership`、`membership_midflight` 和 `supplier_revocation` 控制实际事务的先后顺序，核对对手事务是否等待、旧会话拒绝、订单是否提交、审计顺序及账单 |
| 接报价竞争 | AIX-03 覆盖接同一报价和竞争报价 | `quote` 按阶梯并发复跑，核对 RFQ、每条报价、唯一订单、两条成交审计和零到账账单 |

复跑使用 [独立 QA 启动脚本](<E:/AiX-QA/aix-concurrency-20261208/Initialize-LocalQa.ps1>) 和 [迁移脚本](<E:/AiX-QA/aix-concurrency-20261208/Prepare-Pilot.ps1>)。首次运行需要新的 E 盘测试目录、可用的回环端口 `56145` 和 `13342`、原生 PostgreSQL 17 与 ClamAV。现有测试目录复跑时沿用同一个隔离库，每轮建立新的合成企业、订单和证据。`Prepare-Pilot.ps1` 仅用于新库。

```powershell
$artifact = 'E:\AiX-QA\aix-concurrency-20261208'
$source = "$artifact\candidate-03\source"
$python = 'E:\AiX\.venv\Scripts\python.exe'
$run = Get-Date -Format 'yyyyMMdd-HHmmss'
$qa = "E:\AiX-QA\aix-concurrency-rerun-$run"
New-Item -ItemType Directory -Path $qa
Copy-Item -LiteralPath "$artifact\Initialize-LocalQa.ps1", "$artifact\Prepare-Pilot.ps1" -Destination $qa
Set-Location -LiteralPath $source
pwsh -NoProfile -File "$qa\Initialize-LocalQa.ps1"
pwsh -NoProfile -File "$qa\Prepare-Pilot.ps1" regression
& $python -B -u -X utf8 -m tests.aix_concurrency --source-root $source `
    --settings "$qa\settings-regression.json" --output "$qa\functional-$run.json" --levels 2 --rounds 3
if ($LASTEXITCODE) { throw 'Functional regression failed' }
& $python -B -u -X utf8 -m tests.aix_concurrency --source-root $source `
    --settings "$qa\settings-regression.json" --output "$qa\load-$run.json" --levels 2 4 8 16 --rounds 3 `
    --suites gpu token money membership supplier_revocation quote
```

复跑 `candidate-02` 时将 `$source` 指向旧快照的 `source`，并设置 `$env:PYTHONPATH = 'E:\AiX_MVP_01'` 以加载新增测试。启动器会核对实际导入的 AIX 源码目录、数据库隔离标记、运行角色和迁移版本。`membership_midflight` 在旧候选上预期触发回归失败，排查旧候选时可单独运行 `--suites membership_midflight --continue-on-failure`。

性能按场景记录每一批的状态和时长。分位数基于客户端实测响应时间，吞吐是每批请求数除以从并发释放到该批结束的时间，跨轮汇总按总请求数除以总批次时长。数据准备、受控锁等待和模拟模型超时单独取证。详情见 [交易并发回归验收](../docs/AIX-并发回归验收.md)。
