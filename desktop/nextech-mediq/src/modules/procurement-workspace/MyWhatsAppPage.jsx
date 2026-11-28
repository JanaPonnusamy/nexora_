// The signed-in user's own WhatsApp: link by QR (once per user), send to any
// chat or group, and the send log. Same screen as the Stock Client's WhatsApp.
import React from 'react';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { StoreWhatsAppScreen, storeWhatsAppAvailable, useStoreWhatsAppOutbox } from './storeWhatsApp.jsx';

export function MyWhatsAppPage() {
  const { tenantId, storeId, user } = useAuth();
  const outbox = useStoreWhatsAppOutbox({ session: user, tenantId, storeId });
  if (!storeWhatsAppAvailable()) {
    return <p className="hint" style={{ padding: 16 }}>WhatsApp runs inside the desktop app only.</p>;
  }
  return <StoreWhatsAppScreen outbox={outbox} />;
}
