const API_BASE = ((window.APP_CONFIG && window.APP_CONFIG.apiBaseUrl) || "").replace(/\/+$/, "");

const form = document.getElementById("convert-form");
const urlInput = document.getElementById("url-input");
const convertBtn = document.getElementById("convert-btn");
const loadingEl = document.getElementById("loading");
const errorEl = document.getElementById("error-message");
const resultEl = document.getElementById("result");
const titleEl = document.getElementById("video-title");

const selectedDurationEl = document.getElementById("selected-duration");
const totalDurationEl = document.getElementById("total-duration");
const waveformWrap = document.getElementById("waveform-wrap");
const waveformCanvas = document.getElementById("waveform-canvas");
const handleStartEl = document.getElementById("handle-start");
const handleEndEl = document.getElementById("handle-end");

const startInput = document.getElementById("start-input");
const endInput = document.getElementById("end-input");
const startFormattedEl = document.getElementById("start-formatted");
const endFormattedEl = document.getElementById("end-formatted");
const startDecBtn = document.getElementById("start-dec");
const startIncBtn = document.getElementById("start-inc");
const endDecBtn = document.getElementById("end-dec");
const endIncBtn = document.getElementById("end-inc");

const previewSelectionBtn = document.getElementById("preview-selection-btn");
const playFullBtn = document.getElementById("play-full-btn");
const audioPlayer = document.getElementById("audio-player");
const downloadLink = document.getElementById("download-link");

const state = {
  jobId: null,
  filename: "",
  duration: 0,
  maxRingtone: 60,
  minRingtone: 1,
  start: 0,
  end: 0,
  peaks: [],
  playbackMode: "idle", // "idle" | "selection" | "full"
  hasDownloaded: false,
  dragging: null, // "start" | "end" | null
  rafId: null,
};

function apiUrl(path) {
  return `${API_BASE}${path}`;
}

function formatTime(seconds) {
  const clamped = Math.max(0, seconds);
  const mins = Math.floor(clamped / 60);
  const secs = clamped - mins * 60;
  const secStr = secs < 10 ? `0${secs.toFixed(1)}` : secs.toFixed(1);
  return `${mins}:${secStr}`;
}

function roundTenth(value) {
  return Math.round(value * 10) / 10;
}

function setLoading(isLoading) {
  convertBtn.disabled = isLoading;
  urlInput.disabled = isLoading;
  loadingEl.hidden = !isLoading;
}

function showError(message) {
  errorEl.textContent = message;
  errorEl.hidden = false;
}

function clearError() {
  errorEl.hidden = true;
  errorEl.textContent = "";
}

function stopAudioPlayback() {
  audioPlayer.pause();
  state.playbackMode = "idle";
  previewSelectionBtn.textContent = "Preview Selection";
  playFullBtn.textContent = "Play Full Audio";
  if (state.rafId !== null) {
    cancelAnimationFrame(state.rafId);
    state.rafId = null;
  }
  drawWaveform();
}

function resetSession() {
  stopAudioPlayback();
  audioPlayer.removeAttribute("src");
  audioPlayer.load();
  state.jobId = null;
  state.filename = "";
  state.duration = 0;
  state.start = 0;
  state.end = 0;
  state.peaks = [];
  state.hasDownloaded = false;
  resultEl.hidden = true;
  titleEl.textContent = "";
  downloadLink.setAttribute("href", "#");
  downloadLink.removeAttribute("download");
}

function applySelectionBounds(nextStart, nextEnd, anchor) {
  const total = state.duration;
  const minLen = Math.min(state.minRingtone, total);
  const maxLen = Math.min(state.maxRingtone, total);

  let start = Number.isFinite(nextStart) ? nextStart : state.start;
  let end = Number.isFinite(nextEnd) ? nextEnd : state.end;

  start = Math.max(0, Math.min(start, total - minLen));
  end = Math.max(minLen, Math.min(end, total));

  if (anchor === "start") {
    if (end - start < minLen) {
      end = Math.min(total, start + minLen);
      start = Math.max(0, end - minLen);
    }
    if (end - start > maxLen) {
      end = start + maxLen;
    }
  } else {
    if (end - start < minLen) {
      start = Math.max(0, end - minLen);
      end = Math.min(total, start + minLen);
    }
    if (end - start > maxLen) {
      start = end - maxLen;
    }
  }

  state.start = roundTenth(start);
  state.end = roundTenth(end);
  syncTrimmerUI();
}

