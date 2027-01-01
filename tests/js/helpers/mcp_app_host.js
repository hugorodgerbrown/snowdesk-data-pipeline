/*
 * tests/js/helpers/mcp_app_host.js — an MCP Apps host for testing a ui:// view (SNOW-1795).
 *
 * Loads one of apps/mcp_server/ui/*.html into its own jsdom window and plays
 * the host's half of the MCP Apps postMessage dialect (spec 2026-01-26)
 * against it, so a test drives the real view the way Claude does: the
 * handshake, the tool result, the view's proxied tools/call requests and
 * its ui/open-link requests. SNOW-1796 reuses it. Not a test module:
 * vitest.config.mjs only collects files named test_*.js.
 *
 * Loading strategy
 * ----------------
 * The view is a whole document with inline scripts, so it gets a window of
 * its own: an iframe in the test's jsdom document, written with
 * ``document.write`` (jsdom ignores ``srcdoc``), which runs its inline
 * scripts because Vitest's jsdom runs scripts. Importing ``jsdom`` itself to
 * make a second window fails under the suite's ``vmThreads`` pool. External
 * scripts are not fetched, so ``maplibregl`` is undefined and a view takes
 * its SVG path. ``ResizeObserver``, which jsdom lacks, is a no-op in the
 * view's window, set before its document is written.
 *
 * The view's ``window.parent`` is the test's window, so its messages arrive
 * there as ``message`` events; the host answers by dispatching ``message``
 * events in the view's window. jsdom's ``postMessage`` sets no ``source``,
 * and a view checks ``event.source === window.parent`` to know its host, so
 * the host's events carry the test's window as their ``source``.
 *
 * Usage
 * -----
 *   const app = loadMcpApp('apps/mcp_server/ui/alps_week.html', {
 *     tools: { get_alps_week_dots: (args) => ({ structuredContent: DOTS }) },
 *   });
 *   await app.settle();                       // handshake done
 *   app.toolResult({ structuredContent: WEEK });
 *   await app.settle();                       // view drawn, dots fetched
 *   app.document.querySelector(...);
 *
 * A tool handler returns the CallToolResult's fields (``isError`` defaults to
 * false), or throws to fail the request with a JSON-RPC error. A tool with no
 * handler answers ``isError: true``, as a host refusing it would.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

/** The repository root, where the view paths are resolved from. */
const ROOT = resolve(import.meta.dirname, '..', '..', '..');

/**
 * Load a view and stand up its host.
 *
 * @param {string} path The view's HTML, relative to the repository root.
 * @param {object} [options]
 * @param {object} [options.hostContext] ``ui/initialize``'s hostContext.
 * @param {object} [options.hostCapabilities] Its hostCapabilities; open
 *     links are allowed unless this says otherwise.
 * @param {Object<string, Function>} [options.tools] Handlers for the view's
 *     proxied ``tools/call`` requests, by tool name.
 * @returns {object} The host: the view's ``window`` and ``document``, what
 *     it sent (``requests``, ``notifications``, ``toolCalls``,
 *     ``openedLinks``), its script ``errors`` and ``warnings``, and ``toolResult``,
 *     ``notify``, ``settle`` and ``close``.
 */
export function loadMcpApp(path, options = {}) {
  const {
    hostContext = { theme: 'light' },
    hostCapabilities = { openLinks: {} },
    tools = {},
  } = options;
  const html = readFileSync(resolve(ROOT, path), 'utf8');

  const host = {
    window: null,
    document: null,
    requests: [],
    notifications: [],
    toolCalls: [],
    openedLinks: [],
    errors: [],
    warnings: [],
  };

  const frame = document.createElement('iframe');
  document.body.appendChild(frame);
  const view = frame.contentWindow;
  view.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  // A view's own warnings (MapLibre abandoned, say) are kept, not printed.
  view.console.warn = (...args) => host.warnings.push(args.join(' '));
  view.addEventListener('error', (event) => host.errors.push(event.error || new Error(event.message)));
  host.window = view;

  /**
   * Post a message into the view, a task later, as postMessage does.
   *
   * @param {object} data The JSON-RPC message.
   */
  function post(data) {
    setTimeout(() => {
      if (!host.window) return;
      const event = new view.MessageEvent('message', { data });
      Object.defineProperty(event, 'source', { value: window });
      view.dispatchEvent(event);
    }, 0);
  }

  /**
   * Answer one of the view's requests.
   *
   * @param {object} message The request.
   * @returns {Promise<object>} The result.
   */
  async function answer(message) {
    const params = message.params || {};
    if (message.method === 'ui/initialize') {
      return { protocolVersion: '2026-01-26', hostCapabilities, hostContext };
    }
    if (message.method === 'tools/call') {
      host.toolCalls.push({ name: params.name, arguments: params.arguments || {} });
      const handler = tools[params.name];
      if (!handler) {
        return { content: [{ type: 'text', text: `Unknown tool: ${params.name}` }], isError: true };
      }
      const result = await handler(params.arguments || {});
      return { content: [], isError: false, ...result };
    }
    if (message.method === 'ui/open-link') {
      host.openedLinks.push(params.url);
      return {};
    }
    return {};
  }

  /**
   * Take one message from the view: record it, and answer a request.
   *
   * @param {MessageEvent} event The view's message, on the test's window.
   */
  function receive(event) {
    if (!host.window) return;
    // Copied, as a real postMessage would, so the host keeps nothing shared.
    const message = JSON.parse(JSON.stringify(event.data));
    if (!message || message.jsonrpc !== '2.0' || !message.method) return;
    if (!('id' in message)) {
      host.notifications.push(message);
      return;
    }
    host.requests.push(message);
    answer(message).then(
      (result) => post({ jsonrpc: '2.0', id: message.id, result }),
      (error) => post({ jsonrpc: '2.0', id: message.id, error: { code: -32603, message: error.message } }),
    );
  }
  window.addEventListener('message', receive);

  view.document.open();
  view.document.write(html);
  view.document.close();
  host.document = view.document;

  /**
   * Send the view a notification.
   *
   * @param {string} method The notification's method.
   * @param {object} params Its params.
   */
  host.notify = (method, params) => post({ jsonrpc: '2.0', method, params });

  /**
   * Send the view its tool's result, as ``ui/notifications/tool-result``.
   *
   * @param {object} result The CallToolResult's fields; ``isError`` defaults
   *     to false.
   */
  host.toolResult = (result) =>
    host.notify('ui/notifications/tool-result', { content: [], isError: false, ...result });

  /**
   * Wait until the view and the host have answered each other.
   *
   * @param {number} [rounds] How many tasks to wait; each round trip takes one.
   * @returns {Promise<void>}
   */
  host.settle = async (rounds = 10) => {
    for (let i = 0; i < rounds; i++) {
      await new Promise((done) => setTimeout(done, 0));
    }
  };

  /** Stop answering and remove the view. */
  host.close = () => {
    host.window = null;
    window.removeEventListener('message', receive);
    frame.remove();
  };

  return host;
}
