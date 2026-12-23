ResumeMatch | Windows 分享版
============================

请完整解压到本机可写目录（例如 D:\Projects\ResumeMatch-Windows），不要直接在压缩包内点运行。
三个入口按需选择。所有账号、数据和费用配置均由接收者独立管理。

1   直接看效果 · Start.bat
    无需 Docker、账号、网络或模型密钥。也可以直接打开 Open.html。
    依次可看单份全流程、五份匹配解释、匹配明细、语义对照和百份工程测试。
    这些是合成样本的历史报告快照。历史单价仅对应当时测试，工程通过率不代表人工准确率。
    这个入口不会启动后端。报告页空白时可点右上角“单独打开”。

2   实际操作后台 · Demo.bat
    先安装并打开 Docker Desktop，使用 Linux 容器，等引擎运行。使用新版 Compose 插件。
    无需本地安装 Python、PostgreSQL、Redis 或 Node。首次构建需联网拉取镜像和依赖。
    双击 Demo.bat，保持窗口打开。完成后自动打开 http://127.0.0.1:18981/login 和本机账号文件。
    文件第一行为邮箱，第二行为随机密码。不要把该文件发给他人。
    依次看“简历管理 → 岗位管理 → 岗位匹配 → 模型服务”。可以新建岗位并运行规则匹配。
    首次启动从模板生成 5 份虚构 DOCX，提取实际段落，构造有引用的示例 Profile，
    用项目规则引擎生成报告。这些数据独立于历史报告，没有使用 LLM 提取，也没有人工金标。
    该模式禁用上传、外部模型和 BGE-M3。简历任务列表可以为空。离线查看历史报告用第 1 项。
    停止服务用 StopDemo.bat，数据保留。重新双击 Demo.bat 可启动。

3   上传、真实解析、语义匹配 · Configure.bat → Business.bat
    要求同上，另需可用的模型服务账号、可访问的依赖源与模型文件。建议为 Docker 分配充足内存和磁盘。
    先双击 Configure.bat，在弹出的本机文件中填写自己的 DeepSeek API Key、账户币种、
    输入与输出单价（每百万 Token）、单批次费用上限和 HTTP 次数上限，保存为 UTF-8。
    不要加引号，不要把密钥发给其他人。示例未批准费用，缺少必要设置会拒绝启动。
    主模型沿用项目当前兼容的 deepseek-flash 及固定本地 Tokenizer。
    备用模型默认关闭。如确有需要，可设 LLM_FALLBACK_ENABLED=true 并补齐独立配置。
    只兼容项目已验证的北京 DashScope qwen3.8-flash 费率规则，使用前请核对控制台。
    价格或版本不符不要绕过检查。配置仅限制每批次预算，不是账号总账单封顶。

    双击 Business.bat，确认后输入 YES。初次准备需下载约 2.3 GB BGE-M3 及 Docker 依赖。
    本包不含 BGE 权重。启动器从 BAAI/bge-m3 下载清单指定的 10 个文件，逐个比对 SHA-256。
    若无法访问 Hugging Face，可将同版本文件按 tools\bge.json 的相对路径放入
    models\bge-m3\ 后重试。例如 models\bge-m3\1_Pooling\config.json。
    使用本机 curl.exe，当前安装目录必须可写。重复启动会校验并复用已完成文件。
    手机热点或按流量计费网络请留意下载量。
    完成后访问 http://127.0.0.1:18982/login，使用业务模式单独生成的账号。
    此模式从空库开始。登录后可上传获授权的 PDF/DOCX，可用 samples 目录的合成简历测试。
    提交上传、AI 生成岗位或岗位匹配解释等操作，可能发送相关内容到配置的服务商并产生费用。
    不要提交未获授权的个人信息。停止用 StopBusiness.bat，确认没有正在处理的请求再停止。

本机数据位置
    %LOCALAPPDATA%\ResumeMatchShare-v1\demo\login.txt
    %LOCALAPPDATA%\ResumeMatchShare-v1\live\login.txt
    %LOCALAPPDATA%\ResumeMatchShare-v1\live\provider.ini
    每个模式独立创建 install.env、diagnostic.key 及独立项目名的 Docker 数据卷。
    不要删除这些本机文件或把它们放入分享包。账号文件是本地明文，请妥善保管。
    同一 Windows 账号下重复解压会继续使用原来的配置和数据。只在自己的电脑上运行。
    网关仅绑定本机。数据库和 Redis 无宿主机端口。请勿直接用于公网生产环境。

排查
    “docker 无法识别”或连接失败，请检查 Docker Desktop、Linux 容器与 docker compose version。
    构建失败时检查网络、Docker Hub、PyPI、PyTorch 和 npm 连通性，恢复后重复启动即可。
    端口占用时先检查 18981 / 18982。不要为此清空 Docker，不要删除任何数据卷。
    使用 PowerShell 查看服务状态可执行 docker ps，避免分享完整配置或含凭据的截图。
    若系统策略禁止批处理，请先核对文件来源，联系本机管理员。离线报告可直接打开 Open.html。

报告中历史任务 UUID 经脱敏替换。DeepSeek Tokenizer 的文件版本、来源和哈希见 models 目录 provenance.json。BGE-M3 的下载文件版本和哈希见 tools\bge.json。
