/**
 * Shared UI primitives, formatting helpers and directives.
 *
 * Severity classes are written out in full on purpose: the Tailwind Play CDN
 * scans the DOM at runtime, and building class names by string concatenation
 * ("bg-" + color + "-500/20") makes the styling depend on a JIT guess.
 */

const { computed, ref } = Vue;

export const SEVERITIES = ["critical", "high", "medium", "low"];

/**
 * Background jobs reported by GET /api/tasks.
 * runnable=false means the trigger endpoint does not accept it: the recovery
 * loop is scheduled on its own (every 30 minutes), it is not manually callable.
 */
export const BACKGROUND_TASKS = [
  { key: "realtime", label: "Real-time monitoring", icon: "fa-satellite-dish", runnable: true },
  { key: "daily_summary", label: "Daily summary", icon: "fa-file-lines", runnable: true },
  {
    key: "reanalysis",
    label: "Failed-analysis recovery",
    icon: "fa-rotate",
    runnable: false,
    hint: "Re-queues articles whose AI analysis failed. Runs every 30 minutes.",
  },
];

export const SEVERITY = {
  critical: {
    label: "Critical",
    icon: "fa-radiation",
    dot: "bg-red-500",
    text: "text-red-400",
    badge: "border-red-500/40 bg-red-500/10 text-red-300",
    bar: "bg-red-500",
    barClass: "bar-critical",
    soft: "bg-red-500/10",
  },
  high: {
    label: "High",
    icon: "fa-triangle-exclamation",
    dot: "bg-orange-500",
    text: "text-orange-400",
    badge: "border-orange-500/40 bg-orange-500/10 text-orange-300",
    bar: "bg-orange-500",
    barClass: "bar-high",
    soft: "bg-orange-500/10",
  },
  medium: {
    label: "Medium",
    icon: "fa-circle-exclamation",
    dot: "bg-yellow-400",
    text: "text-yellow-400",
    badge: "border-yellow-500/40 bg-yellow-500/10 text-yellow-300",
    bar: "bg-yellow-400",
    barClass: "bar-medium",
    soft: "bg-yellow-500/10",
  },
  low: {
    label: "Low",
    icon: "fa-circle-info",
    dot: "bg-emerald-500",
    text: "text-emerald-400",
    badge: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
    bar: "bg-emerald-500",
    barClass: "bar-low",
    soft: "bg-emerald-500/10",
  },
};

export const severityMeta = (severity) =>
  SEVERITY[String(severity || "").toLowerCase()] || {
    label: severity || "Unknown",
    icon: "fa-circle-question",
    dot: "bg-slate-500",
    text: "text-slate-400",
    badge: "border-slate-600 bg-slate-500/10 text-slate-300",
    bar: "bg-slate-500",
    barClass: "bar-accent",
    soft: "bg-slate-500/10",
  };

/** Overall posture, from severity counts. */
export function threatLevel(counts) {
  const total = SEVERITIES.reduce((sum, s) => sum + (counts[s] || 0), 0);
  const critical = counts.critical || 0;
  const high = counts.high || 0;
  if (total === 0) return { label: "Standby", tone: "text-slate-400", icon: "fa-satellite-dish" };
  const ratio = (critical * 3 + high) / total;
  if (ratio >= 1.2) return { label: "Severe", tone: "text-red-400", icon: "fa-radiation" };
  if (ratio >= 0.7) return { label: "Elevated", tone: "text-orange-400", icon: "fa-triangle-exclamation" };
  if (ratio >= 0.3) return { label: "Guarded", tone: "text-yellow-400", icon: "fa-shield-halved" };
  return { label: "Normal", tone: "text-emerald-400", icon: "fa-circle-check" };
}

// ==================== Formatting ====================

