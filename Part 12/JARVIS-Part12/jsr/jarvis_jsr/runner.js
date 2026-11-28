'use strict';
// JSR JavaScript sandbox runner. Started by runtime_js.py as:
//   node --permission --allow-fs-read=<ext dir> --allow-fs-read=<this dir> runner.js <extDir> <entryFile> <syncTimeoutMs>
// Layers: (1) Node permission model (no fs write, no child_process, no worker, no native addons),
//         (2) network modules patched + OS-level network namespace where the host provides it,
//         (3) extension code runs in a separate vm context with eval/new Function disabled and sees ONLY
//             primitives-based bridge functions, (4) every API call is checked by the Python host.
// This is defence in depth, not a perfect sandbox. See jsr/specification/JSR_SPECIFICATION.md section 9.
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const readline = require('readline');

function blocked(what) { return function () { throw new Error(what + ' is blocked in the JSR sandbox'); }; }
try {
  const net = require('net');
  net.Socket.prototype.connect = blocked('network'); net.connect = net.createConnection = blocked('network');
  net.Server.prototype.listen = blocked('network');
  require('tls').connect = blocked('network');
  require('dgram').createSocket = blocked('network');
  const dns = require('dns');
  for (const k of Object.keys(dns)) if (typeof dns[k] === 'function' && /^(lookup|resolve|reverse)/.test(k)) dns[k] = blocked('dns');
  if (dns.promises) for (const k of Object.keys(dns.promises)) dns.promises[k] = blocked('dns');
  const http = require('http'), https = require('https');
  http.request = http.get = https.request = https.get = blocked('network');
  globalThis.fetch = undefined; globalThis.WebSocket = undefined; globalThis.XMLHttpRequest = undefined;
  process.binding = undefined; process.dlopen = blocked('native modules');
} catch (e) { /* best effort */ }

const [extDir, entryFile, timeoutArg] = process.argv.slice(2);
const SYNC_TIMEOUT = parseInt(timeoutArg || '5000', 10);
function send(o) { process.stdout.write(JSON.stringify(o) + '\n'); }

// Only strings/numbers cross the membrane. Nothing from this realm is ever handed to extension code except these
// functions, which return undefined, and which never throw.
const sandbox = Object.create(null);
sandbox.__hostCall = function (s) { try { const a = JSON.parse(String(s)); send({ t: 'call', id: a[0], method: a[1], params: a[2] }); } catch (e) {} };
sandbox.__hostLog = function (level, msg) { try { send({ t: 'log', level: String(level).slice(0, 8), msg: String(msg).slice(0, 4000) }); } catch (e) {} };
sandbox.__hostTimer = function (id, ms) { try { setTimeout(() => deliver('fire', { id: id }), Math.min(Math.max(ms | 0, 0), 600000)); } catch (e) {} };
sandbox.__hostResult = function (s) { try { const a = JSON.parse(String(s)); send({ t: 'result', id: a.id, ok: a.ok, value: a.value, error: a.error }); } catch (e) {} };
const context = vm.createContext(sandbox, { codeGeneration: { strings: false, wasm: false } });

