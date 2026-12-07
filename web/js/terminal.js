// The Terminal tab in ComfyUI's bottom panel, next to Logs, like VS Code's terminal panel: a tab per shell, "+"
// opens another, the x on a tab ends its shell. The shells run in ComfyUI's server (nodes/terminal.py) and
// outlive the page: each opening of the panel lists them, and a reconnect replays their recent output. The
// panel asks for the terminal's password once, and says why when the terminal is off.
import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";
import {
	isMac,
	keyAction,
	nextActive,
	parseControl,
	passesToComfyUI,
	reconnectDelay,
	resizeMessage,
	shouldReconnect,
	socketURL,
} from "./terminal_core.js";

const MAC = isMac(navigator.platform);
const PREFIX = "bcterminal";

const STYLE = `
.${PREFIX} { display: flex; flex-direction: column; height: 100%; }
.${PREFIX} [hidden] { display: none !important; }
.${PREFIX}-bar { display: flex; flex-shrink: 0; align-items: center; gap: 2px; padding: 2px 8px; overflow-x: auto; border-bottom: 1px solid var(--border); }
.${PREFIX}-bar button { display: flex; align-items: center; gap: 8px; padding: 2px 8px; border: 0; border-radius: 4px; background: none; color: var(--muted-foreground); font: inherit; font-size: 12px; white-space: nowrap; cursor: pointer; }
.${PREFIX}-bar button:hover { background: var(--accent); color: var(--foreground); }
.${PREFIX}-bar button.active { background: var(--muted); color: var(--foreground); }
.${PREFIX}-bar .pi { font-size: 10px; }
.${PREFIX}-area { position: relative; flex-grow: 1; }
.${PREFIX}-area > div { position: absolute; inset: 4px 0 0 8px; }
.${PREFIX}-notice { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; padding: 16px; color: var(--foreground); font-size: 13px; max-width: 640px; }
.${PREFIX}-notice form { display: flex; gap: 8px; }
.${PREFIX}-notice input { padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; background: var(--background); color: var(--foreground); font: inherit; }
.${PREFIX}-notice button { padding: 4px 12px; border: 0; border-radius: 4px; background: var(--primary); color: var(--primary-foreground, var(--foreground)); font: inherit; cursor: pointer; }
.${PREFIX}-notice .error { color: var(--destructive, #e5484d); }
`;

let Terminal, FitAddon; // xterm.js, loaded once logged in
let loading, opening, link;
const terminals = new Map(); // id -> { id, number, term, fitAddon, host, tab, socket, failures, replaced }
let active = null;
let fitTimer;

function element(tag, properties = {}) {
	return Object.assign(document.createElement(tag), properties);
}

const root = element("div", { className: PREFIX });
const bar = element("div", { className: `${PREFIX}-bar` });
const area = element("div", { className: `${PREFIX}-area` });
const notice = element("div", { className: `${PREFIX}-notice`, hidden: true });
const add = element("button", { title: "New terminal", onclick: () => create().catch(report) });
add.append(element("i", { className: "pi pi-plus" }));
bar.append(add);
root.append(bar, area, notice);
// ComfyUI's keybindings listen on window (keydown). xterm stops the keys it sends to the shell; the others
// (Ctrl+, Ctrl+`, Ctrl+Shift+E, ...) would still act on the graph, and typing in the password field would run
// shortcuts. keyup passes, so a Shift held while focus moves is not left pressed.
for (const type of ["keydown", "keypress"]) {
	root.addEventListener(type, (event) => passesToComfyUI(event, MAC) || event.stopPropagation());
}

const resizeObserver = new ResizeObserver(() => {
	clearTimeout(fitTimer);
	fitTimer = setTimeout(fit, 25);
});

class LoginNeeded extends Error {}

function report(error) {
	if (error instanceof LoginNeeded) return showLogin();
	app.extensionManager.toast.add({
		severity: "error",
		summary: "Terminal",
		detail: String(error?.message ?? error),
		life: 6000,
	});
}

async function request(method, route, body = undefined) {
	const response = await api.fetchApi(`/bcterminal${route}`, {
		method,
		cache: "no-store",
		headers: body === undefined ? {} : { "Content-Type": "application/json" },
		body: body === undefined ? undefined : JSON.stringify(body),
	});
	if (response.status === 401) throw new LoginNeeded("log in to the terminal first");
	return response;
}

async function failure(response, what) {
	const message = await response
		.json()
		.then((data) => data?.error)
		.catch(() => null);
	return new Error(`${what}: ${message ?? response.status}`);
}

