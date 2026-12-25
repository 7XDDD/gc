# 核心规则数值与工程补充文档

> 本文档是《交接开发说明书（给下游 AI 的实现契约）》的配套补充，说明当前代码库的工程结构、数值基线、边界细节与云服务/部署方式。代码仓库：`https://github.com/7XDDD/gc`（`main` 分支）。

## 1. 工程结构与职责边界

| 文件/目录 | 职责 | 注意事项 |
|---|---|---|
| `framework.py` | 枚举（`Faction`/`NodeType`/`UpgradeInterruptPolicy`）、dataclass、`DecisionPolicy` 协议、`SandboxEngine.step` 固定 7 阶段管线 | 管线顺序不可打乱；`MarchOrder` 带可选字段 `issued_tick` |
| `engine.py` | `validate_graph`、`DemoSandboxEngine` 全部数值与结算规则、常量表（`NODE_PROFILES` 等） | **纯核心逻辑**：禁止写入 `pos`、折点、安全区等渲染字段 |
| `level_meta.py` | 关卡坐标 `pos`（归一化）、道路折点 `waypoints`、节点类型标签、安全区、点击热区、`validate()`、`build_level_state()` | 独立元数据层；`export_meta()` 导出前端 JSON |
| `render/template.html` | 可玩交互模板：拖拽连线出兵、在途兵团/辎重动效、双满蓄力环、易主/丢货/遭遇/升级飘字、云登录与云存档/战绩榜 | 有同源 `/api/*` 时走真实引擎；否则使用内置本地最小状态机 |
| `render/index.html` | `tools/build_preview.py` 生成物：把 `level_data.json` 与 25 个切片以 base64 data URI 内联 | **勿手改**，改模板后重跑脚本 |
| `tools/serve_game.py` | 本地/线上 HTTP 服务（标准库 `http.server`），直接调用 `engine.py` 结算 | 按 `X-Session-Id` 隔离多用户对局；读取 `PORT` 环境变量与 `0.0.0.0` 绑定 |
| `tools/slice_assets.py` | 切分拼版：15 个士兵切片（3 阵营 × 5 姿势）+ 9 个建筑切片（3 类型 × 1→3 级） | 新建筑拼版带标题，使用 `BUILDING_BOXES` 精确框裁 + 最大连通域去文字 |
| `tools/remove_static_soldiers.py` | 在原地图底图上去掉印死的静态士兵（周边纹理移植填充） | 输出 `assets/sprites/map_bg.jpg`，原始拼版保留不删 |
| `tools/draw_map_bg.py` | 备选方案：按 `level_meta` 折点程序化重画干净地图底图 | 当前线上未启用，保留为工具 |
| `tools/build_preview.py` | 生成 `render/level_data.json` 与自包含 `render/index.html` | 每次改元数据/模板/切片后执行 |
| `test_sandbox.py` / `test_level_meta.py` | 核心测试（含遭遇战、增援溢出）与元数据测试（含 `engine.py` 防污染断言） | `python -m unittest discover -s . -p "test_*.py"` |

## 2. 固定结算管线与顺序

`SandboxEngine.step` 顺序固定：

```
_collect_commands → _dispatch_orders → _grow_nodes → _update_upgrade_timers
→ _advance_marches → _resolve_arrivals_fifo → _check_victory → tick+1, elapsed+=dt
```

- 外部 UI 直接入队的 `Command` 与 policy 产生的 `Command` 都在 `_dispatch_orders` 消费并清空。
- `_collect_commands` 按 `faction.value` 字典序遍历 policy，保证多阵营顺序确定。
- 新行军 `id` 格式 `m-{tick:06d}-{seq:04d}`，冲突时追加序号；`issued_tick = state.tick` 用于途中遭遇战判定先发/后发。

## 3. 关键边界与数值细节

### 3.1 增援兵力溢出（2026-12-25 新增）
- 同阵营增援：`target.troops += march.troops`（不截断上限）；`target.resource = min(resource_cap, ...)`（资源仍截断）。
- 衰减在 `_grow_nodes` 内完成：仅当 `node.troops > troops_cap` 时执行 `troops -= overflow * OVERFLOW_TROOPS_DECAY * dt`，结果不低于 `troops_cap`。
- 升级判断在 `_update_upgrade_timers` 使用 `troops >= troops_cap - 1e-9`，故**超出上限及衰减过程中升级计时持续累计**。
- 攻城入驻的剩余兵力仍按 `min(troops_cap, ...)` 处理（本次规则仅针对己方增援）。

