import { ReloadOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Col, Empty, Row, Skeleton, Statistic, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, errorMessage } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { StatusTag } from "../components/StatusTag";
import { usePolling } from "../hooks/usePolling";
import type { ModelStatus, ProviderStatus } from "../types/api";
import { FailoverReview } from "./FailoverReview";

function outcome(status: string | null, valid: boolean | null): ReactNode {
  if (!status) return "暂无记录";
  if (valid === false) return <Tag color="warning">输出校验失败</Tag>;
  return <StatusTag status={status} />;
}

const fields: Array<[string, (row: ProviderStatus) => ReactNode]> = [
  ["Provider", p => ({deepseek: "DeepSeek", qwen: "阿里云百炼 · Qwen"} as Record<string,string>)[p.provider] ?? p.provider],
  ["模型名称", p => p.model || "未配置"],
  ["API Key", p => p.key_configured ? <Tag color="success">已配置</Tag> : "未配置"],
  ["调用开关", p => p.enabled ? <Tag color="processing">已启用</Tag> : <Tag>已关闭</Tag>],
  ["最大尝试次数", p => `${p.max_attempts} 次`],
  ["预算策略", p => p.budget_mode === "CONTEXT_CEILING" ? "上下文上界 + 输出上限" :
    p.budget_mode === "LOCAL_TOKENIZER" ? "本地分词 + 余量 + 输出上限" : "未配置或不受支持"],
  ["独立批次上限", p => p.batch_limit && p.budget_currency ? `${p.batch_limit} ${p.budget_currency}` : "未配置"],
  ["最近调用", p => <>{outcome(p.latest_status, p.latest_valid)} {p.latest_http != null && `HTTP ${p.latest_http}`}
    {p.latest_error && <div><Typography.Text type="secondary">{p.latest_error}</Typography.Text></div>}</>],
  ["最近耗时", p => p.latest_latency_ms == null ? "—" : `${p.latest_latency_ms} ms`],
  ["最近时间", p => p.latest_at ? dayjs(p.latest_at).format("YYYY-MM-DD HH:mm:ss") : "—"],
  ["接管次数", p => p.is_fallback ? `${p.takeover_count} 次 · 校验通过 ${p.valid_takeovers} 次` : "—"]
];

function Overview({ data }: { data: ModelStatus }): JSX.Element {
  return <>
    <Row gutter={[12, 12]}>
      {([["超时 · 24 小时", data.recent_timeout_count], ["重试计划 · 24 小时", data.recent_retry_count],
        ["结果未知 · 全部", data.unknown_count], ["未过期加密响应", data.encrypted_unexpired]] as const).map(([title, value]) =>
        <Col key={title} xs={12} lg={6}><Card size="small"><Statistic title={title} value={value} /></Card></Col>)}
    </Row>
    {data.unknown_count > 0 && <Alert className="block-gap" type="warning" showIcon
      message="存在 UNKNOWN 记录。请人工核对供应商账单与预留，系统不会自动重发不确定请求。" />}
    <Card className="block-gap" title="主备模型配置" size="small">
      <table className="provider-grid">
        <thead><tr><th>配置项</th>{data.providers.map(p => <td key={String(p.is_fallback)}>{p.is_fallback ? "备用模型" : "主模型"}</td>)}</tr></thead>
        <tbody>{fields.map(([label, render]) => <tr key={label}><th scope="row">{label}</th>
          {data.providers.map(p => <td key={String(p.is_fallback)}>{render(p)}</td>)}</tr>)}</tbody>
      </table>
      <Typography.Paragraph type="secondary" className="block-gap">
        单批次共享 HTTP 上限 {data.max_http_requests == null ? "未配置" : `${data.max_http_requests} 次`}。开关与密钥状态来自后端配置，未发起连通性探测。最近调用和累计接管按当前机构、角色及模型统计。
      </Typography.Paragraph>
      {data.recent_failure_code && <Typography.Text type="secondary">最近失败 · {data.recent_failure_code} {data.recent_failure_at && dayjs(data.recent_failure_at).format("MM-DD HH:mm")}</Typography.Text>}
    </Card>
    <Card title="备用接管记录 · 最近 20 条" size="small">
      <Table<ModelStatus["switches"][number]> size="small" scroll={{ x: 810 }}
        rowKey={row => `${row.request_id}-${row.occurred_at}-${row.model}`} dataSource={data.switches}
        locale={{ emptyText: <Empty description="暂无备用接管记录" /> }} pagination={false} columns={[
          { title: "时间", render: (_, r) => dayjs(r.occurred_at).format("MM-DD HH:mm:ss") },
          { title: "用途", dataIndex: "purpose" },
          { title: "模型", render: (_, r) => `${r.provider} / ${r.model}` },
          { title: "切换原因", render: (_, r) => r.reason || "—" },
          { title: "HTTP", render: (_, r) => r.http_status ?? "—" },
          { title: "耗时", render: (_, r) => r.latency_ms == null ? "—" : `${r.latency_ms} ms` },
          { title: "结果", render: (_, r) => outcome(r.status, r.pydantic_valid) }
        ]} />
    </Card>
  </>;
}

export function ModelStatusPage(): JSX.Element {
  const [data, setData] = useState<ModelStatus>();
  const [error, setError] = useState<string>();
  const load = useCallback(async () => {
    try {
      const response = await api.get<ModelStatus>("/operations/model-status");
      if (!response.data.providers) throw new Error("模型状态接口需要更新");
      setData(response.data);
      setError(undefined);
    } catch (value) { setError(errorMessage(value)); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  usePolling(load, 10_000);
  return <>
    <PageHeader title="模型服务" description="查看调用配置、费用保护和实际切换记录。每 10 秒更新一次。"
      actions={<Button icon={<ReloadOutlined />} onClick={load}>刷新状态</Button>} />
    {error && <Alert type="error" showIcon message={error} />}
    <Tabs items={[
      { key: "live", label: "服务状态", children: data ? <Overview data={data} /> : !error && <Skeleton active /> },
      { key: "review", label: "故障演练回放 · Mock", children: <FailoverReview /> }
    ]} />
  </>;
}
