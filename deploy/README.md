# FOD 生产部署手册

本目录把 FOD 作为独立项目部署到服务器，复用现有 Caddy，但不读取或复用其他项目的数据库与秘密。公开入口由服务器上的 root-only 配置确定；应用仅绑定 `127.0.0.1:4321`；PostgreSQL 没有宿主机端口。

## 目录与服务

服务器目录：

- `/opt/fod/releases/<release-id>`：不可变发布包。
- `/opt/fod/current`：当前发布的符号链接。
- `/opt/fod/data/postgres`：PostgreSQL 16 数据。
- `/opt/fod/secrets`：运行环境、Basic Auth 和部署状态，权限 `600/700`。
- `/opt/fod/backups`：Caddy 备份、首页基线和每日数据库备份。

Compose 服务是 `fod-app`、`fod-worker`、`fod-db`。应用容器启动时先执行 `alembic upgrade head`，成功后才启动 Uvicorn；`AUTO_CREATE_SCHEMA=false`，生产结构只由 Alembic 管理。Worker 等待应用健康后启动，并以最近一次成功计算 cycle 的 heartbeat 新鲜度作为健康状态。

## 首次发布

把完整仓库上传到服务器的临时目录，例如 `/tmp/fod-release`。不要把任何本地 `.env` 或业务导出文件一起上传。首次部署先交互配置公开地址、Caddy 位置和看板登录信息：

```bash
cd /tmp/fod-release
sudo bash deploy/scripts/configure-private-access.sh
```

密码输入全程不回显，也不会作为命令行参数、环境变量或日志内容传递。脚本通过 stdin 交给 Caddy 生成 bcrypt hash；真实密码只写入 `/opt/fod/secrets/initial-access.txt` 和自动验收使用的 `fod.netrc`，两者均为 `root:root 0600`。`deploy.env` 只保存公开地址和 Caddy 路径等非密码配置。

然后执行发布：

```bash
cd /tmp/fod-release
sudo bash deploy/scripts/deploy-release.sh /tmp/fod-release
```

脚本会依次完成：

1. 创建 `/opt/fod` 目录和独立随机密码；已存在的秘密不会覆盖。
2. 在修改路由前保存现有首页响应及校验值。
3. 建立新的不可变 release，先校验 Compose 并构建镜像；更新发布会在迁移前创建并解析校验一次 PostgreSQL 备份，首发因没有旧库而跳过。
4. 原子切换 `current`，再启动数据库、执行 Alembic 迁移、API 和 Worker。
5. 等待 `http://127.0.0.1:4321/healthz` 健康。
6. 备份交互配置中指定的宿主机 Caddyfile，只插入带开始/结束标记的 FOD 区块。
7. 在指定 Caddy 容器中执行 `caddy validate`，成功后无停机 reload。
8. 使用受信任的公网 TLS 验证原首页响应未改变、未认证 `/fod/` 为 `401`，并验证认证后的页面、健康、overview 和 alerts API。
9. 启用每日 PostgreSQL 备份 timer。

恢复 trap 在任何 release/current 变更前注册。更新失败时会切回旧 release、恢复旧容器，并保持原 FOD 路由；若新发布已经重装过路由，则从旧 release 再安装并验证。首发失败时只移除本次新增路由、停止 FOD 容器并清理失败的 `current` 链接；数据库目录、release、秘密和备份不删除。

初始访问密码不会输出到终端。用下面命令领取：

```bash
sudo cat /opt/fod/secrets/initial-access.txt
```

如需使用自选用户名和密码，重新运行交互配置脚本；它会先备份旧秘密，更新失败会恢复原文件：

```bash
sudo bash /opt/fod/current/deploy/scripts/configure-private-access.sh
```

交付后立即轮换：

```bash
sudo bash /opt/fod/current/deploy/scripts/rotate-basic-auth.sh
```

## 更新、状态与日志

每次更新使用新的 release id；缺省值是 UTC 时间戳：

```bash
sudo bash deploy/scripts/deploy-release.sh "$PWD" 20260819-02
sudo docker compose --project-name fod \
  --env-file /opt/fod/secrets/fod.env \
  --file /opt/fod/current/docker-compose.yml ps
sudo docker compose --project-name fod \
  --env-file /opt/fod/secrets/fod.env \
  --file /opt/fod/current/docker-compose.yml logs --tail=200 fod-app fod-worker
```

结构化应用日志写到容器 stdout/stderr；Docker 日志驱动按每文件 10 MB、最多 5 个文件轮换。

## 数据备份与恢复演练

定时器每天北京时间 03:15（附加最多 15 分钟随机延迟）执行 `pg_dump`，保留 7 天：

```bash
sudo systemctl status fod-postgres-backup.timer
sudo systemctl start fod-postgres-backup.service
sudo journalctl -u fod-postgres-backup.service -n 100 --no-pager
sudo ls -lh /opt/fod/backups/postgres
```

备份是 PostgreSQL custom format，并带 SHA-256 文件。备份脚本只有在 `pg_restore --list` 能解析 archive 后才发布文件和执行 7 天轮换。首次上线成功后立即手动运行一次备份，并验证 archive：

```bash
sudo bash /opt/fod/current/deploy/scripts/verify-postgres-backup.sh \
  /opt/fod/backups/postgres/fod_<timestamp>.dump
```

