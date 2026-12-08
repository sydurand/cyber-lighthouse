/**
 * App chrome: grouped side rail, contextual top bar, account menu.
 *
 * Replaces the old single row of 8 tabs + global Export + global Refresh button.
 */

import {
  state, go, isAdmin, doLogout, refreshCurrentView,
} from "../store.js";
import { timeAgo } from "../ui.js";

const { computed, ref, watch, onMounted, onBeforeUnmount } = Vue;

const PRIMARY = [
  { view: "alerts", label: "Alerts", icon: "fa-bell" },
  { view: "dashboard", label: "Dashboard", icon: "fa-gauge-high" },
  { view: "reports", label: "Reports", icon: "fa-file-lines" },
  { view: "history", label: "History", icon: "fa-archive" },
];

const ADMIN = [
  { view: "admin-feeds", label: "RSS sources", icon: "fa-rss" },
  { view: "admin-clustering", label: "Clustering", icon: "fa-object-group" },
  { view: "admin-users", label: "Users", icon: "fa-users" },
  { view: "admin-apikeys", label: "API keys", icon: "fa-key" },
  { view: "admin-system", label: "System & tasks", icon: "fa-server" },
];

const TITLES = {
  alerts: ["Alerts", "Triage what the feeds are reporting"],
  dashboard: ["Dashboard", "Volume, severity mix and pipeline health"],
  reports: ["Reports", "Daily synthesis archives"],
  history: ["History", "Every collected article"],
  profile: ["My profile", "Account details and password"],
  "admin-feeds": ["RSS sources", "Feeds polled by the collector"],
  "admin-clustering": ["Topic clustering", "Semantic grouping of articles"],
  "admin-users": ["Users", "Accounts and roles"],
  "admin-apikeys": ["API keys", "Machine access for scripts and integrations"],
  "admin-system": ["System & tasks", "Background jobs, database and cache"],
};

export const NavRail = {
  name: "NavRail",
  setup() {
    const adminOpen = ref(localStorage.getItem("clh.adminOpen") === "1");
    const toggleAdmin = () => {
      adminOpen.value = !adminOpen.value;
      localStorage.setItem("clh.adminOpen", adminOpen.value ? "1" : "0");
    };
    watch(adminOpen, (v) => localStorage.setItem("clh.adminOpen", v ? "1" : "0"));

    const alertBadge = computed(() => state.alerts.total || 0);
    const reportBadge = computed(() => state.reports.rows.length || 0);
    const taskProblem = computed(() => {
      const t = state.tasks;
      if (!t) return false;
      return ["realtime", "daily_summary"].some((k) => t[k] && t[k].last_result === "error");
    });

    return {
      state, go, isAdmin, PRIMARY, ADMIN, adminOpen, toggleAdmin,
      alertBadge, reportBadge, taskProblem,
    };
  },
  template: `
    <nav class="rail scroll-slim" :class="{'rail-drawer shadow-2xl': mobileDrawer}"
         aria-label="Main navigation">
      <div class="mb-3 flex items-center gap-2 px-1.5 pt-1">
        <img src="/static/logo.png" alt="" class="h-8 w-8 object-contain" />
        <div v-if="!state.railCollapsed || mobileDrawer" class="min-w-0">
          <p class="truncate text-sm font-semibold text-slate-100">CyberLighthouse</p>
          <p v-if="state.appVersion" class="truncate text-[11px] text-slate-500">v{{ state.appVersion }}</p>
        </div>
        <button v-if="mobileDrawer" class="btn-icon ml-auto" @click="$emit('close')" aria-label="Close menu">
          <i class="fas fa-xmark"></i>
        </button>
      </div>

      <button v-for="item in PRIMARY" :key="item.view"
              class="nav-item" :class="{'nav-item-active': state.view === item.view}"
              :title="item.label" @click="go(item.view)">
        <i class="fas" :class="item.icon"></i>
        <span v-if="!state.railCollapsed || mobileDrawer">{{ item.label }}</span>
        <span v-if="!state.railCollapsed && item.view === 'alerts' && alertBadge" class="nav-count">{{ alertBadge }}</span>
        <span v-if="!state.railCollapsed && item.view === 'reports' && reportBadge" class="nav-count">{{ reportBadge }}</span>
      </button>

      <template v-if="isAdmin">
        <div v-if="!state.railCollapsed || mobileDrawer" class="nav-group">
          <button class="flex w-full items-center gap-2 text-left hover:text-slate-300"
                  @click="toggleAdmin">
            <span>Administration</span>
            <i class="fas ml-auto text-[10px]" :class="adminOpen ? 'fa-chevron-up' : 'fa-chevron-down'"></i>
            <span v-if="taskProblem" class="h-1.5 w-1.5 rounded-full bg-red-500" title="A background task failed"></span>
          </button>
        </div>
        <template v-if="adminOpen || state.railCollapsed">
          <button v-for="item in ADMIN" :key="item.view"
                  class="nav-item" :class="{'nav-item-active': state.view === item.view}"
                  :title="item.label" @click="go(item.view)">
            <i class="fas" :class="item.icon"></i>
            <span v-if="!state.railCollapsed || mobileDrawer">{{ item.label }}</span>
            <span v-if="item.view === 'admin-system' && taskProblem"
                  class="ml-auto h-1.5 w-1.5 rounded-full bg-red-500"></span>
          </button>
        </template>
      </template>

      <div v-if="!state.railCollapsed || mobileDrawer" class="mt-auto pt-4 text-[11px] text-slate-600">
        <p><i class="fas fa-circle-info mr-1"></i>j / k to move, Enter to open</p>
      </div>
    </nav>`,
  props: { mobileDrawer: { type: Boolean, default: false } },
  emits: ["close"],
};

