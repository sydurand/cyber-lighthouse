/**
 * Shared application state and data loading.
 *
 * Views no longer trigger one giant refreshData(): each screen loads what it
 * displays, filters are sent to the API (which now paginates and counts in SQL),
 * and the 30s poll only re-reads the active view.
 */

import { apiClient } from "./api.js";
import { SEVERITIES, dayOffsetDate } from "./ui.js";

const { reactive, computed } = Vue;

export const VIEWS = [
  "alerts", "dashboard", "reports", "history", "profile",
  "admin-feeds", "admin-clustering", "admin-users", "admin-apikeys", "admin-system",
];

const ADMIN_VIEWS = VIEWS.filter((v) => v.startsWith("admin-"));

export const state = reactive({
  // Session
  authChecked: false,
  user: null,
  mustChangePassword: false,
  login: { username: "", password: "", error: "", loading: false },
  forced: { newPassword: "", confirm: "" },
  profile: { display_name: "", email: "" },

  // Routing / chrome
  view: "alerts",
  railCollapsed: localStorage.getItem("clh.rail") === "collapsed",
  mobileNav: false,
  userMenu: false,

  // Cross-cutting
  toasts: [],
  appVersion: "",
  lastUpdated: null,
  loading: {},
  busy: {},

  // Alerts (the working surface)
  filters: { search: "", severity: "", tag: "", dateFrom: "", dateTo: "" },
  alerts: {
    rows: [], total: 0, page: 1, limit: 25,
    severityCounts: {}, trendingTags: {}, pages: 1,
  },
  detail: { open: false, id: null, alert: null, loading: false, error: "" },

  // Dashboard
  stats: null,
  system: null,
  tasks: null,
  severity7d: {},
  dashAlerts: [],

  // Reports
  reports: { rows: [], openIndex: null, loading: false },

  // History
  history: {
    rows: [], total: 0, page: 1, pageSize: 25,
    search: "", sources: [], tag: "", severity: "", dateFrom: "", dateTo: "",
    loading: false,
  },

  // Admin
  feeds: [],
  feedForm: { show: false, editing: false, name: "", url: "" },
  users: [],
  userForm: { show: false, username: "", password: "", role: "user", email: "", display_name: "" },
  generatedCreds: null,
  apiKeys: [],
  keyForm: { show: false, name: "", role: "user", expires_in_days: "" },
  createdKey: null,
  envKeyEnabled: false,
  recluster: { running: false, progress: null, stats: null },
});

export const isAdmin = computed(() => !!state.user && state.user.role === "admin");

export const alertWindows = computed(() => {
  const c = state.alerts.severityCounts;
  const total = SEVERITIES.reduce((sum, s) => sum + (c[s] || 0), 0);
  return { counts: c, total, all: state.alerts.total };
});

// ==================== Toasts ====================

let toastSeq = 0;

export function toast(message, type = "info", duration = 3500) {
  const id = ++toastSeq;
  state.toasts.push({ id, message, type });
  setTimeout(() => dismissToast(id), duration);
}

export function dismissToast(id) {
  const index = state.toasts.findIndex((t) => t.id === id);
  if (index !== -1) state.toasts.splice(index, 1);
}

function setLoading(key, value) {
  state.loading[key] = value;
}

export const isBusy = (key) => !!state.loading[key];

async function guard(key, fn) {
  setLoading(key, true);
  try {
    return await fn();
  } catch (error) {
    console.error(error);
    toast(error.message || "Request failed", "error", 5000);
    return null;
  } finally {
    setLoading(key, false);
  }
}

// ==================== Routing ====================

