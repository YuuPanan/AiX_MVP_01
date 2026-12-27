# AiX 项目架构与依赖

这份索引对应本次交付与 Alembic `0022`。数据库字段、约束、角色权限和 22 个迁移版本见[数据库字典](AIX-数据库结构.md)。可执行的边界检查见[测试说明](../tests/README.md)。

商品详情按浏览器历史条目恢复来源页面、滚动位置和目录选购条件。切换工作空间或退出登录会清除本次浏览标记。历史条目只保留商品路径、展示位置、随机标记和允许的地区、租期、卡数或用量参数。价格、可用量和交易资格始终由接口重新确认。详见 `tests/aix_page_actions.py`。

## 先按改动找入口

| 需要改动 | 页面和接口 | 规则与数据入口 |
|---|---|---|
| 身份、成员、撤权 | `main.js`、[identity.py](../aix/identity.py)、[dependencies.py](../aix/dependencies.py) | [账户服务](../aix/services/accounts.py) 与 [身份表](../aix/models/identity.py)。会话中的工作台选择必须结合当前组织成员关系校验。 |
| 采购地区、商品上架 | `regions.js`、`market.js`、[regions.py](../aix/regions.py)、[market.py](../aix/market.py) | [地区规则](../aix/domain/regions.py)、[交易资格复核](../aix/services/regions.py)、[上架与授权](../aix/services/catalog.py) |
| 成本比较、报价、下单 | `pricing.js`、`compare.js`、`solutions.js`、`trade.js`、[procurement.py](../aix/procurement.py) | [报价舍入与租期](../aix/domain/trade.py)、[询价到成交](../aix/services/quotes.py)。目录估价不写入订单。 |
| 合同、付款、交付验收 | `orders.js`、[procurement.py](../aix/procurement.py) | [交易履约](../aix/services/settlement.py)、[凭证归属](../aix/services/documents.py)、[订单权限与流转](../aix/services/orders.py) |
| 退款、争议、月账单 | `wallet.js`、[purchasing.py](../aix/purchasing.py) | [售后](../aix/services/after_sales.py)、[订单对账](../aix/services/billing.py)、[月度事件查询](../aix/services/wallet.py)、[Wallet 汇总](../aix/domain/wallet.py) |
| 算力可用性、开通与监控 | `monitor.js`、[fulfillment.py](../aix/fulfillment.py)、[supplier_monitor.py](../aix/supplier_monitor.py) | [时段与峰值计算](../aix/domain/compute.py)、[资源预留与行锁](../aix/services/reservations.py) |
| API 模型调用、超时对账 | [文本调用](../aix/token.py)、[流式传输](../aix/token_stream.py)、[图片调用](../aix/token_image.py) | [计量服务](../aix/services/usage.py)、[校验规则](../aix/domain/usage.py)、[连接适配](../aix/adapters/provider.py)、[图片响应校验](../aix/adapters/images.py) |
| 平台岗位、异常、分市场接单 | `operations.js`、[异常接口](../aix/operations.py)、[接单接口](../aix/catalog.py) | [岗位检查](../aix/dependencies.py)、[异常事务](../aix/services/operations.py)、[接单控制](../aix/services/catalog.py) |
| 部署、版本与配置检查 | `python -m aix preflight`、[状态接口](../aix/main.py) | [安装包摘要](../aix/release.py)、[本地核验](../aix/readiness.py)、[运行角色](../aix/db.py) |
| 文件上传与封面 | [attachments.py](../aix/attachments.py)、[covers.py](../aix/covers.py) | [上传入口](../aix/uploads.py)、[扫描器](../aix/adapters/scanner.py)、[附件归属](../aix/services/documents.py)。扫描后写入前复核工作台。 |

## 目录与运行边界