function syncTrimmerUI() {
  if (!state.duration) return;

  const selectedLen = Math.max(0, state.end - state.start);
  selectedDurationEl.textContent = `Selected: ${selectedLen.toFixed(1)}s (max ${Math.round(
    state.maxRingtone
  )}s)`;
  totalDurationEl.textContent = `Total: ${formatTime(state.duration)}`;

  startInput.max = String(roundTenth(Math.max(0, state.duration - state.minRingtone)));
  endInput.max = String(roundTenth(state.duration));
  startInput.value = state.start.toFixed(1);
  endInput.value = state.end.toFixed(1);
  startFormattedEl.textContent = formatTime(state.start);
  endFormattedEl.textContent = formatTime(state.end);

  const startPct = (state.start / state.duration) * 100;
  const endPct = (state.end / state.duration) * 100;
  handleStartEl.style.left = `${startPct}%`;
  handleEndEl.style.left = `${endPct}%`;
  handleStartEl.setAttribute("aria-valuemin", "0");
  handleStartEl.setAttribute("aria-valuemax", String(roundTenth(state.duration)));
  handleStartEl.setAttribute("aria-valuenow", String(state.start));
  handleEndEl.setAttribute("aria-valuemin", "0");
  handleEndEl.setAttribute("aria-valuemax", String(roundTenth(state.duration)));
  handleEndEl.setAttribute("aria-valuenow", String(state.end));

  if (state.jobId) {
    const query = `start=${state.start.toFixed(2)}&end=${state.end.toFixed(2)}`;
    downloadLink.setAttribute("href", apiUrl(`/api/jobs/${state.jobId}/download?${query}`));
    downloadLink.setAttribute("download", state.filename);
  }

  drawWaveform();
}

function drawWaveform() {
  const rect = waveformWrap.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;

  const dpr = window.devicePixelRatio || 1;
  const width = Math.round(rect.width);
  const height = Math.round(rect.height);

  if (waveformCanvas.width !== width * dpr || waveformCanvas.height !== height * dpr) {
    waveformCanvas.width = width * dpr;
    waveformCanvas.height = height * dpr;
  }

  const ctx = waveformCanvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const peaks = state.peaks.length ? state.peaks : [0.3];
  const duration = state.duration || 1;
  const startX = (state.start / duration) * width;
  const endX = (state.end / duration) * width;

  // Highlight selected ringtone region.
  ctx.fillStyle = "rgba(15, 118, 110, 0.12)";
  ctx.fillRect(startX, 0, Math.max(0, endX - startX), height);

  const barStep = width / peaks.length;
  const barWidth = Math.max(2, barStep * 0.62);
  const maxBarHeight = height - 18;

  for (let i = 0; i < peaks.length; i++) {
    const x = i * barStep + (barStep - barWidth) / 2;
    const center = x + barWidth / 2;
    const barHeight = Math.max(4, peaks[i] * maxBarHeight);
    const y = (height - barHeight) / 2;
    ctx.fillStyle = center >= startX && center <= endX ? "#0f766e" : "#d4d4d8";
    ctx.fillRect(x, y, barWidth, barHeight);
  }

  // Draw playhead while playing.
  if (state.playbackMode !== "idle" && state.duration > 0) {
    const playX = Math.max(0, Math.min(width, (audioPlayer.currentTime / duration) * width));
    ctx.strokeStyle = "#18181b";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(playX, 0);
    ctx.lineTo(playX, height);
    ctx.stroke();
  }
}

function tickPlayback() {
  if (state.playbackMode === "idle") return;

  if (state.playbackMode === "selection" && audioPlayer.currentTime >= state.end) {
    stopAudioPlayback();
    audioPlayer.currentTime = state.start;
    return;
  }

  drawWaveform();
  state.rafId = requestAnimationFrame(tickPlayback);
}

function pointerToTime(clientX) {
  const rect = waveformWrap.getBoundingClientRect();
  if (rect.width <= 0 || state.duration <= 0) return 0;
  const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
  return ratio * state.duration;
}

handleStartEl.addEventListener("pointerdown", (event) => {
  event.preventDefault();
  state.dragging = "start";
  handleStartEl.setPointerCapture(event.pointerId);
});

handleEndEl.addEventListener("pointerdown", (event) => {
  event.preventDefault();
  state.dragging = "end";
  handleEndEl.setPointerCapture(event.pointerId);
});

waveformWrap.addEventListener("pointermove", (event) => {
  if (!state.dragging) return;
  const targetTime = pointerToTime(event.clientX);
  if (state.dragging === "start") {
    applySelectionBounds(targetTime, state.end, "start");
  } else {
    applySelectionBounds(state.start, targetTime, "end");
  }
});

function stopDragging() {
  state.dragging = null;
}

waveformWrap.addEventListener("pointerup", stopDragging);
waveformWrap.addEventListener("pointercancel", stopDragging);

