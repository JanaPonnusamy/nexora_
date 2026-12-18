import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import 'bootstrap/dist/css/bootstrap.min.css'
import 'bootstrap-icons/font/bootstrap-icons.css'
// Tokens first: shell.css and every page stylesheet read the --nx-* values.
import { initTheme } from './design-system/applyTheme'
import './styles/shell.css'
import './index.css'
import './design-system/styles.css'
import App from './App.tsx'
// Imported after the app graph so every native and reusable grid receives the
// same visual treatment, while feature styles can keep widths and behavior.
import './styles/data-tables.css'
import './styles/page-chrome.css'

// A phone (or any browser) that cached an older index.html asks for page chunks
// a newer build deleted, so in-app links do nothing while a freshly typed
// address works. Reload once to pick up the current build.
window.addEventListener('vite:preloadError', () => {
  try {
    if (sessionStorage.getItem('uninex.preloadReload')) return
    sessionStorage.setItem('uninex.preloadReload', '1')
  } catch {
    /* storage blocked: still reload once below */
  }
  window.location.reload()
})

// Paint the stored theme before the first render so the shell never flashes
// the wrong one.
initTheme()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
