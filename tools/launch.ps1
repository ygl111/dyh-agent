param(
    [ValidateSet("demo","live")][string]$Mode = "demo",
    [ValidateSet("Start","Stop","Configure","Check")][string]$Action = "Start"
)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root
$live = $Mode -eq 'live'
$port = if ($live) { 18982 } else { 18981 }
$folder = Join-Path $env:LOCALAPPDATA "ResumeMatchShare-v1\$Mode"
$login = Join-Path $folder "login.txt"
$key = Join-Path $folder "diagnostic.key"
$ini = Join-Path $folder "provider.ini"
$cfg = Join-Path $folder "install.env"
$utf8 = New-Object Text.UTF8Encoding($false)
function New-RandomBytes([int]$Length) {
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $b = New-Object byte[] $Length
    try { $rng.GetBytes($b) } finally { $rng.Dispose() }
    return ,$b
}
function New-Hex([int]$Length) {
    return [BitConverter]::ToString((New-RandomBytes $Length)).Replace('-','').ToLowerInvariant()
}
function Invoke-Compose {
    & docker @dc @args
    if ($LASTEXITCODE -ne 0) { throw "Docker Compose 操作失败，请查看上方提示。" }
}
function Get-LiveSettings {
    if (!(Test-Path -LiteralPath $ini)) {throw "请先运行 Configure.bat 填写你的模型密钥、费率与预算。"}
    $allowed = @{}
    foreach ($row in [IO.File]::ReadAllLines("$PSScriptRoot\live.example",$utf8)) {
        if ($row -match '^([A-Z_]+)=') { $allowed[$Matches[1]]=$true }
    }
    $values = @{}
    foreach ($row in [IO.File]::ReadAllLines($ini,$utf8)) {
        if ($row -match '^\s*(#|$)') {continue}
        if ($row -cnotmatch '^([A-Z_]+)=(.*)$') {throw '配置行格式错误，请使用 NAME=value。'}
        $k=$Matches[1]
        if (!$allowed.ContainsKey($k) -or $values.ContainsKey($k)) {throw '配置存在未知或重复字段。'}
        $values[$k]=$Matches[2].Trim()
    }
    if ($values.LLM_FALLBACK_ENABLED -cnotin 'true','false') { throw 'LLM_FALLBACK_ENABLED 需要 true 或 false。' }
    if ($values.LLM_BATCH_MAX_HTTP_REQUESTS -notmatch '^[1-9][0-9]{0,4}$' -or [int]$values.LLM_BATCH_MAX_HTTP_REQUESTS -gt 10000) { throw '请填写 LLM_BATCH_MAX_HTTP_REQUESTS，范围 1 至 10000。' }
    $providers = @('DEEPSEEK')
    if ($values.LLM_FALLBACK_ENABLED -eq 'true') { $providers+='FALLBACK' }
    else { foreach($k in @($values.Keys)) {if ($k.StartsWith('FALLBACK_') -or $k -eq 'LLM_FALLBACK_API_KEY') {$values.Remove($k)}} }
    foreach ($provider in $providers) {
        $name = if ($provider -eq 'DEEPSEEK') {'DEEPSEEK_API_KEY'} else {'LLM_FALLBACK_API_KEY'}
        if ($values[$name] -notmatch '^\S{8,}$') {throw "请检查 $name。"}
        if ($values["$($provider)_CURRENCY"] -cnotmatch '^[A-Z]{3}$') {throw "请检查 $provider 币种。"}
        foreach ($suffix in 'INPUT_PRICE_PER_MILLION','OUTPUT_PRICE_PER_MILLION','BATCH_BUDGET') {
            $k = "$($provider)_$suffix"
            if ($values[$k] -notmatch '^[0-9]+(\.[0-9]+)?$' -or [decimal]$values[$k] -le 0) {throw "请填写正数 $k。"}
        }
    }
    return $values
}
function Confirm-BGE {
    $items = Get-Content -Raw -Encoding UTF8 "$PSScriptRoot\bge.json" | ConvertFrom-Json
    $target = Join-Path $root 'models\bge-m3'
    foreach ($item in $items.PSObject.Properties) {
        if ($item.Name -notmatch '^([a-zA-Z0-9_]+/)?[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+$' -or $item.Value.revision -notmatch '^[0-9a-f]{40}$') {throw 'BGE 清单错误。'}
        $file=Join-Path $target $item.Name
        if (!(Test-Path -LiteralPath $file)) {
            [IO.Directory]::CreateDirectory((Split-Path $file -Parent)) | Out-Null
            $url = "https://huggingface.co/BAAI/bge-m3/resolve/$($item.Value.revision)/$($item.Name)"
            Write-Host "下载 $($item.Name)  $($item.Value.size) bytes"
            & curl.exe --fail --location --proto '=https' --proto-redir '=https' --retry 2 --output "$file.part" $url
            if ($LASTEXITCODE) {throw '模型下载失败。也可从可信来源手工放置模型，见使用说明。'}
            if ((Get-FileHash -LiteralPath "$file.part" -Algorithm SHA256).Hash -ne $item.Value.sha256) {throw "下载文件校验失败 $($item.Name)"}
            [IO.File]::Move("$file.part",$file)
        } elseif ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $item.Value.sha256) {throw "模型校验失败 $($item.Name)，未覆盖已有文件。"}
    }
}

