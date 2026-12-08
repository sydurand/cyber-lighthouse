/**
 * Administration screens + profile.
 * These used to sit in the top bar next to the daily views; they are grouped
 * behind one collapsible rail section now.
 */

import {
  state, isAdmin, loadFeeds, startAddFeed, startEditFeed, cancelFeedForm, submitFeed,
  toggleFeed, deleteFeed, reclusterTopics, reclusterPercent, reclusterLabel,
  loadUsers, createUser, updateUser, resetUserPassword, deleteUser,
  loadApiKeys, createApiKey, updateApiKey, deleteApiKey, copyText,
  loadSystemPanel, triggerTask, saveProfile, changePassword, pwdForm, loadStats,
} from "../store.js";
import { timeAgo, formatUptime, formatDateTime, EmptyState, BACKGROUND_TASKS } from "../ui.js";

const { computed, onMounted } = Vue;

const Panel = {
  name: "AdminPanel",
  props: {
    title: { type: String, required: true },
    icon: { type: String, default: "fa-sliders" },
    hint: { type: String, default: "" },
  },
  template: `
    <section class="card card-pad">
      <div class="mb-3 flex flex-wrap items-center gap-3">
        <div class="min-w-0">
          <h2 class="flex items-center gap-2 text-sm font-semibold text-slate-100">
            <i class="fas text-amber-400" :class="icon"></i>{{ title }}
          </h2>
          <p v-if="hint" class="mt-0.5 text-xs text-slate-500">{{ hint }}</p>
        </div>
        <div class="ml-auto flex items-center gap-1.5"><slot name="actions"></slot></div>
      </div>
      <slot></slot>
    </section>`,
};

// ==================== RSS sources ====================

export const AdminFeeds = {
  name: "AdminFeeds",
  components: { Panel, EmptyState },
  setup() {
    onMounted(() => { if (!state.feeds.length) loadFeeds(); });
    return {
      state, loadFeeds, startAddFeed, startEditFeed, cancelFeedForm, submitFeed,
      toggleFeed, deleteFeed,
    };
  },
  template: `
    <Panel title="RSS sources" icon="fa-rss"
           hint="Feeds polled by the collector. Changes apply on the next poll cycle.">
      <template #actions>
        <button class="btn btn-sm" @click="startAddFeed">
          <i class="fas fa-plus"></i> Add feed
        </button>
      </template>

      <form v-if="state.feedForm.show" class="mb-3 grid gap-2 rounded-lg border border-slate-800 bg-slate-950/50 p-3 md:grid-cols-[1fr_2fr_auto]"
            @submit.prevent="submitFeed">
        <div>
          <label class="field-label" for="feed-name">Name</label>
          <input id="feed-name" v-model="state.feedForm.name" class="field" placeholder="BleepingComputer" />
        </div>
        <div>
          <label class="field-label" for="feed-url">URL</label>
          <input id="feed-url" v-model="state.feedForm.url" class="field" placeholder="https://…/feed" />
        </div>
        <div class="flex items-end gap-2">
          <button type="submit" class="btn btn-primary btn-sm"
                  :disabled="!state.feedForm.name || !state.feedForm.url">
            <i class="fas fa-check"></i> {{ state.feedForm.editing ? 'Update' : 'Add' }}
          </button>
          <button type="button" class="btn btn-sm btn-ghost" @click="cancelFeedForm">Cancel</button>
        </div>
      </form>

      <div v-if="!state.feeds.length" class="py-6">
        <EmptyState icon="fa-satellite-dish" title="No feed configured"
                    hint="Add one above to start collecting." />
      </div>
      <ul v-else class="divide-y divide-slate-800">
        <li v-for="feed in state.feeds" :key="feed.name"
            class="flex items-center gap-3 py-2" :class="{'opacity-50': !feed.enabled}">
          <div class="min-w-0 flex-1">
            <p class="truncate text-sm text-slate-200">
              {{ feed.name }}
              <span v-if="!feed.enabled" class="badge ml-1 border-slate-700 bg-slate-800 text-slate-400">disabled</span>
            </p>
            <p class="truncate text-xs text-slate-500">{{ feed.url }}</p>
          </div>
          <button class="btn btn-sm btn-ghost" @click="toggleFeed(feed)"
                  :title="feed.enabled ? 'Disable' : 'Enable'">
            <i class="fas" :class="feed.enabled ? 'fa-pause' : 'fa-play'"></i>
          </button>
          <button class="btn btn-sm btn-ghost" @click="startEditFeed(feed)" title="Edit">
            <i class="fas fa-pen"></i>
          </button>
          <button class="btn btn-sm btn-danger" @click="deleteFeed(feed)" title="Delete">
            <i class="fas fa-trash"></i>
          </button>
        </li>
      </ul>
    </Panel>`,
};

