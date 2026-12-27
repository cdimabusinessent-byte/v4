import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import test from "node:test";
import { JSDOM } from "jsdom";

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const orbScript = readFileSync(join(ROOT, "app/static/js/companion-orb.js"), "utf8");
const companionScript = readFileSync(join(ROOT, "app/static/js/companion.js"), "utf8");

const PAGE_HTML = `<!doctype html>
<html>
  <body>
    <section id="companion-app" data-companion-context-url="/api/companion/context" data-companion-symbol="EURUSD" data-companion-available="true">
      <aside id="companion-conversations-panel">
        <button id="companion-new" type="button">New</button>
        <select id="companion-mode-filter">
          <option value="">All modes</option>
          <option value="advice">My account</option>
        </select>
        <div id="companion-conversations"></div>
      </aside>
      <article>
        <div id="companion-presence" data-state="idle">
          <canvas id="companion-orb" width="288" height="288"></canvas>
          <p id="companion-orb-label">Idle</p>
        </div>
        <div id="companion-transcript"></div>
        <form id="companion-form">
          <textarea id="companion-message"></textarea>
          <select id="companion-mode"><option value="advice">My account</option></select>
          <select id="companion-personality"><option value="mentor">Mentor</option></select>
          <button id="companion-send" type="submit">Send</button>
        </form>
        <div id="companion-status" class="result-panel"></div>
      </article>
      <aside id="companion-context-panel">
        <div id="companion-context">
          <p id="companion-context-status"></p>
          <span data-context-overall-stale hidden></span>
          <span data-context-overall-as-of></span>
          <section data-context-block="account"><div data-context-body></div><p data-context-meta></p><span data-context-stale hidden></span></section>
          <section data-context-block="positions"><div data-context-body></div><p data-context-meta></p><span data-context-stale hidden></span></section>
          <section data-context-block="risk"><div data-context-body></div><p data-context-meta></p><span data-context-stale hidden></span></section>
          <section data-context-block="market"><div data-context-body></div><p data-context-meta></p><span data-context-stale hidden></span></section>
          <section data-context-block="signals"><div data-context-body></div><p data-context-meta></p><span data-context-stale hidden></span></section>
        </div>
      </aside>
    </section>
  </body>
</html>`;

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

function makeContext(canvas, draws) {
  const context = {
    strokeStyle: "",
    fillStyle: "",
    lineWidth: 1,
    clearRect() {},
    createRadialGradient() {
      return { addColorStop() {} };
    },
    beginPath() {},
    arc() {},
    ellipse() {},
    fill() {
      draws.push({ kind: "fill", style: this.fillStyle });
    },
    stroke() {
      draws.push({ kind: "stroke", style: this.strokeStyle });
    },
  };
  canvas.getContext = () => context;
  canvas.getBoundingClientRect = () => ({ width: 132, height: 132, top: 0, left: 0 });
  return context;
}

function createDom({ reducedMotion = false, withCompanion = true, events = [] } = {}) {
  const dom = new JSDOM(PAGE_HTML, {
    url: "http://localhost/ui/companion",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  });
  const { window } = dom;
  const { document } = window;

  let hidden = false;
  Object.defineProperty(document, "hidden", {
    configurable: true,
    get: () => hidden,
  });

  const motionListeners = [];
  let reduced = reducedMotion;
  window.matchMedia = (query) => {
    const isReduced = query.includes("prefers-reduced-motion");
    return {
      get matches() {
        return isReduced ? reduced : false;
      },
      media: query,
      addEventListener(type, listener) {
        if (isReduced && type === "change") motionListeners.push(listener);
      },
      removeEventListener() {},
      addListener(listener) {
        if (isReduced) motionListeners.push(listener);
      },
    };
  };

  let nextId = 1;
  const frames = new Map();
  let cancelled = 0;
  window.requestAnimationFrame = (callback) => {
    const id = nextId;
    nextId += 1;
    frames.set(id, callback);
    return id;
  };
  window.cancelAnimationFrame = (id) => {
    if (frames.delete(id)) cancelled += 1;
  };

  const draws = [];
  const canvas = document.getElementById("companion-orb");
  makeContext(canvas, draws);

  const apiCalls = [];
  const pendingMessages = [];
  let messageMode = "resolve";
  window.BeaconApi = {
    request(url, options = {}) {
      apiCalls.push({ url, options });
      if (url === "/api/companion/conversations") {
        return Promise.resolve({ conversations: [] });
      }
      if (url.startsWith("/api/companion/events")) {
        return Promise.resolve({ events });
      }
      if (url === "/api/companion/context") {
        return Promise.resolve({ as_of: null, stale: true });
      }
      if (url === "/api/companion/messages") {
        if (messageMode === "reject") {
          return Promise.reject(new Error("service down"));
        }
        return new Promise((resolve) => pendingMessages.push(resolve));
      }
      if (url.startsWith("/api/companion/conversations/")) {
        return Promise.resolve({ messages: [] });
      }
      return Promise.resolve({});
    },
  };

  window.eval(orbScript);
  if (withCompanion) window.eval(companionScript);

  return {
    dom,
    window,
    document,
    canvas,
    draws,
    frames,
    apiCalls,
    pendingMessages,
    get cancelled() {
      return cancelled;
    },
    setHidden(value) {
      hidden = value;
      document.dispatchEvent(new window.Event("visibilitychange"));
    },
    setReducedMotion(value) {
      reduced = value;
      motionListeners.forEach((listener) => listener({ matches: value }));
    },
    setMessageMode(mode) {
      messageMode = mode;
    },
  };
}

