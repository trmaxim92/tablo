<script setup lang="ts">
import { onMounted, ref } from "vue";
import {
  adminLogin,
  createAdminKey,
  fetchAdminKeys,
  revokeAdminKey,
  type AdminApiKey,
} from "./api";
import { appConfig } from "./config";

const TOKEN_STORAGE_KEY = "avio_admin_token";

const token = ref<string | null>(sessionStorage.getItem(TOKEN_STORAGE_KEY));
const password = ref("");
const name = ref("");
const keys = ref<AdminApiKey[]>([]);
const loading = ref(false);
const creating = ref(false);
const error = ref("");
const newKey = ref<{ key: string; apiKey: AdminApiKey } | null>(null);
const copied = ref(false);
const revokingId = ref<number | null>(null);

function describeError(caught: unknown): string {
  if (caught instanceof TypeError) {
    return "Сервер недоступен. Проверьте соединение и повторите попытку.";
  }
  if (caught instanceof Error) return caught.message;
  return "Неизвестная ошибка";
}

function formatDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function logout(): void {
  sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  token.value = null;
  keys.value = [];
  newKey.value = null;
  error.value = "";
}

async function loadKeys(): Promise<void> {
  if (!token.value) return;
  loading.value = true;
  error.value = "";
  try {
    keys.value = await fetchAdminKeys(token.value);
  } catch (caught) {
    const message = describeError(caught);
    if (message.includes("авторизац")) {
      logout();
      error.value = "Сессия истекла. Войдите заново.";
      return;
    }
    error.value = message;
  } finally {
    loading.value = false;
  }
}

async function submitLogin(): Promise<void> {
  if (!password.value || loading.value) return;
  loading.value = true;
  error.value = "";
  try {
    const response = await adminLogin(password.value);
    token.value = response.token;
    sessionStorage.setItem(TOKEN_STORAGE_KEY, response.token);
    password.value = "";
    await loadKeys();
  } catch (caught) {
    error.value = describeError(caught);
  } finally {
    loading.value = false;
  }
}

async function submitCreate(): Promise<void> {
  const trimmed = name.value.trim();
  if (!trimmed || creating.value || !token.value) return;
  creating.value = true;
  error.value = "";
  copied.value = false;
  try {
    const response = await createAdminKey(token.value, trimmed);
    newKey.value = { key: response.key, apiKey: response.api_key };
    keys.value = [response.api_key, ...keys.value];
    name.value = "";
  } catch (caught) {
    error.value = describeError(caught);
  } finally {
    creating.value = false;
  }
}

async function submitRevoke(key: AdminApiKey): Promise<void> {
  if (!token.value || revokingId.value !== null) return;
  const confirmed = window.confirm(
    `Отозвать ключ «${key.name}»? Интеграции с этим ключом перестанут работать.`,
  );
  if (!confirmed) return;
  revokingId.value = key.id;
  error.value = "";
  try {
    await revokeAdminKey(token.value, key.id);
    keys.value = keys.value.map((entry) =>
      entry.id === key.id
        ? { ...entry, active: false, revoked_at: new Date().toISOString() }
        : entry,
    );
    if (newKey.value?.apiKey.id === key.id) {
      newKey.value = null;
    }
  } catch (caught) {
    error.value = describeError(caught);
  } finally {
    revokingId.value = null;
  }
}

async function copyKey(): Promise<void> {
  if (!newKey.value) return;
  const value = newKey.value.key;
  try {
    await navigator.clipboard.writeText(value);
  } catch {
    const textarea = document.createElement("textarea");
    textarea.value = value;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    document.execCommand("copy");
    textarea.remove();
  }
  copied.value = true;
  window.setTimeout(() => {
    copied.value = false;
  }, 2000);
}

onMounted(() => {
  document.title = `Админка · ${appConfig.appName}`;
  if (token.value) {
    void loadKeys();
  }
});
</script>

