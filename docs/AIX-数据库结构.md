# AiX 数据库结构与字段字典

适用于 PostgreSQL 17 和 Alembic `0022`。本表按本机隔离迁移库的 `public` 系统目录核对，仅描述结构。业务模型从 [aix/models](../aix/models/__init__.py) 注册，迁移入口为 [migrations/env.py](../migrations/env.py)。分层后的入口与依赖方向见[项目架构与依赖](AIX-分层架构与依赖.md)。

| 范围 | 表 | 字段 | 主键 | 外键 | 唯一约束 | 检查约束 | 物理索引 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 业务数据 | 29 | 251 | 29 | 48 | 8 | 17 | 61 |
| Alembic 管理 | 1 | 1 | 1 | 0 | 0 | 0 | 1 |

业务列中 67 列可空。61 个索引含 29 个主键索引、8 个唯一约束索引、1 个部分唯一索引和 23 个普通索引。两条自增序列为 `audit_logs_id_seq` 与 `rfq_messages_id_seq`。本版无自定义触发器。

## 主干关系

箭头从引用表指向目标表。下图只画常用路径，每个表的字段区列出全部外键。表间关系可以成环，代码模块的导入图保持无环。

```mermaid
flowchart LR
  memberships --> users
  memberships --> organizations
  auth_sessions --> users
  suppliers --> organizations
  supplier_evidence --> suppliers
  products --> suppliers
  products --> supplier_evidence
  rfqs --> products
  rfqs --> organizations
  quotes --> rfqs
  orders --> quotes
  orders --> rfqs
  rfqs -. reorder_of_order_id .-> orders
  order_contracts --> orders
  order_payment_receipts --> orders
  order_payment_receipts --> attachments
  order_payments --> orders
  order_refunds --> orders
  order_disputes --> orders
  exception_followups --> orders
  exception_followups --> users
  token_usage --> orders
  compute_resources --> products
  compute_reservations --> compute_resources
  compute_reservations --> orders
  compute_provisions --> compute_resources
  compute_provisions --> orders
  compute_sla_events --> orders
  attachments --> orders
  attachments --> suppliers
  rfq_messages --> rfqs
```

### 从业务定位数据

| 要核对的事情 | 从哪里开始 | 需要一起核对的条件 |
|---|---|---|
| 谁有权看订单 | `auth_sessions` → `users` → `memberships` / `organizations` | 当前主体、工作台、个人身份及角色。`auth_sessions.organization_id` 是会话选择，没有组织外键，路由须重新验权。 |
| 某条线能否接新单 | `pilot_intake`、`market_intake` | 结合 `AIX_MARKET_MODE`、全局开关和对应市场开关，暂停原因和操作人另见审计记录。 |
| 商品能否采购 | `products` → `suppliers` → `organizations` 及 `supplier_evidence` | 用户偏好、组织政策、授权有效性、已核准的供应范围与实际地区。组织注册地、服务覆盖与物理部署分别核验。 |
| 同一询价为何只成交一次 | `rfqs` → `quotes` → `orders` | 接受报价时锁询价行，数据库同时为 `orders.rfq_id`、`orders.quote_id` 设唯一约束。重复接受同一报价返回原订单。 |
| 重新采购 | `rfqs.reorder_of_order_id` → `orders.id` | 可空来源外键与 `orders.rfq_id` 形成双向引用。映射用命名外键和 `use_alter` 描述。重新采购需要新核验与报价。 |
| 付款与退款如何对账 | `order_payment_receipts` → `order_payments` → `order_refunds` | 一条已核验付款可对应多次退款。先分开取付款、退款，再合并事件，避免多次退款把原付款重复相加。 |
| 为何账单和 Wallet 数字不同 | `orders`、`order_payments`、`order_refunds` | 原单账单按已处理退款对账。Wallet 取同组织、同币种、UTC 月份，按 `verified_at` 计已付，按 `received_at` 计到账退款。缺少到账日的历史退款按确认月单列待核对，保留凭证，不抵扣任何月份的净额。待付和待核验另列。 |
| GPU 还有多少卡 | `compute_resources` → `compute_reservations`、`compute_provisions` | 当前审核版本的可订数取租期内资源卡数减去同时占用峰值。已开通后用实际开通记录计占用，避免重复扣卡。已运行时长和实际负载是不同指标。 |
| 模型调用计量 | `orders` → `token_usage` | 调用键只在本订单内唯一。结算同时匹配订单和调用记录，未核实的返回进入复核。上游成本、客户用量与预付账单分别统计。 |

### 不由外键表达的关系

- `quotes.snapshot` 和 `orders.snapshot` 保存交易时资料。显示历史订单和导出账单时，不能用当前目录价格、估算价格或当前资质覆盖快照。
- `reference` / `evidence_ref` 可以是 `attachment:` 引用。必须解析后按主体、订单、文件类型与角色复核。没有真实附件时不能生成下载入口。`attachments.data` 与 `products.cover_image` 均为二进制字段。
- `audit_logs.entity_type` 与 `entity_id` 共同定位不同种类的业务对象。`inbox_reads.item_id` 要结合工作台和消息类别解释。二者均不能代替业务授权。
- `products.market_info` 只提供比较信息。`region_scope` 绑定供应方注册地、商品版本、部署说明与经核验的范围，变化后需要复核。`users.supplier_regions` 未设置与主动选择空集不同。严格的地区要求下，未知地区不能视为匹配。
- 目录单价为 `numeric(20,8)`，采购数量为 `numeric(12,3)`。正式金额使用十进制定点运算，先将小计按四舍五入保留两位再计明细费用。`numeric(23,2)` 用于订单、报价、付款、退款等金额，具体精度以字段表为准。

## 结构索引