waveformWrap.addEventListener("pointerdown", (event) => {
  if (event.target === handleStartEl || event.target === handleEndEl || event.target.closest(".trim-handle")) {
    return;
  }
  const clickedTime = pointerToTime(event.clientX);
  const distToStart = Math.abs(clickedTime - state.start);
  const distToEnd = Math.abs(clickedTime - state.end);
  if (distToStart <= distToEnd) {
    applySelectionBounds(clickedTime, state.end, "start");
  } else {
    applySelectionBounds(state.start, clickedTime, "end");
  }
});

startInput.addEventListener("change", () => {
  const val = parseFloat(startInput.value);
  if (Number.isNaN(val)) {
    syncTrimmerUI();
    return;
  }
  applySelectionBounds(val, state.end, "start");
});

endInput.addEventListener("change", () => {
  const val = parseFloat(endInput.value);
  if (Number.isNaN(val)) {
    syncTrimmerUI();
    return;
  }
  applySelectionBounds(state.start, val, "end");
});

startDecBtn.addEventListener("click", () => applySelectionBounds(state.start - 0.5, state.end, "start"));
startIncBtn.addEventListener("click", () => applySelectionBounds(state.start + 0.5, state.end, "start"));
endDecBtn.addEventListener("click", () => applySelectionBounds(state.start, state.end - 0.5, "end"));
endIncBtn.addEventListener("click", () => applySelectionBounds(state.start, state.end + 0.5, "end"));

function nudgeHandleByKey(event, handleType) {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  const delta = event.key === "ArrowRight" ? 0.5 : -0.5;
  if (handleType === "start") {
    applySelectionBounds(state.start + delta, state.end, "start");
  } else {
    applySelectionBounds(state.start, state.end + delta, "end");
  }
}

handleStartEl.addEventListener("keydown", (event) => nudgeHandleByKey(event, "start"));
handleEndEl.addEventListener("keydown", (event) => nudgeHandleByKey(event, "end"));

previewSelectionBtn.addEventListener("click", async () => {
  clearError();
  if (!state.jobId) return;
  if (state.playbackMode === "selection") {
    stopAudioPlayback();
    return;
  }

  stopAudioPlayback();
  if (audioPlayer.readyState >= 1) {
    audioPlayer.currentTime = state.start;
  }
  try {
    await audioPlayer.play();
    if (Math.abs(audioPlayer.currentTime - state.start) > 0.25) {
      audioPlayer.currentTime = state.start;
    }
    state.playbackMode = "selection";
    previewSelectionBtn.textContent = "Stop Preview";
    tickPlayback();
  } catch {
    showError("Unable to start audio preview in this browser.");
  }
});

playFullBtn.addEventListener("click", async () => {
  clearError();
  if (!state.jobId) return;
  if (state.playbackMode === "full") {
    stopAudioPlayback();
    return;
  }

  stopAudioPlayback();
  try {
    await audioPlayer.play();
    state.playbackMode = "full";
    playFullBtn.textContent = "Pause Audio";
    tickPlayback();
  } catch {
    showError("Unable to play audio in this browser.");
  }
});

audioPlayer.addEventListener("ended", () => {
  stopAudioPlayback();
});

window.addEventListener("resize", drawWaveform);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  resetSession();

  const rawUrl = urlInput.value.trim();
  if (!rawUrl) {
    showError("Please paste a YouTube video URL.");
    urlInput.focus();
    return;
  }

  setLoading(true);
  try {
    const response = await fetch(apiUrl("/api/process"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: rawUrl }),
    });

    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      showError(data.detail || "Could not process the video. Please try again.");
      return;
    }

    state.jobId = data.jobId;
    state.filename = data.filename;
    state.duration = data.duration;
    state.maxRingtone = data.maxRingtoneDuration || 60;
    state.minRingtone = Math.min(1, data.duration);
    state.peaks = Array.isArray(data.peaks) ? data.peaks : [];
    state.start = 0;
    state.end = roundTenth(Math.min(data.duration, 30, state.maxRingtone));

    titleEl.textContent = data.title;
    audioPlayer.src = apiUrl(data.previewUrl);
    resultEl.hidden = false;
    syncTrimmerUI();
  } catch {
    showError("Unable to reach the processing server. Please try again shortly.");
  } finally {
    setLoading(false);
  }
});

downloadLink.addEventListener("click", (event) => {
  clearError();
  if (!state.jobId) {
    event.preventDefault();
    return;
  }
  if (state.hasDownloaded) {
    event.preventDefault();
    showError(
      "This ringtone has already been downloaded and cleaned up. Click Convert to MP3 to select another segment."
    );
    return;
  }

  const len = state.end - state.start;
  if (len <= 0 || len > state.maxRingtone + 0.05) {
    event.preventDefault();
    showError(`Select between 1 and ${Math.round(state.maxRingtone)} seconds to download.`);
    return;
  }

  stopAudioPlayback();
  state.hasDownloaded = true;
});