// ==================== Clustering ====================

export const AdminClustering = {
  name: "AdminClustering",
  components: { Panel },
  setup() {
    onMounted(() => { if (!state.stats) loadStats(); });
    return { state, reclusterTopics, reclusterPercent, reclusterLabel, loadStats };
  },
  template: `
    <Panel title="Topic clustering" icon="fa-object-group"
           hint="Re-runs the semantic grouping of every article. Existing topics are rebuilt.">
      <template #actions>
        <button class="btn btn-sm" @click="loadStats">
          <i class="fas fa-rotate"></i> Stats
        </button>
        <button class="btn btn-primary btn-sm" :disabled="state.recluster.running"
                @click="reclusterTopics">
          <i class="fas" :class="state.recluster.running ? 'fa-circle-notch fa-spin' : 'fa-wand-magic-sparkles'"></i>
          {{ state.recluster.running ? 'Running…' : 'Re-cluster articles' }}
        </button>
      </template>

      <div v-if="state.recluster.progress" class="mb-3">
        <div class="mb-1 flex justify-between text-xs">
          <span class="text-slate-400">{{ reclusterLabel }}</span>
          <span class="text-amber-400">{{ reclusterPercent }}%</span>
        </div>
        <div class="bar-track"><div class="bar-fill bar-accent" :style="{ width: reclusterPercent + '%' }"></div></div>
      </div>

      <dl v-if="state.recluster.stats" class="grid grid-cols-2 gap-3 text-center md:grid-cols-4">
        <div v-for="row in [['Total articles', state.recluster.stats.total_articles, 'text-slate-100'],
                            ['Already clustered', state.recluster.stats.already_clustered, 'text-sky-300'],
                            ['Newly clustered', state.recluster.stats.articles_clustered, 'text-emerald-300'],
                            ['New topics', state.recluster.stats.new_topics_created, 'text-amber-300']]"
             :key="row[0]" class="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
          <dt class="text-[11px] uppercase tracking-wide text-slate-500">{{ row[0] }}</dt>
          <dd class="mt-1 text-xl font-semibold" :class="row[2]">{{ row[1] || 0 }}</dd>
        </div>
      </dl>
      <p v-if="state.recluster.stats && state.recluster.stats.errors" class="mt-2 text-xs text-red-300">
        <i class="fas fa-triangle-exclamation mr-1"></i>{{ state.recluster.stats.errors }} error(s)
      </p>
      <p v-if="state.stats" class="mt-3 text-xs text-slate-500">
        {{ state.stats.total_articles }} articles collected across
        {{ state.stats.sources_count }} sources.
      </p>
    </Panel>`,
};

// ==================== Users ====================

