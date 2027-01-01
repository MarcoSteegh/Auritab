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
    diagnosticsJobId: null,
    diagnosticsData: null,
    diagnosticsLoading: false,
    diagnosticsError: "",
    evalFile: null,
    evalBusy: false,
    evalResult: null,
    experimentAudioFile: null,
    experimentReferenceFile: null,
    experimentBusy: false,
    experimentJobId: null,
    refPdfFile: null,
    refCsvFile: null,
    refManifestFile: null,
    refPreviewFile: null,
    referenceBusy: false,
    file: null,
    uploading: false,
    pollTimer: null,
  };

  const STAGE_LABELS = {
    raw_notes: "raw_notes (ruwe detecties)",
    cleaned_notes: "cleaned_notes (na opschoning)",
    quantized_notes: "quantized_notes (na quantisatie)",
    assigned_notes: "assigned_notes (toegewezen noten)",
  };

  const STAGE_STAT_LABELS = {
    raw: "Ruw",
    cleaned: "Na opschoning",
    clustered: "Clusters",
    quantized_groups: "Quantized (groepen)",
    assigned_notes: "Toegewezen",
  };

  const REJECTION_COLUMNS = [
    "candidate_id",
    "stage_name",
    "reason",
    "midi_pitch",
    "source_onset_s",
    "source_offset_s",
  ];

  const AUDIO_PARAM_KEYS = [
    ["Samplerate", "decoded_sample_rate_hz"],
    ["Kanalen", "decoded_channels"],
    ["Frames", "decoded_frames"],
    ["Duur (s)", "decoded_duration_s"],
    ["Sampletype", "sample_subtype"],
    ["Getrimd start (s)", "trimmed_start_s"],
    ["Getrimd eind (s)", "trimmed_end_s"],
    ["Modelduur (s)", "model_audio_duration_s"],
  ];

  const MAX_DIAG_HISTORY_ROWS = 100;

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

  function formatValue(value) {
    if (value === null || value === undefined || value === "") return "–";
    if (typeof value === "object") {
      try {
        return JSON.stringify(value);
      } catch (_err) {
        return "–";
      }
    }
    return String(value);
  }

  function formatStat(value) {
    if (value === null || value === undefined) return "–";
    if (typeof value === "number") return Number.isFinite(value) ? value.toFixed(3) : String(value);
    return String(value);
  }

  function renderTable(columns, rows) {
    const table = document.createElement("table");
    table.className = "data-table";
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    for (const column of columns) {
      const cell = document.createElement("th");
      cell.textContent = column;
      headRow.append(cell);
    }
    thead.append(headRow);
    const tbody = document.createElement("tbody");
    for (const row of rows) {
      const tr = document.createElement("tr");
      for (let index = 0; index < columns.length; index++) {
        const cell = document.createElement("td");
        cell.textContent = row[index] !== undefined ? formatValue(row[index]) : "–";
        tr.append(cell);
      }
      tbody.append(tr);
    }
    table.append(thead, tbody);
    return table;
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
        resetDiagnostics();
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

  function resetDiagnostics() {
    state.diagnosticsJobId = null;
    state.diagnosticsData = null;
    state.diagnosticsLoading = false;
    state.diagnosticsError = "";
    state.evalFile = null;
    state.evalBusy = false;
    state.evalResult = null;
    $("diagnosticsArea").hidden = true;
    $("diagnosticsPanel").hidden = true;
    $("diagnosticsContent").hidden = true;
    $("diagnosticsError").hidden = true;
    $("diagnosticsStatus").textContent = "";
    $("toggleDiagnosticsBtn").textContent = "Diagnose tonen";
    $("toggleDiagnosticsBtn").setAttribute("aria-expanded", "false");
    for (const id of ["diagStats", "diagParams", "diagRejections", "diagHistorySummary", "diagHistoryTable"]) {
      const node = $(id);
      if (node) node.replaceChildren();
    }
    $("diagHistoryNote").textContent = "";
    $("diagWarnings").hidden = true;
    $("diagWarnings").replaceChildren();
    const evalResult = $("evalResult");
    evalResult.hidden = true;
    evalResult.replaceChildren();
    $("evalReference").value = "";
    $("evalFileName").textContent = "Geen bestand gekozen";
    $("evalError").textContent = "";
    const submitBtn = $("evalSubmitBtn");
    submitBtn.disabled = false;
    submitBtn.textContent = "Evalueer";
    $("experimentAudio").value = "";
    $("experimentReference").value = "";
    state.experimentAudioFile = null;
    state.experimentReferenceFile = null;
    state.experimentJobId = null;
    $("experimentAudioName").textContent = "Geen bestand gekozen";
    $("experimentReferenceName").textContent = "Geen bestand gekozen";
    $("experimentReferenceRow").hidden = true;
  }

  function renderDiagnostics(job) {
    const area = $("diagnosticsArea");
    const eligible =
      Boolean(job && job.status === "completed" && job.result && job.result.has_diagnostics);
    area.hidden = !eligible;
    if (!eligible) {
      if (state.diagnosticsJobId) resetDiagnostics();
      return;
    }
    const open = state.diagnosticsJobId === job.id;
    const toggle = $("toggleDiagnosticsBtn");
    toggle.textContent = open ? "Diagnose verbergen" : "Diagnose tonen";
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    const panel = $("diagnosticsPanel");
    panel.hidden = !open;
    if (!open) return;
    if (state.diagnosticsData && state.diagnosticsData.jobId === job.id) return;
    if (!state.diagnosticsLoading && !state.diagnosticsError) loadDiagnostics(job.id);
  }

  async function loadDiagnostics(jobId) {
    state.diagnosticsLoading = true;
    const statusBox = $("diagnosticsStatus");
    statusBox.textContent = "Diagnose laden...";
    $("diagnosticsContent").hidden = true;
    const errorBox = $("diagnosticsError");
    errorBox.hidden = true;
    try {
      const data = await api(`/api/jobs/${encodeURIComponent(jobId)}/diagnostics`);
      if (state.diagnosticsJobId !== jobId) return;
      state.diagnosticsData = { jobId, data };
      state.diagnosticsError = "";
      statusBox.textContent = "";
      renderDiagnosticsData(data);
    } catch (err) {
      if (state.diagnosticsJobId !== jobId) return;
      state.diagnosticsError = String((err && err.message) || err);
      state.diagnosticsLoading = false;
      errorBox.hidden = false;
      errorBox.textContent = `Diagnose kon niet geladen worden: ${state.diagnosticsError}`;
      const button = document.createElement("button");
      button.className = "secondary";
      button.type = "button";
      button.textContent = "Opnieuw proberen";
      button.addEventListener("click", () => {
        state.diagnosticsError = "";
        errorBox.hidden = true;
        loadDiagnostics(jobId);
      });
      errorBox.append(button);
    } finally {
      if (state.diagnosticsJobId === jobId) state.diagnosticsLoading = false;
    }
  }

  function renderDiagnosticsData(data) {
    const content = $("diagnosticsContent");
    content.hidden = false;

    const warnings = data.warnings || [];
    const warnBox = $("diagWarnings");
    warnBox.hidden = !warnings.length;
    warnBox.replaceChildren();
    for (const warning of warnings) {
      warnBox.append(el("p", "small", warning));
    }

    const stats = $("diagStats");
    stats.replaceChildren();
    const stageSummary = data.stage_summary || {};
    const counts = stageSummary.candidate_counts || {};
    for (const [key, label] of Object.entries(STAGE_STAT_LABELS)) {
      addStat(stats, label, counts[key] !== undefined ? formatValue(counts[key]) : "–");
    }
    const rejectionCounts = stageSummary.rejection_counts || {};
    let rejectedTotal = 0;
    let rejectedRowTotal = 0;
    for (const value of Object.values(rejectionCounts)) {
      rejectedTotal += Number(value) || 0;
    }
    if (rejectedTotal > 0) addStat(stats, "Afgewezen (totaal)", formatValue(rejectedTotal));
    if (data.rejected_notes && data.rejected_notes.total > 0) {
      rejectedRowTotal = data.rejected_notes.total;
      addStat(stats, "Afgewezen (rijen)", formatValue(rejectedRowTotal));
    }

    const paramRows = [];
    const runMeta = data.run_metadata || null;
    if (runMeta) {
      paramRows.push(["Schema", runMeta.schema || "–"]);
      if (runMeta.created_utc) paramRows.push(["Aangemaakt", runMeta.created_utc]);
      if (typeof runMeta.tempo_bpm === "number") paramRows.push(["Tempo", `${runMeta.tempo_bpm} BPM`]);
      if (runMeta.parameters && typeof runMeta.parameters === "object") {
        for (const [key, value] of Object.entries(runMeta.parameters)) {
          paramRows.push([key, formatValue(value)]);
        }
      }
    }
    const audioMeta = data.audio_metadata || null;
    for (const [label, key] of AUDIO_PARAM_KEYS) {
      if (audioMeta && audioMeta[key] !== undefined && audioMeta[key] !== null) {
        paramRows.push([label, formatValue(audioMeta[key])]);
      }
    }
    $("diagParams").replaceChildren(renderTable(["Veld", "Waarde"], paramRows));

    const rejected = data.rejected_notes || { rows: [], total: 0, truncated: false };
    const columns = REJECTION_COLUMNS.slice();
    const colSet = new Set(columns);
    for (const row of rejected.rows) {
      for (const key of Object.keys(row)) {
        if (!colSet.has(key)) {
          columns.push(key);
          colSet.add(key);
        }
      }
    }
    const rejectionRows = rejected.rows.map((row) =>
      columns.map((column) => formatValue(row[column])),
    );
    $("diagRejections").replaceChildren(renderTable(columns, rejectionRows));

    const historyCounts = (data.history && data.history.counts) || [];
    const summaryRows = historyCounts.map((entry) => [
      entry.stage_name || "–",
      entry.action || "–",
      entry.reason || "–",
      entry.count !== undefined ? formatValue(entry.count) : "–",
    ]);
    $("diagHistorySummary").replaceChildren(
      renderTable(["Stage", "Actie", "Reden", "Aantal"], summaryRows),
    );

    const history = data.history || { total: 0, entries: [], truncated: false };
    let historyNote = "Geen gebeurtenissen.";
    if (history.total > 0) {
      historyNote = `${history.total} gebeurtenis${history.total === 1 ? "" : "en"} · toon eerste ${MAX_DIAG_HISTORY_ROWS}.`;
      if (history.truncated) {
        historyNote += " (server bewaart eerst 2000.)";
      }
    }
    $("diagHistoryNote").textContent = historyNote;
    const historyRows = (history.entries || []).slice(0, MAX_DIAG_HISTORY_ROWS).map((entry) => [
      entry.stage_name || "–",
      entry.action || "–",
      entry.reason || "–",
      (entry.input_candidate_ids || []).join(", ") || "–",
      (entry.output_candidate_ids || []).join(", ") || "–",
    ]);
    $("diagHistoryTable").replaceChildren(
      renderTable(["Stage", "Actie", "Reden", "In", "Uit"], historyRows),
    );

    const stageSelect = $("evalStage");
    stageSelect.replaceChildren();
    const stages = data.available_stages || [];
    if (!stages.length) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "Geen stage beschikbaar";
      stageSelect.append(option);
    }
    for (const stage of stages) {
      const option = document.createElement("option");
      option.value = stage;
      option.textContent = STAGE_LABELS[stage] || stage;
      stageSelect.append(option);
    }
    if (stages.length) {
      stageSelect.value = stages.includes("assigned_notes") ? "assigned_notes" : stages[stages.length - 1];
    }
    $("evalTolerances").value = "10, 25, 50";
  }

  function renderEvalResult(result) {
    const container = $("evalResult");
    container.hidden = false;
    container.replaceChildren();
    const report = result && result.report ? result.report : null;
    if (!report) {
      container.append(el("p", "form-error", "Onbekende eval-resultaat."));
      return;
    }
    const summary = el(
      "p",
      "eval-summary",
      `Stage ${result.stage || "–"} · referentie ${formatStat(
        report.reference_note_count,
      )} noten · voorspelling ${formatStat(report.predicted_note_count)} noten.`,
    );
    container.append(summary);

    const sectionRows = [];
    const tolerances = report.metrics_by_onset_tolerance_ms || {};
    for (const [tolerance, section] of Object.entries(tolerances)) {
      for (const metric of ["onset_only", "onset_plus_pitch"]) {
        const score = section[metric];
        if (!score) continue;
        sectionRows.push([
          `${tolerance} ms`,
          metric === "onset_only" ? "Alleen onset" : "Onset + pitch",
          formatStat(score.precision),
          formatStat(score.recall),
          formatStat(score.f1),
          formatStat(score.true_positives),
          formatStat(score.false_positives),
          formatStat(score.false_negatives),
        ]);
      }
    }
    container.append(
      renderTable(
        ["Tolerantie", "Metriek", "Precisie", "Recall", "F1", "TP", "FP", "FN"],
        sectionRows,
      ),
    );

    const detailList = el("div", "eval-notes");
    for (const [tolerance, section] of Object.entries(tolerances)) {
      const details = [];
      const onset = section.matched_onset_error_s;
      if (onset && onset.median !== null && onset.median !== undefined) {
        details.push(`mediaan onsetfout ${(onset.median * 1000).toFixed(1)} ms`);
      }
      const diagnostic = report.diagnostic_onset_matching && report.diagnostic_onset_matching[tolerance];
      if (diagnostic) {
        details.push(`octaaf ${diagnostic.octave_errors}, semitoon ${diagnostic.semitone_errors}`);
      }
      const offsetMetrics = (report.offset_metrics && report.offset_metrics[tolerance]) || null;
      if (offsetMetrics) {
        details.push(`offset-F1 ${formatStat(offsetMetrics.f1)}`);
      } else {
        details.push("geen offset-metricen");
      }
      if (section.mir_eval_transcription) {
        details.push(`mir_eval F1 ${formatStat(section.mir_eval_transcription.f1)}`);
      }
      if (section.additional_notes_per_minute !== null && section.additional_notes_per_minute !== undefined) {
        details.push(`${formatStat(section.additional_notes_per_minute)} extra noten/min`);
      }
      if (section.missed_note_percentage !== null && section.missed_note_percentage !== undefined) {
        details.push(`${formatStat(section.missed_note_percentage)}% gemiste noten`);
      }
      detailList.append(el("div", "", `${tolerance} ms: ${details.join(" · ") || "geen details"}`));
    }
    container.append(detailList);
    container.append(el("p", "muted small", "Resultaten gelden alleen voor deze referentie en deze taak."));
  }

  async function submitEval(event) {
    event.preventDefault();
    if (state.evalBusy) return;
    const job = currentJob();
    if (!job || job.status !== "completed" || !job.result || !job.result.has_diagnostics) return;
    const capabilities = (state.status && state.status.capabilities) || {};
    if (capabilities.eval === false) {
      $("evalError").textContent =
        "Evaluatie is niet beschikbaar: installeer de extra 'evaluation' " +
        `(ontbreekt: ${(capabilities.eval_missing_dependencies || []).join(", ") || "scipy"}).`;
      return;
    }
    const file = state.evalFile;
    if (!file) {
      $("evalError").textContent = "Kies eerst een referentie-CSV.";
      return;
    }
    if (!/\.csv$/i.test(file.name)) {
      $("evalError").textContent = "Kies eerst een CSV-bestand.";
      return;
    }
    const limit = state.status && state.status.max_eval_upload_bytes ? state.status.max_eval_upload_bytes : 5 * 1024 * 1024;
    if (file.size > limit) {
      $("evalError").textContent = `Referentiebestand is groter dan de limiet (${formatBytes(limit)}).`;
      return;
    }
    const stage = $("evalStage").value;
    if (!stage) {
      $("evalError").textContent = "Kies een stage.";
      return;
    }
    const tolerances = $("evalTolerances").value.trim() || "10, 25, 50";
    const params = new URLSearchParams({
      filename: file.name,
      stage: stage,
      onset_tolerance_ms: tolerances,
    });
    const button = $("evalSubmitBtn");
    state.evalBusy = true;
    button.disabled = true;
    button.textContent = "Evalueren...";
    $("evalError").textContent = "";
    try {
      const result = await api(`/api/jobs/${encodeURIComponent(job.id)}/eval?` + params.toString(), {
        method: "POST",
        headers: { "Content-Type": "text/csv" },
        body: file,
      });
      if (state.selectedId !== job.id) return;
      state.evalResult = result;
      renderEvalResult(result);
      $("evalError").textContent = "";
    } catch (err) {
      if (state.selectedId !== job.id) return;
      state.evalResult = null;
      const evalResult = $("evalResult");
      evalResult.hidden = true;
      evalResult.replaceChildren();
      $("evalError").textContent = err.message || String(err);
    } finally {
      state.evalBusy = false;
      button.disabled = false;
      button.textContent = "Evalueer";
    }
  }

  function bindDiagnosticsUi() {
    $("toggleDiagnosticsBtn").addEventListener("click", () => {
      const job = currentJob();
      if (!job || job.status !== "completed" || !job.result || !job.result.has_diagnostics) return;
      if (state.diagnosticsJobId === job.id) {
        state.diagnosticsJobId = null;
      } else {
        state.diagnosticsJobId = job.id;
      }
      renderDiagnostics(job);
    });
    $("evalChoose").addEventListener("click", () => {
      $("evalReference").click();
    });
    $("evalReference").addEventListener("change", () => {
      state.evalFile = $("evalReference").files && $("evalReference").files.length ? $("evalReference").files[0] : null;
      $("evalFileName").textContent = state.evalFile
        ? `${state.evalFile.name} (${formatBytes(state.evalFile.size)})`
        : "Geen bestand gekozen";
      $("evalError").textContent = "";
    });
    $("evalForm").addEventListener("submit", submitEval);
  }

  function bindExperimentUi() {
    $("experimentReference").setAttribute(
      "accept",
      $("experimentKind").value === "sweep" ? ".csv" : ".json",
    );
    $("experimentChooseAudio").addEventListener("click", () => {
      $("experimentAudio").click();
    });
    $("experimentChooseReference").addEventListener("click", () => {
      $("experimentReference").click();
    });
    $("experimentAudio").addEventListener("change", () => {
      state.experimentAudioFile =
        $("experimentAudio").files && $("experimentAudio").files.length ? $("experimentAudio").files[0] : null;
      $("experimentAudioName").textContent = state.experimentAudioFile
        ? `${state.experimentAudioFile.name} (${formatBytes(state.experimentAudioFile.size)})`
        : "Geen bestand gekozen";
      $("experimentReferenceRow").hidden = false;
    });
    $("experimentReference").addEventListener("change", () => {
      state.experimentReferenceFile =
        $("experimentReference").files && $("experimentReference").files.length ? $("experimentReference").files[0] : null;
      $("experimentReferenceName").textContent = state.experimentReferenceFile
        ? `${state.experimentReferenceFile.name} (${formatBytes(state.experimentReferenceFile.size)})`
        : "Geen bestand gekozen";
      $("experimentReferenceRow").hidden = false;
    });
    $("experimentKind").addEventListener("change", () => {
      $("experimentReference").setAttribute(
        "accept",
        $("experimentKind").value === "sweep" ? ".csv" : ".json",
      );
    });
    $("experimentForm").addEventListener("submit", submitExperiment);
  }

  async function submitExperiment(event) {
    event.preventDefault();
    if (state.experimentBusy) return;
    const kind = $("experimentKind").value;
    const audioFile = state.experimentAudioFile;
    if (!audioFile) {
      $("experimentError").textContent = "Kies eerst een audio-bestand.";
      return;
    }
    if (!state.experimentReferenceFile) {
      $("experimentError").textContent = "Kies eerst een referentie-bestand.";
      return;
    }
    const button = $("experimentSubmitBtn");
    state.experimentBusy = true;
    button.disabled = true;
    button.textContent = "Starten...";
    $("experimentError").textContent = "";
    try {
      const audioParams = new URLSearchParams({ kind, filename: audioFile.name });
      const job = await api(`/api/experiments/audio?${audioParams.toString()}`, {
        method: "POST",
        body: audioFile,
      });
      state.experimentJobId = job.id;
      const refParams = new URLSearchParams({
        kind,
        filename: state.experimentReferenceFile.name,
        job: job.id,
      });
      await api(`/api/experiments/reference?${refParams.toString()}`, {
        method: "POST",
        body: state.experimentReferenceFile,
      });
      $("experimentError").textContent = "";
    } catch (err) {
      $("experimentError").textContent = err.message || String(err);
    } finally {
      state.experimentBusy = false;
      button.disabled = false;
      button.textContent = "Start";
    }
  }

  function bindReferenceFile(input, chooseId, nameId, stateKey) {
    $(chooseId).addEventListener("click", () => {
      input.click();
    });
    input.addEventListener("change", () => {
      state[stateKey] = input.files && input.files.length ? input.files[0] : null;
      const name = $(nameId);
      name.textContent = state[stateKey]
        ? `${state[stateKey].name} (${formatBytes(state[stateKey].size)})`
        : "Geen bestand gekozen";
    });
  }

  function bindReferenceUi() {
    bindReferenceFile($("refPdfFile"), "refPdfChoose", "refPdfName", "refPdfFile");
    bindReferenceFile($("refCsvFile"), "refCsvChoose", "refCsvName", "refCsvFile");
    bindReferenceFile($("refManifestFile"), "refManifestChoose", "refManifestName", "refManifestFile");
    bindReferenceFile($("refPreviewFile"), "refPreviewChoose", "refPreviewName", "refPreviewFile");
    $("refPdfForm").addEventListener("submit", submitReferencePdf);
    $("refCsvForm").addEventListener("submit", submitReferenceImportCsv);
    $("refManifestForm").addEventListener("submit", submitReferenceManifest);
    $("refPreviewForm").addEventListener("submit", submitReferencePreview);
  }

  async function submitReferencePdf(event) {
    event.preventDefault();
    if (state.referenceBusy) return;
    const file = state.refPdfFile;
    if (!file) {
      $("refPdfError").textContent = "Kies eerst een PDF-bestand.";
      return;
    }
    const params = new URLSearchParams();
    params.set("tuning", $("refTuning").value.trim() || "eadgbe");
    params.set("capo", $("refCapo").value.trim() || "0");
    params.set("max_fret", $("refMaxFret").value.trim() || "22");
    const page = $("refPdfPage").value.trim();
    if (page) params.set("page", page);
    params.set("extract_tab", $("refPdfExtractTab").checked ? "1" : "0");
    const button = $("refPdfSubmitBtn");
    state.referenceBusy = true;
    button.disabled = true;
    button.textContent = "Inspecteren...";
    $("refPdfError").textContent = "";
    try {
      const result = await api("/api/references/pdf?" + params.toString(), {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      renderReferencePdfResult(result);
    } catch (err) {
      $("refPdfError").textContent = err.message || String(err);
    } finally {
      state.referenceBusy = false;
      button.disabled = false;
      button.textContent = "Inspecteren";
    }
  }

  async function submitReferenceImportCsv(event) {
    event.preventDefault();
    if (state.referenceBusy) return;
    const file = state.refCsvFile;
    if (!file) {
      $("refCsvError").textContent = "Kies eerst een CSV-bestand.";
      return;
    }
    const params = new URLSearchParams();
    params.set("tuning", $("refTuning").value.trim() || "eadgbe");
    params.set("capo", $("refCapo").value.trim() || "0");
    params.set("title", $("refCsvTitle").value.trim() || "Untitled reference");
    params.set("fingering-type", $("refCsvFingeringType").value.trim() || "unknown");
    params.set("mark_verified", $("refCsvMarkVerified").checked ? "1" : "0");
    const button = $("refCsvSubmitBtn");
    state.referenceBusy = true;
    button.disabled = true;
    button.textContent = "Importeren...";
    $("refCsvError").textContent = "";
    try {
      const result = await api("/api/references/import-csv?" + params.toString(), {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      renderReferenceImportCsvResult(result);
    } catch (err) {
      $("refCsvError").textContent = err.message || String(err);
    } finally {
      state.referenceBusy = false;
      button.disabled = false;
      button.textContent = "Importeren";
    }
  }

  async function submitReferenceManifest(event) {
    event.preventDefault();
    if (state.referenceBusy) return;
    const file = state.refManifestFile;
    if (!file) {
      $("refManifestError").textContent = "Kies eerst een manifest-bestand.";
      return;
    }
    const button = $("refManifestSubmitBtn");
    state.referenceBusy = true;
    button.disabled = true;
    button.textContent = "Valideren...";
    $("refManifestError").textContent = "";
    try {
      const result = await api("/api/references/validate-manifest", {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      renderReferenceManifestResult(result);
    } catch (err) {
      $("refManifestError").textContent = err.message || String(err);
    } finally {
      state.referenceBusy = false;
      button.disabled = false;
      button.textContent = "Valideren";
    }
  }

  async function submitReferencePreview(event) {
    event.preventDefault();
    if (state.referenceBusy) return;
    const file = state.refPreviewFile;
    if (!file) {
      $("refPreviewError").textContent = "Kies eerst een referentie-JSON-bestand.";
      return;
    }
    const params = new URLSearchParams();
    params.set("events_per_line", $("refPreviewEventsPerLine").value.trim() || "8");
    const part = $("refPreviewPart").value.trim();
    if (part) params.set("part", part);
    const button = $("refPreviewSubmitBtn");
    state.referenceBusy = true;
    button.disabled = true;
    button.textContent = "Toon...";
    $("refPreviewError").textContent = "";
    try {
      const result = await api("/api/references/preview?" + params.toString(), {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      renderReferencePreviewResult(result);
    } catch (err) {
      $("refPreviewError").textContent = err.message || String(err);
    } finally {
      state.referenceBusy = false;
      button.disabled = false;
      button.textContent = "Toon";
    }
  }

  function renderReferencePdfResult(result) {
    const container = $("refPdfResult");
    container.hidden = false;
    container.replaceChildren();
    if (!result) {
      container.append(el("p", "form-error", "Onbekend resultaat."));
      return;
    }
    if (result.output_dir) {
      container.append(el("div", "", `Outputmap: ${result.output_dir}`));
    }
    if (Array.isArray(result.files)) {
      for (const name of result.files) {
        container.append(el("div", "", `- ${name}`));
      }
    }
  }

  function renderReferenceImportCsvResult(result) {
    const container = $("refCsvResult");
    container.hidden = false;
    container.replaceChildren();
    if (!result) {
      container.append(el("p", "form-error", "Onbekend resultaat."));
      return;
    }
    if (result.output) {
      container.append(el("div", "", `Output: ${result.output}`));
    }
    if (result.event_count !== undefined && result.event_count !== null) {
      container.append(el("div", "", `Gebeurtenissen: ${result.event_count}`));
    }
    if (result.status) {
      container.append(el("div", "", `Status: ${result.status}`));
    }
  }

  function renderReferenceManifestResult(result) {
    const container = $("refManifestResult");
    container.hidden = false;
    container.replaceChildren();
    if (!result) {
      container.append(el("p", "form-error", "Onbekend resultaat."));
      return;
    }
    const label = result.valid ? "Manifest geldig" : "Manifest ongeldig";
    container.append(el("p", "pill pill-muted", label));
    if (Array.isArray(result.errors) && result.errors.length) {
      const list = el("ul");
      for (const error of result.errors) {
        list.append(el("li", "", error));
      }
      container.append(list);
    }
    if (result.summary) {
      container.append(el("div", "", `Samenvatting: ${JSON.stringify(result.summary)}`));
    }
  }

  function renderReferencePreviewResult(result) {
    const container = $("refPreviewResult");
    container.hidden = false;
    container.replaceChildren();
    if (!result) {
      container.append(el("p", "form-error", "Onbekend resultaat."));
      return;
    }
    if (typeof result.text === "string") {
      container.append(el("pre", "", result.text));
    }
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
    renderDiagnostics(job);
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
      resetDiagnostics();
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
        resetDiagnostics();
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
      resetDiagnostics();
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
    bindDiagnosticsUi();
    bindExperimentUi();
    bindReferenceUi();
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