if ($Action -eq "Stop" -and !(Test-Path -LiteralPath $cfg)) {Write-Host "该模式尚未初始化。"; exit 0}
[IO.Directory]::CreateDirectory($folder) | Out-Null
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls.exe $folder /inheritance:r /grant:r "*$($sid):(OI)(CI)F" | Out-Null
if ($LASTEXITCODE) {throw '无法保护当前用户的配置目录。'}
if ($Action -eq "Configure") {
    if (!(Test-Path -LiteralPath $ini)) {[IO.File]::Copy("$PSScriptRoot\live.example",$ini)}
    Start-Process notepad.exe -ArgumentList ('"'+$ini+'"')
    exit 0
}
$prices=@{}
if ($live -and $Action -ne 'Stop') { $prices=Get-LiveSettings }
if (!(Test-Path -LiteralPath $cfg)) {
    if ((Test-Path -LiteralPath $key) -or (Test-Path -LiteralPath $login)) {throw '初始化文件不完整，未覆盖已有密钥。'}
    $project="rmshare-$Mode-$(New-Hex 5)"
    $pii=[Convert]::ToBase64String((New-RandomBytes 32)).Replace('+','-').Replace('/','_')
    [IO.File]::WriteAllBytes($key,(New-RandomBytes 32))
    [IO.File]::WriteAllLines($login,[string[]]@("recruiter@example.com",(New-Hex 16)),$utf8)
    $settings=@("COMPOSE_PROJECT_NAME=$project","POSTGRES_DB=share_$Mode","POSTGRES_USER=share_app","POSTGRES_PASSWORD=$(New-Hex 24)","JWT_SECRET_KEY=$(New-Hex 48)","PII_ENCRYPTION_KEY=$pii")
    [IO.File]::WriteAllLines($cfg,[string[]]$settings,$utf8)
}
if (!(Test-Path -LiteralPath $key) -or (Get-Item -LiteralPath $key).Length -ne 32 -or !(Test-Path -LiteralPath $login)) {throw '本机密钥或账号文件丢失，请从本机备份恢复。'}
$project=([IO.File]::ReadAllLines($cfg,$utf8)[0] -replace '^COMPOSE_PROJECT_NAME=','')
if ($project -cnotmatch "^rmshare-$Mode-[0-9a-f]{10}$") {throw '安装标识不正确。'}
# Isolate this child process from existing Docker and model environment variables.
foreach ($m in [regex]::Matches([IO.File]::ReadAllText("$root\docker-compose.yml"),'\$\{([A-Z0-9_]+)')) {
    [Environment]::SetEnvironmentVariable($m.Groups[1].Value,$null,'Process')
}
$env:COMPOSE_PROFILES=$null
$env:COMPOSE_ENV_FILES=$null
$env:HTTP_PORT="$port"
$env:LLM_RESPONSE_ENCRYPTION_KEY_HOST_PATH=$key.Replace('\','/')
$env:DEEPSEEK_MODEL='deepseek-flash'
$env:LLM_FALLBACK_PROVIDER='qwen'
$env:LLM_FALLBACK_MODEL='qwen3.8-flash'
$env:LLM_FALLBACK_BASE_URL='https://dashscope.aliyuncs.com/compatible-mode/v1'
$env:VITE_SHOWCASE=(!$live).ToString().ToLowerInvariant()
$env:PRIVATE_NET=$env:VITE_SHOWCASE
$env:LLM_REQUESTS_ENABLED=$live.ToString().ToLowerInvariant()
$env:INSTALL_EMBEDDINGS=$env:LLM_REQUESTS_ENABLED
$env:CELERY_WORKER_CONCURRENCY='1'
$env:LLM_PROVIDER_MAX_CONCURRENCY='1'
foreach ($item in $prices.GetEnumerator()) {[Environment]::SetEnvironmentVariable($item.Key,$item.Value,'Process')}
$dc=@('compose','-p',$project,'--env-file',$cfg,'-f',"$root\docker-compose.yml")
Invoke-Compose config --quiet
if ($Action -eq 'Check') {Write-Host "$Mode configuration OK"; exit 0}
try { $engine=& docker info --format '{{.OSType}}' 2>$null }
catch {throw '请先启动 Docker Desktop，等待 Linux Engine 就绪。'}
if ($LASTEXITCODE -or $engine -ne 'linux') {throw '请先启动 Docker Desktop，等待 Linux Engine 就绪。'}
if ($Action -eq 'Stop') {Invoke-Compose stop; exit 0}
if ($live) {
    Write-Host '完整模式会下载约 2.3 GB 本地权重。提交简历或请求 AI 功能时，系统可能向服务商发送内容并产生费用。'
    if ((Read-Host '确认使用自己的账号和预算，请输入 YES') -cne 'YES') {exit 0}
    Confirm-BGE
}
Write-Host '正在构建应用。首次使用需要联网拉取镜像和依赖，请保留此窗口。'
Invoke-Compose build backend frontend
Invoke-Compose up -d --wait --wait-timeout 180 postgres redis
Invoke-Compose run --rm --no-deps -T backend alembic upgrade head
Invoke-Compose run --rm --no-deps -T backend alembic check
$pass=[IO.File]::ReadAllLines($login,$utf8)[1]
$pass | & docker @dc run --rm --no-deps -T backend python /opt/bootstrap.py $Mode
if ($LASTEXITCODE) {throw '初始化未成功，请检查数据库、诊断密钥、模型配置和上方错误。'}
Invoke-Compose up -d --no-build --wait --wait-timeout 210 backend celery_worker celery_beat frontend nginx
Invoke-Compose exec -T nginx nginx -t
Invoke-Compose exec -T nginx nginx -s reload
$url="http://127.0.0.1:$port"
if ((Invoke-RestMethod "$url/ready" -TimeoutSec 10).status -ne 'ready') {throw '服务尚未就绪。'}
Write-Host "启动成功 $url 。登录文件第一行是邮箱，第二行是本机随机密码。请勿分享该文件。"
Start-Process notepad.exe -ArgumentList ('"'+$login+'"')
Start-Process "$url/login"