export const AdminUsers = {
  name: "AdminUsers",
  components: { Panel, EmptyState },
  setup() {
    onMounted(() => { if (!state.users.length) loadUsers(); });
    const isSelf = (user) => state.user && user.id === state.user.id;
    return {
      state, loadUsers, createUser, updateUser, resetUserPassword, deleteUser,
      copyText, isSelf, formatDateTime,
    };
  },
  template: `
    <Panel title="Users" icon="fa-users"
           hint="The last active admin cannot be demoted, deactivated or deleted.">
      <template #actions>
        <button class="btn btn-sm btn-primary" @click="state.userForm.show = !state.userForm.show">
          <i class="fas fa-user-plus"></i> Add user
        </button>
      </template>

      <form v-if="state.userForm.show" class="mb-3 grid gap-2 rounded-lg border border-slate-800 bg-slate-950/50 p-3 md:grid-cols-3"
            @submit.prevent="createUser">
        <div>
          <label class="field-label" for="u-username">Username *</label>
          <input id="u-username" v-model="state.userForm.username" class="field" placeholder="jdoe" required />
        </div>
        <div>
          <label class="field-label" for="u-display">Display name</label>
          <input id="u-display" v-model="state.userForm.display_name" class="field" placeholder="Jane Doe" />
        </div>
        <div>
          <label class="field-label" for="u-email">Email</label>
          <input id="u-email" v-model="state.userForm.email" type="email" class="field" placeholder="optional" />
        </div>
        <div>
          <label class="field-label" for="u-password">Password</label>
          <input id="u-password" v-model="state.userForm.password" type="password" autocomplete="new-password"
                 class="field" placeholder="empty = generated" />
        </div>
        <div>
          <label class="field-label" for="u-role">Role</label>
          <select id="u-role" v-model="state.userForm.role" class="field">
            <option value="user">user</option>
            <option value="admin">admin</option>
          </select>
        </div>
        <div class="flex items-end gap-2">
          <button type="submit" class="btn btn-primary btn-sm">Create</button>
          <button type="button" class="btn btn-sm btn-ghost"
                  @click="state.userForm.show = false">Cancel</button>
        </div>
      </form>

      <div class="overflow-x-auto scroll-slim rounded-lg border border-slate-800">
        <table class="table">
          <thead>
            <tr>
              <th>User</th><th>Email</th><th>Role</th><th>Status</th>
              <th>Last login</th><th class="text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="user in state.users" :key="user.id">
              <td>
                <p class="text-slate-200">{{ user.display_name || user.username }}</p>
                <p class="text-[11px] text-slate-500">
                  @{{ user.username }}
                  <span v-if="user.must_change_password"
                        class="badge ml-1 border-amber-500/40 bg-amber-500/10 text-amber-300">pwd pending</span>
                </p>
              </td>
              <td>{{ user.email || '—' }}</td>
              <td>
                <select class="field w-auto py-1" :value="user.role"
                        @change="updateUser(user, { role: $event.target.value })">
                  <option value="user">user</option>
                  <option value="admin">admin</option>
                </select>
              </td>
              <td>
                <span class="badge" :class="user.is_active
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                      : 'border-red-500/40 bg-red-500/10 text-red-300'">
                  {{ user.is_active ? 'Active' : 'Disabled' }}
                </span>
              </td>
              <td class="text-xs">{{ user.last_login ? formatDateTime(user.last_login) : 'never' }}</td>
              <td>
                <div class="flex justify-end gap-1">
                  <button class="btn btn-sm btn-ghost" title="Reset password" @click="resetUserPassword(user)">
                    <i class="fas fa-key"></i>
                  </button>
                  <button class="btn btn-sm btn-ghost" :disabled="isSelf(user)"
                          :title="user.is_active ? 'Deactivate' : 'Activate'"
                          @click="updateUser(user, { is_active: !user.is_active })">
                    <i class="fas" :class="user.is_active ? 'fa-user-slash' : 'fa-user-check'"></i>
                  </button>
                  <button class="btn btn-sm btn-danger" :disabled="isSelf(user)" title="Delete"
                          @click="deleteUser(user)">
                    <i class="fas fa-trash"></i>
                  </button>
                </div>
              </td>
            </tr>
            <tr v-if="!state.users.length">
              <td colspan="6" class="py-6 text-center text-xs text-slate-500">Loading users…</td>
            </tr>
          </tbody>
        </table>
      </div>
    </Panel>`,
};

// ==================== API keys ====================

