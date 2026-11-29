import type { ReactNode } from "react";
import { ApiError } from "../services/api";

export function Loading({ what = "data" }: { what?: string }) {
  return <div className="state" role="status">Loading {what}…</div>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="state">
      <strong>{title}</strong>
      {children}
    </div>
  );
}

export function ErrorState({ error }: { error: unknown }) {
  const message = error instanceof ApiError ? error.message : "The backend could not be reached. Check that it is running.";
  return <div className="state error" role="alert">{message}</div>;
}

/** Renders loading / error / empty / content for a query result. */
export function Q<T>({ q, empty, children, what }: {
  q: { isLoading: boolean; error: unknown; data: T | undefined };
  empty?: (d: T) => boolean;
  children: (d: T) => ReactNode;
  what?: string;
  emptyText?: ReactNode;
}) {
  if (q.isLoading) return <Loading what={what} />;
  if (q.error) return <ErrorState error={q.error} />;
  if (q.data === undefined || (empty && empty(q.data))) return <Empty title={`No ${what ?? "data"} yet`} />;
  return <>{children(q.data)}</>;
}
