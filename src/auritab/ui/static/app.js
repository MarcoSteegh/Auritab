(() => {
  "use strict";

  const tokenMeta = document.querySelector('meta[name="auritab-token"]');
  const token = tokenMeta ? tokenMeta.content : "";
  const $ = (id) => document.getElementById(id);

  const state = {
    status: null,
    doctor: null,
    jobs: [],
    selectedId: null,
    previewJobId: null,
    file: null,
    uploading: false,
    pollTimer: null,
  };

  const STATUS_LABELS = {
    queued: "In wachtrij",
    running: "Bezig",
    completed: "Klaar",
    failed: "Mislukt",
    cancelled: "Geannuleerd",
  };

  const FILE_LABELS = {
    json: "JSON",
    musicxml: "MusicXML",
    midi: "MIDI",
  };

  function withToken(path) {
    return path + (path.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(token);
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    headers.set("X-Auritab-Token", token);
    const response = await fetch(path, { ...options, headers });
    let payload = null;
    try {
      payload = await response.json();
    } catch (_err) {
      payload = null;
    }
    if (!response.ok) {
      const message = payload && payload.error ? payload.error : `HTTP ${response.status}`;
      throw new Error(message);
    }
    return payload;
  }

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} kB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function formatTime(timestamp) {
    if (!timestamp) return "";
    return new Date(timestamp * 1000).toLocaleTimeString("nl-NL", {
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function statusLabel(status) {
    return STATUS_LABELS[status] || status;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function showFormError(message) {
    $("formError").textContent = message || "";
  }

  function renderStatus() {
    const container = $("statusPills");
    container.replaceChildren();
    if (!state.status) {
      container.append(el("span", "pill pill-muted", "Verbinden..."));
      return;
    }
    const status = state.status;
    const capabilities = status.capabilities || {};
    container.append(el("span", "pill pill-ok", `Auritab v${status.version}`));
    if (capabilities.separation) {
      container.append(el("span", "pill pill-ok", "Bronseparatie beschikbaar"));
    } else {
      container.append(el("span", "pill pill-warn", "Bronseparatie niet geïnstalleerd"));
    }
    container.append(el("span", "pill pill-muted", "Editor uit (OxiTab)"));
  }

  function configureSeparation() {
    const checkbox = $("separate");
    const field = $("separateField");
    const hint = $("separateHint");
    const capabilities = state.status && state.status.capabilities ? state.status.capabilities : {};
    if (capabilities.separation) {
      checkbox.disabled = false;
      field.classList.remove("disabled");
      hint.textContent = "Demucs htdemucs_6s (optionele extra 'separation').";
    } else {
      checkbox.disabled = true;
      checkbox.checked = false;
      field.classList.add("disabled");
      const missing = (capabilities.separation_missing_dependencies || []).join(", ");
      hint.textContent =
        "Niet beschikbaar: installeer de extra 'separation' (Demucs + PyTorch)" +
        (missing ? `; ontbreekt: ${missing}.` : ".");
    }
  }

  function renderDoctor() {
    const container = $("doctorList");
    container.replaceChildren();
    if (!state.doctor) {
      container.append(el("p", "muted small", "Controleren..."));
      return;
    }
    for (const check of state.doctor.checks || []) {
      const row = el("div", "doctor-row");
      let statusText = "OK";
      let statusClass = "doctor-ok";
      if (!check.ok && check.critical) {
        statusText = "FAIL";
        statusClass = "doctor-fail";
      } else if (!check.ok || /niet geinstalleerd|optioneel/i.test(check.detail || "")) {
        statusText = "WARN";
        statusClass = check.ok ? "doctor-warn" : "doctor-fail";
      }
      row.append(
        el("span", `doctor-status ${statusClass}`, statusText),
        el("strong", "", check.name),
        el("span", "doctor-detail", check.detail),
      );
      container.append(row);
    }
    if (!state.doctor.ok) {
      container.append(el("p", "small", "De omgeving is niet volledig in orde; zie de FAIL-regels."));
    }
  }

  async function loadDoctor() {
    $("doctorList").replaceChildren(el("p", "muted small", "Controleren..."));
    try {
      state.doctor = await api("/api/doctor");
    } catch (err) {
      state.doctor = { ok: false, checks: [] };
      $("doctorList").replaceChildren(el("p", "form-error", `Kon omgeving niet controleren: ${err.message}`));
      return;
    }
    renderDoctor();
  }

  async function loadStatus() {
    try {
      state.status = await api("/api/status");
      renderStatus();
      configureSeparation();
    } catch (err) {
      state.status = null;
      $("statusPills").replaceChildren(el("span", "pill pill-warn", `Verbinding mislukt: ${err.message}`));
    }
  }

  function currentJob() {
    return state.jobs.find((job) => job.id === state.selectedId) || null;
  }

  function upsertJob(job) {
    const index = state.jobs.findIndex((item) => item.id === job.id);
    if (index >= 0) {
      state.jobs[index] = job;
    } else {
      state.jobs.unshift(job);
    }
  }

  function jobSummary(job) {
    if (job.status === "running") {
      return `${Math.round((job.pct || 0) * 100)}% ${job.stage || ""}`.trim();
    }
    if (job.status === "queued") return "Wacht op vrije slot...";
    if (job.status === "completed" && job.result) {
      return `${job.result.notes} noten · ${job.result.measures} maten`;
    }
    if (job.status === "failed") return job.error ? job.error.code || "Fout" : "Mislukt";
    return formatTime(job.created_at);
  }

  function renderJobs() {
    const list = $("jobList");
    list.replaceChildren();
    $("jobsCount").textContent = state.jobs.length ? `${state.jobs.length} totaal` : "";
    if (!state.jobs.length) {
      list.append(el("p", "muted small", "Nog geen taken. Start hierboven een transcriptie."));
      return;
    }
    for (const job of state.jobs) {
      const item = el("button", "job-item");
      item.type = "button";
      if (job.id === state.selectedId) item.classList.add("selected");
      const top = el("div", "job-item-top");
      top.append(
        el("span", "job-item-name", job.source_name),
        el("span", `status-badge status-${job.status}`, statusLabel(job.status)),
      );
      const meta = el("div", "job-item-meta");
      meta.append(el("span", "", jobSummary(job)), el("span", "", formatTime(job.created_at)));
      item.append(top, meta);
      item.addEventListener("click", () => {
        if (state.selectedId === job.id) return;
        state.selectedId = job.id;
        resetPreview();
        renderJobs();
        renderSelectedJob();
      });
      list.append(item);
    }
  }

  function resetPreview() {
    state.previewJobId = null;
    $("previewWrap").hidden = true;
    const frame = $("previewFrame");
    frame.removeAttribute("src");
    delete frame.dataset.jobId;
  }

  function renderProgress(job) {
    const panel = $("jobProgress");
    const active = job.status === "queued" || job.status === "running";
    panel.hidden = !active;
    if (!active) return;
    const pct = Math.max(0, Math.min(100, Math.round((job.pct || 0) * 100)));
    $("progressStage").textContent = job.stage || job.status;
    $("progressPct").textContent = `${pct}%`;
    $("progressBar").style.width = `${pct}%`;
    $("progressTrack").setAttribute("aria-valuenow", String(pct));
    $("progressMessage").textContent = job.message || statusLabel(job.status);
    const log = $("progressLog");
    log.replaceChildren();
    for (const event of job.events || []) {
      let text = "";
      if (event.type === "progress") {
        text = `${event.stage || ""} · ${Math.round((event.pct || 0) * 100)}% · ${event.message || ""}`;
      } else if (event.type === "log") {
        text = event.message || "";
      } else {
        text = event.message || event.type || "";
      }
      log.append(el("li", "", text));
    }
    log.scrollTop = log.scrollHeight;
  }

  function renderJobError(job) {
    const box = $("jobError");
    box.replaceChildren();
    let message = "";
    let title = "";
    if (job.status === "failed") {
      title = job.error && job.error.code ? `Fout (${job.error.code})` : "Fout";
      message = job.error && job.error.message ? job.error.message : "Transcriptie mislukt.";
    } else if (job.status === "cancelled") {
      title = "Geannuleerd";
      message = "Deze taak is geannuleerd.";
    }
    if (!message) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    box.append(el("strong", "", title), document.createTextNode(message));
  }

  function addStat(container, label, value) {
    const stat = el("div", "stat");
    stat.append(el("span", "", label), el("strong", "", value));
    container.append(stat);
  }

  function renderResult(job) {
    const panel = $("jobResult");
    const result = job.result;
    const show = job.status === "completed" && result;
    panel.hidden = !show;
    if (!show) return;

    const stats = $("resultStats");
    stats.replaceChildren();
    addStat(stats, "Noten", result.notes);
    addStat(stats, "Events", result.events);
    addStat(stats, "Maten", result.measures);
    if (result.tempo !== null && result.tempo !== undefined) {
      const suffix = result.tempo_estimated ? " (geschat)" : "";
      addStat(stats, "Tempo", `${Number(result.tempo).toFixed(1).replace(/\.0$/, "")} BPM${suffix}`);
    }
    if (Array.isArray(result.time_signature)) {
      addStat(stats, "Maatsoort", result.time_signature.join("/"));
    }
    addStat(stats, "Waarschuwingen", result.warnings || 0);

    const messages = result.warning_messages || [];
    const warningBox = $("resultWarnings");
    const warningList = $("warningList");
    warningList.replaceChildren();
    if (messages.length) {
      warningBox.hidden = false;
      for (const message of messages) {
        warningList.append(el("li", "", message));
      }
    } else {
      warningBox.hidden = true;
    }

    const downloads = $("downloadButtons");
    downloads.replaceChildren();
    const files = result.files || [];
    if (!files.length) {
      downloads.append(el("span", "muted small", "Geen uitvoerbestanden beschikbaar."));
    }
    for (const kind of files) {
      const link = el("a", "", FILE_LABELS[kind] || kind);
      link.href = withToken(`/api/jobs/${encodeURIComponent(job.id)}/download/${kind}`);
      link.setAttribute("download", "");
      downloads.append(link);
    }

    const toggle = $("togglePreviewBtn");
    const hasPreview = files.includes("json");
    toggle.hidden = !hasPreview;
    if (!hasPreview && state.previewJobId === job.id) {
      resetPreview();
    }
    const open = state.previewJobId === job.id;
    toggle.textContent = open ? "Tabpreview verbergen" : "Tabpreview tonen";
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    const wrap = $("previewWrap");
    wrap.hidden = !open;
    if (open) {
      const frame = $("previewFrame");
      if (frame.dataset.jobId !== job.id) {
        frame.src = withToken(`/api/jobs/${encodeURIComponent(job.id)}/preview`);
        frame.dataset.jobId = job.id;
      }
    }
  }

  function renderSelectedJob() {
    const job = currentJob();
    const heading = $("jobHeading");
    const subtitle = $("jobSubtitle");
    const cancel = $("cancelBtn");
    const empty = $("emptyJob");
    if (!job) {
      heading.textContent = "Geen taak gekozen";
      subtitle.textContent = "Start een transcriptie of kies een taak links.";
      empty.hidden = false;
      $("jobProgress").hidden = true;
      $("jobError").hidden = true;
      $("jobResult").hidden = true;
      cancel.hidden = true;
      resetPreview();
      return;
    }
    empty.hidden = true;
    heading.textContent = job.source_name;
    subtitle.textContent = `${statusLabel(job.status)} · gestart ${formatTime(job.created_at)}`;
    cancel.hidden = !(job.status === "queued" || job.status === "running");
    renderProgress(job);
    renderJobError(job);
    renderResult(job);
  }

  async function refreshJobs() {
    try {
      const data = await api("/api/jobs");
      state.jobs = data.jobs || [];
      if (state.selectedId === null && state.jobs.length) {
        state.selectedId = state.jobs[0].id;
      }
      if (state.selectedId && !currentJob()) {
        state.selectedId = null;
        resetPreview();
      }
      renderJobs();
      renderSelectedJob();
    } catch (_err) {
      // Tijdelijke verbindingsfout: volgende poll probeert opnieuw.
    }
    schedulePoll();
  }

  function schedulePoll() {
    window.clearTimeout(state.pollTimer);
    const active = state.jobs.some((job) => job.status === "queued" || job.status === "running");
    state.pollTimer = window.setTimeout(refreshJobs, active ? 700 : 4000);
  }

  function setFile(file) {
    state.file = file || null;
    const info = $("fileInfo");
    if (!state.file) {
      info.hidden = true;
      info.replaceChildren();
      $("dropzoneTitle").textContent = "Sleep een bestand hierheen";
      return;
    }
    info.hidden = false;
    info.replaceChildren(
      el("strong", "", state.file.name),
      el("span", "muted", formatBytes(state.file.size)),
    );
    $("dropzoneTitle").textContent = "Bestand gekozen";
    showFormError("");
  }

  function bindDropzone() {
    const dropzone = $("dropzone");
    const input = $("audioFile");
    $("chooseFile").addEventListener("click", (event) => {
      event.stopPropagation();
      input.click();
    });
    dropzone.addEventListener("click", () => input.click());
    input.addEventListener("change", () => {
      if (input.files && input.files.length) setFile(input.files[0]);
    });
    for (const name of ["dragenter", "dragover"]) {
      dropzone.addEventListener(name, (event) => {
        event.preventDefault();
        dropzone.classList.add("dragover");
      });
    }
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
    dropzone.addEventListener("drop", (event) => {
      event.preventDefault();
      dropzone.classList.remove("dragover");
      const files = event.dataTransfer && event.dataTransfer.files;
      if (files && files.length) setFile(files[0]);
    });
  }

  async function submitTranscription(event) {
    event.preventDefault();
    if (state.uploading) return;
    const file = state.file;
    if (!file) {
      showFormError("Kies eerst een audiobestand.");
      return;
    }
    const allowed = state.status && state.status.allowed_extensions ? state.status.allowed_extensions : [];
    const dot = file.name.lastIndexOf(".");
    const extension = dot >= 0 ? file.name.slice(dot).toLowerCase() : "";
    if (allowed.length && !allowed.includes(extension)) {
      showFormError(`Niet-ondersteund bestandstype (${extension || "geen extensie"}).`);
      return;
    }
    const params = new URLSearchParams({
      filename: file.name,
      tuning: $("tuning").value.trim() || "eadgbe",
      capo: $("capo").value.trim() || "0",
      bpm: $("bpm").value.trim() || "auto",
      time: $("timeSignature").value.trim() || "4/4",
      profile: $("profile").value,
      separate: $("separate").checked ? "1" : "0",
    });
    const button = $("submitBtn");
    state.uploading = true;
    button.disabled = true;
    button.textContent = "Uploaden...";
    showFormError("");
    try {
      const job = await api("/api/transcribe?" + params.toString(), {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      state.selectedId = job.id;
      resetPreview();
      upsertJob(job);
      renderJobs();
      renderSelectedJob();
      const input = $("audioFile");
      input.value = "";
      setFile(null);
      schedulePoll();
      refreshJobs();
    } catch (err) {
      showFormError(err.message || String(err));
    } finally {
      state.uploading = false;
      button.disabled = false;
      button.textContent = "Transcribeer";
    }
  }

  async function cancelSelected() {
    const job = currentJob();
    if (!job) return;
    const button = $("cancelBtn");
    button.disabled = true;
    try {
      const updated = await api(`/api/jobs/${encodeURIComponent(job.id)}`, { method: "DELETE" });
      upsertJob(updated);
      renderJobs();
      renderSelectedJob();
    } catch (err) {
      showFormError(`Annuleren mislukte: ${err.message}`);
    } finally {
      button.disabled = false;
    }
  }

  function init() {
    bindDropzone();
    $("transcribeForm").addEventListener("submit", submitTranscription);
    $("cancelBtn").addEventListener("click", cancelSelected);
    $("refreshDoctor").addEventListener("click", loadDoctor);
    $("togglePreviewBtn").addEventListener("click", () => {
      const job = currentJob();
      if (!job || job.status !== "completed") return;
      state.previewJobId = state.previewJobId === job.id ? null : job.id;
      renderSelectedJob();
    });
    loadStatus();
    loadDoctor();
    renderJobs();
    renderSelectedJob();
    refreshJobs();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
