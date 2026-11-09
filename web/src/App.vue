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
} from "naive-ui";
import { api, type Health } from "./api";

const route = useRoute();
const router = useRouter();
const dark = ref(localStorage.getItem("lofri-theme") !== "light");
const theme = computed(() => (dark.value ? darkTheme : null));
const health = ref<Health | null>(null);

const menu = [
  { label: "Superagent", key: "/superagent" },
  { label: "仪表盘", key: "/" },
  { label: "Sessions", key: "/threads" },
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

onMounted(async () => {
  try {
    health.value = await api.health();
  } catch {
    /* API may still be starting */
  }
});

function toggleTheme() {
  dark.value = !dark.value;
  localStorage.setItem("lofri-theme", dark.value ? "dark" : "light");
}
</script>

<template>
  <NConfigProvider :theme="theme">
    <NMessageProvider>
      <NDialogProvider>
        <NLayout has-sider style="height: 100vh">
          <NLayoutSider bordered width="228" style="position: relative">
            <div class="brand">
              <div class="logo">Lofri</div>
              <div class="tagline">local-first agent runtime</div>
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
                {{ dark ? "☀ 浅色主题" : "☾ 深色主题" }}
              </a>
              <a href="/api/docs" target="_blank">API 文档</a>
            </div>
          </NLayoutSider>
          <NLayoutContent content-style="height: 100vh; overflow: auto">
            <router-view />
          </NLayoutContent>
        </NLayout>
      </NDialogProvider>
    </NMessageProvider>
  </NConfigProvider>
</template>
