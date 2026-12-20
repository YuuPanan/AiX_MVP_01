# AIX-01 隔离回归

本目录归档正式试点和独立沙箱的接口回归。脚本通过各自工作树的 FastAPI 应用执行请求，记录迁移后的历史数据和两条模拟订单。运行器在子进程注入测试配置，测试账号密码每次生成，工作树外保存测试数据和配置。

## 依赖及测试目标

- 使用 `pyproject.toml` 和 `uv.lock` 的 Python 3.12+ 环境，运行 `uv sync --locked` 安装。脚本使用已声明的 FastAPI、httpx、SQLAlchemy、psycopg 和 Alembic。
- 使用独立的本机 PostgreSQL 17 实例，监听 `127.0.0.1` 的高位测试端口 `49152–65535`，设置 `cluster_name=aix_local_regression`。创建由 `aix_regression_owner` 拥有的空数据库 `aix`，和受限 Web 角色 `aix_regression`。另建空数据库 `aix_mvp_sandbox`，由同名沙箱角色拥有。各角色使用独立测试密码。测试程序连接后再次核对服务端实例标记、当前角色和数据库。
- 使用独立的本机 ClamAV `clamd` 进程和测试签名，监听专用端口，例如 `13322`。上传文件和试点启动探测调用这个扫描器。
- 在 E 盘工作树外准备配置 JSON。用 `migration` 执行迁移及夹具准备，用 `pilot` 启动试点 Web，用 `sandbox` 运行独立沙箱。将配置、测试夹具和数据库数据目录保留在 E 盘的独立测试目录。

```json
{
  "pilot": "postgresql://aix_regression:<测试密码>@127.0.0.1:55502/aix",
  "migration": "postgresql://aix_regression_owner:<迁移密码>@127.0.0.1:55502/aix",
  "sandbox": "postgresql://aix_mvp_sandbox:<另一测试密码>@127.0.0.1:55502/aix_mvp_sandbox",
  "scanner": 13322
}
```

## PowerShell 命令

在正式试点仓库根目录运行。以下路径为独立测试目录示例。

```powershell
$qa = 'E:\AiX-QA\aix02'
$settings = Join-Path $qa 'settings-baseline.json'
$data = Join-Path $qa 'baseline-data'
uv run --locked python -B tests/aix01/run.py pilot-prepare --settings $settings --output-dir $data
# 使用迁移角色连接独立测试库，执行 ops/grant-runtime.sql，传入 -v app_role=aix_regression。
uv run --locked python -B tests/aix01/run.py pilot-verify --settings $settings --output-dir $data
uv run --locked python -B tests/aix01/run.py sandbox --settings $settings --output-dir $data --sandbox-root E:\AiX
```

正式试点 `prepare` 从空库升级至 `0005`，创建历史样本后升级至当前发布版本。`verify` 使用同一测试库和输出目录，完成独立到账凭证的正向确认。沙箱使用另一个空库，运行成果保留在输出目录中的 `sandbox-dataset`。重跑时为该轮指定新的空测试库和输出目录。

## 验证范围

| 分类 | 内容 |
| --- | --- |
| 已覆盖 | 正式配置启动成功，八组缺失配置和沙箱配置启动失败。样例账号、虚拟流水、缺独立到账凭证、复用买方凭证或相同文件、金额不符、GPU 缺开通资料及历史缺证推进均被拒绝。独立合成凭证审核后订单可进入履约。 |
| 已覆盖 | 历史样本在迁移和拒绝写入前后核对九张业务表的数据指纹，历史已结单详情、付款和开通记录仍可读。 |
| 已覆盖 | 沙箱 Compute 和 Token 模拟订单从询价到结单，回单、预留、开通、验收和结单事件完整，详情、账单列表和 CSV 对账一致。Token 重放未重复计费，沙箱测试阻断模型 HTTP 请求。 |
| 跳过 | 本归档运行器为定向回归。独立沙箱工程的全量 pytest 用例单独执行和统计。 |
| 未验证 | 真实到账和凭证来源、实际 GPU 上架或开通、真实模型上游、正式签名库、原有数据库中的真实记录。 |

## AIX-02 修改前的基线结果

在 `main@ff61949` 和现有 AIX-01 本地改动上，使用独立 PostgreSQL 和本机 ClamAV 运行三个归档阶段，均以退出码 `0` 完成。正式试点历史样本从 `0005` 升至 `0007`，九张表指纹一致。正式启动的八组反例均被拦截，独立凭证的正向对照通过。沙箱 Compute 结单 USD 14.40，Token 结单 USD 4.00，计费用量与防重放检查通过。

独立沙箱运行 `python -B -m pytest -q -p no:cacheprovider`，15 通过、0 失败、27 个数据库用例因未设置该套件的数据库地址跳过，保留一项现有 TestClient 弃用提示。上表中的定向接口回归使用独立数据库覆盖双市场流程。

AIX-02 改动后用 `settings-final.json` 在另一套独立测试库重跑三个阶段，均退出 `0`。试点历史样本从 `0005` 升至 `0008`，九张业务表原有字段指纹一致，正式启动和缺证拦截仍有效，沙箱两笔订单结单金额保持一致。