// The panel's own colours, so the terminal follows the colour palette (xterm keeps its ANSI colours).
function theme() {
	const style = getComputedStyle(document.documentElement);
	const color = (name) => style.getPropertyValue(name).trim();
	return {
		background: color("--background"),
		foreground: color("--foreground"),
		cursor: color("--foreground"),
		cursorAccent: color("--background"),
		selectionBackground: color("--primary"), // xterm makes an opaque one translucent
	};
}

// xterm.js comes from the pack's own route, which serves it with a JavaScript MIME type on every platform.
async function load() {
	const vendor = (name) => new URL(api.apiURL(`/bcterminal/vendor/${name}`), location.href).href;
	link?.remove();
	link = element("link", { rel: "stylesheet", href: vendor("xterm.css") });
	const css = new Promise((resolve, reject) =>
		Object.assign(link, { onload: resolve, onerror: () => reject(new Error(`could not load ${link.href}`)) }),
	);
	document.head.append(link);
	const [xtermModule, fitModule] = await Promise.all([import(vendor("xterm.mjs")), import(vendor("addon-fit.mjs")), css]);
	({ Terminal } = xtermModule);
	({ FitAddon } = fitModule);
	new MutationObserver(() => {
		const colors = theme();
		for (const { term } of terminals.values()) term.options.theme = colors;
	}).observe(document.documentElement, { attributeFilter: ["style", "class"] });
}

function showNotice(...children) {
	notice.replaceChildren(...children);
	notice.hidden = false;
	area.hidden = true;
	bar.hidden = true;
}

function hideNotice() {
	notice.hidden = true;
	area.hidden = false;
	bar.hidden = false;
}

function showOff(reason) {
	showNotice(element("strong", { textContent: "The terminal is off." }), element("span", { textContent: reason }));
}

function showLogin(message = "") {
	for (const id of [...terminals.keys()]) remove(id);
	const input = element("input", { type: "password", placeholder: "Password", autocomplete: "current-password" });
	const error = element("span", { className: "error", textContent: message });
	const form = element("form");
	form.append(input, element("button", { type: "submit", textContent: "Log in" }));
	form.onsubmit = async (event) => {
		event.preventDefault();
		error.textContent = "";
		const response = await request("POST", "/login", { password: input.value }).catch((e) => e);
		if (response instanceof Response && response.ok) {
			hideNotice();
			return open().catch(report);
		}
		error.textContent =
			response instanceof Response ? (response.status === 403 ? "Wrong password." : `Login failed (${response.status}).`) : String(response);
		input.select();
	};
	showNotice(
		element("strong", { textContent: "Terminal password" }),
		element("span", {
			textContent:
				"Asked once on this browser: the login is remembered, across ComfyUI restarts. The password is BCTERMINAL_PASSWORD, or the generated one in ComfyUI/user/__bcterminal/password.",
		}),
		form,
		error,
	);
	requestAnimationFrame(() => input.focus());
}

function send(t, data) {
	if (t.socket?.readyState === WebSocket.OPEN) t.socket.send(data);
}

// Fits the visible terminal and gives the shell its size. A hidden panel measures 0: never fit then, or the
// shell would shrink to a sliver.
function fit() {
	const t = terminals.get(active);
	if (!t?.term.element || !t.host.offsetParent || !t.host.clientWidth) return;
	t.fitAddon.fit();
	send(t, resizeMessage(t.term.rows, t.term.cols));
}

const encoder = new TextEncoder();

function connect(t) {
	t.replaced = false;
	const socket = new WebSocket(socketURL(api.apiURL(`/bcterminal/shells/${t.id}/ws`), location.href));
	socket.binaryType = "arraybuffer";
	t.socket = socket;
	socket.onopen = () => {
		t.failures = 0;
		t.term.reset(); // the server replays the shell's recent output next, on every attach
		if (t.id === active) fit();
	};
	socket.onmessage = (event) => {
		if (event.data instanceof ArrayBuffer) return t.term.write(new Uint8Array(event.data));
		if (parseControl(event.data)?.type === "exit") remove(t.id); // the shell exited
	};
	// Dropped (ComfyUI restarted, a proxy's timeout, a network change): reconnect while the shell runs, after
	// 1 s, 2 s, 4 s, ... up to 30 s. Taken by another page: say so, and take it back only when selected.
	socket.onclose = async (event) => {
		if (t.socket !== socket) return; // closed by remove()
		if (!shouldReconnect(event.code)) {
			t.replaced = true;
			t.term.write("\r\n[this shell is open in another window: select its tab to show it here]\r\n");
			return;
		}
		const response = await request("GET", "/shells").catch((error) => error);
		if (t.socket !== socket) return;
		if (response instanceof LoginNeeded) return showLogin();
		if (response instanceof Response && response.ok) {
			const ids = (await response.json()).map(({ id }) => id);
			if (!ids.includes(t.id)) return remove(t.id);
		}
		t.failures += 1;
		if (t.failures === 5) t.term.write("\r\n[terminal unreachable, still trying to reconnect]\r\n");
		setTimeout(() => t.socket === socket && connect(t), reconnectDelay(t.failures));
	};
}