```text
AiX_MVP_01/
├─ aix/                     FastAPI 入口、HTTP 依赖和各业务路由
│  ├─ domain/               独立业务规则和 Pydantic 数据结构
│  ├─ services/             数据查询、授权、锁、审计和业务事务
│  ├─ models/               单一 SQLAlchemy 注册表，按五组业务拆分
│  └─ adapters/             模型请求和文件扫描
├─ AIX-UI-SVG-Sources/
│  ├─ app/                  两个 HTML 入口，共用 JS、CSS 和中英文文案
│  └─ prototype_screens/    设计参照。整页画板仅在源码中保留，站点仅开放图标和应用素材
├─ migrations/              env.py、模板及 0001 至 0022 版本链
├─ ops/                     grant-runtime.sql 受限角色授权
├─ tests/                   业务、浏览器、并发和隔离恢复用例
├─ docs/                    设计、需求、架构和验收记录
├─ pyproject.toml, uv.lock  直接依赖和完整版本锁
├─ alembic.ini              迁移目录
├─ compose.yaml             本机 PostgreSQL 与可选 ClamAV 服务
└─ Start-AiX.ps1            本机启动入口
```

- 本轮保留单进程应用结构、原有 URL、权限依赖和共享前端。应用启动时 [main.py](../aix/main.py) 装配 16 个路由模块。静态入口由 [portal.py](../aix/portal.py) 按白名单提供。
- [db.py](../aix/db.py) 管理连接、受限角色核验和请求级会话。模型由 [models/__init__.py](../aix/models/__init__.py) 统一加载。Alembic 只加载数据库配置和模型，不启动 API，也不会读取模型网关凭据或调用扫描器。
- [dependencies.py](../aix/dependencies.py) 负责 HTTP 层的会话与身份注入。服务接收已校验的用户和本次请求的 `Session`。平台按读取、运营、财务职责注入不同依赖。企业财务与平台财务是独立角色。从其他入口复用服务时必须保证相同的调用权限。
- `domain` 不接触数据库、FastAPI 或外部服务。时间相关计算显式接收基准时间或时间窗口。`services` 组织数据查询与事务。`adapters` 连接上游和扫描器，不读取 ORM。`BusinessError` 在 HTTP 入口统一产生原有状态、错误详情与响应头，命令行入口独立处理。
- 采购写操作的锁、状态、审计和提交放在同一服务。采购读查询和部分其他路由仍直接使用 ORM。`token_stream.py` 仍负责 ASGI 流和断连时的收尾，用量结算与普通调用共用一个服务。旧路由中的部分导入名称保留给已有调用方。

```mermaid
flowchart TD
  browser["桌面与移动 Web"] --> http["FastAPI 路由和会话依赖"]
  http --> svc["应用服务"]
  http --> read["接口读查询与响应组装"]
  http --> io["模型、图片、文件适配器"]
  cli["运营命令行"] --> svc
  svc --> rules["独立规则与校验"]
  svc --> audit["事务内审计"]
  svc --> models["ORM 注册表"]
  read --> models
  audit --> models
  io --> rules
  io --> upstream["配置的上游或本地扫描器"]
  models --> engine["数据库连接与会话"]
  migration["Alembic"] --> models
  engine --> pg["PostgreSQL"]
```

### 依赖变化

| 指标 | 分层前 | 分层后 |
|---|---:|---:|
| Python 模块含迁移入口 | 26 | 65 |
| Python 项目内直接导入关系 | 123 | 314 |
| 除应用组装入口外，直接引用路由模块的关系 | 65 | 0 |
| 处于循环引用中的 Python 模块 | 9 | 0 |
| 迁移入口可达的项目模块，含入口本身 | 24 | 9 |
| JavaScript 模块 | 18 | 27 |
| 除主入口外直接引用订单页的模块 | 7 | 0 |
| 登录入口依赖的脚本含导航 | 18 | 7 |
| 上述脚本的未压缩字节数 | 385,620 | 75,111 |

Python 扫描包含 `aix` 和 `migrations/env.py`，包含函数内的显式导入。JavaScript 扫描涵盖静态导入与使用相对路径字面量的动态导入。模块拆细后文件数和显式导入总数增加。重点验证依赖方向、故障影响范围和业务一致性。当前登录脚本按 `main.js`、`navigation.js`、`i18n.js`、`regions.js`、`supplier-ui.js`、`network.js` 和 `storage.js` 的源码字节计算。不含图片、CSS、字典和登录后脚本，不能换算成线上响应时间。

分层前的同一循环引用组涉及 `attachments`、`audit`、`catalog`、`fulfillment`、`identity`、`procurement`、`regions`、`token` 和 `token_stream`。现在附件、身份、商品、订单、预留和计量共享服务或映射。新增页面复用 `product-ui.js`、`order-ui.js`、`pricing.js` 和 `navigation.js`，由 `main.js` 选择要加载的业务页面。当前买方导航沿用 URL。市场首页和供应商分别进入 `market.js` 的 `renderMarket` 和 `renderSuppliers`，解决方案直接加载 `solutions.js`，商品比较仍按需加载。工作区核验通过后，主菜单在业务脚本下载期间保持可用。已切换页面会忽略迟到结果。