恢复必须先在无网络、无宿主机端口、tmpfs 数据目录的隔离 PostgreSQL 中演练，不能直接覆盖生产库。演练除校验 archive、表和 Alembic revision 外，还会验证五张核心业务表的非负行数，以及一组无真实客户信息的 event/alert/followup 关联标记。当前过渡 fixture 使用默认标记；正式数据切换后，必须在变更方案中预先指定等价的非生产验证标记，不能关闭或绕过此检查：

```bash
sudo bash /opt/fod/current/deploy/scripts/restore-postgres-drill.sh \
  /opt/fod/backups/postgres/fod_<timestamp>.dump
```

本仓库的本地离线测试只验证上述脚本的控制逻辑和失败分支；它不证明实际 Docker 容器重启、Docker healthcheck、Caddy、PostgreSQL dump/restore、systemd timer、异机备份、公网 TLS、云可用性或正式数据切换。

上述本机 7 天副本无法抵御整机或云盘丢失。正式业务数据接入前，必须把已验证的 `.dump` 与 `.sha256` 同步到受控异机/对象存储，并为备份失败配置告警。

## 迁移与正式数据切换

应用回滚不会、也不得自动执行 Alembic downgrade。每个数据库变更必须与紧邻的上一 release 向后兼容；删除列、改名、收紧约束等破坏性变化使用“先扩展、双读/双写、后收缩”的至少两次发布。更新发布和显式回滚都会先创建逻辑备份，但备份不能替代兼容迁移设计。

首发按已确认方案保留 `SEED_ON_START=true`，只用于业务数据尚未就绪时的联调。切换正式数据应在变更窗口按以下顺序执行：

1. 立即备份并完成隔离恢复演练。
2. 预览 seed 范围，不要先凭页面数字判断：

   ```bash
   sudo docker compose --project-name fod --env-file /opt/fod/secrets/fod.env \
     --file /opt/fod/current/docker-compose.yml exec -T fod-db \
     psql --username=fod_app --dbname=fod --command \
     "SELECT count(*) AS seed_events FROM customer_events WHERE event_metadata->>'seed'='true'; SELECT count(*) AS seed_alerts FROM customer_alerts WHERE dedupe_key LIKE 'seed:%';"
   ```

3. 在事务中清理已确认的过渡 seed（seed alert 的关联 followup 由外键级联），并清空将由 Worker 重算的快照：

   ```sql
   BEGIN;
   DELETE FROM audit_logs WHERE actor = 'seed';
   DELETE FROM customer_alerts WHERE dedupe_key LIKE 'seed:%';
   DELETE FROM customer_events WHERE event_metadata->>'seed' = 'true';
   DELETE FROM metric_snapshots;
   COMMIT;
   ```

4. 把 CSV 临时复制到 `fod-app` 的 `/tmp`，先以 `--mode validate` 预览并修正全部行错误，再按数据责任人批准的 `insert` 或 `upsert` 模式导入 customer-events、alerts、followups。
5. 将 `/opt/fod/secrets/fod.env` 中 `SEED_ON_START=false`，重启 app/worker，运行部署验证和重启恢复测试；正式 CSV 对账通过后再删除容器 `/tmp` 中的导入文件。

## 回滚与停用

切回上一个 release（保留公开路由）：

```bash
sudo bash /opt/fod/current/deploy/scripts/rollback-release.sh
```

也可指定 release id。脚本在切换前备份数据库并构建目标镜像，等待健康后再次验证公开入口。如果目标启动或验证失败，会恢复原 symlink、原容器和原路由。数据库 schema 不向下迁移，因此目标 release 必须兼容当前 schema。

若要完全撤下 FOD 但保留全部可恢复数据：

```bash
sudo bash /opt/fod/current/deploy/scripts/disable-fod.sh
```

它只移除 Caddy 中的 FOD 受管区块、停止 Compose 和备份 timer；不会执行 `down -v`，不会删除数据库、release、秘密或备份。

## Caddy 安全边界

`caddy_patch.py` 只在现有站点的 `reverse_proxy http://127.0.0.1:8081` 之前插入 FOD 区块。找不到且仅找不到一个该兜底代理时会拒绝编辑。每次操作都先复制原文件；验证或 reload 失败会立刻恢复并 reload 备份。

受管路由行为：

- `/fod` 永久重定向到 `/fod/`。
- `/fod/*` 先经过独立 Basic Auth，再剥离 `/fod` 前缀转发到 `127.0.0.1:4321`。
- `Authorization` 不转发给应用。
- 现有站点安全响应头与根路径兜底代理保持原样。

## 上线检查单

```bash
sudo bash /opt/fod/current/deploy/scripts/verify-deployment.sh
curl -sS http://127.0.0.1:4321/healthz
curl -o /dev/null -w '%{http_code}\n' "$PUBLIC_ORIGIN/fod/"
sudo bash /opt/fod/current/deploy/scripts/test-restart-recovery.sh
```

首次上线的维护窗口还应执行一次包含数据库重启的完整恢复测试：

```bash
sudo bash /opt/fod/current/deploy/scripts/test-restart-recovery.sh --include-db
```

脚本按 Compose service 定位容器，依次等待数据库、API 和 Worker heartbeat 健康，再验证公开页面与核心只读 API。最后仍需在浏览器中确认领取、五种跟进结果和刷新持久化流程。