export const AdminApiKeys = {
  name: "AdminApiKeys",
  components: { Panel },
  setup() {
    onMounted(() => { if (!state.apiKeys.length) loadApiKeys(); });
    const status = (key) => key.expired ? "Expired" : key.is_active ? "Active" : "Disabled";
    return { state, loadApiKeys, createApiKey, updateApiKey, deleteApiKey, status };
  },
  template: `
    <Panel title="API keys" icon="fa-key"
           hint="Machine access for scripts and integrations. Only the hash is stored.">
      <template #actions>
        <button class="btn btn-sm btn-primary" @click="state.keyForm.show = !state.keyForm.show">
          <i class="fas fa-plus"></i> Generate key
        </button>
      </template>

      <p v-if="state.envKeyEnabled" class="mb-3 rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-2 text-xs text-sky-200">
        <i class="fas fa-server mr-1"></i>
        The legacy <code class="font-mono">API_KEY</code> environment variable is enabled:
        it grants admin access and is managed outside this interface.
      </p>

      <form v-if="state.keyForm.show" class="mb-3 grid gap-2 rounded-lg border border-slate-800 bg-slate-950/50 p-3 md:grid-cols-4"
            @submit.prevent="createApiKey">
        <div>
          <label class="field-label" for="k-name">Name *</label>
          <input id="k-name" v-model="state.keyForm.name" class="field" placeholder="export-script" required />
        </div>
        <div>
          <label class="field-label" for="k-role">Role</label>
          <select id="k-role" v-model="state.keyForm.role" class="field">
            <option value="user">user</option>
            <option value="admin">admin</option>
          </select>
        </div>
        <div>
          <label class="field-label" for="k-expiry">Expires in (days)</label>
          <input id="k-expiry" v-model="state.keyForm.expires_in_days" type="number" min="1" max="3650"
                 class="field" placeholder="90" />
        </div>
        <div class="flex items-end gap-2">
          <button type="submit" class="btn btn-primary btn-sm">Generate</button>
          <button type="button" class="btn btn-sm btn-ghost" @click="state.keyForm.show = false">Cancel</button>
        </div>
      </form>

      <div class="overflow-x-auto scroll-slim rounded-lg border border-slate-800">
        <table class="table">
          <thead>
            <tr>
              <th>Name</th><th>Prefix</th><th>Role</th><th>Created by</th>
              <th>Last used</th><th>Expires</th><th>Status</th><th class="text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="key in state.apiKeys" :key="key.id">
              <td class="text-slate-200">{{ key.name }}</td>
              <td class="font-mono text-[11px]">{{ key.key_prefix }}</td>
              <td>
                <span class="badge" :class="key.role === 'admin'
                      ? 'border-purple-500/40 bg-purple-500/10 text-purple-300'
                      : 'border-slate-700 bg-slate-800 text-slate-300'">{{ key.role }}</span>
              </td>
              <td>{{ key.created_by_username || '—' }}</td>
              <td>{{ key.last_used_at ? formatDateTime(key.last_used_at) : 'never' }}</td>
              <td>{{ key.expires_at ? formatDateTime(key.expires_at) : 'never' }}</td>
              <td>
                <span class="badge" :class="key.expired ? 'border-red-500/40 bg-red-500/10 text-red-300'
                      : key.is_active ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                      : 'border-slate-700 bg-slate-800 text-slate-400'">{{ status(key) }}</span>
              </td>
              <td>
                <div class="flex justify-end gap-1">
                  <button v-if="!key.expired" class="btn btn-sm btn-ghost" @click="updateApiKey(key, { is_active: !key.is_active })"
                          :title="key.is_active ? 'Disable' : 'Enable'">
                    <i class="fas" :class="key.is_active ? 'fa-pause' : 'fa-play'"></i>
                  </button>
                  <button class="btn btn-sm btn-danger" @click="deleteApiKey(key)" title="Revoke">
                    <i class="fas fa-trash"></i>
                  </button>
                </div>
              </td>
            </tr>
            <tr v-if="!state.apiKeys.length">
              <td colspan="8" class="py-6 text-center text-xs text-slate-500">
                No API key yet — generate one for your scripts.
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </Panel>`,
};

// ==================== System & tasks ====================

