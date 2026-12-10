const panelApi = (() => {
  const meta = document.querySelector('meta[name=csrf-token]');
  let refreshing;
  async function send(path, method, body) {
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
  return async function(path, method = 'GET', body) {
    let result = await send(path, method, body);
    if (result.response.status === 403 && result.data.code === 'csrf_expired') {
      if (!refreshing) refreshing = send('/health', 'GET').then(value => {
        if (!value.response.ok || !value.response.headers.get('X-CSRF-Token')) throw new Error('Panel bağlantısı yenilenemedi.');
      }).finally(() => { refreshing = null; });
      await refreshing;
      result = await send(path, method, body);
    }
    if (!result.response.ok) throw new Error(typeof result.data.detail === 'string' ? result.data.detail : 'İşlem tamamlanamadı.');
    return result.data;
  };
})();
