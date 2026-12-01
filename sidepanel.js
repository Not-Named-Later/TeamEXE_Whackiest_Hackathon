(() => {
  const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";

  const elements = {
    backendForm: document.getElementById("backend-form"),
    backendUrlInput: document.getElementById("backend-url"),
    backendStatus: document.getElementById("backend-status"),
    cacheBadge: document.getElementById("cache-badge"),
    auditBtn: document.getElementById("audit-btn"),
    auditBtnLabel: document.getElementById("audit-btn-label"),
    errorBanner: document.getElementById("error-banner"),
    emptyState: document.getElementById("empty-state"),
    resultsContainer: document.getElementById("results-container"),
    scoreRing: document.getElementById("score-ring"),
    truthScoreValue: document.getElementById("truth-score-value"),
    scoreVerdict: document.getElementById("score-verdict"),
    productTitle: document.getElementById("product-title"),
    highlightMeta: document.getElementById("highlight-meta"),
    telScanned: document.getElementById("tel-scanned"),
    telDropped: document.getElementById("tel-dropped"),
    telVerified: document.getElementById("tel-verified"),
    audioSummaryText: document.getElementById("audio-summary-text"),
    listenBtn: document.getElementById("listen-btn"),
    audioError: document.getElementById("audio-error"),
    summaryAudio: document.getElementById("summary-audio"),
    sellerName: document.getElementById("seller-name"),
    sellerRiskBadge: document.getElementById("seller-risk-badge"),
    sellerWarnings: document.getElementById("seller-warnings"),
    sellerSafeNote: document.getElementById("seller-safe-note"),
    claimsCount: document.getElementById("claims-count"),
    claimMarkersList: document.getElementById("claim-markers-list"),
    failureRadarList: document.getElementById("failure-radar-list"),
    unboxingChecklist: document.getElementById("unboxing-checklist"),
  };

  let currentAudioObjectUrl = null;
  let currentAudioSummary = "";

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

  function showAudioError(message) {
    if (!message) {
      elements.audioError.textContent = "";
      elements.audioError.classList.add("hidden");
      return;
    }
    elements.audioError.textContent = message;
    elements.audioError.classList.remove("hidden");
  }

  function setAuditLoading(isLoading) {
    elements.auditBtn.disabled = isLoading;
    elements.auditBtnLabel.textContent = isLoading
      ? "Auditing Listing..."
      : "Audit Current Page";
  }

  function resetAudioPlayer() {
    if (currentAudioObjectUrl) {
      URL.revokeObjectURL(currentAudioObjectUrl);
      currentAudioObjectUrl = null;
    }
    elements.summaryAudio.pause();
    elements.summaryAudio.removeAttribute("src");
    elements.summaryAudio.classList.add("hidden");
    showAudioError("");
  }

  function isSafeHttpUrl(url) {
    try {
      const parsed = new URL(url);
      return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch (_err) {
      return false;
    }
  }

  function base64ToBlobUrl(base64, mimeType) {
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    const blob = new Blob([bytes], { type: mimeType || "audio/mpeg" });
    return URL.createObjectURL(blob);
  }

  function renderAuditState(state) {
    if (!state || !state.audit) {
      elements.emptyState.classList.remove("hidden");
      elements.resultsContainer.classList.add("hidden");
      elements.cacheBadge.className = "pill pill-hidden";
      elements.cacheBadge.textContent = "";
      return;
    }

    const { audit, product, highlightedCount } = state;

    elements.emptyState.classList.add("hidden");
    elements.resultsContainer.classList.remove("hidden");
    resetAudioPlayer();

    // Cache badge
    elements.cacheBadge.className = audit.cached
      ? "pill pill-cached"
      : "pill pill-live";
    elements.cacheBadge.textContent = audit.cached ? "Cached" : "Live";

    // Truth score
    const score = Number.isFinite(Number(audit.truth_score))
      ? Math.max(0, Math.min(100, Math.round(Number(audit.truth_score))))
      : 0;
    elements.truthScoreValue.textContent = String(score);
    elements.scoreRing.className = "score-ring";
    if (score >= 75) {
      elements.scoreRing.classList.add("score-high");
      elements.scoreVerdict.textContent = "High Trust";
    } else if (score >= 50) {
      elements.scoreRing.classList.add("score-mid");
      elements.scoreVerdict.textContent = "Mixed / Caveated";
    } else {
      elements.scoreRing.classList.add("score-low");
      elements.scoreVerdict.textContent = "Low Trust";
    }

    elements.productTitle.textContent =
      (product && product.title) || "Audited Product Listing";
    const totalMarkers = Array.isArray(audit.claim_markers)
      ? audit.claim_markers.length
      : 0;
    elements.highlightMeta.textContent =
      totalMarkers > 0
        ? `Highlighted ${Number(highlightedCount || 0)} of ${totalMarkers} claim markers on page`
        : "Audit complete";

    // Telemetry
    const telemetry = audit.telemetry || {};
    elements.telScanned.textContent = String(telemetry.scanned ?? 0);
    elements.telDropped.textContent = String(telemetry.dropped ?? 0);
    elements.telVerified.textContent = String(telemetry.verified ?? 0);

    // Audio summary
    currentAudioSummary = String(audit.audio_summary || "").trim();
    elements.audioSummaryText.textContent =
      currentAudioSummary || "No spoken summary available.";
    elements.listenBtn.disabled = !currentAudioSummary;

    // Seller safety
    const sellerSafety = audit.seller_safety || {
      seller_name: "Unknown Seller",
      risk_level: "medium",
      warnings: [],
    };
    const riskLevel = ["low", "medium", "high"].includes(sellerSafety.risk_level)
      ? sellerSafety.risk_level
      : "medium";
    elements.sellerName.textContent = sellerSafety.seller_name || "Unknown Seller";
    elements.sellerRiskBadge.className = `pill pill-${riskLevel}`;
    elements.sellerRiskBadge.textContent = `${riskLevel.toUpperCase()} RISK`;

    elements.sellerWarnings.textContent = "";
    const warnings = Array.isArray(sellerSafety.warnings)
      ? sellerSafety.warnings
      : [];
    if (warnings.length > 0) {
      elements.sellerSafeNote.classList.add("hidden");
      elements.sellerWarnings.classList.remove("hidden");
      warnings.forEach((warning) => {
        const li = document.createElement("li");
        li.textContent = String(warning);
        elements.sellerWarnings.appendChild(li);
      });
    } else {
      elements.sellerWarnings.classList.add("hidden");
      elements.sellerSafeNote.classList.remove("hidden");
    }

    // Claim markers
    const markers = Array.isArray(audit.claim_markers)
      ? audit.claim_markers
      : [];
    elements.claimsCount.textContent = String(markers.length);
    elements.claimMarkersList.textContent = "";

    if (markers.length === 0) {
      const emptyNote = document.createElement("p");
      emptyNote.className = "meta-caption";
      emptyNote.textContent = "No specific page claims were flagged.";
      elements.claimMarkersList.appendChild(emptyNote);
    } else {
      markers.forEach((marker) => {
        const status = ["false", "caveated", "verified"].includes(marker.status)
          ? marker.status
          : "caveated";
        const card = document.createElement("article");
        card.className = `claim-card claim-${status}`;

        const top = document.createElement("div");
        top.className = "claim-top";
        const badge = document.createElement("span");
        badge.className = `pill pill-${status}`;
        badge.textContent = status.toUpperCase();
        top.appendChild(badge);
        card.appendChild(top);

        const quote = document.createElement("p");
        quote.className = "claim-quote";
        quote.textContent = `"${String(marker.exact_page_text || "")}"`;
        card.appendChild(quote);

        const note = document.createElement("p");
        note.className = "claim-note";
        note.textContent = String(marker.reality_note || "");
        card.appendChild(note);

        if (marker.source_url && isSafeHttpUrl(marker.source_url)) {
          const link = document.createElement("a");
          link.className = "claim-source";
          link.href = marker.source_url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = "View Reddit Source";
          card.appendChild(link);
        }

        elements.claimMarkersList.appendChild(card);
      });
    }

    // Failure radar
    const radarItems = Array.isArray(audit.failure_radar)
      ? audit.failure_radar
      : [];
    elements.failureRadarList.textContent = "";
    if (radarItems.length === 0) {
      const li = document.createElement("li");
      li.textContent = "No recurring long-term failure patterns flagged.";
      elements.failureRadarList.appendChild(li);
    } else {
      radarItems.forEach((item) => {
        const li = document.createElement("li");
        li.textContent = String(item);
        elements.failureRadarList.appendChild(li);
      });
    }

    // Unboxing checklist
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

      const textSpan = document.createElement("span");
      textSpan.textContent = String(item);

      label.appendChild(checkbox);
      label.appendChild(textSpan);
      li.appendChild(label);
      elements.unboxingChecklist.appendChild(li);
    });
  }

  async function loadInitialState() {
    const stored = await chrome.storage.local.get([
      "backendUrl",
      "latestAudit",
      "auditStatus",
    ]);
    const backendUrl = normalizeBackendUrl(stored.backendUrl);
    elements.backendUrlInput.value = backendUrl;

    if (stored.latestAudit) {
      renderAuditState(stored.latestAudit);
    }
    if (stored.auditStatus && stored.auditStatus.state === "error" && stored.auditStatus.error) {
      showError(stored.auditStatus.error);
    }
  }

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
    showAudioError("");
    setAuditLoading(true);

    const backendUrl = normalizeBackendUrl(elements.backendUrlInput.value);
    elements.backendUrlInput.value = backendUrl;
    await chrome.storage.local.set({ backendUrl });

    try {
      const response = await chrome.runtime.sendMessage({
        type: "RUN_AUDIT",
        backendUrl,
      });

      if (!response || !response.ok) {
        showError((response && response.error) || "Audit request failed.");
        return;
      }

      renderAuditState(response);
    } catch (err) {
      showError(err instanceof Error ? err.message : String(err));
    } finally {
      setAuditLoading(false);
    }
  });

  elements.listenBtn.addEventListener("click", async () => {
    if (!currentAudioSummary) return;

    showAudioError("");
    elements.listenBtn.disabled = true;
    elements.listenBtn.textContent = "Generating Audio...";

    const backendUrl = normalizeBackendUrl(elements.backendUrlInput.value);

    try {
      const response = await chrome.runtime.sendMessage({
        type: "PLAY_AUDIO",
        text: currentAudioSummary,
        language: "en",
        backendUrl,
      });

      if (!response || !response.ok || !response.audioBase64) {
        showAudioError((response && response.error) || "Failed to generate audio summary.");
        return;
      }

      resetAudioPlayer();
      currentAudioObjectUrl = base64ToBlobUrl(
        response.audioBase64,
        response.mimeType || "audio/mpeg"
      );
      elements.summaryAudio.src = currentAudioObjectUrl;
      elements.summaryAudio.classList.remove("hidden");

      try {
        await elements.summaryAudio.play();
      } catch (_autoplayErr) {
        // User can press play directly on the revealed audio controls if autoplay is blocked.
      }
    } catch (err) {
      showAudioError(err instanceof Error ? err.message : String(err));
    } finally {
      elements.listenBtn.disabled = false;
      elements.listenBtn.textContent = "Listen to Summary";
    }
  });

  window.addEventListener("unload", () => {
    if (currentAudioObjectUrl) {
      URL.revokeObjectURL(currentAudioObjectUrl);
    }
  });

  document.addEventListener("DOMContentLoaded", () => {
    loadInitialState().catch((err) => {
      showError(err instanceof Error ? err.message : String(err));
    });
  });
})();
