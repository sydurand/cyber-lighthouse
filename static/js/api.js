/**
 * API Client for Cyber-Lighthouse Dashboard
 */

// Only allow http(s) links from the API in href bindings — scraped article
// links are external input and could be javascript:/data: URLs.
const SAFE_URL_RE = /^https?:\/\//i;
function sanitizeLinks(value) {
  if (Array.isArray(value)) {
    value.forEach(sanitizeLinks);
  } else if (value && typeof value === "object") {
    for (const key of Object.keys(value)) {
      const child = value[key];
      if (typeof child === "string" && /(link|url)/i.test(key)) {
        if (child && !SAFE_URL_RE.test(child)) {
          value[key] = "";
        }
      } else {
        sanitizeLinks(child);
      }
    }
  }
  return value;
}

class APIClient {
  constructor(baseURL = "/api") {
    this.baseURL = baseURL;
  }

  /**
   * Get the API key (set via ?api_key= in the URL, localStorage, or prompt)
   */
  getApiKey() {
    let key = localStorage.getItem("lighthouse_api_key") || "";
    if (!key) {
      const urlKey = new URLSearchParams(window.location.search).get("api_key");
      if (urlKey) {
        key = urlKey;
        localStorage.setItem("lighthouse_api_key", key);
      }
    }
    return key;
  }

  /**
   * Generic fetch wrapper with error handling
   */
  async fetch(endpoint, options = {}) {
    try {
      const headers = {
        "Content-Type": "application/json",
        ...options.headers,
      };
      const apiKey = this.getApiKey();
      if (apiKey) {
        headers["X-API-Key"] = apiKey;
      }

      const response = await fetch(`${this.baseURL}${endpoint}`, {
        ...options,
        headers,
      });

      if (response.status === 401) {
        // Ask for a key once and persist it, then let the caller retry
        const entered = window.prompt("API key required (set on the server via API_KEY):");
        if (entered) {
          localStorage.setItem("lighthouse_api_key", entered);
        }
        throw new Error("Unauthorized — API key missing or invalid");
      }

      if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
      }

      const data = await response.json();
      // Defense in depth: neutralize unsafe links before Vue binds them to :href
      return sanitizeLinks(data);
    } catch (error) {
      console.error(`API Error: ${endpoint}`, error);
      throw error;
    }
  }

  /**
   * Get latest alerts
   */
  async getAlerts(limit = 20, offset = 0) {
    return this.fetch(`/alerts?limit=${limit}&offset=${offset}`);
  }

  /**
   * Get synthesis reports
   */
  async getReports(limit = 10, days = 7) {
    return this.fetch(`/reports?limit=${limit}&days=${days}`);
  }

  /**
   * Get statistics
   */
  async getStatistics() {
    return this.fetch("/stats");
  }

  /**
   * Search and filter articles
   */
  async searchArticles(options = {}) {
    const params = new URLSearchParams({
      limit: options.limit || 20,
      offset: options.offset || 0,
      ...(options.search && { search: options.search }),
      ...(options.sources && options.sources.length > 0 && { source: options.sources.join(",") }),
      ...(options.tag && { tag: options.tag }),
      ...(options.date_from && { date_from: options.date_from }),
      ...(options.date_to && { date_to: options.date_to }),
    });

    return this.fetch(`/articles?${params.toString()}`);
  }

  /**
   * Get system status
   */
  async getSystemStatus() {
    return this.fetch("/system");
  }

  /**
   * Re-analyze an alert with AI
   */
  async reanalyzeAlert(alertId) {
    return this.fetch(`/alerts/${alertId}/reanalyze`, { method: "POST" });
  }

  /**
   * Re-cluster all unclustered articles
   */
  async reclusterTopics() {
    return this.fetch("/topics/recluster", { method: "POST" });
  }

  /**
   * Get real-time progress of re-clustering operation
   */
  async getReclusterProgress() {
    return this.fetch("/topics/recluster/progress");
  }

  /**
   * Get all RSS feeds
   */
  async getRssFeeds() {
    return this.fetch("/settings/feeds");
  }

  /**
   * Add a new RSS feed
   */
  async addRssFeed(feed) {
    return this.fetch("/settings/feeds", {
      method: "POST",
      body: JSON.stringify(feed),
    });
  }

  /**
   * Update an RSS feed
   */
  async updateRssFeed(feedName, feed) {
    return this.fetch(`/settings/feeds/${encodeURIComponent(feedName)}`, {
      method: "PUT",
      body: JSON.stringify(feed),
    });
  }

  /**
   * Delete an RSS feed
   */
  async deleteRssFeed(feedName) {
    return this.fetch(`/settings/feeds/${encodeURIComponent(feedName)}`, {
      method: "DELETE",
    });
  }

  /**
   * Headers incl. the API key when configured
   */
  authHeaders(extra = {}) {
    const headers = { ...extra };
    const apiKey = this.getApiKey();
    if (apiKey) {
      headers["X-API-Key"] = apiKey;
    }
    return headers;
  }

  /**
   * Export alerts
   */
  async exportAlerts(format = "markdown", limit = 100) {
    const response = await fetch(`${this.baseURL}/export/alerts?format=${format}&limit=${limit}`, {
      headers: this.authHeaders(),
    });
    if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);

    const content = await response.text();
    const disposition = response.headers.get("Content-Disposition") || "";
    const filenameMatch = disposition.match(/filename="?([^";]+)"?/);
    const filename = filenameMatch ? filenameMatch[1] : `alerts.${format === "csv" ? "csv" : "md"}`;

    return { content, filename };
  }

  /**
   * Export report
   */
  async exportReport(index, format = "markdown") {
    const response = await fetch(`${this.baseURL}/export/report/${index}?format=${format}`, {
      headers: this.authHeaders(),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: "Export failed" }));
      return { error: error.detail || "Export failed" };
    }

    const content = await response.text();
    const disposition = response.headers.get("Content-Disposition") || "";
    const filenameMatch = disposition.match(/filename="?([^";]+)"?/);
    const filename = filenameMatch ? filenameMatch[1] : `report_${index}.md`;

    return { content, filename };
  }

  /**
   * Get background task status
   */
  async getTaskStatus() {
    return this.fetch("/tasks");
  }

  /**
   * Trigger a background task manually
   */
  async triggerTask(task) {
    return this.fetch("/tasks/trigger", {
      method: "POST",
      body: JSON.stringify({ task }),
    });
  }

  /**
   * Get application version
   */
  async getVersion() {
    return this.fetch("/version");
  }
}

// Export for Vue
const apiClient = new APIClient();