const bootstrap = `(function (hostCall, hostLog, hostTimer, hostResult) {
  'use strict';
  const calls = new Map(); let seq = 0;
  const timers = new Map(); let tseq = 0;
  const eventHandlers = Object.create(null);
  const module = { exports: {} };
  function rpc(method, params) {
    return new Promise(function (resolve, reject) {
      const id = ++seq; calls.set(id, { resolve: resolve, reject: reject });
      hostCall(JSON.stringify([id, method, params === undefined ? null : params]));
    });
  }
  const o = function (x) { return Object.freeze(x); };
  const jarvis = o({
    ai: o({ ask: function (prompt, options) { return rpc('ai.ask', { prompt: prompt, options: options || {} }); } }),
    ui: o({ show: function (page) { return rpc('ui.show', { page: page }); } }),
    notification: o({ send: function (n) { return rpc('notification.send', n); } }),
    voice: o({ speak: function (text, options) { return rpc('voice.speak', { text: text, options: options || {} }); } }),
    memory: o({
      read: function (key, options) { return rpc('memory.read', { key: key, options: options || {} }); },
      write: function (key, value, options) { return rpc('memory.write', { key: key, value: value, options: options || {} }); }
    }),
    device: o({ getInfo: function () { return rpc('device.getInfo', {}); } }),
    workflow: o({ start: function (id, variables) { return rpc('workflow.start', { id: id, variables: variables || {} }); } }),
    files: o({
      select: function (options) { return rpc('files.select', options || {}); },
      read: function (handle, options) { return rpc('files.read', { handle: handle, options: options || {} }); }
    }),
    events: o({
      on: function (name, fn) { (eventHandlers[name] = eventHandlers[name] || []).push(fn); return rpc('events.on', { name: name }); },
      emit: function (name, payload) { return rpc('events.emit', { name: name, payload: payload }); }
    }),
    storage: o({
      get: function (key) { return rpc('storage.get', { key: key }); },
      set: function (key, value) { return rpc('storage.set', { key: key, value: value }); }
    }),
    network: o({ fetch: function (url, options) { return rpc('network.fetch', { url: url, options: options || {} }); } })
  });
  globalThis.jarvis = jarvis;
  const log = function (level) { return function () { hostLog(level, Array.prototype.map.call(arguments, String).join(' ')); }; };
  globalThis.console = o({ log: log('info'), info: log('info'), warn: log('warn'), error: log('error') });
  globalThis.setTimeout = function (fn, ms) { const id = ++tseq; timers.set(id, fn); hostTimer(id, ms); return id; };
  globalThis.clearTimeout = function (id) { timers.delete(id); };
  globalThis.module = module; globalThis.exports = module.exports;
  function respond(id, ok, value, error) {
    let text;
    try { text = JSON.stringify({ id: id, ok: ok, value: value === undefined ? null : value, error: error }); }
    catch (e) { text = JSON.stringify({ id: id, ok: false, value: null, error: { message: 'result is not JSON-serialisable' } }); }
    hostResult(text);
  }
  return function (kind, json) {
    const msg = JSON.parse(json);
    if (kind === 'reply') {
      const c = calls.get(msg.id); if (!c) return 'x'; calls.delete(msg.id);
      if (msg.ok) c.resolve(msg.value);
      else { const e = new Error(msg.error && msg.error.message || 'error'); e.code = msg.error && msg.error.code; c.reject(e); }
      return 'ok';
    }
    if (kind === 'fire') { const f = timers.get(msg.id); timers.delete(msg.id); if (typeof f === 'function') f(); return 'ok'; }
    if (kind === 'event') {
      (eventHandlers[msg.name] || []).forEach(function (f) { try { f(msg.payload); } catch (e) { hostLog('error', e && e.message); } });
      return 'ok';
    }
    if (kind === 'exports') return JSON.stringify(Object.keys(module.exports));
    if (kind === 'invoke') {
      const fn = module.exports[msg.fn];
      if (typeof fn !== 'function') { respond(msg.id, false, null, { message: 'no such function: ' + msg.fn }); return 'ok'; }
      let r;
      try { r = fn(msg.args); }            // synchronous part runs inside the vm timeout
      catch (e) { respond(msg.id, false, null, { message: String(e && e.message || e) }); return 'ok'; }
      Promise.resolve(r).then(
        function (v) { respond(msg.id, true, v); },
        function (e) { respond(msg.id, false, null, { message: String(e && e.message || e) }); });
      return 'ok';
    }
    return 'x';
  };
})`;

let internal;
try {
  internal = vm.runInContext(bootstrap, context, { timeout: 2000 })(sandbox.__hostCall, sandbox.__hostLog, sandbox.__hostTimer, sandbox.__hostResult);
  delete sandbox.__hostCall; delete sandbox.__hostLog; delete sandbox.__hostTimer; delete sandbox.__hostResult;
} catch (e) { send({ t: 'fatal', error: 'bootstrap failed: ' + e.message }); process.exit(3); }

const holder = Object.create(null);
function deliver(kind, obj) {
  try {
    sandbox.__k = kind; sandbox.__j = JSON.stringify(obj); sandbox.__f = internal;
    return vm.runInContext('__f(__k, __j)', context, { timeout: SYNC_TIMEOUT });
  } catch (e) {
    send({ t: 'log', level: 'error', msg: 'extension code failed: ' + String(e && e.message).slice(0, 500) });
    if (kind === 'invoke') send({ t: 'result', id: obj.id, ok: false, error: { message: 'extension code timed out or failed: ' + String(e && e.message).slice(0, 120) } });
    return null;
  } finally { delete sandbox.__k; delete sandbox.__j; delete sandbox.__f; }
}

try {
  const code = fs.readFileSync(path.join(extDir, entryFile), 'utf8');
  vm.runInContext(code, context, { filename: entryFile, timeout: SYNC_TIMEOUT });
} catch (e) { send({ t: 'fatal', error: 'extension failed to load: ' + String(e && e.message).slice(0, 500) }); process.exit(4); }
send({ t: 'ready', exports: JSON.parse(deliver('exports', {}) || '[]') });

readline.createInterface({ input: process.stdin }).on('line', function (line) {
  let m; try { m = JSON.parse(line); } catch (e) { return; }
  if (m.t === 'invoke') deliver('invoke', { id: m.id, fn: m.fn, args: m.args });
  else if (m.t === 'reply') deliver('reply', { id: m.id, ok: m.ok, value: m.value, error: m.error });
  else if (m.t === 'event') deliver('event', { name: m.name, payload: m.payload });
  else if (m.t === 'stop') process.exit(0);
}).on('close', function () { process.exit(0); });
