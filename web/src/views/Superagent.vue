<script setup lang="ts">
import { computed, h, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  NButton,
  NCard,
  NDataTable,
  NEmpty,
  NForm,
  NFormItem,
  NGrid,
  NGridItem,
  NInput,
  NList,
  NListItem,
  NModal,
  NSelect,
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
  type SuperagentCandidate,
  type SuperagentEval,
  type SuperagentPolicy,
  type Project,
  type SuperagentRouteDecision,
  type SuperagentRouterInfo,
  type SuperagentSource,
  type SuperagentThread,
  type SuperagentThreadDetail,
  type SuperagentTicket,
  type SuperagentTicketDetail,
} from "../api";

const message = useMessage();
const router = useRouter();
const tab = ref("overview");
const loading = ref(false);
const tickets = ref<SuperagentTicket[]>([]);
const sources = ref<SuperagentSource[]>([]);
const projects = ref<Project[]>([]);
const threads = ref<SuperagentThread[]>([]);
const evals = ref<SuperagentEval[]>([]);
const attentions = ref<SuperagentAttention[]>([]);
const policy = ref<SuperagentPolicy | null>(null);
const selectedTicket = ref<SuperagentTicketDetail | null>(null);
const selectedThread = ref<SuperagentThreadDetail | null>(null);
const answerText = ref("");
const showSource = ref(false);
const sourceSaving = ref(false);
const sourceForm = ref({
  name: "",
  repo: "",
  project: "",
  worktreeRoot: "",
  allowed: "",
  unlistedInferred: true,
  priority: "0",
});
const policyMode = ref("observe");
const policyRules = ref("[]");
const policySaving = ref(false);
const routerInfo = ref<SuperagentRouterInfo | null>(null);
const candidates = ref<SuperagentCandidate[]>([]);
const routeDecisions = ref<SuperagentRouteDecision[]>([]);
const routerBusy = ref(false);
let routerTimer: number | undefined;
let routerEvents: EventSource | undefined;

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

onMounted(() => {
  load();
  if (typeof EventSource !== "undefined") {
    routerEvents = new EventSource("/api/v1/superagent/stream");
    routerEvents.addEventListener("router", (event) => {
      try {
        const snapshot = JSON.parse((event as MessageEvent).data);
        if (snapshot.delta) {
          const current = routerInfo.value;
          if (current) {
            current.messages = [...current.messages, ...(snapshot.messages || [])];
            current.session = snapshot.session;
            routerInfo.value = { ...current };
          } else {
            routerInfo.value = {
              session: snapshot.session,
              messages: snapshot.messages || [],
            };
          }
        } else {
          routerInfo.value = {
            session: snapshot.session,
            messages: snapshot.messages || [],
          };
        }
        candidates.value = snapshot.candidates || [];
        routeDecisions.value = snapshot.route_decisions || [];
      } catch {
        /* ignore malformed frame */
      }
    });
  } else {
    routerTimer = window.setInterval(loadRouter, 5000);
  }
});

onBeforeUnmount(() => {
  if (routerTimer) window.clearInterval(routerTimer);
  if (routerEvents) routerEvents.close();
});

async function loadRouter() {
  try {
    const [router, candidateList, decisionList] = await Promise.all([
      api.superagentRouter(),
      api.superagentCandidates(),
      api.superagentRouteDecisions(),
    ]);
    routerInfo.value = router;
    candidates.value = candidateList;
    routeDecisions.value = decisionList;
  } catch {
    /* transient API error; next tick retries */
  }
}

