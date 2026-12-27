(() => {
  "use strict";

  const STATES = new Set(["idle", "listening", "thinking", "speaking", "error", "event"]);
  const MAX_DPR = 2;
  const FPS = 30;
  const FRAME_MS = 1000 / FPS;

  const withAlpha = (color, opacity) => {
    const text = String(color || "").trim();
    if (/^#[0-9a-f]{6}$/i.test(text)) {
      const red = parseInt(text.slice(1, 3), 16);
      const green = parseInt(text.slice(3, 5), 16);
      const blue = parseInt(text.slice(5, 7), 16);
      return "rgba(" + red + ", " + green + ", " + blue + ", " + opacity + ")";
    }
    return text;
  };

  function create(canvas) {
    if (!canvas || typeof canvas.getContext !== "function") return null;
    let ctx = null;
    try {
      ctx = canvas.getContext("2d");
    } catch (error) {
      ctx = null;
    }
    if (!ctx) return null;

    const reduced = window.matchMedia
      ? window.matchMedia("(prefers-reduced-motion: reduce)")
      : { matches: false };

    let state = "idle";
    let disposed = false;
    let running = false;
    let frameId = null;
    let lastFrame = 0;
    let phase = 0;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let colors = {
      blue: "#6cb2ff",
      red: "#ff8080",
      surface: "#0e1725",
    };

    const readToken = (name, fallback) => {
      try {
        const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
        return value || fallback;
      } catch (error) {
        return fallback;
      }
    };

    const readTheme = () => {
      colors = {
        blue: readToken("--blue", "#6cb2ff"),
        red: readToken("--red", "#ff8080"),
        surface: readToken("--surface", "#0e1725"),
      };
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : { width: 0, height: 0 };
      const cssWidth = Math.max(1, rect.width || canvas.clientWidth || 144);
      const cssHeight = Math.max(1, rect.height || canvas.clientHeight || 144);
      dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);
      width = Math.round(cssWidth * dpr);
      height = Math.round(cssHeight * dpr);
      if (canvas.width !== width) canvas.width = width;
      if (canvas.height !== height) canvas.height = height;
    };

    const draw = () => {
      if (!width || !height) resize();
      const cx = width / 2;
      const cy = height / 2;
      const radius = Math.min(width, height) * 0.28;
      const accent = state === "error" ? colors.red : colors.blue;
      const pulse =
        state === "thinking"
          ? 0.5 + 0.5 * Math.sin(phase * 3)
          : state === "error"
            ? 0.5 + 0.5 * Math.sin(phase * 2)
            : state === "event"
              ? 0.5 + 0.5 * Math.sin(phase * 4)
              : 0;

      ctx.clearRect(0, 0, width, height);

      const glow = ctx.createRadialGradient(cx, cy, radius * 0.2, cx, cy, radius * 1.7);
      glow.addColorStop(0, withAlpha(accent, state === "idle" ? 0.22 : state === "event" ? 0.42 : 0.32));
      glow.addColorStop(1, withAlpha(accent, 0));
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(cx, cy, radius * 1.7, 0, Math.PI * 2);
      ctx.fill();

      ctx.lineWidth = Math.max(1, 1.5 * dpr);
      ctx.strokeStyle = withAlpha(accent, state === "thinking" || state === "event" ? 0.55 + pulse * 0.35 : 0.35);
      ctx.beginPath();
      ctx.arc(cx, cy, radius * (1.15 + pulse * 0.06), 0, Math.PI * 2);
      ctx.stroke();

      ctx.strokeStyle = withAlpha(accent, state === "thinking" || state === "event" ? 0.8 : 0.42);
      for (let index = 0; index < 2; index += 1) {
        const rotation = state === "thinking" || state === "event" ? phase * (index === 0 ? 1.6 : -1.1) : phase * 0.35;
        ctx.beginPath();
        ctx.ellipse(
          cx,
          cy,
          radius * (1.32 + index * 0.18),
          radius * (0.52 + index * 0.14),
          rotation,
          0,
          Math.PI * 2
        );
        ctx.stroke();
      }

      const core = ctx.createRadialGradient(
        cx - radius * 0.3,
        cy - radius * 0.35,
        radius * 0.08,
        cx,
        cy,
        radius
      );
      core.addColorStop(0, withAlpha(accent, 0.95));
      core.addColorStop(0.55, withAlpha(accent, state === "error" ? 0.5 : 0.38));
      core.addColorStop(1, withAlpha(colors.surface, 0.95));
      ctx.fillStyle = core;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = withAlpha(accent, 0.7);
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.stroke();

      const count = state === "thinking" || state === "event" ? 8 : 4;
      for (let index = 0; index < count; index += 1) {
        const angle = phase * (state === "thinking" || state === "event" ? 1.8 : 0.6) + (index * Math.PI * 2) / count;
        const distance = radius * (1.38 + (index % 2) * 0.16);
        const px = cx + Math.cos(angle) * distance;
        const py = cy + Math.sin(angle) * distance * 0.62;
        ctx.fillStyle = withAlpha(accent, state === "error" ? 0.55 : 0.85);
        ctx.beginPath();
        ctx.arc(px, py, Math.max(1, 1.5 * dpr), 0, Math.PI * 2);
        ctx.fill();
      }
    };

    const speedForState = () => {
      if (state === "thinking") return 3;
      if (state === "event") return 2.5;
      if (state === "error") return 1.5;
      return 0.7;
    };

    const frame = (time) => {
      if (!running) return;
      frameId = requestAnimationFrame(frame);
      if (lastFrame && time - lastFrame < FRAME_MS) return;
      const delta = lastFrame ? Math.min(0.1, (time - lastFrame) / 1000) : 0;
      lastFrame = time;
      phase += delta * speedForState();
      draw();
    };

    const canAnimate = () => !disposed && !reduced.matches && !document.hidden;

    const stop = () => {
      running = false;
      if (frameId !== null) {
        cancelAnimationFrame(frameId);
        frameId = null;
      }
    };

    const start = () => {
      if (running || !canAnimate()) return;
      running = true;
      lastFrame = 0;
      frameId = requestAnimationFrame(frame);
    };

    const handleHidden = () => {
      if (!canAnimate()) {
        stop();
        draw();
      } else {
        start();
      }
    };

    const handleMotion = () => {
      if (reduced.matches) {
        stop();
        draw();
      } else {
        start();
      }
    };

    const handleResize = () => {
      resize();
      if (!running) draw();
    };

    const handleTheme = () => {
      readTheme();
      if (!running) draw();
    };

    const startObserver = () => {
      if (observer) {
        observer.observe(document.documentElement, {
          attributes: true,
          attributeFilter: ["data-theme"],
        });
      }
    };

    const stopForUnload = () => {
      stop();
      if (observer) observer.disconnect();
    };

    const handlePageShow = (event) => {
      if (!event.persisted) return;
      startObserver();
      readTheme();
      resize();
      if (canAnimate()) start();
      else draw();
    };

    let observer = null;
    if (typeof MutationObserver === "function") {
      observer = new MutationObserver(handleTheme);
      startObserver();
    }
    if (document.addEventListener) document.addEventListener("visibilitychange", handleHidden);
    if (reduced.addEventListener) reduced.addEventListener("change", handleMotion);
    else if (reduced.addListener) reduced.addListener(handleMotion);
    window.addEventListener("resize", handleResize);
    window.addEventListener("pagehide", stopForUnload);
    window.addEventListener("pageshow", handlePageShow);

    const setState = (next) => {
      state = STATES.has(next) ? next : "idle";
      resize();
      if (canAnimate()) {
        draw();
        start();
      } else {
        stop();
        draw();
      }
    };

    readTheme();
    resize();
    draw();
    start();

    return {
      setState,
      destroy() {
        disposed = true;
        stop();
        if (observer) observer.disconnect();
      },
    };
  }

  window.BeaconCompanionOrb = { create, states: ["idle", "listening", "thinking", "speaking", "error", "event"] };
})();
