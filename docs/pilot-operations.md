# 试点运行手册

从发布工作树启动 Web 和同源 SVG 工作台。迁移、备份和恢复由独立的数据库管理进程执行。试点和沙箱分别配置 PostgreSQL、登录角色和密钥。

当前版本为 `0022`。升级与回退先读[受控试点与商用核验](AIX-受控试点与商用核验.md)。下方 `0016` 及早期回退记录仅供追溯。

## 本地启动

以下命令从仓库根目录运行，需要 PowerShell 7.2+、Python 3.12+、uv 和 Docker。首次准备本机 Compose 或复用本机数据卷时，在单独窗口输入该实例原有的数据库拥有者密码。首次使用的新卷可以设置新密码。

```powershell
$env:AIX_ENV = 'pilot'
$env:AIX_POSTGRES_PASSWORD = Read-Host '本机 PostgreSQL 拥有者密码' -MaskInput
docker compose -p aix-mvp-01 --profile scanner up -d --wait
uv sync --locked
$ownerPasswordEncoded = [Uri]::EscapeDataString($env:AIX_POSTGRES_PASSWORD)
$env:DATABASE_URL = "postgresql://aix:${ownerPasswordEncoded}@127.0.0.1:5436/aix"
uv run --locked alembic upgrade head
```

首次设置运行角色时，用同一窗口进入本机数据库容器。

```powershell
docker compose -p aix-mvp-01 exec postgres psql -U aix -d aix
```

在 `psql` 中创建独立登录角色并按提示设置专用密码。复用已有运行角色时，直接执行下一步授权脚本。

```sql
CREATE ROLE aix_runtime LOGIN;
\password aix_runtime
\q
```

每次迁移至新版后，用拥有者执行运行角色授权。迁移完成后退出该窗口。

```powershell
Get-Content -Raw -LiteralPath 'ops/grant-runtime.sql' |
    docker compose -p aix-mvp-01 exec -T postgres psql -U aix -d aix -v app_role=aix_runtime
Remove-Item Env:DATABASE_URL, Env:AIX_POSTGRES_PASSWORD
Remove-Variable ownerPasswordEncoded
```

独立本机 PostgreSQL 或受管实例同样使用库 `aix`、`public` 模式和两个角色。迁移后由拥有者在目标库中执行 `psql -v app_role=aix_runtime -f ops/grant-runtime.sql`。运行角色只获业务所需的数据权限。Alembic 版本只读，附件和审计允许读取和追加，业务写权限由脚本逐表分配。

