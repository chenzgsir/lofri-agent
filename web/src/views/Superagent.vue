<script setup lang="ts">
import { computed, h, onMounted, ref } from "vue";
import {
  NButton,
  NCard,
  NDataTable,
  NEmpty,
  NGrid,
  NGridItem,
  NInput,
  NList,
  NListItem,
  NSpace,
  NStatistic,
  NTabPane,
  NTabs,
  NTag,
  useMessage,
} from "naive-ui";
import {
  api,
  type SuperagentAttention,
  type SuperagentEval,
  type SuperagentPolicy,
  type SuperagentSource,
  type SuperagentThread,
  type SuperagentThreadDetail,
  type SuperagentTicket,
  type SuperagentTicketDetail,
} from "../api";

const message = useMessage();
const tab = ref("overview");
const loading = ref(false);
const tickets = ref<SuperagentTicket[]>([]);
const sources = ref<SuperagentSource[]>([]);
const threads = ref<SuperagentThread[]>([]);
const evals = ref<SuperagentEval[]>([]);
const attentions = ref<SuperagentAttention[]>([]);
const policy = ref<SuperagentPolicy | null>(null);
const selectedTicket = ref<SuperagentTicketDetail | null>(null);
const selectedThread = ref<SuperagentThreadDetail | null>(null);
const answerText = ref("");

const openTickets = computed(() => tickets.value.filter((item) => item.state === "open"));
const personTickets = computed(() =>
  openTickets.value.filter((item) => item.stage.startsWith("person/")),
);
const activeThreadId = computed(() => selectedThread.value?.thread.id ?? "");

const ticketColumns = [
  {
    title: "Ticket",
    key: "title",
    render: (row: SuperagentTicket) =>
      h("div", [
        h("div", { class: "cell-title" }, row.title),
        h("div", { class: "mono", style: "opacity:.5" }, row.id),
      ]),
  },
  {
    title: "状态",
    key: "state",
    width: 90,
    render: (row: SuperagentTicket) =>
      h(NTag, { size: "small", type: row.state === "open" ? "info" : "default" }, {
        default: () => row.state,
      }),
  },
  {
    title: "阶段",
    key: "stage",
    width: 160,
    render: (row: SuperagentTicket) =>
      h(NTag, { size: "small", type: stageType(row.stage) }, { default: () => row.stage }),
  },
  { title: "结果", key: "outcome", width: 120, render: (row: SuperagentTicket) => row.outcome || "—" },
  {
    title: "操作",
    key: "actions",
    width: 210,
    render: (row: SuperagentTicket) =>
      h(NSpace, { size: 6 }, {
        default: () => [
          h(
            NButton,
            { size: "tiny", onClick: () => showTicket(row.id) },
            { default: () => "详情" },
          ),
          h(
            NButton,
            {
              size: "tiny",
              type: "primary",
              disabled: row.state !== "open" || !row.stage.startsWith("person/"),
              onClick: () => retryTicket(row),
            },
            { default: () => "重试" },
          ),
          h(
            NButton,
            {
              size: "tiny",
              type: "error",
              disabled: row.state !== "open",
              onClick: () => stopTicket(row),
            },
            { default: () => "停止" },
          ),
        ],
      }),
  },
];

const evalColumns = [
  {
    title: "时间",
    key: "created_at",
    width: 190,
    render: (row: SuperagentEval) => new Date(row.created_at).toLocaleString(),
  },
  { title: "Decision", key: "decision", width: 110 },
  { title: "Strength", key: "strength", width: 100 },
  { title: "Rule", key: "matched_rules", width: 160, render: (row: SuperagentEval) => (row.matched_rules || []).join(", ") || "—" },
  { title: "原因", key: "reason" },
];

const attentionColumns = [
  { title: "问题", key: "question" },
  { title: "状态", key: "status", width: 100 },
  {
    title: "操作",
    key: "action",
    width: 150,
    render: (row: SuperagentAttention) =>
      h(NButton, { size: "tiny", type: "primary", onClick: () => answer(row) }, { default: () => "回答" }),
  },
];

