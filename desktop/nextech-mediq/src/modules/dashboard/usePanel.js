import { useCallback, useEffect, useRef, useState } from 'react';

// Runs one dashboard loader and reports { status, data, error, reload }.
// A change of `deps` reloads; unmounting aborts the request. A 403 is reported
// as status "forbidden" so the panel can say it is not available for the role.
export function usePanel(loader, deps, { enabled = true } = {}) {
  const [state, setState] = useState({ status: enabled ? 'loading' : 'idle', data: null, error: null });
  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    if (!enabled) {
      setState({ status: 'idle', data: null, error: null });
      return undefined;
    }
    const controller = new AbortController();
    setState((prev) => ({ status: 'loading', data: prev.data, error: null }));
    Promise.resolve(loaderRef.current({ signal: controller.signal, force: nonce > 0 }))
      .then((data) => {
        if (!controller.signal.aborted) setState({ status: 'ready', data, error: null });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        const status = error?.status === 403 ? 'forbidden' : 'error';
        setState({ status, data: null, error: error?.message || 'Could not load' });
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, nonce, ...deps]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return { ...state, reload };
}
