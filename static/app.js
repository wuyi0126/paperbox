/* 纸阅 PaperBox v2 — 沉浸式双语精读 + 速读高亮 + 划词翻译 + AI 伴读 */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  const state = {
    mode: "search",
    theme: localStorage.getItem("pb_theme") || "paper", // paper | sepia | sage | dark
    fontFace: localStorage.getItem("pb_face") || "sans", // sans | serif
    measure: Number(localStorage.getItem("pb_measure") || 680),
    readMode: localStorage.getItem("pb_rmode") || "quiet", // triage | quiet | bilingual | split | en | pdf
    skimOn: false,
    topicSkim: false,
    anchorsOn: localStorage.getItem("pb_anchors") !== "0",
    focusDim: false,
    splitRightMode: "zh",
    fontSize: Number(localStorage.getItem("pb_font_size") || 17),
    splitZoom: 100,
    currentPagesDoc: null,
    activeBlockId: "",
    jumpStack: [],
    tocOpen: false,
    drawerOpen: false,
    sidebarCollapsed: localStorage.getItem("pb_sidebar_collapsed") === "1",
    searchResults: [],
    library: [],
    folders: [],
    activeFolderId: "ALL", // ALL | NONE | fld_xxx
    libStatusFilter: "all",
    compareMode: false,
    compareIds: [],
    intelSubTab: "spec",
    askScope: "paper", // paper | library
    radarPapers: [],
    radarDay: "today",
    ftsHits: [],
    ftsQuery: "",
    lineageLoadedFor: "",
    lastCompareMatrix: null,
    currentPaper: null,
    currentDoc: null,
    aiBrief: null,
    aiConfig: null,
    chatHistory: [],
    translations: {}, // block_id -> zh html
    translatingSet: new Set(),
    pendingQueue: [],
    selectedText: "",
    selectedBlockId: "",
  };

  let observer = null;
  let flushTimer = null;

  async function api(url, opts = {}) {
    const res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opts });
    const data = await res.json();
    if (!res.ok && !data.error) throw new Error(`HTTP ${res.status}`);
    return data;
  }

  let toastTimer = null;
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2300);
  }

  async function copyText(text, label = "已复制") {
    if (!text) return toast("暂无可复制内容");
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    toast(`✓ ${label}`);
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function mdSimple(md) {
    return esc(md)
      .replace(/^###\s+(.+)$/gm, "<h4>$1</h4>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\n\n/g, "</p><p>")
      .replace(/\n/g, "<br/>");
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", state.theme);
    localStorage.setItem("pb_theme", state.theme);
    $$("#themeSwatches .swatch-btn").forEach((b) => b.classList.toggle("active", b.dataset.th === state.theme));
  }

  function applyTypography() {
    localStorage.setItem("pb_font_size", String(state.fontSize));
    localStorage.setItem("pb_face", state.fontFace);
    localStorage.setItem("pb_measure", String(state.measure));
    const szEl = $("#aaSizeVal");
    if (szEl) szEl.textContent = `${state.fontSize}px`;
    $$("#fontFaceRow .aa-pill").forEach((b) => b.classList.toggle("active", b.dataset.face === state.fontFace));
    $$("#measureRow .aa-pill").forEach((b) => b.classList.toggle("active", Number(b.dataset.mw) === state.measure));
    const art = $("#paperArticle");
    if (art) {
      art.style.setProperty("--read-font", `${state.fontSize}px`);
      art.style.setProperty("--read-measure", `${state.measure}px`);
      art.classList.toggle("face-serif", state.fontFace === "serif");
      art.classList.toggle("focus-dim", state.focusDim);
    }
    $$(".page-sync-para .sp-zh").forEach((el) => {
      el.style.fontSize = `${Math.max(13.5, state.fontSize - 1.5)}px`;
    });
  }

  // Enrich translated Chinese HTML with clickable Fig./Table peeks, Mini-ScholarPhi acronyms & Information Anchors (metrics + pivots)
  function enrichReadingHtml(zhHtml) {
    if (!zhHtml) return zhHtml;
    const parts = zhHtml.split(/(<[^>]+>)/g);
    const acronyms = (state.currentDoc && state.currentDoc.acronyms) || {};
    const abbrKeys = Object.keys(acronyms).filter((k) => k.length >= 2 && k.length <= 8);
    const abbrRx = abbrKeys.length ? new RegExp(`\\b(${abbrKeys.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})\\b`, "g") : null;
    const figRefRx = /((?:Fig\.|Figure|Table|Tab\.|图|表)\s*([A-Z]?\d+))/gi;
    const citeNumRx = /\[(\d{1,3}(?:\s*[,–-]\s*\d{1,3})*)\]/g;
    const refsMap = (state.currentDoc && state.currentDoc.references) || {};
    const numAnchorRx = /((?:\+|−|-)?\d+(?:\.\d+)?\s*(?:%|×|倍|pp|pts|ms|GB|GiB|MB|TFLOPs|K\b|M\b|B\b))/g;
    const pivotRx = /(然而|但是|不同于|相比之下|尽管如此|尽管|关键在于|核心在于|值得注意的是|相反|\bHowever\b|\bUnlike\b|\bWhereas\b|\bIn contrast\b|\bDespite\b)/g;

    for (let i = 0; i < parts.length; i += 2) {
      let seg = parts[i];
      if (!seg) continue;
      seg = seg.replace(figRefRx, (full, _whole, num) => {
        const isTab = /table|tab\.|表/i.test(full);
        return `<span class="inline-fig-ref" data-fkind="${isTab ? "tab" : "fig"}" data-fnum="${num}">${full}</span>`;
      });
      if (Object.keys(refsMap).length) {
        seg = seg.replace(citeNumRx, (full, nums) => {
          const first = nums.split(/[,–-]/)[0].trim();
          if (!refsMap[first]) return full;
          return `<span class="inline-cite-ref" data-cnum="${esc(first)}" title="点击预览参考文献 [${esc(first)}]">${full}</span>`;
        });
      }
      if (abbrRx) {
        seg = seg.replace(abbrRx, (m) => {
          const info = acronyms[m];
          if (!info) return m;
          return `<abbr class="term-abbr" data-abbr="${esc(m)}" data-def="${esc(info.def)}" data-src="${esc(info.block_id || "")}" title="${esc(m + ": " + info.def)}">${m}</abbr>`;
        });
      }
      seg = seg.replace(numAnchorRx, `<span class="anchor-num">$1</span>`);
      seg = seg.replace(pivotRx, `<span class="anchor-pivot">$1</span>`);
      parts[i] = seg;
    }
    let enriched = parts.join("");

    // Topic-Sentence Satisficing Mode (首句速览): collapse middle sentences for paragraphs with >= 3 sentences!
    if (state.topicSkim) {
      const plain = zhHtml.replace(/<[^>]+>/g, "");
      const sents = plain.split(/(?<=[。！？.!?])\s*/).filter((x) => x.trim().length >= 8);
      if (sents.length >= 3) {
        const splitIdx = enriched.search(/[。！？]|(?:\.\s)/);
        if (splitIdx > 16 && splitIdx < enriched.length - 20) {
          const firstPart = enriched.slice(0, splitIdx + 1);
          const restPart = enriched.slice(splitIdx + 1);
          return `${firstPart}<button type="button" class="topic-more-pill" title="点击展开其余句子 (Space)">… 展开其余 ${sents.length - 1} 句</button><span class="topic-rest">${restPart}</span>`;
        }
      }
    }
    return enriched;
  }

  function findFigureByRef(kind, num) {
    const figs = (state.currentDoc && state.currentDoc.figures) || [];
    const rx = kind === "tab"
      ? new RegExp(`^(?:Table|Tab\\.|表)\\s*${num}\\b`, "i")
      : new RegExp(`^(?:Fig\\.|Figure|图)\\s*${num}\\b`, "i");
    return figs.find((f) => rx.test(f.caption || "") || (f.img_url || "").includes(`_${kind}${num}_`));
  }

  function pushJumpReturn() {
    const sc = $("#splitUnifiedScroll") || $("#readerStage");
    if (!sc) return;
    state.jumpStack.push(sc.scrollTop);
    $("#returnJumpBtn").classList.remove("hidden");
  }

  function popJumpReturn() {
    const sc = $("#splitUnifiedScroll") || $("#readerStage");
    if (!sc || !state.jumpStack.length) return;
    const pos = state.jumpStack.pop();
    sc.scrollTo({ top: pos, behavior: "smooth" });
    if (!state.jumpStack.length) $("#returnJumpBtn").classList.add("hidden");
    toast("已返回刚才阅读位置");
  }

  function setActiveBlock(bid, scrollToGolden = false) {
    state.activeBlockId = bid;
    $$(".doc-block.active-spot", $("#readerStage")).forEach((el) => el.classList.remove("active-spot"));
    const el = $(`#blk-${bid}`);
    if (!el) return;
    el.classList.add("active-spot");
    if (scrollToGolden) {
      const sc = $("#readerStage");
      const targetTop = Math.max(0, el.offsetTop - sc.clientHeight * 0.32);
      sc.scrollTo({ top: targetTop, behavior: "smooth" });
    }
  }

  function applySidebar() {
    $("#leftSidebar").classList.toggle("collapsed", state.sidebarCollapsed);
    const btn = $("#topCollapseBtn");
    if (btn) {
      btn.textContent = state.sidebarCollapsed ? "⇥" : "⇤";
      btn.title = state.sidebarCollapsed ? "展开左侧列表 (⌘B / [)" : "收起左侧列表 (⌘B / [)";
      btn.classList.toggle("active-btn", state.sidebarCollapsed);
    }
    localStorage.setItem("pb_sidebar_collapsed", state.sidebarCollapsed ? "1" : "0");
  }

  function toggleSidebar(forceState) {
    state.sidebarCollapsed = typeof forceState === "boolean" ? forceState : !state.sidebarCollapsed;
    applySidebar();
  }

  function switchMode(mode) {
    state.mode = mode;
    if (state.sidebarCollapsed) toggleSidebar(false);
    $$(".mode-tab").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
    $("#searchFilters").classList.toggle("hidden", mode !== "search");
    $("#libFilters").classList.toggle("hidden", mode !== "library");
    if (mode === "library") loadLibrary();
    else renderList();
  }

  async function loadConfig() {
    const cfg = await api("/api/config");
    state.aiConfig = cfg;
    $("#aiDot").classList.toggle("on", !!cfg.has_key);
    $("#aiBtnLabel").textContent = cfg.has_key ? `AI · ${cfg.provider}` : "AI";
  }

  async function loadLibrary() {
    const data = await api("/api/library");
    state.library = data.papers || [];
    state.folders = data.folders || [];
    $("#libCount").textContent = String(state.library.length);
    renderFoldersStrip();
    syncReaderFolderSelect();
    if (state.mode === "library") renderList();
  }

  function renderFoldersStrip() {
    const el = $("#folderStrip");
    if (!el) return;
    const countOf = (fid) => {
      if (fid === "ALL") return state.library.length;
      if (fid === "NONE") return state.library.filter((p) => !p.folder_id).length;
      return state.library.filter((p) => p.folder_id === fid).length;
    };
    const pills = [
      `<button class="folder-pill ${state.activeFolderId === "ALL" ? "active" : ""}" data-fid="ALL">全部 (${countOf("ALL")})</button>`,
      `<button class="folder-pill ${state.activeFolderId === "NONE" ? "active" : ""}" data-fid="NONE">未分类 (${countOf("NONE")})</button>`,
      ...state.folders.map(
        (f) => `
        <span class="folder-pill ${state.activeFolderId === f.id ? "active" : ""}" data-fid="${esc(f.id)}" title="点击筛选，双击重命名">
          <span class="f-name">📁 ${esc(f.name)} (${countOf(f.id)})</span>
          <span class="f-del" data-del="${esc(f.id)}" title="删除文件夹（论文保留在未分类）">×</span>
        </span>`
      ),
      `<button class="folder-pill add-btn" id="newFolderBtn">+ 新建分类</button>`,
    ];
    el.innerHTML = pills.join("");

    $$(".folder-pill[data-fid]", el).forEach((p) => {
      p.addEventListener("click", (e) => {
        if (e.target.closest(".f-del")) return;
        state.activeFolderId = p.dataset.fid;
        renderFoldersStrip();
        renderList();
      });
      p.addEventListener("dblclick", async () => {
        const fid = p.dataset.fid;
        if (fid === "ALL" || fid === "NONE") return;
        const cur = state.folders.find((x) => x.id === fid);
        const nextName = prompt("重命名文件夹：", cur ? cur.name : "");
        if (!nextName || !nextName.trim()) return;
        await api("/api/folders/rename", { method: "POST", body: JSON.stringify({ id: fid, name: nextName.trim() }) });
        await loadLibrary();
        toast("已重命名文件夹");
      });
    });

    $$(".f-del", el).forEach((d) =>
      d.addEventListener("click", async (e) => {
        e.stopPropagation();
        const fid = d.dataset.del;
        const cur = state.folders.find((x) => x.id === fid);
        if (!confirm(`删除文件夹「${cur ? cur.name : ""}」？（里面的论文会安全保留在「未分类」）`)) return;
        await api("/api/folders/delete", { method: "POST", body: JSON.stringify({ id: fid }) });
        if (state.activeFolderId === fid) state.activeFolderId = "ALL";
        await loadLibrary();
        toast("已删除文件夹");
      })
    );

    const addBtn = $("#newFolderBtn");
    if (addBtn) {
      addBtn.addEventListener("click", async () => {
        const name = prompt("新建分类文件夹名称（如：分布式训练、Agent、精读）：");
        if (!name || !name.trim()) return;
        const res = await api("/api/folders/create", { method: "POST", body: JSON.stringify({ name: name.trim() }) });
        if (res.ok && res.folder) {
          state.activeFolderId = res.folder.id;
          await loadLibrary();
          toast(`✓ 已新建分类「${res.folder.name}」`);
        }
      });
    }
  }

  function syncReaderFolderSelect() {
    const sel = $("#readerFolderSelect");
    if (!sel) return;
    const curFid = (state.currentPaper && state.currentPaper.folder_id) || "";
    sel.innerHTML =
      `<option value="">未分类</option>` +
      state.folders.map((f) => `<option value="${esc(f.id)}" ${f.id === curFid ? "selected" : ""}>${esc(f.name)}</option>`).join("");
  }

  async function downloadPaperPdf(paper) {
    if (!paper) return;
    toast("正在下载 PDF 到本地...");
    const targetFolder = state.activeFolderId !== "ALL" && state.activeFolderId !== "NONE" ? state.activeFolderId : paper.folder_id || "";
    const payloadPaper = { ...paper, folder_id: targetFolder };
    const res = await api("/api/pdf/fetch", { method: "POST", body: JSON.stringify({ paper: payloadPaper }) });
    if (!res.ok || !res.paper) {
      return toast(res.error || "该论文暂无可下载的公开 PDF");
    }
    await loadLibrary();
    if (state.mode === "search") {
      const hit = state.searchResults.find((x) => x.id === res.paper.id);
      if (hit) {
        hit.in_library = true;
        hit.local_pdf = true;
      }
      renderList();
    }
    // Trigger browser download to local macOS Downloads folder!
    const a = document.createElement("a");
    a.href = `/api/pdf/${encodeURIComponent(res.paper.id)}?download=1`;
    a.download = "";
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast("✓ PDF 已下载到本地，并同步缓存在书架");
  }

  // ==================== 搜论文 ====================
  async function runSearch(queryOverride) {
    const q = (queryOverride !== undefined ? queryOverride : $("#searchInput").value).trim();
    if (!q) return;
    $("#searchInput").value = q;
    if (state.mode !== "search") switchMode("search");

    const params = new URLSearchParams({
      q,
      source: $("#filterSource").value,
      sort: $("#filterSort").value,
    });
    if ($("#filterYears").value) params.set("years", $("#filterYears").value);

    $("#paperList").innerHTML = `<div class="starter-box"><p class="starter-title">正在检索论文...</p><p class="starter-desc">正在查询 arXiv 与 OpenAlex...</p></div>`;
    try {
      const data = await api(`/api/search?${params.toString()}`);
      state.searchResults = data.results || [];
      if (data.errors && data.errors.length && !state.searchResults.length) {
        $("#paperList").innerHTML = `<div class="starter-box"><p class="starter-title">暂时连不上学术库</p><p class="starter-desc">${esc(data.errors.join("；"))}</p></div>`;
        return;
      }
      renderList();
    } catch (e) {
      $("#paperList").innerHTML = `<div class="starter-box"><p class="starter-title">检索失败</p><p class="starter-desc">${esc(e.message)}</p></div>`;
    }
  }

  function renderList() {
    const listEl = $("#paperList");
    let items = [];
    let prefixHtml = "";

    if (state.mode === "search") {
      items = state.searchResults;
      if (!items.length) {
        if (state.radarPapers.length) {
          items = state.radarPapers;
          prefixHtml = `
            <div class="radar-head">
              <span class="radar-title">🔥 每日 AI 论文雷达 (HF Daily)</span>
              <div class="radar-tabs">
                <button class="radar-tab ${state.radarDay === "today" ? "active" : ""}" data-rday="today">今日</button>
                <button class="radar-tab ${state.radarDay === "yesterday" ? "active" : ""}" data-rday="yesterday">昨日</button>
              </div>
            </div>`;
        } else {
          return;
        }
      }
    } else {
      const q = ($("#libSearchInput").value || "").toLowerCase().trim();
      if (q && state.ftsHits.length && state.ftsQuery === q) {
        prefixHtml = `
          <div class="fts-box">
            <div class="fts-head">
              <span>⚡ 全书架全文命中（${state.ftsHits.length} 处）</span>
              <span class="hint-line">点击直跳原文段落</span>
            </div>
            ${state.ftsHits
              .slice(0, 8)
              .map(
                (h) => `
              <div class="fts-hit" data-pid="${esc(h.paper_id)}" data-bid="${esc(h.block_id)}">
                <div class="fts-hit-title">${esc(h.title || h.paper_id)}</div>
                <div class="fts-hit-snip">${esc(h.snippet || "")}</div>
              </div>`
              )
              .join("")}
          </div>`;
      }
      items = state.library.filter((p) => {
        if (state.activeFolderId === "NONE" && p.folder_id) return false;
        if (state.activeFolderId !== "ALL" && state.activeFolderId !== "NONE" && p.folder_id !== state.activeFolderId) return false;
        if (state.libStatusFilter === "starred" && !p.starred) return false;
        if (["todo", "reading", "done"].includes(state.libStatusFilter) && p.status !== state.libStatusFilter) return false;
        if (q) {
          const hay = `${p.title} ${(p.authors || []).join(" ")} ${(p.tags || []).join(" ")} ${p.notes || ""}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
      if (!items.length && !prefixHtml) {
        listEl.innerHTML = `<div class="starter-box"><p class="starter-title">该分类下暂无论文</p><p class="starter-desc">去「找论文」下载几篇，或点击顶部「+ 导入」加载本地 PDF / 整个文件夹 / .bib。</p></div>`;
        return;
      }
    }

    const stLbl = { todo: "待看", reading: "在读", done: "已读" };
    const folderOpts = (curFid) =>
      `<option value="">未分类</option>` +
      state.folders.map((f) => `<option value="${esc(f.id)}" ${f.id === (curFid || "") ? "selected" : ""}>${esc(f.name)}</option>`).join("");

    listEl.innerHTML =
      prefixHtml +
      items
      .map((p, idx) => {
        const authors = (p.authors || []).slice(0, 2).join(", ") + ((p.authors || []).length > 2 ? " 等" : "");
        const active = state.currentPaper && state.currentPaper.id === p.id;
        const cmpOn = state.mode === "library" && state.compareMode;
        const cmpChecked = cmpOn && state.compareIds.includes(p.id);
        return `
        <div class="paper-card ${active ? "active" : ""} ${cmpChecked ? "cmp-selected" : ""}" data-idx="${idx}">
          ${
            cmpOn
              ? `<div class="cmp-check-row"><input type="checkbox" class="cmp-check" data-pid="${esc(p.id)}" ${cmpChecked ? "checked" : ""} /><div class="pc-title">${esc(p.title)}</div></div>`
              : `<div class="pc-title">${esc(p.title)}</div>`
          }
          <div class="pc-meta">
            ${p.upvotes ? `<span class="upvote-pill">▲ ${p.upvotes}</span>` : ""}
            ${p.year ? `<span>${p.year}</span>` : ""}
            ${authors ? `<span>${esc(authors)}</span>` : ""}
            ${p.citations != null ? `<span>引用 ${p.citations}</span>` : ""}
            ${p.local_pdf ? `<span class="tag-pill pdf">已下载</span>` : p.arxiv_id ? `<span class="tag-pill pdf">双语精读</span>` : ""}
            ${p.status && state.mode === "library" ? `<span class="tag-pill saved">${stLbl[p.status] || p.status}</span>` : ""}
          </div>
          <div class="pc-actions">
            <div class="pc-btns">
              <button class="pc-btn primary act-read" data-idx="${idx}">阅读</button>
              ${state.mode === "search" && (p.has_pdf || p.pdf_url) ? `<button class="pc-btn act-dl" data-idx="${idx}">⬇ 下载</button>` : ""}
              ${state.mode === "search" ? `<button class="pc-btn act-save" data-idx="${idx}">${p.in_library ? "已在书架" : "收藏"}</button>` : ""}
              ${state.mode === "library" ? `<select class="card-folder-sel act-move" data-idx="${idx}" title="移动到文件夹">${folderOpts(p.folder_id)}</select>` : ""}
            </div>
            ${state.mode === "library" ? `<button class="btn-text act-del" data-idx="${idx}">移出</button>` : `<button class="btn-text act-cite" data-idx="${idx}">引用</button>`}
          </div>
        </div>`;
      })
      .join("");

    $$(".radar-tab", listEl).forEach((b) =>
      b.addEventListener("click", () => loadDailyRadar(b.dataset.rday))
    );
    $$(".fts-hit", listEl).forEach((el) =>
      el.addEventListener("click", async () => {
        const target = state.library.find((x) => x.id === el.dataset.pid);
        if (!target) return;
        await openPaper(target);
        if (el.dataset.bid && el.dataset.bid !== "__meta__") {
          setTimeout(() => jumpToBlock(el.dataset.bid, false), 180);
        }
      })
    );

    $$(".paper-card", listEl).forEach((card) => {
      const p = items[Number(card.dataset.idx)];
      card.addEventListener("click", (e) => {
        if (e.target.closest("button, select, input")) return;
        if (state.mode === "library" && state.compareMode) {
          toggleComparePick(p.id);
          return;
        }
        openPaper(p);
      });
    });
    $$(".cmp-check", listEl).forEach((cb) =>
      cb.addEventListener("change", () => toggleComparePick(cb.dataset.pid))
    );
    $$(".act-read", listEl).forEach((b) => b.addEventListener("click", () => openPaper(items[Number(b.dataset.idx)])));
    $$(".act-dl", listEl).forEach((b) => b.addEventListener("click", () => downloadPaperPdf(items[Number(b.dataset.idx)])));
    $$(".act-move", listEl).forEach((sel) =>
      sel.addEventListener("change", async () => {
        const p = items[Number(sel.dataset.idx)];
        await api("/api/library/update", { method: "POST", body: JSON.stringify({ id: p.id, updates: { folder_id: sel.value } }) });
        await loadLibrary();
        toast("✓ 已更新论文分类");
      })
    );
    $$(".act-save", listEl).forEach((b) =>
      b.addEventListener("click", async () => {
        const p = items[Number(btn_idx(b))];
        const targetFolder = state.activeFolderId !== "ALL" && state.activeFolderId !== "NONE" ? state.activeFolderId : "";
        const res = await api("/api/library/save", { method: "POST", body: JSON.stringify({ paper: { ...p, folder_id: targetFolder } }) });
        if (res.ok) {
          p.in_library = true;
          toast("已收进书架");
          await loadLibrary();
          renderList();
        }
      })
    );
    function btn_idx(el) { return Number(el.dataset.idx); }
    $$(".act-cite", listEl).forEach((b) =>
      b.addEventListener("click", () => {
        const p = items[Number(b.dataset.idx)];
        copyText((p.citations_fmt && p.citations_fmt.bibtex) || "", "已复制 BibTeX");
      })
    );
    $$(".act-del", listEl).forEach((b) =>
      b.addEventListener("click", async () => {
        const p = items[Number(b.dataset.idx)];
        if (!confirm(`确定移出《${p.title}》？`)) return;
        await api("/api/library/delete", { method: "POST", body: JSON.stringify({ id: p.id }) });
        if (state.currentPaper && state.currentPaper.id === p.id) {
          state.currentPaper = null;
          state.currentDoc = null;
          $("#readerBar").classList.add("hidden");
          $("#tocRail").classList.add("hidden");
          $("#notesDrawer").classList.add("hidden");
          $("#readerStage").innerHTML = `<div class="welcome-stage"><h3>已移出书架</h3></div>`;
        }
        await loadLibrary();
      })
    );
  }

  // ==================== 打开论文 & 解析双语全文 ====================
  async function openPaper(paper) {
    if (observer) observer.disconnect();
    state.translations = {};
    state.translatingSet.clear();
    state.pendingQueue = [];
    state.chatHistory = [];
    state.aiBrief = null;

    $("#readerBar").classList.remove("hidden");
    $("#readerStage").classList.remove("pdf-mode");
    $("#readerStage").innerHTML = `
      <div class="loading-stage">
        <h3>正在解析论文结构与公式...</h3>
        <p class="hint-line">优先获取原版公式 HTML（失败时自动调用 macOS 原生 PDFKit 解析），解析完成后立刻开始逐段中文翻译。</p>
      </div>`;

    const res = await api("/api/paper/doc", { method: "POST", body: JSON.stringify({ paper }) });
    state.currentPaper = res.paper;
    state.currentDoc = res.doc;
    state.currentPagesDoc = null;
    state.aiBrief = res.ai_brief;

    await loadLibrary();
    if (state.mode === "search") {
      const hit = state.searchResults.find((x) => x.id === res.paper.id);
      if (hit) hit.in_library = true;
      renderList();
    }

    syncChrome();
    renderReaderView();
  }

  function syncChrome() {
    const p = state.currentPaper;
    if (!p) return;
    $("#readerStatus").value = p.status || "todo";
    syncReaderFolderSelect();
    $("#readerStarBtn").textContent = p.starred ? "★" : "☆";
    $("#readerStarBtn").classList.toggle("active-btn", !!p.starred);
    $("#readerFinderBtn").classList.toggle("hidden", !p.local_pdf);
    const link = $("#readerUrlLink");
    if (p.url) {
      link.href = p.url;
      link.classList.remove("hidden");
    } else link.classList.add("hidden");
    const axLink = $("#readerAlphaxivLink");
    if (axLink) {
      if (p.arxiv_id) {
        axLink.href = `https://www.alphaxiv.org/abs/${encodeURIComponent(p.arxiv_id)}`;
        axLink.classList.remove("hidden");
      } else {
        axLink.classList.add("hidden");
      }
    }

    $$("#readModeSeg .vseg").forEach((b) => b.classList.toggle("active", b.dataset.rmode === state.readMode));
    $("#noteTagsInput").value = (p.tags || []).join(" ");
    $("#noteTextarea").value = p.notes || "";
    $("#citeGbtBox").textContent = (p.citations_fmt && p.citations_fmt.gbt7714) || "";
    $("#citeBibBox").textContent = (p.citations_fmt && p.citations_fmt.bibtex) || "";

    // Render TOC
    const secs = (state.currentDoc && state.currentDoc.sections) || [];
    $("#tocList").innerHTML = secs.length
      ? secs
          .map(
            (s) =>
              `<button class="toc-item ${s.level >= 3 ? "lvl3" : ""}" data-bid="${esc(s.block_id)}">${esc(s.title)}</button>`
          )
          .join("")
      : `<div class="hint-line" style="padding:10px">暂无章节目录</div>`;
    $$(".toc-item", $("#tocList")).forEach((b) => b.addEventListener("click", () => jumpToBlock(b.dataset.bid)));

    // Render Figures gallery
    const figs = (state.currentDoc && state.currentDoc.figures) || [];
    $("#figsGrid").innerHTML = figs.length
      ? figs
          .map(
            (f) => `
        <div class="fig-mini" data-bid="${esc(f.id)}">
          ${f.img_url ? `<img src="${esc(f.img_url)}" loading="lazy" />` : ""}
          <p>${esc(f.caption)}</p>
        </div>`
          )
          .join("")
      : `<div class="hint-line">这篇论文暂未提取到独立图片</div>`;
    $$(".fig-mini", $("#figsGrid")).forEach((el) => el.addEventListener("click", () => jumpToBlock(el.dataset.bid)));

    // Reset chat feed
    $("#chatFeed").innerHTML = `<div class="chat-empty">直接点上方快捷问题，或输入任何关于《${esc(p.title.slice(0, 48))}》的问题。</div>`;

    // Render AI Spec Sheet + Repro Audit + Math/Algorithm Inspector (Zero-Key!)
    renderIntelDrawer();
  }

  // ==================== AI 实验体检 + 公式与算法拆解（零 Key 自动提取） ====================
  function renderIntelDrawer() {
    const doc = state.currentDoc || {};
    const spec = doc.ai_spec || {};
    const math = doc.math_index || {};

    // Reset cached audit display on paper switch
    const auditBox = $("#aiAuditResult");
    if (auditBox) {
      auditBox.classList.add("hidden");
      auditBox.innerHTML = "";
    }

    // 1. 实验体检 + AI Spec
    const specBox = $("#aiSpecContainer");
    if (specBox) {
      const rec = spec.training_recipe || {};
      const recipeList = [
        ...(rec.optimizers || []),
        ...(rec.lr || []).map((x) => ({ ...x, val: `lr ${x.val}` })),
        ...(rec.batch_size || []).map((x) => ({ ...x, val: `bs ${x.val}` })),
        ...(spec.compute_cost || []),
      ];
      const precCtx = [...(spec.precision || []), ...(spec.context_length || [])];

      const specRows = [
        { label: "基础模型与规模", items: spec.base_models || [] },
        { label: "算力与硬件集群", items: spec.hardware || [] },
        { label: "并行与推理技术栈", items: spec.parallelism_stack || [] },
        { label: "数值精度与上下文", items: precCtx },
        { label: "训练配方与算力成本", items: recipeList },
        { label: "评测基准与数据集", items: spec.benchmarks || [] },
      ].filter((r) => r.items.length > 0);

      const rowsHtml = specRows.length
        ? `<div class="ai-spec-grid">
            <div class="spec-section-title"><span>自动提取实验配置（点击标签跳回原文）</span></div>
            ${specRows
              .map(
                (r) => `
              <div class="spec-row">
                <div class="spec-label">${esc(r.label)}</div>
                <div class="spec-chips">
                  ${r.items
                    .map(
                      (it) =>
                        `<span class="spec-chip ${it.block_id ? "" : "no-jump"}" data-bid="${esc(it.block_id || "")}" title="${it.block_id ? "点击定位原文" : ""}">${esc(it.val)}</span>`
                    )
                    .join("")}
                </div>
              </div>`
              )
              .join("")}
          </div>`
        : `<div class="hint-line">这篇论文未检测到显式硬件/超参配置（可能是纯理论或综述类论文）。</div>`;

      const arts = spec.artifacts || {};
      const artLinks = [
        ...(arts.github || []).map((u) => `<a class="artifact-link" href="${esc(u)}" target="_blank" rel="noopener">GitHub 代码 ↗</a>`),
        ...(arts.huggingface || []).map((u) => `<a class="artifact-link" href="${esc(u)}" target="_blank" rel="noopener">HuggingFace 权重/数据 ↗</a>`),
        ...(arts.project || []).map((u) => `<a class="artifact-link" href="${esc(u)}" target="_blank" rel="noopener">项目主页 ↗</a>`),
      ].join("");

      const repro = spec.repro_audit || {};
      const checks = repro.checks || [];
      const reproHtml = checks.length
        ? `<div class="spec-section-title" style="margin-top:8px">
            <span>复现与严谨度 6 项体检</span>
            <span class="mono">${repro.passed || 0} / ${repro.total || 6} 通过</span>
          </div>
          <div class="repro-list">
            ${checks
              .map(
                (c) => `
              <div class="repro-row ${c.block_id ? "" : "no-jump"}" data-bid="${esc(c.block_id || "")}" title="${c.block_id ? "点击定位原文依据" : ""}">
                <span class="repro-dot ${esc(c.state || "warn")}"></span>
                <span class="repro-lbl">${esc(c.label)}</span>
                <span class="repro-det">${esc(c.detail || "")}</span>
              </div>`
              )
              .join("")}
          </div>`
        : "";

      specBox.innerHTML =
        rowsHtml +
        (artLinks ? `<div class="artifact-links" style="margin-top:8px">${artLinks}</div>` : "") +
        `<div class="repo-health-row" id="repoHealthBox"></div>` +
        reproHtml;

      // Lazy zero-key GitHub repo health check (Stars + README-only / empty repo detection)
      if ((arts.github || []).length) {
        loadRepoHealth(arts.github);
      }

      // Reset lineage view for new paper
      if (state.lineageLoadedFor !== (state.currentPaper && state.currentPaper.id)) {
        state.lineageLoadedFor = "";
        const linBox = $("#lineageContainer");
        if (linBox) linBox.innerHTML = `<div class="hint-line">正在准备引文脉络...</div>`;
        if (state.intelSubTab === "lineage") loadCitationLineage();
      }

      $$(".spec-chip[data-bid], .repro-row[data-bid]", specBox).forEach((el) => {
        if (!el.dataset.bid) return;
        el.addEventListener("click", () => {
          if (state.readMode === "triage") {
            state.readMode = "quiet";
            localStorage.setItem("pb_rmode", "quiet");
            syncChrome();
            renderReaderView().then(() => setTimeout(() => jumpToBlock(el.dataset.bid, false), 140));
          } else {
            jumpToBlock(el.dataset.bid, true);
          }
        });
      });
    }

    // 2. 公式 · 算法 · 符号速查
    const eqs = math.equations || [];
    const algs = math.algorithms || [];
    const syms = math.symbols || [];
    const badge = $("#mathCountBadge");
    if (badge) badge.textContent = String(eqs.length + algs.length);

    const mathBox = $("#mathIndexContainer");
    if (mathBox) {
      const roleMap = { loss: "Loss / 目标", metric: "复杂度 / 指标", core: "核心公式" };
      const eqHtml = eqs.length
        ? `<div class="spec-section-title"><span>核心公式索引（${eqs.length} 条）</span></div>` +
          eqs
            .map(
              (eq, idx) => `
            <div class="math-card" data-eqidx="${idx}">
              <div class="math-head">
                <span class="math-num">${esc(eq.num || `Eq.${idx + 1}`)}</span>
                <span class="math-sec">${esc(eq.section || "")}</span>
                <span class="math-role ${esc(eq.role || "core")}">${roleMap[eq.role] || "核心公式"}</span>
              </div>
              <div class="math-body">${eq.html ? eq.html : esc(eq.text || "")}</div>
              ${eq.symbol_ctx && eq.symbol_ctx.length ? `<div class="math-ctx">${eq.symbol_ctx.map((s) => esc(s)).join("<br/>")}</div>` : ""}
              <div class="math-actions">
                <button class="btn-text accent math-jump-btn" data-bid="${esc(eq.block_id || "")}">定位原文 →</button>
                <button class="btn-text math-py-btn" data-eqidx="${idx}">⚡ 转 PyTorch 伪代码</button>
              </div>
              <div class="math-pytorch-out hidden" id="mathPyOut-${idx}"></div>
            </div>`
            )
            .join("")
        : "";

      const algHtml = algs.length
        ? `<div class="spec-section-title" style="margin-top:6px"><span>算法伪代码（${algs.length} 条）</span></div>` +
          algs
            .map(
              (a) => `
            <div class="math-card">
              <div class="math-head">
                <span class="math-num">${esc(a.title)}</span>
              </div>
              <div class="math-actions">
                <button class="btn-text accent math-jump-btn" data-bid="${esc(a.block_id || "")}">跳到算法所在位置 →</button>
              </div>
            </div>`
            )
            .join("")
        : "";

      const symHtml = syms.length
        ? `<div class="spec-section-title" style="margin-top:6px"><span>文内符号定义速查（${syms.length} 项）</span></div>
          <div class="sym-grid">
            ${syms
              .map(
                (s) => `
              <div class="sym-item" data-bid="${esc(s.block_id || "")}" title="点击定位原文定义处">
                <span class="sym-code">${esc(s.sym)}</span>
                <span>${esc(s.def)}</span>
              </div>`
              )
              .join("")}
          </div>`
        : "";

      mathBox.innerHTML =
        eqHtml + algHtml + symHtml ||
        `<div class="hint-line">这篇论文未检测到独立编号公式或算法块（正文内公式可直接划词点击「AI 解释」自动转为符号表与 PyTorch 伪代码）。</div>`;

      $$(".math-jump-btn, .sym-item", mathBox).forEach((el) => {
        if (!el.dataset.bid) return;
        el.addEventListener("click", () => {
          if (state.readMode === "triage") {
            state.readMode = "quiet";
            localStorage.setItem("pb_rmode", "quiet");
            syncChrome();
            renderReaderView().then(() => setTimeout(() => jumpToBlock(el.dataset.bid, false), 140));
          } else {
            jumpToBlock(el.dataset.bid, true);
          }
        });
      });

      $$(".math-py-btn", mathBox).forEach((btn) =>
        btn.addEventListener("click", () => explainEquationPyTorch(eqs[Number(btn.dataset.eqidx)], Number(btn.dataset.eqidx), btn))
      );
    }
  }

  async function explainEquationPyTorch(eq, idx, btn) {
    if (!eq || !state.currentPaper) return;
    const eqText = eq.text || "";
    const ctxText = (eq.symbol_ctx || []).join(" ");
    if (!state.aiConfig || !state.aiConfig.has_key) {
      const prompt = `请针对论文《${state.currentPaper.title}》中的公式 ${eq.num} 给出：\n1. 符号与张量 shape 表\n2. 一句话设计直觉\n3. 5–12 行等价 PyTorch 伪代码\n\n公式：${eqText}\n上下文定义：${ctxText}`;
      copyText(prompt, "未配 AI Key，已复制公式转 PyTorch 提问包");
      return;
    }
    const outBox = $(`#mathPyOut-${idx}`);
    if (outBox) {
      outBox.classList.remove("hidden");
      outBox.textContent = "正在拆解符号、Shape 与 PyTorch 伪代码...";
    }
    btn.disabled = true;
    try {
      const res = await api("/api/ai/explain", {
        method: "POST",
        body: JSON.stringify({
          id: state.currentPaper.id,
          paper: state.currentPaper,
          selection: `${eq.num} ${eqText}`,
          context: ctxText,
          mode: "math_pytorch",
        }),
      });
      if (!res.ok) throw new Error(res.error || "拆解失败");
      if (outBox) outBox.textContent = res.explanation || "";
    } catch (e) {
      if (outBox) outBox.textContent = `出错了：${e.message}`;
    } finally {
      btn.disabled = false;
    }
  }

  async function runAiAudit(force = false) {
    if (!state.currentPaper) return;
    if (!state.aiConfig || !state.aiConfig.has_key) {
      copyAuditPrompt();
      return;
    }
    const btn = $("#runAiAuditBtn");
    const box = $("#aiAuditResult");
    btn.disabled = true;
    btn.textContent = "审稿体检中...";
    box.classList.remove("hidden");
    box.innerHTML = `<div class="hint-line">正在结合实验配置与全文进行顶会审稿级核查...</div>`;
    try {
      const res = await api("/api/ai/audit", {
        method: "POST",
        body: JSON.stringify({ id: state.currentPaper.id, paper: state.currentPaper, force }),
      });
      if (!res.ok) throw new Error(res.error || "体检失败");
      box.innerHTML = `<p>${mdSimple(res.content || "")}</p>`;
      toast("✓ AI 审稿防忽悠体检已完成");
    } catch (e) {
      box.innerHTML = `<div class="hint-line">出错了：${esc(e.message)}</div>`;
    } finally {
      btn.disabled = false;
      btn.textContent = "✨ 重新体检";
    }
  }

  function copyAuditPrompt() {
    if (!state.currentPaper) return;
    const spec = (state.currentDoc && state.currentDoc.ai_spec) || {};
    const q = `请作为 NeurIPS/ICML/OSDI 顶会审稿人，结合下面提取的实验配置和论文正文，按 1.真正增量创新(True Delta) 2.基线公平与防忽悠核查 3.硬件与场景适用边界 4.复现难度与隐藏坑 给出犀利客观的中文体检报告。\n\n自动提取配置：${JSON.stringify(spec).slice(0, 2200)}`;
    copyGroundedPrompt(q);
  }

  // ==================== GitHub 仓库体检 + OpenAlex 引文脉络 + 每日 AI 雷达 ====================
  async function loadRepoHealth(urls) {
    const box = $("#repoHealthBox");
    if (!box || !urls.length) return;
    try {
      const res = await api("/api/paper/repo_health", { method: "POST", body: JSON.stringify({ urls }) });
      const repos = (res.repos || []).filter((r) => r && r.ok);
      if (!repos.length) return;
      box.innerHTML = repos
        .map((r) => {
          const warnCls = r.empty_warning ? "warn" : "";
          const badge = r.empty_warning
            ? `<span class="repo-warn-badge">⚠ ${esc(r.warning_reason || "疑似空仓库")}</span>`
            : `<span class="repo-meta">★ ${r.stars ?? 0} · ${esc(r.language || "Code")} · 更新 ${esc(r.pushed_at || "")}</span>`;
          return `<div class="repo-card ${warnCls}"><a class="artifact-link" href="${esc(r.url)}" target="_blank" rel="noopener">${esc(r.full_name || "GitHub")} ↗</a>${badge}</div>`;
        })
        .join("");
    } catch {
      // ignore offline
    }
  }

  async function loadCitationLineage(force = false) {
    const p = state.currentPaper;
    const box = $("#lineageContainer");
    if (!p || !box) return;
    if (!force && state.lineageLoadedFor === p.id) return;
    box.innerHTML = `<div class="hint-line">正在从 OpenAlex 拉取「前置必读」与「后续跟进」...</div>`;
    try {
      const res = await api("/api/paper/lineage", { method: "POST", body: JSON.stringify({ id: p.id, paper: p, force }) });
      if (!res.ok) throw new Error(res.error || "拉取失败");
      state.lineageLoadedFor = p.id;
      if (!res.found) {
        box.innerHTML = `<div class="hint-line">OpenAlex 暂未收录这篇论文（可能是刚发布不久的预印本或本地私有文档）。</div>`;
        return;
      }
      const allItems = [];
      const renderGroup = (title, arr) => {
        if (!arr || !arr.length) return "";
        const cards = arr
          .map((item) => {
            const idx = allItems.push(item) - 1;
            const au = (item.authors || []).slice(0, 2).join(", ");
            return `
            <div class="lineage-card">
              <div class="lin-title">${esc(item.title)}</div>
              <div class="lin-meta">
                ${item.year ? `<span>${item.year}</span>` : ""}
                ${item.citations != null ? `<span>引用 ${item.citations}</span>` : ""}
                ${au ? `<span>${esc(au)}</span>` : ""}
              </div>
              <div class="lin-actions">
                <button class="btn-text accent lin-open" data-lidx="${idx}">直接精读 →</button>
                <button class="btn-text lin-save" data-lidx="${idx}">${item.in_library ? "已在书架" : "+ 收藏"}</button>
              </div>
            </div>`;
          })
          .join("");
        return `<div class="spec-section-title"><span>${esc(title)}</span></div><div class="lineage-group">${cards}</div>`;
      };
      const html =
        `<div class="hint-line" style="margin-bottom:6px">OpenAlex 总被引：<strong>${res.cited_by_count || 0}</strong> 次</div>` +
        renderGroup("前置必读（本文高引参考文献）", res.prior) +
        renderGroup("高引后续跟进（引用本文的代表作）", res.citing_top) +
        renderGroup("最新跟进进展（按发表时间）", res.citing_recent);
      box.innerHTML = html || `<div class="hint-line">暂无可用的引文关联记录。</div>`;

      $$(".lin-open", box).forEach((b) =>
        b.addEventListener("click", () => openPaper(allItems[Number(b.dataset.lidx)]))
      );
      $$(".lin-save", box).forEach((b) =>
        b.addEventListener("click", async () => {
          const item = allItems[Number(b.dataset.lidx)];
          const r = await api("/api/library/save", { method: "POST", body: JSON.stringify({ paper: item }) });
          if (r.ok) {
            item.in_library = true;
            b.textContent = "已在书架";
            await loadLibrary();
            toast("✓ 已收进书架");
          }
        })
      );
    } catch (e) {
      box.innerHTML = `<div class="hint-line">拉取引文脉络失败：${esc(e.message)}</div>`;
    }
  }

  async function loadDailyRadar(day = "today") {
    state.radarDay = day;
    let dateStr = "";
    if (day === "yesterday") {
      const d = new Date(Date.now() - 86400 * 1000);
      dateStr = d.toISOString().slice(0, 10);
    }
    try {
      const res = await api(`/api/radar/daily${dateStr ? `?date=${dateStr}` : ""}`);
      if (res.ok && (res.papers || []).length) {
        state.radarPapers = res.papers;
        if (state.mode === "search" && !state.searchResults.length) renderList();
      }
    } catch {
      // keep starter box offline
    }
  }

  function showCitationPopover(refNum, refText, x, y) {
    const pop = $("#quickPopover");
    $("#popTitle").textContent = `参考文献 [${refNum}] · 原地预览`;
    $("#popBody").innerHTML = `
      <div style="font-size:12.5px;margin-bottom:8px;line-height:1.55">${esc(refText)}</div>
      <div style="display:flex;gap:8px">
        <button class="btn-secondary tiny" id="popFindRefBtn">检索并打开此论文 ↗</button>
      </div>`;
    pop.classList.remove("hidden");
    pop.style.left = `${Math.min(window.innerWidth - 400, Math.max(12, x - 40))}px`;
    pop.style.top = `${Math.min(window.innerHeight - 280, Math.max(60, y + 14))}px`;
    const fbtn = $("#popFindRefBtn");
    if (fbtn) {
      fbtn.addEventListener("click", () => {
        pop.classList.add("hidden");
        // Extract quoted title or longest clause for accurate search
        const qm = refText.match(/[“"]([^”"]{12,140})[”"]/) || refText.match(/\.\s+([A-Z][^.,]{15,120})/);
        const q = (qm ? qm[1] : refText).slice(0, 110);
        switchMode("search");
        runSearch(q);
      });
    }
  }

  // ==================== 多篇论文横向对比（2–4 篇） ====================
  function setCompareMode(on) {
    state.compareMode = on;
    if (!on) state.compareIds = [];
    const btn = $("#toggleCompareModeBtn");
    if (btn) btn.classList.toggle("active", on);
    $("#compareBar").classList.toggle("hidden", !on);
    syncCompareBar();
    renderList();
  }

  function toggleComparePick(pid) {
    const idx = state.compareIds.indexOf(pid);
    if (idx >= 0) {
      state.compareIds.splice(idx, 1);
    } else {
      if (state.compareIds.length >= 4) {
        toast("一次最多对比 4 篇论文");
        renderList();
        return;
      }
      state.compareIds.push(pid);
    }
    syncCompareBar();
    renderList();
  }

  function syncCompareBar() {
    const n = state.compareIds.length;
    const lbl = $("#compareCountLabel");
    if (lbl) lbl.textContent = `已选 ${n}/4 篇`;
    const go = $("#runCompareBtn");
    if (go) go.disabled = n < 2;
  }

  async function openCompareView() {
    if (state.compareIds.length < 2) return toast("请至少勾选 2 篇论文");
    const stage = $("#readerStage");
    stage.classList.remove("pdf-mode", "split-mode");
    $("#readerBar").classList.add("hidden");
    stage.innerHTML = `<div class="loading-stage"><h3>正在提取并对齐 ${state.compareIds.length} 篇论文的实验配置、基准与量化结论...</h3></div>`;
    try {
      const res = await api("/api/library/compare", {
        method: "POST",
        body: JSON.stringify({ ids: state.compareIds }),
      });
      if (!res.ok || !res.matrix) throw new Error(res.error || "对比生成失败");
      state.lastCompareMatrix = res.matrix;
      renderCompareView(res.matrix);
    } catch (e) {
      stage.innerHTML = `<div class="welcome-stage"><h3>对比失败</h3><p>${esc(e.message)}</p></div>`;
    }
  }

  function renderCompareView(matrix) {
    const stage = $("#readerStage");
    const cols = matrix.columns || [];
    const sharedCount = (matrix.shared_benchmarks || []).length;

    const headCols = cols
      .map(
        (c) => `<th>
          <button class="cmp-paper-link" data-pid="${esc(c.id)}" title="点击打开这篇论文">${esc(c.title)}</button>
          <div class="hint-line" style="margin-top:4px">${esc(c.category)}</div>
        </th>`
      )
      .join("");

    const trRow = (label, cellsHtml) =>
      `<tr><td class="compare-dim-cell">${esc(label)}</td>${cellsHtml.map((h) => `<td>${h || '<span class="hint-line">—</span>'}</td>`).join("")}</tr>`;

    const rowsHtml = [
      trRow(
        "模型与硬件",
        cols.map((c) => (c.models_hw || []).map((x) => `<span class="bench-pill">${esc(x)}</span>`).join(""))
      ),
      trRow(
        "并行与技术栈",
        cols.map((c) => (c.stack || []).map((x) => `<span class="bench-pill">${esc(x)}</span>`).join(""))
      ),
      trRow(
        "精度 / 配方 / 成本",
        cols.map((c) => (c.recipe || []).map((x) => `<span class="bench-pill">${esc(x)}</span>`).join(""))
      ),
      trRow(
        `评测基准${sharedCount ? ` (绿=共同)` : ""}`,
        cols.map((c) =>
          (c.benchmarks || [])
            .map((b) => `<span class="bench-pill ${b.shared ? "shared" : ""}">${esc(b.val)}</span>`)
            .join("")
        )
      ),
      trRow(
        "关键量化提升",
        cols.map((c) =>
          (c.key_numbers || [])
            .map(
              (n) =>
                `<div style="margin-bottom:6px">${(n.deltas || []).map((d) => `<span class="anchor-num">${esc(d)}</span>`).join(" ")} ${esc(n.text)}</div>`
            )
            .join("")
        )
      ),
      trRow(
        "复现与开源",
        cols.map(
          (c) =>
            `<div><strong>${esc(c.repro_score)} 通过</strong></div>` +
            (c.code_urls || [])
              .slice(0, 2)
              .map((u) => `<div><a class="artifact-link" href="${esc(u)}" target="_blank" rel="noopener">开源链接 ↗</a></div>`)
              .join("")
        )
      ),
      trRow(
        "核心贡献",
        cols.map((c) => (c.contributions || []).map((x) => `<div style="margin-bottom:5px">• ${esc(x.text)}</div>`).join(""))
      ),
      trRow(
        "局限与边界",
        cols.map((c) => (c.limitations || []).map((x) => `<div style="margin-bottom:5px">• ${esc(x.text)}</div>`).join(""))
      ),
    ].join("");

    stage.innerHTML = `
      <div class="compare-sheet anchors-on">
        <div class="compare-head">
          <h2>多篇论文横向对比（${cols.length} 篇）</h2>
          <div class="compare-head-actions">
            <button class="btn-secondary tiny" id="cmpAiCritiqueBtn">✨ AI 横向选型点评</button>
            <button class="btn-ghost tiny" id="cmpExportMdBtn">导出对比表 (.md)</button>
            <button class="btn-ghost tiny" id="cmpBackBtn">返回阅读</button>
          </div>
        </div>
        <div class="compare-table-wrap">
          <table class="compare-table">
            <thead><tr><th>对比维度</th>${headCols}</tr></thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
        <form class="compare-qa-bar" id="compareQaForm">
          <input type="text" id="compareQaInput" class="mini-input" placeholder="针对这 ${cols.length} 篇论文直接跨篇提问（如：它们在显存/精度上的权衡有什么区别？）..." autocomplete="off" />
          <button type="submit" class="btn-primary tiny">跨篇问答</button>
        </form>
        <div class="compare-ai-box hidden" id="compareAiBox"></div>
      </div>`;

    $("#compareQaForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = ($("#compareQaInput").value || "").trim();
      if (!q) return;
      const box = $("#compareAiBox");
      box.classList.remove("hidden");
      box.innerHTML = `<div class="hint-line">正在从这 ${cols.length} 篇论文的全文 FTS5 索引中检索证据并综合回答...</div>`;
      try {
        const res = await api("/api/ai/ask_library", {
          method: "POST",
          body: JSON.stringify({ question: q, ids: cols.map((c) => c.id) }),
        });
        if (res.needs_key && res.prompt_pack) {
          copyText(res.prompt_pack, "未配 AI Key，已复制带多论文检索证据的提问包");
          box.innerHTML = `<div class="hint-line">未配置 AI Key：已将 FTS5 召回的 ${((res.hits || []).length)} 条跨论文原文片段与问题打包复制到剪贴板，直接粘贴给任意 AI 即可。</div>`;
          return;
        }
        const htmlAns = esc(res.answer || "").replace(
          /\[§([^:\]]+):([^\]]+)\]/g,
          `<span class="sec-jump cross-jump" data-pid="$1" data-bid="$2">§$2</span>`
        );
        box.innerHTML = `<p>${htmlAns.replace(/\n/g, "<br/>")}</p>`;
        $$(".cross-jump", box).forEach((s) =>
          s.addEventListener("click", async () => {
            const target = state.library.find((x) => x.id === s.dataset.pid);
            if (target) {
              await openPaper(target);
              if (s.dataset.bid && s.dataset.bid !== "__meta__") setTimeout(() => jumpToBlock(s.dataset.bid, false), 180);
            }
          })
        );
      } catch (err) {
        box.innerHTML = `<div class="hint-line">出错了：${esc(err.message)}</div>`;
      }
    });

    $$(".cmp-paper-link", stage).forEach((btn) =>
      btn.addEventListener("click", () => {
        const target = state.library.find((x) => x.id === btn.dataset.pid);
        if (target) openPaper(target);
      })
    );

    $("#cmpExportMdBtn").addEventListener("click", () => {
      const blob = new Blob([matrix.markdown || ""], { type: "text/markdown;charset=utf-8" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `纸阅-多论文对比-${cols.length}篇.md`;
      a.click();
      URL.revokeObjectURL(a.href);
      toast("✓ 已导出横向对比 Markdown 表");
    });

    $("#cmpBackBtn").addEventListener("click", () => {
      setCompareMode(false);
      if (state.currentPaper) {
        $("#readerBar").classList.remove("hidden");
        renderReaderView();
      } else {
        stage.innerHTML = `<div class="welcome-stage"><div class="welcome-icon">纸阅</div><h3>选择一篇论文开始阅读</h3></div>`;
      }
    });

    $("#cmpAiCritiqueBtn").addEventListener("click", async () => {
      if (!state.aiConfig || !state.aiConfig.has_key) {
        const p = `请基于下面这几篇 AI 论文的横向对比表，给出 1.技术路线本质差异 2.不同算力/场景选型建议 3.对比防坑提醒：\n\n${matrix.markdown || ""}`;
        copyText(p, "未配 AI Key，已复制横向对比提问包");
        return;
      }
      const btn = $("#cmpAiCritiqueBtn");
      const box = $("#compareAiBox");
      btn.disabled = true;
      btn.textContent = "AI 选型分析中...";
      box.classList.remove("hidden");
      box.innerHTML = `<div class="hint-line">正在对比技术路线与适用算力边界...</div>`;
      try {
        const res = await api("/api/ai/compare", {
          method: "POST",
          body: JSON.stringify({ ids: cols.map((c) => c.id) }),
        });
        if (!res.ok) throw new Error(res.error || "分析失败");
        box.innerHTML = `<p>${mdSimple(res.content || "")}</p>`;
      } catch (e) {
        box.innerHTML = `<div class="hint-line">出错了：${esc(e.message)}</div>`;
      } finally {
        btn.disabled = false;
        btn.textContent = "✨ AI 横向选型点评";
      }
    });
  }

  async function renderReaderView() {
    const stage = $("#readerStage");
    const p = state.currentPaper;
    const doc = state.currentDoc;
    if (!p || !doc) return;

    if (observer) observer.disconnect();

    if (state.readMode === "pdf") {
      stage.classList.add("pdf-mode");
      if (p.local_pdf) {
        stage.innerHTML = `<iframe class="pdf-frame" src="/api/pdf/${encodeURIComponent(p.id)}#view=FitH"></iframe>`;
        return;
      }
      if (p.pdf_url) {
        stage.innerHTML = `<div class="loading-stage"><h3>正在下载并缓存原版 PDF...</h3></div>`;
        const res = await api("/api/pdf/fetch", { method: "POST", body: JSON.stringify({ paper: p }) });
        if (res.ok && res.paper) {
          state.currentPaper = res.paper;
          syncChrome();
          stage.innerHTML = `<iframe class="pdf-frame" src="/api/pdf/${encodeURIComponent(res.paper.id)}#view=FitH"></iframe>`;
          return;
        }
      }
      stage.classList.remove("pdf-mode");
      stage.innerHTML = `<div class="welcome-stage"><h3>暂无原版 PDF</h3><p>可以拖入本地 PDF 文件，或切回「双语对照」阅读。</p></div>`;
      return;
    }

    if (state.readMode === "triage") {
      renderTriageSheet(p, doc);
      return;
    }

    if (state.readMode === "split") {
      renderPageLockedSplitView(p);
      return;
    }

    stage.classList.remove("pdf-mode", "split-mode");
    const modeCls = `mode-${state.readMode === "zh" ? "quiet" : state.readMode} ${state.skimOn ? "skim-on" : ""} ${state.anchorsOn ? "anchors-on" : ""} ${state.focusDim ? "focus-dim" : ""} ${state.fontFace === "serif" ? "face-serif" : ""}`;
    const authors = (p.authors || []).slice(0, 6).join(", ") + ((p.authors || []).length > 6 ? " 等" : "");
    const estMins = doc.est_minutes || 10;
    const etaEl = $("#readEtaLabel");
    if (etaEl) etaEl.textContent = `约 ${estMins} 分钟`;
    const sourceBadge =
      doc.mode === "arxiv_html"
        ? "原生公式图文"
        : doc.mode === "pdfkit_local"
        ? `本地 PDF（${doc.page_count || ""} 页 · ${Object.keys(doc.acronyms || {}).length} 术语提示）`
        : "摘要模式";

    const hl = doc.skim_highlights || { goal: [], result: [], limit: [] };
    const skimPillsHtml = [
      ...(hl.goal || []).slice(0, 1).map((x) => `<span class="skim-pill goal" data-bid="${x.block_id}">🟦 核心目标 →</span>`),
      ...(hl.result || []).slice(0, 2).map((x) => `<span class="skim-pill result" data-bid="${x.block_id}">🟩 关键数字 →</span>`),
      ...(hl.limit || []).slice(0, 1).map((x) => `<span class="skim-pill limit" data-bid="${x.block_id}">🟧 局限讨论 →</span>`),
    ].join("");

    // Pass-1 2-Minute Figure & Table Gallery Strip!
    const p1Figs = (doc.figures || []).filter((f) => f.img_url);
    const pass1StripHtml = p1Figs.length
      ? `<div class="pass1-fig-strip">${p1Figs
          .slice(0, 14)
          .map(
            (f) => `
          <div class="p1-thumb" data-src="${esc(f.img_url)}" data-cap="${esc(f.caption || "")}" title="点击高清放大">
            <img src="${esc(f.img_url)}" loading="lazy" />
            <span>${esc(f.caption || "图表")}</span>
          </div>`
          )
          .join("")}</div>`
      : "";

    const briefContent = state.aiBrief
      ? `<div class="brief-body"><p>${mdSimple(state.aiBrief.content)}</p></div>`
      : `<div class="brief-body" id="autoAbstractBox"><p id="zhAbstractText">正在自动翻译中文摘要...</p></div>`;

    const blocks = doc.blocks || [];
    const blocksParts = [];
    let refBuffer = [];
    const flushRefs = () => {
      if (!refBuffer.length) return;
      blocksParts.push(`
        <details class="refs-collapse">
          <summary>参考文献（共 ${refBuffer.length} 条 · 原文小字保留，不翻人名）</summary>
          <div class="refs-list">${refBuffer.map((r) => `<div class="ref-line" id="blk-${r.id}">${r.html}</div>`).join("")}</div>
        </details>`);
      refBuffer = [];
    };

    for (const b of blocks) {
      if (b.type === "reference") {
        refBuffer.push(b);
        continue;
      }
      flushRefs();
      if (b.type === "meta") {
        const linked = (b.html || esc(b.text)).replace(/(https?:\/\/[^\s<]+)/g, `<a href="$1" target="_blank" rel="noopener">$1</a>`);
        blocksParts.push(`<div class="meta-block" id="blk-${b.id}">${linked}</div>`);
        continue;
      }
      if (b.type === "page_break") {
        blocksParts.push(`<div class="page-break-marker" id="blk-${b.id}">第 ${b.page} 页</div>`);
        continue;
      }
      if (b.type === "heading") {
        const zh = state.translations[b.id] || "";
        blocksParts.push(`
          <div class="doc-block heading-block" id="blk-${b.id}" data-bid="${b.id}" data-trans="1">
            <div class="heading-zh" id="zh-${b.id}">${zh || b.html}</div>
            <div class="heading-en">${b.html}</div>
          </div>`);
        continue;
      }
      if (b.type === "equation") {
        blocksParts.push(`<div class="doc-block eq-block" id="blk-${b.id}" data-bid="${b.id}">${b.html}</div>`);
        continue;
      }
      if (b.type === "figure") {
        const zh = state.translations[b.id] || "";
        const needTrans = !!b.text;
        const figImgs = (b.img_urls && b.img_urls.length) ? b.img_urls : (b.img_url ? [b.img_url] : []);
        const imgsHtml = figImgs
          .map((u) => `<img class="zoomable-img" src="${esc(u)}" data-cap="${esc(b.text || "")}" loading="lazy" title="点击放大查看" />`)
          .join("");
        blocksParts.push(`
          <div class="doc-block fig-block" id="blk-${b.id}" data-bid="${b.id}" data-trans="${needTrans ? "1" : "0"}">
            ${imgsHtml}
            ${b.table_html ? `<div class="fig-table-wrap">${b.table_html}</div>` : ""}
            ${needTrans ? `<div class="fig-cap-zh ${zh ? "" : "pending"}" id="zh-${b.id}">${zh ? enrichReadingHtml(zh) : "滚动到此处自动翻译图注..."}</div>` : ""}
            ${b.caption_html ? `<div class="fig-cap-en">${b.caption_html}</div>` : b.text ? `<div class="fig-cap-en">${esc(b.text)}</div>` : ""}
          </div>`);
        continue;
      }
      const zh = state.translations[b.id] || "";
      blocksParts.push(`
        <div class="doc-block" id="blk-${b.id}" data-bid="${b.id}" data-skim="${b.skim_tag || ""}" data-trans="1">
          <div class="block-hover-bar">
            <button class="bh-en" data-bid="${b.id}" title="展开/收起本段英文原句 (E)">EN</button>
            <button class="bh-note" data-bid="${b.id}">摘录</button>
            <button class="bh-retrans" data-bid="${b.id}">重翻</button>
          </div>
          <div class="para-zh ${zh ? "" : "pending"}" id="zh-${b.id}">${zh ? enrichReadingHtml(zh) : "翻译中..."}</div>
          <div class="para-en">${b.html}</div>
        </div>`);
    }
    flushRefs();
    const blocksHtml = blocksParts.join("");

    stage.innerHTML = `
      <article class="paper-article ${modeCls}" id="paperArticle" style="--read-font:${state.fontSize}px;--read-measure:${state.measure}px">
        <header class="article-header">
          <div class="article-title-zh" id="zhTitleText">${esc(p.title)}</div>
          <div class="article-title-en">${esc(p.title)}</div>
          <div class="article-meta">
            ${p.year ? `<span>${p.year}</span>` : ""}
            ${authors ? `<span>${esc(authors)}</span>` : ""}
            ${p.venue ? `<span>${esc(p.venue)}</span>` : ""}
            ${p.citations != null ? `<span>引用 ${p.citations}</span>` : ""}
            <span>· 约 ${estMins} 分钟</span>
            <span>· ${sourceBadge}</span>
          </div>
        </header>

        <section class="brief-card">
          <div class="brief-head">
            <h4>${state.aiBrief ? `✨ AI 中文精读卡片（${esc(state.aiBrief.model)}）` : "一轮速览 · 摘要与图表"}</h4>
            <div style="display:flex;gap:6px">
              <button class="btn-secondary tiny" id="genAiBriefBtn">${state.aiBrief ? "重新生成 AI 精读" : "✨ 生成 AI 深度精读卡"}</button>
              <button class="btn-ghost tiny" id="copyBriefPromptBtn">复制精读提问</button>
            </div>
          </div>
          ${briefContent}
          ${skimPillsHtml ? `<div class="skim-legend">${skimPillsHtml}</div>` : ""}
          ${pass1StripHtml}
        </section>

        <div class="doc-blocks" id="docBlocks">${blocksHtml}</div>
      </article>
      <div class="tick-rail ${state.skimOn ? "" : "hidden"}" id="tickRail"></div>`;

    // Render Scim right-edge facet tick markers
    const ticks = (doc.triage && doc.triage.scrollbar_ticks) || [];
    const tickRail = $("#tickRail");
    if (tickRail && ticks.length) {
      tickRail.innerHTML = ticks
        .map(
          (tk) =>
            `<div class="tick-mark ${tk.facet}" style="top:${(tk.pos * 100).toFixed(1)}%" data-bid="${tk.block_id}" title="跳到 ${tk.facet === "result" ? "核心数据" : tk.facet === "goal" ? "创新/目标" : tk.facet === "limit" ? "局限性" : "问题转折"}"></div>`
        )
        .join("");
      $$(".tick-mark", tickRail).forEach((m) => m.addEventListener("click", () => jumpToBlock(m.dataset.bid, true)));
    }

    bindProgressAndResume(stage, p.id, state.readMode);
    $$(".p1-thumb", stage).forEach((el) =>
      el.addEventListener("click", () => openLightbox(el.dataset.src, el.dataset.cap || ""))
    );
    $$(".bh-en", stage).forEach((b) =>
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        const blk = $(`#blk-${b.dataset.bid}`);
        if (blk) blk.classList.toggle("show-en");
      })
    );
    $$(".doc-block", stage).forEach((blk) =>
      blk.addEventListener("click", (e) => {
        if (e.target.closest("button, a, img, .inline-fig-ref, abbr.term-abbr")) return;
        setActiveBlock(blk.dataset.bid, false);
      })
    );

    // Translate Title + Abstract immediately (fast single batch)
    translateHeaderAndAbstract(p);

    // Wire brief & hover & citation clicks
    $("#genAiBriefBtn").addEventListener("click", generateAiBrief);
    $("#copyBriefPromptBtn").addEventListener("click", () => copyGroundedPrompt("请用通俗中文按 1.一句话总结 2.痛点 3.核心方法 4.关键实验数字 5.局限性 总结这篇论文。"));
    $$(".skim-pill", stage).forEach((el) => el.addEventListener("click", () => jumpToBlock(el.dataset.bid)));
    $$(".bh-note", stage).forEach((b) => b.addEventListener("click", () => excerptBlockToNotes(b.dataset.bid)));
    $$(".bh-retrans", stage).forEach((b) => b.addEventListener("click", () => queueTranslate([b.dataset.bid], true)));

    // Inline citation click popover
    $$("a.ltx_ref, cite a", stage).forEach((a) => {
      a.addEventListener("click", (e) => {
        const href = a.getAttribute("href") || "";
        if (!href.startsWith("#")) return;
        e.preventDefault();
        const refKey = href.slice(1);
        const refText = doc.references && doc.references[refKey];
        if (refText) {
          showCitationPopover(refKey, refText, e.clientX, e.clientY);
        } else {
          const targetFig = (doc.blocks || []).find((b) => b.dom_id === refKey || b.id === refKey);
          if (targetFig) jumpToBlock(targetFig.id);
        }
      });
    });

    // Lazy viewport translation (IntersectionObserver)
    if (state.readMode !== "en") {
      setupLazyTranslation();
    }
  }

  // ==================== 3 分钟极速快读视图（Keshav Pass-1 + Ng 图表先看 + 5C 裁决卡） ====================
  async function renderTriageSheet(p, doc) {
    const stage = $("#readerStage");
    stage.classList.remove("pdf-mode", "split-mode");
    const tr = doc.triage || {};
    const estMins = doc.est_minutes || 10;
    const figs = (doc.figures || []).filter((f) => f.img_url);
    const codeHtml = (tr.code_urls || [])
      .map((u) => `<a class="vital-badge accent" href="${esc(u)}" target="_blank" rel="noopener">代码仓库 ↗</a>`)
      .join("");
    const benchHtml = (tr.benchmarks || [])
      .slice(0, 6)
      .map((b) => `<span class="vital-badge">${esc(b)}</span>`)
      .join("");

    // Compact AI Spec & Repro Strip inside Card ① (only shows populated fields!)
    const sp = doc.ai_spec || {};
    const rec = sp.training_recipe || {};
    const repro = sp.repro_audit || {};
    const specCells = [];
    if ((sp.base_models || []).length) {
      specCells.push({ k: "基础模型", v: sp.base_models.slice(0, 3).map((x) => x.val).join(" · "), bid: sp.base_models[0].block_id });
    }
    if ((sp.hardware || []).length) {
      specCells.push({ k: "硬件与集群", v: sp.hardware.slice(0, 3).map((x) => x.val).join(" · "), bid: sp.hardware[0].block_id });
    }
    const stackPrec = [...(sp.parallelism_stack || []).slice(0, 3), ...(sp.precision || []).slice(0, 2)];
    if (stackPrec.length) {
      specCells.push({ k: "并行与精度栈", v: stackPrec.map((x) => x.val).join(" · "), bid: stackPrec[0].block_id });
    }
    const recCost = [
      ...(rec.optimizers || []).slice(0, 1),
      ...(rec.lr || []).slice(0, 1).map((x) => ({ ...x, val: `lr ${x.val}` })),
      ...(sp.compute_cost || []).slice(0, 2),
    ];
    if (recCost.length) {
      specCells.push({ k: "配方与成本", v: recCost.map((x) => x.val).join(" · "), bid: recCost[0].block_id });
    }
    if (repro.total) {
      specCells.push({ k: "复现体检", v: `${repro.passed || 0}/${repro.total} 项通过（点右侧「体检·公式」看详情）`, bid: "" });
    }
    const triageSpecHtml = specCells.length
      ? `<div class="triage-spec-strip">${specCells
          .map(
            (c) =>
              `<div class="ts-cell ${c.bid ? "" : "no-jump"}" ${c.bid ? `data-jump="${esc(c.bid)}"` : ""}><div class="ts-k">${esc(c.k)}</div><div class="ts-v">${esc(c.v)}</div></div>`
          )
          .join("")}</div>`
      : "";

    // Collect snippets to batch-translate into Chinese immediately
    const transItems = [{ id: "tr_title", html: p.title }];
    if (p.abstract) transItems.push({ id: "tr_abs", html: p.abstract });
    (tr.contributions || []).forEach((c, i) => transItems.push({ id: `tr_c_${i}`, html: c.text }));
    (tr.key_numbers || []).forEach((n, i) => transItems.push({ id: `tr_n_${i}`, html: n.text }));
    (tr.conclusions || []).forEach((c, i) => transItems.push({ id: `tr_con_${i}`, html: c.text }));
    (tr.limitations || []).forEach((l, i) => transItems.push({ id: `tr_lim_${i}`, html: l.text }));
    figs.slice(0, 6).forEach((f, i) => {
      if (f.caption) transItems.push({ id: `tr_fig_${i}`, html: f.caption });
    });

    const contribHtml = (tr.contributions || []).length
      ? tr.contributions
          .map(
            (c, i) =>
              `<div class="triage-item" data-jump="${c.block_id}"><div class="ti-zh" id="tr_c_${i}">${esc(c.text)}</div></div>`
          )
          .join("")
      : `<div class="hint-line">未检测到显式贡献列表，可查看上方摘要或下方骨架。</div>`;

    const numbersHtml = (tr.key_numbers || []).length
      ? tr.key_numbers
          .map(
            (n, i) => `
          <div class="triage-item" data-jump="${n.block_id}">
            <div class="ti-deltas">${(n.deltas || []).map((d) => `<span class="anchor-num">${esc(d)}</span>`).join("")}</div>
            <div class="ti-zh" id="tr_n_${i}">${esc(n.text)}</div>
          </div>`
          )
          .join("")
      : `<div class="hint-line">本文未检测到密集量化提升句（可能是综述或纯理论论文）。</div>`;

    const figGridHtml = figs.length
      ? `<div class="triage-fig-grid">${figs
          .slice(0, 6)
          .map(
            (f, i) => `
          <div class="triage-fig-card" data-src="${esc(f.img_url)}" data-cap="${esc(f.caption || "")}">
            <img class="zoomable-img" src="${esc(f.img_url)}" data-cap="${esc(f.caption || "")}" loading="lazy" />
            <div class="tf-cap" id="tr_fig_${i}">${esc(f.caption || "")}</div>
          </div>`
          )
          .join("")}</div>`
      : `<div class="hint-line">本文暂无提取到的独立图表。</div>`;

    const skelHtml = (tr.skeleton || [])
      .map(
        (s) => `
      <div class="skel-row ${s.pass1_skip ? "skip" : ""}" data-sid="${s.id}">
        <div class="skel-head">
          <span>${esc(s.title)} ${s.pass1_skip ? `<span class="vital-badge">一轮可跳过</span>` : ""}</span>
          <div style="display:flex;gap:6px">
            ${s.gists && s.gists.length ? `<button class="btn-text skel-toggle">展开要点</button>` : ""}
            <button class="btn-text accent skel-jump" data-bid="${s.block_id}">去正文 →</button>
          </div>
        </div>
        <div class="skel-gists">
          ${(s.gists || []).map((g) => `<div class="triage-item" data-jump="${g.block_id}"><div class="ti-zh">${esc(g.gist)}</div></div>`).join("")}
        </div>
      </div>`
      )
      .join("");

    const conHtml = (tr.conclusions || []).length
      ? tr.conclusions.map((c, i) => `<div class="triage-item" data-jump="${c.block_id}"><div class="ti-zh" id="tr_con_${i}">${esc(c.text)}</div></div>`).join("")
      : `<div class="hint-line">未检测到独立结论章节。</div>`;

    const limHtml = (tr.limitations || []).length
      ? tr.limitations.map((l, i) => `<div class="triage-item" data-jump="${l.block_id}"><div class="ti-zh" id="tr_lim_${i}">${esc(l.text)}</div></div>`).join("")
      : `<div class="hint-line">未检测到显式局限性声明（建议精读实验设置核实假设）。</div>`;

    stage.innerHTML = `
      <div class="triage-sheet anchors-on">
        <!-- ① 纸面体检 -->
        <section class="triage-card">
          <div class="triage-top-bar">
            <div class="triage-step" style="margin-bottom:0">① 0:00–0:20 · 5C 纸面体检（决定值不值得花时间）</div>
            <button class="btn-ghost tiny" id="triageSpeakBtn" title="使用浏览器原生语音朗读 3 分钟中文要点（免 Key）">🔊 朗读要点</button>
          </div>
          <div class="article-title-zh" id="tr_title" style="font-size:22px;margin-top:8px">${esc(p.title)}</div>
          <div class="article-title-en" style="margin-bottom:8px">${esc(p.title)}</div>
          <div class="vitals-row">
            <span class="vital-badge ok">${esc(tr.category || "学术论文")}</span>
            <span class="vital-badge">精读约 ${estMins} 分钟 → 速读 3 分钟</span>
            <span class="vital-badge">${doc.page_count ? `共 ${doc.page_count} 页 · ` : ""}${figs.length} 张图表</span>
            <span class="vital-badge ${tr.has_ablation ? "ok" : ""}">${tr.has_ablation ? "✓ 含消融实验" : "未见消融词"}</span>
            <span class="vital-badge ${tr.has_limitations ? "ok" : ""}">${tr.has_limitations ? "✓ 披露局限性" : "未单列局限"}</span>
            ${codeHtml}
            ${benchHtml}
          </div>
          ${triageSpecHtml}
        </section>

        <!-- ② 摘要 + 核心贡献 + 亮眼数字 -->
        <section class="triage-card">
          <div class="triage-step">② 0:20–0:55 · 核心问题 · 贡献清单 · 量化提升</div>
          <h3 class="triage-h">中文摘要</h3>
          <p class="ti-zh" id="tr_abs" style="margin-bottom:14px;line-height:1.8">${esc(p.abstract || "暂无摘要")}</p>
          <h3 class="triage-h">核心贡献（点击跳回正文）</h3>
          <div class="triage-list" style="margin-bottom:14px">${contribHtml}</div>
          <h3 class="triage-h">最关键的实验提升数字</h3>
          <div class="triage-list">${numbersHtml}</div>
        </section>

        <!-- ③ 图表先看（Andrew Ng Layer 1） -->
        <section class="triage-card">
          <div class="triage-step">③ 0:55–1:40 · 图表先看走廊（Andrew Ng 第一遍先看图与主表，点击可高清放大）</div>
          ${figGridHtml}
        </section>

        <!-- ④ 论点骨架 + 结论 vs 局限对照 -->
        <section class="triage-card">
          <div class="triage-step">④ 1:40–2:30 · 结论 vs 局限对照（Raff 防忽悠核查）+ 论点骨架</div>
          <div class="triage-two-col" style="margin-bottom:16px">
            <div>
              <h3 class="triage-h">主要结论（Conclusion）</h3>
              <div class="triage-list">${conHtml}</div>
            </div>
            <div>
              <h3 class="triage-h">局限性与边界（Limitations）</h3>
              <div class="triage-list">${limHtml}</div>
            </div>
          </div>
          <h3 class="triage-h">章节论点骨架（Related Work 与 Appendix 一轮默认跳过）</h3>
          <div>${skelHtml}</div>
        </section>

        <!-- ⑤ 5C 快速裁决卡 -->
        <section class="triage-card">
          <div class="triage-step">⑤ 2:30–3:00 · Keshav 5C 快速裁决（自动写入你的阅读笔记）</div>
          <div class="verdict-grid">
            <div class="verdict-group">
              <label>与我相关性</label>
              <div class="verdict-pills" data-vk="rel">
                <button class="vpill active" data-v="高">高</button>
                <button class="vpill" data-v="中">中</button>
                <button class="vpill" data-v="低">低</button>
              </div>
            </div>
            <div class="verdict-group">
              <label>实验可信度</label>
              <div class="verdict-pills" data-vk="cred">
                <button class="vpill active" data-v="扎实">扎实</button>
                <button class="vpill" data-v="一般">一般</button>
                <button class="vpill" data-v="存疑">存疑</button>
              </div>
            </div>
            <div class="verdict-group">
              <label>写作清晰度</label>
              <div class="verdict-pills" data-vk="clar">
                <button class="vpill active" data-v="清晰">清晰</button>
                <button class="vpill" data-v="适中">适中</button>
                <button class="vpill" data-v="晦涩">晦涩</button>
              </div>
            </div>
          </div>
          <input type="text" id="triageTakeaway" class="mini-input" placeholder="用一句话记下这篇论文对你的核心启发（可选）..." />
          <div class="verdict-actions">
            <button class="btn-ghost" id="triageSkipBtn">略过归档（标为已读）</button>
            <button class="btn-secondary" id="triageLaterBtn">留待精读（存笔记）</button>
            <button class="btn-primary" id="triageDeepBtn">值得精读 · 进入静默双语 →</button>
          </div>
        </section>
      </div>`;

    // Wire interactions
    $$(".triage-item[data-jump], .ts-cell[data-jump]", stage).forEach((el) =>
      el.addEventListener("click", () => {
        state.readMode = "quiet";
        localStorage.setItem("pb_rmode", "quiet");
        syncChrome();
        renderReaderView().then(() => setTimeout(() => jumpToBlock(el.dataset.jump, false), 140));
      })
    );
    $$(".skel-toggle", stage).forEach((b) =>
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        const row = b.closest(".skel-row");
        row.classList.toggle("open");
        b.textContent = row.classList.contains("open") ? "收起要点" : "展开要点";
      })
    );
    $$(".skel-jump", stage).forEach((b) =>
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        state.readMode = "quiet";
        localStorage.setItem("pb_rmode", "quiet");
        syncChrome();
        renderReaderView().then(() => setTimeout(() => jumpToBlock(b.dataset.bid, false), 140));
      })
    );
    $$(".verdict-pills .vpill", stage).forEach((b) =>
      b.addEventListener("click", () => {
        const grp = b.closest(".verdict-pills");
        $$(".vpill", grp).forEach((x) => x.classList.toggle("active", x === b));
      })
    );

    const save5c = async (nextStatus, tagAdd, gotoDeep = false) => {
      const pick = (k) => {
        const a = $(`.verdict-pills[data-vk="${k}"] .vpill.active`, stage);
        return a ? a.dataset.v : "";
      };
      const takeaway = ($("#triageTakeaway").value || "").trim();
      const summaryLine = `\n\n### 3分钟速读 5C 结论\n- 类型：${tr.category || "学术论文"}｜相关性：${pick("rel")}｜可信度：${pick("cred")}｜清晰度：${pick("clar")}${takeaway ? `\n- 一句话收获：${takeaway}` : ""}`;
      const curNotes = $("#noteTextarea").value.trim();
      const newNotes = (curNotes + summaryLine).trim();
      $("#noteTextarea").value = newNotes;
      const curTags = (p.tags || []).slice();
      if (tagAdd && !curTags.includes(tagAdd)) curTags.push(tagAdd);
      await api("/api/library/update", {
        method: "POST",
        body: JSON.stringify({ id: p.id, updates: { status: nextStatus, tags: curTags, notes: newNotes } }),
      });
      await loadLibrary();
      toast("✓ 5C 速读结论已存入笔记");
      if (gotoDeep) {
        state.readMode = "quiet";
        localStorage.setItem("pb_rmode", "quiet");
        syncChrome();
        await renderReaderView();
        // Skip already-read abstract, jump smoothly to Method or Section 1
        const methodSec = (doc.sections || []).find((s) => s.role === "method" || s.role === "intro");
        if (methodSec) setTimeout(() => jumpToBlock(methodSec.block_id, false), 160);
      }
    };
    $("#triageSkipBtn").addEventListener("click", () => save5c("done", "略过", false));
    $("#triageLaterBtn").addEventListener("click", () => save5c("todo", "待精读", false));
    $("#triageDeepBtn").addEventListener("click", () => save5c("reading", "精读", true));

    // Zero-key 3-minute audio narration via browser Web Speech API
    const spkBtn = $("#triageSpeakBtn");
    if (spkBtn) {
      spkBtn.addEventListener("click", () => {
        if (!("speechSynthesis" in window)) return toast("当前浏览器不支持原生语音朗读");
        if (window.speechSynthesis.speaking) {
          window.speechSynthesis.cancel();
          spkBtn.textContent = "🔊 朗读要点";
          return;
        }
        const getTxt = (sel) => {
          const el = $(sel, stage);
          return el ? el.textContent.replace(/\s+/g, " ").trim() : "";
        };
        const pieces = [
          `论文标题：${getTxt("#tr_title")}`,
          `摘要：${getTxt("#tr_abs")}`,
          ...$$(".triage-item .ti-zh", stage).slice(0, 6).map((el) => el.textContent.replace(/\s+/g, " ").trim()),
        ].filter(Boolean);
        const utter = new SpeechSynthesisUtterance(pieces.join("。"));
        utter.lang = "zh-CN";
        utter.rate = 1.08;
        utter.onend = () => { spkBtn.textContent = "🔊 朗读要点"; };
        utter.onerror = () => { spkBtn.textContent = "🔊 朗读要点"; };
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(utter);
        spkBtn.textContent = "⏹ 停止朗读";
      });
    }

    // Batch-translate all Triage snippets in chunks of 8 (cached in SQLite, fast!)
    for (let i = 0; i < transItems.length; i += 8) {
      const chunk = transItems.slice(i, i + 8);
      try {
        const res = await api("/api/translate/batch", { method: "POST", body: JSON.stringify({ items: chunk }) });
        for (const [id, zh] of Object.entries(res.translations || {})) {
          const el = $(`#${id}`);
          if (el) el.innerHTML = enrichReadingHtml(zh);
        }
      } catch {
        break;
      }
    }
  }

  function bindProgressAndResume(scrollEl, paperId, modeKey) {
    const track = $("#readProgressTrack");
    const fill = $("#readProgressFill");
    if (!scrollEl || !track || !fill) return;
    track.classList.remove("hidden");
    const storeKey = `pb_scroll_${paperId}_${modeKey}`;
    const saved = Number(localStorage.getItem(storeKey) || 0);
    if (saved > 60) {
      requestAnimationFrame(() => {
        scrollEl.scrollTop = saved;
      });
    }
    let saveT = null;
    scrollEl.onscroll = () => {
      const maxS = Math.max(1, scrollEl.scrollHeight - scrollEl.clientHeight);
      const pct = Math.min(100, Math.max(0, (100 * scrollEl.scrollTop) / maxS));
      fill.style.width = `${pct.toFixed(1)}%`;

      // Live TOC Scroll-Spy (highlight active section as you read!)
      const tocBtns = $$(".toc-item", $("#tocList"));
      if (tocBtns.length && modeKey !== "split") {
        const curY = scrollEl.scrollTop + 140;
        let activeBid = "";
        for (const b of tocBtns) {
          const target = $(`#blk-${b.dataset.bid}`);
          if (target && target.offsetTop <= curY) activeBid = b.dataset.bid;
          else if (target) break;
        }
        tocBtns.forEach((b) => b.classList.toggle("active", b.dataset.bid === activeBid));
      }

      clearTimeout(saveT);
      saveT = setTimeout(() => {
        localStorage.setItem(storeKey, String(Math.round(scrollEl.scrollTop)));
      }, 250);
    };
  }

  // ==================== Lightbox 高清看图 ====================
  const lb = { list: [], idx: 0, zoom: 100 };

  function openLightbox(src, caption = "") {
    const imgs = $$(".zoomable-img", $("#readerStage"));
    lb.list = imgs.map((im) => ({ src: im.getAttribute("src"), cap: im.dataset.cap || im.alt || "" }));
    lb.idx = Math.max(0, lb.list.findIndex((x) => x.src === src));
    if (!lb.list.length) lb.list = [{ src, cap: caption }];
    lb.zoom = 100;
    renderLightbox();
    $("#lightboxBackdrop").classList.remove("hidden");
  }

  function renderLightbox() {
    const item = lb.list[lb.idx];
    if (!item) return;
    $("#lightboxImg").src = item.src;
    $("#lightboxImg").style.transform = `scale(${lb.zoom / 100})`;
    $("#lbZoomVal").textContent = `${lb.zoom}%`;
    $("#lightboxCap").textContent = `${lb.idx + 1} / ${lb.list.length}${item.cap ? " · " + item.cap : ""}`;
  }

  // ==================== 文内查找 (⌘F) ====================
  const finder = { matches: [], idx: -1 };

  function openFindBar() {
    if (!state.currentPaper || state.readMode === "pdf") return toast("请先切到双语/中文/左图右译视图查找");
    $("#findBar").classList.remove("hidden");
    $("#findInput").focus();
    $("#findInput").select();
  }

  function runInPaperFind() {
    const q = ($("#findInput").value || "").trim().toLowerCase();
    finder.matches = [];
    finder.idx = -1;
    if (!q) {
      $("#findCount").textContent = "0/0";
      return;
    }
    const candidates = $$("#readerStage .doc-block, #readerStage .page-sync-para");
    for (const el of candidates) {
      if ((el.textContent || "").toLowerCase().includes(q)) {
        finder.matches.push(el);
      }
    }
    if (!finder.matches.length) {
      $("#findCount").textContent = "0/0";
      return;
    }
    stepFind(1);
  }

  function stepFind(delta) {
    if (!finder.matches.length) return;
    finder.idx = (finder.idx + delta + finder.matches.length) % finder.matches.length;
    $("#findCount").textContent = `${finder.idx + 1}/${finder.matches.length}`;
    const el = finder.matches[finder.idx];
    el.scrollIntoView({ behavior: "smooth", block: "center" });
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1200);
  }

  // ==================== 导出 Markdown 笔记 / 同步 Obsidian（含 YAML 与原文深链） ====================
  function buildPaperMarkdown() {
    const p = state.currentPaper;
    if (!p) return "";
    const sp = (state.currentDoc && state.currentDoc.ai_spec) || {};
    const repro = sp.repro_audit || {};
    const arts = sp.artifacts || {};
    const baseLink = `${window.location.origin}/#paper=${encodeURIComponent(p.id)}`;
    const yamlTags = (p.tags || []).map((t) => `"${String(t).replace(/"/g, "")}"`).join(", ");
    const frontmatter = [
      "---",
      `title: "${String(p.title || "").replace(/"/g, "'")}"`,
      `year: ${p.year || ""}`,
      `venue: "${String(p.venue || p.source || "").replace(/"/g, "'")}"`,
      `tags: [${yamlTags}]`,
      repro.total ? `repro_score: "${repro.passed}/${repro.total}"` : "",
      (arts.github || []).length ? `code_url: "${arts.github[0]}"` : "",
      `paperbox_link: "${baseLink}"`,
      "---",
      "",
    ].filter((x) => x !== "");

    const parts = [
      ...frontmatter,
      `# ${p.title}`,
      "",
      `- **年份**：${p.year || "未知"}`,
      `- **来源**：${p.venue || p.source || ""}`,
      p.authors && p.authors.length ? `- **作者**：${p.authors.join(", ")}` : "",
      p.url ? `- **原文链接**：${p.url}` : "",
      `- **纸阅深链**：[在纸阅中打开原文](${baseLink})`,
      p.tags && p.tags.length ? `- **标签**：${p.tags.map((t) => "#" + t).join(" ")}` : "",
      "",
    ];
    if (state.aiBrief && state.aiBrief.content) {
      parts.push("## AI 精读卡片", "", state.aiBrief.content, "");
    } else if (p.abstract) {
      parts.push("## 摘要", "", p.abstract, "");
    }
    const specLines = [];
    if ((sp.base_models || []).length) specLines.push(`- **基础模型**：${sp.base_models.map((x) => x.val).join(" · ")}`);
    if ((sp.hardware || []).length) specLines.push(`- **硬件集群**：${sp.hardware.map((x) => x.val).join(" · ")}`);
    if ((sp.parallelism_stack || []).length) specLines.push(`- **并行/推理栈**：${sp.parallelism_stack.map((x) => x.val).join(" · ")}`);
    if ((sp.precision || []).length) specLines.push(`- **数值精度**：${sp.precision.map((x) => x.val).join(" · ")}`);
    if ((sp.benchmarks || []).length) specLines.push(`- **评测基准**：${sp.benchmarks.map((x) => x.val).join(" · ")}`);
    if (repro.total) specLines.push(`- **复现体检**：${repro.passed}/${repro.total} 项通过`);
    if (specLines.length) {
      parts.push("## AI 实验配置与复现体检", "", ...specLines, "");
    }
    // Turn [§b12] excerpt markers into clickable PaperBox deep links for Obsidian!
    const rawNotes = ($("#noteTextarea").value || "").trim().replace(
      /\[§(b\d+)\]/g,
      (_m, bid) => `[§${bid}](${baseLink}&block=${bid})`
    );
    parts.push("## 阅读笔记与摘录", "", rawNotes || "（暂无笔记）", "");
    if (p.citations_fmt && p.citations_fmt.bibtex) {
      parts.push("## BibTeX 引用", "", "```bibtex", p.citations_fmt.bibtex, "```", "");
    }
    return parts.filter((x) => x !== null).join("\n");
  }

  function exportNotesMarkdown() {
    const p = state.currentPaper;
    if (!p) return;
    const blob = new Blob([buildPaperMarkdown()], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    const safeName = (p.title || "paper").replace(/[\\/:*?"<>|]+/g, "_").slice(0, 60);
    a.download = `${safeName}-笔记.md`;
    a.click();
    URL.revokeObjectURL(a.href);
    toast("✓ 已导出 Markdown 笔记");
  }

  async function syncToObsidian() {
    const p = state.currentPaper;
    if (!p) return;
    if (!state.aiConfig || !state.aiConfig.obsidian_vault) {
      openAiModal();
      return toast("请先填写本地 Obsidian Vault 路径");
    }
    const res = await api("/api/library/sync_obsidian", {
      method: "POST",
      body: JSON.stringify({ id: p.id, markdown: buildPaperMarkdown() }),
    });
    if (res.ok) toast(`✓ 已同步到 Obsidian：${res.path}`);
    else toast(res.error || "同步失败");
  }

  function applyFontSize() {
    localStorage.setItem("pb_font_size", String(state.fontSize));
    const art = $("#paperArticle");
    if (art) art.style.setProperty("--read-font", `${state.fontSize}px`);
    $$(".page-sync-para .sp-zh").forEach((el) => {
      el.style.fontSize = `${state.fontSize - 0.5}px`;
    });
  }

  async function renderPageLockedSplitView(paper) {
    const stage = $("#readerStage");
    stage.classList.remove("pdf-mode");
    stage.classList.add("split-mode");
    stage.innerHTML = `<div class="loading-stage"><h3>正在按页对齐原版 PDF 与对应中文内容...</h3><p class="hint-line">每一页左侧原版 PDF 与右侧该页中文严格逐页一一对应，绝不错位。</p></div>`;

    let pagesDoc = state.currentPagesDoc;
    if (!pagesDoc) {
      const res = await api("/api/paper/pdf_pages", { method: "POST", body: JSON.stringify({ paper }) });
      if (!res.ok || !res.pages_doc) {
        stage.classList.remove("split-mode");
        stage.innerHTML = `<div class="welcome-stage"><h3>无法进入左图右译</h3><p>${esc(res.error || "该论文暂无本地 PDF")}</p></div>`;
        return;
      }
      state.currentPaper = res.paper;
      state.currentPagesDoc = res.pages_doc;
      pagesDoc = res.pages_doc;
      syncChrome();
    }

    const pages = pagesDoc.pages || [];
    const aspect = pagesDoc.aspect_ratio || 1.294;
    const totalPages = pages.length;

    // Update TOC to page-synced jump items
    $("#tocList").innerHTML = pages
      .map(
        (pg) =>
          `<button class="toc-item" data-pg="${pg.page}">第 ${pg.page} 页${pg.heading ? " · " + esc(pg.heading.slice(0, 22)) : ""}</button>`
      )
      .join("");
    $$(".toc-item", $("#tocList")).forEach((b) =>
      b.addEventListener("click", () => {
        const row = $(`#page-row-${b.dataset.pg}`);
        if (row) row.scrollIntoView({ behavior: "smooth", block: "start" });
      })
    );

    const rowsHtml = pages
      .map((pg) => {
        const parasHtml = pg.paragraphs.length
          ? pg.paragraphs
              .map((pr) => {
                if (pr.kind === "meta") {
                  return `<div class="page-sync-para is-meta" id="blk-${pr.id}"><div class="sp-meta">${pr.html}</div></div>`;
                }
                const zh = state.translations[pr.id] || "";
                return `
                <div class="page-sync-para ${pr.is_heading ? "is-head" : pr.kind === "caption" ? "is-caption" : ""}" id="blk-${pr.id}" data-bid="${pr.id}" data-skim="${pr.skim_tag || ""}" data-sptrans="1">
                  <div class="sp-en">${pr.html}</div>
                  <div class="sp-zh ${zh ? "" : "pending"}" id="zh-${pr.id}">${zh ? enrichReadingHtml(zh) : "翻译本页中..."}</div>
                </div>`;
              })
              .join("")
          : `<div class="hint-line">本页主要为图表或空白页，请直接查看左侧原版图。</div>`;

        return `
        <div class="page-sync-row" id="page-row-${pg.page}" data-page="${pg.page}">
          <div class="page-sync-left">
            <div class="pdf-page-card" data-page="${pg.page}" data-src="${esc(pg.img_url)}" style="aspect-ratio:1/${aspect}">
              <div class="pdf-page-placeholder">第 ${pg.page} 页原图加载中...</div>
              <span class="pdf-page-badge">第 ${pg.page} / ${totalPages} 页</span>
            </div>
          </div>
          <div class="page-sync-right">
            <div class="page-sync-head">
              <span>第 ${pg.page} 页 · 对应中文译文（与左侧完全同页）</span>
              <span class="hint-line">${pg.paragraphs.length} 段</span>
            </div>
            ${parasHtml}
          </div>
        </div>`;
      })
      .join("");

    const rightCls = state.splitRightMode === "zh" ? "split-zh-only" : "";
    const skimCls = `${state.skimOn ? "skim-on" : ""} ${state.anchorsOn ? "anchors-on" : ""}`;
    stage.innerHTML = `
      <div class="split-toolbar">
        <div style="display:flex;align-items:center;gap:10px">
          <span class="mono" id="splitPageIndicator">第 1 / ${totalPages} 页 · 逐页严格对齐</span>
          <select class="mini-select" id="splitJumpSelect" title="快速跳页">
            ${pages.map((pg) => `<option value="${pg.page}">跳到第 ${pg.page} 页${pg.heading ? " - " + esc(pg.heading.slice(0, 18)) : ""}</option>`).join("")}
          </select>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          <button class="btn-ghost tiny ${state.splitRightMode === "zh" ? "active-btn" : ""}" id="splitZhOnlyBtn">右侧仅中文</button>
          <button class="btn-ghost tiny ${state.splitRightMode === "bilingual" ? "active-btn" : ""}" id="splitBiBtn">右侧中英对照</button>
        </div>
      </div>
      <div class="split-unified-scroll ${rightCls} ${skimCls}" id="splitUnifiedScroll">${rowsHtml}</div>`;

    const scrollBox = $("#splitUnifiedScroll");
    bindProgressAndResume(scrollBox, paper.id, "split");
    $("#splitJumpSelect").addEventListener("change", (e) => {
      const row = $(`#page-row-${e.target.value}`);
      if (row) row.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    $("#splitZhOnlyBtn").addEventListener("click", () => {
      state.splitRightMode = "zh";
      scrollBox.classList.add("split-zh-only");
      $("#splitZhOnlyBtn").classList.add("active-btn");
      $("#splitBiBtn").classList.remove("active-btn");
    });
    $("#splitBiBtn").addEventListener("click", () => {
      state.splitRightMode = "bilingual";
      scrollBox.classList.remove("split-zh-only");
      $("#splitBiBtn").classList.add("active-btn");
      $("#splitZhOnlyBtn").classList.remove("active-btn");
    });

    // Update current page indicator on scroll
    scrollBox.addEventListener(
      "scroll",
      () => {
        const rows = $$(".page-sync-row", scrollBox);
        const top = scrollBox.scrollTop + 120;
        let cur = 1;
        for (const r of rows) {
          if (r.offsetTop <= top) cur = Number(r.dataset.page);
          else break;
        }
        const ind = $("#splitPageIndicator");
        if (ind) ind.textContent = `第 ${cur} / ${totalPages} 页 · 逐页严格对齐`;
        const sel = $("#splitJumpSelect");
        if (sel && Number(sel.value) !== cur) sel.value = String(cur);
      },
      { passive: true }
    );

    // Build flat lookup map for split page paragraphs
    const paraMap = {};
    for (const pg of pages) {
      for (const pr of pg.paragraphs) paraMap[pr.id] = pr;
    }

    // Lazy load PDF page PNGs + lazy translate each visible page's paragraphs together!
    const splitQueue = [];
    let splitTimer = null;
    const flushSplitTrans = async () => {
      if (!splitQueue.length) return;
      const ids = splitQueue.splice(0, 6);
      const items = ids.map((id) => ({ id, html: paraMap[id].html })).filter((x) => x.html);
      if (!items.length) return;
      try {
        const res = await api("/api/translate/batch", { method: "POST", body: JSON.stringify({ items }) });
        for (const [bid, zhHtml] of Object.entries(res.translations || {})) {
          state.translations[bid] = zhHtml;
          state.translatingSet.delete(bid);
          const el = $(`#zh-${bid}`);
          if (el) {
            el.classList.remove("pending");
            el.innerHTML = enrichReadingHtml(zhHtml);
          }
        }
      } catch {
        ids.forEach((id) => state.translatingSet.delete(id));
      }
      if (splitQueue.length) setTimeout(flushSplitTrans, 100);
    };

    observer = new IntersectionObserver(
      (entries) => {
        for (const en of entries) {
          if (!en.isIntersecting) continue;
          const row = en.target;
          // 1. Load left PDF page PNG (click opens Lightbox zoom!)
          const card = $(".pdf-page-card", row);
          if (card && !card.dataset.loaded) {
            card.dataset.loaded = "1";
            const img = document.createElement("img");
            img.className = "zoomable-img";
            img.src = card.dataset.src;
            img.dataset.cap = `第 ${card.dataset.page} 页原版 PDF`;
            img.alt = `第 ${card.dataset.page} 页`;
            img.title = "点击放大查看本页原图";
            img.onload = () => {
              const ph = $(".pdf-page-placeholder", card);
              if (ph) ph.replaceWith(img);
            };
          }
          // 2. Queue right-side paragraphs of this exact page for Chinese translation
          const pEls = $$('[data-sptrans="1"]', row);
          for (const pe of pEls) {
            const bid = pe.dataset.bid;
            if (bid && !state.translations[bid] && !state.translatingSet.has(bid)) {
              state.translatingSet.add(bid);
              splitQueue.push(bid);
            }
          }
          clearTimeout(splitTimer);
          splitTimer = setTimeout(flushSplitTrans, 60);
        }
      },
      { root: scrollBox, rootMargin: "700px 0px" }
    );
    $$(".page-sync-row", scrollBox).forEach((r) => observer.observe(r));
  }

  async function translateHeaderAndAbstract(p) {
    const batch = [{ id: "__title__", html: p.title }];
    if (p.abstract && !state.aiBrief) batch.push({ id: "__abstract__", html: p.abstract });
    try {
      const res = await api("/api/translate/batch", { method: "POST", body: JSON.stringify({ items: batch }) });
      const tr = res.translations || {};
      if (tr["__title__"] && $("#zhTitleText")) $("#zhTitleText").innerHTML = tr["__title__"];
      if (tr["__abstract__"] && $("#zhAbstractText")) $("#zhAbstractText").innerHTML = tr["__abstract__"];
    } catch {
      if ($("#zhAbstractText")) $("#zhAbstractText").textContent = p.abstract || "暂无摘要";
    }
  }

  function setupLazyTranslation() {
    const targets = $$('.doc-block[data-trans="1"]', $("#docBlocks"));
    const scrollRoot = $("#splitTextPane") || $("#readerStage");
    observer = new IntersectionObserver(
      (entries) => {
        const visibleIds = [];
        for (const en of entries) {
          if (en.isIntersecting) {
            const bid = en.target.dataset.bid;
            if (bid && !state.translations[bid] && !state.translatingSet.has(bid)) {
              visibleIds.push(bid);
            }
          }
        }
        if (visibleIds.length) queueTranslate(visibleIds, false);
      },
      { root: scrollRoot, rootMargin: "350px 0px" }
    );
    targets.forEach((el) => observer.observe(el));
  }

  function queueTranslate(blockIds, force = false) {
    for (const bid of blockIds) {
      if (!force && (state.translations[bid] || state.translatingSet.has(bid))) continue;
      if (!state.pendingQueue.includes(bid)) state.pendingQueue.push(bid);
    }
    clearTimeout(flushTimer);
    flushTimer = setTimeout(flushTranslateQueue, 80);
  }

  async function flushTranslateQueue() {
    if (!state.pendingQueue.length || !state.currentDoc) return;
    const batchIds = state.pendingQueue.splice(0, 6);
    const blockMap = Object.fromEntries((state.currentDoc.blocks || []).map((b) => [b.id, b]));
    const items = [];
    for (const bid of batchIds) {
      const b = blockMap[bid];
      if (!b) continue;
      state.translatingSet.add(bid);
      items.push({ id: bid, html: b.type === "figure" ? b.caption_html || b.text : b.html });
    }
    if (!items.length) return;

    try {
      const res = await api("/api/translate/batch", {
        method: "POST",
        body: JSON.stringify({
          items,
          paper_id: state.currentPaper ? state.currentPaper.id : "",
          paper_title: state.currentPaper ? state.currentPaper.title : "",
          glossary: (state.currentDoc && state.currentDoc.acronyms) || {},
        }),
      });
      const tr = res.translations || {};
      const failedSet = new Set(res.failed_ids || []);
      for (const [bid, zhHtml] of Object.entries(tr)) {
        state.translatingSet.delete(bid);
        const el = $(`#zh-${bid}`);
        if (failedSet.has(bid)) {
          if (el) {
            el.classList.remove("pending");
            el.innerHTML = `${esc(zhHtml)}<button type="button" class="retry-trans-btn" data-rbid="${esc(bid)}">翻译暂限流 · 点此重试</button>`;
          }
          continue;
        }
        state.translations[bid] = zhHtml;
        if (el) {
          el.classList.remove("pending");
          el.innerHTML = enrichReadingHtml(zhHtml);
        }
      }
    } catch {
      batchIds.forEach((bid) => state.translatingSet.delete(bid));
    }

    if (state.pendingQueue.length) {
      setTimeout(flushTranslateQueue, 120);
    }
  }

  async function translateAllBlocks() {
    let allItems = [];
    if (state.readMode === "split" && state.currentPagesDoc) {
      for (const pg of state.currentPagesDoc.pages || []) {
        for (const pr of pg.paragraphs || []) {
          if (pr.kind !== "meta" && !state.translations[pr.id]) allItems.push({ id: pr.id, html: pr.html });
        }
      }
    } else if (state.currentDoc) {
      for (const b of state.currentDoc.blocks || []) {
        if ((b.type === "paragraph" || b.type === "heading" || (b.type === "figure" && b.text && !b.is_pdf_page)) && !state.translations[b.id]) {
          allItems.push({ id: b.id, html: b.type === "figure" ? b.caption_html || b.text : b.html });
        }
      }
    }
    if (!allItems.length) return toast("全文已经翻译并缓存完毕 ✓");

    const btn = $("#translateAllBtn");
    btn.disabled = true;
    const total = allItems.length;
    let done = 0;

    for (let i = 0; i < allItems.length; i += 6) {
      if (!state.currentPaper) break;
      const items = allItems.slice(i, i + 6);
      btn.textContent = `翻译中 ${done}/${total}`;
      try {
        const res = await api("/api/translate/batch", { method: "POST", body: JSON.stringify({ items }) });
        for (const [bid, zhHtml] of Object.entries(res.translations || {})) {
          state.translations[bid] = zhHtml;
          const el = $(`#zh-${bid}`);
          if (el) {
            el.classList.remove("pending");
            el.innerHTML = enrichReadingHtml(zhHtml);
          }
        }
      } catch {
        break;
      }
      done += items.length;
    }
    btn.disabled = false;
    btn.textContent = "全文翻译";
    toast("✓ 全文翻译完成并已本地缓存");
  }

  function jumpToBlock(bid, recordReturn = true) {
    if (recordReturn) pushJumpReturn();
    if (state.readMode === "pdf") {
      state.readMode = "quiet";
      localStorage.setItem("pb_rmode", "quiet");
      syncChrome();
      renderReaderView().then(() => setTimeout(() => jumpToBlock(bid, false), 150));
      return;
    }
    const el = $(`#blk-${bid}`);
    if (!el) return;
    setActiveBlock(bid, true);
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1400);
  }

  // ==================== AI 深度精读卡 & 伴读问答 ====================
  async function generateAiBrief() {
    if (!state.currentPaper) return;
    if (!state.aiConfig || !state.aiConfig.has_key) {
      openAiModal();
      return toast("请先填入 DeepSeek / Kimi / OpenAI / Ollama 配置");
    }
    const btn = $("#genAiBriefBtn");
    btn.disabled = true;
    btn.textContent = "AI 精读生成中...";
    try {
      const res = await api("/api/ai/brief", {
        method: "POST",
        body: JSON.stringify({ id: state.currentPaper.id, paper: state.currentPaper, force: !!state.aiBrief }),
      });
      if (!res.ok) throw new Error(res.error || "生成失败");
      state.aiBrief = { model: res.model, content: res.content };
      renderReaderView();
      toast("✓ AI 中文精读卡已生成并缓存");
    } catch (e) {
      toast(e.message);
    } finally {
      btn.disabled = false;
    }
  }

  async function askPaperQuestion(q) {
    const question = q.trim();
    if (!question) return;
    if (state.askScope === "paper" && !state.currentPaper) return;
    openDrawer("ask");

    const feed = $("#chatFeed");
    const empty = $(".chat-empty", feed);
    if (empty) empty.remove();

    const scopeLabel = state.askScope === "library" ? "【全书架】" : "";
    feed.insertAdjacentHTML("beforeend", `<div class="chat-msg user">${scopeLabel}${esc(question)}</div>`);
    const thinkingId = `think-${Date.now()}`;
    feed.insertAdjacentHTML(
      "beforeend",
      `<div class="chat-msg ai" id="${thinkingId}">${state.askScope === "library" ? "正在检索全书架多篇论文证据并综合分析..." : "正在结合论文全文分析..."}</div>`
    );
    feed.scrollTop = feed.scrollHeight;

    if (state.askScope === "library") {
      try {
        const res = await api("/api/ai/ask_library", {
          method: "POST",
          body: JSON.stringify({ question, history: state.chatHistory }),
        });
        const box = $(`#${thinkingId}`);
        if (res.needs_key && res.prompt_pack) {
          copyText(res.prompt_pack, "未配 AI Key，已复制全书架检索提问包");
          box.textContent = `未配置 AI Key：已通过本地 FTS5 检索到 ${(res.hits || []).length} 条相关原文片段并复制到剪贴板，直接粘贴给任意 AI 即可。`;
          return;
        }
        if (!res.ok) throw new Error(res.error || "全书架问答失败");
        state.chatHistory.push({ role: "user", content: question }, { role: "assistant", content: res.answer });
        const htmlAns = esc(res.answer).replace(
          /\[§([^:\]]+):([^\]]+)\]/g,
          `<span class="sec-jump cross-jump" data-pid="$1" data-bid="$2">§$2</span>`
        );
        box.innerHTML = htmlAns;
        $$(".cross-jump", box).forEach((s) =>
          s.addEventListener("click", async () => {
            const target = state.library.find((x) => x.id === s.dataset.pid);
            if (target) {
              await openPaper(target);
              if (s.dataset.bid && s.dataset.bid !== "__meta__") setTimeout(() => jumpToBlock(s.dataset.bid, false), 180);
            }
          })
        );
        feed.scrollTop = feed.scrollHeight;
      } catch (e) {
        const box = $(`#${thinkingId}`);
        if (box) box.textContent = `出错了：${e.message}`;
      }
      return;
    }

    if (!state.aiConfig || !state.aiConfig.has_key) {
      const box = $(`#${thinkingId}`);
      if (box) box.remove();
      openAiModal();
      return toast("先填个 AI Key，或点下方一键复制带全文提问包");
    }

    try {
      const res = await api("/api/ai/ask", {
        method: "POST",
        body: JSON.stringify({
          id: state.currentPaper.id,
          paper: state.currentPaper,
          question,
          history: state.chatHistory,
        }),
      });
      if (!res.ok) throw new Error(res.error || "问答失败");
      state.chatHistory.push({ role: "user", content: question }, { role: "assistant", content: res.answer });
      const htmlAns = esc(res.answer).replace(
        /\[§(b\d+)\]/g,
        `<span class="sec-jump" data-bid="$1">§$1</span>`
      );
      const box = $(`#${thinkingId}`);
      box.innerHTML = htmlAns;
      $$(".sec-jump", box).forEach((s) => s.addEventListener("click", () => jumpToBlock(s.dataset.bid)));
      feed.scrollTop = feed.scrollHeight;
    } catch (e) {
      const box = $(`#${thinkingId}`);
      if (box) box.textContent = `出错了：${e.message}`;
    }
  }

  function copyGroundedPrompt(question) {
    if (!state.currentPaper) return;
    const p = state.currentPaper;
    const blocks = (state.currentDoc && state.currentDoc.blocks) || [];
    const snippet = blocks
      .slice(0, 28)
      .map((b) => b.text)
      .filter(Boolean)
      .join("\n\n")
      .slice(0, 12000);
    const full = `${question}\n\n标题：${p.title}\n摘要：${p.abstract || ""}\n\n正文节选：\n${snippet}`;
    copyText(full, "已复制带论文上下文的提问包，可直接贴给任意 AI");
  }

  // ==================== 划词浮动栏 & 摘录 ====================
  function showPopover(title, body, x, y) {
    const pop = $("#quickPopover");
    $("#popTitle").textContent = title;
    $("#popBody").textContent = body;
    pop.classList.remove("hidden");
    const left = Math.min(window.innerWidth - 400, Math.max(12, x - 40));
    const top = Math.min(window.innerHeight - 280, Math.max(60, y + 14));
    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  }

  function hideSelectionUI() {
    $("#selToolbar").classList.add("hidden");
  }

  function excerptBlockToNotes(bid) {
    if (!state.currentDoc) return;
    const b = (state.currentDoc.blocks || []).find((x) => x.id === bid);
    if (!b) return;
    const zh = state.translations[bid] ? state.translations[bid].replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim() : "";
    const snippet = `\n\n> [§${bid}] ${b.text}${zh ? `\n> 译：${zh}` : ""}`;
    $("#noteTextarea").value = ($("#noteTextarea").value + snippet).trim();
    openDrawer("notes");
    scheduleNoteSave();
    toast("✓ 已摘录到阅读笔记");
  }

  function openDrawer(tab) {
    state.drawerOpen = true;
    $("#notesDrawer").classList.remove("hidden");
    $$(".dtab").forEach((b) => b.classList.toggle("active", b.dataset.dtab === tab));
    $$(".drawer-pane").forEach((p) => p.classList.toggle("active", p.id === `dpane-${tab}`));
  }

  // ==================== 本地 PDF 单文件 / 批量 / 整个文件夹导入 ====================
  async function uploadPdfFile(file, folderId = "", autoOpen = true) {
    if (!file || !file.name.toLowerCase().endsWith(".pdf")) return null;
    const qs = new URLSearchParams({ filename: file.name });
    if (folderId) qs.set("folder_id", folderId);
    const res = await fetch(`/api/library/upload?${qs.toString()}`, {
      method: "POST",
      headers: { "Content-Type": "application/pdf" },
      body: file,
    });
    const data = await res.json();
    if (!res.ok || !data.ok) return null;
    if (autoOpen) {
      await loadLibrary();
      switchMode("library");
      openPaper(data.paper);
    }
    return data.paper;
  }

  async function importPdfBatch(fileList, autoCreateFolderName = "") {
    const pdfs = Array.from(fileList || []).filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (!pdfs.length) return toast("所选内容中没有找到 PDF 文件");

    let folderId = state.activeFolderId !== "ALL" && state.activeFolderId !== "NONE" ? state.activeFolderId : "";
    // If importing a local folder (webkitRelativePath present), auto-create a matching bookshelf folder!
    let folderName = autoCreateFolderName;
    if (!folderName && pdfs[0].webkitRelativePath) {
      folderName = pdfs[0].webkitRelativePath.split("/")[0] || "";
    }
    if (folderName) {
      const fres = await api("/api/folders/create", { method: "POST", body: JSON.stringify({ name: folderName }) });
      if (fres.ok && fres.folder) folderId = fres.folder.id;
    }

    let okCount = 0;
    let firstPaper = null;
    for (let i = 0; i < pdfs.length; i++) {
      toast(`正在导入 PDF (${i + 1}/${pdfs.length})：${pdfs[i].name.slice(0, 26)}...`);
      const p = await uploadPdfFile(pdfs[i], folderId, false);
      if (p) {
        okCount++;
        if (!firstPaper) firstPaper = p;
      }
    }
    if (folderId) state.activeFolderId = folderId;
    await loadLibrary();
    switchMode("library");
    toast(`✓ 成功导入 ${okCount} 篇 PDF${folderName ? ` 到「${folderName}」` : ""}`);
    if (firstPaper && okCount === 1) openPaper(firstPaper);
  }

  let noteTimer = null;
  function scheduleNoteSave() {
    if (!state.currentPaper) return;
    $("#noteSaveHint").textContent = "保存中...";
    clearTimeout(noteTimer);
    noteTimer = setTimeout(async () => {
      const tags = $("#noteTagsInput").value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
      const notes = $("#noteTextarea").value;
      const res = await api("/api/library/update", {
        method: "POST",
        body: JSON.stringify({ id: state.currentPaper.id, updates: { tags, notes } }),
      });
      if (res.ok && res.paper) {
        state.currentPaper = res.paper;
        $("#noteSaveHint").textContent = "已保存 ✓";
        await loadLibrary();
      }
    }, 350);
  }

  // ==================== AI 设置弹窗 ====================
  function openAiModal() {
    const cfg = state.aiConfig;
    if (!cfg) return;
    $("#cfgBaseUrl").value = cfg.base_url || "";
    $("#cfgModel").value = cfg.model || "";
    $("#cfgApiKey").value = cfg.masked_key || "";
    $("#cfgUseLlmTrans").checked = !!cfg.use_llm_translate;
    if ($("#cfgObsidianVault")) $("#cfgObsidianVault").value = cfg.obsidian_vault || "";
    $("#llmPresetRow").innerHTML = Object.entries(cfg.presets || {})
      .map(([k, v]) => `<button type="button" class="chip preset-btn" data-p="${k}">${esc(v.label)}</button>`)
      .join("");
    $$(".preset-btn", $("#llmPresetRow")).forEach((b) =>
      b.addEventListener("click", () => {
        const p = cfg.presets[b.dataset.p];
        $("#cfgBaseUrl").value = p.base_url;
        $("#cfgModel").value = p.model;
        $("#llmPresetRow").dataset.selected = b.dataset.p;
      })
    );
    $("#llmPresetRow").dataset.selected = cfg.provider || "deepseek";
    $("#aiModalBackdrop").classList.remove("hidden");
  }

  // ==================== 事件绑定 ====================
  function bindEvents() {
    $$(".mode-tab").forEach((b) => b.addEventListener("click", () => switchMode(b.dataset.mode)));
    // 搜索时如果侧栏收起了，自动展开展示结果
    $("#searchForm").addEventListener("submit", (e) => {
      e.preventDefault();
      if (state.sidebarCollapsed) toggleSidebar(false);
      runSearch();
    });
    ["#filterSource", "#filterSort", "#filterYears"].forEach((s) =>
      $(s).addEventListener("change", () => {
        if ($("#searchInput").value.trim()) runSearch();
      })
    );
    $$(".chip").forEach((c) => c.addEventListener("click", () => runSearch(c.dataset.q)));
    let ftsTimer = null;
    $("#libSearchInput").addEventListener("input", () => {
      renderList();
      const q = ($("#libSearchInput").value || "").trim().toLowerCase();
      clearTimeout(ftsTimer);
      if (q.length < 2) {
        state.ftsHits = [];
        state.ftsQuery = "";
        return;
      }
      ftsTimer = setTimeout(async () => {
        try {
          const res = await api(`/api/library/search?q=${encodeURIComponent(q)}`);
          state.ftsQuery = q;
          state.ftsHits = res.hits || [];
          if (state.mode === "library") renderList();
        } catch {
          // ignore
        }
      }, 220);
    });
    $$("#libStatusPills .pill[data-st]").forEach((b) =>
      b.addEventListener("click", () => {
        state.libStatusFilter = b.dataset.st;
        $$("#libStatusPills .pill[data-st]").forEach((x) => x.classList.toggle("active", x === b));
        renderList();
      })
    );
    $("#toggleCompareModeBtn").addEventListener("click", () => setCompareMode(!state.compareMode));
    $("#cancelCompareBtn").addEventListener("click", () => setCompareMode(false));
    $("#runCompareBtn").addEventListener("click", openCompareView);
    // Aa 排版与护眼主题浮窗
    $("#aaBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      $("#aaPopover").classList.toggle("hidden");
    });
    $$("#themeSwatches .swatch-btn").forEach((b) =>
      b.addEventListener("click", () => {
        state.theme = b.dataset.th;
        applyTheme();
      })
    );
    $$("#fontFaceRow .aa-pill").forEach((b) =>
      b.addEventListener("click", () => {
        state.fontFace = b.dataset.face;
        applyTypography();
      })
    );
    $$("#measureRow .aa-pill").forEach((b) =>
      b.addEventListener("click", () => {
        state.measure = Number(b.dataset.mw);
        applyTypography();
      })
    );
    $("#fontResetBtn").addEventListener("click", () => {
      state.fontSize = 17;
      applyTypography();
    });
    $("#toggleFocusBtn").addEventListener("click", () => {
      state.focusDim = !state.focusDim;
      $("#toggleFocusBtn").classList.toggle("active-btn", state.focusDim);
      applyTypography();
      toast(state.focusDim ? "已开启专注聚光灯（按 J/K 逐段移动）" : "已关闭聚光灯");
    });
    $("#returnJumpBtn").addEventListener("click", popJumpReturn);
    $("#importMenuBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      $("#importMenu").classList.toggle("hidden");
    });
    $("#importFilesBtn").addEventListener("click", () => {
      $("#importMenu").classList.add("hidden");
      $("#pdfUploadInput").click();
    });
    $("#importFolderBtn").addEventListener("click", () => {
      $("#importMenu").classList.add("hidden");
      $("#folderUploadInput").click();
    });
    $("#importBibBtn").addEventListener("click", () => {
      $("#importMenu").classList.add("hidden");
      $("#bibUploadInput").click();
    });
    $("#bibUploadInput").addEventListener("change", async (e) => {
      const f = e.target.files && e.target.files[0];
      e.target.value = "";
      if (!f) return;
      const text = await f.text();
      const folderName = f.name.replace(/\.(bib|txt)$/i, "");
      const res = await api("/api/library/import_bib", {
        method: "POST",
        body: JSON.stringify({ bibtex: text, folder_name: folderName }),
      });
      if (res.ok) {
        if (res.folder_id) state.activeFolderId = res.folder_id;
        await loadLibrary();
        switchMode("library");
        toast(`✓ 已导入 ${res.count} 篇 BibTeX 文献到「${folderName}」`);
      } else {
        toast(res.error || "BibTeX 导入失败");
      }
    });
    $("#pdfUploadInput").addEventListener("change", (e) => {
      if (e.target.files && e.target.files.length) importPdfBatch(e.target.files);
      e.target.value = "";
    });
    $("#folderUploadInput").addEventListener("change", (e) => {
      if (e.target.files && e.target.files.length) importPdfBatch(e.target.files);
      e.target.value = "";
    });
    $("#downloadPdfMenuBtn").addEventListener("click", () => {
      $("#moreMenu").classList.add("hidden");
      if (state.currentPaper) downloadPaperPdf(state.currentPaper);
    });
    $("#readerFolderSelect").addEventListener("change", async (e) => {
      if (!state.currentPaper) return;
      const res = await api("/api/library/update", {
        method: "POST",
        body: JSON.stringify({ id: state.currentPaper.id, updates: { folder_id: e.target.value } }),
      });
      if (res.ok) {
        state.currentPaper = res.paper;
        await loadLibrary();
        toast("✓ 已移动分类");
      }
    });

    // 拖拽上传
    let dragDepth = 0;
    window.addEventListener("dragenter", (e) => {
      e.preventDefault();
      dragDepth++;
      $("#dropOverlay").classList.remove("hidden");
    });
    window.addEventListener("dragover", (e) => e.preventDefault());
    window.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) $("#dropOverlay").classList.add("hidden");
    });
    window.addEventListener("drop", async (e) => {
      e.preventDefault();
      dragDepth = 0;
      $("#dropOverlay").classList.add("hidden");
      const items = e.dataTransfer.items;
      if (items && items.length && items[0].webkitGetAsEntry) {
        const collected = [];
        let droppedFolderName = "";
        async function walkEntry(entry) {
          if (entry.isFile) {
            if (entry.name.toLowerCase().endsWith(".pdf")) {
              const f = await new Promise((res) => entry.file(res));
              collected.push(f);
            }
          } else if (entry.isDirectory) {
            if (!droppedFolderName) droppedFolderName = entry.name;
            const reader = entry.createReader();
            const entries = await new Promise((res) => reader.readEntries(res));
            for (const ch of entries) await walkEntry(ch);
          }
        }
        for (const it of Array.from(items)) {
          const ent = it.webkitGetAsEntry();
          if (ent) await walkEntry(ent);
        }
        if (collected.length) {
          importPdfBatch(collected, droppedFolderName);
          return;
        }
      }
      if (e.dataTransfer.files && e.dataTransfer.files.length) importPdfBatch(e.dataTransfer.files);
    });

    // 顶部收起侧栏 + 更多菜单 + 快捷键
    $("#topCollapseBtn").addEventListener("click", () => toggleSidebar());
    $("#moreMenuBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      $("#moreMenu").classList.toggle("hidden");
    });
    $("#switchEnBtn").addEventListener("click", () => {
      $("#moreMenu").classList.add("hidden");
      state.readMode = "en";
      localStorage.setItem("pb_rmode", "en");
      syncChrome();
      renderReaderView();
    });
    $("#switchPdfBtn").addEventListener("click", () => {
      $("#moreMenu").classList.add("hidden");
      state.readMode = "pdf";
      localStorage.setItem("pb_rmode", "pdf");
      syncChrome();
      renderReaderView();
    });
    window.addEventListener("keydown", (e) => {
      const lbOpen = !$("#lightboxBackdrop").classList.contains("hidden");
      if (lbOpen) {
        if (e.key === "Escape") $("#lightboxBackdrop").classList.add("hidden");
        if (e.key === "ArrowLeft") { lb.idx = (lb.idx - 1 + lb.list.length) % lb.list.length; lb.zoom = 100; renderLightbox(); }
        if (e.key === "ArrowRight") { lb.idx = (lb.idx + 1) % lb.list.length; lb.zoom = 100; renderLightbox(); }
        return;
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "b") {
        e.preventDefault();
        toggleSidebar();
        return;
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f" && state.currentPaper && state.readMode !== "pdf") {
        e.preventDefault();
        openFindBar();
        return;
      }
      if (e.key === "Escape") {
        $("#findBar").classList.add("hidden");
        $("#aaPopover").classList.add("hidden");
        $("#moreMenu").classList.add("hidden");
        $("#quickPopover").classList.add("hidden");
        return;
      }
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
      const k = e.key.toLowerCase();
      if (e.key === "[") { toggleSidebar(); return; }
      if (k === "t" && state.currentPaper) {
        state.readMode = state.readMode === "triage" ? "quiet" : "triage";
        localStorage.setItem("pb_rmode", state.readMode);
        syncChrome();
        renderReaderView();
        return;
      }
      if (k === "s" && state.currentPaper) { $("#toggleTopicBtn").click(); return; }
      if (k === "d" && state.currentPaper) { $("#toggleAnchorsBtn").click(); return; }
      if (e.key === " " && state.topicSkim && state.activeBlockId) {
        e.preventDefault();
        const blk = $(`#blk-${state.activeBlockId}`);
        if (blk) blk.classList.toggle("topic-expanded");
        return;
      }
      if (k === "f" && state.currentPaper) { $("#toggleFocusBtn").click(); return; }
      if (k === "b" && state.jumpStack.length) { popJumpReturn(); return; }
      if (k === "e" && state.activeBlockId) {
        const blk = $(`#blk-${state.activeBlockId}`);
        if (blk) blk.classList.toggle("show-en");
        return;
      }
      if ((k === "j" || k === "k") && state.currentPaper && state.readMode !== "pdf" && state.readMode !== "split") {
        const blocks = $$("#docBlocks .doc-block");
        if (!blocks.length) return;
        let idx = blocks.findIndex((b) => b.dataset.bid === state.activeBlockId);
        idx = idx < 0 ? 0 : Math.max(0, Math.min(blocks.length - 1, idx + (k === "j" ? 1 : -1)));
        setActiveBlock(blocks[idx].dataset.bid, true);
      }
    });

    // 文内查找 & Lightbox & 原地图表/术语浮窗 & 导出笔记
    $("#inPaperFindBtn").addEventListener("click", openFindBar);
    $("#findInput").addEventListener("input", runInPaperFind);
    $("#findInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); stepFind(e.shiftKey ? -1 : 1); }
    });
    $("#findNextBtn").addEventListener("click", () => stepFind(1));
    $("#findPrevBtn").addEventListener("click", () => stepFind(-1));
    $("#findCloseBtn").addEventListener("click", () => $("#findBar").classList.add("hidden"));
    $("#exportMdBtn").addEventListener("click", exportNotesMarkdown);
    $("#syncObsidianBtn").addEventListener("click", syncToObsidian);

    $("#readerStage").addEventListener("click", (e) => {
      const retryBtn = e.target.closest(".retry-trans-btn");
      if (retryBtn) {
        e.stopPropagation();
        const rbid = retryBtn.dataset.rbid;
        retryBtn.textContent = "重试中...";
        queueTranslate([rbid], true);
        return;
      }
      const cref = e.target.closest(".inline-cite-ref");
      if (cref) {
        e.stopPropagation();
        const num = cref.dataset.cnum;
        const refText = (state.currentDoc && state.currentDoc.references && state.currentDoc.references[num]) || "";
        if (refText) showCitationPopover(num, refText, e.clientX, e.clientY);
        return;
      }
      const moreBtn = e.target.closest(".topic-more-pill");
      if (moreBtn) {
        e.stopPropagation();
        const blk = moreBtn.closest(".doc-block, .page-sync-para");
        if (blk) blk.classList.add("topic-expanded");
        return;
      }
      const img = e.target.closest("img.zoomable-img");
      if (img) { openLightbox(img.getAttribute("src"), img.dataset.cap || ""); return; }

      const fref = e.target.closest(".inline-fig-ref");
      if (fref) {
        e.stopPropagation();
        const found = findFigureByRef(fref.dataset.fkind, fref.dataset.fnum);
        if (found) {
          const pop = $("#quickPopover");
          $("#popTitle").textContent = `${fref.textContent} · 原地预览（不丢阅读位置）`;
          $("#popBody").innerHTML = `
            ${found.img_url ? `<img class="pop-img" src="${esc(found.img_url)}" title="点击高清放大" />` : ""}
            <div style="font-size:12.5px;margin-bottom:8px">${esc(found.caption || "")}</div>
            <div style="display:flex;gap:8px">
              ${found.img_url ? `<button class="btn-secondary tiny pop-zoom-btn">高清放大</button>` : ""}
              <button class="btn-ghost tiny pop-jump-btn">跳到此处</button>
            </div>`;
          pop.classList.remove("hidden");
          pop.style.left = `${Math.min(window.innerWidth - 400, Math.max(12, e.clientX - 40))}px`;
          pop.style.top = `${Math.min(window.innerHeight - 320, Math.max(60, e.clientY + 14))}px`;
          const zBtn = $(".pop-zoom-btn", pop) || $(".pop-img", pop);
          if (zBtn) zBtn.addEventListener("click", () => { pop.classList.add("hidden"); openLightbox(found.img_url, found.caption || ""); });
          const jBtn = $(".pop-jump-btn", pop);
          if (jBtn) jBtn.addEventListener("click", () => { pop.classList.add("hidden"); jumpToBlock(found.id, true); });
        } else {
          toast(`未找到 ${fref.textContent} 的独立截图`);
        }
        return;
      }

      const abbr = e.target.closest("abbr.term-abbr");
      if (abbr) {
        e.stopPropagation();
        const src = abbr.dataset.src;
        showPopover(`术语速查 · ${abbr.dataset.abbr}`, abbr.dataset.def + (src ? "\n\n（已在本文中定义）" : ""), e.clientX, e.clientY);
      }
    });
    $("#lbCloseBtn").addEventListener("click", () => $("#lightboxBackdrop").classList.add("hidden"));
    $("#lightboxStage").addEventListener("click", (e) => {
      if (e.target.id === "lightboxStage") $("#lightboxBackdrop").classList.add("hidden");
    });
    $("#lbPrevBtn").addEventListener("click", () => { lb.idx = (lb.idx - 1 + lb.list.length) % lb.list.length; lb.zoom = 100; renderLightbox(); });
    $("#lbNextBtn").addEventListener("click", () => { lb.idx = (lb.idx + 1) % lb.list.length; lb.zoom = 100; renderLightbox(); });
    $("#lbZoomIn").addEventListener("click", () => { lb.zoom = Math.min(240, lb.zoom + 20); renderLightbox(); });
    $("#lbZoomOut").addEventListener("click", () => { lb.zoom = Math.max(50, lb.zoom - 20); renderLightbox(); });
    $("#lightboxStage").addEventListener("wheel", (e) => {
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        lb.zoom = Math.max(50, Math.min(240, lb.zoom + (e.deltaY < 0 ? 12 : -12)));
        renderLightbox();
      }
    }, { passive: false });
    $$("#readModeSeg .vseg").forEach((b) =>
      b.addEventListener("click", () => {
        state.readMode = b.dataset.rmode;
        localStorage.setItem("pb_rmode", state.readMode);
        syncChrome();
        renderReaderView();
      })
    );
    $("#toggleTocBtn").addEventListener("click", () => {
      state.tocOpen = !state.tocOpen;
      $("#tocRail").classList.toggle("hidden", !state.tocOpen);
      $("#toggleTocBtn").classList.toggle("active-btn", state.tocOpen);
    });
    $("#toggleTopicBtn").addEventListener("click", () => {
      state.topicSkim = !state.topicSkim;
      $("#toggleTopicBtn").classList.toggle("active-btn", state.topicSkim);
      renderReaderView();
      toast(state.topicSkim ? "已开启「首句速览」：长段只看首句，点胶囊或按空格展开" : "已恢复完整段落");
    });
    $("#toggleAnchorsBtn").addEventListener("click", () => {
      state.anchorsOn = !state.anchorsOn;
      localStorage.setItem("pb_anchors", state.anchorsOn ? "1" : "0");
      $("#toggleAnchorsBtn").classList.toggle("active-btn", state.anchorsOn);
      const art = $("#paperArticle");
      if (art) art.classList.toggle("anchors-on", state.anchorsOn);
      const sp = $("#splitUnifiedScroll");
      if (sp) sp.classList.toggle("anchors-on", state.anchorsOn);
      toast(state.anchorsOn ? "已开启「数据标亮」：高亮量化数字与转折词" : "已关闭数据标亮");
    });
    $("#toggleSkimBtn").addEventListener("click", () => {
      state.skimOn = !state.skimOn;
      $("#toggleSkimBtn").classList.toggle("active-btn", state.skimOn);
      const art = $("#paperArticle");
      if (art) art.classList.toggle("skim-on", state.skimOn);
      const sp = $("#splitUnifiedScroll");
      if (sp) sp.classList.toggle("skim-on", state.skimOn);
      const tr = $("#tickRail");
      if (tr) tr.classList.toggle("hidden", !state.skimOn);
      toast(state.skimOn ? "已开启4维速读高亮 + 右侧分布刻度（蓝=创新 绿=数据 橙=局限 红=痛点）" : "已关闭速读高亮");
    });
    $("#translateAllBtn").addEventListener("click", translateAllBlocks);
    $("#fontDecBtn").addEventListener("click", () => {
      state.fontSize = Math.max(14, state.fontSize - 1);
      applyTypography();
    });
    $("#fontIncBtn").addEventListener("click", () => {
      state.fontSize = Math.min(22, state.fontSize + 1);
      applyTypography();
    });
    $("#toggleDrawerBtn").addEventListener("click", () => {
      state.drawerOpen = !state.drawerOpen;
      $("#notesDrawer").classList.toggle("hidden", !state.drawerOpen);
    });

    $("#readerStatus").addEventListener("change", async () => {
      if (!state.currentPaper) return;
      const res = await api("/api/library/update", {
        method: "POST",
        body: JSON.stringify({ id: state.currentPaper.id, updates: { status: $("#readerStatus").value } }),
      });
      if (res.ok) {
        state.currentPaper = res.paper;
        await loadLibrary();
      }
    });
    $("#readerStarBtn").addEventListener("click", async () => {
      if (!state.currentPaper) return;
      const res = await api("/api/library/update", {
        method: "POST",
        body: JSON.stringify({ id: state.currentPaper.id, updates: { starred: !state.currentPaper.starred } }),
      });
      if (res.ok) {
        state.currentPaper = res.paper;
        syncChrome();
        await loadLibrary();
      }
    });
    $("#readerFinderBtn").addEventListener("click", async () => {
      if (state.currentPaper) await api("/api/finder/reveal", { method: "POST", body: JSON.stringify({ id: state.currentPaper.id }) });
    });

    // 抽屉 Tabs + 实验体检/公式子切换
    $$(".dtab").forEach((b) => b.addEventListener("click", () => openDrawer(b.dataset.dtab)));
    $$(".intel-stab").forEach((b) =>
      b.addEventListener("click", () => {
        state.intelSubTab = b.dataset.itab;
        $$(".intel-stab").forEach((x) => x.classList.toggle("active", x === b));
        $("#intelSpecView").classList.toggle("active", b.dataset.itab === "spec");
        $("#intelMathView").classList.toggle("active", b.dataset.itab === "math");
        $("#intelLineageView").classList.toggle("active", b.dataset.itab === "lineage");
        if (b.dataset.itab === "lineage") loadCitationLineage();
      })
    );
    $("#askScopeBtn").addEventListener("click", () => {
      state.askScope = state.askScope === "paper" ? "library" : "paper";
      const btn = $("#askScopeBtn");
      btn.textContent = state.askScope === "library" ? "全书架" : "本篇";
      btn.classList.toggle("all-scope", state.askScope === "library");
      $("#chatInput").placeholder =
        state.askScope === "library" ? "跨全书架提问（FTS5 检索所有论文）..." : "问这篇论文任何细节...";
    });
    $("#runAiAuditBtn").addEventListener("click", () => runAiAudit(false));
    $("#copyAuditPromptBtn").addEventListener("click", copyAuditPrompt);
    $$(".ask-chip").forEach((c) => c.addEventListener("click", () => askPaperQuestion(c.dataset.q)));
    $("#chatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const q = $("#chatInput").value;
      $("#chatInput").value = "";
      askPaperQuestion(q);
    });
    $("#copyFullPromptBtn").addEventListener("click", () =>
      copyGroundedPrompt("请作为论文伴读助手，基于这篇论文内容回答我接下来的问题，先给我 3 句话核心速览。")
    );

    $("#noteTagsInput").addEventListener("input", scheduleNoteSave);
    $("#noteTextarea").addEventListener("input", scheduleNoteSave);
    $("#copyGbtBtn").addEventListener("click", () => copyText($("#citeGbtBox").textContent, "已复制国标引用"));
    $("#copyBibBtn").addEventListener("click", () => copyText($("#citeBibBox").textContent, "已复制 BibTeX"));

    let cleanT = null;
    $("#cleanRawInput").addEventListener("input", () => {
      clearTimeout(cleanT);
      cleanT = setTimeout(async () => {
        const res = await api("/api/text/clean", { method: "POST", body: JSON.stringify({ text: $("#cleanRawInput").value }) });
        $("#cleanOutArea").value = res.cleaned || "";
      }, 150);
    });
    $("#copyCleanedBtn").addEventListener("click", () => copyText($("#cleanOutArea").value, "已复制干净段落"));

    // 划词监听
    $("#readerStage").addEventListener("mouseup", (e) => {
      const sel = window.getSelection();
      const txt = (sel ? sel.toString() : "").trim();
      if (txt.length < 3 || txt.length > 1500) {
        hideSelectionUI();
        return;
      }
      state.selectedText = txt;
      const blk = e.target.closest(".doc-block");
      state.selectedBlockId = blk ? blk.dataset.bid : "";
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      const tb = $("#selToolbar");
      tb.classList.remove("hidden");
      tb.style.left = `${Math.max(12, Math.min(window.innerWidth - 220, rect.left + rect.width / 2 - 95))}px`;
      tb.style.top = `${Math.max(58, rect.top - 40)}px`;
    });

    $("#selTransBtn").addEventListener("click", async () => {
      const txt = state.selectedText;
      const tbRect = $("#selToolbar").getBoundingClientRect();
      hideSelectionUI();
      showPopover("划词翻译", "翻译中...", tbRect.left, tbRect.bottom);
      const res = await api("/api/translate/quick", { method: "POST", body: JSON.stringify({ text: txt }) });
      $("#popBody").textContent = res.translated || txt;
    });

    $("#selExplainBtn").addEventListener("click", async () => {
      const txt = state.selectedText;
      const tbRect = $("#selToolbar").getBoundingClientRect();
      hideSelectionUI();
      const isMathSel = /[=≈≤≥∑∏∇∈\\]|softmax|arg\s*max|loss|O\(|attention/i.test(txt);
      if (!state.aiConfig || !state.aiConfig.has_key) {
        const msg = isMathSel
          ? `请结合论文《${state.currentPaper ? state.currentPaper.title : ""}》，把这段公式拆解为：1.符号与张量 shape 表 2.一句话直觉 3.5–12 行 PyTorch 伪代码：\n「${txt}」`
          : `请结合论文《${state.currentPaper ? state.currentPaper.title : ""}》，用通俗中文解释这段话或公式：\n「${txt}」`;
        copyText(msg, isMathSel ? "未配 AI Key，已复制公式转 PyTorch 提问词" : "未配 AI Key，已复制解释提问词");
        return;
      }
      showPopover(isMathSel ? "公式 → 符号与 PyTorch 伪代码" : "AI 划词精讲", "正在结合上下文拆解...", tbRect.left, tbRect.bottom);
      const blk = state.currentDoc && (state.currentDoc.blocks || []).find((b) => b.id === state.selectedBlockId);
      const res = await api("/api/ai/explain", {
        method: "POST",
        body: JSON.stringify({
          id: state.currentPaper.id,
          paper: state.currentPaper,
          selection: txt,
          context: blk ? blk.text : "",
          mode: isMathSel ? "math_pytorch" : "general",
        }),
      });
      $("#popBody").textContent = res.ok ? res.explanation : res.error;
    });

    $("#selNoteBtn").addEventListener("click", () => {
      const txt = state.selectedText;
      hideSelectionUI();
      const tag = state.selectedBlockId ? `[§${state.selectedBlockId}] ` : "";
      $("#noteTextarea").value = ($("#noteTextarea").value + `\n\n> ${tag}${txt}`).trim();
      openDrawer("notes");
      scheduleNoteSave();
      toast("✓ 已摘录选中内容");
    });

    $("#popCloseBtn").addEventListener("click", () => $("#quickPopover").classList.add("hidden"));
    document.addEventListener("mousedown", (e) => {
      if (!e.target.closest("#selToolbar")) hideSelectionUI();
      if (!e.target.closest("#aaPopover") && !e.target.closest("#aaBtn")) $("#aaPopover").classList.add("hidden");
      if (!e.target.closest("#moreMenu") && !e.target.closest("#moreMenuBtn")) $("#moreMenu").classList.add("hidden");
      if (!e.target.closest("#importMenu") && !e.target.closest("#importMenuBtn")) $("#importMenu").classList.add("hidden");
      if (!e.target.closest("#quickPopover") && !e.target.closest("a.ltx_ref") && !e.target.closest(".inline-cite-ref") && !e.target.closest(".inline-fig-ref") && !e.target.closest("abbr.term-abbr") && !e.target.closest("#selToolbar")) {
        $("#quickPopover").classList.add("hidden");
      }
    });

    // AI 设置弹窗
    $("#aiSettingsBtn").addEventListener("click", openAiModal);
    $("#closeAiModalBtn").addEventListener("click", () => $("#aiModalBackdrop").classList.add("hidden"));
    $("#aiModalBackdrop").addEventListener("click", (e) => {
      if (e.target.id === "aiModalBackdrop") $("#aiModalBackdrop").classList.add("hidden");
    });
    $("#saveAiCfgBtn").addEventListener("click", async () => {
      const res = await api("/api/config", {
        method: "POST",
        body: JSON.stringify({
          provider: $("#llmPresetRow").dataset.selected || "deepseek",
          base_url: $("#cfgBaseUrl").value.trim(),
          model: $("#cfgModel").value.trim(),
          api_key: $("#cfgApiKey").value.trim(),
          use_llm_translate: $("#cfgUseLlmTrans").checked,
          obsidian_vault: ($("#cfgObsidianVault") ? $("#cfgObsidianVault").value.trim() : ""),
        }),
      });
      if (res.ok) {
        state.aiConfig = res.config;
        await loadConfig();
        $("#aiModalBackdrop").classList.add("hidden");
        toast("✓ AI 设置已保存");
      }
    });
    $("#clearAiKeyBtn").addEventListener("click", async () => {
      const res = await api("/api/config", { method: "POST", body: JSON.stringify({ api_key: "", use_llm_translate: false }) });
      if (res.ok) {
        await loadConfig();
        $("#cfgApiKey").value = "";
        toast("已清空 API Key");
      }
    });
  }

  async function handleDeepLinkHash() {
    const hash = (window.location.hash || "").replace(/^#/, "");
    if (!hash.includes("paper=")) return;
    const params = new URLSearchParams(hash);
    const pid = params.get("paper");
    const bid = params.get("block");
    if (!pid) return;
    const target = state.library.find((x) => x.id === pid);
    if (!target) return;
    await openPaper(target);
    if (bid) setTimeout(() => jumpToBlock(bid, false), 200);
  }

  async function init() {
    applyTheme();
    applyTypography();
    applySidebar();
    $("#toggleAnchorsBtn").classList.toggle("active-btn", state.anchorsOn);
    bindEvents();
    await Promise.all([loadConfig(), loadLibrary()]);
    loadDailyRadar("today");
    window.addEventListener("hashchange", handleDeepLinkHash);
    await handleDeepLinkHash();
    $("#searchInput").focus();
  }

  init();
})();