onMounted(load);

async function load() {
  loading.value = true;
  try {
    const [ticketList, sourceList, attentionList, policyInfo, threadList, evalList] =
      await Promise.all([
        api.superagentTickets(),
        api.superagentSources(),
        api.superagentAttentions(),
        api.superagentPolicy(),
        api.superagentThreads(),
        api.superagentEvals(),
      ]);
    tickets.value = ticketList;
    sources.value = sourceList;
    attentions.value = attentionList;
    policy.value = policyInfo;
    threads.value = threadList;
    evals.value = evalList;
    if (!tickets.value.length) {
      selectedTicket.value = null;
    }
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

async function showTicket(id: string) {
  try {
    selectedTicket.value = await api.superagentTicket(id);
    tab.value = "execution";
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

async function showThread(id: string) {
  try {
    selectedThread.value = await api.superagentThread(id);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

async function retryTicket(ticket: SuperagentTicket) {
  try {
    await api.superagentRetry(ticket.id);
    message.success("已创建新的 Assignment");
    await load();
    await showTicket(ticket.id);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

async function stopTicket(ticket: SuperagentTicket) {
  try {
    await api.superagentStop(ticket.id);
    message.success("Ticket 已停止");
    await load();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

async function answer(attention: SuperagentAttention) {
  const text = answerText.value.trim();
  if (!text) {
    message.warning("请输入答案");
    return;
  }
  try {
    await api.superagentAnswer(attention.id, text);
    answerText.value = "";
    message.success("已回答");
    await load();
    if (selectedTicket.value) await showTicket(selectedTicket.value.ticket.id);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

function stageType(stage: string) {
  if (stage.startsWith("person/")) return "warning" as const;
  if (stage === "working" || stage === "working/queued") return "info" as const;
  if (stage === "idle") return "default" as const;
  return "success" as const;
}

function pretty(value: unknown) {
  return JSON.stringify(value ?? {}, null, 2);
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">Superagent</h1>
        <div class="page-sub">Source → Trigger → Eval → Ticket → Assignment；只显示需要人的事</div>
      </div>
      <NSpace>
        <NButton @click="load" :loading="loading">刷新</NButton>
      </NSpace>
    </div>

    <NTabs v-model:value="tab" type="line">
      <NTabPane name="overview" tab="Overview">
        <NGrid :cols="4" :x-gap="12" style="margin-bottom: 16px">
          <NGridItem><NCard size="small"><NStatistic label="Open Tickets" :value="openTickets.length" /></NCard></NGridItem>
          <NGridItem><NCard size="small"><NStatistic label="需要人" :value="personTickets.length" /></NCard></NGridItem>
          <NGridItem><NCard size="small"><NStatistic label="Open Attention" :value="attentions.length" /></NCard></NGridItem>
          <NGridItem><NCard size="small"><NStatistic label="Sources" :value="sources.length" /></NCard></NGridItem>
        </NGrid>
        <NCard size="small" title="需要你处理">
          <NEmpty v-if="!personTickets.length" description="当前没有需要人的 Ticket" />
          <NDataTable v-else :columns="ticketColumns" :data="personTickets" size="small" :pagination="false" />
        </NCard>
        <NCard size="small" title="待回答的问题" style="margin-top: 16px">
          <NDataTable
            v-if="attentions.length"
            :columns="attentionColumns"
            :data="attentions"
            size="small"
            :pagination="false"
          />
          <NEmpty v-else description="没有待回答问题" />
        </NCard>
      </NTabPane>

      <NTabPane name="source" tab="Source">
        <NEmpty v-if="!sources.length" description="还没有 Source" />
        <NList v-else bordered>
          <NListItem v-for="source in sources" :key="source.id">
            <div style="display: flex; justify-content: space-between; gap: 12px">
              <div>
                <b>{{ source.name }}</b>
                <div class="mono" style="opacity: .6">{{ source.kind }} · {{ source.id }}</div>
              </div>
              <pre class="payload" style="max-width: 50%; margin: 0">{{ pretty(source.config) }}</pre>
            </div>
          </NListItem>
        </NList>
      </NTabPane>

      <NTabPane name="trigger" tab="Trigger">
        <div style="display: grid; grid-template-columns: 320px 1fr; gap: 16px">
          <NCard size="small" title="Threads">
            <NList bordered>
              <NListItem v-for="thread in threads" :key="thread.id">
                <NButton text @click="showThread(thread.id)">
                  {{ thread.title }}
                </NButton>
                <div class="mono" style="opacity: .55">{{ thread.external_key }}</div>
              </NListItem>
            </NList>
            <NEmpty v-if="!threads.length" description="暂无 Thread" />
          </NCard>
          <NCard size="small" :title="selectedThread ? selectedThread.thread.title : '选择一个 Thread'">
            <template v-if="selectedThread">
              <div class="stat-label">Triggers</div>
              <NList bordered size="small">
                <NListItem v-for="trigger in selectedThread.triggers" :key="trigger.id">
                  <b>{{ trigger.kind }}</b>
                  <span style="opacity: .6; margin-left: 8px">{{ trigger.actor || "—" }}</span>
                  <pre class="payload" style="max-height: 100px; overflow: auto">{{ pretty(trigger.payload) }}</pre>
                </NListItem>
              </NList>
              <div class="stat-label" style="margin-top: 14px">Evals</div>
              <NDataTable :columns="evalColumns" :data="selectedThread.evals" size="small" :pagination="false" />
            </template>
            <NEmpty v-else description="从左侧选择 Thread" />
          </NCard>
        </div>
      </NTabPane>

      <NTabPane name="eval" tab="Eval">
        <NDataTable :columns="evalColumns" :data="evals" size="small" :pagination="{ pageSize: 20 }" />
      </NTabPane>

      <NTabPane name="execution" tab="Execution">
        <NCard size="small" title="Tickets">
          <NDataTable :columns="ticketColumns" :data="tickets" size="small" :pagination="{ pageSize: 20 }" />
        </NCard>
        <NCard v-if="selectedTicket" size="small" title="Ticket 详情" style="margin-top: 16px">
          <pre class="payload" style="max-height: 260px; overflow: auto">{{ pretty(selectedTicket.ticket) }}</pre>
          <div class="stat-label" style="margin-top: 12px">Assignments</div>
          <NDataTable
            :columns="[
              { title: 'Assignment', key: 'id' },
              { title: 'State', key: 'state', width: 100 },
              { title: 'Executor Thread', key: 'executor_thread_id' },
            ]"
            :data="selectedTicket.assignments"
            size="small"
            :pagination="false"
          />
          <div class="stat-label" style="margin-top: 12px">Attention</div>
          <NList v-if="selectedTicket.attentions.length" bordered size="small">
            <NListItem v-for="attention in selectedTicket.attentions" :key="attention.id">
              <b>{{ attention.question }}</b>
              <span style="margin-left: 8px; opacity: .6">{{ attention.status }}</span>
              <div v-if="attention.status === 'open'" style="display: flex; gap: 8px; margin-top: 8px">
                <NInput v-model:value="answerText" placeholder="输入回答" />
                <NButton type="primary" size="small" @click="answer(attention)">回答</NButton>
              </div>
            </NListItem>
          </NList>
          <NEmpty v-else description="没有 Attention" />
        </NCard>
      </NTabPane>

      <NTabPane name="settings" tab="Settings">
        <NCard size="small" title="Policy">
          <pre class="payload">{{ pretty(policy) }}</pre>
        </NCard>
        <NCard size="small" title="Sources" style="margin-top: 16px">
          <NDataTable
            :columns="[
              { title: 'Name', key: 'name' },
              { title: 'Kind', key: 'kind', width: 110 },
              { title: 'ID', key: 'id' },
            ]"
            :data="sources"
            size="small"
            :pagination="false"
          />
        </NCard>
      </NTabPane>
    </NTabs>
  </div>
</template>
