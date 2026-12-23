import {
  ApartmentOutlined,
  DashboardOutlined,
  FileSearchOutlined,
  LogoutOutlined,
  ProfileOutlined,
  RobotOutlined,
  UnorderedListOutlined
} from "@ant-design/icons";
import { Alert, Avatar, Button, Layout, Menu, Result, Space, Spin, Typography } from "antd";
import { useEffect, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { api, errorMessage, TOKEN_KEY } from "../api/client";
import type { CurrentUser } from "../types/api";
import { showcase } from "../showcase";

const items = [
  { key: "/", icon: <DashboardOutlined />, label: "工作台" },
  { key: "/resumes", icon: <ProfileOutlined />, label: "简历管理" },
  { key: "/jobs", icon: <ApartmentOutlined />, label: "岗位管理" },
  { key: "/matching", icon: <FileSearchOutlined />, label: "岗位匹配" },
  { key: "/tasks", icon: <UnorderedListOutlined />, label: "批量任务" },
  { key: "/model-status", icon: <RobotOutlined />, label: "模型服务" }
];

export function AppShell(): JSX.Element {
  const navigate = useNavigate();
  const location = useLocation();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();

  useEffect(() => {
    api.get<CurrentUser>("/auth/me")
      .then(({ data }) => setUser(data))
      .catch((value) => setError(errorMessage(value)))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="screen-center"><Spin size="large" /></div>;
  if (error || !user) return <div className="screen-center">
    <Result status="error" title="无法加载当前用户"
      subTitle={<Alert type="error" showIcon message={error || "当前用户信息不可用"} />}
      extra={<Button onClick={() => window.location.reload()}>重试</Button>} />
  </div>;

  return (
    <Layout className="app-layout">
      <Layout.Sider width={232} theme="dark" className="app-sider">
        <div className="brand"><span>RM</span><strong>ResumeMatch</strong></div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[location.pathname === "/" ? "/" : `/${location.pathname.split("/")[1]}`]}
          items={items}
          onClick={({ key }) => navigate(key)}
        />
      </Layout.Sider>
      <Layout>
        <Layout.Header className="topbar">
          <Space size="middle">
            <Avatar>{user.display_name.slice(0, 1).toUpperCase()}</Avatar>
            <div className="user-copy">
              <Typography.Text strong>{user.display_name}</Typography.Text>
              <Typography.Text type="secondary">{user.organization_name}</Typography.Text>
            </div>
            <Button
              type="text"
              icon={<LogoutOutlined />}
              onClick={() => {
                localStorage.removeItem(TOKEN_KEY);
                navigate("/login", { replace: true });
              }}
            >退出</Button>
          </Space>
        </Layout.Header>
        <Layout.Content className="app-content">
          {showcase && <Alert type="info" showIcon style={{ marginBottom: 18 }}
            action={<Button size="small" href="/phase8b.html" target="_blank" rel="noopener noreferrer">查看单份真实调用报告</Button>}
            message="本机演示 · 合成简历由本地模板生成，匹配使用实际规则引擎。外部模型与语义推理已关闭。" />}
          <Outlet />
        </Layout.Content>
      </Layout>
    </Layout>
  );
}
