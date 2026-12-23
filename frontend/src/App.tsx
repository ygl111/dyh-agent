import { Navigate, Route, Routes } from "react-router-dom";
import { TOKEN_KEY } from "./api/client";
import { AppShell } from "./components/AppShell";
import { DashboardPage } from "./pages/DashboardPage";
import { JobsPage } from "./pages/JobsPage";
import { LoginPage } from "./pages/LoginPage";
import { MatchingPage } from "./pages/MatchingPage";
import { ModelStatusPage } from "./pages/ModelStatusPage";
import { ResumesPage } from "./pages/ResumesPage";
import { TasksPage } from "./pages/TasksPage";

function ProtectedLayout(): JSX.Element {
  return localStorage.getItem(TOKEN_KEY) ? <AppShell /> : <Navigate to="/login" replace />;
}

export default function App(): JSX.Element {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route element={<ProtectedLayout />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/resumes" element={<ResumesPage />} />
        <Route path="/jobs" element={<JobsPage />} />
        <Route path="/matching" element={<MatchingPage />} />
        <Route path="/tasks" element={<TasksPage />} />
        <Route path="/model-status" element={<ModelStatusPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
