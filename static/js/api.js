/**
 * API client for the Cyber-Lighthouse dashboard.
 *
 * Loaded as an ES module by app.js; also exposed as window.apiClient so the
 * console (and any older snippet) can call it directly.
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

/** Build a query string, dropping empty values so filters stay absent. */
function toQuery(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      if (value.length) search.set(key, value.join(","));
      continue;
    }
    search.set(key, value);
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

class APIClient {
  constructor(baseURL = "/api") {
    this.baseURL = baseURL;
  }

  /**
   * Optional machine key (?api_key= in the URL, or localStorage). The dashboard
   * itself authenticates with the HttpOnly session cookie.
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

  async fetch(endpoint, options = {}) {
    try {
      const headers = {
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest", // CSRF guard for session mutations
        ...options.headers,
      };
      const apiKey = this.getApiKey();
      if (apiKey) {
        headers["X-API-Key"] = apiKey;
      }

      const response = await fetch(`${this.baseURL}${endpoint}`, {
        ...options,
        headers,
        credentials: "same-origin", // send the HttpOnly session cookie
      });

      if (response.status === 401 && !endpoint.startsWith("/auth/")) {
        window.dispatchEvent(new CustomEvent("clh:unauthorized"));
        throw new Error("Unauthorized — please sign in");
      }
      if (response.status === 403) {
        const errBody = await response.json().catch(() => ({}));
        if (errBody.code === "MUST_CHANGE_PASSWORD") {
          window.dispatchEvent(new CustomEvent("clh:must-change-password"));
        }
        throw new Error(errBody.error || errBody.detail || "Forbidden");
      }

      if (!response.ok) {
        const errBody = await response.json().catch(() => ({}));
        throw new Error(
          errBody.detail || errBody.error || `HTTP error! status: ${response.status}`
        );
      }

      const data = await response.json();
      // Defense in depth: neutralize unsafe links before Vue binds them to :href
      return sanitizeLinks(data);
    } catch (error) {
      console.error(`API Error: ${endpoint}`, error);
      throw error;
    }
  }

  // ==================== Alerts ====================

  /**
   * One page of alerts. Every filter is applied by the server, so total_count
   * describes the whole filtered set and paging stays coherent.
   *
   * @param {object} options {limit, offset, severity, search, sources, tag,
   *                          dateFrom, dateTo, deduplicate}
   */
  async getAlerts(options = {}) {
    const qs = toQuery({
      limit: options.limit ?? 20,
      offset: options.offset ?? 0,
      severity: options.severity,
      search: options.search,
      source: options.sources && options.sources.length ? options.sources.join(",") : "",
      tag: options.tag,
      date_from: options.dateFrom,
      date_to: options.dateTo,
      deduplicate: options.deduplicate ? "true" : "",
    });
    return this.fetch(`/alerts${qs}`);
  }

  /** Full alert with its trending-topic sources (detail panel). */
  async getAlert(alertId) {
    return this.fetch(`/alerts/${alertId}`);
  }

  /** Re-analyze an alert with AI. */
  async reanalyzeAlert(alertId) {
    return this.fetch(`/alerts/${alertId}/reanalyze`, { method: "POST" });
  }

  // ==================== Articles / stats ====================

  async searchArticles(options = {}) {
    const qs = toQuery({
      limit: options.limit ?? 20,
      offset: options.offset ?? 0,
      search: options.search,
      source: options.sources && options.sources.length ? options.sources.join(",") : "",
      tag: options.tag,
      severity: options.severity,
      date_from: options.dateFrom,
      date_to: options.dateTo,
    });
    return this.fetch(`/articles${qs}`);
  }

  async getStatistics() {
    return this.fetch("/stats");
  }

  async getSystemStatus() {
    return this.fetch("/system");
  }

  // ==================== Reports ====================

  async getReports(limit = 30, days = 90) {
    return this.fetch(`/reports?limit=${limit}&days=${days}`);
  }

  async getReportToc(index) {
    return this.fetch(`/reports/${index}/toc`);
  }

  // ==================== Topics / clustering ====================

  async reclusterTopics() {
    return this.fetch("/topics/recluster", { method: "POST" });
  }

  async getReclusterProgress() {
    return this.fetch("/topics/recluster/progress");
  }