async function load() {
  loading.value = true;
  try {
    const [
      ticketList,
      sourceList,
      attentionList,
      policyInfo,
      threadList,
      evalList,
      projectList,
    ] = await Promise.all([
      api.superagentTickets(),
      api.superagentSources(),
      api.superagentAttentions(),
      api.superagentPolicy(),
      api.superagentThreads(),
      api.superagentEvals(),
      api.projects(),
    ]);
    tickets.value = ticketList;
    sources.value = sourceList;
    attentions.value = attentionList;
    policy.value = policyInfo;
    policyMode.value = policyInfo.mode;
    policyRules.value = JSON.stringify(policyInfo.rules || [], null, 2);
    threads.value = threadList;
    evals.value = evalList;
    projects.value = projectList;
    const [router, candidateList, decisionList] = await Promise.all([
      api.superagentRouter(),
      api.superagentCandidates(),
      api.superagentRouteDecisions(),
    ]);
    routerInfo.value = router;
    candidates.value = candidateList;
    routeDecisions.value = decisionList;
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

async function runAssignment(assignmentId: string) {
  try {
    await api.superagentRunAssignment(assignmentId);
    message.success("Executor 已启动");
    if (selectedTicket.value) await showTicket(selectedTicket.value.ticket.id);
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

async function createSource() {
  if (!sourceForm.value.name.trim() || !sourceForm.value.repo.trim()) {
    message.warning("请填写 source 名称与 repo");
    return;
  }
  if (!sourceForm.value.project.trim()) {
    message.warning("请选择 Executor project（先在“项目”页创建）");
    return;
  }
  sourceSaving.value = true;
  try {
    const config: Record<string, unknown> = {
      repo: sourceForm.value.repo.trim(),
      project: sourceForm.value.project.trim(),
      channel_dry_run: true,
    };
    if (sourceForm.value.worktreeRoot.trim()) {
      config.worktree_root = sourceForm.value.worktreeRoot.trim();
    }
    config.candidate_priority = Number(sourceForm.value.priority || 0);
    await api.createSuperagentSource({
      kind: "github",
      name: sourceForm.value.name.trim(),
      config,
      allowed: sourceForm.value.allowed
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
      bots: [],
      admission: sourceForm.value.unlistedInferred
        ? { unlisted: "inferred" }
        : {},
    });
    showSource.value = false;
    message.success("Source 已创建");
    await load();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    sourceSaving.value = false;
  }
}

async function savePolicy() {
  let rules: Array<Record<string, unknown>>;
  try {
    rules = JSON.parse(policyRules.value);
    if (!Array.isArray(rules)) throw new Error("rules must be a JSON array");
  } catch (err) {
    message.error(`rules JSON 无效: ${err instanceof Error ? err.message : String(err)}`);
    return;
  }
  policySaving.value = true;
  try {
    policy.value = await api.updateSuperagentPolicy(policyMode.value, rules);
    message.success(`Policy v${policy.value.version} 已发布`);
    await load();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    policySaving.value = false;
  }
}

async function runRouter() {
  routerBusy.value = true;
  try {
    const result = await api.superagentRunRouter();
    message.success(`Main Session 处理 ${result.results.length} 个候选`);
    await load();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    routerBusy.value = false;
  }
}

async function runPasses() {
  routerBusy.value = true;
  try {
    const result = await api.superagentRunPasses();
    message.success(`Passes 执行 ${result.results.length} 个 effect`);
    await load();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    routerBusy.value = false;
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
      <NTabPane name="overview" tab="概览">
        <NGrid :cols="4" :x-gap="12" style="margin-bottom: 16px">
          <NGridItem><NCard size="small"><NStatistic label="进行中的 Ticket" :value="openTickets.length" /></NCard></NGridItem>
          <NGridItem><NCard size="small"><NStatistic label="需要人" :value="personTickets.length" /></NCard></NGridItem>
          <NGridItem><NCard size="small"><NStatistic label="待处理问题" :value="attentions.length" /></NCard></NGridItem>
          <NGridItem><NCard size="small"><NStatistic label="来源" :value="sources.length" /></NCard></NGridItem>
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

      <NTabPane name="source" tab="来源">
        <div style="display: flex; justify-content: flex-end; margin-bottom: 12px">
          <NButton type="primary" @click="showSource = true">新建 Source</NButton>
        </div>
        <NEmpty v-if="!sources.length" description="还没有 Source" />
        <NList v-else bordered>
          <NListItem v-for="source in sources" :key="source.id">
            <div style="display: flex; justify-content: space-between; gap: 12px">
              <div>
                <b>{{ source.name }}</b>
                <div class="mono" style="opacity: .6">{{ source.kind }} · {{ source.id }}</div>
                <div style="font-size: 12px; opacity: .8; margin-top: 4px; line-height: 1.9">
                  <span>repo: <b>{{ source.config?.repo || "—" }}</b></span>
                  <span style="margin-left: 12px">项目: <b>{{ source.config?.project || "—" }}</b></span>
                  <span style="margin-left: 12px">worktree: <b>{{ source.config?.worktree_root || "默认" }}</b></span>
                  <span style="margin-left: 12px">优先级: <b>{{ source.config?.candidate_priority ?? 0 }}</b></span>
                  <span style="margin-left: 12px">dry-run: <b>{{ source.config?.channel_dry_run ? "是" : "否" }}</b></span>
                  <span style="margin-left: 12px">allowlist: <b>{{ (source.allowed || []).join(", ") || "不自动受理" }}</b></span>
                </div>
              </div>
            </div>
          </NListItem>
        </NList>
      </NTabPane>

      <NTabPane name="trigger" tab="触发">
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

      <NTabPane name="router" tab="路由">
        <NSpace style="margin-bottom: 12px">
          <NButton type="primary" :loading="routerBusy" @click="runRouter">
            运行 Main Session
          </NButton>
          <NButton :loading="routerBusy" @click="runPasses">运行 Passes</NButton>
          <NButton @click="load">刷新</NButton>
        </NSpace>
        <NCard v-if="routerInfo" size="small" title="Main Session">
          <div style="display: flex; gap: 16px; font-size: 13px; margin-bottom: 10px">
            <span class="mono">{{ routerInfo.session.id }}</span>
            <NTag size="small">{{ routerInfo.session.status }}</NTag>
            <span>messages: {{ routerInfo.messages.length }}</span>
          </div>
          <NList bordered size="small" style="max-height: 300px; overflow: auto">
            <NListItem v-for="item in routerInfo.messages.slice().reverse()" :key="item.id">
              <NTag size="small" :type="item.role === 'assistant' ? 'info' : 'default'">
                {{ item.role }}
              </NTag>
              <div class="mono" style="white-space: pre-wrap; margin-top: 6px">
                {{ item.content || pretty(item.payload) }}
              </div>
            </NListItem>
          </NList>
        </NCard>
        <NCard size="small" title="Candidates" style="margin-top: 16px">
          <NDataTable
            :columns="[
              { title: 'Candidate', key: 'id' },
              { title: '状态', key: 'state', width: 100 },
              { title: 'Priority', key: 'priority', width: 90 },
              { title: 'Effective', key: 'effective_priority', width: 100 },
              { title: 'Strength', key: 'strength', width: 100 },
              { title: 'Trigger', key: 'trigger_id' },
              { title: 'Created', key: 'created_at', width: 180 },
            ]"
            :data="candidates"
            size="small"
            :pagination="{ pageSize: 10 }"
          />
        </NCard>
        <NCard size="small" title="Route Decisions" style="margin-top: 16px">
          <NDataTable
            :columns="[
              { title: 'Kind', key: 'kind', width: 100 },
              { title: 'Candidate', key: 'candidate_id' },
              { title: 'Ticket', key: 'ticket_id' },
              { title: 'Reason', key: 'reason' },
              { title: 'Time', key: 'created_at', width: 180 },
            ]"
            :data="routeDecisions"
            size="small"
            :pagination="{ pageSize: 10 }"
          />
        </NCard>
      </NTabPane>

      <NTabPane name="eval" tab="Eval">
        <NDataTable :columns="evalColumns" :data="evals" size="small" :pagination="{ pageSize: 20 }" />
      </NTabPane>

      <NTabPane name="execution" tab="执行">
        <NCard size="small" title="Tickets">
          <NDataTable :columns="ticketColumns" :data="tickets" size="small" :pagination="{ pageSize: 20 }" />
        </NCard>
        <NCard v-if="selectedTicket" size="small" style="margin-top: 16px">
          <template #header>
            <NSpace align="center">
              <span>{{ selectedTicket.ticket.title }}</span>
              <NTag size="small" :type="selectedTicket.ticket.state === 'open' ? 'info' : 'default'">
                {{ selectedTicket.ticket.state }}
              </NTag>
              <NTag size="small" type="warning">{{ selectedTicket.ticket.stage }}</NTag>
            </NSpace>
          </template>
          <div style="font-size: 12px; opacity: .75; line-height: 1.9">
            <div>ID: <span class="mono">{{ selectedTicket.ticket.id }}</span></div>
            <div>
              创建 {{ new Date(selectedTicket.ticket.created_at).toLocaleString() }}
              <span v-if="selectedTicket.ticket.ended_at">
                · 结束 {{ new Date(selectedTicket.ticket.ended_at).toLocaleString() }}
              </span>
              <span v-if="selectedTicket.ticket.outcome"> · 结果 {{ selectedTicket.ticket.outcome }}</span>
            </div>
          </div>
          <div class="stat-label" style="margin-top: 12px">Assignments</div>
          <NDataTable
            :columns="[
              { title: 'Assignment', key: 'id' },
              { title: '状态', key: 'state', width: 100 },
              {
                title: 'Executor Thread',
                key: 'executor_thread_id',
                render: (row: { executor_thread_id?: string | null }) =>
                  row.executor_thread_id
                    ? h(
                        NButton,
                        {
                          text: true,
                          type: 'primary',
                          onClick: () => router.push(`/threads/${row.executor_thread_id}`),
                        },
                        { default: () => row.executor_thread_id },
                      )
                    : '—',
              },
              {
                title: '操作',
                key: 'actions',
                width: 120,
                render: (row: { id: string; state: string }) =>
                  h(
                    NButton,
                    {
                      size: 'tiny',
                      type: 'primary',
                      disabled: row.state !== 'running',
                      onClick: () => runAssignment(row.id),
                    },
                    { default: () => '运行' },
                  ),
              },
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

      <NTabPane name="settings" tab="设置">
        <NCard size="small" title="Policy">
          <NSpace align="center" style="margin-bottom: 12px">
            <NSelect
              v-model:value="policyMode"
              :options="[
                { label: 'off', value: 'off' },
                { label: 'observe', value: 'observe' },
                { label: 'auto', value: 'auto' },
              ]"
              style="width: 160px"
            />
            <NButton type="primary" :loading="policySaving" @click="savePolicy">
              发布新 Policy
            </NButton>
            <span style="opacity: .6">当前 v{{ policy?.version }}</span>
          </NSpace>
          <div class="stat-label">路由规则（高级）：JSON 数组，每项含 id/keywords</div>
          <NInput v-model:value="policyRules" type="textarea" :rows="10" class="mono" />
          <div style="margin-top: 10px; font-size: 12px; opacity: .7">
            模式 {{ policy?.mode }} · v{{ policy?.version }} · {{ (policy?.rules || []).length }} 条规则
          </div>
        </NCard>
        <NCard size="small" title="Sources" style="margin-top: 16px">
          <NDataTable
            :columns="[
              { title: 'Name', key: 'name' },
              { title: 'Kind', key: 'kind', width: 110 },
              { title: 'Allowlist', key: 'allowed' },
              { title: 'ID', key: 'id' },
            ]"
            :data="sources"
            size="small"
            :pagination="false"
          />
        </NCard>
      </NTabPane>
    </NTabs>

    <NModal v-model:show="showSource" preset="card" title="新建 GitHub Source" style="width: 620px">
      <NForm label-placement="top">
        <NFormItem label="Source 名称">
          <NInput v-model:value="sourceForm.name" placeholder="owner/repo" />
        </NFormItem>
        <NFormItem label="GitHub repo">
          <NInput v-model:value="sourceForm.repo" placeholder="owner/repo" />
        </NFormItem>
        <NFormItem label="Executor project">
          <NSelect
            v-model:value="sourceForm.project"
            :options="projects.map((p) => ({ label: p.name, value: p.name }))"
            placeholder="选择任务要执行的项目"
            clearable
          />
        </NFormItem>
        <NFormItem label="Worktree root（可选）">
          <NInput v-model:value="sourceForm.worktreeRoot" placeholder="例如 E:/work/trees（可留空）" />
        </NFormItem>
        <NFormItem label="Candidate priority（0–100）">
          <NInput v-model:value="sourceForm.priority" placeholder="0" />
        </NFormItem>
        <NFormItem label="Allowlist（逗号分隔）">
          <NInput v-model:value="sourceForm.allowed" placeholder="alice, bob（留空 = 不自动受理）" />
        </NFormItem>
        <NFormItem label="未列出的用户按 inferred 候选处理">
          <NSelect
            v-model:value="sourceForm.unlistedInferred"
            :options="[
              { label: '是（auto 模式才接单）', value: true },
              { label: '否（直接忽略）', value: false },
            ]"
          />
        </NFormItem>
      </NForm>
      <template #footer>
        <NSpace justify="end">
          <NButton @click="showSource = false">取消</NButton>
          <NButton type="primary" :loading="sourceSaving" @click="createSource">创建</NButton>
        </NSpace>
      </template>
    </NModal>
  </div>
</template>
