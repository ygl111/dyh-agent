# ResumeMatch 机制消融实验与代码优化前后量化评测报告

本报告记录了在**真实嵌入式 PostgreSQL 16 数据库、本地固定 `DeepSeek-V4.1-Flash-1017` 分词器与故障注入模拟传输层**下，严格按照 **“无机制裸跑基线 (Stage 0) $\rightarrow$ 原有机制优化前实测 (Stage 1 / V1) $\rightarrow$ 深度代码优化后实测 (Stage 2 / V2)”** 三阶段执行的实测对比数据。

所有实验均可随时通过仓库内置测试套件一键复现：

```powershell
# 1. 运行全量量化消融基准测试并输出 JSON 指标明细
.venv\Scripts\python.exe backend\tests\ablation_benchmark.py

# 2. 运行 Pytest 自动化回归断言套件（5 大核心维度全绿通过）
.venv\Scripts\python.exe -m pytest backend\tests -v
```

---

## 一、 核心指标提升总览（面试/简历可直接引用的实测数据）

| 评测维度 | 不加机制（裸基线 Stage 0） | 优化前原有机制（Stage 1 / V1） | 本次代码优化后（Stage 2 / V2） | 核心优化收益（为什么有效） |
| :--- | :---: | :---: | :---: | :--- |
| **1. LLM 故障浪涌请求成功率**<br>*(60 次请求：含瞬态 429/503 + 20 次主模型持续宕机)* | `41.67%`<br>*(25/60)* | `100.00%`<br>*(60/60)* | **`100.00%`**<br>*(60/60，含冷却后自动切回主模型)* | 指数退避重试挽回 `+25.00%` 瞬态抖动；主备切换补齐最后 `+33.33%` 极端宕机可用性 |
| **2. 主模型持续宕机期无效请求 & P90 延迟**<br>*(主备熔断器 `ProviderCircuitBreaker`)* | 报错直退 | 无效请求 `60` 次<br>宕机 P90 `1,700 ms` | **无效请求 `3` 次 (`-95.00%`)**<br>**宕机 P90 `200 ms` (`-88.24%`)** | 连续 3 次上游 5xx/429 自动触发 `OPEN` 熔断瞬切备模型，全程总 HTTP 请求减少 **`42.22%`** (`135 -> 78`) |
| **3. 幻觉引用拦截率 & 异常 JSON 自愈率**<br>*(30 组含围栏、嵌套错字段、伪造引用的输出)* | 幻觉拦截 `0.00%`<br>有效率 `53.33%` | 幻觉拦截 `100.00%`<br>有效率 `53.33%` *(盲修 0/14)* | **幻觉拦截 `100.00%`**<br>**有效率 `100.00%` (`+46.67%`)** | 原文子串强校验 100% 阻断编造履历；将脱敏 `validation_issues` 出错路径注入 `:repair` 使 14 例异常全部单次自愈 |
| **4. 40 组黄金标准集人岗匹配 F1 & 误判率**<br>*(含缩写别名、框架蕴含、重叠工龄、跨族混淆陷阱)* | F1 `55.81%`<br>误判率 `50.00%` | 纯规则 F1 `58.06%`<br>混合 F1 `78.26%` *(误判 `33.33%`)* | **F1 `100.00%` (`+44.19%`)**<br>**误判率 `0.00%`** | 修复中文复合岗位分词漏洞，新增行业别名、生态技能蕴含图谱、多维互斥族拦截与离线词法项目证据回退 |
| **5. 匹配解释 DeepSeek 前缀缓存命中率**<br>*(真实 V4.1 本地分词器逐 Token 测算)* | — | 前缀命中 `42.86%`<br>输入省费 `31.65%` | **前缀命中 `89.62%` (`+46.76%`)**<br>**输入省费 `72.45%` (`+40.80%`)** | 将静态 JSON Schema 从动态字段后方前置到 `system_prompt`（简历抽取前缀命中率同步保持 **`96.22%`** / 省费 **`85.04%`**） |
| **6. 慢 LLM 解释期间 DB 单次连接占用时长**<br>*(模拟 250ms 外部 HTTP 调用)* | — | 占连接 `1` 个<br>最长持有 `1,642.86 ms` | **LLM 期间占连接 `0` 个**<br>**最长持有 `56.73 ms` (`-96.55%`)** | 拆分为“计分组装关连接 $\rightarrow$ 零连接调 LLM $\rightarrow$ 短会话写回”三段式，并批量加载消除 `JobRequirement` `N+1` 查询 |
| **7. Outbox 毒丸消息后正常任务吞吐率**<br>*(5 条损坏消息排在 10 条正常消息前，`limit=5`)* | — | **`0.00%` (0/10)**<br>*(永久队头死锁)* | **`100.00%` (10/10)**<br>*(4 线程并发重复投递 `0` 次)* | 引入 `FOR UPDATE SKIP LOCKED` 并发互斥、优先调度低重试新事件及最大重试（3 次）转 `FAILED` 死信隔离 |
| **8. Redis 看门狗单次网络闪断存活率 & 统计下推** | — | 闪断存活 `0.00%` (0/5)<br>全表 ORM 拉内存 `True` | **闪断存活 `100.00%` (5/5)**<br>**单行 SQL `FILTER` 聚合** | 利用剩余 `2/3 TTL` 安全窗口快速重试续租避免误杀冻账；统计查询由全表拉取下推为 2 条单行 SQL 聚合 |

