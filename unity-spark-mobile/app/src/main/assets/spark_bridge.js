(() => {
  if (window.__SPARK_MOBILE_BRIDGE__) return;
  window.__SPARK_MOBILE_BRIDGE__ = true;

  const DESKTOP_UA =
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ' +
    '(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36';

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

  // 1. Desktop identity spoof (defeats Spark's mobile & Linux+coarse checks)
  defineNavProp('userAgent', () => DESKTOP_UA);
  defineNavProp('appVersion', () => DESKTOP_UA.replace(/^Mozilla\//, ''));
  defineNavProp('platform', () => 'Win32');
  defineNavProp('maxTouchPoints', () => 0);

  const brands = [
    { brand: 'Chromium', version: '134' },
    { brand: 'Google Chrome', version: '134' },
    { brand: 'Not:A-Brand', version: '24' },
  ];
  const fullVersionList = [
    { brand: 'Chromium', version: '134.0.6998.166' },
    { brand: 'Google Chrome', version: '134.0.6998.166' },
    { brand: 'Not:A-Brand', version: '24.0.0.0' },
  ];
  const fakeUaData = {
    brands,
    mobile: false,
    platform: 'Windows',
    toJSON() {
      return { brands: this.brands, mobile: false, platform: 'Windows' };
    },
    async getHighEntropyValues(hints) {
      const out = { brands, mobile: false, platform: 'Windows' };
      if (Array.isArray(hints)) {
        if (hints.includes('architecture')) out.architecture = 'x86';
        if (hints.includes('bitness')) out.bitness = '64';
        if (hints.includes('model')) out.model = '';
        if (hints.includes('platformVersion')) out.platformVersion = '15.0.0';
        if (hints.includes('uaFullVersion')) out.uaFullVersion = '134.0.6998.166';
        if (hints.includes('fullVersionList')) out.fullVersionList = fullVersionList;
        if (hints.includes('wow64')) out.wow64 = false;
      }
      return out;
    },
  };
  defineNavProp('userAgentData', () => fakeUaData);

  // 2. Patch matchMedia for desktop pointer/hover while preserving viewport queries
  if (typeof window.matchMedia === 'function') {
    const origMatchMedia = window.matchMedia.bind(window);
    const makeFakeMql = (query, matches) => ({
      matches,
      media: query,
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() {
        return false;
      },
    });
    window.matchMedia = (query) => {
      const q = String(query || '').toLowerCase();
      if (/pointer\s*:\s*coarse/.test(q) || /hover\s*:\s*none/.test(q)) {
        return makeFakeMql(query, false);
      }
      if (/pointer\s*:\s*fine/.test(q) || /hover\s*:\s*hover/.test(q)) {
        return makeFakeMql(query, true);
      }
      return origMatchMedia(query);
    };
  }

  // 3. GPU & Swapchain Optimization: DPR Render-Scale Cap + WebGPU/WebGL2 Fast Path
  const nativeDpr = Number(window.devicePixelRatio) || 1;
  let dprCap = typeof window.__SPARK_DPR_CAP__ === 'number' ? window.__SPARK_DPR_CAP__ : 1.0;

  function installDprCap() {
    try {
      Object.defineProperty(window, 'devicePixelRatio', {
        configurable: true,
        enumerable: true,
        get: () => (dprCap > 0 ? Math.min(nativeDpr, dprCap) : nativeDpr),
      });
    } catch (_) {}
  }
  installDprCap();

  // Encourage Spark's mobile-friendly preview tier if unset
  try {
    if (!localStorage.getItem('studio.preview-tier')) {
      localStorage.setItem('studio.preview-tier', 'standard');
    }
  } catch (_) {}

  if (navigator.gpu && typeof navigator.gpu.requestAdapter === 'function') {
    const origRequestAdapter = navigator.gpu.requestAdapter.bind(navigator.gpu);
    navigator.gpu.requestAdapter = async (options) => {
      const preferredOpts = { powerPreference: 'high-performance', ...(options || {}) };
      try {
        const primary = await origRequestAdapter(preferredOpts);
        if (primary) return primary;
      } catch (_) {}
      for (const opts of [
        options,
        { ...(options || {}), powerPreference: 'low-power' },
        { ...(options || {}), forceFallbackAdapter: true },
      ]) {
        try {
          const a = await origRequestAdapter(opts);
          if (a) return a;
        } catch (_) {}
      }
      return null;
    };
  }

  // Avoid expensive transparent WebGPU swapchain blending when opaque works
  if (typeof window.GPUCanvasContext === 'function' && GPUCanvasContext.prototype?.configure) {
    const origConfigure = GPUCanvasContext.prototype.configure;
    GPUCanvasContext.prototype.configure = function (cfg) {
      if (cfg && typeof cfg === 'object' && dprCap > 0 && dprCap <= 1.5 && !cfg.alphaMode) {
        return origConfigure.call(this, { ...cfg, alphaMode: 'opaque' });
      }
      return origConfigure.call(this, cfg);
    };
  }

  const origGetContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, attrs) {
    if (type === 'webgl2' || type === 'webgl') {
      const nextAttrs = attrs && typeof attrs === 'object' ? { ...attrs } : {};
      if (!nextAttrs.powerPreference) nextAttrs.powerPreference = 'high-performance';
      if (nextAttrs.desynchronized === undefined) nextAttrs.desynchronized = true;
      if (dprCap > 0 && dprCap <= 1.1 && nextAttrs.antialias === undefined) {
        nextAttrs.antialias = false;
      }
      return origGetContext.call(this, type, nextAttrs);
    }
    return origGetContext.call(this, type, attrs);
  };

  // 4. Zero-Reflow Mobile Responsive Layout Engine (Split | Chat | Scene | Tools | Native)
  const state = {
    inputMode: 'touch',
    viewMode: window.__SPARK_VIEW_MODE__ || 'split',
    desktopWide: !!window.__SPARK_DESKTOP_WIDE__,
    mods: { altKey: false, shiftKey: false, ctrlKey: false },
    activeTouchId: null,
    lastX: 0,
    lastY: 0,
    pinchDist: null,
    lastTarget: null,
    rafPending: false,
    lastSyncMs: 0,
    dockRO: null,
    observedDock: null,
    shellMO: null,
    observedShell: null,
    lastOvKey: '',
  };

  const MOBILE_CSS = `
    html.spark-mobile-ui,
    html.spark-mobile-ui body {
      width: 100% !important;
      max-width: 100vw !important;
      overflow-x: hidden !important;
      overscroll-behavior: none !important;
      -webkit-text-size-adjust: 100% !important;
    }
    html.spark-mobile-ui #unity-app {
      width: 100% !important;
      max-width: 100vw !important;
      overflow-x: hidden !important;
    }
    html.spark-mobile-ui header {
      max-width: 100vw !important;
      overflow-x: auto !important;
      overflow-y: hidden !important;
      scrollbar-width: none !important;
      padding-left: 6px !important;
      padding-right: 6px !important;
      gap: 4px !important;
    }
    html.spark-mobile-ui header::-webkit-scrollbar {
      display: none !important;
    }
    html.spark-mobile-ui header > div {
      flex: 0 0 auto !important;
    }
    html.spark-mobile-ui [role="dialog"] {
      max-width: calc(100vw - 16px) !important;
      max-height: calc(100dvh - 24px) !important;
    }
    html.spark-mobile-ui .workspace-stage {
      min-width: 0 !important;
      max-width: 100vw !important;
      padding: 4px !important;
      gap: 4px !important;
    }
    html.spark-mobile-ui .dv-dockview,
    html.spark-mobile-ui .dv-gridview,
    html.spark-mobile-ui .dv-split-view-container,
    html.spark-mobile-ui .dv-view-container {
      max-width: 100% !important;
      min-width: 0 !important;
    }
    html.spark-mobile-ui.spark-managed .dv-dockview .dv-sash {
      display: none !important;
    }
    html.spark-mobile-ui.spark-managed .dv-dockview .dv-view[data-spark-role] {
      min-width: 0 !important;
      min-height: 0 !important;
      box-sizing: border-box !important;
      contain: layout style !important;
    }
    html.spark-mobile-ui.spark-managed .dv-dockview .dv-groupview {
      min-width: 0 !important;
    }
    html.spark-mobile-ui.spark-managed .dv-dockview .dv-tabs-and-actions-container {
      overflow-x: auto !important;
      scrollbar-width: none !important;
    }
    html.spark-mobile-ui.spark-managed .dv-dockview .dv-tabs-and-actions-container::-webkit-scrollbar {
      display: none !important;
    }

    html.spark-mobile-ui.spark-managed .dv-shell .dv-render-overlay[data-spark-overlay-role="chat"],
    html.spark-mobile-ui.spark-managed .dv-render-overlay[data-spark-overlay-role="chat"] {
      left: var(--spark-ov-left, 0px) !important;
      top: var(--spark-ov-top, 44%) !important;
      width: var(--spark-ov-width, 100%) !important;
      height: var(--spark-ov-height, 56%) !important;
      z-index: 25 !important;
      box-sizing: border-box !important;
      contain: layout style !important;
    }

    @media (orientation: portrait) {
      html.spark-mobile-ui.spark-managed.spark-v-split .dv-dockview .dv-view[data-spark-role="scene"] {
        left: 0 !important;
        top: 0 !important;
        width: 100% !important;
        height: 44% !important;
        z-index: 5 !important;
        opacity: 1 !important;
        pointer-events: auto !important;
      }
      html.spark-mobile-ui.spark-managed.spark-v-split .dv-dockview .dv-view[data-spark-role="chat"] {
        left: 0 !important;
        top: 44% !important;
        width: 100% !important;
        height: 56% !important;
        z-index: 6 !important;
        opacity: 1 !important;
        pointer-events: auto !important;
        padding-top: 4px !important;
      }
      html.spark-mobile-ui.spark-managed.spark-v-split .dv-dockview .dv-view[data-spark-role="tools"] {
        opacity: 0 !important;
        pointer-events: none !important;
        z-index: 1 !important;
      }
      html.spark-mobile-ui.spark-managed.spark-v-split.spark-kbd-open .dv-dockview .dv-view[data-spark-role="scene"] {
        height: 22% !important;
      }
      html.spark-mobile-ui.spark-managed.spark-v-split.spark-kbd-open .dv-dockview .dv-view[data-spark-role="chat"] {
        top: 22% !important;
        height: 78% !important;
      }
    }

    @media (orientation: landscape) {
      html.spark-mobile-ui.spark-managed.spark-v-split .dv-dockview .dv-view[data-spark-role="chat"] {
        left: 0 !important;
        top: 0 !important;
        width: 42% !important;
        height: 100% !important;
        z-index: 6 !important;
        opacity: 1 !important;
        pointer-events: auto !important;
      }
      html.spark-mobile-ui.spark-managed.spark-v-split .dv-dockview .dv-view[data-spark-role="scene"] {
        left: 42% !important;
        top: 0 !important;
        width: 58% !important;
        height: 100% !important;
        z-index: 5 !important;
        opacity: 1 !important;
        pointer-events: auto !important;
        padding-left: 4px !important;
      }
      html.spark-mobile-ui.spark-managed.spark-v-split .dv-dockview .dv-view[data-spark-role="tools"] {
        opacity: 0 !important;
        pointer-events: none !important;
        z-index: 1 !important;
      }
    }

    html.spark-mobile-ui.spark-managed.spark-v-chat .dv-dockview .dv-view[data-spark-role="chat"],
    html.spark-mobile-ui.spark-managed.spark-v-scene .dv-dockview .dv-view[data-spark-role="scene"],
    html.spark-mobile-ui.spark-managed.spark-v-tools .dv-dockview .dv-view[data-spark-role="tools"] {
      left: 0 !important;
      top: 0 !important;
      width: 100% !important;
      height: 100% !important;
      z-index: 10 !important;
      opacity: 1 !important;
      pointer-events: auto !important;
    }
    html.spark-mobile-ui.spark-managed.spark-v-chat .dv-dockview .dv-view[data-spark-role]:not([data-spark-role="chat"]),
    html.spark-mobile-ui.spark-managed.spark-v-scene .dv-dockview .dv-view[data-spark-role]:not([data-spark-role="scene"]),
    html.spark-mobile-ui.spark-managed.spark-v-tools .dv-dockview .dv-view[data-spark-role]:not([data-spark-role="tools"]) {
      left: 0 !important;
      top: 0 !important;
      width: 100% !important;
      height: 100% !important;
      z-index: 1 !important;
      opacity: 0 !important;
      pointer-events: none !important;
    }

    html.spark-mobile-ui.spark-managed.spark-v-scene .dv-render-overlay[data-spark-overlay-role="chat"],
    html.spark-mobile-ui.spark-managed.spark-v-tools .dv-render-overlay[data-spark-overlay-role="chat"] {
      opacity: 0 !important;
      pointer-events: none !important;
      z-index: 1 !important;
    }
    html.spark-mobile-ui.spark-managed.spark-v-split .dv-render-overlay[data-spark-overlay-role="chat"],
    html.spark-mobile-ui.spark-managed.spark-v-chat .dv-render-overlay[data-spark-overlay-role="chat"] {
      opacity: 1 !important;
      z-index: 25 !important;
    }

    html.spark-mobile-ui.spark-touch-canvas canvas {
      touch-action: none !important;
    }
  `;

  function ensureStyle() {
    if (document.getElementById('spark-mobile-css')) return;
    const style = document.createElement('style');
    style.id = 'spark-mobile-css';
    style.textContent = MOBILE_CSS;
    (document.head || document.documentElement).appendChild(style);
  }

  function applyRootClasses() {
    const root = document.documentElement;
    if (!root) return;
    if (state.desktopWide) {
      root.classList.remove(
        'spark-mobile-ui',
        'spark-managed',
        'spark-v-split',
        'spark-v-chat',
        'spark-v-scene',
        'spark-v-tools'
      );
      return;
    }
    root.classList.add('spark-mobile-ui');
    const isNarrow = window.innerWidth < 1024;
    const managed = isNarrow && state.viewMode !== 'native';
    root.classList.toggle('spark-managed', managed);
    root.classList.remove('spark-v-split', 'spark-v-chat', 'spark-v-scene', 'spark-v-tools');
    if (managed) {
      root.classList.add('spark-v-' + state.viewMode);
    }
    root.classList.toggle('spark-touch-canvas', state.inputMode !== 'touch');
  }

  function classifyAndSyncDockViews() {
    const dock = document.querySelector('.dv-dockview');
    if (!dock) return;

    const shell = dock.closest('.dv-shell') || dock.closest('.appui-dockview') || dock.parentElement || document.documentElement;

    if (state.observedDock !== dock && typeof ResizeObserver === 'function') {
      if (state.dockRO) state.dockRO.disconnect();
      state.dockRO = new ResizeObserver(() => scheduleLayoutSync(true));
      state.dockRO.observe(dock);
      state.observedDock = dock;
    }

    // Observe ONLY structural children of shell & outer view-container (zero subtree overhead during chat streaming!)
    const outerContainer = dock.querySelector('.dv-split-view-container > .dv-view-container');
    if (state.observedShell !== shell) {
      if (state.shellMO) state.shellMO.disconnect();
      state.shellMO = new MutationObserver(() => scheduleLayoutSync(true));
      state.shellMO.observe(shell, { childList: true });
      if (outerContainer) state.shellMO.observe(outerContainer, { childList: true });
      state.observedShell = shell;
    }

    if (!outerContainer) return;
    const topViews = Array.from(outerContainer.children).filter(
      (el) => el.classList && el.classList.contains('dv-view')
    );
    if (topViews.length === 0) return;

    const overlays = Array.from(shell.querySelectorAll('.dv-render-overlay'));
    const roleViews = {};

    for (const ov of overlays) {
      const ovRole = ov.querySelector('canvas') ? 'scene' : 'chat';
      if (ov.getAttribute('data-spark-overlay-role') !== ovRole) {
        ov.setAttribute('data-spark-overlay-role', ovRole);
      }
    }

    let hasTools = false;
    let hasChat = false;
    let hasScene = false;

    for (const view of topViews) {
      const tabs = Array.from(view.querySelectorAll('.dv-tab')).map((t) =>
        (t.textContent || '').trim().toLowerCase()
      );
      const tabsText = tabs.join(' ');
      const hasCanvas = !!view.querySelector('canvas');
      const hasTextarea = !!view.querySelector('textarea');

      let role = 'tools';
      if (hasCanvas || /\bscene\b/.test(tabsText)) {
        role = 'scene';
        hasScene = true;
      } else if (hasTextarea || /\bchat\b/.test(tabsText)) {
        role = 'chat';
        hasChat = true;
      } else {
        hasTools = true;
      }
      if (view.getAttribute('data-spark-role') !== role) {
        view.setAttribute('data-spark-role', role);
      }
      if (!roleViews[role]) roleViews[role] = view;
    }

    if (state.viewMode === 'tools' && !hasTools) {
      state.viewMode = hasScene ? 'scene' : hasChat ? 'chat' : 'split';
      applyRootClasses();
    }

    if (document.documentElement.classList.contains('spark-managed') && roleViews.chat) {
      const contentBox = roleViews.chat.querySelector('.dv-content-container') || roleViews.chat;
      const boxRect = contentBox.getBoundingClientRect();
      const ovHost = (overlays[0] && overlays[0].offsetParent) || shell;
      const hostRect = ovHost.getBoundingClientRect();
      if (boxRect.width > 0 && boxRect.height > 0 && hostRect.width > 0) {
        const l = `${Math.round(boxRect.left - hostRect.left)}px`;
        const t = `${Math.round(boxRect.top - hostRect.top)}px`;
        const w = `${Math.round(boxRect.width)}px`;
        const h = `${Math.round(boxRect.height)}px`;
        const key = `${l}|${t}|${w}|${h}`;
        if (key !== state.lastOvKey) {
          state.lastOvKey = key;
          const rootStyle = document.documentElement.style;
          rootStyle.setProperty('--spark-ov-left', l);
          rootStyle.setProperty('--spark-ov-top', t);
          rootStyle.setProperty('--spark-ov-width', w);
          rootStyle.setProperty('--spark-ov-height', h);
        }
      }
    }

    if (!state.desktopWide && window.scrollX !== 0) {
      window.scrollTo(0, window.scrollY);
    }
  }

  function scheduleLayoutSync(force = false) {
    if (state.rafPending) return;
    const now = performance.now();
    if (!force && now - state.lastSyncMs < 180) return;
    state.rafPending = true;
    requestAnimationFrame(() => {
      state.rafPending = false;
      state.lastSyncMs = performance.now();
      ensureStyle();
      applyRootClasses();
      classifyAndSyncDockViews();
    });
  }

  const initObservers = () => {
    ensureStyle();
    applyRootClasses();
    classifyAndSyncDockViews();

    // Watch ONLY until .dv-dockview first mounts, then disconnect heavy body observer!
    if (!document.querySelector('.dv-dockview')) {
      const bootMO = new MutationObserver(() => {
        if (document.querySelector('.dv-dockview')) {
          bootMO.disconnect();
          scheduleLayoutSync(true);
          setTimeout(() => scheduleLayoutSync(true), 250);
        }
      });
      bootMO.observe(document.documentElement, { childList: true, subtree: true });
    }

    let basePortraitH = window.innerHeight > window.innerWidth ? window.innerHeight : 0;
    window.addEventListener('resize', () => {
      if (window.innerHeight > window.innerWidth && window.innerHeight > basePortraitH) {
        basePortraitH = window.innerHeight;
      }
      const kbdOpen =
        window.innerHeight < window.innerWidth
          ? false
          : basePortraitH > 0 && window.innerHeight < basePortraitH * 0.72;
      document.documentElement.classList.toggle('spark-kbd-open', kbdOpen);
      scheduleLayoutSync(true);
      setTimeout(() => scheduleLayoutSync(true), 80);
    });
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initObservers, { once: true });
  } else {
    initObservers();
  }

  // 5. Touch-to-Mouse / 3D Orbit-Pan-Zoom Virtual Controller
  const buttonForMode = (mode) => (mode === 'orbit' ? 2 : mode === 'pan' ? 1 : 0);
  const buttonsMaskForMode = (mode) => (mode === 'orbit' ? 2 : mode === 'pan' ? 4 : 1);

  const dispatchMouse = (target, type, x, y, button, buttons) => {
    if (!target) return;
    const common = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX: x,
      clientY: y,
      screenX: x,
      screenY: y,
      button,
      buttons,
      altKey: state.mods.altKey,
      shiftKey: state.mods.shiftKey,
      ctrlKey: state.mods.ctrlKey,
    };
    try {
      target.dispatchEvent(
        new PointerEvent(
          type === 'mousedown' ? 'pointerdown' : type === 'mousemove' ? 'pointermove' : 'pointerup',
          {
            ...common,
            pointerId: 1,
            pointerType: 'mouse',
            isPrimary: true,
            width: 1,
            height: 1,
            pressure: type === 'mouseup' ? 0 : 0.5,
          }
        )
      );
    } catch (_) {}
    try {
      target.dispatchEvent(new MouseEvent(type, common));
    } catch (_) {}
    if (type === 'mouseup' && button === 2) {
      try {
        target.dispatchEvent(new MouseEvent('contextmenu', common));
      } catch (_) {}
    }
  };

  const dispatchWheel = (target, x, y, deltaY) => {
    if (!target) return;
    try {
      target.dispatchEvent(
        new WheelEvent('wheel', {
          bubbles: true,
          cancelable: true,
          composed: true,
          view: window,
          clientX: x,
          clientY: y,
          deltaX: 0,
          deltaY,
          deltaMode: 0,
          altKey: state.mods.altKey,
          shiftKey: state.mods.shiftKey,
          ctrlKey: state.mods.ctrlKey,
        })
      );
    } catch (_) {}
  };

  const isCanvasTarget = (el) => !!el && el.tagName === 'CANVAS';

  const onTouchStart = (e) => {
    const target0 = e.target;
    if (e.touches.length === 2 && isCanvasTarget(target0)) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      state.pinchDist = Math.hypot(dx, dy);
      state.lastTarget = target0;
      return;
    }
    if (state.inputMode === 'touch' || e.touches.length !== 1) return;
    const t = e.touches[0];
    const target = document.elementFromPoint(t.clientX, t.clientY) || target0;
    if (!isCanvasTarget(target)) return;
    e.preventDefault();
    state.activeTouchId = t.identifier;
    state.lastX = t.clientX;
    state.lastY = t.clientY;
    state.lastTarget = target;
    dispatchMouse(
      target,
      'mousedown',
      t.clientX,
      t.clientY,
      buttonForMode(state.inputMode),
      buttonsMaskForMode(state.inputMode)
    );
  };

  const onTouchMove = (e) => {
    if (e.touches.length === 2 && state.pinchDist !== null) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      const dist = Math.hypot(dx, dy);
      const cx = (e.touches[0].clientX + e.touches[1].clientX) / 2;
      const cy = (e.touches[0].clientY + e.touches[1].clientY) / 2;
      const delta = (state.pinchDist - dist) * 3.0;
      if (Math.abs(delta) > 1.5) {
        const target = document.elementFromPoint(cx, cy) || state.lastTarget || e.target;
        dispatchWheel(target, cx, cy, delta);
        state.pinchDist = dist;
      }
      e.preventDefault();
      return;
    }
    if (state.inputMode === 'touch' || state.activeTouchId === null) return;
    const t = [...e.touches].find((x) => x.identifier === state.activeTouchId);
    if (!t) return;
    e.preventDefault();
    state.lastX = t.clientX;
    state.lastY = t.clientY;
    dispatchMouse(
      state.lastTarget || e.target,
      'mousemove',
      t.clientX,
      t.clientY,
      buttonForMode(state.inputMode),
      buttonsMaskForMode(state.inputMode)
    );
  };

  const onTouchEnd = (e) => {
    if (e.touches.length < 2) state.pinchDist = null;
    if (state.inputMode === 'touch' || state.activeTouchId === null) return;
    const stillActive = [...e.touches].some((x) => x.identifier === state.activeTouchId);
    if (!stillActive) {
      e.preventDefault();
      dispatchMouse(
        state.lastTarget || e.target,
        'mouseup',
        state.lastX,
        state.lastY,
        buttonForMode(state.inputMode),
        0
      );
      state.activeTouchId = null;
    }
  };

  window.addEventListener('touchstart', onTouchStart, { passive: false, capture: true });
  window.addEventListener('touchmove', onTouchMove, { passive: false, capture: true });
  window.addEventListener('touchend', onTouchEnd, { passive: false, capture: true });
  window.addEventListener('touchcancel', onTouchEnd, { passive: false, capture: true });

  window.__sparkMobile = {
    setMode(mode) {
      state.inputMode = ['touch', 'lmb', 'orbit', 'pan'].includes(mode) ? mode : 'touch';
      applyRootClasses();
      return state.inputMode;
    },
    setViewMode(viewMode) {
      state.viewMode = ['split', 'chat', 'scene', 'tools', 'native'].includes(viewMode) ? viewMode : 'split';
      window.__SPARK_VIEW_MODE__ = state.viewMode;
      state.lastOvKey = '';
      applyRootClasses();
      classifyAndSyncDockViews();
      window.dispatchEvent(new Event('resize'));
      setTimeout(() => {
        classifyAndSyncDockViews();
        window.dispatchEvent(new Event('resize'));
      }, 80);
      return state.viewMode;
    },
    setDprCap(cap) {
      dprCap = Number(cap) || 0;
      window.__SPARK_DPR_CAP__ = dprCap;
      installDprCap();
      state.lastOvKey = '';
      window.dispatchEvent(new Event('resize'));
      return window.devicePixelRatio;
    },
    setMod(name, enabled) {
      if (name in state.mods) state.mods[name] = !!enabled;
      return { ...state.mods };
    },
    keyEvent(type, key, code, keyCode) {
      const target = document.querySelector('canvas') || document.activeElement || document.body;
      const opts = {
        key,
        code: code || key,
        keyCode: keyCode || key.charCodeAt(0),
        which: keyCode || key.charCodeAt(0),
        bubbles: true,
        cancelable: true,
        altKey: state.mods.altKey,
        shiftKey: state.mods.shiftKey,
        ctrlKey: state.mods.ctrlKey,
      };
      target.dispatchEvent(new KeyboardEvent(type, opts));
    },
    sendKey(key, code, keyCode) {
      this.keyEvent('keydown', key, code, keyCode);
      setTimeout(() => this.keyEvent('keyup', key, code, keyCode), 40);
    },
    insertPrompt(text) {
      const ta =
        document.querySelector('.dv-render-overlay textarea') ||
        document.querySelector('textarea');
      if (!ta) return false;
      ta.focus();
      const proto = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
      if (proto && proto.set) {
        proto.set.call(ta, text);
      } else {
        ta.value = text;
      }
      ta.dispatchEvent(new Event('input', { bubbles: true }));
      ta.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    },
    async diagnostics() {
      let webgl2 = false;
      let renderer = null;
      try {
        const c = document.createElement('canvas');
        const gl = c.getContext('webgl2');
        webgl2 = !!gl;
        const dbg = gl && gl.getExtension('WEBGL_debug_renderer_info');
        if (dbg) renderer = gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL);
      } catch (_) {}
      let webgpu = false;
      let gpuInfo = null;
      try {
        if (navigator.gpu) {
          const a = await navigator.gpu.requestAdapter();
          webgpu = !!a;
          if (a && a.info) {
            gpuInfo = `${a.info.vendor || ''} ${a.info.architecture || ''} ${a.info.device || ''} ${a.info.description || ''}`.trim();
          }
        }
      } catch (_) {}
      const wasm64 = (() => {
        try {
          return WebAssembly.validate(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0, 5, 3, 1, 4, 0]));
        } catch (_) {
          return false;
        }
      })();
      const canvas = document.querySelector('canvas');
      return {
        webgl2,
        webgpu,
        wasm64,
        renderer,
        gpuInfo,
        viewport: `${window.innerWidth}x${window.innerHeight} (eff dpr ${window.devicePixelRatio} / native ${nativeDpr})`,
        canvasPixels: canvas ? `${canvas.width}x${canvas.height}` : null,
        viewMode: state.viewMode,
        inputMode: state.inputMode,
        platform: navigator.platform,
        maxTouchPoints: navigator.maxTouchPoints,
        coarse: window.matchMedia('(pointer: coarse)').matches,
        fine: window.matchMedia('(pointer: fine)').matches,
        engineArch: window.__studioEngineArch || null,
      };
    },
  };
})();
