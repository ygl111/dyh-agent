import { DeleteOutlined, DownloadOutlined, EditOutlined, EyeOutlined, InboxOutlined, ReloadOutlined, SearchOutlined, UploadOutlined } from "@ant-design/icons";
import {
  Alert, Button, Card, Collapse, Descriptions, Divider, Drawer, Empty, Form, Input, List, Modal,
  Popconfirm, Progress, Space, Table, Tag, Typography, Upload, message
} from "antd";
import type { UploadFile } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, isFormValidationError } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { showcase } from "../showcase";
import { StatusTag } from "../components/StatusTag";
import { usePolling } from "../hooks/usePolling";
import type { ResumeListItem, ResumeListResponse } from "../types/api";

interface ProfileEvidence { location: string; quote: string; }
interface ProfileEntry { evidence?: ProfileEvidence[]; [key: string]: unknown; }
interface ProfileData {
  basic_information?: Record<string, { value?: string | null; evidence?: ProfileEvidence[] }>;
  education?: ProfileEntry[];
  work_experience?: ProfileEntry[];
  projects?: ProfileEntry[];
  skills?: ProfileEntry[];
  certificates?: ProfileEntry[];
}

interface ResumeDetail extends ResumeListItem {
  quality_flags: Record<string, unknown>;
  page_count?: number | null;
  text_char_count?: number | null;
  profile?: ProfileData | null;
  profile_version?: number | null;
}

const FIELD_LABELS: Record<string, string> = {
  school: "学校", major: "专业", degree: "学历", start_date: "开始", end_date: "结束",
  company: "公司", title: "职位", description: "描述", name: "名称", tech_stack: "技术栈",
  responsibilities: "个人职责", proficiency: "熟练程度", obtained_at: "获取时间"
};

function EvidenceTags({ items = [] }: { items?: ProfileEvidence[] }): JSX.Element {
  return items.length ? <Space wrap>{items.map((item, index) => (
    <Tag key={`${item.location}-${index}`} title={item.quote}>{item.location} · {item.quote}</Tag>
  ))}</Space> : <Typography.Text type="secondary">无原文证据</Typography.Text>;
}

function ProfileList({ title, items = [] }: { title: string; items?: ProfileEntry[] }): JSX.Element {
  return <>
    <Typography.Title level={5}>{title}</Typography.Title>
    {items.length ? <List bordered size="small" dataSource={items} renderItem={(item) => (
      <List.Item>
        <Space direction="vertical" className="full-width">
          <Descriptions size="small" column={2} items={Object.entries(item)
            .filter(([key, value]) => key !== "evidence" && value !== null && value !== "" && (!Array.isArray(value) || value.length))
            .map(([key, value]) => ({
              key,
              label: FIELD_LABELS[key] || key,
              children: Array.isArray(value) ? value.join("、") : String(value)
            }))} />
          <EvidenceTags items={item.evidence} />
        </Space>
      </List.Item>
    )} /> : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={`暂无${title}`} />}
  </>;
}

