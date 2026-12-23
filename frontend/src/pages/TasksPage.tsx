import { ReloadOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Col, Empty, Row, Statistic, Table, Tooltip, message } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { showcase } from "../showcase";
import { StatusTag } from "../components/StatusTag";
import { usePolling } from "../hooks/usePolling";
import type { TaskListResponse } from "../types/api";

export function TasksPage(): JSX.Element {
  const [data, setData] = useState<TaskListResponse>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [messageApi, contextHolder] = message.useMessage();

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const response = await api.get<TaskListResponse>("/operations/tasks", { params: { limit: 100 } });
      setData(response.data);
      setError(undefined);
    } catch (value) { setError(errorMessage(value)); }
    finally { if (!quiet) setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);
  usePolling(() => void load(true), 5000);

  const reprocess = async (resumeId: string) => {
    try {
      await api.post(`/resumes/${resumeId}/reprocess`);
      messageApi.success("已创建新的独立处理任务");
      await load();
    } catch (value) { messageApi.error(errorMessage(value)); }
  };

  const summary = data?.summary;
  const cards = summary ? [
    ["任务总数", summary.total], ["等待处理", summary.pending], ["正在处理", summary.processing],
    ["成功", summary.succeeded], ["部分成功", summary.partial], ["失败", summary.failed],
    ["待审核", summary.needs_review + summary.ocr_required]
  ] as const : [];

  return (
    <div>
      {contextHolder}
      <PageHeader title="批量任务" description="每份简历独立处理；页面每 5 秒轮询 PostgreSQL 业务状态。"
        actions={<Button icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>} />
      {error && <Alert type="error" showIcon message={error} className="block-gap" />}
      <Row gutter={[12, 12]} className="block-gap">
        {cards.map(([title, value]) => <Col xs={12} md={8} xl={4} key={title}><Card size="small"><Statistic title={title} value={value} /></Card></Col>)}
      </Row>
      <Card className="block-gap">
        <Table rowKey="id" loading={loading} dataSource={data?.items || []} locale={{ emptyText: <Empty description="暂无处理任务" /> }} columns={[
          { title: "简历", dataIndex: "filename", ellipsis: true },
          { title: "代次", dataIndex: "generation", render: (value: number) => `#${value}` },
          { title: "状态", dataIndex: "status", render: (value: string) => <StatusTag status={value} /> },
          { title: "步骤", dataIndex: "current_step" },
          { title: "尝试/恢复", render: (_: unknown, row: TaskListResponse["items"][number]) => `${row.attempt_count} / ${row.recovered_count}` },
          { title: "耗时", dataIndex: "duration_ms", render: (value?: number | null) => value == null ? "—" : `${(value / 1000).toFixed(2)}s` },
          { title: "失败原因", render: (_: unknown, row: TaskListResponse["items"][number]) => row.error_code ? <Tooltip title={row.error_detail}>{row.error_code}</Tooltip> : "—" },
          { title: "更新时间", dataIndex: "updated_at", render: (value: string) => dayjs(value).format("MM-DD HH:mm:ss") },
          { title: "操作", render: (_: unknown, row: TaskListResponse["items"][number]) => (
            !showcase && ["FAILED", "PARTIAL", "NEEDS_REVIEW", "OCR_REQUIRED"].includes(row.status)
              ? <Button size="small" icon={<ReloadOutlined />} onClick={() => void reprocess(row.resume_id)}>重新执行</Button>
              : "—"
          ) }
        ]} />
      </Card>
    </div>
  );
}
