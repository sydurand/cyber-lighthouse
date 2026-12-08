/**
 * Alerts: the daily working surface.
 *
 * One toolbar (search / severity / tag / period / export), a dense list and a
 * detail drawer. Filters and paging are server-side, so the badges describe the
 * whole matching set instead of whatever 20 rows happen to be loaded.
 */

import {
  state, loadAlerts, setAlertPage, applyAlertFilter, clearAlertFilters,
  hasAlertFilters, openAlert, closeAlert, reanalyzeAlert, exportAlerts, filterByTag,
} from "../store.js";
import {
  SEVERITIES, severityMeta, threatLevel, timeAgo, formatDate, debounce,
  SeverityBadge, SeverityDot, EmptyState, Pagination, Drawer,
} from "../ui.js";
import { renderAlertAnalysis } from "../markdown.js";

const { computed, ref, onMounted, onBeforeUnmount, watch, nextTick } = Vue;

/** Only http(s) may end up in an href: scraped links are untrusted input. */
const isSafeUrl = (link) => /^https?:\/\//i.test(link || "");

const PRESETS = [
  { label: "7d", days: 7 },
  { label: "30d", days: 30 },
  { label: "90d", days: 90 },
];

const AlertsToolbar = {
  name: "AlertsToolbar",
  components: { SeverityDot },
  setup() {
    const search = ref(state.filters.search);
    const runSearch = debounce((value) => applyAlertFilter({ search: value }), 350);
    watch(search, (value) => runSearch(value));
    watch(() => state.filters.search, (value) => { if (value !== search.value) search.value = value; });

    const showDates = ref(!!(state.filters.dateFrom || state.filters.dateTo));
    const exporting = computed(() => !!state.loading.export);

    const counts = computed(() => state.alerts.severityCounts);
    const shown = computed(() =>
      SEVERITIES.filter((s) => (counts.value[s] || 0) > 0 || state.filters.severity === s));

    const activePreset = computed(() => {
      const from = state.filters.dateFrom;
      if (!from) return null;
      const preset = PRESETS.find((p) => from === daysAgo(p.days));
      return preset ? preset.label : "custom";
    });

    function daysAgo(days) {
      const date = new Date();
      date.setDate(date.getDate() - days);
      return date.toISOString().split("T")[0];
    }

    const setPreset = (preset) => {
      if (activePreset.value === preset.label) {
        applyAlertFilter({ dateFrom: "", dateTo: "" });
      } else {
        applyAlertFilter({ dateFrom: daysAgo(preset.days), dateTo: "" });
      }
    };

    return {
      state, search, shown, showDates, exporting, activePreset, PRESETS,
      setPreset, applyAlertFilter, clearAlertFilters, hasAlertFilters,
      exportAlerts, severityMeta, daysAgo,
    };
  },
  template: `
    <div class="card">
      <div class="flex flex-wrap items-center gap-2 border-b border-slate-800 p-2.5">
        <div class="relative min-w-[13rem] flex-1">
          <i class="fas fa-magnifying-glass pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-xs text-slate-500"></i>
          <input v-model="search" type="search" class="field pl-8"
                 placeholder="Search title, analysis or content" aria-label="Search alerts" />
        </div>

        <div class="flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950/60 p-0.5">
          <button class="chip" :class="{'chip-active': !state.filters.severity}"
                  @click="applyAlertFilter({ severity: '' })">
            All <span class="text-slate-500">{{ state.alerts.total }}</span>
          </button>
          <button v-for="s in shown" :key="s" class="chip"
                  :class="{'chip-active': state.filters.severity === s}"
                  @click="applyAlertFilter({ severity: state.filters.severity === s ? '' : s })">
            <SeverityDot :severity="s" />{{ severityMeta(s).label }}
            <span class="text-slate-500">{{ state.alerts.severityCounts[s] || 0 }}</span>
          </button>
        </div>

        <div class="flex items-center gap-1">
          <button v-for="p in PRESETS" :key="p.label" class="chip"
                  :class="{'chip-active': activePreset === p.label}"
                  @click="setPreset(p)">{{ p.label }}</button>
          <button class="chip" :class="{'chip-active': showDates}" @click="showDates = !showDates"
                  title="Custom period"><i class="fas fa-calendar"></i></button>
        </div>

        <div class="relative ml-auto" @click.stop>
          <details class="group relative">
            <summary class="btn btn-sm list-none cursor-pointer">
              <i class="fas fa-download"></i> Export
            </summary>
            <div class="absolute right-0 z-20 mt-1 w-44 overflow-hidden rounded-lg border border-slate-800 bg-slate-900 shadow-xl">
              <button class="nav-item rounded-none" :disabled="exporting" @click="exportAlerts('markdown')">
                <i class="fab fa-markdown"></i> Markdown
              </button>
              <button class="nav-item rounded-none" :disabled="exporting" @click="exportAlerts('csv')">
                <i class="fas fa-file-csv"></i> CSV
              </button>
              <p class="px-3 py-2 text-[11px] text-slate-500 border-t border-slate-800">
                Uses the filters currently applied
              </p>
            </div>
          </details>
        </div>
      </div>

      <div v-if="showDates" class="flex flex-wrap items-end gap-2 border-b border-slate-800 p-2.5">
        <div>
          <label class="field-label" for="alert-from">From</label>
          <input id="alert-from" type="date" class="field" :value="state.filters.dateFrom"
                 @change="applyAlertFilter({ dateFrom: $event.target.value })" />
        </div>
        <div>
          <label class="field-label" for="alert-to">To</label>
          <input id="alert-to" type="date" class="field" :value="state.filters.dateTo"
                 @change="applyAlertFilter({ dateTo: $event.target.value })" />
        </div>
      </div>

      <div v-if="Object.keys(state.alerts.trendingTags).length || state.filters.tag"
           class="flex flex-wrap items-center gap-1.5 border-b border-slate-800 p-2.5">
        <span class="text-[11px] uppercase tracking-wide text-slate-500">Tags</span>
        <button v-if="state.filters.tag" class="chip chip-active"
                @click="applyAlertFilter({ tag: '' })">
          {{ state.filters.tag }} <i class="fas fa-xmark text-[10px]"></i>
        </button>
        <button v-for="(info, tag) in state.alerts.trendingTags" :key="tag"
                class="chip" :class="{'chip-active': state.filters.tag === tag}"
                @click="applyAlertFilter({ tag: state.filters.tag === tag ? '' : tag })">
          {{ tag }} <span class="text-slate-500">{{ info.count }}</span>
        </button>
      </div>

      <div v-if="hasAlertFilters" class="flex items-center gap-3 p-2.5 text-xs text-slate-500">
        <i class="fas fa-filter"></i>
        <span>Filtered view — {{ state.alerts.total }} matching alerts</span>
        <button class="btn btn-sm btn-ghost" @click="clearAlertFilters">
          <i class="fas fa-xmark"></i> Clear filters
        </button>
      </div>
    </div>`,
};

