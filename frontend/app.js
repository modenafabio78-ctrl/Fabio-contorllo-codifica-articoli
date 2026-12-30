(() => {
  "use strict";

  const appState = {
    overview: null,
    clusters: [],
    dictionary: null,
    portableStatus: null,
    selectedWizModelId: "qwen2.5-3b",
    wizPollTimer: null,
    analyzePollTimer: null,
    uniOffset: 0,
    uniTotalFiltered: 0,
    uniAbortController: null,
    uniSearchTimer: null,
    supOffset: 0,
    supTotalRows: 0,
    supPageSize: 100,
    supAbortController: null,
    supSearchTimer: null,
    reassocLoaded: false,
    reassocFilename: "",
    reassocOffset: 0,
    reassocPageSize: 100,
    reassocTotalFiltered: 0,
    reassocTotalRows: 0,
    reassocSearchTimer: null,
    exportInFlight: false,
    activeTab: "companies",
  };

  // =========================================================================
  // HELPERS
  // =========================================================================
  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  let toastTimer = null;
  function showToast(msg, type = "info") {
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast" + (type === "error" ? " toast-error" : type === "success" ? " toast-success" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 4200);
  }

  async function apiFetch(url, options = {}) {
    const resp = await fetch(url, options);
    if (!resp.ok) {
      let detail = `Errore HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (err.detail) detail = err.detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return resp.json();
  }

  function switchTab(tabName) {
    appState.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    if (tabName === "engine") {
      loadPortableAiStatus();
    } else if (tabName === "review") {
      loadClusters();
    } else if (tabName === "unified") {
      loadUnifiedTable();
    } else if (tabName === "dictionary" && !appState.dictionary) {
      loadDictionary();
    }
  }

  // =========================================================================
  // OVERVIEW, PERSISTENCE & KPI RENDERING
  // =========================================================================
  function formatSavedTimestamp(isoStr) {
    if (!isoStr) return "";
    try {
      const d = new Date(isoStr);
      if (Number.isNaN(d.getTime())) return isoStr;
      return d.toLocaleString("it-IT", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch (_) {
      return isoStr;
    }
  }

  function renderPersistenceInfo(info) {
    if (!info) return;
    const badge = $("sessionSaveBadge");
    const detail = $("sessionStatusDetail");
    const hasSaved = !!info.has_saved_file && !!info.saved_at;
    const fmtTime = formatSavedTimestamp(info.saved_at);

    if (badge) {
      if (hasSaved) {
        badge.classList.add("saved");
        badge.textContent = `💾 Salvato ${fmtTime}`;
        badge.title = `Sessione salvata automaticamente in: ${info.session_file} (${info.file_size_kb} KB)`;
      } else {
        badge.classList.remove("saved");
        badge.textContent = "💾 Auto-salvataggio attivo";
        badge.title = `Cartella dati persistente: ${info.data_dir}`;
      }
    }

    if (detail) {
      if (info.last_error) {
        detail.innerHTML = `<span style="color:var(--crimson);">${esc(info.last_error)}</span>`;
      } else if (hasSaved) {
        detail.innerHTML = `Ultimo salvataggio automatico: <strong>${esc(fmtTime)}</strong> (${info.file_size_kb} KB) • Cartella: <code>${esc(info.data_dir)}</code> — sopravvive a riavvii e nuovi aggiornamenti ZIP.`;
      } else {
        detail.innerHTML = `Nessuna sessione salvata al momento. Appena carichi un file o avvii un'analisi verrà salvata automaticamente in <code>${esc(info.data_dir)}</code>.`;
      }
    }
  }

  function applyLastConfigToForm(cfg) {
    if (!cfg) return;
    if (typeof cfg.enable_math_supplier === "boolean") $("cfgMathSupplier").checked = cfg.enable_math_supplier;
    if (typeof cfg.auto_approve_math === "boolean") $("cfgAutoApproveMath").checked = cfg.auto_approve_math;
    if (typeof cfg.enable_same_code_no_prefix === "boolean") $("cfgSameCodeNoPrefix").checked = cfg.enable_same_code_no_prefix;
    if (typeof cfg.enable_technical_matching === "boolean") $("cfgTechnicalMatch").checked = cfg.enable_technical_matching;
    if (typeof cfg.technical_threshold === "number") {
      $("cfgThreshold").value = String(Math.round(cfg.technical_threshold));
      $("lblThreshold").textContent = `${Math.round(cfg.technical_threshold)}%`;
    }
    if (cfg.supplier_code_mismatch_mode) {
      $("cfgSupplierMismatch").value = cfg.supplier_code_mismatch_mode;
    }
    if (typeof cfg.include_within_same_company === "boolean") {
      $("cfgWithinSameCompany").checked = cfg.include_within_same_company;
    }
    if (typeof cfg.run_local_ai === "boolean") {
      $("cfgRunAi").checked = cfg.run_local_ai;
    }
    const ai = cfg.local_ai || {};
    if (ai.provider) $("aiProvider").value = ai.provider;
    if (ai.base_url) $("aiBaseUrl").value = ai.base_url;
    if (ai.model) $("aiModel").value = ai.model;
    if (typeof ai.max_pairs === "number") $("aiMaxPairs").value = String(ai.max_pairs);
    if (typeof ai.strict_local_only === "boolean") $("aiStrictLocal").checked = ai.strict_local_only;
  }

  async function loadOverview(isStartup = false) {
    const data = await apiFetch("/api/overview");
    applyOverview(data);
    if (isStartup && data.last_config) {
      applyLastConfigToForm(data.last_config);
    }
    if (data.summary && data.summary.last_stats) {
      renderAiReportBanner(data.summary.last_stats);
    }
    if (data.companies.length > 0) {
      await loadCatalogPreview();
      if (isStartup && data.persistence && data.persistence.restored_on_startup) {
        const sum = data.summary || {};
        showToast(
          `Sessione precedente ripristinata automaticamente (${sum.companies_count || 0} aziende, ${sum.total_materials || 0} articoli, ${sum.clusters_total || 0} cluster).`,
          "success"
        );
      }
    }
  }

  function applyOverview(data) {
    appState.overview = data;
    const sum = data.summary || {};

    $("badgeCompanies").textContent = sum.companies_count || 0;
    $("badgeClusters").textContent = sum.clusters_total || 0;
    const approxUni = Math.max(0, (sum.total_materials || 0) - (sum.approved_duplicates_to_remove || 0) - (sum.pending_duplicates_candidates || 0));
    $("badgeUnified").textContent = approxUni;

    const hasData = (sum.total_materials || 0) > 0;
    $("kpiStrip").classList.toggle("hidden", !hasData);
    $("btnExportHeader").disabled = !hasData;
    $("btnSupplierListHeader").disabled = !hasData;
    if ($("btnReassociateSapHeader")) $("btnReassociateSapHeader").disabled = !hasData;
    if ($("btnSupplierListUnified")) $("btnSupplierListUnified").disabled = !hasData;
    if ($("btnReassociateSapUnified")) $("btnReassociateSapUnified").disabled = !hasData;
    $("btnExportSession").disabled = !hasData;
    $("btnGoToEngine").classList.toggle("hidden", !hasData);
    $("catalogPreviewCard").classList.toggle("hidden", !hasData);

    $("kpiCompanies").textContent = sum.companies_count || 0;
    $("kpiTotal").textContent = sum.total_materials || 0;
    $("kpiUnique").textContent = sum.unique_after_dedup || 0;
    $("kpiElim").textContent = sum.approved_duplicates_to_remove || 0;
    $("kpiPending").textContent = (sum.clusters_by_status && sum.clusters_by_status.pending_review) || 0;

    renderPersistenceInfo(data.persistence);
    renderPriorityList(data.priority_order || []);
    renderCompanies(data.companies || []);
    renderFacets(data.facets || {});
  }

  function renderPriorityList(order) {
    const container = $("priorityList");
    container.innerHTML = "";
    order.forEach((pref, idx) => {
      if (idx > 0) {
        const arrow = document.createElement("span");
        arrow.className = "prio-arrow";
        arrow.textContent = "→";
        container.appendChild(arrow);
      }
      const chip = document.createElement("div");
      chip.className = "prio-chip";
      chip.innerHTML = `
        <span class="prio-rank">#${idx + 1}</span>
        <span>${esc(pref)}</span>
        <button type="button" title="Aumenta priorità" ${idx === 0 ? "disabled" : ""} data-move="-1">◀</button>
        <button type="button" title="Diminuisci priorità" ${idx === order.length - 1 ? "disabled" : ""} data-move="1">▶</button>
        <button type="button" title="Rimuovi prefisso" data-del="1">✕</button>
      `;
      chip.querySelectorAll("button[data-move]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const delta = Number(btn.dataset.move);
          const next = [...order];
          const target = idx + delta;
          if (target < 0 || target >= next.length) return;
          [next[idx], next[target]] = [next[target], next[idx]];
          await savePriorityOrder(next);
        });
      });
      chip.querySelector("button[data-del]").addEventListener("click", async () => {
        if (order.length <= 1) {
          showToast("Mantieni almeno un prefisso nell'ordine di priorità.", "error");
          return;
        }
        const next = order.filter((_, i) => i !== idx);
        await savePriorityOrder(next);
      });
      container.appendChild(chip);
    });
  }

  async function savePriorityOrder(nextOrder) {
    try {
      const res = await apiFetch("/api/priority-order", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ priority_order: nextOrder }),
      });
      applyOverview(res.overview);
      showToast(`Priorità aggiornata: ${nextOrder.join(" → ")}`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function renderCompanies(companies) {
    const el = $("companiesContainer");
    if (!companies.length) {
      el.innerHTML = `
        <div class="empty-state">
          Nessuna azienda caricata. Carica le tue coppie di file Excel sopra oppure clicca
          <strong>"Carica Dataset Demo (A., 11, I, W)"</strong> per provare subito il software.
        </div>`;
      return;
    }

    el.innerHTML = `<div class="company-cards">${companies
      .map((c) => {
        const warns = (c.warnings || [])
          .map((w) => `<div class="warn-box">${esc(w)}</div>`)
          .join("");
        return `
          <div class="company-card">
            <div class="company-card-top">
              <div>
                <span class="prefix-badge">${esc(c.prefix || "N/D")}</span>
                <strong style="margin-left:6px;">${esc(c.name)}</strong>
              </div>
              <button type="button" class="btn btn-ghost-danger btn-xs" data-del-company="${esc(c.id)}">
                Rimuovi
              </button>
            </div>
            <div class="company-meta">
              <div><strong>Articoli:</strong> ${c.materials_count} • <strong>Record Info:</strong> ${c.info_records_count}</div>
              <div><strong>Anagrafica:</strong> ${esc(c.anagrafica_filename || "Non caricata")}</div>
              <div><strong>Record Info:</strong> ${esc(c.info_filename || "Non caricato")}</div>
            </div>
            ${warns}
          </div>`;
      })
      .join("")}</div>`;

    el.querySelectorAll("button[data-del-company]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const res = await apiFetch(`/api/companies/${btn.dataset.delCompany}`, { method: "DELETE" });
          applyOverview(res.overview);
          await loadCatalogPreview();
          showToast("Azienda rimossa dalla sessione.", "info");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
  }

  function renderFacets(facets) {
    const cats = facets.categories || [];
    const gms = facets.gruppi_merci || [];

    // 1. Summary pills in Tab 1
    const wrap = $("categoryFacets");
    if (!cats.length) {
      wrap.innerHTML = `<span class="muted">Carica almeno una coppia di file Excel per vedere la distribuzione per categoria.</span>`;
    } else {
      wrap.innerHTML = cats
        .map((c) => `<span class="facet-pill">${esc(c.label)} <strong>${c.count}</strong></span>`)
        .join("");
    }

    // 2. Preview filter dropdown
    const prevSel = $("catPreviewFilter");
    const prevVal = prevSel.value;
    prevSel.innerHTML = `<option value="">Tutte le categorie</option>` +
      cats.map((c) => `<option value="${esc(c.id)}">${esc(c.label)} (${c.count})</option>`).join("");
    prevSel.value = prevVal;

    // 3. Review filter dropdown
    const revSel = $("revFilterCategory");
    const revVal = revSel.value;
    revSel.innerHTML = `<option value="all">Tutte le categorie</option>` +
      cats.map((c) => `<option value="${esc(c.id)}">${esc(c.label)} (${c.count})</option>`).join("");
    revSel.value = revVal || "all";

    // 4. Engine category checkboxes
    const catBox = $("engineCategoryCheckboxes");
    catBox.innerHTML = cats.length
      ? cats
          .map(
            (c) => `
            <label class="chip-check">
              <input type="checkbox" name="filter_cat" value="${esc(c.id)}" />
              ${esc(c.label)} (${c.count})
            </label>`
          )
          .join("")
      : `<span class="muted">Carica i file nello Step 1 per vedere le categorie disponibili.</span>`;

    // 5. Engine Gruppo Merci checkboxes
    const gmBox = $("engineGmCheckboxes");
    gmBox.innerHTML = gms.length
      ? gms
          .map(
            (g) => `
            <label class="chip-check">
              <input type="checkbox" name="filter_gm" value="${esc(g.code)}" />
              ${esc(g.code)} (${g.count})
            </label>`
          )
          .join("")
      : `<span class="muted">Nessun gruppo merci rilevato.</span>`;
  }

  // =========================================================================
  // CATALOG PREVIEW TABLE
  // =========================================================================
  async function loadCatalogPreview() {
    const cat = $("catPreviewFilter").value;
    const q = $("catPreviewSearch").value.trim();
    const params = new URLSearchParams({ limit: "150" });
    if (cat) params.set("category_id", cat);
    if (q) params.set("q", q);

    const data = await apiFetch(`/api/materials?${params.toString()}`);
    const tbody = $("catalogTableBody");
    if (!data.items.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty-state">Nessun articolo trovato con i filtri selezionati.</td></tr>`;
      return;
    }

    tbody.innerHTML = data.items
      .map((m) => {
        const attr = m.attributes || {};
        const tags = [];
        (attr.standards || []).forEach((s) => tags.push(`<span class="attr-tag attr-tag-std">${esc(s)}</span>`));
        if (attr.dn_sizes && attr.dn_sizes.length) {
          tags.push(`<span class="attr-tag">${attr.dn_sizes.map((d) => "DN" + d).join("/")}</span>`);
        }
        if (attr.volumes_l && attr.volumes_l.length) {
          tags.push(`<span class="attr-tag">${attr.volumes_l.map((v) => v + " L").join("/")}</span>`);
        }
        if (attr.alloy) tags.push(`<span class="attr-tag">${esc(attr.alloy)}</span>`);
        if (attr.elastomer) tags.push(`<span class="attr-tag">${esc(attr.elastomer)}</span>`);
        if (attr.gender) tags.push(`<span class="attr-tag">${esc(attr.gender)}</span>`);

        const sups = (m.info_records || [])
          .map((r) => {
            const codeBit = r.codice_mat_fornitore_raw ? ` <code>${esc(r.codice_mat_fornitore_raw)}</code>` : "";
            return `<div>${esc(r.fornitore_code)} ${esc(r.fornitore_name)}${codeBit}</div>`;
          })
          .join("") || `<span class="muted">—</span>`;

        const orphanBadge = m.has_anagrafica ? "" : ` <span class="badge badge-pending">Solo Record Info</span>`;

        return `
          <tr>
            <td><span class="prefix-badge">${esc(m.prefix || "-")}</span><div class="help">${esc(m.company_name)}</div></td>
            <td><span class="mat-code">${esc(m.materiale)}</span>${orphanBadge}</td>
            <td><div class="mat-desc">${esc(m.descr_materiale)}</div></td>
            <td>
              <div style="font-weight:600;font-size:12px;">${esc(attr.category_label || "")}</div>
              <div class="attr-tags">${tags.join("")}</div>
            </td>
            <td>${esc(m.gruppo_merci || "—")}</td>
            <td class="supplier-list">${sups}</td>
          </tr>`;
      })
      .join("");
  }

  // =========================================================================
  // ANALYSIS & LOCAL AI
  // =========================================================================
  function collectLocalAiConfig() {
    return {
      enabled: $("cfgRunAi").checked,
      provider: $("aiProvider").value,
      base_url: $("aiBaseUrl").value.trim(),
      model: $("aiModel").value.trim() || "qwen2.5:7b",
      strict_local_only: $("aiStrictLocal").checked,
      temperature: 0.0,
      timeout_seconds: 90,
      max_pairs: Number($("aiMaxPairs").value) || 200,
    };
  }

  async function testLocalAi() {
    const box = $("aiTestResult");
    box.className = "ai-status-box";
    box.textContent = "Verifica connessione al server IA locale...";
    box.classList.remove("hidden");

    try {
      const res = await apiFetch("/api/ai/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: $("aiProvider").value,
          base_url: $("aiBaseUrl").value.trim(),
          model: $("aiModel").value.trim(),
          strict_local_only: $("aiStrictLocal").checked,
        }),
      });
      if (res.ok) {
        box.className = "ai-status-box ok";
        const models = res.models || [];
        const dl = $("aiModelsDatalist");
        dl.innerHTML = models.map((m) => `<option value="${esc(m)}"></option>`).join("");
        if (models.length && !models.includes($("aiModel").value.trim())) {
          $("aiModel").value = models[0];
        }
        box.innerHTML = `<strong>${esc(res.message)}</strong>${
          models.length ? `<div style="margin-top:4px;">Modelli trovati: ${models.map((m) => `<code>${esc(m)}</code>`).join(" ")}</div>` : ""
        }`;
      } else {
        box.className = "ai-status-box err";
        box.textContent = res.message;
      }
    } catch (err) {
      box.className = "ai-status-box err";
      box.textContent = err.message;
    }
  }

  function renderAiReportBanner(stats) {
    const banner = $("aiReportBanner");
    if (!banner) return;
    if (!stats || !stats.ai_requested) {
      banner.classList.add("hidden");
      return;
    }
    banner.classList.remove("hidden");
    const evalN = stats.ai_evaluated_pairs || 0;
    const confN = stats.ai_confirmed_pairs || 0;
    const rejN = stats.ai_rejected_pairs || 0;
    const grayN = stats.ai_discovered_gray_zone || 0;
    const errN = stats.ai_errors || 0;

    if (errN > 0 && evalN === 0) {
      banner.className = "ai-status-box err";
      banner.innerHTML = `<strong>IA Locale non eseguita (0 coppie valutate):</strong> ${esc(stats.ai_error_sample || "Server IA locale non raggiungibile.")}<div class="help" style="margin-top:4px;color:inherit;">Apri Step 2 → <strong>★ Wizard IA Locale Portable</strong> (Passo 3) e clicca <strong>▶ Accendi IA Portable</strong>, poi ripeti l'analisi.</div>`;
    } else if (errN > 0) {
      banner.className = "ai-status-box err";
      banner.innerHTML = `<strong>IA Locale parziale:</strong> ${evalN} coppie valutate (${confN} confermate, ${rejN} scartate), ma ${errN} errori: ${esc(stats.ai_error_sample || "")}`;
    } else if (evalN === 0) {
      banner.className = "ai-status-box ok";
      banner.innerHTML = `<strong>IA Locale connessa e attiva:</strong> nessuna coppia ambigua da valutare con l'IA (i doppioni trovati erano già certezze matematiche 100%, oppure prova ad abbassare leggermente la soglia tecnica).`;
    } else {
      banner.className = "ai-status-box ok";
      const grayBit = grayN > 0 ? ` (di cui <strong>${grayN} nuovi cloni scoperti</strong> nella zona grigia)` : "";
      banner.innerHTML = `<strong>IA Locale completata:</strong> <strong>${evalN}</strong> coppie valutate • <strong>${confN}</strong> confermate cloni${grayBit} • <strong>${rejN}</strong> falsi positivi scartati dall'IA.`;
    }
  }

  async function runAnalysis() {
    const btn = $("btnRunAnalysis");
    const statusTxt = $("analyzeStatusText");
    const progWrap = $("analyzeProgressWrap");
    const progMsg = $("analyzeProgressMsg");
    const progPct = $("analyzeProgressPct");
    const progFill = $("analyzeProgressFill");

    btn.disabled = true;
    btn.textContent = "Analisi in corso...";
    statusTxt.textContent = "Ricerca certezze matematiche e confronto tecnico descrizioni...";
    progWrap.classList.remove("hidden");
    progMsg.textContent = "Avvio analisi...";
    progPct.textContent = "5%";
    progFill.style.width = "5%";

    clearInterval(appState.analyzePollTimer);
    appState.analyzePollTimer = setInterval(async () => {
      try {
        const p = await apiFetch("/api/progress");
        if (p && p.message) {
          progMsg.textContent = p.message;
          const pct = Math.max(0, Math.min(100, Number(p.current) || 0));
          progPct.textContent = `${pct}%`;
          progFill.style.width = `${pct}%`;
        }
      } catch (_) {}
    }, 600);

    const selectedCats = Array.from(document.querySelectorAll('input[name="filter_cat"]:checked')).map((i) => i.value);
    const selectedGms = Array.from(document.querySelectorAll('input[name="filter_gm"]:checked')).map((i) => i.value);
    const localAi = collectLocalAiConfig();

    const payload = {
      priority_order: (appState.overview && appState.overview.priority_order) || ["A.", "11", "I", "W"],
      enable_math_supplier: $("cfgMathSupplier").checked,
      enable_same_code_no_prefix: $("cfgSameCodeNoPrefix").checked,
      enable_technical_matching: $("cfgTechnicalMatch").checked,
      technical_threshold: Number($("cfgThreshold").value) || 78,
      supplier_code_mismatch_mode: $("cfgSupplierMismatch").value || "block_same_supplier",
      auto_approve_math: $("cfgAutoApproveMath").checked,
      include_within_same_company: $("cfgWithinSameCompany").checked,
      include_orphan_info_records: true,
      filter_categories: selectedCats,
      filter_gruppo_merci: selectedGms,
      run_local_ai: localAi.enabled,
      local_ai: localAi,
    };

    try {
      const res = await apiFetch("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await loadOverview();
      renderAiReportBanner(res.stats);
      const aiNote = res.stats && res.stats.ai_requested
        ? (res.stats.ai_errors > 0 && res.stats.ai_evaluated_pairs === 0
            ? " • ATTENZIONE: IA Locale non raggiungibile!"
            : ` • IA Locale: ${res.stats.ai_evaluated_pairs} coppie valutate`)
        : "";
      statusTxt.textContent = `Analisi completata: ${res.clusters.length} cluster individuati su ${res.stats.analyzed_materials} articoli${aiNote}.`;
      showToast(
        res.stats && res.stats.ai_errors > 0 && res.stats.ai_evaluated_pairs === 0
          ? `Trovati ${res.clusters.length} cluster, ma IA Locale non raggiungibile (vedi avviso rosso).`
          : `Trovati ${res.clusters.length} cluster di doppioni${aiNote}!`,
        res.stats && res.stats.ai_errors > 0 && res.stats.ai_evaluated_pairs === 0 ? "error" : "success"
      );
      switchTab("review");
    } catch (err) {
      statusTxt.textContent = "Errore durante l'analisi.";
      showToast(err.message, "error");
    } finally {
      clearInterval(appState.analyzePollTimer);
      appState.analyzePollTimer = null;
      progWrap.classList.add("hidden");
      btn.disabled = false;
      btn.textContent = "Avvia Analisi Doppioni";
    }
  }

  // =========================================================================
  // CLUSTERS REVIEW
  // =========================================================================
  async function loadClusters() {
    const params = new URLSearchParams();
    const status = $("revFilterStatus").value;
    const level = $("revFilterLevel").value;
    const cat = $("revFilterCategory").value;
    const q = $("revSearch").value.trim();

    if (status && status !== "all") params.set("status", status);
    if (level && level !== "all") params.set("match_level", level);
    if (cat && cat !== "all") params.set("category_id", cat);
    if (q) params.set("q", q);

    const data = await apiFetch(`/api/clusters?${params.toString()}`);
    appState.clusters = data.clusters || [];
    if (data.summary && appState.overview) {
      appState.overview.summary = data.summary;
      applyOverview(appState.overview);
    }
    renderClusters(appState.clusters);
  }

  function renderClusters(clusters) {
    const el = $("clustersContainer");
    if (!clusters.length) {
      el.innerHTML = `
        <div class="card empty-state">
          Nessun cluster corrisponde ai filtri selezionati (oppure non hai ancora avviato l'analisi dallo Step 2).
        </div>`;
      return;
    }

    const levelBadgeMap = {
      math_certainty: `<span class="badge badge-math">Certezza Matematica 100%</span>`,
      ai_confirmed: `<span class="badge badge-ai">Confermato IA Locale</span>`,
      technical_high: `<span class="badge badge-tech-high">Match Tecnico Alto</span>`,
      technical_review: `<span class="badge badge-tech-rev">Match Tecnico da Verificare</span>`,
    };
    const statusBadgeMap = {
      auto_approved: `<span class="badge badge-approved">Auto-Approvato</span>`,
      approved: `<span class="badge badge-approved">Approvato</span>`,
      pending_review: `<span class="badge badge-pending">Da Verificare</span>`,
      rejected: `<span class="badge badge-rejected">Rifiutato (Non clone)</span>`,
    };

    el.innerHTML = clusters
      .map((cl) => {
        const allConflicts = [];
        (cl.pair_matches || []).forEach((pm) => {
          (pm.conflicts || []).forEach((cf) => {
            if (!allConflicts.includes(cf)) allConflicts.push(cf);
          });
        });

        const membersHtml = (cl.members || [])
          .map((m) => {
            const attr = m.attributes || {};
            const tags = [];
            (attr.standards || []).forEach((s) => tags.push(`<span class="attr-tag attr-tag-std">${esc(s)}</span>`));
            if (attr.dn_sizes && attr.dn_sizes.length) {
              tags.push(`<span class="attr-tag">${attr.dn_sizes.map((d) => "DN" + d).join("/")}</span>`);
            }
            if (attr.volumes_l && attr.volumes_l.length) {
              tags.push(`<span class="attr-tag">${attr.volumes_l.map((v) => v + " L").join("/")}</span>`);
            }
            if (attr.alloy) tags.push(`<span class="attr-tag">${esc(attr.alloy)}</span>`);
            if (attr.elastomer) tags.push(`<span class="attr-tag">${esc(attr.elastomer)}</span>`);
            if (attr.gender) tags.push(`<span class="attr-tag">${esc(attr.gender)}</span>`);

            const sups = (m.info_records || [])
              .map((r) => {
                const c = r.codice_mat_fornitore_raw ? ` <code>${esc(r.codice_mat_fornitore_raw)}</code>` : "";
                return `<div>${esc(r.fornitore_code)} ${esc(r.fornitore_name)}${c}</div>`;
              })
              .join("") || `<span class="muted">Nessun fornitore</span>`;

            const roleBadge = m.is_master
              ? `<span class="role-pill-master">MASTER MANTENUTO</span>`
              : `<span class="role-pill-clone">DA ELIMINARE</span>`;

            const actions = m.is_master
              ? `<span class="help">Priorità vincente</span>`
              : `<div class="btn-row">
                   <button type="button" class="btn btn-secondary btn-xs" data-set-master="${esc(cl.cluster_id)}" data-uid="${esc(m.uid)}">Imposta Master</button>
                   <button type="button" class="btn btn-ghost-danger btn-xs" data-remove-member="${esc(cl.cluster_id)}" data-uid="${esc(m.uid)}" title="Escludi questo articolo dal gruppo">Escludi</button>
                 </div>`;

            const priceTxt = m.prezzo !== null && m.prezzo !== undefined ? `${m.prezzo} ${m.divisa || ""}` : "—";

            return `
              <div class="member-row ${m.is_master ? "is-master" : "is-clone"}">
                <div>
                  ${roleBadge}
                  <div style="margin-top:5px;">
                    <span class="prefix-badge">${esc(m.prefix || "-")}</span>
                    <span class="help" style="margin-left:4px;">${esc(m.company_name)}</span>
                  </div>
                </div>
                <div>
                  <div class="mat-code">${esc(m.materiale)}</div>
                  <div class="help">GM: ${esc(m.gruppo_merci || "—")} • UM: ${esc(m.um_base || "—")} • Prezzo: ${esc(priceTxt)}</div>
                </div>
                <div>
                  <div class="mat-desc">${esc(m.descr_materiale)}</div>
                  <div class="attr-tags">${tags.join("")}</div>
                </div>
                <div class="supplier-list">${sups}</div>
                <div>${actions}</div>
              </div>`;
          })
          .join("");

        return `
          <article class="cluster-card status-${esc(cl.status)}">
            <div class="cluster-head">
              <div class="cluster-head-left">
                <span class="cluster-id">${esc(cl.cluster_id)}</span>
                ${levelBadgeMap[cl.match_level] || ""}
                <span class="badge badge-cat">${esc(cl.category_label)}</span>
                <span class="badge badge-cat">Confidenza: ${cl.confidence}%</span>
                ${statusBadgeMap[cl.status] || ""}
              </div>
              <div class="btn-row">
                <button type="button" class="btn btn-ai btn-sm" data-verify-ai="${esc(cl.cluster_id)}">
                  Chiedi a IA Locale
                </button>
                <button type="button" class="btn btn-success btn-sm" data-decide="${esc(cl.cluster_id)}" data-status="approved" ${cl.status === "approved" || cl.status === "auto_approved" ? "disabled" : ""}>
                  ✓ Approva
                </button>
                <button type="button" class="btn btn-secondary btn-sm" data-decide="${esc(cl.cluster_id)}" data-status="rejected" ${cl.status === "rejected" ? "disabled" : ""}>
                  ✕ Non sono doppioni
                </button>
              </div>
            </div>

            <div class="cluster-reason-bar">
              <div><strong>Motivo match:</strong> ${esc(cl.summary_reason)}</div>
              ${allConflicts.length ? `<div class="conflict-bar"><strong>Avvisi / Differenze da verificare:</strong> ${esc(allConflicts.join(" • "))}</div>` : ""}
              ${cl.ai_summary ? `<div class="ai-note-bar"><strong>Verdetto IA Locale:</strong> ${esc(cl.ai_summary)}</div>` : ""}
            </div>

            <div class="cluster-members">${membersHtml}</div>
          </article>`;
      })
      .join("");

    // Bind cluster action buttons
    el.querySelectorAll("button[data-decide]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await updateCluster(btn.dataset.decide, { status: btn.dataset.status });
      });
    });

    el.querySelectorAll("button[data-set-master]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await updateCluster(btn.dataset.setMaster, { master_uid: btn.dataset.uid });
        showToast("Codice Master aggiornato manualmente.", "success");
      });
    });

    el.querySelectorAll("button[data-remove-member]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await updateCluster(btn.dataset.removeMember, { remove_member_uid: btn.dataset.uid });
        showToast("Articolo escluso dal cluster.", "info");
      });
    });

    el.querySelectorAll("button[data-verify-ai]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const cid = btn.dataset.verifyAi;
        const origText = btn.textContent;
        btn.disabled = true;
        btn.textContent = "IA in analisi...";
        try {
          const aiCfg = collectLocalAiConfig();
          aiCfg.enabled = true;
          const res = await apiFetch(`/api/clusters/${cid}/verify-ai`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(aiCfg),
          });
          if (res.persistence) renderPersistenceInfo(res.persistence);
          showToast(`Cluster ${cid} analizzato dall'IA Locale.`, "success");
          await loadClusters();
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          btn.disabled = false;
          btn.textContent = origText;
        }
      });
    });
  }

  async function updateCluster(clusterId, body) {
    try {
      const res = await apiFetch(`/api/clusters/${clusterId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (res.persistence) renderPersistenceInfo(res.persistence);
      await loadClusters();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function runBulkDecision(action, minConf = 85) {
    try {
      const res = await apiFetch("/api/clusters/bulk-decision", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, min_confidence: minConf }),
      });
      if (res.persistence) renderPersistenceInfo(res.persistence);
      showToast(`Aggiornati ${res.changed} cluster.`, "success");
      await loadClusters();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // =========================================================================
  // STEP 4: UNIFIED TABLE (SEMAFORO VERDE/ARANCIO/ROSSO + CLONI A DESTRA)
  // =========================================================================
  function getUnifiedFilterParams(includePagination = true) {
    const params = new URLSearchParams();
    const tl = $("uniFilterTraffic").value;
    const pref = $("uniFilterPrefix").value;
    const cat = $("uniFilterCategory").value;
    const std = $("uniFilterStandard").value;
    const gm = $("uniFilterGm").value;
    const q = $("uniSearch").value.trim();

    if (tl && tl !== "all") params.set("traffic_light", tl);
    if (pref && pref !== "all") params.set("prefix", pref);
    if (cat && cat !== "all") params.set("category_id", cat);
    if (std && std !== "all") params.set("standard", std);
    if (gm && gm !== "all") params.set("gruppo_merci", gm);
    if (q) params.set("q", q);
    if (includePagination) {
      const lim = Number($("uniPageSize").value) || 200;
      params.set("limit", String(lim));
      params.set("offset", String(appState.uniOffset || 0));
    }
    return params;
  }

  function _syncSelectOptions(sel, defaultLabel, items) {
    const curVal = sel.value || "all";
    const sig = JSON.stringify(items);
    if (sel.dataset.optionsSig !== sig) {
      sel.innerHTML = `<option value="all">${esc(defaultLabel)}</option>` +
        items.map((it) => `<option value="${esc(it.value)}">${esc(it.label)}</option>`).join("");
      sel.dataset.optionsSig = sig;
    }
    if (curVal === "all" || items.some((it) => it.value === curVal)) {
      sel.value = curVal;
    } else {
      sel.value = "all";
    }
  }

  async function loadUnifiedTable(resetPage = false) {
    if (resetPage) appState.uniOffset = 0;

    if (appState.uniAbortController) {
      try {
        appState.uniAbortController.abort();
      } catch (_) {}
    }
    const ctrl = new AbortController();
    appState.uniAbortController = ctrl;

    const tl = $("uniFilterTraffic").value || "all";
    const params = getUnifiedFilterParams(true);

    try {
      const data = await apiFetch(`/api/unified-table?${params.toString()}`, { signal: ctrl.signal });
      if (appState.uniAbortController !== ctrl) return;

      $("unifiedPriorityLabel").textContent = (data.priority_order || []).join(" → ");
      $("badgeUnified").textContent = data.total_unfiltered || 0;

      // Show counts reflecting active non-traffic-light filters so pills react visibly to every filter!
      const fCounts = data.filtered_counts || {
        all: data.total_unfiltered || 0,
        green: (data.counts && data.counts.green) || 0,
        orange: (data.counts && data.counts.orange) || 0,
        red: (data.counts && data.counts.red) || 0,
      };
      $("tlCountAll").textContent = fCounts.all || 0;
      $("tlCountGreen").textContent = fCounts.green || 0;
      $("tlCountOrange").textContent = fCounts.orange || 0;
      $("tlCountRed").textContent = fCounts.red || 0;

      document.querySelectorAll(".traffic-pill").forEach((pill) => {
        pill.classList.toggle("active", pill.dataset.tl === tl);
      });

      // Safely sync dropdowns without clobbering active selection
      _syncSelectOptions(
        $("uniFilterPrefix"),
        "Prefisso: Tutti",
        (data.prefixes || []).map((p) => ({ value: p, label: p }))
      );
      _syncSelectOptions(
        $("uniFilterCategory"),
        "Categoria: Tutte",
        ((data.facets && data.facets.categories) || []).map((c) => ({ value: c.id, label: `${c.label} (${c.count})` }))
      );
      _syncSelectOptions(
        $("uniFilterGm"),
        "Gruppo Merci: Tutti",
        ((data.facets && data.facets.gruppi_merci) || []).map((g) => ({ value: g.code, label: `${g.code} (${g.count})` }))
      );

      // Update filtered counter & pagination bar
      const totalFilt = data.total_filtered || 0;
      const totalUnfilt = data.total_unfiltered || 0;
      const shown = (data.rows || []).length;
      const lim = data.limit || 200;
      const off = data.offset || 0;
      appState.uniTotalFiltered = totalFilt;

      const startIdx = totalFilt > 0 ? off + 1 : 0;
      const endIdx = off + shown;
      $("uniFilteredInfo").textContent =
        totalFilt === totalUnfilt
          ? `Visualizzati ${startIdx}–${endIdx} di ${totalFilt} articoli`
          : `Filtro attivo: visualizzati ${startIdx}–${endIdx} di ${totalFilt} articoli filtrati (su ${totalUnfilt} totali)`;

      const curPage = Math.floor(off / Math.max(1, lim)) + 1;
      const totalPages = Math.max(1, Math.ceil(totalFilt / Math.max(1, lim)));
      $("uniPageIndicator").textContent = `Pag. ${curPage} / ${totalPages}`;
      $("btnUniPrev").disabled = off <= 0;
      $("btnUniNext").disabled = !data.has_more;

      renderUnifiedTable(data.rows || [], data.max_clones || 0);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      showToast(`Errore caricamento Tabella Unificata: ${err.message}`, "error");
    }
  }

  function renderUnifiedTable(rows, maxClones) {
    const thead = $("unifiedTableHead");
    const tbody = $("unifiedTableBody");
    const cloneSlots = Math.max(1, maxClones);

    let cloneHeadHtml = "";
    for (let i = 1; i <= cloneSlots; i++) {
      cloneHeadHtml += `<th class="th-clone">Clone ${i} (Azienda • Codice • Descrizione • Stato)</th>`;
    }
    thead.innerHTML = `
      <tr>
        <th>Stato</th>
        <th>Priorità</th>
        <th>Azienda</th>
        <th>Codice Materiale</th>
        <th>Descrizione Articolo</th>
        <th>Categoria &amp; Specifiche</th>
        <th>Fornitore / Cod. Forn.</th>
        <th>Cloni</th>
        ${cloneHeadHtml}
      </tr>`;

    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="${8 + cloneSlots}" class="empty-state">Nessun articolo corrisponde ai filtri selezionati.</td></tr>`;
      return;
    }

    tbody.innerHTML = rows
      .map((r) => {
        const badgeCls = r.traffic_light === "green"
          ? "tl-badge-green"
          : r.traffic_light === "red"
          ? "tl-badge-red"
          : "tl-badge-orange";

        const specs = [r.standards, r.dn_sizes || r.volumes_l, r.alloy, r.elastomer, r.gruppo_merci ? `GM ${r.gruppo_merci}` : ""]
          .filter(Boolean)
          .map((s) => `<span class="attr-tag">${esc(s)}</span>`)
          .join("");

        let clonesCells = "";
        for (let i = 0; i < cloneSlots; i++) {
          const cl = r.clones && r.clones[i];
          if (!cl) {
            clonesCells += `<td class="clone-cell"><span class="muted">—</span></td>`;
          } else {
            const cCls = cl.status_color === "red" ? "clone-red" : "clone-orange";
            const cBadge = cl.status_color === "red" ? "tl-badge-red" : "tl-badge-orange";
            clonesCells += `
              <td class="clone-cell ${cCls}">
                <div class="clone-card-inline">
                  <div class="clone-card-head">
                    <span><span class="prefix-badge">${esc(cl.prefix || "-")}</span> <span class="mat-code">${esc(cl.materiale)}</span></span>
                    <span class="tl-badge ${cBadge}">${esc(cl.status_label)} (${cl.confidence}%)</span>
                  </div>
                  <div class="mat-desc">${esc(cl.descr_materiale)}</div>
                  <div class="help">${esc(cl.company_name)}${cl.codici_mat_fornitore ? ` • Cod.Forn: <code>${esc(cl.codici_mat_fornitore)}</code>` : ""}</div>
                  <div class="help">${esc(cl.reason)}</div>
                </div>
              </td>`;
          }
        }

        return `
          <tr class="row-${esc(r.traffic_light)}">
            <td class="base-cell"><span class="tl-badge ${badgeCls}">${esc(r.traffic_label)}</span></td>
            <td class="base-cell"><strong>${esc(r.priority_label)}</strong></td>
            <td class="base-cell">
              <span class="prefix-badge">${esc(r.prefix || "-")}</span>
              <div class="help">${esc(r.company_name)}</div>
            </td>
            <td class="base-cell">
              <div class="mat-code">${esc(r.materiale)}</div>
              <div class="help">${r.prezzo !== null && r.prezzo !== undefined ? `${r.prezzo} ${esc(r.divisa || "")}` : "—"}</div>
            </td>
            <td class="base-cell"><div class="mat-desc">${esc(r.descr_materiale)}</div></td>
            <td class="base-cell">
              <div style="font-weight:600;font-size:12px;">${esc(r.category_label)}</div>
              <div class="attr-tags">${specs}</div>
            </td>
            <td class="base-cell">
              <div class="supplier-list">${esc(r.fornitori || "—")}</div>
              ${r.codici_mat_fornitore ? `<code>${esc(r.codici_mat_fornitore)}</code>` : ""}
            </td>
            <td class="base-cell" style="text-align:center;font-weight:800;">${r.clones_total}</td>
            ${clonesCells}
          </tr>`;
      })
      .join("");
  }

  // =========================================================================
  // DICTIONARY EDITOR
  // =========================================================================
  async function loadDictionary() {
    appState.dictionary = await apiFetch("/api/dictionary");
    renderDictionaryTable();
  }

  function renderDictionaryTable() {
    if (!appState.dictionary) return;
    const q = $("dictSearch").value.trim().toLowerCase();
    const entries = Object.entries(appState.dictionary.abbreviations || {})
      .filter(([k, v]) => !q || k.toLowerCase().includes(q) || v.toLowerCase().includes(q))
      .sort((a, b) => a[0].localeCompare(b[0]));

    const tbody = $("dictTableBody");
    tbody.innerHTML = entries
      .map(
        ([k, v]) => `
        <tr>
          <td><code>${esc(k)}</code></td>
          <td>${esc(v)}</td>
          <td>
            <button type="button" class="btn btn-ghost-danger btn-xs" data-del-dict="${esc(k)}">Elimina</button>
          </td>
        </tr>`
      )
      .join("");

    tbody.querySelectorAll("button[data-del-dict]").forEach((btn) => {
      btn.addEventListener("click", () => {
        delete appState.dictionary.abbreviations[btn.dataset.delDict];
        renderDictionaryTable();
      });
    });
  }

  async function saveDictionary() {
    if (!appState.dictionary) return;
    try {
      await apiFetch("/api/dictionary", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(appState.dictionary),
      });
      showToast("Dizionario salvato e attributi ricalcolati!", "success");
      await loadOverview();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // =========================================================================
  // EXPORT EXCEL & FILE DOWNLOAD HELPER (FETCH + BLOB CON TIMER LIVE & LOCK)
  // =========================================================================
  async function downloadBinaryFile(url, defaultFilename, btn, loadingLabel) {
    if (appState.exportInFlight) {
      showToast("Esportazione già in corso, attendi il completamento...", "info");
      return;
    }
    appState.exportInFlight = true;

    const allExportBtns = [
      $("btnExportHeader"),
      $("btnExportUnified"),
      $("btnExportUnifiedFiltered"),
      $("btnExportSession"),
      $("btnExportSupplierCatalog"),
      $("btnExportReassociated"),
    ].filter(Boolean);
    const savedStates = allExportBtns.map((b) => ({
      el: b,
      text: b.textContent,
    }));

    allExportBtns.forEach((b) => {
      b.disabled = true;
    });

    const baseLbl = loadingLabel || "Generazione file...";
    const tStart = Date.now();
    if (btn) btn.textContent = `${baseLbl} (0s)`;
    const tickTimer = setInterval(() => {
      const secs = Math.max(1, Math.floor((Date.now() - tStart) / 1000));
      if (btn) btn.textContent = `${baseLbl} (${secs}s)`;
    }, 1000);

    const ctrl = new AbortController();
    const timeoutId = setTimeout(() => ctrl.abort(), 180000);

    showToast("Generazione file in corso, attendi qualche secondo...", "info");
    try {
      const resp = await fetch(url, { cache: "no-store", signal: ctrl.signal });
      if (!resp.ok) {
        let detail = `Errore HTTP ${resp.status}`;
        try {
          const err = await resp.json();
          if (err.detail) detail = err.detail;
        } catch (_) {}
        throw new Error(detail);
      }

      const blob = await resp.blob();
      if (!blob || blob.size === 0) {
        throw new Error("Il server ha restituito un file vuoto.");
      }

      let filename = defaultFilename;
      const cd = resp.headers.get("Content-Disposition") || "";
      const match = cd.match(/filename="?([^";]+)"?/i);
      if (match && match[1]) filename = match[1];

      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 10000);

      const sizeLabel = blob.size >= 1024 * 1024
        ? `${(blob.size / (1024 * 1024)).toFixed(2)} MB`
        : `${Math.max(1, Math.round(blob.size / 1024))} KB`;
      showToast(`File scaricato: ${filename} (${sizeLabel})`, "success");
    } catch (err) {
      const msg = err && err.name === "AbortError"
        ? "Tempo massimo superato (180s). Riprova o usa i filtri prima di esportare."
        : (err && err.message) || String(err);
      showToast(`Esportazione fallita: ${msg}`, "error");
    } finally {
      clearInterval(tickTimer);
      clearTimeout(timeoutId);
      appState.exportInFlight = false;
      const hasData = !!(appState.overview && appState.overview.summary && appState.overview.summary.total_materials > 0);
      savedStates.forEach(({ el, text }) => {
        el.textContent = text;
        if (el.id === "btnExportHeader" || el.id === "btnExportSession") {
          el.disabled = !hasData;
        } else if (el.id === "btnExportSupplierCatalog") {
          el.disabled = !hasData || appState.supTotalRows === 0;
        } else if (el.id === "btnExportReassociated") {
          el.disabled = !hasData || !appState.reassocLoaded || appState.reassocTotalRows === 0;
        } else {
          el.disabled = false;
        }
      });
    }
  }

  function triggerExportExcel(btn) {
    return downloadBinaryFile(
      "/api/export/excel",
      "Bonifica_Codifica_Articoli_SAP.xlsx",
      btn,
      "Generazione Excel..."
    );
  }

  function triggerExportExcelFiltered(btn) {
    const params = getUnifiedFilterParams(false);
    const qs = params.toString();
    const url = qs ? `/api/export/excel?${qs}` : "/api/export/excel";
    const fname = qs
      ? "Bonifica_Codifica_Articoli_SAP_Filtrata.xlsx"
      : "Bonifica_Codifica_Articoli_SAP.xlsx";
    return downloadBinaryFile(url, fname, btn, "Generazione Excel...");
  }

  // =========================================================================
  // PREPARAZIONE & EXPORT ELENCO FORNITORI (FORNITORE / COD. MAT. FORN. / DESCR.)
  // =========================================================================
  function getSupplierCatalogParams(includePagination = true) {
    const params = new URLSearchParams();
    const scope = $("supScope").value || "all";
    const comp = $("supFilterCompany").value || "all";
    const sup = $("supFilterSupplier").value || "all";
    const sortBy = $("supSortBy").value || "supplier";
    const q = $("supSearch").value.trim();
    const onlyCode = $("supOnlyWithCode").checked;
    const dedup = $("supDeduplicate").checked;

    params.set("scope", scope);
    params.set("only_with_supplier_code", onlyCode ? "true" : "false");
    params.set("deduplicate", dedup ? "true" : "false");
    params.set("sort_by", sortBy);
    if (comp && comp !== "all") params.set("company_id", comp);
    if (sup && sup !== "all") params.set("supplier", sup);
    if (q) params.set("q", q);
    if (includePagination) {
      params.set("limit", String(appState.supPageSize));
      params.set("offset", String(appState.supOffset || 0));
    }
    return params;
  }

  function switchSupplierModalMode(mode) {
    const targetMode = mode === "reassociate" ? "reassociate" : "export";
    document.querySelectorAll(".sup-mode-pill").forEach((pill) => {
      pill.classList.toggle("active", pill.dataset.supMode === targetMode);
    });
    $("supPanelExport").classList.toggle("active", targetMode === "export");
    $("supPanelReassociate").classList.toggle("active", targetMode === "reassociate");
    if (targetMode === "export") {
      loadSupplierCatalog(true);
    } else if (appState.reassocLoaded) {
      loadReassociatePreview(false);
    }
  }

  function openSupplierCatalogModal(initialMode = "export") {
    $("supplierCatalogModal").classList.remove("hidden");
    switchSupplierModalMode(initialMode);
  }

  function closeSupplierCatalogModal() {
    $("supplierCatalogModal").classList.add("hidden");
  }

  async function loadSupplierCatalog(resetPage = false) {
    if (resetPage) appState.supOffset = 0;

    if (appState.supAbortController) {
      try {
        appState.supAbortController.abort();
      } catch (_) {}
    }
    const ctrl = new AbortController();
    appState.supAbortController = ctrl;

    const params = getSupplierCatalogParams(true);
    try {
      const data = await apiFetch(`/api/supplier-catalog?${params.toString()}`, { signal: ctrl.signal });
      if (appState.supAbortController !== ctrl) return;

      appState.supTotalRows = data.total_rows || 0;
      $("supKpiTotal").textContent = data.total_rows || 0;
      $("supKpiSuppliers").textContent = data.unique_suppliers || 0;
      $("supKpiWithCode").textContent = data.with_supplier_code || 0;
      $("supKpiWithoutCode").textContent = data.without_supplier_code || 0;

      const dedupRem = data.duplicates_removed || 0;
      $("supDedupNote").textContent = dedupRem > 0
        ? `(${dedupRem} righe duplicate identiche rimosse)`
        : "";

      _syncSelectOptions(
        $("supFilterCompany"),
        "Azienda: Tutte",
        (data.companies || []).map((c) => ({
          value: c.id,
          label: `${c.prefix ? `[${c.prefix}] ` : ""}${c.name}`,
        }))
      );
      _syncSelectOptions(
        $("supFilterSupplier"),
        "Fornitore: Tutti",
        (data.suppliers || []).map((s) => ({
          value: s.name,
          label: `${s.name} (${s.count})`,
        }))
      );

      const total = data.total_rows || 0;
      const shown = (data.rows || []).length;
      const off = data.offset || 0;
      const lim = data.limit || appState.supPageSize;
      const startIdx = total > 0 ? off + 1 : 0;
      const endIdx = off + shown;
      $("supPreviewInfo").textContent = total > 0
        ? `Anteprima pronta: righe ${startIdx}–${endIdx} di ${total} (tutte le ${total} righe verranno esportate in Excel)`
        : "Nessuna riga trovata con i filtri selezionati.";

      const curPage = Math.floor(off / Math.max(1, lim)) + 1;
      const totalPages = Math.max(1, Math.ceil(total / Math.max(1, lim)));
      $("supPageIndicator").textContent = `Pag. ${curPage} / ${totalPages}`;
      $("btnSupPrev").disabled = off <= 0;
      $("btnSupNext").disabled = !data.has_more;

      const exportBtn = $("btnExportSupplierCatalog");
      if (exportBtn && !appState.exportInFlight) {
        exportBtn.disabled = total === 0;
      }

      renderSupplierCatalogRows(data.rows || []);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      showToast(`Errore preparazione elenco fornitori: ${err.message}`, "error");
    }
  }

  function renderSupplierCatalogRows(rows) {
    const tbody = $("supPreviewBody");
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="3" class="empty-state">Nessun record fornitore disponibile con i filtri selezionati. Verifica di aver caricato i file Record Info Acquisti (ME1M).</td></tr>`;
      return;
    }
    tbody.innerHTML = rows
      .map((r) => {
        const codeHtml = r.codice_materiale_fornitore
          ? `<code>${esc(r.codice_materiale_fornitore)}</code>`
          : `<span class="muted">—</span>`;
        return `
          <tr>
            <td><strong>${esc(r.nome_fornitore || "—")}</strong></td>
            <td>${codeHtml}</td>
            <td><div class="mat-desc">${esc(r.nostra_descrizione || "—")}</div></td>
          </tr>`;
      })
      .join("");
  }

  function triggerExportSupplierCatalog(btn) {
    const params = getSupplierCatalogParams(false);
    const qs = params.toString();
    const url = qs ? `/api/export/supplier-catalog?${qs}` : "/api/export/supplier-catalog";
    const isFiltered =
      ($("supFilterCompany").value && $("supFilterCompany").value !== "all") ||
      ($("supFilterSupplier").value && $("supFilterSupplier").value !== "all") ||
      !!$("supSearch").value.trim() ||
      $("supOnlyWithCode").checked;
    const fname = isFiltered
      ? "Elenco_Fornitori_Codici_Descrizioni_Filtrato.xlsx"
      : "Elenco_Fornitori_Codici_Descrizioni.xlsx";
    return downloadBinaryFile(url, fname, btn, "Esportazione Excel...");
  }

  // =========================================================================
  // RIASSOCIAZIONE CODICE MATERIALE SAP DA EXCEL ARRICCHITO (DAVANTI A COL. C)
  // =========================================================================
  function excelColLetter(colNum1Based) {
    let n = colNum1Based;
    let s = "";
    while (n > 0) {
      const rem = (n - 1) % 26;
      s = String.fromCharCode(65 + rem) + s;
      n = Math.floor((n - 1) / 26);
    }
    return s || "A";
  }

  function syncReassocDescColOptions(origHeaders, selectedCol) {
    const sel = $("reassocDescCol");
    if (!origHeaders || !origHeaders.length) return;
    sel.innerHTML = origHeaders
      .map((h, idx) => {
        const colNum = idx + 1;
        const letter = excelColLetter(colNum);
        const lbl = h ? `Colonna ${letter} — ${h}` : `Colonna ${letter}`;
        return `<option value="${colNum}">${esc(lbl)}</option>`;
      })
      .join("");
    const safeVal = Math.min(Math.max(1, Number(selectedCol) || 3), origHeaders.length);
    sel.value = String(safeVal);
  }

  async function uploadReassociateFile(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append("excel_file", file);
    fd.append("desc_col", String(Number($("reassocDescCol").value) || 3));
    fd.append("multi_mode", $("reassocMultiMode").value || "smart");
    fd.append("limit", String(appState.reassocPageSize));
    fd.append("offset", "0");

    $("reassocFooterInfo").textContent = `Analisi del file "${file.name}" e riassociazione Codici SAP in corso...`;
    $("reassocPreviewBody").innerHTML = `<tr><td colspan="5" class="empty-state">Analisi file e ricerca Codici Materiale SAP in corso...</td></tr>`;
    $("btnExportReassociated").disabled = true;

    try {
      const data = await apiFetch("/api/supplier-catalog/reassociate/upload", {
        method: "POST",
        body: fd,
      });
      appState.reassocLoaded = true;
      appState.reassocFilename = data.filename || file.name;
      appState.reassocOffset = 0;
      $("reassocStatusFilter").value = "all";
      $("reassocSearch").value = "";
      syncReassocDescColOptions(data.orig_headers, data.desc_col);
      renderReassociatePreview(data);
      const c = data.counts || {};
      showToast(
        `File analizzato: ${c.matched || 0} associati, ${c.multi || 0} multi-codice, ${c.unmatched || 0} non trovati (su ${c.total || 0} righe).`,
        (c.unmatched || 0) === 0 ? "success" : "info"
      );
    } catch (err) {
      appState.reassocLoaded = false;
      $("reassocFooterInfo").textContent = `Errore: ${err.message}`;
      $("reassocPreviewBody").innerHTML = `<tr><td colspan="5" class="empty-state">${esc(err.message)}</td></tr>`;
      showToast(err.message, "error");
    }
  }

  async function loadReassociatePreview(resetPage = false) {
    if (!appState.reassocLoaded) return;
    if (resetPage) appState.reassocOffset = 0;

    const params = new URLSearchParams({
      desc_col: String(Number($("reassocDescCol").value) || 3),
      multi_mode: $("reassocMultiMode").value || "smart",
      status_filter: $("reassocStatusFilter").value || "all",
      limit: String(appState.reassocPageSize),
      offset: String(appState.reassocOffset || 0),
    });
    const q = $("reassocSearch").value.trim();
    if (q) params.set("q", q);

    try {
      const data = await apiFetch(`/api/supplier-catalog/reassociate/preview?${params.toString()}`);
      syncReassocDescColOptions(data.orig_headers, data.desc_col);
      renderReassociatePreview(data);
    } catch (err) {
      showToast(`Errore aggiornamento anteprima: ${err.message}`, "error");
    }
  }

  function renderReassociatePreview(data) {
    const counts = data.counts || { total: 0, matched: 0, multi: 0, unmatched: 0 };
    appState.reassocTotalRows = counts.total || 0;
    appState.reassocTotalFiltered = data.total_filtered || 0;

    $("reassocKpiStrip").classList.remove("hidden");
    $("reassocFilterBar").classList.remove("hidden");
    $("reassocKpiTotal").textContent = counts.total || 0;
    $("reassocKpiMatched").textContent = counts.matched || 0;
    $("reassocKpiMulti").textContent = counts.multi || 0;
    $("reassocKpiUnmatched").textContent = counts.unmatched || 0;

    const totalFilt = data.total_filtered || 0;
    const shown = (data.rows || []).length;
    const off = data.offset || 0;
    const lim = data.limit || appState.reassocPageSize;
    const startIdx = totalFilt > 0 ? off + 1 : 0;
    const endIdx = off + shown;
    $("reassocPreviewInfo").textContent = totalFilt > 0
      ? `Visualizzate righe ${startIdx}–${endIdx} di ${totalFilt}`
      : "Nessuna riga corrisponde al filtro.";

    const curPage = Math.floor(off / Math.max(1, lim)) + 1;
    const totalPages = Math.max(1, Math.ceil(totalFilt / Math.max(1, lim)));
    $("reassocPageIndicator").textContent = `Pag. ${curPage} / ${totalPages}`;
    $("btnReassocPrev").disabled = off <= 0;
    $("btnReassocNext").disabled = !data.has_more;

    const insertIdx = Number(data.insert_idx ?? 2);
    const insColLetter = excelColLetter(insertIdx + 1);
    const descAfterLetter = excelColLetter(insertIdx + 2);
    $("reassocFooterInfo").innerHTML =
      `File pronto: <strong>${esc(data.filename || "")}</strong> — colonna <code>Codice Materiale SAP</code> inserita in <strong>Colonna ${esc(insColLetter)}</strong> (davanti alla descrizione spostata in Colonna ${esc(descAfterLetter)}).`;

    if (!appState.exportInFlight) {
      $("btnExportReassociated").disabled = (counts.total || 0) === 0;
    }

    const headers = data.output_headers || [];
    $("reassocPreviewHead").innerHTML = `<tr>${headers
      .map((h, idx) => {
        const letter = excelColLetter(idx + 1);
        const cls = idx === insertIdx ? ` class="th-sap-inserted"` : "";
        return `<th${cls}>${esc(letter)} — ${esc(h || `Colonna ${letter}`)}</th>`;
      })
      .join("")}</tr>`;

    const tbody = $("reassocPreviewBody");
    const rows = data.rows || [];
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="${Math.max(1, headers.length)}" class="empty-state">Nessuna riga corrisponde ai filtri selezionati.</td></tr>`;
      return;
    }

    tbody.innerHTML = rows
      .map((r) => {
        const cells = r.cells || [];
        return `<tr>${cells
          .map((val, idx) => {
            if (idx === insertIdx) {
              const cls =
                r.match_status === "matched"
                  ? "td-sap-matched"
                  : r.match_status === "multi"
                  ? "td-sap-multi"
                  : "td-sap-unmatched";
              const txt = val ? `<code>${esc(val)}</code>` : "<span>NON TROVATO</span>";
              return `<td class="${cls}">${txt}</td>`;
            }
            return `<td>${esc(val)}</td>`;
          })
          .join("")}</tr>`;
      })
      .join("");
  }

  function triggerExportReassociated(btn) {
    if (!appState.reassocLoaded) {
      showToast("Carica prima un file Excel verificato.", "error");
      return;
    }
    const params = new URLSearchParams({
      desc_col: String(Number($("reassocDescCol").value) || 3),
      multi_mode: $("reassocMultiMode").value || "smart",
    });
    const baseStem = (appState.reassocFilename || "Elenco_Fornitori").replace(/\.[^.]+$/, "");
    const fname = `${baseStem}_con_Codice_SAP.xlsx`;
    return downloadBinaryFile(
      `/api/export/supplier-catalog/reassociate?${params.toString()}`,
      fname,
      btn,
      "Generazione Excel SAP..."
    );
  }

  // =========================================================================
  // EVENT BINDINGS
  // =========================================================================
  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    $("btnGoToEngine").addEventListener("click", () => switchTab("engine"));
    $("btnGoToUnified").addEventListener("click", () => switchTab("unified"));
    $("btnExportHeader").addEventListener("click", (e) => triggerExportExcel(e.currentTarget));
    $("btnExportUnified").addEventListener("click", (e) => triggerExportExcel(e.currentTarget));
    $("btnExportUnifiedFiltered").addEventListener("click", (e) => triggerExportExcelFiltered(e.currentTarget));

    // Supplier catalog preparation & SAP re-association modal
    $("btnSupplierListHeader").addEventListener("click", () => openSupplierCatalogModal("export"));
    if ($("btnReassociateSapHeader")) {
      $("btnReassociateSapHeader").addEventListener("click", () => openSupplierCatalogModal("reassociate"));
    }
    if ($("btnSupplierListUnified")) {
      $("btnSupplierListUnified").addEventListener("click", () => openSupplierCatalogModal("export"));
    }
    if ($("btnReassociateSapUnified")) {
      $("btnReassociateSapUnified").addEventListener("click", () => openSupplierCatalogModal("reassociate"));
    }
    document.querySelectorAll(".sup-mode-pill").forEach((pill) => {
      pill.addEventListener("click", () => switchSupplierModalMode(pill.dataset.supMode));
    });
    $("btnCloseSupplierModal").addEventListener("click", closeSupplierCatalogModal);
    $("btnCloseSupplierModal2").addEventListener("click", closeSupplierCatalogModal);
    if ($("btnCloseSupplierModal3")) {
      $("btnCloseSupplierModal3").addEventListener("click", closeSupplierCatalogModal);
    }
    $("supplierCatalogModal").addEventListener("click", (e) => {
      if (e.target === $("supplierCatalogModal")) closeSupplierCatalogModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$("supplierCatalogModal").classList.contains("hidden")) {
        closeSupplierCatalogModal();
      }
    });
    $("supScope").addEventListener("change", () => loadSupplierCatalog(true));
    $("supFilterCompany").addEventListener("change", () => loadSupplierCatalog(true));
    $("supFilterSupplier").addEventListener("change", () => loadSupplierCatalog(true));
    $("supSortBy").addEventListener("change", () => loadSupplierCatalog(true));
    $("supOnlyWithCode").addEventListener("change", () => loadSupplierCatalog(true));
    $("supDeduplicate").addEventListener("change", () => loadSupplierCatalog(true));
    $("supSearch").addEventListener("input", () => {
      clearTimeout(appState.supSearchTimer);
      appState.supSearchTimer = setTimeout(() => loadSupplierCatalog(true), 220);
    });
    $("btnResetSupFilters").addEventListener("click", () => {
      $("supScope").value = "all";
      $("supFilterCompany").value = "all";
      $("supFilterSupplier").value = "all";
      $("supSortBy").value = "supplier";
      $("supSearch").value = "";
      $("supOnlyWithCode").checked = false;
      $("supDeduplicate").checked = false;
      loadSupplierCatalog(true);
    });
    $("btnSupPrev").addEventListener("click", () => {
      appState.supOffset = Math.max(0, appState.supOffset - appState.supPageSize);
      loadSupplierCatalog(false);
    });
    $("btnSupNext").addEventListener("click", () => {
      if (appState.supOffset + appState.supPageSize < appState.supTotalRows) {
        appState.supOffset += appState.supPageSize;
        loadSupplierCatalog(false);
      }
    });
    $("btnExportSupplierCatalog").addEventListener("click", (e) => triggerExportSupplierCatalog(e.currentTarget));

    // Re-associate SAP controls
    $("inpReassocFile").addEventListener("change", (e) => {
      const f = e.target.files && e.target.files[0];
      if (f) uploadReassociateFile(f);
    });
    $("reassocDescCol").addEventListener("change", () => loadReassociatePreview(true));
    $("reassocMultiMode").addEventListener("change", () => loadReassociatePreview(true));
    $("reassocStatusFilter").addEventListener("change", () => loadReassociatePreview(true));
    $("reassocSearch").addEventListener("input", () => {
      clearTimeout(appState.reassocSearchTimer);
      appState.reassocSearchTimer = setTimeout(() => loadReassociatePreview(true), 220);
    });
    $("btnReassocPrev").addEventListener("click", () => {
      appState.reassocOffset = Math.max(0, appState.reassocOffset - appState.reassocPageSize);
      loadReassociatePreview(false);
    });
    $("btnReassocNext").addEventListener("click", () => {
      if (appState.reassocOffset + appState.reassocPageSize < appState.reassocTotalFiltered) {
        appState.reassocOffset += appState.reassocPageSize;
        loadReassociatePreview(false);
      }
    });
    $("btnExportReassociated").addEventListener("click", (e) => triggerExportReassociated(e.currentTarget));

    // Unified table traffic-light pills, multi-filters & pagination
    document.querySelectorAll(".traffic-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        $("uniFilterTraffic").value = pill.dataset.tl;
        loadUnifiedTable(true);
      });
    });
    $("uniFilterTraffic").addEventListener("change", () => loadUnifiedTable(true));
    $("uniFilterPrefix").addEventListener("change", () => loadUnifiedTable(true));
    $("uniFilterCategory").addEventListener("change", () => loadUnifiedTable(true));
    $("uniFilterStandard").addEventListener("change", () => loadUnifiedTable(true));
    $("uniFilterGm").addEventListener("change", () => loadUnifiedTable(true));
    $("uniSearch").addEventListener("input", () => {
      clearTimeout(appState.uniSearchTimer);
      appState.uniSearchTimer = setTimeout(() => loadUnifiedTable(true), 220);
    });
    $("uniPageSize").addEventListener("change", () => loadUnifiedTable(true));
    $("btnUniPrev").addEventListener("click", () => {
      const lim = Number($("uniPageSize").value) || 200;
      appState.uniOffset = Math.max(0, appState.uniOffset - lim);
      loadUnifiedTable(false);
    });
    $("btnUniNext").addEventListener("click", () => {
      const lim = Number($("uniPageSize").value) || 200;
      if (appState.uniOffset + lim < appState.uniTotalFiltered) {
        appState.uniOffset += lim;
        loadUnifiedTable(false);
      }
    });
    $("btnResetUniFilters").addEventListener("click", () => {
      $("uniFilterTraffic").value = "all";
      $("uniFilterPrefix").value = "all";
      $("uniFilterCategory").value = "all";
      $("uniFilterStandard").value = "all";
      $("uniFilterGm").value = "all";
      $("uniSearch").value = "";
      loadUnifiedTable(true);
    });

    // Upload company pair
    $("uploadForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = $("inpCompanyName").value.trim();
      const prefix = $("inpCompanyPrefix").value.trim();
      const anagFile = $("inpAnagFile").files[0];
      const infoFile = $("inpInfoFile").files[0];

      if (!name) {
        showToast("Inserisci il nome dell'azienda.", "error");
        return;
      }
      if (!anagFile && !infoFile) {
        showToast("Seleziona almeno il file Anagrafica Materiali (o Record Info).", "error");
        return;
      }

      const fd = new FormData();
      fd.append("name", name);
      fd.append("prefix", prefix);
      fd.append("include_orphans", $("chkIncludeOrphans").checked ? "true" : "false");
      if (anagFile) fd.append("anagrafica_file", anagFile);
      if (infoFile) fd.append("info_file", infoFile);

      const btn = $("btnUpload");
      btn.disabled = true;
      btn.textContent = "Caricamento...";
      try {
        const res = await apiFetch("/api/companies", { method: "POST", body: fd });
        applyOverview(res.overview);
        await loadCatalogPreview();
        $("uploadForm").reset();
        $("chkIncludeOrphans").checked = true;
        showToast(`Azienda '${res.company.name}' caricata (${res.company.materials_count} articoli)!`, "success");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "+ Aggiungi Azienda";
      }
    });

    // Load Demo Dataset
    $("btnLoadDemo").addEventListener("click", async () => {
      const btn = $("btnLoadDemo");
      btn.disabled = true;
      btn.textContent = "Caricamento Demo...";
      try {
        const res = await apiFetch("/api/companies/load-demo", { method: "POST" });
        applyOverview(res.overview);
        await loadCatalogPreview();
        showToast("Dataset Demo caricato (4 aziende: A., 11, I, W — raccorderia Clamp, DIN, GAS)!", "success");
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Carica Dataset Demo (A., 11, I, W)";
      }
    });

    // Reset session
    $("btnResetAll").addEventListener("click", async () => {
      const res = await apiFetch("/api/reset", { method: "POST" });
      applyOverview(res.overview);
      $("catalogTableBody").innerHTML = "";
      $("clustersContainer").innerHTML = `<div class="card empty-state">Sessione svuotata.</div>`;
      showToast("Sessione svuotata.", "info");
    });

    // Add prefix
    $("btnAddPrefix").addEventListener("click", async () => {
      const val = $("inpNewPrefix").value.trim();
      if (!val) return;
      const cur = (appState.overview && appState.overview.priority_order) || [];
      if (cur.some((p) => p.toUpperCase() === val.toUpperCase())) {
        showToast("Prefisso già presente nell'elenco.", "error");
        return;
      }
      await savePriorityOrder([...cur, val]);
      $("inpNewPrefix").value = "";
    });

    // Catalog filters
    $("catPreviewFilter").addEventListener("change", loadCatalogPreview);
    $("catPreviewSearch").addEventListener("input", loadCatalogPreview);

    // Engine controls
    $("cfgThreshold").addEventListener("input", (e) => {
      $("lblThreshold").textContent = `${e.target.value}%`;
    });
    $("aiProvider").addEventListener("change", (e) => {
      if (e.target.value === "ollama" && $("aiBaseUrl").value.includes("1234")) {
        $("aiBaseUrl").value = "http://localhost:11434";
      } else if (e.target.value === "openai_compatible" && $("aiBaseUrl").value.includes("11434")) {
        $("aiBaseUrl").value = "http://localhost:1234/v1";
      }
    });
    $("btnTestAi").addEventListener("click", testLocalAi);
    $("btnRunAnalysis").addEventListener("click", runAnalysis);

    // Review filters & bulk actions
    $("revFilterStatus").addEventListener("change", loadClusters);
    $("revFilterLevel").addEventListener("change", loadClusters);
    $("revFilterCategory").addEventListener("change", loadClusters);
    $("revSearch").addEventListener("input", loadClusters);
    $("btnBulkHigh").addEventListener("click", () => runBulkDecision("approve_high_confidence", 85));
    $("btnBulkAi").addEventListener("click", () => runBulkDecision("approve_ai_confirmed", 0));

    // Dictionary controls
    $("dictSearch").addEventListener("input", renderDictionaryTable);
    $("btnAddDictEntry").addEventListener("click", () => {
      const k = $("dictNewKey").value.trim().toLowerCase();
      const v = $("dictNewVal").value.trim().toLowerCase();
      if (!k || !v) {
        showToast("Compila sia l'abbreviazione che il termine normalizzato.", "error");
        return;
      }
      appState.dictionary.abbreviations[k] = v;
      $("dictNewKey").value = "";
      $("dictNewVal").value = "";
      renderDictionaryTable();
      showToast(`Aggiunto '${k}' → '${v}'. Clicca 'Salva Dizionario' per confermare.`, "info");
    });
    $("btnSaveDict").addEventListener("click", saveDictionary);

    // Portable AI Wizard & Quick Controls
    $("btnOpenAiWizard").addEventListener("click", () => openAiWizard(1));
    $("btnOpenAiWizard2").addEventListener("click", () => openAiWizard(2));
    $("btnCloseAiWizard").addEventListener("click", closeAiWizard);
    $("aiWizardModal").addEventListener("click", (e) => {
      if (e.target === $("aiWizardModal")) closeAiWizard();
    });
    document.querySelectorAll(".wiz-step-pill").forEach((pill) => {
      pill.addEventListener("click", () => switchWizardStep(Number(pill.dataset.wizStep)));
    });
    $("btnWizNext1").addEventListener("click", () => switchWizardStep(2));
    $("btnWizBack2").addEventListener("click", () => switchWizardStep(1));
    $("btnWizNext2").addEventListener("click", () => switchWizardStep(3));
    $("btnWizBack3").addEventListener("click", () => switchWizardStep(2));
    $("btnWizFinish").addEventListener("click", () => {
      applyPortableConfigToForm();
      closeAiWizard();
      showToast("Configurazione IA Locale applicata!", "success");
    });

    $("btnWizStartDownload").addEventListener("click", startPortableDownload);
    $("btnWizCancelDownload").addEventListener("click", cancelPortableDownload);
    $("btnWizBrowseFile").addEventListener("click", browsePortableFile);
    $("btnWizImportFile").addEventListener("click", importPortableFile);
    $("btnWizOpenFolder").addEventListener("click", openPortableFolder);
    $("btnWizRescanFolder").addEventListener("click", async () => {
      const st = await loadPortableAiStatus();
      if (st) {
        const nMod = (st.local_models || []).length;
        showToast(
          `Rilevamento completato: motore ${st.engine_installed ? "PRONTO" : "mancante"}, ${nMod} modello/i .gguf trovati.`,
          st.engine_installed && nMod > 0 ? "success" : "info"
        );
      }
    });
    $("btnWizUseOllama").addEventListener("click", useDetectedOllama);
    $("btnWizStartServer").addEventListener("click", () => startPortableServer($("wizInstalledModelSelect").value));
    $("btnWizStopServer").addEventListener("click", stopPortableServer);
    $("btnQuickStartPortable").addEventListener("click", () => startPortableServer(""));
    $("btnQuickStopPortable").addEventListener("click", stopPortableServer);
    $("btnWizSelfTest").addEventListener("click", runPortableSelfTest);

    // Session Backup / Restore / Open Data Folder
    $("btnExportSession").addEventListener("click", (e) => {
      downloadBinaryFile(
        "/api/session/export",
        "Sessione_Controllo_Codifica.codifica.json.gz",
        e.currentTarget,
        "Esportazione..."
      );
    });
    $("btnImportSession").addEventListener("click", () => {
      $("inpImportSession").value = "";
      $("inpImportSession").click();
    });
    $("inpImportSession").addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      await importSessionBackup(file);
    });
    $("btnOpenDataFolder").addEventListener("click", openDataFolder);
  }

  async function importSessionBackup(file) {
    const btn = $("btnImportSession");
    btn.disabled = true;
    btn.textContent = "Ripristino...";
    try {
      const fd = new FormData();
      fd.append("session_file", file);
      const res = await apiFetch("/api/session/import", {
        method: "POST",
        body: fd,
      });
      applyOverview(res.overview);
      if (res.overview && res.overview.last_config) {
        applyLastConfigToForm(res.overview.last_config);
      }
      if (res.overview && res.overview.summary && res.overview.summary.last_stats) {
        renderAiReportBanner(res.overview.summary.last_stats);
      }
      if (res.overview && (res.overview.companies || []).length > 0) {
        await loadCatalogPreview();
      }
      const sum = (res.overview && res.overview.summary) || {};
      showToast(
        `Backup ripristinato: ${sum.companies_count || 0} aziende, ${sum.total_materials || 0} articoli, ${sum.clusters_total || 0} cluster!`,
        "success"
      );
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "📂 Ripristina Backup";
    }
  }

  async function openDataFolder() {
    try {
      const res = await apiFetch("/api/session/open-folder", { method: "POST" });
      showToast(`Cartella dati aperta: ${res.path}`, "info");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function browsePortableFile() {
    const kind = $("wizImportKind").value;
    const btn = $("btnWizBrowseFile");
    btn.disabled = true;
    btn.textContent = "Apertura...";
    try {
      const res = await apiFetch(`/api/portable-ai/pick-file?kind=${encodeURIComponent(kind)}`, { method: "POST" });
      if (res.path) {
        $("wizImportPath").value = res.path;
        showToast("File selezionato! Ora clicca 'Importa in ai_locale'.", "success");
      }
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "📂 Sfoglia...";
    }
  }

  async function openPortableFolder() {
    try {
      const res = await apiFetch("/api/portable-ai/open-folder?subfolder=root", { method: "POST" });
      showToast(`Cartella aperta: ${res.path}`, "info");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // =========================================================================
  // PORTABLE LOCAL AI WIZARD (100% PORTABLE, ZERO INSTALL)
  // =========================================================================
  async function loadPortableAiStatus() {
    try {
      const st = await apiFetch("/api/portable-ai/status");
      appState.portableStatus = st;
      if (!appState.selectedWizModelId && st.hardware && st.hardware.recommended_model_id) {
        appState.selectedWizModelId = st.hardware.recommended_model_id;
      }
      renderPortableStatus(st);
      if (st.download && st.download.running) {
        ensureDownloadPolling();
      } else {
        stopDownloadPolling();
      }
      return st;
    } catch (err) {
      $("portableSummaryText").textContent = "Stato IA Portable non disponibile.";
      return null;
    }
  }

  function renderPortableStatus(st) {
    if (!st) return;
    const srv = st.server || {};
    const models = st.local_models || [];
    const hasEngine = !!st.engine_installed;
    const hasModel = models.length > 0;
    const isRunning = srv.state === "running" || srv.healthy;

    // 1. Summary bar in Step 2
    const sumEl = $("portableSummaryText");
    if (isRunning) {
      sumEl.innerHTML = `<span class="tl-badge tl-badge-green">ACCESA</span> Modello <code>${esc(srv.active_model)}</code> attivo su <code>${esc(srv.base_url)}</code>`;
      $("aiProvider").value = "openai_compatible";
      $("aiBaseUrl").value = srv.base_url;
      if (srv.active_model) $("aiModel").value = srv.active_model;
    } else if (hasEngine && hasModel) {
      sumEl.innerHTML = `<span class="tl-badge tl-badge-orange">PRONTA (Spenta)</span> ${models.length} modello/i .gguf in <code>ai_locale/models</code>. Premi "Accendi IA Portable".`;
      if (models[0] && models[0].filename) {
        $("aiModel").value = models[0].filename;
      }
    } else if (hasEngine && !hasModel) {
      sumEl.innerHTML = `<span class="tl-badge tl-badge-green">Motore IA Già Pronto</span> Manca solo il modello <code>.gguf</code>: clicca <strong>"★ Wizard IA Locale Portable"</strong> per scaricarlo o selezionarlo da disco.`;
    } else if (st.ollama && st.ollama.detected) {
      sumEl.innerHTML = `<span class="tl-badge tl-badge-green">Ollama Rilevato</span> Ollama locale pronto su <code>localhost:11434</code> (${(st.ollama.models || []).length} modelli).`;
    } else {
      sumEl.innerHTML = `Non ancora configurata. Clicca <strong>"★ Wizard IA Locale Portable"</strong> per scaricare o importare il modello senza installare nulla.`;
    }

    $("btnQuickStartPortable").classList.toggle("hidden", !(hasEngine && hasModel && !isRunning));
    $("btnQuickStopPortable").classList.toggle("hidden", !isRunning);

    // 2. Wizard Step 1 — Hardware & Model Cards
    const hw = st.hardware || {};
    const gpuTxt = hw.gpu ? `${hw.gpu.name}${hw.gpu.vram_gb ? ` (${hw.gpu.vram_gb} GB VRAM)` : ""}` : "Solo CPU (nessuna GPU NVIDIA rilevata)";
    $("wizHardwareBox").innerHTML = `
      <div><strong>PC Rilevato:</strong> ${esc(hw.os || "-")} (${esc(hw.arch || "-")}) • <strong>RAM:</strong> ${hw.ram_gb || "?"} GB • <strong>CPU:</strong> ${hw.cpu_cores || "?"} core • <strong>GPU:</strong> ${esc(gpuTxt)}</div>
      <div style="margin-top:5px;"><strong>Consiglio automatico:</strong> ${esc(hw.recommendation_reason || "")}</div>`;
    $("wizModelsDir").textContent = st.models_dir || "ai_locale/models";

    const curated = st.curated_models || [];
    if (!curated.some((m) => m.id === appState.selectedWizModelId) && hw.recommended_model_id) {
      appState.selectedWizModelId = hw.recommended_model_id;
    }

    const cardsEl = $("wizModelCards");
    cardsEl.innerHTML = curated
      .map((m) => {
        const isSel = m.id === appState.selectedWizModelId;
        const isRec = m.id === hw.recommended_model_id;
        const isInstalled = models.some((lm) => lm.filename === m.filename);
        return `
          <div class="wiz-model-card ${isSel ? "selected" : ""}" data-wiz-model="${esc(m.id)}">
            ${isRec ? `<span class="rec-tag">Consigliato per il tuo PC</span>` : ""}
            ${isInstalled ? `<span class="badge badge-approved">Già in ai_locale</span>` : ""}
            <strong>${esc(m.name)}</strong>
            <div class="help">Dimensione: <strong>~${m.size_gb} GB</strong> • RAM min: ${m.min_ram_gb} GB</div>
            <div class="help">${esc(m.description)}</div>
          </div>`;
      })
      .join("");

    cardsEl.querySelectorAll(".wiz-model-card").forEach((card) => {
      card.addEventListener("click", () => {
        appState.selectedWizModelId = card.dataset.wizModel;
        renderPortableStatus(appState.portableStatus);
      });
    });

    // Update direct download link in Option B (Offline USB)
    const chosenCurated = curated.find((m) => m.id === appState.selectedWizModelId) || curated[1] || curated[0];
    if (chosenCurated) {
      const lnk = $("wizDirectModelLink");
      lnk.href = chosenCurated.url;
      lnk.textContent = chosenCurated.filename;
    }

    // 3. Wizard Step 2 — Engine Status Banner, Download Progress & Ollama
    const engBanner = $("wizEngineStatusBanner");
    if (engBanner) {
      engBanner.innerHTML = `
        <div>
          <strong>Motore IA (<code>llama-server</code>):</strong>
          ${hasEngine ? `<span class="tl-badge tl-badge-green">PRONTO ✓</span>` : `<span class="tl-badge tl-badge-orange">Da scaricare / importare</span>`}
          &nbsp;&nbsp;|&nbsp;&nbsp;
          <strong>Modelli <code>.gguf</code> presenti:</strong>
          ${hasModel ? `<span class="tl-badge tl-badge-green">${models.length} pronto/i ✓</span>` : `<span class="tl-badge tl-badge-orange">Nessuno (seleziona o scarica sotto)</span>`}
        </div>`;
    }
    const browseBtn = $("btnWizBrowseFile");
    if (browseBtn) {
      browseBtn.classList.toggle("hidden", !st.can_native_picker);
    }

    const dl = st.download || {};
    const showProg = dl.running || (dl.stage && dl.stage !== "idle");
    $("wizProgressWrap").classList.toggle("hidden", !showProg);
    $("btnWizCancelDownload").classList.toggle("hidden", !dl.running);
    $("btnWizStartDownload").disabled = !!dl.running;
    if (showProg) {
      $("wizProgressMsg").textContent = dl.message || "";
      $("wizProgressPct").textContent = `${dl.percent || 0}%`;
      $("wizProgressFill").style.width = `${Math.min(100, dl.percent || 0)}%`;
      $("wizProgressMb").textContent = dl.total_mb > 0
        ? `${dl.downloaded_mb} MB / ${dl.total_mb} MB`
        : `${dl.downloaded_mb || 0} MB`;
    }

    const ol = st.ollama || {};
    if (ol.detected) {
      $("wizOllamaStatus").textContent = `Ollama rilevato su localhost:11434 (${(ol.models || []).length} modelli: ${(ol.models || []).join(", ") || "nessuno"}).`;
      $("btnWizUseOllama").disabled = false;
    } else {
      $("wizOllamaStatus").textContent = "Ollama non rilevato su localhost:11434 (nessun problema: usa l'Opzione A o B 100% portable!).";
      $("btnWizUseOllama").disabled = true;
    }

    // 4. Wizard Step 3 — Installed Models & Server State
    const sel = $("wizInstalledModelSelect");
    const prevSel = sel.value;
    if (models.length) {
      sel.innerHTML = models.map((m) => `<option value="${esc(m.filename)}">${esc(m.filename)} (${m.size_gb} GB)</option>`).join("");
      if (prevSel && models.some((m) => m.filename === prevSel)) sel.value = prevSel;
    } else {
      sel.innerHTML = `<option value="">Nessun modello .gguf ancora presente</option>`;
    }

    const badgeBox = $("wizServerBadgeBox");
    if (isRunning) {
      badgeBox.innerHTML = `<span class="tl-badge tl-badge-green">ACCESO su 127.0.0.1:${srv.port}</span> <span class="help">${esc(srv.active_model)}</span>`;
    } else if (srv.state === "starting") {
      badgeBox.innerHTML = `<span class="tl-badge tl-badge-orange">AVVIO IN CORSO...</span>`;
    } else if (srv.state === "error") {
      badgeBox.innerHTML = `<span class="tl-badge tl-badge-red">ERRORE</span> <span class="help">${esc(srv.error || "")}</span>`;
    } else {
      badgeBox.innerHTML = `<span class="badge badge-rejected">Spento</span> ${hasEngine ? "Motore pronto" : "Motore da scaricare"}`;
    }
    $("btnWizStartServer").disabled = !hasEngine || !hasModel || isRunning;
    $("btnWizStopServer").disabled = !isRunning;
  }

  function openAiWizard(step = 1) {
    $("aiWizardModal").classList.remove("hidden");
    switchWizardStep(step);
    loadPortableAiStatus();
  }

  function closeAiWizard() {
    $("aiWizardModal").classList.add("hidden");
  }

  function switchWizardStep(stepNum) {
    document.querySelectorAll(".wiz-step-pill").forEach((p) => {
      p.classList.toggle("active", Number(p.dataset.wizStep) === stepNum);
    });
    [1, 2, 3].forEach((n) => {
      $(`wizPanel${n}`).classList.toggle("active", n === stepNum);
    });
  }

  function ensureDownloadPolling() {
    if (appState.wizPollTimer) return;
    appState.wizPollTimer = setInterval(() => {
      loadPortableAiStatus();
    }, 1000);
  }

  function stopDownloadPolling() {
    if (appState.wizPollTimer) {
      clearInterval(appState.wizPollTimer);
      appState.wizPollTimer = null;
    }
  }

  async function startPortableDownload() {
    try {
      await apiFetch("/api/portable-ai/setup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          model_id: appState.selectedWizModelId || "qwen2.5-3b",
          download_engine: true,
          download_model: true,
        }),
      });
      showToast("Download IA Locale Portable avviato...", "info");
      ensureDownloadPolling();
      await loadPortableAiStatus();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function cancelPortableDownload() {
    await apiFetch("/api/portable-ai/cancel-download", { method: "POST" });
    showToast("Richiesta di annullamento download inviata.", "info");
    await loadPortableAiStatus();
  }

  async function importPortableFile() {
    const pathVal = $("wizImportPath").value.trim();
    const kind = $("wizImportKind").value;
    if (!pathVal) {
      showToast("Inserisci il percorso completo del file sulla chiavetta o sul PC.", "error");
      return;
    }
    const btn = $("btnWizImportFile");
    btn.disabled = true;
    btn.textContent = "Importazione...";
    try {
      const res = await apiFetch("/api/portable-ai/import-local", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_path: pathVal, kind }),
      });
      appState.portableStatus = res.status;
      renderPortableStatus(res.status);
      $("wizImportPath").value = "";
      showToast(`File '${res.filename}' importato in ai_locale!`, "success");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Importa in ai_locale";
    }
  }

  function useDetectedOllama() {
    const ol = (appState.portableStatus && appState.portableStatus.ollama) || {};
    $("aiProvider").value = "ollama";
    $("aiBaseUrl").value = "http://localhost:11434";
    if (ol.models && ol.models.length) {
      $("aiModel").value = ol.models[0];
    }
    $("cfgRunAi").checked = true;
    closeAiWizard();
    showToast("Ollama locale collegato e attivato!", "success");
  }

  function applyPortableConfigToForm() {
    const st = appState.portableStatus;
    if (!st) return;
    if (st.server && (st.server.healthy || st.server.state === "running")) {
      $("aiProvider").value = "openai_compatible";
      $("aiBaseUrl").value = st.server.base_url;
      if (st.server.active_model) $("aiModel").value = st.server.active_model;
      $("cfgRunAi").checked = true;
    }
  }

  async function startPortableServer(modelFilename) {
    const btn1 = $("btnWizStartServer");
    const btn2 = $("btnQuickStartPortable");
    btn1.disabled = true;
    btn2.disabled = true;
    btn1.textContent = "Avvio modello in RAM (attendere)...";
    try {
      const res = await apiFetch("/api/portable-ai/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model_filename: modelFilename || "" }),
      });
      appState.portableStatus = res.status;
      renderPortableStatus(res.status);
      applyPortableConfigToForm();
      showToast("IA Locale Portable accesa e pronta su 127.0.0.1:1234!", "success");
    } catch (err) {
      showToast(err.message, "error");
      await loadPortableAiStatus();
    } finally {
      btn1.textContent = "▶ Accendi IA Portable (127.0.0.1:1234)";
      btn2.disabled = false;
    }
  }

  async function stopPortableServer() {
    try {
      const res = await apiFetch("/api/portable-ai/stop", { method: "POST" });
      appState.portableStatus = res.status;
      renderPortableStatus(res.status);
      showToast("IA Locale Portable spenta (RAM liberata).", "info");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function runPortableSelfTest() {
    const box = $("wizSelfTestResult");
    box.className = "ai-status-box mt-12";
    box.textContent = "Invio coppia di prova Clamp DN50 vs 2\" all'IA locale...";
    box.classList.remove("hidden");
    const btn = $("btnWizSelfTest");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/portable-ai/self-test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: $("aiProvider").value,
          base_url: $("aiBaseUrl").value.trim(),
          model: $("aiModel").value.trim(),
          strict_local_only: $("aiStrictLocal").checked,
        }),
      });
      const v = res.verdict || {};
      box.className = "ai-status-box ok mt-12";
      box.innerHTML = `
        <strong>Test superato in ${res.elapsed_seconds}s!</strong>
        <div style="margin-top:4px;">Confronto: <code>${esc(res.sample_a)}</code> ↔ <code>${esc(res.sample_b)}</code></div>
        <div style="margin-top:4px;">Verdetto IA: <strong>${v.is_duplicate ? "CLONE CONFERMATO" : "DIVERSI"} (${v.confidence}%)</strong> — ${esc(v.reason || "")}</div>`;
    } catch (err) {
      box.className = "ai-status-box err mt-12";
      box.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  }

  // Init
  bindEvents();
  loadOverview(true).catch((err) => showToast(err.message, "error"));
})();
