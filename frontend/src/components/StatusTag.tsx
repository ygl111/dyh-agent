import { Tag } from "antd";

const COLORS: Record<string, string> = {
  SUCCEEDED: "success",
  COMPLETED: "success",
  ACTIVE: "blue",
  PROCESSING: "processing",
  PENDING: "default",
  PARTIAL: "warning",
  NEEDS_REVIEW: "gold",
  OCR_REQUIRED: "orange",
  FAILED: "error",
  ARCHIVED: "default",
  MATCHED: "success",
  NOT_FOUND: "default",
  UNKNOWN: "gold"
};

export function StatusTag({ status }: { status: string }): JSX.Element {
  return <Tag color={COLORS[status] || "default"}>{status}</Tag>;
}