const AlertRow = {
  name: "AlertRow",
  components: { SeverityDot },
  props: {
    alert: { type: Object, required: true },
    selected: { type: Boolean, default: false },
  },
  emits: ["open"],
  setup(props) {
    return { severityMeta, timeAgo, formatDate };
  },
  template: `
    <button class="alert-row" :class="{'alert-row-selected': selected}"
            @click="$emit('open', alert.id)" type="button">
      <SeverityDot :severity="alert.severity" />
      <span class="min-w-0">
        <span class="alert-title block">{{ alert.title }}</span>
        <span class="alert-meta">
          <span class="text-slate-400">{{ alert.source }}</span>
          <span class="text-slate-600">·</span>
          <span>{{ formatDate(alert.date) }}</span>
          <span class="text-slate-600">·</span>
          <span>{{ timeAgo(alert.date) }}</span>
          <span v-if="alert.topic_sources && alert.topic_sources.length"
                class="badge border-amber-500/30 bg-amber-500/10 text-amber-300">
            <i class="fas fa-layer-group"></i>{{ alert.topic_sources.length + 1 }}
          </span>
          <span v-if="alert.analysis_pending"
                class="badge border-yellow-500/30 bg-yellow-500/10 text-yellow-300"
                title="The AI analysis has not run for this article yet">
            <i class="fas fa-hourglass-half"></i>awaiting analysis
          </span>
          <span v-for="tag in (alert.tags || []).slice(0, 2)" :key="tag"
                class="badge border-slate-700 bg-slate-800 text-slate-400">{{ tag }}</span>
        </span>
      </span>
      <i class="fas fa-chevron-right text-[10px] text-slate-600"></i>
    </button>`,
};