export function parseHash() {
  const raw = (window.location.hash || "").replace(/^#\/?/, "").split("?")[0];
  return VIEWS.includes(raw) ? raw : "alerts";
}

export function go(view) {
  if (!VIEWS.includes(view)) view = "alerts";
  if (ADMIN_VIEWS.includes(view) && !isAdmin.value) view = "alerts";
  window.location.hash = `#/${view}`;
  state.view = view;
  state.mobileNav = false;
  state.userMenu = false;
  loadView(view);
}

export function onHashChange() {
  const view = parseHash();
  if (view !== state.view) {
    state.view = view;
    loadView(view);
  }
}

// ==================== Session ====================

function applyMe(data) {
  if (data.type === "session") {
    state.user = data.user;
    state.mustChangePassword = !!data.must_change_password;
    state.profile = {
      display_name: data.user.display_name || "",
      email: data.user.email || "",
    };
  } else {
    // Machine access through X-API-Key: no user profile attached
    state.user = {
      id: null,
      username: data.name || "API key",
      display_name: data.name || "API key",
      role: data.role || "user",
    };
    state.mustChangePassword = false;
  }
}

export async function checkAuth() {
  try {
    applyMe(await apiClient.getMe());
  } catch (e) {
    state.user = null;
  } finally {
    state.authChecked = true;
  }
  if (state.user && !state.mustChangePassword) enterApp();
}

export async function doLogin() {
  state.login.error = "";
  state.login.loading = true;
  try {
    const data = await apiClient.login(state.login.username, state.login.password);
    state.user = data.user;
    state.mustChangePassword = !!data.must_change_password;
    if (state.mustChangePassword) {
      state.forced = { newPassword: "", confirm: "" };
    } else {
      enterApp();
    }
  } catch (e) {
    state.login.error = e.message || "Login failed";
  } finally {
    state.login.loading = false;
  }
}

/** Forced change right after login: the current password is the one just typed. */
export async function doForcedChange() {
  state.login.error = "";
  if (state.forced.newPassword !== state.forced.confirm) {
    state.login.error = "Passwords do not match";
    return;
  }
  state.login.loading = true;
  try {
    const data = await apiClient.changePassword(state.login.password, state.forced.newPassword);
    state.user = data.user;
    state.mustChangePassword = false;
    state.profile = {
      display_name: (data.user && data.user.display_name) || "",
      email: (data.user && data.user.email) || "",
    };
    state.forced = { newPassword: "", confirm: "" };
    state.login = { username: "", password: "", error: "", loading: false };
    toast("Password changed — welcome!", "success");
    enterApp();
  } catch (e) {
    state.login.error = e.message || "Password change failed";
  } finally {
    state.login.loading = false;
  }
}

export async function doLogout() {
  try {
    await apiClient.logout();
  } catch (e) {
    /* session already invalid */
  }
  state.user = null;
  state.mustChangePassword = false;
  state.userMenu = false;
  state.detail.open = false;
  state.login = { username: "", password: "", error: "", loading: false };
  toast("Logged out", "info");
}

async function enterApp() {
  state.view = parseHash();
  if (ADMIN_VIEWS.includes(state.view) && !isAdmin.value) state.view = "alerts";
  apiClient.getVersion().then((d) => { state.appVersion = d.version || ""; }).catch(() => {});
  await loadView(state.view);
}

// ==================== Per-view loading ====================

export function loadView(view) {
  switch (view) {
    case "alerts": return loadAlerts();
    case "dashboard": return loadDashboard();
    case "reports": return loadReports();
    case "history": return loadHistory();
    case "admin-feeds": return loadFeeds();
    case "admin-clustering": return loadStats();
    case "admin-users": return isAdmin.value ? loadUsers() : null;
    case "admin-apikeys": return isAdmin.value ? loadApiKeys() : null;
    case "admin-system": return loadSystemPanel();
    default: return null;
  }
}

/** Called by the poller: refresh only what the current screen shows. */
export function refreshCurrentView() {
  if (state.view === "alerts") return loadAlerts({ silent: true });
  if (state.view === "dashboard") return loadDashboard({ silent: true });
  if (state.view === "reports") return loadReports({ silent: true });
  if (state.view === "history") return loadHistory({ silent: true });
  if (state.view === "admin-system") return loadSystemPanel({ silent: true });
  return Promise.resolve();
}

function activeAlertFilters(extra = {}) {
  return {
    ...state.filters,
    sources: [],
    ...extra,
  };
}

// ==================== Alerts ====================

export async function loadAlerts(options = {}) {
  return guard("alerts", async () => {
    const offset = (state.alerts.page - 1) * state.alerts.limit;
    const data = await apiClient.getAlerts(activeAlertFilters({ limit: state.alerts.limit, offset }));
    state.alerts.rows = data.alerts || [];
    state.alerts.total = data.total_count || 0;
    state.alerts.pages = Math.max(1, Math.ceil(state.alerts.total / state.alerts.limit));
    state.alerts.severityCounts = (data.filter_stats && data.filter_stats.severity_counts) || {};
    state.alerts.trendingTags = (data.filter_stats && data.filter_stats.trending_tags) || {};
    state.lastUpdated = new Date();
    if (!options.silent && options.announce) toast("Alerts refreshed", "success");
  });
}

export function setAlertPage(page) {
  const target = Math.min(Math.max(1, page), state.alerts.pages);
  if (target === state.alerts.page) return;
  state.alerts.page = target;
  state.detail.open = false;
  loadAlerts();
}

export function applyAlertFilter(patch) {
  Object.assign(state.filters, patch);
  state.alerts.page = 1;
  loadAlerts();
}

export function clearAlertFilters() {
  state.filters = { search: "", severity: "", tag: "", dateFrom: "", dateTo: "" };
  state.alerts.page = 1;
  loadAlerts();
}

export const hasAlertFilters = computed(() =>
  !!(state.filters.search || state.filters.severity || state.filters.tag ||
     state.filters.dateFrom || state.filters.dateTo));

export async function openAlert(id) {
  state.detail.open = true;
  state.detail.id = id;
  state.detail.error = "";
  if (state.detail.alert && state.detail.alert.id === id) return;
  state.detail.loading = true;
  try {
    state.detail.alert = await apiClient.getAlert(id);
  } catch (e) {
    state.detail.error = e.message || "Could not load this alert";
  } finally {
    state.detail.loading = false;
  }
}

export function closeAlert() {
  state.detail.open = false;
  state.detail.id = null;
}

export async function reanalyzeAlert(alert) {
  if (state.busy[`reanalyze-${alert.id}`]) return;
  state.busy[`reanalyze-${alert.id}`] = true;
  toast("Re-analyzing with AI…", "info");
  try {
    const result = await apiClient.reanalyzeAlert(alert.id);
    const row = state.alerts.rows.find((a) => a.id === alert.id);
    if (row) Object.assign(row, {
      analysis: result.analysis, severity: result.severity, tags: result.tags,
      analysis_pending: false,
    });
    if (state.detail.alert && state.detail.alert.id === alert.id) {
      Object.assign(state.detail.alert, {
        analysis: result.analysis, severity: result.severity, tags: result.tags,
        analysis_pending: false,
      });
    }
    // Severity may have moved: badges and filters need a re-read
    await loadAlerts({ silent: true });
    toast("Analysis refreshed", "success");
  } catch (e) {
    toast(`Re-analysis failed: ${e.message}`, "error", 5000);
  } finally {
    state.busy[`reanalyze-${alert.id}`] = false;
  }
}

function download(content, filename, mime) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }));
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export async function exportAlerts(format) {
  return guard("export", async () => {
    const { content, filename } = await apiClient.exportAlerts(
      format, Math.max(state.alerts.limit, 100), activeAlertFilters()
    );
    download(content, filename, format === "csv" ? "text/csv" : "text/markdown");
    toast(`Exported ${filename}`, "success");
  });
}

