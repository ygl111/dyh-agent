# ResumeMatch — 证据锚定型 AI 简历解析与人岗混合匹配系统

**ResumeMatch** 是一套面向招聘辅助复核（Human-in-the-Loop）场景的**证据锚定型（Evidence-Grounded）简历结构化解析与人岗混合匹配全栈系统**。系统围绕“**零无据断言、确定性计分优先、跨进程流量与成本硬门控、不确定状态防重发、PII 全链路加密与公平招聘合规**”构建生产级 LLM 工程闭环。

---

## 核心特性

- **原文证据强锚定（防幻觉）**：PDF（PyMuPDF）与 DOCX（`python-docx`）按坐标块、段落与表格单元格切分为可寻址 `location_id`；LLM 抽取的每个非空字段与经历项必须绑定原文 `block_id + location + quote` 逐字引用，入库前强制校验原文子串包含关系，引用失实直接触发单次 JSON 修复或拒收。
- **确定性混合打分优先 + 下游解释隔离（`matching-v2`）**：
  - 先通过**规范化技能词典/别名规则**（保留标点符号区分 `C` 与 `C++`）+ **本地 `BAAI/bge-m3` 语义向量余弦** + **工作时间区间归并去重**独立计算匹配分，并内置“关系型数据库 $\neq$ 向量数据库”等跨类负迁移拦截规则。
  - 遵循 **Missing Evidence $\neq$ Disproof**：`NOT_FOUND` 与 `UNKNOWN` 不按 0 分拉低总分，而是通过**证据覆盖率（`evidence_coverage`）**及 `< 60%` 低置信度提示引导面试官核实。
  - 下游 LLM 仅对已落库的确定性得分数据包生成四维中文解读，解释失败绝不回滚或篡改匹配分。
- **生产级 LLM 编排与资金风控（`LLMManager`）**：
  - **分布式并发与速率门控**：基于 Redis 服务端时钟与 Lua 原子脚本同时控制跨 Worker 并发租约（含后台心跳续期与失锁中断）及 60 秒滑动窗口 RPM。
  - **离线精确分词与两阶段预算**：主模型（`deepseek-flash`）通过本地固定 `DeepSeek-V4.1-Flash-1017` 分词器（启动校验 SHA-256 与特殊 Token ID）+ 512 Token 余量计算上界；备用模型（阿里云百炼 `qwen3.8-flash`）按上下文上限保守预占。调用前通过 PostgreSQL 行锁预占额度，调用后按实际 `usage` 结算。
  - **未知状态阻断重发**：遇到读超时、连接异常中断或并发租约丢失（`UNKNOWN`）时，冻结预算预留并禁止自动重试或切备，彻底杜绝重复计费。
- **三权分立安全与公平招聘合规**：
  - 独立拆分 `JWT_SECRET_KEY`（会话鉴权）、`PII_ENCRYPTION_KEY`（Fernet 加密候选人隐私、文本块、引用证据与租户缓存）与 `LLM_RESPONSE_ENCRYPTION_KEY`（容器 `tmpfs` `0400` 挂载、AES-256-GCM + AAD 短期保留 7 天原始响应以支持本地零网络 Schema 回放诊断）。
  - 全链路 4 层机制拦截年龄、性别、民族、宗教、婚育、健康状况等非岗位相关的敏感筛选条件；支持安全防宏/防 Zip 炸弹校验与扫描件前置分流（`OCR_REQUIRED`）。

---

## 系统架构

```mermaid
flowchart TB
    subgraph Entry["Windows 三模式入口"]
        StartBat["Start.bat / Open.html (纯离线实测报告)"]
        DemoBat["Demo.bat :18981 (断网沙箱 + 合成样本 + 规则引擎)"]
        BizBat["Configure.bat -> Business.bat :18982 (真实 LLM + BGE-M3)"]
    end

    subgraph Edge["网关与前端 (React 18 + Ant Design 5)"]
        Nginx["Nginx 1.27 反向代理"]
        Web["招聘复核工作台 (看板/简历/岗位/匹配/任务/模型状态与故障回放)"]
    end

    subgraph Backend["后端与异步任务 (FastAPI + Celery)"]
        API["FastAPI REST API v1"]
        Worker["Celery Worker (documents / matching / maintenance)"]
        Beat["Celery Beat (Outbox 投递 / 超时租约恢复 / 过期密文清理)"]
    end

    subgraph AI["AI 编排与混合匹配"]
        Parser["文档安全安检与块级解析"]
        LLM["LLMManager (主备切换 / JSON 修复 / 预占结算 / AES-GCM 审计)"]
        Matcher["matching-v2 混合匹配 (词典规则 + 本地 BGE-M3)"]
    end

    subgraph Infra["存储与外部模型"]
        PG[("PostgreSQL 16 (31 张业务/账本/审计/缓存表)")]
        Redis[("Redis 7 (Broker + Lua 流量门控)")]
        Providers["DeepSeek (主) / DashScope Qwen (备)"]
    end

    DemoBat --> Nginx
    BizBat --> Nginx
    Nginx --> Web
    Nginx --> API
    API --> PG
    Beat --> Redis
    Redis --> Worker
    Worker --> Parser
    Worker --> LLM
    Worker --> Matcher
    LLM --> Redis
    LLM --> PG
    Matcher --> PG
    LLM --> Providers
```

---

