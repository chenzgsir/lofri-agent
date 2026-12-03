<script setup lang="ts">
import { computed, h, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  NAlert,
  NButton,
  NCard,
  NCheckbox,
  NDataTable,
  NEmpty,
  NInput,
  NInputNumber,
  NList,
  NListItem,
  NModal,
  NResult,
  NSpace,
  NSpin,
  NTabPane,
  NTabs,
  NTag,
  NTimeline,
  NTimelineItem,
  useMessage,
} from "naive-ui";
import {
  api,
  openThreadStream,
  type Approval,
  type Artifact,
  type EventItem,
  type GitHubReviewResult,
  type ReviewArtifact,
  type ReviewComment,
  type Step,
  type ThreadDetail,
} from "../api";
import MarkdownText from "../components/MarkdownText.vue";

const route = useRoute();
const router = useRouter();
const message = useMessage();
const threadId = computed(() => String(route.params.id));
const detail = ref<ThreadDetail | null>(null);
const events = ref<EventItem[]>([]);
const loading = ref(true);
const error = ref("");
const busy = ref("");
const tab = ref("timeline");
const showPreview = ref(false);
const previewName = ref("");
const previewContent = ref("");
const reviewResult = ref<ReviewArtifact | null>(null);
const githubRepo = ref("");
const githubPr = ref<number | null>(null);
const githubInline = ref(false);
const githubBusy = ref(false);
const githubResult = ref<GitHubReviewResult | null>(null);
const githubError = ref("");

const reviewColumns = [
  {
    title: "级别",
    key: "severity",
    width: 90,
    render: (row: ReviewComment) =>
      h(
        NTag,
        { size: "small", type: severityType(row.severity) },
        { default: () => row.severity },
      ),
  },
  {
    title: "位置",
    key: "file",
    width: 170,
    render: (row: ReviewComment) =>
      `${row.file}${row.line ? `:${row.line}` : ""}`,
  },
  { title: "问题", key: "message" },
  {
    title: "建议",
    key: "suggestion",
    render: (row: ReviewComment) => row.suggestion || "—",
  },
];

let source: EventSource | null = null;
let reloadTimer: number | undefined;

const terminal = computed(() =>
  ["COMPLETED", "FAILED", "CANCELLED"].includes(detail.value?.status ?? ""),
);
const canRun = computed(() => detail.value?.status === "PENDING");
const canRecover = computed(
  () => detail.value?.status === "RUNNING" && detail.value?.run?.state !== "running",
);
const canCancel = computed(() => !!detail.value && !terminal.value);
const pendingApprovals = computed(
  () => detail.value?.approvals.filter((item) => item.status === "pending") ?? [],
);

const TIMELINE_LIMIT = 300;
const showAllEvents = ref(false);
const visibleEvents = computed(() =>
  showAllEvents.value ? events.value : events.value.slice(-TIMELINE_LIMIT),
);

const stepColumns = [
  { title: "步骤", key: "step_no", width: 70 },
  { title: "尝试", key: "attempt", width: 70 },
  { title: "阶段", key: "phase", width: 90 },
  {
    title: "状态",
    key: "status",
    width: 120,
    render: (row: Step) =>
      h(
        NTag,
        { size: "small", type: row.status === "succeeded" ? "success" : row.status === "interrupted" ? "warning" : "error" },
        { default: () => row.status },
      ),
  },
  { title: "开始", key: "started_at", width: 190 },
  { title: "结束", key: "ended_at", width: 190 },
];

onMounted(() => {
  load();
  watch(threadId, load);
});

onBeforeUnmount(() => {
  source?.close();
  if (reloadTimer) window.clearTimeout(reloadTimer);
});

