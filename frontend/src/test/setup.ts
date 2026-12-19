/* jsdom has no ResizeObserver, DOMMatrix or WebGL. Stub just enough for React Flow and for 3D detection (3D then falls back to 2D). */
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: unknown }).ResizeObserver ??= ResizeObserverStub;

class DOMMatrixStub {
  m22 = 1;
  constructor(_init?: unknown) {}
}
(globalThis as unknown as { DOMMatrixReadOnly: unknown }).DOMMatrixReadOnly ??= DOMMatrixStub;

// No GPU in CI: report "no WebGL" without jsdom's noisy "not implemented" error.
HTMLCanvasElement.prototype.getContext = (() => null) as unknown as typeof HTMLCanvasElement.prototype.getContext;

if (!window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener() {},
    removeEventListener() {},
    addListener() {},
    removeListener() {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

// cmdk scrolls the highlighted item into view; jsdom doesn't implement it.
if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {};
