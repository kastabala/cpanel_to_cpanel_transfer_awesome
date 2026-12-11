export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

export const api = (() => {
  const meta = document.querySelector<HTMLMetaElement>('meta[name=csrf-token]')!;
  let refreshing: Promise<void> | null = null;
  async function send(path: string, method: string, body?: unknown) {
    const controller = method === 'GET' ? new AbortController() : null;
    const timeout = controller ? setTimeout(() => controller.abort(), 15000) : null;
    try {
      const response = await fetch(path, {method, cache: 'no-store', credentials: 'same-origin',
        signal: controller?.signal,
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': meta.content},
        body: body === undefined ? undefined : JSON.stringify(body)});
      const current = response.headers.get('X-CSRF-Token');
      if (current) meta.content = current;
      return {response, data: await response.json()};
    } finally { if (timeout) clearTimeout(timeout); }
  }
  return async function<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
    let result = await send(path, method, body);
    if (result.response.status === 403 && result.data.code === 'csrf_expired') {
      if (!refreshing) refreshing = send('/health', 'GET').then(value => {
        if (!value.response.ok || !value.response.headers.get('X-CSRF-Token')) throw new Error('Panel bağlantısı yenilenemedi.');
      }).finally(() => { refreshing = null; });
      await refreshing;
      result = await send(path, method, body);
    }
    if (!result.response.ok) throw new ApiError(result.response.status, typeof result.data.detail === 'string' ? result.data.detail : 'İşlem tamamlanamadı.');
    return result.data;
  };
})();

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}
