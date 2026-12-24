# AiX 双端统一与采购市场 · 需求和实现对照

## 1. 改动前核验

2026-12-22 记录 `main` 的 `ff61949` 和 29 个已跟踪修改、113 个未跟踪路径，暂存区为空。留存 172 个文件和摘要。本机 C22 纯净包与工作区业务和测试代码一致，另有 2 份文档不同及 11 份本机资料。Alembic 为 `0019`。未查询远程实例。

采购参考按附图 2（首页）、1（模型）、3（算力）核对。供应参照 12 月 21 日 v0.2 报告第 7 节、标注截图、已有差异表和本地 Figma 导出。[3:25728](https://www.figma.com/design/q6OKco48qyZA5GHJ1AxhgK/?node-id=3-25728) 是启动页，供应画板编号见下表。原图上的时间、品牌、硬件状态、金额和示例排名均不作为平台数据。

| 编号 | 基线状态 | 证据和本轮工作 |
|---|---|---|
| DS-01 | 部分实现 | `source.css`、`mobile.css`、`supplier-ui.css` 独立定义字号与按钮。共享组件和窄屏布局。 |
| MK-01 | 未实现 | `#market` 原先直接展示商品。增加主视觉、双入口、分类、推荐、供应商与解决方案。 |
| MK-02 | 部分实现 | `catalog.list_products` 已处理上架资质、关键词、服务区、币种和原生单位。增加类型、部署、上下文、双价、月估算及排序。 |
| MK-03 | 部分实现 | 已有部署、型号、单价区间与同单位排序。补双滑块、公开地图、登记量与租期容量。 |
| MK-04 | 部分实现 | 按商品 ID 对比、封面上传预览和扫描鉴权已存在。扩展对比和详情字段。 |
| SU-01 | 部分实现 | `21:769 / 21:1060`。已有出租率、排期、设备、四周期、三指标和商品详情。补订单额及预约小时，分别保留核验收款、退款、实际用量。 |
| SU-02 | 已实现 | `21:1323` 原画板无逐项费用。`trade.js` 与 `procurement.py` 已有增删改、后端核算、买方查看、成交快照和旧总额标记。 |
| SU-03 | 已实现 | `78:1255` 六组功能按权限提供，账户、身份、退出、改密保留。`78:1087` 买家地区、`78:1413` 买方偏好、`78:1215` 供应交易设置均无独立路由，不增加空入口，不放宽地区、币种或履约规则。 |
| SU-04 | 已实现 | `25:1082 / 25:1166`。真实对方、最近内容、时间、业务摘要、未读和系统通知。保留聚合历史与分业务回复。 |
| SU-05 | 已实现 | `21:912 / 21:961`。按当单跳转及返回，阶段与用量分开，无分母不显示百分比，无模拟遥测。 |
| DB-01 | 未实现 | `products.specification` 参与历史重购检查。增加独立可空 `market_info`，不改原规格、价格、版本或交易快照。 |

### 本轮完成情况

| 编号 | 当前实现 | 独立验收入口 |
|---|---|---|
| DS-01 | 已实现共享样式、桌面与窄屏布局、表单和导航分流。 | `tests.aix_market_layout`、`tests.aix_bilingual_paths`、`tests.aix08_browser` |
| MK-01 | 已实现首页、公开目录推荐、场景入口、缺图与无结果状态。 | `tests.aix_market_browser`、`tests.aix_market_filters` |
| MK-02 | 已实现模型独立路由、双价和三种 Token 基准、估算与排序。 | `tests.aix_market`、`tests.aix_market_browser` |
| MK-03 | 已实现算力独立路由、价格区间、预约窗口、列表及区域地图。 | `tests.aix_market`、`tests.aix05_compute`、`tests.aix_concurrency` |
| MK-04 | 已实现选中、清空、跨筛选对比、计费规则、详情和原询价入口。 | `tests.aix_product_covers`、`tests.aix_market_browser` |
| SU-01 | 已实现核验收款、退款、订单数与金额、预约、可读实测用量的分项分析。无最终结算和设备实耗数据时不推算。 | `tests.aix_supplier_dashboard`、`tests.aix_supplier_v02`、`tests.aix_market_browser` |
| SU-02 至 SU-05 | 已适配原有报价、个人、消息和监控。保留原交易规则及历史数据。 | `tests.aix_supplier_v02_browser`、`tests.aix_workspace_browser`、`tests.aix_bilingual` |
| DB-01 | 已实现市场展示资料和独立查询，保留交易模型。 | `tests.aix_market`，另做带数据备份恢复和应用回退演练。 |

这里的实现状态按本轮代码和已有数据能力记录。测试结果、订单与页面证据以随包本机验收记录为准。

## 2. 共享设计规范

- 页面 `#FAFAFA`、白卡 `#FFFFFF`、灰描边、黑色主要按钮。品牌橙 `#FF641A` 用于 X、图形和选中标记，白底细字用深橙。状态有文字，键盘有清晰焦点。
- 桌面标题 28–32 px，模块标题 20–24 px，正文 16 px，辅助信息 14 px。标题与金额加粗，等宽数字，字段按列对齐。间距分 4、8、12、16、24、32 px，卡片 12–16 px 圆角，主按钮和字段最小高度 44 px。
- 窄屏改用纵向分组与带字段名的结果卡，保留各端导航和业务入口。英文长词和标识可换行，弹窗限高可滚动，图表配文字数值。空目录、筛选无结果、缺数据和请求失败分别提示。
- 业务文字与交互用 HTML 及双语字典。不显示样机时间。复用图标、授权数据中心照片及已上传封面，缺图用通用示意。

## 3. 路由与字段

`/` 和 `/mobile/` 保留原角色分流。买方原 `#market` 拆出 `#market/api` 和 `#market/gpu`，继续使用 `#product/{id}`、`#rfqs`、`#orders`、`#wallet`。供应方保留 `#supply`、`#supply/products`、`#supply/analytics`、`#rfqs`、`#orders`、`#monitor/{id}`、`#wallet`、`#profile`、`#messages`。切换身份清除旧工作区状态。

| 场景 | 字段及口径 |
|---|---|
| 目录 | 仅 `published_products` 可见商品。图片由 `/products/{id}/cover` 返回。按商品 ID 选中，金额不跨币种和不可比单位排序。 |
| 模型 | `specification.model / model_version / api_type`、`service_region` 和 `market_info.deployment_region / context_window / rate_unit / input_price / output_price`。每 1、1,000、1,000,000 Token 分别折算，先合计再按分四舍五入。缺任一价格不估算。 |
| 算力 | `specification.gpu_model / vram_gb / physical_region`。资源表提供登记量。按指定开始时间和小时数扣除有效预留与已开通时段，展示单池可订上限。不能拼池，最终以交易检查为准。 |
| 成交 | 原生 `unit_price / currency / unit`、报价、订单、付款与账单按原规则。估算只用于采购参考。 |

## 4. 组件和路由约定

桌面与移动 Web 共用 `app/main.js` 的登录、工作区选择、权限和请求封装。`app` 指 `AIX-UI-SVG-Sources/app`。原始画板仅供查阅。两个入口都不把整幅 SVG 当作交互层，表格、操作、图例、图表说明和金额使用活动数据。移动入口保留原有专用商品、报价与资料页。

| 对象 | 统一规范 | 适配和检查 |
|---|---|---|
| 导航和标题 | `design.css` 使用 `--font`、`--title`、`--section`、`--text`、`--small`。AIX 只将 X 置橙。模块有单独标题。 | 宽屏横排，触屏分离顶部工具与底部菜单。窄屏标题 20–26 px，图标有可访问名称。原有财务、运营、企业和个人权限不合并。 |
| 表单与操作 | 主按钮 `--action` 深色，次按钮描边，输入有独立标签。键盘焦点有轮廓，错误关联表单。 | `market-search.js` 管理关键词、展开、重置、计价单位和租期。默认市场首页折叠，独立市场展开。 |
| 列表与比较 | `market.css` 用内容宽度切换。表头、辅助文字、数值列与主要价格分层。按商品 ID 选择 2–3 项，弹窗限高滚动。 | 内容区不超过 955 px 时逐行显示字段名，窄屏筛选按行重排。对比、列表和地图共用选中集合。 |
| 状态与图表 | 进行中、已完成、不可用均有文字。进度分步标记，未取得用量或有效配额时不算比例。图表值有文本汇总。 | 分析曲线通过实际采样点，日趋势、商品分解和价格不跨单位相加。地图是本地画布，点位可由键盘选择，同区域可展开。 |
| 空态与恢复 | 空目录、无结果、缺报价、未公开区域、失败重试分别显示。等待新结果时旧列表暂时不可操作。 | 切换语言更新文案，保留表单、比较项、租期和筛选。返回详情来源页恢复当前市场条件。切换工作区重新取数。 |

| 入口 | 代码与请求（接口前缀 `/api/v1`） | 当前行为 |
|---|---|---|
| `#market` | `market.js` 调用 `GET /market/directory`、`GET /market/featured?tab=…` | 采购首页。供应商快捷筛选保留对应 ID。“全部供应商”和“更多方案”分别进入以下两页。 |
| `#market/suppliers` | `market.js` 的 `renderSuppliers` 使用 `GET /market/suppliers`、`GET /market/directory` 与 `GET /market/offers` | 买方供应商列表和报价比较。供应商主页沿用 `#market/suppliers/{id}`。 |
| `#market/solutions` | `main.js` 直接加载 `solutions.js`，使用 `GET /market/directory` 和两种市场的 `GET /market/offers` | 买方方案对比。行业、模型和用量选择驱动 API 与 GPU 估算，按商品进入详情或询价。 |
| `#market/api`、`#market/gpu` | `GET /market/offers`，`market=TOKEN_API` 或 `COMPUTE`，返回 `items / total / unmapped` | 共用 `q / service_region / physical_region / currency / unit / supplier_id / industry`，每页 25 项。`q` 搜商品、供应商、模型或 GPU 型号。服务地区为目录值，部署地区和型号可输入。 |
| `#product/{id}`、移动 `#product/{id}/quote` | `trade.js`、`mobile-trade.js` 和 `listing.js`，沿用 `GET /products/{id}` 及封面、凭证和历史服务指标。 | 对比以 `ids` 重新读取仍可见商品。已撤销或暂停的商品标记不可用。所选时段可订为 0 时明确说明。对比和详情给出报价计算规则。商品详情保留原计费价。选中租期可带到询价，提交仍走 `POST /rfqs`。 |
| `#supply/{supplier_id}/{product_id}` | `supplier.js` 调用 `PATCH /suppliers/{supplier_id}/products/{product_id}/market-info`，新建草稿沿用 `POST /products`。 | 管理者通过现有组织和商品权限检查。省略字段保留，显式 `null` 清除。操作记入审计。封面沿用 `/suppliers/{id}/products/{product_id}/cover` 上传、扫描、重编码和归属检查。 |
| `#supply`、`#supply/analytics` | `analytics.js` 和 `GET /organizations/{id}/supplier-analytics`。出租率、排期、资源池仍由 `supplier_monitor.py` 提供。 | 分析详情保留指标、子项、单位或币种及周期。没有可读数据时显示相应空态。 |
| `#rfqs/{id}`、`#quotes/{id}` | `trade.js`、`procurement.py`，`POST /rfqs/{id}/quotes` | 名称、用途、金额逐项维护，服务端核算，买方读取同版，接受时冻结。旧总额无明细时保留原值及历史提示。 |
| `#profile`、`#messages`、`#notifications` | `main.js`、`supplier-ui.js`、`trade.js`、`notifications.js` | 企业、产品、团队、结算、通知和安全按权限进入已有功能。会话按对方聚合，历史消息保留 RFQ/订单上下文，系统单列，真实未读按账号记录。 |
| `#orders`、`#monitor/{id}`、`#wallet` | `orders.js`、`monitor.js`，沿用订单、交付和 `/billing/statements` | 按订单 ID 检测与联系交易方，返回恢复列表筛选。财务可见范围和买方凭证权限不变。 |

## 5. 估算与数据来源

### 模型 API

- `api_type` 取 `TEXT` 或 `IMAGE`。`context_window` 是文本模型的 Token 数，不从名称猜测。部署地区填在 `deployment_region`。按张等非 Token 商品保留目录计费单位，不推算输入输出价格。
- `rate_unit` 及 `input_price / output_price` 是供应方用于比较的公开价格，按商品币种录入，最多 12 位小数。`SINGLE_TOKEN`、`THOUSAND_TOKEN`、`MILLION_TOKEN` 分母分别是 1、1,000、1,000,000。`monthly_input`、`monthly_output` 均为最多 15 位的非负整数。
- PostgreSQL `NUMERIC` 统一计算 `(monthly_input × input_price + monthly_output × output_price) ÷ 分母`，最后按分四舍五入一次。前端接收十进制字符串。样例 `(10,000,000 × 0.30 + 2,000,000 × 1.20) ÷ 1,000,000 = 5.40 USD`。两项分别为 0.0025 USD 时合计显示 0.01 USD。
- 任一必要价格未知就显示无法估算。明确为零的已知价格照算。`estimate_asc / estimate_desc` 要求币种、计价基准及两项用量，未知值均放末尾。不同计价基准可单独换算后查看，不自动跨币种或跨基准排名。估算不写入订单或账单。

原有成交逻辑采用报价单价 × 数量。预约型 GPU 小时订单的数量为卡数 × 小时。小计按分四舍五入后加费用明细。目录价、模型双价和预计月用量不替代已接受报价的快照。

### GPU

- `gpu_model`、`vram_gb` 和 `physical_region` 来自商品规格。`registered_gpus` 是资源登记总数，不用商品的 `gpu_count` 冒充实时库存。`price_asc / price_desc` 及 `min_price / max_price` 要求相同币种及原生单位。双滑块用目录价格上限与定点整数同步，输入框可精确到 8 位小数。
- 按 GPU 小时计费时传 `starts_at`（带时区的未来时刻）和 `duration_hours`（1–2160 整小时）。`available_gpus` 只计通过核验且资源和供应授权覆盖整个租期的池。按半开区间扣除已开通、已确认及未过期的临时预留，取单池最大连续可订数。相邻窗口可衔接。未查租期和明确可订 0 卡分开表示。列表只作查询，交易仍以原锁定和容量校验为准。
- 地图只使用供应商主动填写的区域级整数 `map_latitude / map_longitude`（双填或双空）。供应端新建算力商品时分开填写服务和部署地区。兼容旧接口省略部署地区时按原规则沿用服务地区，历史记录无法区分这两种来源。地区字符串不用于推断坐标或机房地址。缺位置的商品在列表可查，地图显示未定位数量。公开区域不等于精确设备位置。

### 推荐与经营分析

主页四类推荐只在上架、资质有效且未暂停的目录里取前四项。热门按近 30 天询价次数排序，无询价不补位。低价按原币种和原生单位分组取低价名次。高性能按 GPU 显存或模型上下文在各自市场内排序，属于规格参考。新上线取首次发布审计时间。供应商取自同一可见目录。行业介绍是采购建议，无对应商品时显示空态，不展示样例签约关系。

供应分析周期按 UTC 日统计，含当日，`7D / 30D / 90D / 1Y` 分别取 7、30、90、365 天。商品按订单快照分组，收款和退款分项列出。

| 视图 | 接口字段和日期 | 可以得出的结论 |
|---|---|---|
| 收入 | `revenue` 下的 `verified_paid` 按核验时间，`verified_refunded` 按确认退款时间 | 账单已核验收款和实退各自的金额。按币种分开。没有供应商最终结算入账依据，暂不显示净收入。 |
| 订单 | `orders`、`order_amount` 按创建日，含取消订单 | 新建订单数和原订单金额，不能作实际到账。 |
| 用量 | `usage` 按 `Usage.settled_at`，限定 `RECORDED` 且单位匹配 | 已记账的 Token、图片等分别统计。没有记录时显示暂无数据。 |
| 预约 | `reserved_hours` 按订单创建日归属，统计已确认或已开通的整段预约 | GPU 张数 × 整段小时数，排除临时占位。七天排期另按实际相交时段统计，含预留。两个指标不能相加。 |
| 订单检测 | 订单快照、付款实退、履约状态、资源、用量和配额 | 有同单位有效分母与真实用量才显示用量百分比。无开通、无配额及缺测量值有各自状态。GPU 实耗、利用率、温度和设备 SLA 待可信遥测。 |

## 6. 原型、素材与适配边界

| 本地比对 | 采用的原型内容 | 交互依据 |
|---|---|---|
| [供应首页](https://www.figma.com/design/q6OKco48qyZA5GHJ1AxhgK/?node-id=21-769)、[分析](https://www.figma.com/design/q6OKco48qyZA5GHJ1AxhgK/?node-id=21-1060) | 深色汇总、工作入口、趋势和商品分解 | 原型从首页跳到 Analytics。桌面内嵌分析卡、切换指标、时间和保留选择按产品需求实现。 |
| [报价](https://www.figma.com/design/q6OKco48qyZA5GHJ1AxhgK/?node-id=21-1323)、[个人](https://www.figma.com/design/q6OKco48qyZA5GHJ1AxhgK/?node-id=78-1255) | 报价摘要、个人菜单分组 | 逐项费用来自业务需求。新版原型仍有交易设置，目前没有三张拟移除页的独立业务路由，未改交易限制。 |
| [消息](https://www.figma.com/design/q6OKco48qyZA5GHJ1AxhgK/?node-id=25-1082)、[订单](https://www.figma.com/design/q6OKco48qyZA5GHJ1AxhgK/?node-id=21-912) | 会话行、订单状态卡、进度分步 | 原型各连一条示例。实际按账号、对方和业务 ID 打开，监控返回原筛选。 |

- 照片使用项目现有 `mobile-assets/list.jpg`、`product.jpg`、`quote.jpg`。采购结果优先显示该商品的供应商上传图，缺图或读取失败保留中性示意。目录无独立企业头像字段，供应商展示区使用名称首字。照片不能证明供应商的机房或品牌归属。
- 现有 Figma 导出用于供应布局与图标参考。新增行业和筛选图标来自 [Lucide 0.468.0](https://lucide.dev/license)，许可保留在 `icons.js`。模型与 GPU 入口为 CSS 图形。没有另加模型、设备状态栏或与业务无关的动画。
- `land.json` 是 [Natural Earth 1:110m 陆地轮廓](https://www.naturalearthdata.com/downloads/110m-physical-vectors/110m-land/) 的本地精简数据，适用[公共领域说明](https://www.naturalearthdata.com/about/terms-of-use/)。不请求第三方地图、定位或地理编码服务。

## 7. 发布与回退条件

`migrations/versions/0020_product_market_info.py` 在 `0019` 后仅新增 `products.market_info` 可空 JSON 列。没有旧值回填，不重写商品规格、单价、版本、报价、订单、合同、付款和账单。新旧单价职责分离。迁移后按实例角色重新执行 `ops/grant-runtime.sql`。新增依赖为零。

1. 在隔离库上运行 `tests.aix_market`、`tests.aix_market_browser`、`tests.aix_market_layout`。复验 `tests.aix_supplier_v02` 及浏览器套件、工作区权限、双语和完整 Token/GPU 链路。使用合成账户、测试签名和模拟模型。
2. 升级前核实当前包、容器、库版本、配置和备份。先将旧库备份恢复到独立空库，核对行摘要、原始账单和附件。原实例原地升级时保留原 Compose 项目名、数据卷、凭证和扫描配置，停写后由迁移角色执行 `alembic upgrade 0020`。新建实例初始化只用于空实例。
3. 应用启动会严格比对迁移头。有展示资料时保留 `0020`，使用旧业务代码加同一份 `0020` 迁移的兼容包回退。没有展示资料才可在停写、再次备份后退到 `0019` 再运行原包。旧备份不可直接覆盖发生过新交易的库。

本轮仅本机验收。具体包摘要、界面留图、分项日志和隔离回退证据随候选交付。远端当前状态、真实支付、供应商遥测、真机和独立人员语言签收不在本轮验证范围。
