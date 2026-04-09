const API_URL = "http://127.0.0.1:5000/api/quick_summary";
const DEFAULT_MAX_REVIEWS = 40;
const DEFAULT_MAX_PAGES = 5;
const MIN_PAGES = 1;
const MAX_PAGES = 20;
const DEFAULT_STRATEGY = "selenium";
const VALID_STRATEGIES = ["selenium", "basic"];
const STRATEGY_LABELS = {
  selenium: "Selenium (deeper crawl)",
  basic: "Basic (faster scrape)",
};

const elements = {
  urlInput: document.getElementById("product-url"),
  analyzeBtn: document.getElementById("analyze-btn"),
  status: document.getElementById("status"),
  statusText: document.getElementById("status-text"),
  error: document.getElementById("error"),
  results: document.getElementById("results"),
  positive: document.getElementById("positive-count"),
  negative: document.getElementById("negative-count"),
  neutral: document.getElementById("neutral-count"),
  overall: document.getElementById("overall"),
  overallText: document.getElementById("overall-text"),
  cachedChip: document.getElementById("cached-chip"),
  samples: document.getElementById("samples"),
  link: document.getElementById("full-analysis-link"),
  maxPagesInput: document.getElementById("max-pages"),
  strategySelect: document.getElementById("scrape-strategy"),
  strategyValue: document.getElementById("strategy-used"),
};

document.addEventListener("DOMContentLoaded", () => {
  prefillActiveTab();
  elements.urlInput.addEventListener("input", handleInputChange);
  elements.urlInput.addEventListener("keydown", onInputKeydown);
  elements.analyzeBtn.addEventListener("click", onAnalyzeClick);
  elements.maxPagesInput.addEventListener("change", handlePagesChange);
  elements.maxPagesInput.value = DEFAULT_MAX_PAGES;
  if (elements.strategySelect) {
    elements.strategySelect.value = DEFAULT_STRATEGY;
    elements.strategySelect.addEventListener("change", handleStrategyChange);
  }
});

function handleInputChange() {
  clearError();
  toggleAnalyzeState();
}

function handlePagesChange() {
  const clamped = clampPages(elements.maxPagesInput.value);
  elements.maxPagesInput.value = clamped;
}

function handleStrategyChange() {
  clearError();
}

function onInputKeydown(event) {
  if (event.key === "Enter") {
    event.preventDefault();
    if (!elements.analyzeBtn.disabled) {
      onAnalyzeClick();
    }
  }
}

async function prefillActiveTab() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tab?.url && isSupportedUrl(tab.url)) {
      elements.urlInput.value = tab.url;
      toggleAnalyzeState();
    }
  } catch (error) {
    console.debug("Could not prefill active tab", error);
  }
}

function toggleAnalyzeState() {
  const url = sanitizeUrl(elements.urlInput.value);
  elements.analyzeBtn.disabled = !isSupportedUrl(url);
}

async function onAnalyzeClick() {
  const url = sanitizeUrl(elements.urlInput.value);
  if (!isSupportedUrl(url)) {
    showError("Enter a valid Amazon or Flipkart product URL.");
    return;
  }

  const maxPages = clampPages(elements.maxPagesInput.value);
  elements.maxPagesInput.value = maxPages;

  resetResults();
  setLoading(true, "Analyzing reviews…");

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 15000);

  try {
    const response = await fetch(API_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        max_reviews: DEFAULT_MAX_REVIEWS,
        max_pages: maxPages,
        strategy: elements.strategySelect ? elements.strategySelect.value : DEFAULT_STRATEGY,
      }),
      signal: controller.signal
    });

    if (!response.ok) {
      const payload = await safeParseJson(response);
      const message = payload?.error || `Request failed (${response.status})`;
      throw new Error(message);
    }

    const data = await response.json();
    renderResults(data);
  } catch (error) {
    if (error.name === "AbortError") {
      showError("Request timed out. Is the Flask server running?");
    } else if (error.message.includes("Failed to fetch")) {
      showError("Could not reach http://127.0.0.1:5000. Start the Flask server and try again.");
    } else {
      showError(error.message || "Something went wrong. Please try again.");
    }
  } finally {
    clearTimeout(timeoutId);
    setLoading(false);
  }
}