// ==================== Dashboard ====================

export async function loadStats() {
  return guard("stats", async () => {
    state.stats = await apiClient.getStatistics();
  });
}

/** Counts over the last 7 days: one lightweight request, no article shipping. */
async function loadSeverityWindow() {
  try {
    const data = await apiClient.getAlerts({ limit: 1, offset: 0, dateFrom: dayOffsetDate(7) });
    state.severity7d = (data.filter_stats && data.filter_stats.severity_counts) || {};
  } catch (e) {
    state.severity7d = {};
  }
}

export async function loadDashboard(options = {}) {
  setLoading("dashboard", true);
  try {
    const [stats, latest] = await Promise.all([
      apiClient.getStatistics(),
      apiClient.getAlerts({ limit: 5, offset: 0 }).catch(() => null),
      loadSeverityWindow(),
    ]);
    state.stats = stats;
    if (latest) {
      state.dashAlerts = latest.alerts || [];
      state.alerts.severityCounts =
        (latest.filter_stats && latest.filter_stats.severity_counts) || {};
      state.alerts.trendingTags =
        (latest.filter_stats && latest.filter_stats.trending_tags) || {};
    }
    if (isAdmin.value) await loadSystemPanel({ silent: true });
    state.lastUpdated = new Date();
    if (options.announce) toast("Dashboard refreshed", "success");
  } catch (e) {
    console.error(e);
    toast(e.message || "Could not load statistics", "error");
  } finally {
    setLoading("dashboard", false);
  }
}