---

## 二、 五大实验分项详述与代码落点

### 实验 1：LLM 调用重试、主备切换与主备熔断器（[circuit_breaker.py](../backend/src/resumematch/services/llm/circuit_breaker.py) / [manager.py](../backend/src/resumematch/services/llm/manager.py)）

- **测试场景设计**：共连续发送 **60 个**简历结构化解析请求：
  - 请求 `#1 ~ #15`：主模型 `deepseek-flash` 正常（HTTP 200）；
  - 请求 `#16 ~ #30`（15 次瞬态故障）：主模型首次请求返回 `429 Retry-After: 0.4` 或 `503`，重试第 2 次恢复正常；
  - 请求 `#31 ~ #50`（20 次持续宕机浪涌）：主模型持续返回 `503`，备用模型 `qwen3.8-flash` 正常可用；
  - 请求 `#51 ~ #60`（10 次故障恢复后流量）：虚拟时钟推进 `35s` 跨过熔断冷却窗口（默认 `30s`），主模型恢复健康。
- **四档消融实测结果**：

| 机制组合阶段 | 成功请求数 / 成功率 | 总 HTTP 调用数 | 宕机浪涌期主模型无效失败调用 | 宕机期 P90 延迟 | 宕机期平均延迟 | 全程平均延迟 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Stage 0：裸调无重试无备模型** | `25 / 60` (`41.67%`) | `60` | `20` | `250.0 ms` *(全失败)* | `250.0 ms` *(全失败)* | `220.83 ms` |
| **Stage 1A：仅指数退避重试 (最多3次)** | `40 / 60` (`66.67%`) | `115` | `60` | `1,500.0 ms` *(全失败)* | `1,500.0 ms` *(全失败)* | `765.00 ms` |
| **Stage 1B：重试 + 主备切换 (优化前 V1)** | `60 / 60` (`100.00%`) | `135` | `60` | `1,700.0 ms` | `1,700.0 ms` | `831.67 ms` |
| **Stage 2：重试 + 主备切换 + 滑动熔断器 (优化后 V2)** | **`60 / 60` (`100.00%`)** | **`78` (`-42.22%`)** | **`3` (`-95.00%`)** | **`200.0 ms` (`-88.24%`)** | **`275.0 ms` (`-83.82%`)** | **`356.67 ms` (`-57.11%`)** |

- **解决了什么问题**：优化前虽然靠主备切换拿到了 100% 成功率，但在主模型宕机的 20 个请求里，每个请求都要傻等主模型失败 3 次 + 2 次退避等待（消耗 `60` 次无效 HTTP 配额，极易提前打穿批次 `LLM_BATCH_MAX_HTTP_REQUESTS` 上限）。引入 `CLOSED -> OPEN -> HALF_OPEN` 状态机后，第 `#31` 号请求连续 3 次 503 即刻打开熔断器，后续 `#32 ~ #50` 共 19 个请求 **0 毫秒直达备用模型**，冷却到期后第 `#51` 号请求自动 `HALF_OPEN` 探活成功并平滑切回主模型。

---

### 实验 2：防幻觉原文证据核验与精准定位型 JSON 自愈（[extractor.py](../backend/src/resumematch/services/extraction/extractor.py) / [manager.py](../backend/src/resumematch/services/llm/manager.py)）

