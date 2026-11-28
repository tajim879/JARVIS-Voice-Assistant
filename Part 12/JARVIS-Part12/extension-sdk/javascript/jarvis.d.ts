// TypeScript declarations for the JARVIS extension API (JSR runtime). The same API exists in js-sandbox extensions and html-ui pages.
// Every call is permission-checked by the host; a call without the matching granted permission rejects with code "permission_denied".
// A capability that is not wired up on the current device rejects with code "capability_unavailable" (never a fake success).

declare interface JarvisError extends Error { code: "permission_denied" | "capability_unavailable" | "bad_request" | "error" }

declare const jarvis: {
  ai: { ask(prompt: string, options?: { maxTokens?: number }): Promise<string> };                         // permission: ai.ask
  ui: { show(page?: string): Promise<unknown> };                                                          // permission: ui.show
  notification: { send(n: { title: string; body?: string }): Promise<true> };                             // permission: notification.send
  voice: { speak(text: string, options?: object): Promise<true> };                                        // permission: voice.speak
  memory: {                                                                                                // memory.read / memory.write (own private space)
    read(key: string, options?: { scope?: "own" | "user" }): Promise<any>;                                //   scope "user": memory.user.read (high risk)
    write(key: string, value: any, options?: { scope?: "own" | "user" }): Promise<true | number>;         //   scope "user": memory.user.write (high risk)
  };
  device: { getInfo(): Promise<{ os: string; release: string; arch: string; [k: string]: unknown }> };    // permission: device.info
  workflow: { start(id: string, variables?: object): Promise<object> };                                   // permission: workflow.run
  files: {                                                                                                 // permission: files.select
    select(options?: object): Promise<Array<{ handle: string; name: string; size: number }>>;
    read(handle: string, options?: { maxBytes?: number; binary?: boolean }): Promise<{ text?: string; base64?: string; truncated: boolean }>;
  };
  events: { on(name: string, handler: (payload: any) => void): Promise<true>; emit(name: string, payload?: any): Promise<number> };  // events.subscribe; names: jarvis.* or ext.<your id>.*
  storage: { get(key: string): Promise<any>; set(key: string, value: any): Promise<true> };               // always allowed: your own 1 MB private store
  network: { fetch(url: string, options?: { method?: string; headers?: object; body?: string }): Promise<{ data: string }> };  // permission: network.http (hosts declared in manifest)
};
