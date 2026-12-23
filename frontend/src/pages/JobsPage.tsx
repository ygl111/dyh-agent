import { DeleteOutlined, EditOutlined, HistoryOutlined, PlusOutlined, RobotOutlined } from "@ant-design/icons";
import {
  Alert, Button, Card, Drawer, Empty, Form, Input, InputNumber, List, Modal,
  Popconfirm, Space, Table, Tag, Typography, message
} from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, isFormValidationError } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { showcase } from "../showcase";
import { StatusTag } from "../components/StatusTag";
import type { JobDetail, JobItem, JobListResponse, JobRequirementsInput, JobVersion } from "../types/api";

interface JobFormValues {
  title: string;
  description: string;
  responsibilities?: string;
  must_have_skills?: string;
  preferred_skills?: string;
  min_relevant_experience_years?: number | null;
  project_requirements?: string;
  other_conditions?: string;
}

const lines = (value?: string) => (value || "").split(/[\n,，]/).map((item) => item.trim()).filter(Boolean);

function payload(values: JobFormValues, source: "MANUAL" | "LLM_CONFIRMED") {
  return {
    title: values.title,
    description: values.description,
    responsibilities: lines(values.responsibilities),
    requirements: {
      must_have_skills: lines(values.must_have_skills),
      preferred_skills: lines(values.preferred_skills),
      min_relevant_experience_years: values.min_relevant_experience_years ?? null,
      project_requirements: lines(values.project_requirements),
      other_conditions: lines(values.other_conditions)
    },
    source
  };
}