/** Article dates arrive as "YYYY-MM-DD" (no time): treat them as local, not UTC. */
function toDate(value) {
  if (!value) return null;
  if (value instanceof Date) return value;
  const text = String(value).trim();
  const iso = /^\d{4}-\d{2}-\d{2}$/.test(text) ? `${text}T00:00:00` : text.replace(" ", "T");
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function timeAgo(value) {
  const date = toDate(value);
  if (!date) return "never";
  const seconds = Math.floor((Date.now() - date.getTime()) / 1000);
  if (seconds < 0) return "soon";
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  if (seconds < 604800) return `${Math.floor(seconds / 86400)}d ago`;
  return date.toLocaleDateString();
}

export function formatDate(value) {
  const date = toDate(value);
  if (!date) return String(value || "");
  return date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export function formatDateTime(value) {
  const date = toDate(value);
  if (!date) return String(value || "");
  return date.toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

export function formatUptime(seconds) {
  if (!seconds) return "just started";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

export function dayOffsetDate(daysAgo) {
  const date = new Date();
  date.setDate(date.getDate() - daysAgo);
  return date.toISOString().split("T")[0];
}

export function debounce(fn, wait = 300) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

// ==================== Directives ====================

/** v-click-outside="handler" — used by dropdowns and the mobile rail. */
export const clickOutside = {
  mounted(el, binding) {
    el._clhOutside = (event) => {
      if (!el.contains(event.target)) binding.value(event);
    };
    document.addEventListener("click", el._clhOutside, true);
  },
  unmounted(el) {
    document.removeEventListener("click", el._clhOutside, true);
    delete el._clhOutside;
  },
};

// ==================== Components ====================

export const SeverityDot = {
  name: "SeverityDot",
  props: { severity: { type: String, default: "medium" } },
  setup(props) {
    return { meta: computed(() => severityMeta(props.severity)) };
  },
  template: `
    <span class="inline-flex items-center" :title="meta.label">
      <span class="h-2 w-2 rounded-full" :class="meta.dot"></span>
    </span>`,
};

export const SeverityBadge = {
  name: "SeverityBadge",
  props: { severity: { type: String, default: "medium" } },
  setup(props) {
    return { meta: computed(() => severityMeta(props.severity)) };
  },
  template: `
    <span class="badge" :class="meta.badge">
      <i class="fas" :class="meta.icon"></i>{{ meta.label }}
    </span>`,
};

export const EmptyState = {
  name: "EmptyState",
  props: {
    icon: { type: String, default: "fa-inbox" },
    title: { type: String, default: "Nothing here" },
    hint: { type: String, default: "" },
  },
  template: `
    <div class="flex flex-col items-center justify-center px-6 py-16 text-center">
      <i class="fas mb-3 text-3xl text-slate-600" :class="icon"></i>
      <p class="text-sm font-medium text-slate-300">{{ title }}</p>
      <p v-if="hint" class="mt-1 text-xs text-slate-500">{{ hint }}</p>
      <slot></slot>
    </div>`,
};

export const KpiCard = {
  name: "KpiCard",
  props: {
    label: { type: String, required: true },
    value: { type: [String, Number], default: "—" },
    hint: { type: String, default: "" },
    tone: { type: String, default: "text-slate-100" },
  },
  template: `
    <div class="card p-4">
      <p class="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{{ label }}</p>
      <p class="mt-1.5 text-2xl font-semibold leading-none" :class="tone">{{ value }}</p>
      <p v-if="hint" class="mt-1.5 text-xs text-slate-500">{{ hint }}</p>
    </div>`,
};

/** Page window: 1 … n with a stable summary line. */
export const Pagination = {
  name: "Pagination",
  components: { },
  props: {
    page: { type: Number, required: true },
    pages: { type: Number, required: true },
    start: { type: Number, default: 0 },
    end: { type: Number, default: 0 },
    total: { type: Number, default: 0 },
    unit: { type: String, default: "items" },
  },
  emits: ["update:page"],
  setup(props) {
    const window = computed(() => {
      const list = [];
      const last = Math.max(1, props.pages);
      const from = Math.max(1, Math.min(props.page - 2, last - 4));
      const to = Math.min(last, from + 4);
      for (let p = from; p <= to; p++) list.push(p);
      return list;
    });
    return { window };
  },
  template: `
    <div v-if="total > 0" class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-800 px-4 py-3">
      <p class="text-xs text-slate-500">
        <span class="text-slate-300">{{ start }}</span>–<span class="text-slate-300">{{ end }}</span>
        of <span class="text-slate-300">{{ total }}</span> {{ unit }}
      </p>
      <div class="flex items-center gap-1">
        <button class="btn-icon" :disabled="page <= 1" @click="$emit('update:page', page - 1)" aria-label="Previous page">
          <i class="fas fa-chevron-left"></i>
        </button>
        <button v-for="p in window" :key="p"
                class="btn-page" :class="p === page ? 'btn-page-active' : ''"
                @click="$emit('update:page', p)">{{ p }}</button>
        <button class="btn-icon" :disabled="page >= pages" @click="$emit('update:page', page + 1)" aria-label="Next page">
          <i class="fas fa-chevron-right"></i>
        </button>
      </div>
    </div>`,
};

/** Right-hand panel used by the alert detail. */
export const Drawer = {
  name: "ClhDrawer",
  props: {
    open: { type: Boolean, default: false },
    title: { type: String, default: "" },
    width: { type: String, default: "max-w-xl" },
  },
  emits: ["close"],
  setup(props, { emit }) {
    const onKey = (event) => {
      if (event.key === "Escape") emit("close");
    };
    Vue.watch(
      () => props.open,
      (isOpen) => {
        document.removeEventListener("keydown", onKey);
        if (isOpen) document.addEventListener("keydown", onKey);
      }
    );
    Vue.onBeforeUnmount(() => document.removeEventListener("keydown", onKey));
    return {};
  },
  template: `
    <transition name="drawer">
      <div v-if="open" class="fixed inset-0 z-40 flex justify-end">
        <div class="absolute inset-0 bg-slate-950/70" @click="$emit('close')"></div>
        <aside class="relative flex h-full w-full flex-col border-l border-slate-800 bg-slate-900 shadow-2xl"
               :class="width" role="dialog" aria-modal="true">
          <header class="flex shrink-0 items-center justify-between border-b border-slate-800 px-4 py-3">
            <h3 class="truncate text-sm font-semibold text-slate-200">{{ title }}</h3>
            <button class="btn-icon" @click="$emit('close')" aria-label="Close panel">
              <i class="fas fa-xmark"></i>
            </button>
          </header>
          <div class="min-h-0 flex-1 overflow-y-auto">
            <slot></slot>
          </div>
        </aside>
      </div>
    </transition>`,
};

/** Centered modal (one-time secrets, confirmations). */
export const Modal = {
  name: "ClhModal",
  props: { open: { type: Boolean, default: false }, title: { type: String, default: "" } },
  emits: ["close"],
  template: `
    <div v-if="open" class="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-4"
         role="dialog" aria-modal="true">
      <div class="card w-full max-w-md p-5">
        <div class="mb-3 flex items-center justify-between">
          <h3 class="text-sm font-semibold text-slate-100">{{ title }}</h3>
          <button class="btn-icon" @click="$emit('close')" aria-label="Close">
            <i class="fas fa-xmark"></i>
          </button>
        </div>
        <slot></slot>
      </div>
    </div>`,
};

export const ToastStack = {
  name: "ToastStack",
  props: { toasts: { type: Array, default: () => [] } },
  emits: ["dismiss"],
  setup() {
    const tones = {
      success: { icon: "fa-circle-check", cls: "border-emerald-500/40 bg-emerald-500/10 text-emerald-200" },
      error: { icon: "fa-circle-xmark", cls: "border-red-500/40 bg-red-500/10 text-red-200" },
      warning: { icon: "fa-triangle-exclamation", cls: "border-yellow-500/40 bg-yellow-500/10 text-yellow-200" },
      info: { icon: "fa-circle-info", cls: "border-slate-600 bg-slate-800 text-slate-200" },
    };
    return { tones };
  },
  template: `
    <div class="pointer-events-none fixed bottom-4 right-4 z-[60] flex w-full max-w-sm flex-col gap-2">
      <transition-group name="toast">
        <div v-for="toast in toasts" :key="toast.id"
             class="pointer-events-auto flex items-start gap-2 rounded-lg border px-3 py-2 text-sm shadow-lg backdrop-blur"
             :class="(tones[toast.type] || tones.info).cls"
             role="status">
          <i class="fas mt-0.5 shrink-0 text-xs" :class="(tones[toast.type] || tones.info).icon"></i>
          <span class="flex-1">{{ toast.message }}</span>
          <button class="shrink-0 opacity-60 hover:opacity-100" @click="$emit('dismiss', toast.id)" aria-label="Dismiss">
            <i class="fas fa-xmark text-xs"></i>
          </button>
        </div>
      </transition-group>
    </div>`,
};

export const CopyButton = {
  name: "CopyButton",
  props: { value: { type: String, default: "" }, label: { type: String, default: "" } },
  emits: ["copied"],
  setup(props, { emit }) {
    const copy = async () => {
      try {
        await navigator.clipboard.writeText(props.value);
        emit("copied", props.value);
      } catch (e) {
        emit("copied", "");
      }
    };
    return { copy };
  },
  template: `
    <button class="btn btn-ghost btn-sm" @click="copy">
      <i class="fas fa-copy"></i><span v-if="label">{{ label }}</span>
    </button>`,
};
