# 印房留签坏码复扫放行

印房质检的纯后端工作流。一批留签按**码枪型号**统计坏码占比的上下界，未复扫的签也计入；上界严格超过 10% 的型号改送复扫。晚到的扫码纠错会暂停引用了旧结论的在用放行版本，重印照常派单；只有覆盖了全部已到事件、且重新达标的重算才能发布新版本恢复留签。

## 业务规则

1. **上下界口径（同批、同一码枪型号的全部留签，未复扫也算进去）**
   - 下界 = 已确认坏码数 / 留签总数
   - 上界 = （已确认坏码数 + 未复扫签数）/ 留签总数
   - 一枚都没复扫的型号上界为 100%，不可能直接放行。
2. **10% 闸门**：型号上界**严格大于**阈值（默认 10%，恰好 10.000% 算达标）即改送复扫；全部型号达标才允许发布放行版本。
3. **晚到纠错**：扫码事件是只追加账本。纠错推翻某个在用版本引用过的结论时，该版本对这枚签所属型号的留签立即转为暂停（`suspended`），其它型号照常。
4. **重印照派**：只要当前有效结论是坏码就下重印单，型号暂停不影响重印；坏→好的纠错不会撤销已合法派出的重印单。
5. **水位线闸门**：重算在批次行锁内读取 `last_event_seq` 并写入评测水位线；发布在同一把锁内重算。任何漏掉纠错的重算其水位线都落后于当前批次，无法通过发布，因此**漏纠错的重算不得恢复留签**。
6. **版本与回读**：新达标版本发布后旧版本转为 `superseded`。可回读每个版本的原放行依据（评测、引用的扫码事件序列号、各型号上下界）和每枚签眼下的去向与完整轨迹。

## 架构

- FastAPI + PostgreSQL，同步事务型工作流，无消息队列与后台 worker。
- 同批次的一切写入在一个事务内对 `batches` 行加 `SELECT … FOR UPDATE`（并以 `pg_advisory_xact_lock` 覆盖建档前的空行场景），把"纠错与发布"完全串行化。
- 领域规则是无 IO 的纯函数（`src/domain/`），持久化走仓储协议（`src/models/base.py`），有两个适配器：
  - `PostgresRepository`：生产实现。
  - `MemoryRepository`：每批次可重入锁，语义对齐行锁，供无数据库测试和真实线程并发测试使用。

## 本机启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18242/healthz
curl --fail http://127.0.0.1:18242/api/workflow
```

直接访问 API 用端口 19242，经网关用 18242，PostgreSQL 映射到 17742，均绑定回环地址。`SEED_DEMO=true` 时启动会装载一个覆盖完整生命周期的演示批次 `print-batch-demo-Z17` 与三种角色。

| 用户 | 角色 |
|---|---|
| analyst | 建档、录入复扫、提交纠错与重算、履约重印 |
| reviewer | 发布放行版本、读取审计 |
| reader | 只读回读 |

## API 一览

| 方法与路径 | 角色 | 说明 |
|---|---|---|
| `POST /api/auth/login` | 公开 | 换取 JWT |
| `POST /api/batches` | analyst | 建批次（签码批次内唯一，带码枪型号） |
| `GET /api/batches` / `/{id}` | 登录 | 批次列表与详情 |
| `PUT /api/batches/{id}/labels/{code}/scan` | analyst | 首次复扫录入（ok/bad） |
| `PUT /api/batches/{id}/labels/{code}/correction` | analyst | 晚到纠错，必须改变原结论 |
| `POST /api/batches/{id}/evaluations` | analyst | 重算，返回各型号上下界与闸门结论 |
| `POST /api/batches/{id}/releases` | reviewer | 达标才发布新版本，否则 409 |
| `GET /api/batches/{id}/releases` / `/{version}` | 登录 | 版本列表 / 单版本放行依据与去向 |
| `GET /api/batches/{id}/model-status` | 登录 | 各型号实时上下界、闸门与暂停标记 |
| `GET /api/batches/{id}/labels` / `/{code}` | 登录 | 签去向列表 / 单签完整轨迹 |
| `GET /api/batches/{id}/reprints` | 登录 | 重印单队列 |
| `POST /api/batches/{id}/reprints/{rid}/fulfill` | analyst | 重印履约 |
| `GET /api/audit` | reviewer | 审计事件 |

## 测试

```bash
cd backend
pip install -r requirements-dev.txt
# 无需数据库：领域规则、服务工作流、HTTP 全流程、真实线程并发
REPOSITORY_BACKEND=memory JWT_SECRET=$(python -c "print('a'*48)") python -m pytest
```

并发正确性由 `tests/test_concurrency.py` 用真实线程验证：发布与纠错同时发起时，要么纠错先提交导致发布因闸门失败、要么发布先提交后被纠错暂停，绝不出现"发布成功且纠错丢失"或"在用版本未暂停"。

同一套仓储契约测试（`tests/test_repository_contract.py`）在提供 `TEST_DATABASE_URL` 时会额外对真实 PostgreSQL 执行：

```bash
TEST_DATABASE_URL=postgresql://lab:local-lab-only@127.0.0.1:17742/lab python -m pytest
```

## 源码地图

- `src/domain/stats.py`：坏码率上下界与 10% 闸门纯函数。
- `src/domain/lifecycle.py`：版本暂停/取代状态机、单签去向优先级、引用命中与水位线判定。
- `src/services/`：`batches`、`scanning`（复扫/纠错/重印派单）、`releases`（重算/发布/回读）、`labels`、`reprints`。
- `src/models/`：仓储协议与 Postgres、内存两个适配器。
- `migrations/`：表结构、约束与索引。

License: MIT