export function ResumesPage(): JSX.Element {
  const [items, setItems] = useState<ResumeListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [detail, setDetail] = useState<ResumeDetail>();
  const [detailLoading, setDetailLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [correctionOpen, setCorrectionOpen] = useState(false);
  const [correctionForm] = Form.useForm<{ field_path: string; new_value: string; reason: string }>();
  const [messageApi, contextHolder] = message.useMessage();

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const { data } = await api.get<ResumeListResponse>("/resumes", { params: { limit: 100 } });
      setItems(data.items);
      setError(undefined);
    } catch (value) {
      setError(errorMessage(value));
    } finally {
      if (!quiet) setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  usePolling(() => {
    if (items.some((item) => ["PENDING", "PROCESSING"].includes(item.status))) void load(true);
  }, 5000);

  const upload = async () => {
    if (!files.length) return;
    const form = new FormData();
    files.forEach((entry) => entry.originFileObj && form.append(
      files.length === 1 ? "file" : "files", entry.originFileObj
    ));
    setUploading(true);
    setProgress(0);
    try {
      await api.post(files.length === 1 ? "/resumes/upload" : "/resumes/batch-upload", form, {
        timeout: 120_000,
        onUploadProgress: (event) => setProgress(
          event.total ? Math.round((event.loaded / event.total) * 100) : 0
        )
      });
      messageApi.success(files.length === 1 ? "简历已提交处理" : "批量简历已提交处理");
      setFiles([]);
      await load();
    } catch (value) {
      setError(errorMessage(value));
    } finally {
      setUploading(false);
    }
  };

  const showDetail = async (id: string) => {
    setDetailLoading(true);
    try {
      const { data } = await api.get<ResumeDetail>(`/resumes/${id}`);
      setDetail(data);
    } catch (value) {
      messageApi.error(errorMessage(value));
    } finally {
      setDetailLoading(false);
    }
  };

  const reprocess = async (id: string) => {
    try {
      await api.post(`/resumes/${id}/reprocess`);
      messageApi.success("已创建新的处理任务");
      await load();
    } catch (value) { messageApi.error(errorMessage(value)); }
  };

  const remove = async (id: string) => {
    try {
      await api.delete(`/resumes/${id}`);
      messageApi.success("简历及派生数据已删除");
      await load();
    } catch (value) { messageApi.error(errorMessage(value)); }
  };

  const openOriginal = async (record: ResumeDetail) => {
    try {
      const { data } = await api.get<Blob>(`/resumes/${record.id}/file`, { responseType: "blob" });
      const url = URL.createObjectURL(data);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.target = "_blank";
      anchor.rel = "noopener";
      if (record.media_type !== "application/pdf") anchor.download = record.filename;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (value) { messageApi.error(errorMessage(value)); }
  };

  const correct = async () => {
    if (!detail) return;
    try {
      const values = await correctionForm.validateFields();
      let newValue: unknown = values.new_value;
      try { newValue = JSON.parse(values.new_value); } catch { /* plain string is valid */ }
      await api.post(`/resumes/${detail.id}/corrections`, {
        field_path: values.field_path,
        new_value: newValue,
        reason: values.reason
      });
      messageApi.success("人工修正已保存为新的资料版本");
      setCorrectionOpen(false);
      correctionForm.resetFields();
      await showDetail(detail.id);
    } catch (value) {
      if (!isFormValidationError(value)) messageApi.error(errorMessage(value));
    }
  };

  const visibleItems = items.filter((item) => item.filename.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));

  return (
    <div>
      {contextHolder}
      <PageHeader title="简历管理" description={showcase ? "打开详情查看 PDF 页码、DOCX 表格位置和结构化证据。演示站不接收新简历。" : "上传 PDF 或 DOCX，查看原文件、解析位置与结构化证据。"} />
      {error && <Alert type="error" showIcon closable onClose={() => setError(undefined)} message={error} className="block-gap" />}
      {!showcase && <Card title="上传简历" className="block-gap">
        <Upload.Dragger
          multiple
          accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          beforeUpload={() => false}
          fileList={files}
          onChange={({ fileList }) => setFiles(fileList)}
        >
          <p className="ant-upload-drag-icon"><InboxOutlined /></p>
          <p>拖放简历到此处，或点击选择文件</p>
          <p className="ant-upload-hint">仅支持 PDF、DOCX；大小限制由后端统一校验。</p>
        </Upload.Dragger>
        {uploading && <Progress percent={progress} className="block-gap" />}
        <Button className="block-gap" type="primary" icon={<UploadOutlined />} disabled={!files.length}
                loading={uploading} onClick={() => void upload()}>
          {files.length > 1 ? `批量上传 ${files.length} 份` : "上传并解析"}
        </Button>
      </Card>}
      <Card title="简历列表" className="block-gap">
        <Input allowClear prefix={<SearchOutlined />} placeholder="按文件名搜索当前列表" value={query}
          onChange={(event) => setQuery(event.target.value)} className="table-search" />
        <Table<ResumeListItem> rowKey="id" loading={loading} dataSource={visibleItems} locale={{ emptyText: <Empty description="暂无简历" /> }}
          columns={[
            { title: "文件名", dataIndex: "filename", ellipsis: true },
            { title: "状态", dataIndex: "status", render: (value: string) => <StatusTag status={value} /> },
            { title: "大小", dataIndex: "size_bytes", render: (value: number) => `${(value / 1024).toFixed(1)} KB` },
            { title: "扫描疑似", dataIndex: "scan_suspected", render: (value: boolean) => value ? "是" : "否" },
            { title: "失败原因", dataIndex: "error_detail", ellipsis: true, render: (value: string | null | undefined, row: ResumeListItem) => value || row.error_code || "—" },
            { title: "上传时间", dataIndex: "created_at", render: (value: string) => dayjs(value).format("YYYY-MM-DD HH:mm") },
            { title: "操作", key: "actions", render: (_: unknown, row: ResumeListItem) => (
              <Space>
                <Button size="small" icon={<EyeOutlined />} loading={detailLoading} onClick={() => void showDetail(row.id)}>详情</Button>
                {!showcase && <Button size="small" icon={<ReloadOutlined />} onClick={() => void reprocess(row.id)}>重试</Button>}
                {!showcase && <Popconfirm title="删除简历及全部派生数据？" onConfirm={() => void remove(row.id)}>
                  <Button size="small" danger icon={<DeleteOutlined />}>删除</Button>
                </Popconfirm>}
              </Space>
            )}
          ]} />
      </Card>
      <Drawer width={760} open={Boolean(detail)} onClose={() => setDetail(undefined)} title={detail?.filename}>
        {detail && <>
          <Descriptions column={2} bordered size="small" items={[
            { key: "status", label: "状态", children: <StatusTag status={detail.status} /> },
            { key: "version", label: "Profile 版本", children: detail.profile_version ?? "—" },
            { key: "pages", label: "页数", children: detail.page_count ?? "—" },
            { key: "chars", label: "文本字符", children: detail.text_char_count ?? "—" }
          ]} />
          <Typography.Title level={4} className="block-gap">结构化资料与原文证据</Typography.Title>
          <Space className="block-gap">
            <Button icon={<DownloadOutlined />} onClick={() => void openOriginal(detail)}>
              {detail.media_type === "application/pdf" ? "预览原始 PDF" : "下载原始 DOCX"}
            </Button>
            <Button icon={<EditOutlined />} disabled={!detail.profile} onClick={() => setCorrectionOpen(true)}>人工修正字段</Button>
          </Space>
          {detail.profile ? <>
            <Typography.Title level={5}>基本信息</Typography.Title>
            <Descriptions bordered size="small" column={1} items={Object.entries(detail.profile.basic_information || {}).map(([key, field]) => ({
              key,
              label: ({ name: "姓名", email: "邮箱", phone: "电话" } as Record<string, string>)[key] || key,
              children: <Space direction="vertical"><span>{field.value || "未知"}</span><EvidenceTags items={field.evidence} /></Space>
            }))} />
            <Divider />
            <ProfileList title="教育经历" items={detail.profile.education} />
            <ProfileList title="工作经历" items={detail.profile.work_experience} />
            <ProfileList title="项目经历" items={detail.profile.projects} />
            <ProfileList title="专业技能" items={detail.profile.skills} />
            <ProfileList title="证书信息" items={detail.profile.certificates} />
            <Collapse className="block-gap" items={[{
              key: "json", label: "查看结构化 JSON（用于精确修正字段路径）",
              children: <pre className="json-view">{JSON.stringify(detail.profile, null, 2)}</pre>
            }]} />
          </> : <Empty description="尚无可用结构化资料" />}
        </>}
      </Drawer>
      <Modal title="人工修正结构化字段" open={correctionOpen} onCancel={() => setCorrectionOpen(false)}
        onOk={() => void correct()} okText="校验证据并保存">
        <Alert type="info" showIcon message="字段路径使用 JSON Pointer；新值必须继续满足 Schema 和原文证据校验。" className="block-gap" />
        <Form form={correctionForm} layout="vertical">
          <Form.Item name="field_path" label="字段路径" rules={[{ required: true }]}>
            <Input placeholder="例如 /basic_information/name/value" />
          </Form.Item>
          <Form.Item name="new_value" label="新值（字符串或 JSON）" rules={[{ required: true }]}><Input.TextArea rows={4} /></Form.Item>
          <Form.Item name="reason" label="修正原因" rules={[{ required: true }]}><Input.TextArea rows={3} /></Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