### 3.2 途中遭遇战（2026-12-25 新增）
- 位置交叉判据：`prev_a + speed_a*dt + prev_b + speed_b*dt >= 1 - 1e-9`，相遇分数 `t` 在 `[0,1]` 内用于排序。
- 同一对兵团在同 tick 不会重复结算，每条兵团每 tick 最多参与一次遭遇战（被移除后不再参与）。
- 若某兵团遭遇后存活且 `progress >= 1.0`，会在同一 tick 的到达阶段继续结算攻城/增援（先遭遇、后到达）。

### 3.3 其他边界
- 攻城失败守军扣减 `atk_power / def_mult`：高防节点（`STRATEGIC`）被磨兵更少，且 `atk_power <= troops * def_mult` 保证扣减不为负。
- 浮点容差 `_EPS = 1e-9`：用于升级双满判断、升级阈值、位置交叉判断，避免 0.1 累加误差导致差一 tick。
- `eliminate_enemies` 中「双方打光只剩 `NEUTRAL`」按契约字面判 `PLAYER` 胜（代码已注释并有单测锁定）。

## 4. 元数据、美术与移动端适配

- **坐标**：`pos: (x, y)` 为相对 1512×2688（9:16）底图的归一化坐标，全部落在竖屏安全区内（`top 6% / bottom 5% / left 3% / right 3%`）；横屏安全区为 `8% / 8% / 6% / 6%`。
- **点击热区**：`hit_radius = 0.078 > visual_radius = 0.052`，前端以 `max(2 * hit_radius * mapWidth, 48px)` 保证触控直径 ≥ 48px。
- **拖拽出兵**：Pointer Events（鼠标/触屏通用），拖拽距离 > 6px 判定为拖拽并显示连线，松手时按放大热区匹配相邻节点。
- **底图静态士兵**：当前线上底图是「原 Gemini 手绘图 + 纹理移植去士兵」，不再有印死的士兵；底图自带的手绘建筑保留，由新版切片叠加在节点位置。若后续彻底改版，可重跑 `tools/draw_map_bg.py` 使用无建筑/无士兵的程序化底图。

## 5. 云服务与线上部署

- 应用：`节点占领策略沙盒`（`wbapp_Ued3WT2UvE8TAGMoTcYPdz`），云服务已激活（`billingStatus = normal`）。
- SDK：前端使用 CDN 形式 `@tencent-ai/workbuddy-cloud-sdk@dev/lib/index.global.js`，以 `publicConfig` 的 `endpoint`、`oauthRelayBaseUrl`、`publishableKey` 初始化。
- 数据库表（RLS 均已开启）：
  - `game_saves`：`owner_id TEXT DEFAULT auth.uid()`、`slot`、`state JSONB`，`UNIQUE(owner_id, slot)`，RLS 仅本人增删改查。
  - `match_records`：`owner_id`、`owner_name`、`result`、`ticks`、`elapsed`、`player_nodes`，公开 SELECT（`USING (true)`）、仅登录用户插入本人记录（`WITH CHECK (owner_id = auth.uid())`）。
- 登录方式：邮箱 OTP（`cloud.auth.sendOtp` + `verifyOtp`）。私有存档读写前先 `getSession()` 做 Auth gate，不使用匿名登录或本地伪造会话。
- 存档同步策略：登录成功后自动读取云端 `slot='main'` 存档并调用后端 `/api/restore` 恢复对局；之后每 20 tick 或分出胜负时自动保存；手动点「云存档」可选择保存或恢复。胜负首次判定时向 `match_records` 插入一条战绩。
- Origin 约束：云 SDK 强制精确 Origin 匹配，`endpoint` 必须与发布域名一致（当前 `endpoint` 与线上分享域名相同，因此线上可用，本地 `127.0.0.1` 打开时云接口不可直连属预期安全行为）。

## 6. 本地运行与常用命令

```bash
# 跑全部测试（当前 38 个用例）
python -m unittest discover -s . -p "test_*.py"

# 重建前端自包含预览页（改元数据/模板/切片后必跑）
python tools/build_preview.py

# 启动可玩服务（本地默认 127.0.0.1:8765，/ 为新版交互页，/play 为旧版）
python tools/serve_game.py --port 8765
```

Git 推送若遇到 Windows `schannel` TLS 握手异常，可临时指定 OpenSSL 后端重试：`git -c http.sslBackend=openssl push origin main`。
