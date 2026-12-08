/**
 * Application entry point: routing, auth gate and view composition.
 *
 * The template lives in index.html (in-DOM, so tags stay kebab-case); every
 * screen is a module under static/js/components.
 */

import {
  state, checkAuth, onHashChange, parseHash, dismissToast, startPolling, go,
  copyText,
} from "./store.js";
import { ToastStack, Modal, CopyButton, clickOutside } from "./ui.js";
import { NavRail, TopBar, MobileNav } from "./components/shell.js";
import { LoginView } from "./components/auth.js";
import { AlertsView } from "./components/alerts.js";
import { DashboardView } from "./components/dashboard.js";
import { ReportsView } from "./components/reports.js";
import { HistoryView } from "./components/history.js";
import {
  AdminFeeds, AdminClustering, AdminUsers, AdminApiKeys, AdminSystem, ProfileView,
} from "./components/admin.js";

const { computed, onMounted } = Vue;

const VIEW_COMPONENTS = {
  alerts: AlertsView,
  dashboard: DashboardView,
  reports: ReportsView,
  history: HistoryView,
  profile: ProfileView,
  "admin-feeds": AdminFeeds,
  "admin-clustering": AdminClustering,
  "admin-users": AdminUsers,
  "admin-apikeys": AdminApiKeys,
  "admin-system": AdminSystem,
};

const app = Vue.createApp({
  components: {
    "nav-rail": NavRail,
    "top-bar": TopBar,
    "mobile-nav": MobileNav,
    "login-view": LoginView,
    "toast-stack": ToastStack,
    "clh-modal": Modal,
    "copy-button": CopyButton,
  },
  setup() {
    const signedIn = computed(() => !!state.user && !state.mustChangePassword);

    const viewComponent = computed(() => VIEW_COMPONENTS[state.view] || AlertsView);

    onMounted(() => {
      state.view = parseHash();
      window.addEventListener("hashchange", onHashChange);

      // Raised by the API client: expired session, or a pending password change
      window.addEventListener("clh:unauthorized", () => {
        if (state.user) {
          state.user = null;
          state.detail.open = false;
          go("alerts");
        }
      });
      window.addEventListener("clh:must-change-password", () => {
        state.mustChangePassword = true;
      });

      checkAuth();
      startPolling();
    });

    return { state, signedIn, viewComponent, dismissToast, copyText, go };
  },
});

app.directive("click-outside", clickOutside);
app.mount("#app");
