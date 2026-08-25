const API_ROOT = new URL('./api/v1/', import.meta.url);
const APP_ROOT = new URL('./', import.meta.url);
const AUTH_ROOT = new URL('./auth/', import.meta.url);
const DEFAULT_TIMEOUT = 15_000;
let csrfToken = '';

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'request_failed', payload = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.payload = payload;
  }
}

function createUrl(path, query = {}, base = API_ROOT) {
  const url = new URL(String(path).replace(/^\/+/, ''), base);
  Object.entries(query).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '' && value !== 'all') {
      url.searchParams.set(key, String(value));
    }
  });
  return url;
}

async function parsePayload(response) {
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try { return await response.json(); } catch { return null; }
  }
  try { return await response.text(); } catch { return null; }
}

function errorMessage(payload, fallback) {
  if (typeof payload === 'string' && payload.trim()) return payload.trim();
  if (payload && typeof payload === 'object') {
    if (payload.error && typeof payload.error.message === 'string') return payload.error.message;
    if (typeof payload.message === 'string') return payload.message;
    if (typeof payload.detail === 'string') return payload.detail;
    if (payload.detail && typeof payload.detail.message === 'string') return payload.detail.message;
    if (Array.isArray(payload.detail) && payload.detail[0]?.msg) return payload.detail[0].msg;
  }
  return fallback;
}

async function request(path, { method = 'GET', query, body, timeout = DEFAULT_TIMEOUT, signal, base = API_ROOT } = {}) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort('timeout'), timeout);
  const relayAbort = () => controller.abort(signal?.reason || 'cancelled');
  signal?.addEventListener('abort', relayAbort, { once: true });

  try {
    const response = await fetch(createUrl(path, query, base), {
      method,
      credentials: 'same-origin',
      headers: {
        Accept: 'application/json',
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...(['GET', 'HEAD', 'OPTIONS'].includes(method) ? {} : { 'X-CSRF-Token': csrfToken }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
    const payload = await parsePayload(response);
    if (!response.ok) {
      const fallback = response.status === 409
        ? '这条预警刚刚被其他人更新，请刷新后重试。'
        : `数据请求失败（${response.status}）`;
      const code = payload?.error?.code || payload?.code || payload?.detail?.code || `http_${response.status}`;
      if (response.status === 401) window.location.assign(new URL('login', AUTH_ROOT).toString());
      throw new ApiError(errorMessage(payload, fallback), { status: response.status, code, payload });
    }
    return payload;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (controller.signal.aborted) {
      throw new ApiError(signal?.aborted ? '请求已取消' : '数据响应超时，请重试。', { code: 'timeout' });
    }
    throw new ApiError('无法连接数据服务，请检查网络后重试。', { code: 'network_error' });
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener('abort', relayAbort);
  }
}

function dashboardQuery(filters) {
  return {
    period: filters.period,
    project_group: filters.project,
    channel: filters.channel,
  };
}

export const api = {
  async me(options = {}) {
    const profile = await request('auth/me', { base: API_ROOT, ...options });
    csrfToken = profile.csrf_token || '';
    return profile;
  },

  loginUrl() {
    return new URL('login', AUTH_ROOT).toString();
  },

  async logout(options = {}) {
    const result = await request('logout', { method: 'POST', base: AUTH_ROOT, ...options });
    csrfToken = '';
    return result;
  },

  overview(filters, options = {}) {
    return request('dashboard/overview', { query: dashboardQuery(filters), ...options });
  },

  trend(filters, options = {}) {
    return request('dashboard/trend', { query: dashboardQuery(filters), ...options });
  },

  rankings(filters, options = {}) {
    return request('rankings', { query: dashboardQuery(filters), ...options });
  },

  alerts(filters, options = {}) {
    return request('alerts', {
      query: {
        page: filters.page || 1,
        page_size: filters.pageSize || 50,
        priority: filters.priority,
        project_group: filters.project,
        source_project_group: filters.project,
        channel: filters.channel,
      },
      ...options,
    });
  },

  alert(id, options = {}) {
    return request(`alerts/${encodeURIComponent(id)}`, options);
  },

  claimAlert(id, payload, options = {}) {
    return request(`alerts/${encodeURIComponent(id)}/claim`, { method: 'POST', body: payload, ...options });
  },

  updateAlertResult(id, payload, options = {}) {
    return request(`alerts/${encodeURIComponent(id)}/result`, { method: 'PATCH', body: payload, ...options });
  },

  health(options = {}) {
    return request('healthz', { base: APP_ROOT, ...options });
  },
};
