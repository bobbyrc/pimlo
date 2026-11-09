/* Live game video and sound for the #feed card. Wire protocol: contract.md section 4. */
(function () {
  "use strict";

  const RETRY_DELAYS = [1, 2, 4, 8, 10]; // seconds; the last value repeats
  const SILENT_AFTER_MS = 3000;
  const AIR_EVERY_MS = 2000;
  const MAX_MESSAGE = 64 * 1024 * 1024; // larger than any frame: the stream is broken
  const HELLO = 0, FRAME = 1, AUDIO = 2; // 3 = KEEPALIVE and unknown types are ignored

  // Debug hook: the same object is updated live (see contract section 5).
  const stats = (window.pimloFeed = {
    framesReceived: 0,
    framesDrawn: 0,
    bytes: 0,
    audioChunks: 0,
    connectedAt: null,
  });

  let canvas, ctx2d, overlay, overlayText, liveEl, meta, airImg;
  let btnMute, vol, volLabel, btnGame, btnAir;

  let source = "game"; // "game" | "air"; deliberately not persisted
  let gen = 0; // bumped on every connect or stop; a loop with an old gen is quiet
  let abortCtrl = null;
  let connected = false; // first byte of the current connection has arrived
  let liveShown = false; // frames are on screen (hides overlay, shows LIVE)
  let silentShown = false; // connected but no frame for SILENT_AFTER_MS
  let lastFrameAt = 0;
  let delayIdx = 0;
  let retryTimer = null;
  let airTimer = null;

  let pending = null; // latest FRAME {w, h, rgb}
  let rafId = 0;
  let imgData = null;
  let lastDrawn = 0;
  let lastTick = performance.now();

  let rate = null; // from HELLO; null until it arrives, 0 = no audio
  let muted = true;
  let volume = 60;
  let actx = null;
  let gain = null;
  let nextTime = 0;

  function guard(fn) {
    return function (...args) {
      try {
        return fn.apply(this, args);
      } catch (err) {
        console.warn("feed:", err);
      }
    };
  }

  function readLS(key) {
    try {
      return localStorage.getItem(key);
    } catch (e) {
      return null;
    }
  }

  function writeLS(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch (e) {
      /* storage unavailable: the choice just won't survive a reload */
    }
  }

  function wantFeed() {
    return source === "game" && !document.hidden;
  }

  function showOverlay(text, spinner) {
    if (!overlay) return;
    if (overlayText) overlayText.textContent = text;
    const svg = overlay.querySelector("svg");
    if (svg) svg.toggleAttribute("hidden", !spinner); // SVG elements have no .hidden property
    overlay.hidden = false;
  }

  function hideOverlay() {
    if (overlay) overlay.hidden = true;
  }

  function setLive() {
    liveShown = true;
    silentShown = false;
    canvas.classList.remove("stale");
    if (liveEl) liveEl.hidden = false;
    hideOverlay();
  }

  function setSilent() {
    silentShown = true;
    liveShown = false;
    canvas.classList.add("stale");
    if (liveEl) liveEl.hidden = true;
    showOverlay("No new frames", false);
  }

  function checkSilence() {
    if (!connected || silentShown) return;
    if (performance.now() - lastFrameAt < SILENT_AFTER_MS) return;
    setSilent();
  }

  // ---- video ----

  function draw() {
    rafId = 0;
    const f = pending;
    pending = null;
    if (!f) return;
    if (canvas.width !== f.w || canvas.height !== f.h) {
      canvas.width = f.w;
      canvas.height = f.h;
      canvas.style.aspectRatio = f.w + " / " + f.h;
      imgData = null;
    }
    if (!imgData) imgData = ctx2d.createImageData(f.w, f.h);
    const out = imgData.data;
    const src = f.rgb;
    const n = f.w * f.h;
    for (let i = 0, j = 0, k = 0; i < n; i++, j += 4, k += 3) {
      out[j] = src[k];
      out[j + 1] = src[k + 1];
      out[j + 2] = src[k + 2];
      out[j + 3] = 255;
    }
    ctx2d.putImageData(imgData, 0, 0);
    stats.framesDrawn++;
  }

  function onFrame(p) {
    if (p.length < 4) return;
    const dv = new DataView(p.buffer, p.byteOffset, p.byteLength);
    const w = dv.getUint16(0, true);
    const h = dv.getUint16(2, true);
    const end = 4 + w * h * 3;
    if (w === 0 || h === 0 || p.length < end) return;
    // Copy out: only the newest frame is kept, and only one draw is queued per screen refresh.
    pending = { w, h, rgb: p.slice(4, end) };
    stats.framesReceived++;
    lastFrameAt = performance.now();
    delayIdx = 0;
    if (!liveShown) setLive();
    if (!rafId) rafId = requestAnimationFrame(guard(draw));
  }

  function tickFps() {
    const now = performance.now();
    const fps = ((stats.framesDrawn - lastDrawn) * 1000) / (now - lastTick);
    lastDrawn = stats.framesDrawn;
    lastTick = now;
    if (source === "game" && meta) {
      meta.textContent = fps.toFixed(1) + " fps" + (soundOn() ? " · sound" : "");
    }
  }

  // ---- audio ----

  function soundOn() {
    return !muted && rate > 0 && !!actx && actx.state === "running";
  }

  function updateGain() {
    if (gain) gain.gain.value = muted ? 0 : Math.pow(volume / 100, 2);
  }

  function ensureCtx() {
    if (actx) return actx;
    const Ctor = window.AudioContext || window.webkitAudioContext;
    if (!Ctor) {
      console.warn("feed: Web Audio is unavailable");
      return null;
    }
    try {
      actx = new Ctor();
    } catch (err) {
      console.warn("feed: could not create AudioContext", err);
      return null;
    }
    gain = actx.createGain();
    gain.connect(actx.destination);
    actx.onstatechange = guard(updateLabel);
    updateGain();
    return actx;
  }

  function onAudio(p) {
    stats.audioChunks++;
    if (muted || !(rate > 0) || !actx) return; // muted: drop before any decoding
    const n = p.length >> 2; // int16 stereo: 4 bytes per frame
    if (n === 0) return;
    const now = actx.currentTime;
    if (nextTime < now + 0.03) nextTime = now + 0.06;
    if (nextTime - now > 0.25) return; // audio fell behind: drop so sound stays with the picture
    const buf = actx.createBuffer(2, n, rate);
    const left = buf.getChannelData(0);
    const right = buf.getChannelData(1);
    const dv = new DataView(p.buffer, p.byteOffset, p.byteLength);
    for (let i = 0; i < n; i++) {
      left[i] = dv.getInt16(4 * i, true) / 32768;
      right[i] = dv.getInt16(4 * i + 2, true) / 32768;
    }
    const src = actx.createBufferSource();
    src.buffer = buf;
    src.connect(gain);
    src.start(nextTime);
    nextTime += n / rate;
  }

  function paintMute() {
    if (!btnMute) return;
    btnMute.setAttribute("aria-label", muted ? "Unmute" : "Mute");
    btnMute.setAttribute("aria-pressed", String(muted));
    btnMute.title = (muted ? "Unmute" : "Mute") + " (M)";
    const use = btnMute.querySelector("use");
    if (use) use.setAttribute("href", muted ? "#i-mute" : "#i-vol");
  }

  function updateLabel() {
    if (!volLabel) return;
    let text;
    if (rate === 0) text = "no sound";
    else if (muted) text = "muted";
    else if (actx && actx.state === "suspended") text = "click to enable sound";
    else text = volume + "%";
    volLabel.textContent = text;
  }

  function setMuted(m) {
    muted = m;
    writeLS("pimlo.muted", m ? "1" : "0");
    if (!m) {
      ensureCtx();
      if (actx && actx.state === "suspended") {
        actx.resume().catch((err) => console.warn("feed: resume failed", err));
      }
    }
    nextTime = 0; // never queue stale audio behind the mute or unmute
    updateGain();
    paintMute();
    updateLabel();
  }

  function onVolume() {
    volume = Number(vol.value);
    writeLS("pimlo.volume", String(volume));
    vol.style.setProperty("--v", volume + "%");
    if (muted) setMuted(false); // dragging the slider means "I want sound"
    else {
      updateGain();
      updateLabel();
    }
  }

  // Browsers block audio until a user gesture; the first one anywhere resumes it.
  function armGestureResume() {
    const resume = guard(() => {
      document.removeEventListener("pointerdown", resume);
      document.removeEventListener("keydown", resume);
      if (actx && actx.state === "suspended") {
        actx.resume().catch((err) => console.warn("feed: resume failed", err));
      }
    });
    document.addEventListener("pointerdown", resume);
    document.addEventListener("keydown", resume);
  }

  function onKey(e) {
    if (e.key !== "m" && e.key !== "M") return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    setMuted(!muted);
  }

  // ---- connection ----

  function dispatch(type, p) {
    if (type === HELLO) {
      const info = JSON.parse(new TextDecoder().decode(p));
      rate = Number(info.rate) || 0;
      updateLabel();
    } else if (type === FRAME) {
      onFrame(p);
    } else if (type === AUDIO) {
      onAudio(p);
    }
  }

  // Reads until the stream ends (returns) or the connection fails (throws).
  // Messages can be split across reads, so unparsed bytes are carried into the next read.
  async function readLoop(myGen, reader) {
    let buf = new Uint8Array(0);
    for (;;) {
      const { value, done } = await reader.read();
      if (myGen !== gen) return;
      if (done) return;
      if (!connected) {
        connected = true;
        stats.connectedAt = performance.now();
        lastFrameAt = stats.connectedAt;
      }
      stats.bytes += value.length;
      if (buf.length === 0) {
        buf = value;
      } else {
        const joined = new Uint8Array(buf.length + value.length);
        joined.set(buf);
        joined.set(value, buf.length);
        buf = joined;
      }
      let off = 0;
      while (buf.length - off >= 5) {
        const dv = new DataView(buf.buffer, buf.byteOffset + off, 5);
        const type = dv.getUint8(0);
        const len = dv.getUint32(1, true);
        if (len > MAX_MESSAGE) throw new Error("feed: message too large (" + len + " bytes)");
        if (buf.length - off - 5 < len) break; // incomplete: wait for more bytes
        const payload = buf.subarray(off + 5, off + 5 + len);
        off += 5 + len;
        try {
          dispatch(type, payload);
        } catch (err) {
          console.warn("feed: bad message type " + type, err);
        }
      }
      if (off > 0) buf = buf.slice(off);
    }
  }

  async function run(myGen, ctrl) {
    try {
      const res = await fetch("/feed", { cache: "no-store", signal: ctrl.signal });
      if (myGen !== gen) return;
      if (!res.ok) {
        const code = res.status;
        scheduleRetry((n) => "Feed unavailable (HTTP " + code + ") — retrying in " + n + "s");
        return;
      }
      await readLoop(myGen, res.body.getReader());
      if (myGen !== gen) return;
      lost(); // the server closed the stream
    } catch (err) {
      if (myGen !== gen) return; // we aborted on purpose
      console.warn("feed: connection failed", err);
      lost();
    }
  }

  function stopFeed() {
    gen++;
    if (abortCtrl) abortCtrl.abort();
    abortCtrl = null;
    connected = false;
  }

  function clearRetry() {
    if (retryTimer) {
      clearInterval(retryTimer);
      retryTimer = null;
    }
  }

  function connect() {
    stopFeed();
    clearRetry();
    if (!wantFeed()) {
      if (source === "game") showOverlay("Paused while this tab is hidden", false);
      return;
    }
    const myGen = gen;
    const ctrl = new AbortController();
    abortCtrl = ctrl;
    liveShown = false;
    silentShown = false;
    showOverlay("Connecting to the live feed…", true);
    run(myGen, ctrl);
  }

  function lost() {
    connected = false;
    liveShown = false;
    silentShown = false;
    canvas.classList.add("stale"); // keep the last frame, dimmed
    if (liveEl) liveEl.hidden = true;
    scheduleRetry((n) => "RECONNECTING · " + n + " s");
  }

  function scheduleRetry(text) {
    clearRetry();
    const secs = RETRY_DELAYS[Math.min(delayIdx, RETRY_DELAYS.length - 1)];
    delayIdx++;
    let left = secs;
    showOverlay(text(left), false);
    retryTimer = setInterval(
      guard(() => {
        left--;
        if (left > 0) {
          showOverlay(text(left), false);
          return;
        }
        clearRetry();
        connect();
      }),
      1000
    );
  }

  // ---- source toggle ----

  function paintSource() {
    const game = source === "game";
    if (btnGame) {
      btnGame.classList.toggle("on", game);
      btnGame.setAttribute("aria-pressed", String(game));
    }
    if (btnAir) {
      btnAir.classList.toggle("on", !game);
      btnAir.setAttribute("aria-pressed", String(!game));
    }
  }

  function setAirSrc() {
    if (airImg) airImg.src = "/stream.jpg?t=" + Date.now();
  }

  function startAirTimer() {
    clearAirTimer();
    setAirSrc();
    airTimer = setInterval(guard(setAirSrc), AIR_EVERY_MS);
  }

  function clearAirTimer() {
    if (airTimer) {
      clearInterval(airTimer);
      airTimer = null;
    }
  }

  function setSource(which) {
    if (which === source) return;
    source = which;
    paintSource();
    clearAirTimer();
    stopFeed();
    clearRetry();
    if (which === "air") {
      canvas.hidden = true;
      if (liveEl) liveEl.hidden = true;
      hideOverlay();
      if (meta) meta.textContent = "On-air preview · every 2 s";
      if (!document.hidden) startAirTimer();
    } else {
      if (airImg) {
        airImg.hidden = true;
        airImg.removeAttribute("src");
      }
      canvas.hidden = false;
      connect();
    }
  }

  function onVisibility() {
    if (document.hidden) {
      stopFeed();
      clearRetry();
      clearAirTimer();
      return;
    }
    if (source === "game") connect();
    else startAirTimer();
  }

  // ---- startup ----

  function init() {
    canvas = document.getElementById("feed-canvas");
    if (!canvas) {
      console.warn("feed.js: #feed-canvas not found; live feed disabled");
      return;
    }
    ctx2d = canvas.getContext("2d");
    if (!ctx2d) {
      console.warn("feed.js: 2D canvas context unavailable; live feed disabled");
      return;
    }
    overlay = document.getElementById("feed-overlay");
    overlayText = document.getElementById("feed-overlay-text");
    liveEl = document.getElementById("feed-live");
    meta = document.getElementById("feed-meta");
    airImg = document.getElementById("feed-air");
    btnMute = document.getElementById("btn-mute");
    vol = document.getElementById("vol");
    volLabel = document.getElementById("vol-label");
    btnGame = document.getElementById("src-game");
    btnAir = document.getElementById("src-air");

    const rawVol = readLS("pimlo.volume");
    const v = rawVol === null ? NaN : Number(rawVol);
    volume = v >= 0 && v <= 100 ? v : 60;
    muted = readLS("pimlo.muted") !== "0";

    if (vol) {
      vol.value = String(volume);
      vol.style.setProperty("--v", volume + "%");
      vol.addEventListener("input", guard(onVolume));
    }
    if (btnMute) btnMute.addEventListener("click", guard(() => setMuted(!muted)));
    if (btnGame) btnGame.addEventListener("click", guard(() => setSource("game")));
    if (btnAir) btnAir.addEventListener("click", guard(() => setSource("air")));
    if (airImg) {
      airImg.addEventListener("load", guard(() => {
        airImg.hidden = false;
        hideOverlay();
      }));
      airImg.addEventListener("error", guard(() => {
        airImg.hidden = true;
        showOverlay("Stream is off", false);
      }));
    }
    document.addEventListener("keydown", guard(onKey));
    document.addEventListener("visibilitychange", guard(onVisibility));

    paintSource();
    if (!muted) {
      ensureCtx(); // stored "unmuted": create now, resume on the first gesture if blocked
      if (actx && actx.state === "suspended") armGestureResume();
    }
    paintMute();
    updateLabel();

    setInterval(guard(tickFps), 1000);
    setInterval(guard(checkSilence), 500);
    connect();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", guard(init));
  } else {
    guard(init)();
  }
})();