在独立的 Web 进程窗口中，配置授权文本 API 并使用数据库运行角色连接。以下示例的两个文件用 UTF-8 保存于工作树外，授予 Web 进程账号读取权限。DSN 文件保存完整 PostgreSQL URL，例如 `postgresql://aix_runtime:<URL 编码后的密码>@127.0.0.1:5436/aix`。网关密钥文件保存授权密钥。每项配置只设置一个对应变量，文件方式用 `DATABASE_URL_FILE` 和 `AIX_TOKEN_PROVIDER_KEY_FILE`，进程注入方式用 `DATABASE_URL` 和 `AIX_TOKEN_PROVIDER_KEY`。 [授权文本 API 所需变量](../README.md#配置授权文本-api)

```powershell
$env:AIX_ENV = 'pilot'
$env:DATABASE_URL_FILE = 'E:\aix-pilot-private\aix-runtime-dsn'
$env:AIX_TOKEN_PROVIDER_KEY_FILE = 'E:\aix-pilot-private\aix-model-key'
$env:AIX_CLAMD_PORT = '13310'
uv run --locked python -m aix operator operator@example.com --duty operations
uv run --locked python -m aix operator finance@example.com --duty finance
uv run --locked python -m aix preflight
uv run --locked python -m aix serve --port 8765
```

首次分别创建运营和平台财务账号并交互输入密码，后续直接启动 Web。本地源码和合成配置的预检会提示阻断项，切勿据此开放交易。用户通过工作台注册。启动校验试点环境、专用库与运行角色、Alembic 版本、授权模型配置和文件扫描器。仅开 GPU 可设置 `AIX_MARKET_MODE=compute` 并省略模型配置。合成模型或预置占位配置不能验收为可商用。模型启动检查只校验本地配置。已有本机 ClamAV 时可使用其 `AIX_CLAMD_PORT`，或以 `AIX_CLAMSCAN` 指定可执行文件。 [SVG 工作台](http://127.0.0.1:8765/)

## 暂停与恢复

| 范围 | 运营工作台入口 | 影响 |
| --- | --- | --- |
| 试点接单 | 「待办 → 试点接单」 | 可浏览目录。暂停期间阻止新询价、报价、接报价、履约启动、新交付、GPU 开通和模型调用，隐藏受影响的付款指引。 |
| 单个市场 | 「待办」里的市场接单控制 | 暂停指定市场新业务，不影响另一市场。仍受全局开关和部署配置限制。 |
| 单个供应商 | 「供给 → 查看审核资料 → 供应商凭证」 | 暂停该供应商的公开商品和新交易，保留已归档业务记录。恢复仍按供应审核流程检查。 |
| 单个商品 | 「供给 → 查看审核资料 → 供应商品 → 商品交易」 | 对已发布商品暂停目录与新交易。恢复后继续受供应商状态、商品授权和试点接单状态约束。 |

各入口须填写操作原因，服务端校验运营权限并记录审核或暂停事件。暂停后仍可查看历史订单和账单，验收已交付订单并处理回单、争议、退款及待复核用量。暂停影响叠加，恢复后从目录和原交易详情分别核对状态。

分市场接口为 `GET /api/v1/admin/intake/markets` 和 `PATCH /api/v1/admin/intake/markets/{market}`，保存时带上读取时的 `expected_updated_at`。其他运营接口为 `GET /api/v1/admin/intake`、`PATCH /api/v1/admin/intake`、`POST /api/v1/admin/suppliers/{supplier_id}/review` 和 `PATCH /api/v1/admin/products/{product_id}/pause`。接单与商品接口提交 `paused` 和 `reason`，供应商审核提交 `decision` 和 `reason`。

## 监控与审计

| 入口 | 核对内容 |
| --- | --- |
| `GET /healthz` | PostgreSQL 可达时返回 `200`。 |
| `GET /readyz` | 数据库版本与扫描器都可用时返回 `200`，任一失败返回 `503` 及两项检查状态。 |
| `GET /api/v1/admin/system/status` | 使用运营会话读取启动时的 `schema_revision` 和当前非零 `exception_counts`，再到「待办」查看对应订单。 |

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/healthz'
Invoke-RestMethod 'http://127.0.0.1:8765/readyz'
```

用 `python -m aix serve` 启动时，请求日志记录 HTTP 方法、路由模板、状态、耗时和 `request_id`。排查时用响应 `X-Request-ID` 关联数据库中的 `audit_logs.request_id`，按时间和动作查看操作人及业务实体。备份和日志存放在受限目录，按现场授权提供给值班人员。

正式流量由现场入口绑定 TLS 和限流。预发检查应验证实际入口访问、探测失败时摘流、告警送达、正式 ClamAV 签名和事故升级责任人。

## 商品封面与 0016

1. 先备份 `0015` 并在空实例演练恢复，核对应用版本、业务表指纹和附件摘要。准备带相应平台 Pillow wheel 的锁定依赖，确认代理允许 5 MiB 原始请求体。只升级现有实例，切勿对它运行初始化脚本。
2. 排空请求后再次备份。以迁移角色执行 `alembic upgrade 0016`，只给 `products` 添加可空的 `cover_image BYTEA`。不回填旧商品，不改附件、角色和交易。已按原脚本授权的运行角色继承表级 SELECT、INSERT、UPDATE，核对新列读写，禁止商品 DELETE 和附件 UPDATE。新恢复库应执行运行角色授权。
3. 回读 `/readyz`、商品和图片接口。在恢复副本上核对商品 ID、非空封面数量、字节数和 SHA-256，检查草稿不可公开访问。完整 PostgreSQL 自定义转储包括图片。旧版仅允许 `0015` 的备份脚本需配套更新。
4. 迁移前可回到原应用。迁移成功后如需撤回功能，保持 `0016`，使用已演练的旧应用兼容构建（旧版代码加同一份 0016 迁移文件），再检查就绪、订单、账单和图片摘要。原版只接受 `0015`，不能直接启动。不要降级、清库或将备份覆盖到运行库。下面的历史降级演练不适用于当前版本。

## 备份、恢复与版本回滚

1. 记录代码版本、Alembic 版本和备份时间。备份包含 PostgreSQL 中的订单、附件原始字节、账单凭据和审计。演练使用独立实例中的空恢复库，以迁移角色恢复并重新配置运行权限。
2. 用受限的 PostgreSQL 凭据分别配置源实例和恢复实例。以下 `service` 名称是本机 libpq 连接配置示例，`$backup` 指向 E 盘受保护目录中的新文件。

   ```powershell
   pg_dump --format=custom --no-owner --no-acl --file "$backup" --dbname 'service=aix_pilot_backup'
   pg_restore --single-transaction --exit-on-error --no-owner --no-acl --dbname 'service=aix_pilot_recovery' "$backup"
   psql --dbname 'service=aix_pilot_recovery' -v app_role=aix_runtime -f ops/grant-runtime.sql
   ```

3. 在恢复库比较订单 ID 和状态、附件归属及下载的 SHA-256、账单详情与 CSV。按订单和币种核对已核验实收、实退以及净收，同时检查原审计事件。仅向隔离恢复库启动对应版本的工作台。
4. 回滚演练先关闭外部入口，等待在途请求结束并停止 Web 和其他处理进程，再保存当前数据库快照与三项暂停状态。AIX-06 需要 Alembic `0011`，在恢复副本上执行 `alembic downgrade 0011` 后用既有 AIX-06 源码启动。此降级移除试点接单状态及商品暂停标记，因此旧版验证期间保持入口关闭。逐项重查历史订单、附件和账单。
5. 回到新版时，用拥有者执行 `alembic upgrade head`，再次应用运行角色授权，重新设置原暂停范围并复核。核对健康检查、Token 与 Compute 双轨及异常用例后，按现场放行流程恢复入口。

## 本机演练记录

下列命令在正式试点工作树根目录执行，使用本机的独立 PostgreSQL 端口 `55508` 和 `55509`、测试扫描端口 `13327` 以及 AIX-06 源码快照。复跑前需准备独立源库、空恢复库和新的输出路径。测试库及快照配置保留在 E 盘工作树外。

```powershell
$qa = 'E:\AiX-QA\aix07'
$qaPython = 'E:\AiX\.venv\Scripts\python.exe'
& $qaPython -B -u -X utf8 -m tests.aix07_recovery `
  --source-settings "$qa\settings-source.json" `
  --restore-settings "$qa\settings-restore.json" `
  --baseline-root "$qa\baseline" `
  --pg-bin 'E:\AiX-QA\aix02\pgsql\bin' `
  --output-dir "$qa\recovery"
node "$qa\svg-render-smoke.mjs"
```

恢复和回滚演练 8 项通过。恢复前后 26 张表的数据指纹一致，包含 103 条审计事件和 26 条附件记录。旧版在 `0011` 读取到相同的订单、附件和账单。恢复到新版后，Token 和 Compute 两条合成流程重新结单。恢复证据在 `E:\AiX-QA\aix07\recovery\evidence.json`。工作台合成渲染与提交检查 6 项通过，日志为 `E:\AiX-QA\aix07\svg-render-smoke.log`。

补充演练用旧版代码在 `0011` 各结一笔 Token 和 Compute 订单。升级回 `0012` 后，两笔订单的业务记录、审计和 API 结果一致。日志为 `E:\AiX-QA\aix07\rollback-legacy-dual.log`。

同轮在独立实例 `55510` 启动实际回环 Web 服务，验证源 SVG、运行角色限制、健康探测和审计关联。Web 与暂停回归各通过 5 组，日志为 `E:\AiX-QA\aix07\aix07-web.log` 和 `E:\AiX-QA\aix07\aix07-pause.log`。 [本机回归命令](../tests/README.md#aix-07-web暂停与恢复)
