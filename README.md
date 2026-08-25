# FOD 客户流经营看板

FOD 是一个由真实 API 驱动的客户全链路转化、流失预警与跟进闭环系统。项目包含 FastAPI、PostgreSQL 16、规则 Worker、静态前端，以及复用现有 Caddy 的安全发布脚本。

## 本地开发

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
$env:PYTHONPATH = "backend"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

默认开发库是根目录的 SQLite `fod.db`；生产环境由 Alembic 管理 PostgreSQL schema。

## 验证

```powershell
cd backend
..\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider

cd ..
.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider deploy\tests
cd frontend
npm install
npm run check
npm run smoke
```

真实服务浏览器联调：

```powershell
$env:FOD_BASE_URL = "http://127.0.0.1:8000/"
npm run real-api
```

本地离线验证只覆盖应用、脚本和浏览器控制逻辑；不等同于 Docker/Compose 健康检查、Caddy、PostgreSQL 备份恢复、定时或异机备份、公网 TLS、云端可用性或正式数据切换的运行证据。此类操作需要单独授权并按部署手册执行。

## 数据与部署

- CSV 模板与导入说明：[backend/README.md](backend/README.md)
- 生产发布、备份、恢复、回滚：[deploy/README.md](deploy/README.md)
- 公开入口由服务器上的 `/opt/fod/secrets/deploy.env` 配置，仓库不保存真实域名、IP 或登录凭据。

首发按已确认方案写入可清理的过渡种子数据。正式数据导入前，先用 `python -m app.seed --status` 预览，再按部署手册清理种子、导入 CSV，并将 `SEED_ON_START=false`。

## 隐私与登录

公开仓库不保存真实服务器地址、Caddy 路径、登录密码、数据库口令或客户数据。服务器首次部署时运行：

```bash
sudo bash deploy/scripts/configure-private-access.sh
```

脚本交互读取用户名并静默读取两次密码，密码通过 stdin 交给 Caddy 哈希，不进入 Git、命令行参数或日志。部署元数据及必要凭据仅保存在服务器 `/opt/fod/secrets` 的 root-only 文件中。具体安全边界与正式客户数据上线前要求见 [SECURITY.md](SECURITY.md)。

生产应用登录还必须在 root-only `fod.env` 配置 `PUBLIC_ORIGIN`、OIDC issuer/client/secret 和固定的 `AUTH_ENCRYPTION_KEY`。启动会拒绝 HTTP、带 query/fragment 的公开地址、非空 CORS 和缺失或无效的 Fernet key；不得以临时 key 替代长期受管 secret。
