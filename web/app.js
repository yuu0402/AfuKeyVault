'use strict';
// Everything is built with textContent; nothing from the vault is ever parsed as HTML. A secret is held only for
// the moment it is copied or shown, and never stored.
const app = document.getElementById('app');
const sheet = document.getElementById('sheet');     // an entry's detail on a phone
const modal = document.getElementById('modal');     // forms, choices, lists: above the detail
const dialog = document.getElementById('dialog');   // questions and quick menus: above everything
const wide = window.matchMedia('(min-width: 900px)');
const shell = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.kv;  // the Mac window

let modern = null;  // whether the Mac has the newer service (/v5/…); an older one refuses its extra fields
let insights = null, asked = false;  // balance history from the Mac; null when it does not offer any, or has not been asked yet
let data = null, query = '', openId = null, selected = null, hideTimer = null, pollTimer = null, stale = '';
let tab = 'home', pushed = null, picking = false, openSwipe = null, serial = 0;
const filters = {type: 'all', cat: '', state: '', tag: '', maker: '', flag: false};
const chosen = new Set(), busy = new Set(), problems = {}, finished = {}, picks = {}, scrolls = {};

// ---------- building ----------

function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) if (kid !== null && kid !== undefined && kid !== false) el.append(kid);
  return el;
}

const PATHS = {
  home: 'M3.5 10.5 12 3.5l8.5 7M5.5 9.5V20h4.8v-5.5h3.4V20h4.8V9.5',
  list: 'M8.5 6h12M8.5 12h12M8.5 18h12M4 6h.01M4 12h.01M4 18h.01',
  chart: 'M5 20v-7M12 20V4M19 20v-10',
  gear: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 4.800a2.200 2.200 0 1 0 0 4.400a2.200 2.200 0 1 0 0-4.400M9 14.800a2.200 2.200 0 1 0 0 4.400a2.200 2.200 0 1 0 0-4.400',
  plus: 'M12 5v14M5 12h14',
  search: 'M10.500 4a6.500 6.500 0 1 0 0 13a6.500 6.500 0 1 0 0-13M15.300 15.300 20 20',
  filter: 'M4 6.500h16M7 12h10M10 17.500h4',
  check: 'M5 12.500 10 17.500 19 7',
  copy: 'M9 9h10v11H9zM15 9V4H5v11h4',
  bolt: 'M13 3 5 13.500h6L10.500 21 19 10h-6z',
  next: 'M9.500 6 15.500 12l-6 6',
  back: 'M14.500 5 7.500 12l7 7',
  down: 'M6 9.500 12 15.500l6-6',
  phone: 'M8 3h8a1.500 1.500 0 0 1 1.500 1.500v15A1.500 1.500 0 0 1 16 21H8a1.500 1.500 0 0 1-1.500-1.500v-15A1.500 1.500 0 0 1 8 3zM10.500 18h3',
  spark: 'M12 3.500 14 10l6.500 2-6.500 2-2 6.500-2-6.500-6.500-2L10 10z',
  key: 'M8 10.500a4.500 4.500 0 1 0 0.010 0M11.300 12.200 20 3.800M16.500 7l2.500 2.500M14 9.500l2 2',
  person: 'M12 4a4 4 0 1 0 0 8a4 4 0 1 0 0-8M4.500 20c1-4 4-5.500 7.500-5.500s6.500 1.500 7.500 5.500',
  note: 'M6 3.500h9l3.500 3.500v13.500H6zM9 11h6.500M9 15h6.500',
  server: 'M5 4.500h14v6H5zM5 13.500h14v6H5zM8 7.500h.01M8 16.500h.01',
  refresh: 'M19.500 12a7.500 7.500 0 1 1-2.200-5.300M19.500 3.500v4h-4',
  out: 'M10 4H5v16h5M14 8l4 4-4 4M18 12H9',
  down2: 'M12 4v11M7.500 11 12 15.500 16.500 11M5 20h14',
  print: 'M7 8V3.500h10V8M7 17H4V8h16v9h-3M7 14h10v6.500H7z',
  stop: 'M7 7h10v10H7z',
  hub: 'M3.500 5.500h3.500l5.200 4.800M3.500 12h8M3.500 18.500h3.500l5.200-4.800M16.500 12h4M14 9.500a2.500 2.500 0 1 0 0 5a2.500 2.500 0 1 0 0-5',  // many keys in, one way out
  lock: 'M6 11h12v9H6zM8.500 11V8a3.500 3.500 0 0 1 7 0v3',
  cloud: 'M7 18.500h10a4 4 0 0 0 .600-7.950A5.500 5.500 0 0 0 7.100 9.600 4.500 4.500 0 0 0 7 18.500z', bot: 'M6 9h12v9.500H6zM12 9V5.500M12 4.500h.010M9.500 13h.010M14.500 13h.010M3.500 12.500v2.500M20.500 12.500v2.500', send: 'M20.500 4 3.500 10.500l6.500 3 3 6.500zM10 13.500 20.500 4',
  card: 'M3.500 6h17v12h-17zM3.500 10.500h17M7 14.500h3', globe: 'M12 3.500a8.500 8.500 0 1 0 0 17a8.500 8.500 0 1 0 0-17M3.500 12h17M12 3.500c3.200 3 3.200 14 0 17M12 3.500c-3.200 3-3.200 14 0 17', db: 'M5 6.500c0-3.600 14-3.600 14 0v11c0 3.600-14 3.600-14 0zM5 6.500c0 3.600 14 3.600 14 0M5 12c0 3.600 14 3.600 14 0',
  term: 'M4 5.500h16v13H4zM7.500 9.500l2.500 2.500-2.500 2.500M12.500 14.500h4', seal: 'M12 3.500a5.500 5.500 0 1 0 0 11a5.500 5.500 0 1 0 0-11M9 13.700 7.500 20.500 12 18l4.500 2.500L15 13.700', mail: 'M3.500 6h17v12h-17zM3.500 7l8.500 6.500L20.500 7', shield: 'M12 3.500 19 6v5.500c0 4.500-3 7.500-7 9-4-1.500-7-4.500-7-9V6zM9 12l2.200 2.200L15.200 10',
  tag: 'M4 4.500h8l8 8-7.500 7.500-8.500-8.500zM8 8.500h.010', radar: 'M12 4a8 8 0 1 0 8 8M12 8a4 4 0 1 0 4 4M12 12l6.500-6.500', star: 'M12 4l2.400 5 5.500.700-4 3.800 1 5.500-4.900-2.700L7.100 19l1-5.500-4-3.800 5.500-.700z', box: 'M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8', bell: 'M6 16.500V11a6 6 0 0 1 12 0v5.500l1.500 1.500h-15zM10 20.500h4',
  offline: 'M3 3l18 18M8.500 16a5 5 0 0 1 6.500-.400M5 12.500a10 10 0 0 1 4-2.400M14 10.200a10 10 0 0 1 5 2.300M12 19.500h.01',
};
function icon(name, size) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg'), path = document.createElementNS(ns, 'path');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', 'i');
  svg.setAttribute('aria-hidden', 'true');
  if (size) { svg.setAttribute('width', size); svg.setAttribute('height', size); }
  path.setAttribute('d', PATHS[name]);
  svg.append(path);
  return svg;
}

// Filled glyphs of the front page: Framework7 Icons 5.0.5 (https://github.com/framework7io/framework7-icons), MIT License,
// Copyright (c) 2016 Vladimir Kharlampidi; the licence text is in style.css.
const SOLID = {
  home: ['0 0 56 56', 'M 28.01 31.68 C 28.95 31.68 29.86 31.38 30.99 30.72 L 49.34 20.08 C 51.21 18.98 51.96 18.11 51.96 16.82 C 51.96 15.55 51.21 14.69 49.34 13.59 L 30.99 2.95 C 29.86 2.29 28.95 1.98 28.01 1.98 C 27.05 1.98 26.16 2.29 25.04 2.95 L 6.68 13.59 C 4.81 14.69 4.06 15.55 4.06 16.82 C 4.06 18.11 4.81 18.98 6.68 20.08 L 25.04 30.72 C 26.16 31.38 27.05 31.68 28.01 31.68 Z M 28.01 43.23 C 28.86 43.23 29.58 42.84 30.57 42.25 L 50.7 30.37 C 51.59 29.83 51.96 29.05 51.96 28.33 C 51.96 27.37 51.26 26.57 50.63 26.27 L 28.9 38.8 C 28.57 38.99 28.27 39.13 28.01 39.13 C 27.75 39.13 27.45 38.99 27.12 38.8 L 5.39 26.27 C 4.74 26.57 4.04 27.37 4.04 28.33 C 4.04 29.05 4.46 29.85 5.32 30.37 L 25.46 42.25 C 26.44 42.84 27.14 43.23 28.01 43.23 Z M 28.01 54.02 C 28.86 54.02 29.58 53.62 30.57 53.03 L 50.7 41.15 C 51.57 40.66 51.96 39.84 51.96 39.11 C 51.96 38.15 51.26 37.38 50.63 37.05 L 28.9 49.61 C 28.57 49.8 28.27 49.94 28.01 49.94 C 27.75 49.94 27.45 49.8 27.12 49.61 L 5.39 37.05 C 4.74 37.38 4.04 38.15 4.04 39.11 C 4.04 39.84 4.46 40.66 5.32 41.15 L 25.46 53.03 C 26.44 53.62 27.14 54.02 28.01 54.02 Z'],
  list: ['0 0 56 56', 'M 7.34 16.76 C 8.98 16.76 10.29 15.45 10.29 13.83 C 10.29 12.19 8.98 10.88 7.34 10.88 C 5.72 10.88 4.39 12.19 4.39 13.83 C 4.39 15.45 5.72 16.76 7.34 16.76 Z M 17.7 15.71 L 49.71 15.71 C 50.79 15.71 51.61 14.89 51.61 13.83 C 51.61 12.75 50.79 11.93 49.71 11.93 L 17.7 11.93 C 16.64 11.93 15.82 12.75 15.82 13.83 C 15.82 14.89 16.64 15.71 17.7 15.71 Z M 7.34 30.94 C 8.98 30.94 10.29 29.63 10.29 27.99 C 10.29 26.35 8.98 25.04 7.34 25.04 C 5.72 25.04 4.39 26.35 4.39 27.99 C 4.39 29.63 5.72 30.94 7.34 30.94 Z M 17.7 29.89 L 49.71 29.89 C 50.79 29.89 51.61 29.04 51.61 27.99 C 51.61 26.93 50.79 26.11 49.71 26.11 L 17.7 26.11 C 16.64 26.11 15.82 26.93 15.82 27.99 C 15.82 29.04 16.64 29.89 17.7 29.89 Z M 7.34 45.12 C 8.98 45.12 10.29 43.79 10.29 42.17 C 10.29 40.53 8.98 39.21 7.34 39.21 C 5.72 39.21 4.39 40.53 4.39 42.17 C 4.39 43.79 5.72 45.12 7.34 45.12 Z M 17.7 44.04 L 49.71 44.04 C 50.79 44.04 51.61 43.22 51.61 42.17 C 51.61 41.09 50.79 40.27 49.71 40.27 L 17.7 40.27 C 16.64 40.27 15.82 41.09 15.82 42.17 C 15.82 43.22 16.64 44.04 17.7 44.04 Z'],
  chart: ['0 0 56 56', 'M 44.72 49.25 L 51.37 49.25 C 54.44 49.25 56 47.78 56 44.86 L 56 12.46 C 56 9.54 54.44 8.05 51.37 8.05 L 44.72 8.05 C 41.67 8.05 40.09 9.54 40.09 12.46 L 40.09 44.86 C 40.09 47.78 41.67 49.25 44.72 49.25 Z M 24.67 49.25 L 31.31 49.25 C 34.38 49.25 35.97 47.78 35.97 44.86 L 35.97 18.97 C 35.97 16.05 34.38 14.55 31.31 14.55 L 24.67 14.55 C 21.62 14.55 20.06 16.05 20.06 18.97 L 20.06 44.86 C 20.06 47.78 21.62 49.25 24.67 49.25 Z M 4.64 49.25 L 11.28 49.25 C 14.35 49.25 15.91 47.78 15.91 44.86 L 15.91 25.45 C 15.91 22.53 14.35 21.04 11.28 21.04 L 4.64 21.04 C 1.58 21.04 0 22.53 0 25.45 L 0 44.86 C 0 47.78 1.58 49.25 4.64 49.25 Z'],
  refresh: ['0 0 56 56', 'M 27.14 26.18 C 27.71 26.18 28.15 26 28.5 25.64 L 38.16 15.94 C 38.56 15.54 38.75 15.07 38.75 14.54 C 38.75 14.02 38.54 13.5 38.16 13.13 L 28.5 3.33 C 28.18 2.96 27.71 2.77 27.12 2.77 C 26.09 2.77 25.29 3.61 25.29 4.69 C 25.29 5.18 25.46 5.65 25.81 6.03 L 32.07 12.17 C 30.73 11.93 29.35 11.79 27.99 11.79 C 16.5 11.79 7.29 21 7.29 32.49 C 7.29 44 16.5 53.23 27.99 53.23 C 39.47 53.23 48.71 44 48.71 32.49 C 48.71 31.36 47.91 30.54 46.74 30.54 C 45.64 30.54 44.93 31.36 44.93 32.49 C 44.93 41.91 37.39 49.46 27.99 49.46 C 18.59 49.46 11.07 41.91 11.07 32.49 C 11.07 23.09 18.59 15.57 27.99 15.57 C 29.79 15.57 31.41 15.71 32.84 16.01 L 25.83 22.97 C 25.46 23.35 25.29 23.82 25.29 24.31 C 25.29 25.39 26.09 26.18 27.14 26.18 Z'],
  trash: ['0 0 56 56', 'M 44.52 48.66 L 46.14 14.39 L 48.48 14.39 C 49.45 14.39 50.22 13.6 50.22 12.64 C 50.22 11.68 49.45 10.86 48.48 10.86 L 38.24 10.86 L 38.24 7.34 C 38.24 3.99 35.97 1.81 32.36 1.81 L 23.59 1.81 C 19.98 1.81 17.73 3.99 17.73 7.34 L 17.73 10.86 L 7.54 10.86 C 6.6 10.86 5.78 11.68 5.78 12.64 C 5.78 13.6 6.6 14.39 7.54 14.39 L 9.88 14.39 L 11.5 48.68 C 11.66 52.06 13.89 54.19 17.27 54.19 L 38.76 54.19 C 42.11 54.19 44.36 52.04 44.52 48.66 Z M 21.48 7.57 C 21.48 6.24 22.47 5.3 23.88 5.3 L 32.1 5.3 C 33.53 5.3 34.52 6.24 34.52 7.57 L 34.52 10.86 L 21.48 10.86 Z M 17.62 50.68 C 16.26 50.68 15.25 49.64 15.18 48.29 L 13.54 14.39 L 42.39 14.39 L 40.84 48.29 C 40.77 49.67 39.79 50.68 38.41 50.68 Z M 34.96 46.55 C 35.73 46.55 36.32 45.92 36.34 45.03 L 37.05 20.28 C 37.07 19.39 36.46 18.73 35.66 18.73 C 34.94 18.73 34.33 19.41 34.3 20.25 L 33.6 45.03 C 33.58 45.87 34.16 46.55 34.96 46.55 Z M 21.06 46.55 C 21.86 46.55 22.45 45.87 22.42 45.03 L 21.72 20.25 C 21.7 19.41 21.06 18.73 20.34 18.73 C 19.54 18.73 18.95 19.39 18.98 20.28 L 19.7 45.03 C 19.73 45.92 20.29 46.55 21.06 46.55 Z M 29.43 45.03 L 29.43 20.25 C 29.43 19.41 28.8 18.73 28.02 18.73 C 27.25 18.73 26.59 19.41 26.59 20.25 L 26.59 45.03 C 26.59 45.87 27.25 46.55 28.02 46.55 C 28.77 46.55 29.43 45.87 29.43 45.03 Z'],
  lock: ['0 0 56 56', 'M 28 4.09 C 21.46 4.09 15.48 8.76 15.48 18.34 L 15.48 23.66 C 12.77 24.04 11.41 25.8 11.41 29.12 L 11.41 46.35 C 11.41 50.17 13.16 51.91 16.68 51.91 L 39.32 51.91 C 42.84 51.91 44.59 50.17 44.59 46.35 L 44.59 29.12 C 44.59 25.8 43.23 24.04 40.52 23.66 L 40.52 18.34 C 40.52 8.76 34.54 4.09 28 4.09 Z M 19.26 17.83 C 19.26 11.29 23.15 7.7 28 7.7 C 32.83 7.7 36.74 11.29 36.74 17.83 L 36.74 23.57 L 19.26 23.57 Z M 39.2 27.11 C 40.3 27.11 40.82 27.58 40.82 28.87 L 40.82 46.59 C 40.82 47.9 40.3 48.39 39.2 48.39 L 16.8 48.39 C 15.72 48.39 15.18 47.9 15.18 46.59 L 15.18 28.87 C 15.18 27.58 15.72 27.11 16.8 27.11 Z'],
  search: ['0 0 56 56', 'M 23.96 41.77 C 27.85 41.77 31.48 40.5 34.43 38.39 L 45.54 49.5 C 46.06 50.02 46.74 50.28 47.44 50.28 C 48.96 50.28 50.07 49.11 50.07 47.61 C 50.07 46.9 49.83 46.25 49.32 45.73 L 38.28 34.67 C 40.6 31.62 41.98 27.85 41.98 23.75 C 41.98 13.83 33.87 5.72 23.96 5.72 C 14.02 5.72 5.93 13.83 5.93 23.75 C 5.93 33.66 14.02 41.77 23.96 41.77 Z M 23.96 37.88 C 16.2 37.88 9.82 31.48 9.82 23.75 C 9.82 16.01 16.2 9.61 23.96 9.61 C 31.69 9.61 38.09 16.01 38.09 23.75 C 38.09 31.48 31.69 37.88 23.96 37.88 Z'],
  note: ['0 0 56 56', 'M 15.55 53.12 L 40.45 53.12 C 45.3 53.12 47.71 50.66 47.71 45.79 L 47.71 24.51 C 47.71 21.48 47.38 20.17 45.51 18.25 L 32.57 5.1 C 30.79 3.27 29.34 2.88 26.69 2.88 L 15.55 2.88 C 10.73 2.88 8.29 5.36 8.29 10.23 L 8.29 45.79 C 8.29 50.69 10.73 53.12 15.55 53.12 Z M 15.74 49.35 C 13.33 49.35 12.06 48.06 12.06 45.72 L 12.06 10.3 C 12.06 7.98 13.33 6.65 15.77 6.65 L 26.17 6.65 L 26.17 20.27 C 26.17 23.22 27.67 24.67 30.58 24.67 L 43.94 24.67 L 43.94 45.72 C 43.94 48.06 42.7 49.35 40.26 49.35 Z M 31 21.13 C 30.09 21.13 29.71 20.76 29.71 19.82 L 29.71 7.38 L 43.21 21.13 Z M 36.62 31.12 L 18.84 31.12 C 17.99 31.12 17.38 31.75 17.38 32.55 C 17.38 33.37 17.99 34 18.84 34 L 36.62 34 C 37.45 34 38.08 33.37 38.08 32.55 C 38.08 31.75 37.45 31.12 36.62 31.12 Z M 36.62 39.3 L 18.84 39.3 C 17.99 39.3 17.38 39.95 17.38 40.77 C 17.38 41.57 17.99 42.18 18.84 42.18 L 36.62 42.18 C 37.45 42.18 38.08 41.57 38.08 40.77 C 38.08 39.95 37.45 39.3 36.62 39.3 Z'],
  gear: ['-1 -1 50 50', 'M18.79,47.43 C16.34,46.89 14.02,45.97 11.91,44.74 L12.04,42.31 C12.21,39.01 9.65,36.46 6.36,36.63 L3.68,36.77 C2.42,34.78 1.45,32.58 0.82,30.25 L2.93,28.35 C5.38,26.13 5.38,22.53 2.93,20.32 L0.68,18.29 C1.24,16.01 2.12,13.86 3.28,11.88 L6.36,12.04 C9.66,12.21 12.21,9.65 12.04,6.36 L11.88,3.28 C13.86,2.12 16.01,1.24 18.29,0.68 L20.32,2.93 C22.54,5.38 26.14,5.38 28.35,2.93 L30.25,0.82 C32.58,1.45 34.78,2.42 36.77,3.68 L36.63,6.36 C36.46,9.66 39.02,12.21 42.31,12.04 L44.74,11.91 C45.97,14.02 46.89,16.34 47.43,18.79 L45.74,20.32 C43.29,22.54 43.29,26.14 45.74,28.35 L47.3,29.76 C46.69,32.26 45.68,34.61 44.35,36.74 L42.31,36.63 C39.01,36.46 36.46,39.02 36.63,42.31 L36.74,44.35 C34.61,45.68 32.26,46.69 29.76,47.3 L28.35,45.74 C26.13,43.29 22.53,43.29 20.32,45.74 L18.79,47.43 Z M24,34 C29.52,34 34,29.52 34,24 C34,18.48 29.52,14 24,14 C18.48,14 14,18.48 14,24 C14,29.52 18.48,34 24,34 Z'],
  plus: ['0 0 56 56', 'M 27.99 47.73 C 29.14 47.73 30.1 46.82 30.1 45.7 L 30.1 30.11 L 45.24 30.11 C 46.36 30.11 47.35 29.15 47.35 28 C 47.35 26.85 46.36 25.91 45.24 25.91 L 30.1 25.91 L 30.1 10.3 C 30.1 9.18 29.14 8.27 27.99 8.27 C 26.84 8.27 25.9 9.18 25.9 10.3 L 25.9 25.91 L 10.76 25.91 C 9.64 25.91 8.65 26.85 8.65 28 C 8.65 29.15 9.64 30.11 10.76 30.11 L 25.9 30.11 L 25.9 45.7 C 25.9 46.82 26.84 47.73 27.99 47.73 Z'],
  copy: ['0 0 56 56', 'M 9.64 41.95 L 14 41.95 L 14 45.98 C 14 50.8 16.43 53.24 21.36 53.24 L 46.39 53.24 C 51.26 53.24 53.72 50.8 53.72 45.98 L 53.72 21.06 C 53.72 16.26 51.26 13.82 46.39 13.82 L 42.03 13.82 L 42.03 10.02 C 42.03 5.2 39.57 2.76 34.67 2.76 L 9.64 2.76 C 4.74 2.76 2.28 5.2 2.28 10.02 L 2.28 34.7 C 2.28 39.53 4.74 41.95 9.64 41.95 Z M 9.71 38.17 C 7.36 38.17 6.05 36.93 6.05 34.49 L 6.05 10.23 C 6.05 7.8 7.36 6.53 9.71 6.53 L 34.62 6.53 C 36.92 6.53 38.25 7.8 38.25 10.23 L 38.25 13.82 L 21.36 13.82 C 16.43 13.82 14 16.23 14 21.06 L 14 38.17 Z M 21.4 49.47 C 19.06 49.47 17.77 48.2 17.77 45.77 L 17.77 21.27 C 17.77 18.84 19.06 17.59 21.4 17.59 L 46.32 17.59 C 48.64 17.59 49.95 18.84 49.95 21.27 L 49.95 45.79 C 49.95 48.2 48.64 49.47 46.32 49.47 Z'],
  check: ['-1 -1 38 30', 'M35.65,0.65 L36.35,1.35 C37.13,2.13 37.13,3.4 36.35,4.18 L13.41,27.12 C12.63,27.9 11.37,27.9 10.59,27.12 L0.65,17.18 C-0.13,16.4 -0.13,15.13 0.65,14.35 L1.35,13.65 C2.13,12.87 3.4,12.87 4.18,13.65 L10.59,20.05 C11.37,20.83 12.63,20.83 13.41,20.05 L32.82,0.65 C33.6,-0.13 34.87,-0.13 35.65,0.65 Z'],
  next: ['0 0 56 56', 'M 18.7 48.37 C 19.28 48.37 19.8 48.13 20.22 47.73 L 38.78 29.57 C 39.23 29.12 39.46 28.59 39.46 28 C 39.46 27.39 39.23 26.83 38.78 26.43 L 20.22 8.29 C 19.82 7.87 19.28 7.63 18.7 7.63 C 17.48 7.63 16.54 8.57 16.54 9.79 C 16.54 10.35 16.8 10.91 17.17 11.31 L 34.21 28 L 17.17 44.69 C 16.8 45.09 16.54 45.62 16.54 46.21 C 16.54 47.43 17.48 48.37 18.7 48.37 Z'],
};
const NS = 'http://www.w3.org/2000/svg';
function svg(tag, props, ...kids) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(props)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
const glyph = name => svg('svg', {class: 'g', viewBox: SOLID[name][0], 'aria-hidden': 'true'}, svg('path', {d: SOLID[name][1]}));

let toastTimer = null;
function toast(text, kind) {
  const el = document.getElementById('toast');
  el.textContent = text;
  el.className = kind || '';
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, kind === 'bad' ? 4200 : 2600);
}

async function call(path, body) {
  let res, out;
  // On the Mac itself the session is this tab's own and is sent by hand; a phone uses its cookie.
  const timeout = path === '/api/overview' ? new AbortController() : null;
  const held = sessionStorage.getItem('kv');
  const mine = held ? {'X-KV-Session': held} : {};
  const timer = timeout && setTimeout(() => timeout.abort(), 15000);
  try {
    res = await fetch(path, body === undefined ? {cache: 'no-store', headers: mine, signal: timeout?.signal} :
      {method: 'POST', cache: 'no-store', headers: {'Content-Type': 'application/json', 'X-KV': '1', ...mine}, body: JSON.stringify(body)});
    out = (await res.json().catch(() => null)) || {};
    if (timeout?.signal.aborted) throw new Error('timeout');
  } catch (e) {
    const error = new Error('连不上钥匙库服务器。');
    error.offline = true;
    throw error;
  } finally { if (timer) clearTimeout(timer); }
  if (res.ok && path === '/api/overview' && (!Array.isArray(out.items) || !Array.isArray(out.summary?.vendors) || !out.items.every(row => row && typeof row.id === 'string' && row.view && typeof row.view === 'object') || !out.summary.vendors.every(g => g && typeof g.name === 'string'))) {
    throw new Error('概览格式异常，请确认打开的是钥匙库内网地址。');
  }
  if (!res.ok) {
    if (res.status === 401 && path !== '/api/login') {
      const had = !!data;
      data = null; closeAll(); showLogin(had ? '登录过期了。照下面三步重新登录就行，钥匙都还在。' : '');
      if (had && shell) shell.postMessage({do: 'relogin'});
    }
    throw Object.assign(new Error((path.startsWith(DOOR) ? newName(out.message) : out.message) || '没做成，请再试一次。'), {status: res.status, code: out.error, rejected: out.rejected});
  }
  return out;
}
const act = (path, body) => call('/api/do', {path, body});
async function isModern() { if (modern === null) await loadInsights(); return modern === true; }
// Anything that costs money goes through here, and only after the owner has said yes; the newer service wants that said again.
const pay = async (path, body) => act(path, await isModern() ? {...body, confirm_paid: true} : body);

// ---------- what an entry is ----------
// How each entry stands, its balance and its history are worked out by the Mac (report.py) and arrive as x.view.

function when(at) {
  if (!at) return '';
  const d = new Date(at), now = new Date();
  if (isNaN(d)) return '';
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(d.getFullYear(), d.getMonth(), d.getDate())) / 86400000);
  const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  return days === 0 ? '今天 ' + hm : days === 1 ? '昨天 ' + hm : (d.getMonth() + 1) + '月' + d.getDate() + '日 ' + hm;
}

const TYPES = {api_key: 'AI Key', account: 'AI Key', password: '账号密码', token: '令牌', note: '备注'};
const VENDORS = [['github', 'GitHub'], ['cloudflare', 'Cloudflare API Token'], ['cloudflare_global', 'Cloudflare Global API Key'], ['aws', 'AWS'], ['gitlab', 'GitLab'], ['huggingface', 'Hugging Face'], ['telegram', 'Telegram 机器人'], ['other', '其他']];
const vendorName = id => (VENDORS.find(v => v[0] === id) || [id, id])[1];
const hostOf = url => { try { return new URL(url.includes('//') ? url : 'https://' + url).host; } catch (e) { return url || ''; } };
const entries = () => (data ? data.items : []);
const byId = id => entries().find(x => x.id === id);
// The Mac judges seven states; the owner only needs to know four things. Only the words differ.
const WORD = {good: '能用', limited: '有限制', unproven: '没确认能用', arrears: '没钱了', dead: '作废了', expired: '登录过期', untested: '还没确认', manual: '不能自动查'};
const BUCKETS = [['good', '能用', ['good'], 'good'], ['free', '只有免费模型', ['free'], 'free'], ['stuck', '没钱或受限', ['arrears', 'limited'], 'arrears'],
  ['unsure', '还没确认', ['unproven', 'untested', 'manual'], 'untested'], ['expired', '登录过期', ['expired'], 'expired'], ['dead', '作废了', ['dead'], 'dead']];
const bucketOf = id => BUCKETS.find(b => b[0] === id);
// An account that never paid is not one that ran out of money, though the Mac files both under "limited".
const stand = x => signedOut(x) ? 'expired' : x.view.state !== 'limited' ? x.view.state : tierOf(x) === 'free_only' ? 'free' : tierOf(x) === 'paid_empty' ? 'arrears' : 'limited';
const standing = (list, ...states) => list.filter(x => states.includes(stand(x))).length;
const bucketCount = b => standing(core(), ...b[2]);
const foldsOf = list => BUCKETS.slice(1).filter(b => b[0] !== 'expired' || list.some(signedOut));

// ---------- an account sign-in (Claude, Codex): how much of each window is used, from the Mac's account_usage ----------
// A sign-in that has ended is not a dead key: signing in again brings it back. An older Mac sends none of this and nothing shows.
// Treat a reset crossed while the page is open just like a server-side reset.
// Never change the source rows: previous reads still belong in the history.
function usageOf(x) {
  const raw = x.account_usage;
  if (!raw || !Array.isArray(raw.windows)) return null;
  const now = Date.now(), checked = Date.parse(raw.last_success_at);
  const old = raw.stale || raw.state !== 'ok' || missedAsk(raw) ||
    (!!raw.last_success_at && (!Number.isFinite(checked) || now - checked >= 86400000 || checked > now + 60000));
  const windows = raw.windows.map(w => {
    if (w.reset_passed || Date.parse(w.resets_at) <= now) return {...w, reset_passed: true, used: null, remaining: null, resets_at: null};
    if (!known(w.used) || w.used < 0 || w.used > 100) return {...w, used: null, remaining: null};
    return w;
  });
  return {...raw, stale: !!old, windows};
}
function signedOut(x) { return x.account_usage?.state === 'expired'; }
const usagePercent = n => n > 0 && n < .1 ? '<0.1%' : n > 99.9 && n < 100 ? '>99.9%' : measure('%', n);
const windowText = w => w.reset_passed ? '待更新' : known(w.used) ? usagePercent(w.used) : '暂无读数';
const usedText = w => known(w.used) ? '已用 ' + usagePercent(w.used) : windowText(w);
const nearlyUsed = w => known(w.used) && w.used >= 90;
// One model's own window does not speak for the account; the one that runs out first does.
const mainWindows = u => { const own = u.windows.filter(w => !w.model); return own.length ? own : u.windows; };
const fullest = u => mainWindows(u).filter(w => known(w.used)).sort((a, b) => b.used - a.used)[0] || null;
const spentWindow = u => u.stale ? null : u.windows.filter(w => !w.model && known(w.used) && w.used >= 100).sort((a, b) => String(b.resets_at || '').localeCompare(String(a.resets_at || '')))[0] || null;
// The last request did not get through; what figures there are come from the one before it. A sign-in that may not ask, or was not asked yet, is neither.
const missedAsk = u => u.state !== 'expired' && !['', 'ok', 'no_scope'].includes(u.cause || '');
function usageState(x) {
  const u = usageOf(x), full_ = spentWindow(u), seen = u.windows.length && u.last_success_at;
  if (signedOut(x)) return {dot: 'expired', say: u.word};
  if (u.stale) {
    const reason = u.cause === 'no_scope' ? '无用量权限' : missedAsk(u) ? '本次未查到' : u.windows.length ? '用量待更新' : u.word;
    return {dot: 'untested', say: reason + (seen && when(u.last_success_at) ? '，上次 ' + when(u.last_success_at) : '')};
  }
  if (full_) return {dot: 'arrears', say: full_.name + '用完了' + (full_.resets_at ? '，' + whenNext(full_.resets_at).replace('今天 ', '') + ' 重置' : '')};
  if (u.windows.length && !fullest(u)) return {dot: 'untested', say: u.windows.some(w => w.reset_passed) ? '已重置，待更新' : '暂无读数'};
  return {dot: 'good', say: u.word};
}
// In a row there is less room: which window ran out is beside it already, and when all is well the next reset is worth the space.
function usageShort(x) {
  const u = usageOf(x), s = usageState(x), next = mainWindows(u).filter(w => known(w.used) && w.resets_at).sort((a, b) => Date.parse(a.resets_at) - Date.parse(b.resets_at))[0];
  const at = w => { const [day, hm] = whenNext(w.resets_at).split(' '); return day === '今天' ? hm : day === '明天' ? day + ' ' + hm : day; };
  return !u.stale && s.say === u.word && u.state === 'ok' && next ? s.say + '，' + (mainWindows(u).length > 1 ? next.name + ' ' : '') + at(next) + ' 重置' : s.dot === 'arrears' ? spentWindow(u).name + '用完了' + (spentWindow(u).resets_at ? '，' + at(spentWindow(u)) + ' 重置' : '') : s.say;
}
// At the right of a row, in the place of a balance: the only window as any other figure, two or more one under the other.
function usageSide(x) {
  const u = usageOf(x), list = mainWindows(u), [w] = list;
  if (!w || signedOut(x)) return null;
  if (list.length === 1) return {text: windowText(w), small: (u.stale && known(w.used) ? '上次 ' : '') + w.name + (known(w.used) ? ' 已用' : ''), low: !u.stale && nearlyUsed(w), faint: u.stale || !known(w.used)};
  return {uses: list.map(w => h('span', {class: !u.stale && nearlyUsed(w) ? 'low' : ''}, w.name, known(w.used) ? [h('i', {}, u.stale ? ' · 上次 ' : ' · 已用 '), h('b', {}, usagePercent(w.used))] : h('i', {}, windowText(w)))), faint: u.stale};
}
const whyMissed = u => ((/刚才没查成：(.+)，数字是/.exec(u.reason) || [])[1] || (u.state === 'ok' ? '' : u.reason) || '').replace(/，稍后自动再查.*/, '');
// Under the heading of its own page: how it stands, and why, in the Mac's words.
function usageSaid(x) {
  const u = usageOf(x), s = usageState(x);
  const why = signedOut(x) ? (u.reason || '').replace(/^登录过期了，/, '') : missedAsk(u) ? [whyMissed(u), u.checked_at ? when(u.checked_at) + '问的' : '', '稍后自动再查'].filter(Boolean).join('，') : u.stale && u.windows.length && u.cause !== 'no_scope' ? '上次读数仅供参考' : u.state === 'ok' ? u.windows.length ? '登录有效' : u.reason : u.reason;
  return [h('p', {class: 'say'}, h('i', {class: 'dot s-' + s.dot}), s.say), why && why !== s.say ? h('p', {class: 'said'}, why) : null];
}
const usageBig = x => { const u = usageOf(x), w = fullest(u); return w ? h('p', {class: 'big-word small'}, (u.stale ? /^\d/.test(w.name) ? '上次 ' : '上次' : '') + w.name + usedText(w)) : null; };
function usagePart(x, aside, run, ...more) {
  const u = usageOf(x), s = usageState(x), ends = u.login_ends_at && !signedOut(x) ? stampOf(u.login_ends_at) : null, cells = [cellOf('档位', u.plan), ends ? cellOf('登录到期', dateText(ends) + '，' + inDays(dayOf(ends) - today())) : null, ...more].filter(Boolean);
  if (!u.windows.length && !cells.length) return null;
  const line = w => {
    const has = known(w.used), out = !u.stale && has && w.used >= 100, bar = has ? h('i', {class: u.stale ? '' : out || nearlyUsed(w) ? 'low' : ''}) : null;
    if (bar) bar.style.width = Math.max(w.used > 0 ? 2 : 0, Math.min(100, w.used)) + '%';
    return h('div', {class: 'limit' + (!u.stale && nearlyUsed(w) ? ' tight' : '')}, h('div', {class: 'limit-line'}, h('span', {class: 'limit-name'}, w.name), out ? h('em', {}, '用完了') : null, h('b', {class: has && !u.stale ? '' : 'faint'}, (u.stale && has ? '上次' : '') + usedText(w))),
      bar ? h('span', {class: 'track'}, bar) : null, h('small', {}, [has ? u.stale ? '' : w.resets_at ? whenNext(w.resets_at) + ' 重置' : w.used ? '' : '还没开始用' : w.reset_passed ? '已到重置时间，等待新读数' : '未返回百分比', w.model ? '只管这个型号' : ''].filter(Boolean).join('，')));
  };
  return h('section', {class: 'part usage'}, secHead(u.windows.length ? '用了多少' : '账号', aside, run), u.windows.map(line), cells,
    u.windows.length && u.last_success_at ? h('p', {class: 'foot'}, u.stale ? '上次成功查询：' + when(u.last_success_at) + '。旧数据不代表当前额度。' : '官方查的，' + when(u.last_success_at) + '。') : null);
}
// Only the renewal half of a sign-in was kept, or it was filed with somebody else's address: the Mac says why nothing can be asked.
const barred = x => !usageOf(x) && x.check && x.check.state === 'manual' && /登录令牌|续期用的令牌/.test(x.check.reason || '') ? {word: x.view.word, why: x.view.why} : null;
// The Mac's explanations, with the insiders' words swapped for everyday ones.
const PLAIN = [[/官方余额接口查到还能花/g, '官方说账户里还有钱'], [/官方接口认得/g, '官方确认可用'], [/发一句话实测/g, '发一句话试用'], [/旗舰实测/g, '最好模型的试用'], [/旗舰模型/g, '最好的模型'], [/旗舰可用/g, '最好的模型能用'],
  [/旗舰(?=也|还|没)/g, '最好的模型'], [/旗舰 ?/g, '最好的模型 '], [/小模型/g, '便宜的模型'], [/真伪检测/g, '型号真假检查'], [/模型真伪/g, '型号真假'],
  [/实测/g, '试用'], [/跑通过/g, '能用'], [/这把 Key ?/g, '这把钥匙'], [/验钥匙/g, '验证钥匙'], [/自报/g, '中转站说'], [/生效预算(?=用完)/, '预算'], [/钥匙上限(?=用完)/, '这把的上限'], [/钥匙或预算(?=用完)/, '钥匙上限或预算'], [/按账户共用/, '按账号共用'], [/^付费过，账户余额为零，免费模型能否使用待查$/, '充过钱，现在余额是零，免费模型能不能用还没试']];
// The Mac's own words may still call the gateway by its old name.
const newName = text => String(text || '').replace(/统一入口/g, '聚合网关').replace(/入口/g, '网关');
const plain = text => PLAIN.reduce((t, [from, to]) => t.replace(from, to), newName(text));
// Proven or funded first (the Mac ranks them); among equals, more money first.
const spend = x => (x.view.balance && x.view.balance.money) || 0;
const best = (a, b) => a.view.rank - b.view.rank || spend(b) - spend(a) || a.label.localeCompare(b.label, 'zh', {numeric: true});
const unproven = () => entries().filter(x => x.view.state === 'unproven' && payable(x) && !x.probe_now.state && !x.view.history.some(e => e.title === '发一句话实测'));
const unreadable = () => entries().filter(x => payable(x) && x.probe_now.unreadable && !x.probe_now.state);
const tail = x => x.masked_key ? x.masked_key.slice(-4) : '';
const sign = unit => unit === 'CNY' ? '¥' : '$';
const money = sums => ['CNY', 'USD'].filter(u => u in sums).map(u => sums[u] === null ? '读数冲突' : amountText(u, sums[u])).join(' ＋ ');
const isKey = x => x.kind === 'api_key';
const checkable = x => isKey(x) ? !!x.testable : !!x.check && !x.check.owner_required && x.check.state !== 'manual';
const payable = x => isKey(x) && !!(x.probe_now && x.probe_now.can);
const running = x => busy.has('one:' + x.id) || !!(x.probe_now && x.probe_now.state);
const secretName = x => rich() && !isAi(x) ? kindOf(x).secret : x.kind === 'password' ? '密码' : x.kind === 'note' ? '内容' : x.kind === 'token' ? (x.service === 'aws' ? 'Secret Access Key' : '令牌') : 'Key';
const copyName = x => '复制' + (secretName(x).match(/^[A-Za-z]/) ? ' ' : '') + secretName(x);
const freeTest = x => isKey(x) ? act('/v2/items/' + x.id + '/check', {what: ['models', 'quota']}) : act('/v2/items/' + x.id + '/update', {probe: true});

// ---------- names: what is shown, never what is stored ----------

// A site the Mac does not know as a vendor is listed under its address; OpenRouter and the like keep their name.
const claimed = x => { const own = insights && insights.entries && insights.entries[x.id]; return !!own && own.self_reported === true; };
const relay = x => isKey(x) && (x.view.vendor.includes('.') || claimed(x) || !!(x.view.balance && x.view.balance.text.startsWith('自报')));
const siteName = host => '中转站 ' + host.replace(/^(new-api|api|www)\./, '');
const shortName = name => name.replace(/^(new-api|api|www)\./, '');
const vendorLabel = (name, isRelay) => isRelay && name.includes('.') ? siteName(name) : name;
// A name that is only an address, "Vendor-1a2b" or "Vendor · 1a2b" says nothing: show the vendor, the last four tell them apart.
function named(x) {
  if (!isKey(x) || x.view.vendor === '没填网址') return true;
  const t = x.label.trim(), bare = s => s.toLowerCase().replace(/[\s·-]+/g, '');
  return !/^(https?:\/\/)?[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?(\/\S*)?$/i.test(t) && !(tail(x) && [x.view.vendor, hostOf(x.base_url || '')].some(v => bare(t) === bare(v + tail(x))));
}
const title = x => named(x) ? x.label.trim() : vendorLabel(x.view.vendor, relay(x));
const full = x => title(x) + (isKey(x) && tail(x) ? ' · 尾号 ' + tail(x) : '');

// ---------- money ----------

const LOW = {CNY: 2, USD: 0.5};  // below this a key is "nearly out of money"
// What the vendor itself says is left; a relay's own claim is not this.
const official = x => { const b = x.view.balance; return isKey(x) && !relay(x) && b && b.unit && typeof b.money === 'number' ? b.money : null; };
const low = x => official(x) !== null && official(x) < LOW[x.view.balance.unit];
// Counted the way the Mac counts (one account once), but relays' own figures kept apart.
function totals() {
  const out = {official: {}, relay: {}}, seen = new Set();
  for (const x of entries()) {
    const b = x.view.balance;
    if (!b || !b.unit || !(b.money > 0) || x.view.copy || ['dead', 'unproven'].includes(x.view.state)) continue;
    if (x.quota && x.quota.kind === 'balance') {
      const account = [x.view.vendor, b.unit, b.money].join('|');
      if (seen.has(account)) continue;
      seen.add(account);
    }
    const into = relay(x) ? out.relay : out.official;
    into[b.unit] = (into[b.unit] || 0) + b.money;
  }
  return out;
}
// The most useful first: not running dry, then the most money, then proven with the best model.
const pick = (a, b) => low(a) - low(b) || (official(b) || 0) - (official(a) || 0) || !!b.view.flagship - !!a.view.flagship || best(a, b);

// What a site counts in its own units, when it will not say what they are worth. Never dressed up as money.
function nonMoney(x) {
  const own = insights && insights.entries && insights.entries[x.id], raw = (x.quota && x.quota.non_monetary) || (own && own.non_monetary);
  return raw && known(raw.remaining) ? raw.remaining.toLocaleString('en-US') + ' ' + (raw.unit || '站点额度') : '';
}
// The whole vault's sums: the Mac's own when it sends them.
const moneyTotals = () => {
  if (!insights || !insights.totals) return totals();
  const own = {...insights.totals.official_balance};
  for (const g of data.summary.vendors) if (g.unsummed && own[g.unsummed] === 0) delete own[g.unsummed];
  return {official: own, relay: insights.totals.self_reported_balance};
};
// The few characters a row has room for: what is left, or nothing at all.
// Usage observations are not balances or proof that a login works.
const arkProducts = {'coding-plan':'Coding Plan', 'agent-plan':'Agent Plan', 'coding-plan-team':'Coding Plan 团队', 'agent-plan-team':'Agent Plan 团队'};
const arkLabels = {session:'5 小时', '5h':'5 小时', daily:'每日', weekly:'每周', monthly:'每月'};
const arkBase = url => /^https:\/\/ark\.(?:cn-beijing\.volcengineapi|cn-(?:beijing|shanghai)\.volces)\.com(?:\/api\/(?:(?:plan|coding)(?:\/v3)?|v3))?\/?$/i.test(url || '');
const arkOld = u => !Number.isFinite(Date.parse(u.at)) || Date.now() - Date.parse(u.at) > 900000;
function arkRows(a) {
  const num = n => Number.isFinite(n) ? n.toLocaleString('en-US', {maximumFractionDigits: 8}) : null;
  const date = t => Number.isFinite(Date.parse(t)) ? new Date(t).toLocaleString('zh-CN', {hour12:false}) : '';
  if (Object.hasOwn(arkProducts, a.product)) {
    if (a.error || a.subscribed === false || !a.periods?.length) throw Error();
    const tier = ['small','medium','large','max','lite','pro'].includes(a.tier) ? ' · ' + a.tier : '';
    return [cellOf('订阅', arkProducts[a.product] + tier), a.periods.map(w => {
      if (!Object.hasOwn(arkLabels, w.label) || w.error) throw Error();
      const reset = date(w.reset_at);
      const pct = Number.isFinite(w.percent) && w.percent >= 0 && w.percent <= 100 ? '已用 ' + w.percent + '%' : '';
      const counts = num(w.used) && num(w.total) && w.total > 0 ? num(w.used) + ' / ' + num(w.total) + (a.product.startsWith('agent-') ? ' AFP' : '') : '';
      const expired = reset && Date.parse(w.reset_at) <= Date.now();
      return cellOf(arkLabels[w.label], expired ? '已过重置时间，待刷新' : [pct, counts].filter(Boolean).join(' · ') || '未返回',
        reset ? '重置 ' + reset : '');
    })];
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(a.model || '') || a.error || (!a.free_usage && !a.resource_packs?.length)) throw Error();
  const pack = (name,p) => cellOf(name, num(p.remaining) ? '剩余 ' + num(p.remaining) : '未返回',
    [num(p.total) && '共 ' + num(p.total), num(p.consumed) && '已用 ' + num(p.consumed), date(p.sync_time)].filter(Boolean).join(' · '));
  return [h('p', {class:'foot', style:'overflow-wrap:anywhere'}, a.model + ' · 汇总与明细不相加'),
    a.free_usage ? pack('免费额度', a.free_usage) : null, (a.resource_packs || []).map(p =>
      pack(p.type === 'FreeInference' ? '免费推理包' : p.type === 'DataPermission' ? '数据权限包' : '资源包', p))];
}
function arkPart(x) {
  const u = x.activity_usage, title = '火山方舟 · 用量';
  const foot = text => h('p', {class:'foot', style:'overflow-wrap:anywhere'}, text);
  if (x.usage_owner_required || x.usage_paused) return h('section', {class:'part'}, secHead(title), foot(x.usage_owner_required ? '用量需所有者查看' : '自动查询已关闭'));
  const code = /\/api\/coding(?:\/|$)/.test(x.base_url), agent = /\/api\/plan(?:\/|$)/.test(x.base_url);
  const scopes = x.service === 'volcengine' ? ['coding-plan','agent-plan','model'] : [code ? 'coding-plan' : agent ? 'agent-plan' : 'model'];
  const binding = k => JSON.stringify({source:'ark', profile:'PROFILE', ...(k === 'model' ? {model:'doubao-seed-1-6'} : {product:k})});
  const preview = h('div', {'aria-live':'polite'});
  const file = h('input', {type:'file', hidden:true, accept:'.json', onchange:async () => {
    const f = file.files[0]; file.value = '';
    if (!f) return;
    try {
      if (f.size > 262144) throw Error();
      const d = JSON.parse(await f.text());
      if (d.error || !Array.isArray(d.items) || !d.items.length || d.items.length > 50) throw Error();
      const rows = d.items.map(a => {
        try { return arkRows(a); }
        catch { return foot('有一项未返回可用额度，请检查订阅和权限。'); }
      }).flat(Infinity).filter(Boolean);
      preview.replaceChildren(foot('本地预览 · 不保存、不上传，不代表实时数据'), ...rows);
    } catch { preview.replaceChildren(foot('未读到可识别的额度，请核对 JSON、订阅和权限。')); }
  }});
  return h('section', {class:'part'}, secHead(title, u?.ark ? (arkOld(u) ? '旧快照' : '已同步') : '未同步'),
    u?.ark ? [arkRows(u.ark), foot('查询于 ' + new Date(u.at).toLocaleString('zh-CN') + ' · 仅限绑定身份，不代表现金余额。')] : null,
    u?.reason ? foot(u.reason) : null,
    h('details', {open:!u?.ark}, h('summary', {}, '怎么查套餐与资源包？'),
      foot('方舟控制台 → 对应套餐 → 开通管理。CLI 登录后用 arkcli usage plan 查套餐，资源包用 arkcli usage balance --type free-quota --model 模型名。'),
      h('div', {class:'chips'}, h('button', {class:'chip', onclick:() => file.click()}, '本地预览 CLI JSON'), file), preview,
      foot('自动同步：在服务端 usage/' + x.id + '.json 绑定，替换 PROFILE 和模型名。团队套餐加 -team。不要填密钥。'),
      h('div', {class:'chips'}, scopes.map(k => h('button', {class:'chip', onclick:() => copyPlain(binding(k))}, '复制' + (arkProducts[k] || '资源包') + '模板'))),
      foot('按量地址 /api/v3，Coding Plan 用 /api/coding，Agent Plan 用 /api/plan。各窗口分开计算，重置不是到期。')));
}
function meterSide(x) {
  const u = x.activity_usage;
  if (!u || u.reason) return null;
  if (u.ark) return {text: arkProducts[u.ark.product] || '模型资源包', small: arkOld(u) ? '旧快照' : '查看用量', faint:true};
  const text = known(u.requests) ? inUnit(u.requests, '次') : known(u.tokens) ? inUnit(u.tokens, 'tokens') : known(u.remaining_requests) ? '余 ' + inUnit(u.remaining_requests, '次') : '输出 ' + inUnit(u.output, 'tokens');
  return {text, small: (meterOld(u) ? '旧数据 · ' : '') + u.period, faint: true};
}
const meterOld = u => !Number.isFinite(Date.parse(u.at)) || Date.now() - Date.parse(u.at) > 86400000;
function meterHint(x) {
  const u = x.activity_usage;
  if (u) return u.reason || (meterOld(u) ? '旧数据 · ' : '') + u.source + ' · ' + when(u.at);
  if (x.usage_owner_required) return '用量需所有者查看';
  if (x.usage_paused) return '自动查询已关闭';
  if (/gemini/i.test(loginName(x))) return '未接入会话统计，CLI 用 /stats model 查配额';
  return '未接入用量来源';
}
function meterPart(x) {
  const u = x.activity_usage;
  if (!u && (x.usage_reports?.length || x.response_rates?.windows?.length) && !arkBase(x.base_url) && x.service!=='volcengine') return null;
  if (x.service === 'volcengine' || (isKey(x) && arkBase(x.base_url))) {
    const part = arkPart(x);
    if (!u || u.ark || u.reason || x.usage_owner_required || x.usage_paused) return part;
    return h('div', {}, part, meterPart({...x, base_url:'', service:'other'}));
  }
  if (usageOf(x) || (!u && !isLogin(x) && (!isKey(x) || ['ok','stale'].includes((x.view.balance || {}).state)))) return null;
  const hint = !u && !x.usage_owner_required && !x.usage_paused && !isLogin(x) && (x.provider === 'gemini' || hostOf(x.base_url || '') === 'generativelanguage.googleapis.com') ? '按 Key 查询请求数需绑定 Google Cloud 项目、Key UID 并授权监控读取。' : meterHint(x);
  return h('section', {class: 'part'}, secHead('用量', u && u.period || ''),
    u && !u.reason ? [['请求次数','requests'],['Token 数','tokens'],['输入 Token','input'],['输出 Token','output'],['剩余请求','remaining_requests']].filter(([,k]) => known(u[k])).map(([name,k]) => cellOf(name, u[k].toLocaleString('en-US'))) : null,
    h('p', {class:'foot'}, hint + (u && !u.reason ? '。只统计此来源，不代表全账号余额。' : '')),
    (!u || u.reason || u.source === '钥匙库实测') && !x.usage_owner_required && !x.usage_paused ? h('p', {class:'foot', style:'overflow-wrap:anywhere'}, '用量绑定文件：' + x.id + '.json') : null);
}
function amount(x) {
  if (usageOf(x)) return usageSide(x);
  const b = x.view.balance, q = quotaOf(x), free = freeLeft(x);
  if (free !== null && !(q.spendable && q.spendable.value > 0)) return {text: free + ' 次', small: '今天免费的', faint: true};
  // Percentages, estimates and copied bills: only the newer figure knows them.
  if (q && q.unconfirmed) return {text: '没确认', small: '', faint: true};
  if (q && q.spendable && (q.estimated || q.bill_at || !UNITS.includes(q.spendable.unit))) return {text: measure(q.spendable.unit, q.spendable.value), small: relay(x) ? '没核实' : q.estimated ? '估算' : q.bill_at ? '抄来的账单' : PART[q.bound_by] || q.bound_by, faint: relay(x) || q.estimated};
  if (!b || !isKey(x) || !['ok', 'stale'].includes(b.state)) return null;
  if (x.view.state === 'arrears' && !b.money) return null;
  const text = nonMoney(x) || (typeof b.money === 'number' && b.unit ? amountText(b.unit, b.money) : b.text.replace(/^自报\s*/, '').replace(/^(能花|剩)\s*/, '')), dryKey = low(x) && x.view.state === 'good';
  return {text, small: b.state === 'stale' ? '旧数据' : relay(x) ? '没核实' : dryKey ? '快没钱了' : '', low: dryKey, faint: relay(x) || b.state === 'stale'};
}

// ---------- what a key can really spend (quota_view, from the Mac); nothing here shows when an older Mac does not send it ----------

const quotaOf = x => isKey(x) && x.quota_view && Array.isArray(x.quota_view.parts) ? x.quota_view : null;
const measure = (unit, n) => unit === 'USD' || unit === 'CNY' ? amountText(unit, n) : unit === '%' ? Math.round(n * 10) / 10 + '%' : n.toLocaleString('en-US') + ' ' + (unit || '');
// The Mac's one sentence, with its figure written the way money is written here and the insiders' words swapped.
const SAID = [[/需要补充只读账单/, '官方不让钥匙查余额，要去官网抄一个数'], [/剩余额度未知，请看最近实测结果/, '还剩多少不知道，看最近一次试用'], [/没有可核实的用量来源/, '没有能查的余额'], [/暂无可比额度/, '它没说还剩多少'],
  [/^中转自报（没核实）/, '中转站自己说，'], [/^中转自报，没核实；/, '中转站的余额没法核实，'], [/本机估算/g, '估算'], [/导入账户余额/g, '你抄来的账单'], [/生效预算/g, '预算'], [/钥匙或预算/g, '钥匙上限或预算'], [/^付费过，账户已透支/, '充过钱，现在欠费了'], [/^付费过，余额为零，只能尝试免费模型/, '充过钱，现在余额是零，只能试试免费模型'], [/^额度没确认，请刷新$/, '额度没确认，再查一次才知道'], [/^额度已重置或过期，待查$/, '额度到点重置了，再查一次才知道'],
  [/个人用量读取关闭，暂无可确认归属的本机事件/, '个人登录的用量不读，免得算到别人头上']];
function headline(x) {
  const q = quotaOf(x);
  if (usageOf(x) || !q || !q.headline) return '';
  const s = q.spendable, text = s ? q.headline.replace(/(?:-?[\d.]+(?:e[+-]?\d+)?) (?:USD|CNY|%|次|站点额度|站点单位|token)/, measure(s.unit, s.value)) : q.headline;
  return SAID.reduce((t, [from, to]) => t.replace(from, to), text);
}

// The four kinds of OpenRouter key the owner asked for, and the one that cannot be told.
const TIERS = [['paid_funded', '付费，有钱能花', '能花', 'good'], ['paid_limited', '付费，被上限卡住', '卡住', 'limited'], ['paid_empty', '充过钱，现在没了', '花完', 'arrears'], ['free_only', '只有免费模型', '免费', 'free'], ['unknown', '没确认', '', 'untested']];
const tierOf = x => { const q = quotaOf(x); return !q || !q.access_state || x.view.state === 'dead' ? '' : q.access_state; };
const inTier = (list, tier) => list.filter(x => tierOf(x) === tier);
const partOf = (x, name) => { const q = quotaOf(x); return (q && q.parts.find(p => p.name === name)) || {}; };
// Free models still answer an account at zero; one below zero may be turned away, so nothing is promised there.
const freeLeft = x => { const q = quotaOf(x), day = q && q.account_type && q.account_type.free_daily, wallet = partOf(x, '账户余额').remaining; return ['free_only', 'paid_empty'].includes(tierOf(x)) && day && known(day.left) && !(known(wallet) && wallet < 0) ? day.left : null; };
const tierLine = list => TIERS.slice(0, 4).map(([k, , word]) => [word, inTier(list, k).length]).filter(t => t[1]).map(([word, n]) => word + ' ' + n);

const KIND_WORD = {paid: '付费账号', free: '免费账号'};
const kindWord = x => { const q = quotaOf(x); return !q || relay(x) || usageOf(x) ? '' : KIND_WORD[(q.account_type || {}).kind] || '付没付费没确认'; };
function stateWord(x) {
  if (usageOf(x)) return usageState(x).say;
  const v = x.view, tier = tierOf(x), q = quotaOf(x);
  if (v.state === 'good' && v.flagship) return '最好的模型能用';
  if (tier === 'paid_empty' && partOf(x, '账户余额').remaining < 0) return '欠费了，免费模型也可能被拒';
  if (stand(x) === 'free') return '只有免费模型';
  if (tier === 'paid_empty' && v.state === 'limited') return '余额是零';
  if (tier === 'paid_limited' && q.spendable && q.spendable.value <= 0) return '被上限卡住';
  return WORD[v.state];
}

// When something comes back, in this phone's own time.
function whenNext(at) {
  const d = new Date(at), days = dayOf(d.getTime() / 1000) - today();
  return isNaN(d) ? '' : (days === 0 ? '今天' : days === 1 ? '明天' : days === -1 ? '昨天' : (d.getMonth() + 1) + '月' + d.getDate() + '日') + ' ' + d.getHours() + ':' + String(d.getMinutes()).padStart(2, '0');
}
const SCOPE = {workspace: '整个组织的预算', workspace_default_member: '组织给成员的预算', workspace_default_key: '组织给钥匙的预算', member: '你在组织里的预算', api_key: '这把的预算'};
const PART = {'账户余额': '账户里的钱', '钥匙上限': '这把的上限', '免费模型每日次数': '免费模型，今天', '本机估算': '估算还剩', '导入账户余额': '你抄来的账单', '钥匙额度': '这把的额度', '钥匙': '这把的额度', '账户': '账户里的钱', '5h': '5 小时', '1d': '每天', '7d': '每周', daily: '每天', weekly: '每周', monthly: '每月'};
const CYCLE = {daily: '每天', weekly: '每周', monthly: '每月'};
const partName = p => p.name === '生效预算' ? SCOPE[p.scope] || '预算' : PART[p.name] || plain(p.name);

// The vendor contradicts itself (not merely an old reading): then no amount of money is shown anywhere for this key.
const clashing = q => !!q && q.unconfirmed === true && !/过期或跨过/.test((q.warnings || []).join());

// One limit: what is left of it, how much there was, when it comes back; and which one is the tightest.
function partRow(p, q, tight) {
  if (clashing(q) && UNITS.includes(p.unit)) return known(p.remaining) || known(p.total) ? h('div', {class: 'limit'}, h('div', {class: 'limit-line'}, h('span', {class: 'limit-name'}, partName(p)), h('b', {class: 'faint'}, '没确认'))) : null;
  const left = known(p.remaining), open = p.unlimited === true, day = p.name === '免费模型每日次数', cap = p.name === '钥匙上限', gone = left && p.remaining <= 0;
  if (!left && !open && !known(p.total) && !(cap && known(p.used))) return null;
  const bar = h('i', {class: gone || tight && p.remaining / p.total < .2 ? 'low' : tight ? 'soon' : ''}), share = left && known(p.total) && p.total > 0 ? Math.max(0, Math.min(1, p.remaining / p.total)) : null;
  if (share !== null) bar.style.width = Math.max(gone ? 0 : 2, share * 100) + '%';
  const late = p.reset_at && new Date(p.reset_at) <= new Date();
  const never = q.access_state === 'free_only' && p.name === '账户余额' && !(p.total > 0);
  const more = never ? '从没充过' : [p.unit === '%' || !known(p.total) ? '' : cap ? (CYCLE[p.reset_cycle] || '一共') + '最多 ' + measure(p.unit, p.total) : '共 ' + measure(p.unit, p.total),
    // A key's running total is not what it used of a daily or weekly limit, so the two are never set against each other.
    known(p.used) && p.used > 0 && p.unit !== '%' && !day ? (cap ? '一直以来用了 ' : '用了 ') + measure(p.unit, p.used) : '',
    p.reset_at ? late ? '该恢复了，刷新看看' : whenNext(p.reset_at) + ' 恢复' : cap && CYCLE[p.reset_cycle] ? CYCLE[p.reset_cycle] + '重新算' : '',
    p.expires_at ? whenNext(p.expires_at) + ' 到期' : '', day ? '同一个账号的几把共用' : ''].filter(Boolean).join('，');
  return h('div', {class: 'limit' + (tight ? ' tight' : '')},
    h('div', {class: 'limit-line'}, h('span', {class: 'limit-name'}, partName(p)), tight ? h('em', {}, gone || q.access_state === 'paid_limited' ? '卡在这里' : '先到头的是这项') : null,
      h('b', {class: gone && !never ? 'gone' : ''}, open ? '没设上限' : left ? measure(p.unit, p.remaining) : '没读到')),
    share !== null ? h('span', {class: 'track'}, bar) : null, more ? h('small', {}, more) : null);
}

const QUIET = [[/^免费次数按 UTC 换日/, ''], [/^中转自报，没核实$/, ''], [/^只扣手填的本机可见累计消费；其他设备及后续用量未计入$/, '只扣了你填的那笔消费，别的设备和以后花的没算进去。'], [/^没有同周期消费读数，不把充值额当余额$/, '还没填花了多少，所以算不出剩多少。'],
  [/^用户导入的账户快照，不代表每个模型都能用$/, '这是你抄来的数，24 小时内有效，不代表每个模型都能用。'], [/^导入账单已过期或时钟异常$/, '你抄的账单超过一天了，重新抄一次才算数。'], [/^账户来自手工导入，与钥匙读数可能不同步$/, '账户里的钱是你抄来的，可能和现在差一点。'],
  [/^读数已过期或跨过重置点，请刷新$/, '这是过时的数，点“免费测一下”重新查。'], [/^账户为负，免费模型也可能被拒/, '账户欠费了，连免费模型也可能被拒，充值后才稳。'], [/^不同币种分列，不折算$/, '两种钱分开算，不折算。'],
  [/^归属未确认，可能同一账户，不能逐把相加$/, '可能和别的几把是同一个账号，钱别加在一起算。'], [/^is_free_tier 与累计充值矛盾，没确认$/, '官方给的两个数对不上：是不是免费账号，和充没充过钱。先不报能花多少。'], [/^UTC 日上限已重置，待查$/, '每天的上限早上 8 点重新算，点“免费测一下”再查一次。'],
  [/^预算或有效期无效，没确认$/, '官方给的预算或到期时间不对劲，先不报能花多少。'], [/^币种与已知上限不同，无法估算$/, '你填的币种和已知的上限不一样，估不出来。'], [/^已知上限用完，未推算账户余额$/, '这把的上限已经用完，账户里还有多少没去猜。']];
const ALARM = [[/^原有模型至少一半消失$/, q => '模型少了一大半' + (known(q.previous_models) && known(q.current_models) ? '：上次 ' + q.previous_models + ' 个，这次 ' + q.current_models + ' 个' : '')], [/^连续三次失败$/, () => '最近三次试用都没通过'], [/^原能读余额，现在失败$/, () => '以前能读到余额，现在读不到了'], [/^扣费偏离约定倍率$/, () => '扣的钱和约定的不一样']];
const isAlarm = text => ALARM.some(([test]) => test.test(text));
const notesOf = q => (q.warnings || []).filter(w => !isAlarm(w)).map(w => { const hit = QUIET.find(([test]) => test.test(w)); return hit ? hit[1] : plain(w); }).filter(Boolean);

// What to do when the vendor will not say: the Mac's own steps, in the order they are done here.
const needSteps = q => (q.needs || []).map(t => t.replace(/^在对应控制台查看：组织管理员创建的调用钥匙.*/, '打开 OpenRouter 官网的 Credits 页面，看账户余额。账号是组织的，就请管理员看一眼。').replace(/^在对应控制台查看：/, '打开它家官网的控制台，找到：').replace(/^只导入同账户的数字、币种和时间，不上传管理钥匙。$/, '回到这里点“自己补一个数”，抄上金额和时间。只抄数字，别贴管理密钥。'));

// Keys nobody can tell apart by account: the Mac then counts the smaller figure instead of adding them up, and the page says so.
const UNSURE_OWNER = /归属未确认/;
function sharedVendors() {
  const held = entries().filter(x => official(x) !== null && x.view.state !== 'dead' && !x.view.copy), odd = held.filter(x => ((quotaOf(x) || {}).warnings || []).some(w => UNSURE_OWNER.test(w))).map(x => x.view.vendor);
  return new Set(odd.filter(name => held.filter(x => x.view.vendor === name).length > 1));
}
function sharedNote(only) {
  const names = [...sharedVendors()].filter(n => !only || n === only), part = open => names.filter(n => unsummed(n) === open).join('、'), open = part(true), least = part(false), who = n => only ? '有几把' : n + ' 有几把';
  return [least ? who(least) + '可能是同一个账号，按少的算，没加在一起' : '', open ? who(open) + '可能是同一个账号，合计先不报' : ''].filter(Boolean).join('。');
}
// The Mac adds a bill the owner copied by hand to the official total; the page says which part of it that is.
function copiedNote(only) {
  const names = [...new Set(entries().filter(x => { const q = quotaOf(x); return q && q.bill_at && q.grade === 'A' && !relay(x) && x.view.state !== 'dead' && (x.quota || {}).state !== 'available' && (!only || x.view.vendor === only); }).map(x => x.view.vendor))];
  return names.length ? (only ? '这个数' : '其中' + names.join('、') + '的') + '是你抄来的账单，24 小时内有效' : '';
}
const totalNotes = only => [sharedNote(only), copiedNote(only)].filter(Boolean).map(t => h('p', {class: 'said'}, t));
// The smallest of them can be an empty one. A zero next to keys that do hold money would be a wrong answer, so none is given.
const unsummed = name => !!(data.summary.vendors.find(g => g.name === name) || {}).unsummed;
function settleShared() {
  const names = sharedVendors();
  for (const g of data.summary.vendors) if (names.has(g.name)) for (const u of UNITS) if (g.money[u] === 0 && entries().some(x => x.view.vendor === g.name && x.view.balance.unit === u && official(x) > 0 && x.view.state === 'good')) { g.money = {...g.money}; delete g.money[u]; g.unsummed = u; }
}

const canFill = x => { const q = quotaOf(x); return !!q && modern !== false && !!x.testable; };
function quotaBlock(x) {
  const q = quotaOf(x), named_ = q.parts.findIndex(p => p.name === q.bound_by && known(p.remaining)), first = named_ < 0 && q.spendable ? q.parts.findIndex(p => p.unit === q.spendable.unit && p.remaining === q.spendable.value) : named_, rivals = q.spendable ? q.parts.filter(p => p.unit === q.spendable.unit && known(p.remaining)).length : 0;
  const rows = q.parts.map((p, i) => partRow(p, q, i === first && q.access_state !== 'free_only' && (rivals > 1 || p.remaining <= 0))).filter(Boolean), steps_ = needSteps(q), notes = notesOf(q);
  const stuck = tierOf(x) === 'paid_limited' ? q.bound_by === '生效预算' ? '账户里还有钱，是预算不够。要多花，请组织管理员在 OpenRouter 官网调高预算。' : '账户里还有钱，是这把的上限不够。去 OpenRouter 官网，在 Keys 页面把这把的上限调高。' : '';
  const daily = known(q.usage_daily) && q.usage_daily > 0 ? '今天花了 ' + amountText('USD', q.usage_daily) + '（从早上 8 点算）' : '';
  if (!rows.length && !steps_.length && !notes.length && !canFill(x)) return null;
  return h('section', {class: 'part quota'}, secHead('还能花多少', q.estimated ? '估算' : relay(x) ? '没核实' : ''),
    stuck ? h('p', {class: 'todo'}, stuck) : null, rows,
    steps_.length && !q.spendable ? [h('p', {class: 'verdict-line'}, '想知道还剩多少，照着做：'), steps(steps_)] : null,
    [daily, ...notes].filter(Boolean).map(t => h('p', {class: 'foot'}, t)),
    canFill(x) ? h('button', {class: 'line act', onclick: () => fillSheet(x.id)}, icon('note'), h('span', {class: 'line-text'}, h('b', {}, '自己补一个数'), h('small', {}, '填充值额做估算' + (relay(x) ? '' : '，或者抄官网账单上的余额'))), glyph('next')) : null);
}

// What is known of one model: opened or not, free allowance, last try; for a relay also speed, steadiness and likeness.
function modelFacts(m) {
  const s = m.stability, f = m.fingerprint, tried = m.status && m.status !== '未实测';
  return [tried ? m.status.replace('实测成功', '试过能用').replace('实测失败', '试过，没通过') : '', m.enabled === true ? '已开通' : m.enabled === false ? '没开通' : '', m.free_tokens !== null && m.free_tokens !== undefined ? '免费量还剩 ' + Number(m.free_tokens).toLocaleString('en-US') : '',
    known(m.first_ms) ? '第一个字 ' + seconds(m.first_ms) : '', s && known(s.sent) ? s.sent + ' 次成了 ' + s.ok + ' 次' + (s.breaks ? '，断了 ' + s.breaks + ' 次' : '') : '', f ? '型号' + f.label : ''].filter(Boolean);
}
const modelBad = m => /失败|欠费|未开通/.test(m.status || '') || m.enabled === false || !!(m.fingerprint && m.fingerprint.label === '不像') || !!(m.stability && known(m.stability.success_rate) && m.stability.success_rate < .8);
const modelRow = (x, m) => h('button', {class: 'line', onclick: () => openModel(x.id, m.model)}, h('i', {class: 'dot ' + (modelBad(m) ? 's-dead' : /成功/.test(m.status || '') ? 's-good' : m.fingerprint && m.fingerprint.label === '存疑' ? 's-limited' : 's-untested')}),
  h('span', {class: 'line-text'}, h('b', {class: 'mono'}, m.model), h('small', {}, modelFacts(m).join('，') || (m.listed === false ? '名单里没有了' : '还没试过'))), glyph('next'));

function modelsBlock(x) {
  const q = quotaOf(x), list = (q.models || []).filter(m => modelFacts(m).length);
  return list.length ? h('section', {class: 'part'}, secHead('各个模型', '看全部', () => labSheet(x.id)), h('p', {class: 'verdict-line'}, '名单里有、开通了、还有免费量、试过能用，是四回事。'), list.slice(0, 5).map(m => modelRow(x, m))) : null;
}

// ---------- a relay's check-up: everything that says whether it can be trusted, in one place ----------

const SENDS = {fingerprint: 2, stability: 5};  // the most requests one tap sends; everything else sends one
const paidWords = n => '最多发 ' + n + ' 次很短的请求，会花一点点钱。';
function auditSaid(a) {
  if (!a) return '';
  if (a.ratio === null || a.ratio === undefined) return '上次没对出来，' + plain(a.reason || '读数不够');
  const n = Number(a.ratio), want = Number(a.expected);
  return (a.unusual ? n > want ? '多扣了' : '扣得比约定少' : '和约定的一样') + '：实际是公开价的 ' + n.toFixed(2) + ' 倍' + (want ? '，约定 ' + want + ' 倍' : '');
}
function alarms(q) {
  const named = (q.models || []).flatMap(m => [m.fingerprint && m.fingerprint.label === '不像' ? m.model + ' 不像它说的那个型号' : '', m.stability && known(m.stability.success_rate) && m.stability.success_rate < .8 ? m.model + ' 不稳，' + m.stability.sent + ' 次只成了 ' + m.stability.ok + ' 次' : '']).filter(Boolean);
  return [...(q.warnings || []).filter(isAlarm).map(w => ALARM.find(([test]) => test.test(w))[1](q)), ...named];
}
function checkup(x) {
  const q = quotaOf(x), wrong = alarms(q), tried = (q.models || []).filter(m => modelFacts(m).length), count = known(q.current_models) ? q.current_models : (x.models || []).length, audit = q.reconciliation;
  const act = (pic, title_, sub, price, run) => h('button', {class: 'line act', onclick: run}, icon(pic), h('span', {class: 'line-text'}, h('b', {}, title_), h('small', {}, sub)), h('span', {class: 'price' + (price === '免费' ? ' free' : '')}, price), glyph('next'));
  return h('section', {class: 'part checkup'}, secHead('中转站体检'),
    h('p', {class: 'verdict-line' + (wrong.length ? ' up' : '')}, wrong.length ? wrong.length + ' 处不对劲' : tried.length || audit ? '试过的没发现异常' : '还没体检过，先看看它有哪些模型'),
    wrong.length ? h('ul', {class: 'alarms'}, wrong.map(t => h('li', {}, t))) : null,
    tried.slice(0, 4).map(m => modelRow(x, m)),
    act('list', count ? '名单里有 ' + count + ' 个模型' : '它有哪些模型', [known(q.previous_models) ? '上次 ' + q.previous_models + ' 个' : '', q.family ? '接口像 ' + q.family.replace(/ (兼容|用户接口)$/, '') + '，不代表就是它' : '点一个可以单独测'].filter(Boolean).join('，'), '免费', () => labSheet(x.id)),
    act('server', '有没有多扣钱', auditSaid(audit) || '发一次短请求，看扣的钱对不对', '最多 1 次', () => auditSheet(x.id)),
    act('spark', '更多检查', '稳不稳、型号真不真、快不快', '花一点钱', () => testSheet(x.id)),
    h('p', {class: 'foot'}, '中转站说的数都没核实。体检只代表试的那几次，证明不了它背后是谁。'));
}

// ---------- numbers the owner fills in ----------

const tick = (label, on) => { const box = h('input', {type: 'checkbox', checked: on}); return [h('label', {class: 'agree'}, box, h('span', {}, label)), box]; };
const labelBox = (label, control) => h('label', {class: 'fieldset'}, h('span', {}, label), control);
const numberBox = more => h('input', {type: 'text', inputmode: 'decimal', autocomplete: 'off', ...more});  // its name is the label around it
const unitBox = (list, value) => { const el = h('select', {}, list.map(u => h('option', {value: u}, MONEY_NAME[u]))); el.value = value; return el; };
const numeric = el => { const t = el.value.replace(/[,，¥$\s]/g, ''); return /^\d+(\.\d+)?$/.test(t) && Number(t) <= 1e12 ? Number(t) : null; };
const siteHost = x => { try { return new URL(x.base_url).hostname; } catch (e) { return ''; } };

// The Mac takes a number or a test only for the key exactly as the owner last saw it. The mark is read when the sheet opens
// and goes along with what is sent; an older Mac has no such mark and must not be given one.
const STALE = '这把刚更新过，请看一眼再确认';
const seal = x => { const q = x && quotaOf(x); return q ? q.version || null : undefined; };
async function sealed(path, version, body) {
  if (version === null) throw Object.assign(new Error(STALE), {status: 409, stale: true});  // nothing to vouch for: nothing is sent
  try { return await call(path, version === undefined ? body : {...body, version}); } catch (e) {
    if (e.status === 409 && /刷新后重新确认/.test(e.message)) { e.stale = true; e.message = STALE; }
    else if (e.status === 409 && /可比读数|绑定已改变/.test(e.message)) e.message = '没对出来：前后两次余额比不了，或者这把刚改过。钱可能已经扣了，先别急着再试。';
    throw e;
  }
}
// Read everything again and hand back the entry as it is now. What was asked for is never sent again by itself.
async function reread(id) {
  delete lab[id];
  await load(true);
  if (!byId(id)) { closeModal(); toast('这把已经不在库里了', 'bad'); return null; }
  return byId(id);
}
const whose = x => h('p', {class: 'whose'}, h('b', {}, full(x)), x.base_url ? h('span', {}, x.base_url.replace(/^https:\/\//, '')) : null);

function fillSheet(id, mode, kept) {
  const x = byId(id), q = x && quotaOf(x);
  if (!q) return closeModal();
  const version = kept && 'version' in kept ? kept.version : seal(x);
  const billable = !relay(x), router = siteHost(x) === 'openrouter.ai', now = mode || (billable && (q.needs || q.bill_at) ? 'bill' : 'estimate'), note = h('p', {class: 'problem', role: 'alert', hidden: true});
  const fail_ = text => { note.textContent = text; note.hidden = !text; }, fail = text => { fail_(text); modal.querySelector('.panel-body').scrollTop = 0; };
  const unit = unitBox(router ? ['USD'] : UNITS, router ? 'USD' : (q.spendable && UNITS.includes(q.spendable.unit) ? q.spendable.unit : 'CNY')), value = numberBox(), spent = numberBox(), at = h('input', {type: 'datetime-local'});
  const [sameLine, same] = tick('这份账单就是这把钥匙的账号');
  const d = new Date(); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); at.value = d.toISOString().slice(0, 16);
  if (kept) { value.value = kept.value; spent.value = kept.spent; at.value = kept.at; if ([...unit.options].some(o => o.value === kept.unit)) unit.value = kept.unit; if (kept.note) fail_(kept.note); }
  const typed = () => ({unit: unit.value, value: value.value, spent: spent.value, at: at.value});
  const save = h('button', {class: 'btn', onclick: async () => {
    const n = numeric(value), used = spent.value.trim() ? numeric(spent) : undefined, stamp = new Date(at.value);
    if (n === null) return fail('金额只填数字，比如 32 或 32.5。');
    if (used === null) return fail('花了多少也只填数字，不知道就空着。');
    if (now === 'bill' && !same.checked) return fail('要先确认账单和钥匙是同一个账号。');
    if (now === 'bill' && (isNaN(stamp) || stamp > new Date() || new Date() - stamp > 86400000)) return fail('时间要在 24 小时以内，也不能是以后。');
    save.disabled = true;
    try {
      const out = await sealed('/v5/quota/' + id, version, now === 'bill' ? {what: 'bill', host: siteHost(x), same_account: true, unit: unit.value, value: n, checked_at: stamp.toISOString()} : {what: 'estimate', unit: unit.value, value: n, ...(used === undefined ? {} : {spent: used})});
      if (out.quota_view) x.quota_view = out.quota_view;
      closeModal(); toast('记下了', 'good'); redraw(); load(true);
    } catch (e) {
      if (e.stale) { if (await reread(id) && save.isConnected) fillSheet(id, now, {...typed(), note: STALE}); return; }
      if (e.status === 404 && !await reread(id)) return;
      fail(e.status === 404 ? '当前服务还没有这个功能。' : e.message); save.disabled = false;
    }
  }}, '记下来');
  present(modal, 'form', '自己补一个数', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [
    note, billable ? h('div', {class: 'segmented', role: 'tablist'}, [['bill', '抄官网账单'], ['estimate', '按充值额估算']].map(([k, name]) => h('button', {role: 'tab', 'aria-selected': String(k === now), onclick: () => fillSheet(id, k, {...typed(), version})}, name))) : null, whose(x),
    q.spendable && !q.estimated && !q.bill_at ? h('p', {class: 'foot'}, relay(x) ? '中转站现在报了余额，你填的数要等它读不到时才用。' : '现在读得到真余额，你填的数要等读不到时才用。') : null,
    now === 'bill' ? h('div', {class: 'form'}, needSteps(q).length ? steps(needSteps(q).slice(0, 1)) : null, labelBox('哪种钱', unit), labelBox('账单上现在能用的余额', value), labelBox('你看账单的时间', at), sameLine, h('p', {class: 'foot'}, '填能用的余额，不是一共充了多少。只抄数字，别贴管理密钥。过 24 小时会失效，要重新抄。'))
      : h('div', {class: 'form'}, labelBox('哪种钱', unit), labelBox('一共充了多少，或者上限是多少', value), labelBox('这段时间花了多少（不知道就空着）', spent), h('p', {class: 'foot'}, '用充的减去花的，会标明是估算。以后花的不会自动扣，要自己再填。没填花了多少，就只记上限，不报剩多少。')),
    save], closeModal, modal.dataset.view !== 'form');
}

// Does the relay take what it says? One short request, between two free looks at the same balance.
function auditSheet(id, model, said) {
  const x = byId(id), q = x && quotaOf(x), version = seal(x);
  if (!q) return closeModal();
  const names = (x.models || []).filter(m => !/embed|whisper|tts|image|rerank|moderation/i.test(m)), kept = picks['audit:' + id] || {}, note = h('p', {class: 'problem', role: 'alert', hidden: !said}, said || '');
  const left = {left: h('button', {class: 'tool', onclick: closeModal}, '关闭')};
  if (!q.family || !names.length) return present(modal, 'audit', '有没有多扣钱', left, h('p', {class: 'none'}, names.length ? '这家没给能前后对照的余额，这一项查不了。' : '还没有模型名单，先去“它有哪些模型”问一次。'), closeModal, true);
  const fail = text => { note.textContent = text; note.hidden = !text; modal.querySelector('.panel-body').scrollTop = 0; };
  const pick_ = h('select', {}, names.map(m => h('option', {value: m}, m))), unit = unitBox(UNITS, kept.unit || (q.spendable && UNITS.includes(q.spendable.unit) ? q.spendable.unit : 'USD'));
  pick_.value = [model, kept.model].find(m => names.includes(m)) || names[0];
  const input = numberBox({value: kept.input || ''}), output = numberBox({value: kept.output || ''}), times = numberBox({value: kept.times || '1'}), source = h('input', {type: 'url', value: kept.source || '', placeholder: 'https://'});
  const fine = h('select', {}, [['0.01', '2 位'], ['0.0001', '4 位'], ['0.000001', '6 位或更多']].map(([v, t]) => h('option', {value: v}, t)));
  fine.value = kept.fine || '0.000001';
  const [aloneLine, alone] = tick('这几分钟只有我在用这把'), [fastLine, fast] = tick('这家扣费马上就能看到'), [flatLine, flat] = tick('按普通的输入、输出收费，没有套餐');
  const audit = q.reconciliation, go = h('button', {class: 'btn', onclick: async () => {
    const a = numeric(input), b = numeric(output), c = numeric(times);
    Object.assign(picks, {['audit:' + id]: {model: pick_.value, unit: unit.value, input: input.value, output: output.value, times: times.value, source: source.value.trim(), fine: fine.value}});
    if (a === null || b === null || !(a + b > 0)) return fail('两个价格都要填数字。');
    if (!c) return fail('倍率填数字，没说好就填 1。');
    if (!/^https:\/\/\S+$/.test(source.value.trim())) return fail('公开价的网址要以 https:// 开头。');
    if (!alone.checked || !fast.checked || !flat.checked) return fail('三条都符合才对得准，不符合就别测，免得白花钱。');
    if (!await ask({title: '对一次账？', message: '用 ' + pick_.value + ' ' + paidWords(1) + '前后各看一次余额，不花钱。万一第二次没看到，钱可能已经扣了，不会自动再试。', ok: '花钱测'})) return;
    go.disabled = true; go.replaceChildren(h('i', {class: 'spin'}), '正在对…'); fail('');
    try {
      if (seal(byId(id)) !== version) throw Object.assign(new Error(STALE), {stale: true});
      await freeTest(x).catch(e => { if (!/今天已检查/.test(e.message)) throw e; });  // looked at earlier today is just as good
      // free: today's look at how this relay prices its balance; without it there is nothing to compare, and nothing is sent
      const out = await sealed('/v5/quota/' + id, version, {what: 'reconcile', model: pick_.value, isolated: true, instant_settlement: true, confirm_paid: true, tariff: {source: source.value.trim(), unit: unit.value, input_per_million: a, output_per_million: b, resolution: Number(fine.value), multiplier: c, plain_tokens: true}});
      await load(true);
      if (modal.dataset.view === 'audit') auditSheet(id);
      toast(auditSaid(out.reconciliation).split('：')[0], out.reconciliation && out.reconciliation.unusual === false ? 'good' : '');
    } catch (e) {
      if (e.stale) { if (await reread(id) && go.isConnected) auditSheet(id, pick_.value, STALE); return; }
      go.disabled = false; go.replaceChildren('对一次账'); fail(e.message);
    }
  }}, '对一次账');
  present(modal, 'audit', '有没有多扣钱', left, [note, whose(x),
    audit ? h('div', {class: 'result ' + (audit.unusual ? 'bad' : audit.ratio ? 'good' : '')}, auditSaid(audit) + '。' + (audit.model ? audit.model + '，' : '') + (audit.checked_at ? when(audit.checked_at) : '')) : null,
    h('p', {class: 'foot'}, '拿公开价和它实际扣的钱比一比，只代表这一次。'),
    h('div', {class: 'form'}, labelBox('用哪个模型', pick_), labelBox('哪种钱', unit), labelBox('公开价：输入每百万字（token）', input), labelBox('公开价：输出每百万字（token）', output), labelBox('在哪看到的公开价', source), labelBox('和中转站说好的倍率', times), labelBox('它后台的余额能看到几位小数', fine), aloneLine, fastLine, flatLine),
    go], closeModal, modal.dataset.view !== 'audit');
}

// One mark for a vendor: its own logo where we ship one (see style.css), otherwise a tile in the same style.
const BRANDS = {Anthropic: 'anthropic', OpenAI: 'openai', OpenRouter: 'openrouter', DeepSeek: 'deepseek', '智谱 GLM': 'zhipu', Kimi: 'kimi',
  '阿里百炼': 'qwen', MiniMax: 'minimax', '腾讯混元': 'hunyuan', '火山方舟': 'doubao', Gemini: 'gemini', xAI: 'grok', NVIDIA: 'nvidia',
  Mistral: 'mistral', Perplexity: 'perplexity', '书生 InternAI': 'internlm', Groq: 'groq', '硅基流动': 'silicon', '百度千帆': 'wenxin',
  '讯飞星火': 'spark', GitHub: 'github', Cloudflare: 'cloudflare', AWS: 'aws', 'Hugging Face': 'huggingface'};
function mark(x, large) {
  if (rich() && !isAi(x)) return otherMark(x);
  const name = x.view.vendor, brand = BRANDS[name];
  const cls = 'mark' + (large ? ' large' : '');
  if (brand && x.kind !== 'password' && x.kind !== 'note') return h('span', {class: cls + ' m-' + brand, 'aria-hidden': 'true'}, h('i', {class: 'brand b-' + brand}));
  if (x.kind === 'password') return h('span', {class: cls + ' solid t-blue', 'aria-hidden': 'true'}, icon('person'));
  if (x.kind === 'note') return h('span', {class: cls + ' solid t-amber', 'aria-hidden': 'true'}, icon('note'));
  if (x.kind === 'token') return h('span', {class: cls + ' solid t-gray', 'aria-hidden': 'true'}, icon('key'));
  // A relay or an unknown site: its first letter, coloured by its address so the same site always looks the same.
  const host = hostOf(x.base_url || '') || x.label;
  const word = host.split('.').filter(p => !['api', 'www', 'ai', 'com'].includes(p))[0] || host;
  const hue = [...host].reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 7) % 6;
  return h('span', {class: cls + ' solid t-' + hue, 'aria-hidden': 'true'}, h('b', {}, word.slice(0, 1).toUpperCase()), icon('server'));
}

function status(x) {
  const v = x.view;
  if (running(x)) return h('span', {class: 'st busy'}, h('i', {class: 'spin'}), x.probe_now && x.probe_now.state === 'queued' ? '排队中' : '正在测');
  return h('span', {class: 'st'}, h('i', {class: 'dot s-' + (usageOf(x) ? usageState(x).dot : stand(x))}), usageOf(x) ? h('span', {class: 'all'}, phrases(usageShort(x))) : stateWord(x), v.copy ? h('em', {}, '重复') : null);
}

// ---------- rows ----------

const copyable = x => x.kind !== 'account' && x.kind !== 'membership' && x.view.state !== 'dead' && (stand(x) === 'free' ? freeLeft(x) !== 0 : stand(x) !== 'arrears' || freeLeft(x) > 0);

// inside: the row sits under its vendor's own heading, so neither the logo nor the vendor's name is said again.
function row(x, inside) {
  const plain_ = rich() && !isAi(x), money = plain_ ? otherSide(x) : amount(x) || meterSide(x), picked = chosen.has(x.id), stuck = x.view.state !== 'good', lone = inside && !named(x) && !!tail(x), own = plain_ ? otherName(x, inside) : null;
  const main = h('button', {class: 'row-main', 'aria-current': wide.matches && selected === x.id ? 'true' : null,
    'aria-pressed': picking ? String(picked) : null},
    picking ? h('span', {class: 'tick' + (picked ? ' on' : ''), 'aria-hidden': 'true'}, picked ? glyph('check') : null) : null,
    inside ? null : mark(x),
    h('span', {class: 'row-text'},
      h('span', {class: 'name'}, own ? own.name : lone ? '尾号 ' + tail(x) : title(x), !lone && isKey(x) && tail(x) ? h('span', {class: 'tail'}, '尾号 ' + tail(x)) : own && own.tail ? h('span', {class: 'tail'}, own.tail) : null, lockMark(x)),
      plain_ ? otherStatus(x, inside) : status(x),
      // Anywhere but among the usable ones, the row itself says what is wrong.
      stuck && !plain_ && x.view.why && (query || pushed && pushed.why) ? h('span', {class: 'why'}, plain(x.view.why)) : null),
    money ? h('span', {class: 'amount' + (money.low ? ' low' : '') + (money.faint ? ' faint' : '') + (money.uses ? ' uses' : '')}, money.uses || money.text, money.small ? h('small', {}, money.small) : null) : null);
  const copy = picking || !copyable(x) ? null : h('button', {class: 'copy', 'aria-label': copyName(x) + '：' + full(x), title: copyName(x), onclick: e => copySecret(x, e.currentTarget)}, glyph('copy'));
  const holder = h('div', {class: 'row' + (picked ? ' picked' : '') + (plain_ && inside ? ' mate' : ''), 'data-id': x.id},
    picking || wide.matches ? null : h('div', {class: 'row-actions'},
      checkable(x) || payable(x) ? h('button', {class: 'ra test', tabindex: '-1', onclick: () => { closeSwipe(); quickTest(x); }}, icon('bolt'), '测一下') : null,
      x.kind === 'account' || x.kind === 'membership' ? null : h('button', {class: 'ra copy-key', tabindex: '-1', 'aria-label': '复制 ' + full(x), onclick: () => { closeSwipe(); copySecret(x); }}, icon('copy'), '复制')),
    h('div', {class: 'row-line'}, main, copy));
  gestures(holder, main, x);
  return holder;
}

function closeSwipe() {
  if (!openSwipe) return;
  openSwipe.classList.remove('swiped');
  openSwipe.querySelector('.row-line').style.transform = '';
  openSwipe = null;
}

// Tap opens, a swipe to the left or a long press (right click on the Mac) offers copy and test.
function gestures(holder, main, x) {
  const line = holder.querySelector('.row-line');
  let start = null, dx = 0, swiping = false, pressed = null, swallow = false, held = false;
  const cancel = () => { clearTimeout(pressed); pressed = null; };
  main.addEventListener('click', () => {
    if (swallow) { swallow = false; return; }
    if (openSwipe) return closeSwipe();
    if (picking) { chosen.has(x.id) ? chosen.delete(x.id) : chosen.add(x.id); return render(); }
    openEntry(x.id);
  });
  main.addEventListener('contextmenu', e => {
    e.preventDefault();
    if (picking || swallow) return;
    // As on the Mac, what the menu is about becomes the selected row.
    if (wide.matches && !single()) openEntry(x.id);
    quickMenu(x, {x: e.clientX, y: e.clientY});
  });
  main.addEventListener('touchstart', e => {
    swallow = held = false;
    if (picking || e.touches.length !== 1) return;
    start = {x: e.touches[0].clientX, y: e.touches[0].clientY}; dx = 0; swiping = false;
    pressed = setTimeout(() => { swallow = held = true; start = null; quickMenu(x); }, 500);
  }, {passive: true});
  main.addEventListener('touchmove', e => {
    if (!start) return;
    const mx = e.touches[0].clientX - start.x, my = e.touches[0].clientY - start.y;
    if (Math.abs(mx) > 8 || Math.abs(my) > 8) cancel();
    const actions = holder.querySelector('.row-actions');
    if (!actions || start.x < 28) return;
    if (!swiping && Math.abs(mx) > 12 && Math.abs(mx) > Math.abs(my) * 1.4) {
      swiping = true;
      if (openSwipe && openSwipe !== holder) closeSwipe();
      holder.classList.add('swiping');
    }
    if (!swiping) return;
    e.preventDefault();
    const base = holder.classList.contains('swiped') ? -actions.offsetWidth : 0;
    dx = Math.max(-actions.offsetWidth - 30, Math.min(0, base + mx));
    line.style.transform = 'translateX(' + dx + 'px)';
  }, {passive: false});
  const end = e => {
    cancel();
    // Lifting the finger after a long press must not count as a tap on what has just appeared under it.
    if (held && e.cancelable) e.preventDefault();
    if (swiping) {
      swallow = true;
      const width = holder.querySelector('.row-actions').offsetWidth;
      holder.classList.remove('swiping');
      const stay = dx < -width / 2;
      holder.classList.toggle('swiped', stay);
      line.style.transform = stay ? 'translateX(' + -width + 'px)' : '';
      openSwipe = stay ? holder : openSwipe === holder ? null : openSwipe;
      setTimeout(() => { swallow = false; }, 350);
    }
    start = null; swiping = false;
  };
  main.addEventListener('touchend', end);
  main.addEventListener('touchcancel', end);
}

function quickMenu(x, point) {
  if (navigator.vibrate) navigator.vibrate(8);
  menu(full(x), [
    x.kind === 'account' || x.kind === 'membership' ? null : {label: copyName(x), icon: 'copy', run: () => copySecret(x)},
    checkable(x) ? {label: '测一下（不花钱）', icon: 'bolt', run: () => quickTest(x)} : null,
    checkable(x) || payable(x) ? {label: '更多检查…', icon: 'spark', run: () => testSheet(x.id)} : null,
    x.username ? {label: '复制账号', icon: 'person', run: () => copyPlain(x.username)} : null,
    {label: '查看详情', icon: 'next', run: () => openEntry(x.id)},
    {label: '修改', icon: 'note', run: () => openForm(x)},
    {label: '删除', icon: 'out', danger: true, run: () => remove(x)},
  ].filter(Boolean), point);
}

function quickTest(x) {
  if (!checkable(x)) return testSheet(x.id);
  if (running(x)) return;
  toast('正在测 ' + full(x));
  runOne(x, () => freeTest(x), true);
}

// ---------- lists and pages ----------

const groupBox = (title, aside, kids, cls) => h('section', {class: 'part sec' + (cls ? ' ' + cls : '')},
  title ? h('h2', {}, h('span', {}, title), aside ? h('span', {class: 'aside'}, aside) : null) : null,
  h('div', {class: 'group'}, kids));

const empty = (name, title, text, button) => h('div', {class: 'empty'}, h('span', {class: 'empty-icon'}, icon(name)),
  h('h3', {}, title), text ? h('p', {}, text) : null, button || null);

// The coloured top every page opens with: its name, then the answer in words. Its ground is the page's mood.
const pageTop = (title, kids, {lead, cls} = {}) => h('section', {class: 'top page-top' + (cls ? ' ' + cls : '')},
  h('div', {class: 'top-in'}, h('div', {class: 'page-name'}, lead || null, h('h1', {}, title)), kids));

// A long list of things that do not work stays shut until asked for.
function fold(key, label, list, draw, state, {order = best, unit = '', open: from = false} = {}) {
  if (!list.length) return null;
  const was = scrolls['fold:' + key], open = was === undefined ? from : was;
  return h('div', {class: 'fold'},
    h('button', {class: 'more-toggle', 'aria-expanded': String(open), onclick: () => { scrolls['fold:' + key] = !open; renderBody(); if (wide.matches) highlight(); }},
      h('span', {}, state ? h('i', {class: 'dot s-' + state}) : null, label), h('span', {class: 'more-n'}, list.length + unit, glyph('next'))),
    open ? list.slice().sort(order).map(draw) : null);
}

function progressLine() {
  const batch = data.probe_batch;
  if (batch) {
    const done = batch.total - batch.left, fill = h('i', {});
    fill.style.width = Math.round(done * 100 / (batch.total || 1)) + '%';
    return h('div', {class: 'progress', role: 'status'}, h('p', {}, '正在一把把试 ' + done + ' / ' + batch.total + '，关掉也会接着试'), h('div', {class: 'bar'}, fill));
  }
  return busy.has('all') ? h('div', {class: 'progress', role: 'status'}, h('p', {}, h('i', {class: 'spin'}), ' 正在处理…'), h('div', {class: 'bar run'}, h('i', {}))) : null;
}

const HOLDS = [['key', 'AI 钥匙', '自动认出是哪家的，还能查余额'], ['person', '账号密码', '网址、账号、密码一起贴'], ['lock', '令牌', 'GitHub、Cloudflare 这类'], ['note', '备注', '写着“备注：”的那行']];
const HOLDS_ALL = [['key', 'AI 钥匙', '自动认出是哪家的，还能查余额'], ['radar', '测绘平台和会员', 'FOFA、Shodan、ChatGPT Plus，记等级、额度和到期'], ['cloud', '开发和云', 'GitHub、阿里云、域名、支付'], ['bot', '机器人', 'Telegram、Slack、飞书、钉钉'], ['server', '服务器和数据库', 'SSH 私钥、服务器、连接串、证书'], ['person', '账号密码', '网站、两步验证、恢复码、邮箱授权码']];
function addFirst() {
  return h('div', {class: 'front'}, h('section', {class: 'top page-top'}, h('div', {class: 'top-in'},
    h('p', {class: 'big-word'}, '还没有钥匙'), h('p', {class: 'said'}, '把手上的整段贴进来，会自动认、自动归类。'),
    h('button', {class: 'btn', onclick: () => openIntake()}, icon('plus'), '放进第一把'))),
    h('div', {class: 'page-in'}, h('section', {class: 'part'}, h('h2', {}, h('span', {}, '能放什么')),
      (rich() ? HOLDS_ALL : HOLDS).map(([pic, name, text]) => h('div', {class: 'line'}, h('span', {class: 'state-icon p-good'}, icon(pic)), h('span', {class: 'line-text'}, h('b', {}, name), h('small', {}, text)))))));
}

// ---------- trends (GET /v5/insights); everything here is left out when the Mac has no history to give ----------

const vendorTrends = name => ((insights && insights.vendors) || []).filter(v => v.name === name);
const known = n => typeof n === 'number' && isFinite(n);
const amountText = (unit, n) => (n < 0 ? '-' : '') + sign(unit) + Math.abs(n).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
// A money figure set like a price: small sign, large whole part, smaller cents.
function figure(unit, n, cls) {
  const [whole, cents] = Math.abs(n).toFixed(2).split('.');
  return h('span', {class: 'fig' + (cls ? ' ' + cls : ''), role: 'text', 'aria-label': amountText(unit, n)},
    h('i', {'aria-hidden': 'true'}, (n < 0 ? '-' : '') + sign(unit)), h('b', {'aria-hidden': 'true'}, Number(whole).toLocaleString('en-US')), h('i', {'aria-hidden': 'true'}, '.' + cents));
}
// What the account held each day. The newer service keeps that apart from what can be spent right now, which only has today.
const recordOf = t => (t && (t.account_points || t.points)) || [];
const pointsOf = (t, days) => {
  const list = recordOf(t).filter(p => known(p.t) && known(p.value)).sort((a, b) => a.t - b.t);
  return list.length && days ? list.filter(p => p.t >= list[list.length - 1].t - days * 86400) : list;
};
const lasts = n => n < 1 ? '不到 1 天' : '约 ' + Math.floor(n) + ' 天';
// The one full record of a balance, on the vendor's own page: a scale, the days money came in, and any day under the finger.
function trendBlock(t, key, capped) {
  if (!t || !t.currency) return null;
  const unit = t.currency, now = today(), days = scrolls['days:' + key] || 30;
  const at = new Map((recordOf(t).filter(p => known(p.t))).map(p => [dayOf(p.t), known(p.value) ? p.value : null]));
  const pts = [...at].filter(([d, v]) => v !== null && now - d < days).sort((a, b) => a[0] - b[0]).map(([day, value]) => ({day, value, before: at.has(day - 1) ? at.get(day - 1) : null}));
  const pick = n => h('button', {role: 'tab', 'aria-selected': String(days === n), onclick: () => { scrolls['days:' + key] = n; renderBody(); if (openId) refreshDetail(openId); else if (wide.matches) renderDetail(); }}, n + ' 天');
  const left = t.self_reported || capped || !known(t.days_left) ? null : t.days_left, locked = known(t.official_locked) && t.official_locked > .004;
  const say = t.conflict ? sharedVendors().has(t.name) ? '分不清是不是同一个账号，暂时算不出' : '几处读数对不上，暂时算不出' : left !== null ? (left > 365 ? '照这样花，一年也用不完' : left < 1 ? '照这样花，今天就会用完' : '约 ' + dayText(now + Math.floor(left)) + '用完') : t.spent_7d === 0 ? '这周没花钱' : '再记几天就能算出还能用多久';
  const own = t.name && !t.self_reported ? weekOf(t) : null, week = own && own.total !== null ? own.total + own.rest : t.spent_7d, spent = own ? own.days[6].cost : t.spent_today;
  const stat = (label, value) => h('div', {class: 'stat'}, h('span', {}, label), h('strong', {}, value));
  const facts = [known(spent) ? stat(!own && /^UTC/.test(t.spent_today_basis || '') ? '早上 8 点起花了' : t.name && toppedToday(t.name, unit) ? '今天花了（充过值）' : '今天花了', amountText(unit, spent)) : null, known(week) ? stat('近 7 天', amountText(unit, week)) : null, left === null ? null : stat('还能用', left > 365 ? '一年以上' : lasts(left))].filter(Boolean);
  return h('section', {class: 'part trend' + (dry(t) && !t.self_reported ? ' short' : '')},
    h('div', {class: 'trend-head'}, h('h2', {}, (pts.length < 2 || capped) && !t.conflict ? '账户余额变化' : say), at.size > 1 ? h('div', {class: 'segmented small', role: 'tablist'}, pick(7), pick(30)) : null),
    pts.length < 2 ? h('p', {class: 'starting'}, pts.length ? '今天记下 ' + amountText(unit, pts[0].value) + '，明天起就能看到变化。' : '这几天没有记录。') : balanceLine(pts, unit, now),
    facts.length ? h('div', {class: 'stats'}, facts) : null,
    capped || locked ? h('p', {class: 'foot'}, '图里画的是账户余额，' + (locked ? '包括被上限卡住的 ' + amountText(unit, t.official_locked) : '比这把能花的多') + '。') : null);
}
function balanceLine(pts, unit, now) {
  const from = pts[0].day, span = Math.max(1, now - from), high = Math.max(...pts.map(p => p.value)) || 1;
  const step = [1, 2, 2.5, 5, 10].map(n => n * 10 ** Math.floor(Math.log10(high / 3))).find(n => n * 4 >= high) || high / 3, top = step * Math.max(1, Math.ceil(high / step - 1e-9)), marks = [];
  for (let v = 0; v <= top + step / 9; v += step) marks.push(v);
  const x = d => (d - from) / span * 100, y = v => 100 - v / top * 100;
  let d = '', last = null, area = '', start = null;
  for (const p of pts) {  // a day without a reading breaks the line
    const joined = last && p.day - last.day === 1;
    if (!joined && last) area += 'L' + x(last.day) + ' 100L' + x(start) + ' 100Z';
    if (!joined) start = p.day;
    const to = (joined ? 'L' : 'M') + x(p.day).toFixed(2) + ' ' + y(p.value).toFixed(2);
    d += to + (joined ? '' : 'h.01'); area += to; last = p;
  }
  area += 'L' + x(last.day) + ' 100L' + x(start) + ' 100Z';
  const art = svg('svg', {viewBox: '0 0 100 100', preserveAspectRatio: 'none', 'aria-hidden': 'true'}, svg('path', {class: 'area', d: area}), svg('path', {class: 'stroke', d, 'vector-effect': 'non-scaling-stroke'}));
  const put = (el, left, up) => { el.style.left = left + '%'; el.style.top = up + '%'; return el; };
  const pin = h('i', {class: 'pin'}), rule = h('i', {class: 'rule'}), said = h('p', {class: 'read', role: 'status'});
  const came = pts.filter(p => p.before !== null && p.value > p.before);
  const show = p => {
    put(pin, x(p.day), y(p.value)); rule.style.left = x(p.day) + '%';
    const gone = p.before === null ? '' : p.value > p.before ? '充过值，比前一天多 ' + amountText(unit, p.value - p.before) : p.value < p.before ? '比前一天少 ' + amountText(unit, p.before - p.value) : '和前一天一样';
    said.replaceChildren(h('b', {}, amountText(unit, p.value)), h('span', {}, (p.day === now ? '今天' : dayText(p.day)) + (gone ? '，' + gone : '')));
  };
  const plot = h('div', {class: 'plot', role: 'img', tabindex: '0', 'aria-label': '余额从 ' + dayText(from) + ' 的 ' + amountText(unit, pts[0].value) + ' 到现在的 ' + amountText(unit, last.value)},
    marks.map(v => put(h('span', {class: 'grid'}, h('small', {}, sign(unit) + (step < 1 ? v.toFixed(step < .1 ? 2 : 1) : v.toLocaleString('en-US')))), 0, y(v))), art,
    came.map(p => put(h('span', {class: 'came'}, '充值'), x(p.day), y(p.value))), rule, pin);
  const read = e => { const box = plot.getBoundingClientRect(), day = from + (e.clientX - box.left) / box.width * span; show(pts.reduce((a, p) => Math.abs(p.day - day) < Math.abs(a.day - day) ? p : a)); plot.classList.add('live'); };
  plot.addEventListener('pointermove', read); plot.addEventListener('pointerdown', read);
  plot.addEventListener('keydown', e => { const by = {ArrowLeft: -1, ArrowRight: 1}[e.key]; if (!by) return; e.preventDefault(); e.stopPropagation(); at = Math.max(0, Math.min(pts.length - 1, at + by)); show(pts[at]); plot.classList.add('live'); });
  for (const done of ['pointerleave', 'pointercancel', 'blur']) plot.addEventListener(done, () => { at = pts.length - 1; show(last); plot.classList.remove('live'); });
  let at = pts.length - 1;
  show(last);
  const middle = from + Math.round(span / 2);
  return h('div', {class: 'record'}, said, plot, h('div', {class: 'dates', 'aria-hidden': 'true'}, h('span', {}, dayText(from)), span > 3 ? h('span', {}, dayText(middle)) : null, h('span', {}, '今天')));
}

// ---------- the assets, one card per vendor ----------

// Everything that is not dead, grouped by vendor, with the key to reach for first.
function vendorList() {
  const groups = new Map();
  for (const x of core()) {
    if (!groups.has(x.view.vendor)) groups.set(x.view.vendor, []);
    groups.get(x.view.vendor).push(x);
  }
  return [...groups].map(([name, all]) => {
    const good = all.filter(x => x.view.state === 'good').sort(pick), alive = all.filter(x => x.view.state !== 'dead');
    const via = !!all[0] && relay(all[0]);
    const group = data.summary.vendors.find(g => g.name === name);
    return {name, all, good, alive, via, money: (group && group.money) || {}, label: vendorLabel(name, via)};
  }).filter(v => v.alive.length).sort((a, b) => {
    const rank = v => [!v.good.length, v.alive[0].kind !== 'api_key', v.via, !Object.keys(v.money).length, -v.good.length];
    const x = rank(a), y = rank(b);
    for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return x[i] - y[i];
    return a.name.localeCompare(b.name, 'zh');
  });
}

const openVendor = v => push({title: v.label, maker: v.name, vendor: true});

// One vendor: how long the money lasts, how it has been going, then each key. What does not work stays folded.
function vendorPage(name) {
  const all = core().filter(x => x.view.vendor === name);
  if (!all.length) return [pageTop(vendorLabel(name, name.includes('.')), h('p', {class: 'said'}, '这一家已经没有东西了。'))];
  const via = relay(all[0]), group = data.summary.vendors.find(g => g.name === name), sums = (group && group.money) || {}, unitWord = all.every(isKey) ? ' 把' : ' 条';
  const units = UNITS.filter(u => u in sums && sums[u] !== 0), good = all.filter(x => x.view.state === 'good').sort(pick), first = good.find(copyable);
  const trends = vendorTrends(name).filter(t => pointsOf(t).some(p => p.value > 0) || t.conflict), mine = trends.filter(t => !t.self_reported);
  const soon = mine.filter(t => known(t.days_left)).sort((a, b) => a.days_left - b.days_left)[0], paid = mine.map(t => [t, weekOf(t).days[6].cost]).filter(([, cost]) => cost > 0);
  const locked = via ? '' : lockedNote(name), pooled = via ? '' : sharedNote(name);
  const quick = speed(good), clash = units.some(u => sums[u] === null) || (!pooled && mine.some(t => t.conflict));
  const say = clash ? '几处读数对不上，先不报数' : via && units.length ? '这是中转站自己说的数，没法核实' : soon ? soon.days_left > 365 ? '照这样花，一年也用不完' : soon.days_left < 1 ? '照这样花，今天就会用完' : ['照这样花，还能用 ', h('b', {}, Math.floor(soon.days_left) + ' 天')]
    : !good.length ? '现在没有能用的' : units.length ? insights ? mine.some(t => t.spent_7d === 0) ? '这周没花钱' : '再记几天就能算出还能用多久' : '' : pooled ? '每把能花多少，看下面' : good.some(usageOf) ? '' : isKey(all[0]) ? '这家不给查余额' + (quick ? '，上次 ' + quick + '回话' : '') : '';
  const said = [units.length ? (via ? '中转站说还剩' : '官方账户能花的') : '', paid.map(([t, cost]) => spentToday(name, t.currency, cost, sums[t.currency])).join('，'), good.length + unitWord + '能用，共 ' + all.length + unitWord].filter(Boolean).join('，');
  const by = states => all.filter(x => states.includes(stand(x))), inner = x => row(x, true), alive = all.filter(x => x.view.state !== 'dead'), tiered = !picking && alive.some(x => !['', 'unknown'].includes(tierOf(x)));
  const kinds = !via && !tiered && isKey(all[0]) && alive.some(quotaOf) && !alive.some(usageOf) ? [['付费', 'paid'], ['免费', 'free'], ['没确认', 'unknown']].map(([word, k]) => [word, alive.filter(x => quotaOf(x) && (quotaOf(x).account_type || {}).kind === k).length]).filter(k => k[1]) : [];
  return [
    pageTop(vendorLabel(name, via), [
      units.length ? h('div', {class: 'sums'}, units.map(u => sums[u] === null ? h('span', {class: 'clash'}, MONEY_NAME[u] + '读数冲突') : figure(u, sums[u]))) : null,
      h('p', {class: 'said'}, said), locked ? h('p', {class: 'said'}, locked) : null, via ? null : totalNotes(name), kinds.length ? h('p', {class: 'said'}, kinds.length === 1 && kinds[0][0] === '没确认' ? '账号付没付费没确认' : '账号：' + kinds.map(k => k[0] + ' ' + k[1] + ' 把').join('，')) : null, say ? h('p', {class: 'say'}, say) : null,
      first ? h('button', {class: 'btn', onclick: e => copySecret(first, e.currentTarget)}, glyph('copy'), '复制推荐的这把' + (tail(first) ? '，尾号 ' + tail(first) : '')) : null],
    {lead: mark(good[0] || all[0]), cls: soon && dry(soon) ? 'short' : via || !good.length ? 'plain' : ''}),
    h('div', {class: 'page-in'}, progressLine(),
      trends.filter(t => !(t.conflict && pooled)).map(t => trendBlock(t, name + t.currency)),
      tiered ? tierParts(name, alive) : null,
      !tiered && good.length ? h('section', {class: 'part usable'}, secHead('能用的 ' + good.length + unitWord), h('div', {class: 'rows'}, good.map(inner))) : null,
      tiered ? h('div', {class: 'rows part tight'}, fold('dead' + name, '作废了', by(['dead']), inner, 'dead')) : all.length > good.length ? h('section', {class: 'part'}, secHead(good.length ? '其余的' : '都在这里'),
        picking || !good.length ? h('div', {class: 'rows'}, all.filter(x => x.view.state !== 'good').sort(bestFirst).map(inner)) : h('div', {class: 'rows'}, foldsOf(all).map(b => fold(b[0] + name, b[1], by(b[2]), inner, b[3])))) : null),
  ];
}

// OpenRouter by what each account can do: paid and spendable, paid but capped, spent out, never paid.
const TIER_HINT = {paid_limited: '账户里还有钱，是上限不够。去 OpenRouter 官网把上限调高就能多花。', paid_empty: '充值就能恢复。余额是零的还能试免费模型；欠费的连免费模型也可能被拒。',
  free_only: '从没充过钱，不算欠费。次数按账号算，几把可能共用一份，不能加起来；每天早上 8 点恢复。', unknown: '资料不够，或者对不上，分不出是哪一种。点“免费测一下”再查一次。'};
function tierParts(name, list) {
  return TIERS.map(([k, title_]) => {
    const mine = list.filter(x => (tierOf(x) || 'unknown') === k).sort(k === 'free_only' || k === 'paid_empty' ? (a, b) => (freeLeft(b) || 0) - (freeLeft(a) || 0) || best(a, b) : pick), key = 'tier:' + name + k, open = scrolls[key];
    if (!mine.length) return null;
    const some = open || mine.length <= 5 ? mine : mine.slice(0, 4);
    return h('section', {class: 'part tier' + (k === 'paid_funded' ? ' usable' : '')}, secHead(title_, mine.length + ' 把'), TIER_HINT[k] ? h('p', {class: 'verdict-line'}, TIER_HINT[k]) : null,
      h('div', {class: 'rows'}, some.map(x => row(x, true))),
      mine.length > 5 ? h('button', {class: 'more-toggle', 'aria-expanded': String(!!open), onclick: () => { scrolls[key] = !open; renderBody(); if (wide.matches) highlight(); }}, h('span', {}, open ? '收起' : '还有 ' + (mine.length - 4) + ' 把'), glyph('next')) : null);
  });
}

// Official balances, least first: what needs topping up.
const byMoney = () => entries().filter(x => x.view.state === 'good' && official(x) > 0)
  .sort((a, b) => low(b) - low(a) || a.view.balance.unit.localeCompare(b.view.balance.unit) || official(a) - official(b));

// ---------- the front page ----------

const UNITS = ['CNY', 'USD'], MONEY_NAME = {CNY: '人民币', USD: '美元'};
const dayOf = t => { const d = new Date(t * 1000); return Math.round(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86400000); };
const today = () => dayOf(Date.now() / 1000);
const dayText = n => { const d = new Date(n * 86400000); return (d.getUTCMonth() + 1) + '月' + d.getUTCDate() + '日'; };
const weekday = n => '周' + '日一二三四五六'[new Date(n * 86400000).getUTCDay()];
const dry = t => !!t && known(t.days_left) && t.days_left < 7;
const add = list => list.reduce((n, v) => n + v, 0);
const colour = name => 'v-' + (BRANDS[name] || 'other');

// Every official wallet that holds money: one vendor in one currency, with its daily record when the Mac keeps one.
function wallets() {
  const out = [];
  for (const v of vendorList()) if (!v.via && v.good.length) for (const unit of UNITS) {
    if (!(unit in v.money) || v.money[unit] === 0) continue;
    const t = vendorTrends(v.name).find(t => t.currency === unit && !t.self_reported) || null;
    out.push({v, name: v.name, unit, value: v.money[unit], t, left: t && known(t.days_left) ? t.days_left : null,
      clash: v.money[unit] === null || !!(t && t.conflict), label: v.label + (UNITS.every(u => v.money[u]) ? ' ' + MONEY_NAME[unit] : '')});
  }
  return out;
}

// What each day cost, read off the daily balances. Unknown stays null: a missing day, two readings that disagree, or a
// day the balance went up, when money came in and what was spent cannot be told.
function dailySpend(t) {
  const at = new Map(pointsOf(t).map(p => [dayOf(p.t), p.value]));
  return day => {
    if (!at.has(day) || !at.has(day - 1)) return {cost: null};
    const fell = at.get(day - 1) - at.get(day);
    return fell < 0 ? {cost: null, topped: true} : {cost: fell};
  };
}

// The seven days of the chart, made to add up to the figure written above it. The Mac sends what the week cost and what each
// day closed at, but not what each day cost. So a day that cannot be read off two closings (the first one on record, or one
// when money came in) gets what the rest of the week leaves over, when it is the only such day; otherwise the remainder is
// said in words and belongs to no bar. Counted in cents, so that the bars as written add up to the total as written.
function weekOf(t) {
  const now = today(), at = new Map(pointsOf(t).map(p => [dayOf(p.t), p.value])), first = at.size ? Math.min(...at.keys()) : null, read = dailySpend(t);
  // OpenRouter's own "today" starts at 8 in the morning. Every "today" on the page goes from midnight, off the balances; its
  // own figure is only the least it can have been, for a day the balances cannot tell.
  const early = /^UTC/.test(t.spent_today_basis || ''), days = [6, 5, 4, 3, 2, 1, 0].map(n => {
    const day = now - n, topped = toppedOn(t.name, t.currency, day), d = topped ? {cost: null, topped} : read(day);
    if (!n && known(t.spent_today) && !early) return {day, cost: t.spent_today, also: topped};
    return {day, ...d, open: at.has(day) && d.cost === null, partly: !!n && at.has(day) && !at.has(day - 1)};
  });
  const last = days[6], left = () => known(t.spent_7d) && !t.conflict ? Math.max(0, t.spent_7d - add(days.map(d => d.cost || 0))) : 0;
  if (early && last.cost === null && known(t.spent_today)) Object.assign(last, {cost: days.some(d => d !== last && d.open) ? t.spent_today : Math.max(last.open ? left() : 0, t.spent_today), also: last.topped, topped: false, open: false});
  const got = days.filter(d => d.cost !== null), open = days.filter(d => d.open);
  let rest = left();
  if (rest > .004 && open.length === 1) { Object.assign(open[0], {cost: rest, also: open[0].topped, topped: false}); got.push(open[0]); rest = 0; }
  const cents = n => Math.round(n * 100), whole = cents(add(got.map(d => d.cost)));
  for (const d of got) d.cost = cents(d.cost) / 100;
  const big = got.filter(d => d.day !== now).sort((a, b) => b.cost - a.cost)[0];
  if (big) big.cost = (cents(big.cost) + whole - add(got.map(d => cents(d.cost)))) / 100;
  return {days, first, rest: rest > .004 ? rest : 0, total: t.conflict ? null : got.length ? add(got.map(d => cents(d.cost))) / 100 : t.spent_7d === 0 ? 0 : null};
}

// Whether money came in on a day: a later reading higher than the one before it, in the readings the Mac took. Not a guess.
// A key's own limit going up is not money coming in, so readings of the "two ceilings" kind do not count.
function toppedOn(name, unit, day) {
  const rose = list => list.some((r, i) => i && dayOf(r.t) === day && r.value - list[i - 1].value > .005);
  return entries().some(x => x.view.vendor === name && isKey(x) && x.quota && x.quota.unit === unit && x.quota.kind !== 'spendable' && rose((x.quota.history || []).filter(r => known(r.remaining)).map(r => ({t: new Date(r.at).getTime() / 1000, value: r.remaining})).sort((a, b) => a.t - b.t)))
    || vendorTrends(name).some(t => t.currency === unit && !t.self_reported && rose(pointsOf(t)));
}
const toppedToday = (name, unit) => toppedOn(name, unit, today());
// "今天花了 …", said so that a day which spent more than is left does not look like a mistake.
const spentToday = (name, unit, spent, left) => '今天花了 ' + amountText(unit, spent) + ([].concat(name).some(n => toppedToday(n, unit)) ? '（今天充过值）' : known(left) && spent > left ? '（剩的是花完以后的）' : '');
// Money the accounts hold but their keys' own limits will not let out, as the Mac adds it up: everywhere, or for one vendor.
function lockedNote(name) {
  const sum = u => name ? (vendorTrends(name).find(t => t.currency === u && !t.self_reported) || {}).official_locked : ((insights && insights.totals && insights.totals.official_locked) || {})[u];
  const some = UNITS.filter(u => known(sum(u)) && sum(u) > .004).map(u => amountText(u, sum(u)));
  return some.length ? '另有 ' + some.join(' 和 ') + ' 被钥匙上限卡住，花不到' : '';
}

// Which one runs dry first, and how long there is. Days are the one measure two currencies share.
function runway(list) {
  const timed = list.filter(w => w.left !== null).sort((a, b) => a.left - b.left), rest = list.filter(w => w.left === null), first = timed[0];
  if (!first) return null;
  const idle = w => !w.clash && w.t && w.t.spent_7d === 0, only = timed.length === 1 && rest.every(idle);
  const n = Math.floor(first.left), sure = rest.every(idle);
  const say = first.left > 365 ? '照这样花，一年也用不完' : ['照这样花，', h('b', {}, first.label), first.left < 1 ? ' 今天就会用完' : only ? ' 还能用 ' + n + ' 天' : ' ' + n + ' 天后' + (sure ? '先' : '') + '用完'];
  const span = Math.max(14, Math.min(60, timed[timed.length - 1].left));
  // What the card of this money writes at its foot, and how full its line is (null: no line).
  const each = w => ({
    said: w.clash ? sharedVendors().has(w.name) ? '算不准能用多久' : '先不报数' : idle(w) ? '这周没花钱' : w.left === null ? '再记几天就知道能用多久' : w.left < 1 ? '今天就会用完' : w.left > 365 ? '一年也用不完' : '还能用约 ' + Math.floor(w.left) + ' 天',
    full: w.left === null || w.clash ? null : Math.max(4, Math.min(100, w.left / span * 100)), tone: w.left === null ? '' : dry(w.t) ? 'low' : w.left < 14 ? 'soon' : ''});
  return {say, each};
}

// Before days can be worked out: where the money sits now, one piece per key.
function holdings(list) {
  const count = {}, apart = [];
  for (const w of list) if (!w.clash) {
    const keys = w.v.good.filter(x => official(x) > 0 && !x.view.copy && x.view.balance.unit === w.unit).sort((a, b) => official(b) - official(a));
    count[w.name] = keys.length;
    // The list below counts keys by what holds them back, so a capped key with a little left is not under "能花" there.
    const free = inTier(keys, 'paid_funded').length, capped = inTier(keys, 'paid_limited').length, unsure = keys.length - free - capped, more = inTier(w.v.alive, 'paid_funded').length - free;
    if (tierLine(w.v.alive).length && (free !== keys.length || more)) apart.push(w.label + ' 有钱的 ' + keys.length + ' 把：' + [free ? '能花 ' + free : '', capped ? '被上限卡住但没花完的 ' + capped : '', unsure ? '没确认的 ' + unsure : ''].filter(Boolean).join('，') + (more > 0 ? '；另外 ' + more + ' 把重复或没试通，没算' : ''));
  }
  const keys = add(Object.values(count)), many = Object.keys(count).length;
  return {say: many > 1 ? ['钱在 ', h('b', {}, many + ' 家的 ' + keys + ' 把'), '里'] : ['钱在 ', h('b', {}, (list[0] || {}).label + ' 的 ' + keys + ' 把'), '里'], each: w => ({said: w.clash ? '先不报数' : count[w.name] + (count[w.name] === w.v.good.length && !tierLine(w.v.alive).length ? ' 把都有钱' : ' 把有钱'), full: null}), apart, note: insights ? '再记几天就能算出还能用多久' : ''};
}

// Whose spending is drawn, and so counted in "今天花了": every wallet with money, and any that was emptied this week.
function spenders(held) {
  const has = new Set(held.map(w => w.name + w.unit)), gone = vendorList().filter(v => !v.via).flatMap(v => UNITS.filter(u => !has.has(v.name + u)).map(unit => ({v, name: v.name, unit, label: v.label, t: vendorTrends(v.name).find(t => t.currency === unit && !t.self_reported)}))).filter(w => w.t && weekOf(w.t).total > 0);
  return [...held.filter(w => w.t && (pointsOf(w.t).length || w.t.spent_today > 0)), ...gone];
}
// The same figures as the last bar of each chart, both currencies, a zero too. One that cannot be told is said, not left out.
function todaySaid(list, sums) {
  const own = UNITS.map(unit => ({unit, each: list.filter(w => w.unit === unit).map(w => ({name: w.name, cost: weekOf(w.t).days[6].cost}))})).filter(u => u.each.length).map(u => ({...u, got: u.each.filter(e => e.cost !== null)}));
  const told = own.filter(u => u.got.length), sum = u => Math.round(add(u.got.map(e => e.cost)) * 100) / 100, short = u => u.got.length < u.each.length;
  if (!told.length) return '';
  if (told.length === own.length && !own.some(u => sum(u) || short(u))) return '今天没花钱';
  return '今天花了 ' + told.map(u => (short(u) ? '至少 ' : '') + spentToday(u.each.map(e => e.name), u.unit, sum(u), sums[u.unit]).replace('今天花了 ', '')).join(' 和 ') + own.filter(u => !u.got.length).map(u => '，' + MONEY_NAME[u.unit] + '今天花多少算不出').join('');
}

// A figure that changed since it was last on screen turns its digits over, as the system's own widgets do.
const lastShown = {};
function turning(unit, n) {
  const el = figure(unit, n), text = amountText(unit, n), was = lastShown[unit], old = was === undefined || was === n ? null : amountText(unit, was);
  el.style.setProperty('--n', String(Math.trunc(Math.abs(n)).toLocaleString('en-US').length));
  lastShown[unit] = n;
  if (old) {
    let left = text.length;
    for (const part of [...el.children].reverse()) part.replaceChildren(...[...part.textContent].reverse().map(c => {
      const back = text.length - --left, same = old[old.length - back] === c;
      return same || !/\d/.test(c) ? c : h('span', {class: 'turn ' + (n > was ? 'up' : 'down')}, c);
    }).reverse());
  }
  return el;
}

// One card per currency, in the colour of whoever holds the money. When that is a single vendor the card is that vendor:
// its keys, its copy button, and a tap opens it. Shared by several, the card holds the sum and each has a row below.
const soleOwner = (unit, held) => { const mine = held.filter(w => w.unit === unit); return mine.length === 1 ? mine[0] : null; };
function moneyCard(unit, sum, held, pic) {
  const w = soleOwner(unit, held), mine = held.filter(w => w.unit === unit).sort((a, b) => (b.value || 0) - (a.value || 0)), top = w || mine[0], foot = w && pic.each ? pic.each(w) : {said: w ? '' : mine.map(m => m.v.label).join('、'), full: null};
  const money = h('span', {class: 'line-value'}, known(sum) ? turning(unit, sum) : h('span', {class: 'clash'}, MONEY_NAME[unit] + '读数冲突'));
  const tiers = w ? tierLine(w.v.alive) : [], first = w && w.v.good.find(copyable), bar = h('i', {class: foot.tone || ''});
  if (foot.full !== null) bar.style.width = foot.full + '%';
  return h('div', {class: 'wallet run ' + (top ? colour(top.name) : 'v-none')},
    h('div', {class: 'wallet-foot'}, foot.full === null ? null : h('span', {class: 'track'}, bar), h('span', {class: 'run-days'}, foot.said)),
    h('div', {class: 'line' + (w ? ' vendor-line' : '')},
      h('button', {class: 'line-open', onclick: () => w ? openVendor(w.v) : push({title: '余额从少到多', money: true})},
        h('span', {class: 'marks'}, (w ? [w] : mine.slice(0, 3)).map(w => mark(w.v.good[0]))),
        h('span', {class: 'line-text'}, h('b', {}, w ? w.label : mine.length ? mine.length + ' 家一共' : MONEY_NAME[unit]),
          tiers.length ? h('small', {class: 'tiers'}, tiers.flatMap(t => [h('span', {}, t), ' '])) : w ? h('small', {}, w.v.good.length + (isKey(w.v.good[0]) ? ' 把能用' : ' 条能用')) : null),
        money),
      first ? h('button', {class: 'copy', 'aria-label': copyName(first) + '：' + full(first), title: copyName(first) + ' ' + full(first), onclick: e => copySecret(first, e.currentTarget)}, glyph('copy')) : null));
}

// Lines break between phrases, not inside one.
const phrases = text => (text.match(/[^，：；]+[，：；]?/g) || []).map(part => h('span', {class: 'phrase'}, part));

function hero(list) {
  const sums = moneyTotals().official;
  const units = UNITS.filter(u => u in sums), good = goodKeys();
  if (!units.length) return h('section', {class: wide.matches ? 'top' : 'top calm'}, h('div', {class: 'top-in'}, h('div', {}, h('p', {class: 'big-word'}, good ? good + ' 把 AI 钥匙能用' : '暂无可用的 AI 钥匙'), h('p', {class: 'said'}, '暂无可确认的余额'))));
  const pic = !asked ? {} : runway(list) || holdings(list), said = todaySaid(spenders(list), sums);
  return h('section', {class: 'top'}, h('div', {class: 'top-in'},
    h('div', {class: 'sums runs' + (units.length === 1 ? ' alone' : '')}, units.map(u => moneyCard(u, sums[u], list, pic))),
    h('div', {class: 'answer'}, pic.say && !pic.note ? h('p', {class: 'say'}, pic.say) : null, said ? h('p', {class: 'said' + (pic.note ? ' lead' : '')}, phrases(said)) : null,
      lockedNote() ? h('p', {class: 'said'}, phrases(lockedNote())) : null, (pic.apart || []).map(text => h('p', {class: 'said'}, phrases(text))), pic.note && !said ? h('p', {class: 'said lead'}, pic.note) : null, totalNotes())));
}

const secHead = (title, aside, run) => h('h2', {}, h('span', {}, title), aside ? h(run ? 'button' : 'span', {class: 'aside', onclick: run || null}, aside, run ? glyph('next') : null) : null);
const spread = list => {
  const by = {};
  for (const x of list) by[vendorLabel(x.view.vendor, relay(x))] = (by[vendorLabel(x.view.vendor, relay(x))] || 0) + 1;
  const names = Object.entries(by).sort((a, b) => b[1] - a[1]);
  return names.slice(0, 2).map(([n, k]) => n + ' ' + k).join('、') + (names.length > 2 ? ' 等' : '');
};

// Single keys about to run dry; a whole vendor running dry is what the top of the page is for.
function urgent() {
  const short = byMoney().filter(low);
  if (!short.length) return null;
  const one = short.length === 1, x = short[0];
  return h('div', {class: 'urgent'}, h('button', {class: 'warn-line', onclick: () => one ? openEntry(x.id) : push({title: '余额从少到多', money: true})}, mark(x),
    h('span', {class: 'line-text'}, h('b', {}, '有 ' + short.length + ' 把快没钱了'), h('small', {}, one ? full(x).replace(' · ', ' ') : spread(short).replace(/(\d)$/, '$1 把'))),
    h('span', {class: 'line-value'}, one ? amountText(x.view.balance.unit, official(x)) : ''), glyph('next')));
}

// How long the last answered request took, for vendors that never say what is left.
function speed(list) {
  const runs = list.flatMap(x => x.runs || []).filter(r => r.ok && r.latency_ms).sort((a, b) => new Date(b.at) - new Date(a.at));
  return runs.length ? (runs[0].latency_ms / 1000).toFixed(1) + ' 秒' : '';
}

// One line per vendor; the button on the right copies the key to reach for first.
// Nothing to say about money: half a row is enough, and what is known stands under the name.
const halfRow = v => !v.via && !UNITS.some(u => u in v.money) && !unsummed(v.name) && !tierLine(v.alive).length;
const longName = v => [...v.label].reduce((n, c) => n + (c > '\u2e80' ? 2 : 1), 0) > 10;
function vendorLine(v, wide) {
  const lead = v.good[0] || v.alive[0], first = v.good.find(copyable) || v.alive.filter(x => freeLeft(x) > 0)[0], units = UNITS.filter(u => u in v.money), quick = speed(v.good);
  const trends = vendorTrends(v.name).filter(t => units.includes(t.currency)), soon = trends.filter(t => known(t.days_left)).sort((a, b) => a.days_left - b.days_left)[0];
  const unit = isKey(lead) ? ' 把' : ' 条', tiers = tierLine(v.alive), only = !units.length && v.good.length === 1 && quotaOf(lead) && amount(lead);
  const under = v.via ? ['', ''] : soon && units.length ? [soon.days_left > 365 ? '用不完' : (tiers.length ? '' : '还能用') + lasts(soon.days_left), dry(soon) ? 'warn' : ''] : ['', ''];
  const cell = halfRow(v);
  return h('div', {class: 'line vendor-line' + (cell ? ' cell-line' + (wide || longName(v) ? ' whole-row' : '') : '')},
    h('button', {class: 'line-open', onclick: () => openVendor(v)}, mark(lead),
      h('span', {class: 'line-text'}, h('b', {}, v.via ? shortName(v.name) : v.label), v.via ? h('small', {}, phrases('中转站自报，没核实')) : tiers.length ? h('small', {class: 'tiers'}, tiers.flatMap(t => [h('span', {}, t), ' ']))
        : h('small', {}, v.good.length + unit + '能用', only ? h('em', {}, usageOf(lead) ? fullest(usageOf(lead)) ? fullest(usageOf(lead)).name + usedText(fullest(usageOf(lead))) : '' : '剩 ' + only.text) : quick && cell ? h('span', {class: 'quick'}, '，' + quick + '回话') : null)),
      units.length ? h('span', {class: 'line-value' + (v.via ? ' faint' : '')}, units.map(u => known(v.money[u]) ? h('span', {}, amountText(u, v.money[u])) : h('small', {class: 'warn'}, '读数冲突')), under[0] ? h('small', {class: under[1]}, under[0]) : null)
        : unsummed(v.name) ? h('span', {class: 'line-value plain'}, h('small', {}, '合计先不报')) : null),
    first ? h('button', {class: 'copy', 'aria-label': copyName(first) + '：' + full(first), title: copyName(first) + ' ' + full(first), onclick: e => copySecret(first, e.currentTarget)}, glyph('copy')) : null);
}

// Where the money went and whether it jumped: one currency, seven days, one colour per vendor.
function spendBlock(unit, list) {
  const now = today(), of = list.map(w => { const week = weekOf(w.t), read = dailySpend(w.t); return {...w, week, cost: day => week.days.find(d => d.day === day) || read(day)}; });
  const read = day => { const each = of.map(w => ({w, ...w.cost(day)})), got = each.filter(e => e.cost !== null); return {day, each, topped: each.some(e => e.topped), partly: got.some(e => e.partly), sum: got.length ? add(got.map(e => e.cost)) : null, whole: got.length === each.length && !got.some(e => e.partly || (e.also && day < now))}; };
  const days = [6, 5, 4, 3, 2, 1, 0].map(n => read(now - n)), some = days.filter(d => d.sum !== null);
  if (!some.length) return null;
  const top = some.reduce((a, d) => d.sum > a.sum ? d : a), weekly = of.map(w => ({w, cost: w.week.total})), all = weekly.every(x => x.cost !== null), total = all ? add(weekly.map(x => x.cost)) : null;
  const lead = [...weekly].sort((a, b) => (b.cost || 0) - (a.cost || 0))[0];
  // Whole days only, so that a day still going on does not look like a saving.
  const recent = days.slice(0, 6).filter(d => d.whole), before = [13, 12, 11, 10, 9, 8, 7].map(n => read(now - n)).filter(d => d.whole);
  const mean = l => add(l.map(d => d.sum)) / l.length, was = before.length >= 4 ? mean(before) : null, is = recent.length >= 4 ? mean(recent) : null;
  const change = was !== null && is !== null ? (was > 0 ? (is - was) / was : is > 0 ? null : 0) : undefined;
  // One day can carry the whole rise; then say which.
  const burst = change > .1 && was > 0 && recent.includes(top) && top.sum - was > (is - was) * recent.length / 2 ? '，多在' + weekday(top.day) : '';
  const verdict = change === undefined ? '再记几天就能看出花得多了还是少了' : change === null ? '前 7 天没花，这周开始花了' : Math.abs(change) < .1 ? '平均每天 ' + amountText(unit, is) + '，和前 7 天差不多'
    : '平均每天 ' + amountText(unit, is) + (change >= .9 ? '，是前 7 天的 ' + (is / was).toFixed(1) + ' 倍' : '，比前 7 天' + (change > 0 ? '多' : '少') + '了 ' + Math.round(Math.abs(change) * 100) + '%') + burst;
  const who = total === 0 ? '这周没花钱' : of.length === 1 ? '都是 ' + of[0].v.label + ' 花的' : total && lead.cost / total >= .995 ? '几乎都是 ' + lead.w.v.label + ' 花的' : total ? lead.w.v.label + ' 花得最多，占 ' + Math.round(lead.cost / total * 100) + '%' : '有一家算不出，合计先不写';
  const split = h('p', {class: 'split', role: 'status'}), dayName = day => day === now ? '今天' : day === now - 1 ? '昨天' : dayText(day);
  // What the picture cannot show by itself: where the record starts, and money that belongs to no one day.
  const notes = of.flatMap(w => {
    const {first, days: own, rest} = w.week, who = of.length > 1 ? w.v.label + ' ' : '', begun = first > now - 7 && first < now ? own.find(d => d.day === first) : null;
    return [begun ? who + '从' + dayName(first).replace(/^(?=\d)/, ' ') + '开始记，' + (begun.cost === null ? '那天花多少算不出' : '那天只记了一部分') : '',
      rest ? '另有 ' + who + amountText(unit, rest) + ' 分不清是哪天花的，没算进来' : ''];
  }).filter(Boolean).map(text => h('span', {}, text));
  const tell = d => split.replaceChildren(...(d ? [h('b', {}, d.day === now ? '今天' : dayText(d.day)), ...(d.sum === null && !d.topped && !d.each.some(e => e.open) ? [h('span', {}, '没有记录')] : d.each.filter(e => e.cost !== 0 || !d.sum).map(e => h('span', {class: colour(e.w.name)}, h('i', {}), e.w.v.label + ' ' + (e.cost !== null ? amountText(unit, e.cost) + (e.also ? '，还充过值' : '') + (e.partly ? '，只记了一部分' : '') : e.topped ? '充过值，算不出' : e.open ? '刚开始记，算不出' : '没有记录'))))]
    : of.length === 1 ? [...[some.length === 1 && top.day === now ? top.each.some(e => e.also) ? '今天充过值，所以花的会比剩的多' : of[0].week.first < now ? '' : '从今天开始记' : top.sum > 0 && !few ? '花得最多的是' + dayName(top.day).replace(/^(?=\d)/, ' ') + '，' + amountText(unit, top.sum) : ''].filter(Boolean).map(text => h('span', {}, text)), ...notes] : [h('b', {}, '7 天'), ...[...weekly].sort((a, b) => (b.cost || 0) - (a.cost || 0)).filter(x => x.cost !== 0).map(x => h('span', {class: colour(x.w.name)}, h('i', {}), x.w.v.label + ' ' + (x.cost === null ? '算不出' : amountText(unit, x.cost)))), ...notes]));
  const cut = d => d.sum !== null && (d.partly || d.each.some(e => e.cost === null)), tall = days.some(cut) ? 54 : 68;  // room for the dashed piece
  const few = some.length <= 3;  // the days on record get the room, the others are only dots
  const bars = days.map(d => {
    const peak = d === top && top.sum > 0, col = h('span', {class: 'pile'}, d.each.filter(e => e.cost > 0).map(e => { const el = h('i', {class: colour(e.w.name)}); el.style.height = Math.max(3, e.cost / top.sum * tall) + 'px'; return el; }), cut(d) ? h('i', {class: 'lacking ' + colour((d.each.filter(e => e.cost > 0).pop() || d.each[0]).w.name)}) : null);  // someone's reading is missing: more was spent than is drawn
    const name = d.day === now ? '今天' : few && d.day === now - 1 && d.sum !== null ? '昨天' : weekday(d.day).slice(1);
    const said = dayText(d.day) + (d.sum === null ? d.topped ? '充过值，花多少算不出' : '没有记录' : '花了 ' + amountText(unit, d.sum) + (d.partly ? '，只记了一部分' : ''));
    return h('button', {class: 'day' + (d.day === now ? ' now' : '') + (peak ? ' peak' : ''), 'aria-label': said, 'aria-pressed': 'false', onclick: e => {
      const on = e.currentTarget.getAttribute('aria-pressed') !== 'true';
      for (const b of bars) b.setAttribute('aria-pressed', String(on && b === e.currentTarget));
      e.currentTarget.parentNode.classList.toggle('picked', on);
      tell(on ? d : null);
    }}, peak || few && d.sum !== null ? h('span', {class: 'peak-tag'}, amountText(unit, d.sum)) : null, d.sum === null ? h('span', {class: 'missing'}, d.topped ? '充值' : '') : col, h('small', {}, name));
  });
  tell(null);
  return h('div', {class: 'spend-block'}, h('p', {class: 'spend-say'}, total === null ? null : figure(unit, total), h('span', {}, who)), few && change === undefined ? null : h('p', {class: 'verdict-line' + (change > .3 ? ' up' : '')}, verdict), h('div', {class: 'days' + (few ? ' few' : '')}, bars), split);
}
function spendPart(held, only) {
  const list = spenders(held);
  const blocks = UNITS.map(u => spendBlock(u, list.filter(w => w.unit === u))).filter(Boolean);
  return blocks.length ? h('section', {class: 'part spend'}, secHead('这 7 天花在哪', '点一天看细账'), blocks, blocks.some(b => b.querySelector('.few')) ? h('p', {class: 'later'}, '再记几天就能看出还能用多久、花得多了还是少了') : null) : asked && !only ? alivePart() : null;
}

// Until a day of spending is known: whose keys still work.
function alivePart() {
  const list = keyVendors().filter(g => core().some(x => x.view.vendor === g.name && isKey(x))).sort((a, b) => b.total - a.total).slice(0, 5), big = list[0];
  if (!big) return null;
  if (list.every(g => g.counts.good === g.total)) return insights ? h('section', {class: 'part'}, secHead('这 7 天花在哪'), h('p', {class: 'later'}, '从今天开始记，明天起就能看到每天花了多少。')) : null;
  return h('section', {class: 'part alive'}, secHead('哪家的还能用'),
    h('p', {class: 'verdict-line'}, vendorLabel(big.name, big.name.includes('.')) + ' 最多，' + big.total + ' 把里 ' + (big.counts.good ? big.counts.good + ' 把能用' : '没有能用的')),
    aliveRows(list), insights ? h('p', {class: 'later'}, '每天花了多少，从今天开始记。') : null);
}

function aliveRows(list) {
  const most = Math.max(...list.map(g => g.total));
  return h('div', {class: 'runs'}, list.map(g => {
    const x = core().find(x => x.view.vendor === g.name), name = vendorLabel(g.name, relay(x)), bar = h('i', {}), track = h('span', {class: 'track'}, bar);
    track.style.width = Math.max(9, g.total / most * 100) + '%';
    bar.style.width = g.counts.good / g.total * 100 + '%';
    return h('button', {class: 'run', 'aria-label': name + ' ' + g.total + ' 条里 ' + g.counts.good + ' 条能用', onclick: () => openVendor({name: g.name, label: name})}, mark(x), h('span', {class: 'run-name'}, shortName(g.name)), h('span', {class: 'lane'}, track), h('span', {class: 'run-days'}, g.counts.good + ' / ' + g.total));
  }));
}

// One dot for every key there is, in the order and the colours of the figures under it.
function dotField() {
  const n = (...states) => standing(typeof core === 'function' ? core() : entries(), ...states), kinds = [['good', n('good')], ['free', n('free')], ['arrears', n('arrears', 'limited')], ['untested', n('unproven', 'untested', 'manual')], ['expired', n('expired')], ['dead', n('dead')]];
  return add(kinds.map(k => k[1])) > 400 ? null : h('div', {class: 'dot-field', 'aria-hidden': 'true'}, kinds.flatMap(([k, n]) => Array.from({length: n}, () => h('i', {class: 'p-' + k}))));
}

function wholePart() {
  const total = core().length, good = goodKeys();
  const by = k => core().filter(x => stand(x) === k), rows = [['free', '只有免费模型'], ['arrears', '钱用光了'], ['limited', '到了限额'], ['unproven', '没试过'], ['untested', '还没检查'], ['manual', '不能自动检查'], ['expired', '登录过期'], ['dead', '作废了']].map(r => [...r, by(r[0])]).filter(r => r[2].length);
  return h('section', {class: 'part whole-lot'}, secHead(extras().length ? 'AI 钥匙 ' + total + ' 把' : '一共 ' + total + ' 条', '看全部', () => go('all', extras().length ? {cat: 'ai'} : null)),
    dotField(), shareBar(),
    rows.length ? h('button', {class: 'more-toggle', 'aria-expanded': String(!!scrolls.rest), onclick: () => { scrolls.rest = !scrolls.rest; renderBody(); }}, h('span', {}, '其余 ' + (total - good) + ' 条'), glyph('next')) : null,
    scrolls.rest ? rows.map(([k, name, list]) => h('button', {class: 'line', onclick: () => push({title: name, only: k, why: true})}, stateIcon(k, STATE_PIC[k]), h('span', {class: 'line-text'}, h('b', {}, name), h('small', {}, spread(list))), h('span', {class: 'line-value'}, String(list.length)), glyph('next'))) : null);
}

// What is running by itself, and what wants a look: a quiet group each, a line each. The second never stands before what works.
const noticeBox = lines => lines.some(Boolean) ? h('div', {class: 'notices'}, lines.filter(Boolean)) : null;
const gateNotice = () => noticeBox([gateLive() ? h('button', {class: 'door-line warn-line', onclick: openGate}, h('span', {class: 'mark live', 'aria-hidden': 'true'}, h('i', {class: 'dot s-good'})), h('span', {class: 'line-text'}, h('b', {}, '聚合网关开着'), '，', phrases('今天花了 ' + spentLine())), glyph('next')) : null]);
const notices = () => noticeBox([urgent(), otherUrgent()]);

// Each provider gets a place before a second account of the same provider.
function loginPart(list, preview) {
  if (!list.length) return null;
  const rank = x => {
    const u = usageOf(x);
    return signedOut(x) ? 3 : !u || u.state !== 'ok' || u.stale ? 2 : spentWindow(u) ? 1 : 0;
  };
  const seen = new Set(), first = [], rest = [];
  for (const x of list.sort((a, b) => rank(a) - rank(b) || title(a).localeCompare(title(b), 'zh'))) {
    const key = loginName(x).toLowerCase();
    (seen.has(key) ? rest : first).push(x);
    seen.add(key);
  }
  const visible = preview ? first.concat(rest).slice(0, 4) : list;
  const expired = list.filter(signedOut).length;
  const aside = (expired ? expired + ' 个登录过期 · ' : '') + (preview ? '全部 ' : '') + list.length + ' 个';
  return h('section', {class: 'part signins'}, secHead('AI 账号登录', aside, preview ? () => go('all', {cat: 'signin'}) : null),
    h('div', {class: 'rows'}, visible.map(x => {
      const u = usageOf(x), name = loginName(x), tier = (u && u.plan) || plan(x).tier;
      const brand = ({codex: 'OpenAI', chatgpt: 'OpenAI', claude: 'Anthropic', gemini: 'Gemini'})[name.toLowerCase()] || name;
      const logo = mark({kind: 'api_key', label: name, view: {vendor: brand}});
      const amount = u ? usageSide(x) : meterSide(x), picked = chosen.has(x.id), issue = !u && trouble(x);
      const label = title(x), heading = [name, tier].filter(Boolean).join(' · ');
      const button = h('button', {class: 'row-main', 'aria-pressed': picking ? String(picked) : null,
        onclick: () => {
          if (!picking) return openEntry(x.id);
          picked ? chosen.delete(x.id) : chosen.add(x.id);
          render();
        }},
        picking ? h('span', {class: 'tick' + (picked ? ' on' : '')}, picked ? glyph('check') : null) : logo,
        h('span', {class: 'row-text'}, h('span', {class: 'name'}, heading, lockMark(x)),
          label && label !== heading && label !== name ? h('small', {}, label) : null,
          u ? status(x) : h('small', {}, issue ? issue.say : meterHint(x))),
        amount ? h('span', {class: 'amount' + (amount.uses ? ' uses' : '') + (amount.low ? ' low' : '') + (amount.faint ? ' faint' : '')},
          amount.uses || amount.text, amount.small ? h('small', {}, amount.small) : null) : glyph('next'));
      // Preview buttons open the detail only. They must not auto-select a credential for the copy shortcut.
      return h('div', {class: preview ? 'line' : 'row', 'data-id': x.id}, preview ? button : h('div', {class: 'row-line'}, button));
    })));
}

// One labelled shortcut per service; never copy a different item from the one shown.
function quickKeys() {
  const groups = new Map();
  for (const x of otherEntries()) {
    const key = platOf(x);
    if (!key || !['dev', 'recon'].includes(catOf(x))) continue;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(x);
  }
  if (!groups.size) return null;
  const priority = x => x.service === 'github' ? 0 : x.service === 'fofa' ? 1 : 2;
  const groupsInOrder = [...groups].sort(([, a], [, b]) => priority(a[0]) - priority(b[0]) || b.length - a.length);
  const expanded = !!scrolls.quickKeys;
  return h('section', {class: 'part quick-keys'}, secHead('常用钥匙', groups.size + ' 个平台'),
    groupsInOrder.slice(0, expanded ? groups.size : 4).map(([key, list]) => {
      const x = list.sort(bestFirst)[0], name = platName(x), own = otherName(x, true);
      const desc = [own.name === name ? '' : own.name, own.tail].filter(Boolean).join(' · ');
      const can = !spent(x) && copyable(x) && ['platform', 'token'].includes(x.kind) && ['ok', 'manual'].includes((x.check || {}).state);
      const open = () => list.length === 1 ? openEntry(x.id) : openPlat({key, name});
      return h('div', {class: 'line vendor-line', 'data-plat': key},
        h('button', {class: 'line-open', onclick: open}, otherMark(x),
          h('span', {class: 'line-text'}, h('b', {}, name), desc ? h('small', {}, desc) : null, (x.check || {}).state === 'ok' && !trouble(x) ? h('small', {}, quotaOfPlan(x)?.separate ? (quotaOfPlan(x).old ? '旧数据 · ' : '') + counterText(x,quotaOfPlan(x)) : '能用') : otherStatus(x, true)),
          list.length > 1 ? h('span', {class: 'line-value'}, h('small', {}, '全部 ' + list.length + unitOf(x))) : null),
        can ? h('button', {class: 'copy', 'aria-label': copyName(x) + '：' + name + ' ' + desc, title: copyName(x) + ' ' + desc,
          onclick: e => copySecret(x, e.currentTarget)}, glyph('copy')) : null);
    }), groups.size > 4 ? moreToggle('quickKeys', groups.size - 4, ' 个平台') : null);
}

let arrived = 0;  // when the front page first had its figures: its bars grow once, and never again
function clientPart() {
  const all = Array.isArray(data.client_activity) ? data.client_activity : [];
  const rows = all, panels = (data.google_usage || []).map(googlePanel);
  const cc = ccPart(rows);
  return panels.length ? h('div', {class:'front-col'}, ...panels, cc) : cc;
}
function googlePanel(g) {
  const note = t => h('p', {class:'foot',style:'overflow-wrap:anywhere'},t);
  const at = t => new Date(t).toLocaleString('zh-CN', {hour12:false});
  const old = reportOld(g);
  const rows = g.windows || [];
  const groups = [...new Set(rows.map(w => w.group))];
  const quota = w => {
    const expired = w.reset && Date.parse(w.reset) <= Date.now();
    const left = w.fraction;
    const pct = !Number.isFinite(left) ? '未知' : left > 0 && left < .001 ? '<0.1%' :
      left < 1 && left > .999 ? '>99.9%' : +(left * 100).toFixed(1) + '%';
    return cellOf(w.window, expired ? '等待刷新' : (old ? '上次剩余 ' : '剩余 ') + pct,
      w.reset ? at(w.reset) + ' 重置' : '未返回重置时间');
  };
  const readings = g.readings || [];
  return h('section',{class:'part'},secHead(g.source, g.reason ? '未查到' : old ? '旧读数' : g.period),
    g.reason ? note(g.reason) : [
      groups.map(name => [h('b',{},name), rows.filter(w=>w.group===name).map(quota)]),
      Number.isFinite(g.requests) ? cellOf('近 24 小时请求', g.requests.toLocaleString('zh-CN') + ' 次') : null,
      readings.length ? h('details',{},h('summary',{},'项目配额 · '+readings.length+' 项'),
        readings.map(r => h('div',{},note(r.label),cellOf(r.kind, r.value.toLocaleString('zh-CN')),note(at(r.at))))) : null,
      (g.notes || []).map(note),
      note((g.project ? g.project+' · 项目共享，采样有延迟，不代表单把 Key 的余额。' :
        '同组模型共用窗口，各窗口分别计算。') + ' 采集于 '+at(g.at))]);
}
function ccPart(rows) {
  if (!rows.length) return null;
  return h('section', {class:'part client-activity'}, secHead('本机用量', '近 24 小时'),
    rows.map(r => h('div', {class:'cell'},
      h('span', {class:'k'}, r.source + ' · ' + inUnit(r.requests, '条')),
      h('span', {class:'v'}, '输入 ' + inUnit(r.input, '') + ' / 输出 ' + inUnit(r.output, '')))),
    h('p', {class:'foot'}, 'CC Switch 成功会话记录 · 输入和输出单位为 Token，不含独立缓存项。按客户端统计，不是每把 Key 的剩余额度。' + when(rows[0].at) + ' 更新'));
}
function home() {
  if (!entries().length) return [addFirst()];
  const accounts = loginPart(entries().filter(isLogin), true), shortcuts = quickKeys();
  if (rich() && !core().length) return [h('div', {class: 'front'},
    h('section', {class: wide.matches ? 'top' : 'top calm'}, h('div', {class: 'top-in'},
      h('p', {class: 'big-word'}, '共 ' + entries().length + ' 条'))),
    h('div', {class: 'front-in'}, h('div', {class: 'front-col'}, accounts || shortcuts || othersPart(), otherUrgent()),
      h('div', {class: 'front-col'}, accounts ? shortcuts : null, clientPart(), accounts || shortcuts ? othersPart() : null)))];
  const right = wide.matches && accounts;
  const held = wallets(), carded = new Set(held.filter(w => held.every(o => o.name !== w.name || (o.unit in moneyTotals().official && soleOwner(o.unit, held)))).map(w => w.name));
  const list = vendorList().filter(v => v.good.length || v.alive.some(x => freeLeft(x) > 0)), own = list.filter(v => !v.via && !carded.has(v.name)), other = list.filter(v => v.via), left = add(own.map(v => v.good.length));
  const halves = own.filter(v => halfRow(v) && !longName(v)), lone = halves.length % 2 ? halves[halves.length - 1] : null;  // nobody sits beside an empty place
  if (asked && !arrived) arrived = Date.now();
  const front = h('div', {class: 'front' + (asked && Date.now() - arrived < 900 ? ' arrive' : '')}, hero(held),
    h('div', {class: 'front-in'},
      h('div', {class: 'front-col'}, gateNotice(), progressLine(), accounts, right ? null : shortcuts,
        own.length || other.length ? h('section', {class: 'part usable'}, own.length ? secHead((carded.size ? '还有 ' : '') + left + ' 把能用', '点一下就复制') : null, h('div', {class: 'shelf'}, own.map(v => vendorLine(v, v === lone))),
          other.length ? h('div', {class: 'relays'}, other.map(v => vendorLine(v))) : null) : null, notices()),
      h('div', {class: 'front-col'}, right ? shortcuts : null, clientPart(), spendPart(held), wholePart(), typeof othersPart === 'function' ? othersPart() : null)),
    data.summary.latest ? h('p', {class: 'front-foot'}, '最近一次条目检查：' + when(data.summary.latest)) : null);
  front.style.setProperty('--late', arrived - Date.now() + 'ms');
  return [front];
}

function matches(x, f, q) {
  if (f.ids && !f.ids.includes(x.id)) return false;
  if (f.cat && catOf(x) !== f.cat) return false;
  if (f.plat && platOf(x) !== f.plat) return false;
  if (rich() && !inShelf(x) && (f.state || f.only || f.flag || f.maker)) return false;
  if (f.only && stand(x) !== f.only) return false;
  if (f.money && !(x.view.state === 'good' && official(x) > 0)) return false;
  if (f.state && !bucketOf(f.state)[2].includes(stand(x))) return false;
  if (f.flag && !x.view.flagship) return false;
  if (f.type && f.type !== 'all' && TYPES[x.kind] !== f.type) return false;
  if (f.maker && x.view.vendor !== f.maker) return false;
  if (f.tag && !(x.tags || []).includes(f.tag)) return false;
  if (!q) return true;
  return [...(isLogin(x) ? [loginName(x), 'AI 账号登录', (usageOf(x) || {}).plan, plan(x).tier] : []), ...(rich() && !isAi(x) ? [kindOf(x).name, catName(catOf(x)), x.purpose, x.used_in, x.linked_account, SERVICE[x.service], ...Object.values(x.fields || {}), plan(x).tier] : []), x.label, title(x), x.username, x.base_url, x.masked_key, x.note, x.view.vendor, x.view.word, WORD[stand(x)], x.service, TYPES[x.kind], ...(x.tags || []), ...(x.models || [])]
    .join(' ').toLowerCase().includes(q.toLowerCase());
}

const activeFilter = () => pushed || filters;
const found = () => entries().filter(x => matches(x, activeFilter(), pushed ? '' : query));
const flagged = () => core().filter(x => x.view.flagship).length;

function listing() {
  if (!entries().length) return [addFirst()];
  if (pushed && pushed.vendor) return vendorPage(pushed.maker);
  if (pushed && pushed.usage) return usagePage();
  if (pushed && pushed.due) return duePage();
  if (pushed && pushed.plat) return platPage(pushed.plat);
  const f = activeFilter(), shown = found(), chip = (name, on, run, n) => h('button', {class: 'chip' + (on ? ' on' : ''), 'aria-pressed': String(on), onclick: () => { run(); render(); }}, name, n === undefined ? null : h('b', {}, n));
  const head = pushed ? pageTop(pushed.title, h('p', {class: 'said'}, shown.length + ' 条' + (pushed.money ? '，最少的在最前。要充值就去对应的官网' : spread(shown) ? '：' + spread(shown) : '')), {cls: pushed.money || pushed.state === 'stuck' || pushed.only === 'arrears' ? 'short' : pushed.state || pushed.only ? 'plain' : ''}) : null;
  // The four situations are one tap away; anything else picked in the filter sheet can be taken off here.
  const chips = pushed ? null : h('div', {class: 'chips', role: 'group', 'aria-label': '按情况看'},
    [filters.type !== 'all' ? [filters.type, () => { filters.type = 'all'; }] : null, filters.maker ? [vendorLabel(filters.maker, filters.maker.includes('.')), () => { filters.maker = ''; }] : null, filters.tag ? ['# ' + filters.tag, () => { filters.tag = ''; }] : null]
      .filter(Boolean).map(([name, drop]) => h('button', {class: 'chip on', 'aria-label': '取消筛选 ' + name, onclick: () => { drop(); render(); }}, name, h('b', {'aria-hidden': 'true'}, '✕'))),
    catChips(chip), extras().length && rich() && filters.cat !== 'ai' ? null : BUCKETS.filter(bucketCount).map(b => chip(b[1], filters.state === b[0], () => { filters.state = filters.state === b[0] ? '' : b[0]; filters.flag = false; }, bucketCount(b))),
    flagged() && !(extras().length && rich() && filters.cat !== 'ai') ? chip('最好的模型能用', filters.flag, () => { filters.flag = !filters.flag; filters.state = ''; }, flagged()) : null);
  // The one that is chosen is always in sight, however far along the row it is.
  if (chips && rich()) requestAnimationFrame(() => { const on = chips.querySelector('.chip.on'); if (on) chips.scrollLeft += on.getBoundingClientRect().left - chips.getBoundingClientRect().left - 16; });
  const page = kids => [head, h('div', {class: 'page-in'}, chips, progressLine(), kids)].filter(Boolean);
  if (f.money) return page(h('div', {class: 'rows first'}, byMoney().map(x => row(x))));
  if (!shown.length) return page(empty('search', '没有找到', query ? '换个词试试：名称、账号、网址、尾号、' + (rich() ? '用途、标签' : '模型') + '都能搜。' : '这个条件下什么都没有。'));
  // Looking for something, choosing several, or looking at one situation: nothing is folded away.
  const calm = !picking && !query && !f.state && !f.only && !f.ids && !f.flag && !f.tag && (f.type || 'all') === 'all', out = [];
  // Asked for by name or by tag, the spent ones still wait behind their one line; unless they are all there is.
  const seeking = !picking && !!(query || f.tag), onlySpent = shown.every(spent), last = [];
  for (const group of data.summary.vendors) {
    const mine = shown.filter(x => x.view.vendor === group.name && (!rich() || inShelf(x))).sort(bestFirst);
    if (!mine.length) continue;
    const via = relay(mine[0]), folding = calm && isKey(mine[0]), open = folding ? mine.filter(x => x.view.state === 'good') : seeking ? mine.filter(x => !spent(x)) : mine, inner = x => row(x, true), sum = money(group.money);
    (seeking && !open.length ? last : out).push(h('section', {class: 'part by-vendor'},
      h('h2', {}, h('button', {class: 'vendor-head', onclick: () => push({title: vendorLabel(group.name, via), maker: group.name, vendor: true})}, mark(mine[0]), h('span', {}, shortName(group.name), via ? h('small', {}, ' 中转站') : null), glyph('next')),
        h('span', {class: 'aside'}, sum ? (via ? '自己说 ' : '') + sum : open.length === mine.length || seeking ? mine.length + (isKey(mine[0]) ? ' 把' : ' 条') : '')),
      h('div', {class: 'rows'}, open.map(inner), folding ? foldsOf(mine).map(b => fold(b[0] + group.name, b[1], mine.filter(x => b[2].includes(stand(x))), inner, b[3])) : seeking ? spentFold(group.name + query + f.tag, mine, isKey(mine[0]) ? ' 把' : ' 条', inner, onlySpent) : null)));
  }
  if (rich()) for (const el of catSections(shown, f)) (seeking && !el.querySelector('.rows>.row') ? last : out).push(el);
  return page(out.concat(last));
}

// Why things do not work, the commonest reason first.
function reasons() {
  const by = new Map();
  for (const x of core()) if (!['good', 'free'].includes(stand(x))) {
    const why = plain(x.view.why) || stateWord(x), key = stand(x) + '|' + why;
    if (!by.has(key)) by.set(key, {why, state: stand(x), list: []});
    by.get(key).list.push(x);
  }
  return [...by.values()].sort((a, b) => b.list.length - a.list.length);
}

function shareBar() {
  const n = (...states) => standing(core(), ...states);
  return h('div', {class: 'share'}, [['good', '能用', n('good')], ['free', '免费', n('free')], ['arrears', '没钱受限', n('arrears', 'limited')], ['untested', '没确认', n('unproven', 'untested', 'manual')], ['expired', '登录过期', n('expired')], ['dead', '作废', n('dead')]]
    .filter(p => p[2]).map(([k, name, n]) => { const el = h('span', {class: 'p-' + k}, h('i', {}), h('b', {}, String(n)), h('small', {}, name)); el.style.flexGrow = String(n); return el; }));
}
const stateIcon = (state, pic) => h('span', {class: 'state-icon p-' + ({limited: 'arrears', unproven: 'untested', manual: 'untested'}[state] || state), 'aria-hidden': 'true'}, pic ? SOLID[pic] ? glyph(pic) : icon(pic) : h('b', {}, '¥0'));
const STATE_PIC = {free: 'spark', arrears: '', limited: 'lock', unproven: 'search', untested: 'search', manual: 'note', expired: 'person', dead: 'trash'};

function reportPage() {
  const sums = moneyTotals(), s = rich() ? {...data.summary, total: core().length, vendors: keyVendors()} : data.summary;
  if (!entries().length) return [addFirst()];
  const of = (g, b) => standing(core().filter(x => x.view.vendor === g.name), ...b[2]), groupRelay = g => relay(core().find(x => x.view.vendor === g.name));
  const sum = g => money(g.money) ? (groupRelay(g) ? '中转站说 ' : '') + money(g.money) : '';
  const why = reasons(), more = !!scrolls.reasons, trouble = core().filter(x => !['good', 'free'].includes(stand(x))).sort(best), held = wallets(), free = standing(core(), 'free');
  return [
    pageTop('报告', [h('p', {class: 'say'}, h('b', {}, (extras().length ? 'AI 钥匙 ' + s.total + ' 把里 ' : s.total + ' 条里 ') + goodKeys() + (extras().length ? ' 把能用' : ' 条能用')), free ? '，' + free + (extras().length ? ' 把' : ' 条') + '只有免费模型' : ''),
      h('p', {class: 'said'}, '官方账户能花 ' + (money(sums.official).replace(' ＋ ', ' 和 ') || '查不到') + (lockedNote() ? '，' + lockedNote() : '') + (money(sums.relay) ? '。中转站自己说还有 ' + money(sums.relay) + '，没核实' : '')), totalNotes(),
      h('p', {class: 'said print-only'}, '生成于 ' + when(new Date().toISOString()))]),
    h('div', {class: 'page-in two'}, h('div', {class: 'front-col'},
      h('section', {class: 'part'}, shareBar()),
      why.length ? h('section', {class: 'part noprint'}, secHead('没算进能用的，为什么', trouble.length + ' 条'),
        (more ? why : why.slice(0, 5)).map(r => h('button', {class: 'line', onclick: () => push({title: WORD[r.state] || '只有免费模型', ids: r.list.map(x => x.id), why: true})}, stateIcon(r.state, STATE_PIC[r.state]),
          h('span', {class: 'line-text'}, h('b', {}, r.why), h('small', {}, spread(r.list))), h('span', {class: 'line-value'}, String(r.list.length)), glyph('next'))),
        why.length > 5 ? h('button', {class: 'more-toggle', 'aria-expanded': String(more), onclick: () => { scrolls.reasons = !more; renderBody(); }}, h('span', {}, more ? '收起' : '还有 ' + (why.length - 5) + ' 种原因'), glyph('next')) : null) : null,
      h('div', {class: 'noprint'}, spendPart(held, true)), extras().length ? h('div', {class: 'noprint'}, othersPart()) : null),
    h('div', {class: 'front-col'},
      h('section', {class: 'part alive vendors-list'}, secHead('各家还剩几把能用', '能用 / 一共'), aliveRows(s.vendors)),
      h('section', {class: 'part noprint'}, secHead('AI 用过什么', '看全部', openUsage), usageRows((data.ai_usage || []).slice(0, 3))),
      h('section', {class: 'part noprint'}, secHead('带走'),
        h('button', {class: 'line act', onclick: printReport}, icon('print'), h('span', {class: 'line-text'}, h('b', {}, '打印或存成 PDF'))),
        h('button', {class: 'line act', onclick: exportList}, icon('down2'), h('span', {class: 'line-text'}, h('b', {}, '导出清单表格'), h('small', {}, '只有名称、情况和余额，不含密钥')))))),
    h('section', {class: 'part print-only'}, secHead('各家情况'), h('table', {},
      h('thead', {}, h('tr', {}, h('th', {}, '厂商'), BUCKETS.filter(b => b[0] !== 'expired' || bucketCount(b)).map(b => h('th', {}, b[1])), h('th', {}, '余额'))),
      h('tbody', {}, s.vendors.map(g => h('tr', {}, h('td', {}, vendorLabel(g.name, groupRelay(g))), BUCKETS.filter(b => b[0] !== 'expired' || bucketCount(b)).map(b => h('td', {}, String(of(g, b)))), h('td', {}, sum(g) || '—')))))),
    h('section', {class: 'part print-only'}, secHead('没算进能用的和原因'), h('table', {}, h('tbody', {}, trouble.map(x => h('tr', {}, h('td', {}, full(x)), h('td', {}, stateWord(x)), h('td', {}, plain(x.view.why) + (x.view.at ? '，' + when(x.view.at) : '')))))))];
}

const sourceNames = {'ali-team':'百炼 · 团队席位','ali-wallet':'阿里云 · 账户','tc-plan':'腾讯 · 通用个人版','tc-hy':'腾讯 · 混元个人版','tc-wallet':'腾讯云 · 账户','ve-wallet':'火山引擎 · 账户','bce-month':'百度云 · 全产品月账单','aws-limit':'Bedrock · 区域上限','bce-cash':'百度云 · 现金快照',package:'自备额度快照'};
const reportOld = r => !Number.isFinite(Date.parse(r.at)) || Date.now() - Date.parse(r.at) > 900000;
function usageStatus(x) {
  const cap=x.usage_capability, u=x.activity_usage, reports=x.usage_reports || [];
  if (x.usage_owner_required || x.check?.owner_required) return '需所有者';
  if (x.usage_paused || x.check?.paused) return '已暂停';
  if (u?.reason || reports.some(p=>p.reason)) return '需核对';
  if (reports.length) return reports.some(reportOld) ? '含旧快照' : reports.some(p=>p.source!=='云端查询') ? '含快照' : '有云读数';
  if (u?.ark) return arkOld(u) ? '旧快照' : '有方舟读数';
  if (x.account_usage) return x.account_usage.state==='ok' && x.account_usage.windows?.length ? '有账号窗口' : '待核对登录';
  if (['ok','stale'].includes(x.view?.balance?.state)) return x.view.balance.state==='ok' ? '有余额记录' : '旧余额';
  if (x.response_rates?.windows?.length || x.rate) return '有限速记录';
  if (u) return u.source==='钥匙库实测' || u.source==='API 回执' ? '仅单次回执' : '有用量记录';
  if (x.membership && [x.membership.total,x.membership.remaining,x.membership.used].some(Number.isFinite)) return '有数量记录';
  return cap?.mode==='需绑定' ? '待绑定' : cap?.mode || '未分类';
}
function coveragePanel() {
  const list=entries().filter(x=>!x.directory_entry);
  const groups=new Map();
  for (const x of list) {
    const key=usageStatus(x);
    if (!groups.has(key)) groups.set(key,[]);
    groups.get(key).push(x);
  }
  const info=h('p',{class:'foot'},'共 '+list.length+' 条 · 按实际返回分组。余额、套餐、限速、单次回执和手动记录不能相加。点开条目查看来源。');
  const sections=[...groups].sort(([a],[b])=>Number(!/核对|待绑定|未分类/.test(a))-Number(!/核对|待绑定|未分类/.test(b)));
  const google = data.google_usage || [];
  const toggle = typeof data.agy_enabled === 'boolean' ? h('section',{class:'part'},
    secHead('Antigravity · 本机登录',data.agy_busy?'查询中':data.agy_enabled?'已开启':'未开启'),
    h('p',{class:'foot'},'只读查询服务机当前登录账号，每 5 分钟更新，服务重启后恢复默认。与单把 Key 的开关无关。'),
    h('button',{class:'chip',onclick:async e=>{
      const button=e.currentTarget,enabled=!data.agy_enabled;
      button.disabled=true;
      try {
        await call('/v5/antigravity',{enabled});
        closeModal(); await load(true);
        toast(enabled?'已开启，首次查询约需半分钟':'已停止自动查询');
      } catch(err) {button.disabled=false;toast(err.message,'bad');}
    }},data.agy_enabled?'停止自动查询':'开启自动查询')) : null;
  return h('div',{}, info, toggle, google.map(googlePanel), !list.length ? h('p',{class:'foot'},'暂无条目') : null,
    sections.map(([label,items])=>h('details',{class:'part',open:/核对|待绑定|未分类/.test(label)},
      h('summary',{},label+' · '+items.length),items.map(x=>h('button',{class:'line act',onclick:()=>{closeModal();openDetail(x.id);}},
        h('span',{class:'line-text'},h('b',{style:'overflow-wrap:anywhere'},x.label || x.view?.vendor || '未命名'),
          h('small',{},x.usage_capability?.detail || (x.usage_owner_required ? '仅所有者可查看' : '打开详情核对'))),glyph('next'))))));
}
function showCoverage() {
  present(modal,'form','用量覆盖',{left:h('button',{class:'tool',onclick:closeModal},'关闭')},[coveragePanel()],closeModal,true);
}
function sourcePart(x) {
  const cap=x.usage_capability, reports=x.usage_reports || [], rate=x.response_rates;
  if (!cap || x.usage_owner_required || x.usage_paused || x.check?.owner_required || x.check?.paused || x.account_usage) return null;
  if ((!cap.vendor || ['unknown','FOFA'].includes(cap.vendor)) && !rate?.windows?.length) return null;
  const note=t=>h('p',{class:'foot',style:'overflow-wrap:anywhere'},t);
  const whenRead=t=>new Date(t).toLocaleString('zh-CN',{hour12:false});
  const scopes=[...(cap.sources || []), ...(cap.vendor==='qianfan' ? ['bce-cash'] : []),'package'];
  const tpl=mode=>{
    if (mode==='package' || mode==='bce-cash') return JSON.stringify({source:'quota-snapshot',vendor:cap.vendor,mode,
      data:mode==='package' ? {unit:'Tokens',remaining:'替换为数字'} : {cashBalance:'替换为数字'}});
    const config={source:'cloud-cli',mode,profile:'PROFILE'};
    if (mode==='tc-plan'||mode==='tc-hy') config.region='ap-guangzhou';
    if (mode==='aws-limit') Object.assign(config,{region:'us-east-1',quota:'L-XXXXXXXX'});
    return JSON.stringify(config);
  };
  const help=h('details',{open:!reports.length && cap.mode==='需绑定' && !x.activity_usage?.ark},
    h('summary',{},'用量来源 · '+cap.detail),
    note('选择所需模板放到服务端 usage 目录。每个来源独立保存，可同时查看；替换配置名、地域或数字，不填密钥。'),
    scopes.map(mode=>h('div',{},h('button',{class:'chip',onclick:()=>copyPlain(tpl(mode))},'复制'+sourceNames[mode]+'模板'),note(x.id+'.'+mode+'.json'))));
  const unit={requests:'请求',tokens:'Token','input-tokens':'输入 Token','output-tokens':'输出 Token'};
  return h('section',{class:'part'},
    reports.map(p=>[secHead(sourceNames[p.mode],p.reason?'未查到':reportOld(p)?'旧读数':p.source),
      p.reason ? note(p.reason) : [p.report.rows.map(([label,v,u])=>cellOf(label,v+(u?' '+u:''))),note('采集时间 '+whenRead(p.at)+' · 不是单把 Key 的可用余额')]]),
    rate?.windows?.length ? [secHead('最近响应 · 限速窗口'),rate.windows.map(w=>{
      const expired=w.reset && Date.parse(w.reset)<=Date.now();
      return cellOf(unit[w.unit],expired?'已过重置时间':w.remaining+' / '+w.total,w.reset?'重置 '+whenRead(w.reset):'未返回重置时间');
    }),note('记录于 '+whenRead(rate.at)+' · 剩余 / 上限，不代表订阅或余额。')] : null,
    cap.vendor==='Gemini' ? h('details',{}, h('summary',{},'Google AI Studio / Vertex AI 项目配额'),
      note('项目共用配额。用只读 Cloud Monitoring 授权，项目模板保存为 usage/google-projects.json（0600）。不要填 Key。'),
      h('button',{class:'chip',onclick:()=>copyPlain(JSON.stringify({projects:[{project:'your-project-id',services:['studio','vertex']}]}))},'复制项目模板'),
      note('按 Key 查请求次数：另存 usage/'+x.id+'.json，填项目 ID 和 Key UID，不是 API Key。'),
      h('button',{class:'chip',onclick:()=>copyPlain(JSON.stringify({source:'google',project:'your-project-id',uid:'KEY-UID'}))},'复制请求数模板'),
      note('Antigravity 独立按本机 CLI 登录身份展示，不从 API Key 推断。')) : null,
    cap.vendor ? help : null);
}

function settingsPage() {
  const line = (pic, label, text, run, cls) => h('button', {class: 'line act' + (cls ? ' ' + cls : ''), onclick: run}, icon(pic), h('span', {class: 'line-text'}, h('b', {}, label), text ? h('small', {}, text) : null), glyph('next'));
  return [
    pageTop('设置', h('p', {class: 'said'}, '钥匙都加密放在钥匙库服务器上，只有自己的网络能打开。')),
    h('div', {class: 'page-in two'}, h('div', {class: 'front-col'},
      h('section', {class: 'part'}, secHead('手机'),
        line('phone', '给手机扫码登录', '出一个二维码，十分钟内有效', openPhone),
        line('offline', '打不开、要重新登录怎么办', '照着三步做就行', openHelp),
        shell ? null : h('p', {class: 'foot'}, '想像 App 一样打开：iPhone 在 Safari 里点“共享”，再点“添加到主屏幕”；安卓在浏览器菜单里选“添加到主屏幕”。')),
      h('section', {class: 'part'}, secHead('数据'),
        line('refresh', '刷新', data.summary.latest ? when(data.summary.latest) + ' 查过' : '', () => load()),
        line('chart', '用量覆盖', '逐项看待绑定、查询失败、读数和手动来源', showCoverage),
        line('spark', 'AI 用过什么', '哪个 AI、哪把钥匙、跑了什么', openUsage),
        rich() ? line('bell', '到期提醒', (n => n ? n + ' 条过期或者 7 天内到期' : '7 天内没有到期的')(troubled(entries()).filter(p => ['over', 'week'].includes(p[1].group)).length), openDue) : null,
        line('down2', '导出清单表格', '不含密钥', exportList))),
    h('div', {class: 'front-col'}, gate ? h('section', {class: 'part'}, secHead('给工具用'), line('hub', '聚合网关', gateWord(), openGate)) : null,
      h('section', {class: 'part'}, secHead('安全'),
      line('lock', '退出其他所有设备', '手机丢了就点这个，这台保持登录', async () => {
        if (!await ask({title: '退出其他所有设备？', message: '其他浏览器和手机（包括旧手机 App）立刻退出，没用过的登录码一起作废。这台保持登录。', ok: '让它们退出', danger: true})) return;
        try { const out = await call('/api/signout-others', {x: 1}); toast('已撤掉 ' + out.removed + ' 台', 'good'); } catch (e) { toast(e.message, 'bad'); }
      }, 'danger'),
      line('out', '退出登录', '这台以后要重新扫码', async () => {
        if (!await ask({title: '退出登录？', message: '这台设备以后要重新扫码。', ok: '退出', danger: true})) return;
        try { await call('/api/logout', {x: 1}); } catch (e) { return toast(e.message, 'bad'); }
        sessionStorage.removeItem('kv'); data = null; closeAll(); showLogin();
      }, 'danger'),
      h('p', {class: 'foot'}, '旧手机 App 里“只存这台手机”的东西，这里看不到。')))),
  ];
}

// ---------- everything that is not an AI key ----------
// A newer Mac counts AI keys apart (summary.ai_total); an older one does not, and then nothing below shows and the page is as
// it was. AI keys stay the main thing: what is counted, summed and drawn on the overview is only ever about them.
const rich = () => !!data && !!data.summary && 'ai_total' in data.summary;
const isAi = x => x.kind === 'api_key' || x.kind === 'account';
// Navigation is independent of the stored kind: editing, checking and retrieval still use that kind.
// Prefer the public usage descriptor. A manual tag also works for providers without a usage adapter.
function loginName(x) {
  const u = usageOf(x);
  if (u) return u.name || u.vendor || 'AI 账号';
  const tag = (x.tags || []).find(t => /^AI\s*账号(?:登录)?[：:]\s*\S/i.test(t));
  if (tag && ['account', 'other', 'token', 'membership', 'password', 'api_key'].includes(x.kind)) return tag.replace(/^[^：:]+[：:]\s*/, '').trim();
  const f = x.fields || {}, label = [f.service_name, f.category, x.label].filter(Boolean).join(' ');
  const account = x.kind === 'account';
  if (!account && !['other', 'token', 'password', 'membership'].includes(x.kind)) return '';
  if (!account && x.service && x.service !== 'other') return '';
  const explicit = /登录|账号|账户|\boauth2?\b|\bsign[- ]?in\b|\bcli\b|\bauth\.json\b/i.test(label);
  if (!account && (!explicit || /api[ _-]?key|密钥|钥匙/i.test(label))) return '';
  const brand = label.match(/\b(Codex|ChatGPT|OpenAI|Claude|Anthropic|Gemini|Copilot|Cursor|Grok|Perplexity|DeepSeek|Kimi|Qwen|Windsurf)\b/i);
  return brand ? brand[0] : account ? f.service_name || x.provider || 'AI 账号' : '';
}
const isLogin = x => rich() && !!loginName(x);
const inShelf = x => isAi(x) && !isLogin(x);
const core = () => rich() ? entries().filter(inShelf) : entries();
const extras = () => rich() ? entries().filter(x => !inShelf(x)) : [];
const otherEntries = () => extras().filter(x => !isLogin(x));
const goodKeys = () => rich() ? standing(core(), 'good') : data.summary.counts.good || 0;
// The server counts legacy OAuth rows stored as api_key. Count only rows the shelf actually shows.
function keyVendors() {
  if (!rich()) return data.summary.vendors;
  const groups = new Map();
  for (const x of core()) {
    const name = x.view.vendor;
    if (!groups.has(name)) groups.set(name, {total: 0, counts: {good: 0}});
    const g = groups.get(name);
    g.total++;
    const state = x.view.state;
    g.counts[state] = (g.counts[state] || 0) + 1;
  }
  return data.summary.vendors.filter(g => groups.has(g.name)).map(g => ({...g, ...groups.get(g.name)}));
}
const CATS = [['ai', 'AI 钥匙', 'key', 'AI'], ['signin', 'AI 账号登录', 'person', 'AI 账号'], ['recon', '测绘平台', 'radar'], ['dev', '开发和云', 'cloud'], ['bot', '机器人', 'bot'], ['host', '服务器和数据库', 'server'], ['member', '会员', 'star'], ['login', '账号密码', 'person'], ['misc', '其他', 'box']];
const catName = id => (CATS.find(c => c[0] === id) || ['', '其他'])[1];
const SERVICE = {cloudflare_global: 'Cloudflare Global API Key', github: 'GitHub', gitlab: 'GitLab', huggingface: 'Hugging Face', cloudflare: 'Cloudflare', aws: 'AWS', aliyun: '阿里云', tencent: '腾讯云', volcengine: '火山引擎', stripe: 'Stripe', telegram: 'Telegram', discord: 'Discord', slack: 'Slack',
  feishu: '飞书', dingtalk: '钉钉', wecom: '企业微信', dnspod: 'DNSPod', postgres: 'PostgreSQL', mysql: 'MySQL', redis: 'Redis', mongodb: 'MongoDB', fofa: 'FOFA', shodan: 'Shodan', censys: 'Censys', zoomeye: 'ZoomEye', quake: '360 Quake', hunter: '鹰图',
  netlas: 'Netlas', binaryedge: 'BinaryEdge', daydaymap: 'DayDayMap', onyphe: 'Onyphe', fullhunt: 'FullHunt', criminalip: 'Criminal IP', leakix: 'LeakIX', other: '别的'};
// Where the owner looks for himself. Only addresses written here are ever opened, never one that came with an entry.
const OFFICE = {github: 'https://github.com/settings/tokens', gitlab: 'https://gitlab.com', huggingface: 'https://huggingface.co/settings/tokens', cloudflare: 'https://dash.cloudflare.com', aws: 'https://console.aws.amazon.com', aliyun: 'https://home.console.aliyun.com', tencent: 'https://console.cloud.tencent.com',
  volcengine: 'https://console.volcengine.com', stripe: 'https://dashboard.stripe.com', telegram: 'https://t.me/BotFather', discord: 'https://discord.com/developers/applications', slack: 'https://api.slack.com/apps', feishu: 'https://open.feishu.cn', dingtalk: 'https://open.dingtalk.com', wecom: 'https://work.weixin.qq.com',
  dnspod: 'https://console.dnspod.cn', fofa: 'https://fofa.info', shodan: 'https://account.shodan.io', censys: 'https://platform.censys.io', zoomeye: 'https://www.zoomeye.org', quake: 'https://quake.360.net', hunter: 'https://hunter.qianxin.com', netlas: 'https://app.netlas.io', binaryedge: 'https://app.binaryedge.io',
  daydaymap: 'https://www.daydaymap.com', onyphe: 'https://www.onyphe.io', fullhunt: 'https://fullhunt.io', criminalip: 'https://www.criminalip.io', leakix: 'https://leakix.net'};
// Each kind: its name, where it is filed, what its secret is called, and the few boxes that are really about it. at: b = the
// entry itself, f = its own details, m = plan and quota. must: cannot be saved without.
const box = (at, key, label, more) => ({at, key, label, ...more});
const HOST = box('f', 'host', '服务器地址', {hint: '比如 nas.example.com'}), PORT = box('f', 'port', '端口', {hint: '不填就是默认的', num: true}), DUE = box('b', 'expires_at', '哪天到期', {date: true}), WHO = box('b', 'linked_account', '登录的是哪个账号', {hint: '邮箱或者手机号'});
const KINDS = {
  platform: {name: '测绘平台', cat: 'recon', pic: 'radar', secret: '钥匙', hint: 'FOFA、Shodan、Censys 这些', from: 'fofa shodan censys zoomeye quake hunter netlas binaryedge daydaymap onyphe fullhunt criminalip leakix other', need: [WHO], more: [box('f', 'organization', '组织')], plan: true},
  token: {name: '令牌', cat: 'dev', pic: 'lock', secret: '令牌', hint: 'GitHub、Cloudflare 这些', from: 'github gitlab huggingface cloudflare cloudflare_global slack discord other', need: [box('b','username','Cloudflare 注册邮箱',{only:'cloudflare_global',must:true,hint:'name@example.com'}), box('b', 'account', '账户 ID', {only: 'cloudflare', hint: '只有账户级令牌要填'}), box('b', 'username', 'Access Key ID', {only: 'aws'})], more: [box('f', 'project', '哪个项目'), box('f', 'scopes', '有哪些权限'), DUE]},
  cloud: {name: '云密钥对', cat: 'dev', pic: 'cloud', secret: 'Secret Key', hint: '一个 ID 配一个密钥', from: 'aws aliyun tencent volcengine other', need: [box('b', 'username', 'Access Key ID', {must: true, first: true})], more: [box('f', 'region', '地区'), box('f', 'project', '哪个项目'), DUE], plan: true},
  dns: {name: '域名和 DNS', cat: 'dev', pic: 'globe', secret: '令牌', hint: '改域名解析用的', from: 'cloudflare dnspod other', need: [box('f', 'domain', '管哪个域名'), DUE], more: [box('f', 'zone_id', '区域 ID')]},
  payment: {name: '支付', cat: 'dev', pic: 'card', secret: '支付密钥', hint: 'Stripe 这些，能动钱', from: 'stripe other', need: [box('f', 'environment', '正式还是测试', {of: [['live', '正式，真收钱'], ['test', '测试']]})], more: [box('f', 'merchant_id', '商户号'), DUE]},
  bot: {name: '机器人', cat: 'bot', pic: 'bot', secret: '机器人令牌', hint: 'Telegram、Slack、飞书', from: 'telegram discord slack feishu dingtalk wecom other', need: [], more: [box('f', 'app_id', '应用 ID'), box('f', 'workspace', '哪个团队'), DUE]},
  webhook: {name: '推送地址', cat: 'bot', pic: 'send', secret: '完整网址', hint: '往群里发消息的网址', from: 'feishu dingtalk wecom slack discord other', need: [box('f', 'channel', '发到哪个群')], more: [DUE]},
  ssh: {name: 'SSH 私钥', cat: 'host', pic: 'term', local: true, secret: '私钥', hint: '主机、账号和私钥', rows: 5, need: [HOST, box('b', 'username', '登录用户名'), PORT], more: [box('f', 'fingerprint', '指纹'), box('f', 'panel', '哪吒面板别名'), box('f', 'node_id', '哪吒节点 ID'), DUE]},
  nezha: {name: '哪吒面板', cat: 'host', pic: 'server', local: true, secret: '面板 API Token', hint: '保管面板地址和令牌，不连接服务器', need: [box('b', 'base_url', '面板地址', {first: true, must: true, hint: 'https://panel.example.com'}), DUE], more: []},
  quark_cookie: {name: '夸克网盘 Cookie', cat: 'login', pic: 'lock', local: true, secret: 'Cookie', hint: '仅加密保管，不代登录', need: [WHO, DUE], more: []},
  drive115_cookie: {name: '115 网盘 Cookie', cat: 'login', pic: 'lock', local: true, secret: 'Cookie', hint: '仅加密保管，不代登录', need: [WHO, DUE], more: []},
  vps: {name: '服务器登录', cat: 'host', pic: 'server', secret: '密码', hint: '地址、账号和密码', need: [{...HOST, must: true, first: true}, box('b', 'username', '账号', {must: true, first: true, hint: '比如 root'}), PORT, DUE], more: [], plan: true},
  database: {name: '数据库', cat: 'host', pic: 'db', secret: '整条连接串', hint: 'postgresql:// 这种', from: 'postgres mysql redis mongodb other', need: [], more: [HOST, PORT, box('f', 'database', '库名'), box('b', 'username', '账号')]},
  certificate: {name: '证书', cat: 'host', pic: 'seal', secret: '证书内容', hint: '从 BEGIN 到 END 整段', rows: 5, need: [box('f', 'domain', '哪个域名的'), DUE], more: [box('f', 'issuer', '谁发的'), box('f', 'serial', '编号')]},
  membership: {name: '会员', cat: 'member', pic: 'star', secret: '', hint: '等级、额度、几号到期', need: [box('f', 'service_name', '哪家的会员', {must: true, hint: '比如 ChatGPT'}), WHO], more: [], plan: 'open'},
  password: {name: '账号密码', cat: 'login', pic: 'person', secret: '密码', hint: '网站、路由器后台', need: [box('b', 'base_url', '网址', {first: true}), box('b', 'username', '账号', {first: true})], more: [DUE]},
  email: {name: '邮箱授权码', cat: 'login', pic: 'mail', secret: '授权码', hint: '给软件收发邮件用的', need: [box('b', 'username', '邮箱', {must: true, first: true})], more: [box('f', 'smtp_host', '发信服务器'), box('f', 'imap_host', '收信服务器'), DUE]},
  totp: {name: '两步验证', cat: 'login', pic: 'shield', secret: '种子', hint: '扫码时那串字母', need: [box('f', 'issuer', '哪家的')], more: [box('b', 'username', '账号')]},
  recovery: {name: '恢复码', cat: 'login', pic: 'list', secret: '恢复码', hint: '手机丢了用来登录的', rows: 4, need: [box('f', 'issuer', '哪家的')], more: []},
  license: {name: '软件序列号', cat: 'misc', pic: 'tag', secret: '序列号', hint: '买断的软件', need: [box('f', 'product', '哪个软件', {first: true}), DUE], more: [box('f', 'edition', '版本'), box('f', 'seats', '能装几台')]},
  note: {name: '备注', cat: 'misc', pic: 'note', secret: '内容', hint: '随便记点什么', rows: 5, need: [], more: []},
  other: {name: '别的', cat: 'misc', pic: 'box', secret: '内容', hint: '上面都不是', rows: 3, need: [box('f', 'category', '算哪一类')], more: [DUE], plan: true},
};
const kindOf = x => KINDS[x.kind] || KINDS.other;
const catOf = x => isLogin(x) ? 'signin' : isAi(x) ? 'ai' : kindOf(x).cat;
// The ways a plan is counted in time, and money.
const PERIODS = [['月', '每月'], ['年', '每年'], ['季', '每季'], ['周', '每周'], ['次', '一次买断']];
const every = p => (PERIODS.find(q => q[0] === p) || ['', p])[1];
const MEMBER = [box('m', 'tier', '等级', {hint: '比如 Plus、个人会员'}), box('m', 'remaining', '额度还剩多少', {num: true, with: 'unit'}), box('m', 'total', '额度一共多少', {num: true}), box('m', 'resets_at', '额度哪天重新算', {date: true}),
  {...DUE}, box('m', 'auto_renew', '到期会自动续费扣钱', {yes: true}), box('m', 'price', '每期多少钱', {num: true, with: 'currency'}), box('m', 'period', '多久交一次', {of: [['', '不填'], ...PERIODS]})];

// Pictures. Glyph shapes: Simple Icons (https://simpleicons.org), CC0 1.0; the colours are in style.css.
// Shodan and FOFA are not in that set: drawn here, simplified, after their own marks.
const GLYPHS = {
  'shodan': 'M1.1 9.4a5.3 5.3 0 1 1 10.6 0a5.3 5.3 0 1 1 -10.6 0zM9 5.9a4.6 4.6 0 1 1 9.2 0a4.6 4.6 0 1 1 -9.2 0zM10.3 16.7a6.2 6.2 0 1 1 12.4 0a6.2 6.2 0 1 1 -12.4 0zM3.2 9.4a3.2 3.2 0 1 0 6.4 0a3.2 3.2 0 1 0 -6.4 0zM10.9 5.9a2.7 2.7 0 1 0 5.4 0a2.7 2.7 0 1 0 -5.4 0zM12.7 16.7a3.8 3.8 0 1 0 7.6 0a3.8 3.8 0 1 0 -7.6 0z',
  'fofa': 'M1.2 11.2a10 10 0 1 1 20 0a10 10 0 1 1 -20 0zM3.3 11.2a7.9 7.9 0 1 0 15.8 0a7.9 7.9 0 1 0 -15.8 0zM8.2 6.6h6.6v2.2h-4.2v2h3.7v2.2h-3.7v4H8.2zM17.200 18.800l1.700-1.700 4.100 4.100-1.700 1.700z',
  'telegram': 'M11.944 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0a12 12 0 0 0-.056 0zm4.962 7.224c.1-.002.321.023.465.14a.506.506 0 0 1 .171.325c.016.093.036.306.02.472-.18 1.898-.962 6.502-1.36 8.627-.168.9-.499 1.201-.82 1.23-.696.065-1.225-.46-1.9-.902-1.056-.693-1.653-1.124-2.678-1.8-1.185-.78-.417-1.21.258-1.91.177-.184 3.247-2.977 3.307-3.23.007-.032.014-.15-.056-.212s-.174-.041-.249-.024c-.106.024-1.793 1.14-5.061 3.345-.48.33-.913.49-1.302.48-.428-.008-1.252-.241-1.865-.44-.752-.245-1.349-.374-1.297-.789.027-.216.325-.437.893-.663 3.498-1.524 5.83-2.529 6.998-3.014 3.332-1.386 4.025-1.627 4.476-1.635z',
  'discord': 'M20.317 4.3698a19.7913 19.7913 0 00-4.8851-1.5152.0741.0741 0 00-.0785.0371c-.211.3753-.4447.8648-.6083 1.2495-1.8447-.2762-3.68-.2762-5.4868 0-.1636-.3933-.4058-.8742-.6177-1.2495a.077.077 0 00-.0785-.037 19.7363 19.7363 0 00-4.8852 1.515.0699.0699 0 00-.0321.0277C.5334 9.0458-.319 13.5799.0992 18.0578a.0824.0824 0 00.0312.0561c2.0528 1.5076 4.0413 2.4228 5.9929 3.0294a.0777.0777 0 00.0842-.0276c.4616-.6304.8731-1.2952 1.226-1.9942a.076.076 0 00-.0416-.1057c-.6528-.2476-1.2743-.5495-1.8722-.8923a.077.077 0 01-.0076-.1277c.1258-.0943.2517-.1923.3718-.2914a.0743.0743 0 01.0776-.0105c3.9278 1.7933 8.18 1.7933 12.0614 0a.0739.0739 0 01.0785.0095c.1202.099.246.1981.3728.2924a.077.077 0 01-.0066.1276 12.2986 12.2986 0 01-1.873.8914.0766.0766 0 00-.0407.1067c.3604.698.7719 1.3628 1.225 1.9932a.076.076 0 00.0842.0286c1.961-.6067 3.9495-1.5219 6.0023-3.0294a.077.077 0 00.0313-.0552c.5004-5.177-.8382-9.6739-3.5485-13.6604a.061.061 0 00-.0312-.0286zM8.02 15.3312c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9555-2.4189 2.157-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.9555 2.4189-2.1569 2.4189zm7.9748 0c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9554-2.4189 2.1569-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.946 2.4189-2.1568 2.4189Z',
  'stripe': 'M13.976 9.15c-2.172-.806-3.356-1.426-3.356-2.409 0-.831.683-1.305 1.901-1.305 2.227 0 4.515.858 6.09 1.631l.89-5.494C18.252.975 15.697 0 12.165 0 9.667 0 7.589.654 6.104 1.872 4.56 3.147 3.757 4.992 3.757 7.218c0 4.039 2.467 5.76 6.476 7.219 2.585.92 3.445 1.574 3.445 2.583 0 .98-.84 1.545-2.354 1.545-1.875 0-4.965-.921-6.99-2.109l-.9 5.555C5.175 22.99 8.385 24 11.714 24c2.641 0 4.843-.624 6.328-1.813 1.664-1.305 2.525-3.236 2.525-5.732 0-4.128-2.524-5.851-6.594-7.305h.003z',
  'gitlab': 'm23.6004 9.5927-.0337-.0862L20.3.9814a.851.851 0 0 0-.3362-.405.8748.8748 0 0 0-.9997.0539.8748.8748 0 0 0-.29.4399l-2.2055 6.748H7.5375l-2.2057-6.748a.8573.8573 0 0 0-.29-.4412.8748.8748 0 0 0-.9997-.0537.8585.8585 0 0 0-.3362.4049L.4332 9.5015l-.0325.0862a6.0657 6.0657 0 0 0 2.0119 7.0105l.0113.0087.03.0213 4.976 3.7264 2.462 1.8633 1.4995 1.1321a1.0085 1.0085 0 0 0 1.2197 0l1.4995-1.1321 2.4619-1.8633 5.006-3.7489.0125-.01a6.0682 6.0682 0 0 0 2.0094-7.003z',
  'slack': 'M5.042 15.165a2.528 2.528 0 0 1-2.52 2.523A2.528 2.528 0 0 1 0 15.165a2.527 2.527 0 0 1 2.522-2.52h2.52v2.52zM6.313 15.165a2.527 2.527 0 0 1 2.521-2.52 2.527 2.527 0 0 1 2.521 2.52v6.313A2.528 2.528 0 0 1 8.834 24a2.528 2.528 0 0 1-2.521-2.522v-6.313zM8.834 5.042a2.528 2.528 0 0 1-2.521-2.52A2.528 2.528 0 0 1 8.834 0a2.528 2.528 0 0 1 2.521 2.522v2.52H8.834zM8.834 6.313a2.528 2.528 0 0 1 2.521 2.521 2.528 2.528 0 0 1-2.521 2.521H2.522A2.528 2.528 0 0 1 0 8.834a2.528 2.528 0 0 1 2.522-2.521h6.312zM18.956 8.834a2.528 2.528 0 0 1 2.522-2.521A2.528 2.528 0 0 1 24 8.834a2.528 2.528 0 0 1-2.522 2.521h-2.522V8.834zM17.688 8.834a2.528 2.528 0 0 1-2.523 2.521 2.527 2.527 0 0 1-2.52-2.521V2.522A2.527 2.527 0 0 1 15.165 0a2.528 2.528 0 0 1 2.523 2.522v6.312zM15.165 18.956a2.528 2.528 0 0 1 2.523 2.522A2.528 2.528 0 0 1 15.165 24a2.527 2.527 0 0 1-2.52-2.522v-2.522h2.52zM15.165 17.688a2.527 2.527 0 0 1-2.52-2.523 2.526 2.526 0 0 1 2.52-2.52h6.313A2.527 2.527 0 0 1 24 15.165a2.528 2.528 0 0 1-2.522 2.523h-6.313z',
  'postgres': 'M23.5594 14.7228a.5269.5269 0 0 0-.0563-.1191c-.139-.2632-.4768-.3418-1.0074-.2321-1.6533.3411-2.2935.1312-2.5256-.0191 1.342-2.0482 2.445-4.522 3.0411-6.8297.2714-1.0507.7982-3.5237.1222-4.7316a1.5641 1.5641 0 0 0-.1509-.235C21.6931.9086 19.8007.0248 17.5099.0005c-1.4947-.0158-2.7705.3461-3.1161.4794a9.449 9.449 0 0 0-.5159-.0816 8.044 8.044 0 0 0-1.3114-.1278c-1.1822-.0184-2.2038.2642-3.0498.8406-.8573-.3211-4.7888-1.645-7.2219.0788C.9359 2.1526.3086 3.8733.4302 6.3043c.0409.818.5069 3.334 1.2423 5.7436.4598 1.5065.9387 2.7019 1.4334 3.582.553.9942 1.1259 1.5933 1.7143 1.7895.4474.1491 1.1327.1441 1.8581-.7279.8012-.9635 1.5903-1.8258 1.9446-2.2069.4351.2355.9064.3625 1.39.3772a.0569.0569 0 0 0 .0004.0041 11.0312 11.0312 0 0 0-.2472.3054c-.3389.4302-.4094.5197-1.5002.7443-.3102.064-1.1344.2339-1.1464.8115-.0025.1224.0329.2309.0919.3268.2269.4231.9216.6097 1.015.6331 1.3345.3335 2.5044.092 3.3714-.6787-.017 2.231.0775 4.4174.3454 5.0874.2212.5529.7618 1.9045 2.4692 1.9043.2505 0 .5263-.0291.8296-.0941 1.7819-.3821 2.5557-1.1696 2.855-2.9059.1503-.8707.4016-2.8753.5388-4.1012.0169-.0703.0357-.1207.057-.1362.0007-.0005.0697-.0471.4272.0307a.3673.3673 0 0 0 .0443.0068l.2539.0223.0149.001c.8468.0384 1.9114-.1426 2.5312-.4308.6438-.2988 1.8057-1.0323 1.5951-1.6698zM2.371 11.8765c-.7435-2.4358-1.1779-4.8851-1.2123-5.5719-.1086-2.1714.4171-3.6829 1.5623-4.4927 1.8367-1.2986 4.8398-.5408 6.108-.13-.0032.0032-.0066.0061-.0098.0094-2.0238 2.044-1.9758 5.536-1.9708 5.7495-.0002.0823.0066.1989.0162.3593.0348.5873.0996 1.6804-.0735 2.9184-.1609 1.1504.1937 2.2764.9728 3.0892.0806.0841.1648.1631.2518.2374-.3468.3714-1.1004 1.1926-1.9025 2.1576-.5677.6825-.9597.5517-1.0886.5087-.3919-.1307-.813-.5871-1.2381-1.3223-.4796-.839-.9635-2.0317-1.4155-3.5126zm6.0072 5.0871c-.1711-.0428-.3271-.1132-.4322-.1772.0889-.0394.2374-.0902.4833-.1409 1.2833-.2641 1.4815-.4506 1.9143-1.0002.0992-.126.2116-.2687.3673-.4426a.3549.3549 0 0 0 .0737-.1298c.1708-.1513.2724-.1099.4369-.0417.156.0646.3078.26.3695.4752.0291.1016.0619.2945-.0452.4444-.9043 1.2658-2.2216 1.2494-3.1676 1.0128zm2.094-3.988-.0525.141c-.133.3566-.2567.6881-.3334 1.003-.6674-.0021-1.3168-.2872-1.8105-.8024-.6279-.6551-.9131-1.5664-.7825-2.5004.1828-1.3079.1153-2.4468.079-3.0586-.005-.0857-.0095-.1607-.0122-.2199.2957-.2621 1.6659-.9962 2.6429-.7724.4459.1022.7176.4057.8305.928.5846 2.7038.0774 3.8307-.3302 4.7363-.084.1866-.1633.3629-.2311.5454zm7.3637 4.5725c-.0169.1768-.0358.376-.0618.5959l-.146.4383a.3547.3547 0 0 0-.0182.1077c-.0059.4747-.054.6489-.115.8693-.0634.2292-.1353.4891-.1794 1.0575-.11 1.4143-.8782 2.2267-2.4172 2.5565-1.5155.3251-1.7843-.4968-2.0212-1.2217a6.5824 6.5824 0 0 0-.0769-.2266c-.2154-.5858-.1911-1.4119-.1574-2.5551.0165-.5612-.0249-1.9013-.3302-2.6462.0044-.2932.0106-.5909.019-.8918a.3529.3529 0 0 0-.0153-.1126 1.4927 1.4927 0 0 0-.0439-.208c-.1226-.4283-.4213-.7866-.7797-.9351-.1424-.059-.4038-.1672-.7178-.0869.067-.276.1831-.5875.309-.9249l.0529-.142c.0595-.16.134-.3257.213-.5012.4265-.9476 1.0106-2.2453.3766-5.1772-.2374-1.0981-1.0304-1.6343-2.2324-1.5098-.7207.0746-1.3799.3654-1.7088.5321a5.6716 5.6716 0 0 0-.1958.1041c.0918-1.1064.4386-3.1741 1.7357-4.4823a4.0306 4.0306 0 0 1 .3033-.276.3532.3532 0 0 0 .1447-.0644c.7524-.5706 1.6945-.8506 2.802-.8325.4091.0067.8017.0339 1.1742.081 1.939.3544 3.2439 1.4468 4.0359 2.3827.8143.9623 1.2552 1.9315 1.4312 2.4543-1.3232-.1346-2.2234.1268-2.6797.779-.9926 1.4189.543 4.1729 1.2811 5.4964.1353.2426.2522.4522.2889.5413.2403.5825.5515.9713.7787 1.2552.0696.087.1372.1714.1885.245-.4008.1155-1.1208.3825-1.0552 1.717-.0123.1563-.0423.4469-.0834.8148-.0461.2077-.0702.4603-.0994.7662zm.8905-1.6211c-.0405-.8316.2691-.9185.5967-1.0105a2.8566 2.8566 0 0 0 .135-.0406 1.202 1.202 0 0 0 .1342.103c.5703.3765 1.5823.4213 3.0068.1344-.2016.1769-.5189.3994-.9533.6011-.4098.1903-1.0957.333-1.7473.3636-.7197.0336-1.0859-.0807-1.1721-.151zm.5695-9.2712c-.0059.3508-.0542.6692-.1054 1.0017-.055.3576-.112.7274-.1264 1.1762-.0142.4368.0404.8909.0932 1.3301.1066.887.216 1.8003-.2075 2.7014a3.5272 3.5272 0 0 1-.1876-.3856c-.0527-.1276-.1669-.3326-.3251-.6162-.6156-1.1041-2.0574-3.6896-1.3193-4.7446.3795-.5427 1.3408-.5661 2.1781-.463zm.2284 7.0137a12.3762 12.3762 0 0 0-.0853-.1074l-.0355-.0444c.7262-1.1995.5842-2.3862.4578-3.4385-.0519-.4318-.1009-.8396-.0885-1.2226.0129-.4061.0666-.7543.1185-1.0911.0639-.415.1288-.8443.1109-1.3505.0134-.0531.0188-.1158.0118-.1902-.0457-.4855-.5999-1.938-1.7294-3.253-.6076-.7073-1.4896-1.4972-2.6889-2.0395.5251-.1066 1.2328-.2035 2.0244-.1859 2.0515.0456 3.6746.8135 4.8242 2.2824a.908.908 0 0 1 .0667.1002c.7231 1.3556-.2762 6.2751-2.9867 10.5405zm-8.8166-6.1162c-.025.1794-.3089.4225-.6211.4225a.5821.5821 0 0 1-.0809-.0056c-.1873-.026-.3765-.144-.5059-.3156-.0458-.0605-.1203-.178-.1055-.2844.0055-.0401.0261-.0985.0925-.1488.1182-.0894.3518-.1226.6096-.0867.3163.0441.6426.1938.6113.4186zm7.9305-.4114c.0111.0792-.049.201-.1531.3102-.0683.0717-.212.1961-.4079.2232a.5456.5456 0 0 1-.075.0052c-.2935 0-.5414-.2344-.5607-.3717-.024-.1765.2641-.3106.5611-.352.297-.0414.6111.0088.6356.1851z',
  'mysql': 'M16.405 5.501c-.115 0-.193.014-.274.033v.013h.014c.054.104.146.18.214.273.054.107.1.214.154.32l.014-.015c.094-.066.14-.172.14-.333-.04-.047-.046-.094-.08-.14-.04-.067-.126-.1-.18-.153zM5.77 18.695h-.927a50.854 50.854 0 00-.27-4.41h-.008l-1.41 4.41H2.45l-1.4-4.41h-.01a72.892 72.892 0 00-.195 4.41H0c.055-1.966.192-3.81.41-5.53h1.15l1.335 4.064h.008l1.347-4.064h1.095c.242 2.015.384 3.86.428 5.53zm4.017-4.08c-.378 2.045-.876 3.533-1.492 4.46-.482.716-1.01 1.073-1.583 1.073-.153 0-.34-.046-.566-.138v-.494c.11.017.24.026.386.026.268 0 .483-.075.647-.222.197-.18.295-.382.295-.605 0-.155-.077-.47-.23-.944L6.23 14.615h.91l.727 2.36c.164.536.233.91.205 1.123.4-1.064.678-2.227.835-3.483zm12.325 4.08h-2.63v-5.53h.885v4.85h1.745zm-3.32.135l-1.016-.5c.09-.076.177-.158.255-.25.433-.506.648-1.258.648-2.253 0-1.83-.718-2.746-2.155-2.746-.704 0-1.254.232-1.65.697-.43.508-.646 1.256-.646 2.245 0 .972.19 1.686.574 2.14.35.41.877.615 1.583.615.264 0 .506-.033.725-.098l1.325.772.36-.622zM15.5 17.588c-.225-.36-.337-.94-.337-1.736 0-1.393.424-2.09 1.27-2.09.443 0 .77.167.977.5.224.362.336.936.336 1.723 0 1.404-.424 2.108-1.27 2.108-.445 0-.77-.167-.978-.5zm-1.658-.425c0 .47-.172.856-.516 1.156-.344.3-.803.45-1.384.45-.543 0-1.064-.172-1.573-.515l.237-.476c.438.22.833.328 1.19.328.332 0 .593-.073.783-.22a.754.754 0 00.3-.615c0-.33-.23-.61-.648-.845-.388-.213-1.163-.657-1.163-.657-.422-.307-.632-.636-.632-1.177 0-.45.157-.81.47-1.085.315-.278.72-.415 1.22-.415.512 0 .98.136 1.4.41l-.213.476a2.726 2.726 0 00-1.064-.23c-.283 0-.502.068-.654.206a.685.685 0 00-.248.524c0 .328.234.61.666.85.393.215 1.187.67 1.187.67.433.305.648.63.648 1.168zm9.382-5.852c-.535-.014-.95.04-1.297.188-.1.04-.26.04-.274.167.055.053.063.14.11.214.08.134.218.313.346.407.14.11.28.216.427.31.26.16.555.255.81.416.145.094.293.213.44.313.073.05.12.14.214.172v-.02c-.046-.06-.06-.147-.105-.214-.067-.067-.134-.127-.2-.193a3.223 3.223 0 00-.695-.675c-.214-.146-.682-.35-.77-.595l-.013-.014c.146-.013.32-.066.46-.106.227-.06.435-.047.67-.106.106-.027.213-.06.32-.094v-.06c-.12-.12-.21-.283-.334-.395a8.867 8.867 0 00-1.104-.823c-.21-.134-.476-.22-.697-.334-.08-.04-.214-.06-.26-.127-.12-.146-.19-.34-.275-.514a17.69 17.69 0 01-.547-1.163c-.12-.262-.193-.523-.34-.763-.69-1.137-1.437-1.826-2.586-2.5-.247-.14-.543-.2-.856-.274-.167-.008-.334-.02-.5-.027-.11-.047-.216-.174-.31-.235-.38-.24-1.364-.76-1.644-.072-.18.434.267.862.422 1.082.115.153.26.328.34.5.047.116.06.235.107.356.106.294.207.622.347.897.073.14.153.287.247.413.054.073.146.107.167.227-.094.136-.1.334-.154.5-.24.757-.146 1.693.194 2.25.107.166.362.534.703.393.3-.12.234-.5.32-.835.02-.08.007-.133.048-.187v.015c.094.188.188.367.274.555.206.328.566.668.867.895.16.12.287.328.487.402v-.02h-.015c-.043-.058-.1-.086-.154-.133a3.445 3.445 0 01-.35-.4 8.76 8.76 0 01-.747-1.218c-.11-.21-.202-.436-.29-.643-.04-.08-.04-.2-.107-.24-.1.146-.247.273-.32.453-.127.288-.14.642-.188 1.01-.027.007-.014 0-.027.014-.214-.052-.287-.274-.367-.46-.2-.475-.233-1.238-.06-1.785.047-.14.247-.582.167-.716-.042-.127-.174-.2-.247-.303a2.478 2.478 0 01-.24-.427c-.16-.374-.24-.788-.414-1.162-.08-.173-.22-.354-.334-.513-.127-.18-.267-.307-.368-.52-.033-.073-.08-.194-.027-.274.014-.054.042-.075.094-.09.088-.072.335.022.422.062.247.1.455.194.662.334.094.066.195.193.315.226h.14c.214.047.455.014.655.073.355.114.675.28.962.46a5.953 5.953 0 012.085 2.286c.08.154.115.295.188.455.14.33.313.663.455.982.14.315.275.636.476.897.1.14.502.213.682.286.133.06.34.115.46.188.23.14.454.3.67.454.11.076.443.243.463.378z',
  'redis': 'M22.71 13.145c-1.66 2.092-3.452 4.483-7.038 4.483-3.203 0-4.397-2.825-4.48-5.12.701 1.484 2.073 2.685 4.214 2.63 4.117-.133 6.94-3.852 6.94-7.239 0-4.05-3.022-6.972-8.268-6.972-3.752 0-8.4 1.428-11.455 3.685C2.59 6.937 3.885 9.958 4.35 9.626c2.648-1.904 4.748-3.13 6.784-3.744C8.12 9.244.886 17.05 0 18.425c.1 1.261 1.66 4.648 2.424 4.648.232 0 .431-.133.664-.365a100.49 100.49 0 0 0 5.54-6.765c.222 3.104 1.748 6.898 6.014 6.898 3.819 0 7.604-2.756 9.33-8.965.2-.764-.73-1.361-1.261-.73zm-4.349-5.013c0 1.959-1.926 2.922-3.685 2.922-.941 0-1.664-.247-2.235-.568 1.051-1.592 2.092-3.225 3.21-4.973 1.972.334 2.71 1.43 2.71 2.619z',
  'mongodb': 'M17.193 9.555c-1.264-5.58-4.252-7.414-4.573-8.115-.28-.394-.53-.954-.735-1.44-.036.495-.055.685-.523 1.184-.723.566-4.438 3.682-4.74 10.02-.282 5.912 4.27 9.435 4.888 9.884l.07.05A73.49 73.49 0 0111.91 24h.481c.114-1.032.284-2.056.51-3.07.417-.296.604-.463.85-.693a11.342 11.342 0 003.639-8.464c.01-.814-.103-1.662-.197-2.218zm-5.336 8.195s0-8.291.275-8.29c.213 0 .49 10.695.49 10.695-.381-.045-.765-1.76-.765-2.405z',
  'aliyun': 'M3.996 4.517h5.291L8.01 6.324 4.153 7.506a1.668 1.668 0 0 0-1.165 1.601v5.786a1.668 1.668 0 0 0 1.165 1.6l3.857 1.183 1.277 1.807H3.996A3.996 3.996 0 0 1 0 15.487V8.513a3.996 3.996 0 0 1 3.996-3.996m16.008 0h-5.291l1.277 1.807 3.857 1.182c.715.227 1.17.889 1.165 1.601v5.786a1.668 1.668 0 0 1-1.165 1.6l-3.857 1.183-1.277 1.807h5.291A3.996 3.996 0 0 0 24 15.487V8.513a3.996 3.996 0 0 0-3.996-3.996m-4.007 8.345H8.002v-1.804h7.995Z',
  'wechat': 'M8.691 2.188C3.891 2.188 0 5.476 0 9.53c0 2.212 1.17 4.203 3.002 5.55a.59.59 0 0 1 .213.665l-.39 1.48c-.019.07-.048.141-.048.213 0 .163.13.295.29.295a.326.326 0 0 0 .167-.054l1.903-1.114a.864.864 0 0 1 .717-.098 10.16 10.16 0 0 0 2.837.403c.276 0 .543-.027.811-.05-.857-2.578.157-4.972 1.932-6.446 1.703-1.415 3.882-1.98 5.853-1.838-.576-3.583-4.196-6.348-8.596-6.348zM5.785 5.991c.642 0 1.162.529 1.162 1.18a1.17 1.17 0 0 1-1.162 1.178A1.17 1.17 0 0 1 4.623 7.17c0-.651.52-1.18 1.162-1.18zm5.813 0c.642 0 1.162.529 1.162 1.18a1.17 1.17 0 0 1-1.162 1.178 1.17 1.17 0 0 1-1.162-1.178c0-.651.52-1.18 1.162-1.18zm5.34 2.867c-1.797-.052-3.746.512-5.28 1.786-1.72 1.428-2.687 3.72-1.78 6.22.942 2.453 3.666 4.229 6.884 4.229.826 0 1.622-.12 2.361-.336a.722.722 0 0 1 .598.082l1.584.926a.272.272 0 0 0 .14.047c.134 0 .24-.111.24-.247 0-.06-.023-.12-.038-.177l-.327-1.233a.582.582 0 0 1-.023-.156.49.49 0 0 1 .201-.398C23.024 18.48 24 16.82 24 14.98c0-3.21-2.931-5.837-6.656-6.088V8.89c-.135-.01-.27-.027-.407-.03zm-2.53 3.274c.535 0 .969.44.969.982a.976.976 0 0 1-.969.983.976.976 0 0 1-.969-.983c0-.542.434-.982.97-.982zm4.844 0c.535 0 .969.44.969.982a.976.976 0 0 1-.969.983.976.976 0 0 1-.969-.983c0-.542.434-.982.969-.982z',
  'tencentqq': 'M21.395 15.035a40 40 0 0 0-.803-2.264l-1.079-2.695c.001-.032.014-.562.014-.836C19.526 4.632 17.351 0 12 0S4.474 4.632 4.474 9.241c0 .274.013.804.014.836l-1.08 2.695a39 39 0 0 0-.802 2.264c-1.021 3.283-.69 4.643-.438 4.673.54.065 2.103-2.472 2.103-2.472 0 1.469.756 3.387 2.394 4.771-.612.188-1.363.479-1.845.835-.434.32-.379.646-.301.778.343.578 5.883.369 7.482.189 1.6.18 7.14.389 7.483-.189.078-.132.132-.458-.301-.778-.483-.356-1.233-.646-1.846-.836 1.637-1.384 2.393-3.302 2.393-4.771 0 0 1.563 2.537 2.103 2.472.251-.03.581-1.39-.438-4.673',
  'docker': 'M20.5 5A2.5 2.5 0 0 0 18 7.5 2.5 2.5 0 0 0 15.5 5H12v2a3 3 0 0 0 3 3h1.5v1.5H15A4.5 4.5 0 0 1 10.5 7V5H4a4 4 0 0 0-4 4v6a4 4 0 0 0 4 4h11a4 4 0 0 0 4-4v-5h2a3 3 0 0 0 3-3V5Z',
  'spotify': 'M12 0C5.4 0 0 5.4 0 12s5.4 12 12 12 12-5.4 12-12S18.66 0 12 0zm5.521 17.34c-.24.359-.66.48-1.021.24-2.82-1.74-6.36-2.101-10.561-1.141-.418.122-.779-.179-.899-.539-.12-.421.18-.78.54-.9 4.56-1.021 8.52-.6 11.64 1.32.42.18.479.659.301 1.02zm1.44-3.3c-.301.42-.841.6-1.262.3-3.239-1.98-8.159-2.58-11.939-1.38-.479.12-1.02-.12-1.14-.6-.12-.48.12-1.021.6-1.141C9.6 9.9 15 10.561 18.72 12.84c.361.181.54.78.241 1.2zm.12-3.36C15.24 8.4 8.82 8.16 5.16 9.301c-.6.179-1.2-.181-1.38-.721-.18-.601.18-1.2.72-1.381 4.26-1.26 11.28-1.02 15.721 1.621.539.3.719 1.02.419 1.56-.299.421-1.02.599-1.559.3z',
  'netflix': 'm5.398 0 8.348 23.602c2.346.059 4.856.398 4.856.398L10.113 0H5.398zm8.489 0v9.172l4.715 13.33V0h-4.715zM5.398 1.5V24c1.873-.225 2.81-.312 4.715-.398V14.83L5.398 1.5z',
  'youtube': 'M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z',
  'notion': 'M4.459 4.208c.746.606 1.026.56 2.428.466l13.215-.793c.28 0 .047-.28-.046-.326L17.86 1.968c-.42-.326-.981-.7-2.055-.607L3.01 2.295c-.466.046-.56.28-.374.466zm.793 3.08v13.904c0 .747.373 1.027 1.214.98l14.523-.84c.841-.046.935-.56.935-1.167V6.354c0-.606-.233-.933-.748-.887l-15.177.887c-.56.047-.747.327-.747.933zm14.337.745c.093.42 0 .84-.42.888l-.7.14v10.264c-.608.327-1.168.514-1.635.514-.748 0-.935-.234-1.495-.933l-4.577-7.186v6.952L12.21 19s0 .84-1.168.84l-3.222.186c-.093-.186 0-.653.327-.746l.84-.233V9.854L7.822 9.76c-.094-.42.14-1.026.793-1.073l3.456-.233 4.764 7.279v-6.44l-1.215-.139c-.093-.514.28-.887.747-.933zM1.936 1.035l13.31-.98c1.634-.14 2.055-.047 3.082.7l4.249 2.986c.7.513.934.653.934 1.213v16.378c0 1.026-.373 1.634-1.68 1.726l-15.458.934c-.98.047-1.448-.093-1.962-.747l-3.129-4.06c-.56-.747-.793-1.306-.793-1.96V2.667c0-.839.374-1.54 1.447-1.632z',
  'icloud': 'M13.762 4.29a6.51 6.51 0 0 0-5.669 3.332 3.571 3.571 0 0 0-1.558-.36 3.571 3.571 0 0 0-3.516 3A4.918 4.918 0 0 0 0 14.796a4.918 4.918 0 0 0 4.92 4.914 4.93 4.93 0 0 0 .617-.045h14.42c2.305-.272 4.041-2.258 4.043-4.589v-.009a4.594 4.594 0 0 0-3.727-4.508 6.51 6.51 0 0 0-6.511-6.27z',
  'apple': 'M12.152 6.896c-.948 0-2.415-1.078-3.96-1.04-2.04.027-3.91 1.183-4.961 3.014-2.117 3.675-.546 9.103 1.519 12.09 1.013 1.454 2.208 3.09 3.792 3.039 1.52-.065 2.09-.987 3.935-.987 1.831 0 2.35.987 3.96.948 1.637-.026 2.676-1.48 3.676-2.948 1.156-1.688 1.636-3.325 1.662-3.415-.039-.013-3.182-1.221-3.22-4.857-.026-3.04 2.48-4.494 2.597-4.559-1.429-2.09-3.623-2.324-4.39-2.376-2-.156-3.675 1.09-4.61 1.09zM15.53 3.83c.843-1.012 1.4-2.427 1.245-3.83-1.207.052-2.662.805-3.532 1.818-.78.896-1.454 2.338-1.273 3.714 1.338.104 2.715-.688 3.559-1.701',
  'figma': 'M15.852 8.981h-4.588V0h4.588c2.476 0 4.49 2.014 4.49 4.49s-2.014 4.491-4.49 4.491zM12.735 7.51h3.117c1.665 0 3.019-1.355 3.019-3.019s-1.355-3.019-3.019-3.019h-3.117V7.51zm0 1.471H8.148c-2.476 0-4.49-2.014-4.49-4.49S5.672 0 8.148 0h4.588v8.981zm-4.587-7.51c-1.665 0-3.019 1.355-3.019 3.019s1.354 3.02 3.019 3.02h3.117V1.471H8.148zm4.587 15.019H8.148c-2.476 0-4.49-2.014-4.49-4.49s2.014-4.49 4.49-4.49h4.588v8.98zM8.148 8.981c-1.665 0-3.019 1.355-3.019 3.019s1.355 3.019 3.019 3.019h3.117V8.981H8.148zM8.172 24c-2.489 0-4.515-2.014-4.515-4.49s2.014-4.49 4.49-4.49h4.588v4.441c0 2.503-2.047 4.539-4.563 4.539zm-.024-7.51a3.023 3.023 0 0 0-3.019 3.019c0 1.665 1.365 3.019 3.044 3.019 1.705 0 3.093-1.376 3.093-3.068v-2.97H8.148zm7.704 0h-.098c-2.476 0-4.49-2.014-4.49-4.49s2.014-4.49 4.49-4.49h.098c2.476 0 4.49 2.014 4.49 4.49s-2.014 4.49-4.49 4.49zm-.097-7.509c-1.665 0-3.019 1.355-3.019 3.019s1.355 3.019 3.019 3.019h.098c1.665 0 3.019-1.355 3.019-3.019s-1.355-3.019-3.019-3.019h-.098z',
  'jetbrains': 'M2.345 23.997A2.347 2.347 0 0 1 0 21.652V10.988C0 9.665.535 8.37 1.473 7.433l5.965-5.961A5.01 5.01 0 0 1 10.989 0h10.666A2.347 2.347 0 0 1 24 2.345v10.664a5.056 5.056 0 0 1-1.473 3.554l-5.965 5.965A5.017 5.017 0 0 1 13.007 24v-.003H2.345Zm8.969-6.854H5.486v1.371h5.828v-1.371ZM3.963 6.514h13.523v13.519l4.257-4.257a3.936 3.936 0 0 0 1.146-2.767V2.345c0-.678-.552-1.234-1.234-1.234H10.989a3.897 3.897 0 0 0-2.767 1.145L3.963 6.514Zm-.192.192L2.256 8.22a3.944 3.944 0 0 0-1.145 2.768v10.664c0 .678.552 1.234 1.234 1.234h10.666a3.9 3.9 0 0 0 2.767-1.146l1.512-1.511H3.771V6.706Z',
  '1password': 'M12 0c6.627 0 12 5.373 12 12 0 6.628-5.373 12-12 12S0 18.628 0 12C0 5.373 5.373 0 12 0m-.893 4.86c-.485 0-.727.001-.913.095a.87.87 0 0 0-.378.379c-.094.185-.095.428-.095.912v2.747c0 .12 0 .182.016.238q.02.075.065.138a1 1 0 0 0 .175.162l.695.564c.113.092.17.139.19.194a.22.22 0 0 1 0 .15c-.02.056-.077.102-.19.194l-.695.564a1 1 0 0 0-.175.162.4.4 0 0 0-.065.138 1 1 0 0 0-.016.238v6.019c0 .485 0 .728.095.913a.87.87 0 0 0 .378.378c.186.094.428.094.913.094h1.786c.485 0 .727 0 .913-.094a.87.87 0 0 0 .378-.378c.095-.185.095-.428.095-.913v-2.747c0-.12 0-.182-.016-.238a.4.4 0 0 0-.065-.138 1 1 0 0 0-.175-.162l-.695-.564c-.113-.092-.17-.138-.191-.193a.22.22 0 0 1 0-.152c.02-.055.078-.1.19-.193l.696-.564a1 1 0 0 0 .175-.162.4.4 0 0 0 .065-.138 1 1 0 0 0 .016-.238V6.246c0-.484 0-.727-.095-.912a.87.87 0 0 0-.378-.379c-.186-.094-.428-.094-.913-.094Z',
  'microsoft': 'M0 0v11.408h11.408V0zm12.594 0v11.408H24V0zM0 12.594V24h11.408V12.594zm12.594 0V24H24V12.594z',
  'adobe': 'M13.966 22.624l-1.69-4.281H8.122l3.892-9.144 5.662 13.425zM8.884 1.376H0v21.248zm15.116 0h-8.884L24 22.624Z',
  'steam': 'M11.979 0C5.678 0 .511 4.86.022 11.037l6.432 2.658c.545-.371 1.203-.59 1.912-.59.063 0 .125.004.188.006l2.861-4.142V8.91c0-2.495 2.028-4.524 4.524-4.524 2.494 0 4.524 2.031 4.524 4.527s-2.03 4.525-4.524 4.525h-.105l-4.076 2.911c0 .052.004.105.004.159 0 1.875-1.515 3.396-3.39 3.396-1.635 0-3.016-1.173-3.331-2.727L.436 15.27C1.862 20.307 6.486 24 11.979 24c6.627 0 11.999-5.373 11.999-12S18.605 0 11.979 0zM7.54 18.21l-1.473-.61c.262.543.714.999 1.314 1.25 1.297.539 2.793-.076 3.332-1.375.263-.63.264-1.319.005-1.949s-.75-1.121-1.377-1.383c-.624-.26-1.29-.249-1.878-.03l1.523.63c.956.4 1.409 1.5 1.009 2.455-.397.957-1.497 1.41-2.454 1.012H7.54zm11.415-9.303c0-1.662-1.353-3.015-3.015-3.015-1.665 0-3.015 1.353-3.015 3.015 0 1.665 1.35 3.015 3.015 3.015 1.663 0 3.015-1.35 3.015-3.015zm-5.273-.005c0-1.252 1.013-2.266 2.265-2.266 1.249 0 2.266 1.014 2.266 2.266 0 1.251-1.017 2.265-2.266 2.265-1.253 0-2.265-1.014-2.265-2.265z',
  'protonvpn': 'm10.176 20.058.858-1.28 6.513-9.838c.57-.86.026-2.014-1.005-2.131L.378 4.95l8.373 15.055a.84.84 0 0 0 1.424.052h.001zM23.586 7.14l-9.662 14.61c-1.036 1.567-3.38 1.478-4.293-.162l-.093-.168c.3-.01.594-.086.855-.235a1.85 1.85 0 0 0 .612-.57l.86-1.28 6.516-9.844c.46-.694.525-1.56.173-2.314a2.375 2.375 0 0 0-1.899-1.364L.493 3.956l-.476-.054C-.163 2.392 1.101.95 2.784 1.143l18.991 2.16c1.856.21 2.835 2.289 1.812 3.838z',
  'bilibili': 'M17.813 4.653h.854c1.51.054 2.769.578 3.773 1.574 1.004.995 1.524 2.249 1.56 3.76v7.36c-.036 1.51-.556 2.769-1.56 3.773s-2.262 1.524-3.773 1.56H5.333c-1.51-.036-2.769-.556-3.773-1.56S.036 18.858 0 17.347v-7.36c.036-1.511.556-2.765 1.56-3.76 1.004-.996 2.262-1.52 3.773-1.574h.774l-1.174-1.12a1.234 1.234 0 0 1-.373-.906c0-.356.124-.658.373-.907l.027-.027c.267-.249.573-.373.92-.373.347 0 .653.124.92.373L9.653 4.44c.071.071.134.142.187.213h4.267a.836.836 0 0 1 .16-.213l2.853-2.747c.267-.249.573-.373.92-.373.347 0 .662.151.929.4.267.249.391.551.391.907 0 .355-.124.657-.373.906zM5.333 7.24c-.746.018-1.373.276-1.88.773-.506.498-.769 1.13-.786 1.894v7.52c.017.764.28 1.395.786 1.893.507.498 1.134.756 1.88.773h13.334c.746-.017 1.373-.275 1.88-.773.506-.498.769-1.129.786-1.893v-7.52c-.017-.765-.28-1.396-.786-1.894-.507-.497-1.134-.755-1.88-.773zM8 11.107c.373 0 .684.124.933.373.25.249.383.569.4.96v1.173c-.017.391-.15.711-.4.96-.249.25-.56.374-.933.374s-.684-.125-.933-.374c-.25-.249-.383-.569-.4-.96V12.44c0-.373.129-.689.386-.947.258-.257.574-.386.947-.386zm8 0c.373 0 .684.124.933.373.25.249.383.569.4.96v1.173c-.017.391-.15.711-.4.96-.249.25-.56.374-.933.374s-.684-.125-.933-.374c-.25-.249-.383-.569-.4-.96V12.44c.017-.391.15-.711.4-.96.249-.249.56-.373.933-.373Z',
};
const WORDS = [[/chatgpt|openai/i, 'OpenAI'], [/claude|anthropic/i, 'Anthropic'], [/gemini|google ?ai/i, 'Gemini'], [/kimi/i, 'Kimi'], [/deepseek/i, 'DeepSeek'], [/perplexity/i, 'Perplexity'], [/grok/i, 'xAI'], [/github|copilot/i, 'GitHub'], [/cloudflare/i, 'Cloudflare'], [/hugging ?face/i, 'Hugging Face'], [/aws|亚马逊/i, 'AWS'],
  [/spotify/i, 'spotify'], [/netflix|奈飞/i, 'netflix'], [/youtube|油管/i, 'youtube'], [/notion/i, 'notion'], [/icloud/i, 'icloud'], [/apple|苹果/i, 'apple'], [/figma/i, 'figma'], [/jetbrains/i, 'jetbrains'], [/1password/i, '1password'], [/microsoft|office|微软/i, 'microsoft'], [/adobe/i, 'adobe'], [/steam/i, 'steam'], [/proton/i, 'protonvpn'], [/b站|bilibili|哔哩/i, 'bilibili'], [/docker/i, 'docker'], [/微信|wechat/i, 'wechat'], [/qq/i, 'tencentqq'], [/telegram/i, 'telegram'], [/discord/i, 'discord'], [/slack/i, 'slack'], [/gitlab/i, 'gitlab']];
function otherMark(x) {
  const own = x.service && x.service !== 'other' ? x.service : '', f = x.fields || {}, about = [f.service_name, f.issuer, f.product, x.kind === 'email' || x.kind === 'membership' ? x.label : ''].filter(Boolean).join(' '), hit = own ? null : WORDS.find(([test]) => about && test.test(about));
  const brand = BRANDS[own ? SERVICE[own] : hit ? hit[1] : ''], shape = GLYPHS[own || (hit && hit[1])];
  if (brand) return h('span', {class: 'mark m-' + brand, 'aria-hidden': 'true'}, h('i', {class: 'brand b-' + brand}));
  if (shape) return h('span', {class: 'mark', 'aria-hidden': 'true'}, svg('svg', {class: 'g logo c-' + (own || hit[1]), viewBox: '0 0 24 24'}, svg('path', {d: shape})));
  const word = own ? SERVICE[own] : x.kind === 'membership' ? f.service_name || x.label : '';
  if (word) return h('span', {class: 'mark solid t-' + [...word].reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 7) % 6, 'aria-hidden': 'true'}, h('b', {}, word.slice(0, 1).toUpperCase()));
  return h('span', {class: 'mark kind', 'aria-hidden': 'true'}, icon(kindOf(x).pic));
}

// ---------- how one of them stands ----------
// A day the vendor gave without an hour is that day here too; it is not shifted by the time zone.
const plan = x => { const m = x.membership && typeof x.membership === 'object' ? x.membership : {}, whole = k => m[k] && m[k + '_date_only'] === true ? dayStamp(String(m[k]).slice(0, 10)) : m[k]; return m.expires_at_date_only || m.resets_at_date_only ? {...m, expires_at: whole('expires_at'), resets_at: whole('resets_at')} : m; };
// Other kinds of balance beside the main one: each its own number, never added up, never exchanged.
const beside_ = x => { const m = plan(x), b = m.balances && typeof m.balances === 'object' ? m.balances : {}; return Object.entries(b).filter(([unit, n]) => unit !== m.unit && known(n)); };
// Asking a mapping platform about the account: its price is not written anywhere, so it is never called free.
const freely = x => checkable(x) && x.kind !== 'platform';
// Only "we do not know this key" means it is dead. Anything else is a question that got no answer.
const refused = x => !!x.check && x.check.state === 'bad' && (!x.check.cause || x.check.cause === 'rejected');
const unsure = x => !!x.check && x.check.state === 'bad' && !refused(x);
const stopped = x => !!x.check && x.check.cause === 'possible_charge';
const WHY = [[/^首次连读发现额度减少.*/, '连着查两次，额度变少了，怕是查一次扣一次。这家已经停掉自动查，数字要你自己看了填'], [/^首次连读额度无法核对.*/, '连着查两次，对不上数，先停了自动查。点“去官方查一次”再试，或者手填'], [/^官方账号字段不完整.*/, '官方回的内容不全，看不出等级和额度，可以手填'], [/^发出去了但没拿到结果$/, '问了官方，没等到回话']];
const whySaid = c => WHY.reduce((t, [from, to]) => t.replace(from, to), String(c.reason || ''));
const stampOf = t => { const n = t ? Date.parse(t) : NaN; return isNaN(n) ? null : n / 1000; };
const dateText = t => { const d = new Date(t * 1000), y = d.getFullYear(); return (y === new Date().getFullYear() ? '' : y + '年') + (d.getMonth() + 1) + '月' + d.getDate() + '日'; };
// The next thing that happens on a date: it runs out, or it renews itself and takes money.
function dueOf(x) {
  const m = plan(x), end = stampOf(m.expires_at || x.expires_at), renews = m.auto_renew === true ? stampOf(m.renewal_at) || end : null, at = renews && (!end || renews <= end + 86400) ? renews : end;
  if (!at) return null;
  return {at, days: dayOf(at) - today(), over: at * 1000 <= Date.now(), renews: at === renews && m.auto_renew === true};
}
const inDays = n => n <= 0 ? '今天' : n === 1 ? '明天' : n + ' 天后';
const priceText = m => known(m.price) ? (UNITS.includes(m.currency) ? amountText(m.currency, m.price).replace(/\.00$/, '') : m.price.toLocaleString('en-US') + ' ' + (m.currency || '')) : '';
const dueSay = (x, d) => d.renews && !d.over ? inDays(d.days) + '自动续费' + (priceText(plan(x)) ? '，扣 ' + priceText(plan(x)) : '') : d.renews ? '过了续费日，看一眼续上没有' : d.over ? d.days < 0 ? '过期 ' + -d.days + ' 天了' : '今天过期了' : inDays(d.days) + '到期';
// How often one may ask GitHub is a speed limit, not something that is bought and used up.
const speedOnly = x => x.kind === 'token' && x.service === 'github' && (plan(x).sources || {}).remaining === 'official';
const inUnit = (n, unit) => UNITS.includes(unit) ? amountText(unit, n) : (Math.round(n * 100) / 100).toLocaleString('en-US') + (unit === '%' ? '%' : unit ? ' ' + unit : '');
const counterName = (x, unit) => x.service === 'shodan' && unit === '次' ? '查询积分' : ({次: '次数', 条: '条数'}[unit] || unit);
const counterText = (x, q) => [ [q.unit, q.left], ...beside_(x) ].map(([k,n]) => counterName(x,k) + ' ' + n.toLocaleString('en-US')).join(' · ');
function quotaOfPlan(x) {
  const m = plan(x), u = usageOf(x);
  // Login windows override any cached membership summary. Model caps are not account caps.
  if (u) {
    const w = !u.stale && fullest(u);
    if (!w || w.model) return null;
    const left = Math.round((100 - w.used) * 100) / 100;
    return {left, total: 100, unit: '%', part: left / 100, reset: stampOf(w.resets_at), old: false,
      separate: false, out: w.used >= 100, low: nearlyUsed(w)};
  }
  const left = known(m.remaining) ? m.remaining : known(m.total) && known(m.used) ? Math.max(0, m.total - m.used) : null, reset = stampOf(m.resets_at);
  if (left === null) return null;
  const part = known(m.total) && m.total > 0 ? Math.min(1, left / m.total) : null;
  const source = m.sources?.remaining || m.sources?.used || m.source;
  const failed = source === 'official' && x.check && (x.check.state === 'bad' || x.check.cause === 'quota_daily' || stopped(x));
  const old = !!failed || (reset !== null && reset * 1000 <= Date.now());
  const separate = x.service === 'shodan' || beside_(x).length > 0;
  return {left, total: known(m.total) ? m.total : null, unit: m.unit || '', part, reset, old, separate, out: !separate && !old && left === 0, low: !separate && !old && !speedOnly(x) && (left === 0 || (part !== null && part <= .1))};
}
const quotaSay = q => q.old ? '这是上次的记录，当前额度待确认' : (q.out ? '用完了' : q.part === null ? '还剩 ' + inUnit(q.left, q.unit) : q.low ? '快用完了，只剩 ' + Math.max(1, Math.round(q.part * 100)) + '%' : '还剩 ' + Math.round(q.part * 100) + '%' + (q.part > .3 ? '，够用' : '')) + (q.reset !== null ? '，' + inDays(dayOf(q.reset) - today()) + '重新算' : '');
// What is wrong or coming, the worst first; null when there is nothing to say.
function trouble(x) {
  const d = dueOf(x), q = quotaOfPlan(x), c = x.check || {};
  if (d && d.over && !d.renews) return {rank: 0, dot: 'dead', say: dueSay(x, d), group: 'over'};
  if (!isAi(x) && refused(x)) return signedOut(x) ? {rank: 1, dot: 'expired', say: '登录过期', group: 'bad'} : {rank: 1, dot: 'dead', say: '不能用了', group: 'bad'};
  if (!isAi(x) && q && q.low) return {rank: 2, dot: 'arrears', say: (usageOf(x) && fullest(usageOf(x)) ? fullest(usageOf(x)).name + (q.out ? '用完了' : '快用完了') : q.out ? '额度用完了' : '额度快用完了') + (d && d.days <= 30 ? '，' + dueSay(x, d) : ''), group: 'low'};
  if (d && d.days <= 7) return {rank: 3 + Math.max(0, d.days) / 10, dot: 'arrears', say: dueSay(x, d), group: 'week'};
  if (d && d.days <= 30) return {rank: 5 + d.days / 100, dot: 'limited', say: dueSay(x, d), group: 'month'};
  return null;
}
const troubled = list => list.map(x => [x, trouble(x)]).filter(p => p[1]).sort((a, b) => a[1].rank - b[1].rank);
// ---------- many of the same platform ----------
// Forty keys of one platform are one thing to look at, not forty. What they all share is said once, above them; a row says
// only what is its own. Fewer than this many are simply listed.
const CROWD = 4;
const platOf = x => !isAi(x) && !isLogin(x) && x.service && x.service !== 'other' ? x.kind + ':' + x.service : '';
const platName = x => (SERVICE[x.service] || x.service) + ({bot: ' 机器人', webhook: ' 推送', dns: ' 域名', payment: ' 支付'}[x.kind] || '');
const unitOf = x => ['bot', 'webhook'].includes(x.kind) ? ' 个' : ['platform', 'token', 'cloud', 'dns', 'payment'].includes(x.kind) ? ' 把' : ' 条';
function crowds(list) {
  const by = new Map();
  for (const x of list) { const k = platOf(x); if (k) by.set(k, [...(by.get(k) || []), x]); }
  return [...by].filter(([, l]) => l.length >= CROWD).map(([key, l]) => ({key, list: l, name: platName(l[0]), unit: unitOf(l[0])})).sort((a, b) => b.list.length - a.list.length);
}
// "Telegram", "Telegram 机器人" and "GitHub令牌" are only the platform said again: nobody gave this one a name.
const squeeze = s => String(s || '').toLowerCase().replace(/[\s·_-]+/g, '');
const nameless = x => !!platOf(x) && ['', '令牌', '机器人', 'bot', 'token', 'key', '钥匙', squeeze(kindOf(x).name)].some(w => squeeze(title(x)) === squeeze(SERVICE[x.service]) + w);
// "Shodan-07", "tg_bot_3f2a": numbered by whatever brought them in, not named by him.
const numbered = x => !!platOf(x) && /^[\s._-]*([0-9]+|[0-9a-f]{4,})$/i.test(title(x).toLowerCase().replace((SERVICE[x.service] || '').toLowerCase(), '').replace(/tg|bot|token|key|机器人|令牌|钥匙/g, ''));
const orderOf = x => entries().filter(y => platOf(y) === platOf(x) && nameless(y)).sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)) || a.id.localeCompare(b.id)).findIndex(y => y.id === x.id) + 1;
const tailed = x => /…/.test(x.masked_key || '');
// Inside its platform a nameless one goes by its last four, or by its number when even those are kept back.
const otherName = (x, inside) => {
  const few = nameless(x) && !tailed(x) && entries().filter(y => platOf(y) === platOf(x) && nameless(y)).length < 2, mine = tailed(x) ? '尾号 ' + tail(x) : few ? '' : '没起名的 ' + orderOf(x) + ' 号';
  if (usageOf(x)) return {name: title(x), tail: usageOf(x).plan || ''};
  return !nameless(x) ? {name: title(x), tail: tailed(x) ? mine : ''} : inside && mine ? {name: mine, tail: ''} : {name: title(x), tail: mine};
};
// What the owner once wrote down about it, the most telling first. Empty when he wrote nothing.
const OWN = ['workspace', 'channel', 'project', 'domain', 'host', 'product', 'issuer', 'organization', 'category'];
const tellOf = x => { const f = x.fields || {}, who = x.linked_account || x.username; return [x.purpose, x.used_in, x.purpose ? '' : who, ...OWN.map(k => f[k])].filter(t => t && !squeeze(title(x)).includes(squeeze(t))).slice(0, 2); };
function otherStatus(x, inside) {
  if (running(x)) return h('span', {class: 'st busy'}, h('i', {class: 'spin'}), '正在查');
  const t = trouble(x), c = x.check || {}, d = dueOf(x), tell = tellOf(x), tier = plan(x).tier || '';
  const say = t ? t.say : unsure(x) ? '没查成' : c.state === 'waiting' ? '还没查' : c.state === 'ok' && !inside ? '能用' : '';
  const u = usageOf(x), no = barred(x);
  if (u || no) {
    const s = u ? usageState(x) : {dot: 'untested', say: no.word}, late = d && d.days <= 30 ? dueSay(x, d) : '';
    return h('span', {class: 'st'}, h('i', {class: 'dot s-' + s.dot}), h('span', {class: 'all'}, phrases([u ? usageShort(x) : s.say, u ? '' : no.why.split('，')[0], late, ...tell].filter(Boolean).join('，'))));
  }
  const words = [say, ...tell, !t && !tell.length && tier && x.kind !== 'membership' ? tierWord(tier) : '', !t && d && d.days <= 120 ? dueSay(x, d) : ''].filter(Boolean);
  // Out of its platform's own list, and with nothing written down, at least which platform it is.
  if (!inside && words.length < 2 && !tell.length) { const p = platOf(x) ? platName(x) : kindOf(x).name; if (!squeeze(title(x)).includes(squeeze(p))) words.push(p); }
  return words.length ? h('span', {class: 'st'}, say ? h('i', {class: 'dot s-' + (t ? t.dot : c.state === 'ok' ? 'good' : 'untested')}) : null, h('span', {class: t && t.group !== 'month' ? 'all' : 'one'}, words.join('，'))) : null;
}
const tierWord = t => /^角色：/.test(t) ? t.slice(3) : /^\d+$/.test(t) ? '等级编号 ' + t : t === '非 Pro' ? '不是 Pro' : {oss: '免费版', dev: '开发者版', edu: '教育版', basic: '基础版', plus: 'Plus', corp: '企业版', 'stream-100': '企业版'}[t] || t;
// What fits at the right of a row: what is left of a quota, or what the plan costs.
function otherSide(x) {
  if (usageOf(x)) return usageSide(x);
  const q = quotaOfPlan(x), m = plan(x);
  if (q && q.separate && !speedOnly(x)) return {text: counterName(x,q.unit) + ' ' + q.left.toLocaleString('en-US'), small: q.old ? '旧数据' : beside_(x).length ? '另有 ' + beside_(x).length + ' 项' : '剩余', faint: q.old};
  if (q && !speedOnly(x)) return {text: inUnit(q.left, q.unit), small: q.old ? '旧数据' : q.part !== null && q.unit !== '%' ? '剩 ' + Math.round(q.part * 100) + '%' : '还剩', low: q.low, faint: q.old};
  return priceText(m) ? {text: priceText(m), small: every(m.period) || '', faint: true} : null;
}
// Whether the AI on this Mac may use an entry, as the Mac says it. A Mac that says nothing about it gets nothing said about it
// here either: no switch, no lock, no promise. '' unknown, on, off (the owner shut it), stuck (allowed, but dead or unpaid), look.
const aiOf = x => typeof x.ai_allowed !== 'boolean' ? '' : x.ai_source === 'unavailable' ? 'look' : !x.ai_allowed ? 'off' : x.ai_can_use === false ? 'stuck' : 'on';
const aiTold = () => entries().some(x => aiOf(x));
// Working is the ordinary case and carries no mark; only what the owner shut does.
const lockMark = x => aiOf(x) === 'off' ? h('span', {class: 'locked', role: 'img', 'aria-label': '你关掉了，不给 AI 用', title: '你关掉了，不给 AI 用'}, icon('lock')) : null;
const aiSay = (list, unit) => { const n = list.filter(x => aiOf(x) === 'off').length; return !n ? '' : n === list.length ? '你都关掉了，不给 AI 用' : '你关掉了 ' + n + unit + '，不给 AI 用'; };

// ---------- lists of them ----------
// How much use one is right now: 0 works and has some left, 1 works and nobody says how much, 2 works but is nearly spent or
// about to run out (or only does the free models), 3 nobody could tell, 4 spent, expired or refused.
function useOf(x) {
  const t = trouble(x), q = quotaOfPlan(x);
  if (t && t.group === 'over') return 4;
  const loginUsage = usageOf(x);
  if (loginUsage) {
    if (signedOut(x)) return 4;
    if (!q) return 3;
    if (q.out) return 4;
    return pressing(x) ? 2 : 1;
  }
  if (isAi(x)) {
    const s = stand(x), left = (quotaOf(x) || {}).spendable;
    if (s === 'good') return low(x) ? 2 : official(x) > 0 ? 0 : 1;
    if (s === 'free' || s === 'arrears' && freeLeft(x) > 0) return 2;
    return s === 'dead' || s === 'expired' || s === 'arrears' || s === 'limited' && left && left.value <= 0 ? 4 : s === 'limited' && left ? 2 : 3;
  }
  // One kind of allowance at nothing is not the end while another kind is left.
  if (refused(x) || t && t.group === 'low' && q.out && !beside_(x).some(([, n]) => n > 0)) return 4;
  return pressing(x) ? 2 : unsure(x) || (x.check || {}).state === 'waiting' ? 3 : q && !q.old && q.left > 0 && !speedOnly(x) ? 0 : 1;
}
const spent = x => useOf(x) === 4;
// The useful first, the most left before the least, then what is known to work
// before what cannot be asked, then the ones he named or wrote something about. Different units are never compared.
function bestFirst(a, b) {
  const u = useOf(a), v = useOf(b);
  if (u !== v) return u - v;
  if (isAi(a) && isAi(b)) return pick(a, b);
  const p = quotaOfPlan(a), q = quotaOfPlan(b), s = trouble(a), t = trouble(b);
  return (u === 0 && p && q ? p.unit.localeCompare(q.unit) || q.left - p.left : 0) || (u === 1 ? ((b.check || {}).state === 'ok') - ((a.check || {}).state === 'ok') : 0) || (t ? t.rank : 9) - (s ? s.rank : 9) || !!tellOf(b).length - !!tellOf(a).length
    || nameless(a) - nameless(b) || numbered(a) - numbered(b) || (nameless(a) && nameless(b) && platOf(a) === platOf(b) ? orderOf(a) - orderOf(b) : 0) || title(a).localeCompare(title(b), 'zh', {numeric: true});
}
// What is of no use waits behind one line at the very end.
const spentFold = (key, list, unit, draw, open) => fold('spent:' + key, '用完或不能用', list.filter(spent), draw, 'dead', {order: bestFirst, unit, open});
// What needs a look now; a date that is still weeks away does not.
const pressing = x => { const t = trouble(x); return !!t && t.group !== 'month'; };
// How a whole platform stands, in one breath: how many work and which of those not for long, then how many do not.
function crowdSay(list) {
  const unit = unitOf(list[0]).trim(), n = test => list.filter(test).length, checked = x => (x.check || {}).state === 'ok', gone = list.filter(spent);
  const ok = n(x => useOf(x) < 3 && checked(x)), quiet = n(x => useOf(x) < 3 && !checked(x)), soon = list.filter(x => useOf(x) === 2), dated = soon.filter(x => trouble(x).group === 'week').length, dim = n(x => useOf(x) === 3);
  const word = gone.every(refused) ? '不能用了' : gone.every(x => trouble(x).group === 'over') ? '过期了' : gone.every(x => trouble(x).group === 'low') ? '用完了' : '用完或不能用';
  return {dot: ok || quiet ? ok ? 'good' : 'untested' : gone.length ? 'dead' : 'untested',
    say: [ok === list.length ? '都能用' : ok ? ok + ' ' + unit + '能用' : '', soon.length ? (ok ? '其中 ' : '') + soon.length + ' ' + unit + (!dated ? '快用完' : dated === soon.length ? '快到期' : '快用完或快到期') : '', gone.length ? (gone.length === list.length ? '都' : gone.length + ' ' + unit) + word : '', 
      quiet ? quiet === list.length ? '没法自动查' : quiet + ' ' + unit + '没法自动查' : '', dim ? dim === list.length ? '都还没查出来' : dim + ' ' + unit + '没查出来' : ''].filter(Boolean).join('，')};
}
const openPlat = g => { if (platOf(byId(selected) || {kind: 'note'}) !== g.key) { hideSecret(); selected = null; } push({title: g.name, plat: g.key}); };
// One platform, shut: its picture, how many, how they stand, and the few he would know by name.
function crowdLine(g) {
  const s = crowdSay(g.list), some = g.list.filter(x => tellOf(x).length && !nameless(x) && !numbered(x) && !spent(x)).sort(bestFirst).map(title), noted = g.list.filter(x => quotaOfPlan(x) && !speedOnly(x)).length;
  const more = some.length ? some.slice(0, 3).join('、') + (some.length > 3 ? ' 等' : '') : noted ? noted + g.unit + '记了额度' : '';
  return h('button', {class: 'line crowd-line', 'data-plat': g.key, onclick: () => openPlat(g)}, otherMark(g.list[0]), h('span', {class: 'line-text'}, h('b', {}, g.name), h('span', {class: 'st'}, h('i', {class: 'dot s-' + s.dot}), s.say), more ? h('small', {}, more) : null), h('span', {class: 'line-value'}, g.list.length + g.unit), glyph('next'));
}
// A long run of rows stops after a few and says how many more there are. Choosing several needs them all in sight.
const longRun = (list, cap) => !picking && list.length > cap + 2;
function moreToggle(key, n, unit) {
  const open = !!scrolls[key], turn = e => {
    // Shutting a long run leaves the eye where the button now is, not somewhere far below the end.
    const box = e.currentTarget.closest('.part'); scrolls[key] = !open; const at = box.getBoundingClientRect().top; renderBody(); if (wide.matches) highlight();
    if (open && at < 0) frame.scroll.scrollTop += at - 60;
  };
  return h('button', {class: 'more-toggle', 'aria-expanded': String(open), onclick: turn}, h('span', {}, open ? '收起' : '还有 ' + n + unit), glyph('next'));
}
const rowsOf = (key, list, cap, unit, inside) => [(longRun(list, cap) && !scrolls[key] ? list.slice(0, cap) : list).map(x => row(x, inside)), longRun(list, cap) ? moreToggle(key, list.length - cap, unit) : null];
// Inside a platform: what they share is said above; then what has some left, what he wrote something about, the look-alikes, and
// only then what is running out. The spent ones wait behind one line.
function platPage(key) {
  const list = entries().filter(x => platOf(x) === key).sort(bestFirst);
  if (!list.length) return [pageTop(pushed.title, h('p', {class: 'said'}, '这里已经没有东西了。'))];
  const unit = unitOf(list[0]), s = crowdSay(list), last = list.map(x => (x.check || {}).at).filter(Boolean).sort().pop(), hourly = list.filter(speedOnly).map(x => plan(x).total).filter(known), noted = list.filter(x => quotaOfPlan(x) && !speedOnly(x)).length;
  const same = [last ? when(last) + '查过' : '', hourly.length === list.length && new Set(hourly).size === 1 ? '每把每小时最多调 ' + hourly[0].toLocaleString('en-US') + ' 次' : '', noted && noted < list.length ? noted + unit + '记了额度' : ''].filter(Boolean).join('，');
  const of = (...uses) => list.filter(x => uses.includes(useOf(x))), full_ = of(0), even = of(1), told = even.filter(x => tellOf(x).length), rest = even.filter(x => !tellOf(x).length), soon = of(2), dim = of(3), gone = of(4), alone = [full_, told, rest, soon, dim, gone].filter(l => l.length).length === 1;
  const part = (name, l, cap, k) => l.length ? h('section', {class: 'part crowd-part'}, alone ? null : secHead(name, l.length + unit), h('div', {class: 'rows'}, rowsOf(k + key, l, cap, unit, true))) : null;
  return [pageTop(platName(list[0]), [h('p', {class: 'say'}, h('i', {class: 'dot s-' + s.dot}), list.length + unit + (s.say.startsWith('都') ? '' : '，') + s.say), same ? h('p', {class: 'said'}, same) : null,
      aiSay(list, unit) ? h('p', {class: 'said shut'}, icon('lock'), aiSay(list, unit)) : null], {lead: otherMark(list[0])}),
    h('div', {class: 'page-in'}, progressLine(), picking ? h('section', {class: 'part'}, h('div', {class: 'rows'}, list.map(x => row(x, true)))) : [part('有额度的', full_, 12, 'f:'), part('记过用处的', told, 12, 't:'), part(full_.length || told.length ? '其余的' : '能用的', rest, 8, 'p:'), part('快用完或快到期的', soon, 6, 'w:'), part('没查出来的', dim, 6, 'd:'),
      gone.length ? h('section', {class: 'part tight'}, h('div', {class: 'rows'}, spentFold(key, gone, unit, x => row(x, true), alone))) : null])];
}
function catSections(shown, f) {
  const calm = !picking && !query && !f.ids && !f.tag;
  // With only a handful of them in the whole vault, a category of one or two does not get an empty page: the others follow it.
  const others = calm && !pushed && f.cat && !['ai', 'signin'].includes(f.cat) && shown.length <= 3 && extras().length <= 12 ? otherEntries().filter(x => catOf(x) !== f.cat).sort(bestFirst) : [];
  const few = others.length ? [h('section', {class: 'part by-cat'}, secHead('另外几类', others.length + ' 条'), h('div', {class: 'rows'}, others.filter(x => !spent(x)).map(x => row(x)), spentFold('few:' + f.cat, others, ' 条', x => row(x), false)))] : [];
  return CATS.slice(1).map(([id, name]) => {
    if (id === 'signin') return loginPart(shown.filter(isLogin), false);
    const mine = shown.filter(x => catOf(x) === id).sort(bestFirst);
    if (!mine.length) return null;
    const fine = picking ? mine : mine.filter(x => !spent(x)), unit = new Set(mine.map(unitOf)).size === 1 ? unitOf(mine[0]) : ' 条';
    const groups = crowds(mine), held = new Set(groups.map(g => g.key)), lone = mine.filter(x => !held.has(platOf(x))), alone = !!f.cat && !query;
    const head = alone ? null : h('h2', {}, h('button', {class: 'vendor-head', onclick: () => { if (!pushed) go('all', {cat: f.cat ? '' : id}); }}, h('span', {}, name), pushed ? null : glyph('next')), h('span', {class: 'aside'}, mine.length + ' 条'));
    const box = (...kids) => h('section', {class: 'part by-vendor by-cat' + (alone ? ' alone' : '')}, head, kids);
    // Looking for something: the finds themselves, though one platform never crowds out the others.
    if (!calm) {
      const near = crowds(fine), in_ = new Set(near.map(g => g.key)), key = k => 'q:' + k + query + f.tag;
      const runs = [{key: key(id), list: fine.filter(x => !in_.has(platOf(x))), cap: 12, unit: ' 条'}, ...near.map(g => ({key: key(g.key), list: g.list, cap: 6, unit: g.unit + ' ' + g.name}))].filter(r => longRun(r.list, r.cap));
      const later = new Set(runs.filter(r => !scrolls[r.key]).flatMap(r => r.list.slice(r.cap)));
      return box(h('div', {class: 'rows'}, fine.filter(x => !later.has(x)).map(x => row(x)), runs.map(r => moreToggle(r.key, r.list.length - r.cap, r.unit)), picking ? null : spentFold(key(id), mine, unit, x => row(x), shown.every(spent))));
    }
    // A platform with nothing left that works stands after everything that does.
    const alive = groups.filter(g => !g.list.every(spent)), gone = groups.filter(g => g.list.every(spent)), lines = list => list.length ? h('div', {class: 'crowds'}, list.map(crowdLine)) : null;
    const usable = lone.filter(x => !spent(x)), broken = lone.filter(spent);
    return box(lines(alive), usable.length ? h('div', {class: 'rows'}, rowsOf('cat:' + id, usable, alone ? 20 : 5, ' 条')) : null, lines(gone),
      broken.length ? h('div', {class: 'rows'}, spentFold('cat:' + id, broken, new Set(broken.map(unitOf)).size === 1 ? unitOf(broken[0]) : ' 条', x => row(x), alone && !groups.length && !usable.length)) : null);
  }).concat(few).filter(Boolean);
}
// The Mac's right side while nothing is picked: the platforms of this category, each in a few plain facts.
function catGlance(id) {
  const groups = crowds(entries().filter(x => catOf(x) === id));
  if (!groups.length) return null;
  const n = catCount(id), fact = (name, value) => value ? h('div', {class: 'cell'}, h('span', {class: 'k'}, name), h('span', {class: 'v'}, value)) : null;
  return [pageTop(catName(id), [h('p', {class: 'said'}, n + ' 条，点左边的平台看里面每一条。')]), h('div', {class: 'page-in'}, groups.map(g => {
    const s = crowdSay(g.list), last = g.list.map(x => (x.check || {}).at).filter(Boolean).sort().pop(), count = test => { const k = g.list.filter(test).length; return k ? k === g.list.length ? '都有' : k + g.unit : '都没记'; }, limits = g.list.every(speedOnly);
    return h('section', {class: 'part glance'}, h('h2', {}, h('button', {class: 'vendor-head', onclick: () => openPlat(g)}, otherMark(g.list[0]), h('span', {}, g.name), glyph('next')), h('span', {class: 'aside'}, g.list.length + g.unit)),
      fact('现在', s.say), fact('上次查', last ? when(last) : ''), fact('记过用处', count(x => tellOf(x).length)), ['platform', 'cloud'].includes(g.list[0].kind) ? fact('记了额度', count(x => quotaOfPlan(x))) : limits ? fact('每把每小时最多调', (plan(g.list[0]).total || 0).toLocaleString('en-US') + ' 次') : null, fact('给不给 AI 用', aiSay(g.list, g.unit)));
  }))];
}
// Tags worth a place of their own. One that only repeats a category or a platform says nothing new, and where a batch once came
// from is history: both still work in the search box, and the second kind sits at the end of the filter sheet.
const FROM = /收割|扫描|导入|迁移|批量|备份|import|scan|harvest/i;
function tagsWorth() {
  const count = new Map();
  for (const x of entries()) for (const t of x.tags || []) count.set(t, (count.get(t) || 0) + 1);
  const said = new Set([...CATS.map(c => c[1]), ...Object.values(KINDS).map(k => k.name), ...Object.values(SERVICE), ...Object.values(TYPES), ...(rich() ? data.summary.vendors.map(g => g.name) : [])].map(squeeze));
  const all = [...count].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh')).map(t => t[0]).filter(t => !rich() || !said.has(squeeze(t)));
  return {own: all.filter(t => !FROM.test(t)), from: all.filter(t => FROM.test(t))};
}
const catCount = id => entries().filter(x => catOf(x) === id).length;
const catChips = chip => !rich() || !extras().length ? [] : CATS.filter(c => catCount(c[0])).map(c => chip(c[3] || c[1], filters.cat === c[0], () => { filters.cat = filters.cat === c[0] ? '' : c[0]; if (filters.cat !== 'ai') { filters.state = ''; filters.flag = false; filters.maker = ''; } }, catCount(c[0])));

// Everything with a date, soonest first; and what has stopped or is running out, since the owner comes here for that too.
const openDue = () => { closeModal(); closeDetail(); push({title: '到期提醒', due: true}); };
function duePage() {
  // By date alone: what is also running out of quota still belongs to its day.
  const dated = entries().filter(x => !(isAi(x) && x.view.state === 'dead')).map(x => [x, dueOf(x)]).filter(p => p[1]).sort((a, b) => a[1].at - b[1].at), span = test => dated.filter(([, d]) => test(d)), gone = d => d.over && !d.renews;
  const over = span(gone), week = span(d => !gone(d) && d.days <= 7), month = span(d => d.days > 7 && d.days <= 30), later = span(d => d.days > 30), of = g => troubled(extras()).filter(p => p[1].group === g).map(p => p[0]), low = of('low'), bad = of('bad');
  const dayRow = ([x, d]) => { const el = row(x), st = el.querySelector('.st'); const now = h('span', {class: 'st'}, h('i', {class: 'dot s-' + (gone(d) ? 'dead' : d.days <= 7 ? 'arrears' : d.days <= 30 ? 'limited' : 'untested')}), dueSay(x, d) + '，' + dateText(d.at)); st ? st.replaceWith(now) : el.querySelector('.row-text').append(now); return el; };
  const part_ = (name, list, draw, note) => list.length ? h('section', {class: 'part'}, secHead(name, list.length + ' 条'), note ? h('p', {class: 'verdict-line'}, note) : null, h('div', {class: 'rows'}, list.map(draw))) : null, plainRow = x => row(x);
  const next = later[0], say = over.length ? '有 ' + over.length + ' 条已经过期' : week.length ? '7 天内有 ' + week.length + ' 条要到期或者续费' : month.length ? '7 天内没有，30 天内有 ' + month.length + ' 条' : '30 天内没有到期的';
  return [pageTop('到期提醒', [h('p', {class: 'say'}, say), h('p', {class: 'said'}, next ? '再往后最近的是 ' + title(next[0]) + '，' + dateText(next[1].at) + '。' : '填过到期日的才会出现在这里。')]),
    h('div', {class: 'page-in'}, part_('已经过期', over, dayRow), part_('7 天内', week, dayRow), part_('30 天内', month, dayRow), part_('额度快用完的', low, plainRow), part_('坏了的', bad, plainRow, '官方说不认这把了，多半是被撤销或者换过。'),
      later.length ? h('section', {class: 'part'}, secHead('以后的', later.length + ' 条'), h('div', {class: 'rows'}, (scrolls.later ? later : later.slice(0, 4)).map(dayRow)), scrolls.later || later.length <= 4 ? null : h('button', {class: 'more-toggle', onclick: () => { scrolls.later = true; renderBody(); if (wide.matches) highlight(); }}, h('span', {}, '还有 ' + (later.length - 4) + ' 条'), glyph('next'))) : null)];
}

// On the overview: one line when something needs a look, and one small card that says what is there.
function otherUrgent() {
  if (!rich()) return null;
  const list = troubled(otherEntries()).filter(p => p[1].group !== 'month');
  if (!list.length) return null;
  const [x, t] = list[0], one = list.length === 1, said = ([y, u]) => title(y) + ' ' + u.say;
  return h('div', {class: 'urgent other'}, h('button', {class: 'warn-line', onclick: () => one ? openEntry(x.id) : openDue()}, otherMark(x),
    h('span', {class: 'line-text'}, h('b', {}, one ? title(x) : '其他钥匙有 ' + list.length + ' 件事要看'), h('small', {}, one ? t.say : list.slice(0, 2).map(said).join('；') + (list.length > 2 ? '…' : ''))), glyph('next')));
}
function othersPart() {
  const list = otherEntries();
  if (!list.length) return null;
  const month = troubled(list).filter(p => p[1].group === 'month').length;
  return h('section', {class: 'part others'}, secHead('其他钥匙 ' + list.length + ' 条', '到期提醒', openDue),
    h('div', {class: 'chips wrap'}, CATS.slice(1).filter(c => c[0] !== 'signin' && catCount(c[0])).map(c => h('button', {class: 'chip', onclick: () => go('all', {cat: c[0]})}, c[1], h('b', {}, catCount(c[0]))))),
    month ? h('p', {class: 'foot'}, '30 天内还有 ' + month + ' 条要到期或者续费。') : null);
}

// ---------- one of them ----------
const officeOf = x => { const own = OFFICE[x.service], hit = own ? null : WORDS.find(([test]) => test.test(((x.fields || {}).service_name || '') + ' ')); return own || ({OpenAI: 'https://chatgpt.com', Anthropic: 'https://claude.ai', Gemini: 'https://gemini.google.com', GitHub: 'https://github.com/settings/billing', spotify: 'https://www.spotify.com/account', netflix: 'https://www.netflix.com/account', youtube: 'https://www.youtube.com/paid_memberships', notion: 'https://www.notion.so', icloud: 'https://www.icloud.com'}[hit && hit[1]] || ''); };
// The Mac window shows nothing but the vault, so there the address is copied for the browser.
const officeButton = (x, cls) => { const url = officeOf(x); return !url ? null : shell ? h('button', {class: 'btn' + cls, onclick: () => copyText(Promise.resolve(url), '网址复制好了，去浏览器里粘贴打开')}, icon('globe'), '复制官网网址') : h('a', {class: 'btn' + cls, href: url, target: '_blank', rel: 'noopener noreferrer'}, icon('globe'), '点开官网看'); };
const cellOf = (name, value, by) => value ? h('div', {class: 'cell'}, h('span', {class: 'k'}, name), h('span', {class: 'v'}, value, by ? h('small', {}, by) : null)) : null;

function planPart(x) {
  const m = plan(x), src = m.sources || {}, q = quotaOfPlan(x), d = stampOf(m.expires_at || x.expires_at), renew = stampOf(m.renewal_at), any = ['tier', 'price', 'remaining', 'total', 'used', 'resets_at', 'auto_renew'].some(k => m[k] !== null && m[k] !== undefined);
  if (!any && !d && !usageOf(x) && !kindOf(x).plan) return null;
  const official_ = Object.values(src).includes('official'), manual = Object.entries(src).filter(([, v]) => v === 'manual').map(([k]) => k), mixed = official_ && manual.length, by = k => mixed && src[k] ? src[k] === 'official' ? '官方查的' : '手填的' : '';
  const checked = stampOf(m.checked_at), whenSaid = official_ ? '官方查的' + (checked ? '，' + when(m.checked_at) : '') : any || d ? '你手填的，' + when(x.updated_at) + '改的' : '';
  const bar = q && !q.separate && q.part !== null ? h('i', {class: q.low ? 'low' : ''}) : null;
  if (bar) bar.style.width = Math.max(q.left ? 2 : 0, q.part * 100) + '%';
  if (usageOf(x)) return usagePart(x, '改一下', () => planSheet(x), cellOf('到期', d ? dateText(d) + (d * 1000 <= Date.now() ? '，已经过了' : '，' + inDays(dayOf(d) - today())) : ''), cellOf('自动续费', m.auto_renew === true ? renew ? dateText(renew) + ' 扣' : '会自动扣' : m.auto_renew === false ? '不会，到期就停' : ''), cellOf('每期', priceText(m) ? priceText(m) + (every(m.period) ? '，' + every(m.period) : '') : ''));
  const speed = speedOnly(x), cannot = x.check && (x.check.state === 'manual' || unsure(x) && x.kind === 'platform');
  return h('section', {class: 'part plan'}, secHead(x.kind === 'membership' ? '会员和额度' : speed ? '能调多快' : '等级和额度', '改一下', () => planSheet(x)),
    q ? h('div', {class: 'limit' + (q.low ? ' tight' : '')}, h('div', {class: 'limit-line'}, h('span', {}, q.old ? (q.separate ? counterName(x,q.unit) : '') + '上次剩余' : speed ? '这个小时还能调' : q.separate ? counterName(x,q.unit) + '剩余' : '还剩'), h('b', {}, q.separate ? q.left.toLocaleString('en-US') : q.total !== null && q.unit !== '%' ? (UNITS.includes(q.unit) ? inUnit(q.left, q.unit) : q.left.toLocaleString('en-US')) + ' / ' + inUnit(q.total, q.unit) : inUnit(q.left, q.unit))),
      bar ? h('div', {class: 'track'}, bar) : null, q.old ? h('small', {}, quotaSay(q) + '。') : speed ? h('small', {}, '这是官方限的速度，不是花钱买的额度。') : q.separate || (q.part === null && q.reset === null && !q.out) ? null : h('small', {}, quotaSay(q) + '。')) : null,
beside_(x).length ? h('p', {class: 'foot'}, '另外几种余额，各算各的：') : null, beside_(x).map(([unit, n]) => cellOf(counterName(x,unit), n.toLocaleString('en-US') + ({次: ' 次', 条: ' 条'}[unit] || ''))),
    /^角色：/.test(m.tier || '') ? cellOf('角色', m.tier.slice(3), by('tier')) : cellOf('等级', m.tier ? tierWord(m.tier) : '', by('tier')), !q || q.reset === null || speed ? null : cellOf('额度重新算', dateText(q.reset), by('resets_at')), cellOf(m.auto_renew === true && renew === null ? '到期并续费' : '到期', d ? dateText(d) + (d * 1000 <= Date.now() ? '，已经过了' : '，' + inDays(dayOf(d) - today())) : '', by('expires_at')),
    cellOf('自动续费', m.auto_renew === true ? renew ? dateText(renew) + ' 扣' : '会自动扣' : m.auto_renew === false ? '不会，到期就停' : '', by('auto_renew')), cellOf('每期', priceText(m) ? priceText(m) + (every(m.period) ? '，' + every(m.period) : '') : '', by('price')),
    any || d ? null : h('p', {class: 'none'}, '还没记等级和额度。'),
    h('p', {class: 'foot'}, [whenSaid, stopped(x) ? whySaid(x.check) : cannot && !unsure(x) && x.kind !== 'membership' ? '这家没法自动查，数字要你自己看了填' : x.kind === 'platform' && checkable(x) ? '官方没写查这个收不收费，发现扣了会自动停掉' : x.kind === 'membership' ? '会员权益需手动核对' : ''].filter(Boolean).join('。') + '。'),
    cannot ? h('div', {class: 'actions'}, officeButton(x, ' soft'), h('button', {class: 'btn soft', onclick: () => planSheet(x)}, icon('note'), any ? '照着改数' : '手填')) : null);
}

// Whether the AI may use it. Everything kept here is on to begin with, and the owner can shut any single one.
const RISKY = ['password', 'vps', 'payment', 'ssh', 'recovery', 'totp'];
const whyStuck = x => (isAi(x) || signedOut(x) ? stateWord(x) : plain(whySaid(x.check || {})) || WORD[x.view.state] || '').replace(/。$/, '');
// The switch does not reach into the gateway: a key put in there goes on being spent there, and the page has to say so. The mark
// on the entry is only for what the owner ticked by hand; what went in by itself is known to the gateway's own list alone, so that
// is asked before an AI key is shut. Without an answer it is told in general terms.
const inDoor = new Map();  // entry id -> 'in', 'out' (he took it out, or nothing goes in by itself), '' (not now, but it may come back)
const noteDoor = c => { inDoor.clear(); for (const g of c.groups) for (const k of g.items) inDoor.set(k.id, k.gateway ? 'in' : k.excluded === true || c.auto_official !== true ? 'out' : ''); };
async function askDoor() {
  if (gateGone || !gate || gate.locked || gate.installed === false) return;
  try { const c = await Promise.race([call(DOOR + 'candidates'), new Promise((_, no) => setTimeout(no, 4000))]); if (Array.isArray(c.groups) && c.groups.every(g => Array.isArray(g.items))) noteDoor(c); } catch (e) { inDoor.clear(); }
}
const doorSay = x => awsOn() && awsKeys().some(c => c.selected && c.id === x.id) ? '聚合网关里还在用，要停请去网关里关掉 AWS' : x.gateway === true || inDoor.get(x.id) === 'in' ? '聚合网关里还在用，要停请去网关里拿掉'
  : !isKey(x) || gateGone || gate && gate.installed === false || inDoor.get(x.id) === 'out' ? '' : '要是放进了聚合网关，那边还能用，要停请去网关里拿掉';
function providerEnv(x) {
  if (!['token','dns'].includes(x.kind)) return '';
  return x.service === 'github' ? 'GH_TOKEN、GITHUB_TOKEN' :
    x.service === 'cloudflare' ? 'CLOUDFLARE_API_TOKEN' + (x.account ? '、CLOUDFLARE_ACCOUNT_ID' : '') : '';
}
function guardPart(x) {
  const now = aiOf(x), line = (pic, name, says, more) => h('div', {class: 'line flag guard' + (RISKY.includes(x.kind) ? ' risky' : '')}, h('span', {class: 'mark kind'}, icon(pic)), h('span', {class: 'line-text'}, h('b', {}, name), says.filter(Boolean).map(t => h('small', {}, t))), more || null);
  if (!now) return null;
  if (x.service === 'cloudflare_global') return line('lock','全局密钥仅所有者使用',['只在你手动核对时向 Cloudflare 核实邮箱。不交给 AI 或取用命令。']);
  if (kindOf(x).local) return line('lock', '仅所有者可取用', ['AI 可盘点和整理，不可读取原文。不会自动登录或检测。']);
  if (now === 'look') return line('list', 'AI 只能查看和整理', [x.kind === 'membership' ? '会员只记等级和到期，没有能拿去用的内容' : x.kind === 'account' ? '这里只记了名字，没有能拿去用的内容' : '这一条里没有能拿去用的内容']);
  if (providerEnv(x)) return line(now === 'off' ? 'lock':'spark','允许 AI 用',[
    now === 'off' ? '需逐条授权。开启后，AI 可按名称调用，不用手填环境变量。' :
    now === 'stuck' ? '已授权，当前无法调用：' + whyStuck(x) : '调用时临时提供 ' + providerEnv(x) + '。命令可使用这条令牌的全部权限。'],
    h('button', {class:'toggle',role:'switch','aria-label':'允许 AI 用','aria-checked':String(now !== 'off'),disabled:busy.has('ai:'+x.id),onclick:()=>letAi(x,now==='off')}));
  return line(now === 'off' ? 'lock' : 'spark', '允许 AI 用', now === 'off' ? ['你关掉了，AI 助手和本机取用命令不再给这条', doorSay(x)] : [now === 'stuck' ? '允许了，但现在用不了：' + whyStuck(x) : '', RISKY.includes(x.kind) ? 'AI 跑的命令能拿到它，不放心就关掉' : now === 'on' ? '能用，每次都会记在“AI 用过什么”里' : ''],
    h('button', {class: 'toggle', role: 'switch', 'aria-checked': String(now !== 'off'), 'aria-label': '允许 AI 用', disabled: busy.has('ai:' + x.id), onclick: () => letAi(x, now === 'off')}));
}
async function letAi(x, on) {
  if (on && providerEnv(x) && !await ask({title:'允许 AI 使用“' + title(x) + '”？',message:'AI 启动的命令能读取令牌，权限与此令牌相同。只授权需要的仓库或区域。以后可随时关闭。',ok:'允许这条',no:'取消',careful:true})) return;
  if (!on && isKey(x)) { busy.add('ai:' + x.id); refreshDetail(x.id); await askDoor(); busy.delete('ai:' + x.id); refreshDetail(x.id); }
  if (!on && !await ask({title: '不让 AI 用“' + title(x) + '”了？', message: 'AI 助手和本机取用命令不再给这条，随时能再打开。' + (doorSay(x) && doorSay(x) + '。'), ok: '关掉', no: '先不关'})) return;
  hideSecret(); busy.add('ai:' + x.id); refreshDetail(x.id);
  let said = on ? '打开了，AI 能用这条' : '关掉了，随时能再打开', kind = 'good';
  try { await act('/v2/items/' + x.id + '/update', {allow_ai: on}); } catch (e) { kind = 'bad'; said = e.status === 403 ? '这台没有权限。请使用新的所有者登录码再试' : e.status === 404 ? '这一条已经不在库里了' : e.status === 409 ? '这一条里没有能给 AI 用的内容' : e.message; }
  busy.delete('ai:' + x.id);
  await load(true); refreshDetail(x.id);
  const y = byId(x.id);
  toast(kind === 'good' && on && y && aiOf(y) === 'stuck' ? '打开了，不过它现在用不了' : said, kind);
}

const DETAIL_NAME = {panel: '哪吒面板别名', node_id: '哪吒节点 ID', project: '项目', scopes: '权限（你记的）', region: '地区', app_id: '应用 ID', workspace: '团队', merchant_id: '商户号', environment: '环境', domain: '域名', zone_id: '区域 ID', host: '服务器', port: '端口', database: '库名', fingerprint: '指纹', issuer: '哪家的', serial: '编号', channel: '发到哪', smtp_host: '发信服务器', imap_host: '收信服务器', digits: '几位数', period: '几秒一换', algorithm: '算法', product: '软件', edition: '版本', seats: '能装几台', category: '类别', organization: '组织', service_name: '哪家的会员', topic: '主题', site: '网站'};
// Its log in the same words: only a plain refusal is a failure; a question without an answer is not.
const toldSo = x => ({...x, view: {...x.view, history: x.view.history.map(e => e.ok !== false || /不认|停用|撤销|不接受|不被接受|格式不对|缺 Access/.test(e.text || '') ? e : {...e, ok: null, title: '去官方查，没查成', text: whySaid({reason: e.text})})}});
// What a permission lets the holder do, in everyday words; one we have no words for is shown as it is.
const MAY = {repo: '读写所有仓库', public_repo: '读写公开仓库', 'read:user': '看账号资料', user: '改账号资料', 'user:email': '看邮箱', workflow: '改自动流程', gist: '写代码片段', 'read:org': '看所在的组织', 'admin:org': '管理组织', delete_repo: '删仓库', 'write:packages': '上传软件包', 'read:packages': '下载软件包', 'chat:write': '发消息', 'users:read': '看成员名单', 'channels:read': '看频道名单', read_api: '只看，不能改', api: '什么都能做'};
// The things one may want to know of each kind, so that what is missing can be said in one line.
// The date is only asked for beside something else: plenty of keys simply never run out.
const MISSING = x => x.purpose && (x.kind !== 'platform' || x.linked_account) ? [] : [[x.purpose, '用处'], [x.used_in, '用在哪'], [x.kind !== 'platform' || x.linked_account, '登录的账号'], [x.kind !== 'platform' || quotaOfPlan(x) || plan(x).tier, '额度'], [!['platform', 'token'].includes(x.kind) || dueOf(x), '到期']].filter(m => !m[0]).map(m => m[1]);
// A slip with the few things worth writing down, and nothing that could change the key itself.
function jotSheet(x) {
  const note = h('p', {class: 'problem', role: 'alert', hidden: true}), boxes = [['purpose', '用处', '比如 给自己发提醒'], ['used_in', '用在哪', '比如 钥匙库服务器'], x.kind === 'platform' ? ['linked_account', '登录的账号', '邮箱或者手机号'] : null, ['label', '名称', ''], ['note', '备注', '']].filter(Boolean).map(([key, name, hint]) => [key, name, h(key === 'note' ? 'textarea' : 'input', {type: key === 'note' ? null : 'text', rows: key === 'note' ? 2 : null, value: x[key] || '', placeholder: hint || null, 'aria-label': name, autocomplete: 'off', autocapitalize: 'none', maxlength: key === 'note' ? '2000' : key === 'label' ? '100' : '180'})]), was = boxes.map(b => b[2].value);
  const save = h('button', {class: 'btn', onclick: async () => {
    const send = {}; boxes.forEach(([key, , el], i) => { if (el.value !== was[i]) send[key] = el.value.trim(); });
    if (!Object.keys(send).length) return closeModal();
    save.disabled = true;
    try { await act('/v2/items/' + x.id + '/update', send); closeModal(); toast('记下了', 'good'); await load(true); refreshDetail(x.id); } catch (e) { note.textContent = e.message; note.hidden = false; save.disabled = false; }
  }}, '记下');
  present(modal, 'form', '记一下', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [note, h('p', {class: 'whose'}, h('b', {}, title(x)), h('span', {}, '别把钥匙写进来，这里是给人看的。')), h('div', {class: 'form'}, boxes.map(([, name, el]) => h('label', {class: 'fieldset'}, h('span', {}, name), el))), h('div', {class: 'door-do'}, save)], closeModal, true);
  boxes[0][2].focus({preventScroll: true});
}
function otherDetail(x, holder, eye) {
  const k = kindOf(x), t = trouble(x), c = x.check || {}, q = quotaOfPlan(x), m = plan(x), f = x.fields || {}, showQuota = q && !speedOnly(x), d = dueOf(x), from = (x.tags || []).filter(g => FROM.test(g)), worth = tagsWorth().own, tags = (x.tags || []).filter(g => worth.includes(g));
  const u = usageOf(x), no = barred(x);
  const state = t ? t.say : c.state === 'ok' ? '能用' : c.state === 'waiting' ? '还没查过' : unsure(x) ? '没查成，不等于坏了' : d ? dueSay(x, d) : '';
  const reason = c.state === 'manual' ? '' : c.state === 'ok' && !c.at ? '' : [c.state === 'ok' || (c.reason || '') === state ? '' : plain(whySaid(c)), c.at ? when(c.at) + '查的' : ''].filter(Boolean).join('，');
  const copyIt = x.kind === 'membership' ? null : h('button', {class: 'btn', onclick: e => copySecret(x, e.currentTarget)}, glyph('copy'), copyName(x)), testIt = checkable(x) ? h('button', {class: 'btn soft', disabled: running(x), onclick: () => quickTest(x)}, icon('bolt'), x.kind === 'platform' ? '去官方查一次' : '免费查一下') : null;
  const what = isLogin(x) ? [loginName(x) + ' 账号', u && u.plan].filter(Boolean).join('，') : platOf(x) ? platName(x) : k.name, sub = [what === title(x) ? '' : what, x.kind === 'platform' ? k.name : '', tailed(x) ? '尾号 ' + tail(x) : nameless(x) && entries().filter(y => platOf(y) === platOf(x) && nameless(y)).length > 1 ? '没起名的 ' + orderOf(x) + ' 号' : ''].filter(Boolean).join('，');
  // Short facts sit at the right of their name; long ones get the whole width.
  const fact = (name, value, copy) => !value ? null : String(value).length > 16 || copy ? field(name, h('div', {}, value), copy ? small('复制' + name, 'copy', () => copyPlain(value)) : null) : cellOf(name, value);
  const facts = [fact('用处', x.purpose), fact('用在哪', x.used_in), fact('登录的账号', x.linked_account, true), fact('凭证类型', x.credential_type), fact((k.need.concat(k.more).find(b => b.key === 'username' && (!b.only || b.only === x.service)) || {label: '账号'}).label, x.username, true), fact('网址', x.base_url, true),
    Object.entries(f).filter(([key, v]) => v && !(key === 'service_name' && v === title(x)) && !(key === 'scopes' && (x.scopes || []).length)).map(([key, v]) => fact(DETAIL_NAME[key] || key, key === 'environment' ? {live: '正式，真收钱', test: '测试'}[v] || v : v)), fact('账户 ID', x.account),
    x.note && x.kind !== 'note' ? field('备注', h('div', {}, x.note)) : null].flat().filter(Boolean), gap = MISSING(x), tagged = tags.length ? h('div', {class: 'cell'}, h('span', {class: 'k'}, '标签'), h('span', {class: 'v tags'}, tags.map(g => h('span', {class: 'tag'}, g)))) : null;
  const add = gap.length ? h('button', {class: 'line act gap', onclick: () => jotSheet(x)}, h('span', {class: 'line-text'}, facts.length ? h('small', {}, '还没记：' + gap.join('、')) : [h('b', {}, '还没记它是干什么的'), h('small', {}, '用处、' + gap.filter(g => g !== '用处').join('、') + '，都可以补上')]), h('span', {class: 'go'}, '补上'), glyph('next')) : null;
  const scopes = x.scopes || [], logs = toldSo(x).view.history, smooth = logs.length > 1 && logs.every(e => e.ok === true), open = !!scrolls['hist:' + x.id];
  const planned = u || m.source !== 'unavailable' || stopped(x) || k.plan && (c.state === 'manual' || unsure(x)) || x.kind === 'membership';
  return [pageTop(title(x), [u ? usageBig(x) : showQuota ? h('p', {class: 'big-word small'}, (q.old ? '旧数据 · ' : '') + (q.separate ? counterText(x,q) : (q.old ? '上次剩余 ' : '还剩 ') + inUnit(q.left, q.unit))) : x.kind === 'membership' && m.tier ? h('p', {class: 'big-word small'}, m.tier) : null,
      sub ? h('p', {class: 'said'}, sub) : null,
      u ? usageSaid(x) : no ? [h('p', {class: 'say'}, h('i', {class: 'dot s-untested'}), no.word), h('p', {class: 'said'}, no.why)] : state ? h('p', {class: 'say'}, h('i', {class: 'dot s-' + (t ? t.dot : c.state === 'ok' || d && !unsure(x) ? 'good' : 'untested')}), state) : null, !u && !no && reason ? h('p', {class: 'said'}, reason) : null,
      c.paused && refused(x) ? h('p', {class: 'said'}, '没通过就停掉自动查。换好新的再查一次，通过了会恢复。') : null,
      copyIt || testIt ? h('div', {class: 'actions'}, copyIt, testIt) : null, resultBlock(toldSo(x))], {lead: otherMark(x), cls: t && t.rank < 5 ? 'short' : ''}),
    h('div', {class: 'page-in'},
      facts.length || add || tagged ? h('section', {class: 'part facts' + (facts.length ? '' : ' bare')}, facts.length ? [secHead('这是干什么的'), facts, tagged, add] : [add, tagged]) : null,
      c.owner_required ? h('p', {class:'said'}, '手动查询需要所有者权限，请使用新的所有者登录码。') : null,
      sourcePart(x),
      meterPart(x),
      planned ? planPart(x) : null,
      scopes.length || x.permission_warning ? h('section', {class: 'part may'}, secHead('拿着它能做什么'), scopes.map(s => h('div', {class: 'cell'}, h('span', {class: 'k'}, MAY[s] || s), MAY[s] ? h('span', {class: 'v mono'}, s) : null)), x.permission_warning ? h('p', {class: 'todo'}, plain(x.permission_warning)) : null, scopes.length ? h('p', {class: 'foot'}, '只列官方说有、我们认得的，不一定全。') : null) : null,
      x.kind === 'membership' ? aiOf(x) ? h('section', {class: 'part keep bare'}, guardPart(x)) : null : h('section', {class: 'part keep'}, secHead('存的内容'), field(x.service === 'cloudflare_global' ? 'Global API Key' : k.secret, holder, eye), !['on', 'stuck'].includes(aiOf(x)) ? null : field('让 AI 用时说的名字', h('div', {}, x.label), small('复制名字', 'copy', () => copyPlain(x.label))), guardPart(x)),
      !checkable(x) ? null : smooth && !open ? h('section', {class: 'part tight'}, h('button', {class: 'more-toggle', 'aria-expanded': 'false', onclick: () => { scrolls['hist:' + x.id] = true; refreshDetail(x.id); }}, h('span', {}, h('i', {class: 'dot s-good'}), '查过 ' + logs.length + ' 次，都通过'), glyph('next'))) : historyBlock(toldSo(x)),
      h('p', {class: 'foot born'}, [x.created_at ? dateText(stampOf(x.created_at)) + '存进来的' : '', from.length ? '来自 ' + from.join('、') : ''].filter(Boolean).join('，')),
      h('button', {class: 'remove', onclick: () => remove(x)}, '删除这一条'))];
}

// ---------- filling them in: only the boxes that belong to this kind; the rest is folded away ----------
const dayInput = t => { const n = stampOf(t); if (n === null) return ''; const d = new Date(n * 1000); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
const dayStamp = v => { const d = new Date(v + 'T00:00:00'), z = -d.getTimezoneOffset(), two = n => String(Math.floor(Math.abs(n))).padStart(2, '0'); return v + 'T00:00:00' + (z < 0 ? '-' : '+') + two(z / 60) + ':' + two(z % 60); };
function otherFields(kind, old, seed, planOnly) {
  const k = KINDS[kind], el = {}, was = {}, set = seed || {}, m = old ? plan(old) : {}, src = m.sources || {}, f = (old && old.fields) || {}, name = b => b.at + '.' + b.key;
  const start = b => old ? b.at === 'f' ? f[b.key] || '' : b.at === 'm' ? m[b.key] : b.key === 'expires_at' ? m.expires_at || old.expires_at : old[b.key] || '' : set[b.key] || '';
  const held = b => !!old && (b.at === 'm' || b.key === 'expires_at') && src[b.key] === 'official';
  const make = b => {
    if (el[name(b)]) return null;
    let v = start(b), c;
    if (b.yes) { c = h('input', {type: 'checkbox'}); c.checked = v === true; was[name(b)] = v === true; el[name(b)] = c; c.known = typeof v === 'boolean'; return h('label', {class: 'agree'}, c, b.label); }
    v = v === null || v === undefined ? '' : b.date ? dayInput(v) : String(v);
    if (b.of) { c = h('select', {'aria-label': b.label}, (b.of.some(o => o[0] === v) || !v ? [] : [[v, v]]).concat(b.of.some(o => o[0] === '') ? b.of : [['', '不填'], ...b.of]).map(([id, text]) => h('option', {value: id}, text))); c.value = v; }
    else c = h('input', {type: b.date ? 'date' : 'text', inputmode: b.num ? 'decimal' : null, value: v, placeholder: b.hint || null, autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', maxlength: '200', disabled: held(b), 'aria-label': b.label});
    was[name(b)] = old ? v : ''; el[name(b)] = c;
    const beside = b.with === 'currency' ? [['CNY', '元'], ['USD', '美元'], ['EUR', '欧元'], ['HKD', '港币']] : null;
    let side = null;
    if (beside) { const cur = m.currency || 'CNY'; side = h('select', {'aria-label': '哪种钱'}, (beside.some(o => o[0] === cur) ? beside : [[cur, cur], ...beside]).map(([id, t]) => h('option', {value: id}, t))); side.value = cur; was['m.currency'] = m.currency || ''; el['m.currency'] = side; }
    if (b.with === 'unit') { side = h('input', {type: 'text', class: 'unit', value: m.unit || '', placeholder: '单位', 'aria-label': '额度的单位', maxlength: '20', disabled: held(b)}); was['m.unit'] = m.unit || ''; el['m.unit'] = side; }
    return h('label', {class: 'fieldset'}, h('span', {}, b.label + (held(b) ? '（官方查的，不用填）' : '')), side ? h('div', {class: 'pair'}, c, side) : c);
  };
  const wanted_ = service => b => !b.only || b.only === service;
  let service = old ? old.service : set.service || (k.from ? '' : 'other');
  const head = h('div', {class: 'chips wrap'}), special = h('div', {class: 'form'});
  const secret = k.secret ? h(k.rows ? 'textarea' : 'input', {type: k.rows ? null : k.local ? 'password' : 'text', rows: k.rows || null, class: 'mono' + (k.rows && !k.local ? '' : ' mask'), autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', 'aria-label': k.secret, placeholder: old ? '不改就留空' : null}) : null;
  if (secret && set.api_key) secret.value = set.api_key;
  const from = k.from ? k.from.split(' ') : null;
  if (from && old && !from.includes(old.service)) from.unshift(old.service);
  const drawService = () => {
    if (from) head.replaceChildren(...from.map(id => h('button', {type: 'button', class: 'chip' + (service === id ? ' on' : ''), 'aria-pressed': String(service === id), onclick: () => { service = id; drawService(); }}, SERVICE[id] || id)));
    if (kind === 'token' && secret) {
      secret.setAttribute('aria-label',service === 'cloudflare_global' ? 'Global API Key' : k.secret);
      if (secret.parentElement) secret.parentElement.firstElementChild.textContent=secret.getAttribute('aria-label');
    }
    special.replaceChildren(...k.need.filter(b => b.only).filter(wanted_(service)).map(b => { delete el[name(b)]; return make(b); }));
    if (kind === 'token') {
      const hint = {cloudflare_global:'填注册邮箱与全局密钥。只允许所有者手动核对，不交给 AI。',cloudflare:'用户 API Token 不填账户 ID；账户 API Token 还需填 32 位账户 ID。', github:'支持经典和精细权限 PAT。建议按用途命名，例如 github-work。'}[service];
      if (hint) special.append(h('p',{class:'foot'},hint));
    }
  };
  drawService();
  const first = k.need.filter(b => b.first && !b.only).map(make), then = k.need.filter(b => !b.first && !b.only).map(make);
  const foldOf = (label, kids, open) => { const body = h('div', {class: 'form', hidden: !open}, kids), b = h('button', {type: 'button', class: 'more-toggle', 'aria-expanded': String(!!open), onclick: () => { body.hidden = !body.hidden; b.setAttribute('aria-expanded', String(!body.hidden)); }}, h('span', {}, label), glyph('next')); return kids.some(Boolean) ? h('div', {class: 'fold-form'}, b, body) : null; };
  // A new membership: which one, what level, until when, how much. The allowance waits behind one tap.
  const spare = b => ['remaining', 'total', 'resets_at'].includes(b.key);
  const money = k.plan === 'open' && !old ? [MEMBER.filter(b => !spare(b)).map(make), foldOf('还有额度要记（可不填）', MEMBER.filter(spare).map(make))] : k.plan ? foldOf('等级、额度、到期（可不填）', MEMBER.map(make), k.plan === 'open' || (old && Object.keys(src).length > 0)) : null;
  const extra = foldOf('名称、用途、备注（可不填）', [box('b', 'label', '名称'), box('b', 'purpose', '拿来干什么'), box('b', 'used_in', '用在哪', {hint: '比如 钥匙库服务器'}), ...k.more, k.need.includes(WHO) ? null : box('b', 'linked_account', '关联哪个账号'), kind === 'note' || kind === 'membership' ? null : box('b', 'note', '备注'), box('b', 'tags', '标签，逗号分开', {hint: '登录凭据可标 AI账号:Gemini'})].filter(Boolean).map(b => {
    if (b.key !== 'tags') return make(b);
    const v = old ? (old.tags || []).join('，') : ''; el['b.tags'] = h('input', {type: 'text', value: v, autocomplete: 'off', 'aria-label': b.label}); was['b.tags'] = v; return h('label', {class: 'fieldset'}, h('span', {}, b.label), el['b.tags']);
  }), !!old);
  const view = h('div', {class: 'form other-form'}, from ? h('div', {class: 'fieldset'}, h('span', {}, '哪家的'), head) : null, first, secret ? h('label', {class: 'fieldset'}, h('span', {}, service === 'cloudflare_global' ? 'Global API Key' : k.secret), secret) : null, special, then, kind === 'membership' ? [money, extra] : [money, extra]);
  // What to send: everything when new, only what changed when not. A mistake comes back as words.
  const read = () => {
    const body = old ? {} : {kind, service}, fields = {...f}, member = {}, wrong = text => ({wrong: text});
    if (from && !service) return wrong('先点一下是哪家的。');
    if (old && service !== old.service) {
      if (old.service==='cloudflare_global') return wrong('全局密钥不能改作其他类型，请单独添加。');
      body.service = service;
      if (kind==='token') {
        if (service!=='cloudflare') body.account='';
        if (!['aws','cloudflare_global'].includes(service)) body.username='';
      }
    }
    const typed = secret ? k.rows ? secret.value.replace(/^\s+|\s+$/g, '') : secret.value.trim() : '';
    if (secret && !typed && !old) return wrong('还没填' + k.secret + '。');
    if (kind==='token' && service==='cloudflare_global' && !/^[^ @]+@[^ @]+[.][^ @]+$/.test(el['b.username'].value.trim())) return wrong('请填 Cloudflare 注册邮箱。');
    if (kind==='token' && service==='cloudflare' && typed.startsWith('cfk_')) return wrong('请选择 Cloudflare Global API Key，并填写注册邮箱。');
    if (kind==='token' && service==='cloudflare' && typed.startsWith('cfat_') && !el['b.account'].value.trim()) return wrong('请填写账户 ID。');
    if (kind === 'nezha' && !/^https:\/\/[A-Za-z0-9.-]+(:[0-9]{1,5})?\/?$/.test(el['b.base_url'].value.trim())) return wrong('只填 HTTPS 面板根地址，不含路径和参数。');
    if (typed) body.api_key = typed;
    for (const b of planOnly ? MEMBER : [...k.need, ...k.more, ...(k.plan ? MEMBER : []), box('b', 'label'), box('b', 'purpose'), box('b', 'used_in'), box('b', 'linked_account'), box('b', 'note')]) {
      const c = el[name(b)];
      if (!c || c.disabled || (b.only && b.only !== service)) continue;
      if (b.yes) { if (c.checked !== was[name(b)]) member[b.key] = c.checked; continue; }
      let v = c.value.trim();
      if (b.must && !v) return wrong('还没填' + b.label + '。');
      if (b.with === 'currency' && v && el['m.currency'].value !== was['m.currency']) member.currency = el['m.currency'].value;
      if (b.with === 'unit') { const u = el['m.unit'].value.trim(); if (u !== was['m.unit']) member.unit = u || null; }
      if (v === was[name(b)]) continue;
      if (b.at === 'm' && b.num) { v = v.replace(/[,，¥￥$\s]/g, ''); if (v && !/^\d+(\.\d+)?$/.test(v)) return wrong(b.label + '要填数字。'); member[b.key] = v ? +v : null; continue; }
      if (b.key === 'port' && v && !(+v >= 1 && +v <= 65535 && /^\d+$/.test(v))) return wrong('端口要填 1 到 65535 的数字。');
      if (b.at === 'm') member[b.key] = v ? b.date ? dayStamp(v) : v : null;
      else if (b.at === 'f') { if (v) fields[b.key] = v; else delete fields[b.key]; }
      else body[b.key] = b.date ? v ? dayStamp(v) : null : v;
    }
    if (known(member.remaining) && known(member.total === undefined ? m.total : member.total) && member.remaining > (member.total === undefined ? m.total : member.total)) return wrong('还剩的比一共的还多，看看是不是填反了。');
    if (kind === 'database' && typed) { try { const u = new URL(typed.replace(/^[a-z+]+:/, 'http:')); if (!fields.host) fields.host = u.hostname; if (!fields.port && u.port) fields.port = u.port; if (!fields.database && u.pathname.length > 1) fields.database = decodeURIComponent(u.pathname.slice(1)); if (!body.username && !(old && old.username) && u.username) body.username = decodeURIComponent(u.username); } catch (e) { return wrong('连接串看着不完整，要从 :// 前面的字开始整条贴。'); } }
    const tags = [...new Set(el['b.tags'].value.split(/[,，、]/).map(t => t.trim()).filter(Boolean))];
    if (tags.join('，') !== was['b.tags']) body.tags = tags;
    if (JSON.stringify(fields) !== JSON.stringify(f)) body.fields = fields;
    if (member.auto_renew === true && !old) member.renewal_at = body.expires_at || undefined; else if (old && m.auto_renew !== true && member.auto_renew === true && !m.renewal_at) member.renewal_at = body.expires_at || m.expires_at || undefined;
    if (member.renewal_at === undefined) delete member.renewal_at;
    if (old && 'expires_at' in body && m.renewal_at && (member.auto_renew === undefined ? m.auto_renew : member.auto_renew)) member.renewal_at = body.expires_at;
    if (Object.keys(member).length) body.membership = member;
    for (const key of ['label', 'purpose', 'used_in', 'linked_account', 'note', 'username', 'base_url', 'account']) if (!old && body[key] === '') delete body[key];
    if (kind === 'note' && typed) body.note = typed;
    return {body};
  };
  return {view, read, secret, focus: () => { const at = view.querySelector('input:not([type=checkbox]), textarea'); if (at) at.focus(); }};
}

// Choose what it is first; then only its own boxes.
const USUAL = ['platform', 'membership', 'password', 'token', 'cloud', 'vps', 'ssh', 'nezha', 'quark_cookie', 'drive115_cookie'];
function pickKind() {
  const card = id => h('button', {class: 'line', 'data-kind': id, onclick: () => id === 'api_key' ? openForm(null, true) : otherForm(id)}, h('span', {class: 'mark kind'}, icon(id === 'api_key' ? 'key' : KINDS[id].pic)), h('span', {class: 'line-text'}, h('b', {}, id === 'api_key' ? 'AI 钥匙' : KINDS[id].name), h('small', {}, id === 'api_key' ? '网址加一把 Key' : KINDS[id].hint)), glyph('next'));
  const now = CATS.find(c => c[0] === filters.cat), ids = Object.keys(KINDS), more = h('div', {hidden: true}, ids.filter(id => !USUAL.includes(id)).map(card)), open = h('button', {class: 'more-toggle', 'aria-expanded': 'false', onclick: () => { more.hidden = !more.hidden; open.setAttribute('aria-expanded', String(!more.hidden)); }}, h('span', {}, '还有 ' + (ids.length - USUAL.length) + ' 类'), glyph('next'));
  present(modal, 'form', '要放哪一类', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, now && now[0] !== 'ai' && now[0] !== 'misc' && ids.filter(id => KINDS[id].cat === now[0]).length ? [h('div', {class: 'kinds'}, ids.filter(id => KINDS[id].cat === now[0]).map(card)), h('button', {class: 'more-toggle', onclick: () => { filters.cat = ''; pickKind(); }}, h('span', {}, '不是这些，看全部'), glyph('next'))]
    : [h('div', {class: 'kinds'}, ['api_key', ...USUAL].map(card), open, more)], closeModal, true);
}
// The line under every form. What it promises about the AI is only ever what the Mac itself has said.
const KEPT = (kind, x) => KINDS[kind].local ? '加密保管，仅所有者可取用。AI 只整理资料，不读取原文。不自动登录或探测。' : '加密放在钥匙库服务器上' + ({off: '。这一条你关掉了，不给 AI 用。', look: '，AI 只能查看和整理。', on: '，AI 能用。不想给它用，点开这一条就能关。', stuck: '，AI 能用。不想给它用，点开这一条就能关。', '': '。'}[x ? aiOf(x) : !aiTold() ? '' : kind === 'membership' ? 'look' : 'on']);
function otherForm(kind, old) {
  const f = otherFields(kind, old), note = h('p', {class: 'problem', role: 'alert', hidden: true}), save = h('button', {class: 'tool strong'}, '保存'), had = !!old && Object.values(plan(old).sources || {}).includes('manual');
  const fail = text => { note.textContent = text; note.hidden = false; modal.querySelector('.panel-body').scrollTop = 0; };
  save.addEventListener('click', async () => {
    const got = f.read();
    if (got.wrong) return fail(got.wrong);
    if (old && !Object.keys(got.body).length) return closeModal();
    if (old && got.body.api_key && had && !await ask({title: '换成新的' + KINDS[kind].secret + '？', message: '以前手填的等级、额度和到期会清掉，要重新填。', ok: '换', careful: true})) return;
    save.disabled = true;
    try {
      const out = await act(old ? '/v2/items/' + old.id + '/update' : '/v2/items', got.body);
      closeModal(); toast(old ? '已保存' : '已添加', 'good'); await load(true);
      if (out.item) { openEntry(out.item.id); refreshDetail(out.item.id); }
    } catch (e) { fail(e.message); save.disabled = false; }
  });
  present(modal, 'form', old ? '修改' : KINDS[kind].name, {left: old ? h('button', {class: 'tool', onclick: closeModal}, '取消') : h('button', {class: 'tool', onclick: pickKind}, '上一步'), right: save}, [note, f.view, h('p', {class: 'foot'}, KEPT(kind, old))], closeModal, true);
  if (wide.matches && !old) f.focus();
}
// Only the figures: for a site that will not tell, the owner looks and types them here.
function planSheet(x) {
  const m = plan(x), src = m.sources || {}, keep = {...x, fields: x.fields || {}}, f = otherFields('membership', keep, null, true), note = h('p', {class: 'problem', role: 'alert', hidden: true}), body = f.view.querySelector('.fold-form > .form');
  const save = h('button', {class: 'btn', onclick: async () => {
    const got = f.read();
    if (got.wrong) { note.textContent = got.wrong; note.hidden = false; return; }
    const send = {}, all = got.body || {};
    if (all.membership) send.membership = all.membership;
    if ('expires_at' in all) send.expires_at = all.expires_at;
    if (!Object.keys(send).length) return closeModal();
    save.disabled = true;
    try { await act('/v2/items/' + x.id + '/update', send); closeModal(); toast('记下了', 'good'); await load(true); refreshDetail(x.id); } catch (e) { note.textContent = e.message; note.hidden = false; save.disabled = false; }
  }}, '记下');
  present(modal, 'form', title(x), {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [note, officeOf(x) && x.check && x.check.state === 'manual' ? h('div', {class: 'actions'}, officeButton(x, ' soft')) : null, Object.values(src).includes('official') ? h('p', {class: 'foot'}, '官方查到的那几项不用填，会自己更新。') : null, h('div', {class: 'form'}, [...body.childNodes]), h('div', {class: 'door-do'}, save)], closeModal, true);
}

// Out of a piece that was not recognised, what can be read for the kind the owner picked. He sees it before it is saved.
const SOUNDS = {cloud: /access|secret|AKIA|LTAI|AKID|AKLT/i, database: /:\/\//, totp: /otp|2fa|两步/i, platform: new RegExp(KINDS.platform.from.replace(/ other/, '').split(' ').join('|') + '|鹰图|测绘', 'i'), membership: /会员|订阅|membership/i, vps: /@|vps|服务器/i, email: /@/, webhook: /https?:/, recovery: /恢复|recovery|code/i};
// What the Mac suggests is about the whole pasted piece; its reason often says more.
const MEANT = {'云密钥对未配齐': ['cloud', 'token'], '数据库连接串不完整': ['database', 'other'], '两步验证参数不完整': ['totp', 'recovery'], '私钥或证书边界不明确': ['ssh', 'certificate'], '会员只记录订阅信息': ['membership', 'password'], '账号或密码缺失': ['password', 'vps', 'email']};
// One piece of what was pasted asks one question, the more exact one, however many doubts the Mac had about it.
const oneDoubt = items => items.filter((i, n) => i.status !== 'uncertain' || !i.block || n === items.findIndex(o => o.status === 'uncertain' && o.block === i.block && o === (items.find(q => q.status === 'uncertain' && q.block === i.block && MEANT[String(q.reason || '').replace(/^请确认：/, '')]) || o)));
// Whose membership it is, in the owner's own words: the Mac's answer leaves the name out. Read the same way the Mac reads
// the line; when the two do not agree on how many there are, no name is better than a wrong one.
function nameMembers(items, text) {
  const mine = items.filter(i => i.kind === 'membership'), names = text.split(/\r?\n/).map(l => l.trim().match(/^(?:会员|订阅|membership)[ \t]*[:：=][ \t]*([\p{L}\p{N}_.-]+)(?: +[\p{L}\p{N}_.-]+)?(?: +(?:到期|expires_at)[:：=]\S+)?$/iu)).filter(Boolean).map(m => m[1]);
  if (names.length === mine.length) mine.forEach((i, n) => { i.who = names[n]; });
  return items;
}
function guessFrom(kind, whole) {
  const near = SOUNDS[kind] ? whole.split('\n').filter(l => SOUNDS[kind].test(l)).join('\n') : '', text = near || whole;
  const k = KINDS[kind], lines = text.split('\n').map(l => l.trim()).filter(Boolean), low_ = text.toLowerCase(), out = {}, bare = l => l.replace(/^[^:：=]{1,24}[:：=]\s*(?!\/\/)/, '');
  if (k.from) { const hit = k.from.split(' ').find(id => id !== 'other' && (low_.includes(id) || low_.includes((SERVICE[id] || '').toLowerCase()))); if (hit) out.service = hit; }
  const user = text.match(USER), pass = text.match(PASS), at = text.match(/([\w.-]+)@([\w.-]+)(?::(\d+))?/), link = text.match(LINK);
  if (user) out.username = user[1].replace(/[,，;；]$/, '');
  if (kind === 'vps' && at) { out.username = at[1]; out.host = at[2]; if (at[3]) out.port = at[3]; }
  if (kind === 'email' && at) out.username = at[0];
  if (kind === 'password' && link) out.base_url = link[0];
  if (kind === 'membership') out.service_name = bare(lines[0] || '').split(/\s+/)[0] || '';
  else if (k.rows) out.api_key = lines.length === 1 ? bare(lines[0]) : text.trim();
  else if (pass) out.api_key = pass[1];
  else { const words = lines.flatMap(l => bare(l).split(/\s+/)).filter(w => w.length >= 6 && w !== out.username && !(at && w === at[0])); const id = kind === 'cloud' ? words.find(w => /^(AKIA|LTAI|AKID|AKLT)/.test(w)) : ''; if (id) out.username = id; out.api_key = words.filter(w => w !== id).sort((a, b) => b.length - a.length)[0] || ''; }
  return out;
}

// ---------- the frame: sidebar, list, detail on the Mac; one column and a tab bar on a phone ----------

const TABS = [['home', '总览'], ['all', '全部'], ['report', '报告', 'chart'], ['settings', '设置', 'gear']];
// The overview, report and settings use the whole window on the Mac: no list, so no detail beside it.
const single = () => wide.matches && (pushed ? !!(pushed.usage || pushed.gate || pushed.mine) : tab !== 'all');
const titleOf = () => pushed ? pushed.title : {home: '钥匙库', settings: '设置'}[tab] || TABS.find(t => t[0] === tab)[1];
const viewKey = () => tab + '|' + (pushed ? pushed.title : '') + (wide.matches ? '|w' : '');

let frame = null;
function buildFrame() {
  if (frame && app.contains(frame.root)) return frame;
  frame = {key: null};
  frame.side = h('nav', {class: 'side', 'aria-label': '分类'});
  frame.bar = h('header', {class: 'navbar'});
  frame.head = h('div', {class: 'head'});
  frame.pull = h('div', {class: 'pull', 'aria-hidden': 'true'}, h('i', {class: 'spin'}));
  frame.body = h('div', {class: 'body'});
  frame.scroll = h('div', {class: 'scroll'}, frame.pull, frame.head, frame.body);
  frame.foot = h('div', {class: 'foot-bar'});
  frame.main = h('section', {class: 'main'}, frame.bar, frame.scroll, frame.foot);
  frame.detail = h('aside', {class: 'detail', 'aria-label': '详情'});
  frame.tabs = h('nav', {class: 'tabbar', 'aria-label': '页面'});
  frame.root = h('div', {class: 'frame'}, frame.side, frame.main, frame.detail, frame.tabs);
  frame.scroll.addEventListener('scroll', () => {
    scrolls[frame.key] = frame.scroll.scrollTop;
    settleBar();
    closeSwipe();
  }, {passive: true});
  pullToRefresh(frame.scroll, frame.pull);
  swipeBack(frame.main, () => !!pushed, () => pop());
  app.replaceChildren(frame.root);
  return frame;
}

const settleBar = () => frame.bar.classList.toggle('scrolled', frame.scroll.scrollTop > 36);

function go(to, set) {
  tab = to; pushed = null; selected = null; picking = false; chosen.clear(); query = '';
  Object.assign(filters, {type: 'all', cat: '', state: '', tag: '', maker: '', flag: false}, set || {});
  render();
}
function push(page) {
  pushed = page; picking = false; chosen.clear(); scrolls[viewKey()] = 0; remember(); render();
  if (!wide.matches) frame.main.classList.add('enter'), setTimeout(() => frame.main.classList.remove('enter'), 260);
}
function pop() { pushed = (pushed && pushed.from) || null; selected = null; picking = false; chosen.clear(); hideSecret(); render(); }

function renderSide() {
  const s = data.summary;
  const count = test => entries().filter(test).length;
  const item = (name, label, n, on, run, cls) => h('button', {class: 'side-item' + (cls ? ' ' + cls : ''), 'aria-current': on ? 'page' : null, onclick: run},
    name, h('span', {class: 'k'}, label), n !== null ? h('span', {class: 'v'}, n) : null);
  const whole = !pushed && tab === 'all' && !filters.cat && !filters.state && filters.type === 'all' && !filters.tag && !filters.maker && !filters.flag;
  const tags = tagsWorth().own.slice(0, 8), here = pushed && pushed.plat ? catOf(entries().find(x => platOf(x) === pushed.plat) || {kind: 'other'}) : tab === 'all' ? filters.cat : '', away = !!here && here !== 'ai' || !!pushed && !!pushed.due;
  const keep = frame.side.scrollTop;
  frame.side.replaceChildren(...[
    h('p', {class: 'side-title'}, '钥匙库'), h('button', {class: 'btn side-add', onclick: () => openIntake()}, icon('plus'), '放进来'),
    item(icon('home'), '总览', goodKeys(), tab === 'home' && !pushed, () => go('home')),
    item(icon('list'), '全部', s.total, whole, () => go('all')),
    item(icon('chart'), '报告', null, tab === 'report' && !pushed, () => go('report')),
    item(icon('gear'), '设置', null, tab === 'settings' && !(pushed && (pushed.gate || pushed.mine)), () => go('settings')),
    gate ? item(icon('hub'), '聚合网关', null, !!pushed && !!(pushed.gate || pushed.mine), openGate) : null,
    rich() && entries().length ? item(icon('bell'), '到期提醒', troubled(entries()).filter(p => ['over', 'week'].includes(p[1].group)).length || null, !!pushed && !!pushed.due, openDue) : null,
    rich() && extras().length ? [h('p', {class: 'side-h'}, '大类'), CATS.filter(c => catCount(c[0])).map(c => [item(icon(c[2]), c[1], catCount(c[0]), tab === 'all' && !pushed && filters.cat === c[0] && !filters.state && !filters.flag, () => go('all', {cat: c[0]})),
      // The one being looked at opens up: its platforms, one step further in.
      here === c[0] && c[0] !== 'ai' ? crowds(entries().filter(x => catOf(x) === c[0])).map(g => item(otherMark(g.list[0]), g.name, g.list.length, !!pushed && pushed.plat === g.key, () => { go('all', {cat: c[0]}); openPlat(g); }, 'sub')) : null])] : null,
    !rich() && ['password', 'token', 'note'].some(k => count(x => x.kind === k)) ? h('p', {class: 'side-h'}, '类型') : null,
    rich() ? null : [['AI Key', 'key'], ['账号密码', 'person'], ['令牌', 'lock'], ['备注', 'note']].map(([k, name], i, all) => all.slice(1).some(o => count(x => TYPES[x.kind] === o[0])) && count(x => TYPES[x.kind] === k) &&
      item(icon(name), k, count(x => TYPES[x.kind] === k), tab === 'all' && !pushed && filters.type === k, () => go('all', {type: k}))),
    away || !core().length ? null : h('p', {class: 'side-h'}, extras().length ? 'AI 钥匙的情况' : '情况'),
    away ? null : BUCKETS.filter(bucketCount).map(b => item(h('i', {class: 'dot s-' + b[3]}), b[1], bucketCount(b), tab === 'all' && !pushed && filters.state === b[0], () => go('all', {state: b[0]}))),
    flagged() && !away ? item(h('i', {class: 'dot s-good'}), '最好的模型能用', flagged(), tab === 'all' && !pushed && filters.flag, () => go('all', {flag: true})) : null,
    tags.length ? [h('p', {class: 'side-h'}, '标签'), tags.map(t => item(h('span', {class: 'hash'}, '#'), t, count(x => (x.tags || []).includes(t)), tab === 'all' && !pushed && filters.tag === t, () => go('all', {tag: t})))] : null].flat(Infinity).filter(Boolean));
  frame.side.scrollTop = keep;
}

function renderTabs() {
  frame.tabs.replaceChildren(...TABS.map(([k, name, pic]) => h('button', {'aria-current': tab === k ? 'page' : null, onclick: () => {
    if (tab === k && !pushed) return frame.scroll.scrollTo({top: 0, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    go(k);
  }}, glyph(pic || {home: 'home', all: 'list'}[k]), h('span', {}, name))));
}

function renderBar() {
  const door = !!pushed && !!(pushed.gate || pushed.mine), listed = (tab === 'all' || !!pushed) && !(pushed && pushed.usage) && !door && entries().length > 0;
  const tool = (label, run, name, extra) => h('button', {class: 'tool' + (name ? ' glyph' : ''), 'aria-label': label, title: label, onclick: run, ...extra}, name ? (SOLID[name] ? glyph(name) : icon(name)) : label);
  frame.bar.replaceChildren(
    h('div', {class: 'left'}, pushed ? h('button', {class: 'tool back', onclick: pop}, icon('back'), pushed.from ? pushed.from.title : pushed.plat && tab === 'all' && filters.cat ? catName(filters.cat) : {home: '总览', report: '报告', settings: '设置'}[tab] || '返回')
      : tab === 'home' ? h('strong', {class: 'brandname'}, '钥匙库') : null),
    h('strong', {class: 'title'}, picking ? '已选 ' + chosen.size : titleOf()),
    h('div', {class: 'right'}, picking ? tool('完成', () => { endPicking(); render(); }) : [
      listed ? tool('选择', () => { picking = true; closeSwipe(); render(); }) : null,
      (tab === 'home' || listed) && !door && entries().length ? tool('检查一遍', testMenu, 'refresh', {disabled: busy.has('all')}) : null,
      tab !== 'settings' && !door ? tool('放进来', () => openIntake(), 'plus') : null]));
}

// Only the page with the search box keeps its top apart from its body, so that typing never loses the cursor.
function renderHead() {
  if (tab !== 'all' || pushed || !entries().length) return frame.head.replaceChildren();
  const search = h('input', {type: 'search', class: 'search', placeholder: extras().length ? '名称、用途、标签、尾号' : '名称、网址、尾号、模型', value: query, 'aria-label': '搜索', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false'});
  search.addEventListener('input', () => {
    query = search.value.trim();
    renderBody();
    if (!wide.matches) return;
    if (!visibleRows().some(r => r.dataset.id === selected)) selected = null;
    autoSelect();
  });
  frame.head.replaceChildren(pageTop('全部', h('div', {class: 'search-row'}, h('label', {class: 'search-box'}, icon('search'), search),
    h('button', {class: 'tool glyph filter', 'aria-label': '筛选', title: '筛选', onclick: filterSheet}, icon('filter')))));
}

function renderBody() {
  closeSwipe();
  const top = frame.scroll.scrollTop;
  const page = pushed && pushed.gate ? gatePage() : pushed && pushed.mine ? ownersPage() : pushed || tab === 'all' ? listing() : tab === 'home' ? home() : tab === 'report' ? reportPage() : settingsPage();
  frame.body.replaceChildren(...[page].flat(Infinity).filter(Boolean));
  if (tab === 'home' && !pushed && entries().length) frame.body.querySelector('.front > .top')?.append(overviewStrip());
  frame.scroll.scrollTop = top;
  const f = found();
  const cut = stale ? [h('div', {class: 'banner', role: 'status'}, icon('offline'), h('span', {}, stale), h('button', {class: 'text', onclick: () => load()}, '重试'))] : [];
  frame.foot.replaceChildren(...cut, ...(pushed && pushed.mine ? ownBar() : []), ...(!picking ? [] : [h('div', {class: 'bulk'},
    h('button', {class: 'text', onclick: () => { const all = f.every(x => chosen.has(x.id)); f.forEach(x => all ? chosen.delete(x.id) : chosen.add(x.id)); render(); }}, f.length && f.every(x => chosen.has(x.id)) ? '全不选' : '全选'),
    h('button', {class: 'text', disabled: !chosen.size || busy.has('all'), onclick: bulkTest}, '检查'),
    h('button', {class: 'text', disabled: !chosen.size || busy.has('all'), onclick: tagChosen}, '打标签'),
    h('button', {class: 'text danger', disabled: !chosen.size || busy.has('all'), onclick: removeChosen}, '删除'))]));
}

function render() {
  if (!data) return;
  buildFrame();
  const key = viewKey(), changed = key !== frame.key;
  if (changed) { frame.key = key; renderHead(); }
  frame.root.className = 'frame tab-' + tab + (pushed ? ' pushed' : '') + (picking ? ' picking' : '') + (single() ? ' single' : '');
  renderSide();
  renderTabs();
  renderBar();
  renderBody();
  if (changed) { frame.scroll.scrollTop = scrolls[key] || 0; settleBar(); }
  if (wide.matches) autoSelect();
}

// ---------- detail ----------

const visibleRows = () => frame ? [...frame.body.querySelectorAll('.row')] : [];

function autoSelect() {
  if (!byId(selected)) selected = null;
  if (!selected) { const first = visibleRows()[0]; selected = first ? first.dataset.id : null; }
  highlight();
  renderDetail();
}
function highlight() {
  for (const r of visibleRows()) {
    const main = r.querySelector('.row-main');
    r.dataset.id === selected && wide.matches ? main.setAttribute('aria-current', 'true') : main.removeAttribute('aria-current');
  }
}

function openEntry(id) {
  if (selected !== id) hideSecret();
  selected = id;
  if (wide.matches && !single()) { highlight(); return renderDetail(); }
  openDetail(id);
}

// A secret on screen stays put until its own timer or the owner closes it.
const showing = () => document.querySelector('[data-shown]');
function hideSecret() { const el = showing(); if (el) el.dispatchEvent(new CustomEvent('hide')); }

function renderDetail() {
  if (!frame || !wide.matches) return;
  const x = byId(selected);
  if (x && frame.detail.dataset.id === x.id && frame.detail.querySelector('[data-shown]')) return;
  const keep = frame.detail.dataset.id === selected ? frame.detail.scrollTop : 0;
  frame.detail.dataset.id = x ? x.id : '';
  frame.detail.replaceChildren(...(x ? [h('div', {class: 'detail-bar'}, h('button', {class: 'tool', onclick: () => openForm(x)}, '修改')), ...detailBody(x).flat(Infinity).filter(Boolean)]
    : tab === 'all' && !pushed && filters.cat && filters.cat !== 'ai' && !query && catGlance(filters.cat) || [empty('key', '选一条看看', '上下键切换，⌘C 复制，⌘F 搜索。')]).flat(Infinity).filter(Boolean));
  frame.detail.scrollTop = keep;
}

function openDetail(id, again) {
  const x = byId(id);
  if (!x) return closeDetail();
  if (again && sheet.querySelector('[data-shown]')) return;
  const fresh = sheet.hidden || openId !== id;
  openId = id;
  present(sheet, 'detail', full(x), {left: h('button', {class: 'tool', onclick: closeDetail}, '关闭'), right: h('button', {class: 'tool', onclick: () => openForm(x)}, '修改')}, detailBody(x), closeDetail, fresh);
}

const field = (label, value, ...buttons) => h('div', {class: 'field'}, h('div', {class: 'field-text'}, h('span', {class: 'flabel'}, label), value), buttons);
const small = (label, glyph, run) => h('button', {class: 'mini', 'aria-label': label, title: label, onclick: run}, icon(glyph));

function balanceBlock(x) {
  const b = x.view.balance;
  if (quotaOf(x)) return quotaBlock(x);
  if (!b) return null;
  const has = ['ok', 'stale'].includes(b.state);
  let note = b.note || '';
  // The Mac's note can say nothing was asked while a number is on screen; the number wins.
  note = note.replace('还没有查询额度', '');
  if (has && b.text.startsWith('自报')) note = note.replace('这是中转站自己报的数，不能当准，实测通过才算能用。', '这是中转站自己说的数，没法核实。');
  const raw = nonMoney(x), q = x.quota || {}, part = name => (q.details || []).find(d => d.name === name) || {}, cap = part('这把 Key 的上限还剩'), account = part('账户里剩的充值');
  let lines = b.lines || [];
  if (q.kind === 'spendable' && has && b.unit && known(account.remaining)) {  // two ceilings: every figure is the Mac's own
    const show = n => amountText(b.unit, n);
    lines = [['账户里还剩', show(account.remaining)], ['这把最多能用', known(cap.total) ? show(cap.total) : '没设上限'], known(q.used) ? ['这把已经用了', show(q.used)] : null, known(cap.remaining) ? ['这把的上限还剩', show(cap.remaining)] : null, ['真正能花', show(Math.max(0, b.money))],
      ...lines.filter(([k]) => !/^(账户余额|这把钥匙自己的上限|现在实际能花)/.test(k))].filter(Boolean);
    if (q.limited_by === 'key' && account.remaining > b.money) note = '账户里的钱比这把的上限多，多出来的这把花不到。想多花，去 OpenRouter 把这把的上限调高。' + note.replace('这把 Key 的上限用完了，账户里还有钱。', '');
  }
  if (raw) note = '这家只给了自己的单位，没说合多少钱。' + note;
  if (!lines.length && !note) return null;
  return h('section', {class: 'part'}, secHead(has && lines.length ? '能花多少' : '余额'),
    lines.map(([label, value]) => h('div', {class: 'cell'}, h('span', {class: 'k'}, plain(label)), h('span', {class: 'v'}, value))),
    note ? h('p', {class: 'foot'}, plain(note)) : null);
}

function resultBlock(x) {
  if (running(x)) return h('div', {class: 'result run', role: 'status'}, h('i', {class: 'spin'}), x.probe_now && x.probe_now.state === 'queued' ? '排队中，服务端会接着测' : '正在测…');
  if (problems[x.id]) return h('div', {class: 'result bad', role: 'alert'}, problems[x.id]);
  const done = finished[x.id];
  if (!done) return null;
  const e = x.view.history.find(e => new Date(e.at).getTime() >= done - 5000 && e.title !== '查余额（免费）');
  return h('div', {class: 'result ' + (e && e.ok === false ? 'bad' : 'good'), role: 'status'},
    e ? plain(e.title) + (e.ok === true ? '：通过' : e.ok === false ? '：没通过' : '') + (e.text && e.text !== '通过' ? '，' + plain(e.text) : '') : '测完了');
}

const eventRow = (ok, title, text, extra) => h('div', {class: 'event'}, h('i', {class: 'dot ' + (ok === true ? 's-good' : ok === false ? 's-dead' : 's-untested')}),
  h('div', {}, h('p', {}, title), h('p', {class: 'why'}, text), extra || null));

function historyBlock(x) {
  const list = x.view.history, all = scrolls['hist:' + x.id];
  return h('section', {class: 'part'}, secHead('测过几次'), !list.length ? h('p', {class: 'none'}, '还没测过。') : [
    (all ? list : list.slice(0, 3)).map(e => eventRow(e.ok, plain(e.title) + (e.ok === true ? '：通过' : e.ok === false ? '：没通过' : ''), [when(e.at), e.text === '通过' ? '' : clashing(quotaOf(x)) && /查余额/.test(e.title) && e.ok ? '金额没确认' : plain(e.text)].filter(Boolean).join('，'))),
    list.length > 3 ? h('button', {class: 'more-toggle', 'aria-expanded': String(!!all), onclick: () => { scrolls['hist:' + x.id] = !all; refreshDetail(x.id); }}, h('span', {}, all ? '收起' : '全部 ' + list.length + ' 次'), glyph('next')) : null]);
}

function refreshDetail(id) {
  if (wide.matches) renderDetail();
  if (!sheet.hidden && openId === id) openDetail(id);
}

function detailBody(x) {
  const other = rich() && !isAi(x), use = usageOf(x), v = x.view, b = v.balance, has = b && ['ok', 'stale'].includes(b.state), raw = nonMoney(x);
  const holder = h('div', {class: 'mono'}, '••••••••' + (isKey(x) && x.masked_key ? tail(x) : ''));
  const eye = h('button', {class: 'mini text', onclick: async () => {
    if (holder.dataset.shown) return holder.dispatchEvent(new CustomEvent('hide'));
    try { holder.textContent = await secretOf(x.id); } catch (e) { return toast(e.message, 'bad'); }
    holder.dataset.shown = '1';
    eye.textContent = '隐藏';
    hideTimer = setTimeout(() => holder.dispatchEvent(new CustomEvent('hide')), 30000);
  }}, '显示');
  holder.addEventListener('hide', () => { clearTimeout(hideTimer); delete holder.dataset.shown; holder.textContent = '••••••••'; eye.textContent = '显示'; });
  if (other) return otherDetail(x, holder, eye);
  const copyButton = x.kind === 'account' ? null : h('button', {class: 'btn', onclick: e => copySecret(x, e.currentTarget)}, glyph('copy'), copyName(x));
  const testButton = checkable(x) || payable(x) ? h('button', {class: 'btn soft', disabled: running(x), onclick: () => checkable(x) ? quickTest(x) : testSheet(x.id)},
    icon('bolt'), checkable(x) ? '免费测一下' : '试一下') : null;
  const deeper = checkable(x) && (payable(x) || (isKey(x) && x.testable && ((x.models || []).length || modern)));
  const expires = x.expires_at ? new Date(x.expires_at).toLocaleDateString('zh-CN') : '';
  const own = insights && insights.entries && insights.entries[x.id], good = v.state === 'good';
  const q = quotaOf(x), can = q && q.spendable, said = headline(x) || (x.kind === 'account' && x.quota_view ? SAID.reduce((t, [from, to]) => t.replace(from, to), x.quota_view.headline || '') : ''), big = q ? can && tierOf(x) !== 'free_only' ? UNITS.includes(can.unit) ? figure(can.unit, can.value) : null : null : has && known(b.money) && b.unit ? figure(b.unit, b.money) : null;
  const both = q && !can ? q.parts.filter(p => UNITS.includes(p.unit) && known(p.remaining) && /不同币种/.test((q.warnings || []).join())) : [], checked = q ? q.checked_at : has && b.at;
  const why = q && q.unconfirmed ? '' : !said ? plain(v.why) : plain(v.why).split('，').filter(t => t && t !== stateWord(x) && !said.includes(t)).join('，');
  const free = freeLeft(x), unpaid = tierOf(x) === 'free_only', mood = !unpaid && low(x) || v.state === 'arrears' || (own && !own.self_reported && dry(own)) || use && use.state === 'ok' && !use.stale && spentWindow(use) ? 'short' : good && !relay(x) ? '' : 'plain';
  return [
    pageTop(title(x), [
      use ? usageBig(x) : big ? h('div', {class: 'sums'}, big) : both.length ? h('div', {class: 'sums'}, both.map(p => figure(p.unit, p.remaining))) : unpaid ? free === null ? null : h('p', {class: 'big-word small'}, '今天还能用 ' + free + ' 次') : can || raw ? h('p', {class: 'big-word small'}, can ? measure(can.unit, can.value) : raw) : null,
      h('p', {class: 'said'}, [isLogin(x) ? loginName(x) + ' 账号' : vendorLabel(v.vendor, relay(x)) === title(x) ? '' : vendorLabel(v.vendor, relay(x)), isKey(x) && tail(x) ? '尾号 ' + tail(x) : '', kindWord(x),
        use ? [use.plan, use.windows.length && !use.stale && use.last_success_at ? when(use.last_success_at) + '查的' : ''].filter(Boolean).join('，') : big || can ? (q && q.estimated ? '估算的' : relay(x) ? '没核实' : b && b.state === 'stale' ? '旧数据' : '') + (checked ? (q && q.estimated ? '，' : relay(x) ? '，' : '') + when(checked) + '查的' : '') : !q && b && !has && isKey(x) ? b.text : ''].filter(Boolean).join('，')),
      use ? usageSaid(x) : said ? h('p', {class: 'say'}, both.length ? '两种钱都有，分开算' : said) : null,
      use ? null : h('p', {class: said ? 'said state' : 'say'}, h('i', {class: 'dot s-' + stand(x)}), h('b', {}, stateWord(x)), v.copy ? h('em', {}, '重复') : null, said ? [why, v.at ? when(v.at) : ''].filter(Boolean).map(t => '，' + t).join('') : null, said && v.flagship ? h('span', {class: 'mono'}, ' ' + v.flagship) : null),
      use || said ? null : h('p', {class: 'said'}, [why, v.at ? when(v.at) : ''].filter(Boolean).join('，'), v.flagship ? h('span', {class: 'mono'}, ' ' + v.flagship) : null),
      v.small && !v.flagship ? h('p', {class: 'said'}, '只有便宜的模型 ' + v.small + ' 能用，好一点的模型还没确认。') : null,
      x.check && x.check.paused ? h('p', {class: 'said'}, '没通过就停掉自动测；弄好以后再测一次，通过了会恢复。') : null,
      x.kind === 'token' && x.service !== 'cloudflare_global' && x.check && x.check.state !== 'manual' && !x.check.paused ? h('p', {class: 'said'}, '通过的每天自动测一次，不花钱。') : null,
      copyButton || testButton ? h('div', {class: 'actions'}, copyButton, testButton) : null,
      resultBlock(x)], {lead: mark(x), cls: mood}),
    h('div', {class: 'page-in'},
      sourcePart(x),
      meterPart(x),
      use ? usagePart(x) : balanceBlock(x),
      q && relay(x) && x.testable ? checkup(x) : deeper ? h('section', {class: 'part tight'}, h('button', {class: 'line act', onclick: () => testSheet(x.id)}, icon('spark'), h('span', {class: 'line-text'}, h('b', {}, '更多检查'), h('small', {}, modern ? '快不快、会不会看图和用工具' : relay(x) ? '快不快、型号真不真' : '快不快、通不通')), h('span', {class: 'price'}, '花一点钱'), glyph('next'))) : null,
      q && !relay(x) ? modelsBlock(x) : null,
      own && !clashing(q) ? [own, ...(own.wallets || []).filter(w => w.currency !== own.currency)].filter(t => t.currency && (pointsOf(t).length || t.conflict)).map(t => trendBlock(t, x.id + t.currency, !!x.quota && x.quota.limited_by === 'key')) : null,
      h('section', {class: 'part' + (aiOf(x) ? ' keep' : '')}, secHead('存的内容'),
        x.kind === 'account' ? null : field(secretName(x), holder, eye),
        title(x) !== x.label ? field('你存的名称', h('div', {}, x.label)) : null,
        x.username ? field(x.service === 'aws' ? 'Access Key ID' : '账号', h('div', {}, x.username), small('复制账号', 'copy', () => copyPlain(x.username))) : null,
        x.base_url ? field(isKey(x) ? '接口地址' : '网址', h('div', {}, x.base_url), small('复制网址', 'copy', () => copyPlain(x.base_url))) : null,
        x.note && x.kind !== 'note' ? field('备注', h('div', {}, x.note)) : null,
        x.tags && x.tags.length ? field('标签', h('div', {class: 'tags'}, x.tags.map(t => h('span', {class: 'tag'}, t)))) : null,
        expires ? field('到期', h('div', {}, expires)) : null,
        x.models && x.models.length ? h('button', {class: 'cell more', onclick: () => modern && isKey(x) && x.testable ? labSheet(x.id) : modelList(x)}, h('span', {class: 'k'}, '它列出的模型'), h('span', {class: 'v'}, x.models.length + ' 个'), glyph('next')) : null, guardPart(x)),
      ['account', 'password', 'note'].includes(x.kind) ? null : historyBlock(x),
      h('button', {class: 'remove', onclick: () => remove(x)}, '删除这一条')),
  ];
}

function modelList(x) {
  present(modal, 'models', '它列出的模型', {left: h('button', {class: 'tool', onclick: closeModal}, '关闭')},
    [h('p', {class: 'foot'}, '这是对方给的名单，列出来不等于都能用。'), x.models.map(m => h('div', {class: 'cell'}, h('span', {class: 'k mono'}, m)))], closeModal, true);
}

async function remove(x) {
  if (!await ask({title: '删掉“' + full(x) + '”？', message: '删了就找不回来了。', ok: '删除', danger: true})) return;
  try { await act('/v2/items/' + x.id + '/delete', {confirm: x.id}); } catch (e) { return toast(e.message, 'bad'); }
  if (selected === x.id) selected = null;
  closeDetail();
  toast('已删除', 'good');
  load(true);
}

// ---------- sheets, questions, menus ----------

// A sheet that slides up (centred on the Mac). Redrawing keeps its scroll; pulling it down closes it.
function present(root, view, title, {left, right}, content, close, fresh) {
  const old = root.querySelector('.panel-body');
  const top = old && !fresh ? old.scrollTop : 0;
  const body = h('div', {class: 'panel-body'}, content);
  const panel = h('div', {class: 'panel' + (fresh ? ' enter' : ''), role: 'dialog', 'aria-modal': 'true', 'aria-label': title, tabindex: '-1'},
    h('div', {class: 'grab', 'aria-hidden': 'true'}),
    h('div', {class: 'panel-bar'}, h('div', {class: 'left'}, left), h('strong', {}, view === 'detail' ? '' : title), h('div', {class: 'right'}, right)),
    body);
  if (fresh) setTimeout(() => panel.classList.remove('enter'), 300);
  root.dataset.view = view;
  root.hidden = false;
  root.close = close;
  root.replaceChildren(panel);
  body.scrollTop = top;
  dragDown(panel, body, close);
  swipeBack(panel, () => true, close);
  if (fresh) { remember(); panel.focus({preventScroll: true}); }
}

function dismiss(root) { root.hidden = true; root.replaceChildren(); root.dataset.view = ''; }
function closeDetail() { hideSecret(); dismiss(sheet); openId = null; }
function closeModal() { dismiss(modal); }
function closeAll() { closeDialog(); closeModal(); closeDetail(); }

let answer = null;
function closeDialog(value) {
  dismiss(dialog);
  dialog.className = '';
  const done = answer; answer = null;
  if (done) done(value === undefined ? null : value);
}

// Our own question box: the browser's confirm() looks like a web page and the Mac window has none.
function ask({title, message, ok, no, danger, careful, input}) {
  closeDialog();
  return new Promise(resolve => {
    answer = resolve;
    const box = input ? h('input', {type: 'text', 'aria-label': title, maxlength: '30', placeholder: input, autocomplete: 'off'}) : null;
    const yes = () => closeDialog(box ? box.value : true);
    if (box) box.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.isComposing) yes(); });
    dialog.className = 'alert';
    dialog.hidden = false;
    dialog.replaceChildren(h('div', {class: 'alert-box', role: 'alertdialog', 'aria-modal': 'true', 'aria-label': title},
      h('div', {class: 'alert-text'}, h('h3', {}, title), message ? h('p', {}, message) : null, box),
      h('div', {class: 'alert-buttons'}, h('button', {class: 'no', onclick: () => closeDialog(null)}, no || '取消'),
        h('button', {class: 'yes' + (danger ? ' danger' : ''), onclick: yes}, ok || '好'))));
    (box || dialog.querySelector(danger || careful ? '.no' : '.yes')).focus();
  });
}

function menu(title, list, point) {
  closeDialog();
  const box = h('div', {class: 'menu', role: 'menu', 'aria-label': title},
    h('p', {class: 'menu-title'}, title),
    list.map(m => h('button', {role: 'menuitem', class: m.danger ? 'danger' : '', onclick: () => { closeDialog(); m.run(); }}, h('span', {}, m.label), icon(m.icon))));
  dialog.className = point && wide.matches ? 'pop' : 'actionsheet';
  dialog.hidden = false;
  dialog.replaceChildren(box);
  if (point && wide.matches) {
    box.style.left = Math.min(point.x, window.innerWidth - box.offsetWidth - 8) + 'px';
    box.style.top = Math.min(point.y, window.innerHeight - box.offsetHeight - 8) + 'px';
  }
}

for (const root of [sheet, modal, dialog]) root.addEventListener('click', e => {
  if (e.target !== root) return;
  if (root === dialog) closeDialog();
  else if (root.dataset.view !== 'form') root.close();
});

function filterSheet() {
  const choice = (label, on, set) => h('button', {class: 'cell', 'aria-pressed': String(on), onclick: () => { set(); render(); filterSheet(); }},
    h('span', {class: 'k'}, label), on ? glyph('check') : null);
  const tags = tagsWorth(), tagBox = (name, list) => list.length ? groupBox(name, '', list.map(t => choice(t, filters.tag === t, () => { filters.tag = filters.tag === t ? '' : t; }))) : null;
  present(modal, 'filter', '筛选', {
    left: h('button', {class: 'tool', onclick: () => { Object.assign(filters, {type: 'all', cat: '', state: '', tag: '', maker: '', flag: false}); render(); filterSheet(); }}, '清除'),
    right: h('button', {class: 'tool strong', onclick: closeModal}, '完成')}, [
    rich() ? groupBox('大类', '', [choice('全部', !filters.cat, () => { filters.cat = ''; }), CATS.filter(c => catCount(c[0])).map(c => choice(c[1], filters.cat === c[0], () => { filters.cat = c[0]; if (c[0] !== 'ai') Object.assign(filters, {state: '', flag: false, maker: ''}); }))])
      : groupBox('类型', '', [['all', '全部'], ['AI Key', 'AI Key'], ['账号密码', '账号密码'], ['令牌', '令牌'], ['备注', '备注']].map(([k, n]) => choice(n, filters.type === k, () => { filters.type = k; }))),
    rich() && filters.cat && filters.cat !== 'ai' ? null : groupBox(extras().length ? 'AI 钥匙的情况' : '情况', '', [choice('不限', !filters.state && !filters.flag, () => { filters.state = ''; filters.flag = false; }),
      flagged() ? choice('最好的模型能用', filters.flag, () => { filters.flag = !filters.flag; filters.state = ''; }) : null,
      BUCKETS.filter(bucketCount).map(b => choice(b[1], filters.state === b[0], () => { filters.state = filters.state === b[0] ? '' : b[0]; filters.flag = false; }))]),
    tagBox('标签', tags.own), tagBox('当初从哪收来的', tags.from),
    rich() && filters.cat && filters.cat !== 'ai' ? null : groupBox(extras().length ? 'AI 厂商' : '厂商', '', data.summary.vendors.filter(g => core().some(x => x.view.vendor === g.name)).map(g => choice(vendorLabel(g.name, g.name.includes('.')), filters.maker === g.name, () => { filters.maker = filters.maker === g.name ? '' : g.name; }))),
  ], closeModal, modal.dataset.view !== 'filter');
}

// ---------- loading ----------

// Reading the local overview is not a paid probe or a provider quota check.
let overviewAt = '', overviewSequence = 0;
function overviewStrip() {
  const label = stale ? '上次同步 ' : '服务端同步 · ';
  const button = h('button', {class: 'text', 'aria-label': '同步概览，不发起平台测试', onclick: async () => {
    button.disabled = true;
    button.textContent = '同步中…';
    try { await load(true); }
    finally { button.disabled = false; button.textContent = '同步概览'; }
  }}, '同步概览');
  const strip = h('div', {class: 'overview-sync', title: '只读取服务端概览，各平台查询时间见详情'},
    h('small', {}, label + (when(overviewAt) || '待确认')), button);
  Object.assign(strip.style, {display:'flex', alignItems:'center', justifyContent:'space-between', gap:'8px', fontSize:'14px'});
  button.style.color = 'var(--acc)';
  return strip;
}
async function load(quiet) {
  const request = ++overviewSequence;
  try {
    const next = await call('/api/overview');
    if (request !== overviewSequence) return;
    data = next;
    overviewAt = new Date().toISOString();
    if (pushed && pushed.usage) refreshUsage(pushed);
    settleShared();
    stale = '';
    loadInsights(); loadGate();
  } catch (e) {
    if (request !== overviewSequence) return;
    if (!data) { if (!document.querySelector('.login')) showOffline(e); return; }
    const reason = e.offline ? '无法连接服务端，请检查内网或 Tailscale。' : e.status === 403 ? (e.code === 'invalid_origin' ? '页面来源不符，请从原入口重新打开。' : e.code === 'invalid_host' ? '访问地址不符，请核对内网网址。' : '当前设备没有查看权限，请核对配对状态。') : e.status ? '概览同步失败（' + e.status + '）。' : e.message;
    stale = reason + ' 当前显示上次同步的内容。';
    if (!quiet) toast(e.message, 'bad');
    if (frame) renderBody();
    return;
  }
  // Do not move things under a finger that is in the middle of a gesture.
  if (!document.querySelector('.swiping')) render();
  if (openId && !sheet.hidden) openDetail(openId, true);
  clearTimeout(pollTimer);
  const waiting = data.probe_batch || data.items.some(x => x.probe_now && x.probe_now.state);
  if (waiting || data.agy_busy || data.agy_enabled || data.google_usage?.length)
    pollTimer = setTimeout(() => load(true), waiting || data.agy_busy ? 5000 : 300000);
}

// Extra and optional: an older Mac service answers 404 and the page simply has no charts.
async function loadInsights() {
  let next = null;
  try { next = await call('/v5/insights'); modern = true; } catch (e) { if (e.status === 404) modern = false; else if (asked) return; }
  if (!data || (asked && JSON.stringify(next) === JSON.stringify(insights))) return;
  asked = true;
  insights = next;
  if (!document.querySelector('.swiping')) render();
  if (openId && !sheet.hidden) openDetail(openId, true);
}

// ---------- testing ----------

const redraw = () => { if (data) render(); if (openId && !sheet.hidden) openDetail(openId, true); };

async function guarded(key, work) {
  if (busy.has(key)) return;
  busy.add(key);
  redraw();
  try { await work(); } catch (e) { toast(e.message, 'bad'); }
  busy.delete(key);
  await load(true);
}

// One entry's test: what happened is shown where the entry is, and said once.
async function runOne(x, work, announce) {
  delete problems[x.id]; delete finished[x.id];
  const started = Date.now();
  let failed = '';
  await guarded('one:' + x.id, async () => {
    try { await work(); finished[x.id] = started; } catch (e) { problems[x.id] = failed = e.message; }
  });
  const now = byId(x.id);
  if (failed) toast(failed, 'bad');
  else if (now && now.probe_now && now.probe_now.state) toast('已排队，服务端会接着测');
  else if (announce && now) toast(full(now) + '：' + (usageOf(now) ? stateWord(now) : WORD[now.view.state]), now.view.state === 'good' ? 'good' : '');
}

function choiceRow(title, sub, price, run, disabled) {
  return h('button', {class: 'line', disabled, onclick: run}, h('span', {class: 'line-text'}, h('b', {}, title), h('small', {}, sub)),
    price ? h('span', {class: 'price' + (price === '免费' ? ' free' : '')}, price) : null, glyph('next'));
}

// The one way in to testing an entry: pick what to test; anything that costs asks first.
function testSheet(id) {
  const x = byId(id);
  if (!x) return;
  const paid = async (title, work, sends) => {
    closeModal();
    if (await ask({title, message: paidWords(sends || 1), ok: '花钱测'})) runOne(x, work);
  };
  const models = x.models || [], plan = x.stability_plan || [];
  const pickModel = (title, list, start) => {
    const key = x.id + title;
    let chosenModel = list.includes(picks[key]) ? picks[key] : list[0];
    const rows = h('div', {class: 'group'});
    const draw = q => rows.replaceChildren(...list.filter(m => m.toLowerCase().includes(q)).slice(0, 200).map(m => h('button', {class: 'cell', 'aria-pressed': String(m === chosenModel), onclick: () => { chosenModel = picks[key] = m; draw(q); }},
      h('span', {class: 'k mono'}, m), m === chosenModel ? glyph('check') : null)));
    const search = list.length > 8 ? h('input', {type: 'search', class: 'field-input', placeholder: '找型号', 'aria-label': '找型号', autocapitalize: 'none', spellcheck: 'false'}) : null;
    if (search) search.addEventListener('input', () => draw(search.value.trim().toLowerCase()));
    draw('');
    present(modal, 'pick', title, {left: h('button', {class: 'tool back', onclick: () => testSheet(id)}, icon('back'), '返回'),
      right: h('button', {class: 'tool strong', onclick: () => start(chosenModel)}, '开始')}, [h('p', {class: 'foot'}, '选一个型号，再点右上角“开始”。'), search, rows], closeModal, true);
  };
  const list = [];
  if (checkable(x)) list.push(choiceRow(isKey(x) ? '看钥匙对不对、还剩多少钱' : '查令牌', isKey(x) ? '不发对话，不花钱' : '问官方这是谁的令牌', '免费', () => { closeModal(); runOne(x, () => freeTest(x)); }));
  if (payable(x)) list.push(choiceRow('用最好的模型试一下', '发一句话，看最好的模型能不能用', '花一点', () => paid('用最好的模型发一句话试试？', () => pay('/v2/items/' + id + '/update', {probe: true}))));
  if (isKey(x) && x.testable && models.length) {
    list.push(choiceRow('试快慢', '看通不通、要等几秒', '花一点', () => pickModel('试快慢', models.slice(0, 200), m => paid('试快慢 ' + m + '？', () => pay('/v2/items/' + id + '/test', {model: m, prompt: '1+1=? 只回答数字', max_tokens: 24})))));
    if (modern) list.push(choiceRow('逐个模型测', '能不能用、快不快、会不会看图和用工具', '花一点', () => labSheet(id)));
    if (x.is_relay) list.push(choiceRow('型号是不是真的', '中转站给的是不是它说的那个模型', '最多 2 次', () => pickModel('型号是不是真的', models.slice(0, 200), m => paid('查型号真假 ' + m + '？', () => pay('/v2/items/' + id + '/check', {what: ['fingerprint'], model: m}), SENDS.fingerprint))));
    if (x.is_relay && plan.length) list.push(choiceRow('稳不稳', '连发几次，看会不会断', '最多 5 次', () => pickModel('稳不稳', plan, m => paid('试稳不稳 ' + m + '？', () => pay('/v2/items/' + id + '/check', {what: ['stability'], model: m}), SENDS.stability))));
  }
  present(modal, 'test', '检查', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [
    h('p', {class: 'foot'}, full(x)),
    groupBox('', '', list),
    isKey(x) && !payable(x) && x.probe_now && x.probe_now.why ? h('p', {class: 'foot'}, '最好模型的试用现在做不了：' + plain(x.probe_now.why)) : null,
  ], closeModal, modal.dataset.view !== 'test' && modal.dataset.view !== 'pick');
}

// Testing many at once.
function testMenu() {
  const paid = unreadable(), waiting = unproven();
  present(modal, 'testall', '检查', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, groupBox('', '', [
    choiceRow('全部测一次', '查钥匙、余额和令牌，不花钱', '免费', () => { closeModal(); testAll(); }),
    paid.length ? choiceRow('查不到余额的 ' + paid.length + ' 把', '用最好的模型各发一句话', '花一点', () => { closeModal(); testPaid(paid); }, !!data.probe_batch) : null,
    waiting.length ? choiceRow('没试过的中转站 ' + waiting.length + ' 把', '用它家最好的模型各发一句话', '花一点', () => { closeModal(); testStations(waiting); }) : null,
  ]), closeModal, true);
}

function testAll() {
  guarded('all', async () => {
    await act('/v2/verify', {});
    for (const x of entries()) if (!isKey(x) && freely(x)) await freeTest(x).catch(e => toast(e.message, 'bad'));
    toast('令牌测完了；AI Key 的结果一两分钟内陆续更新', 'good');
    for (const wait of [15000, 45000, 100000]) setTimeout(() => load(true), wait);
  });
}

function bulkTest() {
  const list = entries().filter(x => chosen.has(x.id));
  const free = list.filter(freely).length, paid = list.filter(payable).length;
  present(modal, 'bulktest', '检查', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, groupBox('', '', [
    choiceRow('免费测', free ? free + ' 条能这样测' : '选中的这些没法免费测', '免费', () => { closeModal(); testChosen(false); }, !free),
    choiceRow('用最好的模型试一下', paid ? paid + ' 把能这样试' : '选中的这些没法这样试', '花一点', () => { closeModal(); testChosen(true); }, !paid),
  ]), closeModal, true);
}

const endPicking = () => { picking = false; chosen.clear(); };

// One after another, and the page says how many went through: the Mac's own limits decide the rest.
async function testChosen(paid) {
  const list = entries().filter(x => chosen.has(x.id) && (paid ? payable(x) : freely(x)));
  if (!list.length) return toast('选中的这些没法这样测');
  if (paid && !await ask({title: '给这 ' + list.length + ' 把各发一次很小的请求？', message: '可能花一点点钱。', ok: '花钱测'})) return;
  guarded('all', async () => {
    let done = 0, last = '';
    for (const x of list) {
      try { await (paid ? pay('/v2/items/' + x.id + '/update', {probe: true}) : freeTest(x)); done++; } catch (e) { last = e.message; }
      toast('正在测 ' + done + ' / ' + list.length);
    }
    endPicking();
    toast((paid ? '已排队 ' : '测完 ') + done + ' 条' + (done < list.length ? '，' + (list.length - done) + ' 条没测：' + last : ''), done < list.length ? 'bad' : 'good');
  });
}

async function tagChosen() {
  const tag = String(await ask({title: '给选中的 ' + chosen.size + ' 条打标签', input: '比如子账号名', ok: '打上'}) || '').trim().slice(0, 30);
  if (!tag) return;
  const list = entries().filter(x => chosen.has(x.id) && !(x.tags || []).includes(tag));
  guarded('all', async () => {
    let done = 0, last = '';
    for (const x of list) {
      try { await act('/v2/items/' + x.id + '/update', {tags: [...(x.tags || []), tag]}); done++; } catch (e) { last = e.message; }
    }
    endPicking();
    toast('已打标签 ' + done + ' 条' + (done < list.length ? '，' + (list.length - done) + ' 条没打上：' + last : ''), done < list.length ? 'bad' : 'good');
  });
}

async function removeChosen() {
  const list = entries().filter(x => chosen.has(x.id));
  const names = list.slice(0, 5).map(full).join('、') + (list.length > 5 ? ' 等' : '');
  if (!await ask({title: '删掉选中的 ' + list.length + ' 条？', message: names, ok: '删除', danger: true})) return;
  if (!await ask({title: '再确认一次', message: '删了就找不回来了。确定删掉这 ' + list.length + ' 条？', ok: '全部删掉', danger: true})) return;
  guarded('all', async () => {
    let done = 0, last = '';
    for (const x of list) {
      try { await act('/v2/items/' + x.id + '/delete', {confirm: x.id}); done++; } catch (e) { last = e.message; }
    }
    endPicking();
    toast('已删除 ' + done + ' 条' + (done < list.length ? '，' + (list.length - done) + ' 条没删掉：' + last : ''), done < list.length ? 'bad' : 'good');
  });
}

async function testStations(list) {
  if (!await ask({title: '给这 ' + list.length + ' 把中转站各发一次很短的请求？', message: '用它家最好的模型，会花一点点钱。', ok: '花钱测'})) return;
  guarded('all', async () => {
    let done = 0, last = '';
    for (const x of list) {
      try { await pay('/v2/items/' + x.id + '/update', {probe: true}); done++; } catch (e) { last = e.message; }
    }
    toast('已排队 ' + done + ' 把' + (done < list.length ? '，' + (list.length - done) + ' 把没排上：' + last : '，服务端会接着测'), done < list.length ? 'bad' : 'good');
  });
}

async function testPaid(list) {
  if (!await ask({title: '给这 ' + list.length + ' 把各发一次很小的请求？', message: '可能花一点点钱。', ok: '花钱测'})) return;
  guarded('all', () => pay('/v2/items/' + list[0].id + '/update', {probe_all: true}));
}

// ---------- one model at a time (/v5/model-tests); only when the Mac offers it ----------

const lab = {};  // entry id -> what can be tested and what was, as the Mac keeps it
const LAB = {availability: ['能不能用', '发一句话，看有没有回话'], stream: ['第一个字多快出来', '看它是不是一个字一个字地回'], tools: ['会不会用工具', '让它照要求调用一次'],
  vision: ['看不看得懂图', '给一张纯色小图，问它什么颜色'], context: ['长文记不记得住', '先给一段长文，再问开头写了什么']};
const LAB_WHY = {not_verified: '回话了，但没照要求做', wrong_answer: '答错了', not_streamed: '不是一个字一个字回的', model_mismatch: '回话的不是这个模型', http_error: '对方拒绝了', timeout: '等太久没回', network: '没连上'};
const seconds = ms => (ms / 1000).toFixed(1) + ' 秒';
const labSaid = r => !r.ok ? '没通过，' + (LAB_WHY[r.cause] || '对方没说清原因') : ['通过', r.first_ms ? '第一个字 ' + seconds(r.first_ms) : r.total_ms ? '用了 ' + seconds(r.total_ms) : '', r.tokens_per_second ? '每秒约 ' + Math.round(r.tokens_per_second) + ' 个字' : ''].filter(Boolean).join('，');
const labRuns = (id, model, what) => lab[id].history.filter(r => r.model === model && (!what || r.what === what));

async function loadLab(id) {
  const now = seal(byId(id));
  if (lab[id] && lab[id].seal === now) return true;
  present(modal, 'lab', '逐个模型测', {left: h('button', {class: 'tool', onclick: closeModal}, '关闭')}, h('p', {class: 'none'}, h('i', {class: 'spin'}), ' 正在读…'), closeModal, true);
  try { lab[id] = {...await call('/v5/model-tests/' + id), seal: now}; } catch (e) { if (modal.dataset.view === 'lab') closeModal(); toast(e.message, 'bad'); return false; }
  return modal.dataset.view === 'lab';
}
const openModel = async (id, model) => { if (await loadLab(id)) labModel(id, model); };

async function labSheet(id, again, said) {
  const x = byId(id), back = {left: h('button', {class: 'tool back', onclick: () => testSheet(id)}, icon('back'), '返回')};
  if (!x || !await loadLab(id)) return;
  const version = seal(x), box = lab[id], list = box.models || (x.models || []).map(model => ({model, testable: true})), rows = h('div', {}), q = quotaOf(x), viewed = m => (q && (q.models || []).find(o => o.model === m)) || {};
  const draw = q => rows.replaceChildren(...list.filter(m => m.model.toLowerCase().includes(q)).slice(0, 200).map(m => {
    const last = labRuns(id, m.model).pop(), reads = m.declared_context ? '它自己说一次最多读 ' + (m.declared_context >= 10000 ? Math.round(m.declared_context / 1000) + 'K' : m.declared_context) : '';
    return h('button', {class: 'line', disabled: !m.testable, onclick: () => labModel(id, m.model)},
      h('span', {class: 'line-text'}, h('b', {class: 'mono'}, m.model), h('small', {}, !m.testable ? '不是聊天模型，这里测不了' : [last ? LAB[last.what][0] + '：' + labSaid(last) : modelFacts(viewed(m.model)).join('，') || '没单独测过', reads].filter(Boolean).join('。'))), m.testable ? glyph('next') : null);
  }));
  const search = list.length > 8 ? h('input', {type: 'search', class: 'field-input', placeholder: '找模型', 'aria-label': '找模型', autocapitalize: 'none', spellcheck: 'false'}) : null;
  if (search) search.addEventListener('input', () => draw(search.value.trim().toLowerCase()));
  draw('');
  const refresh = h('button', {class: 'line act', onclick: async () => {
    refresh.disabled = true;
    try {
      const out = await sealed('/v5/model-tests/' + id, version, {what: 'models'});
      if (out.ok) box.models = out.models;
      toast(!out.ok ? '这次没拿到，过会儿再试' : out.partial ? '没拿全，先看这些' : '共 ' + out.models.length + ' 个模型', out.ok ? 'good' : 'bad');
    } catch (e) {
      if (e.stale) { if (await reread(id) && modal.dataset.view === 'lab') labSheet(id, true, STALE); return; }
      toast(e.message, 'bad');
    }
    if (modal.dataset.view === 'lab') labSheet(id, true);
  }}, icon('refresh'), h('span', {class: 'line-text'}, h('b', {}, '重新问一次有哪些模型')), h('span', {class: 'price free'}, '免费'));
  present(modal, 'lab', '逐个模型测', back, [
    said ? h('p', {class: 'problem', role: 'alert'}, said) : null, whose(x), refresh, search, list.length ? rows : h('p', {class: 'none'}, '还没有模型名单，点上面问一次。'),
    h('p', {class: 'foot'}, '名单是对方给的，列出来不等于能用。每测一项花一点钱，全部钥匙一天最多 ' + box.limits.daily + ' 次，同一把最多 ' + box.limits.per_key_daily + ' 次。')], closeModal, !again);
}

function labModel(id, model, going, said) {
  const box = lab[id], x = byId(id), version = seal(x), q = x && quotaOf(x), seen = (q && (q.models || []).find(m => m.model === model)) || {};
  // A relay's own two: they go through the older way in and are kept with the key.
  const more = !q || !relay(x) ? [] : [(x.stability_plan || []).includes(model) ? ['stability', '稳不稳', '连发几次，看会不会断', seen.stability && known(seen.stability.sent) ? seen.stability.sent + ' 次成了 ' + seen.stability.ok + ' 次' + (seen.stability.breaks ? '，断了 ' + seen.stability.breaks + ' 次' : '') : '', !seen.stability ? null : seen.stability.success_rate >= .8] : null,
    ['fingerprint', '型号是不是真的', '看它像不像自己说的那个模型', seen.fingerprint ? seen.fingerprint.label + '，' + plain(seen.fingerprint.reason).replace('；', '，') : '', !seen.fingerprint ? null : seen.fingerprint.label === '像' ? true : seen.fingerprint.label === '不像' ? false : null]].filter(Boolean);
  const check = async (what, name) => {
    if (going || !await ask({title: name + '？', message: '对 ' + model + ' ' + paidWords(SENDS[what]), ok: '花钱测'})) return;
    labModel(id, model, what);
    try { await pay('/v2/items/' + id + '/check', {what: [what], model}); } catch (e) { toast(e.message, 'bad'); }
    await load(true);
    if (modal.dataset.view === 'labmodel') labModel(id, model);
  };
  const run = async what => {
    if (going || !await ask({title: LAB[what][0] + '？', message: '给 ' + model + ' ' + paidWords(1), ok: '花钱测'})) return;
    labModel(id, model, what);
    try { box.history.push(await sealed('/v5/model-tests/' + id, version, {what, model, confirm_paid: true})); } catch (e) {
      if (e.stale) {
        const now = await reread(id);
        if (!now || modal.dataset.view !== 'labmodel' || !await loadLab(id)) return;
        return (now.models || []).includes(model) ? labModel(id, model, null, STALE) : labSheet(id, true, STALE);
      }
      toast(e.message, 'bad');
    }
    if (modal.dataset.view === 'labmodel') labModel(id, model);
    load(true);
  };
  present(modal, 'labmodel', '测这个模型', {left: h('button', {class: 'tool back', onclick: () => labSheet(id, true)}, icon('back'), '返回')}, [
    said ? h('p', {class: 'problem', role: 'alert'}, said) : null, h('h2', {class: 'model-name mono'}, model), whose(x),
    box.tests.filter(t => t.paid && LAB[t.what]).map(({what}) => {
      const runs = labRuns(id, model, what), last = runs[runs.length - 1], before = runs.slice(-4, -1).reverse();
      return h('button', {class: 'line', disabled: !!going, onclick: () => run(what)}, h('i', {class: 'dot ' + (!last ? 's-untested' : last.ok ? 's-good' : 's-dead')}),
        h('span', {class: 'line-text'}, h('b', {}, LAB[what][0]), h('small', {}, going === what ? '正在测…' : last ? labSaid(last) + '，' + when(last.at) : LAB[what][1]),
          before.length ? h('small', {}, '前几次：' + before.map(r => r.ok ? r.first_ms || r.total_ms ? seconds(r.first_ms || r.total_ms) : '通过' : '没通过').join('、')) : null),
        going === what ? h('i', {class: 'spin'}) : h('span', {class: 'price'}, '花一点'));
    }), more.map(([what, name, about, result, fine]) => h('button', {class: 'line', disabled: !!going, onclick: () => check(what, name)}, h('i', {class: 'dot ' + (fine === true ? 's-good' : fine === false ? 's-dead' : result ? 's-limited' : 's-untested')}),
      h('span', {class: 'line-text'}, h('b', {}, name), h('small', {}, going === what ? '正在测…' : result || about)), going === what ? h('i', {class: 'spin'}) : h('span', {class: 'price'}, '最多 ' + SENDS[what] + ' 次'))),
    q && relay(x) ? h('button', {class: 'line', disabled: !!going, onclick: () => auditSheet(id, model)}, h('i', {class: 'dot s-untested'}), h('span', {class: 'line-text'}, h('b', {}, '有没有多扣钱'), h('small', {}, '发一次短请求，看扣的钱对不对')), h('span', {class: 'price'}, '最多 1 次')) : null,
    h('p', {class: 'foot'}, '每次都会先问你。这些都是很短的测试，通过不代表样样都行。')], closeModal, modal.dataset.view !== 'labmodel' && modal.dataset.view !== 'lab');
}

// ---------- copy, export, print ----------

async function secretOf(id, action = 'show') { return (await call('/api/reveal', {id, action})).api_key; }

// Safari only lets a page write the clipboard inside the tap itself, so the clipboard is handed a promise.
async function copyText(promise, done, button, hint) {
  try {
    if (window.ClipboardItem && navigator.clipboard && navigator.clipboard.write) {
      await navigator.clipboard.write([new ClipboardItem({'text/plain': promise.then(t => new Blob([t], {type: 'text/plain'}))})]);
    } else {
      await navigator.clipboard.writeText(await promise);
    }
    toast(done, 'good');
    if (button && button.isConnected) {
      const before = [...button.childNodes];
      button.classList.add('copied');
      button.replaceChildren(glyph('check'), button.classList.contains('copy') ? '' : '已复制');
      setTimeout(() => { button.classList.remove('copied'); button.replaceChildren(...before); }, 2500);
    }
    return true;
  } catch (e) {
    try { await promise; } catch (why) { toast(why.message, 'bad'); return; }
    toast(hint || '浏览器不让复制，请点“显示”后长按复制', 'bad');
  }
}
function copySecret(x, button) {
  if (button && button.classList.contains('copied')) return;
  if (x.kind === 'account') return toast('这条只记了名字，没有密钥');
  const now = usageOf(x) ? null : amount(x);
  return copyText(secretOf(x.id, 'copy'), '已复制 ' + full(x).replace(' · ', ' ') + (now ? '，' + (relay(x) ? '它自己报 ' : '剩 ') + now.text : ''), button);
}
const copyPlain = text => copyText(Promise.resolve(text), '已复制');

// A list for a spreadsheet: names, states and balances only, never a key or a password.
function exportList() {
  const more = rich();
  const cell = v => { let t = String(v || ''); if (/^[=+\-@\t]/.test(t)) t = "'" + t; return '"' + t.replace(/"/g, '""') + '"'; };
  const head = ['名称', '尾号', '厂商', '类型', '情况', '原因', '额度结论', '余额', '检查时间', '地址', '标签', ...(more ? ['用途', '等级', '到期'] : [])];
  const lines = entries().map(x => [x.label, isKey(x) ? tail(x) : '', x.view.vendor, usageOf(x) || barred(x) ? x.view.word : more && !isAi(x) ? kindOf(x).name : TYPES[x.kind], more && !isAi(x) ? (trouble(x) || {say: (x.check || {}).state === 'ok' ? '能用' : ''}).say : WORD[x.view.state], plain(x.view.why), headline(x), x.view.balance ? x.view.balance.text : '',
    x.view.at ? when(x.view.at) : '', x.base_url, (x.tags || []).join(' '), ...(more ? [x.purpose, plan(x).tier, dueOf(x) ? dateText(dueOf(x).at) : ''] : [])].map(cell).join(','));
  const url = URL.createObjectURL(new Blob(['\ufeff' + [head.map(cell).join(','), ...lines].join('\r\n')], {type: 'text/csv'}));
  const link = h('a', {href: url, download: '钥匙库清单-' + new Date().toISOString().slice(0, 10) + '.csv'});
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

const printReport = () => shell ? shell.postMessage({do: 'print'}) : window.print();

// ---------- putting things in: paste anything, see what was recognised, then save ----------
// The Mac does the recognising when it offers to (POST /v5/intake). An older one does not: then the page reads the plain
// cases itself and saves them one by one the ordinary way. Either way nothing is saved before the owner has seen the list.

const KEY = /(?:sk-|sk_|fm_|AIza|xai-|gsk_|nvapi-|pplx-)[A-Za-z0-9_\-]{16,}/g;
const TOKEN = /(?:ghp_|github_pat_|glpat-|hf_)[A-Za-z0-9_-]{16,}/g;
const LINK = /https?:\/\/[A-Za-z0-9.\-]+(?::\d+)?(?:\/[A-Za-z0-9._~\/\-]*)?/g;
const USER = /(?:用户名|账户|帐号|账号|邮箱|\buser(?:name)?|\bemail|\blogin)\s*[:：=]\s*(\S+)[ \t]*$/im;
const PASS = /(?:密码|口令|\bpassword|\bpasswd|\bpwd)[ \t]*[:：=] ?(\S+)$/im;
const NOTE = /^\s*(?:备注|说明|note)\s*[:：=]\s*(.+)$/i;
const HOSTS = [['api.anthropic.com', 'Anthropic'], ['api.openai.com', 'OpenAI'], ['openrouter.ai', 'OpenRouter'], ['api.deepseek.com', 'DeepSeek'], ['bigmodel.cn', '智谱 GLM'], ['moonshot', 'Kimi'],
  ['dashscope', '阿里百炼'], ['minimax', 'MiniMax'], ['qianfan', '百度千帆'], ['volces.com', '火山方舟'], ['googleapis.com', 'Gemini'], ['groq.com', 'Groq'], ['nvidia.com', 'NVIDIA'], ['x.ai', 'xAI']];
const makerOf = url => { const host = hostOf(url), old = entries().find(x => isKey(x) && hostOf(x.base_url || '') === host); return old ? old.view.vendor : (HOSTS.find(k => host.includes(k[0])) || ['', host])[1]; };

function recognise(text) {
  const out = [];
  const put = (body, vendor) => {
    const key = body.kind === 'api_key', tail4 = key || body.kind === 'token' ? body.api_key.slice(-4) : '';
    const twin = tail4 && entries().some(x => x.kind === body.kind && tail(x) === tail4 && (!key || hostOf(x.base_url || '') === hostOf(body.base_url)));
    out.push({status: twin ? 'duplicate' : 'preview', kind: body.kind, vendor, tail: tail4, body});
  };
  let at = 0;
  for (const block of text.replace(/\r\n/g, '\n').split(/\n\s*\n/)) {
    at++;
    if (!block.trim()) continue;
    const before = out.length, lines = block.split('\n');
    for (const line of lines) { const note = line.match(NOTE); if (note) put({kind: 'note', label: '备注', api_key: note[1], note: note[1]}, '备注'); }
    const rest = lines.filter(l => !NOTE.test(l)).join('\n'), links = rest.match(LINK) || [], user = rest.match(USER), pass = rest.match(PASS);
    if (user && pass) put({kind: 'password', label: links[0] ? hostOf(links[0]) : user[1], username: user[1], api_key: pass[1], base_url: links[0] || '', note: ''}, links[0] ? hostOf(links[0]) : '网站账号');
    else if (user || pass) out.push({status: 'uncertain', reason: '账号或密码缺失'});
    for (const [token] of rest.matchAll(TOKEN)) { const service = {gh: 'github', gi: 'github', gl: 'gitlab', hf: 'huggingface'}[token.slice(0, 2)]; put({kind: 'token', service, label: '', api_key: token, note: '', username: '', account: ''}, vendorName(service)); }
    const keys = [...new Set((pass ? rest.replace(PASS, '') : rest).match(KEY) || [])];
    keys.forEach((key, i) => {
      const url = links.length === keys.length ? links[i] : links.length === 1 ? links[0] : (DEFAULT_URL.find(d => key.startsWith(d[0])) || [])[1];
      if (url) put({kind: 'api_key', provider: providerOf(url), label: hostOf(url), base_url: url, api_key: key, note: ''}, makerOf(url));
      else out.push({status: 'uncertain', reason: '缺少明确的类型、地址或对应关系'});
    });
    if (out.length === before) out.push({status: 'uncertain', reason: '缺少明确的类型、地址或对应关系'});
    for (const item of out.slice(before)) item.block = at;
  }
  return out;
}

async function readPaste(text, save) {
  if (await isModern()) return (await call('/v5/intake', {text, save: !!save})).items;
  const items = recognise(text);
  if (!save) return items;
  let failed = null;
  for (const item of items) if (item.status === 'preview') {
    try { await act('/v2/items', item.body); item.status = 'added'; } catch (e) { item.status = 'uncertain'; item.reason = e.message; failed = e; }
  }
  if (failed && !items.some(i => i.status === 'added')) throw failed;
  return items;
}

const KIND = {api_key: '钥匙', password: '账号密码', token: '令牌', note: '备注'};
const REASON = {'缺少明确的类型、地址或对应关系': '看不出是哪家的，在它旁边补上网址就行', '不支持的凭据类型': '这类不收', '未通过钥匙库校验或容量不足': '没通过检查，存不进去', '密码边界不明确': '看不清密码到哪里为止，密码单独放一行再贴',
  '账号边界不明确': '看不清账号到哪里为止，账号单独放一行再贴', '账号或密码缺失': '账号和密码只看到一个', '账号和密码无法唯一配对': '分不清哪个账号配哪个密码，中间空一行再贴', '登录地址不明确': '登录网址看不清', '钥匙格式与网址不一致': '钥匙和网址不是同一家的', '账号、密码或说明的边界不明确': '账号、密码和说明混在一起了，分行再贴',
  '云密钥对未配齐': 'ID 和密钥要成对，两行挨着贴', '数据库连接串不完整': '连接串不完整，从 :// 前面的字开始整条贴', '两步验证参数不完整': '两步验证那串不完整', '私钥或证书边界不明确': '要从 BEGIN 到 END 整段贴', '类型或字段不完整': '看不准是哪一类', '会员只记录订阅信息': '会员只记等级和到期，别贴密码', '未通过校验或容量不足': '没通过检查，存不进去'};

function openIntake() {
  const box = h('textarea', {class: 'paste', rows: 5, 'aria-label': '贴在这里', placeholder: rich() ? '什么都行：钥匙、密码、私钥、会员。一次贴多条也行，一条一行。' : '整段贴在这里。一次贴多条也行，中间空一行。', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false'});
  const seen = h('div', {class: 'seen', role: 'status'}), note = h('p', {class: 'problem', role: 'alert', hidden: true}), save = h('button', {class: 'btn', disabled: true}, '保存');
  let items = [], turn = 0, timer = null, working = false;
  const fail = text => { note.textContent = text || ''; note.hidden = !text; };
  const kind_ = i => i.kind === 'api_key' ? '钥匙' : rich() && KINDS[i.kind] ? KINDS[i.kind].name : KIND[i.kind];
  const picture = i => { if (rich() && i.kind && i.kind !== 'api_key') return otherMark({kind: i.kind, service: (Object.entries(SERVICE).find(([id, n]) => id !== 'other' && n === i.vendor) || ['other'])[0], label: '', fields: {service_name: i.who || ''}}); const like = i.vendor && i.kind !== 'password' && i.kind !== 'note' && BRANDS[i.vendor]; return like ? mark({kind: i.kind, view: {vendor: i.vendor}, label: '', base_url: ''}) : stateIcon(i.status === 'uncertain' ? 'arrears' : 'good', {password: 'person', note: 'note', token: 'lock', api_key: 'key'}[i.kind] || 'search'); };
  // Not sure what it is: two or three guesses, one tap each. The boxes of that kind open right here, filled in as far as it goes.
  const choose = (i, parts) => {
    if (i.status !== 'uncertain' || !rich() || !(i.candidates || []).length) return null;
    const piece = parts[i.block * 2 - 2] || '', kinds = (MEANT[String(i.reason || '').replace(/^请确认：/, '')] || i.candidates).filter(k => KINDS[k] || k === 'api_key');
    return h('div', {class: 'maybe'}, h('div', {class: 'chips wrap'}, h('span', {}, '这是？'), kinds.map(k => h('button', {class: 'chip' + (i.pick === k ? ' on' : ''), 'aria-pressed': String(i.pick === k), onclick: () => {
      if (k === 'api_key') { if (piece.match(KEY)) return toast('在下面点一下是哪家的'); return openForm(null, true); }
      if (i.pick === k) { i.pick = i.form = null; } else { i.pick = k; i.form = otherFields(k, null, guessFrom(k, piece)); }
      draw();
    }}, k === 'api_key' ? 'AI 钥匙' : KINDS[k].name))), i.form ? i.form.view : null);
  };
  const draw = () => {
    const picked = items.filter(i => i.form), ready = items.filter(i => i.status === 'preview').length + picked.length, parts = box.value.replace(/\r\n/g, '\n').split(/(\n\s*\n)/);
    // A piece that is only a key: one tap says whose it is, and the address goes in right beside it.
    const lost = items.find(i => i.status === 'uncertain' && i.block && (!rich() || (i.candidates || []).includes('api_key')) && (parts[i.block * 2 - 2] || '').match(KEY) && !(parts[i.block * 2 - 2] || '').match(LINK));
    save.disabled = !ready || working;
    save.replaceChildren(working ? '正在存…' : ready ? '存进去，' + ready + ' 条' : '保存');
    seen.replaceChildren(...[items.length ? h('h2', {}, ready ? '认出 ' + ready + ' 条，看对不对' : items.some(i => i.status === 'duplicate') ? '库里都有了' : '还认不出来') : null,
      items.map(i => h('div', {class: 'line'}, picture(i),
        h('span', {class: 'line-text'}, h('b', {}, i.status === 'uncertain' && !i.kind ? '有一段没认出来' : (i.kind === 'membership' ? i.who ? i.who + ' 会员' : '会员（没认出是哪家）' : i.kind === 'password' || i.kind === 'note' || i.vendor === kind_(i) || rich() && i.kind !== 'api_key' && !Object.values(SERVICE).includes(i.vendor) ? kind_(i) : i.vendor + ' ' + kind_(i))),
          h('small', {}, i.status === 'uncertain' ? i.form ? '按“' + KINDS[i.pick].name + '”放，看看下面填得对不对' : rich() && (i.candidates || []).length && !i.candidates.includes('api_key') && !MEANT[String(i.reason || '').replace(/^请确认：/, '')] ? '看不出是什么，点一下就行' : REASON[String(i.reason || '').replace(/^请确认：/, '')] || String(i.reason || '没认出来').replace(/^请确认：/, '') : i.status === 'duplicate' ? '库里已经有了，不会重复存' : i.tail ? '尾号 ' + i.tail : i.kind === 'membership' ? '只记等级和到期' : '内容已经收好，这里不显示')),
        i.status === 'preview' || i.form ? h('span', {class: 'yes'}, glyph('check')) : null)).flatMap((el, n) => [el, choose(items[n], parts)]),
      lost ? h('div', {class: 'chips'}, h('span', {}, '这是哪家的？'), [['DeepSeek', 'https://api.deepseek.com/v1'], ['OpenAI', 'https://api.openai.com/v1'], ['OpenRouter', 'https://openrouter.ai/api/v1'], ['Kimi', 'https://api.moonshot.cn/v1']].map(([name, url]) =>
        h('button', {class: 'chip', onclick: () => { parts[lost.block * 2 - 2] = parts[lost.block * 2 - 2].trimEnd() + '\n' + url; box.value = parts.join(''); read(); }}, name))) : null].flat(Infinity).filter(Boolean));
  };
  const read = async () => {
    const mine = ++turn, text = box.value;
    fail('');
    if (!text.trim()) { items = []; return draw(); }
    if (new Blob([text]).size > 50000) { items = []; draw(); return fail('太长了，分几次贴。'); }
    try { const got = await readPaste(text); if (mine === turn) { items = rich() ? nameMembers(oneDoubt(got), text) : got; draw(); } } catch (e) { if (mine === turn) { items = []; draw(); fail(e.message); } }
  };
  box.addEventListener('input', () => { clearTimeout(timer); turn++; save.disabled = true; timer = setTimeout(read, 250); });
  box.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !save.disabled) { e.preventDefault(); save.click(); } });
  save.addEventListener('click', async () => {
    if (working || save.disabled) return;
    working = true; box.readOnly = true; draw();
    const had = new Set(entries().map(x => x.id));
    let got = null, wrong = '';
    const own = items.filter(i => i.form), bodies = own.map(i => i.form.read()), first = bodies.find(b => b.wrong);
    if (first) { working = false; box.readOnly = false; draw(); return fail(first.wrong); }
    let hand = 0;
    for (const [n, b] of bodies.entries()) try { await act('/v2/items', b.body); hand++; own[n].status = 'added'; own[n].form = null; own[n].kind = own[n].pick; own[n].vendor = KINDS[own[n].pick].name; } catch (e) { wrong = e.message; }
    if (wrong) { working = false; box.readOnly = false; if (hand) load(true); draw(); return fail(wrong); }
    if (items.some(i => i.status === 'preview')) try { got = await readPaste(box.value, true); } catch (e) { wrong = e.message; }
    else got = [];
    const added = hand + (got ? got.filter(i => i.status === 'added').length : 0);
    if (!added) { working = false; box.readOnly = false; if (got) items = got; draw(); return fail(wrong || '没有存进去新的。'); }
    closeModal();
    toast('存好 ' + added + ' 条' + (added < (got.length && !rich() ? got : items).filter(i => i.status !== 'duplicate').length ? '，有几段没认出来' : ''), 'good');
    await load(true);
    const fresh = entries().filter(x => !had.has(x.id));
    if (fresh.length === 1) openEntry(fresh[0].id);
    else if (fresh.length) push({title: '刚放进来的', ids: fresh.map(x => x.id), why: true});
    // New AI keys are checked at once (free, no message sent), so the owner sees whether they work.
    for (const x of fresh.filter(x => isKey(x) && checkable(x)).slice(0, 10)) await runOne(x, () => freeTest(x), fresh.length === 1);
  });
  present(modal, 'form', '放进来', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [
    note, h('button', {class: 'btn soft', onclick: async () => {
      try { box.value = await navigator.clipboard.readText(); read(); } catch (e) { box.focus(); toast('请长按下面的框，选“粘贴”'); }
    }}, icon('copy'), '粘贴刚复制的'), box, seen, save,
    h('p', {class: 'foot'}, '先给你看认得对不对，点了才存。' + KEPT('api_key')),
    h('button', {class: 'line act', onclick: () => openForm()}, icon('note'), h('span', {class: 'line-text'}, h('b', {}, '自己一项项填'), rich() ? h('small', {}, '先选是哪一类，只填那几格') : null), glyph('next'))], closeModal, true);
  // On the Mac the cursor is already in the box: ⌘V, Return, done.
  if (wide.matches) box.focus();
}

// ---------- add and change ----------

const PROVIDERS = [['api.anthropic.com', 'anthropic'], ['api.openai.com', 'openai'], ['openrouter.ai', 'openrouter'], ['api.deepseek.com', 'deepseek'],
  ['bigmodel.cn', 'glm'], ['moonshot', 'moonshot'], ['dashscope', 'qwen'], ['minimax', 'minimax'], ['qianfan', 'qianfan'], ['volces.com', 'ark'],
  ['googleapis.com', 'gemini'], ['groq.com', 'other'], ['nvidia.com', 'other']];
const DEFAULT_URL = [['sk-ant-', 'https://api.anthropic.com'], ['sk-or-', 'https://openrouter.ai/api/v1'], ['AIza', 'https://generativelanguage.googleapis.com/v1beta/openai'], ['gsk_', 'https://api.groq.com/openai/v1'], ['nvapi-', 'https://integrate.api.nvidia.com/v1']];
// The addresses the Mac has on its list of official ones, as they are to be written; the words are what an owner might have typed.
const OFFICIAL_URL = [['OpenRouter', 'https://openrouter.ai/api/v1', /openrouter/, /^sk-or-/], ['Anthropic', 'https://api.anthropic.com', /anthropic|claude/, /^sk-ant-/], ['DeepSeek', 'https://api.deepseek.com/v1', /deepseek/],
  ['Gemini', 'https://generativelanguage.googleapis.com/v1beta/openai', /google|gemini/, /^AIza/], ['Groq', 'https://api.groq.com/openai/v1', /groq/, /^gsk_/], ['NVIDIA', 'https://integrate.api.nvidia.com/v1', /nvidia/, /^nvapi-/],
  ['xAI', 'https://api.x.ai/v1', /(^|\.)x\.ai|grok/, /^xai-/], ['Perplexity', 'https://api.perplexity.ai/v1', /perplexity/, /^pplx-/], ['Kimi', 'https://api.moonshot.cn/v1', /moonshot|kimi/], ['智谱 GLM', 'https://open.bigmodel.cn/api/paas/v4', /bigmodel|zhipu|chatglm/],
  ['阿里百炼', 'https://dashscope.aliyuncs.com/compatible-mode/v1', /dashscope|aliyun|bailian/], ['火山方舟', 'https://ark.cn-beijing.volces.com/api/v3', /volc|doubao/], ['MiniMax', 'https://api.minimaxi.com/v1', /minimax/], ['Mistral', 'https://api.mistral.ai/v1', /mistral/],
  ['硅基流动', 'https://api.siliconflow.cn/v1', /siliconflow/], ['书生 InternAI', 'https://discovery-api.intern-ai.org.cn/v1', /intern-?ai/], ['OpenAI', 'https://api.openai.com/v1', /openai|chatgpt/, /^sk-proj-/]];
const planHome = url => /^(?:https:\/\/)(?:tokenhub\.tencentmaas\.com\/plan\/|qianfan\.baidubce\.com\/(?:v2|anthropic)\/(?:coding|tokenplan)|(?:coding\.dashscope|token-plan\.cn-beijing\.maas)\.aliyuncs\.com\/)/.test(url || '') && !/[?#@]/.test(url);
const guessOfficial = (key, url, vendor) => planHome(url) ? ['订阅套餐', url] : arkBase(url) && url.includes('/api/') ? ['火山方舟', url] : OFFICIAL_URL.find(o => o[3] && o[3].test(key)) || OFFICIAL_URL.find(o => o[2].test(hostOf(url).toLowerCase())) || OFFICIAL_URL.find(o => o[0] === vendor) || null;

const providerOf = url => (PROVIDERS.find(p => hostOf(url).includes(p[0])) || ['', 'other'])[1];

function openForm(old, plainly) {
  if (rich() && !plainly && !(old && isAi(old))) return old ? otherForm(old.kind, old) : pickKind();
  const form = h('div', {class: 'form'});
  const note = h('p', {class: 'problem', role: 'alert', hidden: true});
  let kindNow = old ? old.kind : rich() ? 'api_key' : {'账号密码': 'password', '令牌': 'token', '备注': 'note'}[filters.type] || 'api_key';
  const f = {}, typeWas = (old && old.key_type) || 'auto';
  const labelled = (label, control) => h('label', {class: 'fieldset'}, h('span', {}, label), control);
  const input = (name, label, attrs) => {
    f[name] = h(attrs.rows ? 'textarea' : 'input', {autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', 'aria-label': label, ...attrs});
    return labelled(label, f[name]);
  };
  const secret = label => input('secret', old ? label + '（不改就留空）' : label, {type: 'text', class: 'mono mask'});
  const draw = () => {
    for (const k of Object.keys(f)) delete f[k];
    const parts = [];
    if (kindNow === 'api_key') {
      parts.push(input('label', '名称（可不填）', {value: old ? old.label : ''}), input('url', '接口地址（带路径的照填）', {type: 'url', value: old ? old.base_url : '', placeholder: 'https://api.groq.com/openai/v1'}),
        labelled('网址是谁家的', f.type = h('select', {}, [['auto', '自动认（一般选这个）'], ['official', '官方的'], ['relay', '中转站的']].map(([k, t]) => h('option', {value: k}, t)))),
        secret('API Key'), input('note', '备注', {value: old ? old.note : ''}));
    } else if (kindNow === 'password') {
      parts.push(input('label', '名称', {value: old ? old.label : '', placeholder: '例如 路由器后台'}), input('url', '网址（可不填）', {value: old ? old.base_url : ''}),
        input('username', '账号', {value: old ? old.username : ''}), secret('密码'), input('note', '备注', {value: old ? old.note : ''}));
    } else if (kindNow === 'token') {
      f.service = h('select', {'aria-label': '哪家的令牌'}, VENDORS.map(([id, name]) => h('option', {value: id}, name)));
      f.service.value = old ? old.service : 'github';
      const extra = h('div', {class: 'form'});
      const hint = h('p', {class: 'foot'});
      const vendorFields = () => {
        const v = f.service.value;
        delete f.username; delete f.account;
        extra.replaceChildren(...[v === 'aws' ? input('username', 'Access Key ID（AKIA 开头）', {value: old ? old.username : ''})
          : v === 'cloudflare_global' ? input('username','Cloudflare 注册邮箱',{type:'email',value:old ? old.username : ''})
          : v === 'cloudflare' ? input('account', '账户 ID（只有账户级令牌要填）', {value: old ? old.account : ''}) : null].filter(Boolean));
        hint.textContent = v === 'cloudflare_global' ? '填 Global API Key 与注册邮箱，仅所有者手动核对，不交给 AI。' : v === 'other' ? '这类没法自动测，只保存。' : '只向官方接口问一句“这是谁的令牌”，不花钱，也不改任何东西。'
          + (v === 'github' || v === 'gitlab' ? '自己搭的 GitLab、GitHub 企业版请选“其他”，否则令牌会发到官方站。' : '');
      };
      f.service.addEventListener('change', vendorFields);
      parts.push(labelled('哪家的令牌', f.service), hint, extra, input('label', '名称（可不填）', {value: old ? old.label : ''}), secret('令牌'), input('note', '备注', {value: old ? old.note : ''}));
      vendorFields();
    } else if (kindNow === 'note') {
      parts.push(input('label', '标题', {value: old ? old.label : ''}), input('secret', old ? '内容（不改就留空）' : '内容', {rows: 5}));
    } else {
      parts.push(input('label', '名称', {value: old.label}), input('note', '备注', {value: old.note}));
    }
    parts.push(input('tags', '标签（选填，逗号分开）', {value: old ? (old.tags || []).join('，') : '', placeholder: '例如工作，或 AI账号:Gemini'}));
    form.replaceChildren(...parts);
    if (f.type) { f.type.value = typeWas; f.type.addEventListener('change', () => { note.hidden = true; }); }
  };
  const value = name => f[name] ? f[name].value.trim() : undefined;
  const save = h('button', {class: 'tool strong'}, '保存');
  save.addEventListener('click', async () => {
    const secretValue = f.secret ? (kindNow === 'note' ? f.secret.value : f.secret.value.trim()) : '';
    let body = {};
    const fail = (...text) => { note.replaceChildren(...text); note.hidden = false; modal.querySelector('.panel-body').scrollTop = 0; };
    if (!old && kindNow !== 'account' && !secretValue) return fail('还没填' + (kindNow === 'password' ? '密码' : kindNow === 'note' ? '内容' : kindNow === 'token' ? '令牌' : ' Key') + '。');
    if (kindNow === 'api_key' && !value('url')) return fail('请填接口地址。');
    // The Mac will not keep a key as official under an address it does not know: say it is the address, and offer the way out.
    const wrongHost = () => {
      const url = value('url'), like = guessOfficial(secretValue, url, old && old.view.vendor), use = (name, to) => h('button', {class: 'chip', onclick: () => { f.url.value = to; note.hidden = true; f.url.focus(); }}, name);
      fail(h('b', {}, '网址不对，没有存。'), h('span', {}, hostOf(url) + ' 不是登记过的官方网址。' + (like ? '看着像 ' + like[0] + '，官方的是下面这个，点一下就换上：' : '官方的就点一下是哪家，会换成对的网址：')),
        h('div', {class: 'chips'}, like ? use(like[1].replace('https://', ''), like[1]) : ['OpenAI', 'OpenRouter', 'DeepSeek', 'Kimi', '阿里百炼', '智谱 GLM'].map(name => use(name, OFFICIAL_URL.find(o => o[0] === name)[1]))),
        h('span', {}, '如果其实是中转站给你的：'), h('div', {class: 'chips'}, h('button', {class: 'chip', onclick: () => { f.type.value = 'relay'; note.hidden = true; save.focus(); }}, '改成“中转站的”')),
        h('span', {}, '改好再点保存。'));
    };
    if (kindNow === 'api_key') {
      const next = {label: value('label') || hostOf(value('url')) || 'AI Key', base_url: value('url'), note: value('note')};
      if (!old) body = {kind: 'api_key', provider: providerOf(next.base_url), api_key: secretValue, ...next, ...(f.type.value === 'auto' ? {} : {key_type: f.type.value})};
      else {
        // Only what changed: an unchanged address must not count as a new one.
        if (next.label !== old.label) body.label = next.label;
        if (next.base_url !== old.base_url) body.base_url = next.base_url;
        if (next.note !== old.note) body.note = next.note;
        if (secretValue) body.api_key = secretValue;
        if (f.type.value !== typeWas) body.key_type = f.type.value;
      }
    } else if (kindNow === 'account') {
      body = {label: value('label') || old.label, note: value('note')};
    } else {
      body = {kind: kindNow, label: value('label') || ''};
      if (secretValue) body.api_key = secretValue;
      if (kindNow === 'note' && secretValue) body.note = secretValue;
      if (kindNow !== 'note') body.note = value('note');
      if (kindNow === 'password') { body.base_url = value('url'); body.username = value('username'); }
      if (kindNow === 'token') { body.service = value('service'); body.username = value('username') || ''; body.account = value('account') || ''; }
      if (old && !body.label) delete body.label;
    }
    const tags = [...new Set((value('tags') || '').split(/[,，、]/).map(t => t.trim()).filter(Boolean))];
    if (tags.join() !== (old ? old.tags || [] : []).join()) body.tags = tags;
    if (old && !Object.keys(body).length) return closeModal();
    save.disabled = true;
    try {
      const out = await act(old ? '/v2/items/' + old.id + '/update' : '/v2/items', body);
      closeModal();
      toast(old ? '已保存' : '已添加', 'good');
      await load(true);
      if (!out.item) return;
      openEntry(out.item.id);
      // A new AI key is checked at once (free, no message sent), so the owner sees whether it works.
      const added = byId(out.item.id);
      if (!old && added && isKey(added) && checkable(added)) runOne(added, () => freeTest(added), true);
    } catch (e) {
      if (/^官方地址不在登记名单/.test(e.message)) wrongHost(); else fail(e.message);
      save.disabled = false;
    }
  });
  const picker = old || rich() ? null : h('div', {class: 'segmented', role: 'tablist'}, [['api_key', 'AI Key'], ['password', '账号密码'], ['token', '令牌'], ['note', '备注']].map(([id, name]) =>
    h('button', {role: 'tab', 'aria-selected': String(id === kindNow), onclick: e => {
      kindNow = id;
      for (const b of e.currentTarget.parentNode.children) b.setAttribute('aria-selected', String(b === e.currentTarget));
      note.hidden = true;
      draw();
    }}, name)));
  draw();
  present(modal, 'form', old ? '修改' : rich() ? 'AI 钥匙' : '自己填', {left: !old && rich() ? h('button', {class: 'tool', onclick: pickKind}, '上一步') : h('button', {class: 'tool', onclick: closeModal}, '取消'), right: save},
    [note, picker, form, h('p', {class: 'foot'}, KEPT(kindNow, old))], closeModal, true);
  if (wide.matches && !old) form.querySelector('input, textarea').focus();
}

// ---------- what the assistants ran ----------

const usedAt = u => u.at.replace(/([+-]\d\d)(\d\d)$/, '$1:$2');
const entryName = e => /^(入口|网关)授权$/.test(e.label) ? byId(e.id) ? full(byId(e.id)).replace(' · ', ' ') : '已经删掉的钥匙' : e.label + (e.tail ? ' · 尾号 ' + e.tail : '');
const DOOR_DID = {放进: '放进聚合网关', 撤下: '从聚合网关撤下', 开: '打开聚合网关', 停: '停下聚合网关', 发放钥匙: '给工具发钥匙'};
const agentOf = u => newName(u.agent);  // the log may hold the name the gateway had before
const doorDid = u => agentOf(u) === '聚合网关' ? (DOOR_DID[u.method] || u.method || '聚合网关') + (u.entries.length ? '：' + u.entries.map(e => byId(e.id) ? full(byId(e.id)).replace(' · ', ' ') : '已经删掉的钥匙').join('、') : '') : '';
const usageRows = list => list.length ? list.map(u => {
  const known = u.entries.map(e => byId(e.id)).filter(Boolean);
  return h('div', {class: 'line used'}, known[0] ? mark(known[0]) : h('span', {class: 'state-icon p-dead'}, icon('key')),
    h('span', {class: 'line-text'}, h('b', {}, doorDid(u) || u.entries.map(e => byId(e.id) ? full(byId(e.id)).replace(' · ', ' ') : e.label).join('、') || '已经删掉的钥匙'),
      h('small', {class: 'mono'}, u.command), h('small', {}, [agentOf(u), when(usedAt(u)), u.result === '已执行' ? '' : u.result].filter(Boolean).join('，'))),
    u.result === '已执行' ? null : h('i', {class: 'dot s-dead'}));
}) : h('p', {class: 'none'}, 'AI 还没有用过任何钥匙。');

const revealRows = list => list.map(u => {
  const key = u.entries.length && byId(u.entries[0].id), ok = u.result === '已执行';
  const clock = new Date(usedAt(u)).toLocaleTimeString('zh-CN', {hour12: false});
  const device = (u.device || '').replace(/ \d\d-\d\d \d\d:\d\d$/, '');
  const who = [...new Set([agentOf(u), u.method, device].filter(Boolean))].join(' · ');
  return h('div', {class: 'line used'}, key ? mark(key) : h('span', {class: 'state-icon p-dead'}, icon('key')),
    h('span', {class: 'line-text'}, h('b', {}, doorDid(u) || u.entries.map(entryName).join('、') || '未识别钥匙'),
      h('small', {}, doorDid(u) ? device || '本机' : who), h('small', {}, (u.n ? clock : when(usedAt(u))) + ' · ' + (ok ? '成功' : u.result)),
      (u.alerts || []).length ? h('small', {class: 'usage-notice'}, u.alerts.join(' · ')) : null),
    u.n > 1 ? h('b', {class: 'usage-times'}, '×' + u.n + ' 次') : null,
    ok ? null : h('i', {class: 'dot s-dead'}));
});

async function refreshUsage(page) {
  const ticket = page.ticket = {};
  try {
    const out = await call('/api/usage');
    if (pushed !== page || ticket !== page.ticket) return;
    page.rows = out.ai_usage;
    page.warning = out.usage_warning;
  } catch (_) {
    if (pushed !== page || ticket !== page.ticket) return;
    page.warning = '完整记录没能打开，只显示最近的记录。';
    page.rows = null;
  }
  if (data) renderBody();
}
function openUsage() {
  closeModal(); closeDetail();
  push({title: 'AI 用过什么', usage: true, limit: 100});
  refreshUsage(pushed);
}
function usagePage() {
  const page = pushed, list = page.rows || data.ai_usage || [], keys = new Map(), agents = new Map();
  const days = new Map(), groups = new Map(), now = today();
  let todays = 0;
  for (const u of list) {
    agents.set(agentOf(u), agentOf(u));
    for (const e of u.entries) if (!keys.has(e.id)) keys.set(e.id, entryName(e));
    if ((page.agent && page.agent !== agentOf(u)) || (page.key && !u.entries.some(e => e.id === page.key))) continue;
    const t = Date.parse(usedAt(u)), day = dayOf(t / 1000);
    if (day === now) todays++;
    const id = JSON.stringify([day, u.agent, u.entries, u.result]);
    const prev = groups.get(id);
    if (prev && u.entries.length && Math.abs(prev.t - t) <= 60000) {
      prev.n++;
      if (!prev.methods.includes(u.method)) prev.methods.push(u.method);
      prev.method = prev.methods.filter(Boolean).join('、');
      if (prev.device !== u.device) prev.device = '多个设备';
      prev.alerts = [...new Set([...prev.alerts, ...(u.alerts || [])])];
    } else {
      const row = {...u, t, n: 1, methods: [u.method], alerts: u.alerts || []};
      groups.set(id, row);
      if (!days.has(day)) days.set(day, []);
      days.get(day).push(row);
    }
  }
  const select = (field, title, options) => h('select', {'aria-label': title, onchange: e => {
    page[field] = e.target.value; page.limit = 100; renderBody();
  }}, h('option', {value: ''}, title), [...options].map(([value, name]) => h('option', {value, selected: page[field] === value}, name)));
  const warning = page.warning || data.usage_warning;
  let left = page.limit;
  return [pageTop('AI 用过什么', [h('p', {class: 'say'}, '今天取用 ' + todays + ' 次'),
    h('p', {class: 'said'}, '含被拒的请求。1 分钟内重复取用合并显示。')]),
  h('div', {class: 'page-in'}, h('div', {class: 'form usage-filters'}, select('key', '全部钥匙', keys), select('agent', '全部工具', agents)),
    warning ? h('p', {class: 'usage-notice', role: 'alert'}, warning) : null,
    !days.size ? h('p', {class: 'none'}, '没有符合条件的记录。') : null,
    [...days].map(([day, rows]) => {
      const visible = rows.slice(0, Math.max(0, left)); left -= rows.length;
      return visible.length ? h('section', {class: 'part'}, secHead(now === day ? '今天' : now - day === 1 ? '昨天' : dayText(day),
        rows.reduce((n, u) => n + u.n, 0) + ' 次'), revealRows(visible)) : null;
    }), left < 0 ? h('button', {class: 'link', onclick: () => { page.limit += 100; renderBody(); }}, '查看更多') : null)];
}

// ---------- one door for every AI tool (/v5/gateway); nothing of it shows when the Mac does not offer it ----------
// Opening it, handing out a key and saying "this account is mine" are each one tap of the owner's. The page never does any of
// them by itself and never sends one again after an answer it did not like: it reads everything again and asks.
const DOOR = '/v5/gateway/';
const VENDOR_CODE = {router: 'OpenRouter', deepseek: 'DeepSeek', moonshot: 'Kimi', qwen: '阿里百炼', minimax: 'MiniMax', qianfan: '百度千帆', spark: '讯飞星火', ark: '火山方舟', hunyuan: '腾讯混元', glm: '智谱 GLM', silicon: '硅基流动', stepfun: '阶跃星辰', bedrock: 'AWS Bedrock', InternAI: '书生 InternAI'};
const TOOLS = {codex: 'Codex', 'claude-code': 'Claude Code', cursor: 'Cursor', hermes: 'Hermes'};
let gate = null, gateGone = false, gateTimer = null, owners = null, gateSaid = null;  // gateSaid: what the last tap came to, kept on the page
const draft = new Map();  // entry id -> ticked or not, as the owner left it and has not saved yet
const turned = new Map();  // entry id -> why the Mac did not take it the last time it was asked
let turnedHead = '', turnedSeen = false;

const codeName = code => VENDOR_CODE[code] || code;
const toolName = app => TOOLS[app] || FITS[app] || app;
const gateLive = () => !!gate && gate.installed === true && gate.enabled === true && gate.state === 'ready' && gate.price_expired !== true;
const gateRows = () => owners ? owners.groups.flatMap(g => g.items) : [];
const inGate = () => gateRows().filter(c => c.gateway);
const liveTools = () => (Array.isArray(gate.tools) ? gate.tools : []).filter(t => t.active);
const poolUnit = pool => pool.startsWith('CNY') ? 'CNY' : 'USD';
const poolName = pool => pool.startsWith('CNY:') ? codeName(pool.slice(4)) + ' ' : '';
const micro = (pool, n) => n > 0 && n < 10000 ? '不到 ' + amountText(poolUnit(pool), .01) : amountText(poolUnit(pool), n / 1e6);
const usedUp = r => (r.actual || 0) + (r.estimated || 0) + (r.held || 0);  // what counts against the limit
const poolLimits = () => Object.entries((gate && gate.limits) || {}).filter(([, l]) => l && known(l.total_limit) && known(l.tool_limit));
const poolSpent = pool => Array.isArray(gate.today) ? add(gate.today.filter(r => r.pool === pool).map(usedUp)) : null;
const unsettled = () => { const n = add((Array.isArray(gate.today) ? gate.today : []).filter(r => r.pool === 'USD').map(r => (r.estimated || 0) + (r.held || 0))); return n ? '里面 ' + micro('USD', n) + ' 还没拿到用量，先按最多算。' : ''; };
const spentLine = () => poolLimits().filter(([pool]) => pool === 'USD' || poolSpent(pool)).map(([pool, l]) => poolName(pool) + (poolSpent(pool) === null ? '花了多少暂无数据' : micro(pool, poolSpent(pool)) + '，最多 ' + micro(pool, l.total_limit))).join('；');
const gateWord = () => gate.locked ? '要重新登录一次才能看' : !gate.installed ? '还没启用' : gateLive() ? '开着，今天花了 ' + spentLine() : gate.state === 'fault' ? '总闸出了故障' : '关着';
const said_ = (text, kind) => { gateSaid = text ? {text, kind} : null; };
const saidBox = () => gateSaid ? h('p', {class: 'door-said ' + (gateSaid.kind || ''), role: gateSaid.kind === 'good' ? 'status' : 'alert'}, gateSaid.text) : null;

// A newer Mac keeps the state short and hands out the whole list of models by itself (channels_url). Then the long lists are
// read when they are looked at: `roll` is that whole list, and the keys are read again only when something about them moved.
const slim = () => !!gate && typeof gate.channels_url === 'string';
let roll = null, ownersAt = 0, ownersFor = '';
const movedBy = () => JSON.stringify([gate.version, gate.vendors, gate.enabled]);
async function readRoll() {
  const r = await call(DOOR + 'channels');
  if (!r || !r.models || typeof r.models !== 'object' || !r.channel_summary || typeof r.channel_summary !== 'object') throw new Error('名单看不明白。');
  return roll = {models: r.models, channel_summary: r.channel_summary, version: r.version, at: Date.now()};
}
async function readGate(quiet) {
  if (gateGone) return;
  try {
    const s = await call(DOOR + 'status');
    gate = typeof s.installed === 'boolean' && typeof s.state === 'string' && s.version ? s : null;
  } catch (e) {
    if (e.status === 404) { gate = null; gateGone = true; }
    else if (e.status === 403) gate = {locked: true};
    else if (gate) gate = {...gate, unread: true};
  }
  if (!gate || gate.locked) { owners = roll = null; return; }
  if (!(pushed && (pushed.gate || pushed.mine))) return;
  if (quiet && slim() && owners && ownersFor === movedBy() && Date.now() - ownersAt < 120000) return;
  try {
    ownersFor = movedBy(); ownersAt = Date.now();
    const c = await call(DOOR + 'candidates');
    owners = c.version && Array.isArray(c.groups) && c.groups.every(g => Array.isArray(g.items)) ? c : null;
    if (owners) noteDoor(owners);
    // Ticked here, but no longer something that can be put in: the tick goes, and the row says why.
    for (const r of gateRows()) if (draft.get(r.id) === true && !canTick(r)) draft.delete(r.id);
  } catch (e) { if (e.status === 404 || e.status === 403) owners = null; }
}
async function loadGate(quiet) {
  const plainly = () => JSON.stringify(gate && {...gate, version: ''}), was = plainly(), had = owners;
  await readGate(quiet);
  clearTimeout(gateTimer);
  if (!data || !frame) return;
  if ((was !== plainly() || (had !== owners && JSON.stringify(had && had.groups) !== JSON.stringify(owners && owners.groups))) && !document.querySelector('.swiping')) render();
  // While it is open and being looked at, the figures follow along.
  if (gateLive() && pushed && pushed.gate) gateTimer = setTimeout(() => { if (document.visibilityState === 'visible') loadGate(true); }, 15000);
}
async function sendGate(action, body) {
  try { return await call(DOOR + action, body); } catch (e) {
    if (e.status === 409 && /刷新后(重选|再选)|凭据已变更/.test(e.message)) { e.stale = true; e.message = '刚才有变化，已经重新读了一遍。请看一眼再点。'; }
    else if (e.offline) e.message = '没连上钥匙库服务器，不知道做成没有。连上后先看一眼现在的情况，再决定要不要重点。';
    throw e;
  }
}

const openGate = () => { closeModal(); closeDetail(); said_(''); push({title: '聚合网关', gate: true}); loadGate(); };
const openOwners = () => { if (autoGate()) return openGate(); closeModal(); said_(''); if (turnedSeen) { turned.clear(); turnedSeen = false; } push({title: '哪些是我的账号', mine: true, from: pushed && pushed.gate ? pushed : null}); loadGate(); };

// The one thing that must always work: one tap, no question asked, and the page says whether the door itself answered.
async function stopAll() {
  if (busy.has('stop')) return;
  busy.add('stop'); said_(''); renderBody();
  try {
    const out = await call(DOOR + 'stop', {});
    if (out.stop_confirmed === true) said_('全停下了，总闸已经确认。', 'good');
    else if (out.stop_confirmed === false) said_('停的命令发了，但总闸没有回话，先别当它停住了。请再点一次；还是这样就找技术处理。', 'bad');
    else said_('现在没有接总闸，本来就没有工具在走这里。');
  } catch (e) { said_(e.offline ? '没连上钥匙库服务器，不知道停没停住。连上后马上再点一次。' : '没停成：' + e.message + '请再点一次。', 'bad'); }
  busy.delete('stop');
  await loadGate();
  if (frame) renderBody();
}

async function reopen() {
  if (busy.has('door')) return;
  busy.add('door'); said_(''); renderBody();
  try {
    await readGate();
    const auto = autoGate(), mine = auto ? autoPut() : inGate(), off = auto ? [] : mine.filter(paused), tools = liveTools(), usd = gate.limits && gate.limits.USD;
    if (!gate.installed || gateLive()) return;
    if (lackings().length) return said_('刚才有变化，现在还打不开，看一眼上面写的。', 'bad');
    const version = gate.version;
    if (!await ask({title: '确定重新打开？', message: '打开后，' + tools.map(t => toolName(t.app)).join('、') + ' 就能花' + (owners && !mine.length && awsOn() ? ' AWS ' : owners ? (auto ? '放进来的 ' : '你放进来的 ') + (mine.length - off.length) + ' 把' : '名单里') + '的钱。' + (off.length ? '另外 ' + off.length + ' 把先暂停，恢复了自动接着用。' : '') + (usd ? '每个工具每天最多 ' + micro('USD', usd.tool_limit) + '，加起来最多 ' + micro('USD', usd.total_limit) + '。' : '') + (auto ? poolLimits().filter(([pool]) => pool !== 'USD').map(([pool, l]) => poolWord(pool) + '另算：每个工具 ' + micro(pool, l.tool_limit) + '，加起来 ' + micro(pool, l.total_limit) + '。').join('') : '') + (awsOn() ? 'AWS 也开着：先用后付，没有余额兜底，每天最多 ' + micro('USD', gate.bedrock.daily_limit) + '。' : ''), ok: '打开', no: '先不开', careful: true})) return;
    said_('正在查余额、打开网关…'); renderBody();
    await sendGate('switch', {version, enabled: true});
    await readGate();
    if (gateLive()) said_('打开了。', 'good'); else said_('服务端已确认开启，但现在看还是关着的。等一会儿再看。', 'bad');
  } catch (e) { said_(e.stale || e.offline ? e.message : '没打开：' + e.message, 'bad'); } finally {
    busy.delete('door');
    await loadGate();
    if (frame) renderBody();
  }
}

function ledgerWeek(g) {
  if (g.unread || !('ledger_week' in g)) return null;
  const days = Object.entries(g.ledger_week || {}).sort(([a], [b]) => a.localeCompare(b));
  if (days.length !== 7) return h('p', {class:'foot'}, '近七日账本暂不可读');
  const totals = {}, fmt = v => (v / 1e6).toFixed(6);
  const rows = days.map(([d, groups]) => {
    const values = [];
    for (const unit of ['USD', 'CNY']) {
      const x = groups[unit];
      if (!x) continue;
      const t = totals[unit] || (totals[unit] = {actual:0, estimated:0, held:0});
      for (const k of ['actual','estimated','held']) t[k] += x[k];
      values.push(unit + ' ' + fmt(x.actual + x.estimated + x.held));
    }
    return h('div', {class:'line'}, h('span', {class:'line-text'}, h('b', {}, d),
      h('small', {}, values.join(' · ') || '无记录')));
  });
  return h('details', {class:'part'}, h('summary', {class:'foot'}, '近七日网关账本 · 含今天'),
    h('p', {class:'foot'}, '北京时间。每日占用含估算和预占，不是厂商账单。'),
    Object.entries(totals).map(([unit,t]) => h('div', {class:'line'}, h('span', {class:'line-text'},
      h('b', {}, unit + ' 已计量 ' + fmt(t.actual)),
      h('small', {}, '估算 ' + fmt(t.estimated) + ' · 预占 ' + fmt(t.held))))),
    rows.reverse());
}

function healthRow(g, row) {
  const c=g.route_health;
  if (!c || g.unread || !g.enabled || g.state!=='ready') return null;
  const heading=c.healthy ? '常规 ' + c.healthy + ' 条' : c.standby ? '仅剩备用渠道' : '暂无空闲且验证通过的渠道';
  return h('details', {}, h('summary', {class:'foot'}, '对话渠道健康 · ' + heading),
    row('常规 ' + c.healthy + ' · 备用 ' + c.standby + ' · 冷却 ' + c.cooling,
      '忙碌 ' + c.busy + ' · 待验证 ' + c.untested + ' · 不可用 ' + c.blocked),
    h('p', {class:'foot'}, '仅统计 Chat 渠道，不重复计算别名。最近失败或断流的已验证渠道，120 秒内优先级降低。实际可用性还取决于余额和预算。'));
}

function gatewayCheck(g) {
  const bot = {off:'未启用', starting:'正在连接', online:'轮询正常', invalid:'配置或文件权限不正确',
    auth:'请核对 Bot Token', blocked:'请先私聊 Bot 并发送 /start', conflict:'检查 Webhook 或重复进程',
    limited:'限流，稍后自动重试', retry:'连接中断，正在重试'};
  const n = (g.tools || []).filter(t => t.active).length;
  const c = g.channel_totals, models = g.models_total;
  const ready = g.enabled === true && g.state === 'ready';
  const auto = ready && g.models && g.models.auto === 'auto';
  const row = (label, value) => h('div', {class: 'line'}, h('span', {class: 'line-text'}, h('b', {}, label), h('small', {}, value)));
  const verdict = g.unread ? '状态未更新，不能判断' : !g.installed ? '网关未启用' : g.state === 'fault' ? '网关异常，请先停下核对' :
    !n ? '先给工具发钥匙' : g.price_expired ? '价表过期，暂不可用' : !ready ? '总开关关闭，尚不能转发' :
    !c ? '缺少渠道数据，请核对模型清单' : !c.total ? '没有匹配的渠道，检查授权和型号' :
    auto ? '自动路由有候选，仍需客户端实测' : !c.tested ? '渠道尚未实测，先检查模型清单' :
    !models ? '暂无可选模型，检查预算、余额和冷却' : '请指定模型并核对协议，自动路由未就绪';
  return h('section', {class:'part'}, secHead('接入自检', '不调用模型'),
    row(verdict, '已发工具钥匙 ' + n + (ready && c ? ' · 渠道 ' + c.total + ' · 有测试记录 ' + c.tested + '（含失败）' : '')),
    ready && c ? row('模型入口 ' + models + ' 个（含别名）', '用工具钥匙请求 GET /v1/models 核对清单。发送对话才可能计费。') : null,
    healthRow(g,row),
    row('Telegram Bot · ' + (bot[g.telegram] || '未知'), g.telegram === 'online' ? '私聊 /health 查渠道，/status 查状态，/today 查今日，/yesterday 查昨日，/week 查趋势' : '仅私聊，配置见 README。不接收钥匙。'),
    h('div', {class:'door-do'}, h('button', {class:'btn soft', onclick: async e => {
      const button = e.currentTarget;
      button.disabled = true; button.textContent = '正在复查…';
      try { await loadGate(false); } finally { button.disabled = false; button.textContent = '重新检查'; }
    }}, '重新检查')));
}

function gatePage() {
  const g = gate;
  if (!g) return [pageTop('聚合网关', h('p', {class: 'said'}, '现在读不到，等一会儿再来看。'), {cls: 'plain'})];
  if (g.locked) return [pageTop('聚合网关', h('p', {class: 'say'}, '要重新登录一次才能看'), {cls: 'plain'}),
    h('div', {class: 'page-in'}, h('p', {class: 'foot'}, '管理网关需要重新确认所有者身份。'), steps(shell ? ['关掉这个窗口。', '再点一次桌面上的“钥匙库”，会自动登录。'] : LOGIN_STEPS))];
  if (autoGate()) return autoPage();
  const live = gateLive(), fault = g.state === 'fault', mine = inGate(), new_ = swapped(), tools = Array.isArray(g.tools) ? g.tools : null;
  const stop = h('button', {class: 'btn stop', disabled: busy.has('stop'), onclick: stopAll}, busy.has('stop') ? [h('i', {class: 'spin'}), '正在停…'] : [icon('stop'), '全部停下']);
  const lacking = lackings(), idle = live && g.vendors && typeof g.vendors === 'object' && !Object.values(g.vendors).some(v => v && v.active > 0);
  const top = !g.installed ? [h('p', {class: 'say'}, '还没启用'), h('p', {class: 'said'}, '以后所有 AI 工具都走这一个网关：能用哪几把、一天最多花多少，在这里管，也在这里停。现在工具照旧用自己的钥匙，不受影响。')]
    : live ? [poolSpent('USD') === null ? h('p', {class: 'big-word small'}, '开着') : h('div', {class: 'sums'}, figure('USD', poolSpent('USD') / 1e6)), h('p', {class: 'say'}, h('i', {class: 'dot ' + (idle ? 's-arrears' : 's-good')}), idle ? '开着，但放进来的都暂停了' : '开着，今天一共花了这么多'), h('p', {class: 'said'}, (spentLine().replace(/^\S+，/, '') || '') + '。北京时间零点重新算。' + unsettled()), stop]
    : fault ? [h('p', {class: 'say'}, h('i', {class: 'dot s-dead'}), '总闸出了故障'), h('p', {class: 'said'}, '先别当它停住了。点一下“全部停下”，还是这样就找技术处理。'), stop]
    : [h('p', {class: 'say'}, h('i', {class: 'dot'}), '关着'), h('p', {class: 'said'}, lacking.length ? '工具现在走不了这里。要打开，还得先：' + lacking.join('；') + '。' : '工具现在走不了这里，也花不了钱。'),
      lacking.length ? owners && !mine.length ? h('button', {class: 'btn', onclick: openOwners}, '去勾自己的账号') : tools && !liveTools().length ? h('button', {class: 'btn', onclick: () => newTool()}, '给工具发钥匙') : null : h('button', {class: 'btn', disabled: busy.has('door'), onclick: reopen}, busy.has('door') ? [h('i', {class: 'spin'}), '正在核对…'] : '重新打开'),
      gateSaid && gateSaid.kind === 'bad' ? h('button', {class: 'btn soft', disabled: busy.has('stop'), onclick: stopAll}, '再停一次') : null];
  const last = g.installed && g.last_failure ? h('section', {class: 'part'}, secHead('最近一次停下或出错'), h('p', {class: 'why-last'}, plain(g.last_failure).replace(/。$/, '').replace(/^钥匙已撤回$/, '名单或者钥匙变了，先停下了')), live ? h('p', {class: 'foot'}, '这是上一次的事，现在开着。') : null) : null;
  const ownText = [mine.length ? '放进来 ' + mine.length + ' 把' : new_.length ? '' : '一把都还没放', waiting() ? waiting() + ' 把暂停' : '', new_.length ? new_.length + ' 把换过，要重新勾' : ''].filter(Boolean).join('，');
  const accounts = owners ? h('button', {class: 'line act', onclick: openOwners}, icon('key'), h('span', {class: 'line-text'}, h('b', {}, '哪些是我的账号'), h('small', {}, ownText + (draft.size ? '，有改动还没保存' : ''))), glyph('next')) : null;
  return [pageTop('聚合网关', top, {cls: live ? '' : fault ? 'short' : 'plain'}),
    h('div', {class: 'page-in two'}, h('div', {class: 'front-col'},
      saidBox(), priceOld() && inGate().some(c => owners.groups.some(o => o.vendor === priceName() && o.items.includes(c))) ? h('p', {class: 'door-said bad', role: 'status'}, priceNote()) : null, g.unread ? h('p', {class: 'door-said bad', role: 'alert'}, '现在读不到最新情况，下面是刚才看到的。') : null,
      gatewayCheck(g), g.installed ? null : todoPart(ownText, mine, tools),
      live ? null : last, g.installed ? toolsPart(tools) : null, live ? last : null),
    h('div', {class: 'front-col'},
      g.installed ? h('section', {class: 'part'}, secHead('用谁家的'), inUse(mine), accounts) : toolsPart(tools && tools.length ? tools : null)))];
}

// Everything that would make the Mac refuse to open, said before the owner taps.
function lackings() {
  if (!gate.installed || gateLive()) return [];
  if (autoGate()) return lackAuto();
  const mine = inGate(), has = name => owners && owners.groups.some(g => g.vendor === name && g.items.some(c => c.gateway && !paused(c)));
  const unset = owners ? owners.groups.filter(g => g.items.some(c => c.gateway && c.balance && c.balance.unit === 'CNY') && !poolLimits().some(([pool]) => pool.startsWith('CNY:') && codeName(pool.slice(4)) === g.vendor)).map(g => g.vendor) : [];
  return [owners && !mine.length ? '放进一把自己的账号' : '', owners && mine.length && mine.every(paused) ? '等一把恢复，放进来的现在都暂停着' : '', Array.isArray(gate.tools) && !liveTools().length ? '给一个工具发钥匙' : '',
    known(gate.pending) && gate.pending > 0 ? '等 ' + gate.pending + ' 笔没结完的请求结完' : '', priceOld() && has(priceName()) ? '等技术核对 ' + priceName() + ' 的新价格，或者先把它撤回' : '',
    unset.length ? '让技术定好 ' + unset.join('、') + ' 每天最多花多少，或者先把它撤回' : ''].filter(Boolean);
}

// Not there yet: what is left, in order. Only what the owner can really do now is a button.
function todoPart(ownText, mine, tools) {
  const had = tools ? liveTools() : [], step = (n, done, name, text, run) => h(run ? 'button' : 'div', {class: 'line', onclick: run || null}, h('span', {class: 'state-icon p-' + (done ? 'good' : 'untested')}, done ? glyph('check') : h('b', {}, String(n))),
    h('span', {class: 'line-text'}, h('b', {}, name), h('small', {}, text)), run ? glyph('next') : null);
  const todo = [owners ? [mine.length > 0, '勾出自己的账号', mine.length || swapped().length ? ownText : '两分钟，勾上就行', openOwners] : null,
    tools ? [had.length > 0, '给每个工具发一把钥匙', had.length ? '发了 ' + had.length + ' 把：' + had.map(t => toolName(t.app)).join('、') : '一个工具一把，花多少分开算', () => newTool()] : null,
    [false, '接上总闸', '技术来做，还没接。要先试跑一整天，限额对得上才接'], [false, '花一小笔真钱试一次', '花多少、用哪个工具，到时先问你'], [false, '你来打开', '接好以后，这一页会出现打开的按钮']].filter(Boolean);
  return h('section', {class: 'part'}, secHead('还差 ' + todo.filter(t => !t[0]).length + ' 步'), todo.map(([done, ...rest], i) => step(i + 1, done, ...rest)));
}

function inUse(mine) {
  if (!gate.vendors || typeof gate.vendors !== 'object') return null;
  const names = new Map(Object.entries(gate.vendors).map(([code, v]) => [codeName(code), {active: (v && v.active) || 0, put: 0}]));
  if (owners) for (const g of owners.groups) { const put = g.items.filter(c => c.gateway).length; if (put) names.set(g.vendor, {active: 0, ...names.get(g.vendor), put, off: waitingIn(g)}); }
  const list = [...names].filter(([, v]) => v.active || v.put).sort((a, b) => b[1].active - a[1].active || b[1].put - a[1].put);
  if (!list.length) return owners && mine.length ? null : h('p', {class: 'none'}, '现在没有哪家在用。');
  return [...list.map(([name, v]) => h('div', {class: 'line'}, vendorMark(name), h('span', {class: 'line-text'}, h('b', {}, vendorLabel(name, true)), v.put && v.put !== v.active ? h('small', {}, '放进来 ' + v.put + ' 把' + (v.off ? '，暂停 ' + v.off + ' 把' : '')) : null),
    h('span', {class: 'line-value' + (v.active ? '' : ' faint')}, v.active ? v.active + ' 把在用' : gateLive() ? '暂停' : '没在用'))),
    list.some(([, v]) => v.off) ? h('p', {class: 'foot pause-foot'}, '暂停一般是余额不够、没查到，或者厂商限流。好了会自己接着用，不用重新勾。') : null];
}
const vendorMark = name => mark(entries().find(x => isKey(x) && x.view.vendor === name) || {kind: 'api_key', view: {vendor: name}, base_url: '', label: name});

function toolsPart(tools) {
  if (!tools) return null;
  const list = tools.slice().sort((a, b) => b.active - a.active || toolName(a.app).localeCompare(toolName(b.app)));
  return h('section', {class: 'part'}, secHead('工具', autoGate() ? '' : '新发一把', () => newTool()), list.length ? list.map(toolRow) : h('p', {class: 'none'}, '还没有给哪个工具发过钥匙。'));
}
const spendOf = t => Array.isArray(t.spend) ? t.spend.filter(s => s.pool === 'USD' || usedUp(s)) : null;
function toolRow(t) {
  const spend = spendOf(t);
  return h('button', {class: 'limit tool-use', onclick: () => toolSheet(t.app)}, spend && spend.length ? spend.map((s, i) => {
    const used = usedUp(s), bar = h('i', {class: used >= s.tool_limit * .8 ? 'low' : ''});
    bar.style.width = Math.min(100, used / s.tool_limit * 100) + '%';
    return [h('span', {class: 'limit-line'}, h('span', {}, toolName(t.app) + (s.pool === 'USD' ? '' : '，用 ' + poolName(s.pool).trim())), h('b', {class: used >= s.tool_limit ? 'gone' : ''}, micro(s.pool, used))), h('span', {class: 'track'}, bar),
      h('small', {}, (t.active ? used >= s.tool_limit ? '今天到上限了，明天零点再用' : '今天还能花 ' + micro(s.pool, s.tool_limit - used) : '钥匙已撤销') + '，每天最多 ' + micro(s.pool, s.tool_limit))];
  }) : [h('span', {class: 'limit-line'}, h('span', {}, toolName(t.app)), h('b', {class: 'faint'}, t.active ? '钥匙已发' : '已撤销')), h('small', {}, '今天花了多少：暂无数据')]);
}

// The Mac names the exact place a request goes to; the box in a tool's settings wants the part before that.
// An ending it does not know is shown whole and called that.
const baseOf = a => { const base = a.url.replace(a.protocol === 'anthropic' ? /\/v1\/messages$/ : a.protocol === 'openai' ? /\/(chat\/completions|responses)$/ : /$^/, ''); return {url: base, whole: base === a.url && a.vendor !== 'auto'}; };
const onlyHere = url => /^https?:\/\/(127\.|localhost)/.test(url);
// Which tools can talk to the door as it is. An older one speaks one language only (OpenAI chat completions): Claude Code wants
// Claude's, Codex dropped this one; native() says it has learned both. Cursor goes through its own servers, which cannot reach this house.
const speaks = p => (Array.isArray(gate.addresses) ? gate.addresses : []).some(a => a && (a.protocol === p || (p === 'responses' && /\/responses$/.test(a.url || ''))));
const FITS = {hermes: 'Hermes', 'cherry-studio': 'Cherry Studio', chatbox: 'Chatbox', 'open-webui': 'Open WebUI', cline: 'Cline'};
const cannotUse = app => !autoGate() ? '' : /claude/.test(app) && !speaks('anthropic') && !native() ? '它只认 Claude 格式，网关现在没有' : /codex/.test(app) && !speaks('responses') && !native() ? '新版只认另一种 OpenAI 格式，网关现在没有' : /cursor/.test(app) ? '它要先绕到自己的服务器，连不到家里的地址' : '';
// Claude Code and Codex are started by a small program that came with the gateway: it gives them a home of their own for that one
// time, so the account the owner is signed in with is never read and never changed.
const native = () => !!gate && !!gate.bedrock && Array.isArray(gate.bedrock.models);
const STARTER = '$HOME/Applications/AfuKeyVault-Web/tools/启动.py';
const CLIENT = {claude: {name: 'Claude Code', way: 'messages', first: [/^pplx\/.*sonnet-5[-.]6$/, /sonnet-5[-.]6$/, /sonnet/, /claude/], usual: 'pplx/anthropic/claude-sonnet-5-6'}, codex: {name: 'Codex', way: 'responses', first: [/^gpt-6/, /gpt-6/, /gpt/], usual: 'gpt-6.3-astra'}};
const clientOf = app => autoGate() && native() ? /claude/.test(app) ? 'claude' : /codex/.test(app) ? 'codex' : '' : '';
const niceModel = name => { const bare = String(name || '没说是哪个').replace(/^.*\//, ''), c = bare.match(/^claude-([a-z]+)-(\d+)[-.](\d+)$/), g = bare.match(/^gpt-(\d[\d.]*)(?:-([a-z]+))?$/), o = bare.match(/^gpt-oss-(\d+b)$/); const cap = w => w[0].toUpperCase() + w.slice(1); return c ? 'Claude ' + cap(c[1]) + ' ' + c[2] + '.' + c[3] : g ? 'GPT-' + g[1] + (g[2] ? ' ' + cap(g[2]) : '') : o ? 'GPT OSS ' + o[1].toUpperCase() : /^(qwen|kimi)/.test(bare) ? bare.split('-').map(cap).join(' ') : bare; };
// The exact names that have answered in that tool's own language, the likeliest first.
function speakers(client) {
  const {way, first} = CLIENT[client], seen = new Map(), rank = n => { const at = first.findIndex(t => t.test(n)); return at < 0 ? 9 : at; };
  if (byChannel()) for (const c of everyChannel().all) if ((c.native_states || {})[way] === 'verified' && /^[\w][\w./:-]*$/.test(c.model || '')) seen.set(c.model, codeName(String(c.vendor || '')));
  const list = [...seen].map(([name, vendor]) => ({name, vendor, on: offers(name)})).sort((a, b) => rank(a.name) - rank(b.name) || a.name.localeCompare(b.name));
  return list.some(m => m.on) ? list.filter(m => m.on) : list;
}
function nativeSteps(app, client, token, copyKey) {
  const tool = CLIENT[client], here = autoAddresses().map(a => a.url.match(/^http:\/\/127\.0\.0\.1:(\d{1,5})(\/|$)/)).find(Boolean), list = speakers(client), live = gateLive();
  let pick = (list[0] || {name: tool.usual}).name;
  const line = h('span', {class: 'mono'}), chips = h('div', {class: 'chips wrap', role: 'group', 'aria-label': '用哪个模型'});
  const words = where => 'python3 -B "' + (where || STARTER) + '" ' + client + ' ' + (here ? here[1] : '') + ' ' + pick;
  const paint = () => { line.textContent = words('…/启动.py'); chips.replaceChildren(...list.slice(0, 6).map(m => h('button', {class: 'chip' + (m.name === pick ? ' on' : ''), 'aria-pressed': String(m.name === pick), onclick: () => { pick = m.name; paint(); }}, niceModel(m.name) + '，走 ' + vendorLabel(m.vendor, true)))); };
  paint();
  return [groupBox('三步接上', '', [h('p', {class: 'foot'}, '请在装有启动脚本的客户端运行；远端网关需先建立同端口 SSH 隧道。'),
    h('ol', {class: 'steps fill'}, h('li', {}, h('div', {}, h('b', {}, '拿好这把钥匙'), h('small', {}, token ? '只显示这一次，关掉就看不到了' : '领的时候给过一次，再也看不到。丢了就撤销，重新领一把'), token || null, copyKey || null)),
      h('li', {}, h('div', {}, h('b', {}, '在要干活的文件夹里打开“终端”，粘贴这一句'), h('small', {}, '贴好按回车。文件夹太长，下面用 … 代替，复制的是完整的'), !here ? h('p', {class: 'foot'}, '服务端还没给出地址，过一会儿再来看。') : [h('button', {class: 'line command', 'aria-label': '复制这一句', onclick: () => copyText(Promise.resolve(words()), '已复制')}, h('span', {class: 'line-text'}, line), glyph('copy')), list.length > 1 ? [h('small', {class: 'which'}, '用哪个模型，选了上面那句会跟着变'), chips] : list.length ? h('small', {class: 'which'}, '用的是 ' + niceModel(pick) + '，走 ' + vendorLabel(list[0].vendor, true)) : null])),
      h('li', {}, h('div', {}, h('b', {}, '看到要“网关工具钥匙”，粘贴，再按回车'), h('small', {}, '贴的时候屏幕上什么都不显示，是正常的。先问一句短的，再回这里看花了多少')))),
    list.length ? null : h('p', {class: 'todo'}, live ? '先别急着用：还没有一个模型用 ' + tool.name + ' 的格式试过。试一次要真发一句话，花一点点钱，你点头后技术来试。' : '网关关着，看不到哪个模型试过能用。打开以后再来复制第二步。'),
    list.length && live && !list[0].on ? h('p', {class: 'todo'}, '试通的这几条现在用不了：余额不够、在歇着，或者今天的钱花完了。') : null]),
  groupBox('你现在登录的那个，不受影响', '', [h('p', {class: 'foot'}, '这句只管这一次。平时照常打 ' + client + '，还是你原来的账号，原来的设置也不会动。'),
    h('p', {class: 'foot'}, '退出以后，这次的聊天接不回来，改好的文件都在。网关停了或者钱到上限，它会停下报错，不会悄悄改花你原来的账号。')])];
}

function fillSteps(app, token, copyKey) {
  const client = clientOf(app);
  if (client) return nativeSteps(app, client, token, copyKey);
  const list = autoAddresses(), no = cannotUse(app), models = !token && (modelsOf().length > 0 || (slim() && gate.channel_totals && gate.channel_totals.total > 0));
  return groupBox('怎么填', '', [no ? h('p', {class: 'todo'}, toolName(app) + ' 目前不能直接用：' + no + '。') : null,
    h('p', {class: 'foot'}, app === 'hermes' ? '在终端里输入 hermes model，选“Custom endpoint”，照下面三样填。' : '在工具的设置里新加一个服务商，类型选“OpenAI 兼容”，照下面三样填。'),
    h('ol', {class: 'steps fill'}, h('li', {}, h('div', {}, h('b', {}, '地址'), h('small', {}, '工具里可能叫“接口地址”“API 地址”或者 Base URL'), list.length ? list.map(addressRow) : h('p', {class: 'foot'}, '服务端还没给出地址，过一会儿再来看。'))),
      h('li', {}, h('div', {}, h('b', {}, '钥匙'), h('small', {}, token ? '工具里叫 API Key。只显示这一次，关掉就看不到了' : '领的时候给过一次，再也看不到。丢了就撤销，重新领一把'), token || null, copyKey || null)),
      h('li', {}, h('div', {}, h('b', {}, '模型名'), h('small', {}, byChannel() ? '不知道填什么就填 auto，一字不差' : models ? '一字不差地填，从名单里复制' : '一字不差地填。打开网关以后，在“能用的模型”里复制'), byChannel() ? autoRow('auto', !gateLive() || offers('auto')) : null, models ? h('button', {class: 'line', onclick: () => modelSheet()}, h('span', {class: 'line-text'}, byChannel() ? '指定别的模型' : '看能用的模型'), glyph('next')) : null))),
    h('p', {class: 'foot'}, '填好了连不上，把地址最后的 /v1 去掉再试：有的工具会自己加。哪天突然连不上，先回来看地址变了没有。'), gateLive() && !token ? null : h('p', {class: 'foot'}, '网关现在停着，填好以后回来打开才通。')]);
}

function addressPart(app, fresh) {
  if (autoGate()) return fillSteps(app);
  const list = gate.installed === true && Array.isArray(gate.addresses) ? gate.addresses.filter(a => a && typeof a.url === 'string' && /^https?:\/\//.test(a.url)) : [], wants = /claude/.test(app) ? 'anthropic' : 'openai';
  return groupBox('填在哪', '', list.length ? [h('p', {class: 'foot'}, '在 ' + toolName(app) + ' 的设置里，“接口地址”填下面对应的一条，“钥匙”填' + (fresh ? '上面这把。' : '发给它的那把。')),
    list.slice().sort((a, b) => (b.protocol === wants) - (a.protocol === wants)).map(a => ({...a, ...baseOf(a)})).filter((a, i, all) => all.findIndex(b => b.vendor === a.vendor && b.protocol === a.protocol && b.url === a.url) === i).map(a => field(codeName(a.vendor) + '，' + ({openai: 'OpenAI 格式', anthropic: 'Claude 格式'}[a.protocol] || a.protocol || '') + (a.whole ? '，完整地址' : ''), h('span', {class: 'mono'}, a.url), small('复制地址', 'copy', () => copyText(Promise.resolve(a.url), '已复制地址')))),
    list.some(a => onlyHere(a.url)) ? h('p', {class: 'foot'}, '这是服务器回环地址，远程客户端需使用同端口 SSH 隧道。哪天工具突然连不上，先回来看地址变了没有。') : null,
    gateLive() ? null : h('p', {class: 'foot'}, '网关现在关着，填好也要等你打开才通。')]
    : h('p', {class: 'foot'}, gateLive() ? '服务端还没给出地址，过一会儿再点开看。' : '地址要等网关接上后才有，到时在“聚合网关”里点 ' + toolName(app) + ' 就能看到。'));
}

function toolSheet(app) {
  const t = (gate.tools || []).find(t => t.app === app);
  if (!t) return closeModal();
  const line = (name, value) => h('div', {class: 'cell'}, h('span', {class: 'k'}, name), h('span', {class: 'v'}, value)), spend = spendOf(t);
  present(modal, 'tool', toolName(app), {left: h('button', {class: 'tool', onclick: closeModal}, '关闭')}, [
    spend && spend.length ? spend.map(s => groupBox('今天花的' + (poolName(s.pool) ? '，' + poolName(s.pool) : ''), '', [line('按用量算出来的', micro(s.pool, s.actual)), s.estimated ? line('没拿到用量，先按最多算', micro(s.pool, s.estimated)) : null, s.held ? line('正在用，先占着', micro(s.pool, s.held)) : null, line('每天最多', micro(s.pool, s.tool_limit))]))
      : groupBox('今天花的', '', h('p', {class: 'none'}, '暂无数据')),
    t.active ? addressPart(app) : h('p', {class: 'foot'}, '它的钥匙已经撤销，不能用了。重新发一把，花过的钱接着算，不会清零。'),
    t.active ? h('button', {class: 'remove', onclick: () => revokeTool(app)}, '撤销它的钥匙') : h('button', {class: 'btn', onclick: () => newTool(app)}, '重新发一把')], closeModal, modal.dataset.view !== 'tool');
}

async function revokeTool(app) {
  const version = gate.version;
  if (!await ask({title: '撤销 ' + toolName(app) + ' 的钥匙？', message: '它马上不能再用。' + (gate.installed ? '网关也会先全部停下，要用就再打开一次。' : '') + '花过的钱照样记着。', ok: '撤销', danger: true})) return;
  try {
    const out = await sendGate('tools/revoke', {version, app});
    said_(out.stop_confirmed === false ? toolName(app) + ' 的钥匙撤销了，但总闸没有回话，先别当它停住了。请点“全部停下”。' : toolName(app) + ' 的钥匙撤销了。', out.stop_confirmed === false ? 'bad' : 'good');
  } catch (e) { said_(e.message, 'bad'); }
  closeModal();
  await loadGate();
  if (frame) renderBody();
}

function newTool(app, kept) {
  if (!gate || gate.locked) return;
  const version = gate.version, live = gateLive(), give = autoGate() ? '领' : '发', taken = name => (gate.tools || []).some(t => t.app === name && t.active), note = h('p', {class: 'problem', role: 'alert', hidden: !(kept && kept.note)}, (kept && kept.note) || '');
  const fail = text => { note.textContent = text; note.hidden = !text; };
  const input = h('input', {type: 'text', maxlength: '32', placeholder: '比如 my-app', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false', value: app || ''});
  const chips = h('div', {class: 'chips', role: 'group', 'aria-label': '常用工具'}), paint = () => chips.replaceChildren(...Object.entries(autoGate() ? {...(native() ? {'claude-code': TOOLS['claude-code'], codex: TOOLS.codex} : {}), ...FITS} : TOOLS).filter(([k]) => !taken(k)).map(([k, name]) => h('button', {class: 'chip' + (input.value === k ? ' on' : ''), 'aria-pressed': String(input.value === k), onclick: () => { input.value = k; fail(''); paint(); }}, name))), warn = h('p', {class: 'todo', role: 'status', hidden: true}), look = () => { const no = cannotUse(input.value); warn.textContent = no ? toolName(input.value.replace(/-+$/, '')) + ' 目前不能直接用：' + no + '。' : ''; warn.hidden = !no; };
  input.addEventListener('input', () => { input.value = input.value.toLowerCase().replace(/[\s.]+/g, '-'); paint(); look(); });
  const go = h('button', {class: 'btn', onclick: async () => {
    const name = input.value.replace(/-+$/, '');
    if (!name) return fail('先选一个，或者取个名字。');
    if (!/^[a-z][a-z0-9_-]{0,31}$/.test(name)) return fail('名字只能用英文字母、数字和横线，第一个要是字母。');
    if (taken(name)) return fail(toolName(name) + ' 已经有一把了。要换新的，先撤销旧的。');
    go.disabled = true;
    try {
      const out = await sendGate('tools/create', {version, app: name});
      said_(out.stop_confirmed === false ? '钥匙发了，但总闸没有回话，先别当它停住了。请点“全部停下”。' : live ? give + '了新钥匙，网关先停下了。工具里填好以后，再回来打开。' : '', out.stop_confirmed === false ? 'bad' : '');
      showOnce(name, out.token);
      loadGate();
    } catch (e) {
      await loadGate();
      if (!go.isConnected) return;
      if (e.stale) return newTool(name, {note: e.message});
      if (e.offline && taken(name)) { closeModal(); return said_('钥匙发出去了，但没收到，没法再看。请先撤销 ' + toolName(name) + '，再发一把。', 'bad'), renderBody(); }
      fail(e.message); go.disabled = false;
    }
  }}, (live ? '停下网关，' : '') + give + '钥匙');
  paint(); look();
  const cannot = ['claude-code', 'codex', 'cursor'].filter(cannotUse);
  present(modal, 'form', '给工具' + give + '一把钥匙', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [note, h('p', {class: 'foot'}, '给哪个工具用？一个工具一把，花多少才分得清。' + (autoGate() ? native() ? 'Claude Code、Codex，还有能填“OpenAI 兼容”地址的都行。' : '能填“OpenAI 兼容”地址的都行。' : '')), chips,
    h('div', {class: 'form'}, labelBox('不在上面就取个名字（英文）', input)), warn,
    cannot.length ? groupBox('目前不能直接用', '', cannot.map(k => h('div', {class: 'line cannot'}, h('span', {class: 'line-text'}, h('b', {}, TOOLS[k]), h('small', {}, cannotUse(k)))))) : null, live ? h('p', {class: 'foot'}, '网关正开着。' + give + '新钥匙会先把它全部停下，填好再打开。') : null, go], closeModal, modal.dataset.view !== 'form');
}

// The only time this key is ever seen. It lives in this sheet and nowhere else, and is gone when the sheet closes.
function showOnce(app, token) {
  let copied = false;
  const shut = async () => { if (copied || await ask({title: '还没复制，就这样关掉？', message: '关掉就再也看不到了，只能撤销再发一把。', ok: '关掉', no: '回去复制', danger: true})) closeModal(); };
  const text = h('button', {class: 'token mono', 'aria-label': '钥匙，点一下显示或遮住', onclick: () => text.classList.toggle('mask')}, token);
const copyKey = h('button', {class: 'btn', onclick: async e => { if (await copyText(Promise.resolve(token), '已复制 ' + toolName(app) + ' 的钥匙', e.currentTarget, '浏览器不让复制，请长按上面那串自己复制')) copied = true; }}, glyph('copy'), '复制钥匙');
  present(modal, 'once', toolName(app) + ' 的钥匙', {left: h('button', {class: 'tool', onclick: shut}, '关闭')}, autoGate() ? [fillSteps(app, text, copyKey)] : [
    h('p', {class: 'todo'}, '只显示这一次，关掉就看不到了。'), text, copyKey, addressPart(app, true)], shut, true);
}

// ---------- the door that fills itself: every official key that works goes in; the owner only takes out ----------
// A newer Mac says so by sending auto_official. Whatever it leaves out of its answers is left out of the page.
const autoGate = () => !!gate && gate.installed === true && typeof gate.auto_official === 'boolean';
const agreed = () => (owners && typeof owners.auto_official === 'boolean' ? owners : gate).auto_official;
const isStation = c => { const x = byId(c.id); return !!x && !!x.base_url && relay(x); };
const moneyIn = c => (c.balance && c.balance.micro > 0) || ((byId(c.id) || {view: {balance: {}}}).view.balance || {}).money > 0;
// in: at work or ready; look: goes in by itself, its money is looked at again on opening; wait: a vendor said to slow down;
// price: in, but nobody has checked what that vendor charges; idle: could go in, but only by hand; out: taken out by hand.
function standOf(c) {
  if (c.excluded) return 'out';
  // Nobody knows whose it is until the owner says so. One that could not be used anyway is not worth asking about; one whose
  // money was only looked at too long ago is: it is looked at again, for free, when the owner says yes.
  if (!c.gateway && /待确认/.test(c.reason || '')) return c.eligible || (moneyIn(c) && canLook(c)) ? 'ask' : 'no';
  if (/尚未确认/.test(c.reason || '')) return 'wait';  // open, but its money could not be read just now
  if (c.gateway) return /价表/.test(c.reason || '') ? 'price' : known(c.resting_until) && c.resting_until * 1000 > Date.now() ? 'wait' : 'in';
  if (/^余额已过期/.test(c.reason || '') || (/重新核实/.test(c.reason || '') && moneyIn(c))) return 'look';
  return c.eligible ? 'idle' : 'no';
}
const canLook = c => { const x = byId(c.id); return !!x && x.view.state === 'good' && checkable(x) && UNITS.includes((x.view.balance || {}).unit); };
const HELD = ['in', 'look', 'wait', 'price'];
// Price lists, one per vendor: one that has run out stops that vendor; one about to is said in time.
const pricesOf = () => (Array.isArray(gate.price_warnings) ? gate.price_warnings : []).filter(w => w && typeof w.vendor === 'string' && (w.expired || w.vendor !== 'router' || w.refresh_failed)).map(w => ({...w, name: codeName(w.vendor)}));  // OpenRouter's is fetched again every day by the Mac itself
const priceSay = w => w.expired ? w.name + (w.vendor === 'router' ? ' 的价格还没取到，先不派活。服务端会自动再取。' : ' 的价格表过期了，先不派活，等技术核对新价格。') : w.vendor === 'router' ? w.name + ' 的新价格没取到，先按上次的算。' : w.name + ' 的价格表' + (w.expires_at > 0 ? ' ' + dayText(dayOf(w.expires_at)) : '快') + '到期，要请技术在那之前核对一次。';
function autoGroups() {
  const official = [], stations = [];
  for (const g of owners ? owners.groups : []) {
    const items = g.items.filter(c => c.kind === 'api_key'), theirs = items.filter(c => isStation(c) && byId(c.id).view.state !== 'dead'), own = items.filter(c => !isStation(c));
    if (theirs.length) stations.push({vendor: g.vendor, items: theirs});
    if (!own.length) continue;
    const by = {}; for (const c of own) (by[standOf(c)] = by[standOf(c)] || []).push(c);
    const put = own.filter(c => HELD.includes(standOf(c))), live = gateLive() && Object.entries(gate.vendors || {}).find(([code]) => codeName(code) === g.vendor || code === g.vendor);
    const active = live && live[1] && known(live[1].active) ? live[1].active : null, ready = put.length - (by.price || []).length;
    // The door counts who is at work; the list may not say which ones are resting.
    official.push({vendor: g.vendor, items: own, by, put, active, off: active === null ? (by.wait || []).length : Math.max((by.wait || []).length, ready - active)});
  }
  return {official: official.sort((a, b) => b.put.length - a.put.length || b.items.length - a.items.length), stations};
}
const autoPut = () => autoGroups().official.flatMap(g => g.put);
const backIn = until => { const s = Math.ceil(until - Date.now() / 1000); return s < 60 ? '不到 1 分钟后回来' : s < 3600 ? '约 ' + Math.ceil(s / 60) + ' 分钟后回来' : hhmm(until) + ' 回来'; };
const hhmm = t => { const d = new Date(t * 1000), day = dayOf(t) - today(); return (day === 1 ? '明天 ' : day ? dayText(dayOf(t)) + ' ' : '') + d.getHours() + ':' + String(d.getMinutes()).padStart(2, '0'); };
const NO_WORD = [[/^仅限官方/, c => { const x = byId(c.id); return x && !x.base_url ? '没填网址，不知道是哪家的' : x && !byChannel() && x.watch_requested === false && !relay(x) ? '没开自动检查，网关现在还收不了' : '共享的、会员的或者包月的，不能放'; }], [/^状态不是/, () => '现在不能用，好了自动放进来'], [/^已暂停或作废/, () => '停用了或者作废了'],
  [/重新核实/, () => '没有能花的余额，充值后自动放进来'], [/^没有可用的付费/, () => '只能用免费模型，或者上限用完了'], [/^余额不足，等待/, () => '厂商说余额不够，充值再查过就放回来'], [/^钥匙无效或被拒绝/, () => '厂商说这把钥匙不能用，已经停下'], [/^自动放入已关闭/, () => '自动放入关着'], [/待确认/, () => '现在不能用，好了以后先问你']];
const noWord = c => { const hit = NO_WORD.find(([test]) => test.test(c.reason || '')); return hit ? hit[1](c) : plain(c.reason).replace(/。$/, '') || '现在不能放'; };

// Any change here shuts the door on the Mac. Said first when it is open, and said again afterwards with the way back.
async function changeGate(action, body, {title, message, ok}, done, first) {
  if (busy.has('own') || busy.has('door')) return false;
  const live = gateLive();
  if ((live || message) && !await ask({title, message: [message, live ? '网关会先全部停下，改好以后要你亲手重新打开。' : ''].filter(Boolean).join(''), ok, no: '先不改', careful: true})) return false;
  busy.add('own'); said_(''); renderBody();
  let good = false;
  try {
    if (first) await first();
    for (const one of [].concat(body)) await sendGate(action, {version: gate.version, ...one}).then(out => { if (out.version) gate = {...gate, version: out.version}; });
    good = true; said_(done + (live ? '网关已经全部停下，看一眼没问题，就点“重新打开”。' : '看一眼没问题，就可以打开网关。'), 'good');
  } catch (e) { said_(e.stale || e.offline || e.said ? e.message : '没改成：' + limitWord(e.message), 'bad'); }
  busy.delete('own');
  await loadGate();
  if (frame) { renderBody(); if (pushed && pushed.gate) frame.scroll.scrollTop = 0; else toast(gateSaid ? gateSaid.text : '', good ? 'good' : 'bad'); }
  return good;
}
const limitWord = text => /单工具|单个工具|每个工具|最高|总额/.test(text) ? '每个工具的不能比加起来的高，加起来的也不能超过最高限额' + (known(gate && gate.limit_max) ? '（' + gate.limit_max / 1e6 + ' 元或者 ' + gate.limit_max / 1e6 + ' 美元）' : '') + '。' : /整数/.test(text) ? '上限要填大于零的数。' : (([test, word]) => word)(NO_WORD.map(([test, word]) => [test, word]).find(([test]) => test.test(text)) || ['', null]) ? noWord({reason: text}) + '。' : plain(text);

const switchAuto = () => agreed() ? changeGate('auto', {enabled: false}, {title: '关掉自动放入？', message: '关掉后，只留你亲手放进去的，其余都会拿出来。', ok: '关掉'}, '自动放入关掉了。')
  : changeGate('auto', {enabled: true}, {title: '打开自动放入？', message: '', ok: '打开'}, '自动放入打开了，官方能用的都会进来。你拿掉的不会回来。');
const takeOut = c => changeGate('batch', {changes: [{id: c.id, owned: true, gateway: false}]}, {title: '拿掉 ' + ownName(c) + '？', message: '', ok: '停下并拿掉'}, '拿掉了 ' + ownName(c) + '，不会自动回来。');
// The Mac takes a key in only on a balance not older than five minutes. Looking is free, and is done after the owner's yes.
async function lookAgain(c) {
  let why = '';
  said_('正在免费查一次余额…'); renderBody();
  try { await freeTest(byId(c.id)); } catch (e) { if (e.offline) throw e; why = /今天已检查/.test(e.message) ? '这把的余额今天已经查过一次，要等明天再查过才能放。' : ''; }
  await readGate();
  const now = gateRows().find(x => x.id === c.id);
  if (!now || !now.eligible) throw Object.assign(new Error(why || '刚免费查了一次余额，现在还用不了，先没放。'), {said: true});
}
async function putBack(c) {
  const asks = standOf(c) === 'ask', name = ownName(c);
  return changeGate('batch', {changes: [{id: c.id, owned: true, gateway: true}]}, asks ? {title: name + ' 是你自己付钱的吗？', message: '别人的、合租的不要放：花的是别人的钱，你聊的内容也会进别人的账号。', ok: '是我的，放进来'} : {title: '放回 ' + name + '？', message: '', ok: '停下并放回'},
    (c.excluded ? '放回了 ' : '放进来了 ') + name + '。', !c.eligible && canLook(c) ? () => lookAgain(c) : null);
}

const toggle = (label, on, run, off) => h('button', {class: 'toggle', role: 'switch', 'aria-checked': String(on), 'aria-label': label, disabled: !!off, onclick: run});
const flagLine = (label, text, control) => h('div', {class: 'line flag'}, h('span', {class: 'line-text'}, h('b', {}, label), text ? h('small', {}, text) : null), control);

function lackAuto() {
  const pending = known(gate.pending) && gate.pending > 0;
  return [!liveTools().length ? '给一个工具领钥匙' : '', owners && !autoPut().length && !awsOn() ? '等有一把能用的官方钥匙' : '', pending ? '等 ' + gate.pending + ' 笔没结完的请求结完' : '', gate.price_expired === true ? '等技术重新核对价格' : ''].filter(Boolean);
}

const STOPPED = [[/^AWS 拒绝当前出口/, 'AWS 不让从现在的出口用。先确认出口在美国，钥匙没坏'], [/^AWS 账号未开此型号/, '这个 AWS 账号没开这个型号，换一个型号。钥匙没坏'], [/^余额复核未完成/, '有的余额没查到，那几把先歇着'], [/^授权续期失败/, '总闸和钥匙库没对上，全停了。看一眼没问题就重新打开'], [/^授权到期或转发进程退出/, '转发程序停了，所以全停了。看一眼没问题就重新打开'], [/^响应安全校验失败/, '厂商的回答不对劲，为了安全全停了。看一眼再重新打开'],
  [/^记账失败/, '有一笔账没记上，全停了。先请技术核对账本，再打开'], [/^流式响应中断/, '有一次回答断在半路，这笔钱先按最多算'], [/^总闸无法确认授权/, '总闸没能确认钥匙，没打开'], [/^余额不足，已暂停/, '有一把余额不够，那把先停了'], [/^钥匙无效或被拒绝/, '有一把被厂商拒绝了，那把先停了'], [/^厂商限流/, '厂商嫌太快，歇一会儿自动接着用'], [/^该模型账户等级不足/, '有一把的账号等级不够用这个模型，那条渠道先停了'], [/^该模型没有访问权限/, '有一把没权限用这个模型，那条渠道先停了'], [/^模型过载/, '厂商那边太忙，歇一会儿自动接着用'], [/^没有可用渠道/, '那一刻没有能用的渠道：没试过、没试通，或者余额要重查']];
const stoppedWord = text => (STOPPED.find(([test]) => test.test(text)) || ['', plain(text).replace(/。$/, '')])[1];
function autoPage() {
  const g = gate, live = gateLive(), fault = g.state === 'fault', lacking = live ? [] : lackAuto(), changed = !!gateSaid || !!g.last_failure || (g.today || []).length > 0, wait = busy.has('stop') || busy.has('door') || busy.has('own');
  const stop = h('button', {class: 'btn stop' + (live ? ' light' : ''), disabled: busy.has('stop'), onclick: stopAll}, busy.has('stop') ? [h('i', {class: 'spin'}), '正在停…'] : [icon('stop'), live || fault ? '全部停下' : '再停一次']);
  const spent = poolLimits().filter(([pool]) => poolSpent(pool)).map(([pool]) => micro(pool, poolSpent(pool)));
  const top = [h('div', {class: 'main-switch'}, h('p', {class: 'say'}, h('i', {class: 'dot ' + (live ? 's-good' : fault ? 's-dead' : '')}), live ? '开着' + (spent.length ? '，今天花了 ' + spent.join(' 和 ') : Array.isArray(g.today) ? '，今天还没花钱' : '') : fault ? '总闸出了故障' : '关着'),
      toggle('总开关', live, live ? stopAll : reopen, wait || (!live && lacking.length > 0) || fault)),
    h('p', {class: 'said'}, live ? '总开关开着，只有接入并获授权的工具才会从这里走。' : fault ? '先别当它停住了。点一下“全部停下”，还是这样就找技术处理。' : lacking.length ? '工具现在用不了，也花不了钱。要打开，还得先：' + lacking.join('；') + '。' : '总开关关着，工具用不了，也花不了钱。'),
    live || fault || (gateSaid && gateSaid.kind === 'bad') ? stop : lacking.length ? null : h('button', {class: 'btn', disabled: wait, onclick: reopen}, busy.has('door') ? [h('i', {class: 'spin'}), '正在核对…'] : changed ? '重新打开' : '打开网关')];
  const last = g.last_failure ? h('section', {class: 'part'}, secHead('最近一次停下或出错'), h('p', {class: 'why-last'}, stoppedWord(g.last_failure)), live ? h('p', {class: 'foot'}, '这是上一次的事，现在开着。') : null) : null;
  return [pageTop('聚合网关', top, {cls: live ? '' : fault ? 'short' : 'plain'}),
    h('div', {class: 'page-in two'}, h('div', {class: 'front-col'}, saidBox(), askCount() && !wide.matches ? h('button', {class: 'part ask-line', onclick: () => { const at = frame.body.querySelector('.asking'); if (at) at.scrollIntoView({block: 'center', behavior: 'smooth'}); }}, h('span', {}, '有 ' + askCount() + ' 把等你确认是不是自己的'), glyph('next')) : null,
      g.price_expired === true ? h('p', {class: 'door-said bad', role: 'status'}, '价格需要重新核对，已经停止派活。技术核对完就恢复。') : null,
      g.unread ? h('p', {class: 'door-said bad', role: 'alert'}, '现在读不到最新情况，下面是刚才看到的。') : null,
      gatewayCheck(g), ledgerWeek(g), usePart(), spentPart(), toolsPart(Array.isArray(g.tools) && g.tools.length ? g.tools : null), wide.matches ? null : awsPart(), channelPart(), last),
    h('div', {class: 'front-col'}, askPart(), autoPart(), wide.matches ? awsPart() : null, stationPart()))];
}

// What a tool needs to be told: where to go, with which key, and the name of a model.
const autoAddresses = () => (Array.isArray(gate.addresses) ? gate.addresses : []).filter(a => a && typeof a.url === 'string' && /^https?:\/\//.test(a.url)).map(a => ({...a, ...baseOf(a)}));
const whereWord = url => onlyHere(url) ? '本机或已建立 SSH 隧道的工具，填这个' : '手机和别的电脑，填这个。要连着 Tailscale';
const addressRow = a => h('button', {class: 'line address', 'aria-label': '复制地址 ' + a.url, onclick: () => copyText(Promise.resolve(a.url), '已复制地址')}, h('span', {class: 'line-text'}, h('span', {class: 'mono'}, a.url), h('small', {}, whereWord(a.url))), glyph('copy'));
const makersWord = list => { const names = FAMOUS.filter(n => list.some(m => m.maker === n)); return names.length ? names.slice(0, 3).join('、') + (names.length > 3 ? ' 等' : '') : '点开复制名字'; };
function usePart() {
  const list = autoAddresses(), models = modelsOf(), untried = slim() && gate.channel_totals && gate.channel_totals.total > 0;
  return h('section', {class: 'part'}, secHead('填到工具里', list.length ? '点一下就复制' : ''), list.length ? list.map(addressRow) : h('p', {class: 'none'}, '服务端还没给出地址，过一会儿再来看。'), autoRows(),
    models.length || untried ? h('button', {class: 'line', onclick: () => modelSheet()}, h('span', {class: 'line-text'}, h('b', {}, byChannel() ? '指定一个模型' : '能用的模型'), h('small', {}, models.length ? makersWord(models) : '点开看有哪些')), h('span', {class: 'line-value faint'}, byChannel() ? triedOf(models).length + ' 个试过' : models.filter(m => m.on).length + ' 个'), glyph('next'))
      : gate.models && typeof gate.models === 'object' ? h('div', {class: 'line'}, h('span', {class: 'line-text'}, h('b', {}, '能用的模型'), h('small', {}, gateLive() ? '现在一个都没有：钥匙都在歇着，或者今天的钱花完了' : '打开网关以后，这里会列出来'))) : null,
    h('div', {class: 'door-do'}, h('button', {class: 'btn' + (liveTools().length ? ' soft' : ''), onclick: () => newTool()}, icon('key'), '给工具领一把钥匙')));
}

// ---------- channels: which key at which vendor can answer for a model, and whether it ever has ----------
const byChannel = () => !!gate && !!gate.channel_summary && typeof gate.channel_summary === 'object' && !Array.isArray(gate.channel_summary);
const AUTO_NAME = {auto: ['自动挑', '又便宜又快又稳的先用，平时填它'], 'auto-best': ['自动挑最强的', '先用最好的模型，花得多一些']};
const WAY = {verified: ['试过能用', 'good'], pending: ['还没试过', 'untested'], first_use: ['没试过，点名才试', 'untested'], expired: ['过期了，要重新试', 'untested'], failed: ['试了不行，先停用', 'dead'], testing: ['正在试', 'untested'], tier: ['账号等级不够', 'arrears'], permission: ['没权限用这个', 'arrears'], cooldown: ['歇着', 'limited']};
const wayWord = c => (c.only ? c.only + ' ' : '') + (c.state === 'cooldown' && known(c.resting_until) && c.resting_until * 1000 > Date.now() ? '歇着，' + backIn(c.resting_until) : (WAY[c.state] || ['说不准'])[0]);
// A channel nobody has tried in plain chat may well have answered Claude Code or Codex in their own language; then that counts, and is said.
const SPOKEN = {messages: 'Claude Code', responses: 'Codex'}, NEW_WAY = ['pending', 'first_use'], WAYS = ['verified', 'cooldown', 'testing', 'tier', 'permission', 'failed', 'expired', 'pending', 'first_use'];
const wayOf = c => { const own = NEW_WAY.includes(c.state) && c.native_states && typeof c.native_states === 'object' ? Object.entries(c.native_states).filter(([k, s]) => SPOKEN[k] && !NEW_WAY.includes(s) && WAYS.includes(s)).sort((a, b) => WAYS.indexOf(a[1]) - WAYS.indexOf(b[1]))[0] : null; return own ? {...c, state: own[1], only: SPOKEN[own[0]]} : c; };
function channelsOf(name, from = gate) {
  const raw = from && from.channel_summary && typeof from.channel_summary === 'object' && Object.prototype.hasOwnProperty.call(from.channel_summary, name) ? from.channel_summary[name] : null;
  if (!raw || typeof raw !== 'object') return null;
  const list = (Array.isArray(raw.channels) ? raw.channels : []).filter(c => c && typeof c === 'object').map(wayOf);
  return {...raw, channels: list, verified: list.filter(c => c.state === 'verified').length, vendors: [...new Set(list.map(c => codeName(String(c.vendor || ''))).filter(Boolean))], mixed: raw.line === 'aggregate'};
}
// The same key and model turns up under several names; it is one channel.
function everyChannel() {
  const seen = new Map();
  for (const name of Object.keys(gate.channel_summary)) for (const c of (channelsOf(name) || {channels: []}).channels) seen.set(c.entry_id + ' ' + c.model, c);
  const by = {}; for (const c of seen.values()) by[c.state] = (by[c.state] || 0) + 1;
  return {by, all: [...seen.values()]};
}
// Whose model it is when the name does not start with the maker: the gateway's own short names, and the ones a reseller renamed.
const homeName = name => { const bare = name.replace(/^pplx\//, ''), own = bare.replace(/^perplexity\//, ''), hit = [['claude', 'anthropic'], ['gpt', 'openai'], ['gemini', 'google'], ['deepseek', 'deepseek'], ['glm', 'z-ai']].find(([w]) => own.startsWith(w)); return hit && !own.includes('/') ? hit[1] + '/' + own : bare; };
// The models that have answered. A name whose work is already counted under a shorter one is not said twice.
const triedOf = list => { const good = list.filter(m => m.tried), inside = new Set(good.filter(m => m.s.mixed).flatMap(m => m.s.channels.map(c => c.model).filter(n => n !== m.name))); return good.filter(m => !inside.has(m.name)).sort((a, b) => b.s.mixed - a.s.mixed || b.s.verified - a.s.verified); };
const pace = c => [c.success_rate === 0 ? '最近没成功过' : known(c.success_rate) ? '成功 ' + Math.round(c.success_rate * 100) + '%' : '', known(c.latency_ms) ? (c.latency_ms < 950 ? Math.max(.1, c.latency_ms / 1000).toFixed(1) : (Math.round(c.latency_ms / 100) / 10)) + ' 秒答完' : ''].filter(Boolean).join('，');
const autoRow = (name, on) => h('button', {class: 'line auto-name', 'aria-label': '复制 ' + name, onclick: () => copyText(Promise.resolve(name), '已复制 ' + name)}, h('span', {class: 'line-text'}, h('span', {class: 'mono'}, name), h('small', {}, AUTO_NAME[name].join('：') + (on ? '' : '。现在还没有试过能用的，用不了'))), glyph('copy'));
const offers = (name, from = gate) => !!from.models && typeof from.models === 'object' && Object.prototype.hasOwnProperty.call(from.models, name);
const autoRows = () => byChannel() ? Object.keys(AUTO_NAME).map(n => autoRow(n, !gateLive() || offers(n))) : [];

// How many can really be used, how many nobody has tried, and what is not open at all.
const SHUT = {'pplx-sonar/sonar': ['Perplexity 联网搜索（Sonar）', '联网一次另收一次钱，要花多少算不准'], 'pplx-agent/research': ['Perplexity 深入研究（Agent）', '它自己决定搜几次、用几次工具，花多少没个头']};
function shutRows() {
  const list = gate.blocked_models && typeof gate.blocked_models === 'object' ? Object.entries(gate.blocked_models) : [];
  return list.map(([name, why]) => h('div', {class: 'line shut-model'}, h('span', {class: 'line-text'}, h('b', {}, (SHUT[name] || [name])[0]), h('small', {}, SHUT[name] ? SHUT[name][1] : plain(String(why || '')).replace(/。$/, ''))), h('span', {class: 'line-value faint'}, '暂不开放')));
}
function channelPart() {
  if (!byChannel()) return null;
  const {by, all} = everyChannel(), n = k => by[k] || 0, wait = n('pending') + n('expired'), bad = n('failed') + n('tier') + n('permission'), say = [n('verified') ? '' : '一条试过的都没有', wait ? '待实测 ' + wait + ' 条' : '', n('cooldown') ? '歇着 ' + n('cooldown') + ' 条' : '', n('testing') ? '正在试 ' + n('testing') + ' 条' : '', bad ? '试了不行 ' + bad + ' 条' : ''].filter(Boolean), shut = shutRows();
  if (slim()) {
    const t = gate.channel_totals && known(gate.channel_totals.total) ? gate.channel_totals : null, left = t && known(t.untested) ? t.untested : 0;
    if (!t && !all.length && !shut.length) return null;
    const rest = [left ? '没试过 ' + left + ' 条' : '', n('cooldown') ? '歇着 ' + n('cooldown') + ' 条' : '', n('testing') ? '正在试 ' + n('testing') + ' 条' : '', n('expired') ? '过期要重试 ' + n('expired') + ' 条' : '', bad ? '试了不行 ' + bad + ' 条' : ''].filter(Boolean);
    return h('section', {class: 'part channels'}, secHead('渠道', t && t.total ? '一把钥匙配一个模型算一条' : ''), !(t && t.total) && !all.length ? h('p', {class: 'none'}, gateLive() ? '暂无数据。' : '打开网关以后才看得到。') : [h('p', {class: 'say'}, n('verified') ? n('verified') + ' 条试过能用' : '还没有试过能用的'), rest.length ? h('p', {class: 'verdict-line'}, rest.join('，') + '。') : null,
        left ? h('p', {class: 'foot'}, '没试过的，自动挑不会用。试一次要真发一句话，花一点点钱，你点头后技术来试。OpenRouter 上冷门的，工具点名要，才会试第一次，也可能收费。') : null,
        h('button', {class: 'line', onclick: () => modelSheet()}, h('span', {class: 'line-text'}, '看全部模型'), glyph('next'))], shut);
  }
  if (!all.length && !shut.length) return null;
  return h('section', {class: 'part channels'}, secHead('渠道', all.length ? '一把钥匙配一个模型算一条' : ''), !all.length ? h('p', {class: 'none'}, gateLive() ? '暂无数据。' : '打开网关以后才看得到。') : [h('p', {class: 'say'}, n('verified') ? n('verified') + ' 条试过能用' : '还没有试过能用的'),
      h('p', {class: 'verdict-line'}, (n('verified') ? say : say.slice(1)).join('，') + (say.length > (n('verified') ? 0 : 1) ? '。' : '')), wait ? h('p', {class: 'foot'}, '待实测的，自动挑不会用。试一次要真发一句话，花一点点钱，你点头后技术来试。') : null,
      n('first_use') ? h('p', {class: 'foot'}, 'OpenRouter 上另有 ' + n('first_use') + ' 条冷门的，只有工具点名要，才会试第一次，也可能收费。') : null], shut);
}
const levelWord = {none: '关掉', minimal: '极少', low: '少', medium: '中', high: '多', xhigh: '很多', max: '最多'};
const tokens = n => n >= 1e4 ? Math.round(n / 1e3) / 10 + ' 万 token' : n + ' token';
function modelDetail(m, back) {
  const s = m.s || {channels: [], vendors: []}, cell = (name, value) => value ? h('div', {class: 'cell'}, h('span', {class: 'k'}, name), h('span', {class: 'v'}, value)) : null, own = 'official/' + m.name;
  const rank = c => WAYS.indexOf(c.state), also = c => c.only || c.state !== 'verified' ? '' : Object.entries(c.native_states || {}).filter(([k, v]) => SPOKEN[k] && v === 'verified').map(([k]) => SPOKEN[k]).join('、'), groups = s.vendors.map(v => ({v, list: s.channels.filter(c => codeName(String(c.vendor || '')) === v).sort((a, b) => rank(a) - rank(b) || (b.success_rate || 0) - (a.success_rate || 0) || (a.latency_ms || 1e9) - (b.latency_ms || 1e9))}));
  const quiet = c => ['pending', 'first_use'].includes(c.state), efforts = Array.isArray(s.reasoning_efforts) ? s.reasoning_efforts : null, yes = v => v === true ? '会' : v === false ? '不会' : '', uses = Array.isArray(s.formats) ? [s.formats.includes('chat/completions') ? '普通聊天工具' : '', ...Object.keys(SPOKEN).filter(k => s.formats.includes(k)).map(k => SPOKEN[k])].filter(Boolean).join('、') || null : null;
  const one = c => { const x = byId(c.entry_id); return h('div', {class: 'line way'}, h('span', {class: 'line-text'}, h('b', {}, x ? named(x) ? title(x) : tail(x) ? '尾号 ' + tail(x) : title(x) : '一把钥匙'), h('small', {}, [pace(c) || (c.only ? '普通聊天还没试过' : '近 7 天没有记录'), also(c) ? also(c) + ' 也试过能用' : ''].filter(Boolean).join('，'))), h('span', {class: 'st'}, h('i', {class: 'dot s-' + (WAY[c.state] || ['', 'untested'])[1]}), wayWord(c))); };
  const body = [h('p', {class: 'mono model-name'}, m.name), h('p', {class: 'said'}, !s.channels.length ? '渠道暂无数据。' : s.channels.length + ' 条渠道，' + (s.verified ? s.verified + ' 条试过能用' : '都还没试过能用')),
    h('button', {class: 'btn', onclick: () => copyText(Promise.resolve(m.name), '已复制 ' + m.name)}, glyph('copy'), '复制模型名'),
    m.on ? null : h('p', {class: 'todo'}, gateLive() ? m.tried ? '现在用不了：试通的那条余额不够、在歇着，或者今天的钱花完了。' : '现在还用不了：没有一条渠道试过能用。' : '网关关着，打开才用得了。'),
    groups.map(({v, list}) => { const shown = list.filter(c => !quiet(c)), rest = list.length - shown.length; return h('section', {class: 'maker'}, h('h3', {}, vendorMark(v), h('span', {}, vendorLabel(v, true)), h('small', {}, list.length + ' 条')), shown.map(one), rest ? h('p', {class: 'foot'}, (shown.length ? '另外 ' + rest + ' 条' : rest > 1 ? '都' : '') + wayWord(list.find(quiet)) + '。') : null); }),
    [efforts, s.tools, s.image, s.context, s.max_output, uses].some(v => v !== null && v !== undefined) ? h('section', {class: 'maker able'}, h('h3', {}, h('span', {}, '它会什么')), s.mixed ? null : cell('接到哪里', uses), cell('用工具', yes(s.tools)), cell('看图', yes(s.image)), s.mixed ? null : cell('按 JSON 格式答', s.json_output === true ? '应该会' : yes(s.json_output)), efforts ? cell('思考深浅', efforts.length ? efforts.map(e => levelWord[e] || e).join('、') : '不能调') : null, cell('一次能读', known(s.context) ? tokens(s.context) : ''), cell('一次能写', known(s.max_output) ? tokens(s.max_output) : ''),
      efforts && efforts.length && s.can_disable === false ? h('p', {class: 'foot'}, '关不掉思考，最少也会想一点。') : null, s.mixed && s.vendors.length > 1 ? h('p', {class: 'foot'}, '这是第一条渠道的本事，换一家可能不一样。') : null) : null,
    m.direct && s.mixed ? h('section', {class: 'maker'}, h('h3', {}, h('span', {}, '只想走官方直连')), h('button', {class: 'line', 'aria-label': '复制 ' + own, onclick: () => copyText(Promise.resolve(own), '已复制 ' + own)}, h('span', {class: 'line-text'}, h('span', {class: 'mono'}, own), h('small', {}, '填这个名字，就不走别家')), glyph('copy'))) : null];
  present(modal, 'models', '模型', {left: h('button', {class: 'tool', onclick: () => back ? back() : closeModal()}, back ? '返回' : '关闭')}, h('div', {class: 'models one'}, body), closeModal, true);
}

const bareName = m => m.name.replace(/^openrouter\/(?=[^/]+\/)/, '');
function modelsOf(from = gate) {
  const raw = from.models, list = Array.isArray(raw) ? raw.map(m => typeof m === 'string' ? {name: m} : {name: m && (m.model || m.name || m.id), vendor: m && m.vendor}) : raw && typeof raw === 'object' ? Object.entries(raw).map(([name, v]) => ({name, vendor: v && typeof v === 'object' ? v.vendor : v})) : [];
  if (byChannel()) return [...list.filter(m => typeof m.name === 'string' && m.name && !AUTO_NAME[m.name] && !/^official\//.test(m.name)).map(m => ({name: m.name, vendor: m.vendor, on: true})),
      ...Object.keys(from.channel_summary).filter(n => !AUTO_NAME[n] && !/^official\//.test(n) && !Object.prototype.hasOwnProperty.call(from.models || {}, n)).map(name => ({name, vendor: '', on: false}))]
    .map(m => { const s = channelsOf(m.name, from), by = s ? s.vendors : [], vendor = by.length === 1 ? by[0] : s && s.mixed ? '' : typeof m.vendor === 'string' && m.vendor !== 'aggregate' ? codeName(m.vendor) : ''; return {...m, direct: offers('official/' + m.name, from), vendor, tried: !!s && s.verified > 0, s, ...madeBy({name: homeName(m.name), vendor})}; })
    .sort((a, b) => b.tried - a.tried || b.on - a.on || bareName(b).localeCompare(bareName(a), 'en', {numeric: true}) || a.name.length - b.name.length);
  const groups = autoGroups().official, works = v => { const g = groups.find(g => g.vendor === codeName(v) || g.vendor === v); return !owners || !v || (!!g && (g.active === null ? g.put.some(c => standOf(c) !== 'price') : g.active > 0)); };
  return list.filter(m => typeof m.name === 'string' && m.name).map(m => ({...m, vendor: typeof m.vendor === 'string' ? codeName(m.vendor) : '', on: works(m.vendor)})).map(m => ({...m, ...madeBy(m)})).sort((a, b) => b.on - a.on || bareName(b).localeCompare(bareName(a), 'en', {numeric: true}) || a.name.length - b.name.length);  // the newest of a line first
}
// Whose model it is, read off its name; the door may still go through somebody else (OpenRouter) to reach it.
const MAKERS = {anthropic: ['Claude', 'Anthropic'], openai: ['OpenAI', 'OpenAI'], google: ['Gemini', 'Gemini'], deepseek: ['DeepSeek', 'DeepSeek'], 'x-ai': ['Grok', 'xAI'], moonshotai: ['Kimi', 'Kimi'], qwen: ['通义千问', '阿里百炼'], 'z-ai': ['智谱 GLM', '智谱 GLM'], minimax: ['MiniMax', 'MiniMax'],
  mistralai: ['Mistral', 'Mistral'], meta: ['Meta', ''], 'meta-llama': ['Meta', ''], tencent: ['腾讯混元', '腾讯混元'], baidu: ['百度文心', '百度千帆'], bytedance: ['豆包', '火山方舟'], 'bytedance-seed': ['豆包', '火山方舟'], nvidia: ['NVIDIA', 'NVIDIA'], perplexity: ['Perplexity', 'Perplexity']};
const FAMOUS = ['Claude', 'OpenAI', 'Gemini', 'DeepSeek', '通义千问', '智谱 GLM', 'Kimi', 'Grok'];
const OTHER_MAKER = '其他厂家';
function madeBy(m) {
  const at = bareName(m).match(/^([^/]+)\//), known_ = at ? MAKERS[at[1].toLowerCase()] : Object.values(MAKERS).find(([, vendor]) => vendor === m.vendor);
  return known_ ? {maker: known_[0], brand: known_[1] || known_[0]} : at || !m.vendor ? {maker: OTHER_MAKER, brand: ''} : {maker: vendorLabel(m.vendor, true), brand: m.vendor};
}
// Which few to show first. Nobody tells the page, so it goes by the name: the maker's own key first, then full-size ones
// before small ones, then the higher version; dated copies, trials and special editions never. One of each line.
function leading(list) {
  const bare = m => m.name.replace(/^.*\//, '').toLowerCase(), version = n => { const hit = n.replace(/\d+(\.\d+)?[bt]\b/g, '').match(/\d+(?:\.\d+)?/); return hit && +hit[0] < 100 ? +hit[0] : 0; }, seen = new Set();
  return list.filter(m => (m.on || m.s) && !/:|preview|exp\b|\d{4}|latest|legal|cyber|guard|custom|multi-agent|vision|-vl|chat/.test(bare(m)))
    .map(m => ({m, own: m.vendor === m.brand, small: /mini|nano|lite|flash|small|haiku|air|\d+b\b/.test(bare(m)), v: version(bare(m)), line: bare(m).replace(/v?\d+(\.\d+)?/g, '').replace(/-+/g, '-').replace(/-(pro|prime|fast)$/, '')}))
    .sort((a, b) => !!b.m.tried - !!a.m.tried || b.own - a.own || a.small - b.small || b.v - a.v || a.m.name.length - b.m.name.length || a.m.name.localeCompare(b.m.name)).filter(x => !seen.has(x.line) && seen.add(x.line)).slice(0, 3).map(x => x.m);
}
function modelGroups(from = gate) {
  const by = new Map();
  for (const m of modelsOf(from)) { const g = by.get(m.maker) || {maker: m.maker, brand: m.brand, list: []}; g.list.push(m); by.set(m.maker, g); }
  const rank = g => g.maker === OTHER_MAKER ? 99 : FAMOUS.includes(g.maker) ? FAMOUS.indexOf(g.maker) : 50;
  return [...by.values()].sort((a, b) => rank(a) - rank(b) || b.list.length - a.list.length || a.maker.localeCompare(b.maker, 'zh'));
}
function modelSheet(was) {
  const odd = (Array.isArray(gate.price_warnings) ? gate.price_warnings : []).find(w => w && w.invalid_models > 0), unread_ = odd ? '另有 ' + odd.invalid_models + ' 个模型的价格看不明白，没列进来。' : '';
  // The short state names only what has been tried; the rest comes when this is open, and stays as it was read until it is opened again.
  const whole = slim(), long = () => whole ? roll || gate : gate; let groups = modelGroups(long()), all = groups.flatMap(g => g.list), late = '';
  const open = new Set(), list = h('div', {class: 'models'}), input = h('input', {class: 'search', type: 'search', placeholder: '模型名或者厂商', 'aria-label': '找模型', autocomplete: 'off', autocapitalize: 'none', spellcheck: 'false'});
  const again = () => { const at = {words: input.value, open: new Set(open), top: (list.closest('.panel-body') || {}).scrollTop || 0}; return () => modelSheet(at); };
  const tally = m => { const s = m.s; return !s || !s.channels.length ? '' : (s.channels.length > 1 && s.verified ? s.channels.length + ' 条渠道，' + s.verified + ' 条试过能用' : s.verified ? wayWord(s.channels.find(c => c.state === 'verified')) : wayWord(s.channels.slice().sort((a, b) => (b.state === 'cooldown') - (a.state === 'cooldown') || (a.state === 'first_use') - (b.state === 'first_use'))[0])); };
  const through = m => byChannel() ? [m.s && m.s.vendors.length > 1 ? m.s.vendors.map(v => vendorLabel(v, true)).join('、') : m.vendor && m.vendor !== m.brand ? '走 ' + vendorLabel(m.vendor, true) : '', tally(m)].filter(Boolean).join('，') : !m.on ? (m.vendor ? vendorLabel(m.vendor, true) + '，' : '') + '现在没有能用的钥匙' : m.vendor && m.vendor !== m.brand ? '走 ' + vendorLabel(m.vendor, true) : '';
  const oneWay = g => new Set(g.list.map(through)).size === 1 ? through(g.list[0]) : '';
  const row = (m, found, plainly) => byChannel() ? h('div', {class: 'line model'}, h('button', {class: 'model-main', onclick: () => modelDetail(m, again())}, found ? markOf(m) : null, h('span', {class: 'line-text'}, h('span', {class: 'mono'}, m.name), h('small', {}, [found === 'maker' && m.maker !== OTHER_MAKER ? m.maker : '', plainly ? '' : through(m)].filter(Boolean).join('，') || null))),
    h('button', {class: 'copy', 'aria-label': '复制 ' + m.name, title: '复制名字', onclick: () => copyText(Promise.resolve(m.name), '已复制 ' + m.name)}, glyph('copy'))) : h('button', {class: 'line', 'aria-label': '复制 ' + m.name, onclick: () => copyText(Promise.resolve(m.name), '已复制 ' + m.name)}, found ? markOf(m) : null, h('span', {class: 'line-text'}, h('span', {class: 'mono'}, m.name), h('small', {}, [found && m.maker !== OTHER_MAKER ? m.maker : '', plainly ? '' : through(m)].filter(Boolean).join('，') || null)), glyph('copy'));
  const markOf = g => g.brand ? vendorMark(g.brand) : h('span', {class: 'state-icon p-dead', 'aria-hidden': 'true'}, h('b', {}, g.maker === OTHER_MAKER ? '…' : g.maker[0]));
  const block = (g, i) => {
    const lead = i < FAMOUS.length && g.maker !== OTHER_MAKER ? leading(g.list) : [], some = lead.length ? lead : i < FAMOUS.length && g.maker !== OTHER_MAKER ? g.list.slice(0, 3) : [], on = open.has(g.maker), way = oneWay(g), count = g.list.length + ' 个' + (way ? '，都' + way : ''), rest = g.list.filter(m => !some.includes(m)), flip = () => { on ? open.delete(g.maker) : open.add(g.maker); const now = block(g, i); el.replaceWith(now); const again = now.querySelector('[aria-expanded]'); if (again) again.focus({preventScroll: true}); };
    const el = h('section', {class: 'maker'}, some.length ? h('h3', {}, markOf(g), h('span', {}, g.maker), h('small', {}, count)) : h('button', {class: 'line shut', 'aria-expanded': String(on), onclick: flip}, markOf(g), h('span', {class: 'line-text'}, h('b', {}, g.maker)), h('span', {class: 'line-value faint'}, g.list.length + ' 个'), glyph('next')),
      some.map(m => row(m, false, !!way)), on ? rest.map(m => row(m, false, !!way)) : null, some.length && rest.length ? h('button', {class: 'more-toggle', 'aria-expanded': String(on), 'aria-label': g.maker + (on ? ' 收起' : ' 还有 ' + rest.length + ' 个'), onclick: flip}, h('span', {}, on ? '收起' : '还有 ' + rest.length + ' 个'), glyph('next')) : null);
    return el;
  };
  // First the ones that have answered.
  const tried = () => {
    const list_ = triedOf(all), on = open.has(' tried');
    return h('section', {class: 'maker able'}, h('h3', {}, h('span', {}, '试过能用的'), h('small', {}, list_.length ? list_.length + ' 个' : '')), !list_.length ? h('p', {class: 'foot'}, gateLive() ? '还没有。' : '打开网关以后才看得到。') : (on ? list_ : list_.slice(0, 6)).map(m => row(m, true)),
      list_.length > 6 && !on ? h('button', {class: 'more-toggle', onclick: () => { open.add(' tried'); show(); }}, h('span', {}, '还有 ' + (list_.length - 6) + ' 个'), glyph('next')) : null);
  };
  const more = h('div', {class: 'late'});
  const fetchAll = async () => {
    late = 'wait'; show();
    try { await readRoll(); late = ''; groups = modelGroups(roll); all = groups.flatMap(g => g.list); } catch (e) { late = e.offline ? '没连上钥匙库服务器，全部名单没取到。' : '全部名单没取到，先列' + (roll ? '刚才取到的。' : '试过的。'); }
    if (list.isConnected) show();
  };
  const show = () => {
    const words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    more.replaceChildren(...(late === 'wait' ? [h('p', {class: 'foot', role: 'status'}, h('i', {class: 'spin'}), roll ? '正在更新名单…' : '正在取全部名单，先列试过的…')] : late ? [h('p', {class: 'foot'}, late), h('button', {class: 'more-toggle', onclick: fetchAll}, h('span', {}, '再取一次'))] : []));
    if (!words.length) return list.replaceChildren(...[byChannel() ? tried() : null, ...groups.map(block), byChannel() && shutRows().length ? h('section', {class: 'maker able'}, h('h3', {}, h('span', {}, '暂不开放')), shutRows()) : null].filter(Boolean));
    const hit = all.filter(m => { const text = (m.name + ' ' + m.vendor + ' ' + m.maker).toLowerCase(); return words.every(w => text.includes(w)); });
    list.replaceChildren(...hit.slice(0, 50).map(m => row(m, 'maker')), ...(hit.length > 50 ? [h('p', {class: 'foot'}, '还有 ' + (hit.length - 50) + ' 个，多打几个字就能找到。')] : hit.length ? [] : [h('p', {class: 'none'}, '没有叫这个的模型。')]));
  };
  input.addEventListener('input', () => { show(); const body = list.closest('.panel-body'); if (body) body.scrollTop = 0; }); if (was) { input.value = was.words; for (const k of was.open) open.add(k); } show();
  present(modal, 'models', byChannel() ? '模型' : '能用的模型', {left: h('button', {class: 'tool', onclick: closeModal}, '关闭')}, [h('div', {class: 'search-box inset'}, icon('search'), input), h('p', {class: 'foot'}, (byChannel() ? '点开看走哪几家、快不快。右边复制名字。' : '点一下复制名字。每家先列主力，其余点开看。') + (gateLive() ? '' : '网关现在关着，打开才用得了。') + unread_), more, list], closeModal, true);
  if (was) { const body = list.closest('.panel-body'); if (body) body.scrollTop = was.top; }
  if (whole && gateLive() && !(roll && roll.version === gate.version && Date.now() - roll.at < 60000) && !(was && roll)) fetchAll();
}

const poolWord = pool => pool === 'USD' ? '美元' : pool === 'CNY' ? '人民币' : poolName(pool).trim() + '，' + MONEY_NAME[poolUnit(pool)];
function spentPart() {
  const pools = poolLimits();
  if (!pools.length) return null;
  return h('section', {class: 'part'}, secHead('今天花了', gate.limits_editable === true ? '改上限' : '', gate.limits_editable === true ? limitSheet : null), pools.map(([pool, l]) => {
    const used = poolSpent(pool), bar = h('i', {class: used >= l.total_limit * .8 ? 'low' : ''});
    bar.style.width = Math.min(100, (used || 0) / l.total_limit * 100) + '%';
    return h('div', {class: 'limit'}, h('span', {class: 'limit-line'}, h('span', {}, poolWord(pool)), h('b', {class: used >= l.total_limit ? 'gone' : used === null ? 'faint' : ''}, used === null ? '暂无数据' : micro(pool, used))), h('span', {class: 'track'}, bar),
      h('small', {}, (used >= l.total_limit ? '今天到上限了，明天零点再用。' : '一天最多 ' + micro(pool, l.total_limit) + '，') + '每个工具最多 ' + micro(pool, l.tool_limit)));
  }), h('p', {class: 'foot'}, '北京时间零点重新算。' + unsettled()));
}
// ---------- AWS: paid afterwards, so it is never let in by itself. One key and one model at a time, for a day at most ----------
const awsOn = () => !!gate && !!gate.bedrock && known(gate.bedrock.authorized_until) && gate.bedrock.authorized_until * 1000 > Date.now();
const awsModels = () => Array.isArray(gate.bedrock.models) ? gate.bedrock.models.filter(m => typeof m === 'string') : [gate.bedrock.model].filter(Boolean);
const isClaude = m => /claude/.test(m || '');
const awsKeys = () => (Array.isArray(gate.bedrock.choices) ? gate.bedrock.choices : []).filter(c => c && c.id && c.confirmation);
const awsName = c => { const x = byId(c.id); return x ? title(x) : '一把 AWS 钥匙'; };
const awsTail = c => { const x = byId(c.id), id = x && typeof x.username === 'string' ? x.username : ''; return id.length > 8 ? '尾号 ' + id.slice(-4) : ''; };
const AWS_WORD = [[/fable/, '最贵，难活才用'], [/opus/, '比较贵，难活用它'], [/sonnet-5-6$/, '价钱适中，平时用它'], [/sonnet/, '上一版 Sonnet'], [/haiku/, 'Claude 里最便宜，简单活用它'], [/gpt-oss/, '开源模型'], [/gpt-/, 'OpenAI 的'], [/qwen/, '通义千问，写代码的'], [/kimi/, '月之暗面的']];
const awsSay = m => (AWS_WORD.find(([test]) => test.test(m)) || ['', ''])[1];
const awsList = (list, but) => { const own = list.filter(m => isClaude(m) && m !== but), rest = list.filter(m => !isClaude(m) && m !== but); return own.map(m => niceModel(m).replace('Claude ', '')).join('、') + (rest.length ? (own.length ? '。' : '') + '别家的还有 ' + rest.length + ' 个' : ''); };  // in the order the Mac gives them
const AWS_NO = [[/GetFoundationModelAvailability/, 'AWS 不让这把钥匙看模型开没开通。要在 AWS 后台给它加上 Bedrock 的查看权限。'], [/未确认模型权限/, 'AWS 没说这个模型能用。看看账号是不是欠费或者被停了。'], [/协议或区域未就绪/, '这个账号还没开通这个模型。去 AWS 后台的 Amazon Bedrock 里开通，或者换一个模型。这里不会替你签协议。'], [/无法核对 Bedrock/, '没连上 AWS，过一会儿再试。'], [/离线模式/, '现在是离线模式，连不了 AWS。'], [/无法确认全停/, '总闸没有回话，先别当它停住了。请点“全部停下”。'], [/重新登录/, '要重新登录一次才能改。']];
const awsWhy = text => (AWS_NO.find(([test]) => test.test(text)) || ['', plain(text)])[1];

// Whether the one model that is let in has ever answered. Nobody knows while the door is shut.
// A success that carries no time taken is the one of 23 December the owner vouched for: whatever the gateway saw itself has one.
function awsState(model) {
  if (!gateLive()) return ['', '打开网关以后才用得了'];
  const s = channelsOf(model), c = s && s.channels.find(c => c.vendor === 'bedrock');
  if (gate.bedrock.used >= gate.bedrock.daily_limit) return ['arrears', '今天到上限了，明天零点再用'];
  if (!c || ['pending', 'first_use'].includes(c.state)) return ['untested', '还没试过，先不派活'];
  return [(WAY[c.state] || ['', 'untested'])[1], c.state === 'verified' ? c.only || known(c.latency_ms) || Date.now() >= DEC23_ENDS ? '试过能用' : '算 12 月 23 日试过，30 日零点到期' : wayWord({...c, only: ''})];
}
function awsPart() {
  const b = gate.bedrock;
  if (!b || typeof b !== 'object' || !known(b.daily_limit) || !known(b.used)) return null;
  const on = awsOn(), keys = awsKeys(), models = awsModels(), claudes = models.filter(isClaude), mine = keys.find(c => c.selected), off = busy.has('own') || busy.has('door'), max = micro('USD', b.daily_limit);
  const bar = h('i', {class: b.used >= b.daily_limit * .8 ? 'low' : ''}), [tone, word] = on ? awsState(b.model) : ['', ''];
  bar.style.width = Math.min(100, b.used / b.daily_limit * 100) + '%';
  const spent = h('div', {class: 'limit'}, h('span', {class: 'limit-line'}, h('span', {}, '今天花了'), h('b', {class: b.used >= b.daily_limit ? 'gone' : ''}, micro('USD', b.used))), h('span', {class: 'track'}, bar), h('small', {}, (b.used >= b.daily_limit ? '今天到上限了，明天零点再用。' : '') + '每天最多 ' + max + '，也算在“今天花了”的美元里'));
  const cell = (name, value, more) => h('div', {class: 'cell'}, h('span', {class: 'k'}, name), h('span', {class: 'v'}, value, more ? h('small', {}, more) : null));
  if (!on && !keys.length) return h('section', {class: 'part aws'}, h('div', {class: 'line'}, vendorMark('AWS'), h('span', {class: 'line-text'}, h('b', {}, 'AWS'), h('small', {}, '钥匙库里没有能用的 AWS 钥匙')), h('button', {class: 'mini text', onclick: () => otherForm('cloud')}, '放一把')), h('p', {class: 'foot'}, '要 AKIA 开头的长期钥匙，ID 和密钥两样都要。'), b.used > 0 ? spent : null);
  return h('section', {class: 'part aws'}, h('div', {class: 'line flag'}, vendorMark('AWS'), h('span', {class: 'line-text'}, h('b', {}, 'AWS'), h('small', {}, busy.has('aws-off') ? '正在关…' : on ? '开着，' + hhmm(b.authorized_until) + ' 自动关' : '关着，工具用不到它')), toggle('AWS', on, on ? awsOff : () => awsSheet(), off)),
    on ? [cell('用哪把', mine ? awsName(mine) : '一把 AWS 钥匙', mine ? awsTail(mine) : ''), h('div', {class: 'cell'}, h('span', {class: 'k'}, '开的模型'), h('span', {class: 'v'}, niceModel(b.model), h('small', {class: tone === 'untested' || tone === 'arrears' ? 'usage-notice' : ''}, word))), spent,
      gateLive() && tone === 'untested' ? h('p', {class: 'foot'}, '试一次要真发一句话，花一点点钱，你点头后技术来试。') : null,
      h('p', {class: 'foot'}, 'AWS 是先用后付，没有余额兜底。' + '用之前确认出口在美国。'),
      h('button', {class: 'line', disabled: off, onclick: () => awsSheet()}, h('span', {class: 'line-text'}, h('b', {}, '换一把，或者换个模型'), h('small', {}, '一次只能开一个' + (models.some(m => m !== b.model) ? '。' + (claudes.some(m => m !== b.model) ? 'Claude 还有 ' : '') + awsList(models, b.model) : ''))), glyph('next'))]
    : [b.used > 0 ? spent : null, claudes.length ? h('div', {class: 'line'}, h('span', {class: 'line-text'}, h('b', {}, '能选的 Claude'), h('small', {}, awsList(models) + '。一次开一个'))) : null, h('p', {class: 'foot'}, 'AWS 是先用后付，没有余额兜底，所以不会自动放进来，要你亲手打开。用之前确认出口在美国。每天最多 ' + max + '。')]);
}
// Off is one tap and no question, like stopping everything.
async function awsOff() {
  if (busy.has('own')) return;
  busy.add('own'); busy.add('aws-off'); said_(''); renderBody();
  const live = gateLive();
  try {
    await readGate(true);
    await sendGate('bedrock/check', {version: gate.version, enabled: false});
    said_('AWS 关掉了。' + (live ? '网关也先全部停下了，别的工具还要用，就点“重新打开”。' : ''), 'good');
  } catch (e) { said_(e.offline ? '没连上钥匙库服务器，不知道关掉没有。连上后马上再点一次。' : e.stale ? '刚才有变化，AWS 还没关成，请再点一次。' : 'AWS 没关成：' + awsWhy(e.message), 'bad'); }
  busy.delete('own'); busy.delete('aws-off');
  await loadGate();
  if (frame) { renderBody(); if (pushed && pushed.gate) frame.scroll.scrollTop = 0; }
}
// One success is on record from outside the gateway: 23 December 2026. It counts only if the owner says it was this very key with this
// very model, so the tick is never set for them and goes away when either one changes. It runs out on the 30th and cannot be renewed.
const DEC23_ENDS = Date.parse('2026-12-30T00:00:00+08:00');
function awsSheet(kept = {}) {
  const b = gate.bedrock, keys = awsKeys(), models = awsModels(), version = gate.version, live = gateLive(), max = micro('USD', b.daily_limit), on = awsOn();
  if (!keys.length) return closeModal();
  let key = (keys.find(c => c.id === kept.id) || keys.find(c => c.selected) || (keys.length === 1 ? keys[0] : {})).id || '', model = models.includes(kept.model) ? kept.model : on && models.includes(b.model) ? b.model : models.find(m => /claude-sonnet-5-6$/.test(m)) || models.find(m => /sonnet/.test(m)) || models[0];
  const note = h('p', {class: 'problem', role: 'alert', hidden: !kept.note}, kept.note || ''), fail = text => { note.textContent = text; note.hidden = !text; if (text) note.scrollIntoView({block: 'nearest'}); };
  const radio = (picked, name, small_, run) => h('button', {class: 'line choice', role: 'radio', 'aria-checked': String(picked), onclick: run}, h('span', {class: 'line-text'}, h('b', {}, name), small_ ? h('small', {}, small_) : null), picked ? glyph('check') : h('span', {class: 'g'}));
  let same = false;
  const keyBox = h('div', {role: 'radiogroup', 'aria-label': '用哪把'}), pastBox = h('div', {class: 'past'}), modelBox = h('div', {role: 'radiogroup', 'aria-label': '用哪个模型'});
  const paint = () => { keyBox.replaceChildren(...keys.map(c => radio(c.id === key, awsName(c), awsTail(c), () => { if (key !== c.id) same = false; key = c.id; fail(''); paint(); })));
    modelBox.replaceChildren(...models.map(m => radio(m === model, niceModel(m), awsSay(m), () => { if (model !== m) same = false; model = m; paint(); })));
    paintPast(); };
  const paintPast = () => {
    const c = keys.find(c => c.id === key);
    if (!Array.isArray(b.models)) return;
    pastBox.replaceChildren(Date.now() >= DEC23_ENDS ? h('p', {class: 'foot'}, '12 月 23 日那次试成的记录过期了。要重新试一次，才会派活。')
      : h('button', {class: 'line past-line', role: 'checkbox', 'aria-checked': String(same), disabled: !c, onclick: () => { same = !same; paintPast(); pastBox.querySelector('button').focus({preventScroll: true}); }}, h('span', {class: 'tick' + (same ? ' on' : '')}, same ? glyph('check') : null),
        h('span', {class: 'line-text'}, h('b', {}, c ? '12 月 23 日试成的，就是“' + awsName(c) + '”配 ' + niceModel(model) : '先选用哪一把，再看这一条'), h('small', {}, '同一把钥匙、同一个型号才勾，记不清就别勾。勾了就算试过，30 日零点到期；不勾，要先试一次才派活'))));
  };
  const go = h('button', {class: 'btn', onclick: async () => {
    const c = keys.find(c => c.id === key);
    if (!c) return fail('先选用哪一把。');
    if (same && Date.now() >= DEC23_ENDS) { same = false; paintPast(); return fail('12 月 23 日那次记录刚过期，不能再算了。看一眼再点。'); }
    if (busy.has('own')) return;
    busy.add('own'); go.disabled = true; go.replaceChildren(h('i', {class: 'spin'}), '正在跟 AWS 核对…'); fail('');
    try {
      await sendGate('bedrock/check', {version, enabled: true, id: c.id, confirmation: c.confirmation, ...(Array.isArray(b.models) ? {model} : {}), ...(same ? {accept_dec23: true} : {})});
      said_('AWS 打开了，用的是 ' + awsName(c) + '，' + niceModel(model) + '。' + (live ? '网关先全部停下了，' : '') + '看一眼没问题，就点“重新打开”。', 'good');
      busy.delete('own'); if (modal.dataset.view === 'aws') closeModal();
      await loadGate();
      if (frame) { renderBody(); if (pushed && pushed.gate) frame.scroll.scrollTop = 0; }
    } catch (e) {
      busy.delete('own'); await loadGate();
      // Asking already shut the door and took back what was let in before; that has to be said, whatever AWS answered.
      const shut = (live && !gateLive()) || (on && !awsOn()) ? '网关先停下了' + (on && !awsOn() ? '，原来开着的 AWS 也关了' : '') + '。' : '', text = e.stale || e.offline ? e.message : '没打开：' + awsWhy(e.message) + shut;
      if (shut) said_('AWS 没打开。' + shut, 'bad');
      if (frame) renderBody();
      if (go.isConnected) awsSheet({id: key, model, note: text}); else if (!shut) { said_(text, 'bad'); if (frame) renderBody(); }
    }
  }}, on ? '停下并换成这个' : '看清楚了，打开 AWS');
  paint();
  const fact = (name, text) => h('div', {class: 'line fact'}, h('span', {class: 'state-icon p-arrears', 'aria-hidden': 'true'}, h('b', {}, '!')), h('span', {class: 'line-text'}, h('b', {}, name), h('small', {}, text)));
  const fresh = modal.dataset.view !== 'aws';
  present(modal, 'aws', on ? '换 AWS' : '打开 AWS', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [note,
    groupBox('先看清楚', '', [fact('AWS 是先用后付，没有余额兜底', '花多少记在 AWS 账单上，之后从你的卡里扣。从这里走的，每天最多 ' + max + '，到了就停；在别处用这把钥匙花的，这里管不到。'), fact('用之前确认出口在美国', '这几个型号只走 AWS 的美国线路。先看一眼服务器的网络出口是不是美国，不是就先别开。')]),
    groupBox('用哪把', '', keyBox), groupBox('用哪个模型', '一次只能开一个', modelBox), Array.isArray(b.models) ? groupBox('以前试成过吗', '', pastBox) : null,
    h('p', {class: 'foot'}, (live ? '网关会先全部停下，弄好以后要你亲手重新打开。' : '') + '会先跟 AWS 核对开没开通，这一步不发对话。最多开 24 小时，到点自己关。'), go], closeModal, fresh);
  if (kept.note) note.scrollIntoView({block: 'nearest'});
}

function limitSheet() {
  const pools = poolLimits(), note = h('p', {class: 'problem', role: 'alert', hidden: true}), text = n => String(Math.round(n / 1e4) / 100), fields = pools.map(([pool, l]) => {
    const make = v => h('input', {type: 'text', inputmode: 'decimal', autocomplete: 'off', value: text(v)});
    return {pool, was: l, total: make(l.total_limit), tool: make(l.tool_limit)};
  });
  const read = el => { const t = el.value.trim().replace(/^[¥￥$]/, '').replace(/,/g, ''); return /^\d{1,7}(\.\d{1,2})?$/.test(t) && +t > 0 ? Math.round(+t * 100) * 10000 : null; }, fail = t => { note.textContent = t; note.hidden = !t; if (t) note.scrollIntoView({block: 'nearest'}); };
  const go = h('button', {class: 'btn', onclick: async () => {
    const now = fields.map(f => ({...f, a: read(f.total), b: read(f.tool)})), bad = now.find(f => f.a === null || f.b === null), over = now.find(f => f.b > f.a);
    if (bad) return fail(poolWord(bad.pool) + '：要填大于零的数，最多两位小数。');
    if (over) return fail(poolWord(over.pool) + '：每个工具的上限，不能比加起来的还高。');
    const high = known(gate.limit_max) && now.find(f => f.a > gate.limit_max);
    if (high) return fail(poolWord(high.pool) + '：一天最多只能填到 ' + micro(high.pool, gate.limit_max) + '。');
    const diff = now.filter(f => f.a !== f.was.total_limit || f.b !== f.was.tool_limit);
    if (!diff.length) return fail('还没改。');
    const good = await changeGate('limits', diff.map(f => ({pool: f.pool, tool_limit: f.b, total_limit: f.a})), {title: '确定改上限？', ok: '就这么改', message: diff.map(f => poolWord(f.pool) + '：一天最多 ' + micro(f.pool, f.was.total_limit) + ' 改成 ' + micro(f.pool, f.a) + '，每个工具 ' + micro(f.pool, f.was.tool_limit) + ' 改成 ' + micro(f.pool, f.b) + '。').join('')}, '上限改好了。');
    if (good) return closeModal();
    if (gateSaid && gateSaid.kind === 'bad') { fail(gateSaid.text); said_(''); renderBody(); }
  }}, '改上限');
  present(modal, 'limits', '改上限', {left: h('button', {class: 'tool', onclick: closeModal}, '取消')}, [h('p', {class: 'foot'}, '到了上限，工具当天就用不了，第二天零点恢复。今天花过的照样算在里面。'),
    fields.map(f => groupBox(poolWord(f.pool), '', h('div', {class: 'form'}, labelBox('一天最多花多少', f.total), labelBox('每个工具一天最多花多少', f.tool)))), note, h('div', {class: 'door-do'}, go)], closeModal, true);
}

// Keys that work, but nobody has said whose they are: brought in by an AI, in bulk, or with a note that sounds shared.
function askPart() {
  const list = autoGroups().official.flatMap(g => (g.by.ask || []).map(c => [c, g]));
  if (!list.length) return null;
  const all = scrolls['auto:ask'] || list.length <= 5, off = busy.has('own') || busy.has('door');
  return h('section', {class: 'part asking'}, secHead('等你确认', list.length + ' 把'), h('p', {class: 'verdict-line'}, '不知道是谁的，没替你放。是你自己付钱的再放。'),
    (all ? list : list.slice(0, 4)).map(([c, g]) => { const named_ = !ownName(c).startsWith('尾号'); return h('div', {class: 'line'}, vendorMark(g.vendor), h('span', {class: 'line-text'}, h('b', {}, ownName(c)), h('small', {}, [vendorLabel(g.vendor, true), named_ && c.tail ? '尾号 ' + c.tail : '', balanceOf(c), c.source ? sourceWord(c) : ''].filter(Boolean).join('，'))),
      h('button', {class: 'mini text', disabled: off, 'aria-label': '是我的，放进来 ' + ownName(c), onclick: () => putBack(c)}, '是我的')); }),
    all ? null : h('button', {class: 'more-toggle', onclick: () => { scrolls['auto:ask'] = true; renderBody(); }}, h('span', {}, '还有 ' + (list.length - 4) + ' 把'), glyph('next')));
}
const askCount = () => add(autoGroups().official.map(g => (g.by.ask || []).length));

function autoPart() {
  if (!owners) return h('section', {class: 'part'}, secHead('官方钥匙'), h('p', {class: 'none'}, '名单现在读不到，等一会儿再看。'));
  const on = agreed(), {official} = autoGroups(), shown = official.filter(g => g.put.length || g.by.out || g.by.idle), rest = official.filter(g => !shown.includes(g) && g.by.no), put = add(shown.map(g => g.put.length)), out = add(shown.map(g => (g.by.out || []).length)), key = 'auto:rest';
  return h('section', {class: 'part'}, flagLine('官方能用的自动放进来', on ? '你自己的官方钥匙都算。你拿掉的不会回来' : '关着，只用你亲手放进去的', toggle('官方能用的自动放进来', on, switchAuto, busy.has('own') || busy.has('door'))),
    h('p', {class: 'verdict-line'}, (put ? '现在放进来 ' + put + ' 把' : '现在一把都没放进来') + (out ? '，你拿掉了 ' + out + ' 把' : '')),
    pricesOf().filter(w => shown.some(g => g.vendor === w.name && g.put.length)).map(w => h('p', {class: 'foot usage-notice'}, priceSay(w))), shown.map(autoVendor),
    rest.length ? [h('button', {class: 'more-toggle', 'aria-expanded': String(!!scrolls[key]), onclick: () => { scrolls[key] = !scrolls[key]; renderBody(); }}, h('span', {}, '另外 ' + rest.length + ' 家现在没有能放的'), glyph('next')),
      scrolls[key] ? rest.map(g => h('div', {class: 'line'}, vendorMark(g.vendor), h('span', {class: 'line-text'}, h('b', {}, vendorLabel(g.vendor, true)), h('small', {}, mostlyNo(g.by.no))), h('span', {class: 'line-value faint'}, g.by.no.length + ' 把'))) : null] : null);
}
const mostlyNo = list => { const by = {}; for (const c of list) by[noWord(c)] = (by[noWord(c)] || 0) + 1; return Object.entries(by).sort((a, b) => b[1] - a[1]).map(([word, n], i, all) => all.length > 1 ? n + ' 把' + word : word).slice(0, 3).join('；'); };

// How the work is shared out within one vendor, in words; the figure of each key only when the Mac works it out.
const BY_MONEY = ['DeepSeek', 'OpenRouter'];
const shareWord = g => { const n = g.put.filter(c => standOf(c) !== 'price').length; return !n || pricesOf().some(w => w.expired && w.name === g.vendor) ? '价格还没核对，先不派活' : n === 1 ? '只有一把，都用它' : BY_MONEY.includes(g.vendor) ? '按余额分，余额多的多用' : '轮着用，每把差不多'; };
function autoVendor(g) {
  const key = 'auto:' + g.vendor, open = !!scrolls[key], out = (g.by.out || []).length, look = (g.by.look || []).length, idle = (g.by.idle || []).length, order = [...g.put.slice().sort((a, b) => (standOf(a) === 'wait') - (standOf(b) === 'wait') || (b.share || 0) - (a.share || 0) || ((b.balance || {}).micro || 0) - ((a.balance || {}).micro || 0)), ...(g.by.idle || []), ...(g.by.out || [])];
  const unnamed = g.off - (g.by.wait || []).length, facts = [g.put.length ? shareWord(g) : '', g.off ? '歇着 ' + g.off + ' 把' : '', g.by.ask ? '等你确认 ' + g.by.ask.length + ' 把' : '', out ? '拿掉 ' + out + ' 把' : '', idle && !g.put.length ? '有 ' + idle + ' 把能放' : ''].filter(Boolean);
  return h('div', {class: 'auto-vendor'}, h('button', {class: 'line shut', 'aria-expanded': String(open), onclick: () => { scrolls[key] = !open; renderBody(); }}, vendorMark(g.vendor), h('span', {class: 'line-text'}, h('b', {}, vendorLabel(g.vendor, true)), h('small', {}, facts.join('，'))),
      h('span', {class: 'line-value' + (g.put.length ? '' : ' faint')}, g.put.length + ' 把'), glyph('next')),
    open ? h('div', {class: 'auto-keys'}, order.map(c => autoKey(c, g)), unnamed > 0 ? h('p', {class: 'foot usage-notice'}, '有 ' + unnamed + ' 把歇着：余额不够、没查到，或者厂商嫌太快。好了自动接着用。') : null,
      look && !gateLive() ? h('p', {class: 'foot'}, '余额打开时会自动再查一次，不花钱。') : null, blindNote({vendor: g.vendor, can: g.put}) ? h('p', {class: 'foot'}, '官方不说每把是哪个账号的。余额一样的几把，按同一份钱算。') : null, (g.by.no || []).length ? h('p', {class: 'foot'}, '另外 ' + g.by.no.length + ' 把没放：' + mostlyNo(g.by.no) + '。') : null) : null);
}
function autoKey(c, g) {
  const is = standOf(c), money = balanceOf(c) || (is === 'look' && byId(c.id) ? amountText(byId(c.id).view.balance.unit, byId(c.id).view.balance.money) : ''), named_ = !ownName(c).startsWith('尾号');
  const share = (is === 'in' || is === 'look') && g.put.length > 1 && Number.isInteger(c.share) ? c.share < 1 ? '几乎分不到' : '分到约 ' + c.share + '%' : '', off = busy.has('own') || busy.has('door');
  const note = is === 'wait' ? known(c.resting_until) ? '歇着，' + backIn(c.resting_until) : '歇着，余额还没查清，查到自动接着用' : is === 'price' ? '先不派活，等技术核对价格' : is === 'out' ? '已手动拿掉' : is === 'idle' ? '没放进来' : '';
  const known_ = c.channel_summary && typeof c.channel_summary === 'object' && c.gateway ? Object.entries(c.channel_summary).filter(([n]) => !/^official\//.test(n)) : [], works = new Set(known_.flatMap(([, s]) => (s && Array.isArray(s.channels) ? s.channels : []).filter(w => w && wayOf(w).state === 'verified').map(w => w.model))).size, only = known_.length && known_.every(([, s]) => (s && Array.isArray(s.channels) ? s.channels : []).every(w => w && w.state === 'first_use'));
  const tried = !known_.length ? '' : works ? works + ' 个模型试过能用' : only ? '没试过，点名才试' : '待实测，自动挑不用它', unwatched = byChannel() && c.gateway && (byId(c.id) || {}).watch_requested === false ? '没开自动检查' : '';
  return h('div', {class: 'line own no' + (is === 'out' || is === 'idle' ? ' away' : '')}, h('span', {class: 'line-text'}, h('b', {}, ownName(c)), h('small', {}, [named_ && c.tail ? '尾号 ' + c.tail : '', money, share].filter(Boolean).join('，')), tried || unwatched ? h('small', {}, [tried, unwatched].filter(Boolean).join('，')) : null, note ? h('small', {class: is === 'wait' ? 'usage-notice' : ''}, note) : null),
    h('button', {class: 'mini text', disabled: off, 'aria-label': (is === 'out' ? '放回 ' : is === 'idle' ? '放进来 ' : '拿掉 ') + ownName(c), onclick: () => HELD.includes(is) ? takeOut(c) : putBack(c)}, is === 'out' ? '放回' : is === 'idle' ? '放进来' : '拿掉'));
}

function stationPart() {
  const {stations} = autoGroups();
  if (!stations.length) return null;
  const key = 'auto:stations', all = scrolls[key] || stations.length <= 5, list = all ? stations : stations.slice(0, 4);
  return h('section', {class: 'part'}, secHead('中转站', '先不放'), h('p', {class: 'verdict-line'}, '还没通过严格测试，先不放。工具用不到它们。'),
    list.map(g => h('div', {class: 'line'}, vendorMark(g.vendor), h('span', {class: 'line-text'}, h('b', {}, shortName(g.vendor))), h('span', {class: 'line-value faint'}, g.items.length + ' 把'))),
    all ? null : h('button', {class: 'more-toggle', onclick: () => { scrolls[key] = true; renderBody(); }}, h('span', {}, '还有 ' + (stations.length - 4) + ' 家'), glyph('next')));
}

// ---------- which accounts are the owner's own ----------
const WHY_NOT = [[/^余额超过五分钟|^余额还没确认|^钥匙已更换/, () => '余额还没查清，先不能放'], [/^余额没查到/, x => unread(x) ? '官方不给查余额，算不清花销，不能放' : '余额还没查清，先不能放'],
  [/^没查到官方余额/, () => '没查到余额，过一会儿再试'], [/^查询余额超时/, () => '查得太慢，没等到余额，过一会儿再试'], [/^账户已变化/, () => '账号变了，看一眼还是不是你的，再重新勾'],
  [/^只接受开启检查/, x => x && !x.base_url ? '没填网址，不知道是哪家的，不能放' : x && relay(x) ? '中转站的余额没法核实，不能放' : '没开自动检查，或者不是官方的，不能放'], [/^厂商没能确认付费账户/, () => '官方没说这把是哪个账号，不能放'], [/^订阅/, () => '包月套餐的，不能放'], [/^免费账号/, () => '免费账号，不能放'], [/^没有可用余额/, () => '没有能花的余额'], [/^账号欠费/, () => '账号欠费了，充值后再来'], [/^还没查到能用的充值/, () => '只查到赠送的钱，没有充值，不能放'], [/^还不能确定是付费/, () => '看不出充过钱，不能放'], [/^最近检查没通过/, () => '最近一次检查没通过，先不能放']];
const unread = x => !!x && !!x.quota && x.quota.state === 'unsupported';
const whyWord = (why, x) => { const hit = WHY_NOT.find(([test]) => test.test(why || '')); return hit ? hit[1](x) : plain(why).replace(/。$/, '') || '现在不能放'; };
const whyNot = c => whyWord(bareWhy(c), byId(c.id));
const canTick = c => c.eligible || c.can_refresh === true || c.gateway;  // can_refresh: the Mac looks at the money itself when this is saved
const ownName = c => { const x = byId(c.id); return x && named(x) ? title(x) : c.tail ? '尾号 ' + c.tail : x ? title(x) : '没有名字的'; };
const fromSelf = c => c.source === '自己存的';
const sourceWord = c => c.source === '来源待确认' ? '以前存的，没记来源' : c.source;
const swapped = () => gateRows().filter(c => c.gateway_reason);  // the key or its account is not the one the owner said yes to
// Ticked stays ticked. What the list says about money is an old look: the door looks again by itself, so only that is no pause.
const onlyOld = c => /^(余额超过五分钟|余额还没确认|钥匙已更换，请重新检查)/.test(bareWhy(c));
// Open, and as many at work as were put in: whatever the list remembers about money, none of them is waiting.
const allGoing = c => { const g = gateLive() && owners.groups.find(g => g.items.includes(c)), n = g ? g.items.filter(x => x.gateway).length : 0; return !!g && Object.entries(gate.vendors || {}).some(([code, v]) => codeName(code) === g.vendor && v && v.active >= n); };
const paused = c => c.gateway && !c.eligible && !onlyOld(c) && !allGoing(c);
// While it is open the door itself knows how many are at work; closed, there is only the list to go by.
const waitingIn = g => { const put = g.items.filter(c => c.gateway), on = gateLive() && Object.entries(gate.vendors || {}).find(([code]) => codeName(code) === g.vendor); return on && on[1] && known(on[1].active) ? Math.max(0, put.length - on[1].active) : put.filter(paused).length; };
const waiting = () => owners ? add(owners.groups.map(waitingIn)) : 0;
const bareWhy = c => c.gateway_reason && c.reason.startsWith(c.gateway_reason) ? c.reason.slice(c.gateway_reason.length).replace(/^。/, '') : c.reason;
const NAMELESS = ['DeepSeek', 'Kimi'];  // these never say whose account a key belongs to
const blindNote = g => NAMELESS.includes(g.vendor) && g.can.length > 1 ? '官方不说每把是哪个账号的，这几把可能是同一个账号，钱是同一份。网关按最少的那把算，不会加在一起。' : '';
const priceOld = () => !!gate && !!gate.pricing && (gate.pricing.stale === true || !!gate.pricing.warning);
const priceName = () => codeName(gate.pricing.vendor || 'deepseek');
const priceNote = () => priceName() + ' 的价格表' + (/^\d{4}-\d\d-\d\d$/.test(gate.pricing.checked || '') ? '是 ' + gate.pricing.checked.replace(/^\d+-0?(\d+)-0?(\d+)$/, '$1月$2日') + ' 核对的，' : '') + '已经过期，算不准花多少，先不放行。技术核对过新价格就恢复。';
const wanted = c => draft.has(c.id) ? draft.get(c.id) : c.gateway;  // nothing is ever ticked for the owner
const changeOf = c => wanted(c) ? c.owned && c.gateway ? null : {id: c.id, owned: true, gateway: true} : draft.has(c.id) && (c.owned || c.gateway) ? {id: c.id, owned: false, gateway: false} : null;
const setOwn = (c, on) => { draft.set(c.id, on); if (!changeOf(c)) draft.delete(c.id); };
const balanceOf = c => c.balance && known(c.balance.micro) && UNITS.includes(c.balance.unit) ? micro(c.balance.unit, c.balance.micro) : '';

async function tickAll(list) {
  const on = !list.every(wanted), odd = on ? list.filter(c => !wanted(c) && !fromSelf(c)) : [];
  // Imported ones are never swept up in silence: they may be somebody else's.
  const all = !odd.length || await ask({title: odd.length === 1 ? '这把也是你自己的吗？' : '这 ' + odd.length + ' 把也都是你自己的吗？', message: odd.slice(0, 6).map(ownName).join('、') + (odd.length > 6 ? ' 等' : '') + '。它们不是你一把把存的，可能是别人的账号。', ok: '都是我的', no: '先不勾', careful: true});
  for (const c of list) if (!on || all || !odd.includes(c)) setOwn(c, on);
  renderBody();
}

// Saving may take the Mac some ten seconds: it looks at the money of what was ticked, for free. It does not say how far it
// is, so the page shows only what it knows: how many, and how long it has been.
let saving = null;
const savingText = () => (saving.look ? '正在免费查 ' + saving.look + ' 把的余额' : '正在保存') + (Date.now() - saving.from >= 2000 ? '，已经 ' + Math.floor((Date.now() - saving.from) / 1000) + ' 秒' : '…');
async function saveOwn() {
  const changes = gateRows().map(changeOf).filter(Boolean), version = owners && owners.version, put = changes.filter(c => c.gateway).length, out = changes.length - put;
  if (!changes.length || busy.has('own')) return;
  if (gateLive() && !await ask({title: '网关会先全部停下', message: '名单一改，总闸就先停。存好以后看一眼，再重新打开。', ok: '停下并保存', careful: true})) return;
  if (busy.has('own')) return;
  const asked = new Set(changes.filter(c => c.gateway).map(c => c.id));
  busy.add('own'); said_(''); turned.clear();
  saving = {from: Date.now(), look: gateRows().filter(c => asked.has(c.id) && !c.eligible).length};
  const tick = setInterval(() => { const el = document.querySelector('.saving-text'); if (el) el.textContent = savingText(); }, 1000);
  renderBody();
  const refused = list => { for (const r of Array.isArray(list) ? list : []) if (r && asked.has(r.id)) turned.set(r.id, String(r.reason || '')); turnedSeen = false; return turned.size; };
  let good = false;
  try {
    const answer = await sendGate('batch', {version, changes}), no = refused(answer.rejected), did = [put - no ? '放进来 ' + (put - no) + ' 把' : '', out ? '撤回 ' + out + ' 把' : ''].filter(Boolean).join('，');
    good = !no;
    turnedHead = (did ? did + '，已经存好。还有 ' : '有 ') + no + ' 把没放进去：';
    said_(good ? did + '，已经存好。' : turnedHead.replace('：', '，原因写在“哪些是我的账号”里。'), good ? 'good' : 'bad');
  } catch (e) {
    const no = refused(e.rejected);
    turnedHead = no > 1 ? '这 ' + no + ' 把都没放进去：' : '这把没放进去：';
    said_(no ? turnedHead.replace('：', '，原因写在“哪些是我的账号”里。') : e.stale ? '有钥匙刚变过，这次没存。勾的都还在，看一眼再点一次。' : e.offline ? '没连上钥匙库服务器，不知道存没存。连上后看一眼勾选对不对。' : '这次没存：' + whyWord(e.message) + '。', 'bad');
    if (!no) asked.clear();
  }
  // What went in is done with. What may work in a while stays ticked for another tap; the rest does not.
  if (asked.size) { for (const id of [...draft.keys()]) if (!/稍后再试/.test(turned.get(id) || '')) draft.delete(id); }
  else if (good) draft.clear();
  clearInterval(tick); saving = null;
  busy.delete('own');
  if (good && pushed && pushed.mine) pop();
  else if (!(pushed && (pushed.mine || pushed.gate))) toast(gateSaid.text, good ? 'good' : 'bad');  // gone to look at something else meanwhile
  await loadGate();
  if (frame) { renderBody(); if (!good && pushed && pushed.mine) frame.scroll.scrollTop = 0; }
}
// Why each one was left out, by name.
const turnedList = () => { turnedSeen = true; return h('ul', {class: 'alarms turned'}, gateRows().filter(c => turned.has(c.id)).map(c => h('li', {}, h('b', {}, ownName(c)), '：' + whyWord(turned.get(c.id), byId(c.id))))); };

function ownRow(c) {
  const on = wanted(c), now = balanceOf(c), old = !c.eligible && !c.gateway;
  const note = turned.has(c.id) && !busy.has('own') ? '没放进去：' + whyWord(turned.get(c.id), byId(c.id)) : c.gateway_reason ? '换过，要重新勾' : paused(c) ? '先暂停：' + whyNot(c).replace(/，先?不能放$/, '') + '。好了自动接着用' : '', calm = c.gateway && !c.eligible && !paused(c) ? '余额会自动再查，不用管' : c.owned && !c.gateway ? '你认过是自己的，没放进来' : '';
  return h('button', {class: 'line own', role: 'checkbox', 'aria-checked': String(on), 'data-own': c.id, disabled: busy.has('own'), onclick: () => { setOwn(c, !on); renderBody(); const again = frame.body.querySelector('[data-own="' + c.id + '"]'); if (again) again.focus({preventScroll: true}); }},
    h('span', {class: 'tick' + (on ? ' on' : '')}, on ? glyph('check') : null),
    h('span', {class: 'line-text'}, h('b', {}, ownName(c)), h('small', {}, [ownName(c).startsWith('尾号') || !c.tail ? '' : '尾号 ' + c.tail, sourceWord(c)].filter(Boolean).join(' · ')), note ? h('small', {class: 'usage-notice'}, note) : calm ? h('small', {}, calm) : null),
    now ? h('span', {class: 'line-value' + (old ? ' faint' : '')}, now) : null);
}
function cannotRow(c) {
  const gone = draft.get(c.id) === false;
  return h('div', {class: 'line own no'}, h('span', {class: 'line-text'}, h('b', {}, ownName(c)), h('small', {}, [ownName(c).startsWith('尾号') || !c.tail ? '' : '尾号 ' + c.tail, sourceWord(c), balanceOf(c)].filter(Boolean).join(' · ')), c.gateway_reason ? h('small', {class: 'usage-notice'}, '换过，以前勾的不算了') : null, h('small', {class: 'why-not'}, whyNot(c)), c.owned ? h('small', {}, gone ? '保存后就不算你的了' : '你认过是自己的') : null),
    c.owned ? h('button', {class: 'mini text', disabled: busy.has('own'), onclick: () => { gone ? draft.delete(c.id) : draft.set(c.id, false); renderBody(); }}, gone ? '不撤了' : '撤回') : null);
}

function ownersPage() {
  if (!owners) return [pageTop('哪些是我的账号', h('p', {class: 'said'}, '正在读名单…'), {cls: 'plain'})];
  const groups = owners.groups.map(g => { const items = g.items.filter(c => c.kind === 'api_key' || c.owned || c.gateway); return {vendor: g.vendor, can: items.filter(canTick).sort((a, b) => b.gateway - a.gateway || fromSelf(b) - fromSelf(a) || (b.balance ? b.balance.micro : 0) - (a.balance ? a.balance.micro : 0)), not: items.filter(c => !canTick(c))}; }).filter(g => g.can.length + g.not.length);
  const open = groups.filter(g => g.can.length).sort((a, b) => b.can.length - a.can.length), shut = groups.filter(g => !g.can.length).sort((a, b) => b.not.length - a.not.length);
  const later = open.some(g => g.can.some(c => !c.eligible && !c.gateway)), can = add(open.map(g => g.can.length)), imported = open.some(g => g.can.some(c => !fromSelf(c)));
  const foldOf = (g, head, list) => { const key = 'own:' + g.vendor, on = !!scrolls[key]; return [head(on, () => { scrolls[key] = !on; renderBody(); }), on ? list.map(cannotRow) : null]; };
  const mostly = list => { const by = {}; for (const c of list) by[whyNot(c)] = (by[whyNot(c)] || 0) + 1; const top = Object.entries(by).sort((a, b) => b[1] - a[1]); return top[0][0] + (top.length > 1 ? '，等 ' + top.length + ' 种原因' : ''); };
  return [pageTop('哪些是我的账号', [h('p', {class: 'say'}, '自己付钱的就勾上，点保存就放进网关'), h('p', {class: 'said'}, '放进去的，工具才能用。没勾的，网关不会用。' + (gate && gate.installed ? '' : '网关还没启用，现在勾了不会花钱。'))]),
    h('div', {class: 'page-in'}, turned.size && !busy.has('own') ? h('div', {class: 'door-said bad', role: 'alert'}, h('p', {}, turnedHead), turnedList()) : saidBox(),
      swapped().length ? h('p', {class: 'todo again'}, h('span', {}, '有 ' + swapped().length + ' 把换过钥匙或账号，以前勾的不算了。还是你的，就重新勾。')) : null,
      imported ? h('p', {class: 'foot'}, '批量导入的、没记来源的，都没替你勾：可能是别人的账号，放进来花的是别人的钱，也可能哪天突然不能用。认得的再勾。') : null,
      later ? h('p', {class: 'foot'}, '直接勾、直接保存就行。余额旧了的，保存时会免费查一次。') : null,
      open.map(g => {
        const x = vendorLabel(g.vendor, true), all = g.can.every(wanted), picked = g.can.filter(wanted), sums = new Set(picked.filter(c => c.eligible).map(balanceOf));
        return h('section', {class: 'part by-vendor'}, h('h2', {}, h('span', {class: 'vendor-head'}, vendorMark(g.vendor), h('span', {}, x)), g.can.length > 1 ? h('button', {class: 'aside', disabled: busy.has('own'), onclick: () => tickAll(g.can)}, all ? '整家取消' : '整家勾上') : null),
          g.can.map(ownRow), gateLive() && waitingIn({...g, items: g.can}) ? h('p', {class: 'foot usage-notice'}, '放进来的现在有 ' + waitingIn({...g, items: g.can}) + ' 把暂停着。服务端会自动再查，好了接着用。') : null, priceOld() && g.vendor === priceName() ? h('p', {class: 'foot usage-notice'}, priceNote()) : null, blindNote(g) ? h('p', {class: 'foot'}, blindNote(g)) : sums.size > 1 ? h('p', {class: 'foot usage-notice'}, '勾的这几把余额不一样，可能不是同一个账号。现在一家只能放同一个账号的，混着放会打不开。') : null,
          g.not.length ? foldOf(g, (on, run) => h('button', {class: 'more-toggle', 'aria-expanded': String(on), onclick: run}, h('span', {}, '另外 ' + g.not.length + ' 把不能勾'), glyph('next')), g.not) : null);
      }),
      can ? null : h('p', {class: 'none'}, '现在没有能勾的。'),
      shut.length ? h('section', {class: 'part'}, secHead('现在不能勾的', add(shut.map(g => g.not.length)) + ' 把'), shut.map(g => foldOf(g, (on, run) => h('button', {class: 'line shut', 'aria-expanded': String(on), onclick: run}, vendorMark(g.vendor), h('span', {class: 'line-text'}, h('b', {}, vendorLabel(g.vendor, true)), h('small', {}, mostly(g.not))), h('span', {class: 'line-value faint'}, String(g.not.length)), glyph('next')), g.not))) : null)];
}
function ownBar() {
  const changes = gateRows().map(changeOf).filter(Boolean), put = changes.filter(c => c.gateway).length, out = changes.length - put;
  if (saving) return [h('div', {class: 'saving', role: 'status'}, h('p', {class: 'saving-text'}, savingText()), h('div', {class: 'bar run'}, h('i', {})), h('p', {class: 'foot'}, '最多十几秒。不用守着这页，查完就存好。'))];
  if (!changes.length) return [];
  return [h('div', {class: 'bulk save'}, h('button', {class: 'text', onclick: () => { draft.clear(); renderBody(); }}, '不改了'),
    h('button', {class: 'btn', onclick: saveOwn}, [put ? '是我的，放进 ' + put + ' 把' : '', out ? '撤回 ' + out + ' 把' : ''].filter(Boolean).join('，')))];
}

// ---------- phone, login, no connection ----------

async function openPhone() {
  let out;
  try { out = await call('/api/pair', {}); } catch (e) { return toast(e.message, 'bad'); }
  present(modal, 'phone', '给手机扫码', {left: h('button', {class: 'tool', onclick: closeModal}, '关闭')}, [
    h('p', {class: 'foot center'}, '手机先打开 Tailscale（或 Loon），再用相机扫。'),
    out.qr ? h('img', {class: 'qr', src: out.qr, alt: '登录二维码'}) : null,
    h('p', {class: 'foot center'}, '添加到主屏幕后如果要你登录，填这 8 个数字'),
    h('div', {class: 'code'}, out.code),
    h('p', {class: 'foot center'}, out.url + '，' + out.minutes + ' 分钟内有效，各用一次')], closeModal, true);
}

async function login(code) {
  const out = await call('/api/login', {code});
  if (out.token) sessionStorage.setItem('kv', out.token);
  gate = null; gateGone = false; draft.clear();
  await load();
}

const LOGIN_STEPS = ['Docker：在服务器的项目目录运行 docker compose exec vault python -B linux_vault.py login。', 'Mac：从桌面打开钥匙库，进入「设置 → 给手机扫码登录」。', '填入 8 位一次性登录码，或用已配对设备提供的二维码登录。'];
const OFFLINE_STEPS = ['确认服务器在线、钥匙库服务正在运行。', '确认内网、Tailscale 或 SSH 隧道已连接。', '确认地址无误后，回到这里点“重试”。'];
const steps = list => h('ol', {class: 'steps'}, list.map(t => h('li', {}, t)));

function openHelp() {
  present(modal, 'help', '遇到问题怎么办', {left: h('button', {class: 'tool', onclick: closeModal}, '关闭')}, [
    groupBox('打不开、连不上', '', steps(OFFLINE_STEPS)),
    h('p', {class: 'foot'}, '网页整个打不开（浏览器自己的出错页）时，也是照这三步做，然后重新打开网页。'),
    groupBox('要你重新登录', '', steps(LOGIN_STEPS))], closeModal, true);
}

// The pages outside the vault: the same coloured top, one thing to do under it.
const outside = (cls, top, kids) => app.replaceChildren(h('div', {class: 'outside ' + cls}, h('section', {class: 'top page-top' + (cls === 'cut' ? ' short' : '')}, h('div', {class: 'top-in'}, top)), h('div', {class: 'page-in'}, kids)));

function showLogin(message) {
  ++overviewSequence; overviewAt = '';
  clearTimeout(pollTimer);
  frame = null;
  // Signing in again starts at the beginning.
  tab = 'home'; pushed = null; selected = null; picking = false; query = ''; stale = ''; chosen.clear();
  const code = h('input', {type: 'text', inputmode: 'numeric', autocomplete: 'one-time-code', maxlength: '8', placeholder: '8 个数字', 'aria-label': '登录数字'});
  const problemLine = h('p', {class: 'problem', hidden: !message, role: 'alert'}, message || '');
  const enter = async () => {
    try { await login(code.value.replace(/\D/g, '')); } catch (e) { problemLine.textContent = e.message; problemLine.hidden = false; }
  };
  code.addEventListener('keydown', e => { if (e.key === 'Enter') enter(); });
  outside('login', [h('img', {src: '/icon-180.png', alt: ''}), h('p', {class: 'big-word'}, '钥匙库'), h('p', {class: 'said'}, shell || /^(127\.0\.0\.1|localhost)$/.test(location.hostname) ? '要先登录才能看。' : '登录一次，这台手机一年内不用再登。')], [
    problemLine,
    shell ? h('p', {class: 'foot'}, '关掉这个窗口，再点一次桌面上的“钥匙库”，会自动登录。') : steps(LOGIN_STEPS),
    code, h('button', {class: 'btn', onclick: enter}, '登录')]);
}

function showOffline(e) {
  frame = null;
  const retry = h('button', {class: 'btn', onclick: () => start()}, '重试');
  outside('cut', [h('span', {class: 'cut-icon'}, icon('offline')), h('p', {class: 'big-word'}, e.offline ? '连不上钥匙库服务器' : '打不开'), h('p', {class: 'said'}, e.offline ? '钥匙都还在，只是现在读不到。' : e.message)],
    [e.offline ? shell ? h('p', {class: 'foot'}, '钥匙库的服务没有回应。把这台 Mac 重启一下，再打开钥匙库。') : steps(OFFLINE_STEPS) : null, retry]);
}

// The grey shapes shown before the first answer are in index.html, so they are there before this script is.
const shapes = app.firstElementChild;

async function start() {
  const match = location.hash.match(/code=([A-Za-z0-9_-]+)/);
  if (!data) app.replaceChildren(shapes);
  if (match) {
    history.replaceState(null, '', '/');  // the code is not left in the address bar or history
    try { await login(match[1]); return; } catch (e) {
      try { data = await call('/api/overview'); } catch (ignored) { showLogin(e.message); return; }
      return load(true);
    }
  }
  await load(true);
}

// ---------- gestures and keys ----------

function pullToRefresh(scroller, spinner) {
  let from = null, far = 0;
  scroller.addEventListener('touchstart', e => { from = scroller.scrollTop <= 0 && e.touches.length === 1 ? {x: e.touches[0].clientX, y: e.touches[0].clientY} : null; far = 0; }, {passive: true});
  scroller.addEventListener('touchmove', e => {
    if (!from) return;
    const dy = e.touches[0].clientY - from.y;
    if (dy <= 0 || scroller.scrollTop > 0 || (!far && Math.abs(e.touches[0].clientX - from.x) > dy)) return;
    e.preventDefault();
    far = Math.min(90, dy * 0.45);
    spinner.style.height = far + 'px';
    spinner.classList.toggle('ready', far > 58);
  }, {passive: false});
  scroller.addEventListener('touchend', async () => {
    if (!from) return;
    from = null;
    if (far > 58) { spinner.style.height = '48px'; spinner.classList.add('going'); await load(); }
    spinner.style.height = ''; spinner.classList.remove('ready', 'going'); far = 0;
  });
}

// From the left edge to the right goes back.
function swipeBack(el, can, back) {
  let from = null, dx = 0;
  el.addEventListener('touchstart', e => { from = !wide.matches && e.touches[0].clientX < 28 && can() ? {x: e.touches[0].clientX, y: e.touches[0].clientY} : null; dx = 0; }, {passive: true});
  el.addEventListener('touchmove', e => {
    if (!from) return;
    const mx = e.touches[0].clientX - from.x;
    if (!dx && Math.abs(e.touches[0].clientY - from.y) > mx) { from = null; return; }
    dx = Math.max(0, mx);
    e.preventDefault();
    el.style.transform = 'translateX(' + dx + 'px)';
  }, {passive: false});
  el.addEventListener('touchend', () => {
    if (!from) return;
    from = null;
    el.style.transform = '';
    if (dx > 80) back();
  });
}

function dragDown(panel, body, close) {
  let from = null, dy = 0;
  panel.addEventListener('touchstart', e => {
    const inside = body.contains(e.target);
    from = !wide.matches && e.touches[0].clientX >= 28 && (!inside || body.scrollTop <= 0) ? {x: e.touches[0].clientX, y: e.touches[0].clientY} : null; dy = 0;
  }, {passive: true});
  panel.addEventListener('touchmove', e => {
    if (!from) return;
    const my = e.touches[0].clientY - from.y;
    if (!dy && (my <= 0 || Math.abs(e.touches[0].clientX - from.x) > my)) { if (my < -6) from = null; return; }
    dy = Math.max(0, my);
    e.preventDefault();
    panel.style.transform = 'translateY(' + dy + 'px)';
  }, {passive: false});
  panel.addEventListener('touchend', () => {
    if (!from) return;
    from = null;
    panel.style.transform = '';
    if (dy > 110) close();
  });
}

// Android's back gesture closes the top layer instead of leaving the app; elsewhere our own swipe does it.
// A host that embeds the page and has its own back button calls window.kvBack(): false means nothing to close.
const android = /Android/.test(navigator.userAgent);
function remember() { if (android && !history.state) history.pushState({layer: 1}, ''); }
window.kvBack = () => {
  if (!dialog.hidden) closeDialog();
  else if (!modal.hidden) modal.close();
  else if (!sheet.hidden) closeDetail();
  else if (pushed) pop();
  else return false;
  return true;
};
window.addEventListener('popstate', () => {
  if (android && window.kvBack() && (!dialog.hidden || !modal.hidden || !sheet.hidden || pushed)) remember();
});

function move(by) {
  const rows = visibleRows();
  if (!rows.length) return;
  const at = rows.findIndex(r => r.dataset.id === selected);
  const next = rows[Math.max(0, Math.min(rows.length - 1, at < 0 ? 0 : at + by))];
  hideSecret();
  selected = next.dataset.id;
  highlight();
  next.scrollIntoView({block: 'nearest'});
  if (wide.matches) renderDetail();
  else next.querySelector('.row-main').focus({preventScroll: true});
}

document.addEventListener('keydown', e => {
  if (e.isComposing) return;
  const command = e.metaKey || e.ctrlKey, key = e.key.toLowerCase();
  if (e.key === 'Escape') {
    if (!dialog.hidden) closeDialog();
    else if (!modal.hidden) modal.close();
    else if (!sheet.hidden) closeDetail();
    else if (picking) { endPicking(); render(); }
    else if (query) { query = ''; frame.key = null; render(); }
    else if (pushed) pop();
    return;
  }
  if (!data || !frame || !dialog.hidden || !modal.hidden) return;
  if (command && key === 'f') {
    e.preventDefault();
    closeDetail();
    if (tab !== 'all' || pushed) go('all');
    const search = frame.head.querySelector('.search');
    if (search) { search.focus(); search.select(); }
    return;
  }
  if (command && key === 'n') { e.preventDefault(); return openIntake(); }
  const field = e.target.matches('input, textarea, select');
  const x = byId(selected);
  if (command && key === 'c') {
    // Text the owner has highlighted is copied as usual; otherwise ⌘C means the selected entry's secret.
    const own = field ? e.target.selectionStart !== e.target.selectionEnd : !!String(window.getSelection());
    if (!own && x) { e.preventDefault(); copySecret(x); }
    return;
  }
  if (command || e.altKey) return;
  if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && sheet.hidden) { e.preventDefault(); return move(e.key === 'ArrowDown' ? 1 : -1); }
  if (e.key === 'Enter' && x && sheet.hidden && (e.target === document.body || e.target.matches('.search, .row-main'))) {
    e.preventDefault();
    if (!wide.matches) return openDetail(x.id);
    openEntry(x.id);
    const first = frame.detail.querySelector('.actions .btn');
    if (first) first.focus();
  }
});

// Coming back to the page: hide anything shown and read the vault again.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'hidden') {
    const once = modal.querySelector('.token'); if (once) once.classList.add('mask');
    if (sheet.querySelector('[data-shown]')) closeDetail();
    else hideSecret();
  } else if (data) load(true);
});
window.addEventListener('online', () => { if (data) load(true); else start(); });
window.addEventListener('offline', () => { if (data) { stale = '网络已断开，当前显示上次同步的内容。'; if (frame) renderBody(); } });
wide.addEventListener('change', () => { if (data) { closeDetail(); render(); } });
window.addEventListener('hashchange', () => { if (location.hash.includes('code=')) start(); });
start();
