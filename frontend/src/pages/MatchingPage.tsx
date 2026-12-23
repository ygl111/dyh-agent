import { EyeOutlined, PlayCircleOutlined } from "@ant-design/icons";
import {
  Alert, Button, Card, Col, Descriptions, Divider, Drawer, Empty, List,
  Input, Progress, Row, Select, Space, Table, Tag, Typography, message
} from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { StatusTag } from "../components/StatusTag";
import { usePolling } from "../hooks/usePolling";
import type {
  JobListResponse, MatchItem, MatchListResponse, MatchReport,
  ResumeListResponse
} from "../types/api";

const dimensionLabels: Record<string, string> = {
  must_skills: "必备技能",
  preferred_skills: "优先技能",
  project_experience: "项目经历",
  work_experience: "工作经验"
};

const outcomes = [
  ["MATCHED", "有明确证据", "success"],
  ["PARTIAL", "部分支持", "warning"],
  ["NOT_FOUND", "未找到证据", "default"],
  ["UNKNOWN", "信息不足", "default"]
] as const;

function EvidenceOverview({ report }: { report: MatchReport }): JSX.Element {
  return <div className="evidence-summary">
    <Typography.Title level={4}>证据摘要</Typography.Title>
    {outcomes.map(([status, label, color]) => {
      const items = report.results.filter(item => item.status === status);
      if (!items.length) return null;
      return <div className="evidence-line" key={status}>
        <strong>{label} · {items.length}</strong>
        <Space wrap size={[4, 6]}>{items.map(item =>
          <Tag color={color} key={item.requirement_id}>{item.description.replace(/^(Required|Preferred) skill: /, "")}</Tag>
        )}</Space>
      </div>;
    })}
    {!report.explanation && <Typography.Text type="secondary">
      摘要按逐项匹配结果整理。当前没有模型生成的解释，请核对下方原文。
    </Typography.Text>}
  </div>;
}