export const TopBar = {
  name: "TopBar",
  components: { NavRail },
  setup() {
    const title = computed(() => TITLES[state.view] || TITLES.alerts);
    const fresh = ref("");
    let timer = null;

    const tick = () => { fresh.value = state.lastUpdated ? `updated ${timeAgo(state.lastUpdated)}` : "not loaded yet"; };
    onMounted(() => {
      tick();
      timer = setInterval(tick, 15000);
    });
    onBeforeUnmount(() => clearInterval(timer));
    watch(() => state.lastUpdated, tick);

    const collapse = () => {
      state.railCollapsed = !state.railCollapsed;
      localStorage.setItem("clh.rail", state.railCollapsed ? "collapsed" : "expanded");
    };

    return { state, title, fresh, collapse, doLogout, refreshCurrentView, isAdmin };
  },
  directives: {
    clickOutside: {
      mounted(el, binding) {
        el._handler = (e) => { if (!el.contains(e.target)) binding.value(); };
        document.addEventListener("click", el._handler, true);
      },
      unmounted(el) { document.removeEventListener("click", el._handler, true); },
    },
  },
  template: `
    <header class="topbar">
      <button class="btn-icon lg:hidden" @click="state.mobileNav = true" aria-label="Open menu">
        <i class="fas fa-bars"></i>
      </button>
      <button class="btn-icon hidden lg:inline-flex" @click="collapse"
              :title="state.railCollapsed ? 'Expand menu' : 'Collapse menu'" aria-label="Toggle menu">
        <i class="fas fa-bars-staggered"></i>
      </button>

      <div class="min-w-0">
        <h1 class="page-title truncate">{{ title[0] }}</h1>
        <p class="page-sub truncate hidden sm:block">{{ title[1] }}</p>
      </div>

      <div class="ml-auto flex items-center gap-1.5">
        <span class="hidden items-center gap-1.5 text-[11px] text-slate-500 md:inline-flex">
          <i class="fas fa-clock"></i>{{ fresh }}
        </span>
        <button class="btn-icon" @click="refreshCurrentView" title="Refresh this view"
                aria-label="Refresh">
          <i class="fas fa-rotate" :class="{'fa-spin': state.loading.alerts || state.loading.dashboard}"></i>
        </button>

        <div class="relative" v-click-outside="() => state.userMenu = false">
          <button class="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 hover:border-slate-700"
                  @click="state.userMenu = !state.userMenu" aria-haspopup="menu">
            <span class="grid h-6 w-6 place-items-center rounded-full bg-amber-400 text-[11px] font-bold text-amber-950">
              {{ (state.user.display_name || state.user.username || '?').charAt(0).toUpperCase() }}
            </span>
            <span class="hidden max-w-[9rem] truncate text-xs text-slate-300 sm:inline">
              {{ state.user.display_name || state.user.username }}
            </span>
            <span v-if="isAdmin && state.user.id"
                  class="hidden rounded-full bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400 lg:inline">admin</span>
            <i class="fas fa-chevron-down text-[9px] text-slate-500"></i>
          </button>

          <div v-if="state.userMenu" @click="state.userMenu = false"
               class="absolute right-0 z-40 mt-1.5 w-44 overflow-hidden rounded-lg border border-slate-800 bg-slate-900 shadow-xl">
            <button class="nav-item rounded-none" @click="go('profile')">
              <i class="fas fa-user"></i> My profile
            </button>
            <button class="nav-item rounded-none text-red-300" @click="doLogout">
              <i class="fas fa-arrow-right-from-bracket"></i> Sign out
            </button>
          </div>
        </div>
      </div>
    </header>`,
  methods: {
    go(view) {
      this.state.userMenu = false;
      go(view);
    },
  },
};

/** Mobile drawer wrapper (the rail is reused, no duplicated menu markup). */
export const MobileNav = {
  name: "MobileNav",
  components: { NavRail },
  setup: () => ({ state, go }),
  template: `
    <transition name="fade">
      <div v-if="state.mobileNav" class="fixed inset-0 z-50 lg:hidden">
        <div class="absolute inset-0 bg-slate-950/70" @click="state.mobileNav = false"></div>
        <NavRail mobile-drawer @close="state.mobileNav = false" />
      </div>
    </transition>`,
};
