// Per-user look (theme, custom themes, background, font, watermark) --
// /api/user-appearance. The server stores the snapshot as-is; ThemeContext
// normalises it on load.
import { apiGet, apiPost, apiPut } from '../api/client.js';

export function myAppearance() {
  return apiGet('/api/user-appearance/me');
}

export function saveMyAppearance(settings) {
  return apiPut('/api/user-appearance/me', { settings });
}

// Super admin only.
export function listUserAppearances() {
  return apiGet('/api/user-appearance');
}

export function setUserAppearance(userId, settings) {
  return apiPut(`/api/user-appearance/${encodeURIComponent(userId)}`, { settings });
}

export function copyUserAppearance(fromUserId, toUserIds) {
  return apiPost('/api/user-appearance/copy', { from_user_id: fromUserId, to_user_ids: toUserIds });
}