## 业务一致性与故障处理

| 场景 | 核对点 | 相关回归 |
|---|---|---|
| 询价与接受报价 | 按原次序锁询价、核对买方企业角色、授权和地区，确认产品版本和时效，同一报价重复提交保持幂等 | `aix_concurrency_membership`、`aix_concurrency_quotes`、`aix_buyer_catalog` |
| GPU 预留 | 在资源锁内重算可用量，时间窗口采用左闭右开，相邻时段先释放。全额退款后已开通的资源进入复核。 | `aix05_compute`、`aix_concurrency_gpu`、`aix06_after_sales` |
| 回单和退款 | 核验订单、金额、币种与独立附件。保持渠道流水与退款引用的唯一性，失败事务回滚。 | `aix03_trade`、`aix_concurrency_money`、`aix_buyer_fulfillment` |
| 模型调用 | 先记录待处理项再进行外部调用，返回后按订单和用量 ID 复核，重复响应不得重复结算。结算参数不携带密钥或地址。 | `aix04_gateway`、`aix10_stream`、`aix10_image_model`、`aix_concurrency_token` |
| 启动及探针 | 代码目录与数据库各须单一版本且相同，接单开关必须存在。数据库连接池超时两种探针均报 503。启动后仅扫描器故障时，就绪报 503，存活仍为 200。 | `aix_schema`、`aix07_web` |
| 市场和地区 | 当前产品版本、供应授权及核验依据和模型处理地点一致。开关与实际写事务串行，个人偏好不修改组织政策 | `aix_market_intake`、`aix_region_review`、`aix_capacity_versions` |
| 运营与平台财务 | 限制账户动作，交接采用异常复合键与版本，职责变化使旧会话失效 | `aix_operations`、`aix_operations_browser` |
| 现场异常 | 代理误回 HTML、请求超时、存储受限或磁盘包变化时保留错误提示，业务写入不自动重放 | `aix_network_browser`、`aix_release`、`aix_preflight` |
| 页面模块失败 | 订单、比较或解决方案加载失败时仅在当前区域提示刷新。仍能登录和切换页面，刷新时不会自动重发交易。 | `aix_buyer_navigation`、`aix_page_isolation`、`aix_market_filters` |

## 依赖版本与维护

Python 声明为 `>=3.12`。下表来自 [pyproject.toml](../pyproject.toml) 和 [uv.lock](../uv.lock)。新声明的 AnyIO 和 Starlette 是已有直接导入，本轮沿用原锁文件的全部 28 个第三方包及对应文件哈希。数据库驱动由 SQLAlchemy 使用 `postgresql+psycopg` 加载。前端使用原生 ES 模块。Node、Playwright、Chromium 和 WebKit 属于本机验证工具。

| 直接声明 | 锁定版本 | 用途 | 直接依赖及已启用的扩展 |
|---|---|---|---|
| `alembic>=1.15,<2` | 1.20.1 | 数据库版本管理与迁移 | mako、sqlalchemy、typing-extensions |
| `anyio>=4.1,<5` | 4.16.0 | 流式请求的并发任务、取消与收尾 | idna、typing-extensions * |
| `fastapi>=0.115,<1` | 0.165.0 | API 路由、参数校验及依赖注入 | annotated-doc、anyio、opentelemetry-api、pydantic、starlette、typing-extensions、typing-inspection |
| `httpx>=0.28,<1` | 0.28.1 | 模型网关 HTTP 客户端 | anyio、certifi、httpcore、idna |
| `pillow>=12.3,<13` | 12.3.0 | 上传封面解码、尺寸与格式处理 | — |
| `psycopg[binary]>=3.2,<4` | 3.3.9 | SQLAlchemy 的 PostgreSQL 驱动，启用 binary 额外包 | typing-extensions *、tzdata *、psycopg-binary * |
| `pydantic[email]>=2.10,<3` | 2.14.3 | 请求和响应模型、金额与业务参数校验，启用 email 额外包 | annotated-types、pydantic-core、typing-extensions、typing-inspection、email-validator |
| `sqlalchemy>=2.0,<2.1` | 2.0.58 | 映射、数据库查询、事务和行锁 | greenlet *、typing-extensions |
| `starlette>=1.6,<2` | 1.10.0 | 请求异常、线程池与 ASGI 流式接口 | anyio、typing-extensions * |
| `uvicorn>=0.34,<1` | 0.54.0 | 本机 ASGI 服务入口 | click、h11 |

