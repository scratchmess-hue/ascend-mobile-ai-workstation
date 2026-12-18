(() => {
  if (window.__NETACAD_BRIDGE_LOADED__) return;
  window.__NETACAD_BRIDGE_LOADED__ = true;

  const DESKTOP_UA =
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ' +
    '(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36';
  const MOBILE_UA =
    'Mozilla/5.0 (Linux; Android 15; Pixel 9 Pro) AppleWebKit/537.36 ' +
    '(KHTML, like Gecko) Chrome/134.0.6998.166 Mobile Safari/537.36';

  let desktopMode = window.__NETACAD_DESKTOP_MODE__ !== undefined ? Boolean(window.__NETACAD_DESKTOP_MODE__) : true;
  let desktopWidth = Number(window.__NETACAD_DESKTOP_WIDTH__ || 1280);

  const defineScreenProp = (prop, valFn) => {
    try { Object.defineProperty(Screen.prototype, prop, { configurable: true, enumerable: true, get: valFn }); } catch (_) {}
  };
  defineScreenProp('width', () => (desktopMode ? 1920 : 412));
  defineScreenProp('availWidth', () => (desktopMode ? 1920 : 412));
  defineScreenProp('height', () => (desktopMode ? 1080 : 915));
  defineScreenProp('availHeight', () => (desktopMode ? 1040 : 880));

  function applyViewportMeta() {
    try {
      if (!document.head) return;
      let meta = document.querySelector('meta[name="viewport"]');
      if (!meta) { meta = document.createElement('meta'); meta.name = 'viewport'; document.head.prepend(meta); }
      if (desktopMode && desktopWidth >= 960) {
        const scale = Math.max(0.24, Math.min(1.0, 412 / desktopWidth));
        meta.setAttribute('content', `width=${desktopWidth}, initial-scale=${scale.toFixed(3)}, minimum-scale=0.2, maximum-scale=4.0, user-scalable=yes`);
      }
    } catch (_) {}
  }

  const defineNavProp = (prop, getter) => {
    try {
      Object.defineProperty(Navigator.prototype, prop, { configurable: true, enumerable: true, get: getter });
    } catch (_) {
      try { Object.defineProperty(navigator, prop, { configurable: true, enumerable: true, get: getter }); } catch (__) {}
    }
  };

  defineNavProp('userAgent', () => (desktopMode ? DESKTOP_UA : MOBILE_UA));
  defineNavProp('appVersion', () => (desktopMode ? DESKTOP_UA : MOBILE_UA).replace(/^Mozilla\//, ''));
  defineNavProp('platform', () => (desktopMode ? 'Win32' : 'Linux armv8l'));
  defineNavProp('maxTouchPoints', () => (desktopMode ? 0 : 5));

  const brands = [
    { brand: 'Chromium', version: '134' },
    { brand: 'Google Chrome', version: '134' },
    { brand: 'Not:A-Brand', version: '24' },
  ];
  defineNavProp('userAgentData', () => ({
    brands,
    mobile: !desktopMode,
    platform: desktopMode ? 'Windows' : 'Android',
    toJSON() { return { brands: this.brands, mobile: this.mobile, platform: this.platform }; },
    async getHighEntropyValues() {
      return { brands, mobile: !desktopMode, platform: desktopMode ? 'Windows' : 'Android', uaFullVersion: '134.0.6998.166' };
    },
  }));

  if (typeof window.matchMedia === 'function') {
    const origMatchMedia = window.matchMedia.bind(window);
    const fakeMql = (q, matches) => ({
      matches, media: q, onchange: null,
      addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
      dispatchEvent: () => false,
    });
    window.matchMedia = (query) => {
      const q = String(query || '').toLowerCase();
      if (cursorState.visible || desktopMode) {
        if (/pointer\s*:\s*coarse/.test(q) || /hover\s*:\s*none/.test(q)) return fakeMql(query, false);
        if (/pointer\s*:\s*fine/.test(q) || /hover\s*:\s*hover/.test(q)) return fakeMql(query, true);
      }
      return origMatchMedia(query);
    };
  }

  // Console ring buffer for Mobile DevTools
  const consoleLogs = [];
  const pushLog = (level, args) => {
    try {
      const msg = Array.from(args).map((a) => (typeof a === 'string' ? a : JSON.stringify(a))).join(' ').slice(0, 600);
      consoleLogs.push({ t: new Date().toISOString().slice(11, 19), level, msg });
      if (consoleLogs.length > 150) consoleLogs.shift();
    } catch (_) {}
  };
  for (const lvl of ['log', 'warn', 'error']) {
    const orig = console[lvl];
    if (typeof orig === 'function') {
      console[lvl] = function (...args) {
        pushLog(lvl, args);
        return orig.apply(console, args);
      };
    }
  }

  // Blob & Data URL downloads (.pka, .pkt, .pdf, .cfg, .gpts.json, etc.)
  function notifyDownload(filename, mime, base64Data) {
    if (window.AndroidNetAcad && typeof window.AndroidNetAcad.saveBase64Download === 'function') {
      window.AndroidNetAcad.saveBase64Download(filename || 'netacad_file', mime || 'application/octet-stream', base64Data);
    }
  }

  async function interceptBlobOrDataUrl(url, filename) {
    try {
      if (url.startsWith('data:')) {
        const m = url.match(/^data:([^;,]+)?(;base64)?,(.*)$/s);
        if (!m) return;
        const mime = m[1] || 'application/octet-stream';
        const b64 = m[2] ? m[3] : btoa(unescape(encodeURIComponent(m[3])));
        notifyDownload(filename || 'netacad_export.txt', mime, b64);
        return;
      }
      if (url.startsWith('blob:')) {
        const resp = await fetch(url);
        const blob = await resp.blob();
        const reader = new FileReader();
        reader.onloadend = () => {
          const res = String(reader.result || '');
          const idx = res.indexOf(',');
          if (idx !== -1) notifyDownload(filename || 'lab_artifact', blob.type || 'application/octet-stream', res.slice(idx + 1));
        };
        reader.readAsDataURL(blob);
      }
    } catch (err) {
      pushLog('error', ['Download error:', String(err)]);
    }
  }

  document.addEventListener('click', (ev) => {
    const a = ev.target && ev.target.closest ? ev.target.closest('a[href]') : null;
    if (!a) return;
    const href = a.getAttribute('href') || '';
    if (href.startsWith('blob:') || href.startsWith('data:')) {
      ev.preventDefault();
      interceptBlobOrDataUrl(href, a.getAttribute('download') || 'netacad_file');
    }
  }, true);

  // Inbuilt Virtual Mouse Cursor (LMB / RMB / Drag / Scroll / Context Menu)
  const cursorState = {
    visible: false,
    x: Math.round(window.innerWidth * 0.5),
    y: Math.round(window.innerHeight * 0.42),
    dragging: false,
    dragTarget: null,
    lastHover: null,
    mods: { altKey: false, shiftKey: false, ctrlKey: false },
  };
  let cursorEl = null;
  let rippleEl = null;
  let contextMenuEl = null;

  function ensureCursorOverlay() {
    if (cursorEl && document.body && document.body.contains(cursorEl)) return;
    if (!document.body) return;
    cursorEl = document.createElement('div');
    cursorEl.style.cssText = 'position:fixed;left:0;top:0;width:28px;height:28px;pointer-events:none;z-index:2147483647;filter:drop-shadow(0 2px 6px rgba(0,0,0,0.65));display:' + (cursorState.visible ? 'block' : 'none');
    cursorEl.innerHTML = '<svg width="26" height="26" viewBox="0 0 26 26" fill="none"><path d="M3 2L22 12.5L13.2 14.6L9.5 23L3 2Z" fill="#22D3EE" stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round"/><circle id="__net_drag_dot" cx="19" cy="19" r="4" fill="#F59E0B" style="display:none"/></svg>';
    rippleEl = document.createElement('div');
    rippleEl.style.cssText = 'position:fixed;left:0;top:0;width:24px;height:24px;margin-left:-12px;margin-top:-12px;border-radius:999px;border:2px solid #22D3EE;pointer-events:none;z-index:2147483646;opacity:0;';
    document.body.appendChild(rippleEl);
    document.body.appendChild(cursorEl);
  }

  function pulseRipple(color) {
    ensureCursorOverlay();
    if (!rippleEl) return;
    rippleEl.style.borderColor = color;
    rippleEl.style.left = cursorState.x + 'px';
    rippleEl.style.top = cursorState.y + 'px';
    rippleEl.style.transition = 'none';
    rippleEl.style.opacity = '0.95';
    rippleEl.style.transform = 'scale(0.35)';
    void rippleEl.offsetWidth;
    rippleEl.style.transition = 'transform 240ms ease-out, opacity 240ms ease-out';
    rippleEl.style.opacity = '0';
    rippleEl.style.transform = 'scale(1.65)';
  }

  function deepElementFromPoint(x, y) {
    let el = document.elementFromPoint(x, y);
    while (el && el.shadowRoot) {
      const inner = el.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === el) break;
      el = inner;
    }
    return el || document.body || document.documentElement;
  }

  function dispatchMouse(el, type, button, buttons) {
    if (!el) return true;
    const init = {
      bubbles: true, cancelable: true, composed: true, view: window,
      clientX: cursorState.x, clientY: cursorState.y, screenX: cursorState.x, screenY: cursorState.y,
      button, buttons, pointerId: 1, pointerType: 'mouse', isPrimary: true,
      altKey: cursorState.mods.altKey, shiftKey: cursorState.mods.shiftKey, ctrlKey: cursorState.mods.ctrlKey,
    };
    if (type.startsWith('pointer') && typeof PointerEvent === 'function') return el.dispatchEvent(new PointerEvent(type, init));
    return el.dispatchEvent(new MouseEvent(type, init));
  }

  function renderCursorPosition() {
    ensureCursorOverlay();
    if (!cursorEl) return;
    cursorEl.style.display = cursorState.visible ? 'block' : 'none';
    cursorEl.style.transform = 'translate3d(' + cursorState.x + 'px,' + cursorState.y + 'px,0)';
    const dot = cursorEl.querySelector('#__net_drag_dot');
    if (dot) dot.style.display = cursorState.dragging ? 'block' : 'none';
  }

  function closeContextMenu() {
    if (contextMenuEl && contextMenuEl.parentNode) contextMenuEl.parentNode.removeChild(contextMenuEl);
    contextMenuEl = null;
  }

  function showSmartContextMenu(target, x, y) {
    closeContextMenu();
    if (!document.body) return;
    const link = target && target.closest ? target.closest('a[href]') : null;
    const selected = String(window.getSelection ? window.getSelection() : '').trim();
    const menu = document.createElement('div');
    menu.style.cssText = 'position:fixed;left:' + Math.max(8, Math.min(window.innerWidth - 205, x)) + 'px;top:' + Math.max(8, Math.min(window.innerHeight - 220, y)) + 'px;width:196px;background:#0F172A;border:1px solid #334155;border-radius:12px;padding:6px;z-index:2147483645;font-family:system-ui,sans-serif;box-shadow:0 12px 30px rgba(0,0,0,0.65);';
    const items = [];
    if (selected) items.push(['Copy Selection', () => navigator.clipboard && navigator.clipboard.writeText(selected)]);
    if (link) {
      items.push(['Open in Incognito', () => window.AndroidNetAcad && window.AndroidNetAcad.openInIncognito(link.href)]);
      items.push(['Open in New Tab', () => window.AndroidNetAcad && window.AndroidNetAcad.openInNewTab(link.href)]);
      items.push(['Download File', () => window.AndroidNetAcad && window.AndroidNetAcad.downloadUrl(link.href, '')]);
    }
    items.push(['Open Gemini Packet Studio', () => window.AndroidNetAcad && window.AndroidNetAcad.openPacketStudio()]);
    items.push(['Close Menu', () => {}]);
    for (const [label, fn] of items) {
      const b = document.createElement('button');
      b.textContent = label;
      b.style.cssText = 'display:block;width:100%;text-align:left;padding:8px 10px;border:0;border-radius:8px;background:transparent;color:#E2E8F0;font-size:12.5px;';
      b.onclick = (e) => { e.stopPropagation(); closeContextMenu(); try { fn(); } catch (_) {} };
      menu.appendChild(b);
    }
    document.body.appendChild(menu);
    contextMenuEl = menu;
  }

  document.addEventListener('pointerdown', (e) => {
    if (contextMenuEl && !contextMenuEl.contains(e.target)) closeContextMenu();
  }, true);

  window.__skillsCursor = {
    setVisible(v) { cursorState.visible = Boolean(v); renderCursorPosition(); },
    moveBy(dx, dy) {
      cursorState.x = Math.max(2, Math.min(window.innerWidth - 2, cursorState.x + Number(dx || 0)));
      cursorState.y = Math.max(2, Math.min(window.innerHeight - 2, cursorState.y + Number(dy || 0)));
      renderCursorPosition();
      const el = deepElementFromPoint(cursorState.x, cursorState.y);
      if (el) {
        dispatchMouse(el, 'pointermove', 0, cursorState.dragging ? 1 : 0);
        dispatchMouse(el, 'mousemove', 0, cursorState.dragging ? 1 : 0);
      }
    },
    leftClick() {
      closeContextMenu();
      const el = deepElementFromPoint(cursorState.x, cursorState.y);
      pulseRipple('#22D3EE');
      if (!el) return;
      dispatchMouse(el, 'pointerdown', 0, 1);
      dispatchMouse(el, 'mousedown', 0, 1);
      if (typeof el.focus === 'function') try { el.focus({ preventScroll: true }); } catch (_) {}
      dispatchMouse(el, 'pointerup', 0, 0);
      dispatchMouse(el, 'mouseup', 0, 0);
      if (typeof el.click === 'function') el.click(); else dispatchMouse(el, 'click', 0, 0);
    },
    doubleClick() {
      this.leftClick();
      const el = deepElementFromPoint(cursorState.x, cursorState.y);
      if (el) dispatchMouse(el, 'dblclick', 0, 0);
    },
    toggleDragLock() {
      const el = deepElementFromPoint(cursorState.x, cursorState.y);
      if (!cursorState.dragging) {
        cursorState.dragging = true;
        cursorState.dragTarget = el;
        pulseRipple('#F59E0B');
        dispatchMouse(el, 'pointerdown', 0, 1);
        dispatchMouse(el, 'mousedown', 0, 1);
      } else {
        cursorState.dragging = false;
        dispatchMouse(el || cursorState.dragTarget, 'pointerup', 0, 0);
        dispatchMouse(el || cursorState.dragTarget, 'mouseup', 0, 0);
        cursorState.dragTarget = null;
      }
      renderCursorPosition();
    },
    rightClick() {
      const el = deepElementFromPoint(cursorState.x, cursorState.y);
      pulseRipple('#A855F7');
      if (!el) return;
      dispatchMouse(el, 'pointerdown', 2, 2);
      dispatchMouse(el, 'mousedown', 2, 2);
      dispatchMouse(el, 'pointerup', 2, 0);
      dispatchMouse(el, 'mouseup', 2, 0);
      const notCancelled = dispatchMouse(el, 'contextmenu', 2, 0);
      if (notCancelled) showSmartContextMenu(el, cursorState.x, cursorState.y);
    },
    scrollBy(dx, dy) {
      let el = deepElementFromPoint(cursorState.x, cursorState.y);
      while (el && el !== document.body && el !== document.documentElement) {
        const cs = getComputedStyle(el);
        if ((dy && /(auto|scroll)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 2) ||
            (dx && /(auto|scroll)/.test(cs.overflowX) && el.scrollWidth > el.clientWidth + 2)) {
          el.scrollBy(dx, dy);
          return;
        }
        el = el.parentElement;
      }
      window.scrollBy(dx, dy);
    },
    setMod(name, val) { cursorState.mods[name] = Boolean(val); },
    sendKey(key, code, keyCode) {
      const target = document.activeElement || deepElementFromPoint(cursorState.x, cursorState.y) || document.body;
      const init = { key, code, keyCode, which: keyCode, bubbles: true, cancelable: true, ctrlKey: cursorState.mods.ctrlKey, shiftKey: cursorState.mods.shiftKey, altKey: cursorState.mods.altKey };
      target.dispatchEvent(new KeyboardEvent('keydown', init));
      target.dispatchEvent(new KeyboardEvent('keyup', init));
    },
  };

  window.__netacadBridge = {
    setDesktopMode(v, widthPx) {
      desktopMode = Boolean(v);
      if (widthPx !== undefined) desktopWidth = Number(widthPx || 1280);
      applyViewportMeta();
    },
    getDiagnostics() {
      return {
        url: location.href,
        title: document.title,
        desktopMode,
        desktopWidth,
        ua: navigator.userAgent,
        viewport: `${window.innerWidth}x${window.innerHeight}`,
        logs: consoleLogs.slice(-30),
      };
    },
  };

  const boot = () => { applyViewportMeta(); renderCursorPosition(); };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
