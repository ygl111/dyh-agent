import { Alert, Card, Col, Descriptions, Row, Select, Space, Tag, Typography } from "antd";
import { useState } from "react";
import traces from "./failover-traces.json";

const scenarios: Record<string, [string, string]> = {
  takeover: ["主模型 503 · 备用接管", "主模型用完三次尝试。备用返回的邮箱与原文位置一致，结构化资料保存成功。"],
  dual_failure: ["双模型失败 · 人工复核", "备用返回 500 后结束请求。规则保留可验证的邮箱，资料进入人工复核。"],
  unknown: ["主模型读超时 · 禁止重发", "无法确认供应商是否完成处理。保留主模型预留，停止重试与切换，等待人工对账。"],
  budget: ["备用预算不足 · 发送前拒绝", "备用模型所需预留超过独立额度。预算检查在发送之前结束，没有向备用模型发出请求。"],
  bad_evidence: ["引用失实 · 拒绝入库为有效资料", "备用返回的 JSON 能通过结构校验，但引用无法在原文找到。规则提取保留邮箱，等待人工复核。"],
  no_usage: ["用量缺失 · 保守结算", "备用响应通过校验，但没有返回 usage。系统按完整预留金额记账，实际账单仍待核实。"],
  fallback_unknown: ["备用返回 408 · 保留预留", "备用请求结果不确定，预留保留在备用账本中，任务转人工复核。"]
};

export function FailoverReview(): JSX.Element {
  const [id, setId] = useState(traces.scenarios[0].case);
  const item = traces.scenarios.find(row => row.case === id)!;
  return <>
    <Alert type="info" showIcon message="隔离测试记录 · 模拟模型响应"
      description={`${traces.date} · ${traces.source}。切换场景只读取已执行的测试记录，不发送模型请求，不计入业务统计。`} />
    <Card className="block-gap" title="故障注入与处理路径">
      <Select aria-label="故障场景" style={{ width: "100%", maxWidth: 420 }} value={id}
        options={traces.scenarios.map(row => ({ value: row.case, label: scenarios[row.case][0] }))}
        onChange={setId} />
      <div className="trace-steps block-gap">
        {item.attempts.map((a, index) =>
          <div key={index} className="trace-step" data-tone={a.status === "UNKNOWN" ? "hold" : a.valid ? "ok" : "error"}>
            <small>第 {index + 1} 次 · {a.provider === "deepseek" ? "主模型" : "备用接管"}</small>
            <strong>{a.model}</strong>
            {a.http != null && <Tag>HTTP {a.http}</Tag>}
            <Tag color={a.status === "UNKNOWN" ? "gold" : a.valid ? "success" : "error"}>
              {a.status === "UNKNOWN" ? "结果未知" : a.valid === false ? "校验失败" : a.valid ? "校验通过" : "失败"}
            </Tag>
          </div>
        )}
      </div>
      <Typography.Paragraph>{scenarios[id][1]}</Typography.Paragraph>
      <Space wrap>
        <Tag color={item.task === "SUCCEEDED" ? "success" : "warning"}>任务 {item.task}</Tag>
        <Tag>资料 {item.profile}</Tag>
        {item.error && <Typography.Text code>{item.error}</Typography.Text>}
      </Space>
    </Card>
    <Row gutter={[16, 16]}>
      <Col xs={24} lg={14}><Card title="独立批次预算 · 模拟金额">
        <table className="provider-grid">
          <thead><tr><th>账本</th><td>DeepSeek</td><td>Qwen</td></tr></thead>
          <tbody>{(["budget", "reserved", "spent"] as const).map(key =>
            <tr key={key}><th>{{budget: "上限", reserved: "仍预留", spent: "已记账"}[key]}</th>
              {[item.accounts.deepseek, item.accounts.qwen].map((a, i) => <td key={i}>{Number(a[key])} {a.currency}</td>)}
            </tr>)}</tbody>
        </table>
        <Typography.Paragraph type="secondary" className="block-gap">无用量的明确失败按预留记账。UNKNOWN 保留额度。模拟金额不代表真实扣费。</Typography.Paragraph>
      </Card></Col>
      <Col xs={24} lg={10}><Card title="加密审计与离线回放">
        <Descriptions column={1} size="small" items={[
          { key: "a", label: "AES-256-GCM 响应", children: `${item.captures} 条` },
          { key: "b", label: "离线结构校验", children: item.replay ?? "无可回放的结构化响应" }
        ]} />
        <Typography.Paragraph type="secondary" className="block-gap">
          {item.replay ? "测试中已解密、验签并重新执行 Pydantic 校验。原文证据由解析流程单独核对。" : "没有可解密的模型内容，仅展示尝试记录。"}
        </Typography.Paragraph>
      </Card></Col>
    </Row>
  </>;
}