带星号的依赖受系统平台、解释器或 Python 版本条件约束。全量条件以锁文件为准。`psycopg[binary]` 启用 `psycopg-binary`，`pydantic[email]` 启用 `email-validator`。

| 间接依赖 | 锁定版本 | 直接使用方 | 用途 |
|---|---|---|---|
| `annotated-doc` | 0.0.7 | fastapi | 类型注解文档 |
| `annotated-types` | 0.8.0 | pydantic | 类型约束 |
| `certifi` | 2026.10.23 | httpx、httpcore | 证书信任根 |
| `click` | 8.5.1 | uvicorn | 命令行参数处理 |
| `dnspython` | 2.9.2 | email-validator | 邮箱校验的 DNS 支持 |
| `email-validator` | 2.4.0 | pydantic | 邮箱格式与规范化 |
| `greenlet` | 3.5.6 | sqlalchemy | SQLAlchemy 运行支持 |
| `h11` | 0.16.0 | uvicorn、httpcore | HTTP/1.1 协议 |
| `httpcore` | 1.0.9 | httpx | HTTP 连接和传输 |
| `idna` | 3.20 | anyio、httpx、email-validator | 域名编码处理 |
| `mako` | 1.4.3 | alembic | 迁移脚本模板 |
| `markupsafe` | 3.0.4 | mako | 模板转义 |
| `opentelemetry-api` | 1.45.2 | fastapi | 框架的观测 API |
| `psycopg-binary` | 3.3.9 | psycopg | PostgreSQL 驱动二进制支持 |
| `pydantic-core` | 2.50.4 | pydantic | 模型校验核心 |
| `typing-extensions` | 4.16.0 | alembic、anyio、fastapi、psycopg、pydantic、sqlalchemy、starlette、opentelemetry-api、pydantic-core、typing-inspection | Python 类型扩展 |
| `typing-inspection` | 0.4.5 | fastapi、pydantic | 类型信息解析 |
| `tzdata` | 2026.6 | psycopg | Windows 时区数据 |

### 本机核对

在项目根目录及已配置依赖的本机测试环境运行下列检查。前四条不需要数据库。第五条仅用于按测试说明迁移、授权并标记的独立合成库。

```powershell
uv lock --check --offline --no-python-downloads
python -B -m alembic heads
python -B -m tests.aix_layers
python -B -m tests.aix_rules
python -B -m tests.aix_schema
```

应用通过 `DATABASE_URL` 或 `DATABASE_URL_FILE` 取得连接配置。模型凭据使用既有配置来源。上传扫描由本机 `AIX_CLAMD_PORT` 或已配置的 `AIX_CLAMSCAN` 承担。请勿在文档、测试报告或状态日志中记录凭据值。开发启动与试点操作详见[项目入口](../README.md)和[运行说明](pilot-operations.md)。

## 逐文件索引

表中接口数按 OpenAPI 公开的方法与路径组合统计，共 107 条路径、130 项操作和 147 个数据结构。`portal.py` 额外提供静态入口，不在业务操作数中。依赖指向实际源文件，包入口包括为集中注册而导入的映射。

### 后端、迁移与共享规则

