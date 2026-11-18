# 公文督办系统（gwgl）

基于 Flask + SQLite 的局域网公文流转与督办管理系统，面向县级机关科室的日常收发文登记、领导签批归档与工程审计台账管理。

单机部署、无外部数据库依赖，适合内网环境（科室终端 5–20 台）。

---

## 一、功能模块

| 模块 | 说明 |
| --- | --- |
| 公文跟踪台账 | 收文登记、文号校验、承办科室、办理状态、附件上传、序号自动分配 |
| 领导签批 | 纸质签批与电子签批两类记录，同一数据表按 `sign_type` 区分，序号仅纸质渠道占用 |
| 审计台账 | 预算评审（开工前）与结算监督（完工后）两段式链条，按类型自动带出审核单位与表名 |
| 会议工具 | 通知文本粘贴后自动展开集合词（"各镇"→ 各乡镇列表）、单位别名归并、签到表比对 |
| 统计分析 | 首页分渠道统计卡片、签批规律分析 |
| 系统管理 | IP 白名单、操作日志、数据库备份、HTTPS 证书生成 |

---

## 二、技术栈

- Python 3.10+
- Flask 2.x + Jinja2
- SQLite 3（WAL 模式）
- APScheduler（定时备份）
- openpyxl（Excel 导入导出）
- pypinyin（拼音检索）
- pystray + Pillow（可选托盘图标，仅桌面环境）
- Chart.js（前端图表，随包内置，无 CDN 依赖）

---

## 三、目录结构

```
.
├── main.py                  # 入口：初始化数据库、调度器、HTTPS 启动
├── app.py                   # Flask 应用工厂、密钥加载、蓝本注册
├── config.py                # 配置：路径、白名单兜底、AI、乡镇与单位别名表
├── models.py                # 建表语句与索引（含唯一索引兜底）
├── scheduler.py             # 定时任务（自动备份）
├── tray.py                  # 桌面托盘（服务器模式自动跳过）
├── generate_cert.py         # 自签 HTTPS 证书生成
├── routes/
│   ├── dashboard.py         # 首页统计
│   ├── gongwen.py           # 公文跟踪台账
│   ├── lingdao.py           # 领导签批 / 电子签批
│   ├── audit.py             # 审计台账
│   ├── meeting.py           # 会议工具
│   └── other.py             # 导入导出、备份、白名单等
├── utils/
│   ├── db.py                # 连接管理、写锁内原子插入
│   ├── crud.py              # 通用增删改
│   ├── wenhao_check.py      # 文号查重与锁内查重回调
│   ├── helpers.py           # 文件上传、格式化
│   ├── backup.py            # SQLite 在线备份
│   └── logger.py            # 操作日志
├── templates/               # Jinja2 模板
├── static/                  # 静态资源（含 Chart.js）
├── systemd/gwgl.service     # systemd 单元模板
├── start.sh                 # 手动启动脚本
├── deploy.sh                # 注册 systemd 服务
├── setup.sh                 # 离线一键部署（需自备 offline_packages/）
└── requirements.txt
```

---

## 四、部署

### 4.1 在线安装（推荐，可联网）

```bash
# 1. 获取代码
git clone <仓库地址> /opt/gwgl
cd /opt/gwgl

# 2. 创建虚拟环境并安装依赖
python3 -m venv venv
./venv/bin/pip install -r requirements.txt

# 3. 生成自签 HTTPS 证书（CN 取本机地址，可传参覆盖）
./venv/bin/python generate_cert.py 192.168.1.100

# 4. 配置密钥
cp .env.example .env
chmod 600 .env
vi .env          # 填入 SILICONFLOW_API_KEY（可留空，AI 功能自动降级）

# 5. 启动
./venv/bin/python main.py
```

首次启动会自动建库建表，数据库文件为 `gongwen.db`，初始为空库。

### 4.2 注册为 systemd 服务

```bash
# 按实际部署路径修改 systemd/gwgl.service 中的 WorkingDirectory 与 ExecStart
sudo cp systemd/gwgl.service /etc/systemd/system/gwgl.service
sudo systemctl daemon-reload
sudo systemctl enable --now gwgl
sudo systemctl status gwgl
```

