import React from 'react';
import { useLocation } from 'react-router-dom';
import { findNavItemByPath } from '../navigation/navConfig.js';
import { Icon3D } from './icons3d.jsx';

/**
 * The current page's sidebar icon, shown before the page title so a screen
 * always carries the same (multicolor 3D) icon as its menu item. Routes that
 * are not sidebar destinations fall back to `fallback` (or render nothing).
 */
export function PageTitleIcon({ fallback = null, size = 34 }) {
  const { pathname } = useLocation();
  const item = findNavItemByPath(pathname);
  const name = item?.icon || fallback;
  if (!name) return null;
  return (
    <span className="ntm-title-icon" aria-hidden="true">
      <Icon3D name={name} size={size} />
    </span>
  );
}