export async function loadSystemPanel() {
  return guard("system", async () => {
    const [system, tasks] = await Promise.all([apiClient.getSystemStatus(), apiClient.getTaskStatus()]);
    state.system = system;
    state.tasks = tasks;
    state.lastUpdated = new Date();
  });
}

export async function triggerTask(task) {
  if (state.busy[`task-${task}`]) return;
  state.busy[`task-${task}`] = true;
  toast(`Starting '${task}'…`, "info");
  try {
    await apiClient.triggerTask(task);
    await loadSystemPanel();
    toast(`'${task}' finished`, "success", 5000);
  } catch (e) {
    toast(`'${task}' failed: ${e.message}`, "error", 5000);
  } finally {
    state.busy[`task-${task}`] = false;
  }
}

// ==================== Reports ====================

export async function loadReports() {
  return guard("reports", async () => {
    const data = await apiClient.getReports(30, 90);
    state.reports.rows = data.reports || [];
    state.lastUpdated = new Date();
  });
}

export function toggleReport(index) {
  state.reports.openIndex = state.reports.openIndex === index ? null : index;
}

export async function exportReport(index) {
  return guard("exportReport", async () => {
    const { content, filename } = await apiClient.exportReport(index, "markdown");
    download(content, filename, "text/markdown");
    toast(`Exported ${filename}`, "success");
  });
}

// ==================== History ====================

export async function loadHistory() {
  const h = state.history;
  h.loading = true;
  try {
    const offset = (h.page - 1) * h.pageSize;
    const data = await apiClient.searchArticles({
      search: h.search, sources: h.sources, tag: h.tag, severity: h.severity,
      dateFrom: h.dateFrom, dateTo: h.dateTo, limit: h.pageSize, offset,
    });
    h.rows = data.articles || [];
    h.total = data.total_count || 0;
    if (!state.stats) await loadStats();
    state.lastUpdated = new Date();
  } catch (e) {
    toast(e.message || "Could not load articles", "error");
  } finally {
    h.loading = false;
  }
}

export function setHistoryPage(page) {
  const h = state.history;
  const pages = Math.max(1, Math.ceil(h.total / h.pageSize));
  const target = Math.min(Math.max(1, page), pages);
  if (target === h.page) return;
  h.page = target;
  loadHistory();
}

export function applyHistoryFilter(patch) {
  Object.assign(state.history, patch, { page: 1 });
  loadHistory();
}

export function clearHistoryFilters() {
  Object.assign(state.history, {
    search: "", sources: [], tag: "", severity: "", dateFrom: "", dateTo: "", page: 1,
  });
  loadHistory();
}

export const historyPages = computed(() =>
  Math.max(1, Math.ceil(state.history.total / state.history.pageSize)));

/** Source names come from the stats aggregate: no full table download. */
export const sourceOptions = computed(() =>
  state.stats ? Object.keys(state.stats.articles_by_source || {}).sort() : []);

export const historyActiveFilters = computed(() => {
  const h = state.history;
  return [
    ...(h.search ? [{ key: "search", label: `“${h.search}”` }] : []),
    ...h.sources.map((s) => ({ key: "sources", label: s, value: s })),
    ...(h.tag ? [{ key: "tag", label: `#${h.tag}` }] : []),
    ...(h.severity ? [{ key: "severity", label: h.severity }] : []),
    ...(h.dateFrom ? [{ key: "dateFrom", label: `from ${h.dateFrom}` }] : []),
    ...(h.dateTo ? [{ key: "dateTo", label: `to ${h.dateTo}` }] : []),
  ];
});

