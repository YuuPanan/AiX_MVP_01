# AiX 双语页面索引

桌面和移动 Web 共享中英字典，使用下列编号核对界面与交互。

| 编号 | 页面 | 角色及终端 | 核对内容 | 负责模块 |
|---|---|---|---|---|
| A01 | 登录 `#login` | 访客，两端共用 | 必填、错误密码、网络、登录中、会话过期、退出 | 身份前端 main.js、identity.py |
| A02 | 注册选择 `#register` | 访客 | 采购、供应、受邀加入，已有账号接受邀请 | 身份前端 main.js |
| A03 | 采购／供应注册 `#register/buyer`、`#register/supplier` | 访客 | 重复邮箱、密码长度、默认首页 | 身份前端 main.js、identity.py |
| A04 | 加入企业 `#register/join` | 新用户、已有账号 | 受邀邮箱、邀请码、过期、已加入 | 身份前端 main.js、identity.py |
| A05 | 个人与设置 `#profile`，旧链接 `#team`、`#account` | 登录用户 | 企业、产品、团队、结算、通知、安全、修改密码、退出、组织及身份选择、个人历史、开通另一身份 | 身份 main.js、supplier-ui.js |
| A06 | 企业、成员邀请 `#profile` | O 建企业，企业负责人邀请 | 买方、供应、财务角色及生成邀请码 | 企业管理 main.js、identity.py |
| A07 | 分流 `#home`、旧链接和未授权详情 | 全部 | 默认首页、回退、撤权、错误页、重试、权限提示 | 工作台 main.js、identity.py |
| A08 | 可采购供应商地区 `#profile/regions` | P | 中英文名称及编码搜索、多选、恢复、不设偏好与空选区分 | 个人设置 regions.js、regions.py |
| P01 | 采购首页 `#market` | P | 搜索、高级筛选、双市场、行业、推荐、供应商、解决方案、空态 | 市场 market.js、market-search.js、market.py |
| P02 | 商品详情 `#product/{id}` | P | 概览、规格、价格、可用性、评价、原生计费、参考估算、部署区、封面及回退、凭证、历史服务指标 | 市场 trade.js、mobile-trade.js、listing.js、trust.py |
| P03 | 发起询价 | P，桌面在详情页，移动 `#product/{id}/quote` | Token 数量、GPU 时间窗、预估、无容量、主体限制 | 交易 trade.js、mobile-trade.js、procurement.py |
| P04 | 模型 API 市场 `#market/api` | P | 筛选、分页、上下文、双价、用量估算、排序、按 ID 对比、缺价、空态 | 市场 market.js、market-search.js、listing.js、market.py |
| P05 | GPU 算力市场 `#market/gpu` | P | 型号、显存、价格区间、双滑块、登记与可订、排序、地图、对比、缺定位 | 市场 market.js、market-search.js、listing.js、market.py |
| P06 | 供应商与报价比较 `#market/suppliers` | P | 真实供应商卡片、分市场筛选、同类价格排序、GPU 地图、定向询价 | 目录 market.js、market.py |
| P07 | 供应商主页 `#market/suppliers/{id}` | P | 公开简介、已核验资质、资源与指标、联系和商品组合 | 目录 market.js、market.py |
| P08 | 解决方案 `#market/solutions` | P | 行业、任务、用量、租期、双卡估算、地区和库存判断、返回市场 | 方案 solutions.js、market.py |
| P09 | 商品比较（市场内） | P | 2–3 项、横向参数、按 ID 选取、条件重算、独立询价结果 | 比较 compare.js、procurement.py |
| S01 | 供应首页 `#supply` | S | 新用户引导、商品与订单汇总、经营趋势、无设备、出租率、七天排期、租约、刷新 | 供应 supplier.js、supplier_monitor.py、analytics.js |
| S02 | 商品与资质 `#supply/products` | S | 登记档案、资质进度、个人历史、无法上架 | 供应 supplier.js、catalog.py |
| S03 | 供应档案 `#supply/{id}` | S、O | 公开简介、凭证上传、审核、草稿、商品图预览及上传、展示资料、价格与区域校验、发布、暂停、恢复 | 供应 supplier.js、listing.js、catalog.py、covers.py、market.py |
| S04 | 资源登记与核验 `#supply/{id}` | S 登记，O 核验 | 权属、有效期、基准报告、无资源、待核验、已核验 | 供应 supplier.js、fulfillment.py |
| T01 | 询价 `#rfqs`、`#rfqs/{id}` | P、S、O | 筛选、完整编号查询、拒绝、报价、接受、失效、生成订单 | 交易 trade.js、procurement.py |
| T02 | 报价 `#quotes`、`#quotes/{id}` | S 报价，P 从询价查看 | 明细及用途、有效期、条款、成交快照、历史总额、过期 | 交易 trade.js、procurement.py |
| T03 | 消息 `#messages`、`#messages/{id}` | 按工作区授权 | 对方聚合、分类、未读、上下文、消息历史、系统通知、空态、刷新、发送及错误 | 沟通 trade.js、messages.py |
| S05 | 通知 `#notifications`、`#notifications/{id}` | S | 分类、相对时间、事件追踪、加载更多、重试 | 通知 notifications.js、supplier_monitor.py |
| S06 | 履约 `#monitor`、`#monitor/{id}` | S | 订单检测、筛选返回、预留、开通、阶段、用量与配额、订单动态、联系买方 | 履约 monitor.js、supplier_monitor.py |
| S07 | 分析 `#supply/analytics` | S | 时间和指标保留、核验收款、退款、订单额、实测用量、预约小时、商品维度 | 分析 analytics.js、supplier_analytics.py |
| O01 | 订单列表 `#orders` | P、S、F、O | 状态筛选、空态、分页、不同主体视角 | 订单 orders.js、procurement.py |
| O02 | 订单合同 `#orders/{id}` | O 归档，P、S 确认，F 按权限查看 | 订单引导、待归档、单方／双方确认、下载 | 订单 orders.js、procurement.py |
| O03 | 付款与凭证 `#orders/{id}` | P 或买方 F 提交，O 核验 | 待付款、回单待核验、退回、已核验、过期预留、补证，S 不见买方凭证 | 结算 orders.js、attachments.py |
| O04 | 模型履约 `#orders/{id}` | P 调用、S 交付、O 对账 | 普通与流式调用、用量、超时重试、未收费、图片生成 | 模型 orders.js、token*.py |
| O05 | GPU 履约 `#orders/{id}` | O、S、P | 容量复核、开通、交付凭证、验收、结单、续单 | 履约 orders.js、fulfillment.py |
| O06 | 争议与退款 `#orders/{id}` | 按当事方和运营权限 | 发起、补证、处理、审批、实退、容量处置 | 售后 orders.js、procurement.py |
| O07 | 采购履约 `#orders/{id}`、`/manage`、`/bill` | P | 单组状态、服务期进度、资源与缺测、按笔管理、账单返回 | 订单 orders.js、procurement.py |
| B01 | 账单 `#wallet`、`#orders/{id}` | P、S、F、O | 币种、核验、待核验、退款、分视角账单、下载 | 结算 orders.js、procurement.py |
| B02 | 采购历史和预算 `#wallet` | P、F | UTC 月份、预算余额、历史单价、供应商分析、分页、CSV | 采购 orders.js、purchasing.py |
| B03 | Wallet `#wallet` | P | 按核验与实退日期分币种统计、支出趋势、构成、凭证及待付款 | 采购 wallet.js、purchasing.py |
| R01 | 运营待办 `#ops` | O，移动入口沿用主站工作台 | 接单开关、待办筛选、异常队列、引导 | 运营 orders.js、operations.py |
| R02 | 供应审核 `#supply`、`#supply/{id}` | O | 审核、驳回、暂停、恢复、资源核验 | 运营 supplier.js、catalog.py |