test("orb state matches the companion text status for idle, thinking and error", async () => {
  const env = createDom();
  const { document, window, draws, frames } = env;
  await flush();

  const presence = document.getElementById("companion-presence");
  const label = document.getElementById("companion-orb-label");
  const status = document.getElementById("companion-status");
  const input = document.getElementById("companion-message");
  const form = document.getElementById("companion-form");

  assert.equal(presence.dataset.state, "idle");
  assert.equal(label.textContent, "Idle");
  assert.equal(frames.size, 1, "idle orb should run one animation loop");

  input.value = "How much risk do I have?";
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));

  assert.equal(presence.dataset.state, "thinking");
  assert.equal(label.textContent, "Thinking");
  assert.equal(status.textContent, "Beacon AI is reading your data.");
  assert.equal(env.pendingMessages.length, 1);
  assert.ok(
    draws.some((entry) => entry.kind === "stroke" && entry.style.includes("108, 178, 255")),
    "thinking draw should use the blue token"
  );

  draws.length = 0;
  env.pendingMessages.shift()({ conversation_id: 1, message_id: 2, answer: "Done." });
  await flush();
  await flush();

  assert.equal(presence.dataset.state, "idle");
  assert.equal(label.textContent, "Idle");

  draws.length = 0;
  env.setMessageMode("reject");
  input.value = "Another question";
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  await flush();
  await flush();

  assert.equal(presence.dataset.state, "error");
  assert.equal(label.textContent, "Error");
  assert.match(status.textContent, /^Companion unavailable\./);
  assert.ok(
    draws.some((entry) => entry.kind === "stroke" && entry.style.includes("255, 128, 128")),
    "error draw should use the red token"
  );
});

test("event pulse fires only when a stored event is returned", async () => {
  const quiet = createDom({ events: [] });
  await flush();
  await flush();
  assert.equal(quiet.document.getElementById("companion-presence").dataset.state, "idle");
  assert.equal(quiet.document.getElementById("companion-orb-label").textContent, "Idle");

  const pulse = createDom({
    events: [
      {
        id: 9,
        event_type: "position_opened",
        title: "Position opened",
        body: "A position opened on EURUSD.",
      },
    ],
  });
  await flush();
  await flush();
  const presence = pulse.document.getElementById("companion-presence");
  assert.equal(presence.dataset.state, "event");
  assert.equal(pulse.document.getElementById("companion-orb-label").textContent, "Event");
  assert.match(pulse.document.getElementById("companion-status").textContent, /Position opened/);
  assert.ok(pulse.apiCalls.some((call) => String(call.url).startsWith("/api/companion/events")));
});

test("orb pauses when the tab is hidden and resumes when visible", async () => {
  const env = createDom();
  await flush();
  assert.equal(env.frames.size, 1);

  env.setHidden(true);
  assert.equal(env.frames.size, 0);
  assert.ok(env.cancelled >= 1);

  env.setHidden(false);
  assert.equal(env.frames.size, 1);

  env.window.dispatchEvent(new env.window.Event("pagehide"));
  assert.equal(env.frames.size, 0);

  const show = new env.window.Event("pageshow");
  Object.defineProperty(show, "persisted", { value: true });
  env.window.dispatchEvent(show);
  assert.equal(env.frames.size, 1);
});

test("reduced motion draws a static orb with no animation frames", async () => {
  const env = createDom({ reducedMotion: true });
  await flush();
  assert.equal(env.frames.size, 0);
  assert.ok(env.draws.length > 0, "static orb should draw at least once");

  env.draws.length = 0;
  env.window.BeaconCompanionOrb.create(env.canvas).setState("thinking");
  assert.equal(env.frames.size, 0);
  assert.ok(env.draws.length > 0, "state change should still redraw while static");

  const env2 = createDom({ reducedMotion: false });
  await flush();
  assert.equal(env2.frames.size, 1);
  env2.setReducedMotion(true);
  assert.equal(env2.frames.size, 0);
  env2.setReducedMotion(false);
  assert.equal(env2.frames.size, 1);
});

test("page remains usable when the orb script is missing", async () => {
  // Simulate the orb script being removed by loading the page script without it.
  const dom = new JSDOM(PAGE_HTML, {
    url: "http://localhost/ui/companion",
    runScripts: "outside-only",
    pretendToBeVisual: true,
  });
  const { window } = dom;
  window.matchMedia = () => ({ matches: false, addEventListener() {}, addListener() {} });
  window.BeaconApi = { request: () => Promise.resolve({ conversations: [], as_of: null, stale: true }) };
  window.eval(companionScript);
  await flush();
  assert.equal(dom.window.document.getElementById("companion-orb").hidden, true);
  assert.equal(dom.window.document.getElementById("companion-orb-label").textContent, "Idle");
  assert.ok(dom.window.document.getElementById("companion-form"));
  assert.ok(dom.window.document.getElementById("companion-status"));
});
