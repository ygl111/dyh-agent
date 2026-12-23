# ResumeMatch 技术架构与核心机制深度解析

**ResumeMatch** 是一套面向招聘辅助复核场景的**证据锚定型（Evidence-Grounded）简历结构化解析与人岗混合匹配系统**。区别于直接将简历喂给大模型输出主观打分的常规 Demo，该项目围绕**零无据断言、确定性计分优先、跨进程流量与成本硬门控、不确定状态防重发、PII 全链路加密与公平招聘合规**构建了完整的生产级 Agentic / LLM 工程闭环。

> [!IMPORTANT]
> **系统边界与业务定位**：ResumeMatch 全程将大模型视为**受严格契约约束的结构化抽取器与下游文字解释器**，所有匹配结果均服务于“人工招聘复核（Human-in-the-Loop）”，明确禁止基于模型分数自动淘汰候选人。

---

## 1. 四大核心工程设计哲学

| 设计原则 | 解决的核心痛点 | 工程落地机制 | 核心源码落点 |
| :--- | :--- | :--- | :--- |
| **原文证据强锚定**<br>*(Zero-Unbacked-Claim)* | LLM 编造工作经历、技能熟练度或虚构项目履历 | 每个非空字段与列表项必须携带 `EvidenceRef(block_id, location, quote)`；入库前强制校验块 ID 归属、位置一致及**归一化原文子串包含关系** | [profile.py](../backend/src/resumematch/schemas/profile.py#L17-L34)<br>[extractor.py](../backend/src/resumematch/services/extraction/extractor.py#L80-L98) |
| **确定性优先、解释下游隔离**<br>*(Deterministic-First)* | LLM 直接打分不可复现、易受 Prompt 注入操控 | 先由“规范化技能词典 + 本地 BGE-M3 向量余弦 + 工作年限区间归并”计算确定性分数并独立提交事务；下游 LLM 仅对既定结果包生成中文解读，**解释失败绝不回滚评分** | [matching.py](../backend/src/resumematch/tasks/matching.py#L29-L127)<br>[engine.py](../backend/src/resumematch/services/matching/engine.py#L107-L304) |
| **认知诚实与合规护栏**<br>*(Missing Evidence ≠ Disproof)* | 简历未写某技能被当成 0 分拉低总分；违规采集歧视性特征 | `NOT_FOUND` 与 `UNKNOWN` **不计入匹配分分母**，通过 `evidence_coverage`（低于 `60%` 触发低置信度提示）单独暴露信息完整度；4 层机制拦截年龄/性别/民族/婚育等敏感属性 | [scoring.py](../backend/src/resumematch/services/matching/scoring.py#L18-L72)<br>[service.py](../backend/src/resumematch/services/jobs/service.py#L24-L53) |
| **先预占后调用、未知不重发**<br>*(Fail-Safe Billing)* | 并发超支、Worker 崩溃重投导致重复计费、读超时盲目重试双倍扣费 | 调用前通过本地固定分词器或上下文上界在 PostgreSQL 行锁账本预占额度；遇到读超时/连接中断/租约丢失等 `UNKNOWN` 状态**冻结预留并阻断自动重发与切备** | [manager.py](../backend/src/resumematch/services/llm/manager.py#L34-L366)<br>[cost_control.py](../backend/src/resumematch/services/llm/cost_control.py#L113-L275) |

---

## 2. 系统全景架构与代码拓扑

### 2.1 容器与运行时拓扑

```mermaid
flowchart TB
    subgraph Entry["Windows 三模式交付入口"]
        StartBat["Start.bat / Open.html (纯离线实测报告)"]
        DemoBat["Demo.bat :18981 (断网沙箱 + 合成样本 + 规则匹配)"]
        BizBat["Configure.bat -> Business.bat :18982 (真实 LLM + BGE-M3)"]
    end

    subgraph Edge["网关与前端层 (Docker edge + default 网络)"]
        Nginx["Nginx 1.27 反向代理 (127.0.0.1 绑定, 25MB 上传限制)"]
        Web["React 18 + TypeScript + Ant Design 5 工作台"]
    end

    subgraph App["后端服务与异步任务层 (FastAPI + Celery)"]
        API["FastAPI 应用服务 (JWT 鉴权 / REST API v1 / 就绪探针)"]
        Worker["Celery Worker (documents / matching / maintenance 队列)"]
        Beat["Celery Beat (10s Outbox 投递 / 60s 租约恢复 / 每日密文清理)"]
    end

    subgraph Core["AI 编排与核心领域引擎"]
        DocEngine["文档安全校验与块级解析 (PyMuPDF / python-docx)"]
        LLM["LLMManager (主备容错 / 单次 JSON 修复 / 预占结算 / AES-GCM 留痕)"]
        MatchEngine["matching-v2 混合匹配引擎 (词典规则 + BGE-M3 余弦 + 证据复核)"]
        LocalModels["本地只读模型资产 (DeepSeek V4.1 Tokenizer + BAAI/bge-m3)"]
    end

    subgraph Data["状态存储与外部模型服务"]
        PG[("PostgreSQL 16 (31 张业务/账本/审计/缓存表)")]
        Redis[("Redis 7 AOF (Celery Broker + Lua 并发/RPM 门控)")]
        Storage[("本地卷 /app/storage + tmpfs 0400 诊断密钥")]
        Providers["外部模型 API (主: deepseek-flash / 备: DashScope qwen3.8-flash)"]
    end

    DemoBat --> Nginx
    BizBat --> Nginx
    Nginx --> Web
    Nginx --> API
    API --> PG
    API --> Storage
    Beat --> Redis
    Redis --> Worker
    Worker --> DocEngine
    Worker --> LLM
    Worker --> MatchEngine
    LLM --> LocalModels
    MatchEngine --> LocalModels
    LLM --> Redis
    LLM --> PG
    MatchEngine --> PG
    LLM --> Providers
```

### 2.2 技术栈清单与目录结构

- **后端核心**（[pyproject.toml](../backend/pyproject.toml)）：Python 3.11+、FastAPI、SQLAlchemy 2.0 + Psycopg 3、Alembic（9 个增量迁移版本）、Pydantic v2（`strict=True` / `extra="forbid"`）、Celery 5.4 + Redis 7、HTTPX（异步连接池控制）、PyMuPDF（PDF 块与坐标提取）、`python-docx`、`tokenizers==0.23.3`、`sentence-transformers`（可选构建参数 `INSTALL_EMBEDDINGS` 控制）、`cryptography`（Fernet + AES-256-GCM）、`argon2-cffi` + `PyJWT`。
- **前端核心**（[package.json](../frontend/package.json)）：React 18.3、TypeScript 5.7、Vite 6、Ant Design 5.22、React Router 7、Axios。
- **核心代码分层**：
  - `backend/src/resumematch/api/v1/`：7 大路由模块——认证（[auth.py](../backend/src/resumematch/api/v1/auth.py)）、简历上传与重跑（[resumes.py](../backend/src/resumematch/api/v1/resumes.py)）、JSON Pointer 人工纠偏（[corrections.py](../backend/src/resumematch/api/v1/corrections.py)）、技能词典（[skills.py](../backend/src/resumematch/api/v1/skills.py)）、岗位与 AI 草案提取（[jobs.py](../backend/src/resumematch/api/v1/jobs.py)）、人岗匹配与人工评审（[matches.py](../backend/src/resumematch/api/v1/matches.py)）、看板与模型状态监控（[operations.py](../backend/src/resumematch/api/v1/operations.py)）。
  - `backend/src/resumematch/services/`：`documents/`（安全验证与解析）、`extraction/`（分段抽取与正则降级）、`llm/`（编排、门控、预算、分词、加密审计）、`embeddings/`（本地 BGE-M3 单例与缓存）、`jobs/`（岗位版本化与差异审计）、`matching/`（混合打分与解释）、[processing.py](../backend/src/resumematch/services/processing.py)（端到端简历处理主干）、[task_reliability.py](../backend/src/resumematch/services/task_reliability.py)（超时租约恢复）。
  - `backend/src/resumematch/tools/`：加密备份（[backup_crypto.py](../backend/src/resumematch/tools/backup_crypto.py)）、离线解密与 Schema 回放诊断（[llm_diagnostics.py](../backend/src/resumematch/tools/llm_diagnostics.py)）、存储恢复（[storage_restore.py](../backend/src/resumematch/tools/storage_restore.py)）。
  - `models/` & `tools/` & `reports/`：本地固定的 `deepseek-v4.1-flash-1017` 分词器资产、Windows 安全启动器（[launch.ps1](../tools/launch.ps1)）、Demo 数据种子生成器（[bootstrap.py](../tools/bootstrap.py)）、BGE-M3 SHA-256 下载清单（[bge.json](../tools/bge.json)）及 5 份脱敏 HTML 工程验收报告。

---

## 3. LLM / Agent 编排与生产级可靠性机制

项目未依赖黑盒 Agent 框架，而是自行实现了可审计、强幂等、带资金安全护栏的受控结构化调用编排器 `LLMManager`（[manager.py](../backend/src/resumematch/services/llm/manager.py#L54-L556)），统一承载全系统三类 AI 任务：`resume_extraction`（简历解析）、`job_extraction`（岗位要求草案生成）与 `match_explanation`（匹配结果解释）。

### 3.1 `LLMManager.generate_validated` 全生命周期时序

```mermaid
sequenceDiagram
    autonumber
    participant Caller as 业务服务 (Extractor/Matcher)
    participant Mgr as LLMManager
    participant Cache as EncryptedLLMCache (PG)
    participant Gate as RedisProviderGate (Lua)
    participant Budget as PostgresLLMBudget / Claims
    participant Audit as AttemptRecorder (AES-GCM)
    participant Prov as OpenAICompatibleProvider

    Caller->>Mgr: generate_validated(request, validator)
    Mgr->>Mgr: 校验输入字符上限 (<= 80,000 chars)
    Mgr->>Cache: SHA-256(purpose+version+schema+prompt+models) 查缓存
    alt 命中有效租户缓存且通过 validator
        Cache-->>Caller: 直接返回 ManagedLLMResult(cache_hit=True)
    end
    loop 主模型 (最多 3 次) -> 备用模型 (最多 1 次)
        Mgr->>Gate: acquire(provider) 获取并发租约 + 60s RPM 令牌
        Gate-->>Mgr: 返回 ProviderLease (启动后台自动续租协程)
        alt 批处理请求 (batch_job_id != None)
            Mgr->>Budget: SELECT BatchJob FOR UPDATE 预占 Token 预算上限
        else 单次请求 (如岗位草案提取)
            Mgr->>Budget: 写入 LLMRequestAttemptClaim 幂等键防重发
        end
        Mgr->>Audit: begin_attempt() 独立事务写入 IN_FLIGHT 记录
        Mgr->>Prov: POST /chat/completions (与 lease.wait_lost() 竞态等待)
        alt 读超时 / 连接中断 / 租约丢失 (UNCERTAIN_ERRORS)
            Mgr->>Budget: mark_unknown() 保持全额预留不释放
            Mgr->>Audit: 持久化 status=UNKNOWN
            Mgr->>Mgr: 阻塞排空 10s (timeout_drain) 后释放 Redis 租约
            Mgr-->>Caller: 抛出 LLM_REQUEST_OUTCOME_UNKNOWN (禁止重试与切备!)
        else 明确可重试错误 (429 / 500 / 502 / 503 / 504)
            Mgr->>Budget: settle(None, None) 按保守上限核销该次失败尝试
            Mgr->>Audit: 持久化 FAILED 与退避延迟 (遵循 Retry-After 或指数抖动)
        else HTTP 200 返回文本
            Mgr->>Budget: settle(prompt_tokens, completion_tokens) 精确结算
            Mgr->>Audit: persist_response() 先做 AES-256-GCM 加密落库再解析!
            Mgr->>Mgr: 执行 validator (JSON 提取 + Pydantic strict + 原文证据核验)
            alt 校验失败且未用过修复且 finish_reason != length
                Mgr->>Mgr: 构造 :repair 修复请求 (严禁补充原文未出现事实) 继续下一次尝试
            else 校验通过
                Mgr->>Audit: 更新 pydantic_valid=True
                Mgr->>Cache: Fernet 加密写入租户缓存 (默认 30 天)
                Mgr-->>Caller: 返回 ManagedLLMResult
            end
        end
    end
```

### 3.2 跨进程分布式并发与速率门控（`RedisProviderGate`）

在多 Worker 进程并发消费队列时，单进程内存信号量无法阻止上游 API 触发 `429 Rate Limit`。项目在 [provider_gate.py](../backend/src/resumematch/services/llm/provider_gate.py#L19-L208) 中通过 3 段原子 Lua 脚本实现了分布式门控：

1. **统一以 Redis 服务端时钟为准**：脚本调用 `redis.call('TIME')` 计算毫秒时间戳，消除多容器时钟漂移。
2. **双 ZSET 联合控制**：
   - `resumematch:llm:{provider}:inflight`：按 `now + lease_ms` 作为 score 存储活跃请求令牌，自动清理过期死锁令牌，限制同时在途请求数 `LLM_PROVIDER_MAX_CONCURRENCY`（默认 `2`，Windows 单机模式设为 `1`）。
   - `resumematch:llm:{provider}:rate`：滑动清理 `now - 60000` 之前的记录，限制每分钟请求数 `LLM_PROVIDER_REQUESTS_PER_MINUTE`（默认 `30`），满额时精确返回最早令牌滑出窗口所需的毫秒等待时间。
3. **租约心跳与“脑裂”自毁保护**：获取租约后，`ProviderLease` 启动后台协程按 `lease_ms / 3000` 周期调用 `_RENEW` 续期；`LLMManager._physical_call` 将 HTTP 请求协程与 `lease.wait_lost()` 放入 `asyncio.wait(..., return_when=FIRST_COMPLETED)`——一旦 Redis 断连或租约丢失，立即取消本地 HTTP 任务并标记为 `LLM_PROVIDER_LEASE_LOST`（归入 `UNKNOWN` 状态），绝不允许失去全局配额保护的“幽灵请求”继续运行。

### 3.3 离线精确分词与两阶段预算风控（`PostgresLLMBudget`）

项目在 [cost_control.py](../backend/src/resumematch/services/llm/cost_control.py#L38-L275) 中**明令禁止用字节或字符长度估算 Token 费用**，必须在发起任何付费 HTTP 请求前完成以下两阶段预占结算：

- **主模型（`deepseek-flash`）本地离线分词上界**（[deepseek_tokenizer.py](../backend/src/resumematch/services/llm/deepseek_tokenizer.py#L53-L161)）：
  - 启动时校验 [provenance.json](../models/deepseek-v4.1-flash-1017/provenance.json) 中的模型版本（`DeepSeek-V4.1-Flash-1017`）、仓库提交哈希、`tokenizer.json` 的 SHA-256 指纹以及特殊聊天词元 ID（如 `<｜System｜> == 128799`）。
  - 完整渲染 V4.1 Chat 协议信封（包含 `<｜begin▁of▁sentence｜>`、`Reasoning Effort: 100` 前缀、`## Response Format:` 注入以及结尾 `<｜Assistant｜><think>`），在原始分词数之上叠加 **512 Token 安全余量**作为 `input_tokens_upper_bound`。
- **备用模型（阿里云百炼 `qwen3.8-flash`）上下文天花板预占**（[qwen_budget.py](../backend/src/resumematch/services/llm/qwen_budget.py#L11-L47)）：
  - 强制锁定北京地域兼容端点、币种 `CNY`、核验费率（输入 `0.8` / 输出 `2.7` 元每百万 Token）及 `enable_thinking: False`，直接按模型完整公开上下文上限 `1,000,000` Token 进行保守预占。
- **行锁预占与结算公式**：
  每次物理请求前对 `batch_jobs` 行加 `FOR UPDATE` 悲观锁，同时检查单批次总 HTTP 请求上限 `max_http_requests` 与单次预占金额：

  $$\text{Reserve} = \frac{T_{\text{input\_upper}} \times P_{\text{in}} + T_{\text{max\_output}} \times P_{\text{out}}}{10^6}$$

  必须满足 $\text{Spent} + \text{Reserved} + \text{Reserve} \le \text{Budget}$ 方可放行。响应返回后：
  - 若带有合法整型 `usage`：按实际 `(prompt_tokens, completion_tokens)` 计算 `Charged` 并释放多余 `Reserved`；若实际扣费意外超出预占（`Charged > Reserve`），立即置位 `over_budget = True` 熔断该批次后续请求。
  - 若明确失败或响应缺失 `usage`：按**全额预占上限 `Reserve` 核销记账**，宁可高估不可漏记。
  - 若处于超时等 `UNKNOWN` 状态：调用 `mark_unknown` **永久保留 `RESERVED` 冻结额度**，直至运维人员与供应商账单完成人工核对。

> [!TIP]
> 前端“模型服务 → 故障演练回放”（[FailoverReview.tsx](../frontend/src/pages/FailoverReview.tsx)）内置了 7 类典型隔离故障轨迹（主模型 503 切备成功、双模型失败转人工、主模型读超时禁重发、备模型预算不足发送前拦截、JSON 合法但引用失实拒入有效库、缺失 `usage` 按全额预留保守结算、备模型 408 冻结备账本），直观展示了上述状态机的完备性。

### 3.4 五层超时与租约严格不等式约束

为防止“内层还在重试、外层 Worker 已被强杀”或“Worker 还在跑、租约已被回收重派”的分布式竞态，[config.py](../backend/src/resumematch/core/config.py#L111-L140) 在应用启动期强制校验两条严格的时间层级链：

1. **Provider 门控租约链**：
   `单次 HTTP 总超时 (120s)` + `超时排空窗口 (10s)` < `Redis Provider 并发租约 (默认 135s)`
2. **Celery 任务与恢复租约链**：
   `单次 HTTP 总超时 (120s)` $\le$ `LLM 完整操作总超时 (240s)` < `Celery 任务软超时 (300s)` < `Celery 任务硬超时 (330s)` < `数据库 ProcessingTask 处理租约 (600s)`

### 3.5 事务发件箱（Transactional Outbox）与死任务自愈

- **双写一致性（Outbox 模式）**：上传简历、重跑解析或创建匹配任务时，API 仅在同一个 PostgreSQL 事务内写入业务记录与 `OutboxEvent(status="PENDING")`（[resumes.py](../backend/src/resumematch/services/resumes.py#L105-L129)），随后尝试同步触发 `dispatch_event_now`；即便此刻进程崩溃或 Redis 瞬断，Celery Beat 每 **10 秒**运行的 `publish_outbox_events`（[outbox.py](../backend/src/resumematch/tasks/outbox.py#L57-L73)）也会兜底投递，且以 `str(event.id)` 作为 Celery `task_id` 保证幂等。
- **Worker 崩溃租约回收**：Celery Beat 每 **60 秒**运行 `recover_stuck_tasks`（[task_reliability.py](../backend/src/resumematch/services/task_reliability.py#L12-L81)），使用 `FOR UPDATE SKIP LOCKED` 扫描 `lease_expires_at < now` 的卡死任务：先将其名下所有 `IN_FLIGHT` 的模型调用统一转为 `UNKNOWN`（`WORKER_LOST_PROVIDER_RESPONSE_UNKNOWN`），再在 `processing_max_recoveries`（默认 2 次）上限内递增 `recovered_count` 并写入新的 `OutboxEvent` 重新排队；超出恢复上限则置为 `FAILED (WORKER_RECOVERY_EXHAUSTED)`。

---

## 4. 简历安全接入与证据锚定抽取链路

### 4.1 多层文档安全防线与块级坐标化解析

文件上传先落入隔离暂存区（`quarantine`），经 [validator.py](../backend/src/resumematch/services/documents/validator.py#L19-L57) 与解析器层层安检后方可转入正式存储：

1. **文件签名与恶意载荷防御**：校验 `.pdf`（`%PDF-`）与 `.docx`（`PK`）魔数；对 DOCX 压缩包逐项检查条目上限（`<= 2000`）、总解压字节数（`<= 50 MB`，防御 Zip 炸弹）、压缩包内绝对路径与 `..` 路径穿越，并显式拦截含 `vbaProject.bin` 的宏文档（`DOCX_MACRO_NOT_ALLOWED`）。
2. **租户级二进制秒级去重**：基于 PostgreSQL 部分唯一索引 `uq_resume_documents_org_sha_active (organization_id, sha256) WHERE deleted_at IS NULL`，重复文件直接复用已有文档与进行中任务，零重复存储与零重复推理。
3. **扫描件启发式前置拦截**（[pdf.py](../backend/src/resumematch/services/documents/pdf.py#L33-L83)）：统计每页非空白可打印字符数与内嵌图片页数；若低文本页占比 $\ge 80\%$ 且存在图片页、总字数低于阈值，直接流转至 `OCR_REQUIRED` 终态，避免将空白乱码送入 LLM 浪费预算。
4. **可寻址文本块切分（`location_id`）**：
   - **PDF**：按 PyMuPDF 原生块生成 `page:{页码}/block:{序号}`，同时保存四元组坐标 `bbox` 与字符起止偏移。
   - **DOCX**（[docx.py](../backend/src/resumematch/services/documents/docx.py#L20-L59)）：段落生成 `paragraph:{04d}`，表格单元格生成 `table:{04d}/row:{04d}/cell:{04d}`。
   - 所有文本块正文均经 `DataProtector`（Fernet）加密存入 `resume_text_blocks.text_enc`，同时记录明文 `SHA-256` 供后续证据完整性校验。

### 4.2 超长简历分段抽取、冲突消解与规则降级

针对超长简历与异常情况，[extractor.py](../backend/src/resumematch/services/extraction/extractor.py#L185-L407) 与 [processing.py](../backend/src/resumematch/services/processing.py#L348-L553) 设计了严密的分段合并与降级管线：

- **句界感知安全分段（`prepare_segments`）**：扣除 System Prompt 与 JSON Schema 固定开销后保留 30% 转义余量，优先在 `\n`、`。`、`.`、`；` 句界处切分超大文本块，最多拆分为 `LLM_MAX_RESUME_SEGMENTS = 4` 段，每段携带原始 `block_id` 与 `location` 独立调用 `LLMManager`。
- **双重原文证据校验（`validate_response`）**：
  1. Pydantic 严格模式（`strict=True, extra="forbid"`）校验 `ResumeProfileSchema`，且 `SourcedValue` 验证器要求任何非空值必须至少附带 1 条 `EvidenceRef`；同时自动清洗 `"unknown"` / `"未知"` / `"N/A"` 为 `None`。
  2. `validate_evidence` 遍历整个 JSON 树中所有 `{block_id, location, quote}`，验证 `block_id` 属于本次输入、`location` 完全相等，且折叠空白并忽略大小写后的 `quote` **确为原文本块的子串**——任何幻觉引用直接抛出 `EVIDENCE_INVALID` 触发 JSON 修复或拒收。
  3. `map_explicit_project_names` 自动剥离无意义的纯序号项目标题（如 `"Project 1"`、`"项目二"`），并尝试从原文已引用的 `"基于...开发<项目名>"` 句式中恢复有据可查的交付物名称。
- **无偏冲突合并（`merge_profiles`）**：多段合并时绝不“后段覆盖前段”——若不同分段抽取出不同的姓名/邮箱/电话，或对同一技能/证书给出矛盾的熟练度/获证日期，系统会将冲突标量置为 `None`，置位 `segment_conflict = True`，并将简历标记为 `PARTIAL`（`SEGMENT_CONFLICT_REQUIRES_REVIEW`）交由人工裁决。
- **确定性正则降级（`rule_fallback.py`）**：当主备 LLM 全部耗尽或暂停（`LLM_PAUSED` / 5xx / 预算耗尽）时，自动退化至正则提取安全邮箱与电话（特意排除了 `2020 - 2024` 形式的年份区间伪号码），与候选人历史版本合并后生成 `source_type = RULE / MERGED` 资料，标记 `task.degraded = True`。

### 4.3 简历任务状态流转机

```mermaid
stateDiagram-v2
    [*] --> PENDING: 上传通过安检 / 触发重跑 / 租约超时重入队
    PENDING --> PROCESSING: Worker 抢占并写入 600s 处理租约
    PROCESSING --> OCR_REQUIRED: PDF 疑似纯图片扫描件 (不调 LLM)
    PROCESSING --> SUCCEEDED: 全分段 LLM 抽取与原文证据校验全部通过
    PROCESSING --> PARTIAL: 超长截断 / 部分分段失败 / 分段字段冲突 / LLM 失败但正则提取到联系方式
    PROCESSING --> BUDGET_EXCEEDED: 批次预算或 HTTP 次数上限耗尽
    PROCESSING --> NEEDS_REVIEW: LLM 全部失败且无可用字段 / 重复请求幂等拦截
    PROCESSING --> PENDING: 数据库瞬断重试或 Beat 回收超时租约 (<= 2 次)
    PROCESSING --> FAILED: 空白/损坏文档 / 瞬态重试或 Worker 恢复次数耗尽
```

---

## 5. 混合人岗匹配引擎（`matching-v2`）与合规治理

### 5.1 五维混合判定矩阵

匹配引擎（[engine.py](../backend/src/resumematch/services/matching/engine.py#L134-L304)）对岗位版本下的每条 `JobRequirement` 按类型执行“规则先行、语义补充、证据兜底”的确定性判定：

| 岗位要求维度 | 默认权重 | 判定策略（规则 + 本地 `BAAI/bge-m3` 语义） | 特殊防误判机制与状态映射 |
| :--- | :---: | :--- | :--- |
| **必备技能**<br>(`must_skills`) | `50%` | 1. **词典精确/别名命中**：经 NFKC 折叠但**保留标点符号**（确保 `C` $\neq$ `C++`、`C#`）匹配组织技能库 `Skill` 与 `SkillAlias` $\rightarrow$ `MATCHED (1.0)`<br>2. **语义回退**：未命中规则时计算目标技能与简历技能的 BGE-M3 余弦相似度 | • **跨库类型负迁移拦截**：若岗位要求“向量数据库”而最高余弦候选是 `PostgreSQL`/`MySQL` 等关系型数据库，强制判为 `NOT_FOUND`（`RELATED_DATABASE_IS_NOT_VECTOR_DATABASE`）<br>• 语义回退即使 $\ge 0.78$ 最高也只给 `PARTIAL`（不冒充精确掌握），`< 0.55` 为 `NOT_FOUND` |
| **优先技能**<br>(`preferred_skills`) | `20%` | 与必备技能完全一致（先查 `Skill`/`SkillAlias` 规范化键，未命中再走 BGE-M3 余弦及数据库类型互斥检查） | 同上；若本地未启用 BGE-M3 且无规则命中，诚实标为 `UNKNOWN`（`SEMANTIC_UNAVAILABLE_FOR_SKILL`）而非误判无能力 |
| **项目经验**<br>(`project_experience`) | `20%` | 拼接简历项目的 `name + description + responsibilities + tech_stack`，与岗位项目要求计算 BGE-M3 余弦相似度 | • 余弦 $\ge 0.78 \rightarrow$ `MATCHED`（取余弦值为得分）<br>• $0.55 \le$ 余弦 $< 0.78 \rightarrow$ `PARTIAL`（取余弦值为得分）<br>• 余弦 $< 0.55 \rightarrow$ `NOT_FOUND` |
| **工作经验**<br>(`work_experience`) | `10%` | 1. **岗位相关性过滤**：先用去除通用词（`工程师/Engineer/Senior` 等）的标题词元交集筛选相关履历；剩余履历用 BGE-M3 与岗位标题+描述比对（$\ge 0.55$ 纳入）<br>2. **时间区间合并**：提取年份并将重叠工作时间段做区间归并（`_work_years`）防止兼职/重叠履历重复累加年限 | • 归并年限 $\ge \text{min\_years} \rightarrow$ `MATCHED (1.0)`<br>• $0 < \text{年限} < \text{min\_years} \rightarrow$ `PARTIAL`（得分 = $\text{years} / \text{min\_years}$）<br>• 无日期信息 $\rightarrow$ `UNKNOWN` |
| **其他条件**<br>(`other`) | 按配置 | 不做自动化猜测，统一输出 `UNKNOWN`（`MANUAL_VERIFICATION_REQUIRED`） | 强制流转给人工招聘官线下核实 |

此外，在落库每条 `MatchRequirementResult` 前，引擎还会执行两道硬校验：
1. 若某项被判为 `MATCHED` 或 `PARTIAL` 但未能关联任何 `EvidenceRef`，强制降级为 `UNKNOWN (SUPPORTING_EVIDENCE_UNAVAILABLE)`。
2. `_save_evidence` 重新从数据库读取对应的加密 `ResumeTextBlock` 解密比对，确保 Profile 中的证据引用未被篡改且属于同一次 `parse_run_id`。

### 5.2 评分公式与“证据覆盖率”双指标体系

为避免“简历没写某项优先技能就被记 0 分”导致简短简历被不公平淘汰，[scoring.py](../backend/src/resumematch/services/matching/scoring.py#L18-L72) 仅将**具备有效原文证据支撑的 `MATCHED` 与 `PARTIAL` 项**纳入计分，并在有效维度上对权重重归一化：

$$S_d = \frac{1}{|E_d|} \sum_{i \in E_d} s_i \times 100, \qquad S_{\text{total}} = \frac{\sum_{d \in D_{\text{valid}}} w_d \cdot S_d}{\sum_{d \in D_{\text{valid}}} w_d}, \qquad \text{Coverage} = \frac{\sum_{d} |E_d|}{N_{\text{all\_requirements}}} \times 100\%$$

其中 $E_d$ 为维度 $d$ 下有证据支持的已匹配/部分匹配项集合，$D_{\text{valid}} = \{d \mid |E_d| > 0\}$。

> [!WARNING]
> **为什么必须同时看匹配分与证据覆盖率？**
> 以实测报告中的 `complex-007.docx` 为例：该简历在 9 项岗位要求中仅直接命中 3 项技能，其余 6 项均为 `NOT_FOUND`，因此其**已验证匹配分为 `100.00` 分，但证据覆盖率仅为 `33.33%`**。系统自动将其标记为 `low_confidence = True`（阈值 `< 60%`），提醒招聘官“高分仅代表已核实部分完全契合，大量未提及项仍需面试确认”。

### 5.3 四层公平招聘合规护栏与不可变版本审计

1. **四层敏感特征阻断**（禁止基于年龄、性别、民族、种族、宗教、婚育、怀孕、残疾、健康状况、照片、籍贯等非岗位能力因素筛选）：
   - **简历抽取层**：System Prompt 明确禁止抽取或推断任何敏感人口学属性。
   - **岗位 AI 提取层**：[jobs/extractor.py](../backend/src/resumematch/services/jobs/extractor.py#L37-L42) 仅允许提取合法、显式、与工作相关的要求草案。
   - **岗位创建/更新校验层**：[jobs/service.py](../backend/src/resumematch/services/jobs/service.py#L24-L53) 对中英文违禁词表（`FORBIDDEN_ENGLISH_TERMS` / `FORBIDDEN_CJK_TERMS`）做全文扫描，命中直接返回 `422 SENSITIVE_JOB_CONDITION`。
   - **人工纠偏接口层**：[corrections.py](../backend/src/resumematch/api/v1/corrections.py#L22-L30) 拦截任何包含敏感字段名的 RFC 6901 JSON Pointer 修改路径（`422 SENSITIVE_FIELD_FORBIDDEN`）。
2. **全链路不可变版本化与语义差分审计**：
   - **简历画像纠偏**：人工通过 JSON Pointer 修改简历字段时，后端重新执行全量 Schema 与原文块证据校验，通过后将旧版置为 `is_current=False`，生成 `version_no + 1`、`source_type="HUMAN"` 的新版本及哈希留痕 `ProfileCorrection`。
   - **岗位版本与 `RESTORE` 级审计**：编辑岗位不会原地覆盖旧要求，而是将旧 `JobVersion` 置为 `RETIRED` 并发布新版本，保证历史 `MatchRun` 永远可追溯；同时 [jobs/audit.py](../backend/src/resumematch/services/jobs/audit.py#L94-L195) 自动比对新旧不可变版本的要求快照，精准识别 `CREATE`、`MODIFY`、`DELETE` 乃至跨版本删除后重新加回的 `RESTORE` 操作。

---

## 6. 数据模型与多密钥安全隐私架构

### 6.1 PostgreSQL 31 张数据表全景分组

所有模型定义于 [database.py](../backend/src/resumematch/models/database.py)，广泛采用数据库级 `CheckConstraint` 枚举约束、部分唯一索引（Partial Unique Index）与行级锁并发控制：

```mermaid
erDiagram
    Organization ||--o{ OrganizationMembership : has
    User ||--o{ OrganizationMembership : joins
    Organization ||--o{ Candidate : owns
    Candidate ||--o{ ResumeDocument : uploads
    ResumeDocument ||--o{ ResumeParseRun : parses
    ResumeParseRun ||--o{ ResumeTextBlock : splits_into
    ResumeParseRun ||--o{ ResumeProfile : produces
    ResumeProfile ||--o{ ProfileCorrection : audited_by
    BatchJob ||--o{ BatchItem : contains
    BatchJob ||--o{ ProcessingTask : schedules
    BatchJob ||--o{ LLMBudgetReservation : budgets
    ResumeDocument ||--o{ ProcessingTask : tracked_by
    Job ||--o{ JobVersion : versions
    JobVersion ||--o{ JobRequirement : defines
    Skill ||--o{ SkillAlias : aliases
    Skill ||--o{ JobRequirement : referenced_by
    ResumeProfile ||--o{ MatchRun : matched_in
    JobVersion ||--o{ MatchRun : matched_against
    MatchRun ||--o{ MatchRequirementResult : evaluates
    MatchRequirementResult ||--o{ MatchEvidence : cites
    ResumeTextBlock ||--o{ MatchEvidence : backs
    MatchRun ||--o{ MatchReview : reviewed_by
    LLMCallRecord ||--o| LLMCallResponse : encrypts_raw
```

| 领域分组 | 包含数据表（共 31 张） | 关键工程设计细节 |
| :--- | :--- | :--- |
| **多租户与身份** (4) | `organizations`, `users`, `organization_memberships`, `audit_logs` | 所有业务查询强制携带 `organization_id` 租户隔离；密码要求 $\ge 10$ 位并使用 Argon2id 哈希；审计日志 `metadata_safe` 严禁写入明文 PII |
| **简历接入与画像** (6) | `candidates`, `resume_documents`, `resume_parse_runs`, `resume_text_blocks`, `resume_profiles`, `profile_corrections` | `uq_resume_profiles_candidate_current` 部分唯一索引确保单候选人同一时刻仅一个 `is_current=True` 画像；纠偏表仅存新旧值的 SHA-256 哈希 |
| **异步调度与批次** (4) | `processing_tasks`, `batch_jobs`, `batch_items`, `outbox_events` | `processing_tasks` 通过 `(resume_document_id, generation)` 与 `idempotency_key` 双重唯一约束保障重跑与恢复幂等 |
| **LLM 审计与风控** (6) | `llm_call_records`, `llm_call_responses`, `llm_response_replay_audits`, `llm_budget_reservations`, `llm_request_attempt_claims`, `llm_response_cache` | 账本使用 `Numeric(18, 8)` 定点小数防浮点误差；单次调用声明、原始密文与结构化结果缓存生命周期相互独立 |
| **技能、岗位与匹配** (11) | `skills`, `skill_aliases`, `jobs`, `job_versions`, `job_requirements`, `job_requirement_audits`, `embedding_cache`, `match_runs`, `match_requirement_results`, `match_evidences`, `match_reviews` | `embedding_cache` 以 `array('f')` 二进制紧凑存储 1024 维 `float32` 向量并在读取时校验维度与 `isfinite`；`job_requirement_audits.requirement_id` 刻意不建外键以保留删除后的历史审计行 |

### 6.2 三权分立密钥与零泄露诊断体系

项目将业务身份鉴权、业务 PII 保护与模型原始响应诊断拆分为**三把完全独立的密钥**，并配合严格的日志脱敏策略：

1. **`JWT_SECRET_KEY`（HS256 会话签名）**：生产环境强制校验长度 $\ge 32$ 字符（Windows 启动器自动生成 96 位十六进制高熵随机串）。
2. **`PII_ENCRYPTION_KEY`（Fernet 对称加密，`DataProtector`）**：加密落库候选人姓名、邮箱、电话、上传原始文件名、全部简历分段文本块（`text_enc`）、匹配引用原文（`quote_enc`）以及租户级成功响应缓存（`LLMResponseCache`）。
3. **`LLM_RESPONSE_ENCRYPTION_KEY_FILE`（AES-256-GCM 独立诊断密钥，`LLMResponseCipher`）**：
   - **容器内存态只读挂载**：宿主机密钥文件由 Windows `icacls` 锁定为当前 SID 独占访问，容器启动入口脚本（[docker-compose.yml](../docker-compose.yml#L63-L71)）将其拷贝至 `1MB` 大小的内存文件系统 `tmpfs`（`/run/private/response.key`，权限 `0400`），并专门适配校验了 Docker Desktop 在 Windows 下的 `root:0444` 只读投影权限（[response_crypto.py](../backend/src/resumematch/services/llm/response_crypto.py#L18-L67)）。
   - **上下文绑定认证加密（AAD）**：以 `call_id|task_id|provider|model` 作为 AES-GCM 附加认证数据（AAD），防止跨记录密文替换攻击；默认仅保留 **7 天**，由 Celery Beat 每日定时物理清除。
   - **零网络离线回放且不回显 PII**：运维人员可通过 CLI 工具 `resumematch-llm-diagnostics replay --task-id ...`（[llm_diagnostics.py](../backend/src/resumematch/tools/llm_diagnostics.py#L19-L74)）在本地解密原始响应、核验 SHA-256 并用最新 Pydantic Schema 重放验证，回放成功后立即 `del parsed` 销毁解码对象且写入 `LLMResponseReplayAudit` 审计表。
   - **Pydantic 错误脱敏**（[json_parser.py](../backend/src/resumematch/services/llm/json_parser.py#L64-L107)）：调用 `exc.errors(include_input=False, include_url=False)` 并使用白名单消息字典替换原生错误文本，彻底杜绝模型输出或简历隐私借由 `validation_issues` 字段明文落库。

---

## 7. 前端交互、Windows 三模式交付与实测基线

### 7.1 React 18 招聘辅助工作台

前端（[AppShell.tsx](../frontend/src/components/AppShell.tsx)）围绕招聘复核全链路提供 6 个核心视图：
- **工作台（`/`）**：汇总机构内简历总数、已解析数、失败数、活跃岗位数、已完成匹配数及待人工复核总数。
- **简历管理（`/resumes`）**：支持单份/批量上传、查看解析状态、展开核对每项结构化字段对应的原文引用位置，并提交人工纠偏。
- **岗位管理（`/jobs`）**：管理必备/优先技能、最低年限与项目要求，支持调用 LLM 从自然语言 JD 提取草案及查看版本演进。
- **岗位匹配（`/matching`）**：发起匹配运行、查看总分与证据覆盖率警示、按要求筛选 `MATCHED / PARTIAL / NOT_FOUND / UNKNOWN` 原文证据块、阅读下游 AI 四维解释并提交 `CONFIRMED / NEEDS_CORRECTION / FLAGGED` 复核结论。
- **批量任务（`/tasks`）**：轮询跟踪每个文档的处理代数（`generation`）、当前步骤（`PARSING / LLM_EXTRACTION / DEGRADED_RULE_FALLBACK / COMPLETED`）、尝试与崩溃恢复次数及耗时。
- **模型服务（`/model-status`）**：每 10 秒自动刷新主备模型密钥/预算模式、24 小时超时与重试统计、`UNKNOWN` 待人工对账告警、最近 20 条备用模型接管明细，以及 7 大故障注入演练回放面板。

### 7.2 Windows 三模式安全隔离交付机制

分享包通过 [launch.ps1](../tools/launch.ps1) 与 [docker-compose.yml](../docker-compose.yml) 提供了渐进式的三种体验路径：

| 运行模式 | 启动入口与端口 | 网络与模型隔离策略 | 数据与初始化行为 |
| :--- | :--- | :--- | :--- |
| **1. 离线浏览模式** | `Start.bat` / [Open.html](../Open.html)<br>*(纯静态页面)* | 无需 Docker、无需网络、零模型调用 | 直接浏览 `reports/` 下 5 份带 `Content-Security-Policy` 保护的历史真实调用与百份工程验收快照 |
| **2. 沙箱后台演示** | `Demo.bat` / `StopDemo.bat`<br>`127.0.0.1:18981` | `PRIVATE_NET=true`（Docker `internal` 内网隔离，业务容器无法访问外网）；`LLM_REQUESTS_ENABLED=false`；不安装 Embedding 依赖 | 在 `%LOCALAPPDATA%\ResumeMatchShare-v1\demo` 生成随机密钥与密码，由 [bootstrap.py](../tools/bootstrap.py) 动态生成 5 份带真实段落证据的合成 DOCX 并完成规则匹配 |
| **3. 完整业务模式** | `Configure.bat` $\rightarrow$ `Business.bat`<br>`127.0.0.1:18982` | `PRIVATE_NET=false`；强制校验 `provider.ini` 中的 API Key、币种、输入/输出单价、批次预算与 HTTP 次数上限；启动前需手动输入 `YES` 确认计费责任 | 按 [bge.json](../tools/bge.json) 逐个下载 `BAAI/bge-m3` 10 个固定版本文件并比对 SHA-256（`HF_HUB_OFFLINE=1` 禁止运行时暗中联网下载）；从空库启动支持真实上传、语义匹配与 AI 解释 |

### 7.3 历史工程实测基线汇总（`reports/`）

项目内置的 5 份验收快照（2026-12-12 至 2026-12-14）记录了完整的自动化测试与实测性能成本数据：

- **自动化测试覆盖**（[ResumeMatch_acceptance_20261212.html](../reports/ResumeMatch_acceptance_20261212.html#L24-L25)）：**138 项单元测试 + 43 项真实 PostgreSQL/Redis 集成测试**全部通过；Alembic 最新迁移 `9f7b1r9d2e10` 零结构漂移，支持跨重启解密诊断记录与加密备份异机恢复。
- **百份文件无模型工程吞吐**（63 份 PDF + 37 份 DOCX，含双栏、表格、侧栏、跨页、空白及扫描件）：
  - 5 个二进制重复副本被 SHA-256 去重秒级拦截（实际创建 95 个唯一任务）；
  - 5 份扫描件全部精准分流至 `OCR_REQUIRED`（单份耗时 `17~24 ms`），4 份唯一空白文档精准拦截为 `EMPTY_DOCUMENT`（`10~18 ms`）；
  - 整批 100 份处理总历时 **10.685 秒**，95 个唯一任务 **P95 延迟仅 `89 ms`**，15 份复杂版式样本的 **356 处**机器参考引用全部校验通过。
- **真实 `deepseek-flash` 解析与成本基线**：
  - 5 份不同版式合成简历（标准/双栏/缺联系方式 PDF、标准/表格 DOCX）一次通过率 **5 / 5**（0 重试、0 切备），共提取 **74 处**可定位原文引用与 **146 个**有据非空字段，整批总计费仅 **¥0.088832**（单份约 `¥0.015 ~ ¥0.023`，耗时 `6.78s ~ 12.50s`）。
- **引入本地 BGE-M3 语义匹配的增益对照**（[ResumeMatch_bge_20261213.html](../reports/ResumeMatch_bge_20261213.html#L10-L82)）：
  - 相比纯规则基线（[ResumeMatch_matching_20261213.html](../reports/ResumeMatch_matching_20261213.html)），5 份简历在 45 项岗位要求上的**证据覆盖率从 `42.22%`（19/45）提升至 `51.11%`（23/45）**，为 4 份简历成功补充了项目经验维度的语义证据（5 份本地匹配总耗时 `10.791 秒`）；
  - 同时成功触发数据库类型互斥规则，将 `PostgreSQL` 对“向量数据库”要求产生的 `0.55816` 余弦相似度准确排除，实现了“召回有增量、边界不越界”。
- **单份全链路端到端实测**（[ResumeMatch_8B_20261214.html](../reports/ResumeMatch_8B_20261214.html#L13-L41)）：
  - PDF 7 块文本提取 $\rightarrow$ DeepSeek 简历解析（14 处引用）$\rightarrow$ 本地 BGE-M3 生成 13 个 1024 维向量计算混合匹配分（`91.66` 分，覆盖率 `66.67%`）$\rightarrow$ DeepSeek 匹配解释；两次模型请求共消耗输入 `3454` Token / 输出 `2949` Token，总预占 `¥0.058124`，**实际结算仅 `¥0.030500`**。