function renderResults(data) {
  clearError();
  elements.results.classList.remove("hidden");

  const pagesFromServer = typeof data.max_pages_used === "number"
    ? data.max_pages_used
    : data.max_pages_requested;
  if (typeof pagesFromServer === "number") {
    const serverPages = clampPages(pagesFromServer);
    elements.maxPagesInput.value = serverPages;
  }

  const requestedStrategy = (data.strategy_used || data.strategy_requested || DEFAULT_STRATEGY).toLowerCase();
  if (elements.strategySelect && VALID_STRATEGIES.includes(requestedStrategy)) {
    elements.strategySelect.value = requestedStrategy;
  }
  if (elements.strategyValue) {
    elements.strategyValue.textContent = formatStrategy(requestedStrategy);
  }

  elements.positive.textContent = data.positive_count ?? 0;
  elements.negative.textContent = data.negative_count ?? 0;
  elements.neutral.textContent = data.neutral_count ?? 0;

  const overall = (data.overall || "Unknown").toLowerCase();
  elements.overallText.textContent = `Overall: ${data.overall || "—"}`;
  elements.overall.classList.remove("positive", "negative", "neutral");
  if (["positive", "negative", "neutral"].includes(overall)) {
    elements.overall.classList.add(overall);
  }

  if (data.cached) {
    elements.cachedChip.style.display = "inline-flex";
  } else {
    elements.cachedChip.style.display = "none";
  }

  renderSamples(data.sample_reviews || []);

  if (data.redirect_url) {
    elements.link.href = data.redirect_url;
    elements.link.classList.remove("hidden");
  } else {
    elements.link.href = "#";
    elements.link.classList.add("hidden");
  }
}

function renderSamples(samples) {
  elements.samples.innerHTML = "";
  if (!samples.length) {
    const placeholder = document.createElement("li");
    placeholder.textContent = "No sample snippets returned.";
    elements.samples.appendChild(placeholder);
    return;
  }

  samples.forEach(sample => {
    const item = document.createElement("li");
    const sentiment = (sample.sentiment || "Neutral").toLowerCase();
    item.classList.add(sentiment);

    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = sample.sentiment || "Neutral";

    const text = document.createElement("span");
    text.textContent = sample.text || "—";

    item.appendChild(tag);
    item.appendChild(text);

    if (typeof sample.confidence === "number") {
      const confidence = document.createElement("span");
      confidence.className = "confidence";
      confidence.textContent = ` (${Math.round(sample.confidence * 100)}% confidence)`;
      item.appendChild(confidence);
    }

    elements.samples.appendChild(item);
  });
}

function resetResults() {
  elements.results.classList.add("hidden");
  elements.cachedChip.style.display = "none";
  elements.samples.innerHTML = "";
  if (elements.strategyValue) {
    elements.strategyValue.textContent = "—";
  }
}

function setLoading(isLoading, message = "") {
  if (isLoading) {
    elements.status.classList.remove("hidden");
    elements.statusText.textContent = message;
    elements.analyzeBtn.disabled = true;
  } else {
    elements.status.classList.add("hidden");
    toggleAnalyzeState();
  }
}

function clampPages(value) {
  const parsed = parseInt(value, 10);
  if (Number.isNaN(parsed)) {
    return DEFAULT_MAX_PAGES;
  }
  return Math.min(Math.max(parsed, MIN_PAGES), MAX_PAGES);
}

function formatStrategy(strategy) {
  if (!strategy) {
    return STRATEGY_LABELS[DEFAULT_STRATEGY];
  }
  const key = String(strategy).toLowerCase();
  if (STRATEGY_LABELS[key]) {
    return STRATEGY_LABELS[key];
  }
  return key.charAt(0).toUpperCase() + key.slice(1);
}

function showError(message) {
  elements.error.textContent = message;
  elements.error.classList.remove("hidden");
}

function clearError() {
  elements.error.classList.add("hidden");
  elements.error.textContent = "";
}

function sanitizeUrl(url = "") {
  const trimmed = url.trim();
  if (!trimmed) return "";
  if (/^https?:\/\//i.test(trimmed)) {
    return trimmed;
  }
  return `https://${trimmed}`;
}

function isSupportedUrl(url = "") {
  if (!url) return false;
  try {
    const parsed = new URL(sanitizeUrl(url));
    const host = parsed.host.toLowerCase();
    return host.includes("amazon.") || host.includes("flipkart.");
  } catch (error) {
    return false;
  }
}

async function safeParseJson(response) {
  try {
    return await response.json();
  } catch (error) {
    return null;
  }
}
