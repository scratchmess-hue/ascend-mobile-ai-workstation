(() => {
  if (window.__SKILLS_BRIDGE_LOADED__) return;
  window.__SKILLS_BRIDGE_LOADED__ = true;

  const DESKTOP_UA =
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ' +
    '(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36';
  const MOBILE_UA =
    'Mozilla/5.0 (Linux; Android 15; Pixel 9 Pro) AppleWebKit/537.36 ' +
    '(KHTML, like Gecko) Chrome/134.0.6998.166 Mobile Safari/537.36';

  let desktopMode = window.__SKILLS_DESKTOP_MODE__ !== undefined ? Boolean(window.__SKILLS_DESKTOP_MODE__) : true;
  let desktopWidth = Number(window.__SKILLS_DESKTOP_WIDTH__ || 1280);

  // 1. Clean Chrome Desktop Identity (strip "; wv)" & mobile tokens so Google Sign-In & Qwiklabs PC UI work)
  const defineNavProp = (prop, getter) => {
    try {
      Object.defineProperty(Navigator.prototype, prop, {
        configurable: true,
        enumerable: true,
        get: getter,
      });
    } catch (_) {
      try {
        Object.defineProperty(navigator, prop, {
          configurable: true,
          enumerable: true,
          get: getter,
        });
      } catch (__) {}
    }
  };

  const defineScreenProp = (prop, valFn) => {
    try {
      Object.defineProperty(Screen.prototype, prop, { configurable: true, enumerable: true, get: valFn });
    } catch (_) {
      try {
        Object.defineProperty(window.screen, prop, { configurable: true, enumerable: true, get: valFn });
      } catch (__) {}
    }
  };
  defineScreenProp('width', () => (desktopMode ? 1920 : 412));
  defineScreenProp('availWidth', () => (desktopMode ? 1920 : 412));
  defineScreenProp('height', () => (desktopMode ? 1080 : 915));
  defineScreenProp('availHeight', () => (desktopMode ? 1040 : 880));

  function applyViewportMeta() {
    try {
      if (!document.head) return;
      let meta = document.querySelector('meta[name="viewport"]');
      if (!meta) {
        meta = document.createElement('meta');
        meta.name = 'viewport';
        document.head.prepend(meta);
      }
      if (desktopMode && desktopWidth >= 960) {
        const scale = Math.max(0.24, Math.min(1.0, (window.screen?.width ? 412 : 390) / desktopWidth));
        meta.setAttribute(
          'content',
          `width=${desktopWidth}, initial-scale=${scale.toFixed(3)}, minimum-scale=0.2, maximum-scale=4.0, user-scalable=yes`
        );
      } else {
        meta.setAttribute('content', 'width=device-width, initial-scale=1.0, maximum-scale=4.0, user-scalable=yes, viewport-fit=cover');
      }
    } catch (_) {}
  }

  defineNavProp('userAgent', () => (desktopMode ? DESKTOP_UA : MOBILE_UA));
  defineNavProp('appVersion', () =>
    (desktopMode ? DESKTOP_UA : MOBILE_UA).replace(/^Mozilla\//, '')
  );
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
    toJSON() {
      return { brands: this.brands, mobile: this.mobile, platform: this.platform };
    },
    async getHighEntropyValues(hints) {
      const out = {
        brands,
        mobile: !desktopMode,
        platform: desktopMode ? 'Windows' : 'Android',
      };
      if (Array.isArray(hints)) {
        if (hints.includes('architecture')) out.architecture = desktopMode ? 'x86' : 'arm';
        if (hints.includes('bitness')) out.bitness = '64';
        if (hints.includes('platformVersion')) out.platformVersion = desktopMode ? '15.0.0' : '15.0';
        if (hints.includes('uaFullVersion')) out.uaFullVersion = '134.0.6998.166';
      }
      return out;
    },
  }));

  if (typeof window.matchMedia === 'function') {
    const origMatchMedia = window.matchMedia.bind(window);
    const fakeMql = (q, matches) => ({
      matches,
      media: q,
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent: () => false,
    });
    window.matchMedia = (query) => {
      const q = String(query || '').toLowerCase();
      if (cursorState.visible || desktopMode) {
        if (/pointer\s*:\s*coarse/.test(q) || /hover\s*:\s*none/.test(q)) {
          return fakeMql(query, false);
        }
        if (/pointer\s*:\s*fine/.test(q) || /hover\s*:\s*hover/.test(q)) {
          return fakeMql(query, true);
        }
      }
      return origMatchMedia(query);
    };
  }

  // 2. Console & Error Ring Buffer for Mobile Mini-DevTools
  const consoleLogs = [];
  const pushLog = (level, args) => {
    try {
      const msg = Array.from(args)
        .map((a) => {
          if (typeof a === 'string') return a;
          try {
            return JSON.stringify(a);
          } catch (_) {
            return String(a);
          }
        })
        .join(' ')
        .slice(0, 600);
      consoleLogs.push({
        t: new Date().toISOString().slice(11, 19),
        level,
        msg,
      });
      if (consoleLogs.length > 150) consoleLogs.shift();
    } catch (_) {}
  };

  for (const lvl of ['log', 'info', 'warn', 'error']) {
    const orig = console[lvl];
    if (typeof orig === 'function') {
      console[lvl] = function (...args) {
        pushLog(lvl, args);
        return orig.apply(console, args);
      };
    }
  }
  window.addEventListener('error', (e) => {
    pushLog('error', [`${e.message || 'Script error'} (${e.filename || ''}:${e.lineno || 0})`]);
  });
  window.addEventListener('unhandledrejection', (e) => {
    pushLog('error', ['UnhandledPromiseRejection:', String(e.reason || '')]);
  });

  // 3. Blob / Data URL Download Interceptor
  function notifyDownload(filename, mime, base64Data) {
    if (window.AndroidSkills && typeof window.AndroidSkills.saveBase64Download === 'function') {
      window.AndroidSkills.saveBase64Download(
        filename || 'download.bin',
        mime || 'application/octet-stream',
        base64Data
      );
    }
  }

  async function interceptBlobOrDataUrl(url, filename) {
    try {
      if (url.startsWith('data:')) {
        const match = url.match(/^data:([^;,]+)?(;base64)?,(.*)$/s);
        if (!match) return;
        const mime = match[1] || 'application/octet-stream';
        const b64 = match[2] ? match[3] : btoa(unescape(encodeURIComponent(match[3])));
        notifyDownload(filename || 'download.txt', mime, b64);
        return;
      }
      if (url.startsWith('blob:')) {
        const resp = await fetch(url);
        const blob = await resp.blob();
        const reader = new FileReader();
        reader.onloadend = () => {
          const res = String(reader.result || '');
          const idx = res.indexOf(',');
          if (idx !== -1) {
            notifyDownload(
              filename || 'lab-file',
              blob.type || 'application/octet-stream',
              res.slice(idx + 1)
            );
          }
        };
        reader.readAsDataURL(blob);
      }
    } catch (err) {
      pushLog('error', ['Blob download failed:', String(err)]);
    }
  }

  document.addEventListener(
    'click',
    (ev) => {
      const a = ev.target && ev.target.closest ? ev.target.closest('a[href]') : null;
      if (!a) return;
      const href = a.getAttribute('href') || '';
      if (href.startsWith('blob:') || href.startsWith('data:')) {
        ev.preventDefault();
        const fname = a.getAttribute('download') || 'download';
        interceptBlobOrDataUrl(href, fname);
      }
    },
    true
  );

  // 4. Inbuilt Virtual Mouse Cursor (with LMB, RMB, Drag-Lock, Hover, Scroll, Context Menu)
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
    cursorEl.id = '__skills_virtual_cursor';
    cursorEl.style.cssText = [
      'position:fixed',
      'left:0',
      'top:0',
      'width:28px',
      'height:28px',
      'pointer-events:none',
      'z-index:2147483647',
      'transform:translate3d(' + cursorState.x + 'px,' + cursorState.y + 'px,0)',
      'display:' + (cursorState.visible ? 'block' : 'none'),
      'filter:drop-shadow(0 2px 6px rgba(0,0,0,0.65))',
      'transition:opacity 120ms ease',
    ].join(';');
    cursorEl.innerHTML =
      '<svg width="26" height="26" viewBox="0 0 26 26" fill="none">' +
      '<path d="M3 2L22 12.5L13.2 14.6L9.5 23L3 2Z" fill="#38BDF8" stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round"/>' +
      '<circle id="__skills_drag_dot" cx="19" cy="19" r="4" fill="#F59E0B" style="display:none"/>' +
      '</svg>';

    rippleEl = document.createElement('div');
    rippleEl.id = '__skills_cursor_ripple';
    rippleEl.style.cssText = [
      'position:fixed',
      'left:0',
      'top:0',
      'width:24px',
      'height:24px',
      'margin-left:-12px',
      'margin-top:-12px',
      'border-radius:999px',
      'border:2px solid #38BDF8',
      'pointer-events:none',
      'z-index:2147483646',
      'opacity:0',
      'transform:scale(0.4)',
      'transition:transform 220ms ease, opacity 220ms ease',
    ].join(';');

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

  function makePointerInit(button, buttons) {
    return {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX: cursorState.x,
      clientY: cursorState.y,
      screenX: cursorState.x,
      screenY: cursorState.y,
      button,
      buttons,
      pointerId: 1,
      pointerType: 'mouse',
      isPrimary: true,
      altKey: cursorState.mods.altKey,
      shiftKey: cursorState.mods.shiftKey,
      ctrlKey: cursorState.mods.ctrlKey,
    };
  }

  function dispatchMouse(el, type, button, buttons) {
    if (!el) return true;
    const init = makePointerInit(button, buttons);
    if (type.startsWith('pointer') && typeof PointerEvent === 'function') {
      return el.dispatchEvent(new PointerEvent(type, init));
    }
    return el.dispatchEvent(new MouseEvent(type, init));
  }

  function renderCursorPosition() {
    ensureCursorOverlay();
    if (!cursorEl) return;
    cursorEl.style.display = cursorState.visible ? 'block' : 'none';
    cursorEl.style.transform = 'translate3d(' + cursorState.x + 'px,' + cursorState.y + 'px,0)';
    const dot = cursorEl.querySelector('#__skills_drag_dot');
    if (dot) dot.style.display = cursorState.dragging ? 'block' : 'none';
  }

  function updateHoverAtCursor() {
    const el = deepElementFromPoint(cursorState.x, cursorState.y);
    if (cursorState.lastHover && cursorState.lastHover !== el) {
      dispatchMouse(cursorState.lastHover, 'pointerout', 0, cursorState.dragging ? 1 : 0);
      dispatchMouse(cursorState.lastHover, 'mouseout', 0, cursorState.dragging ? 1 : 0);
    }
    if (el && el !== cursorState.lastHover) {
      dispatchMouse(el, 'pointerover', 0, cursorState.dragging ? 1 : 0);
      dispatchMouse(el, 'mouseover', 0, cursorState.dragging ? 1 : 0);
    }
    if (el) {
      dispatchMouse(el, 'pointermove', 0, cursorState.dragging ? 1 : 0);
      dispatchMouse(el, 'mousemove', 0, cursorState.dragging ? 1 : 0);
    }
    cursorState.lastHover = el;
    return el;
  }

  function closeContextMenu() {
    if (contextMenuEl && contextMenuEl.parentNode) {
      contextMenuEl.parentNode.removeChild(contextMenuEl);
    }
    contextMenuEl = null;
  }

  function showSmartContextMenu(target, x, y) {
    closeContextMenu();
    if (!document.body) return;
    const link = target && target.closest ? target.closest('a[href]') : null;
    const img = target && target.closest ? target.closest('img[src]') : null;
    const selected = String(window.getSelection ? window.getSelection() : '').trim();

    const menu = document.createElement('div');
    menu.id = '__skills_context_menu';
    const mx = Math.max(8, Math.min(window.innerWidth - 210, x));
    const my = Math.max(8, Math.min(window.innerHeight - 250, y));
    menu.style.cssText = [
      'position:fixed',
      'left:' + mx + 'px',
      'top:' + my + 'px',
      'width:200px',
      'background:#0F172A',
      'border:1px solid #334155',
      'border-radius:12px',
      'padding:6px',
      'box-shadow:0 14px 34px rgba(0,0,0,0.65)',
      'z-index:2147483645',
      'font-family:system-ui, -apple-system, sans-serif',
      'color:#F8FAFC',
      'font-size:13px',
    ].join(';');

    const items = [];
    if (selected) {
      items.push(['Copy Selection', () => navigator.clipboard && navigator.clipboard.writeText(selected)]);
    }
    if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
      items.push([
        'Paste from Clipboard',
        async () => {
          try {
            const txt = await navigator.clipboard.readText();
            if (target.isContentEditable) {
              document.execCommand('insertText', false, txt);
            } else {
              const s = target.selectionStart || 0;
              const e = target.selectionEnd || 0;
              target.value = target.value.slice(0, s) + txt + target.value.slice(e);
              target.dispatchEvent(new Event('input', { bubbles: true }));
            }
          } catch (_) {}
        },
      ]);
    }
    if (link) {
      const href = link.href;
      items.push([
        'Open in Incognito Lab',
        () => window.AndroidSkills && window.AndroidSkills.openInIncognito(href),
      ]);
      items.push([
        'Open in New Tab',
        () => window.AndroidSkills && window.AndroidSkills.openInNewTab(href),
      ]);
      items.push(['Copy Link URL', () => navigator.clipboard && navigator.clipboard.writeText(href)]);
      items.push([
        'Download Link',
        () => window.AndroidSkills && window.AndroidSkills.downloadUrl(href, ''),
      ]);
    }
    if (img) {
      items.push([
        'Download Image',
        () => window.AndroidSkills && window.AndroidSkills.downloadUrl(img.src, 'image.png'),
      ]);
    }
    items.push([
      'Inspect Element',
      () => {
        const tag = target ? target.tagName.toLowerCase() : 'unknown';
        const id = target && target.id ? '#' + target.id : '';
        const cls =
          target && typeof target.className === 'string' && target.className.trim()
            ? '.' + target.className.trim().split(/\s+/).slice(0, 2).join('.')
            : '';
        pushLog('info', ['Inspect:', `<${tag}${id}${cls}>`, (target && target.innerText || '').slice(0, 80)]);
        if (window.AndroidSkills && window.AndroidSkills.showToast) {
          window.AndroidSkills.showToast(`Element: <${tag}${id}${cls}>`);
        }
      },
    ]);
    items.push(['Close Menu', () => {}]);

    for (const [label, fn] of items) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.textContent = label;
      btn.style.cssText = [
        'display:block',
        'width:100%',
        'text-align:left',
        'padding:8px 10px',
        'margin:1px 0',
        'border:0',
        'border-radius:8px',
        'background:transparent',
        'color:#E2E8F0',
        'font-size:12.5px',
        'cursor:pointer',
      ].join(';');
      btn.onclick = (e) => {
        e.stopPropagation();
        closeContextMenu();
        try {
          fn();
        } catch (_) {}
      };
      menu.appendChild(btn);
    }

    document.body.appendChild(menu);
    contextMenuEl = menu;
  }

  document.addEventListener('pointerdown', (e) => {
    if (contextMenuEl && !contextMenuEl.contains(e.target)) closeContextMenu();
  }, true);

  window.__skillsCursor = {
    setVisible(v) {
      cursorState.visible = Boolean(v);
      renderCursorPosition();
    },
    moveBy(dx, dy) {
      cursorState.x = Math.max(2, Math.min(window.innerWidth - 2, cursorState.x + Number(dx || 0)));
      cursorState.y = Math.max(2, Math.min(window.innerHeight - 2, cursorState.y + Number(dy || 0)));
      renderCursorPosition();
      updateHoverAtCursor();
    },
    moveTo(x, y) {
      cursorState.x = Math.max(2, Math.min(window.innerWidth - 2, Number(x || 0)));
      cursorState.y = Math.max(2, Math.min(window.innerHeight - 2, Number(y || 0)));
      renderCursorPosition();
      updateHoverAtCursor();
    },
    leftClick() {
      closeContextMenu();
      const el = deepElementFromPoint(cursorState.x, cursorState.y);
      pulseRipple('#38BDF8');
      if (!el) return;
      dispatchMouse(el, 'pointerdown', 0, 1);
      dispatchMouse(el, 'mousedown', 0, 1);
      if (typeof el.focus === 'function') {
        try {
          el.focus({ preventScroll: true });
        } catch (_) {}
      }
      dispatchMouse(el, 'pointerup', 0, 0);
      dispatchMouse(el, 'mouseup', 0, 0);
      if (typeof el.click === 'function') {
        el.click();
      } else {
        dispatchMouse(el, 'click', 0, 0);
      }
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
        const target = el || cursorState.dragTarget;
        dispatchMouse(target, 'pointerup', 0, 0);
        dispatchMouse(target, 'mouseup', 0, 0);
        cursorState.dragTarget = null;
      }
      renderCursorPosition();
      return cursorState.dragging;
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
      if (notCancelled) {
        showSmartContextMenu(el, cursorState.x, cursorState.y);
      }
    },
    scrollBy(dx, dy) {
      let el = deepElementFromPoint(cursorState.x, cursorState.y);
      while (el && el !== document.body && el !== document.documentElement) {
        const cs = getComputedStyle(el);
        const canY = /(auto|scroll)/.test(cs.overflowY) && el.scrollHeight > el.clientHeight + 2;
        const canX = /(auto|scroll)/.test(cs.overflowX) && el.scrollWidth > el.clientWidth + 2;
        if ((dy && canY) || (dx && canX)) {
          el.scrollBy(dx, dy);
          return;
        }
        el = el.parentElement;
      }
      window.scrollBy(dx, dy);
    },
    setMod(name, val) {
      cursorState.mods[name] = Boolean(val);
    },
    sendKey(key, code, keyCode) {
      const target = document.activeElement || deepElementFromPoint(cursorState.x, cursorState.y) || document.body;
      const init = {
        key,
        code,
        keyCode,
        which: keyCode,
        bubbles: true,
        cancelable: true,
        ctrlKey: cursorState.mods.ctrlKey,
        shiftKey: cursorState.mods.shiftKey,
        altKey: cursorState.mods.altKey,
      };
      target.dispatchEvent(new KeyboardEvent('keydown', init));
      target.dispatchEvent(new KeyboardEvent('keyup', init));
    },
  };

  // 5. skills.google / Qwiklabs Deep Shadow-DOM Scanner (Start Lab, Timer, Credentials, Console)
  let lastCredFingerprint = '';

  function collectDeepNodes(root, out = []) {
    if (!root) return out;
    const stack = [root];
    while (stack.length) {
      const node = stack.pop();
      if (!node) continue;
      if (node.nodeType === 1) {
        out.push(node);
        if (node.shadowRoot) stack.push(node.shadowRoot);
      }
      const children = node.children || (node.childNodes ? Array.from(node.childNodes).filter((c) => c.nodeType === 1) : []);
      for (let i = children.length - 1; i >= 0; i--) stack.push(children[i]);
    }
    return out;
  }

  function findDeepStartOrEndButton(wantEnd) {
    const nodes = collectDeepNodes(document.documentElement);
    for (const el of nodes) {
      const tag = (el.tagName || '').toLowerCase();
      if (tag !== 'button' && tag !== 'ql-button' && tag !== 'md-filled-button' && el.getAttribute('role') !== 'button') {
        continue;
      }
      const txt = ((el.innerText || el.textContent || '') + ' ' + (el.getAttribute('aria-label') || '')).trim().toLowerCase();
      if (!wantEnd && /\bstart\s+lab\b/.test(txt)) return el;
      if (wantEnd && /\bend\s+lab\b/.test(txt)) return el;
    }
    return null;
  }

  function scanLabCredentials() {
    try {
      const host = location.hostname.toLowerCase();
      if (!host.includes('skills.google') && !host.includes('cloudskillsboost') && !host.includes('qwiklabs')) {
        return null;
      }
      const nodes = collectDeepNodes(document.documentElement);
      let fullText = (document.body && document.body.innerText) || '';
      for (const n of nodes) {
        if (n.shadowRoot && n.shadowRoot.textContent) {
          fullText += '\n' + n.shadowRoot.textContent;
        }
      }

      const emailMatch = fullText.match(/student-[a-z0-9-]+@qwiklabs\.net/i);
      const projectMatch = fullText.match(/qwiklabs-gcp-[0-9a-f-]+/i);
      const timerMatch = fullText.match(/\b(\d{1,2}:\d{2}:\d{2})\b/);

      let password = '';
      const pwPatterns = [
        /Password[\s:\n]+([^\s\n]{6,32})/i,
        /Lab\s+Password[\s:\n]+([^\s\n]{6,32})/i,
      ];
      for (const re of pwPatterns) {
        const m = fullText.match(re);
        if (m && m[1] && !m[1].toLowerCase().includes('copy')) {
          password = m[1].trim();
          break;
        }
      }

      let consoleUrl = '';
      for (const el of nodes) {
        if ((el.tagName || '').toLowerCase() !== 'a') continue;
        const href = el.href || el.getAttribute('href') || '';
        const label = (el.innerText || el.textContent || '').toLowerCase();
        if (
          (href.includes('console.cloud.google.com') || href.includes('accounts.google.com')) &&
          (label.includes('console') || label.includes('open google'))
        ) {
          consoleUrl = href;
          break;
        }
      }

      const startBtn = findDeepStartOrEndButton(false);
      const endBtn = findDeepStartOrEndButton(true);
      const isLabPage = Boolean(startBtn || endBtn || emailMatch || projectMatch || /\/labs\b|\/paths\//.test(location.pathname));

      if (!isLabPage) return null;

      const payload = {
        username: emailMatch ? emailMatch[0] : '',
        password,
        projectId: projectMatch ? projectMatch[0] : '',
        consoleUrl: consoleUrl || 'https://console.cloud.google.com',
        labTitle: document.title || 'Skills Lab',
        pageUrl: location.href,
        hasStartLab: Boolean(startBtn),
        labRunning: Boolean(endBtn || emailMatch),
        timerText: timerMatch ? timerMatch[1] : '',
      };
      const fp = JSON.stringify(payload);
      if (fp !== lastCredFingerprint) {
        lastCredFingerprint = fp;
        if (window.AndroidSkills && typeof window.AndroidSkills.onLabCredentialsDetected === 'function') {
          window.AndroidSkills.onLabCredentialsDetected(fp);
        }
      }
      return payload;
    } catch (_) {
      return null;
    }
  }

  function setNativeInputValue(input, val) {
    const proto =
      input.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) {
      desc.set.call(input, val);
    } else {
      input.value = val;
    }
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  window.__skillsBridge = {
    setDesktopMode(v, widthPx) {
      desktopMode = Boolean(v);
      if (widthPx !== undefined) desktopWidth = Number(widthPx || 1280);
      applyViewportMeta();
    },
    clickStartLab() {
      const btn = findDeepStartOrEndButton(false);
      if (btn) {
        btn.scrollIntoView({ behavior: 'smooth', block: 'center' });
        btn.click();
        return true;
      }
      return false;
    },
    clickEndLab() {
      const btn = findDeepStartOrEndButton(true);
      if (btn) {
        btn.scrollIntoView({ behavior: 'smooth', block: 'center' });
        btn.click();
        return true;
      }
      return false;
    },
    scanLabCredentials,
    fillGoogleLogin(email, password) {
      const emailInput = document.querySelector('input[type="email"], input[name="identifier"]');
      if (emailInput && email) {
        emailInput.focus();
        setNativeInputValue(emailInput, email);
        const nextBtn = document.querySelector('#identifierNext button, button[type="submit"]');
        if (nextBtn) nextBtn.click();
        return 'filled-email';
      }
      const pwInput = document.querySelector('input[type="password"], input[name="Passwd"]');
      if (pwInput && password) {
        pwInput.focus();
        setNativeInputValue(pwInput, password);
        const nextBtn = document.querySelector('#passwordNext button, button[type="submit"]');
        if (nextBtn) nextBtn.click();
        return 'filled-password';
      }
      return 'no-input-found';
    },
    getDiagnostics() {
      let lsKeys = 0;
      try {
        lsKeys = Object.keys(localStorage).length;
      } catch (_) {}
      return {
        url: location.href,
        title: document.title,
        desktopMode,
        desktopWidth,
        ua: navigator.userAgent,
        viewport: `${window.innerWidth}x${window.innerHeight}`,
        screen: `${window.screen.width}x${window.screen.height}`,
        dpr: window.devicePixelRatio,
        localStorageKeys: lsKeys,
        cookiesPresent: Boolean(document.cookie && document.cookie.length > 0),
        logs: consoleLogs.slice(-30),
      };
    },
  };

  // Boot observers once DOM is ready
  const boot = () => {
    applyViewportMeta();
    renderCursorPosition();
    scanLabCredentials();
    if (document.body) {
      let timer = null;
      const obs = new MutationObserver(() => {
        clearTimeout(timer);
        timer = setTimeout(scanLabCredentials, 700);
      });
      obs.observe(document.body, { childList: true, subtree: true });
    }
  };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
