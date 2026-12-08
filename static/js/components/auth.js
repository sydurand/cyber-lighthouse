/**
 * Sign-in and the forced first password change.
 * Both stay inside the single-page app: /static and the dashboard shell are not
 * gated, so there is nothing to serve before authentication.
 */

import { state, doLogin, doForcedChange } from "../store.js";

export const LoginView = {
  name: "LoginView",
  setup() {
    return { state, doLogin, doForcedChange };
  },
  template: `
    <div class="auth-screen">
      <div class="w-full max-w-sm">
        <div class="mb-5 flex items-center justify-center gap-3">
          <img src="/static/logo.png" alt="" class="h-10 w-10 object-contain" />
          <div>
            <p class="text-base font-semibold text-slate-100">CyberLighthouse</p>
            <p class="text-xs text-slate-500">Threat intelligence monitoring</p>
          </div>
        </div>

        <!-- Credentials -->
        <form v-if="!state.mustChangePassword" class="auth-card space-y-3" @submit.prevent="doLogin">
          <div>
            <label class="field-label" for="login-user">Username</label>
            <input id="login-user" v-model="state.login.username" class="field" autocomplete="username"
                   autofocus :disabled="state.login.loading" required />
          </div>
          <div>
            <label class="field-label" for="login-pass">Password</label>
            <input id="login-pass" v-model="state.login.password" type="password" class="field"
                   autocomplete="current-password" :disabled="state.login.loading" required />
          </div>

          <p v-if="state.login.error" class="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
            <i class="fas fa-triangle-exclamation mr-1"></i>{{ state.login.error }}
          </p>

          <button type="submit" class="btn btn-primary w-full justify-center py-2"
                  :disabled="state.login.loading || !state.login.username || !state.login.password">
            <i class="fas" :class="state.login.loading ? 'fa-circle-notch fa-spin' : 'fa-right-to-bracket'"></i>
            {{ state.login.loading ? 'Signing in…' : 'Sign in' }}
          </button>

          <p class="pt-1 text-center text-[11px] text-slate-600">
            First run? The admin password is printed once in the server logs.
          </p>
        </form>

        <!-- Forced change: the current password is the one just typed -->
        <form v-else class="auth-card space-y-3" @submit.prevent="doForcedChange">
          <div>
            <p class="text-sm font-semibold text-slate-100">Choose a new password</p>
            <p class="mt-0.5 text-xs text-slate-500">
              This account was created with a generated password.
            </p>
          </div>
          <div>
            <label class="field-label" for="force-new">New password</label>
            <input id="force-new" v-model="state.forced.newPassword" type="password" class="field"
                   autocomplete="new-password" required />
          </div>
          <div>
            <label class="field-label" for="force-confirm">Confirm</label>
            <input id="force-confirm" v-model="state.forced.confirm" type="password" class="field"
                   autocomplete="new-password" required />
          </div>

          <p v-if="state.login.error" class="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
            {{ state.login.error }}
          </p>

          <button type="submit" class="btn btn-primary w-full justify-center py-2"
                  :disabled="state.login.loading || !state.forced.newPassword || state.forced.newPassword !== state.forced.confirm">
            <i class="fas" :class="state.login.loading ? 'fa-circle-notch fa-spin' : 'fa-shield-halved'"></i>
            Update password
          </button>
        </form>
      </div>
    </div>`,
};
