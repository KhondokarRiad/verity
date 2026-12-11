import type { UploadResult } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: Record<string, unknown>,
  ) {
    super(message);
  }
}

export const API_BASE = "/api/v1";

/** A proxy between the browser and the API answered for it (502/503/504 without the API's own error body). */
const UNAVAILABLE = "The server is starting up or briefly unavailable. Please try again in a moment.";

function gatewayError(status: number): ApiError | null {
  return status === 502 || status === 503 || status === 504 ? new ApiError(status, "SERVER_UNAVAILABLE", UNAVAILABLE) : null;
}

type Init = Omit<RequestInit, "body"> & { json?: unknown; body?: BodyInit | null };

export async function api<T>(path: string, init: Init = {}): Promise<T> {
  const headers = new Headers(init.headers);
  let body = init.body;
  if (init.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(init.json);
  }
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...init, headers, body, credentials: "same-origin" });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Cannot reach the server. Check your connection and try again.");
  }
  if (res.status === 204) return undefined as T;
  const type = res.headers.get("content-type") ?? "";
  const data = type.includes("application/json") ? await res.json().catch(() => null) : await res.text();
  if (!res.ok) {
    const apiErr = data && typeof data === "object" && "error" in data ? (data as { error: Record<string, unknown> }).error : null;
    if (!apiErr) {
      const gw = gatewayError(res.status);
      if (gw) throw gw;
    }
    const err = apiErr ?? {};
    throw new ApiError(
      res.status,
      String(err.code ?? "HTTP_ERROR"),
      String(err.message ?? (res.statusText || "Request failed")),
      (err.details as Record<string, unknown>) ?? undefined,
    );
  }
  return data as T;
}

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** Upload with progress reporting (fetch cannot report upload progress). */
export function uploadFiles(files: File[], onProgress: (fraction: number) => void): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    for (const f of files) form.append("files", f, f.name);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}/documents`);
    xhr.withCredentials = true;
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      const data = xhr.response;
      if (xhr.status >= 200 && xhr.status < 300) resolve(data as UploadResult);
      else {
        const err = data?.error;
        const gw = err ? null : gatewayError(xhr.status);
        if (gw) reject(gw);
        else if (!err && xhr.status === 413)
          reject(new ApiError(413, "REQUEST_TOO_LARGE", "This upload is too large for the server. Try fewer or smaller files."));
        else reject(new ApiError(xhr.status, err?.code ?? "HTTP_ERROR", err?.message ?? "Upload failed", err?.details));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "NETWORK_ERROR", "Upload failed: the server could not be reached."));
    xhr.send(form);
  });
}
