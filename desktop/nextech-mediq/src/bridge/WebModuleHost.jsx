import React, { Suspense, lazy, useMemo } from 'react';
import { RoleContext } from '@web/contexts/RoleContext';
import { resolveAccess } from '@web/types/access';
import { WebAuthBridge } from './webAuthContext.jsx';
import { loadWebPage } from './webPages.js';
import { LoadingState } from '../components/states/LoadingState.jsx';
import { ErrorState } from '../components/states/ErrorState.jsx';
import './webHost.css';

// Hosted web screens call useAccess(), which needs the web app's RoleContext.
// MediQ already gates every route through navigation/access.js, so the host
// supplies the same "no role picked" (permissive) value the web app uses
// before a role is chosen, without the web app's role/matrix network calls.
const HOST_ROLE_VALUE = (() => {
  const access = resolveAccess(null, null);
  return {
    roles: [],
    currentRoleId: null,
    currentRole: null,
    setRoleId: () => {},
    access,
    can: () => true,
    landingPath: access.landing,
    ready: true,
  };
})();

export function WebModuleHost({ pageId }) {
  const load = loadWebPage(pageId);
  const Page = useMemo(() => (load ? lazy(load) : null), [load]);

  if (!Page) {
    return <ErrorState title="Screen missing" message={`No web page is registered for ${pageId}.`} />;
  }

  return (
    <WebAuthBridge>
      <RoleContext.Provider value={HOST_ROLE_VALUE}>
        <div className="ntm-web-host">
          <Suspense fallback={<LoadingState label="Loading screen" />}>
            <Page />
          </Suspense>
        </div>
      </RoleContext.Provider>
    </WebAuthBridge>
  );
}
