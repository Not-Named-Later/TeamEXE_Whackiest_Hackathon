const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";

function configureSidePanelBehavior() {
  try {
    if (
      typeof chrome !== "undefined" &&
      chrome.sidePanel &&
      typeof chrome.sidePanel.setPanelBehavior === "function"
    ) {
      chrome.sidePanel
        .setPanelBehavior({ openPanelOnActionClick: true })
        .catch(() => {});
    }
  } catch (_err) {
    // Guard against unsupported Chrome builds
  }
}

try {
  if (chrome.runtime && chrome.runtime.onInstalled) {
    chrome.runtime.onInstalled.addListener(() => {
      configureSidePanelBehavior();
      if (chrome.storage && chrome.storage.local) {
        chrome.storage.local
          .get(["backendUrl"])
          .then((stored) => {
            if (!stored.backendUrl) {
              chrome.storage.local
                .set({ backendUrl: DEFAULT_BACKEND_URL })
                .catch(() => {});
            }
          })
          .catch(() => {});
      }
    });
  }
} catch (_err) {}

configureSidePanelBehavior();

function normalizeBackendUrl(rawUrl) {
  const cleaned = String(rawUrl || "").trim().replace(/\/+$/, "");
  return cleaned || DEFAULT_BACKEND_URL;
}

async function getBackendUrl(overrideUrl) {
  try {
    if (overrideUrl && String(overrideUrl).trim()) {
      const normalized = normalizeBackendUrl(overrideUrl);
      await chrome.storage.local.set({ backendUrl: normalized });
      return normalized;
    }
    const stored = await chrome.storage.local.get(["backendUrl"]);
    return normalizeBackendUrl(stored && stored.backendUrl);
  } catch (_err) {
    return DEFAULT_BACKEND_URL;
  }
}

function isSupportedPageUrl(url) {
  if (!url) return false;
  return /^(https?|file):\/\//i.test(url);
}

async function fetchWithTimeout(url, options, timeoutMs) {
  const controller = new AbortController();
  const timerId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timerId);
  }
}

async function safeParseJson(response) {
  try {
    const raw = await response.text();
    if (!raw) return {};
    try {
      return JSON.parse(raw);
    } catch (_jsonErr) {
      return { detail: raw.slice(0, 200) };
    }
  } catch (_err) {
    return {};
  }
}

async function sendTabMessageWithInjection(tabId, payload) {
  try {
    return await chrome.tabs.sendMessage(tabId, payload);
  } catch (initialError) {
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

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 4096;
  const chunks = [];
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const end = Math.min(i + chunkSize, bytes.length);
    let part = "";
    for (let j = i; j < end; j += 1) {
      part += String.fromCharCode(bytes[j]);
    }
    chunks.push(part);
  }
  return btoa(chunks.join(""));
}