  async getTopics(limit = 50) {
    return this.fetch(`/topics?limit=${limit}`);
  }

  // ==================== RSS feeds ====================

  async getRssFeeds() {
    return this.fetch("/settings/feeds");
  }

  async addRssFeed(feed) {
    return this.fetch("/settings/feeds", { method: "POST", body: JSON.stringify(feed) });
  }

  async updateRssFeed(feedName, feed) {
    return this.fetch(`/settings/feeds/${encodeURIComponent(feedName)}`, {
      method: "PUT",
      body: JSON.stringify(feed),
    });
  }

  async deleteRssFeed(feedName) {
    return this.fetch(`/settings/feeds/${encodeURIComponent(feedName)}`, { method: "DELETE" });
  }

  // ==================== Tasks ====================

  async getTaskStatus() {
    return this.fetch("/tasks");
  }

  async triggerTask(task) {
    return this.fetch("/tasks/trigger", { method: "POST", body: JSON.stringify({ task }) });
  }

  async getVersion() {
    return this.fetch("/version");
  }

  // ==================== Downloads ====================

  /** Headers incl. the API key when configured. */
  authHeaders(extra = {}) {
    const headers = { ...extra };
    const apiKey = this.getApiKey();
    if (apiKey) headers["X-API-Key"] = apiKey;
    return headers;
  }

  /**
   * Download a file endpoint. Filters are forwarded so the export matches what
   * the alert list currently shows.
   */
  async download(endpoint, options = {}) {
    const qs = toQuery({
      format: options.format,
      limit: options.limit,
      severity: options.severity,
      search: options.search,
      source: options.sources && options.sources.length ? options.sources.join(",") : "",
      tag: options.tag,
      date_from: options.dateFrom,
      date_to: options.dateTo,
    });
    const response = await fetch(`${this.baseURL}${endpoint}${qs}`, {
      headers: this.authHeaders(),
      credentials: "same-origin",
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: "Export failed" }));
      throw new Error(error.detail || `HTTP error! status: ${response.status}`);
    }

    const content = await response.text();
    const disposition = response.headers.get("Content-Disposition") || "";
    const match = disposition.match(/filename="?([^";]+)"?/);
    return { content, filename: match ? match[1] : "export.txt" };
  }

  async exportAlerts(format = "markdown", limit = 100, filters = {}) {
    return this.download("/export/alerts", { format, limit, ...filters });
  }

  async exportReport(index, format = "markdown") {
    return this.download(`/export/report/${index}`, { format });
  }

  // ==================== Authentication ====================

  async login(username, password) {
    return this.fetch("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
  }

  async logout() {
    return this.fetch("/auth/logout", { method: "POST" });
  }

  async getMe() {
    return this.fetch("/auth/me");
  }

  async updateProfile(fields) {
    return this.fetch("/auth/me", { method: "PUT", body: JSON.stringify(fields) });
  }

  async changePassword(currentPassword, newPassword) {
    return this.fetch("/auth/password", {
      method: "POST",
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    });
  }

  // ==================== Admin: users ====================

  async listUsers() {
    return this.fetch("/admin/users");
  }

  async createUser(payload) {
    return this.fetch("/admin/users", { method: "POST", body: JSON.stringify(payload) });
  }

  async updateUser(userId, payload) {
    return this.fetch(`/admin/users/${userId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async resetUserPassword(userId) {
    return this.fetch(`/admin/users/${userId}/reset-password`, { method: "POST" });
  }

  async deleteUser(userId) {
    return this.fetch(`/admin/users/${userId}`, { method: "DELETE" });
  }

  // ==================== Admin: API keys ====================

  async listApiKeys() {
    return this.fetch("/admin/api-keys");
  }

  async createApiKey(payload) {
    return this.fetch("/admin/api-keys", { method: "POST", body: JSON.stringify(payload) });
  }

  async updateApiKey(keyId, payload) {
    return this.fetch(`/admin/api-keys/${keyId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  }

  async deleteApiKey(keyId) {
    return this.fetch(`/admin/api-keys/${keyId}`, { method: "DELETE" });
  }
}

export const apiClient = new APIClient();
window.apiClient = apiClient;
