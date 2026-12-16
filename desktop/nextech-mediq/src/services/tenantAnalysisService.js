// Tenant Analysis (super admin): one run = nil stock, dead & non-moving stock,
// rate difference and margin for every store of a tenant, as one PDF + one
// Excel built on the HO by the Nexora engine (/api/tenant-analysis).
import { apiDelete, apiGet, apiPost, apiPut } from '../api/client.js';
import { resolveApiBaseUrl } from './settingsStore.js';
import { getSession } from './sessionStore.js';
import { hoRoutingHeaders } from './hoRouting.js';

const enc = encodeURIComponent;

export function tenantAnalysisStatus(tenantId) {
  return apiGet(`/api/tenant-analysis/status?tenant_id=${enc(tenantId)}`, { timeoutMs: 60000 });
}

export function startTenantAnalysis(tenantId, waitForSync, sections, options) {
  return apiPost('/api/tenant-analysis/runs', {
    tenant_id: tenantId,
    wait_for_sync: Boolean(waitForSync),
    sections: sections && sections.length ? sections : null,
    options: options || null,
  });
}

export function tenantAnalysisProfiles(tenantId) {
  return apiGet(`/api/tenant-analysis/profiles?tenant_id=${enc(tenantId)}`);
}

export function saveTenantAnalysisProfile(tenantId, { name, scope, isDefault, profileId, body }) {
  return apiPost('/api/tenant-analysis/profiles', {
    tenant_id: tenantId, name, scope: scope || 'user', is_default: Boolean(isDefault), profile_id: profileId || null, body,
  });
}

export function deleteTenantAnalysisProfile(tenantId, profileId) {
  return apiDelete(`/api/tenant-analysis/profiles/${enc(profileId)}?tenant_id=${enc(tenantId)}`);
}

export function tenantAnalysisRun(runId) {
  return apiGet(`/api/tenant-analysis/runs/${enc(runId)}`);
}

export function saveTenantAnalysisSettings(tenantId, settings) {
  return apiPut(`/api/tenant-analysis/settings?tenant_id=${enc(tenantId)}`, settings);
}

// The report files are binary, so a raw fetch (apiGet only parses json/text).
export async function downloadTenantAnalysisFile(runId, kind) {
  const token = getSession()?.token || '';
  const base = String(resolveApiBaseUrl() || '').replace(/\/+$/, '');
  let response;
  try {
    response = await fetch(`${base}/api/tenant-analysis/runs/${enc(runId)}/file/${kind}`, {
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
  const name = /filename="?([^";]+)"?/i.exec(response.headers.get('content-disposition') || '')?.[1];
  return { blob: await response.blob(), name: name || `tenant-analysis.${kind}` };
}