async function handleRunAudit(msg) {
  const backendUrl = await getBackendUrl(msg.backendUrl);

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

  const tabMuted = Boolean(activeTab.mutedInfo && activeTab.mutedInfo.muted);

  await chrome.storage.local.set({
    auditStatus: { state: "loading", tabUrl: activeTab.url, updatedAt: Date.now() },
  });

  let extractionResponse;
  try {
    extractionResponse = await sendTabMessageWithInjection(activeTab.id, {
      type: "EXTRACT_PRODUCT",
    });
  } catch (err) {
    const errMsg =
      activeTab.url.startsWith("file://")
        ? "Could not access local file tab. Enable 'Allow access to file URLs' in chrome://extensions or serve demo_page.html over http://127.0.0.1."
        : `Could not read page content: ${err instanceof Error ? err.message : String(err)}`;
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: errMsg, updatedAt: Date.now() },
    });
    throw new Error(errMsg);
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
  const productCategory = ["complex_tech", "sensitive_beauty", "simple_goods"].includes(
    extracted.product_category
  )
    ? extracted.product_category
    : ["complex_tech", "sensitive_beauty", "simple_goods"].includes(msg.productCategory)
    ? msg.productCategory
    : "complex_tech";

  const incomingPriorities = Array.isArray(msg.userPriorities)
    ? msg.userPriorities.map((p) => String(p || "").trim()).filter(Boolean)
    : [];
  const userPriorities =
    productCategory === "complex_tech" ? incomingPriorities : [];
  const userPriority =
    userPriorities[0] ||
    (productCategory === "complex_tech"
      ? String(msg.userPriority || "Best Value").trim() || "Best Value"
      : "");

  const specificQuery =
    productCategory === "sensitive_beauty"
      ? String(msg.specificQuery || "").trim()
      : "";

  const rawPrice = extracted.price_inr;
  const parsedPrice =
    rawPrice !== null &&
    rawPrice !== undefined &&
    rawPrice !== "" &&
    Number.isFinite(Number(rawPrice)) &&
    Number(rawPrice) > 0
      ? Number(rawPrice)
      : null;

  await chrome.storage.local.set({ userPriorities });

  const auditRequest = {
    url: String(extracted.url || activeTab.url || ""),
    title: String(extracted.title || activeTab.title || ""),
    bullets: Array.isArray(extracted.bullets)
      ? extracted.bullets.map((b) => String(b)).filter(Boolean)
      : [],
    page_reviews: Array.isArray(extracted.page_reviews)
      ? extracted.page_reviews.map((r) => String(r)).filter(Boolean).slice(0, 5)
      : [],
    seller_name: String(extracted.seller_name || ""),
    return_policy: String(extracted.return_policy || ""),
    user_priority: userPriority || "Best Value",
    user_priorities: userPriorities,
    price_inr: parsedPrice,
    product_category: productCategory,
    specific_query: specificQuery,
  };

  if (!auditRequest.title.trim()) {
    const errMsg = "Could not detect a product title on this page.";
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: errMsg, updatedAt: Date.now() },
    });
    throw new Error(errMsg);
  }

  let res;
  try {
    res = await fetchWithTimeout(
      `${backendUrl}/audit`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(auditRequest),
      },
      30000
    );
  } catch (netErr) {
    const errMsg = `Could not reach backend at ${backendUrl}/audit (${
      netErr instanceof Error ? netErr.message : String(netErr)
    })`;
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: errMsg, updatedAt: Date.now() },
    });
    throw new Error(errMsg);
  }

  const auditResponse = await safeParseJson(res);
  if (!res.ok) {
    const errMsg =
      (auditResponse && auditResponse.detail) || `HTTP ${res.status}`;
    await chrome.storage.local.set({
      auditStatus: { state: "error", error: String(errMsg), updatedAt: Date.now() },
    });
    throw new Error(String(errMsg));
  }

  let highlightedCount = 0;
  try {
    const highlightResult = await sendTabMessageWithInjection(activeTab.id, {
      type: "HIGHLIGHT_CLAIMS",
      claim_markers: Array.isArray(auditResponse.claim_markers)
        ? auditResponse.claim_markers
        : [],
      audit: auditResponse,
      product: auditRequest,
      tabMuted,
    });
    if (highlightResult && highlightResult.ok) {
      highlightedCount = Number(highlightResult.highlightedCount || 0);
    }
  } catch (_highlightErr) {}

  const latestAudit = {
    audit: auditResponse,
    product: auditRequest,
    tabUrl: activeTab.url,
    tabMuted,
    highlightedCount,
    timestamp: Date.now(),
  };

  await chrome.storage.local.set({
    latestAudit,
    auditStatus: { state: "done", tabUrl: activeTab.url, updatedAt: Date.now() },
  });

  return latestAudit;
}

async function handleDetectPageContext() {
  const tabs = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const activeTab = tabs[0];
  if (!activeTab || typeof activeTab.id !== "number" || !isSupportedPageUrl(activeTab.url)) {
    return {
      product_category: "complex_tech",
      tech_subtype: "phone",
      title: "",
    };
  }
  try {
    const resp = await sendTabMessageWithInjection(activeTab.id, {
      type: "DETECT_PAGE_CONTEXT",
    });
    if (resp && resp.ok && resp.data) {
      return resp.data;
    }
  } catch (_err) {}
  return {
    product_category: "complex_tech",
    tech_subtype: "phone",
    title: activeTab.title || "",
  };
}

