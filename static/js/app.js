/**
 * Vue 3 Application for Cyber-Lighthouse Dashboard
 * Enhanced with all UI improvements
 */

const { createApp, ref, computed, onMounted, watch, nextTick } = Vue;

const app = createApp({
  setup() {
    // State
    const currentTab = ref("alerts");
    const isLoading = ref(false);
    const alerts = ref([]);
    const reports = ref([]);
    const statistics = ref(null);
    const systemStatus = ref(null);
    const allArticles = ref([]);
    const appVersion = ref("");
    const searchQuery = ref("");
    const filterSources = ref([]);
    const filterTag = ref("");
    const filterSeverity = ref("");
    const alertsLimit = ref(20);
    const alertsPage = ref(1);
    const alertsTotalCount = ref(0);
    const trendingTags = ref({});
    const toastMessages = ref([]);

    // History pagination
    const historyPage = ref(1);
    const historyPageSize = ref(50);
    const historyDateFrom = ref("");
    const historyDateTo = ref("");
    const historyTotalCount = ref(0);

    // Source dropdown toggle
    const showSourceDropdown = ref(false);

    // Reports
    const expandedReports = ref(new Set());

    // Alerts collapse
    const expandedAlerts = ref(new Set());
    const collapseOldAlerts = ref(true);

    // Export dropdown
    const showExportMenu = ref(false);

    // Mobile menu
    const showMobileMenu = ref(false);

    // Background task status
    const taskStatus = ref(null);
    const taskTriggerLoading = ref(false);

    // Re-analysis loading state (Set of alert IDs currently being re-analyzed)
    const reanalyzingAlerts = ref(new Set());

    // Re-clustering state
    const reclusteringTopics = ref(false);
    const reclusterStats = ref(null);

    // Settings state
    const rssFeeds = ref([]);
    const showAddFeedForm = ref(false);
    const newFeed = ref({ name: "", url: "" });

    // Authentication state
    const currentUser = ref(null);
    const authChecked = ref(false);
    const mustChangePassword = ref(false);
    const showUserMenu = ref(false);
    const loginForm = ref({ username: "", password: "" });
    const loginError = ref("");
    const loginLoading = ref(false);
    const forcePwdForm = ref({ new_password: "", confirm: "" });

    // Profile state
    const profileForm = ref({ display_name: "", email: "" });
    const pwdForm = ref({ current_password: "", new_password: "", confirm: "" });
    const profileSaving = ref(false);

    // Admin: users
    const users = ref([]);
    const showAddUserForm = ref(false);
    const newUser = ref({ username: "", password: "", role: "user", email: "", display_name: "" });
    const generatedCreds = ref(null); // {username, password}
    const showCredsModal = ref(false);

    // Admin: API keys
    const apiKeys = ref([]);
    const envKeyEnabled = ref(false);
    const showAddKeyForm = ref(false);
    const newKey = ref({ name: "", role: "user", expires_in_days: "" });
    const createdKey = ref(null); // full secret, shown once
    const showKeyModal = ref(false);

    // Charts
    let chartBySource = null;
    let chartByDate = null;

    // Toast notification system
    const showToast = (message, type = "info", duration = 3000) => {
      const id = Date.now();
      toastMessages.value.push({ id, message, type });
      setTimeout(() => {
        toastMessages.value = toastMessages.value.filter(t => t.id !== id);
      }, duration);
    };

    // Severity colors
    const getSeverityColor = (severity) => {
      const colors = {
        critical: "red",
        high: "orange",
        medium: "yellow",
        low: "green"
      };
      return colors[severity] || "yellow";
    };

    const getSeverityIcon = (severity) => {
      const icons = {
        critical: "fa-radiation",
        high: "fa-exclamation-triangle",
        medium: "fa-exclamation-circle",
        low: "fa-info-circle"
      };
      return icons[severity] || "fa-info-circle";
    };

    // Computed
    const isAdmin = computed(() => currentUser.value && currentUser.value.role === "admin");

    const uniqueSources = computed(() => {
      const sources = new Set(allArticles.value.map((a) => a.source));
      return Array.from(sources).sort();
    });

    const filteredArticles = computed(() => {
      let filtered = allArticles.value;

      if (searchQuery.value) {
        const query = searchQuery.value.toLowerCase();
        filtered = filtered.filter(
          (a) =>
            a.title.toLowerCase().includes(query) ||
            a.content.toLowerCase().includes(query)
        );
      }

      if (filterSources.value.length > 0) {
        filtered = filtered.filter((a) => filterSources.value.includes(a.source));
      }

      if (filterTag.value) {
        filtered = filtered.filter((a) =>
          a.tags && a.tags.some(tag => tag.toLowerCase().includes(filterTag.value.toLowerCase()))
        );
      }

      if (historyDateFrom.value) {
        filtered = filtered.filter((a) => a.date && a.date >= historyDateFrom.value);
      }

      if (historyDateTo.value) {
        filtered = filtered.filter((a) => a.date && a.date <= historyDateTo.value);
      }

      return filtered;
    });

    const paginatedHistory = computed(() => {
      const start = (historyPage.value - 1) * historyPageSize.value;
      const end = start + historyPageSize.value;
      return filteredArticles.value.slice(start, end);
    });

    const totalHistoryPages = computed(() => {
      return Math.ceil(filteredArticles.value.length / historyPageSize.value);
    });

    const alertsCount = computed(() => alerts.value.length);
    const reportsCount = computed(() => reports.value.length);

    // Alerts pagination
    const alertsTotalPages = computed(() => Math.ceil(alertsTotalCount.value / alertsLimit.value) || 1);
    const alertsPageStart = computed(() => (alertsPage.value - 1) * alertsLimit.value + 1);
    const alertsPageEnd = computed(() => Math.min(alertsPage.value * alertsLimit.value, alertsTotalCount.value));

    const filteredAlerts = computed(() => {
      if (!filterSeverity.value) {
        return alerts.value;
      }
      return alerts.value.filter(alert => 
        alert.severity === filterSeverity.value
      );
    });

    const getSeverityCount = (severity) => {
      return alerts.value.filter(alert => alert.severity === severity).length;
    };

    const getSeverityPercentage = (severity) => {
      const count = alerts.value.filter(alert => alert.severity === severity).length;
      return alerts.value.length > 0 ? (count / alerts.value.length * 100) : 0;
    };

    const getSeverityCountLast7Days = (severity) => {
      const sevenDaysAgo = new Date();
      sevenDaysAgo.setDate(sevenDaysAgo.getDate() - 7);
      const cutoffDate = sevenDaysAgo.toISOString().split("T")[0]; // YYYY-MM-DD

      return alerts.value.filter(
        (alert) => alert.severity === severity && alert.date && alert.date >= cutoffDate
      ).length;
    };

    const getSeverityPercentageLast7Days = (severity) => {
      const sevenDaysAgo = new Date();
      sevenDaysAgo.setDate(sevenDaysAgo.getDate() - 7);
      const cutoffDate = sevenDaysAgo.toISOString().split("T")[0]; // YYYY-MM-DD

      const recentAlerts = alerts.value.filter(
        (alert) => alert.date && alert.date >= cutoffDate
      );
      const count = recentAlerts.filter((alert) => alert.severity === severity).length;
      return recentAlerts.length > 0 ? (count / recentAlerts.length * 100) : 0;
    };

    const getThreatLevel = () => {
      const critical = getSeverityCount('critical');
      const high = getSeverityCount('high');
      const total = alerts.value.length;
      
      if (total === 0) return 'None';
      if (critical > 5 || (critical / total > 0.3)) return 'Elevated';
      if (critical > 2 || high > 5) return 'High';
      if (critical > 0 || high > 2) return 'Moderate';
      return 'Low';
    };

    const getThreatLevelColor = () => {
      const level = getThreatLevel();
      const colors = {
        'Elevated': 'text-red-400',
        'High': 'text-orange-400',
        'Moderate': 'text-yellow-400',
        'Low': 'text-green-400',
        'None': 'text-slate-400'
      };
      return colors[level] || 'text-slate-400';
    };

    const getThreatLevelIcon = () => {
      const level = getThreatLevel();
      const icons = {
        'Elevated': 'fa-radiation',
        'High': 'fa-exclamation-triangle',
        'Moderate': 'fa-exclamation-circle',
        'Low': 'fa-shield-alt',
        'None': 'fa-check-circle'
      };
      return icons[level] || 'fa-question-circle';
    };

    const isAlertOld = (alertDate) => {
      if (!collapseOldAlerts.value) return false;
      const alertTime = new Date(alertDate).getTime();
      const now = Date.now();
      return (now - alertTime) > 24 * 60 * 60 * 1000; // 24 hours
    };

    const isReportExpanded = (index) => expandedReports.value.has(index);
    
    const toggleReportExpand = (index) => {
      const newSet = new Set(expandedReports.value);
      if (newSet.has(index)) {
        newSet.delete(index);
      } else {
        newSet.add(index);
      }
      expandedReports.value = newSet;
    };

    const isAlertExpanded = (index) => expandedAlerts.value.has(index);
    
    const toggleAlertExpand = (index) => {
      const newSet = new Set(expandedAlerts.value);
      if (newSet.has(index)) {
        newSet.delete(index);
      } else {
        newSet.add(index);
      }
      expandedAlerts.value = newSet;
    };

    // Deduplication function - removes exact duplicates, preserves topic clustering from backend
    const deduplicateAlerts = (alertsList) => {
      const seen = new Map(); // title_key -> alert
      const result = [];

      alertsList.forEach(alert => {
        // Always initialize sourceLinks with the article's own source
        alert.sourceLinks = [{ source: alert.source, link: alert.link }];

        // Add related sources from backend topic clustering
        if (alert.topic_sources && alert.topic_sources.length > 0) {
          alert.topic_sources.forEach(src => {
            if (!alert.sourceLinks.some(s => s.source === src.source)) {
              alert.sourceLinks.push({ source: src.source, link: src.link });
            }
          });
          alert.multiSource = alert.sourceLinks.length > 1;
        }

        // Use first 80 chars of title as dedup key
        const key = alert.title.substring(0, 80).toLowerCase().trim();

        if (!seen.has(key)) {
          // First occurrence - keep it
          seen.set(key, alert);
          result.push(alert);
        } else {
          // Duplicate title - merge sources if from different feed
          const existing = seen.get(key);
          if (existing.source !== alert.source) {
            // Add as additional source
            if (!existing.sourceLinks) {
              existing.sourceLinks = [{ source: existing.source, link: existing.link }];
            }
            if (!existing.sourceLinks.some(s => s.source === alert.source)) {
              existing.sourceLinks.push({ source: alert.source, link: alert.link });
              existing.multiSource = true;
            }
          }
        }
      });

      return result;
    };

    // Methods
    const refreshData = async (isAutoRefresh = false) => {
      isLoading.value = true;
      try {
        const offset = (alertsPage.value - 1) * alertsLimit.value;
        const [alertsData, reportsData, statsData, statusData, articlesData] =
          await Promise.all([
            apiClient.getAlerts(alertsLimit.value, offset),
            apiClient.getReports(),
            apiClient.getStatistics(),
            apiClient.getSystemStatus(),
            apiClient.searchArticles({
              limit: 10000,
              sources: filterSources.value.length > 0 ? filterSources.value : undefined,
              tag: filterTag.value || undefined,
              date_from: historyDateFrom.value || undefined,
              date_to: historyDateTo.value || undefined,
            }),
          ]);

        const rawAlerts = alertsData.alerts || [];
        alerts.value = deduplicateAlerts(rawAlerts);
        alertsTotalCount.value = alertsData.total_count || 0;

        trendingTags.value = alertsData.filter_stats?.trending_tags || {};

        reports.value = reportsData.reports || [];
        statistics.value = statsData;
        systemStatus.value = statusData;
        allArticles.value = articlesData.articles || [];
        historyTotalCount.value = articlesData.total_count || 0;

        updateCharts();

        if (!isAutoRefresh) {
          showToast("Data refreshed successfully", "success");
        }
      } catch (error) {
        console.error("Error refreshing data:", error);
        showToast("Error loading data. Please check server connection.", "error", 5000);
      } finally {
        isLoading.value = false;
      }
    };

    const fetchTaskStatus = async () => {
      try {
        taskStatus.value = await apiClient.getTaskStatus();
      } catch (error) {
        console.error("Error fetching task status:", error);
      }
    };

    const triggerTask = async (task) => {
      try {
        taskTriggerLoading.value = true;
        const result = await apiClient.triggerTask(task);
        showToast(result.message || `${task} triggered`, "success");

        // Poll task status every 2 seconds until it finishes
        const pollInterval = setInterval(async () => {
          const status = await apiClient.getTaskStatus();
          const taskStatus = status[task];
          if (!taskStatus || taskStatus.last_result !== "running") {
            clearInterval(pollInterval);
            // Refresh all data (reports, stats, alerts) after completion
            refreshData();
          }
        }, 2000);
      } catch (error) {
        console.error("Error triggering task:", error);
        showToast("Failed to trigger task", "error");
      } finally {
        taskTriggerLoading.value = false;
      }
    };

    const formatTimeAgo = (isoDate) => {
      if (!isoDate) return "Never";
      const now = new Date();
      const date = new Date(isoDate);
      const diff = Math.floor((now - date) / 1000);

      if (diff < 60) return "just now";
      if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
      if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
      return `${Math.floor(diff / 86400)}d ago`;
    };

    const formatUptime = (seconds) => {
      if (!seconds) return "Just started";
      const days = Math.floor(seconds / 86400);
      const hours = Math.floor((seconds % 86400) / 3600);
      const minutes = Math.floor((seconds % 3600) / 60);
      
      if (days > 0) return `${days}d ${hours}h`;
      if (hours > 0) return `${hours}h ${minutes}m`;
      return `${minutes}m`;
    };

    const changeAlertsPage = async (newPage) => {
      if (newPage < 1) return;
      const totalPages = Math.ceil(alertsTotalCount.value / alertsLimit.value) || 1;
      if (newPage > totalPages) return;

      alertsPage.value = newPage;
      await refreshData(false);

      // Scroll to top of alerts section
      const alertsSection = document.querySelector('[v-show*="alerts"]');
      if (alertsSection) {
        alertsSection.scrollIntoView({ behavior: 'smooth' });
      }
    };

    const changeHistoryPage = (page) => {
      historyPage.value = page;
    };

    const applyHistoryFilters = () => {
      historyPage.value = 1;
      refreshData();
    };

    const toggleAllSources = () => {
      if (filterSources.value.length > 0) {
        filterSources.value = [];
      } else {
        filterSources.value = [...uniqueSources.value];
      }
      applyHistoryFilters();
    };

    const removeSourceFilter = (source) => {
      filterSources.value = filterSources.value.filter((s) => s !== source);
      applyHistoryFilters();
    };

    const clearSourceFilters = () => {
      filterSources.value = [];
      applyHistoryFilters();
    };

    const exportAlerts = async (format) => {
      try {
        const result = await apiClient.exportAlerts(format, 1000);
        downloadFile(result.content, result.filename, format === "csv" ? "text/csv" : "text/markdown");
        showToast(`Alerts exported to ${format.toUpperCase()}`, "success");
        showExportMenu.value = false;
      } catch (error) {
        showToast("Error exporting alerts", "error");
      }
    };

    const exportReport = async (index, format) => {
      try {
        const result = await apiClient.exportReport(index, format);
        if (result.error) {
          showToast(result.error, "error");
          return;
        }
        downloadFile(result.content, result.filename, "text/markdown");
        showToast("Report exported", "success");
      } catch (error) {
        showToast("Error exporting report", "error");
      }
    };

    const reanalyzeAlert = async (alert) => {
      // Prevent duplicate requests
      if (reanalyzingAlerts.value.has(alert.id)) {
        showToast("Analysis already in progress", "warning");
        return;
      }

      try {
        reanalyzingAlerts.value.add(alert.id);
        showToast("Re-analyzing alert with AI...", "info");

        const result = await apiClient.reanalyzeAlert(alert.id);

        // Update the alert in the local state
        const index = alerts.value.findIndex(a => a.id === alert.id);
        if (index !== -1) {
          alerts.value[index] = {
            ...alerts.value[index],
            analysis: result.analysis,
            severity: result.severity,
            tags: result.tags,
          };
        }

        showToast("Analysis refreshed successfully", "success");
      } catch (error) {
        console.error("Re-analysis failed:", error);
        const errorMsg = error.response?.data?.detail || error.message || "Unknown error";
        showToast(`Re-analysis failed: ${errorMsg}`, "error", 5000);
      } finally {
        reanalyzingAlerts.value.delete(alert.id);
      }
    };

    const isReanalyzing = (alertId) => {
      return reanalyzingAlerts.value.has(alertId);
    };

    // ==================== Topic Re-clustering ====================

    const reclusterProgress = ref(null); // { active, phase, current, total, stats }
    let progressPollInterval = null;

    const startProgressPolling = () => {
      reclusterProgress.value = { active: true, phase: "starting", current: 0, total: 0 };

      progressPollInterval = setInterval(async () => {
        try {
          const progress = await apiClient.getReclusterProgress();
          reclusterProgress.value = progress;

          if (!progress.active && progress.phase === "done") {
            clearInterval(progressPollInterval);
            progressPollInterval = null;
          }
        } catch (e) {
          console.error("Failed to fetch progress:", e);
        }
      }, 500); // Poll every 500ms
    };

    const stopProgressPolling = () => {
      if (progressPollInterval) {
        clearInterval(progressPollInterval);
        progressPollInterval = null;
      }
    };

    const getProgressPercent = () => {
      if (!reclusterProgress.value) return 0;
      const { current, total } = reclusterProgress.value;
      return total > 0 ? Math.round((current / total) * 100) : 0;
    };

    const getProgressLabel = () => {
      const p = reclusterProgress.value;
      if (!p) return "";

      if (p.phase === "removing_topics") {
        return `Removing old topics... ${p.current}/${p.total}`;
      } else if (p.phase === "clustering") {
        return `Clustering articles... ${p.current}/${p.total}`;
      } else if (p.phase === "done") {
        return "Re-clustering complete!";
      }
      return "Starting...";
    };

    const reclusterTopics = async () => {
      if (reclusteringTopics.value) return;

      reclusteringTopics.value = true;
      reclusterStats.value = null;
      reclusterProgress.value = null;
      startProgressPolling();

      try {
        const result = await apiClient.reclusterTopics();
        reclusterStats.value = result.stats || {};
        showToast(
          `Re-clustering complete: ${result.stats.articles_clustered || 0} articles clustered, ${result.stats.new_topics_created || 0} new topics`,
          "success",
          8000
        );
        // Reload alerts to show updated topics
        await refreshData();
      } catch (error) {
        console.error("Re-clustering failed:", error);
        const errorMsg = error.response?.data?.detail || error.message || "Unknown error";
        showToast(`Re-clustering failed: ${errorMsg}`, "error", 5000);
      } finally {
        stopProgressPolling();
        reclusteringTopics.value = false;
      }
    };

    const downloadFile = (content, filename, mimeType) => {
      const blob = new Blob([content], { type: mimeType });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    };

    // ==================== RSS Feed Management ====================

    const loadFeeds = async () => {
      try {
        const result = await apiClient.getRssFeeds();
        rssFeeds.value = result.feeds || [];
      } catch (error) {
        console.error("Error loading feeds:", error);
      }
    };

    const addFeed = async () => {
      if (!newFeed.value.name || !newFeed.value.url) return;

      try {
        await apiClient.addRssFeed(newFeed.value);
        showToast(`Feed '${newFeed.value.name}' added`, "success");
        showAddFeedForm.value = false;
        newFeed.value = { name: "", url: "" };
        await loadFeeds();
      } catch (error) {
        showToast(`Failed to add feed: ${error.message}`, "error");
      }
    };

    const toggleFeed = async (index) => {
      const feed = rssFeeds.value[index];
      const newName = feed.enabled ? `${feed.name}_disabled` : feed.name.replace("_disabled", "");
      
      try {
        await apiClient.updateRssFeed(feed.name, {
          name: feed.name,
          url: feed.url,
          enabled: !feed.enabled
        });
        showToast(`Feed ${feed.enabled ? 'disabled' : 'enabled'}`, "info");
        await loadFeeds();
      } catch (error) {
        showToast(`Failed to update feed: ${error.message}`, "error");
      }
    };

    const editFeed = (index) => {
      const feed = rssFeeds.value[index];
      newFeed.value = { name: feed.name, url: feed.url };
      showAddFeedForm.value = true;
    };

    const deleteFeed = async (index) => {
      const feed = rssFeeds.value[index];
      if (!confirm(`Delete feed '${feed.name}'?`)) return;

      try {
        await apiClient.deleteRssFeed(feed.name);
        showToast(`Feed '${feed.name}' deleted`, "success");
        await loadFeeds();
      } catch (error) {
        showToast(`Failed to delete feed: ${error.message}`, "error");
      }
    };

    const filterByTag = (tag) => {
      filterTag.value = filterTag.value === tag ? "" : tag;
      historyPage.value = 1;
      if (currentTab.value !== "articles") {
        currentTab.value = "articles";
      }
      refreshData();
    };

    const filterBySeverity = (severity) => {
      filterSeverity.value = filterSeverity.value === severity ? "" : severity;
      if (currentTab.value !== "alerts") {
        currentTab.value = "alerts";
      }
    };

    const updateCharts = () => {
      if (chartBySource) chartBySource.destroy();
      if (chartByDate) chartByDate.destroy();

      if (!statistics.value) return;

      // Chart by Source
      const sourceCtx = document.getElementById("chartBySource");
      if (sourceCtx && statistics.value.articles_by_source) {
        const sources = Object.keys(statistics.value.articles_by_source);
        const counts = Object.values(statistics.value.articles_by_source);

        chartBySource = new Chart(sourceCtx, {
          type: "doughnut",
          data: {
            labels: sources,
            datasets: [{
              data: counts,
              backgroundColor: ["#FF6384", "#36A2EB", "#FFCE56", "#4BC0C0", "#9966FF", "#FF9F40"],
              borderColor: "#fff",
              borderWidth: 2,
            }],
          },
          options: {
            responsive: true,
            maintainAspectRatio: true,
            plugins: {
              legend: { position: "bottom" },
              tooltip: {
                callbacks: {
                  label: function(context) {
                    const label = context.label || '';
                    const value = context.parsed || 0;
                    const total = context.dataset.data.reduce((a, b) => a + b, 0);
                    const percentage = ((value / total) * 100).toFixed(1);
                    return `${label}: ${value} (${percentage}%)`;
                  }
                }
              }
            },
          },
        });
      }

      // Chart by Date
      const dateCtx = document.getElementById("chartByDate");
      if (dateCtx && statistics.value.articles_by_date) {
        const dates = Object.keys(statistics.value.articles_by_date).sort();
        const counts = dates.map((d) => statistics.value.articles_by_date[d]);

        chartByDate = new Chart(dateCtx, {
          type: "bar",
          data: {
            labels: dates,
            datasets: [{
              label: "Articles",
              data: counts,
              backgroundColor: "#36A2EB",
              borderColor: "#2196F3",
              borderWidth: 1,
            }],
          },
          options: {
            responsive: true,
            maintainAspectRatio: true,
            scales: {
              y: { beginAtZero: true, ticks: { stepSize: 1 } },
            },
            plugins: {
              legend: { display: false },
              tooltip: {
                callbacks: {
                  title: function(items) {
                    return `Date: ${items[0].label}`;
                  },
                  label: function(context) {
                    return `${context.parsed.y} articles`;
                  }
                }
              }
            },
          },
        });
      }
    };

    // ==================== Authentication & user management ====================

    const enterDashboard = () => {
      currentTab.value = "alerts";
      refreshData();
      fetchTaskStatus();
      loadFeeds();
      apiClient.getVersion().then((data) => {
        appVersion.value = data.version || "";
      }).catch(() => {});
      if (isAdmin.value) {
        loadUsers();
        loadApiKeys();
      }
    };

    const goLoginScreen = () => {
      currentUser.value = null;
      mustChangePassword.value = false;
      showUserMenu.value = false;
      loginForm.value = { username: "", password: "" };
    };

    const checkAuth = async () => {
      try {
        const data = await apiClient.getMe();
        if (data.type === "session") {
          currentUser.value = data.user;
          mustChangePassword.value = !!data.must_change_password;
          profileForm.value = {
            display_name: data.user.display_name || "",
            email: data.user.email || "",
          };
        } else {
          // Machine access (X-API-Key via URL/localStorage): no user profile
          currentUser.value = { id: null, username: data.name || "API key",
                                display_name: data.name || "API key", role: data.role };
        }
      } catch (e) {
        currentUser.value = null;
      } finally {
        authChecked.value = true;
      }
      if (currentUser.value && !mustChangePassword.value) {
        enterDashboard();
      }
    };

    const doLogin = async () => {
      loginError.value = "";
      loginLoading.value = true;
      try {
        const data = await apiClient.login(loginForm.value.username, loginForm.value.password);
        currentUser.value = data.user;
        mustChangePassword.value = !!data.must_change_password;
        if (mustChangePassword.value) {
          forcePwdForm.value = { new_password: "", confirm: "" };
        } else {
          loginForm.value = { username: "", password: "" };
          enterDashboard();
        }
      } catch (e) {
        loginError.value = e.message || "Login failed";
      } finally {
        loginLoading.value = false;
      }
    };

    // Forced change right after login: current password is the one just typed
    const doForcePasswordChange = async () => {
      loginError.value = "";
      if (forcePwdForm.value.new_password !== forcePwdForm.value.confirm) {
        loginError.value = "Passwords do not match";
        return;
      }
      loginLoading.value = true;
      try {
        const data = await apiClient.changePassword(
          loginForm.value.password, forcePwdForm.value.new_password
        );
        currentUser.value = data.user;
        mustChangePassword.value = false;
        loginForm.value = { username: "", password: "" };
        forcePwdForm.value = { new_password: "", confirm: "" };
        profileForm.value = {
          display_name: (data.user && data.user.display_name) || "",
          email: (data.user && data.user.email) || "",
        };
        showToast("Password changed — welcome!", "success");
        enterDashboard();
      } catch (e) {
        loginError.value = e.message || "Password change failed";
      } finally {
        loginLoading.value = false;
      }
    };

    const doLogout = async () => {
      try { await apiClient.logout(); } catch (e) { /* already invalid */ }
      goLoginScreen();
      showToast("Logged out", "info");
    };

    const saveProfile = async () => {
      profileSaving.value = true;
      try {
        const data = await apiClient.updateProfile({
          display_name: profileForm.value.display_name,
          email: profileForm.value.email,
        });
        currentUser.value = data.user;
        showToast("Profile updated", "success");
      } catch (e) {
        showToast(e.message, "error");
      } finally {
        profileSaving.value = false;
      }
    };

    const doChangePassword = async () => {
      if (pwdForm.value.new_password !== pwdForm.value.confirm) {
        showToast("New passwords do not match", "error");
        return;
      }
      profileSaving.value = true;
      try {
        const data = await apiClient.changePassword(
          pwdForm.value.current_password, pwdForm.value.new_password
        );
        currentUser.value = data.user;
        pwdForm.value = { current_password: "", new_password: "", confirm: "" };
        showToast("Password changed — other sessions were revoked", "success");
      } catch (e) {
        showToast(e.message, "error");
      } finally {
        profileSaving.value = false;
      }
    };

    // ----- Admin: users -----

    const loadUsers = async () => {
      try {
        const data = await apiClient.listUsers();
        users.value = data.users || [];
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const createUser = async () => {
      try {
        const payload = { username: newUser.value.username, role: newUser.value.role };
        if (newUser.value.password) payload.password = newUser.value.password;
        if (newUser.value.email) payload.email = newUser.value.email;
        if (newUser.value.display_name) payload.display_name = newUser.value.display_name;
        const data = await apiClient.createUser(payload);
        if (data.password) {
          generatedCreds.value = { username: payload.username, password: data.password };
          showCredsModal.value = true;
        }
        showToast(`User '${payload.username}' created`, "success");
        newUser.value = { username: "", password: "", role: "user", email: "", display_name: "" };
        showAddUserForm.value = false;
        loadUsers();
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const toggleUserActive = async (u) => {
      try {
        await apiClient.updateUser(u.id, { is_active: !u.is_active });
        loadUsers();
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const changeUserRole = async (u, role) => {
      try {
        await apiClient.updateUser(u.id, { role });
        showToast(`Role updated for '${u.username}'`, "success");
      } catch (e) {
        showToast(e.message, "error");
      }
      loadUsers();
    };

    const resetUserPassword = async (u) => {
      if (!confirm(`Reset password for '${u.username}'? Their sessions will be revoked.`)) return;
      try {
        const data = await apiClient.resetUserPassword(u.id);
        generatedCreds.value = { username: u.username, password: data.password };
        showCredsModal.value = true;
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const removeUser = async (u) => {
      if (!confirm(`Delete user '${u.username}'? This cannot be undone.`)) return;
      try {
        await apiClient.deleteUser(u.id);
        showToast("User deleted", "success");
        loadUsers();
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    // ----- Admin: API keys -----

    const loadApiKeys = async () => {
      try {
        const data = await apiClient.listApiKeys();
        apiKeys.value = data.api_keys || [];
        envKeyEnabled.value = !!data.env_key_enabled;
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const createApiKey = async () => {
      try {
        const payload = { name: newKey.value.name, role: newKey.value.role };
        if (newKey.value.expires_in_days) payload.expires_in_days = parseInt(newKey.value.expires_in_days, 10);
        const data = await apiClient.createApiKey(payload);
        createdKey.value = data.key;
        showKeyModal.value = true;
        newKey.value = { name: "", role: "user", expires_in_days: "" };
        showAddKeyForm.value = false;
        loadApiKeys();
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const toggleApiKey = async (k) => {
      try {
        await apiClient.updateApiKey(k.id, { is_active: !k.is_active });
        loadApiKeys();
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const removeApiKey = async (k) => {
      if (!confirm(`Revoke API key '${k.name}'? Integrations using it stop immediately.`)) return;
      try {
        await apiClient.deleteApiKey(k.id);
        showToast("API key revoked", "success");
        loadApiKeys();
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    const copyText = async (text) => {
      try {
        await navigator.clipboard.writeText(text);
        showToast("Copied to clipboard", "success");
      } catch (e) {
        showToast("Copy failed — select the text manually", "warning");
      }
    };

    const autoRefresh = () => {
      setInterval(() => {
        if (document.hidden) return;
        if (!currentUser.value || mustChangePassword.value) return; // logged out / forced change
        refreshData(true);
      }, 30000);
    };

    // Markdown renderer
    const renderMarkdown = (content) => {
      if (!content) return "";

      if (typeof window.markdownit === 'function') {
        try {
          const md = window.markdownit({
            html: false,   // SECURITY: never render raw HTML from AI/scraped content (stored XSS via prompt injection)
            linkify: true,
            breaks: true,
            // Only allow safe URL schemes inside markdown links
            validateLink: (url) => /^(https?:|mailto:)/i.test((url || "").trim()),
          });
          return md.render(content);
        } catch (e) {
          console.error('Error rendering markdown:', e);
        }
      }

      let html = escapeHtml(content);
      html = html.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
      html = html.replace(/\*(.*?)\*/g, '<em>$1</em>');
      html = html.replace(/^### (.*?)$/gm, '<h3>$1</h3>');
      html = html.replace(/^## (.*?)$/gm, '<h2>$1</h2>');
      html = html.replace(/^# (.*?)$/gm, '<h1>$1</h1>');
      html = html.replace(/\n/g, '<br>');

      return html;
    };

    const renderReport = (content) => {
      if (!content) return "";

      // Try markdown-it first — it handles lists, nesting, and all markdown properly
      if (typeof window.markdownit === 'function') {
        try {
          const md = window.markdownit({
            html: false,   // SECURITY: never render raw HTML from AI/scraped content (stored XSS via prompt injection)
            linkify: true,
            breaks: true,
            // Only allow safe URL schemes inside markdown links
            validateLink: (url) => /^(https?:|mailto:)/i.test((url || "").trim()),
          });
          return md.render(content);
        } catch (e) {
          console.error('Error rendering report with markdown-it:', e);
        }
      }

      // Fallback: basic manual rendering
      let html = content
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');

      // Headers
      html = html.replace(/^# (.*$)/gm, '<h1>$1</h1>');
      html = html.replace(/^## (.*$)/gm, '<h2>$1</h2>');
      html = html.replace(/^### (.*$)/gm, '<h3>$1</h3>');
      html = html.replace(/^#### (.*$)/gm, '<h4>$1</h4>');

      // Bold and italic
      html = html.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
      html = html.replace(/\*(.*?)\*/g, '<em>$1</em>');

      // Inline code
      html = html.replace(/`([^`]+)`/g, '<code>$1</code>');

      // Horizontal rules
      html = html.replace(/^---$/gm, '<hr>');
      html = html.replace(/^\*\*\*$/gm, '<hr>');

      // Process lists using markdown-it compatible nesting
      const lines = html.split('\n');
      const result = [];
      let listStack = []; // tracks current indent depth
      let inList = false;

      const closeAllLists = () => {
        while (listStack.length > 0) {
          result.push('</ul>');
          listStack.pop();
        }
        inList = false;
      };

      const getIndentLevel = (line) => {
        const match = line.match(/^(\s*)- /);
        if (!match) return -1;
        // Each 2 spaces = 1 level
        return Math.floor(match[1].length / 2);
      };

      for (const line of lines) {
        if (!line.trim()) {
          // Empty line — close lists
          if (inList) closeAllLists();
          result.push('');
          continue;
        }

        // Skip already-converted HTML headers
        if (line.match(/^<(h[1-6])/)) {
          closeAllLists();
          result.push(line);
          continue;
        }

        const level = getIndentLevel(line);

        if (level >= 0) {
          // It's a list item
          const content = line.replace(/^\s*- /, '');

          if (!inList) {
            // Start first list
            result.push('<ul>');
            listStack.push(0);
            inList = true;
          }

          if (level > listStack[listStack.length - 1]) {
            // Deeper nesting — open new sub-list
            result.push('<ul>');
            listStack.push(level);
          } else {
            // Same level or shallower — close lists until we match
            while (listStack.length > 0 && level < listStack[listStack.length - 1]) {
              result.push('</ul>');
              listStack.pop();
            }
          }

          result.push(`<li>${content}</li>`);
        } else {
          // Not a list item
          closeAllLists();
          result.push(`<p>${line}</p>`);
        }
      }

      closeAllLists();
      return result.join('\n');
    };

    const renderAlertAnalysis = (content) => {
      if (!content) return "";

      // Detect pending analysis messages and render with special styling
      if (content.includes('⏳ Analysis')) {
        let html = escapeHtml(content);
        
        // Style the pending message with amber/yellow indicator
        html = html.replace(
          /⏳ (Analysis pending|Analysis delayed|Rate limited)/g,
          '<div class="flex items-center gap-2 mb-3 p-3 bg-amber-500/10 border border-amber-500/30 rounded-lg">' +
          '<i class="fas fa-hourglass-half text-amber-400 animate-pulse"></i>' +
          '<span class="text-amber-300 font-semibold">$1</span>' +
          '</div>'
        );
        
        // Style the rest of the content
        html = html.replace(/\*\*Title\*\*: (.+)/g, '<div class="ml-2"><p class="text-slate-300 text-sm"><strong class="text-slate-400">Title:</strong> $1</p>');
        html = html.replace(/\*\*Content preview\*\*: (.+)/g, '<p class="text-slate-400 text-xs mt-2 line-clamp-3">$1</p></div>');
        
        return html;
      }

      // Check if content has ALERT/IMPACT/TAGS format
      const hasStructuredFormat = content.includes('🚨') && content.includes('💥');

      if (hasStructuredFormat) {
        // Parse alert format: 🚨 ALERT, 💥 IMPACT, 🏷️ TAGS
        let html = escapeHtml(content);

        // Format ALERT section
        html = html.replace(/🚨\s*\*\*ALERT\*\*:\s*/g, '<div class="mb-3"><div class="flex items-start gap-2 mb-1"><span class="text-red-400 font-bold text-xs uppercase tracking-wide flex-shrink-0">🚨 Alert</span></div><p class="text-slate-200 leading-relaxed">');

        // Format IMPACT section
        html = html.replace(/\n💥\s*\*\*IMPACT\*\*:\s*/g, '</p></div><div class="mb-3 pt-3 border-t border-slate-700/50"><div class="flex items-start gap-2 mb-1"><span class="text-orange-400 font-bold text-xs uppercase tracking-wide flex-shrink-0">💥 Impact</span></div><p class="text-slate-300 leading-relaxed">');

        // Remove TAGS section entirely (tags are shown in header)
        html = html.replace(/\n🏷️\s*\*\*TAGS\*\*:\s*.+$/gm, '');

        // Close any unclosed div tags
        html = html.replace(/<\/p><\/div>$/g, '</p></div>');
        html = html.replace(/<\/p>$/, '</p>');

        return html;
      }

      // Fall back to regular markdown rendering
      return renderMarkdown(content);
    };

    const escapeHtml = (text) => {
      const div = document.createElement('div');
      div.textContent = text;
      return div.innerHTML;
    };

    // Watchers
    watch(filterTag, () => {
      historyPage.value = 1;
    });

    watch(filterSeverity, () => {
      // Reset to first page when filter changes
      alertsPage.value = 1;
    });

    // Lifecycle
    onMounted(() => {
      // Authentication first: the dashboard loads only for a logged-in user
      checkAuth();
      autoRefresh();

      // Global auth events raised by the API client
      window.addEventListener("clh:unauthorized", () => {
        if (currentUser.value) {
          goLoginScreen();
          showToast("Session expired — please sign in", "warning");
        }
      });
      window.addEventListener("clh:must-change-password", () => {
        mustChangePassword.value = true;
      });

      // Close user menu when clicking outside
      document.addEventListener("click", (e) => {
        if (!e.target.closest(".user-menu-container")) {
          showUserMenu.value = false;
        }
      });

      // Poll task status every 60s (only while authenticated)
      setInterval(() => {
        if (currentUser.value && !mustChangePassword.value) fetchTaskStatus();
      }, 60000);

      // Close source dropdown when clicking outside
      document.addEventListener("click", (e) => {
        if (!e.target.closest(".source-dropdown-container")) {
          showSourceDropdown.value = false;
        }
      });
    });

    return {
      currentTab,
      isLoading,
      alerts,
      reports,
      statistics,
      systemStatus,
      allArticles,
      appVersion,
      searchQuery,
      filterSources,
      filterTag,
      filterSeverity,
      alertsPage,
      alertsTotalCount,
      alertsTotalPages,
      alertsPageStart,
      alertsPageEnd,
      trendingTags,
      toastMessages,
      historyPage,
      historyPageSize,
      historyDateFrom,
      historyDateTo,
      historyTotalCount,
      expandedReports,
      expandedAlerts,
      collapseOldAlerts,
      showExportMenu,
      showMobileMenu,
      taskStatus,
      taskTriggerLoading,
      uniqueSources,
      filteredArticles,
      paginatedHistory,
      totalHistoryPages,
      alertsCount,
      reportsCount,
      filteredAlerts,
      refreshData,
      fetchTaskStatus,
      triggerTask,
      formatTimeAgo,
      changeAlertsPage,
      changeHistoryPage,
      applyHistoryFilters,
      toggleAllSources,
      removeSourceFilter,
      clearSourceFilters,
      showSourceDropdown,
      exportAlerts,
      exportReport,
      reanalyzeAlert,
      isReanalyzing,
      reanalyzingAlerts,
      reclusterTopics,
      reclusteringTopics,
      reclusterStats,
      reclusterProgress,
      getProgressPercent,
      getProgressLabel,
      rssFeeds,
      showAddFeedForm,
      newFeed,
      loadFeeds,
      addFeed,
      toggleFeed,
      editFeed,
      deleteFeed,
      filterByTag,
      filterBySeverity,
      updateCharts,
      renderMarkdown,
      renderReport,
      renderAlertAnalysis,
      formatUptime,
      getSeverityColor,
      getSeverityIcon,
      getSeverityCount,
      getSeverityPercentage,
      getSeverityCountLast7Days,
      getSeverityPercentageLast7Days,
      getThreatLevel,
      getThreatLevelColor,
      getThreatLevelIcon,
      isAlertOld,
      isReportExpanded,
      toggleReportExpand,
      isAlertExpanded,
      toggleAlertExpand,
      showToast,
      // Authentication & user management
      currentUser,
      authChecked,
      mustChangePassword,
      showUserMenu,
      loginForm,
      loginError,
      loginLoading,
      forcePwdForm,
      isAdmin,
      doLogin,
      doForcePasswordChange,
      doLogout,
      // Profile
      profileForm,
      pwdForm,
      profileSaving,
      saveProfile,
      doChangePassword,
      // Admin: users
      users,
      showAddUserForm,
      newUser,
      generatedCreds,
      showCredsModal,
      loadUsers,
      createUser,
      toggleUserActive,
      changeUserRole,
      resetUserPassword,
      removeUser,
      // Admin: API keys
      apiKeys,
      envKeyEnabled,
      showAddKeyForm,
      newKey,
      createdKey,
      showKeyModal,
      loadApiKeys,
      createApiKey,
      toggleApiKey,
      removeApiKey,
      copyText,
    };
  },
});

// Mount app
app.mount("#app");
