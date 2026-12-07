// The terminal panel's logic that needs no DOM and no ComfyUI: key routing, reconnect timing, the socket's
// address and its messages. terminal.js imports it; tests/web/ runs it under Node. ComfyUI imports every .js
// under web/ as an extension: this module only exports.

// On macOS copy, paste and the app's shortcuts are Cmd keys, so every Ctrl key can go to the shell, as in
// VS Code. The test is xterm's own (navigator.platform).
export function isMac(platform) {
	return /Mac|iPhone|iPad|iPod/.test(platform ?? "");
}

// xterm's custom key handler: false keeps a key from the shell, so the browser copies or pastes. On macOS
// Cmd+C and Cmd+V; elsewhere Ctrl+C copies a selection and otherwise interrupts, Ctrl+V pastes. Returns
// "copy" when a copy happens, for the caller to clear the selection after it.
export function keyAction(event, mac, hasSelection) {
	if (event.type !== "keydown" || !(mac ? event.metaKey : event.ctrlKey)) return "shell";
	const key = event.key.toLowerCase();
	if (key === "c" && hasSelection) return "copy";
	if (key === "v") return "paste";
	return "shell";
}

// Whether a key event inside the panel may reach ComfyUI's shortcuts (which listen on window). None may,
// except on macOS the Cmd keys: xterm stops the few it sends to the shell, and without ComfyUI's Cmd+S or
// Cmd+O the browser would open its own dialogs.
export function passesToComfyUI(event, mac) {
	return mac && event.metaKey;
}

// The delay before reconnect attempt n (1, 2, ...): 1 s, 2 s, 4 s, ... up to 30 s.
export function reconnectDelay(failures) {
	return Math.min(1000 * 2 ** Math.max(failures - 1, 0), 30000);
}

// The close code the server uses when another page attached to the shell: no reconnect, or the two pages
// would take it from each other forever.
export const CLOSE_REPLACED = 4001;

export function shouldReconnect(code) {
	return code !== CLOSE_REPLACED;
}

// A route's ws:// or wss:// address from the http one ComfyUI's api.apiURL gives (a path, under a proxy's
// subpath too).
export function socketURL(httpURL, base) {
	const url = new URL(httpURL, base);
	url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
	return url.href;
}

// A text frame from the server: {type: "exit", code}. Anything else is ignored.
export function parseControl(text) {
	try {
		const message = JSON.parse(text);
		return message && typeof message === "object" && typeof message.type === "string" ? message : null;
	} catch {
		return null;
	}
}

export function resizeMessage(rows, cols) {
	return JSON.stringify({ type: "resize", rows, cols });
}

// The tab to show after one is removed: the next, else the previous, else none.
export function nextActive(ids, removed, active) {
	if (active !== removed) return active;
	const index = ids.indexOf(removed);
	return ids[index + 1] ?? ids[index - 1] ?? null;
}