- **测试场景设计**：30 组模拟模型输出——10 组标准合法输出、6 组带 Markdown 围栏/尾随逗号/回显 `schema_version`、8 组深层嵌套字段违规（如 `projects[0]` 多出非法键 `role_duty`）、6 组**语法与 Schema 完全合法但伪造了原文不存在的 `Kubernetes` 架构经历引用**。
- **实测对比结果**：
  - **无机制裸解析**：有效率 `53.33%`（16/30），**6 条伪造履历 100% 漏入数据库**（严重招聘事故）。
  - **优化前 V1（证据校验 + 盲修）**：100% 拦截全部 6 条伪造引用（0 漏放），但 `_repair_request` 只传了笼统错误码 `"SCHEMA_VALIDATION_FAILED"` / `"EVIDENCE_INVALID"`，未附带具体出错路径，导致 14 条深层结构与引用异常修复数为 `0`，有效率仍为 `53.33%`。
  - **优化后 V2（证据校验 + 脱敏 `validation_issues` 路径注入自愈）**：`validate_evidence` 与 `parse_resume_profile` 将不包含任何候选人隐私明文的结构化诊断路径（如 `loc: ["projects", 0, "role_duty"], type: "extra_forbidden"` 及 `loc: ["evidence", "page:1/block:2"], type: "evidence_quote_mismatch"`）注入修复请求，**14 条异常样本 100% 单次修复成功，总有效率提升至 `100.00%`（30/30），幻觉漏放保持 `0`**。

---

### 实验 3：40 组人岗匹配黄金标准集消融实验（[skills.py](../backend/src/resumematch/services/skills.py) / [engine.py](../backend/src/resumematch/services/matching/engine.py)）

- **黄金测试集构成（共 40 组：22 正例 + 18 负例陷阱）**：
  - **正例（22 组）**：精确技能（6）、行业通用别名 `Postgres/Fast API/K8s/Golang/JS/TS`（6）、生态蕴含 `FastAPI->Python` / `Spring Boot->Java` / `React->JavaScript` / `Next.js->React`（4）、跨段与至今工作年限（3）、相关性项目描述（3）。
  - **负例陷阱（18 组）**：标点敏感语言 `C vs C++ / C#`（3）、子串与生态近邻混淆 `Java vs JavaScript` / `React vs React Native` / `Go vs MongoDB` / `Git vs GitHub Actions`（5）、跨范式数据库负迁移 `PostgreSQL/MySQL vs 向量数据库` / `SQLite vs Redis` / `MySQL vs MongoDB`（4）、兼职时间重叠工龄虚增与无关岗位工龄 `行政前台 vs 后端`（3）、完全无关项目（3）。

| 匹配引擎版本 | 准确率 (Accuracy) | 精确率 (Precision) | 召回率 (Recall) | F1 分数 | 误判率 (FPR) | 典型失误原因剖析 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **Stage 0：无机制朴素基线**<br>*(去标点子串 + 工龄简单相加)* | `52.50%` | `57.14%` | `54.55%` | `55.81%` | `50.00%`<br>*(9 处误判)* | `C` 误配 `C++/C#`、`Java` 误配 `JavaScript`、`Go` 命中 `Mon[go]DB`、行政工龄计入后端 |
| **Stage 1A：优化前 V1 (纯规则模式)** | `67.50%` | `100.00%` | `40.91%` | `58.06%` | `0.00%` | 中文正则 `[\w+#.]+` 把 `"后端开发工程师"` 当成整块导致无法匹配 `"后端工程师"`；缺别名/蕴含与离线项目回退 |
| **Stage 1B：优化前 V1 (BGE 混合模式)** | `75.00%` | `75.00%` | `81.82%` | `78.26%` | `33.33%`<br>*(6 处误判)* | 仅硬编码了“向量库 $\neq$ 关系库”，双编码器在 `Java/JS`、`React/RN`、`Redis/SQLite` 上余弦超阈值误判 |
| **Stage 2：优化后 V2 (规则 & 混合双模式)** | **`100.00%`** | **`100.00%`** | **`100.00%`** | **`100.00%`** | **`0.00%`** | 中文岗位核心词切分 + 扩展别名 + 生态技能蕴含图谱 + 6 大领域互斥族防负迁移 + 离线词法项目证据回退 |

---

### 实验 4：DeepSeek V4.1 Prefix Caching 前缀对齐实测（[explanation.py](../backend/src/resumematch/services/matching/explanation.py) / [deepseek_tokenizer.py](../backend/src/resumematch/services/llm/deepseek_tokenizer.py)）