function attach({ id, number }) {
	if (terminals.has(id)) return;
	const term = new Terminal({ theme: theme() });
	const fitAddon = new FitAddon();
	term.loadAddon(fitAddon);
	const close = element("i", { className: "pi pi-times", title: "Close terminal (ends its shell)" });
	const tab = element("button", {
		onclick: (event) => (event.target === close ? end(id).catch(report) : select(id, true)),
	});
	tab.append(`Terminal ${number}`, close);
	const t = { id, number, term, fitAddon, host: element("div"), tab, socket: null, failures: 0, replaced: false };
	term.attachCustomKeyEventHandler((event) => {
		const action = keyAction(event, MAC, term.hasSelection());
		if (action === "copy" && !MAC) setTimeout(() => term.clearSelection()); // the next Ctrl+C interrupts
		return action === "shell";
	});
	term.onData((data) => send(t, encoder.encode(data)));
	term.onBinary((data) => send(t, Uint8Array.from(data, (c) => c.charCodeAt(0))));
	terminals.set(id, t);
	area.append(t.host);
	bar.insertBefore(tab, add);
	connect(t);
}

function select(id, focus = false) {
	active = id;
	for (const [key, t] of terminals) {
		t.host.hidden = key !== id;
		t.tab.classList.toggle("active", key === id);
	}
	const t = terminals.get(id);
	if (!t || !root.isConnected) {
		if (focus && root.isConnected) add.focus(); // none left: keys still stay out of ComfyUI's shortcuts
		return;
	}
	if (t.replaced) connect(t); // taken back from the other window
	if (!t.term.element) t.term.open(t.host); // xterm measures its font on open: only once visible
	requestAnimationFrame(() => {
		fit();
		if (focus) t.term.focus();
	});
}

function remove(id) {
	const t = terminals.get(id);
	if (!t) return;
	// Removing the focused terminal or tab drops the focus to <body>, where the next keys would run ComfyUI's
	// shortcuts: if the panel had it, it goes to the terminal shown next.
	const focused = root.contains(document.activeElement);
	const next = nextActive([...terminals.keys()], id, active);
	terminals.delete(id);
	const socket = t.socket;
	t.socket = null;
	socket?.close();
	t.term.dispose();
	t.host.remove();
	t.tab.remove();
	select(next, focused);
}

async function create() {
	const response = await request("POST", "/shells", { rows: 24, cols: 80 });
	if (!response.ok) throw await failure(response, "could not start a shell");
	const shell = await response.json();
	attach(shell);
	select(shell.id, true);
}

async function end(id) {
	const response = await request("DELETE", `/shells/${encodeURIComponent(id)}`);
	if (!response.ok && response.status !== 404) throw await failure(response, "could not end the shell");
	remove(id);
}

// On each opening of the tab: the status (off, or not logged in), then a tab per running shell (they may have
// been started or ended from another window), or a new shell when none runs.
async function open() {
	const status = await request("GET", "/status");
	if (!status.ok) throw await failure(status, "could not reach the terminal");
	const { enabled, reason, authenticated } = await status.json();
	if (!enabled) return showOff(reason);
	if (!authenticated) return showLogin();
	hideNotice();
	await (loading ??= load().catch((error) => {
		loading = null; // the next opening tries again
		throw error;
	}));
	const before = [...terminals.keys()];
	const response = await request("GET", "/shells");
	if (!response.ok) throw await failure(response, "could not list the shells");
	const shells = await response.json();
	const ids = shells.map(({ id }) => id);
	for (const id of before) if (!ids.includes(id)) remove(id);
	for (const shell of shells) attach(shell);
	if (terminals.size) select(terminals.has(active) ? active : terminals.keys().next().value, true);
	else await create();
}

document.head.append(element("style", { textContent: STYLE }));

app.registerExtension({
	name: "BCTerminal.Terminal",
	bottomPanelTabs: [
		{
			id: "bcterminal",
			title: "Terminal",
			type: "custom",
			// Called on every opening of the tab with a new container (the panel unmounts a hidden tab): the root,
			// and with it the live terminals, moves over.
			render(container) {
				container.style.height = "100%";
				if (root.parentElement === container) return;
				container.append(root);
				resizeObserver.observe(root);
				opening ??= open()
					.catch(report)
					.finally(() => (opening = null));
			},
			// The shells and their connections stay, so switching to Logs or closing the panel loses nothing.
			destroy() {
				resizeObserver.disconnect();
			},
		},
	],
});
