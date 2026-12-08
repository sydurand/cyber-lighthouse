/**
 * Dashboard: volumes, severity mix, trending tags, pipeline health.
 * Charts are created on mount and destroyed on leave — the old code kept them
 * alive across tab switches and re-bound canvases that were no longer there.
 */

import {
  state, loadDashboard, isAdmin, triggerTask, filterBySeverity, filterByTag, go,
} from "../store.js";
import {
  SEVERITIES, severityMeta, threatLevel, timeAgo, formatUptime, formatDateTime,
  KpiCard, EmptyState, BACKGROUND_TASKS,
} from "../ui.js";

const { computed, onMounted, onBeforeUnmount, nextTick, watch } = Vue;

const CHART_GRID = "rgba(30, 41, 59, 0.9)";
const CHART_TICKS = "#94a3b8";

export const DashboardView = {
  name: "DashboardView",
  components: { KpiCard, EmptyState },
  setup() {
    const totals = computed(() => state.stats || {});
    const counts7d = computed(() => state.severity7d);
    const total7d = computed(() =>
      SEVERITIES.reduce((sum, s) => sum + (counts7d.value[s] || 0), 0));
    const threat = computed(() => threatLevel(counts7d.value));

    const barWidth = (severity) => {
      const max = Math.max(1, ...SEVERITIES.map((s) => counts7d.value[s] || 0));
      return `${Math.round(((counts7d.value[severity] || 0) / max) * 100)}%`;
    };

    const tagRows = computed(() => {
      const tags = (state.stats && state.stats.articles_by_source) ? state.stats.articles_by_source : {};
      return Object.entries(tags).sort((a, b) => b[1] - a[1]).slice(0, 8);
    });

    const trending = computed(() =>
      Object.entries(state.alerts.trendingTags || {}).slice(0, 10));

    const maxTag = computed(() =>
      Math.max(1, ...trending.value.map(([, info]) => info.count)));

    let charts = [];

    const destroyCharts = () => {
      charts.forEach((c) => c.destroy());
      charts = [];
    };

    const buildCharts = async () => {
      if (typeof window.Chart === "undefined") return;
      await nextTick();
      destroyCharts();
      const stats = state.stats;
      if (!stats) return;

      const Chart = window.Chart;
      Chart.defaults.color = CHART_TICKS;
      Chart.defaults.borderColor = CHART_GRID;
      Chart.defaults.font.size = 11;

      const sourceCanvas = document.getElementById("chartBySource");
      const bySource = stats.articles_by_source || {};
      if (sourceCanvas) {
        charts.push(new Chart(sourceCanvas, {
          type: "doughnut",
          data: {
            labels: Object.keys(bySource),
            datasets: [{
              data: Object.values(bySource),
              backgroundColor: ["#fbbf24", "#38bdf8", "#a78bfa", "#34d399", "#fb7185", "#f97316", "#22d3ee"],
              borderColor: "#0f172a",
              borderWidth: 2,
            }],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { position: "bottom", labels: { boxWidth: 10, padding: 12 } },
              tooltip: {
                callbacks: {
                  label: (ctx) => {
                    const total = ctx.dataset.data.reduce((a, b) => a + b, 0);
                    const pct = total ? ((ctx.parsed / total) * 100).toFixed(1) : "0.0";
                    return `${ctx.label}: ${ctx.parsed} (${pct}%)`;
                  },
                },
              },
            },
          },
        }));
      }

      const dateCanvas = document.getElementById("chartByDate");
      const byDate = stats.articles_by_date || {};
      if (dateCanvas) {
        const dates = Object.keys(byDate).sort().slice(-30);
        charts.push(new Chart(dateCanvas, {
          type: "bar",
          data: {
            labels: dates,
            datasets: [{
              label: "Articles",
              data: dates.map((d) => byDate[d]),
              backgroundColor: "#fbbf24",
              borderRadius: 3,
              maxBarThickness: 18,
            }],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            scales: {
              y: { beginAtZero: true, ticks: { precision: 0 } },
              x: { ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 10 } },
            },
            plugins: { legend: { display: false } },
          },
        }));
      }
    };

    onMounted(buildCharts);
    onBeforeUnmount(destroyCharts);
    watch(() => state.stats, buildCharts);

    return {
      state, isAdmin, totals, counts7d, total7d, threat, barWidth, tagRows,
      trending, maxTag, SEVERITIES, severityMeta, timeAgo, formatUptime,
      formatDateTime, filterBySeverity, filterByTag, triggerTask, go, loadDashboard,
      BACKGROUND_TASKS,
    };
  },
  template: `
    <div class="space-y-3">
      <div v-if="!state.stats" class="card p-4">
        <EmptyState icon="fa-chart-simple" title="Loading statistics…"
                    hint="Volumes, severity mix and pipeline health appear here." />
      </div>

      <template v-else>
        <div class="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <KpiCard label="Total articles" :value="totals.total_articles"
                   :hint="totals.sources_count + ' sources'" />
          <KpiCard label="Today" :value="totals.articles_today" tone="text-amber-300"
                   hint="published today" />
          <KpiCard label="Last 7 days" :value="total7d"
                   :hint="threat.label + ' · ' + (totals.unprocessed_articles || 0) + ' to synthesise'" />
          <KpiCard label="Processed" :value="totals.processed_articles" tone="text-emerald-300"
                   :hint="'cache hit ' + totals.cache_hit_rate + '%'" />
        </div>

        <div class="grid grid-cols-1 gap-3 lg:grid-cols-3">
          <!-- Severity mix -->
          <div class="card card-pad">
            <div class="mb-3 flex items-center justify-between">
              <p class="card-title">Severity · last 7 days</p>
              <span class="badge border-slate-700 bg-slate-800 text-slate-300">
                <i class="fas" :class="[threat.icon, threat.tone]"></i>{{ threat.label }}
              </span>
            </div>
            <div class="space-y-2.5">
              <button v-for="s in SEVERITIES" :key="s" type="button"
                      class="flex w-full items-center gap-3 text-left"
                      @click="filterBySeverity(s)"
                      :title="'Filter alerts on ' + severityMeta(s).label">
                <i class="fas w-4 text-center text-xs" :class="[severityMeta(s).icon, severityMeta(s).text]"></i>
                <span class="w-16 text-xs text-slate-300">{{ severityMeta(s).label }}</span>
                <span class="bar-track flex-1">
                  <span class="bar-fill block" :class="severityMeta(s).barClass"
                        :style="{ width: barWidth(s) }"></span>
                </span>
                <span class="w-8 text-right text-xs font-semibold" :class="severityMeta(s).text">
                  {{ counts7d[s] || 0 }}
                </span>
              </button>
            </div>
          </div>

          <!-- Trending tags -->
          <div class="card card-pad">
            <p class="card-title mb-3">Trending tags</p>
            <div v-if="!trending.length" class="py-6 text-center text-xs text-slate-500">
              No tag extracted yet
            </div>
            <div v-else class="space-y-2">
              <button v-for="[tag, info] in trending" :key="tag" type="button"
                      class="flex w-full items-center gap-3 text-left"
                      @click="filterByTag(tag)">
                <span class="w-28 truncate text-xs text-amber-400/90">{{ tag }}</span>
                <span class="bar-track flex-1">
                  <span class="bar-fill bar-accent block"
                        :style="{ width: Math.round((info.count / maxTag) * 100) + '%' }"></span>
                </span>
                <span class="w-6 text-right text-xs text-slate-400">{{ info.count }}</span>
              </button>
            </div>
          </div>

          <!-- Sources -->
          <div class="card card-pad">
            <p class="card-title mb-3">Top sources</p>
            <ul class="space-y-1.5 text-xs">
              <li v-for="[source, count] in tagRows" :key="source"
                  class="flex items-center justify-between border-b border-slate-800 pb-1.5 last:border-0">
                <span class="truncate text-slate-300">{{ source }}</span>
                <span class="text-slate-500">{{ count }}</span>
              </li>
            </ul>
          </div>
        </div>

        <div class="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <div class="card card-pad">
            <p class="card-title mb-2">Articles by source</p>
            <div class="h-64"><canvas id="chartBySource"></canvas></div>
          </div>
          <div class="card card-pad">
            <p class="card-title mb-2">Articles by date (last 30 days)</p>
            <div class="h-64"><canvas id="chartByDate"></canvas></div>
          </div>
        </div>

        <!-- Pipeline health, admin only: operators do not need it on the main screen -->
        <div v-if="isAdmin" class="grid grid-cols-1 gap-3 lg:grid-cols-3">
          <div class="card card-pad">
            <div class="mb-3 flex items-center justify-between">
              <p class="card-title">Background tasks</p>
              <button class="btn btn-sm btn-ghost" @click="go('admin-system')">
                Details <i class="fas fa-arrow-right text-[10px]"></i>
              </button>
            </div>
            <div v-if="!state.tasks" class="text-xs text-slate-500">Loading scheduler…</div>
            <div v-else class="space-y-3">
              <div v-for="task in BACKGROUND_TASKS"
                   :key="task.key" class="flex items-center justify-between gap-2 text-xs">
                <div>
                  <p class="text-slate-300">{{ task.label }}</p>
                  <p class="text-slate-500">
                    last {{ timeAgo(state.tasks[task.key] && state.tasks[task.key].last_run) }}
                  </p>
                </div>
                <span class="badge"
                      :class="{
                        'border-cyan-500/40 bg-cyan-500/10 text-cyan-300': state.tasks[task.key] && state.tasks[task.key].last_result === 'running',
                        'border-emerald-500/40 bg-emerald-500/10 text-emerald-300': state.tasks[task.key] && state.tasks[task.key].last_result === 'success',
                        'border-red-500/40 bg-red-500/10 text-red-300': state.tasks[task.key] && state.tasks[task.key].last_result === 'error',
                        'border-slate-700 bg-slate-800 text-slate-400': !state.tasks[task.key] || !['running','success','error'].includes(state.tasks[task.key].last_result)
                      }">
                  {{ (state.tasks[task.key] && state.tasks[task.key].last_result) || 'waiting' }}
                </span>
                <button v-if="task.runnable" class="btn btn-sm" :disabled="state.busy['task-' + task.key]"
                        @click="triggerTask(task.key)">
                  <i class="fas" :class="state.busy['task-' + task.key] ? 'fa-circle-notch fa-spin' : 'fa-play'"></i>
                </button>
                <span v-else class="btn-icon pointer-events-none opacity-40" :title="task.hint">
                  <i class="fas fa-clock"></i>
                </span>
              </div>
              <p v-if="state.stats && state.stats.pending_analysis_articles" class="text-[11px] text-yellow-300">
                <i class="fas fa-hourglass-half mr-1"></i>
                {{ state.stats.pending_analysis_articles }} article(s) awaiting analysis
              </p>
            </div>
          </div>

          <div class="card card-pad">
            <p class="card-title mb-3">System</p>
            <dl v-if="state.system" class="space-y-1.5 text-xs">
              <div class="flex justify-between"><dt class="text-slate-500">Status</dt>
                <dd class="text-emerald-300 capitalize">{{ state.system.status }}</dd></div>
              <div class="flex justify-between"><dt class="text-slate-500">Database</dt>
                <dd class="text-slate-300">{{ state.system.database_size_mb.toFixed(1) }} MB</dd></div>
              <div class="flex justify-between"><dt class="text-slate-500">Cache</dt>
                <dd class="text-slate-300">{{ state.system.cache.total_entries }} entries ·
                  {{ state.system.cache.disk_usage_mb.toFixed(1) }} MB</dd></div>
              <div class="flex justify-between"><dt class="text-slate-500">Uptime</dt>
                <dd class="text-slate-300">{{ formatUptime(state.system.uptime_seconds) }}</dd></div>
              <div class="flex justify-between"><dt class="text-slate-500">Last article</dt>
                <dd class="text-slate-300">{{ formatDateSafe(state.system.last_update) }}</dd></div>
            </dl>
            <p v-else class="text-xs text-slate-500">Loading system status…</p>
          </div>

          <div class="card card-pad">
            <p class="card-title mb-3">Latest alerts</p>
            <ul class="space-y-2">
              <li v-for="alert in state.dashAlerts" :key="alert.id" class="text-xs">
                <div class="flex items-start gap-2">
                  <span class="mt-1 h-1.5 w-1.5 shrink-0 rounded-full"
                        :class="severityMeta(alert.severity).dot"></span>
                  <span class="min-w-0">
                    <span class="block truncate text-slate-300">{{ alert.title }}</span>
                    <span class="text-slate-500">{{ alert.source }} · {{ timeAgo(alert.date) }}</span>
                  </span>
                </div>
              </li>
              <li v-if="!state.dashAlerts.length" class="text-xs text-slate-500">No alert loaded yet.</li>
            </ul>
            <button class="btn btn-sm mt-3 w-full" @click="go('alerts')">
              <i class="fas fa-bell"></i> Open triage
            </button>
          </div>
        </div>
      </template>
    </div>`,
  methods: {
    formatDateSafe(value) {
      return value ? String(value).slice(0, 10) : "—";
    },
  },
};
