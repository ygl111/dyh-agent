import {
  ApartmentOutlined, CheckCircleOutlined, FileTextOutlined,
  IssuesCloseOutlined, SafetyCertificateOutlined, WarningOutlined
} from "@ant-design/icons";
import { Alert, Card, Col, Row, Skeleton, Statistic, Table } from "antd";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import { api, errorMessage } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import type { DashboardSummary } from "../types/api";
import type { TaskListResponse } from "../types/api";
import { StatusTag } from "../components/StatusTag";

export function DashboardPage(): JSX.Element {
  const [data, setData] = useState<DashboardSummary>();
  const [tasks, setTasks] = useState<TaskListResponse["items"]>([]);
  const [error, setError] = useState<string>();

  useEffect(() => {
    Promise.all([
      api.get<DashboardSummary>("/operations/dashboard"),
      api.get<TaskListResponse>("/operations/tasks", { params: { limit: 8 } })
    ])
      .then(([summary, recent]) => { setData(summary.data); setTasks(recent.data.items); })
      .catch((value) => setError(errorMessage(value)));
  }, []);

  const cards = data ? [
    ["简历总数", data.resume_total, <FileTextOutlined />],
    ["已解析", data.resume_parsed, <CheckCircleOutlined />],
    ["解析失败", data.resume_failed, <WarningOutlined />],
    ["岗位总数", data.job_total, <ApartmentOutlined />],
    ["已完成匹配", data.match_completed, <SafetyCertificateOutlined />],
    ["待审核", data.needs_review, <IssuesCloseOutlined />]
  ] as const : [];

  return (
    <div>
      <PageHeader title="招聘工作台" description="汇总当前账号所属组织的简历、岗位、匹配与待审核记录。" />
      {error && <Alert type="error" showIcon message={error} className="block-gap" />}
      {!data ? <Skeleton active /> : (
        <Row gutter={[16, 16]}>
          {cards.map(([title, value, icon]) => (
            <Col xs={24} sm={12} xl={8} key={title}>
              <Card><Statistic title={title} value={value} prefix={icon} /></Card>
            </Col>
          ))}
        </Row>
      )}
      <Card className="block-gap" title="最近处理任务">
        <Table rowKey="id" size="small" pagination={false} dataSource={tasks} columns={[
          { title: "简历", dataIndex: "filename", ellipsis: true },
          { title: "状态", dataIndex: "status", render: (value: string) => <StatusTag status={value} /> },
          { title: "处理步骤", dataIndex: "current_step" },
          { title: "更新时间", dataIndex: "updated_at", render: (value: string) => dayjs(value).format("MM-DD HH:mm") }
        ]} />
      </Card>
      <Card className="block-gap" title="使用说明">
        系统仅提供招聘辅助。缺少简历证据不代表候选人不具备相应能力，所有结果应由招聘人员结合原文复核，不得用于自动淘汰。
      </Card>
    </div>
  );
}