const AlertDetail = {
  name: "AlertDetail",
  components: { SeverityBadge, Drawer },
  setup() {
    const alert = computed(() => state.detail.alert);
    const busy = computed(() =>
      state.busy[`reanalyze-${state.detail.id}`] || state.detail.loading);
    const safeLink = computed(() => {
      const link = (alert.value && alert.value.link) || "";
      return isSafeUrl(link) ? link : "";
    });
    return {
      state, alert, busy, safeLink, isSafeUrl, closeAlert, reanalyzeAlert,
      renderAlertAnalysis, formatDate, timeAgo,
    };
  },
  template: `
    <Drawer :open="state.detail.open" :title="alert ? alert.title : 'Alert'" @close="closeAlert">
      <div v-if="state.detail.error" class="p-4 text-sm text-red-300">
        <i class="fas fa-triangle-exclamation mr-1"></i>{{ state.detail.error }}
      </div>

      <div v-else-if="alert" class="space-y-4 p-4">
        <div class="flex flex-wrap items-center gap-2">
          <SeverityBadge :severity="alert.severity" />
          <span class="badge border-slate-700 bg-slate-800 text-slate-300">
            <i class="fas fa-tower-broadcast"></i>{{ alert.source }}
          </span>
          <span class="text-xs text-slate-500">
            {{ formatDate(alert.date) }} · {{ timeAgo(alert.date) }}
          </span>
          <button class="btn btn-sm ml-auto" :disabled="busy" @click="reanalyzeAlert(alert)">
            <i class="fas" :class="busy ? 'fa-circle-notch fa-spin' : 'fa-wand-magic-sparkles'"></i>
            {{ busy ? 'Analyzing…' : 'Re-analyze' }}
          </button>
        </div>

        <div v-if="alert.tags && alert.tags.length" class="flex flex-wrap gap-1.5">
          <span v-for="tag in alert.tags" :key="tag"
                class="chip" :class="{'chip-active': tag === '#Trending'}">{{ tag }}</span>
        </div>

        <div class="card p-3">
          <p class="card-title mb-2">Analysis</p>
          <div v-if="alert.analysis_pending" class="pending-analysis">
            <i class="fas fa-hourglass-half"></i>
            <span>No AI analysis yet for this article. Use Re-analyze to run it now,
                  or wait for the next collector cycle.</span>
          </div>
          <div v-else class="markdown-content" v-html="renderAlertAnalysis(alert.analysis)"></div>
        </div>

        <div v-if="alert.topic_sources && alert.topic_sources.length" class="card p-3">
          <p class="card-title mb-2">
            <i class="fas fa-layer-group mr-1 text-amber-400"></i>
            Same topic · {{ alert.topic_sources.length }} other source(s)
          </p>
          <ul class="space-y-2">
            <li v-for="src in alert.topic_sources" :key="src.id || src.link" class="text-xs">
              <span class="text-slate-500">{{ src.source }} · {{ formatDate(src.date) }}</span>
              <a v-if="isSafeUrl(src.link)" :href="src.link" target="_blank"
                 rel="noopener noreferrer" class="block text-amber-400 hover:underline">
                {{ src.title }}
              </a>
              <span v-else class="block text-slate-400">{{ src.title }}</span>
            </li>
          </ul>
        </div>

        <div v-if="safeLink" class="card p-3">
          <p class="card-title mb-2">Original article</p>
          <a :href="safeLink" target="_blank" rel="noopener noreferrer"
             class="break-all text-xs text-amber-400 hover:underline">{{ alert.link }}</a>
        </div>
      </div>

      <div v-else class="p-6 text-sm text-slate-500">
        <i class="fas fa-circle-notch fa-spin mr-1"></i>Loading alert…
      </div>
    </Drawer>`,
};

