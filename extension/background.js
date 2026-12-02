const DEFAULT_BACKEND_URL = "https://teamexewhackiesthackathon-production.up.railway.app";
const LEGACY_LOCAL_BACKEND_URL = "http://127.0.0.1:8000";

function safePost(port, payload) {
  try {
    port.postMessage(payload);
  } catch (_err) {
    // Port was closed by tab navigation/unload.
  }
}

// Primary MV3 Port Bridge
chrome.runtime.onConnect.addListener((port) => {
  if (!port || port.name !== "groundtruth") {
    return;
  }

  port.onMessage.addListener(async (msg) => {
    const reqId = msg && msg.reqId;
    const type = (msg && (msg.type || msg.action)) || "";
    const payload = (msg && msg.payload) || {};

    try {
      if (type === "GROUNDTRUTH_AUDIT") {
        const backendUrl = await getBackendUrl(msg.backendUrl);
        const res = await fetchWithTimeout(
          `${backendUrl}/audit`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          },
          45000
        );
        const json = await safeParseJson(res);
        const tabMuted = Boolean(
          port.sender &&
            port.sender.tab &&
            port.sender.tab.mutedInfo &&
            port.sender.tab.mutedInfo.muted
        );

        if (res.ok) {
          const latestAudit = {
            audit: json,
            product: payload,
            tabUrl:
              (port.sender && port.sender.tab && port.sender.tab.url) ||
              payload.url ||
              "",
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

        safePost(port, {
          reqId,
          ok: res.ok,
          status: res.status,
          data: json,
          audit: res.ok ? json : null,
          tabMuted,
          error: res.ok ? "" : String((json && json.detail) || `HTTP ${res.status}`),
        });
        return;
      }

      if (type === "GROUNDTRUTH_CHAT") {
        const backendUrl = await getBackendUrl(msg.backendUrl);
        const rawPrice = payload.price_inr;
        const parsedPrice =
          rawPrice !== null &&
          rawPrice !== undefined &&
          rawPrice !== "" &&
          Number.isFinite(Number(rawPrice)) &&
          Number(rawPrice) > 0
            ? Number(rawPrice)
            : null;

        const cleanPayload = {
          url: String(
            payload.url ||
              (port.sender && port.sender.tab && port.sender.tab.url) ||
              ""
          ),
          product_title: String(payload.product_title || ""),
          bullets: Array.isArray(payload.bullets)
            ? payload.bullets.map((b) => String(b)).filter(Boolean).slice(0, 10)
            : [],
          price_inr: parsedPrice,
          user_query: String(payload.user_query || ""),
          distilled_keywords: Array.isArray(payload.distilled_keywords)
            ? payload.distilled_keywords.map((k) => String(k)).filter(Boolean)
            : [],
          product_category: String(payload.product_category || "general_goods"),
        };

        const res = await fetchWithTimeout(
          `${backendUrl}/chat`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(cleanPayload),
          },
          20000
        );
        const json = await safeParseJson(res);
        safePost(port, {
          reqId,
          ok: res.ok,
          status: res.status,
          data: json,
          reply: String((json && json.reply) || ""),
          citations: Array.isArray(json && json.citations) ? json.citations : [],
          used_escalation: Boolean(json && json.used_escalation),
          error: res.ok ? "" : String((json && json.detail) || `HTTP ${res.status}`),
        });
        return;
      }

      if (type === "GROUNDTRUTH_AUDIO") {
        const backendUrl = await getBackendUrl(msg.backendUrl);
        const text = String(payload.text || "").trim();
        if (!text) {
          safePost(port, {
            reqId,
            ok: false,
            error: "No text provided for audio synthesis.",
          });
          return;
        }
        const language = String(payload.language || "en").trim() || "en";

        const res = await fetchWithTimeout(
          `${backendUrl}/audio`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, language }),
          },
          20000
        );

        if (!res.ok) {
          const errJson = await safeParseJson(res);
          safePost(port, {
            reqId,
            ok: false,
            status: res.status,
            error: String((errJson && errJson.detail) || `HTTP ${res.status}`),
          });
          return;
        }

        const buffer = await res.arrayBuffer();
        if (!buffer || buffer.byteLength === 0) {
          safePost(port, {
            reqId,
            ok: false,
            error: "Backend returned an empty audio stream.",
          });
          return;
        }

        const base64 = arrayBufferToBase64(buffer);
        safePost(port, {
          reqId,
          ok: true,
          audioDataUrl: `data:audio/mpeg;base64,${base64}`,
          audioBase64: base64,
          mimeType: "audio/mpeg",
          error: "",
        });
        return;
      }

      if (type === "RUN_AUDIT") {
        const result = await handleRunAudit(payload);
        safePost(port, { reqId, ok: true, ...result });
        return;
      }

      if (type === "DETECT_PAGE_CONTEXT") {
        const data = await handleDetectPageContext();
        safePost(port, { reqId, ok: true, data });
        return;
      }

      if (type === "SCROLL_TO_CLAIM") {
        const tabs = await chrome.tabs.query({
          active: true,
          lastFocusedWindow: true,
        });
        const activeTab = tabs[0];
        if (!activeTab || typeof activeTab.id !== "number") {
          safePost(port, { reqId, ok: false, error: "No active tab." });
          return;
        }
        const res = await sendTabMessageWithInjection(activeTab.id, {
          type: "SCROLL_TO_CLAIM",
          exact_page_text: payload.exact_page_text || "",
          index: payload.index,
        });
        safePost(port, { reqId, ...(res || { ok: true }) });
        return;
      }

      if (type === "TOGGLE_HIGHLIGHTS") {
        const tabs = await chrome.tabs.query({
          active: true,
          lastFocusedWindow: true,
        });
        const activeTab = tabs[0];
        if (!activeTab || typeof activeTab.id !== "number") {
          safePost(port, { reqId, ok: false, error: "No active tab." });
          return;
        }
        const res = await sendTabMessageWithInjection(activeTab.id, {
          type: "TOGGLE_HIGHLIGHTS",
          visible: payload.visible !== false,
        });
        safePost(port, { reqId, ...(res || { ok: true }) });
        return;
      }

      safePost(port, {
        reqId,
        ok: false,
        error: `Unknown GroundTruth port action: ${type}`,
      });
    } catch (err) {
      safePost(port, {
        reqId,
        ok: false,
        error: String(err instanceof Error ? err.message : err),
      });
    }
  });
});