| 模块 | 表 | 字段 | 外键 | 索引 | 主要用途 |
|---|---|---:|---:|---:|---|
| 身份与组织 | [users](#users) | 6 | 0 | 2 | 登录账户 |
| 身份与组织 | [auth_sessions](#auth_sessions) | 5 | 1 | 2 | 会话与当前身份 |
| 身份与组织 | [organizations](#organizations) | 6 | 1 | 2 | 采购与供应主体 |
| 身份与组织 | [memberships](#memberships) | 3 | 2 | 2 | 企业成员角色 |
| 身份与组织 | [organization_invitations](#organization_invitations) | 7 | 1 | 1 | 企业邀请 |
| 供应与目录 | [suppliers](#suppliers) | 7 | 1 | 3 | 供应商档案 |
| 供应与目录 | [supplier_evidence](#supplier_evidence) | 7 | 1 | 2 | 供应授权材料 |
| 供应与目录 | [products](#products) | 16 | 2 | 3 | 双市场商品 |
| 供应与目录 | [pilot_intake](#pilot_intake) | 4 | 0 | 1 | 试点接单开关 |
| 供应与目录 | [market_intake](#market_intake) | 4 | 0 | 1 | 分市场接单开关 |
| 附件与记录 | [exception_followups](#exception_followups) | 9 | 2 | 1 | 异常跟进记录 |
| 采购与资金 | [rfqs](#rfqs) | 11 | 4 | 3 | 询价单 |
| 采购与资金 | [quotes](#quotes) | 7 | 1 | 2 | 正式报价 |
| 采购与资金 | [orders](#orders) | 12 | 5 | 5 | 成交订单 |
| 采购与资金 | [order_contracts](#order_contracts) | 7 | 1 | 1 | 合同与双方确认 |
| 采购与资金 | [order_payment_receipts](#order_payment_receipts) | 13 | 4 | 3 | 付款回单与审核 |
| 采购与资金 | [order_payments](#order_payments) | 10 | 2 | 2 | 已核验付款 |
| 采购与资金 | [order_disputes](#order_disputes) | 7 | 1 | 2 | 履约争议 |
| 采购与资金 | [order_refunds](#order_refunds) | 11 | 1 | 3 | 退款与到账记录 |
| 采购与资金 | [procurement_budgets](#procurement_budgets) | 4 | 1 | 1 | 月度预算 |
| 算力与计量 | [compute_resources](#compute_resources) | 12 | 2 | 2 | GPU 资源登记 |
| 算力与计量 | [compute_reservations](#compute_reservations) | 7 | 2 | 2 | GPU 卡数预留 |
| 算力与计量 | [compute_provisions](#compute_provisions) | 10 | 3 | 2 | GPU 实际开通 |
| 算力与计量 | [compute_sla_events](#compute_sla_events) | 6 | 1 | 2 | 服务事件 |
| 算力与计量 | [token_usage](#token_usage) | 28 | 1 | 3 | 模型调用与用量 |
| 附件与记录 | [attachments](#attachments) | 11 | 3 | 3 | 交易与资质附件 |
| 附件与记录 | [audit_logs](#audit_logs) | 9 | 1 | 2 | 业务审计轨迹 |
| 附件与记录 | [rfq_messages](#rfq_messages) | 7 | 2 | 2 | 询价会话消息 |
| 附件与记录 | [inbox_reads](#inbox_reads) | 5 | 2 | 1 | 工作台已读位置 |
| 迁移版本 | [alembic_version](#alembic_version) | 1 | 0 | 1 | Alembic 版本 |

## 授权和读取约定

[运行角色授权脚本](../ops/grant-runtime.sql) 由独立数据库所有者在批准的初始化或迁移中执行。Web 使用受限角色，不能修改迁移版本、建表、截断表或改写审计与附件。仅会话和成员表允许删除。接单开关只开放指定列更新。下面逐表列出本机合成库实际授予的列权限，`INSERT` 序列还需要 `USAGE`。数据库授权不能替代工作台和交易主体的业务校验。

`varchar(n)` 对应 PostgreSQL 的 `character varying(n)`，`timestamptz` 表示带时区的时间。表内“可空”描述数据库约束，业务校验可以更严格。默认值只列数据库服务端默认值，未列出的 UUID、当前时间和初始状态可能由应用层设置。复合主键中的“主键”指组成部分。主键与唯一约束已包含其索引，下方只另列独立索引。

## users

**登录账户** · [User](../aix/models/identity.py) · 6 列 · 2 个索引

一个邮箱对应一个账号。个人意向与组织采购政策分别维护。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `email` | `varchar(254)` | 否 | 唯一 | 邮箱 |
| `password_hash` | `varchar(100)` | 否 | — | 口令摘要 |
| `is_operator` | `boolean` | 否 | — | 平台运营标记 |
| `supplier_regions` | `json` | 是 | — | 个人供应地区选择，未设置与空列表含义不同 |
| `operator_duty` | `varchar(16)` | 是 | — | 平台员工职责，普通用户为空。历史平台管理员为空，分工后为 operations、finance 或 disabled |

- 检查 `ck_users_operator_duty` 要求仅平台账号可设置职责，值限定为 operations、finance、disabled。
- `uq_users_email` 规定 `UNIQUE (email)`。
- `users_pkey` 规定 `PRIMARY KEY (id)`。
- 引用本表的字段有 [auth_sessions.user_id](#auth_sessions)、[organizations.personal_owner_id](#organizations)、[memberships.user_id](#memberships)、[exception_followups.owner_id](#exception_followups)、[order_payment_receipts.reviewed_by](#order_payment_receipts)、[order_payment_receipts.submitted_by](#order_payment_receipts)、[order_payments.verified_by](#order_payments)、[compute_resources.verified_by](#compute_resources)、[attachments.uploaded_by](#attachments)、[audit_logs.actor_id](#audit_logs)、[rfq_messages.sender_user_id](#rfq_messages)、[inbox_reads.user_id](#inbox_reads)。

## auth_sessions

**会话与当前身份** · [LoginSession](../aix/models/identity.py) · 5 列 · 2 个索引

只持有令牌摘要。工作台选择不授予永久权限，每次请求按当前成员身份重新核对。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `token_hash` | `varchar(64)` | 否 | 主键 | 令牌摘要 |
| `user_id` | `varchar(36)` | 否 | → [users.id](#users) | 关联账户 |
| `expires_at` | `timestamptz` | 否 | — | 到期时间 |
| `organization_id` | `varchar(36)` | 是 | — | 当前工作台组织，切换和访问时复核 |
| `workspace` | `varchar(20)` | 是 | — | 工作台身份 |

- `auth_sessions_pkey` 规定 `PRIMARY KEY (token_hash)`。
- 索引 `ix_auth_sessions_user_id` 覆盖 `(user_id)`。

## organizations

**采购与供应主体** · [Organization](../aix/models/identity.py) · 6 列 · 2 个索引

企业与个人有不同归属约束。组织采购政策不会因个人偏好而放宽。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `name` | `varchar(120)` | 否 | — | 名称 |
| `registration_country` | `varchar(2)` | 是 | — | 主体注册国家或地区编码 |
| `personal_owner_id` | `varchar(36)` | 是 | 唯一 · → [users.id](#users) | 个人主体所属账户，企业为空 |
| `personal_access` | `varchar(8)` | 是 | — | 个人主体已开通的业务身份 |
| `procurement_regions` | `json` | 是 | — | 组织采购政策，含买方、供应方及部署地区规则 |

- 检查 `ck_organizations_personal_access` 要求企业两列均空，个人同时填写所属用户及 buyer、supplier 或 both。
- `organizations_pkey` 规定 `PRIMARY KEY (id)`。
- `uq_organizations_personal_owner_id` 规定 `UNIQUE (personal_owner_id)`。
- 引用本表的字段有 [memberships.organization_id](#memberships)、[organization_invitations.organization_id](#organization_invitations)、[suppliers.organization_id](#suppliers)、[rfqs.buyer_organization_id](#rfqs)、[rfqs.supplier_organization_id](#rfqs)、[orders.buyer_organization_id](#orders)、[orders.supplier_organization_id](#orders)、[procurement_budgets.organization_id](#procurement_budgets)、[inbox_reads.organization_id](#inbox_reads)。

## memberships

**企业成员角色** · [Membership](../aix/models/identity.py) · 3 列 · 2 个索引

同一组织内一名用户对应一个成员角色。身份切换与撤权重新读取成员关系。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `organization_id` | `varchar(36)` | 否 | 主键 · → [organizations.id](#organizations) | 所属或当前组织 |
| `user_id` | `varchar(36)` | 否 | 主键 · → [users.id](#users) | 关联账户 |
| `role` | `varchar(16)` | 否 | — | 成员或受邀角色 |

- `memberships_pkey` 规定 `PRIMARY KEY (organization_id, user_id)`。
- 索引 `ix_memberships_user_id` 覆盖 `(user_id)`。

## organization_invitations

**企业邀请** · [OrganizationInvitation](../aix/models/identity.py) · 7 列 · 1 个索引

邀请按目标邮箱核对，接受、撤销和过期分别判断。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `token_hash` | `varchar(64)` | 否 | 主键 | 令牌摘要 |
| `organization_id` | `varchar(36)` | 否 | → [organizations.id](#organizations) | 所属或当前组织 |
| `email` | `varchar(254)` | 否 | — | 受邀邮箱 |
| `role` | `varchar(16)` | 否 | — | 成员或受邀角色 |
| `expires_at` | `timestamptz` | 否 | — | 到期时间 |
| `accepted_at` | `timestamptz` | 是 | — | 接受时间 |
| `revoked_at` | `timestamptz` | 是 | — | 撤销时间 |

- `organization_invitations_pkey` 规定 `PRIMARY KEY (token_hash)`。

## suppliers

**供应商档案** · [Supplier](../aix/models/catalog.py) · 7 列 · 3 个索引

同一主体在每种市场最多登记一份档案。商品封面和资质另有来源。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `organization_id` | `varchar(36)` | 否 | → [organizations.id](#organizations) | 所属或当前组织 |
| `market` | `varchar(16)` | 否 | — | TOKEN_API 或 COMPUTE |
| `name` | `varchar(120)` | 否 | — | 名称 |
| `status` | `varchar(16)` | 否 | — | 当前状态 |
| `review_reason` | `varchar(500)` | 是 | — | 审核或人工核对原因 |
| `introduction` | `varchar(500)` | 是 | — | 供应商介绍 |

- `suppliers_organization_id_market_key` 规定 `UNIQUE (organization_id, market)`。
- `suppliers_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_suppliers_status` 覆盖 `(status)`。
- 引用本表的字段有 [supplier_evidence.supplier_id](#supplier_evidence)、[products.supplier_id](#products)、[orders.supplier_id](#orders)、[attachments.supplier_id](#attachments)。

## supplier_evidence

**供应授权材料** · [SupplierEvidence](../aix/models/catalog.py) · 7 列 · 2 个索引

记录材料类别、引用、审核和失效时间。商品上架需关联有效的审核依据。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `supplier_id` | `varchar(36)` | 否 | → [suppliers.id](#suppliers) | 关联供应商档案 |
| `kind` | `varchar(24)` | 否 | — | 类别 |
| `reference` | `varchar(500)` | 否 | — | 资质材料引用 |
| `valid_until` | `timestamptz` | 是 | — | 资质有效期 |
| `reviewed_at` | `timestamptz` | 是 | — | 审核时间 |
| `revoked_at` | `timestamptz` | 是 | — | 撤销时间 |

- `supplier_evidence_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_supplier_evidence_supplier_id` 覆盖 `(supplier_id)`。
- 引用本表的字段有 [products.publication_evidence_id](#products)。

## products

**双市场商品** · [Product](../aix/models/catalog.py) · 16 列 · 3 个索引

标价、报价和成交快照分开。展示信息、注册地、服务范围和实际部署地各自核对。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `supplier_id` | `varchar(36)` | 否 | → [suppliers.id](#suppliers) | 关联供应商档案 |
| `name` | `varchar(120)` | 否 | — | 名称 |
| `market` | `varchar(16)` | 否 | — | TOKEN_API 或 COMPUTE |
| `specification` | `json` | 否 | — | 商品规格，按 API 或 GPU 分别校验 |
| `unit` | `varchar(16)` | 否 | — | 计费单位 |
| `currency` | `varchar(3)` | 否 | — | 交易币种 |
| `unit_price` | `numeric(20,8)` | 否 | — | 商品目录单价 |
| `service_region` | `varchar(80)` | 否 | — | 商品服务地区说明 |
| `status` | `varchar(16)` | 否 | — | 当前状态 |
| `version` | `integer` | 否 | — | 当前目录版本 |
| `publication_evidence_id` | `varchar(36)` | 是 | → [supplier_evidence.id](#supplier_evidence) | 当前发布依据 |
| `paused_at` | `timestamptz` | 是 | — | 暂停时间 |
| `cover_image` | `bytea` | 是 | — | 供应方上传并处理后的商品封面 |
| `market_info` | `json` | 是 | — | 行业、粗略位置、上下文、展示价格等公开比较信息 |
| `region_scope` | `json` | 是 | — | 已确认的服务范围和实际部署地区，关联注册地与商品版本 |

- `products_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_products_status` 覆盖 `(status)`。
- 索引 `ix_products_supplier_id` 覆盖 `(supplier_id)`。
- 引用本表的字段有 [rfqs.product_id](#rfqs)、[compute_resources.product_id](#compute_resources)。

## pilot_intake

**试点接单开关** · [PilotIntake](../aix/models/catalog.py) · 4 列 · 1 个索引

唯一控制行的主键固定为 1。启动和就绪检查要求此行存在且开关有值。

运行角色拥有 `SELECT`、`UPDATE (paused, reason, updated_at)` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `integer` | 否 | 主键 | 记录标识 |
| `paused` | `boolean` | 否 | — | 暂停新业务的开关 |
| `reason` | `varchar(500)` | 是 | — | 业务原因 |
| `updated_at` | `timestamptz` | 是 | — | 最近修改时间 |

- 检查 `ck_pilot_intake_singleton` 要求主键必须为 1。
- `pilot_intake_pkey` 规定 `PRIMARY KEY (id)`。

## market_intake

**分市场接单开关** · [MarketIntake](../aix/models/catalog.py) · 4 列 · 1 个索引

每个市场预置一行，记录分市场暂停原因和更新时间。还需同时检查部署模式及全局开关。

运行角色拥有 `SELECT`、`UPDATE (paused, reason, updated_at)` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `market` | `varchar(16)` | 否 | 主键 | TOKEN_API 或 COMPUTE |
| `paused` | `boolean` | 否 | — | 暂停新业务的开关 |
| `reason` | `varchar(500)` | 是 | — | 业务原因 |
| `updated_at` | `timestamptz` | 是 | — | 上一次人工修改时间，初始为空 |

- 检查 `ck_market_intake_market` 要求仅 TOKEN_API 或 COMPUTE。
- `market_intake_pkey` 规定 `PRIMARY KEY (market)`。

## exception_followups

**异常跟进记录** · [ExceptionFollowup](../aix/models/records.py) · 9 列 · 1 个索引

订单、异常种类、发生时间和来源记录共同标识一次异常。队列从业务现状计算，处理后保留历史跟进与审计。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE (due_at, next_step, owner_id, updated_at, version)` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `order_id` | `varchar(36)` | 否 | 主键 · → [orders.id](#orders) | 关联订单 |
| `kind` | `varchar(36)` | 否 | 主键 | 待处理的异常类型 |
| `opened_at` | `timestamptz` | 否 | 主键 | 该次异常出现时间 |
| `record_id` | `varchar(36)` | 否 | 主键 | 来源记录标识，按订单状态识别时为空字符串 |
| `owner_id` | `varchar(36)` | 否 | → [users.id](#users) | 当前跟进人 |
| `due_at` | `timestamptz` | 否 | — | 约定下一步处理期限 |
| `next_step` | `varchar(500)` | 否 | — | 跟进计划 |
| `updated_at` | `timestamptz` | 否 | — | 最近修改时间 |
| `version` | `integer` | 否 | — | 并发修改版本，每次交接或修改递增 |

- 检查 `ck_exception_followups_version_step` 要求修改版本大于零且跟进计划去掉两端空格后非空。
- `exception_followups_pkey` 规定 `PRIMARY KEY (order_id, kind, opened_at, record_id)`。

## rfqs

**询价单** · [RFQ](../aix/models/trade.py) · 11 列 · 3 个索引

询价关联商品和交易双方。再次采购保留来源订单，重新报价和核验资格。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `buyer_organization_id` | `varchar(36)` | 否 | → [organizations.id](#organizations) | 采购主体 |
| `supplier_organization_id` | `varchar(36)` | 否 | → [organizations.id](#organizations) | 供应主体 |
| `product_id` | `varchar(36)` | 否 | → [products.id](#products) | 关联商品 |
| `quantity` | `numeric(12,3)` | 否 | — | 采购数量，具体含义随商品计费单位变化 |
| `requirements` | `varchar(3000)` | 否 | — | 需求说明 |
| `state` | `varchar(24)` | 否 | — | 业务状态 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |
| `compute_schedule` | `json` | 是 | — | GPU 卡数、租期、起止时间 |
| `reorder_of_order_id` | `varchar(36)` | 是 | → [orders.id](#orders) | 再次采购的来源订单 |
| `required_deployment_country` | `varchar(2)` | 是 | — | 采购方明确要求的实际部署或推理地区 |

- `rfqs_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_rfqs_buyer_organization_id` 覆盖 `(buyer_organization_id)`。
- 索引 `ix_rfqs_supplier_organization_id` 覆盖 `(supplier_organization_id)`。
- 引用本表的字段有 [quotes.rfq_id](#quotes)、[orders.rfq_id](#orders)、[rfq_messages.rfq_id](#rfq_messages)。

## quotes

**正式报价** · [Quote](../aix/models/trade.py) · 7 列 · 2 个索引

一次询价可多次报价。接受时须复核授权、版本、地区与有效时间。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `rfq_id` | `varchar(36)` | 否 | → [rfqs.id](#rfqs) | 询价单 |
| `amount` | `numeric(23,2)` | 否 | — | 金额，币种由记录或所属订单确定 |
| `snapshot` | `json` | 否 | — | 报价时的商品版本、单价、费用、交易双方、地区、租期与条款 |
| `state` | `varchar(24)` | 否 | — | 业务状态 |
| `expires_at` | `timestamptz` | 否 | — | 到期时间 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |

- `quotes_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_quotes_rfq_id` 覆盖 `(rfq_id)`。
- 引用本表的字段有 [orders.quote_id](#orders)。

## orders

**成交订单** · [Order](../aix/models/trade.py) · 12 列 · 5 个索引

报价与询价各自唯一。交易凭据引用下单时快照，目录变更不会改写历史金额。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `buyer_organization_id` | `varchar(36)` | 否 | → [organizations.id](#organizations) | 采购主体 |
| `supplier_organization_id` | `varchar(36)` | 否 | → [organizations.id](#organizations) | 供应主体 |
| `supplier_id` | `varchar(36)` | 否 | → [suppliers.id](#suppliers) | 关联供应商档案 |
| `rfq_id` | `varchar(36)` | 否 | 唯一 · → [rfqs.id](#rfqs) | 询价单 |
| `quote_id` | `varchar(36)` | 否 | 唯一 · → [quotes.id](#quotes) | 成交报价 |
| `market` | `varchar(16)` | 否 | — | TOKEN_API 或 COMPUTE |
| `state` | `varchar(24)` | 否 | — | 业务状态 |
| `snapshot` | `json` | 否 | — | 成交时保留的报价快照、报价编号、接受人及总价 |
| `currency` | `varchar(3)` | 否 | — | 交易币种 |
| `amount` | `numeric(23,2)` | 否 | — | 金额，币种由记录或所属订单确定 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |

- `orders_pkey` 规定 `PRIMARY KEY (id)`。
- `orders_quote_id_key` 规定 `UNIQUE (quote_id)`。
- `orders_rfq_id_key` 规定 `UNIQUE (rfq_id)`。
- 索引 `ix_orders_buyer_organization_id` 覆盖 `(buyer_organization_id)`。
- 索引 `ix_orders_supplier_organization_id` 覆盖 `(supplier_organization_id)`。
- 引用本表的字段有 [exception_followups.order_id](#exception_followups)、[rfqs.reorder_of_order_id](#rfqs)、[order_contracts.order_id](#order_contracts)、[order_payment_receipts.order_id](#order_payment_receipts)、[order_payments.order_id](#order_payments)、[order_disputes.order_id](#order_disputes)、[order_refunds.order_id](#order_refunds)、[compute_reservations.order_id](#compute_reservations)、[compute_provisions.order_id](#compute_provisions)、[token_usage.order_id](#token_usage)、[attachments.order_id](#attachments)。

## order_contracts

**合同与双方确认** · [Contract](../aix/models/trade.py) · 7 列 · 1 个索引

每单一份归档版本。双方确认前不返回付款指引，确认后仍需检查权限与可用性。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `order_id` | `varchar(36)` | 否 | 主键 · → [orders.id](#orders) | 关联订单 |
| `version` | `varchar(160)` | 否 | — | 归档合同版本 |
| `evidence_ref` | `varchar(500)` | 否 | — | 证明材料的受控引用 |
| `sha256` | `varchar(64)` | 否 | — | 归档合同摘要 |
| `payment_instructions` | `varchar(3000)` | 否 | — | 受权限保护的付款指引 |
| `buyer_confirmed_at` | `timestamptz` | 是 | — | 买方确认时间 |
| `supplier_confirmed_at` | `timestamptz` | 是 | — | 供应方确认时间 |

- `order_contracts_pkey` 规定 `PRIMARY KEY (order_id)`。

## order_payment_receipts

**付款回单与审核** · [PaymentReceipt](../aix/models/trade.py) · 13 列 · 3 个索引

回单并不代表到账。部分唯一索引限制每单最多一份待审回单，允许保留已驳回记录。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `order_id` | `varchar(36)` | 否 | → [orders.id](#orders) | 关联订单 |
| `attachment_id` | `varchar(36)` | 否 | → [attachments.id](#attachments) | 买方上传的回单附件 |
| `channel` | `varchar(160)` | 否 | — | 付款渠道 |
| `external_reference` | `varchar(160)` | 否 | — | 外部业务流水号 |
| `amount` | `numeric(23,2)` | 否 | — | 回单申报金额，未核验前不计入已付 |
| `currency` | `varchar(3)` | 否 | — | 交易币种 |
| `state` | `varchar(16)` | 否 | — | 业务状态 |
| `submitted_by` | `varchar(36)` | 否 | → [users.id](#users) | 回单提交用户 |
| `submitted_at` | `timestamptz` | 否 | — | 提交时间 |
| `reviewed_by` | `varchar(36)` | 是 | → [users.id](#users) | 审核用户 |
| `reviewed_at` | `timestamptz` | 是 | — | 审核时间 |
| `review_note` | `varchar(3000)` | 是 | — | 审核说明 |

- `order_payment_receipts_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_order_payment_receipts_order_id` 覆盖 `(order_id)`。
- 部分唯一索引 `uq_order_payment_receipts_pending` 覆盖 `(order_id) WHERE ((state)::text = 'PENDING'::text)`。

## order_payments

**已核验付款** · [Payment](../aix/models/trade.py) · 10 列 · 2 个索引

每单最多一条核验记录。渠道与外部流水组合唯一，收款证明与提交回单分开。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `order_id` | `varchar(36)` | 否 | 主键 · → [orders.id](#orders) | 关联订单 |
| `channel` | `varchar(160)` | 否 | — | 付款渠道 |
| `external_reference` | `varchar(160)` | 否 | — | 外部业务流水号 |
| `amount` | `numeric(23,2)` | 否 | — | 金额，币种由记录或所属订单确定 |
| `currency` | `varchar(3)` | 否 | — | 交易币种 |
| `evidence_ref` | `varchar(500)` | 否 | — | 独立收款证明引用 |
| `verified_by` | `varchar(36)` | 否 | → [users.id](#users) | 核验用户 |
| `verified_at` | `timestamptz` | 否 | — | 付款核验时间，Wallet 据此归属支付月份 |
| `bank_credited_at` | `timestamptz` | 是 | — | 收款方确认的银行入账时间 |
| `compute_capacity_review` | `varchar(32)` | 是 | — | 到账后的 GPU 容量复核标记 |

- `order_payments_channel_external_reference_key` 规定 `UNIQUE (channel, external_reference)`。
- `order_payments_pkey` 规定 `PRIMARY KEY (order_id)`。

## order_disputes

**履约争议** · [Dispute](../aix/models/trade.py) · 7 列 · 2 个索引

保存争议前状态与处理结果，补充材料另见附件与审计记录。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `order_id` | `varchar(36)` | 否 | → [orders.id](#orders) | 关联订单 |
| `previous_order_state` | `varchar(24)` | 否 | — | 发起争议前的订单状态 |
| `reason` | `varchar(3000)` | 否 | — | 业务原因 |
| `decision` | `varchar(3000)` | 是 | — | 处理决定 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |
| `resolved_at` | `timestamptz` | 是 | — | 处理完成时间 |

- `order_disputes_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_order_disputes_order_id` 覆盖 `(order_id)`。

## order_refunds

**退款与到账记录** · [Refund](../aix/models/trade.py) · 11 列 · 3 个索引

支持部分退款。已处理金额进入原单对账，月度净额仅抵扣有实际到账时间的退款。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `order_id` | `varchar(36)` | 否 | → [orders.id](#orders) | 关联订单 |
| `amount` | `numeric(23,2)` | 否 | — | 退款金额，沿用原订单币种 |
| `reason` | `varchar(3000)` | 否 | — | 业务原因 |
| `state` | `varchar(24)` | 否 | — | 业务状态 |
| `external_reference` | `varchar(160)` | 是 | 唯一 | 已确认退款流水，非空时唯一 |
| `evidence_ref` | `varchar(500)` | 是 | — | 实退证明引用 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |
| `confirmed_at` | `timestamptz` | 是 | — | 实退操作确认时间，不代表到账时间 |
| `capacity_review` | `varchar(12)` | 是 | — | 全额退款后的 GPU 资源复核状态 |
| `received_at` | `timestamptz` | 是 | — | 实际退款到账时间，历史未知时保留空值 |

- `order_refunds_external_reference_key` 规定 `UNIQUE (external_reference)`。
- `order_refunds_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_order_refunds_order_id` 覆盖 `(order_id)`。

## procurement_budgets

**月度预算** · [ProcurementBudget](../aix/models/trade.py) · 4 列 · 1 个索引

组织、月初日期和币种共同定位预算，金额非负。预算与资金流水分开。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `organization_id` | `varchar(36)` | 否 | 主键 · → [organizations.id](#organizations) | 所属或当前组织 |
| `month` | `date` | 否 | 主键 | 所属预算月的第一天 |
| `currency` | `varchar(3)` | 否 | 主键 | 交易币种 |
| `amount` | `numeric(23,2)` | 否 | — | 组织的分币种月度预算 |

- 检查 `ck_procurement_budgets_amount` 要求金额大于等于零。
- 检查 `ck_procurement_budgets_currency` 要求仅 CNY、USD。
- 检查 `ck_procurement_budgets_month` 要求日期必须为当月第一天。
- `procurement_budgets_pkey` 规定 `PRIMARY KEY (organization_id, month, currency)`。

## compute_resources

**GPU 资源登记** · [Resource](../aix/models/fulfillment.py) · 12 列 · 2 个索引

资源归属商品版本。权属、实物地区和核验依据由供应方与运营维护。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `product_id` | `varchar(36)` | 否 | → [products.id](#products) | 关联商品 |
| `product_version` | `integer` | 否 | — | 资源登记时的商品版本 |
| `physical_region` | `varchar(200)` | 否 | — | 供应资源的物理地区说明 |
| `gpu_model` | `varchar(200)` | 否 | — | GPU 型号 |
| `gpu_count` | `integer` | 否 | — | GPU 卡数 |
| `vram_gb` | `integer` | 否 | — | 每张 GPU 的显存，GB |
| `ownership_reference` | `varchar(1000)` | 否 | — | 资源权属证明引用 |
| `rights_valid_until` | `timestamptz` | 否 | — | 资源权属有效期 |
| `benchmark_reference` | `varchar(1000)` | 否 | — | 基准测试证明引用 |
| `verified_at` | `timestamptz` | 是 | — | 核验时间 |
| `verified_by` | `varchar(36)` | 是 | → [users.id](#users) | 核验用户 |

- `compute_resources_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_compute_resources_product_id` 覆盖 `(product_id)`。
- 引用本表的字段有 [compute_reservations.resource_id](#compute_reservations)、[compute_provisions.resource_id](#compute_provisions)。

## compute_reservations

**GPU 卡数预留** · [Reservation](../aix/models/fulfillment.py) · 7 列 · 2 个索引

时间窗口按左闭右开计算，重叠区间按峰值扣减。已过期的临时预留不占可订卡数。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `order_id` | `varchar(36)` | 否 | 主键 · → [orders.id](#orders) | 关联订单 |
| `resource_id` | `varchar(36)` | 否 | → [compute_resources.id](#compute_resources) | 资源登记编号 |
| `gpu_count` | `integer` | 否 | — | GPU 卡数 |
| `starts_at` | `timestamptz` | 否 | — | 服务或预留开始时间 |
| `ends_at` | `timestamptz` | 否 | — | 服务或预留结束时间，不含该时刻 |
| `expires_at` | `timestamptz` | 否 | — | 到期时间 |
| `status` | `varchar(12)` | 否 | — | 当前状态 |

- 检查 `ck_compute_reservation_expiry` 要求预留过期时间不晚于开始时间。
- 检查 `ck_compute_reservation_gpu_count` 要求卡数大于零。
- 检查 `ck_compute_reservation_period` 要求开始早于结束。
- 检查 `ck_compute_reservation_status` 要求仅 HELD、CONFIRMED、RELEASED、PROVISIONED，过期由时间计算。
- `compute_reservations_pkey` 规定 `PRIMARY KEY (order_id)`。
- 索引 `ix_compute_reservation_resource_period` 覆盖 `(resource_id, starts_at, ends_at)`。

## compute_provisions

**GPU 实际开通** · [Provision](../aix/models/fulfillment.py) · 10 列 · 2 个索引

每单最多一条实际开通记录。服务时段可以计算时间进度，不能推算 GPU 负载。

运行角色拥有 `SELECT`、`INSERT` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `order_id` | `varchar(36)` | 否 | 主键 · → [orders.id](#orders) | 关联订单 |
| `resource_id` | `varchar(36)` | 否 | → [compute_resources.id](#compute_resources) | 资源登记编号 |
| `gpu_count` | `integer` | 否 | — | GPU 卡数 |
| `instance_reference` | `varchar(200)` | 否 | — | 实例交付引用 |
| `starts_at` | `timestamptz` | 否 | — | 服务或预留开始时间 |
| `ends_at` | `timestamptz` | 否 | — | 服务或预留结束时间，不含该时刻 |
| `recorded_at` | `timestamptz` | 否 | — | 开通信息登记时间 |
| `opened_at` | `timestamptz` | 是 | — | 实际开通时间 |
| `delivery_owner` | `varchar(200)` | 是 | — | 开通交付负责人 |
| `opening_attachment_id` | `varchar(36)` | 是 | → [attachments.id](#attachments) | 开通证明附件 |

- `compute_provisions_pkey` 规定 `PRIMARY KEY (order_id)`。
- 索引 `ix_compute_provision_resource_period` 覆盖 `(resource_id, starts_at, ends_at)`。
- 引用本表的字段有 [compute_sla_events.order_id](#compute_sla_events)。

## compute_sla_events

**服务事件** · [SLAEvent](../aix/models/fulfillment.py) · 6 列 · 2 个索引

保存有依据的服务事件，不代表实时设备采样。

运行角色拥有 `SELECT`、`INSERT` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `order_id` | `varchar(36)` | 否 | → [compute_provisions.order_id](#compute_provisions) | 关联订单 |
| `kind` | `varchar(20)` | 否 | — | 类别 |
| `occurred_at` | `timestamptz` | 否 | — | 事件发生时间 |
| `evidence_ref` | `varchar(1000)` | 否 | — | 证明材料的受控引用 |
| `notes` | `varchar(2000)` | 否 | — | 服务事件说明 |

- `compute_sla_events_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_compute_sla_events_order_id` 覆盖 `(order_id)`。

## token_usage

**模型调用与用量** · [Usage](../aix/models/fulfillment.py) · 28 列 · 3 个索引

先登记待处理调用，随后按订单与用量记录共同定位结算。超时或无法核对时转人工复核。

运行角色拥有 `SELECT`、`INSERT`、`UPDATE` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `order_id` | `varchar(36)` | 否 | → [orders.id](#orders) | 关联订单 |
| `idempotency_key` | `varchar(36)` | 否 | — | 订单内的调用幂等标识 |
| `status` | `varchar(20)` | 否 | — | 调用及复核状态 |
| `requested_model` | `varchar(200)` | 否 | — | 本次请求模型标识 |
| `provider_model` | `varchar(200)` | 是 | — | 供应接口返回的模型 |
| `provider_request_id` | `varchar(200)` | 是 | — | 上游请求标识 |
| `input_tokens` | `integer` | 是 | — | 输入 Token 数 |
| `output_tokens` | `integer` | 是 | — | 输出 Token 数 |
| `upstream_usage` | `json` | 是 | — | 上游返回的用量依据 |
| `unit` | `varchar(30)` | 否 | — | 计费单位 |
| `units` | `integer` | 是 | — | 记录的使用单位数 |
| `billable_units` | `integer` | 是 | — | 可计费单位数 |
| `amount` | `numeric(29,8)` | 是 | — | 按成交条款计算的调用计量金额，与预付账单分开 |
| `currency` | `varchar(3)` | 否 | — | 买方计量币种 |
| `provider_cost` | `numeric(28,14)` | 是 | — | 供应侧计量成本 |
| `provider_currency` | `varchar(3)` | 否 | — | 供应侧成本币种 |
| `provider_input_rate` | `numeric(16,8)` | 否 | — | 上游输入费率 |
| `provider_output_rate` | `numeric(16,8)` | 否 | — | 上游输出费率 |
| `elapsed_ms` | `integer` | 是 | — | 调用耗时，毫秒 |
| `reconciliation_reference` | `varchar(200)` | 是 | — | 人工对账证明引用 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |
| `settled_at` | `timestamptz` | 是 | — | 计量结算或人工核对时间 |
| `gateway_profile` | `json` | 是 | — | 该笔调用固定的供应、模型、费率和地区信息 |
| `review_reason` | `varchar(24)` | 是 | — | 审核或人工核对原因 |
| `streamed` | `boolean` | 否 | — | 是否使用流式传输，数据库默认 `false` |
| `upstream_headers_ms` | `integer` | 是 | — | 收到上游响应头耗时，毫秒 |
| `first_content_ms` | `integer` | 是 | — | 流式首个内容的等待毫秒数 |

- `token_usage_pkey` 规定 `PRIMARY KEY (id)`。
- `uq_token_usage_idempotency` 规定 `UNIQUE (order_id, idempotency_key)`。
- 索引 `ix_token_usage_order_id` 覆盖 `(order_id)`。

## attachments

**交易与资质附件** · [Attachment](../aix/models/records.py) · 11 列 · 3 个索引

元数据和内容同库存储。订单与供应方二选一，下载还需检查角色、记录归属和文件类别。

运行角色拥有 `SELECT`、`INSERT` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `varchar(36)` | 否 | 主键 | 记录标识 |
| `order_id` | `varchar(36)` | 是 | → [orders.id](#orders) | 关联订单 |
| `supplier_id` | `varchar(36)` | 是 | → [suppliers.id](#suppliers) | 关联供应商档案 |
| `kind` | `varchar(20)` | 否 | — | 类别 |
| `filename` | `varchar(120)` | 否 | — | 文件名 |
| `content_type` | `varchar(32)` | 否 | — | 经校验的文件类型 |
| `size` | `integer` | 否 | — | 文件字节数 |
| `sha256` | `varchar(64)` | 否 | — | 文件内容校验摘要 |
| `uploaded_by` | `varchar(36)` | 否 | → [users.id](#users) | 上传用户 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |
| `data` | `bytea` | 否 | — | 附件原始字节 |

- `attachments_pkey` 规定 `PRIMARY KEY (id)`。
- 检查 `ck_attachment_content_type` 要求只允许 PDF、PNG、JPEG。
- 检查 `ck_attachment_scope_kind` 要求订单附件仅限合同、回单、交付、争议、退款、到账证明，供应商附件仅限资质。
- 检查 `ck_attachment_size` 要求1 至 5,242,880 字节，必须与实际二进制长度一致。
- 索引 `ix_attachments_order_created` 覆盖 `(order_id, created_at, id)`。
- 索引 `ix_attachments_supplier_created` 覆盖 `(supplier_id, created_at, id)`。
- 引用本表的字段有 [order_payment_receipts.attachment_id](#order_payment_receipts)、[compute_provisions.opening_attachment_id](#compute_provisions)。

## audit_logs

**业务审计轨迹** · [AuditLog](../aix/models/records.py) · 9 列 · 2 个索引

只追加。通过实体类别、实体编号和动作关联业务，普通运行角色无修改和删除权限。

运行角色拥有 `SELECT`、`INSERT` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `integer` | 否 | 主键 | 自增审计序号，数据库默认 `nextval('audit_logs_id_seq'::regclass)` |
| `actor_id` | `varchar(36)` | 是 | → [users.id](#users) | 操作用户，系统事件可为空 |
| `entity_type` | `varchar(40)` | 否 | — | 业务实体类别 |
| `entity_id` | `varchar(64)` | 否 | — | 业务实体标识 |
| `action` | `varchar(64)` | 否 | — | 审计动作 |
| `details` | `json` | 否 | — | 审计详情与业务引用 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |
| `request_id` | `varchar(36)` | 是 | — | 请求关联标识 |
| `source_ip` | `varchar(45)` | 是 | — | 请求来源地址 |

- `audit_logs_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_audit_entity` 覆盖 `(entity_type, entity_id, id)`。

## rfq_messages

**询价会话消息** · [RFQMessage](../aix/models/records.py) · 7 列 · 2 个索引

询价单内用自增序号分页，保留发送时的主体名称和身份。

运行角色拥有 `SELECT`、`INSERT` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `id` | `bigint` | 否 | 主键 | 自增消息序号，数据库默认 `nextval('rfq_messages_id_seq'::regclass)` |
| `rfq_id` | `varchar(36)` | 否 | → [rfqs.id](#rfqs) | 询价单 |
| `sender_user_id` | `varchar(36)` | 否 | → [users.id](#users) | 发送用户 |
| `sender_side` | `varchar(8)` | 否 | — | 发送方业务身份 |
| `sender_name` | `varchar(120)` | 否 | — | 发送时显示名称 |
| `body` | `varchar(2000)` | 否 | — | 消息正文 |
| `created_at` | `timestamptz` | 否 | — | 记录创建时间 |

- 检查 `ck_rfq_message_body_length` 要求正文 1 至 2,000 个字符。
- 检查 `ck_rfq_message_sender_side` 要求仅 BUYER、SUPPLIER 或 OPERATOR。
- `rfq_messages_pkey` 规定 `PRIMARY KEY (id)`。
- 索引 `ix_rfq_messages_thread_cursor` 覆盖 `(rfq_id, id)`。

## inbox_reads

**工作台已读位置** · [InboxRead](../aix/models/records.py) · 5 列 · 1 个索引

同一用户在不同组织、工作台与消息类型下的已读标记相互隔离。

运行角色拥有 `SELECT`、`INSERT` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `user_id` | `varchar(36)` | 否 | 主键 · → [users.id](#users) | 关联账户 |
| `organization_id` | `varchar(36)` | 否 | 主键 · → [organizations.id](#organizations) | 所属或当前组织 |
| `workspace` | `varchar(8)` | 否 | 主键 | 工作台身份 |
| `kind` | `varchar(7)` | 否 | 主键 | 类别 |
| `item_id` | `bigint` | 否 | 主键 | 已读条目标识，含义由消息类型决定 |

- `inbox_reads_pkey` 规定 `PRIMARY KEY (user_id, organization_id, workspace, kind, item_id)`。

## alembic_version

**Alembic 版本** · [Alembic](../migrations/env.py) · 1 列 · 1 个索引

迁移工具维护的独立版本表。应用要求恰好一行，且等于迁移目录唯一的末端版本。

运行角色拥有 `SELECT` 权限。

| 字段 | 类型 | 可空 | 键与引用 | 含义 |
|---|---|---|---|---|
| `version_num` | `varchar(32)` | 否 | 主键 | 当前迁移版本 |

- `alembic_version_pkc` 规定 `PRIMARY KEY (version_num)`。

## 迁移链与复验

唯一末端为 `0022`。`0001` 至 `0021` 的脚本保持不变。新增岗位列可空，接单开关预置两行，异常跟进表初始为空。先备份并隔离恢复，再停写、迁移、重新授权、同批更新程序。`0022` 的降级保护会拒绝丢弃岗位、开关变更或跟进记录。回退前先核对[受控试点与商用核验](AIX-受控试点与商用核验.md)，切勿清空字段绕过保护。

| 版本 | 前置 | 主要变化 |
|---|---|---|
| [0001](../migrations/versions/0001_create_pilot_schema.py) | 起点 | 试点身份、供需、交易、履约与审计基础表 |
| [0002](../migrations/versions/0002_add_structured_compute_reservations.py) | 0001 | 结构化 GPU 预留及租期 |
| [0003](../migrations/versions/0003_persist_rfq_conversation_messages.py) | 0002 | 询价会话消息 |
| [0004](../migrations/versions/0004_protect_attachments_and_review_payment_.py) | 0003 | 受控附件与付款回单审核 |
| [0005](../migrations/versions/0005_retain_organizer_invitation_revocations.py) | 0004 | 邀请撤销记录 |
| [0006](../migrations/versions/0006_reconcile_bank_credits.py) | 0005 | 收款到账时间与证明类别 |
| [0007](../migrations/versions/0007_record_compute_opening_evidence.py) | 0006 | 实际开通及交付证明 |
| [0008](../migrations/versions/0008_supplier_authorization_revocation.py) | 0007 | 授权撤销及商品暂停 |
| [0009](../migrations/versions/0009_pin_token_gateway_profile.py) | 0008 | 固定模型网关配置 |
| [0010](../migrations/versions/0010_compute_capacity_review.py) | 0009 | GPU 付款后容量复核 |
| [0011](../migrations/versions/0011_refund_capacity_review.py) | 0010 | GPU 退款后资源复核 |
| [0012](../migrations/versions/0012_pilot_intake_pause.py) | 0011 | 新业务暂停开关 |
| [0013](../migrations/versions/0013_procurement_budgets.py) | 0012 | 分月分币种采购预算 |
| [0014](../migrations/versions/0014_token_stream_observations.py) | 0013 | 流式模型调用观测 |
| [0015](../migrations/versions/0015_personal_purchasing.py) | 0014 | 个人采购主体 |
| [0016](../migrations/versions/0016_product_cover.py) | 0015 | 商品封面 |
| [0017](../migrations/versions/0017_session_workspace.py) | 0016 | 会话工作台与组织范围 |
| [0018](../migrations/versions/0018_personal_access.py) | 0017 | 个人已开通身份约束 |
| [0019](../migrations/versions/0019_inbox_reads.py) | 0018 | 消息已读标记 |
| [0020](../migrations/versions/0020_product_market_info.py) | 0019 | 商品市场比较信息 |
| [0021](../migrations/versions/0021_buyer_workbench.py) | 0020 | 个人偏好、组织政策、供应范围、询价限制、供应商介绍及退款到账时间 |
| [0022](../migrations/versions/0022_market_operations.py) | 0021 | 分市场接单、平台岗位与异常跟进 |

在项目根目录用 `python -B -m alembic heads` 核对代码末端。对按[测试说明](../tests/README.md)配置、已完成迁移和授权的本机合成库，运行 `python -B -m tests.aix_schema`。该测试校验受限角色、单一版本、表集合、可由 Alembic 比对的列和索引、服务端默认值，以及 17 条命名检查约束。检查表达式借助 PostgreSQL 的 `EXPLAIN` 统一类型转换与括号表示，不执行查询计划。

复查业务查询性能时先用合成负载查看实际执行计划。外键列不一定需要单列索引，应结合查询过滤、现有复合索引和写入负担判断。本轮新建两表所需的主键索引，隔离级别保持不变。