export function MatchingPage(): JSX.Element {
  const [jobs, setJobs] = useState<{ label: string; value: string }[]>([]);
  const [resumes, setResumes] = useState<{ label: string; value: string; disabled: boolean }[]>([]);
  const [jobId, setJobId] = useState<string>();
  const [resumeIds, setResumeIds] = useState<string[]>([]);
  const [matches, setMatches] = useState<MatchItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [runProgress, setRunProgress] = useState(0);
  const [error, setError] = useState<string>();
  const [report, setReport] = useState<MatchReport>();
  const [reportLoading, setReportLoading] = useState(false);
  const [reviewDecision, setReviewDecision] = useState<string>();
  const [reviewNote, setReviewNote] = useState("");
  const [reviewSaving, setReviewSaving] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const [jobResponse, resumeResponse, matchResponse] = await Promise.all([
        api.get<JobListResponse>("/jobs", { params: { limit: 100 } }),
        api.get<ResumeListResponse>("/resumes", { params: { limit: 100 } }),
        api.get<MatchListResponse>("/matches", { params: { limit: 100 } })
      ]);
      setJobs(jobResponse.data.items.map((item) => ({ label: `${item.title} · v${item.current_version_no}`, value: item.id })));
      setResumes(resumeResponse.data.items.map((item) => ({
        label: `${item.filename} · ${item.status}`,
        value: item.id,
        disabled: !["SUCCEEDED", "PARTIAL", "NEEDS_REVIEW"].includes(item.status)
      })));
      setMatches(matchResponse.data.items);
      setError(undefined);
    } catch (value) { setError(errorMessage(value)); }
    finally { if (!quiet) setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);
  usePolling(() => {
    if (matches.some((item) => ["PENDING", "PROCESSING"].includes(item.status))) void load(true);
  }, 5000);

  const start = async () => {
    if (!jobId || !resumeIds.length) return;
    setRunning(true);
    setRunProgress(0);
    let succeeded = 0;
    const failures: string[] = [];
    for (let index = 0; index < resumeIds.length; index += 1) {
      try {
        await api.post("/matches", { resume_id: resumeIds[index], job_id: jobId });
        succeeded += 1;
      } catch (value) { failures.push(errorMessage(value)); }
      setRunProgress(Math.round(((index + 1) / resumeIds.length) * 100));
    }
    if (succeeded) messageApi.success(`已创建 ${succeeded} 个匹配任务`);
    if (failures.length) setError(`${failures.length} 个任务创建失败：${failures[0]}`);
    setResumeIds([]);
    setRunning(false);
    await load();
  };

  const openReport = async (id: string) => {
    setReportLoading(true);
    try {
      const { data } = await api.get<MatchReport>(`/matches/${id}`);
      setReviewDecision(undefined);
      setReviewNote("");
      setReport(data);
    } catch (value) { messageApi.error(errorMessage(value)); }
    finally { setReportLoading(false); }
  };

  const saveReview = async () => {
    if (!report || !reviewDecision) return;
    setReviewSaving(true);
    try {
      await api.post(`/matches/${report.id}/reviews`, {
        decision: reviewDecision,
        note: reviewNote.trim() || null
      });
      messageApi.success("人工审核记录已保存");
      setReviewDecision(undefined);
      setReviewNote("");
    } catch (value) { messageApi.error(errorMessage(value)); }
    finally { setReviewSaving(false); }
  };

  return (
    <div>
      {contextHolder}
      <PageHeader title="岗位匹配" description="分数由确定性算法计算；LLM 只解释已计算结果，系统不会自动淘汰候选人。" />
      {error && <Alert type="error" showIcon closable onClose={() => setError(undefined)} message={error} className="block-gap" />}
      <Card title="创建匹配任务" className="block-gap">
        <Row gutter={[16, 12]}>
          <Col xs={24} lg={8}><Select className="full-width" placeholder="选择岗位" options={jobs} value={jobId} onChange={setJobId} showSearch optionFilterProp="label" /></Col>
          <Col xs={24} lg={12}><Select className="full-width" mode="multiple" placeholder="选择一份或多份已解析简历" options={resumes} value={resumeIds} onChange={setResumeIds} showSearch optionFilterProp="label" /></Col>
          <Col xs={24} lg={4}><Button block type="primary" icon={<PlayCircleOutlined />} loading={running}
            disabled={!jobId || !resumeIds.length} onClick={() => void start()}>批量匹配</Button></Col>
        </Row>
        {running && <Progress percent={runProgress} className="block-gap" />}
      </Card>
      <Card title="匹配历史" className="block-gap">
        <Table rowKey="id" scroll={{ x: 1100 }} loading={loading} dataSource={matches} locale={{ emptyText: <Empty description="暂无匹配记录" /> }} columns={[
          { title: "候选简历", dataIndex: "resume_filename", width: 238, ellipsis: true },
          { title: "岗位", dataIndex: "job_title", width: 160, ellipsis: true },
          { title: "状态", dataIndex: "status", render: (value: string) => <StatusTag status={value} /> },
          { title: "Profile", dataIndex: "profile_version_no", render: (value: number) => `v${value}` },
          { title: "岗位版本", dataIndex: "job_version_no", render: (value: number) => `v${value}` },
          { title: "已验证分", dataIndex: "match_score", render: (value?: number | null) => value == null ? "—" : value.toFixed(2) },
          { title: "证据覆盖", dataIndex: "evidence_coverage", render: (value?: number | null) => value == null ? "—" : `${value.toFixed(2)}%` },
          { title: "算法", dataIndex: "algorithm_version" },
          { title: "创建时间", dataIndex: "created_at", render: (value: string) => dayjs(value).format("MM-DD HH:mm") },
          { title: "操作", fixed: "right", width: 90, render: (_: unknown, row: MatchItem) => <Button size="small" icon={<EyeOutlined />}
            loading={reportLoading} onClick={() => void openReport(row.id)}>报告</Button> }
        ]} />
      </Card>
      <Drawer width={860} open={Boolean(report)} onClose={() => setReport(undefined)}
        title={["可解释匹配报告", matches.find(row => row.id === report?.id)?.resume_filename].filter(Boolean).join(" · ")}>
        {report && <>
          <Alert type="info" showIcon message="本报告只辅助人工审核，不能用于自动淘汰候选人。" />
          {report.requirement_summary.low_confidence && <Alert className="block-gap" type="warning" showIcon
            message="证据覆盖不足，评分可信度有限"
            description={`仅 ${report.requirement_summary.supported_requirement_count}/${report.requirement_summary.total_requirement_count} 项岗位要求有证据支持；请人工核对简历原文。`} />}
          <Row gutter={16} className="block-gap">
            <Col xs={24} sm={8}><Card className="report-score">
              <Progress type="dashboard" strokeColor="#176b87" percent={report.match_score ?? 0}
                format={() => report.match_score == null ? "未知" : report.match_score.toFixed(2)} />
              <strong>已验证匹配分</strong>
              <Typography.Text type="secondary">仅对有证据支持的要求计分</Typography.Text>
            </Card></Col>
            <Col xs={24} sm={16}><Descriptions column={1} bordered size="small" items={[
              { key: "status", label: "状态", children: <StatusTag status={report.status} /> },
              { key: "versions", label: "版本", children: `Profile v${report.profile_version_no} · 岗位 v${report.job_version_no}` },
              { key: "algorithm-version", label: "匹配算法", children: report.algorithm_version },
              { key: "match-time", label: "匹配时间", children: dayjs(report.created_at).format("YYYY-MM-DD HH:mm:ss") },
              { key: "coverage", label: "证据覆盖率", children: report.evidence_coverage == null ? "—" : `${report.evidence_coverage}%` },
              { key: "req-counts", label: "要求证据统计", children: `已评价 ${report.requirement_summary.evaluated_requirement_count} / ${report.requirement_summary.total_requirement_count} · 有证据支持 ${report.requirement_summary.supported_requirement_count} · 未找到证据 ${report.requirement_summary.not_found_count} · 无法判断 ${report.requirement_summary.unknown_count}` },
              { key: "semantic", label: "语义匹配", children: report.semantic_available ? "可用" : `不可用：${report.semantic_error_code || "未知"}` },
              { key: "trace", label: "追溯", children: <details style={{ overflowWrap: "anywhere" }}><summary>查看记录 ID</summary>
                匹配 {report.id}<br />候选人 {report.candidate_id}<br />简历 {report.resume_id}<br />
                Profile {report.resume_profile_id}<br />岗位版本 {report.job_version_id}
              </details> }
            ]} /></Col>
          </Row>
          <EvidenceOverview report={report} />
          <Typography.Title level={4}>各维度得分</Typography.Title>
          <Space wrap>{Object.entries(report.dimension_scores).map(([key, value]) => (
            <Tag key={key} color={value == null ? "default" : "blue"}>{dimensionLabels[key] || key}：{value == null ? "信息不足" : value}</Tag>
          ))}</Space>
          <Divider />
          <Typography.Title level={4}>逐项要求与证据</Typography.Title>
          <List dataSource={report.results} renderItem={(item) => <List.Item>
            <List.Item.Meta title={<Space><StatusTag status={item.status} /><span>{item.description}</span></Space>}
              description={<div>
                <div>规则分：{item.rule_score ?? "—"} · 语义分：{item.semantic_score ?? "—"} · 综合：{item.combined_score ?? "—"}</div>
                {item.evidences.length ? item.evidences.map((evidence) => (
                  <blockquote key={`${evidence.text_block_id}-${evidence.location}`}>
                    “{evidence.quote}” <Typography.Text type="secondary">— {evidence.location}</Typography.Text>
                  </blockquote>
                )) : <Typography.Text type="secondary">未找到证据不等于候选人不具备该能力。</Typography.Text>}
              </div>} />
          </List.Item>} />
          {report.explanation && <>
            <Divider />
            <Typography.Title level={4}>解释与人工核实</Typography.Title>
            <Descriptions column={1} bordered items={[
              { key: "strengths", label: "匹配优势", children: report.explanation.strengths.join("；") || "—" },
              { key: "gaps", label: "技能差距", children: report.explanation.skill_gaps.join("；") || "—" },
              { key: "projects", label: "相关项目", children: report.explanation.relevant_projects.join("；") || "—" },
              { key: "verify", label: "需要核实", children: report.explanation.verification_needed.join("；") || "—" }
            ]} />
          </>}
          <Divider />
          <Typography.Title level={4}>人工审核</Typography.Title>
          <Space direction="vertical" className="full-width">
            <Select className="full-width" placeholder="选择审核标记" value={reviewDecision} onChange={setReviewDecision} options={[
              { value: "CONFIRMED", label: "已核实" },
              { value: "NEEDS_CORRECTION", label: "需要修正" },
              { value: "FLAGGED", label: "已标记待进一步核实" }
            ]} />
            <Input.TextArea rows={3} maxLength={5000} showCount placeholder="审核备注（可选）" value={reviewNote} onChange={(event) => setReviewNote(event.target.value)} />
            <Button type="primary" disabled={!reviewDecision} loading={reviewSaving} onClick={() => void saveReview()}>保存审核记录</Button>
          </Space>
        </>}
      </Drawer>
    </div>
  );
}