// Minimal synchronous onMessage listener for opening mic permission or external URLs safely
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  const type = msg && (msg.type || msg.action);
  if (type === "GROUNDTRUTH_OPEN_MIC_PERMISSION") {
    try {
      chrome.tabs.create({ url: chrome.runtime.getURL("permission.html") });
      sendResponse({ ok: true });
    } catch (err) {
      sendResponse({ ok: false, error: String(err) });
    }
    return false;
  }
  if (type === "GROUNDTRUTH_OPEN_URL" && msg.url && /^https?:\/\//i.test(msg.url)) {
    try {
      chrome.tabs.create({ url: String(msg.url) });
      sendResponse({ ok: true });
    } catch (err) {
      sendResponse({ ok: false, error: String(err) });
    }
    return false;
  }
  return false;
});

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
  } catch (_err) {}
}

try {
  if (chrome.runtime && chrome.runtime.onInstalled) {
    chrome.runtime.onInstalled.addListener(() => {
      configureSidePanelBehavior();
      try {
        if (chrome.storage && chrome.storage.local) {
          chrome.storage.local
            .get(["backendUrl", "railwayDefaultMigrated"])
            .then((stored) => {
              const rawSaved = String((stored && stored.backendUrl) || "").trim().replace(/\/+$/, "");
              const migrated = Boolean(stored && stored.railwayDefaultMigrated);
              if (!rawSaved || (!migrated && rawSaved === LEGACY_LOCAL_BACKEND_URL)) {
                chrome.storage.local
                  .set({ backendUrl: DEFAULT_BACKEND_URL, railwayDefaultMigrated: true })
                  .catch(() => {});
              }
            })
            .catch(() => {});
        }
      } catch (_storageErr) {}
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
      await chrome.storage.local.set({ backendUrl: normalized, railwayDefaultMigrated: true });
      return normalized;
    }
    const stored = await chrome.storage.local.get(["backendUrl", "railwayDefaultMigrated"]);
    const rawSaved = String((stored && stored.backendUrl) || "").trim().replace(/\/+$/, "");
    if (!stored || (!stored.railwayDefaultMigrated && rawSaved === LEGACY_LOCAL_BACKEND_URL)) {
      await chrome.storage.local.set({
        backendUrl: DEFAULT_BACKEND_URL,
        railwayDefaultMigrated: true,
      });
      return DEFAULT_BACKEND_URL;
    }
    return normalizeBackendUrl(rawSaved);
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
      return { detail: raw.slice(0, 220) };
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
        files: ["voice_live.js", "content.js"],
      });
      return await chrome.tabs.sendMessage(tabId, payload);
    } catch (_injectError) {
      throw initialError;
    }
  }
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 8192;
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
      "Cannot audit internal browser pages. Open a product webpage or demo_page.html first."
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
    const errMsg = activeTab.url.startsWith("file://")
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
  const VALID_CATEGORIES = new Set([
    "cooling_appliance",
    "home_appliance",
    "footwear_apparel",
    "beauty_personal_care",
    "laptop_pc",
    "smartphone_tablet",
    "audio_wearable",
    "camera_tv",
    "general_goods",
  ]);
  const productCategory = VALID_CATEGORIES.has(extracted.product_category)
    ? extracted.product_category
    : VALID_CATEGORIES.has(msg.productCategory)
    ? msg.productCategory
    : "general_goods";

  const incomingPriorities = Array.isArray(msg.userPriorities)
    ? msg.userPriorities.map((p) => String(p || "").trim()).filter(Boolean)
    : [];
  const hasChipPriorities = productCategory !== "beauty_personal_care";
  const userPriorities = hasChipPriorities ? incomingPriorities : [];
  const userPriority =
    userPriorities[0] ||
    (hasChipPriorities
      ? String(msg.userPriority || "Best Value").trim() || "Best Value"
      : "");

  const specificQuery =
    productCategory === "beauty_personal_care"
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
      ? extracted.bullets.map((b) => String(b)).filter(Boolean).slice(0, 12)
      : [],
    description: String(extracted.description || "").slice(0, 800),
    specs: Array.isArray(extracted.specs)
      ? extracted.specs.map((s) => String(s)).filter(Boolean).slice(0, 16)
      : [],
    page_rating:
      typeof extracted.page_rating === "number" ? extracted.page_rating : null,
    page_review_count:
      typeof extracted.page_review_count === "number"
        ? extracted.page_review_count
        : null,
    page_reviews: Array.isArray(extracted.page_reviews)
      ? extracted.page_reviews.slice(0, 15)
      : [],
    seller_name: String(extracted.seller_name || ""),
    seller_rating: String(extracted.seller_rating || ""),
    seller_badges: Array.isArray(extracted.seller_badges)
      ? extracted.seller_badges.map((b) => String(b)).filter(Boolean).slice(0, 4)
      : [],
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
      45000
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
    const errMsg = (auditResponse && auditResponse.detail) || `HTTP ${res.status}`;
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
      product_category: "general_goods",
      tech_subtype: "general_goods",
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
    product_category: "general_goods",
    tech_subtype: "general_goods",
    title: activeTab.title || "",
  };
}
