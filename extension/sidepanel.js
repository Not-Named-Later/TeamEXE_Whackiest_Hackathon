(() => {
  const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";

  const TECH_CHIP_PRESETS = {
    phone: ["Battery", "Camera", "Performance", "Display", "Best Value"],
    laptop: ["Battery", "Performance", "Display", "Thermals", "Best Value"],
    audio: ["Sound", "ANC", "Comfort", "Battery", "Best Value"],
    appliance: ["Durability", "Performance", "Efficiency", "Warranty", "Best Value"],
  };

  const DEALBREAKER_RE =
    /\b(battery\s+(?:drain|swell\w*|died|fail\w*)|overheat\w*|throttl\w*|green\s+line|burn[- ]in|dead\s+pixel|charging\s+port|motherboard|bootloop|bricked|irritation|breakout|side\s+effects?|months?\s+later|weeks?\s+later|defective|optical\s+zoom|ip68|ip67)\b/i;

  const FILLER_WORDS = new Set([
    "a", "an", "and", "are", "about", "any", "can", "could", "did", "do", "does",
    "for", "good", "has", "have", "hey", "hi", "how", "i", "in", "is", "it", "its",
    "just", "know", "like", "me", "my", "of", "on", "or", "please", "product",
    "really", "should", "tell", "that", "the", "there", "this", "to", "was", "what",
    "when", "where", "which", "who", "why", "will", "with", "would", "you", "phone",
  ]);

  const elements = {
    backendForm: document.getElementById("backend-form"),
    backendUrlInput: document.getElementById("backend-url"),
    backendStatus: document.getElementById("backend-status"),
    cacheBadge: document.getElementById("cache-badge"),
    toggleBarBtn: document.getElementById("toggle-bar-btn"),
    closePanelBtn: document.getElementById("close-panel-btn"),
    prioritySelector: document.getElementById("priority-selector"),
    beautyQueryBox: document.getElementById("beauty-query-box"),
    specificQueryInput: document.getElementById("specific-query-input"),
    auditBtn: document.getElementById("audit-btn"),
    auditBtnLabel: document.getElementById("audit-btn-label"),
    errorBanner: document.getElementById("error-banner"),
    emptyState: document.getElementById("empty-state"),
    resultsContainer: document.getElementById("results-container"),
    verdictPill: document.getElementById("verdict-pill"),
    scoreBadge: document.getElementById("score-badge"),
    truthScoreValue: document.getElementById("truth-score-value"),
    playAudioBtn: document.getElementById("play-audio-btn"),
    verdictHeadline: document.getElementById("verdict-headline"),
    liveBriefingText: document.getElementById("live-briefing-text"),
    productMeta: document.getElementById("product-meta"),
    speakBtn: document.getElementById("speak-btn"),
    speakBtnLabel: document.getElementById("speak-btn-label"),
    muteBtn: document.getElementById("mute-btn"),
    micPermissionBar: document.getElementById("mic-permission-bar"),
    micPermissionText: document.getElementById("mic-permission-text"),
    enableMicBtn: document.getElementById("enable-mic-btn"),
    askForm: document.getElementById("ask-form"),
    askInput: document.getElementById("ask-input"),
    askSendBtn: document.getElementById("ask-send-btn"),
    tabBtnPicks: document.getElementById("tab-btn-picks"),
    tabBtnClaims: document.getElementById("tab-btn-claims"),
    tabBtnOwnership: document.getElementById("tab-btn-ownership"),
    picksCount: document.getElementById("picks-count"),
    claimsCount: document.getElementById("claims-count"),
    tabPanelPicks: document.getElementById("tab-panel-picks"),
    tabPanelClaims: document.getElementById("tab-panel-claims"),
    tabPanelOwnership: document.getElementById("tab-panel-ownership"),
    alternativesList: document.getElementById("alternatives-list"),
    claimsSummaryText: document.getElementById("claims-summary-text"),
    sellerRiskBadge: document.getElementById("seller-risk-badge"),
    sellerWarnings: document.getElementById("seller-warnings"),
    detailedClaimsDetails: document.getElementById("detailed-claims-details"),
    detailedClaimsSummary: document.getElementById("detailed-claims-summary"),
    claimMarkersList: document.getElementById("claim-markers-list"),
    failureRadarList: document.getElementById("failure-radar-list"),
    unboxingChecklist: document.getElementById("unboxing-checklist"),
    telScanned: document.getElementById("tel-scanned"),
    telDropped: document.getElementById("tel-dropped"),
    telVerified: document.getElementById("tel-verified"),
    sourceBreakdownMeta: document.getElementById("source-breakdown-meta"),
  };

  let currentAudioEl = null;
  let currentAudioObjectUrl = null;
  let currentSpokenText = "";
  let isMuted = false;
  let tabMuted = false;
  let isListening = false;
  let activeRecognition = null;
  let barEnabled = true;

  function sendMessageOnce(message) {
    return new Promise((resolve, reject) => {
      try {
        chrome.runtime.sendMessage(message, (response) => {
          const lastErr = chrome.runtime.lastError;
          if (lastErr) {
            reject(new Error(lastErr.message || "Extension runtime error"));
            return;
          }
          if (response === undefined) {
            reject(new Error("Empty response from extension background"));
            return;
          }
          resolve(response);
        });
      } catch (err) {
        reject(err instanceof Error ? err : new Error(String(err)));
      }
    });
  }

  async function sendRuntimeMessage(message, { retryOnce = true } = {}) {
    try {
      return await sendMessageOnce(message);
    } catch (firstErr) {
      if (!retryOnce) throw firstErr;
      await new Promise((r) => setTimeout(r, 250));
      try {
        await sendMessageOnce({ type: "GROUNDTRUTH_PING" }).catch(() => {});
      } catch (_pingErr) {}
      return sendMessageOnce(message);
    }
  }

  let currentCategory = "complex_tech";
  let currentTechSubtype = "phone";
  let selectedPriorities = new Set(["Best Value"]);
  let latestProduct = null;

  function normalizeBackendUrl(raw) {
    const cleaned = String(raw || "").trim().replace(/\/+$/, "");
    return cleaned || DEFAULT_BACKEND_URL;
  }

  function showError(message) {
    if (!message) {
      elements.errorBanner.textContent = "";
      elements.errorBanner.classList.add("hidden");
      return;
    }
    elements.errorBanner.textContent = message;
    elements.errorBanner.classList.remove("hidden");
  }

  function setAuditLoading(isLoading) {
    elements.auditBtn.disabled = isLoading;
    elements.auditBtnLabel.textContent = isLoading
      ? "Auditing Listing..."
      : "Audit Current Page";
  }

  function distillUserQuery(query) {
    const matches = String(query || "").toLowerCase().match(/[a-z0-9][a-z0-9+-]*/g) || [];
    const out = [];
    for (const tok of matches) {
      if (tok.length < 2 || FILLER_WORDS.has(tok)) continue;
      if (!out.includes(tok)) out.push(tok);
      if (out.length >= 6) break;
    }
    return out;
  }

  function splitLeadAndBody(rawText) {
    const text = String(rawText || "").replace(/\s+/g, " ").trim();
    const delimMatch = text.match(/^([^:—–]{4,68})[:—–]\s*(.+)$/);
    if (delimMatch) {
      return { lead: delimMatch[1].trim(), body: delimMatch[2].trim() };
    }
    const words = text.split(" ");
    if (words.length <= 6) {
      return { lead: text, body: "" };
    }
    return {
      lead: words.slice(0, 5).join(" "),
      body: words.slice(5).join(" "),
    };
  }

  function stopAllSpeech() {
    if (currentAudioEl) {
      try {
        currentAudioEl.pause();
        currentAudioEl.currentTime = 0;
        currentAudioEl.src = "";
      } catch (_err) {}
      currentAudioEl = null;
    }
    if (currentAudioObjectUrl) {
      try {
        URL.revokeObjectURL(currentAudioObjectUrl);
      } catch (_err) {}
      currentAudioObjectUrl = null;
    }
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch (_err) {}
    }
  }

  function speakWithSpeechSynthesis(cleanText) {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(cleanText);
      utter.lang = "en-IN";
      utter.rate = 1.05;
      window.speechSynthesis.speak(utter);
    } catch (_ttsErr) {}
  }

  function updateMuteUI() {
    elements.muteBtn.textContent = isMuted ? "🔇" : "Mute";
    elements.muteBtn.title = isMuted ? "Unmute Copilot Voice" : "Mute / Stop Voice";
    elements.muteBtn.setAttribute("aria-pressed", isMuted ? "true" : "false");
    elements.muteBtn.classList.toggle("muted", isMuted);
  }

  function updateBarToggleUI() {
    elements.toggleBarBtn.textContent = barEnabled ? "Bar: On" : "Bar: Off";
    elements.toggleBarBtn.setAttribute("aria-pressed", barEnabled ? "true" : "false");
    elements.toggleBarBtn.classList.toggle("bar-off", !barEnabled);
  }

  function updateSpeakUI(listening) {
    elements.speakBtn.classList.toggle("listening", listening);
    elements.speakBtnLabel.textContent = listening ? "Listening..." : "Speak";
  }

  function showMicPermissionBar(show, text = "Allow mic access") {
    elements.micPermissionBar.classList.toggle("hidden", !show);
    if (text) {
      elements.micPermissionText.textContent = text;
    }
    if (show) {
      elements.askInput.focus();
    }
  }

  async function speakText(text, { forcePlay = false } = {}) {
    const cleanText = String(text || "").replace(/\s+/g, " ").trim();
    if (!cleanText) return;

    currentSpokenText = cleanText;

    // Instant barge-in: stop any playing <audio> AND cancel Web Speech immediately.
    stopAllSpeech();

    if (forcePlay && isMuted) {
      isMuted = false;
      updateMuteUI();
      chrome.storage.local.set({ gt_muted: false }).catch(() => {});
    }

    if (!forcePlay && (isMuted || tabMuted)) return;

    const backendUrl = normalizeBackendUrl(elements.backendUrlInput.value);

    try {
      const response = await fetch(`${backendUrl}/audio`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: cleanText, language: "en" }),
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const audioBlob = await response.blob();
      if (!audioBlob || audioBlob.size === 0) {
        throw new Error("Empty audio stream");
      }

      if ((!forcePlay && isMuted) || isListening) return;

      const objectUrl = URL.createObjectURL(audioBlob);
      const audio = new Audio(objectUrl);
      currentAudioObjectUrl = objectUrl;
      currentAudioEl = audio;
      await audio.play();
    } catch (_err) {
      // Automatic fallback (never silent): immediately speak via browser speechSynthesis.
      if ((!forcePlay && isMuted) || isListening) return;
      speakWithSpeechSynthesis(cleanText);
    }
  }

  function renderCategoryControls(category, techSubtype) {
    const safeCat = ["complex_tech", "sensitive_beauty", "simple_goods"].includes(category)
      ? category
      : "complex_tech";
    currentCategory = safeCat;
    currentTechSubtype = TECH_CHIP_PRESETS[techSubtype] ? techSubtype : "phone";

    if (safeCat === "simple_goods") {
      elements.prioritySelector.classList.add("hidden");
      elements.beautyQueryBox.classList.add("hidden");
      return;
    }

    if (safeCat === "sensitive_beauty") {
      elements.prioritySelector.classList.add("hidden");
      elements.beautyQueryBox.classList.remove("hidden");
      return;
    }

    elements.beautyQueryBox.classList.add("hidden");
    elements.prioritySelector.classList.remove("hidden");

    const options = TECH_CHIP_PRESETS[currentTechSubtype] || TECH_CHIP_PRESETS.phone;
    const validSelected = new Set(
      [...selectedPriorities].filter((p) => options.includes(p))
    );
    if (validSelected.size === 0) {
      validSelected.add("Best Value");
    }
    selectedPriorities = validSelected;

    elements.prioritySelector.textContent = "";
    options.forEach((label) => {
      const btn = document.createElement("button");
      btn.type = "button";
      const isSelected = selectedPriorities.has(label);
      btn.className = isSelected ? "priority-chip active" : "priority-chip";
      btn.setAttribute("data-priority", label);
      btn.setAttribute("aria-pressed", isSelected ? "true" : "false");
      btn.textContent = label;
      elements.prioritySelector.appendChild(btn);
    });
  }

  async function detectAndApplyPageContext() {
    try {
      const response = await sendRuntimeMessage({
        type: "DETECT_PAGE_CONTEXT",
      });
      if (response && response.ok && response.data) {
        renderCategoryControls(
          response.data.product_category,
          response.data.tech_subtype
        );
        return;
      }
    } catch (_err) {}
    renderCategoryControls(currentCategory, currentTechSubtype);
  }

  function activateTab(tabName) {
    const tabMap = [
      { name: "picks", btn: elements.tabBtnPicks, panel: elements.tabPanelPicks },
      { name: "claims", btn: elements.tabBtnClaims, panel: elements.tabPanelClaims },
      { name: "ownership", btn: elements.tabBtnOwnership, panel: elements.tabPanelOwnership },
    ];
    tabMap.forEach(({ name, btn, panel }) => {
      const isActive = name === tabName;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-selected", isActive ? "true" : "false");
      panel.classList.toggle("hidden", !isActive);
    });
  }

  function isSafeHttpUrl(url) {
    try {
      const parsed = new URL(url);
      return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch (_err) {
      return false;
    }
  }

  function buildClaimCard(marker) {
    const status = ["false", "caveated", "verified"].includes(marker.status)
      ? marker.status
      : "caveated";
    const card = document.createElement("article");
    card.className = `claim-card claim-${status}`;

    const top = document.createElement("div");
    top.className = "claim-top";

    const headline = document.createElement("p");
    headline.className = "claim-headline";
    headline.textContent = String(marker.exact_page_text || "");
    top.appendChild(headline);

    const badge = document.createElement("span");
    badge.className = `pill pill-${status}`;
    badge.textContent = status.toUpperCase();
    top.appendChild(badge);
    card.appendChild(top);

    const note = document.createElement("p");
    note.className = "claim-note";
    note.textContent = String(marker.reality_note || "");
    card.appendChild(note);

    if (marker.source_url && isSafeHttpUrl(marker.source_url)) {
      const link = document.createElement("a");
      link.className = "source-link";
      link.href = marker.source_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Source ↗";
      card.appendChild(link);
    }

    return card;
  }

  function renderAlternatives(alternatives) {
    const items = Array.isArray(alternatives) ? alternatives : [];
    elements.picksCount.textContent = String(items.length);
    elements.alternativesList.textContent = "";

    if (items.length === 0) {
      const emptyCard = document.createElement("div");
      emptyCard.className = "card";
      const text = document.createElement("p");
      text.className = "meta-caption";
      text.textContent = "No stronger value alternatives found for your criteria.";
      emptyCard.appendChild(text);
      elements.alternativesList.appendChild(emptyCard);
      return;
    }

    items.forEach((alt) => {
      const card = document.createElement("article");
      card.className = "alt-card";

      const top = document.createElement("div");
      top.className = "alt-top";

      const name = document.createElement("h4");
      name.className = "alt-name";
      name.textContent = String(alt.product_name || "Recommended Alternative");
      top.appendChild(name);

      const tierRaw = String(alt.price_tier || "Similar");
      const tierLower = tierRaw.toLowerCase();
      const tierClass =
        tierLower === "cheaper"
          ? "pill-cheaper"
          : tierLower === "higher"
          ? "pill-higher"
          : "pill-similar";
      const tierBadge = document.createElement("span");
      tierBadge.className = `pill ${tierClass}`;
      tierBadge.textContent = tierRaw;
      top.appendChild(tierBadge);
      card.appendChild(top);

      const reason = document.createElement("p");
      reason.className = "alt-reason";
      reason.textContent = String(alt.why_community_prefers_it || "");
      card.appendChild(reason);

      if (alt.source_url && isSafeHttpUrl(alt.source_url)) {
        const link = document.createElement("a");
        link.className = "source-link";
        link.href = alt.source_url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "Community Thread ↗";
        card.appendChild(link);
      }

      elements.alternativesList.appendChild(card);
    });
  }

  function renderAuditState(state, { autoSpeak = false } = {}) {
    if (!state || !state.audit) {
      elements.emptyState.classList.remove("hidden");
      elements.resultsContainer.classList.add("hidden");
      elements.cacheBadge.className = "pill pill-hidden";
      elements.cacheBadge.textContent = "";
      return;
    }

    const { audit, product, highlightedCount } = state;
    latestProduct = product || latestProduct;
    if (typeof state.tabMuted === "boolean") {
      tabMuted = state.tabMuted;
    }

    elements.emptyState.classList.add("hidden");
    elements.resultsContainer.classList.remove("hidden");
    stopAllSpeech();

    if (product && product.product_category) {
      renderCategoryControls(product.product_category, currentTechSubtype);
    }

    elements.cacheBadge.className = audit.cached
      ? "pill pill-cached"
      : "pill pill-live";
    elements.cacheBadge.textContent = audit.cached ? "Cached" : "Live";

    const score = Number.isFinite(Number(audit.truth_score))
      ? Math.max(0, Math.min(100, Math.round(Number(audit.truth_score))))
      : 0;
    elements.truthScoreValue.textContent = String(score);
    elements.scoreBadge.className = "score-badge";
    if (score >= 75) {
      elements.scoreBadge.classList.add("score-high");
    } else if (score >= 50) {
      elements.scoreBadge.classList.add("score-mid");
    } else {
      elements.scoreBadge.classList.add("score-low");
    }

    const rawVerdict = String(audit.verdict || "").toUpperCase();
    const verdict = ["BUY", "CAUTION", "SKIP"].includes(rawVerdict)
      ? rawVerdict
      : score >= 75
      ? "BUY"
      : score >= 50
      ? "CAUTION"
      : "SKIP";
    elements.verdictPill.className = `verdict-pill verdict-${verdict.toLowerCase()}`;
    elements.verdictPill.textContent = verdict;

    const headline = String(audit.verdict_headline || "").trim();
    elements.verdictHeadline.textContent =
      headline ||
      (verdict === "BUY"
        ? "Listing claims align well with genuine owner feedback"
        : verdict === "SKIP"
        ? "Major owner defects or misleading claims detected"
        : "Mixed owner feedback — review claims and value picks");

    const briefing =
      String(audit.live_briefing || "").trim() ||
      String(audit.audio_summary || "").trim() ||
      elements.verdictHeadline.textContent;
    currentSpokenText = briefing;
    elements.liveBriefingText.textContent = briefing;

    const metaParts = [];
    if (product && product.title) {
      const shortTitle =
        product.title.length > 48
          ? `${product.title.slice(0, 45).trim()}...`
          : product.title;
      metaParts.push(shortTitle);
    }
    if (product && typeof product.price_inr === "number" && product.price_inr > 0) {
      metaParts.push(`₹${Math.round(product.price_inr).toLocaleString("en-IN")}`);
    }
    if (product && Array.isArray(product.user_priorities) && product.user_priorities.length > 0) {
      metaParts.push(product.user_priorities.join(" + "));
    } else if (product && product.specific_query) {
      metaParts.push(`Focus: ${product.specific_query}`);
    }
    if (Number(highlightedCount || 0) > 0) {
      metaParts.push(`${Number(highlightedCount)} highlighted`);
    }
    elements.productMeta.textContent = metaParts.join(" · ");

    // Tab 1: Better Picks
    renderAlternatives(audit.alternatives);

    // Tab 2: Condensed Claims
    const markers = Array.isArray(audit.claim_markers) ? audit.claim_markers : [];
    const falseCount = markers.filter((m) => m && m.status === "false").length;
    const caveatedCount = markers.filter((m) => m && m.status === "caveated").length;
    const fallbackClaimsSummary =
      falseCount > 0
        ? `${falseCount} exaggerated claim${falseCount > 1 ? "s" : ""} flagged against owner feedback.`
        : caveatedCount > 0
        ? `Core specs check out with ${caveatedCount} practical owner caveat${caveatedCount > 1 ? "s" : ""}.`
        : "Listed specs align cleanly with verified owner reports.";
    elements.claimsSummaryText.textContent =
      String(audit.claims_summary || "").trim() || fallbackClaimsSummary;

    const sellerSafety = audit.seller_safety || {
      seller_name: "Unknown Seller",
      risk_level: "medium",
      warnings: [],
    };
    const riskLevel = ["low", "medium", "high"].includes(sellerSafety.risk_level)
      ? sellerSafety.risk_level
      : "medium";
    elements.sellerRiskBadge.className = `seller-pill pill-${riskLevel}`;
    elements.sellerRiskBadge.textContent = `${sellerSafety.seller_name || "Seller"} · ${riskLevel.toUpperCase()} RISK`;

    elements.sellerWarnings.textContent = "";
    const warnings = Array.isArray(sellerSafety.warnings) ? sellerSafety.warnings : [];
    if (warnings.length > 0) {
      elements.sellerWarnings.classList.remove("hidden");
      warnings.slice(0, 3).forEach((w) => {
        const li = document.createElement("li");
        li.textContent = String(w);
        elements.sellerWarnings.appendChild(li);
      });
    } else {
      elements.sellerWarnings.classList.add("hidden");
    }

    elements.claimsCount.textContent = String(markers.length);
    elements.claimMarkersList.textContent = "";
    elements.detailedClaimsDetails.open = false;

    const statusRank = { false: 0, caveated: 1, verified: 2 };
    const sortedMarkers = [...markers].sort((a, b) => {
      const aDeal = DEALBREAKER_RE.test(
        `${a.exact_page_text || ""} ${a.reality_note || ""}`
      )
        ? 0
        : 1;
      const bDeal = DEALBREAKER_RE.test(
        `${b.exact_page_text || ""} ${b.reality_note || ""}`
      )
        ? 0
        : 1;
      if (aDeal !== bDeal) return aDeal - bDeal;
      return (statusRank[a.status] ?? 1) - (statusRank[b.status] ?? 1);
    });

    if (sortedMarkers.length === 0) {
      elements.detailedClaimsDetails.classList.add("hidden");
    } else {
      elements.detailedClaimsDetails.classList.remove("hidden");
      elements.detailedClaimsSummary.textContent = `Expand claim checks (${sortedMarkers.length})`;
      sortedMarkers.forEach((marker) => {
        elements.claimMarkersList.appendChild(buildClaimCard(marker));
      });
    }

    // Tab 3: Ownership (Bold lead phrases + clamped secondary copy)
    const radarItems = Array.isArray(audit.failure_radar) ? audit.failure_radar : [];
    elements.failureRadarList.textContent = "";
    if (radarItems.length === 0) {
      const li = document.createElement("li");
      li.className = "radar-item";
      li.textContent = "No recurring long-term failure patterns flagged.";
      elements.failureRadarList.appendChild(li);
    } else {
      radarItems.forEach((item) => {
        const li = document.createElement("li");
        li.className = "radar-item";
        const { lead, body } = splitLeadAndBody(item);
        const strong = document.createElement("strong");
        strong.className = "lead-bold";
        strong.textContent = body ? `${lead}: ` : lead;
        li.appendChild(strong);
        if (body) {
          const span = document.createElement("span");
          span.className = "secondary-copy";
          span.textContent = body;
          li.appendChild(span);
        }
        elements.failureRadarList.appendChild(li);
      });
    }

    const checklistItems = Array.isArray(audit.unboxing_checklist)
      ? audit.unboxing_checklist
      : [];
    elements.unboxingChecklist.textContent = "";
    checklistItems.forEach((item, index) => {
      const li = document.createElement("li");
      li.className = "checklist-item";

      const label = document.createElement("label");
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.id = `unbox-item-${index}`;

      const textWrap = document.createElement("span");
      textWrap.className = "checklist-text";
      const { lead, body } = splitLeadAndBody(item);
      const strong = document.createElement("strong");
      strong.className = "lead-bold";
      strong.textContent = body ? `${lead} — ` : lead;
      textWrap.appendChild(strong);
      if (body) {
        const rest = document.createElement("span");
        rest.className = "secondary-copy";
        rest.textContent = body;
        textWrap.appendChild(rest);
      }

      label.appendChild(checkbox);
      label.appendChild(textWrap);
      li.appendChild(label);
      elements.unboxingChecklist.appendChild(li);
    });

    const telemetry = audit.telemetry || {};
    elements.telScanned.textContent = String(telemetry.scanned ?? 0);
    elements.telDropped.textContent = String(telemetry.dropped ?? 0);
    elements.telVerified.textContent = String(telemetry.verified ?? 0);

    const sb = audit.source_breakdown || {};
    const breakdownParts = [];
    if (sb.reddit) breakdownParts.push(`Reddit: ${sb.reddit}`);
    if (sb.hackernews) breakdownParts.push(`HN: ${sb.hackernews}`);
    if (sb.stackexchange) breakdownParts.push(`StackExchange: ${sb.stackexchange}`);
    if (sb.exa) breakdownParts.push(`Web/Specs: ${sb.exa}`);
    elements.sourceBreakdownMeta.textContent =
      breakdownParts.length > 0
        ? `Sources: ${breakdownParts.join(" · ")}`
        : "Owner-verified telemetry";

    activateTab(score < 75 ? "picks" : "claims");

    if (autoSpeak && !isMuted && !tabMuted) {
      speakText(briefing);
    }
  }

  async function handleSendChat(text) {
    const query = String(text || "").replace(/\s+/g, " ").trim();
    if (!query) return;

    stopAllSpeech();
    showError("");
    showMicPermissionBar(false);
    elements.askSendBtn.disabled = true;
    elements.liveBriefingText.textContent = `Checking "${query}"...`;

    const backendUrl = normalizeBackendUrl(elements.backendUrlInput.value);
    const prod = latestProduct || {};

    try {
      const response = await fetch(`${backendUrl}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: String(prod.url || ""),
          product_title: String(prod.title || "Current Product"),
          bullets: Array.isArray(prod.bullets) ? prod.bullets.slice(0, 5) : [],
          price_inr: typeof prod.price_inr === "number" ? prod.price_inr : null,
          user_query: query.slice(0, 120),
          distilled_keywords: distillUserQuery(query),
          product_category: String(prod.product_category || currentCategory),
        }),
      });

      if (!response.ok) {
        let detail = response.statusText || "Chat request failed";
        try {
          const errJson = await response.json();
          if (errJson && errJson.detail) detail = String(errJson.detail);
        } catch (_parseErr) {}
        throw new Error(`HTTP ${response.status}: ${detail}`);
      }

      const chatData = await response.json();
      const replyText = String((chatData && chatData.reply) || "").trim();
      if (!replyText) {
        throw new Error("Backend returned an empty chat reply.");
      }

      currentSpokenText = replyText;
      elements.liveBriefingText.textContent = replyText;
      elements.askInput.value = "";
      if (!isMuted && !tabMuted) {
        await speakText(replyText);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      showError(msg);
      elements.liveBriefingText.textContent = `Chat error: ${msg}`;
    } finally {
      elements.askSendBtn.disabled = false;
    }
  }

  async function handleSpeakClick() {
    // Barge-in: immediately stop playing TTS
    stopAllSpeech();
    showMicPermissionBar(false);

    if (isListening && activeRecognition) {
      try {
        activeRecognition.stop();
      } catch (_err) {}
      isListening = false;
      updateSpeakUI(false);
      return;
    }

    const SpeechRecognitionCtor =
      window.SpeechRecognition || window.webkitSpeechRecognition;

    if (!SpeechRecognitionCtor) {
      showMicPermissionBar(true, "Allow mic access");
      return;
    }

    // Trigger Chrome's mic permission prompt (or detect blocked permission) and release stream immediately.
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        stream.getTracks().forEach((track) => track.stop());
      } catch (_micErr) {
        showMicPermissionBar(true, "Allow mic access");
        return;
      }
    }

    try {
      const recognition = new SpeechRecognitionCtor();
      recognition.lang = "en-IN";
      recognition.interimResults = true;
      recognition.continuous = false;
      recognition.maxAlternatives = 1;

      activeRecognition = recognition;
      isListening = true;
      updateSpeakUI(true);

      const inputEl = elements.askInput;
      let captured = "";
      let submitted = false;

      recognition.onresult = (event) => {
        let transcript = "";
        let latestIsFinal = false;
        for (let i = 0; i < event.results.length; i += 1) {
          const result = event.results[i];
          if (result && result[0] && result[0].transcript) {
            transcript += result[0].transcript;
          }
          if (i === event.results.length - 1 && result && result.isFinal) {
            latestIsFinal = true;
          }
        }
        captured = String(transcript).replace(/\s+/g, " ").trim();
        if (inputEl && captured) {
          inputEl.value = captured;
        }
        if (latestIsFinal && captured.length > 0 && !submitted) {
          submitted = true;
          isListening = false;
          updateSpeakUI(false);
          try {
            recognition.stop();
          } catch (_stopErr) {}
          handleSendChat(captured);
        }
      };

      recognition.onerror = (event) => {
        isListening = false;
        updateSpeakUI(false);
        const code = event && event.error;
        if (code === "not-allowed" || code === "service-not-allowed" || code === "audio-capture") {
          showMicPermissionBar(true, "Allow mic access");
        } else if (code !== "aborted" && code !== "no-speech") {
          showMicPermissionBar(true, "Voice failed — type or enable mic");
        }
      };

      recognition.onend = () => {
        isListening = false;
        updateSpeakUI(false);
        if (!submitted) {
          const fallbackText = String(
            captured || (inputEl && inputEl.value) || ""
          )
            .replace(/\s+/g, " ")
            .trim();
          if (fallbackText.length > 0) {
            submitted = true;
            handleSendChat(fallbackText);
          }
        }
      };

      recognition.start();
    } catch (_err) {
      isListening = false;
      updateSpeakUI(false);
      showMicPermissionBar(true, "Allow mic access");
    }
  }

  async function loadInitialState() {
    const stored = await chrome.storage.local.get([
      "backendUrl",
      "userPriorities",
      "gt_muted",
      "gt_bar_enabled",
      "latestAudit",
      "auditStatus",
    ]);
    const backendUrl = normalizeBackendUrl(stored.backendUrl);
    elements.backendUrlInput.value = backendUrl;
    isMuted = stored.gt_muted === true;
    updateMuteUI();
    barEnabled = stored.gt_bar_enabled !== false;
    updateBarToggleUI();

    if (Array.isArray(stored.userPriorities) && stored.userPriorities.length > 0) {
      selectedPriorities = new Set(stored.userPriorities);
    }

    if (stored.latestAudit) {
      renderAuditState(stored.latestAudit, { autoSpeak: false });
    }
    if (
      stored.auditStatus &&
      stored.auditStatus.state === "error" &&
      stored.auditStatus.error
    ) {
      showError(stored.auditStatus.error);
    }

    await detectAndApplyPageContext();
  }

  elements.prioritySelector.addEventListener("click", (event) => {
    const target = event.target.closest(".priority-chip");
    if (!target) return;
    const priority = target.getAttribute("data-priority");
    if (!priority) return;

    if (selectedPriorities.has(priority)) {
      selectedPriorities.delete(priority);
    } else {
      selectedPriorities.add(priority);
    }

    const isSelected = selectedPriorities.has(priority);
    target.classList.toggle("active", isSelected);
    target.setAttribute("aria-pressed", isSelected ? "true" : "false");
    chrome.storage.local
      .set({ userPriorities: [...selectedPriorities] })
      .catch(() => {});
  });

  [elements.tabBtnPicks, elements.tabBtnClaims, elements.tabBtnOwnership].forEach(
    (btn) => {
      btn.addEventListener("click", () => {
        const tabName = btn.getAttribute("data-tab");
        if (tabName) activateTab(tabName);
      });
    }
  );

  elements.speakBtn.addEventListener("click", handleSpeakClick);

  elements.enableMicBtn.addEventListener("click", () => {
    chrome.tabs.create({ url: chrome.runtime.getURL("permission.html") });
  });

  elements.askForm.addEventListener("submit", (event) => {
    event.preventDefault();
    handleSendChat(elements.askInput.value);
  });

  elements.muteBtn.addEventListener("click", () => {
    isMuted = !isMuted;
    if (isMuted) stopAllSpeech();
    updateMuteUI();
    chrome.storage.local.set({ gt_muted: isMuted }).catch(() => {});
  });

  elements.playAudioBtn.addEventListener("click", () => {
    const text = currentSpokenText || elements.liveBriefingText.textContent;
    speakText(text, { forcePlay: true });
  });

  elements.backendForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const normalized = normalizeBackendUrl(elements.backendUrlInput.value);
    elements.backendUrlInput.value = normalized;
    await chrome.storage.local.set({ backendUrl: normalized });
    elements.backendStatus.textContent = `Saved backend URL: ${normalized}`;
    window.setTimeout(() => {
      elements.backendStatus.textContent = "";
    }, 2500);
  });

  elements.auditBtn.addEventListener("click", async () => {
    showError("");
    setAuditLoading(true);
    stopAllSpeech();

    const backendUrl = normalizeBackendUrl(elements.backendUrlInput.value);
    elements.backendUrlInput.value = backendUrl;

    const userPriorities =
      currentCategory === "complex_tech" ? [...selectedPriorities] : [];
    const specificQuery =
      currentCategory === "sensitive_beauty"
        ? String(elements.specificQueryInput.value || "").trim()
        : "";

    await chrome.storage.local.set({
      backendUrl,
      userPriorities,
    });

    try {
      const response = await sendRuntimeMessage({
        type: "RUN_AUDIT",
        backendUrl,
        userPriorities,
        userPriority: userPriorities[0] || "Best Value",
        productCategory: currentCategory,
        specificQuery,
      });

      if (!response || !response.ok) {
        showError((response && response.error) || "Audit request failed.");
        return;
      }

      renderAuditState(response, { autoSpeak: true });
    } catch (err) {
      showError(err instanceof Error ? err.message : String(err));
    } finally {
      setAuditLoading(false);
    }
  });

  elements.toggleBarBtn.addEventListener("click", async () => {
    barEnabled = !barEnabled;
    updateBarToggleUI();
    await chrome.storage.local.set({ gt_bar_enabled: barEnabled });

    const actionType = barEnabled
      ? "GROUNDTRUTH_RESTORE_BAR"
      : "GROUNDTRUTH_HIDE_BAR";

    try {
      const tabs = await chrome.tabs.query({
        active: true,
        lastFocusedWindow: true,
      });
      const activeTab = tabs[0];
      if (activeTab && typeof activeTab.id === "number") {
        await chrome.tabs.sendMessage(activeTab.id, { type: actionType });
        return;
      }
    } catch (_tabErr) {
      // Fallback via background service worker (which injects content.js if needed)
    }

    sendRuntimeMessage({ type: actionType }, { retryOnce: false }).catch(() => {});
  });

  elements.closePanelBtn.addEventListener("click", () => {
    stopAllSpeech();
    if (activeRecognition) {
      try {
        activeRecognition.abort();
      } catch (_err) {}
    }
    window.close();
  });

  chrome.runtime.onMessage.addListener((message) => {
    if (message && message.type === "GROUNDTRUTH_CLOSE_SIDEPANEL") {
      stopAllSpeech();
      if (activeRecognition) {
        try {
          activeRecognition.abort();
        } catch (_err) {}
      }
      window.close();
    }
    return false;
  });

  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName === "local" && changes.gt_muted) {
      isMuted = changes.gt_muted.newValue === true;
      if (isMuted) stopAllSpeech();
      updateMuteUI();
    }
    if (areaName === "local" && changes.gt_bar_enabled) {
      barEnabled = changes.gt_bar_enabled.newValue !== false;
      updateBarToggleUI();
    }
  });

  if (chrome.tabs && chrome.tabs.onActivated) {
    chrome.tabs.onActivated.addListener(() => {
      detectAndApplyPageContext().catch(() => {});
    });
  }
  if (chrome.tabs && chrome.tabs.onUpdated) {
    chrome.tabs.onUpdated.addListener((_tabId, changeInfo) => {
      if (changeInfo.status === "complete") {
        detectAndApplyPageContext().catch(() => {});
      }
    });
  }

  window.addEventListener("unload", () => {
    stopAllSpeech();
  });

  document.addEventListener("DOMContentLoaded", () => {
    loadInitialState().catch((err) => {
      showError(err instanceof Error ? err.message : String(err));
    });
  });
})();
