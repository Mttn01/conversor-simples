(() => {
  "use strict";

  const THEME_KEY = "conversor_local_theme";
  const PREFERRED_TARGETS = {
    md: "pdf",
    docx: "pdf",
    pdf: "docx",
    txt: "pdf",
    html: "pdf",
    png: "jpg",
    jpg: "png",
    jpeg: "png",
    webp: "png",
    bmp: "png",
    ico: "png",
    csv: "json",
    json: "csv",
    xlsx: "csv",
  };

  const state = {
    formats: {},
    warnings: {},
    multiInputExts: new Set(),
    files: [],
    selectedTarget: null,
    pollTimer: null,
    busy: false,
    history: [],
  };

  const els = {
    themeToggle: document.getElementById("themeToggle"),
    dropzone: document.getElementById("dropzone"),
    fileInput: document.getElementById("fileInput"),
    selectionSection: document.getElementById("selectionSection"),
    fileList: document.getElementById("fileList"),
    clearFilesBtn: document.getElementById("clearFilesBtn"),
    targetSection: document.getElementById("targetSection"),
    batchHint: document.getElementById("batchHint"),
    targetChips: document.getElementById("targetChips"),
    limitNotice: document.getElementById("limitNotice"),
    convertBtn: document.getElementById("convertBtn"),
    inlineError: document.getElementById("inlineError"),
    progressSection: document.getElementById("progressSection"),
    progressStage: document.getElementById("progressStage"),
    progressPercent: document.getElementById("progressPercent"),
    progressBar: document.getElementById("progressBar"),
    resultSection: document.getElementById("resultSection"),
    resultSuccess: document.getElementById("resultSuccess"),
    resultFilename: document.getElementById("resultFilename"),
    resultWarnings: document.getElementById("resultWarnings"),
    downloadLink: document.getElementById("downloadLink"),
    convertAnotherBtn: document.getElementById("convertAnotherBtn"),
    resultError: document.getElementById("resultError"),
    resultErrorMessage: document.getElementById("resultErrorMessage"),
    retryBtn: document.getElementById("retryBtn"),
    historySection: document.getElementById("historySection"),
    historyList: document.getElementById("historyList"),
  };

  function initTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    const prefersDark =
      window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const theme = saved === "dark" || saved === "light" ? saved : prefersDark ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", theme);
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    const next = current === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem(THEME_KEY, next);
  }

  function getExt(filename) {
    const idx = filename.lastIndexOf(".");
    if (idx === -1 || idx === filename.length - 1) return "";
    return filename.slice(idx + 1).toLowerCase();
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function showInlineError(msg) {
    if (!msg) {
      els.inlineError.textContent = "";
      els.inlineError.classList.add("hidden");
      return;
    }
    els.inlineError.textContent = msg;
    els.inlineError.classList.remove("hidden");
  }

  function clearResult() {
    els.resultSection.classList.add("hidden");
    els.resultSuccess.classList.add("hidden");
    els.resultError.classList.add("hidden");
    els.resultWarnings.innerHTML = "";
    els.resultWarnings.classList.add("hidden");
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function computeCommonTargets() {
    if (state.files.length === 0) return [];
    let common = null;
    for (const file of state.files) {
      const ext = getExt(file.name);
      const targets = state.formats[ext] || [];
      if (common === null) {
        common = new Set(targets);
      } else {
        common = new Set(targets.filter((t) => common.has(t)));
      }
    }
    return common ? Array.from(common) : [];
  }

  function renderFiles() {
    els.fileList.innerHTML = "";
    if (state.files.length === 0) {
      els.selectionSection.classList.add("hidden");
      els.targetSection.classList.add("hidden");
      return;
    }

    els.selectionSection.classList.remove("hidden");
    state.files.forEach((file, index) => {
      const ext = getExt(file.name) || "?";
      const li = document.createElement("li");
      li.className = "file-item";

      const meta = document.createElement("div");
      meta.className = "file-meta";

      const badge = document.createElement("span");
      badge.className = "ext-badge";
      badge.textContent = ext;

      const name = document.createElement("span");
      name.className = "file-name";
      name.textContent = file.name;
      name.title = file.name;

      const size = document.createElement("span");
      size.className = "file-size";
      size.textContent = formatBytes(file.size);

      meta.append(badge, name, size);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "remove-btn";
      removeBtn.setAttribute("aria-label", `Remover ${file.name}`);
      removeBtn.textContent = "×";
      removeBtn.disabled = state.busy;
      removeBtn.addEventListener("click", () => {
        state.files.splice(index, 1);
        clearResult();
        showInlineError("");
        renderAll();
      });

      li.append(meta, removeBtn);
      els.fileList.appendChild(li);
    });
  }

  function renderWarningForSelection() {
    if (!state.selectedTarget || state.files.length === 0) {
      els.limitNotice.classList.add("hidden");
      return;
    }
    const messages = [];
    const seen = new Set();
    for (const file of state.files) {
      const ext = getExt(file.name);
      const key = `${ext}->${state.selectedTarget}`;
      const msg = state.warnings[key];
      if (msg && !seen.has(msg)) {
        seen.add(msg);
        messages.push(msg);
      }
    }
    if (messages.length === 0) {
      els.limitNotice.classList.add("hidden");
      els.limitNotice.textContent = "";
      return;
    }
    els.limitNotice.textContent = messages.join(" ");
    els.limitNotice.classList.remove("hidden");
  }

  function renderTargets() {
    const targets = computeCommonTargets();
    els.targetChips.innerHTML = "";

    if (state.files.length === 0) {
      els.targetSection.classList.add("hidden");
      return;
    }

    els.targetSection.classList.remove("hidden");

    if (targets.length === 0) {
      state.selectedTarget = null;
      els.convertBtn.disabled = true;
      els.batchHint.classList.add("hidden");
      els.limitNotice.classList.add("hidden");
      showInlineError(
        "Os arquivos selecionados não compartilham um formato de destino em comum. Converta por tipo de arquivo."
      );
      return;
    }

    if (!state.selectedTarget || !targets.includes(state.selectedTarget)) {
      const firstExt = getExt(state.files[0].name);
      const pref = PREFERRED_TARGETS[firstExt];
      state.selectedTarget = pref && targets.includes(pref) ? pref : targets[0];
    }

    const allImages = state.files.every((f) => state.multiInputExts.has(getExt(f.name)));
    if (state.files.length > 1) {
      els.batchHint.classList.remove("hidden");
      if (allImages && state.selectedTarget === "pdf") {
        els.batchHint.textContent = `${state.files.length} imagens serão unidas em 1 PDF`;
      } else {
        els.batchHint.textContent = `${state.files.length} arquivos → download em ZIP`;
      }
    } else {
      els.batchHint.classList.add("hidden");
    }

    targets.forEach((fmt) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "chip" + (fmt === state.selectedTarget ? " active" : "");
      btn.setAttribute("role", "radio");
      btn.setAttribute("aria-checked", String(fmt === state.selectedTarget));
      btn.textContent = fmt.toUpperCase();
      btn.disabled = state.busy;
      btn.addEventListener("click", () => {
        state.selectedTarget = fmt;
        clearResult();
        renderTargets();
      });
      els.targetChips.appendChild(btn);
    });

    els.convertBtn.disabled = state.busy || !state.selectedTarget;
    renderWarningForSelection();
  }

  function renderHistory() {
    if (state.history.length === 0) {
      els.historySection.classList.add("hidden");
      return;
    }
    els.historySection.classList.remove("hidden");
    els.historyList.innerHTML = "";
    state.history.slice(0, 6).forEach((item) => {
      const li = document.createElement("li");
      li.className = "history-item";

      const span = document.createElement("span");
      span.className = "history-name";
      span.textContent = `${item.outputFilename} (${item.target.toUpperCase()})`;

      const link = document.createElement("a");
      link.className = "history-link";
      link.href = item.downloadUrl;
      link.setAttribute("download", item.outputFilename);
      link.textContent = "Baixar";

      li.append(span, link);
      els.historyList.appendChild(li);
    });
  }

  function renderAll() {
    renderFiles();
    renderTargets();
  }

  function addFiles(fileList) {
    if (state.busy) return;
    showInlineError("");
    clearResult();

    const rejected = [];
    for (const file of Array.from(fileList)) {
      const ext = getExt(file.name);
      if (!ext || !(ext in state.formats)) {
        rejected.push(file.name);
        continue;
      }
      const duplicate = state.files.some(
        (existing) => existing.name === file.name && existing.size === file.size
      );
      if (!duplicate) {
        state.files.push(file);
      }
    }

    if (rejected.length > 0) {
      showInlineError(
        `Formato não suportado ignorado: ${rejected.join(", ")}.`
      );
    }
    renderAll();
  }

  function setProgress(percent, stage) {
    const safePct = Math.max(0, Math.min(100, Number(percent) || 0));
    els.progressBar.style.width = `${safePct}%`;
    els.progressPercent.textContent = `${safePct}%`;
    els.progressStage.textContent = stage || "Processando...";
  }

  function showSuccess(job) {
    els.progressSection.classList.add("hidden");
    els.resultSection.classList.remove("hidden");
    els.resultSuccess.classList.remove("hidden");
    els.resultError.classList.add("hidden");

    els.resultFilename.textContent = job.output_filename || "arquivo_convertido";
    els.downloadLink.href = job.download_url;
    els.downloadLink.setAttribute("download", job.output_filename || "");

    if (Array.isArray(job.warnings) && job.warnings.length > 0) {
      els.resultWarnings.innerHTML = "";
      job.warnings.forEach((w) => {
        const li = document.createElement("li");
        li.textContent = w;
        els.resultWarnings.appendChild(li);
      });
      els.resultWarnings.classList.remove("hidden");
    } else {
      els.resultWarnings.classList.add("hidden");
    }

    state.history.unshift({
      outputFilename: job.output_filename,
      target: job.target_format,
      downloadUrl: job.download_url,
    });
    renderHistory();

    // Dispara download automático uma única vez
    const autoLink = document.createElement("a");
    autoLink.href = job.download_url;
    autoLink.download = job.output_filename || "";
    document.body.appendChild(autoLink);
    autoLink.click();
    autoLink.remove();
  }

  function showErrorResult(message) {
    els.progressSection.classList.add("hidden");
    els.resultSection.classList.remove("hidden");
    els.resultSuccess.classList.add("hidden");
    els.resultError.classList.remove("hidden");
    els.resultErrorMessage.textContent = message || "Ocorreu um erro durante a conversão.";
  }

  async function pollJob(jobId) {
    stopPolling();
    state.pollTimer = setInterval(async () => {
      try {
        const resp = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, {
          cache: "no-store",
        });
        if (!resp.ok) {
          throw new Error("Não foi possível consultar o progresso da conversão.");
        }
        const job = await resp.json();
        setProgress(job.progress, job.stage);

        if (job.status === "done") {
          stopPolling();
          state.busy = false;
          renderAll();
          showSuccess(job);
        } else if (job.status === "error") {
          stopPolling();
          state.busy = false;
          renderAll();
          showErrorResult(job.error);
        }
      } catch (err) {
        stopPolling();
        state.busy = false;
        renderAll();
        showErrorResult(err.message);
      }
    }, 250);
  }

  async function startConversion() {
    if (state.busy || state.files.length === 0 || !state.selectedTarget) return;

    showInlineError("");
    clearResult();
    state.busy = true;
    renderAll();

    els.progressSection.classList.remove("hidden");
    setProgress(5, "Enviando arquivos localmente...");

    const formData = new FormData();
    state.files.forEach((f) => formData.append("files", f, f.name));
    formData.append("target_format", state.selectedTarget);

    try {
      const resp = await fetch("/api/convert", {
        method: "POST",
        body: formData,
      });
      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(payload.detail || "Falha ao iniciar a conversão.");
      }
      setProgress(payload.progress || 5, payload.stage || "Processando...");
      await pollJob(payload.job_id);
    } catch (err) {
      state.busy = false;
      renderAll();
      showErrorResult(err.message);
    }
  }

  async function loadFormats() {
    try {
      const resp = await fetch("/api/formats", { cache: "no-store" });
      if (!resp.ok) {
        throw new Error("Falha ao carregar formatos suportados.");
      }
      const data = await resp.json();
      state.formats = data.formats || {};
      state.warnings = data.warnings || {};
      state.multiInputExts = new Set(data.multi_input_extensions || []);
    } catch (err) {
      showInlineError(err.message || "Erro ao conectar ao servidor local.");
    }
  }

  function bindEvents() {
    els.themeToggle.addEventListener("click", toggleTheme);

    els.dropzone.addEventListener("click", () => {
      if (!state.busy) els.fileInput.click();
    });
    els.dropzone.addEventListener("keydown", (event) => {
      if ((event.key === "Enter" || event.key === " ") && !state.busy) {
        event.preventDefault();
        els.fileInput.click();
      }
    });
    els.fileInput.addEventListener("change", (event) => {
      if (event.target.files && event.target.files.length > 0) {
        addFiles(event.target.files);
      }
      els.fileInput.value = "";
    });

    ["dragenter", "dragover"].forEach((evName) => {
      els.dropzone.addEventListener(evName, (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (!state.busy) els.dropzone.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((evName) => {
      els.dropzone.addEventListener(evName, (event) => {
        event.preventDefault();
        event.stopPropagation();
        els.dropzone.classList.remove("dragover");
      });
    });
    els.dropzone.addEventListener("drop", (event) => {
      if (event.dataTransfer && event.dataTransfer.files.length > 0) {
        addFiles(event.dataTransfer.files);
      }
    });

    els.clearFilesBtn.addEventListener("click", () => {
      if (state.busy) return;
      state.files = [];
      state.selectedTarget = null;
      clearResult();
      showInlineError("");
      renderAll();
    });

    els.convertBtn.addEventListener("click", startConversion);

    els.convertAnotherBtn.addEventListener("click", () => {
      state.files = [];
      state.selectedTarget = null;
      clearResult();
      showInlineError("");
      renderAll();
    });

    els.retryBtn.addEventListener("click", () => {
      clearResult();
      startConversion();
    });
  }

  initTheme();
  bindEvents();
  loadFormats();
})();
