# AiX 中英术语与维护

本轮支持 `zh-CN` 和 `en`。默认中文，英语采用美式拼写。首次访问与浏览器系统语言无关。右上角的语言按钮显示可切换到的语言，移动端登录后保留地球图标，并可从个人中心的 Language 下拉框选择。语言名称使用各自的本名。

## 核心用语

| 场景 | 中文 | 英文 | 含义及用法 |
|---|---|---|---|
| 身份 | 采购方、供应方 | Buyer, Supplier | 按当前组织下有效的工作台显示 |
| 身份 | 财务、运营 | Finance, Operations | 运营审核与业务工作台独立，财务动作取决于权限 |
| 身份 | 个人买方、企业、工作台 | Individual buyer, Organization, Workspace | 平台生成的个人身份用固定标签，企业与公开供应名称保持原文 |
| 导航 | 市场、工作台、账单 | Market, Dashboard, Billing | 概括性导航，详情与子页在工作台内展开 |
| 采购 | 询价、发起询价 | Request for Quotation (RFQ), Request a quote | 买方发起，列表及导航可用 RFQs |
| 供应 | 报价、报价历史 | Quote, Quote history | 供应方提交价格、数量、税费和有效期 |
| 采购 | 等待报价、已报价、已拒绝 | Awaiting quote, Quoted, Declined | 询价状态，不代表已生成订单 |
| 交易 | 确认合同、合同已归档 | Confirm contract, Contract file archived | 运营归档后双方分别确认 |
| 付款 | 待付款 | Awaiting payment | 订单在付款阶段且没有待核验的回单 |
| 付款 | 付款待核验 | Payment pending verification | 已提交回单，等待运营核验，已核验金额不会增加 |
| 付款 | 付款已核验 | Payment verified | 运营独立核验到账 |
| 付款 | 付款凭证、到账凭证 | Proof of payment, Proof of deposit | 买方付款和运营核验各自提供凭证，遵循原访问控制 |
| 履约 | 履约、预留、开通 | Fulfillment, Reservation, Provisioning | 预留与开通分别记录，未开通的预留不计入已出租 |
| 履约 | 待验收、验收交付、已完成 | Awaiting acceptance, Accept delivery, Completed | 买方验收后还需完成结单步骤 |
| 售后 | 争议中、部分退款、已退款 | In dispute, Partially refunded, Refunded | 批准退款与核实实退分开 |
| 账务 | 账单明细、预算、用量对账 | Statement, Budget, Usage reconciliation | 保留原币种，按业务指定的 UTC 月份统计 |
| 模型 | 输入 Token、输出 Token、API 调用 | Input token, Output token, API call | 模型 ID、请求 ID、返回内容保持原文 |
| 算力 | GPU 小时、出租率、空闲 | GPU-hour, Rental rate, Idle | 区分设备张数与一段时间内的 GPU 小时 |
| 服务 | 证据不足／数据不足 | Insufficient data | 样本不足时不显示虚构的零值或成功率 |

## 双市场与分析口径

| 中文 | 英文标签 | 范围 |
|---|---|---|
| 服务地区 / 部署地区 | Service region / Deployment region | 目录服务范围与部署区域分开查询，不根据地图反推。 |
| 输入单价 / 输出单价 | Input price / Output price | 指明币种与每多少 Token。两项分别维护。 |
| 预估月费 | Est. monthly | 仅用于比较。任一必要价格缺失时无法估算。 |
| 已登记 / 租期可订 | Registered GPUs / Bookable in window | 后者取给定时段可满足单笔订单的最大卡数。 |
| 已核验收款 / 已确认退款 | Verified receipts / Confirmed refunds | 各用独立日期、币种和事件。与订单金额及最终结算分开。 |

`store.*`、`listing.*`、`analytics.*` 与对应的服务端错误码由两种字典同时维护。切换语言需保留筛选、用量、比较 ID、租期、费用明细与当前工作区。金额以十进制字符串传输。详见[双端统一与采购市场](AiX-双端统一与采购市场.md)。

## 文案与业务数据

- 统一入口是 `AIX-UI-SVG-Sources/app/i18n.js`。两个 JSON 词典都以稳定键维护整句，变量使用具名占位符，例如 `order.reference` 对应 `Order {id}`。英语数量为 1 时按需要选取同名的 `.single` 条目。禁止以英文或中文展示值控制提交、授权或状态判断。
- `t(key, params)` 给出当前语言的纯文本。动态 UI 用 `msg(key, params)` 记录应随语言变化的文案，通过 `markup`、`setText`、`setLabel` 或 `translatedOption` 绑定。用户内容按原方式转义后保留。插值结果写入文本或属性，不重新解释成 HTML。属性绑定保存在所属元素上以兼容 WebKit。
- 语言选择保存在同源浏览器的 `localStorage["aix.language"]`。切换更新现有节点和 `html.lang`、标题、辅助标签，不调用业务接口，不替换表单，也不重新挂载工作台。新打开或刷新的同源页面读取最后选择。已打开的其他标签页可保留自己的当前展示语言。
- `amount`、`decimal` 只格式化显示，不通过浮点数重新计算金额。完整金额示例为中文 `15.00 USD` 和英文 `USD 15.00`。时间由 `Intl` 按页面语言显示，业务指定 UTC 的字段仍使用 UTC。设备本地时间的输入旁标明时区。原生日期选择器和文件系统对话框遵循设备语言。
- 旧 API 的状态和响应体保留。服务端 `aix/error_codes.py` 与 `aix/main.py` 输出 `X-AIX-Error-Code`，前端只消费已知键、结构化字段或 HTTP 状态。未知文案用本地通用提示。订单列表的 `payment_pending_verification` 仅表明是否有待核验回单。明细继续按访问范围过滤。账单列表仅在请求 `with_buyer_type=true` 时增加买方类型，用于翻译个人标签。
- 成交快照、文件、聊天、商品、企业、用户输入和已生成凭证不回写。账单和采购历史 CSV 保持机器接口的列名、顺序和数值。当前版本没有邀请邮件和平台生成的合同 PDF。将来如增加，应在生成时明确传入收件语言，并保留归档时的原件。

## 发布检查

1. 新增文案时同时修改 `zh-CN.json`、`en.json`，更新页面清单对应行。新服务指标以稳定名称增加 `trust.metric.*`、`trust.definition.*`。遇到接口新错误要补充服务端映射和双语提示，避免直接渲染异常文本。
2. 在工程根目录运行 `python -B -m tests.aix_i18n`，核对重复键、两语集合、占位符、遗留中文、未引用键、错误码和服务指标。开发时缺键会打印警告，自动化浏览器用例把警告计为失败。
3. 使用隔离回归数据库与模拟扫描服务运行 `tests.aix_bilingual`、`tests.aix_bilingual_paths`、`tests.aix_bilingual_image`、`tests.aix_market_browser`、`tests.aix_market_layout`、`tests.aix_supplier_v02_browser` 和 `tests.aix08_browser`。各模块使用 `--settings`、`--browser` 和独立的 `--output-dir`。交易用例分别选择 `--language zh-CN` 和 `--language en` 并各运行一次 `--mobile`。不得复用预发参数。用例会创建测试组织、商品及订单。
4. 完成证据汇总后运行 `python -B -m tests.aix_i18n --evidence-dir <证据目录>`，逐项比对页面编号、测试描述和桌面／移动截图。独立非中文测试者按 `AIX-English-acceptance.md` 执行，并另行记录体验和阻塞点。自动化不会代替该签收。
