(() => {
  if (window.__GROUNDTRUTH_CONTENT_LOADED__) {
    return;
  }
  window.__GROUNDTRUTH_CONTENT_LOADED__ = true;

  const STYLE_ID = "gt-claim-highlight-styles";
  const MARK_CLASS = "gt-claim-mark";
  const HOST_ID = "gt-live-copilot-host";

  const SKIP_TAGS = new Set([
    "SCRIPT",
    "STYLE",
    "NOSCRIPT",
    "TEXTAREA",
    "INPUT",
    "SELECT",
    "OPTION",
    "CODE",
    "PRE",
    "SVG",
  ]);

  const PROMO_BULLET_RE =
    /\b(no\s+cost\s+emi|bank\s+offer|instant\s+discount|cashback|credit\s+card|free\s+delivery|fast\s+delivery|exchange\s+offer|gst\s+invoice|limited\s+time\s+deal|coupon|partner\s+offers?|pay\s+on\s+delivery|inclusive\s+of\s+all\s+taxes|easy\s+returns?|shipping\s+charges?)\b/i;

  const SENSITIVE_BEAUTY_RE =
    /\b(skincare|skin\s+care|serum|cleanser|face\s+wash|sunscreen|spf\s*\d+|moisturiz(?:er|ing)|moisturis(?:er|ing)|shampoo|conditioner|hair\s+(?:oil|serum|mask)|cosmetic|makeup|lipstick|foundation|lotion|toner|retinol|niacinamide|salicylic|hyaluronic|supplement|protein|whey|creatine|vitamin|collagen|gummies|capsule|food|snack|chocolate|matcha|coffee\s+powder)\b/i;

  const SIMPLE_GOODS_RE =
    /\b(shoes?|sneakers?|sandals?|slippers?|loafers?|boots?|t-?shirts?|shirts?|jeans|trousers?|pants?|hoodies?|jackets?|dresses?|kurtis?|apparel|clothing|backpack|handbag|tote\s+bag|duffel\s+bag|wallet|belt|phone\s+case|back\s+cover|bumper\s+case|screen\s+(?:guard|protector)|tempered\s+glass|charging\s+cable|usb\s+cable|hdmi\s+cable|laptop\s+(?:bag|sleeve)|pouch|water\s+bottle|mug|tumbler|bedsheet|pillow|towel|umbrella)\b/i;

  const COMPLEX_TECH_RE =
    /\b(smartphone|mobile\s+phone|iphone|galaxy|oneplus|pixel|redmi|xiaomi|poco|realme|iqoo|nothing\s+phone|laptop|macbook|notebook|thinkpad|ideapad|tablet|ipad|television|smart\s+tv|\btv\b|headphones?|earbuds?|earphones?|airpods|tws|speaker|soundbar|smartwatch|watch|monitor|camera|dslr|mirrorless|lens|router|printer|appliance|refrigerator|fridge|washing\s+machine|air\s+conditioner|microwave|air\s+fryer|vacuum|mixer|grinder|espresso|keyboard|mouse|ssd|gpu|processor)\b/i;

  const FILLER_WORDS = new Set([
    "a", "an", "and", "are", "about", "any", "can", "could", "did", "do", "does",
    "for", "good", "has", "have", "hey", "hi", "how", "i", "in", "is", "it", "its",
    "just", "know", "like", "me", "my", "of", "on", "or", "please", "product",
    "really", "should", "tell", "that", "the", "there", "this", "to", "was", "what",
    "when", "where", "which", "who", "why", "will", "with", "would", "you", "phone",
  ]);

  function normalizeText(value) {
    return String(value || "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function queryFirstText(selectors) {
    for (const selector of selectors) {
      const el = document.querySelector(selector);
      if (!el) continue;
      const text =
        el.tagName === "META"
          ? normalizeText(el.getAttribute("content"))
          : normalizeText(el.textContent);
      if (text) return text;
    }
    return "";
  }

  function trimBulletPrefix(text, maxChars) {
    if (text.length <= maxChars) return text;
    const cut = text.slice(0, maxChars).replace(/\s+\S*$/, "").trim();
    return cut || text.slice(0, maxChars).trim();
  }

  function extractBullets() {
    const seen = new Set();
    const bullets = [];

    const addBullet = (raw) => {
      const text = normalizeText(raw);
      if (!text || text.length < 10 || text.length > 500) return;
      if (PROMO_BULLET_RE.test(text)) return;
      const trimmed = trimBulletPrefix(text, 120);
      if (trimmed.length < 10) return;
      const key = trimmed.toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      bullets.push(trimmed);
    };

    const prioritizedGroups = [
      "[data-gt-bullet]",
      "[data-gt-bullets] li",
      "#feature-bullets ul li span.a-list-item",
      "#feature-bullets li",
      "#productFactsDesktop_feature_div ul li",
      "div.xFVion ul li",
      "div._2418kt ul li",
      "ul._1xgFaf li",
      "div._1mXcCf ul li",
    ];

    for (const selector of prioritizedGroups) {
      const nodes = document.querySelectorAll(selector);
      if (nodes.length > 0) {
        nodes.forEach((node) => {
          if (bullets.length < 5) addBullet(node.textContent);
        });
        if (bullets.length > 0) {
          return bullets.slice(0, 5);
        }
      }
    }

    const fallbackNodes = document.querySelectorAll("main ul li, article ul li, ul li");
    fallbackNodes.forEach((node) => {
      if (bullets.length >= 5) return;
      if (node.closest("nav, header, footer")) return;
      const text = normalizeText(node.textContent);
      if (text.length >= 18 && text.length <= 360) {
        addBullet(text);
      }
    });

    return bullets.slice(0, 5);
  }

  function classifyProductCategory(title, bullets) {
    const titleLower = String(title || "").toLowerCase();
    const combined = `${titleLower} ${(bullets || []).join(" ").toLowerCase()}`;

    if (SENSITIVE_BEAUTY_RE.test(titleLower) || SENSITIVE_BEAUTY_RE.test(combined)) {
      return "sensitive_beauty";
    }
    if (SIMPLE_GOODS_RE.test(titleLower)) {
      return "simple_goods";
    }
    if (COMPLEX_TECH_RE.test(titleLower) || COMPLEX_TECH_RE.test(combined)) {
      return "complex_tech";
    }
    if (SIMPLE_GOODS_RE.test(combined)) {
      return "simple_goods";
    }
    return "complex_tech";
  }

  function detectTechSubtype(title, bullets) {
    const combined = `${title || ""} ${(bullets || []).join(" ")}`.toLowerCase();
    if (/\b(laptop|macbook|notebook|thinkpad|ideapad|vivobook|zenbook|rog|legion|victus|chromebook)\b/.test(combined)) {
      return "laptop";
    }
    if (/\b(headphone|earbud|earphone|airpods|tws|speaker|soundbar|anc|wh-1000|wf-1000)\b/.test(combined)) {
      return "audio";
    }
    if (/\b(smartphone|iphone|galaxy\s+[samfz]|oneplus|pixel|redmi|poco|realme|iqoo|nothing\s+phone|5g|mobile\s+phone)\b/.test(combined)) {
      return "phone";
    }
    if (/\b(tv|television|monitor|refrigerator|fridge|washing\s+machine|air\s+conditioner|microwave|air\s+fryer|vacuum|espresso)\b/.test(combined)) {
      return "appliance";
    }
    return "phone";
  }

  function extractReturnPolicy() {
    const direct = queryFirstText([
      "[data-gt-return-policy]",
      "#RETURNS_POLICY",
      "[data-name='RETURNS_POLICY']",
      "#returnsInfoFeature_feature_div",
      "div._2MJMLX",
      "li._2-riNZ",
    ]);
    if (direct) return direct;

    const candidates = document.querySelectorAll(
      "#icon-farm-container .icon-content, #tabular-buybox tr, div._1AtVbE li, div.cPHDOP li"
    );
    const policyParts = [];
    const policyRegex =
      /\b(return|non-returnable|replacement|service cent(?:er|re)|open[- ]box|refund)\b/i;

    candidates.forEach((el) => {
      const text = normalizeText(el.textContent);
      if (text && text.length <= 220 && policyRegex.test(text)) {
        if (!policyParts.includes(text)) {
          policyParts.push(text);
        }
      }
    });

    return policyParts.slice(0, 3).join(" | ");
  }

  function parsePriceInr(rawText) {
    const cleaned = normalizeText(rawText);
    if (!cleaned) return null;
    const match = cleaned.match(/(?:₹|Rs\.?|INR)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)/i);
    if (!match) return null;
    const value = Number.parseFloat(match[1].replace(/,/g, ""));
    if (!Number.isFinite(value) || value <= 0) return null;
    return value;
  }

  function extractPriceInr() {
    const directSelectors = [
      "[data-gt-price]",
      "#corePriceDisplay_desktop_feature_div .priceToPay .a-offscreen",
      "#corePriceDisplay_desktop_feature_div .a-price .a-offscreen",
      "#corePrice_feature_div .a-price .a-offscreen",
      ".apexPriceToPay .a-offscreen",
      ".priceToPay .a-price-whole",
      "#priceblock_ourprice",
      "#priceblock_dealprice",
      "#tp_price_block_total_price_ww .a-offscreen",
      "div.Nx9bqj.CxhGGd",
      "div.Nx9bqj",
      "div._30jeq3._16Jk6d",
      "div._30jeq3",
      ".price",
      "[itemprop='price']",
      "meta[property='product:price:amount']",
      "meta[property='og:price:amount']",
    ];

    for (const selector of directSelectors) {
      const el = document.querySelector(selector);
      if (!el) continue;
      if (el.closest("del, s, .mrp, .a-text-price")) continue;
      const raw =
        el.tagName === "META"
          ? el.getAttribute("content")
          : el.getAttribute("content") || el.textContent;
      const parsed = parsePriceInr(raw);
      if (parsed !== null) {
        return parsed;
      }
    }

    return null;
  }

  const GENERIC_REVIEW_RE =
    /^(?:good|nice|super|awesome|best|ok|okay|great|bad|worst|amazing|excellent|superb|fantastic|value\s+for\s+money|worth\s+(?:it|buying)|good\s+product|nice\s+product|very\s+good|very\s+nice|not\s+bad|loved\s+it|love\s+it|fine|average)[.!,\s]*$/i;

  function parseReviewRating(rawRating) {
    const text = normalizeText(rawRating);
    if (!text) return "";
    const outOfFive = text.match(/([1-5](?:\.[0-9])?)\s*(?:out\s+of\s+5|\/\s*5)/i);
    if (outOfFive) return `${outOfFive[1]}/5`;
    const single = text.match(/^([1-5](?:\.[0-9])?)$/);
    if (single) return `${single[1]}/5`;
    return "";
  }

  function trimReviewText(text, maxChars) {
    const clean = normalizeText(text).replace(/\bREAD\s+MORE\b$/i, "").trim();
    if (clean.length <= maxChars) return clean;
    const cut = clean.slice(0, maxChars - 3).replace(/\s+\S*$/, "").trim();
    return `${cut || clean.slice(0, maxChars - 3).trim()}...`;
  }

  function extractPageReviews() {
    const reviews = [];
    const seen = new Set();

    const addReview = (rawBody, rawRating = "") => {
      if (reviews.length >= 5) return;
      const body = normalizeText(rawBody).replace(/\bREAD\s+MORE\b$/i, "").trim();
      if (!body || body.length < 25) return;
      if (GENERIC_REVIEW_RE.test(body)) return;

      const rating = parseReviewRating(rawRating);
      const prefix = rating ? `${rating}: ` : "";
      const budget = Math.max(40, 180 - prefix.length);
      const formatted = `${prefix}${trimReviewText(body, budget)}`;
      const key = body.slice(0, 80).toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      reviews.push(formatted);
    };

    // 1. Semantic demo-page reviews if present
    document.querySelectorAll("[data-gt-review]").forEach((el) => {
      addReview(el.textContent, el.getAttribute("data-gt-rating") || "");
    });
    if (reviews.length >= 5) return reviews;

    // 2. Amazon review containers
    const amazonCards = document.querySelectorAll('[data-hook="review"]');
    if (amazonCards.length > 0) {
      amazonCards.forEach((card) => {
        const bodyEl = card.querySelector(
          '[data-hook="review-body"], .review-text-content span'
        );
        const ratingEl = card.querySelector(
          '[data-hook="review-star-rating"], [data-hook="cmps-review-star-rating"]'
        );
        if (bodyEl) {
          addReview(bodyEl.textContent, ratingEl ? ratingEl.textContent : "");
        }
      });
    } else {
      document
        .querySelectorAll('[data-hook="review-body"], .review-text-content span')
        .forEach((el) => addReview(el.textContent));
    }
    if (reviews.length >= 5) return reviews;

    // 3. Flipkart review blocks
    const flipkartContainers = document.querySelectorAll(
      ".cPHDOP, div.col._2wzgFH, div.RcXBOT, div.EPCmJX"
    );
    flipkartContainers.forEach((container) => {
      const bodyEl = container.querySelector(".ZmyHeo, .t-ZTKy, ._6K-7Co");
      if (!bodyEl) return;
      const ratingEl = container.querySelector(".XQDdHH, ._3LWZlK");
      addReview(bodyEl.textContent, ratingEl ? ratingEl.textContent : "");
    });

    if (reviews.length === 0) {
      document
        .querySelectorAll(".ZmyHeo, .t-ZTKy, ._6K-7Co")
        .forEach((el) => addReview(el.textContent));
    }

    return reviews.slice(0, 5);
  }

  function extractProductData() {
    const title = queryFirstText([
      "[data-gt-title]",
      "#productTitle",
      "#title",
      "h1.product-title-word-break",
      "span.VU-ZEz",
      "span.B_NuCI",
      "h1._6EBuvT",
      "h1.yhB1nd",
      "h1",
      "meta[property='og:title']",
    ]) || normalizeText(document.title);

    const sellerName = queryFirstText([
      "[data-gt-seller]",
      "#sellerProfileTriggerId",
      "#merchant-info a",
      "#merchantInfoFeature_feature_div .offer-display-feature-text-message",
      "#tabular-buybox .tabular-buybox-text[tabular-attribute-name='Sold by']",
      "#sellerName span span",
      "#sellerName",
      "div._1RLviY span span",
    ]);

    const bullets = extractBullets();
    const productCategory = classifyProductCategory(title, bullets);
    const techSubtype =
      productCategory === "complex_tech"
        ? detectTechSubtype(title, bullets)
        : "general";

    return {
      url: window.location.href,
      title,
      bullets,
      page_reviews: extractPageReviews(),
      seller_name: sellerName,
      return_policy: extractReturnPolicy(),
      price_inr: extractPriceInr(),
      product_category: productCategory,
      tech_subtype: techSubtype,
    };
  }

  function isLikelyProductPage() {
    if (document.querySelector("[data-gt-title], #productTitle, span.VU-ZEz, span.B_NuCI")) {
      return true;
    }
    const href = window.location.href;
    return /\/(?:dp|gp\/product|p)\//i.test(href);
  }

  /* =====================================================================
   * On-Page Claim Highlighting
   * ===================================================================== */
  function ensureHighlightStyles() {
    if (document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = `
      .${MARK_CLASS} {
        position: relative;
        border-radius: 4px;
        padding: 1px 4px;
        cursor: help;
        color: inherit;
        text-decoration: none;
        box-decoration-break: clone;
        -webkit-box-decoration-break: clone;
        transition: filter 120ms ease;
      }
      .${MARK_CLASS}:hover { filter: brightness(0.95); }
      .${MARK_CLASS}.gt-status-false {
        background-color: rgba(239, 68, 68, 0.22);
        border-bottom: 2px solid #dc2626;
      }
      .${MARK_CLASS}.gt-status-caveated {
        background-color: rgba(245, 158, 11, 0.24);
        border-bottom: 2px solid #d97706;
      }
      .${MARK_CLASS}.gt-status-verified {
        background-color: rgba(34, 197, 94, 0.22);
        border-bottom: 2px solid #16a34a;
      }
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  function clearExistingHighlights() {
    const existing = document.querySelectorAll(`mark.${MARK_CLASS}`);
    existing.forEach((mark) => {
      const parent = mark.parentNode;
      if (!parent) return;
      while (mark.firstChild) {
        parent.insertBefore(mark.firstChild, mark);
      }
      parent.removeChild(mark);
      parent.normalize();
    });
  }

  function buildNormalizedMap(rawText) {
    let normalized = "";
    const map = [];
    let inSpace = false;

    for (let i = 0; i < rawText.length; i += 1) {
      const ch = rawText[i];
      if (/\s/.test(ch)) {
        if (normalized.length > 0 && !inSpace) {
          normalized += " ";
          map.push(i);
          inSpace = true;
        }
      } else {
        normalized += ch;
        map.push(i);
        inSpace = false;
      }
    }

    if (normalized.endsWith(" ")) {
      normalized = normalized.slice(0, -1);
      map.pop();
    }

    return { normalized, map };
  }

  function createClaimMark(marker) {
    const status = ["false", "caveated", "verified"].includes(marker.status)
      ? marker.status
      : "caveated";
    const mark = document.createElement("mark");
    mark.className = `${MARK_CLASS} gt-status-${status}`;
    const label = status.toUpperCase();
    const note = normalizeText(marker.reality_note || "No reality note provided.");
    mark.title = `[GroundTruth: ${label}] ${note}`;
    mark.setAttribute("data-gt-status", status);
    mark.setAttribute("data-gt-note", note);
    if (marker.source_url) {
      mark.setAttribute("data-gt-source", String(marker.source_url));
    }
    return mark;
  }

  function highlightInTextNodes(marker) {
    const targetNorm = normalizeText(marker.exact_page_text);
    if (!targetNorm) return false;
    const targetLower = targetNorm.toLowerCase();

    const walker = document.createTreeWalker(
      document.body,
      NodeFilter.SHOW_TEXT,
      {
        acceptNode(node) {
          const parent = node.parentElement;
          if (!parent) return NodeFilter.FILTER_REJECT;
          if (SKIP_TAGS.has(parent.tagName)) return NodeFilter.FILTER_REJECT;
          if (parent.closest(`.${MARK_CLASS}`) || parent.closest(`#${HOST_ID}`)) {
            return NodeFilter.FILTER_REJECT;
          }
          if (!node.nodeValue || !node.nodeValue.trim()) {
            return NodeFilter.FILTER_SKIP;
          }
          return NodeFilter.FILTER_ACCEPT;
        },
      }
    );

    let currentNode;
    while ((currentNode = walker.nextNode())) {
      const raw = currentNode.nodeValue;
      const { normalized, map } = buildNormalizedMap(raw);
      const matchIndex = normalized.toLowerCase().indexOf(targetLower);
      if (matchIndex === -1) continue;

      const startOffset = map[matchIndex];
      const endNormIndex = matchIndex + targetLower.length - 1;
      const endOffset = (map[endNormIndex] ?? startOffset) + 1;

      const range = document.createRange();
      range.setStart(currentNode, startOffset);
      range.setEnd(currentNode, Math.min(endOffset, raw.length));

      const mark = createClaimMark(marker);
      try {
        range.surroundContents(mark);
        return true;
      } catch (_err) {
        const before = raw.slice(0, startOffset);
        const matched = raw.slice(startOffset, endOffset);
        const after = raw.slice(endOffset);
        const frag = document.createDocumentFragment();
        if (before) frag.appendChild(document.createTextNode(before));
        mark.textContent = matched;
        frag.appendChild(mark);
        if (after) frag.appendChild(document.createTextNode(after));
        currentNode.parentNode.replaceChild(frag, currentNode);
        return true;
      }
    }

    return false;
  }

  function highlightElementFallback(marker) {
    const targetNorm = normalizeText(marker.exact_page_text).toLowerCase();
    if (!targetNorm) return false;

    const candidates = document.querySelectorAll(
      "[data-gt-bullet], [data-gt-title], #feature-bullets li, #productTitle, li, h1, h2, p"
    );

    for (const el of candidates) {
      if (el.closest(`.${MARK_CLASS}`) || el.closest(`#${HOST_ID}`)) continue;
      if (el.querySelector(`.${MARK_CLASS}`)) continue;
      const elNorm = normalizeText(el.textContent).toLowerCase();
      if (!elNorm) continue;

      if (elNorm === targetNorm || (targetNorm.length >= 18 && elNorm.includes(targetNorm))) {
        const mark = createClaimMark(marker);
        while (el.firstChild) {
          mark.appendChild(el.firstChild);
        }
        el.appendChild(mark);
        return true;
      }
    }
    return false;
  }

  function highlightClaims(claimMarkers) {
    ensureHighlightStyles();
    clearExistingHighlights();

    if (!Array.isArray(claimMarkers) || claimMarkers.length === 0) {
      return 0;
    }

    let highlightedCount = 0;
    for (const marker of claimMarkers) {
      if (!marker || typeof marker.exact_page_text !== "string") continue;
      const matched =
        highlightInTextNodes(marker) || highlightElementFallback(marker);
      if (matched) {
        highlightedCount += 1;
      }
    }
    return highlightedCount;
  }

  /* =====================================================================
   * On-Page Gemini Live Shadow DOM Copilot Bar + Tabbed Drawer
   * ===================================================================== */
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

  function isSafeHttpUrl(url) {
    try {
      const parsed = new URL(url);
      return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch (_err) {
      return false;
    }
  }

  function splitLeadAndBody(rawText) {
    const text = normalizeText(rawText);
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

  function base64ToBlobUrl(base64, mimeType) {
    const cleaned = String(base64 || "").replace(/^data:[^;]+;base64,/i, "");
    const binary = atob(cleaned);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) {
      bytes[i] = binary.charCodeAt(i);
    }
    const blob = new Blob([bytes], { type: mimeType || "audio/mpeg" });
    return URL.createObjectURL(blob);
  }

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
      const msgText = firstErr instanceof Error ? firstErr.message : String(firstErr);
      if (/Extension context invalidated/i.test(msgText)) {
        throw new Error("Extension was reloaded — refresh this page once.");
      }
      if (!retryOnce) {
        throw firstErr;
      }
      // Wake the MV3 service worker and retry once after 250ms.
      await new Promise((r) => setTimeout(r, 250));
      try {
        await sendMessageOnce({ type: "GROUNDTRUTH_PING" }).catch(() => {});
      } catch (_pingErr) {}
      return sendMessageOnce(message);
    }
  }

  const copilotState = {
    mounted: false,
    hostEl: null,
    shadow: null,
    refs: {},
    product: null,
    audit: null,
    currentText: "",
    isMuted: false,
    tabMuted: false,
    isLightTheme: false,
    isListening: false,
    recognition: null,
    audioEl: null,
    audioObjectUrl: null,
    activeTab: "picks",
    drawerOpen: false,
    minimized: false,
    auditInFlight: false,
  };

  function stopVoiceRecognition() {
    if (copilotState.recognition) {
      try {
        copilotState.recognition.abort();
      } catch (_err) {
        try {
          copilotState.recognition.stop();
        } catch (_err2) {}
      }
      copilotState.recognition = null;
    }
    copilotState.isListening = false;
    updateSpeakButtonUI(false);
  }

  function setBarMinimized(minimized) {
    copilotState.minimized = minimized;
    if (minimized) {
      setDrawerOpen(false);
    }
    if (copilotState.refs.bar) {
      copilotState.refs.bar.classList.toggle("hidden", minimized);
    }
    if (copilotState.refs.miniPill) {
      copilotState.refs.miniPill.classList.toggle("hidden", !minimized);
    }
  }

  function dismissCopilotBar({ notifyBackground = true, persistDisabled = false } = {}) {
    stopAllSpeech();
    stopVoiceRecognition();

    if (persistDisabled) {
      chrome.storage.local.set({ gt_bar_enabled: false }).catch(() => {});
    }

    const host = copilotState.hostEl || document.getElementById(HOST_ID);
    if (host && host.parentNode) {
      host.parentNode.removeChild(host);
    }
    copilotState.mounted = false;
    copilotState.hostEl = null;
    copilotState.shadow = null;
    copilotState.refs = {};
    copilotState.drawerOpen = false;
    copilotState.minimized = false;

    if (notifyBackground) {
      sendRuntimeMessage({ type: "GROUNDTRUTH_DISMISS_ALL" }, { retryOnce: false }).catch(
        () => {}
      );
    }
  }

  function restoreCopilotBar() {
    if (!copilotState.mounted) {
      mountCopilotOverlay();
    }
    setBarMinimized(false);
    if (copilotState.audit) {
      applyAuditToCopilot(
        copilotState.audit,
        copilotState.product,
        copilotState.tabMuted,
        { autoSpeak: false }
      );
    } else if (isLikelyProductPage()) {
      runOnPageAutoAudit();
    }
  }

  function stopAllSpeech() {
    if (copilotState.audioEl) {
      try {
        copilotState.audioEl.pause();
        copilotState.audioEl.currentTime = 0;
        copilotState.audioEl.src = "";
      } catch (_err) {}
      copilotState.audioEl = null;
    }
    if (copilotState.audioObjectUrl) {
      try {
        URL.revokeObjectURL(copilotState.audioObjectUrl);
      } catch (_err) {}
      copilotState.audioObjectUrl = null;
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

  function updateThemeUI() {
    const wrap = copilotState.refs.wrap;
    const btn = copilotState.refs.themeBtn;
    if (wrap) {
      wrap.classList.toggle("gt-light", copilotState.isLightTheme);
    }
    if (btn) {
      btn.textContent = copilotState.isLightTheme ? "☾" : "☀";
      btn.title = copilotState.isLightTheme
        ? "Switch to Dark Theme"
        : "Switch to Light Theme";
      btn.setAttribute("aria-pressed", copilotState.isLightTheme ? "true" : "false");
    }
  }

  function updateMuteButtonUI() {
    const btn = copilotState.refs.muteBtn;
    if (!btn) return;
    btn.textContent = copilotState.isMuted ? "🔇" : "Mute";
    btn.title = copilotState.isMuted ? "Unmute Copilot Voice" : "Mute / Stop Voice";
    btn.setAttribute("aria-pressed", copilotState.isMuted ? "true" : "false");
    btn.classList.toggle("muted", copilotState.isMuted);
  }

  function updateSpeakButtonUI(listening) {
    const btn = copilotState.refs.speakBtn;
    const label = copilotState.refs.speakLabel;
    if (!btn || !label) return;
    btn.classList.toggle("listening", listening);
    label.textContent = listening ? "Listening..." : "Speak";
  }

  function showMicHint(noteText) {
    const askNote = copilotState.refs.askNote;
    if (!askNote) return;
    if (noteText) {
      askNote.textContent = noteText;
      askNote.classList.remove("hidden");
    } else {
      askNote.textContent = "";
      askNote.classList.add("hidden");
    }
  }

  function setDrawerOpen(open) {
    copilotState.drawerOpen = open;
    if (copilotState.refs.drawer) {
      copilotState.refs.drawer.classList.toggle("hidden", !open);
    }
    if (copilotState.refs.detailsBtn) {
      copilotState.refs.detailsBtn.textContent = open ? "Details ▾" : "Details ▴";
      copilotState.refs.detailsBtn.setAttribute("aria-expanded", open ? "true" : "false");
    }
  }

  function activateDrawerTab(tabName) {
    copilotState.activeTab = tabName;
    const { tabBtns, tabPanels } = copilotState.refs;
    if (!tabBtns || !tabPanels) return;
    Object.entries(tabBtns).forEach(([name, btn]) => {
      const active = name === tabName;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    Object.entries(tabPanels).forEach(([name, panel]) => {
      panel.classList.toggle("hidden", name !== tabName);
    });
  }

  async function speakText(text, { forcePlay = false } = {}) {
    const cleanText = normalizeText(text);
    if (!cleanText) return;

    copilotState.currentText = cleanText;

    // Instant barge-in: stop any playing <audio> AND cancel Web Speech immediately.
    stopAllSpeech();

    if (forcePlay && copilotState.isMuted) {
      copilotState.isMuted = false;
      updateMuteButtonUI();
      chrome.storage.local.set({ gt_muted: false }).catch(() => {});
    }

    if (!forcePlay && (copilotState.isMuted || copilotState.tabMuted)) {
      return;
    }

    try {
      const resp = await sendRuntimeMessage({
        type: "GROUNDTRUTH_AUDIO",
        payload: { text: cleanText, language: "en" },
        text: cleanText,
        language: "en",
      });
      const audioData = (resp && resp.data) ?? resp;
      const rawBase64 =
        (resp && resp.audioBase64) ||
        (audioData && audioData.audioBase64) ||
        (resp && resp.audioDataUrl) ||
        (audioData && audioData.audioDataUrl) ||
        "";

      if (!resp || resp.ok === false || !rawBase64) {
        throw new Error((resp && resp.error) || "Audio relay failed");
      }

      if ((!forcePlay && copilotState.isMuted) || copilotState.isListening) {
        return;
      }

      const mimeType =
        (resp && resp.mimeType) ||
        (audioData && audioData.mimeType) ||
        "audio/mpeg";
      const blobUrl = base64ToBlobUrl(rawBase64, mimeType);
      const audio = new Audio(blobUrl);
      copilotState.audioEl = audio;
      copilotState.audioObjectUrl = blobUrl;

      await audio.play();
    } catch (_err) {
      // Automatic fallback (never silent): speak immediately via browser speechSynthesis.
      if ((!forcePlay && copilotState.isMuted) || copilotState.isListening) return;
      speakWithSpeechSynthesis(cleanText);
    }
  }

  function renderCopilotDrawer(audit) {
    const {
      picksList,
      picksCount,
      claimsSummaryText,
      sellerBadge,
      sellerWarnings,
      claimsDetails,
      claimsSummaryToggle,
      claimsList,
      claimsCount,
      radarList,
      checklist,
    } = copilotState.refs;

    if (!audit || !picksList) return;

    // Tab 1: Better Picks (bold product_name + price_tier, condensed <=2-line reason)
    const alternatives = Array.isArray(audit.alternatives) ? audit.alternatives : [];
    picksCount.textContent = String(alternatives.length);
    picksList.textContent = "";
    if (alternatives.length === 0) {
      const empty = document.createElement("div");
      empty.className = "gt-card gt-muted";
      empty.textContent = "No stronger value alternatives found for your criteria.";
      picksList.appendChild(empty);
    } else {
      alternatives.forEach((alt) => {
        const card = document.createElement("article");
        card.className = "gt-card";

        const top = document.createElement("div");
        top.className = "gt-card-top";
        const name = document.createElement("span");
        name.className = "gt-bold-title";
        name.textContent = String(alt.product_name || "Recommended Alternative");
        top.appendChild(name);

        const tierRaw = String(alt.price_tier || "Similar");
        const tierBadge = document.createElement("span");
        tierBadge.className = `gt-tier gt-tier-${tierRaw.toLowerCase()}`;
        tierBadge.textContent = tierRaw;
        top.appendChild(tierBadge);
        card.appendChild(top);

        const reason = document.createElement("p");
        reason.className = "gt-clamp-2";
        reason.textContent = String(alt.why_community_prefers_it || "");
        card.appendChild(reason);

        if (alt.source_url && isSafeHttpUrl(alt.source_url)) {
          const link = document.createElement("a");
          link.className = "gt-link";
          link.href = alt.source_url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = "Community Thread ↗";
          card.appendChild(link);
        }
        picksList.appendChild(card);
      });
    }

    // Tab 2: Claims (bold claims_summary + bold seller badge + collapsible claim_markers)
    const markers = Array.isArray(audit.claim_markers) ? audit.claim_markers : [];
    claimsCount.textContent = String(markers.length);
    const fallbackSummary =
      markers.some((m) => m && m.status === "false")
        ? "Exaggerated marketing claims detected against owner feedback."
        : "Listed specs mostly align with owner reports with practical caveats.";
    claimsSummaryText.textContent =
      normalizeText(audit.claims_summary) || fallbackSummary;

    const seller = audit.seller_safety || {
      seller_name: "Unknown Seller",
      risk_level: "medium",
      warnings: [],
    };
    const risk = ["low", "medium", "high"].includes(seller.risk_level)
      ? seller.risk_level
      : "medium";
    sellerBadge.className = `gt-seller-badge gt-risk-${risk}`;
    sellerBadge.textContent = `${seller.seller_name || "Seller"} · ${risk.toUpperCase()} RISK`;

    sellerWarnings.textContent = "";
    const warns = Array.isArray(seller.warnings) ? seller.warnings : [];
    if (warns.length > 0) {
      sellerWarnings.classList.remove("hidden");
      warns.slice(0, 2).forEach((w) => {
        const li = document.createElement("li");
        li.className = "gt-clamp-2";
        li.textContent = String(w);
        sellerWarnings.appendChild(li);
      });
    } else {
      sellerWarnings.classList.add("hidden");
    }

    claimsList.textContent = "";
    claimsDetails.open = false;
    if (markers.length === 0) {
      claimsDetails.classList.add("hidden");
    } else {
      claimsDetails.classList.remove("hidden");
      claimsSummaryToggle.textContent = `Expand claim checks (${markers.length})`;
      markers.forEach((m) => {
        const status = ["false", "caveated", "verified"].includes(m.status)
          ? m.status
          : "caveated";
        const card = document.createElement("article");
        card.className = `gt-card gt-claim-${status}`;

        const top = document.createElement("div");
        top.className = "gt-card-top";
        const headline = document.createElement("span");
        headline.className = "gt-bold-title gt-clamp-1";
        headline.textContent = String(m.exact_page_text || "");
        top.appendChild(headline);

        const badge = document.createElement("span");
        badge.className = `gt-status gt-st-${status}`;
        badge.textContent = status.toUpperCase();
        top.appendChild(badge);
        card.appendChild(top);

        const detail = document.createElement("p");
        detail.className = "gt-clamp-2";
        detail.textContent = String(m.reality_note || "");
        card.appendChild(detail);

        if (m.source_url && isSafeHttpUrl(m.source_url)) {
          const link = document.createElement("a");
          link.className = "gt-link";
          link.href = m.source_url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = "Source ↗";
          card.appendChild(link);
        }
        claimsList.appendChild(card);
      });
    }

    // Tab 3: Ownership (bold lead phrases + clamped secondary copy)
    radarList.textContent = "";
    const radarItems = Array.isArray(audit.failure_radar) ? audit.failure_radar : [];
    radarItems.forEach((item) => {
      const li = document.createElement("li");
      li.className = "gt-owner-item";
      const { lead, body } = splitLeadAndBody(item);
      const strong = document.createElement("strong");
      strong.className = "gt-lead";
      strong.textContent = body ? `${lead}: ` : lead;
      li.appendChild(strong);
      if (body) {
        const span = document.createElement("span");
        span.className = "gt-secondary";
        span.textContent = body;
        li.appendChild(span);
      }
      radarList.appendChild(li);
    });

    checklist.textContent = "";
    const checks = Array.isArray(audit.unboxing_checklist) ? audit.unboxing_checklist : [];
    checks.forEach((item) => {
      const li = document.createElement("li");
      li.className = "gt-check-item";
      const label = document.createElement("label");
      const cb = document.createElement("input");
      cb.type = "checkbox";
      const textWrap = document.createElement("span");
      textWrap.className = "gt-clamp-2";
      const { lead, body } = splitLeadAndBody(item);
      const strong = document.createElement("strong");
      strong.className = "gt-lead";
      strong.textContent = body ? `${lead} — ` : lead;
      textWrap.appendChild(strong);
      if (body) {
        const rest = document.createElement("span");
        rest.className = "gt-secondary";
        rest.textContent = body;
        textWrap.appendChild(rest);
      }
      label.appendChild(cb);
      label.appendChild(textWrap);
      li.appendChild(label);
      checklist.appendChild(li);
    });

    const score = Number(audit.truth_score ?? 65);
    activateDrawerTab(score < 75 ? "picks" : "claims");
  }

  function applyAuditToCopilot(audit, product, tabMuted, { autoSpeak = true } = {}) {
    copilotState.audit = audit;
    if (product) copilotState.product = product;
    if (typeof tabMuted === "boolean") copilotState.tabMuted = tabMuted;

    const { verdictPill, captionText } = copilotState.refs;
    if (!verdictPill || !captionText) return;

    const score = Number.isFinite(Number(audit.truth_score))
      ? Math.max(0, Math.min(100, Math.round(Number(audit.truth_score))))
      : 65;
    const rawVerdict = String(audit.verdict || "").toUpperCase();
    const verdict = ["BUY", "CAUTION", "SKIP"].includes(rawVerdict)
      ? rawVerdict
      : score >= 75
      ? "BUY"
      : score >= 50
      ? "CAUTION"
      : "SKIP";

    verdictPill.className = `gt-verdict gt-v-${verdict.toLowerCase()}`;
    verdictPill.textContent = `${verdict} ${score}`;

    const briefing =
      normalizeText(audit.live_briefing) ||
      normalizeText(audit.audio_summary) ||
      normalizeText(audit.verdict_headline) ||
      "Audit ready. Click Details or ask a question.";
    copilotState.currentText = briefing;
    captionText.textContent = briefing;

    renderCopilotDrawer(audit);

    if (autoSpeak && !copilotState.isMuted && !copilotState.tabMuted) {
      speakText(briefing);
    }
  }

  async function handleSendChat(text, { fromUserGesture = true } = {}) {
    const query = normalizeText(text);
    if (!query) return;

    stopAllSpeech();
    showMicHint("");
    const prod = copilotState.product || extractProductData();
    copilotState.product = prod;
    const distilled = distillUserQuery(query);

    if (copilotState.refs.captionText) {
      copilotState.refs.captionText.textContent = `Checking "${query}"...`;
    }
    if (copilotState.refs.askSendBtn) {
      copilotState.refs.askSendBtn.disabled = true;
    }

    try {
      const resp = await sendRuntimeMessage({
        type: "GROUNDTRUTH_CHAT",
        payload: {
          url: window.location.href,
          product_title: prod.title || document.title,
          price_inr: typeof prod.price_inr === "number" ? prod.price_inr : null,
          bullets: Array.isArray(prod.bullets) ? prod.bullets.slice(0, 5) : [],
          user_query: query.slice(0, 120),
          distilled_keywords: distilled,
          product_category: prod.product_category || "complex_tech",
        },
      });

      if (!resp || resp.ok === false) {
        throw new Error((resp && resp.error) || "Chat request failed");
      }

      const chatData = (resp && resp.data) ?? resp;
      const replyText = String(
        (resp && resp.reply) || (chatData && chatData.reply) || ""
      ).trim();
      if (!replyText) {
        throw new Error("Backend returned an empty chat reply.");
      }

      if (typeof resp.tabMuted === "boolean") {
        copilotState.tabMuted = resp.tabMuted;
      } else if (typeof chatData.tabMuted === "boolean") {
        copilotState.tabMuted = chatData.tabMuted;
      }

      copilotState.currentText = replyText;
      if (copilotState.refs.captionText) {
        copilotState.refs.captionText.textContent = replyText;
      }
      if (copilotState.refs.askInput) {
        copilotState.refs.askInput.value = "";
      }
      if (!copilotState.isMuted && !copilotState.tabMuted) {
        await speakText(replyText);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (copilotState.refs.captionText) {
        copilotState.refs.captionText.textContent = `Chat error: ${msg}`;
      }
    } finally {
      if (copilotState.refs.askSendBtn) {
        copilotState.refs.askSendBtn.disabled = false;
      }
    }
  }

  async function handleSpeakButtonClick() {
    // Immediate barge-in: cut off any playing TTS audio!
    stopAllSpeech();
    showMicHint("");

    if (copilotState.isListening && copilotState.recognition) {
      try {
        copilotState.recognition.stop();
      } catch (_err) {}
      copilotState.isListening = false;
      updateSpeakButtonUI(false);
      return;
    }

    const SpeechRecognitionCtor =
      window.SpeechRecognition || window.webkitSpeechRecognition;

    if (!SpeechRecognitionCtor) {
      showMicHint("Allow mic access: click the lock/mic icon in Chrome's address bar (or type directly).");
      if (copilotState.refs.askInput) copilotState.refs.askInput.focus();
      return;
    }

    // Trigger Chrome's native microphone permission prompt if needed, then release the track immediately.
    if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        stream.getTracks().forEach((track) => track.stop());
      } catch (_micErr) {
        showMicHint("Allow mic access: click the lock/mic icon in Chrome's address bar — or type right here.");
        if (copilotState.refs.askInput) copilotState.refs.askInput.focus();
        return;
      }
    }

    try {
      const recognition = new SpeechRecognitionCtor();
      recognition.lang = "en-IN";
      recognition.interimResults = true;
      recognition.continuous = false;
      recognition.maxAlternatives = 1;

      copilotState.recognition = recognition;
      copilotState.isListening = true;
      updateSpeakButtonUI(true);

      const inputEl = copilotState.refs.askInput;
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
        captured = normalizeText(transcript);
        if (inputEl && captured) {
          inputEl.value = captured;
        }
        if (latestIsFinal && captured.length > 0 && !submitted) {
          submitted = true;
          copilotState.isListening = false;
          updateSpeakButtonUI(false);
          try {
            recognition.stop();
          } catch (_stopErr) {}
          handleSendChat(captured, { fromUserGesture: true });
        }
      };

      recognition.onerror = (event) => {
        copilotState.isListening = false;
        updateSpeakButtonUI(false);
        const code = event && event.error;
        if (code === "not-allowed" || code === "service-not-allowed" || code === "audio-capture") {
          showMicHint("Allow mic access: click the lock/mic icon in Chrome's address bar — or type right here.");
          if (inputEl) inputEl.focus();
        } else if (code !== "aborted" && code !== "no-speech") {
          showMicHint("Voice capture interrupted — type directly below or tap Speak again.");
          if (inputEl) inputEl.focus();
        }
      };

      recognition.onend = () => {
        copilotState.isListening = false;
        updateSpeakButtonUI(false);
        if (!submitted) {
          const fallbackText = normalizeText(
            captured || (inputEl && inputEl.value) || ""
          );
          if (fallbackText.length > 0) {
            submitted = true;
            handleSendChat(fallbackText, { fromUserGesture: true });
          }
        }
      };

      recognition.start();
    } catch (_err) {
      copilotState.isListening = false;
      updateSpeakButtonUI(false);
      showMicHint("Allow mic access: click the lock/mic icon in Chrome's address bar — or type right here.");
      if (copilotState.refs.askInput) copilotState.refs.askInput.focus();
    }
  }

  async function runOnPageAutoAudit() {
    if (copilotState.auditInFlight) return;
    copilotState.auditInFlight = true;

    const product = extractProductData();
    copilotState.product = product;
    if (!product.title) {
      copilotState.auditInFlight = false;
      return;
    }

    if (copilotState.refs.captionText) {
      copilotState.refs.captionText.textContent = "Checking genuine owner reports...";
    }

    try {
      const stored = await chrome.storage.local.get(["gt_muted", "userPriorities"]);
      copilotState.isMuted = stored.gt_muted === true;
      updateMuteButtonUI();

      const savedPrios = Array.isArray(stored.userPriorities)
        ? stored.userPriorities
        : [];
      const payload = {
        url: product.url,
        title: product.title,
        bullets: product.bullets,
        page_reviews: Array.isArray(product.page_reviews)
          ? product.page_reviews.slice(0, 5)
          : [],
        seller_name: product.seller_name,
        return_policy: product.return_policy,
        user_priority: savedPrios[0] || "Best Value",
        user_priorities:
          product.product_category === "complex_tech" ? savedPrios : [],
        price_inr: product.price_inr,
        product_category: product.product_category,
        specific_query: "",
      };

      const resp = await sendRuntimeMessage({
        type: "GROUNDTRUTH_AUDIT",
        payload,
      });

      if (!resp || resp.ok === false) {
        throw new Error((resp && resp.error) || "Backend offline");
      }

      const data = (resp && resp.data) ?? resp;
      const auditObj =
        (resp && resp.audit) ||
        (data && data.audit) ||
        (data && data.verdict ? data : null);
      if (!auditObj) {
        throw new Error("Audit response missing payload");
      }

      highlightClaims(auditObj.claim_markers || []);
      applyAuditToCopilot(
        auditObj,
        payload,
        Boolean((resp && resp.tabMuted) || (data && data.tabMuted)),
        { autoSpeak: true }
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      if (copilotState.refs.verdictPill) {
        copilotState.refs.verdictPill.className = "gt-verdict gt-v-caution";
        copilotState.refs.verdictPill.textContent = "OFFLINE";
      }
      if (copilotState.refs.captionText) {
        copilotState.refs.captionText.textContent =
          `Start GroundTruth backend on 127.0.0.1:8000 (${msg})`;
      }
    } finally {
      copilotState.auditInFlight = false;
    }
  }

  function mountCopilotOverlay() {
    if (copilotState.mounted || document.getElementById(HOST_ID)) return;
    if (!document.body) return;

    const host = document.createElement("div");
    host.id = HOST_ID;
    host.style.cssText =
      "position: fixed !important; bottom: 20px !important; left: 50% !important; transform: translateX(-50%) !important; z-index: 2147483647 !important; width: min(760px, calc(100vw - 24px)) !important; pointer-events: none !important;";

    const shadow = host.attachShadow({ mode: "open" });

    const style = document.createElement("style");
    style.textContent = `
      :host { all: initial; font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
      * { box-sizing: border-box; }
      .hidden { display: none !important; }
      .gt-wrap {
        display: flex;
        flex-direction: column;
        gap: 8px;
        width: 100%;
        pointer-events: auto;
      }
      .gt-glass {
        background: rgba(15, 23, 42, 0.94);
        backdrop-filter: blur(18px);
        -webkit-backdrop-filter: blur(18px);
        border: 1px solid rgba(148, 163, 184, 0.28);
        border-radius: 16px;
        box-shadow: 0 18px 42px rgba(2, 6, 23, 0.48), 0 0 0 1px rgba(59, 130, 246, 0.14);
        color: #f8fafc;
      }
      .gt-bar {
        display: flex;
        flex-direction: column;
        gap: 9px;
        padding: 11px 14px;
      }
      .gt-bar-top {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
      }
      .gt-bar-input-row {
        display: flex;
        align-items: center;
        gap: 8px;
      }
      .gt-ask-form {
        flex: 1;
        min-width: 0;
        display: flex;
        align-items: center;
        gap: 6px;
      }
      .gt-ask-note {
        margin: 0;
        font-size: 11.5px;
        font-weight: 700;
        color: #fbbf24;
      }
      .gt-speak-btn {
        display: inline-flex;
        align-items: center;
        gap: 7px;
        flex-shrink: 0;
        border: none;
        border-radius: 999px;
        padding: 8px 15px;
        background: linear-gradient(135deg, #2563eb 0%, #7c3aed 100%);
        color: #ffffff;
        font-size: 13px;
        font-weight: 700;
        cursor: pointer;
        box-shadow: 0 0 18px rgba(59, 130, 246, 0.55);
        transition: transform 120ms ease, box-shadow 150ms ease, background 150ms ease;
      }
      .gt-speak-btn:hover {
        transform: translateY(-1px);
        box-shadow: 0 0 24px rgba(124, 58, 237, 0.72);
      }
      .gt-speak-btn.listening {
        background: linear-gradient(135deg, #dc2626 0%, #ef4444 100%);
        box-shadow: 0 0 0 0 rgba(239, 68, 68, 0.75);
        animation: gt-pulse-red 1.2s infinite;
      }
      .gt-orb {
        width: 9px;
        height: 9px;
        border-radius: 50%;
        background: #93c5fd;
        box-shadow: 0 0 8px #ffffff;
        animation: gt-orb-glow 2s ease-in-out infinite;
      }
      .gt-speak-btn.listening .gt-orb {
        background: #ffffff;
      }
      @keyframes gt-orb-glow {
        0%, 100% { transform: scale(1); opacity: 0.9; }
        50% { transform: scale(1.25); opacity: 1; }
      }
      @keyframes gt-pulse-red {
        0% { box-shadow: 0 0 0 0 rgba(239, 68, 68, 0.7); }
        70% { box-shadow: 0 0 0 12px rgba(239, 68, 68, 0); }
        100% { box-shadow: 0 0 0 0 rgba(239, 68, 68, 0); }
      }
      .gt-center {
        flex: 1;
        min-width: 0;
        display: flex;
        align-items: center;
        gap: 10px;
        padding: 2px 4px;
      }
      .gt-verdict {
        flex-shrink: 0;
        padding: 4px 10px;
        border-radius: 999px;
        font-size: 11px;
        font-weight: 800;
        letter-spacing: 0.04em;
        text-transform: uppercase;
        white-space: nowrap;
      }
      .gt-v-buy { background: #16a34a; color: #ffffff; }
      .gt-v-caution { background: #d97706; color: #ffffff; }
      .gt-v-skip { background: #dc2626; color: #ffffff; }
      .gt-caption-wrap {
        flex: 1;
        min-width: 0;
        display: flex;
        flex-direction: column;
        gap: 4px;
      }
      .gt-caption {
        margin: 0;
        color: #ffffff;
        font-weight: 700;
        font-size: 13.5px;
        line-height: 1.35;
      }
      .gt-tap-play {
        align-self: flex-start;
        border: 1px solid rgba(96, 165, 250, 0.6);
        background: rgba(37, 99, 235, 0.25);
        color: #bfdbfe;
        border-radius: 999px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: 700;
        cursor: pointer;
        animation: gt-soft-pulse 1.6s infinite;
      }
      @keyframes gt-soft-pulse {
        0%, 100% { opacity: 1; }
        50% { opacity: 0.65; }
      }
      .gt-controls {
        display: flex;
        align-items: center;
        gap: 6px;
        flex-shrink: 0;
      }
      .gt-ctrl-btn {
        border: 1px solid rgba(148, 163, 184, 0.3);
        background: rgba(30, 41, 59, 0.9);
        color: #f8fafc;
        border-radius: 10px;
        padding: 7px 10px;
        font-size: 12px;
        font-weight: 700;
        cursor: pointer;
        white-space: nowrap;
        transition: background 120ms ease, border-color 120ms ease;
      }
      .gt-ctrl-btn:hover {
        background: rgba(51, 65, 85, 0.95);
        border-color: rgba(148, 163, 184, 0.55);
      }
      .gt-ctrl-btn.muted {
        background: rgba(127, 29, 29, 0.45);
        border-color: rgba(248, 113, 113, 0.45);
      }
      .gt-play-btn {
        background: rgba(37, 99, 235, 0.28);
        border-color: rgba(96, 165, 250, 0.55);
        color: #dbeafe;
      }
      .gt-play-btn:hover {
        background: rgba(37, 99, 235, 0.45);
        border-color: rgba(147, 197, 253, 0.85);
        color: #ffffff;
      }
      .gt-icon-btn {
        padding: 7px 9px;
        min-width: 30px;
        text-align: center;
      }
      .gt-close-btn:hover {
        background: rgba(220, 38, 38, 0.4);
        border-color: rgba(248, 113, 113, 0.65);
        color: #ffffff;
      }
      .gt-mini-pill {
        align-self: center;
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 8px 14px;
        border-radius: 999px;
        font-size: 12.5px;
        font-weight: 700;
        color: #ffffff;
        cursor: pointer;
      }
      .gt-mini-pill:hover {
        border-color: rgba(96, 165, 250, 0.65);
      }
      /* Light theme override when user toggles ☀/☾ */
      .gt-wrap.gt-light .gt-glass {
        background: rgba(255, 255, 255, 0.96);
        border-color: rgba(15, 23, 42, 0.16);
        color: #0f172a;
        box-shadow: 0 16px 38px rgba(15, 23, 42, 0.22);
      }
      .gt-wrap.gt-light .gt-caption,
      .gt-wrap.gt-light .gt-bold-title,
      .gt-wrap.gt-light .gt-claims-summary-text,
      .gt-wrap.gt-light .gt-lead,
      .gt-wrap.gt-light .gt-details summary,
      .gt-wrap.gt-light .gt-mini-pill {
        color: #0f172a;
      }
      .gt-wrap.gt-light .gt-ctrl-btn {
        background: #f1f5f9;
        color: #0f172a;
        border-color: rgba(15, 23, 42, 0.16);
      }
      .gt-wrap.gt-light .gt-ctrl-btn:hover {
        background: #e2e8f0;
      }
      .gt-wrap.gt-light .gt-play-btn {
        background: #dbeafe;
        border-color: #60a5fa;
        color: #1d4ed8;
      }
      .gt-wrap.gt-light .gt-play-btn:hover {
        background: #bfdbfe;
        color: #1e40af;
      }
      .gt-wrap.gt-light .gt-ask-input {
        background: #f8fafc;
        color: #0f172a;
        border-color: rgba(15, 23, 42, 0.2);
      }
      .gt-wrap.gt-light .gt-card,
      .gt-wrap.gt-light .gt-details {
        background: #f8fafc;
        border-color: #e2e8f0;
      }
      .gt-wrap.gt-light .gt-clamp-2,
      .gt-wrap.gt-light .gt-muted,
      .gt-wrap.gt-light .gt-secondary,
      .gt-wrap.gt-light .gt-owner-item {
        color: #475569;
      }
      .gt-wrap.gt-light .gt-tabs {
        background: #e2e8f0;
      }
      .gt-wrap.gt-light .gt-tab-btn {
        color: #475569;
      }
      .gt-wrap.gt-light .gt-tab-btn.active {
        background: #ffffff;
        color: #0f172a;
      }
      .gt-wrap.gt-light .gt-link {
        color: #2563eb;
      }
      /* Quiet-mode Ask bar */
      .gt-ask-row {
        display: flex;
        flex-direction: column;
        gap: 6px;
        padding: 10px 12px;
      }
      .gt-ask-note {
        margin: 0;
        font-size: 11.5px;
        font-weight: 700;
        color: #fbbf24;
      }
      .gt-ask-form {
        display: flex;
        gap: 8px;
      }
      .gt-ask-input {
        flex: 1;
        min-width: 0;
        background: rgba(2, 6, 23, 0.72);
        color: #ffffff;
        border: 1px solid rgba(148, 163, 184, 0.35);
        border-radius: 10px;
        padding: 8px 11px;
        font-size: 13px;
        outline: none;
      }
      .gt-ask-input:focus {
        border-color: #60a5fa;
      }
      .gt-ask-send {
        border: none;
        border-radius: 10px;
        padding: 8px 14px;
        background: #2563eb;
        color: #ffffff;
        font-size: 12.5px;
        font-weight: 700;
        cursor: pointer;
      }
      .gt-ask-send:disabled { opacity: 0.55; cursor: not-allowed; }
      /* Tabbed Drawer */
      .gt-drawer {
        padding: 12px 14px;
        max-height: 360px;
        overflow-y: auto;
        display: flex;
        flex-direction: column;
        gap: 10px;
      }
      .gt-tabs {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 4px;
        background: rgba(2, 6, 23, 0.6);
        padding: 3px;
        border-radius: 10px;
      }
      .gt-tab-btn {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        border: none;
        background: transparent;
        color: #94a3b8;
        border-radius: 8px;
        padding: 7px 8px;
        font-size: 12px;
        font-weight: 700;
        cursor: pointer;
      }
      .gt-tab-btn.active {
        background: rgba(37, 99, 235, 0.32);
        color: #ffffff;
      }
      .gt-count {
        background: rgba(148, 163, 184, 0.2);
        color: #e2e8f0;
        border-radius: 999px;
        padding: 1px 6px;
        font-size: 10.5px;
      }
      .gt-panel {
        display: flex;
        flex-direction: column;
        gap: 8px;
      }
      .gt-card {
        background: rgba(30, 41, 59, 0.72);
        border: 1px solid rgba(148, 163, 184, 0.2);
        border-radius: 10px;
        padding: 10px 12px;
        display: flex;
        flex-direction: column;
        gap: 4px;
      }
      .gt-card-top {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
      }
      .gt-bold-title {
        font-weight: 700;
        color: #ffffff;
        font-size: 13px;
      }
      .gt-muted { color: #cbd5e1; font-size: 12.5px; }
      .gt-clamp-1 {
        display: -webkit-box;
        -webkit-line-clamp: 1;
        -webkit-box-orient: vertical;
        overflow: hidden;
      }
      .gt-clamp-2 {
        margin: 0;
        color: #cbd5e1;
        font-size: 12px;
        line-height: 1.4;
        display: -webkit-box;
        -webkit-line-clamp: 2;
        -webkit-box-orient: vertical;
        overflow: hidden;
      }
      .gt-tier, .gt-status {
        flex-shrink: 0;
        border-radius: 999px;
        padding: 2px 8px;
        font-size: 10px;
        font-weight: 800;
        text-transform: uppercase;
      }
      .gt-tier-cheaper, .gt-st-verified { background: rgba(22, 163, 74, 0.25); color: #86efac; }
      .gt-tier-similar { background: rgba(37, 99, 235, 0.25); color: #93c5fd; }
      .gt-tier-higher, .gt-st-caveated { background: rgba(217, 119, 6, 0.25); color: #fcd34d; }
      .gt-st-false { background: rgba(220, 38, 38, 0.25); color: #fca5a5; }
      .gt-claims-summary-box {
        background: rgba(37, 99, 235, 0.18);
        border: 1px solid rgba(96, 165, 250, 0.35);
        border-radius: 10px;
        padding: 10px 12px;
      }
      .gt-claims-summary-text {
        margin: 0;
        font-weight: 700;
        font-size: 13px;
        color: #ffffff;
      }
      .gt-seller-row {
        display: flex;
        flex-direction: column;
        gap: 4px;
      }
      .gt-seller-badge {
        align-self: flex-start;
        font-weight: 700;
        font-size: 11.5px;
        padding: 4px 10px;
        border-radius: 999px;
      }
      .gt-risk-low { background: rgba(22, 163, 74, 0.24); color: #86efac; }
      .gt-risk-medium { background: rgba(217, 119, 6, 0.24); color: #fcd34d; }
      .gt-risk-high { background: rgba(220, 38, 38, 0.28); color: #fca5a5; }
      .gt-seller-warns {
        margin: 0;
        padding-left: 16px;
        color: #fecaca;
        font-size: 12px;
      }
      .gt-details {
        background: rgba(30, 41, 59, 0.55);
        border: 1px solid rgba(148, 163, 184, 0.2);
        border-radius: 10px;
        padding: 8px 10px;
      }
      .gt-details summary {
        cursor: pointer;
        font-weight: 700;
        font-size: 12px;
        color: #e2e8f0;
      }
      .gt-details-list {
        margin-top: 8px;
        display: flex;
        flex-direction: column;
        gap: 6px;
      }
      .gt-claim-false { border-left: 3px solid #ef4444; }
      .gt-claim-caveated { border-left: 3px solid #f59e0b; }
      .gt-claim-verified { border-left: 3px solid #22c55e; }
      .gt-link {
        color: #93c5fd;
        font-size: 11.5px;
        font-weight: 700;
        text-decoration: none;
        align-self: flex-start;
      }
      .gt-link:hover { text-decoration: underline; }
      .gt-section-title {
        margin: 0 0 6px;
        font-size: 11px;
        font-weight: 800;
        text-transform: uppercase;
        letter-spacing: 0.05em;
        color: #94a3b8;
      }
      .gt-owner-list, .gt-check-list {
        margin: 0;
        padding: 0;
        list-style: none;
        display: flex;
        flex-direction: column;
        gap: 6px;
      }
      .gt-owner-item {
        font-size: 12.5px;
        line-height: 1.4;
        color: #cbd5e1;
        display: -webkit-box;
        -webkit-line-clamp: 2;
        -webkit-box-orient: vertical;
        overflow: hidden;
      }
      .gt-check-item label {
        display: flex;
        align-items: flex-start;
        gap: 8px;
        cursor: pointer;
        font-size: 12.5px;
      }
      .gt-check-item input { margin-top: 2px; accent-color: #3b82f6; flex-shrink: 0; }
      .gt-lead { font-weight: 700; color: #ffffff; }
      .gt-secondary { color: #cbd5e1; }
    `;
    shadow.appendChild(style);

    const wrap = document.createElement("div");
    wrap.className = "gt-wrap";

    // Drawer (above floating bar)
    const drawer = document.createElement("section");
    drawer.className = "gt-glass gt-drawer hidden";

    const tabsNav = document.createElement("nav");
    tabsNav.className = "gt-tabs";
    tabsNav.setAttribute("role", "tablist");

    const makeTabBtn = (name, label, withCount) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "gt-tab-btn";
      btn.setAttribute("role", "tab");
      btn.textContent = label;
      let countSpan = null;
      if (withCount) {
        countSpan = document.createElement("span");
        countSpan.className = "gt-count";
        countSpan.textContent = "0";
        btn.appendChild(countSpan);
      }
      btn.addEventListener("click", () => activateDrawerTab(name));
      return { btn, countSpan };
    };

    const tPicks = makeTabBtn("picks", "Better Picks", true);
    const tClaims = makeTabBtn("claims", "Claims", true);
    const tOwner = makeTabBtn("ownership", "Ownership", false);
    tabsNav.append(tPicks.btn, tClaims.btn, tOwner.btn);
    drawer.appendChild(tabsNav);

    // Panel 1: Better Picks
    const panelPicks = document.createElement("div");
    panelPicks.className = "gt-panel";
    drawer.appendChild(panelPicks);

    // Panel 2: Claims
    const panelClaims = document.createElement("div");
    panelClaims.className = "gt-panel hidden";

    const claimsSummaryBox = document.createElement("div");
    claimsSummaryBox.className = "gt-claims-summary-box";
    const claimsSummaryText = document.createElement("p");
    claimsSummaryText.className = "gt-claims-summary-text";
    claimsSummaryBox.appendChild(claimsSummaryText);

    const sellerRow = document.createElement("div");
    sellerRow.className = "gt-seller-row";
    const sellerBadge = document.createElement("span");
    sellerBadge.className = "gt-seller-badge gt-risk-low";
    const sellerWarnings = document.createElement("ul");
    sellerWarnings.className = "gt-seller-warns hidden";
    sellerRow.append(sellerBadge, sellerWarnings);

    const claimsDetails = document.createElement("details");
    claimsDetails.className = "gt-details";
    const claimsSummaryToggle = document.createElement("summary");
    claimsSummaryToggle.textContent = "Expand claim checks (0)";
    const claimsList = document.createElement("div");
    claimsList.className = "gt-details-list";
    claimsDetails.append(claimsSummaryToggle, claimsList);

    panelClaims.append(claimsSummaryBox, sellerRow, claimsDetails);
    drawer.appendChild(panelClaims);

    // Panel 3: Ownership
    const panelOwnership = document.createElement("div");
    panelOwnership.className = "gt-panel hidden";

    const radarCard = document.createElement("div");
    radarCard.className = "gt-card";
    const radarTitle = document.createElement("h4");
    radarTitle.className = "gt-section-title";
    radarTitle.textContent = "Long-Term Failure Radar";
    const radarList = document.createElement("ul");
    radarList.className = "gt-owner-list";
    radarCard.append(radarTitle, radarList);

    const checkCard = document.createElement("div");
    checkCard.className = "gt-card";
    const checkTitle = document.createElement("h4");
    checkTitle.className = "gt-section-title";
    checkTitle.textContent = "Day-One Unboxing Checklist";
    const checklist = document.createElement("ul");
    checklist.className = "gt-check-list";
    checkCard.append(checkTitle, checklist);

    panelOwnership.append(radarCard, checkCard);
    drawer.appendChild(panelOwnership);

    // Main Floating Dark-Glass Bar (Always shows Verdict + Bold Briefing + BOTH Speak & Direct Text Input)
    const bar = document.createElement("div");
    bar.className = "gt-glass gt-bar";

    const barTop = document.createElement("div");
    barTop.className = "gt-bar-top";

    const center = document.createElement("div");
    center.className = "gt-center";

    const verdictPill = document.createElement("span");
    verdictPill.className = "gt-verdict gt-v-caution";
    verdictPill.textContent = "LIVE";

    const captionWrap = document.createElement("div");
    captionWrap.className = "gt-caption-wrap";

    const captionText = document.createElement("p");
    captionText.className = "gt-caption";
    captionText.textContent = "GroundTruth Live ready — checking owner feedback...";

    captionWrap.append(captionText);
    center.append(verdictPill, captionWrap);

    const controls = document.createElement("div");
    controls.className = "gt-controls";

    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "gt-ctrl-btn gt-play-btn";
    playBtn.textContent = "🔊 Play";
    playBtn.title = "Play briefing audio";
    playBtn.setAttribute("aria-label", "Play briefing audio");
    playBtn.addEventListener("click", () => {
      const text = copilotState.currentText || captionText.textContent;
      speakText(text, { forcePlay: true });
    });

    const muteBtn = document.createElement("button");
    muteBtn.type = "button";
    muteBtn.className = "gt-ctrl-btn";
    muteBtn.textContent = "Mute";
    muteBtn.addEventListener("click", () => {
      copilotState.isMuted = !copilotState.isMuted;
      if (copilotState.isMuted) {
        stopAllSpeech();
      }
      updateMuteButtonUI();
      chrome.storage.local.set({ gt_muted: copilotState.isMuted }).catch(() => {});
    });

    const detailsBtn = document.createElement("button");
    detailsBtn.type = "button";
    detailsBtn.className = "gt-ctrl-btn";
    detailsBtn.textContent = "Details ▴";
    detailsBtn.addEventListener("click", () => {
      setDrawerOpen(!copilotState.drawerOpen);
    });

    const themeBtn = document.createElement("button");
    themeBtn.type = "button";
    themeBtn.className = "gt-ctrl-btn gt-icon-btn";
    themeBtn.textContent = "☀";
    themeBtn.title = "Switch to Light Theme";
    themeBtn.setAttribute("aria-label", "Toggle Light or Dark Theme");
    themeBtn.addEventListener("click", () => {
      copilotState.isLightTheme = !copilotState.isLightTheme;
      updateThemeUI();
      chrome.storage.local
        .set({ gt_theme: copilotState.isLightTheme ? "light" : "dark" })
        .catch(() => {});
    });

    const minBtn = document.createElement("button");
    minBtn.type = "button";
    minBtn.className = "gt-ctrl-btn gt-icon-btn";
    minBtn.textContent = "—";
    minBtn.title = "Minimize bar";
    minBtn.setAttribute("aria-label", "Minimize bar");
    minBtn.addEventListener("click", () => {
      setBarMinimized(true);
    });

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "gt-ctrl-btn gt-icon-btn gt-close-btn";
    closeBtn.textContent = "×";
    closeBtn.title = "Close GroundTruth";
    closeBtn.setAttribute("aria-label", "Close GroundTruth");
    closeBtn.addEventListener("click", () => {
      dismissCopilotBar({ notifyBackground: true, persistDisabled: true });
    });

    controls.append(playBtn, muteBtn, themeBtn, detailsBtn, minBtn, closeBtn);
    barTop.append(center, controls);

    // Compact minimized pill (hidden unless user clicks Minimize '—')
    const miniPill = document.createElement("button");
    miniPill.type = "button";
    miniPill.className = "gt-glass gt-mini-pill hidden";
    miniPill.textContent = "🎙 GroundTruth Live ▴";
    miniPill.addEventListener("click", () => {
      setBarMinimized(false);
    });

    // Always-visible Voice (Speak) + Direct Text Input side-by-side
    const inputRow = document.createElement("div");
    inputRow.className = "gt-bar-input-row";

    const speakBtn = document.createElement("button");
    speakBtn.type = "button";
    speakBtn.className = "gt-speak-btn";
    const orb = document.createElement("span");
    orb.className = "gt-orb";
    const micEmoji = document.createElement("span");
    micEmoji.textContent = "🎙";
    const speakLabel = document.createElement("span");
    speakLabel.textContent = "Speak";
    speakBtn.append(orb, micEmoji, speakLabel);
    speakBtn.addEventListener("click", handleSpeakButtonClick);

    const askForm = document.createElement("form");
    askForm.className = "gt-ask-form";
    const askInput = document.createElement("input");
    askInput.type = "text";
    askInput.className = "gt-ask-input";
    askInput.placeholder = "Ask by voice or type...";
    const askSendBtn = document.createElement("button");
    askSendBtn.type = "submit";
    askSendBtn.className = "gt-ask-send";
    askSendBtn.textContent = "Send";
    askForm.append(askInput, askSendBtn);
    askForm.addEventListener("submit", (event) => {
      event.preventDefault();
      handleSendChat(askInput.value, { fromUserGesture: true });
    });

    inputRow.append(speakBtn, askForm);

    const askNote = document.createElement("p");
    askNote.className = "gt-ask-note hidden";

    bar.append(barTop, inputRow, askNote);

    wrap.append(drawer, bar, miniPill);
    shadow.appendChild(wrap);
    document.body.appendChild(host);

    copilotState.mounted = true;
    copilotState.hostEl = host;
    copilotState.shadow = shadow;
    copilotState.refs = {
      wrap,
      bar,
      miniPill,
      drawer,
      askNote,
      askInput,
      askSendBtn,
      speakBtn,
      speakLabel,
      verdictPill,
      captionText,
      playBtn,
      muteBtn,
      themeBtn,
      detailsBtn,
      tabBtns: { picks: tPicks.btn, claims: tClaims.btn, ownership: tOwner.btn },
      tabPanels: { picks: panelPicks, claims: panelClaims, ownership: panelOwnership },
      picksList: panelPicks,
      picksCount: tPicks.countSpan,
      claimsSummaryText,
      sellerBadge,
      sellerWarnings,
      claimsDetails,
      claimsSummaryToggle,
      claimsList,
      claimsCount: tClaims.countSpan,
      radarList,
      checklist,
    };

    chrome.storage.local.get(["gt_muted", "gt_theme"]).then((stored) => {
      copilotState.isMuted = stored.gt_muted === true;
      copilotState.isLightTheme = stored.gt_theme === "light";
      updateMuteButtonUI();
      updateThemeUI();
    }).catch(() => {});
  }

  /* =====================================================================
   * Persistent Storage & Message Listeners (stay active even when bar is closed)
   * ===================================================================== */
  chrome.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local") return;
    if (changes.gt_muted) {
      copilotState.isMuted = changes.gt_muted.newValue === true;
      if (copilotState.isMuted) stopAllSpeech();
      updateMuteButtonUI();
    }
    if (changes.gt_theme) {
      copilotState.isLightTheme = changes.gt_theme.newValue === "light";
      updateThemeUI();
    }
    if (changes.gt_bar_enabled) {
      const enabled = changes.gt_bar_enabled.newValue !== false;
      if (enabled) {
        restoreCopilotBar();
      } else {
        dismissCopilotBar({ notifyBackground: false, persistDisabled: false });
      }
    }
  });

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message.type !== "string") {
      return false;
    }

    if (message.type === "DETECT_PAGE_CONTEXT") {
      try {
        const data = extractProductData();
        sendResponse({
          ok: true,
          data: {
            title: data.title,
            product_category: data.product_category,
            tech_subtype: data.tech_subtype,
          },
        });
      } catch (err) {
        sendResponse({ ok: false, error: err instanceof Error ? err.message : String(err) });
      }
      return false;
    }

    if (message.type === "EXTRACT_PRODUCT") {
      try {
        const data = extractProductData();
        sendResponse({ ok: true, data });
      } catch (err) {
        sendResponse({ ok: false, error: err instanceof Error ? err.message : String(err) });
      }
      return false;
    }

    if (message.type === "GROUNDTRUTH_RESTORE_BAR") {
      try {
        restoreCopilotBar();
        sendResponse({ ok: true });
      } catch (err) {
        sendResponse({ ok: false, error: err instanceof Error ? err.message : String(err) });
      }
      return false;
    }

    if (message.type === "GROUNDTRUTH_HIDE_BAR") {
      dismissCopilotBar({ notifyBackground: false, persistDisabled: false });
      sendResponse({ ok: true });
      return false;
    }

    if (message.type === "HIGHLIGHT_CLAIMS") {
      try {
        const highlightedCount = highlightClaims(message.claim_markers || []);
        if (message.audit) {
          chrome.storage.local.get(["gt_bar_enabled"]).then((stored) => {
            if (stored.gt_bar_enabled === false) return;
            if (!copilotState.mounted) mountCopilotOverlay();
            applyAuditToCopilot(message.audit, message.product, message.tabMuted, {
              autoSpeak: false,
            });
          }).catch(() => {});
        }
        sendResponse({ ok: true, highlightedCount });
      } catch (err) {
        sendResponse({ ok: false, error: err instanceof Error ? err.message : String(err) });
      }
      return false;
    }

    return false;
  });

  // Auto-mount only on product pages when gt_bar_enabled is not explicitly false (default true).
  if (isLikelyProductPage()) {
    chrome.storage.local
      .get(["gt_bar_enabled"])
      .then((stored) => {
        if (stored.gt_bar_enabled === false) {
          return;
        }
        mountCopilotOverlay();
        runOnPageAutoAudit();
      })
      .catch(() => {
        mountCopilotOverlay();
        runOnPageAutoAudit();
      });
  }
})();
