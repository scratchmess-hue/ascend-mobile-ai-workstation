/**
 * Android-compatible Playwright-Core loader for VSCodroid.
 * Sets process.platform = 'linux' before importing playwright-core so
 * computeDefaultCacheDirectory() works on Termux-patched Node.js (android).
 */

if (process.platform === 'android') {
  Object.defineProperty(process, 'platform', {
    value: 'linux',
    writable: false,
    enumerable: true,
    configurable: true,
  });
}

const pw = await import('./node_modules/playwright-core/index.mjs');
export const {
  chromium,
  firefox,
  webkit,
  selectors,
  devices,
  errors,
  request,
} = pw;
export default pw.default || pw;