export function removeHistoryFilter(filter) {
  if (filter.key === "sources") {
    state.history.sources = state.history.sources.filter((s) => s !== filter.value);
  } else {
    state.history[filter.key] = "";
  }
  state.history.page = 1;
  loadHistory();
}

/** Tag chip anywhere in the app → filtered alert list. */
export function filterByTag(tag) {
  state.filters.tag = state.filters.tag === tag ? "" : tag;
  state.filters.severity = "";
  go("alerts");
}

export function filterBySeverity(severity) {
  state.filters.severity = state.filters.severity === severity ? "" : severity;
  state.alerts.page = 1;
  go("alerts");
}

// ==================== Profile ====================

export async function saveProfile() {
  return guard("profile", async () => {
    const data = await apiClient.updateProfile({
      display_name: state.profile.display_name,
      email: state.profile.email,
    });
    state.user = data.user;
    toast("Profile updated", "success");
  });
}

export const pwdForm = reactive({ current: "", next: "", confirm: "" });

export async function changePassword() {
  if (pwdForm.next !== pwdForm.confirm) {
    toast("New passwords do not match", "error");
    return;
  }
  return guard("profile", async () => {
    const data = await apiClient.changePassword(pwdForm.current, pwdForm.next);
    state.user = data.user;
    Object.assign(pwdForm, { current: "", next: "", confirm: "" });
    toast("Password changed — other sessions were revoked", "success");
  });
}

// ==================== Admin: feeds ====================

export async function loadFeeds() {
  return guard("feeds", async () => {
    const data = await apiClient.getRssFeeds();
    state.feeds = data.feeds || [];
  });
}

export function startAddFeed() {
  state.feedForm = { show: true, editing: false, name: "", url: "" };
}

export function startEditFeed(feed) {
  state.feedForm = { show: true, editing: true, name: feed.name, url: feed.url };
}

export function cancelFeedForm() {
  state.feedForm = { show: false, editing: false, name: "", url: "" };
}

