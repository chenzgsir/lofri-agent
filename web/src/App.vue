<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  NConfigProvider,
  NDialogProvider,
  NLayout,
  NLayoutContent,
  NLayoutSider,
  NMenu,
  NMessageProvider,
  NTag,
  darkTheme,
  dateZhCN,
  zhCN,
} from "naive-ui";
import { api, type Health } from "./api";
import { dark, simpleMode, toggleTheme } from "./uiMode";
import ModeSwitch from "./components/ModeSwitch.vue";

const route = useRoute();
const router = useRouter();
const theme = computed(() => (dark.value ? darkTheme : null));
const themeOverrides = {
  common: {
    primaryColor: "#2f6feb",
    primaryColorHover: "#4a84f0",
    primaryColorPressed: "#255bc4",
    primaryColorSuppl: "#4a84f0",
  },
};
const health = ref<Health | null>(null);

const menu = [
  { label: "Superagent", key: "/superagent" },
  { label: "仪表盘", key: "/dashboard" },
  { label: "任务", key: "/threads" },
  { label: "预评审", key: "/review" },
  { label: "审批", key: "/approvals" },
  { label: "项目", key: "/projects" },
  { label: "模型", key: "/models" },
];

const active = computed(() =>
  route.path.startsWith("/threads") ? "/threads" : route.path,
);

const llmLabel = computed(() => {
  const llm = health.value?.llm;
  if (!llm?.configured) return "LLM 未配置";
  return `${llm.provider} · ${llm.model}`;
});

function enhanceTabs() {
  document.querySelectorAll<HTMLElement>(".n-tabs-tab").forEach((el) => {
    const active = el.classList.contains("n-tabs-tab--active");
    el.setAttribute("role", "tab");
    el.setAttribute("aria-selected", active ? "true" : "false");
    el.setAttribute("tabindex", active ? "0" : "-1");
    if (el.dataset.a11yBound === "1") return;
    el.dataset.a11yBound = "1";
    el.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        el.click();
      }
    });
  });
}

onMounted(async () => {
  try {
    health.value = await api.health();
  } catch {
    /* API may still be starting */
  }
  enhanceTabs();
  new MutationObserver(enhanceTabs).observe(document.body, {
    childList: true,
    subtree: true,
    attributes: true,
    attributeFilter: ["class"],
  });
});
</script>

<template>
  <NConfigProvider :theme="theme" :theme-overrides="themeOverrides" :locale="zhCN" :date-locale="dateZhCN">
    <NMessageProvider>
      <NDialogProvider>
        <router-view v-if="simpleMode" />
        <NLayout v-else has-sider class="app-layout" :class="{ dark }" style="height: 100vh">
          <NLayoutSider bordered width="228" style="position: relative">
            <div class="brand">
              <div class="logo">Lofri</div>
              <div class="tagline">本地优先 Agent 运行时</div>
            </div>
            <NMenu
              :value="active"
              :options="menu"
              @update:value="(key: string) => router.push(key)"
            />
            <div class="sider-foot">
              <NTag size="small" :type="health?.llm?.configured ? 'success' : 'warning'">
                {{ llmLabel }}
              </NTag>
              <a href="#" @click.prevent="toggleTheme">
                {{ dark ? "浅色主题" : "深色主题" }}
              </a>
              <a href="/api/docs" target="_blank">API 文档</a>
            </div>
          </NLayoutSider>
          <NLayoutContent content-style="height: 100vh; overflow: auto">
            <div class="expert-bar">
              <ModeSwitch />
            </div>
            <router-view />
          </NLayoutContent>
        </NLayout>
      </NDialogProvider>
    </NMessageProvider>
  </NConfigProvider>
</template>