使用项目本地绑定的 `DeepSeek-V4.1-Flash-1017` 官方分词器对不同候选人的完整 Chat Envelope 进行逐 Token 比对（按 DeepSeek 64-Token 块前缀缓存命中单价折扣 90% 测算）：

- **匹配解释（`match_explanation`）**：
  - **优化前 V1**：`user_prompt` 将每次变化的 `computed_match` 放在静态 `schema` 前面，导致两次不同匹配解释仅共享 `156 / 364` 个前缀 Token（**命中率 `42.86%`**，64-Token 对齐块 `128` Tokens，输入成本仅节省 `31.65%`）。
  - **优化后 V2**：将静态排序后的 `JSON Schema` 移入 `system_prompt` 并压缩 JSON 分隔符，平均输入降至 `318` Tokens，公共前缀达 `285 / 318` Tokens（**命中率跃升至 `89.62%`**，64-Token 对齐块翻倍至 `256` Tokens，**输入成本节省达 `72.45%`**）。
- **简历抽取（`resume_extraction`）**：静态指令与 Schema 严格前置，公共前缀高达 `1,564 / 1,625.5` Tokens（**命中率 `96.22%`**，64-Token 对齐块 `1,536` Tokens，**输入成本节省达 `85.04%`**）。

---

### 实验 5：高并发后端四大瓶颈优化实测（「小林coding」核心工程指标）

1. **剥离慢 LLM 调用期间的数据库长会话（[matching.py](../backend/src/resumematch/tasks/matching.py)）**：
   - 在下游匹配解释注入 `250 ms` 模拟网络等待时，优化前单个 `Session` 全程不释放（等待 LLM 期间占用连接数 = `1`，单次最长持有连接 **`1,642.86 ms`**，SQL 总数 `113` 条）；
   - 优化为三段式短会话并批量查询 `JobRequirement` 消除 `N+1` 后，**等待外部 LLM 期间占用的数据库连接数严格降至 `0`**，单次最长连接持有时间降至 **`56.73 ms`（下降 `96.55%`）**，总连接池占用时长从 `1,697.18 ms` 降至 **`75.93 ms`（下降 `95.53%`）**，彻底消除高并发下大模型慢响应拖垮数据库连接池与阻塞 MVCC `VACUUM` 的隐患。
2. **本地消息表 Outbox 并发防重与毒丸消息死信隔离（[outbox.py](../backend/src/resumematch/tasks/outbox.py)）**：
   - 在队列头部注入 `5` 条必定投递失败的毒丸事件、后方紧跟 `10` 条正常事件（单批拉取窗口 `limit=5`，4 线程并发执行 4 轮投递）：
   - 优化前因毒丸事件始终保持 `PENDING` 且按 `created_at` 排序，正常事件**投递成功率为 `0.00%`（0/10 彻底队头死锁）**；
   - 优化后通过 `FOR UPDATE SKIP LOCKED` 行级跳过锁 + `ORDER BY attempt_count ASC, created_at ASC` 新事件优先 + 连续 3 次失败自动转 `FAILED` 死信隔离，**后方 10 条正常事件 `100.00%` 全部成功投递，且 4 线程并发下重复投递次数严格为 `0`**。
3. **可靠性统计报表下推 SQL 聚合（[task_reliability.py](../backend/src/resumematch/services/task_reliability.py) / [operations.py](../backend/src/resumematch/api/v1/operations.py)）**：
   - 消除了 `list(session.scalars(select(ProcessingTask)))` 和 `list(session.scalars(select(LLMCallRecord)))` 的全表 ORM 内存加载（`uses_full_table_orm_load: True -> False`），查询数由 `4` 条收敛为 **`2` 条单行 `COUNT(*) FILTER (WHERE ...)` 聚合查询**，Python 端内存复杂度由 $O(N)$ 降为 $O(1)$。
4. **Redis 分布式看门狗（Watchdog）瞬时闪断容错重试与连接池共享（[provider_gate.py](../backend/src/resumematch/services/llm/provider_gate.py)）**：
   - 在 `1/3 TTL` 首次续租时刻注入 1 次瞬时网络 `ConnectionError`：优化前看门狗遇到单次异常立即置位 `_lost` 取消在途请求并冻结预算，**5 次试验存活率为 `0.00%`**；优化后利用剩余 `2/3 TTL` 安全时间窗自动快速重试续期，**5 次试验存活率提升至 `100.00%`**，同时复用进程级全局 `ConnectionPool` 避免了每次任务重复建连开销。
