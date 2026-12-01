(() => {
  if (window.__GROUNDTRUTH_CONTENT_LOADED__) {
    return;
  }
  window.__GROUNDTRUTH_CONTENT_LOADED__ = true;

  const STYLE_ID = "gt-claim-highlight-styles";
  const MARK_CLASS = "gt-claim-mark";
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

  function extractBullets() {
    const seen = new Set();
    const bullets = [];

    const addBullet = (raw) => {
      const text = normalizeText(raw);
      if (!text || text.length < 8 || text.length > 500) return;
      const key = text.toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      bullets.push(text);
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
        nodes.forEach((node) => addBullet(node.textContent));
        if (bullets.length > 0) {
          return bullets.slice(0, 20);
        }
      }
    }

    // Generic fallback for other retail pages
    const fallbackNodes = document.querySelectorAll("main ul li, article ul li, ul li");
    fallbackNodes.forEach((node) => {
      if (node.closest("nav, header, footer")) return;
      const text = normalizeText(node.textContent);
      if (text.length >= 18 && text.length <= 360) {
        addBullet(text);
      }
    });

    return bullets.slice(0, 15);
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

    // Amazon icon farm / Flipkart policy pills fallback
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

    return {
      url: window.location.href,
      title,
      bullets: extractBullets(),
      seller_name: sellerName,
      return_policy: extractReturnPolicy(),
    };
  }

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
      .${MARK_CLASS}:hover {
        filter: brightness(0.95);
      }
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
          if (parent.closest(`.${MARK_CLASS}`)) return NodeFilter.FILTER_REJECT;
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
        // Fallback manual split if range cannot surround cleanly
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
      if (el.closest(`.${MARK_CLASS}`)) continue;
      if (el.querySelector(`.${MARK_CLASS}`)) continue;
      const elNorm = normalizeText(el.textContent).toLowerCase();
      if (!elNorm) continue;

      if (elNorm === targetNorm || (targetNorm.length >= 18 && elNorm.includes(targetNorm))) {
        // Wrap direct element contents inside a mark when mixed inline tags prevented a single text-node match.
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

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message.type !== "string") {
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

    if (message.type === "HIGHLIGHT_CLAIMS") {
      try {
        const highlightedCount = highlightClaims(message.claim_markers || []);
        sendResponse({ ok: true, highlightedCount });
      } catch (err) {
        sendResponse({ ok: false, error: err instanceof Error ? err.message : String(err) });
      }
      return false;
    }

    return false;
  });
})();
