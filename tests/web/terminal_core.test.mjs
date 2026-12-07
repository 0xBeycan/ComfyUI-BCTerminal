// web/js/terminal_core.js under node --test: key routing on macOS and elsewhere, reconnect timing and the
// "attached elsewhere" stop, the socket's address under a proxy's subpath, control messages, the tab shown
// after one closes. Run from the repo root: node --test "tests/web/*.test.mjs"
import assert from "node:assert/strict";
import { test } from "node:test";

import {
	CLOSE_REPLACED,
	isMac,
	keyAction,
	nextActive,
	parseControl,
	passesToComfyUI,
	reconnectDelay,
	resizeMessage,
	shouldReconnect,
	socketURL,
} from "../../web/js/terminal_core.js";

const key = (key, modifiers = {}, type = "keydown") => ({ type, key, ctrlKey: false, metaKey: false, ...modifiers });

test("platform", () => {
	assert.equal(isMac("MacIntel"), true);
	assert.equal(isMac("iPad"), true);
	assert.equal(isMac("Win32"), false);
	assert.equal(isMac("Linux x86_64"), false);
	assert.equal(isMac(undefined), false);
});

test("elsewhere: Ctrl+C copies a selection, otherwise goes to the shell; Ctrl+V pastes", () => {
	assert.equal(keyAction(key("c", { ctrlKey: true }), false, true), "copy");
	assert.equal(keyAction(key("c", { ctrlKey: true }), false, false), "shell");
	assert.equal(keyAction(key("C", { ctrlKey: true }), false, true), "copy");
	assert.equal(keyAction(key("v", { ctrlKey: true }), false, false), "paste");
	assert.equal(keyAction(key("z", { ctrlKey: true }), false, false), "shell");
	assert.equal(keyAction(key("c", { ctrlKey: true }, "keyup"), false, true), "shell");
});

test("macOS: Cmd+C and Cmd+V copy and paste; Ctrl+C always goes to the shell", () => {
	assert.equal(keyAction(key("c", { metaKey: true }), true, true), "copy");
	assert.equal(keyAction(key("v", { metaKey: true }), true, false), "paste");
	assert.equal(keyAction(key("c", { ctrlKey: true }), true, true), "shell");
	assert.equal(keyAction(key("v", { ctrlKey: true }), true, false), "shell");
});

test("no key reaches ComfyUI's shortcuts, except the Cmd keys on macOS", () => {
	assert.equal(passesToComfyUI(key("s", { ctrlKey: true }), false), false);
	assert.equal(passesToComfyUI(key("`", { ctrlKey: true }), true), false);
	assert.equal(passesToComfyUI(key("Enter"), false), false);
	assert.equal(passesToComfyUI(key("s", { metaKey: true }), true), true);
	assert.equal(passesToComfyUI(key("s", { metaKey: true }), false), false);
});

test("reconnect waits 1 s, 2 s, 4 s, ... up to 30 s; never after another page took the shell", () => {
	assert.deepEqual([1, 2, 3, 4, 5, 6, 7, 20].map(reconnectDelay), [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
	assert.equal(reconnectDelay(0), 1000);
	assert.equal(shouldReconnect(1006), true);
	assert.equal(shouldReconnect(1000), true);
	assert.equal(shouldReconnect(CLOSE_REPLACED), false);
	assert.equal(CLOSE_REPLACED, 4001);
});

test("socket address from api.apiURL, under a proxy's subpath and over https", () => {
	assert.equal(socketURL("/api/bcterminal/shells/a/ws", "http://127.0.0.1:8188/"), "ws://127.0.0.1:8188/api/bcterminal/shells/a/ws");
	assert.equal(
		socketURL("/comfy/api/bcterminal/shells/a/ws", "https://box.example.com/comfy/"),
		"wss://box.example.com/comfy/api/bcterminal/shells/a/ws",
	);
});

test("control messages", () => {
	assert.deepEqual(parseControl('{"type":"exit","code":0}'), { type: "exit", code: 0 });
	assert.equal(parseControl("not json"), null);
	assert.equal(parseControl("[1]"), null);
	assert.equal(parseControl("null"), null);
	assert.deepEqual(JSON.parse(resizeMessage(30, 100)), { type: "resize", rows: 30, cols: 100 });
});

test("the tab shown after one closes", () => {
	assert.equal(nextActive(["a", "b", "c"], "b", "b"), "c");
	assert.equal(nextActive(["a", "b", "c"], "c", "c"), "b");
	assert.equal(nextActive(["a"], "a", "a"), null);
	assert.equal(nextActive(["a", "b"], "b", "a"), "a"); // another tab closed: the shown one stays
});
