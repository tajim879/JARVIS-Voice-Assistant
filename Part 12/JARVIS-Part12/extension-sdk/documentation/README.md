# JARVIS Extension SDK

1. Copy a template from `extension-sdk/templates/` (`js-extension`, `html-ui-extension`, `workflow-extension`, `http-tool-extension`).
2. Edit `manifest.json`; request only the permissions you need and give each an honest reason.
3. `python scripts/jsr_tool.py build <folder> my.jsr [--key my.private]` (generate keys with `keygen`).
4. `python scripts/jsr_tool.py validate my.jsr`, then `install my.jsr --grant <ids>` or import it in the Hub (Extensions > Install .jsr).

## JavaScript extension
```js
module.exports = {
  greet: async (args) => {                       // a tool: declared in manifest "tools", called by the assistant or launcher
    const n = ((await jarvis.memory.read('count')) || 0) + 1;
    await jarvis.memory.write('count', n);
    await jarvis.notification.send({ title: 'Hello ' + args.name, body: 'Greeting ' + n });
    return { greeting: 'Hello, ' + args.name + '!', count: n };
  },
  onLaunch: async () => true                       // optional hook named in manifest hooks.onLaunch
};
```
There is no `require`, `process`, `fetch` or file system: use the `jarvis.*` API. Return values must be JSON.
## HTML UI extension
Put `ui/index.html` in the package and reference your own files; `/__jarvis/sdk.js` is injected automatically and defines `window.jarvis`. Inline scripts are blocked by the CSP: use separate `.js` files.
## Declarative HTTP tools
`tools.json` uses the Part 11 plugin schema (`name, description, method, url, headers, body, params, required, response_path, confirm`). Placeholders `{{param}}` are URL-encoded in URLs and JSON-escaped in bodies. Put secrets in headers as `{{secret:NAME}}`; the value comes from the user's secret store, never from the package.
## Workflows
See `extension-sdk/templates/workflow-extension/`. Step types: set, if, delay, notify, ai, extension, device, file_write, log, stop. Conditions use variable names (`count > 3 and name contains 'a'`), never code.
## Testing
`tests/test_jsr_runtime.py` shows how to install and call extensions in a temporary store.