export const AdminSystem = {
  name: "AdminSystem",
  components: { Panel, EmptyState },
  setup() {
    onMounted(() => {
      if (!state.system) loadSystemPanel();
      if (!state.stats) loadStats(); // pending/stalled analysis counters
    });
    const tasks = computed(() => state.tasks || {});
    const tone = (result) => ({
      running: "border-cyan-500/40 bg-cyan-500/10 text-cyan-300",
      success: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
      error: "border-red-500/40 bg-red-500/10 text-red-300",
    }[result] || "border-slate-700 bg-slate-800 text-slate-400");
    return { state, tasks, tone, BACKGROUND_TASKS, loadSystemPanel, triggerTask, timeAgo, formatUptime };
  },
  template: `
    <div class="space-y-3">
      <Panel title="Background tasks" icon="fa-clock"
             hint="Manual runs are logged; the scheduler keeps its own cadence.">
        <template #actions>
          <button class="btn btn-sm btn-ghost" @click="loadSystemPanel">
            <i class="fas fa-rotate" :class="{'fa-spin': state.loading.system}"></i> Refresh
          </button>
        </template>

        <div v-if="!state.tasks" class="text-xs text-slate-500">Loading scheduler…</div>
        <div v-else class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          <div v-for="task in BACKGROUND_TASKS" :key="task.key"
               class="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
            <div class="flex items-center justify-between gap-2">
              <p class="flex items-center gap-2 text-sm text-slate-200">
                <i class="fas text-xs text-amber-400" :class="task.icon"></i>{{ task.label }}
              </p>
              <span class="badge" :class="tone((tasks[task.key] || {}).last_result)">
                {{ (tasks[task.key] || {}).last_result || 'waiting' }}
              </span>
            </div>
            <dl class="mt-2 space-y-1 text-[11px] text-slate-500">
              <div class="flex justify-between"><dt>Last run</dt>
                <dd class="text-slate-300">{{ timeAgo((tasks[task.key] || {}).last_run) }}</dd></div>
              <div v-if="(tasks[task.key] || {}).next_run" class="flex justify-between"><dt>Next run</dt>
                <dd class="text-slate-300">{{ timeAgo(tasks[task.key].next_run) }}</dd></div>
              <div v-if="(tasks[task.key] || {}).article_count !== undefined" class="flex justify-between">
                <dt>Handled</dt>
                <dd class="text-slate-300">{{ tasks[task.key].article_count }}</dd>
              </div>
              <div v-if="(tasks[task.key] || {}).error" class="flex justify-between"><dt>Error</dt>
                <dd class="break-all text-red-300">{{ tasks[task.key].error }}</dd></div>
            </dl>
            <button v-if="task.runnable" class="btn btn-sm mt-2 w-full"
                    :disabled="state.busy['task-' + task.key]" @click="triggerTask(task.key)">
              <i class="fas" :class="state.busy['task-' + task.key] ? 'fa-circle-notch fa-spin' : 'fa-play'"></i>
              Run now
            </button>
            <p v-else class="mt-2 text-[11px] text-slate-600">{{ task.hint }}</p>
          </div>
        </div>

        <!-- What the recovery loop could not fix -->
        <div v-if="state.stats && (state.stats.pending_analysis_articles || state.stats.stalled_analysis_articles)"
             class="mt-3 rounded-lg border border-yellow-500/30 bg-yellow-500/10 p-3 text-xs text-yellow-200">
          <p class="font-semibold">
            <i class="fas fa-hourglass-half mr-1"></i>
            {{ state.stats.pending_analysis_articles }} article(s) without an analysis
            <span v-if="state.stats.stalled_analysis_articles">
              · {{ state.stats.stalled_analysis_articles }} exhausted their retries
            </span>
          </p>
          <p class="mt-1 text-yellow-200/70">
            Open the alert and use “Re-analyze” to force one now; otherwise the recovery
            loop picks them up on its next cycle.
          </p>
        </div>
      </Panel>

      <Panel title="Runtime" icon="fa-server">
        <div v-if="state.system" class="grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
          <div class="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
            <p class="text-[11px] uppercase tracking-wide text-slate-500">Status</p>
            <p class="mt-1 text-sm capitalize text-emerald-300">{{ state.system.status }}</p>
          </div>
          <div class="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
            <p class="text-[11px] uppercase tracking-wide text-slate-500">Database</p>
            <p class="mt-1 text-sm text-slate-100">{{ state.system.database_size_mb.toFixed(1) }} MB</p>
          </div>
          <div class="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
            <p class="text-[11px] uppercase tracking-wide text-slate-500">Cache</p>
            <p class="mt-1 text-sm text-slate-100">
              {{ state.system.cache.total_entries }} entries ·
              {{ state.system.cache.disk_usage_mb.toFixed(1) }} MB
            </p>
            <p class="text-[11px] text-slate-500">hit rate {{ state.system.cache.cache_hit_rate.toFixed(1) }}%</p>
          </div>
          <div class="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
            <p class="text-[11px] uppercase tracking-wide text-slate-500">Uptime</p>
            <p class="mt-1 text-sm text-slate-100">{{ formatUptime(state.system.uptime_seconds) }}</p>
            <p class="text-[11px] text-slate-500">last article {{ timeAgo(state.system.last_update) }}</p>
          </div>
        </div>
        <p v-else class="text-xs text-slate-500">Loading system status…</p>
      </Panel>
    </div>`,
};

