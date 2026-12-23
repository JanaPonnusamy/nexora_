// Review Reports (super admin): the tenant review pack and its reports (compare,
// all-stores stock review, suppliers, buying, expiry, deep analysis, salesman,
// RG Life), built on the HO by /api/review-reports. One run takes 30-40 minutes.
import { apiGet, apiPost } from '../api/client.js';
import { resolveApiBaseUrl } from './settingsStore.js';
import { getSession } from './sessionStore.js';
import { hoRoutingHeaders } from './hoRouting.js';

const enc = encodeURIComponent;

export function reviewReportsStatus(tenantId) {
  return apiGet(`/api/review-reports/status?tenant_id=${enc(tenantId)}`, { timeoutMs: 60000 });
}

export function startReviewReports(tenantId, params) {
  return apiPost('/api/review-reports/runs', { tenant_id: tenantId, ...params });
}

export function reviewReportsRun(tenantId, runId) {
  return apiGet(`/api/review-reports/runs/${enc(runId)}?tenant_id=${enc(tenantId)}`);
}

// The files are binary, so a raw fetch (apiGet only parses json/text).
async function download(path, fallbackName) {
  const token = getSession()?.token || '';
  const base = String(resolveApiBaseUrl() || '').replace(/\/+$/, '');
  let response;
  try {
    response = await fetch(`${base}${path}`, {
      headers: { ...hoRoutingHeaders(), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    });
  } catch {
    throw new Error('Unable to reach the server. Check that the API is running.');
  }
  if (!response.ok) {
    let detail = response.statusText || 'Download failed';
    try {
      detail = (await response.json())?.detail || detail;
    } catch {
      /* no JSON body */
    }
    throw new Error(detail);
  }
  const name = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(response.headers.get('content-disposition') || '')?.[1];
  return { blob: await response.blob(), name: name ? decodeURIComponent(name) : fallbackName };
}

export function downloadReviewFile(tenantId, runId, name) {
  return download(`/api/review-reports/runs/${enc(runId)}/file?tenant_id=${enc(tenantId)}&name=${enc(name)}`, name);
}

export function downloadReviewZip(tenantId, runId) {
  return download(`/api/review-reports/runs/${enc(runId)}/zip?tenant_id=${enc(tenantId)}`, `Review reports ${runId}.zip`);
}
