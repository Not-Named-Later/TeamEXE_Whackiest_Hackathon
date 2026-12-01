const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";

function configureSidePanelBehavior() {
  if (chrome.sidePanel && typeof chrome.sidePanel.setPanelBehavior === "function") {
    chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
  }
}

chrome.runtime.onInstalled.addListener(() => {
  configureSidePanelBehavior();
  chrome.storage.local.get(["backendUrl"]).then((stored) => {
    if (!stored.backendUrl) {
      chrome.storage.local.set({ backendUrl: DEFAULT_BACKEND_URL }).catch(() => {});
    }
  });
});

configureSidePanelBehavior();

function normalizeBackendUrl(rawUrl) {
  const cleaned = String(rawUrl || "").trim().replace(/\/+$/, "");
  return cleaned || DEFAULT_BACKEND_URL;
}

async function getBackendUrl(overrideUrl) {
  if (overrideUrl && String(overrideUrl).trim()) {
    const normalized = normalizeBackendUrl(overrideUrl);
    await chrome.storage.local.set({ backendUrl: normalized });
    return normalized;
  }
  const stored = await chrome.storage.local.get(["backendUrl"]);
  return normalizeBackendUrl(stored.backendUrl);
}

function isSupportedPageUrl(url) {
  if (!url) return false;
  return /^(https?|file):\/\//i.test(url);
}

async function sendTabMessageWithInjection(tabId, payload) {
  try {
    return await chrome.tabs.sendMessage(tabId, payload);
  } catch (initialError) {
    // Content script may not be loaded on tabs opened prior to extension reload.
    try {
      await chrome.scripting.executeScript({
        target: { tabId },
        files: ["content.js"],
      });
      return await chrome.tabs.sendMessage(tabId, payload);
    } catch (_injectError) {
      throw initialError;
    }
  }
}

async function parseErrorMessage(response) {
  try {
    const data = await response.json();
    if (data && typeof data.detail === "string" && data.detail.trim()) {
      return data.detail.trim();
    }
  } catch (_err) {
    // Fall back to HTTP status text below.
  }
  return `Backend responded with HTTP ${response.status} ${response.statusText || ""}`.trim();
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode.apply(null, chunk);
  }
  return btoa(binary);
}

async function handleRunAudit(message) {
  const backendUrl = await getBackendUrl(message.backendUrl);

  const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const activeTab = tabs[0];
  if (!activeTab || typeof activeTab.id !== "number") {
    throw new Error("No active browser tab found to audit.");
  }
  if (!isSupportedPageUrl(activeTab.url)) {
    throw new Error(
      "Cannot audit internal browser pages. Open a product listing or demo_page.html first."
    );
  }

  await chrome.storage.local.set({
    auditStatus: { state: "loading", tabUrl: activeTab.url, updatedAt: Date.now() },
  });

  let extractionResponse;
  try {
    extractionResponse = await sendTabMessageWithInjection(activeTab.id, {
      type: "EXTRACT_PRODUCT",
    });
  } catch (err) {
    const msg =
      activeTab.url.startsWith("file://")
        ? "Could not access local file tab. Enable 'Allow access to file URLs' in chrome://extensions or serve demo_page.html over http://127.0.0.1."
        : `Could not read page content: ${err instanceof Error ? err.message : String(err)}`;
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: msg, updatedAt: Date.now() },
    });
    throw new Error(msg);
  }

  if (!extractionResponse || !extractionResponse.ok || !extractionResponse.data) {
    const errMsg =
      (extractionResponse && extractionResponse.error) ||
      "Failed to extract product details from the active page.";
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: errMsg, updatedAt: Date.now() },
    });
    throw new Error(errMsg);
  }

  const extracted = extractionResponse.data;
  const auditRequest = {
    url: String(extracted.url || activeTab.url || ""),
    title: String(extracted.title || activeTab.title || ""),
    bullets: Array.isArray(extracted.bullets)
      ? extracted.bullets.map((b) => String(b)).filter(Boolean)
      : [],
    seller_name: String(extracted.seller_name || ""),
    return_policy: String(extracted.return_policy || ""),
  };

  if (!auditRequest.title.trim()) {
    const errMsg = "Could not detect a product title on this page.";
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: errMsg, updatedAt: Date.now() },
    });
    throw new Error(errMsg);
  }

  let response;
  try {
    response = await fetch(`${backendUrl}/audit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(auditRequest),
    });
  } catch (networkErr) {
    const errMsg = `Could not reach backend at ${backendUrl}. Ensure FastAPI is running on 127.0.0.1:8000.`;
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: errMsg, updatedAt: Date.now() },
    });
    throw new Error(errMsg);
  }

  if (!response.ok) {
    const errMsg = await parseErrorMessage(response);
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: errMsg, updatedAt: Date.now() },
    });
    throw new Error(errMsg);
  }

  const auditResponse = await response.json();

  let highlightedCount = 0;
  try {
    const highlightResult = await sendTabMessageWithInjection(activeTab.id, {
      type: "HIGHLIGHT_CLAIMS",
      claim_markers: Array.isArray(auditResponse.claim_markers)
        ? auditResponse.claim_markers
        : [],
    });
    if (highlightResult && highlightResult.ok) {
      highlightedCount = Number(highlightResult.highlightedCount || 0);
    }
  } catch (_highlightErr) {
    // Non-fatal if tab navigated away before highlighting completed.
  }

  const latestAudit = {
    audit: auditResponse,
    product: auditRequest,
    tabUrl: activeTab.url,
    highlightedCount,
    timestamp: Date.now(),
  };

  await chrome.storage.local.set({
    latestAudit,
    auditStatus: { state: "done", tabUrl: activeTab.url, updatedAt: Date.now() },
  });

  return latestAudit;
}

async function handlePlayAudio(message) {
  const backendUrl = await getBackendUrl(message.backendUrl);
  const text = String(message.text || "").trim();
  if (!text) {
    throw new Error("No audit summary text available to narrate.");
  }

  const audioRequest = {
    text,
    language: String(message.language || "en").trim() || "en",
  };

  let response;
  try {
    response = await fetch(`${backendUrl}/audio`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(audioRequest),
    });
  } catch (_networkErr) {
    throw new Error(`Could not reach audio endpoint at ${backendUrl}/audio.`);
  }

  if (!response.ok) {
    const errMsg = await parseErrorMessage(response);
    throw new Error(errMsg);
  }

  const buffer = await response.arrayBuffer();
  if (!buffer || buffer.byteLength === 0) {
    throw new Error("Backend returned an empty audio stream.");
  }

  return {
    audioBase64: arrayBufferToBase64(buffer),
    mimeType: response.headers.get("content-type") || "audio/mpeg",
  };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message.type !== "string") {
    return false;
  }

  if (message.type === "RUN_AUDIT") {
    handleRunAudit(message)
      .then((result) => sendResponse({ ok: true, ...result }))
      .catch((err) =>
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        })
      );
    return true;
  }

  if (message.type === "PLAY_AUDIO") {
    handlePlayAudio(message)
      .then((result) => sendResponse({ ok: true, ...result }))
      .catch((err) =>
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        })
      );
    return true;
  }

  return false;
});