## 目录结构

```text
├── backend/                  # FastAPI + SQLAlchemy 2.0 + Celery 后端工程
│   ├── migrations/           # Alembic 数据库迁移脚本
│   └── src/resumematch/
│       ├── api/v1/           # 认证、简历、人工纠偏、技能、岗位、匹配、运维监控接口
│       ├── core/             # 配置层级校验、错误处理、Argon2/JWT/Fernet 安全模块
│       ├── models/           # 31 张 PostgreSQL ORM 模型与状态枚举
│       ├── services/         # 文档解析、证据抽取、LLMManager、BGE-M3、岗位审计、混合匹配
│       ├── tasks/            # Celery 队列、Transactional Outbox 与定时维护任务
│       └── tools/            # AES-GCM 离线回放诊断、加密备份与恢复 CLI
├── frontend/                 # React 18 + TypeScript + Vite + Ant Design 5 前端工作台
├── deploy/nginx/             # Nginx 反向代理模板
├── docs/                     # 深度技术架构解析与高并发/RAG优化演进文档
├── models/                   # 固定版本 DeepSeek V4.1 本地分词器与 provenance 清单
├── reports/                  # 5 份脱敏 HTML 工程验收与真实模型实测快照
├── samples/                  # 5 份合成测试简历 (.docx)
├── tools/                    # Windows PowerShell 安全启动器、Demo 种子脚本与 BGE-M3 校验清单
├── Start.bat / Open.html     # 模式 1：零依赖离线报告浏览入口
├── Demo.bat / StopDemo.bat   # 模式 2：本地 Docker 断网沙箱演示入口
└── Configure.bat / Business.bat / StopBusiness.bat  # 模式 3：真实模型解析与语义匹配入口
```

---

## 快速运行指南（Windows）

项目提供三个按需选择的独立入口，所有本机随机账号、密钥与供应商配置均隔离保存在当前 Windows 用户的 `%LOCALAPPDATA%\ResumeMatchShare-v1\` 目录下（不会写入代码仓库）：

### 1. 直接看实测报告（无需 Docker、网络或 API Key）
双击 `Start.bat` 或用浏览器打开 `Open.html`，即可交互查看单份全流程、五份匹配解释、规则基线、BGE-M3 语义对照及 100 份文件工程压测快照。

### 2. 本地沙箱后台实操（需 Docker Desktop，零模型费用）
1. 启动 **Docker Desktop**（使用 Linux 容器模式）。
2. 双击 `Demo.bat` 并保持窗口打开。构建并初始化完成后将自动打开 `http://127.0.0.1:18981/login` 并弹出本机随机账号密码文件。
3. 可体验岗位管理与规则引擎匹配；停止服务双击 `StopDemo.bat`。

### 3. 真实简历解析与 BGE-M3 语义匹配（需 Docker Desktop + 模型 API Key）
1. 双击 `Configure.bat`，在弹出的 `provider.ini`（字段参考 `tools/live.example`）中填写你自己的 `DEEPSEEK_API_KEY`、账户币种、每百万 Token 输入/输出单价、单批次预算上限与 HTTP 请求上限，以 UTF-8 保存。
2. 双击 `Business.bat` 并输入 `YES` 确认。首次启动会按 `tools/bge.json` 下载约 2.3 GB 的 `BAAI/bge-m3` 权重文件至 `models/bge-m3/` 并逐个校验 SHA-256。
3. 启动完成后访问 `http://127.0.0.1:18982/login`，可使用 `samples/` 目录下的合成简历测试真实上传解析、语义匹配与 AI 解释；停止服务双击 `StopBusiness.bat`。

> 更多详细排查与安全说明请参见根目录 `README.txt`。

---

## 深度技术与架构演进文档

- **[技术架构与核心机制深度解析 (`docs/ARCHITECTURE.md`)](docs/ARCHITECTURE.md)**：涵盖四大工程设计原则、全栈拓扑、`LLMManager` 主备切换/JSON 自愈/分布式 Lua 流量门控/离线分词两阶段预算状态机、证据锚定分段解析、`matching-v2` 混合匹配引擎、31 张 PostgreSQL 表 ER 图与三权分立加密体系。
- **[深度优化方案与高并发/RAG 面试攻坚指南 (`docs/OPTIMIZATION_AND_INTERVIEW_GUIDE.md`)](docs/OPTIMIZATION_AND_INTERVIEW_GUIDE.md)**：结合后端高并发核心原理（长事务与连接池、热点行锁与 MVCC 写放大、本地消息表 `SKIP LOCKED` 与死信退避、Redis 看门狗续租容错、多级缓存 Singleflight）与 AI Agent/RAG 前沿实践（BGE-M3 稠密+稀疏混合检索、Cross-Encoder 精排、Prefix Caching 降本、黄金集 Eval 评测）整理的 12 项源码级演进方案。
- **[机制消融实验与代码优化前后量化评测报告 (`docs/BENCHMARK_REPORT.md`)](docs/BENCHMARK_REPORT.md)**：记录无机制基线 vs 原有机制 V1 vs 深度优化后 V2 的全套实测数据（LLM 重试+主备熔断器、防幻觉与精准 JSON 自愈、40 组人岗匹配黄金标准集 F1/误判率、DeepSeek 前缀缓存命中率及高并发短事务/Outbox/看门狗压测）与一键复现命令。
