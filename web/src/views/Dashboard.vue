<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { NButton, NCard, NEmpty, NSpin, NTag } from "naive-ui";
import { api, type Approval, type Health, type ThreadSummary } from "../api";

const router = useRouter();
const threads = ref<ThreadSummary[]>([]);
const approvals = ref<Approval[]>([]);
const health = ref<Health | null>(null);
const loading = ref(true);
const error = ref("");

const active = computed(
  () => threads.value.filter((t) => t.status === "RUNNING").length,
);
const pending = computed(
  () => threads.value.filter((t) => t.status === "PENDING").length,
);
const completed = computed(
  () => threads.value.filter((t) => t.status === "COMPLETED").length,
);
const failed = computed(
  () => threads.value.filter((t) => t.status === "FAILED").length,
);
const pendingApprovals = computed(() => approvals.value.length);
const tokens = computed(() =>
  threads.value.reduce((sum, t) => sum + (t.used_tokens || 0), 0),
);
const recent = computed(() => threads.value.slice(0, 8));

onMounted(load);

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const [threadList, healthInfo, approvalList] = await Promise.all([
      api.threads({ limit: 200 }),
      api.health(),
      api.approvals("pending"),
    ]);
    threads.value = threadList;
    health.value = healthInfo;
    approvals.value = approvalList;
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

function statusType(status: string) {
  if (status === "COMPLETED") return "success" as const;
  if (status === "FAILED" || status === "CANCELLED") return "error" as const;
  if (status === "RUNNING") return "info" as const;
  if (status === "WAITING_APPROVAL" || status === "WAITING_INPUT") return "warning" as const;
  return "default" as const;
}

function fmtTime(value: string) {
  return new Date(value).toLocaleString();
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">仪表盘</h1>
        <div class="page-sub">本地持久化 Agent 运行时的实时状态</div>
      </div>
      <NButton type="primary" @click="router.push('/threads')">新建任务</NButton>
    </div>

    <NSpin :show="loading">
      <div v-if="error" style="margin-bottom: 16px">
        <NCard size="small">
          <span style="color: #d03050">加载失败：{{ error }}</span>
        </NCard>
      </div>

      <div class="stat-grid">
        <NCard size="small" :bordered="false" class="stat-card">
          <div class="stat-label">运行中</div>
          <div class="stat-value">{{ active }}</div>
        </NCard>
        <NCard size="small" :bordered="false" class="stat-card">
          <div class="stat-label">排队中</div>
          <div class="stat-value">{{ pending }}</div>
        </NCard>
        <NCard size="small" :bordered="false" class="stat-card">
          <div class="stat-label">已完成</div>
          <div class="stat-value">{{ completed }}</div>
        </NCard>
        <NCard size="small" :bordered="false" class="stat-card">
          <div class="stat-label">失败</div>
          <div class="stat-value">{{ failed }}</div>
        </NCard>
        <NCard
          size="small"
          :bordered="false"
          class="stat-card"
          style="cursor: pointer"
          @click="router.push('/approvals')"
        >
          <div class="stat-label">待审批</div>
          <div class="stat-value" :style="pendingApprovals ? 'color:#f0a020' : ''">
            {{ pendingApprovals }}
          </div>
        </NCard>
        <NCard size="small" :bordered="false" class="stat-card">
          <div class="stat-label">累计 Tokens</div>
          <div class="stat-value">{{ tokens.toLocaleString() }}</div>
        </NCard>
      </div>

      <div style="display: grid; grid-template-columns: 1.6fr 1fr; gap: 16px; margin-top: 18px">
        <NCard title="最近任务" size="small">
          <NEmpty v-if="!recent.length" description="还没有任务" class="empty-pad" />
          <div
            v-for="thread in recent"
            :key="thread.id"
            class="recent-row"
            @click="router.push(`/threads/${thread.id}`)"
          >
            <div>
              <div class="recent-title">{{ thread.title }}</div>
              <div class="recent-sub">
                {{ thread.project_name }} · {{ fmtTime(thread.created_at) }} ·
                {{ thread.used_tokens }} tokens
              </div>
            </div>
            <NTag size="small" :type="statusType(thread.status)">{{ thread.status }}</NTag>
          </div>
        </NCard>

        <NCard title="系统与模型" size="small">
          <div style="display: flex; flex-direction: column; gap: 10px; font-size: 13px">
            <div>
              <span style="opacity: 0.6">版本</span>
              <div class="mono">{{ health?.version }}</div>
            </div>
            <div>
              <span style="opacity: 0.6">Schema</span>
              <div class="mono">v{{ health?.schema_version }}</div>
            </div>
            <div>
              <span style="opacity: 0.6">数据库</span>
              <div class="mono" style="word-break: break-all">{{ health?.db }}</div>
            </div>
            <div>
              <span style="opacity: 0.6">模型</span>
              <div class="mono">
                {{ health?.llm.configured ? `${health?.llm.provider} / ${health?.llm.model}` : "未配置" }}
              </div>
              <div class="mono" style="opacity: 0.6">
                key: {{ health?.llm.masked_key || "-" }} · source: {{ health?.llm.key_source || "-" }}
              </div>
            </div>
            <NButton size="small" @click="router.push('/models')">切换模型</NButton>
          </div>
        </NCard>
      </div>
    </NSpin>
  </div>
</template>