export function JobsPage(): JSX.Element {
  const [form] = Form.useForm<JobFormValues>();
  const [items, setItems] = useState<JobItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<JobDetail>();
  const [saving, setSaving] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [aiDraft, setAiDraft] = useState(false);
  const [versions, setVersions] = useState<JobVersion[]>();
  const [messageApi, contextHolder] = message.useMessage();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get<JobListResponse>("/jobs", { params: { limit: 100 } });
      setItems(data.items);
      setError(undefined);
    } catch (value) { setError(errorMessage(value)); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const createNew = () => {
    setEditing(undefined);
    setAiDraft(false);
    form.resetFields();
    setOpen(true);
  };

  const edit = async (id: string) => {
    try {
      const { data } = await api.get<JobDetail>(`/jobs/${id}`);
      setEditing(data);
      const requirements = data.current_version.requirements;
      form.setFieldsValue({
        title: data.current_version.title,
        description: data.current_version.description,
        responsibilities: data.current_version.responsibilities.join("\n"),
        must_have_skills: requirements.filter((x) => x.requirement_type === "MUST_SKILL").map((x) => x.canonical_skill || x.description).join(", "),
        preferred_skills: requirements.filter((x) => x.requirement_type === "PREFERRED_SKILL").map((x) => x.canonical_skill || x.description).join(", "),
        min_relevant_experience_years: requirements.find((x) => x.requirement_type === "WORK_EXPERIENCE")?.min_years,
        project_requirements: requirements.filter((x) => x.requirement_type === "PROJECT").map((x) => x.description).join("\n"),
        other_conditions: requirements.filter((x) => x.requirement_type === "OTHER").map((x) => x.description).join("\n")
      });
      setAiDraft(data.current_version.source === "LLM_CONFIRMED");
      setOpen(true);
    } catch (value) { messageApi.error(errorMessage(value)); }
  };

  const extract = async () => {
    try {
      const values = await form.validateFields(["title", "description"]);
      setExtracting(true);
      const { data } = await api.post<{
        requirements: JobRequirementsInput;
        responsibilities: string[];
      }>("/jobs/actions/extract-requirements", {
        title: values.title, description: values.description
      });
      form.setFieldsValue({
        responsibilities: data.responsibilities.join("\n"),
        must_have_skills: data.requirements.must_have_skills.join(", "),
        preferred_skills: data.requirements.preferred_skills.join(", "),
        min_relevant_experience_years: data.requirements.min_relevant_experience_years,
        project_requirements: data.requirements.project_requirements.join("\n"),
        other_conditions: data.requirements.other_conditions.join("\n")
      });
      setAiDraft(true);
      messageApi.info("AI 已生成草稿，请核实并修改后保存确认");
    } catch (value) {
      if (!isFormValidationError(value)) messageApi.error(errorMessage(value));
    }
    finally { setExtracting(false); }
  };

  const save = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);
      if (editing) await api.put(`/jobs/${editing.id}`, payload(values, aiDraft ? "LLM_CONFIRMED" : "MANUAL"));
      else await api.post("/jobs", payload(values, aiDraft ? "LLM_CONFIRMED" : "MANUAL"));
      messageApi.success(editing ? "新岗位版本已保存" : "岗位已创建");
      setOpen(false);
      await load();
    } catch (value) {
      if (!isFormValidationError(value)) messageApi.error(errorMessage(value));
    } finally { setSaving(false); }
  };

  const showVersions = async (id: string) => {
    try {
      const { data } = await api.get<JobVersion[]>(`/jobs/${id}/versions`);
      setVersions(data);
    } catch (value) { messageApi.error(errorMessage(value)); }
  };

  const remove = async (id: string) => {
    try { await api.delete(`/jobs/${id}`); messageApi.success("岗位已归档"); await load(); }
    catch (value) { messageApi.error(errorMessage(value)); }
  };

  return (
    <div>
      {contextHolder}
      <PageHeader title="岗位管理" description="每次编辑生成不可变新版本，历史匹配依据不会被覆盖。"
        actions={<Button type="primary" icon={<PlusOutlined />} onClick={createNew}>创建岗位</Button>} />
      {error && <Alert type="error" showIcon message={error} className="block-gap" />}
      <Card className="block-gap">
        <Table rowKey="id" loading={loading} dataSource={items} locale={{ emptyText: <Empty description="暂无岗位" /> }} columns={[
          { title: "岗位", dataIndex: "title" },
          { title: "状态", dataIndex: "status", render: (value: string) => <StatusTag status={value} /> },
          { title: "当前版本", dataIndex: "current_version_no", render: (value: number) => `v${value}` },
          { title: "更新时间", dataIndex: "updated_at", render: (value: string) => dayjs(value).format("YYYY-MM-DD HH:mm") },
          { title: "操作", render: (_: unknown, row: JobItem) => <Space>
            <Button size="small" icon={<EditOutlined />} onClick={() => void edit(row.id)}>编辑</Button>
            <Button size="small" icon={<HistoryOutlined />} onClick={() => void showVersions(row.id)}>版本</Button>
            <Popconfirm title="归档该岗位？" onConfirm={() => void remove(row.id)}>
              <Button size="small" danger icon={<DeleteOutlined />}>归档</Button>
            </Popconfirm>
          </Space> }
        ]} />
      </Card>
      <Modal width={760} title={editing ? `编辑岗位 · 新建 v${editing.current_version.version_no + 1}` : "创建岗位"}
        open={open} onCancel={() => setOpen(false)} onOk={() => void save()} confirmLoading={saving}
        okText="确认并保存" destroyOnClose>
        {aiDraft && <Alert type="warning" showIcon message="当前字段包含 AI 提取草稿，保存前必须人工核实。" className="block-gap" />}
        <Form form={form} layout="vertical" preserve={false}>
          <Form.Item name="title" label="岗位名称" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="description" label="岗位描述" rules={[{ required: true }]}><Input.TextArea rows={5} /></Form.Item>
          {!showcase && <Button icon={<RobotOutlined />} loading={extracting} onClick={() => void extract()} className="block-gap">AI 提取岗位要求</Button>}
          <Form.Item name="responsibilities" label="岗位职责（每行一项）"><Input.TextArea rows={3} /></Form.Item>
          <Form.Item name="must_have_skills" label="必备技能（逗号分隔）"><Input /></Form.Item>
          <Form.Item name="preferred_skills" label="优先技能（逗号分隔）"><Input /></Form.Item>
          <Form.Item name="min_relevant_experience_years" label="最低相关经验年限"><InputNumber min={0} max={60} /></Form.Item>
          <Form.Item name="project_requirements" label="相关项目要求（每行一项）"><Input.TextArea rows={3} /></Form.Item>
          <Form.Item name="other_conditions" label="其他合法岗位条件（每行一项）"><Input.TextArea rows={3} /></Form.Item>
        </Form>
      </Modal>
      <Drawer width={720} open={Boolean(versions)} onClose={() => setVersions(undefined)} title="岗位版本历史">
        <List dataSource={versions || []} locale={{ emptyText: "暂无版本" }} renderItem={(version) => (
          <List.Item>
            <List.Item.Meta title={<Space>v{version.version_no} <Tag>{version.source}</Tag></Space>}
              description={<div>
                <Typography.Text strong>{version.title}</Typography.Text>
                <Typography.Paragraph>{version.description}</Typography.Paragraph>
                <Typography.Text type="secondary">{dayjs(version.created_at).format("YYYY-MM-DD HH:mm")} · {version.requirements.length} 项要求</Typography.Text>
              </div>} />
          </List.Item>
        )} />
      </Drawer>
    </div>
  );
}