export async function submitFeed() {
  const form = state.feedForm;
  if (!form.name || !form.url) return;
  try {
    if (form.editing) {
      await apiClient.updateRssFeed(form.name, { name: form.name, url: form.url, enabled: true });
      toast(`Feed '${form.name}' updated`, "success");
    } else {
      await apiClient.addRssFeed({ name: form.name, url: form.url });
      toast(`Feed '${form.name}' added`, "success");
    }
    cancelFeedForm();
    await loadFeeds();
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

export async function toggleFeed(feed) {
  try {
    await apiClient.updateRssFeed(feed.name, { name: feed.name, url: feed.url, enabled: !feed.enabled });
    toast(`Feed ${feed.enabled ? "disabled" : "enabled"}`, "info");
    await loadFeeds();
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

export async function deleteFeed(feed) {
  if (!window.confirm(`Delete feed '${feed.name}'?`)) return;
  try {
    await apiClient.deleteRssFeed(feed.name);
    toast(`Feed '${feed.name}' deleted`, "success");
    await loadFeeds();
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

// ==================== Admin: clustering ====================

let progressTimer = null;

export async function reclusterTopics() {
  if (state.recluster.running) return;
  state.recluster.running = true;
  state.recluster.stats = null;
  state.recluster.progress = { active: true, phase: "starting", current: 0, total: 0 };

  progressTimer = setInterval(async () => {
    try {
      const progress = await apiClient.getReclusterProgress();
      state.recluster.progress = progress;
      if (!progress.active && progress.phase === "done") {
        clearInterval(progressTimer);
        progressTimer = null;
      }
    } catch (e) {
      /* progress endpoint is best-effort */
    }
  }, 500);

  try {
    const result = await apiClient.reclusterTopics();
    state.recluster.stats = result.stats || {};
    toast(
      `Re-clustering done: ${result.stats.articles_clustered || 0} clustered, ` +
      `${result.stats.new_topics_created || 0} new topics`,
      "success", 8000
    );
    await loadAlerts({ silent: true });
  } catch (e) {
    toast(`Re-clustering failed: ${e.message}`, "error", 5000);
  } finally {
    if (progressTimer) clearInterval(progressTimer);
    progressTimer = null;
    state.recluster.running = false;
  }
}

export const reclusterPercent = computed(() => {
  const p = state.recluster.progress;
  return p && p.total > 0 ? Math.round((p.current / p.total) * 100) : 0;
});

export const reclusterLabel = computed(() => {
  const p = state.recluster.progress;
  if (!p) return "";
  if (p.phase === "removing_topics") return `Removing old topics… ${p.current}/${p.total}`;
  if (p.phase === "clustering") return `Clustering articles… ${p.current}/${p.total}`;
  if (p.phase === "done") return "Re-clustering complete";
  return "Starting…";
});

// ==================== Admin: users ====================

export async function loadUsers() {
  return guard("users", async () => {
    const data = await apiClient.listUsers();
    state.users = data.users || [];
  });
}

export async function createUser() {
  const form = state.userForm;
  if (!form.username) return;
  const payload = { username: form.username, role: form.role };
  if (form.password) payload.password = form.password;
  if (form.email) payload.email = form.email;
  if (form.display_name) payload.display_name = form.display_name;
  try {
    const data = await apiClient.createUser(payload);
    if (data.password) {
      state.generatedCreds = { username: payload.username, password: data.password };
    }
    toast(`User '${payload.username}' created`, "success");
    state.userForm = { show: false, username: "", password: "", role: "user", email: "", display_name: "" };
    await loadUsers();
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

export async function updateUser(user, payload) {
  try {
    await apiClient.updateUser(user.id, payload);
    await loadUsers();
  } catch (e) {
    toast(e.message, "error", 5000);
    await loadUsers(); // revert the optimistic control
  }
}

export async function resetUserPassword(user) {
  if (!window.confirm(`Reset password for '${user.username}'? Their sessions will be revoked.`)) return;
  try {
    const data = await apiClient.resetUserPassword(user.id);
    state.generatedCreds = { username: user.username, password: data.password };
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

export async function deleteUser(user) {
  if (!window.confirm(`Delete user '${user.username}'? This cannot be undone.`)) return;
  try {
    await apiClient.deleteUser(user.id);
    toast("User deleted", "success");
    await loadUsers();
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

// ==================== Admin: API keys ====================

export async function loadApiKeys() {
  return guard("keys", async () => {
    const data = await apiClient.listApiKeys();
    state.apiKeys = data.api_keys || [];
    state.envKeyEnabled = !!data.env_key_enabled;
  });
}

export async function createApiKey() {
  const form = state.keyForm;
  if (!form.name) return;
  const payload = { name: form.name, role: form.role };
  if (form.expires_in_days) payload.expires_in_days = parseInt(form.expires_in_days, 10);
  try {
    const data = await apiClient.createApiKey(payload);
    state.createdKey = data.key;
    state.keyForm = { show: false, name: "", role: "user", expires_in_days: "" };
    await loadApiKeys();
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

export async function updateApiKey(key, payload) {
  try {
    await apiClient.updateApiKey(key.id, payload);
    await loadApiKeys();
  } catch (e) {
    toast(e.message, "error", 5000);
    await loadApiKeys();
  }
}

export async function deleteApiKey(key) {
  if (!window.confirm(`Revoke key '${key.name}'? Integrations using it will stop working.`)) return;
  try {
    await apiClient.deleteApiKey(key.id);
    toast("Key revoked", "success");
    await loadApiKeys();
  } catch (e) {
    toast(e.message, "error", 5000);
  }
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied to clipboard", "success");
  } catch (e) {
    toast("Copy failed — select the text manually", "warning");
  }
}

// ==================== Polling ====================

const REFRESH_MS = 30000;

export function startPolling() {
  setInterval(() => {
    if (document.hidden) return;
    if (!state.user || state.mustChangePassword) return;
    refreshCurrentView();
  }, REFRESH_MS);
}