或直接执行 `./deploy.sh`（按当前目录与当前用户自动生成服务文件）。

### 4.3 离线环境

`setup.sh` 支持从 `offline_packages/` 目录离线安装依赖，并可在缺失 Python 时从 `python_install/` 安装 Miniconda。这两个目录体积较大且与具体架构相关，未纳入本仓库，需自行准备后放入项目根目录。

---

## 五、关键配置

均在 `config.py` 中：

| 配置项 | 说明 |
| --- | --- |
| `ALLOWED_IPS` | IP 白名单**兜底列表**，仅在数据库白名单被删空时生效，默认只保留 `127.0.0.1`。日常增删以数据库 `ip_whitelist` 表为准 |
| `USE_PROXY_FIX` / `PROXY_FIX_IPS` | 部署在 nginx 等反向代理之后时启用，用于还原真实客户端 IP |
| `AI_API_KEY` | 优先从环境变量 `SILICONFLOW_API_KEY` 读取，不写入代码 |
| `ALL_TOWNS` / `ZONE_UNITS` | 会议工具集合词展开的目标列表，需按本地行政区划替换 |
| `UNIT_ALIAS` | 单位别名归并表，按本地"三定方案"维护 |
| `TRAY_ENABLED` | 是否启用桌面托盘；无图形界面时自动跳过 |

**首次部署务必先确认白名单**：系统按客户端 IP 拦截请求，若在远端操作且未把自己的 IP 加入白名单，会被拒绝访问。建议先在本机通过 `https://127.0.0.1:5000` 登录后，再通过"系统管理 → IP 白名单"添加其他终端。

---

## 六、并发与数据一致性设计

本系统按"多终端同时登记"的场景做了以下处理：

1. **序号原子分配**
   序号一律由服务端在 `BEGIN IMMEDIATE` 写锁内 `SELECT MAX(xuhao)+1` 取得并插入，前端预填的序号仅作展示，不参与落库。避免"两台设备同时打开新增页、拿到同一个预填序号"导致的重复编号。

2. **文号查重置于锁内**
   文号查重（`make_dup_guard`）作为回调传入同一事务，在写锁持有期间执行"校验 → 插入"，消除 check-then-insert 竞态。

3. **数据库唯一索引兜底**
   `models.py` 为跟踪台账、纸质签批、审计台账的 `xuhao` 建立部分唯一索引（`WHERE ... AND xuhao IS NOT NULL`），即使应用层判断失效，重复序号也无法落库。

4. **写锁等待**
   连接统一设置 `busy_timeout=10000`，避免瞬时并发直接抛 `database is locked`。

5. **WAL 日志模式**
   读写可并行，配合 SQLite 在线备份 API，备份不再需要停机。

6. **附件防覆盖**
   落盘文件名采用"毫秒时间戳 + UUID 片段 + 原名"，同名附件并发上传不会互相覆盖。

7. **删除/更新结果校验**
   以 `rowcount` 判定是否真正生效，避免并发删除后误报成功。

**尚未实现**：同一条记录并发编辑的乐观锁（后写覆盖先写）、会议出席状态的并发更新。数据量级下影响有限，如需强一致可引入 `version` 字段。

---

## 七、数据与隐私

本仓库**不包含任何业务数据**：

- 数据库文件、上传附件、备份目录、运行日志均在 `.gitignore` 中排除
- 证书、会话密钥、API Key 一律不入库
- 代码中的示例地名、单位名、IP 均为占位值

`config.py` 中的 `ALL_TOWNS`、`ZONE_UNITS`、`UNIT_ALIAS` 为示例数据，实际部署时请替换为本地区划与单位。

---

## 八、安全提示

- 系统默认以 HTTPS（自签证书）监听 5000 端口，浏览器首次访问需手动信任证书。
- 自签证书仅提供传输加密，不提供身份认证，内网使用可接受；对外暴露请改用正式证书并置于反向代理之后。
- 访问控制基于客户端 IP，**不是用户账号体系**。请勿将本系统直接暴露于公网。
- `secret.key` 首次启动自动生成，用于会话签名，请勿泄露或纳入版本控制。

---

## 九、许可证

内部使用项目，未声明开源许可证。如需对外分发请先补充许可证声明。