async function load() {
  loading.value = true;
  error.value = "";
  source?.close();
  try {
    const [thread, eventList] = await Promise.all([
      api.thread(threadId.value),
      api.events(threadId.value, 0, 1000),
    ]);
    detail.value = thread;
    await loadReview(thread);
    events.value = eventList;
    connect(eventList.length ? eventList[eventList.length - 1].seq : 0);
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

async function loadReview(thread: ThreadDetail) {
  const artifact = thread.artifacts.find((item) => item.name === "review.json");
  if (!artifact) {
    reviewResult.value = null;
    return;
  }
  try {
    const text = await api.artifactText(artifact.id);
    reviewResult.value = JSON.parse(text.content) as ReviewArtifact;
  } catch {
    reviewResult.value = null;
  }
}

function connect(afterSeq: number) {
  source?.close();
  source = openThreadStream(threadId.value, afterSeq, {
    onEvent: (event) => {
      events.value.push(event);
      scheduleReload();
    },
    onDone: () => scheduleReload(120),
    onError: () => {
      /* EventSource reconnects; DB polling fills gaps on next load */
    },
  });
}

function scheduleReload(delay = 350) {
  if (reloadTimer) window.clearTimeout(reloadTimer);
  reloadTimer = window.setTimeout(async () => {
    try {
      detail.value = await api.thread(threadId.value);
      if (detail.value) await loadReview(detail.value);
    } catch {
      /* transient */
    }
  }, delay);
}

async function refreshAll() {
  await load();
}

async function runThread() {
  busy.value = "run";
  try {
    await api.runThread(threadId.value, { mode: "agent", max_steps: 12 });
    message.success("已启动 Worker");
    scheduleReload(250);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    busy.value = "";
  }
}

async function recoverThread() {
  busy.value = "recover";
  try {
    const result = await api.recover(threadId.value);
    message.success(`已恢复 ${result.recovered.length} 个线程`);
    scheduleReload(250);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    busy.value = "";
  }
}

async function cancelThread() {
  busy.value = "cancel";
  try {
    const result = await api.cancel(threadId.value);
    if (result.status === "CANCELLING") {
      message.info("已请求取消，当前模型调用结束后生效");
      pollCancel(0);
    } else {
      message.success("已取消");
      scheduleReload(250);
    }
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    busy.value = "";
  }
}

function pollCancel(attempt: number) {
  if (attempt >= 45) return;
  window.setTimeout(async () => {
    try {
      const next = await api.thread(threadId.value);
      detail.value = next;
      if (["COMPLETED", "FAILED", "CANCELLED"].includes(next.status)) {
        await load();
        return;
      }
    } catch {
      // keep polling: a transient fetch error should not strand the button
    }
    pollCancel(attempt + 1);
  }, 2000);
}

async function decideApproval(approval: Approval, decision: "approve" | "reject") {
  busy.value = "approval";
  try {
    await api.decideApproval(approval.id, decision, undefined, true);
    message.success(decision === "approve" ? "已批准，继续执行" : "已拒绝，交回模型处理");
    scheduleReload(300);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    busy.value = "";
  }
}

async function previewArtifact(artifact: Artifact) {
  try {
    const text = await api.artifactText(artifact.id);
    previewName.value = artifact.name;
    previewContent.value = text.content + (text.truncated ? "\n…[truncated]" : "");
    showPreview.value = true;
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

async function publishGithub(dryRun: boolean) {
  if (!githubRepo.value.trim() || !githubPr.value) {
    message.warning("请填写 owner/repo 与 PR 编号");
    return;
  }
  githubBusy.value = true;
  githubError.value = "";
  githubResult.value = null;
  try {
    githubResult.value = await api.publishGithubReview({
      thread_id: threadId.value,
      repo: githubRepo.value.trim(),
      pr: githubPr.value,
      inline: githubInline.value,
      dry_run: dryRun,
    });
    message.success(dryRun ? "已生成请求预览" : "已发布到 GitHub");
  } catch (err) {
    githubError.value = err instanceof Error ? err.message : String(err);
  } finally {
    githubBusy.value = false;
  }
}

function statusType(status: string) {
  if (status === "COMPLETED") return "success" as const;
  if (status === "FAILED" || status === "CANCELLED") return "error" as const;
  if (status === "RUNNING") return "info" as const;
  if (status === "WAITING_APPROVAL" || status === "WAITING_INPUT") return "warning" as const;
  return "default" as const;
}

function severityType(severity: string) {
  if (severity === "blocker") return "error" as const;
  if (severity === "major") return "warning" as const;
  return "info" as const;
}

function verdictType(verdict: string) {
  if (verdict === "approve") return "success" as const;
  if (verdict === "request_changes") return "error" as const;
  return "info" as const;
}

function verdictLabel(verdict: string) {
  if (verdict === "approve") return "Approve";
  if (verdict === "request_changes") return "Request changes";
  return "Comment";
}

function timelineType(type: string) {
  if (type.includes("failed") || type.includes("error")) return "error" as const;
  if (type.includes("interrupted") || type.includes("approval")) return "warning" as const;
  if (type.includes("completed") || type.includes("succeeded") || type.includes("result"))
    return "success" as const;
  return "info" as const;
}

function pretty(value: unknown) {
  try {
    return JSON.stringify(value ?? {}, null, 2);
  } catch {
    return String(value);
  }
}
</script>

<template>
  <div class="page">
    <div class="thread-head">
      <div style="min-width: 0">
        <NSpace align="center" style="margin-bottom: 6px">
          <NButton quaternary size="small" @click="router.back()">← 返回</NButton>
          <NTag v-if="detail" size="small" :type="statusType(detail.status)">
            {{ detail.status }}
          </NTag>
          <NTag v-if="detail?.run?.state && detail.run.state !== 'idle'" size="small">
            run: {{ detail.run.state }}
          </NTag>
        </NSpace>
        <h1 class="page-title" style="word-break: break-all">
          {{ detail?.title || "任务详情" }}
        </h1>
        <div v-if="detail" class="thread-meta">
          <span>项目：{{ detail.project_name }}</span>
          <span>尝试：{{ detail.attempt }}</span>
          <span>Tokens：{{ detail.used_tokens }}</span>
          <span>模型：{{ detail.run?.model || "—" }}</span>
          <span>创建：{{ new Date(detail.created_at).toLocaleString() }}</span>
        </div>
      </div>
      <NSpace>
        <NButton size="small" @click="refreshAll">刷新</NButton>
        <NButton v-if="canRun" type="primary" size="small" :loading="busy === 'run'" @click="runThread">
          运行
        </NButton>
        <NButton v-if="canRecover" type="warning" size="small" :loading="busy === 'recover'" @click="recoverThread">
          恢复
        </NButton>
        <NButton v-if="canCancel" type="error" size="small" :loading="busy === 'cancel'" @click="cancelThread">
          取消
        </NButton>
      </NSpace>
    </div>

    <NResult
      v-if="error"
      status="404"
      title="加载失败"
      :description="error"
    >
      <template #footer>
        <NButton @click="load">重试</NButton>
      </template>
    </NResult>

    <NSpin v-else :show="loading">
      <NAlert v-if="detail?.error" type="error" title="任务错误" style="margin-bottom: 14px">
        {{ detail.error }}
      </NAlert>
      <NAlert v-if="detail?.run?.error" type="warning" title="运行错误" style="margin-bottom: 14px">
        {{ detail.run.error }}
      </NAlert>
      <NAlert v-if="detail?.summary" type="success" title="结果摘要" style="margin-bottom: 14px">
        <MarkdownText :text="detail.summary" />
      </NAlert>

      <NCard v-if="reviewResult" size="small" title="评审结果" style="margin-bottom: 16px">
        <div style="display: flex; gap: 12px; align-items: flex-start; margin-bottom: 12px">
          <NTag :type="verdictType(reviewResult.verdict)">
            {{ verdictLabel(reviewResult.verdict) }}
          </NTag>
          <span style="font-size: 13px; line-height: 1.7">{{ reviewResult.summary }}</span>
        </div>
        <NDataTable
          :columns="reviewColumns"
          :data="reviewResult.comments"
          size="small"
          :pagination="false"
        />
        <div v-if="reviewResult.test_suggestions.length" style="margin-top: 14px">
          <div class="stat-label">测试建议</div>
          <ul style="margin: 6px 0 0 18px; font-size: 13px; line-height: 1.8">
            <li v-for="(tip, index) in reviewResult.test_suggestions" :key="index">{{ tip }}</li>
          </ul>
        </div>
      </NCard>

      <NCard v-if="reviewResult" size="small" title="发布到 GitHub" style="margin-bottom: 16px">
        <div style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center">
          <NInput v-model:value="githubRepo" placeholder="owner/repo" style="width: 230px" />
          <NInputNumber v-model:value="githubPr" :min="1" placeholder="PR #" style="width: 120px" />
          <NCheckbox v-model:checked="githubInline">行内评论</NCheckbox>
          <NButton size="small" :loading="githubBusy" @click="publishGithub(true)">
            预览请求
          </NButton>
          <NButton size="small" type="primary" :loading="githubBusy" @click="publishGithub(false)">
            发布 Review
          </NButton>
        </div>
        <NAlert v-if="githubError" type="error" style="margin-top: 10px">
          {{ githubError }}
        </NAlert>
        <div v-if="githubResult" style="margin-top: 10px">
          <a v-if="!githubResult.dry_run" :href="githubResult.url" target="_blank">
            打开 PR Review
          </a>
          <span v-else style="font-size: 12px; opacity: 0.7">
            dry-run：event={{ githubResult.event }}，未发送
          </span>
          <pre class="payload" style="max-height: 240px; overflow: auto; margin-top: 8px">{{
            pretty(githubResult.payload ?? githubResult)
          }}</pre>
        </div>
      </NCard>

      <NCard
        v-if="pendingApprovals.length"
        size="small"
        title="需要你的审批"
        style="margin-bottom: 16px"
      >
        <div
          v-for="approval in pendingApprovals"
          :key="approval.id"
          style="display: flex; flex-direction: column; gap: 8px; margin-bottom: 14px"
        >
          <div style="display: flex; align-items: center; gap: 8px">
            <NTag size="small" type="warning">{{ approval.request.risk || "risk" }}</NTag>
            <b class="mono">{{ approval.request.tool }}</b>
          </div>
          <pre class="payload" style="max-height: 160px; overflow: auto">{{
            pretty(approval.request.args)
          }}</pre>
          <div style="font-size: 12px; opacity: 0.65">{{ approval.request.reason }}</div>
          <NSpace>
            <NButton
              type="primary"
              size="small"
              :loading="busy === 'approval'"
              @click="decideApproval(approval, 'approve')"
            >
              批准并继续
            </NButton>
            <NButton
              size="small"
              :loading="busy === 'approval'"
              @click="decideApproval(approval, 'reject')"
            >
              拒绝
            </NButton>
          </NSpace>
        </div>
      </NCard>

      <div v-if="detail" class="detail-grid">
        <NCard size="small" title="执行时间线">
          <div class="timeline-head">
            <span>
              显示最近 {{ Math.min(events.length, TIMELINE_LIMIT) }} / {{ events.length }} 条事件
            </span>
            <NButton
              v-if="events.length > TIMELINE_LIMIT"
              size="tiny"
              quaternary
              @click="showAllEvents = !showAllEvents"
            >
              {{ showAllEvents ? `只看最近 ${TIMELINE_LIMIT} 条` : `显示全部 ${events.length} 条` }}
            </NButton>
          </div>
          <div class="timeline-wrap">
            <NTimeline v-if="events.length">
              <NTimelineItem
                v-for="event in visibleEvents"
                :key="event.seq"
                :type="timelineType(event.type)"
                :title="`#${event.seq}  ${event.type}`"
                :time="new Date(event.created_at).toLocaleTimeString()"
              >
                <div class="payload" style="max-height: 160px; overflow: auto">
                  {{ pretty(event.payload) }}
                </div>
              </NTimelineItem>
            </NTimeline>
            <NEmpty v-else description="暂无事件，点击“运行”开始" class="empty-pad" />
          </div>
        </NCard>

        <NCard size="small" title="状态与产物">
          <div style="display: flex; flex-direction: column; gap: 12px">
            <div>
              <div class="stat-label">目标</div>
              <div style="font-size: 13px; word-break: break-word">
                {{ String(detail.input?.goal ?? "—") }}
              </div>
            </div>
            <div>
              <div class="stat-label">步骤</div>
              <NDataTable
                :columns="stepColumns"
                :data="detail.steps"
                size="small"
                :pagination="false"
              />
            </div>
            <div>
              <div class="stat-label">产物</div>
              <NList v-if="detail.artifacts.length" size="small" bordered>
                <NListItem v-for="artifact in detail.artifacts" :key="artifact.id">
                  <div
                    style="display: flex; justify-content: space-between; gap: 10px; align-items: center"
                  >
                    <span
                      class="mono"
                      style="min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap"
                    >
                      {{ artifact.name }}
                      <span style="opacity: 0.55">({{ artifact.size_bytes ?? 0 }} B)</span>
                    </span>
                    <NSpace :size="6" style="flex-shrink: 0">
                      <NButton size="tiny" text @click="previewArtifact(artifact)">预览</NButton>
                      <a
                        :href="`/api/v1/artifacts/${artifact.id}`"
                        target="_blank"
                        style="font-size: 12px; white-space: nowrap"
                      >
                        下载
                      </a>
                    </NSpace>
                  </div>
                </NListItem>
              </NList>
              <NEmpty v-else description="暂无产物" />
            </div>
          </div>
        </NCard>
      </div>

      <NTabs v-if="detail" v-model:value="tab" type="line" style="margin-top: 18px">
        <NTabPane name="messages" tab="模型消息">
          <NEmpty v-if="!detail.messages.length" description="暂无消息" />
          <NCard
            v-for="(msg, index) in detail.messages"
            :key="index"
            size="small"
            style="margin-bottom: 10px"
          >
            <div style="display: flex; gap: 10px; align-items: center; margin-bottom: 6px">
              <NTag size="small" :type="msg.role === 'tool' ? 'warning' : 'info'">
                {{ msg.role }}
              </NTag>
              <span v-if="msg.tool_call_id" class="mono" style="opacity: 0.6">
                {{ msg.tool_call_id }}
              </span>
            </div>
            <pre v-if="msg.content" class="payload">{{ msg.content }}</pre>
            <pre v-if="msg.tool_calls?.length" class="payload">{{ pretty(msg.tool_calls) }}</pre>
          </NCard>
        </NTabPane>
        <NTabPane name="raw" tab="原始数据">
          <pre class="payload" style="max-height: 560px; overflow: auto">{{
            pretty({
              id: detail.id,
              status: detail.status,
              run: detail.run,
              steps: detail.steps,
            })
          }}</pre>
        </NTabPane>
      </NTabs>
      <NModal
        v-model:show="showPreview"
        preset="card"
        :title="previewName"
        style="width: 880px"
      >
        <pre class="payload" style="max-height: 60vh; overflow: auto">{{ previewContent }}</pre>
      </NModal>
    </NSpin>
  </div>
</template>