<template>
  <div aria-hidden="true" class="pointer-events-none fixed inset-0 -z-10 overflow-hidden">
    <div
      class="absolute -top-48 left-1/2 h-[44rem] w-[72rem] -translate-x-1/2 rounded-full bg-sky-500/15 blur-[120px]"
    ></div>
    <div class="bg-grid absolute inset-0"></div>
  </div>

  <div class="mx-auto flex min-h-screen w-full max-w-5xl flex-col px-4 pb-10 sm:px-6 lg:px-8">
    <header class="flex items-center justify-between gap-3 py-6">
      <a
        href="/"
        class="group inline-flex shrink-0 items-center gap-3 rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60"
      >
        <span
          class="flex h-11 w-11 items-center justify-center rounded-2xl bg-gradient-to-br from-sky-400 to-cyan-300 text-slate-950 shadow-lg shadow-sky-500/25"
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            stroke-linecap="round"
            stroke-linejoin="round"
            class="h-6 w-6"
            aria-hidden="true"
          >
            <path
              d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"
            />
          </svg>
        </span>
        <span class="flex flex-col leading-none">
          <span class="text-xl font-bold tracking-tight text-white">{{ appConfig.appName }}</span>
          <span class="mt-1 text-[10px] font-medium uppercase tracking-[0.22em] text-slate-500">
            админка
          </span>
        </span>
      </a>

      <div class="flex items-center gap-2">
        <a
          href="/"
          class="inline-flex h-10 items-center gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-3.5 text-sm font-medium text-slate-300 transition hover:border-sky-400/40 hover:bg-sky-400/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60"
        >
          К табло
        </a>
        <button
          v-if="token"
          type="button"
          class="inline-flex h-10 items-center rounded-xl border border-white/10 bg-white/[0.04] px-3.5 text-sm font-medium text-slate-300 transition hover:border-rose-400/40 hover:bg-rose-400/10 hover:text-rose-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60"
          @click="logout"
        >
          Выйти
        </button>
      </div>
    </header>

    <main class="flex flex-1 flex-col">
      <section v-if="!token" class="mx-auto mt-10 w-full max-w-md">
        <div class="glass-panel p-6 sm:p-7">
          <h1 class="text-2xl font-semibold tracking-tight text-white">Вход в админку</h1>
          <p class="mt-2 text-sm leading-relaxed text-slate-400">
            Введите пароль администратора, чтобы управлять ключами приватного API.
          </p>
          <form class="mt-6 flex flex-col gap-3" @submit.prevent="submitLogin">
            <label class="sr-only" for="admin-password">Пароль администратора</label>
            <input
              id="admin-password"
              v-model="password"
              type="password"
              autocomplete="current-password"
              placeholder="Пароль"
              class="control-field"
            />
            <button
              type="submit"
              :disabled="!password || loading"
              class="inline-flex h-11 items-center justify-center rounded-xl bg-sky-400 px-4 text-sm font-semibold text-slate-950 shadow-lg shadow-sky-500/20 transition hover:bg-sky-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {{ loading ? "Проверяем…" : "Войти" }}
            </button>
          </form>
          <p
            v-if="error"
            role="alert"
            class="mt-4 rounded-xl border border-amber-400/20 bg-amber-400/10 px-3.5 py-2.5 text-sm text-amber-100"
          >
            {{ error }}
          </p>
        </div>
      </section>

      <section v-else class="mt-4">
        <div class="flex flex-col gap-2">
          <h1 class="text-3xl font-semibold tracking-tight text-white sm:text-4xl">
            Ключи API
          </h1>
          <p class="max-w-2xl text-sm leading-relaxed text-slate-400">
            Создавайте ключи для ботов и интеграций. Ключ передаётся в заголовке
            <code class="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-xs text-slate-200">
              X-API-Key
            </code>
            или
            <code class="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-xs text-slate-200">
              Authorization: Bearer
            </code>
            .
          </p>
        </div>

        <div class="glass-panel mt-6 p-5 sm:p-6">
          <form class="flex flex-col gap-3 sm:flex-row" @submit.prevent="submitCreate">
            <label class="sr-only" for="key-name">Название ключа</label>
            <input
              id="key-name"
              v-model="name"
              type="text"
              maxlength="100"
              placeholder="Например, «Telegram-бот»"
              class="control-field sm:flex-1"
            />
            <button
              type="submit"
              :disabled="!name.trim() || creating"
              class="inline-flex h-11 shrink-0 items-center justify-center rounded-xl bg-sky-400 px-5 text-sm font-semibold text-slate-950 shadow-lg shadow-sky-500/20 transition hover:bg-sky-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {{ creating ? "Создаём…" : "Создать ключ" }}
            </button>
          </form>

          <p
            v-if="error"
            role="alert"
            class="mt-4 rounded-xl border border-amber-400/20 bg-amber-400/10 px-3.5 py-2.5 text-sm text-amber-100"
          >
            {{ error }}
          </p>

          <div
            v-if="newKey"
            class="mt-4 rounded-2xl border border-emerald-400/25 bg-emerald-400/10 p-4"
          >
            <div class="text-sm font-semibold text-emerald-100">
              Ключ «{{ newKey.apiKey.name }}» создан
            </div>
            <p class="mt-1 text-xs leading-relaxed text-emerald-200/80">
              Скопируйте и сохраните его сейчас — полностью ключ показывается только один раз.
            </p>
            <div class="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
              <code
                class="min-w-0 flex-1 break-all rounded-xl border border-white/10 bg-slate-950/70 px-3 py-2.5 font-mono text-sm text-emerald-100"
              >
                {{ newKey.key }}
              </code>
              <button
                type="button"
                class="inline-flex h-10 shrink-0 items-center justify-center rounded-xl border border-emerald-400/30 bg-emerald-400/15 px-4 text-sm font-semibold text-emerald-50 transition hover:bg-emerald-400/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300"
                @click="copyKey"
              >
                {{ copied ? "Скопировано" : "Скопировать" }}
              </button>
            </div>
          </div>
        </div>

        <div class="glass-panel mt-4 overflow-hidden">
          <div class="flex items-center justify-between gap-3 border-b border-white/5 px-5 py-4 sm:px-6">
            <div>
              <h2 class="text-base font-semibold text-white sm:text-lg">Созданные ключи</h2>
              <p class="mt-0.5 text-xs text-slate-400 sm:text-sm">
                Всего: {{ keys.length }} · активных: {{ keys.filter((key) => key.active).length }}
              </p>
            </div>
            <button
              type="button"
              :disabled="loading"
              class="inline-flex h-10 items-center rounded-xl border border-white/10 bg-white/5 px-3.5 text-sm font-medium text-slate-200 transition hover:border-sky-400/40 hover:bg-sky-400/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400/60 disabled:cursor-wait disabled:opacity-60"
              @click="loadKeys"
            >
              {{ loading ? "Обновляем…" : "Обновить" }}
            </button>
          </div>

          <div v-if="!keys.length && !loading" class="px-5 py-10 text-center text-sm text-slate-400 sm:px-6">
            Ключей пока нет. Создайте первый ключ в форме выше.
          </div>

          <div v-else class="overflow-x-auto">
            <table class="min-w-full text-left text-sm">
              <thead class="text-[10px] uppercase tracking-[0.16em] text-slate-500">
                <tr class="border-b border-white/5">
                  <th scope="col" class="px-5 py-3 font-semibold sm:px-6">Название</th>
                  <th scope="col" class="px-4 py-3 font-semibold">Ключ</th>
                  <th scope="col" class="px-4 py-3 font-semibold">Создан</th>
                  <th scope="col" class="px-4 py-3 font-semibold">Использован</th>
                  <th scope="col" class="px-4 py-3 font-semibold">Статус</th>
                  <th scope="col" class="px-4 py-3 font-semibold sm:px-6"></th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="key in keys"
                  :key="key.id"
                  class="border-b border-white/5 last:border-0"
                  :class="key.active ? '' : 'opacity-55'"
                >
                  <td class="px-5 py-3.5 font-medium text-white sm:px-6">{{ key.name }}</td>
                  <td class="px-4 py-3.5 font-mono text-xs text-slate-300">
                    {{ key.key_prefix }}…
                  </td>
                  <td class="whitespace-nowrap px-4 py-3.5 text-slate-400">
                    {{ formatDate(key.created_at) }}
                  </td>
                  <td class="whitespace-nowrap px-4 py-3.5 text-slate-400">
                    {{ formatDate(key.last_used_at) }}
                  </td>
                  <td class="whitespace-nowrap px-4 py-3.5">
                    <span
                      v-if="key.active"
                      class="inline-flex items-center rounded-full border border-emerald-400/25 bg-emerald-400/10 px-2.5 py-1 text-xs font-medium text-emerald-200"
                    >
                      Активен
                    </span>
                    <span
                      v-else
                      class="inline-flex items-center rounded-full border border-white/10 bg-white/[0.04] px-2.5 py-1 text-xs font-medium text-slate-400"
                    >
                      Отозван
                    </span>
                  </td>
                  <td class="px-4 py-3.5 text-right sm:px-6">
                    <button
                      v-if="key.active"
                      type="button"
                      :disabled="revokingId === key.id"
                      class="inline-flex h-9 items-center rounded-lg border border-rose-400/25 bg-rose-400/10 px-3 text-xs font-medium text-rose-200 transition hover:bg-rose-400/20 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300 disabled:cursor-wait disabled:opacity-60"
                      @click="submitRevoke(key)"
                    >
                      {{ revokingId === key.id ? "Отзываем…" : "Отозвать" }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </main>

    <footer class="mt-10 border-t border-white/5 pt-6 text-xs text-slate-500">
      {{ appConfig.appName }} · управление ключами приватного API
    </footer>
  </div>
</template>
