<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import {
  NAlert,
  NButton,
  NCard,
  NDataTable,
  NForm,
  NFormItem,
  NInput,
  NSelect,
  NSpace,
  NTag,
  useMessage,
} from "naive-ui";
import { api, type LlmInfo, type ModelInfo, type Provider, type TestLlmResult } from "../api";

const message = useMessage();
const info = ref<LlmInfo | null>(null);
const providers = ref<Provider[]>([]);
const models = ref<ModelInfo[]>([]);
const provider = ref<string | null>(null);
const model = ref<string | null>(null);
const customModel = ref("");
const loading = ref(false);
const testing = ref(false);
const refreshing = ref(false);
const testResult = ref<TestLlmResult | null>(null);

const providerOptions = computed(() =>
  providers.value.map((item) => ({
    label: `${item.label} (${item.id})`,
    value: item.id,
  })),
);

const modelOptions = computed(() =>
  models.value.map((item) => ({
    label: item.known
      ? `${item.id} · ${item.context_window ? Math.round(item.context_window / 1000) + "k ctx" : ""}${item.tools ? " · tools" : ""}`
      : item.id,
    value: item.id,
  })),
);

const modelColumns = [
  { title: "模型", key: "id" },
  {
    title: "上下文",
    key: "context_window",
    render: (row: ModelInfo) => (row.context_window ? row.context_window.toLocaleString() : "—"),
  },
  {
    title: "最大输出",
    key: "max_output",
    render: (row: ModelInfo) => (row.max_output ? row.max_output.toLocaleString() : "—"),
  },
  {
    title: "工具",
    key: "tools",
    render: (row: ModelInfo) => (row.tools ? "✓" : "—"),
  },
  {
    title: "视觉",
    key: "vision",
    render: (row: ModelInfo) => (row.vision ? "✓" : "—"),
  },
  {
    title: "注册表",
    key: "known",
    render: (row: ModelInfo) => (row.known ? "known" : "custom"),
  },
];

onMounted(load);

async function load() {
  loading.value = true;
  try {
    const [infoValue, providerList] = await Promise.all([api.llm(), api.providers()]);
    info.value = infoValue;
    providers.value = providerList;
    provider.value = infoValue.provider ?? providerList[0]?.id ?? null;
    model.value = infoValue.model ?? null;
    if (provider.value) await loadModels(provider.value);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

async function loadModels(providerId: string, refresh = false) {
  refreshing.value = refresh;
  try {
    models.value = await api.models(providerId, refresh);
    if (!model.value || !models.value.some((item) => item.id === model.value)) {
      model.value = models.value[0]?.id ?? null;
    }
  } catch (err) {
    models.value = [];
    message.warning(err instanceof Error ? err.message : String(err));
  } finally {
    refreshing.value = false;
  }
}

function onProviderChange(value: string) {
  provider.value = value;
  testResult.value = null;
  loadModels(value);
}

async function applyModel() {
  if (!provider.value) return;
  const targetModel = provider.value === "custom" || provider.value === "scripted"
    ? customModel.value.trim() || model.value || undefined
    : model.value ?? undefined;
  try {
    info.value = await api.useLlm(provider.value, targetModel);
    message.success("已保存模型选择");
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

async function testConnection() {
  testing.value = true;
  testResult.value = null;
  try {
    testResult.value = await api.testLlm();
  } catch (err) {
    testResult.value = {
      ok: false,
      error: err instanceof Error ? err.message : String(err),
      latency_ms: 0,
      prompt_tokens: 0,
      completion_tokens: 0,
    };
  } finally {
    testing.value = false;
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">模型</h1>
        <div class="page-sub">选择厂商与模型；Key 只保留在服务端，不会下发到 Worker</div>
      </div>
      <NSpace>
        <NButton :loading="testing" @click="testConnection">测试连接</NButton>
        <NButton type="primary" @click="applyModel">使用该模型</NButton>
      </NSpace>
    </div>

    <NAlert v-if="testResult" :type="testResult.ok ? 'success' : 'error'" style="margin-bottom: 14px">
      <template v-if="testResult.ok">
        连接成功：{{ testResult.provider }} / {{ testResult.model }} · 延迟
        {{ testResult.latency_ms }}ms · tokens {{ testResult.prompt_tokens }}+{{
          testResult.completion_tokens
        }}
      </template>
      <template v-else>连接失败：{{ testResult.error }}</template>
    </NAlert>

    <div style="display: grid; grid-template-columns: 1.4fr 1fr; gap: 16px">
      <NCard size="small" title="选择">
        <NForm label-placement="top">
          <NFormItem label="厂商">
            <NSelect
              v-model:value="provider"
              :options="providerOptions"
              filterable
              @update:value="onProviderChange"
            />
          </NFormItem>
          <NFormItem v-if="provider !== 'custom' && provider !== 'scripted'" label="模型">
            <NSelect v-model:value="model" :options="modelOptions" filterable tag />
          </NFormItem>
          <NFormItem v-else label="模型（手动填写）">
            <NInput v-model:value="customModel" placeholder="例如 deepseek-v4.1-flash" />
          </NFormItem>
          <NSpace>
            <NButton
              v-if="provider && provider !== 'custom' && provider !== 'scripted'"
              size="small"
              :loading="refreshing"
              @click="loadModels(provider, true)"
            >
              从厂商拉取模型列表
            </NButton>
          </NSpace>
        </NForm>
      </NCard>

      <NCard size="small" title="当前生效">
        <div v-if="info?.configured" style="display: flex; flex-direction: column; gap: 8px; font-size: 13px">
          <div>
            <span class="stat-label">Provider</span>
            <div>{{ info.provider }} · {{ info.label }}</div>
          </div>
          <div>
            <span class="stat-label">Model</span>
            <div class="mono">{{ info.model }}</div>
          </div>
          <div>
            <span class="stat-label">Base URL</span>
            <div class="mono" style="word-break: break-all">{{ info.base_url || "—" }}</div>
          </div>
          <div>
            <span class="stat-label">Key</span>
            <div class="mono">
              {{ info.masked_key }} · {{ info.key_source }}
            </div>
          </div>
          <div>
            <span class="stat-label">来源</span>
            <div>{{ info.source }}</div>
          </div>
        </div>
        <NAlert v-else type="warning">{{ info?.error || "LLM 未配置" }}</NAlert>
      </NCard>
    </div>

    <NCard size="small" title="模型目录" style="margin-top: 16px">
      <NDataTable
        :columns="modelColumns"
        :data="models"
        size="small"
        :loading="refreshing"
        :pagination="{ pageSize: 12 }"
      />
    </NCard>
  </div>
</template>