| 文件 | 所属层 | 主要职责 | API 操作 |
|---|---|---|---|
| [attachments](../aix/attachments.py) | HTTP 接口 | 上传、列举与下载订单和供应方附件 | 6 |
| [catalog](../aix/catalog.py) | HTTP 接口 | 供应档案、资质、审核、商品发布和全局与分市场接单 | 21 |
| [covers](../aix/covers.py) | HTTP 接口 | 校验并处理商品封面，核对上传前后身份 | 3 |
| [dependencies](../aix/dependencies.py) | HTTP 接口 | 解析会话、工作台、组织范围及运营身份，注入数据库会话 | — |
| [error_codes](../aix/error_codes.py) | HTTP 接口 | API 错误码与双语提示映射 | — |
| [fulfillment](../aix/fulfillment.py) | HTTP 接口 | 算力资源登记、换证、权属核验、实际开通及 SLA 事件 | 10 |
| [identity](../aix/identity.py) | HTTP 接口 | 注册、登录、个人身份、成员、企业及邀请 | 19 |
| [market](../aix/market.py) | HTTP 接口 | 市场目录、双市场检索与特定租期可用报价 | 5 |
| [messages](../aix/messages.py) | HTTP 接口 | 询价会话、工作台消息与已读状态 | 5 |
| [operations](../aix/operations.py) | HTTP 接口 | 异常队列、分组计数、认领和交接 | 2 |
| [portal](../aix/portal.py) | HTTP 接口 | 注册桌面、移动入口及允许公开的静态资源 | — |
| [procurement](../aix/procurement.py) | HTTP 接口 | 采购接口参数、授权依赖、展示模型、读查询和账单导出 | 30 |
| [purchasing](../aix/purchasing.py) | HTTP 接口 | 企业采购分析、预算及分币种 Wallet 接口 | 4 |
| [regions](../aix/regions.py) | HTTP 接口 | 用户偏好、组织目录、地区政策、供应范围与商品复核 | 8 |
| [supplier_analytics](../aix/supplier_analytics.py) | HTTP 接口 | 供应侧业务统计与分析 | 1 |
| [supplier_monitor](../aix/supplier_monitor.py) | HTTP 接口 | 供应侧订单、资源和履约监控 | 5 |
| [token](../aix/token.py) | HTTP 接口 | 文本模型调用、用量查询和人工复核 | 5 |
| [token_image](../aix/token_image.py) | HTTP 接口 | 图片模型请求与计量响应 | 1 |
| [token_stream](../aix/token_stream.py) | HTTP 接口 | 流式响应、断连处理与计量收尾 | — |
| [trust](../aix/trust.py) | HTTP 接口 | 公开资料、审核依据和服务指标 | 1 |
| [uploads](../aix/uploads.py) | HTTP 接口 | HTTP 文件名、体积、类型及文件签名校验，注入扫描器 | — |
| [errors](../aix/errors.py) | 业务异常 | 已知业务拒绝及稳定的状态和错误描述 | — |
| [domain](../aix/domain/__init__.py) | 业务规则 | 独立业务规则及输入输出结构 | — |
| [domain.catalog](../aix/domain/catalog.py) | 业务规则 | 双市场规格、价格单位与商品目录校验 | — |
| [domain.compute](../aix/domain/compute.py) | 业务规则 | 服务时段及重叠租期峰值占用计算 | — |
| [domain.operations](../aix/domain/operations.py) | 业务规则 | 异常类型、带时区的时间与交接参数 | — |
| [domain.regions](../aix/domain/regions.py) | 业务规则 | 地区编码、个人选择及实际资格判断 | — |
| [domain.trade](../aix/domain/trade.py) | 业务规则 | 采购输入、数量与租期、报价舍入、费用和支付字段规范 | — |
| [domain.usage](../aix/domain/usage.py) | 业务规则 | 模型响应校验、用量结构和不含密钥的结算参数 | — |
| [domain.wallet](../aix/domain/wallet.py) | 业务规则 | 按时间、事件和市场汇总净额、趋势与分页 | — |
| [adapters](../aix/adapters/__init__.py) | 外部适配 | 对接模型提供方及文件扫描器 | — |
| [adapters.images](../aix/adapters/images.py) | 外部适配 | 图片模型响应大小、格式和 PNG 完整性验证 | — |
| [adapters.provider](../aix/adapters/provider.py) | 外部适配 | 上游连接配置与文本请求，限制密钥传播范围 | — |
| [adapters.scanner](../aix/adapters/scanner.py) | 外部适配 | 本机 clamd 或 clamscan 文件扫描 | — |
| [audit](../aix/audit.py) | 审计 | 绑定请求关联信息并在当前事务中追加审计记录 | — |
| [aix](../aix/__init__.py) | 应用入口 | Python 应用包入口 | — |
| [__main__](../aix/__main__.py) | 应用入口 | 本机命令行服务与运营账户入口 | — |
| [main](../aix/main.py) | 应用入口 | 组装路由、生命周期、健康检查、请求追踪与运行检查 | 4 |
| [services](../aix/services/__init__.py) | 应用服务 | 业务用例与跨接口的数据库操作 | — |
| [services.accounts](../aix/services/accounts.py) | 应用服务 | 账户凭据、主体角色和可选工作台 | — |
| [services.after_sales](../aix/services/after_sales.py) | 应用服务 | 争议、退款申请及确认、全额退款后的算力复核 | — |
| [services.billing](../aix/services/billing.py) | 应用服务 | 核验付款、账单金额和支付状态、图片计量归集 | — |
| [services.catalog_review](../aix/services/catalog_review.py) | 应用服务 | 按买方、商品、部署地区和租期复核交易前提 | — |
| [services.catalog](../aix/services/catalog.py) | 应用服务 | 商品发布条件、授权证据、供应访问与接单开关 | — |
| [services.documents](../aix/services/documents.py) | 应用服务 | 解析附件引用，核对订单、供应商和附件种类 | — |
| [services.metrics](../aix/services/metrics.py) | 应用服务 | 计算供应商可公开的真实服务指标 | — |
| [services.operations](../aix/services/operations.py) | 应用服务 | 异常队列查询、跟进时限、交接与在途状态复核 | — |
| [services.orders](../aix/services/orders.py) | 应用服务 | 组织范围过滤、订单读取与锁定、授权及状态变更 | — |
| [services.quotes](../aix/services/quotes.py) | 应用服务 | 询价、再次采购、拒绝、报价快照与并发成交 | — |
| [services.regions](../aix/services/regions.py) | 应用服务 | 读取及锁定现行地区政策与供应资料，调用同一资格规则 | — |
| [services.reservations](../aix/services/reservations.py) | 应用服务 | 预留占用窗口、资源锁、容量确认、释放和过期 | — |
| [services.settlement](../aix/services/settlement.py) | 应用服务 | 合同归档与确认、回单核验、履约、交付验收与结单 | — |
| [services.usage](../aix/services/usage.py) | 应用服务 | 模型调用配额预留、调用配置固定、锁定同一订单的计量记录后结算 | — |
| [services.wallet](../aix/services/wallet.py) | 应用服务 | 按组织、币种和时段读取独立资金事件与真实凭证 | — |
| [db](../aix/db.py) | 数据库 | 数据库连接、会话、迁移版本与受限角色核验 | — |
| [models](../aix/models/__init__.py) | 数据模型 | 向应用及 Alembic 提供统一的 SQLAlchemy 映射集合 | — |
| [models.catalog](../aix/models/catalog.py) | 数据模型 | 供应商、资质、商品、接单控制 | — |
| [models.fulfillment](../aix/models/fulfillment.py) | 数据模型 | GPU 资源、预留、开通、SLA 及模型计量 | — |
| [models.identity](../aix/models/identity.py) | 数据模型 | 账户、会话、主体、企业成员、邀请 | — |
| [models.records](../aix/models/records.py) | 数据模型 | 审计、异常跟进、附件、询价消息与已读记录 | — |
| [models.trade](../aix/models/trade.py) | 数据模型 | 询价、报价、订单、合同、收付款、争议、退款与预算 | — |
| [migrations.env](../migrations/env.py) | 迁移 | 只装载连接配置与模型元数据的 Alembic 执行入口 | — |
| [readiness](../aix/readiness.py) | 运行配置 | 安装、扫描、岗位、地区与市场开放条件检查 | — |
| [release](../aix/release.py) | 运行配置 | 读取版本和核对发布清单、程序文件、迁移及依赖摘要 | — |
| [settings](../aix/settings.py) | 运行配置 | 读取环境变量或凭据文件，拒绝双重来源，选择本地服务事件循环 | — |

