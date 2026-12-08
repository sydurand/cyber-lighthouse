/**
 * History: every collected article, filtered and paged by the API.
 *
 * The previous screen fetched up to 10 000 rows and filtered them in the
 * browser; this one asks the server for a page at a time.
 */

import {
  state, loadHistory, setHistoryPage, applyHistoryFilter, clearHistoryFilters,
  historyPages, historyActiveFilters, removeHistoryFilter, sourceOptions,
  filterByTag,
} from "../store.js";
import {
  SEVERITIES, severityMeta, timeAgo, formatDate, debounce,
  SeverityDot, EmptyState, Pagination,
} from "../ui.js";

const { computed, ref, watch } = Vue;

export const HistoryView = {
  name: "HistoryView",
  components: { SeverityDot, EmptyState, Pagination },
  setup() {
    const search = ref(state.history.search);
    const run = debounce((value) => applyHistoryFilter({ search: value }), 350);
    watch(search, (value) => run(value));
    watch(() => state.history.search, (value) => { if (value !== search.value) search.value = value; });

    const rows = computed(() => state.history.rows);
    const start = computed(() =>
      state.history.total === 0 ? 0 : (state.history.page - 1) * state.history.pageSize + 1);
    const end = computed(() =>
      Math.min(state.history.page * state.history.pageSize, state.history.total));

    const showSources = ref(false);
    const toggleSource = (source) => {
      const current = state.history.sources;
      applyHistoryFilter({
        sources: current.includes(source)
          ? current.filter((s) => s !== source)
          : [...current, source],
      });
    };

    const changePageSize = (event) => {
      state.history.pageSize = parseInt(event.target.value, 10);
      state.history.page = 1;
      loadHistory();
    };

    const isSafe = (link) => /^https?:\/\//i.test(link || "");

    return {
      state, rows, start, end, search, showSources, toggleSource, changePageSize,
      historyPages, historyActiveFilters, removeHistoryFilter, clearHistoryFilters,
      sourceOptions, setHistoryPage, applyHistoryFilter, loadHistory, filterByTag,
      SEVERITIES, severityMeta, timeAgo, formatDate, isSafe,
    };
  },
  template: `
    <div class="space-y-3">
      <div class="card">
        <div class="flex flex-wrap items-center gap-2 border-b border-slate-800 p-2.5">
          <div class="relative min-w-[13rem] flex-1">
            <i class="fas fa-magnifying-glass pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-xs text-slate-500"></i>
            <input v-model="search" type="search" class="field pl-8"
                   placeholder="Search title, content or analysis" aria-label="Search articles" />
          </div>

          <!-- Sources -->
          <div class="relative">
            <button class="chip" @click="showSources = !showSources">
              <i class="fas fa-tower-broadcast"></i>
              {{ state.history.sources.length ? state.history.sources.length + ' source(s)' : 'All sources' }}
              <i class="fas fa-chevron-down text-[9px]"></i>
            </button>
            <div v-if="showSources"
                 class="absolute left-0 z-20 mt-1 max-h-64 w-56 overflow-y-auto scroll-slim rounded-lg border border-slate-800 bg-slate-900 p-1 shadow-xl">
              <label v-for="source in sourceOptions" :key="source"
                     class="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-xs hover:bg-slate-800">
                <input type="checkbox" class="accent-amber-400" :checked="state.history.sources.includes(source)"
                       @change="toggleSource(source)" />
                <span class="truncate text-slate-300">{{ source }}</span>
              </label>
              <p v-if="!sourceOptions.length" class="p-2 text-xs text-slate-500">Loading sources…</p>
            </div>
          </div>

          <!-- Severity -->
          <select class="field w-auto" :value="state.history.severity"
                  @change="applyHistoryFilter({ severity: $event.target.value })"
                  aria-label="Filter by severity">
            <option value="">Any severity</option>
            <option v-for="s in SEVERITIES" :key="s" :value="s">{{ severityMeta(s).label }}</option>
          </select>

          <input type="date" class="field w-auto" :value="state.history.dateFrom"
                 @change="applyHistoryFilter({ dateFrom: $event.target.value })" aria-label="From date" />
          <input type="date" class="field w-auto" :value="state.history.dateTo"
                 @change="applyHistoryFilter({ dateTo: $event.target.value })" aria-label="To date" />

          <button v-if="historyActiveFilters.length" class="btn btn-sm btn-ghost"
                  @click="clearHistoryFilters">
            <i class="fas fa-xmark"></i> Clear
          </button>
        </div>

        <div v-if="historyActiveFilters.length" class="flex flex-wrap items-center gap-1.5 p-2.5">
          <span class="text-[11px] uppercase tracking-wide text-slate-500">Filters</span>
          <button v-for="filter in historyActiveFilters" :key="filter.key + filter.label"
                  class="chip chip-active" @click="removeHistoryFilter(filter)">
            {{ filter.label }} <i class="fas fa-xmark text-[9px]"></i>
          </button>
        </div>
      </div>

      <div v-if="state.history.loading && !rows.length" class="card p-4 space-y-2">
        <div v-for="i in 8" :key="i" class="h-10 animate-pulse rounded-lg bg-slate-800/60"></div>
      </div>

      <div v-else-if="!rows.length" class="card">
        <EmptyState icon="fa-inbox" title="No article matches"
                    hint="Try a broader period or remove a filter." />
      </div>

      <div v-else class="card overflow-hidden">
        <div class="overflow-x-auto scroll-slim">
          <table class="table">
            <thead>
              <tr>
                <th class="w-8"></th>
                <th>Article</th>
                <th class="hidden md:table-cell">Source</th>
                <th class="hidden lg:table-cell">Tags</th>
                <th class="hidden sm:table-cell">Date</th>
                <th class="w-20 text-right">Link</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="article in rows" :key="article.id">
                <td><SeverityDot :severity="article.severity" /></td>
                <td class="max-w-0">
                  <p class="truncate text-slate-200">{{ article.title }}</p>
                  <p class="truncate text-[11px] text-slate-500 md:hidden">
                    {{ article.source }} · {{ article.date }}
                  </p>
                </td>
                <td class="hidden md:table-cell">{{ article.source }}</td>
                <td class="hidden lg:table-cell">
                  <span v-for="tag in (article.tags || []).slice(0, 3)" :key="tag"
                        class="chip chip-static mr-1 mb-1" @click="filterByTag(tag)">{{ tag }}</span>
                </td>
                <td class="hidden whitespace-nowrap sm:table-cell" :title="formatDate(article.date)">
                  {{ timeAgo(article.date) }}
                </td>
                <td class="text-right">
                  <a v-if="isSafe(article.link)" :href="article.link" target="_blank"
                     rel="noopener noreferrer" class="btn btn-sm btn-ghost" title="Open the original">
                    <i class="fas fa-arrow-up-right-from-square"></i>
                  </a>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="flex flex-wrap items-center gap-3 border-t border-slate-800 px-3 py-2">
          <label class="flex items-center gap-2 text-xs text-slate-500">
            Per page
            <select class="field w-auto py-1" :value="state.history.pageSize" @change="changePageSize">
              <option :value="25">25</option>
              <option :value="50">50</option>
              <option :value="100">100</option>
            </select>
          </label>
          <Pagination :page="state.history.page" :pages="historyPages" :start="start" :end="end"
                      :total="state.history.total" unit="articles"
                      @update:page="setHistoryPage" />
        </div>
      </div>
    </div>`,
};
