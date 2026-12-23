import { LockOutlined, MailOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Form, Input, Typography } from "antd";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, errorMessage, TOKEN_KEY } from "../api/client";
import type { LoginResponse } from "../types/api";
import { showcase } from "../showcase";

export function LoginPage(): JSX.Element {
  const navigate = useNavigate();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(false);

  const submit = async (values: { email: string; password: string }) => {
    setError(undefined);
    setLoading(true);
    try {
      const { data } = await api.post<LoginResponse>("/auth/login", values);
      localStorage.setItem(TOKEN_KEY, data.access_token);
      navigate("/", { replace: true });
    } catch (value) {
      setError(errorMessage(value));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-page">
      <Card className="login-card" bordered={false}>
        <div className="login-brand">RM</div>
        <Typography.Title level={2}>ResumeMatch</Typography.Title>
        <Typography.Paragraph type="secondary">{showcase ? "本机演示环境 · 仅使用合成样本" : "企业招聘智能简历与岗位匹配平台"}</Typography.Paragraph>
        {error && <Alert type="error" showIcon message={error} className="block-gap" />}
        <Form layout="vertical" onFinish={submit} requiredMark={false}>
          <Form.Item name="email" label="招聘人员邮箱" rules={[{ required: true }, { type: "email" }]}>
            <Input size="large" prefix={<MailOutlined />} autoComplete="email" />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true }]}>
            <Input.Password size="large" prefix={<LockOutlined />} autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" size="large" block loading={loading}>登录</Button>
        </Form>
      </Card>
    </div>
  );
}