// Strictly synchronous (NON-async) message listener so Chrome keeps async channels open reliably.
chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const type = msg?.type || msg?.action;
  if (!type || typeof type !== "string") {
    return false;
  }

  if (type === "GROUNDTRUTH_PING") {
    sendResponse({ ok: true });
    return false;
  }

  if (type === "GROUNDTRUTH_AUDIT") {
    (async () => {
      try {
        const backendUrl = await getBackendUrl(msg.backendUrl);
        const payload = msg.payload || {};
        const res = await fetchWithTimeout(
          `${backendUrl}/audit`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          },
          30000
        );
        const json = await safeParseJson(res);
        const tabMuted = Boolean(
          sender && sender.tab && sender.tab.mutedInfo && sender.tab.mutedInfo.muted
        );

        if (res.ok) {
          const latestAudit = {
            audit: json,
            product: payload,
            tabUrl: (sender && sender.tab && sender.tab.url) || payload.url || "",
            tabMuted,
            highlightedCount: 0,
            timestamp: Date.now(),
          };
          chrome.storage.local
            .set({
              latestAudit,
              auditStatus: {
                state: "done",
                tabUrl: latestAudit.tabUrl,
                updatedAt: Date.now(),
              },
            })
            .catch(() => {});
        }

        sendResponse({
          ok: res.ok,
          status: res.status,
          data: json,
          audit: res.ok ? json : null,
          tabMuted,
          error: res.ok ? "" : String((json && json.detail) || `HTTP ${res.status}`),
        });
      } catch (err) {
        sendResponse({
          ok: false,
          status: 0,
          error: err instanceof Error ? err.message : String(err),
        });
      }
    })();
    return true;
  }

  if (type === "GROUNDTRUTH_CHAT") {
    (async () => {
      try {
        const backendUrl = await getBackendUrl(msg.backendUrl);
        const src = msg.payload || msg;
        const rawPrice = src.price_inr;
        const parsedPrice =
          rawPrice !== null &&
          rawPrice !== undefined &&
          rawPrice !== "" &&
          Number.isFinite(Number(rawPrice)) &&
          Number(rawPrice) > 0
            ? Number(rawPrice)
            : null;

        const payload = {
          url: String(src.url || (sender && sender.tab && sender.tab.url) || ""),
          product_title: String(src.product_title || ""),
          bullets: Array.isArray(src.bullets)
            ? src.bullets.map((b) => String(b)).filter(Boolean).slice(0, 5)
            : [],
          price_inr: parsedPrice,
          user_query: String(src.user_query || ""),
          distilled_keywords: Array.isArray(src.distilled_keywords)
            ? src.distilled_keywords.map((k) => String(k)).filter(Boolean)
            : [],
          product_category: String(src.product_category || "complex_tech"),
        };

        const res = await fetchWithTimeout(
          `${backendUrl}/chat`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          },
          15000
        );
        const json = await safeParseJson(res);
        const tabMuted = Boolean(
          sender && sender.tab && sender.tab.mutedInfo && sender.tab.mutedInfo.muted
        );

        sendResponse({
          ok: res.ok,
          status: res.status,
          data: json,
          reply: String((json && json.reply) || ""),
          used_escalation: Boolean(json && json.used_escalation),
          tabMuted,
          error: res.ok ? "" : String((json && json.detail) || `HTTP ${res.status}`),
        });
      } catch (err) {
        sendResponse({
          ok: false,
          status: 0,
          reply: "",
          error: err instanceof Error ? err.message : String(err),
        });
      }
    })();
    return true;
  }

  if (type === "GROUNDTRUTH_AUDIO" || type === "PLAY_AUDIO") {
    (async () => {
      try {
        const backendUrl = await getBackendUrl(msg.backendUrl);
        const src = msg.payload || msg;
        const text = String(src.text || "").trim();
        if (!text) {
          sendResponse({ ok: false, error: "No text provided for audio synthesis." });
          return;
        }
        const language = String(src.language || "en").trim() || "en";

        const res = await fetchWithTimeout(
          `${backendUrl}/audio`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, language }),
          },
          15000
        );

        if (!res.ok) {
          const errJson = await safeParseJson(res);
          sendResponse({
            ok: false,
            status: res.status,
            error: String((errJson && errJson.detail) || `HTTP ${res.status}`),
          });
          return;
        }

        const buffer = await res.arrayBuffer();
        if (!buffer || buffer.byteLength === 0) {
          sendResponse({ ok: false, error: "Backend returned an empty audio stream." });
          return;
        }

        const rawMime = (res.headers.get("content-type") || "audio/mpeg")
          .split(";")[0]
          .trim();
        const mimeType = rawMime.startsWith("audio/") ? rawMime : "audio/mpeg";
        const audioBase64 = arrayBufferToBase64(buffer);
        const audioDataUrl = `data:${mimeType};base64,${audioBase64}`;

        sendResponse({
          ok: true,
          audioDataUrl,
          audioBase64,
          mimeType,
          data: { audioDataUrl, audioBase64, mimeType },
        });
      } catch (err) {
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        });
      }
    })();
    return true;
  }

  if (type === "RUN_AUDIT") {
    (async () => {
      try {
        const result = await handleRunAudit(msg);
        sendResponse({ ok: true, ...result });
      } catch (err) {
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        });
      }
    })();
    return true;
  }

  if (type === "DETECT_PAGE_CONTEXT") {
    (async () => {
      try {
        const data = await handleDetectPageContext();
        sendResponse({ ok: true, data });
      } catch (_err) {
        sendResponse({
          ok: true,
          data: { product_category: "complex_tech", tech_subtype: "phone", title: "" },
        });
      }
    })();
    return true;
  }

  if (type === "GROUNDTRUTH_DISMISS_ALL") {
    (async () => {
      try {
        let windowId = sender && sender.tab && sender.tab.windowId;
        if (!windowId && chrome.windows && chrome.windows.getLastFocused) {
          try {
            const win = await chrome.windows.getLastFocused();
            windowId = win && win.id;
          } catch (_err) {}
        }
        try {
          if (
            typeof chrome !== "undefined" &&
            chrome.sidePanel &&
            typeof chrome.sidePanel.close === "function" &&
            windowId
          ) {
            chrome.sidePanel.close({ windowId }).catch(() => {});
          }
        } catch (_sideErr) {}
        chrome.runtime
          .sendMessage({ type: "GROUNDTRUTH_CLOSE_SIDEPANEL" })
          .catch(() => {});
        sendResponse({ ok: true });
      } catch (err) {
        sendResponse({ ok: false, error: String(err) });
      }
    })();
    return true;
  }

  if (type === "GROUNDTRUTH_RESTORE_BAR" || type === "GROUNDTRUTH_HIDE_BAR") {
    (async () => {
      try {
        const tabs = await chrome.tabs.query({
          active: true,
          lastFocusedWindow: true,
        });
        const activeTab = tabs[0];
        if (
          !activeTab ||
          typeof activeTab.id !== "number" ||
          !isSupportedPageUrl(activeTab.url)
        ) {
          sendResponse({ ok: false, error: "No supported active product tab." });
          return;
        }
        const res = await sendTabMessageWithInjection(activeTab.id, {
          type,
        });
        sendResponse(res || { ok: true });
      } catch (err) {
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        });
      }
    })();
    return true;
  }

  if (type === "GROUNDTRUTH_OPEN_MIC_PERMISSION") {
    (async () => {
      try {
        await chrome.tabs.create({ url: chrome.runtime.getURL("permission.html") });
        sendResponse({ ok: true });
      } catch (err) {
        sendResponse({
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        });
      }
    })();
    return true;
  }

  return false;
});