### 共享 Web 应用

| 文件 | 所属层 | 主要职责 | 按需导入 |
|---|---|---|---|
| [analytics.js](../AIX-UI-SVG-Sources/app/analytics.js) | 业务页面 | 供应端数据分析 | — |
| [compare.js](../AIX-UI-SVG-Sources/app/compare.js) | 业务页面 | 以商品编号组织的横向比较及分项询价 | — |
| [market-search.js](../AIX-UI-SVG-Sources/app/market-search.js) | 业务页面 | 市场页共用的加载与失败提示、商品返回位置、检索表单和计价筛选 | — |
| [market.js](../AIX-UI-SVG-Sources/app/market.js) | 业务页面 | 市场首页、供应商列表和主页、API 与 GPU 商品列表 | compare.js |
| [mobile-trade.js](../AIX-UI-SVG-Sources/app/mobile-trade.js) | 业务页面 | 移动商品及询价表单 | — |
| [monitor.js](../AIX-UI-SVG-Sources/app/monitor.js) | 业务页面 | 供应端监控与履约信息 | — |
| [notifications.js](../AIX-UI-SVG-Sources/app/notifications.js) | 业务页面 | 工作台通知与会话列表 | — |
| [operations.js](../AIX-UI-SVG-Sources/app/operations.js) | 业务页面 | 异常、岗位、接单和安装状态 | region-review.js、catalog-checks.js |
| [catalog-checks.js](../AIX-UI-SVG-Sources/app/catalog-checks.js) | 业务页面 | 查询商品、组织条件、上游和可订卡数 | — |
| [region-review.js](../AIX-UI-SVG-Sources/app/region-review.js) | 业务页面 | 按组织和商品复核地区依据与版本 | — |
| [orders.js](../AIX-UI-SVG-Sources/app/orders.js) | 业务页面 | 订单、履约详情及运营处理 | — |
| [solutions.js](../AIX-UI-SVG-Sources/app/solutions.js) | 业务页面 | 方案与估算对照，按页面加载 | — |
| [supplier.js](../AIX-UI-SVG-Sources/app/supplier.js) | 业务页面 | 供应商工作台、商品与资质管理 | — |
| [trade.js](../AIX-UI-SVG-Sources/app/trade.js) | 业务页面 | 商品详情、询报价流程及会话 | — |
| [wallet.js](../AIX-UI-SVG-Sources/app/wallet.js) | 业务页面 | 账单、月度净额、预算和采购分析 | — |
| [network.js](../AIX-UI-SVG-Sources/app/network.js) | 共享组件 | 对请求及读取响应体统一计时和取消 | — |
| [storage.js](../AIX-UI-SVG-Sources/app/storage.js) | 共享组件 | 区分标签页和偏好，存储受限时只在页面内暂存 | — |
| [i18n.js](../AIX-UI-SVG-Sources/app/i18n.js) | 共享组件 | 双语字典、金额日期格式和 DOM 本地化 | — |
| [icons.js](../AIX-UI-SVG-Sources/app/icons.js) | 共享组件 | 公共图标 | — |
| [listing.js](../AIX-UI-SVG-Sources/app/listing.js) | 共享组件 | 商品公开字段、报价信息及询价上下文 | — |
| [order-ui.js](../AIX-UI-SVG-Sources/app/order-ui.js) | 共享组件 | 订单状态、时间、分页、报价明细和共享表单 | — |
| [pricing.js](../AIX-UI-SVG-Sources/app/pricing.js) | 共享组件 | 价格精度、数量校验、用量表单与 GPU 租期估算 | — |
| [product-ui.js](../AIX-UI-SVG-Sources/app/product-ui.js) | 共享组件 | 规格摘要、封面加载、放大与缺图回退 | — |
| [regions.js](../AIX-UI-SVG-Sources/app/regions.js) | 共享组件 | 地区展示、选择与采购条件 | — |
| [supplier-ui.js](../AIX-UI-SVG-Sources/app/supplier-ui.js) | 共享组件 | 供应商导航、趋势和筛选控件 | — |
| [main.js](../AIX-UI-SVG-Sources/app/main.js) | 工作台 | 登录、会话、工作台切换、页面分派与过期请求检查 | market.js、monitor.js、navigation.js、notifications.js、operations.js、orders.js、solutions.js、supplier.js、trade.js、wallet.js |
| [navigation.js](../AIX-UI-SVG-Sources/app/navigation.js) | 工作台 | 导航、移动容器、商品返回路径与选购条件、局部加载失败提示 | — |

## 迁移与回退

当前版本要求 `0022`。先在隔离环境重放备份和升级，再按[受控试点与商用核验](AIX-受控试点与商用核验.md)审批停写、迁移和重新授权。前后端同批切换。出现问题先阻止新增业务，保护订单、账单、附件及审计。回退代码和回退数据库是两个动作，升级后的库无法直接运行 `0021` 原应用。不要用仓库提交号覆盖已有工作树。