export const AlertsView = {
  name: "AlertsView",
  components: { AlertsToolbar, AlertRow, AlertDetail, EmptyState, Pagination },
  setup() {
    const pages = computed(() => state.alerts.pages);
    const start = computed(() =>
      state.alerts.total === 0 ? 0 : (state.alerts.page - 1) * state.alerts.limit + 1);
    const end = computed(() =>
      Math.min(state.alerts.page * state.alerts.limit, state.alerts.total));

    const threat = computed(() =>
      threatLevel(state.alerts.severityCounts));

    const onKey = (event) => {
      if (event.target.matches("input, textarea, select")) return;
      const rows = state.alerts.rows;
      if (!rows.length) return;
      const current = rows.findIndex((a) => a.id === state.detail.id);
      if (event.key === "j" || event.key === "ArrowDown") {
        event.preventDefault();
        openAlert(rows[Math.min(current + 1, rows.length - 1)].id);
      } else if (event.key === "k" || event.key === "ArrowUp") {
        event.preventDefault();
        openAlert(rows[Math.max(current - 1, 0)].id);
      } else if (event.key === "Escape") {
        closeAlert();
      }
    };

    onMounted(() => document.addEventListener("keydown", onKey));
    onBeforeUnmount(() => document.removeEventListener("keydown", onKey));

    const changePage = (page) => setAlertPage(page);
    const changeLimit = (event) => {
      state.alerts.limit = parseInt(event.target.value, 10);
      state.alerts.page = 1;
      loadAlerts();
    };

    return {
      state, pages, start, end, threat, changePage, changeLimit, openAlert,
      loadAlerts, clearAlertFilters, severityMeta, SEVERITIES,
    };
  },
  template: `
    <div class="space-y-3">
      <AlertsToolbar />

      <div class="flex items-center gap-3 text-xs text-slate-500">
        <span class="inline-flex items-center gap-1.5">
          <i class="fas" :class="[threat.icon, threat.tone]"></i>
          Threat level <b :class="threat.tone">{{ threat.label }}</b>
        </span>
        <span v-if="state.alerts.total > state.alerts.rows.length">·</span>
        <span v-if="state.alerts.rows.length !== state.alerts.total">
          showing {{ state.alerts.rows.length }} of {{ state.alerts.total }}
        </span>
      </div>

      <div v-if="state.loading.alerts && !state.alerts.rows.length" class="card p-4 space-y-2">
        <div v-for="i in 6" :key="i" class="h-12 animate-pulse rounded-lg bg-slate-800/60"></div>
      </div>

      <div v-else-if="!state.alerts.rows.length" class="card">
        <EmptyState icon="fa-bell-slash" title="No alert matches these filters"
                    hint="Widen the period, clear the tag or pick another severity.">
          <button v-if="state.filters.search || state.filters.severity || state.filters.tag"
                  class="btn btn-sm mt-3" @click="clearAlertFilters">Clear filters</button>
        </EmptyState>
      </div>

      <div v-else class="card overflow-hidden">
        <div class="alert-list">
          <AlertRow v-for="alert in state.alerts.rows" :key="alert.id"
                    :alert="alert"
                    :selected="state.detail.id === alert.id"
                    @open="openAlert" />
        </div>

        <div class="flex flex-wrap items-center gap-3 border-t border-slate-800 px-3 py-2">
          <label class="flex items-center gap-2 text-xs text-slate-500">
            Per page
            <select class="field w-auto py-1" :value="state.alerts.limit" @change="changeLimit">
              <option :value="10">10</option>
              <option :value="25">25</option>
              <option :value="50">50</option>
              <option :value="100">100</option>
            </select>
          </label>
          <Pagination :page="state.alerts.page" :pages="pages" :start="start" :end="end"
                      :total="state.alerts.total" unit="alerts"
                      @update:page="changePage" />
        </div>
      </div>

      <AlertDetail />
    </div>`,
};
