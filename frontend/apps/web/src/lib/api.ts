
export const clientId = crypto.randomUUID();

export class ApiError extends Error {
  status: number;
  override name: string;
  /** the error response body */
  data?: any;
  constructor(status: number, name: string, message: string, data?: any) {
    super(message);
    this.status = status;
    this.name = name;
    this.data = data;
  }
}

export async function api<T = any>(name: string, body: unknown = {}, init?: { signal?: AbortSignal }): Promise<T> {
  const res = await fetch(`/api/rpc/${name}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-lit-client-id': clientId },
    body: JSON.stringify(body ?? {}),
    credentials: 'same-origin',
    signal: init?.signal,
  });
  let json: any = {};
  try {
    json = await res.json();
  } catch {
    /* empty body */
  }
  if (!res.ok) throw new ApiError(res.status, json?.name ?? 'Error', json?.message ?? res.statusText, json);
  return json as T;
}

/** The server's per-file limit (backend `/api/upload`, 413 above it). */
export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;
export const UPLOAD_TOO_LARGE = '파일 하나의 최대 크기는 50MB입니다.';

/** `blockId`: the block the file goes into (Settings › Audit log "Uploaded {fileName} to {pageName}"). */
export async function uploadFile(file: File | Blob, name: string, spaceId?: string, blockId?: string): Promise<{ url: string; id: string; name: string; size: number; mime: string }> {
  // Checked here so every upload path says why, not "Failed to fetch": the server drops an over-limit body early.
  if (file.size > MAX_UPLOAD_BYTES) throw new ApiError(413, 'UploadError', UPLOAD_TOO_LARGE);
  const q = new URLSearchParams({ name, type: (file as File).type || 'application/octet-stream', ...(spaceId ? { spaceId } : {}), ...(blockId ? { blockId } : {}) });
  let res: Response;
  try {
    res = await fetch(`/api/upload?${q}`, { method: 'POST', body: file, credentials: 'same-origin' });
  } catch {
    throw new ApiError(0, 'UploadError', '업로드하지 못했습니다. 네트워크 연결을 확인하세요.');
  }
  const json = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, 'UploadError', res.status === 413 ? UPLOAD_TOO_LARGE : json?.message ?? '업로드 실패');
  return json;
}
