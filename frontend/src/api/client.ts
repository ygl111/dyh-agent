import axios, { AxiosError } from "axios";
import type { ApiErrorBody } from "../types/api";

export const TOKEN_KEY = "resumematch_access_token";

export const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "/api/v1",
  timeout: 30_000
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem(TOKEN_KEY);
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error: AxiosError<ApiErrorBody>) => {
    const isLogin = error.config?.url?.includes("/auth/login");
    if (error.response?.status === 401 && !isLogin) {
      localStorage.removeItem(TOKEN_KEY);
      if (window.location.pathname !== "/login") window.location.assign("/login");
    }
    return Promise.reject(error);
  }
);

export function errorMessage(error: unknown): string {
  if (axios.isAxiosError<ApiErrorBody>(error)) {
    const body = error.response?.data;
    const suffix = body?.request_id ? `（请求 ${body.request_id}）` : "";
    return `${body?.message || error.message || "请求失败"}${suffix}`;
  }
  return error instanceof Error ? error.message : "发生未知错误";
}

export function isFormValidationError(error: unknown): boolean {
  return Boolean(error && typeof error === "object" && "errorFields" in error);
}