// ==================== Profile ====================

export const ProfileView = {
  name: "ProfileView",
  components: { Panel },
  setup() {
    return { state, pwdForm, saveProfile, changePassword };
  },
  template: `
    <div class="grid gap-3 lg:grid-cols-2">
      <Panel title="Identity" icon="fa-id-card">
        <div v-if="!state.user.id" class="text-xs text-slate-400">
          <i class="fas fa-key mr-1 text-amber-400"></i>
          You are connected with a machine API key — there is no user profile attached to it.
        </div>
        <div v-else class="space-y-3">
          <div>
            <label class="field-label">Username</label>
            <input class="field" :value="state.user.username" disabled />
          </div>
          <div>
            <label class="field-label" for="p-display">Display name</label>
            <input id="p-display" v-model="state.profile.display_name" class="field" />
          </div>
          <div>
            <label class="field-label" for="p-email">Email</label>
            <input id="p-email" v-model="state.profile.email" type="email" class="field" />
          </div>
          <div class="flex items-center gap-3">
            <button class="btn btn-primary btn-sm" :disabled="state.loading.profile" @click="saveProfile">
              <i class="fas" :class="state.loading.profile ? 'fa-circle-notch fa-spin' : 'fa-check'"></i> Save
            </button>
            <p class="text-[11px] text-slate-500">
              Role <b class="text-slate-300">{{ state.user.role }}</b> ·
              last login {{ state.user.last_login || '—' }}
            </p>
          </div>
        </div>
      </Panel>

      <Panel v-if="state.user.id" title="Change password" icon="fa-lock"
             hint="Changing the password revokes your other active sessions.">
        <div class="space-y-3">
          <div>
            <label class="field-label" for="pw-current">Current password</label>
            <input id="pw-current" v-model="pwdForm.current" type="password"
                   autocomplete="current-password" class="field" />
          </div>
          <div>
            <label class="field-label" for="pw-next">New password</label>
            <input id="pw-next" v-model="pwdForm.next" type="password" autocomplete="new-password" class="field" />
            <p class="mt-1 text-[11px] text-slate-500">Minimum 8 characters</p>
          </div>
          <div>
            <label class="field-label" for="pw-confirm">Confirm</label>
            <input id="pw-confirm" v-model="pwdForm.confirm" type="password" autocomplete="new-password" class="field" />
          </div>
          <button class="btn btn-primary btn-sm w-full"
                  :disabled="state.loading.profile || !pwdForm.current || !pwdForm.next || pwdForm.next !== pwdForm.confirm"
                  @click="changePassword">
          <i class="fas" :class="state.loading.profile ? 'fa-circle-notch fa-spin' : 'fa-shield-halved'"></i>
            Change password
          </button>
        </div>
      </Panel>
    </div>`,
};

export { isAdmin };
