<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  NButton,
  NDrawer,
  NDrawerContent,
  NInput,
  NPopover,
  NSelect,
  useDialog,
  useMessage,
} from "naive-ui";
import {
  api,
  type Approval,
  type Health,
  type ModelInfo,
  type Project,
  type ProjectDetailResult,
  type ProjectFileNode,
  type Provider,
  type ThreadSummary,
} from "../api";
import { dark, toggleTheme } from "../uiMode";
import MarkdownText from "../components/MarkdownText.vue";
import ModeSwitch from "../components/ModeSwitch.vue";

const router = useRouter();
const message = useMessage();
const dialog = useDialog();

const health = ref<Health | null>(null);
const threads = ref<ThreadSummary[]>([]);
const approvals = ref<Approval[]>([]);
const projects = ref<Project[]>([]);
const loading = ref(true);

const text = ref("");
const sending = ref(false);
const answer = ref("");

const appendText = ref<Record<string, string>>({});
const appendBusy = ref<Record<string, boolean>>({});
const openAppend = ref<Record<string, boolean>>({});
const stopBusy = ref<Record<string, boolean>>({});

const STATUS_LABEL: Record<string, string> = {
  PENDING: "排队中",
  RUNNING: "进行中",
  WAITING_APPROVAL: "等你批准",
  WAITING_INPUT: "等你补充",
  SUSPENDED: "已暂停",
  COMPLETED: "已完成",
  FAILED: "失败",
  CANCELLED: "已取消",
};

const active = computed(() =>
  threads.value.filter((t) =>
    ["PENDING", "RUNNING", "WAITING_INPUT", "WAITING_APPROVAL"].includes(t.status),
  ),
);
const historyAll = computed(() =>
  threads.value.filter((t) => !["PENDING", "RUNNING"].includes(t.status)),
);
const historyCounts = computed(() => ({
  all: historyAll.value.length,
  done: historyAll.value.filter((t) => t.status === "COMPLETED").length,
  approval: historyAll.value.filter((t) =>
    ["WAITING_APPROVAL", "WAITING_INPUT"].includes(t.status),
  ).length,
  stuck: historyAll.value.filter((t) =>
    ["FAILED", "CANCELLED", "SUSPENDED"].includes(t.status),
  ).length,
}));
type HistoryFilter = "all" | "done" | "approval" | "stuck";
const historyFilter = ref<HistoryFilter>("all");
const historySearch = ref("");
const filteredHistory = computed(() => {
  const keyword = historySearch.value.trim().toLowerCase();
  return historyAll.value
    .filter((t) => {
      if (historyFilter.value === "done") return t.status === "COMPLETED";
      if (historyFilter.value === "approval")
        return ["WAITING_APPROVAL", "WAITING_INPUT"].includes(t.status);
      if (historyFilter.value === "stuck")
        return ["FAILED", "CANCELLED", "SUSPENDED"].includes(t.status);
      return true;
    })
    .filter((t) => {
      if (!keyword) return true;
      return `${t.title} ${t.project_name ?? ""} ${t.summary ?? ""}`
        .toLowerCase()
        .includes(keyword);
    });
});

const empty = computed(
  () =>
    !approvals.value.length &&
    !active.value.length &&
    !historyAll.value.length,
);
const modelShort = computed(() => {
  const llm = health.value?.llm;
  if (!llm?.configured) return "未配置";
  return llm.model || "自动";
});

function statusLabel(status: string) {
  return STATUS_LABEL[status] ?? status;
}

function statusClass(status: string) {
  if (status === "COMPLETED") return "done";
  if (status === "FAILED" || status === "CANCELLED") return "fail";
  if (status === "RUNNING") return "run";
  if (status === "WAITING_APPROVAL" || status === "WAITING_INPUT" || status === "SUSPENDED") return "wait";
  return "";
}

function resultLabel(status: string) {
  if (status === "FAILED") return "错误原因";
  if (status === "CANCELLED") return "取消原因";
  return "执行结果";
}

function plainSummary(text: string) {
  return text
    .replace(/\*\*/g, "")
    .replace(/`/g, "")
    .replace(/^[-*]\s+/gm, "· ");
}

function emptyText(status: string) {
  if (status === "FAILED") return "执行失败，详情里可查看错误与步骤。";
  if (status === "CANCELLED") return "任务已取消，详情里可查看中断位置。";
  if (status === "RUNNING" || status === "PENDING") return "正在执行，稍后刷新查看结果。";
  return "暂无摘要，点「详情」查看步骤与事件。";
}

function focusApproval(item: Approval) {
  const el = document.getElementById(`apv-${item.id}`);
  if (!el) return;
  el.scrollIntoView({ behavior: "smooth", block: "center" });
  el.classList.add("flash");
  window.setTimeout(() => el.classList.remove("flash"), 1400);
}

function onHistoryWheel(event: WheelEvent) {
  const el = event.currentTarget as HTMLElement;
  if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
  if (el.scrollWidth <= el.clientWidth) return;
  event.preventDefault();
  el.scrollLeft += event.deltaY;
}

function fillExample(value: string) {
  text.value = value;
}

function timeAgo(value: string) {
  const stamp = new Date(value).getTime();
  if (!Number.isFinite(stamp)) return "";
  const diff = Date.now() - stamp;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  return new Date(value).toLocaleDateString();
}

const selectedProject = ref("");
const projectDetailOpen = ref(false);
const projectDetailName = ref("");
const projectDetailData = ref<ProjectDetailResult | null>(null);

async function openProjectDetail(name: string) {
  projectDetailName.value = name;
  projectDetailOpen.value = true;
  projectDetailData.value = null;
  try {
    projectDetailData.value = await api.projectDetail(name);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
    projectDetailOpen.value = false;
  }
}

const flatFiles = computed(() => {
  const out: Array<{ key: string; name: string; dir: boolean; size: number | null; depth: number }> = [];
  const walk = (nodes: ProjectFileNode[], depth: number, prefix: string) => {
    for (const node of nodes) {
      const key = `${prefix}/${node.name}`;
      out.push({ key, name: node.name, dir: node.dir, size: node.size, depth });
      if (node.children?.length) walk(node.children, depth + 1, key);
    }
  };
  walk(projectDetailData.value?.files ?? [], 0, "");
  return out;
});

function fileSize(value: number | null) {
  if (value == null) return "";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

interface PendingFile {
  name: string;
  path: string;
  size: number;
  content_base64: string;
  preview: string;
}

const MAX_FILES = 40;
const MAX_BYTES = 25 * 1024 * 1024;
const pendingFiles = ref<PendingFile[]>([]);
const fileInput = ref<HTMLInputElement | null>(null);
const folderInput = ref<HTMLInputElement | null>(null);
const imageInput = ref<HTMLInputElement | null>(null);
const dragging = ref(false);
const readingFiles = ref(false);
const attachOpen = ref(false);

function pick(input: HTMLInputElement | null) {
  attachOpen.value = false;
  input?.click();
}

function toBase64(buffer: ArrayBuffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

async function addFiles(list: File[]) {
  if (!list.length) return;
  readingFiles.value = true;
  const next = [...pendingFiles.value];
  try {
    for (const file of list) {
      const path =
        (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
      if (next.some((item) => item.path === path && item.size === file.size)) continue;
      if (next.length >= MAX_FILES) {
        message.warning(`最多附加 ${MAX_FILES} 个文件`);
        break;
      }
      const total = next.reduce((sum, item) => sum + item.size, 0) + file.size;
      if (total > MAX_BYTES) {
        message.warning("附件总大小超过 25MB");
        break;
      }
      const data = await file.arrayBuffer();
      const base64 = toBase64(data);
      next.push({
        name: file.name,
        path,
        size: file.size,
        content_base64: base64,
        preview: file.type.startsWith("image/") ? `data:${file.type};base64,${base64}` : "",
      });
    }
    pendingFiles.value = next;
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    readingFiles.value = false;
  }
}

function onPick(event: Event) {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  input.value = "";
  void addFiles(files);
}

function removeFile(index: number) {
  pendingFiles.value = pendingFiles.value.filter((_, i) => i !== index);
}

function onPaste(event: ClipboardEvent) {
  const files = Array.from(event.clipboardData?.files ?? []);
  if (!files.length) return;
  event.preventDefault();
  void addFiles(files);
}

function onDrop(event: DragEvent) {
  dragging.value = false;
  void addFiles(Array.from(event.dataTransfer?.files ?? []));
}

const placeholder = computed(() =>
  selectedProject.value
    ? `在「${selectedProject.value}」里说要做的事…`
    : "说要做的事，比如「给我的项目加一个登录页，并补上测试」",
);

async function load(silent = false) {
  if (!silent) loading.value = true;
  try {
    const [h, t, a, p] = await Promise.all([
      api.health(),
      api.threads({ limit: 200 }),
      api.approvals("pending"),
      api.projects(),
    ]);
    health.value = h;
    threads.value = t;
    approvals.value = a;
    projects.value = p;
    if (selectedProject.value && !p.some((item) => item.name === selectedProject.value)) {
      selectedProject.value = "";
    }
  } catch (err) {
    if (!silent) message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

async function submit() {
  const hasFiles = pendingFiles.value.length > 0;
  const value = text.value.trim() || (hasFiles ? "请查看我附带的文件。" : "");
  if (!value || sending.value) return;
  sending.value = true;
  try {
    const result = await api.simpleCommand({
      text: value,
      mode: "auto",
      project: selectedProject.value || undefined,
      attachments: hasFiles
        ? pendingFiles.value.map(({ name, path, content_base64 }) => ({
            name,
            path,
            content_base64,
          }))
        : undefined,
    });
    if (result.kind === "answer") {
      answer.value = result.answer || "（没有返回内容）";
    } else {
      answer.value = "";
      text.value = "";
      pendingFiles.value = [];
      message.success(
        result.run_error
          ? `任务已建：${result.title}（启动失败：${result.run_error}）`
          : `已开始：${result.title}`,
      );
    }
    await load(true);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    sending.value = false;
  }
}

function toggleAppend(id: string) {
  openAppend.value = { ...openAppend.value, [id]: !openAppend.value[id] };
}

async function append(thread: ThreadSummary) {
  const value = (appendText.value[thread.id] || "").trim();
  if (!value || appendBusy.value[thread.id]) return;
  appendBusy.value = { ...appendBusy.value, [thread.id]: true };
  try {
    const result = await api.appendToThread(thread.id, value);
    appendText.value = { ...appendText.value, [thread.id]: "" };
    const label =
      result.state === "steered"
        ? "已同步给正在运行的任务"
        : result.state === "started"
          ? "已继续执行"
          : "已记录（任务已结束，如需重做请新建任务）";
    message.success(label);
    await load(true);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    appendBusy.value = { ...appendBusy.value, [thread.id]: false };
  }
}

function decide(approval: Approval, decision: "approve" | "reject") {
  const run = async (ack = false) => {
    try {
      await api.decideApproval(approval.id, decision, undefined, true, ack);
      message.success(decision === "approve" ? "已批准" : "已拒绝");
      await load(true);
    } catch (err) {
      message.error(err instanceof Error ? err.message : String(err));
    }
  };
  if (decision === "approve" && approval.risk_class === "destructive") {
    dialog.warning({
      title: "这是破坏性操作",
      content: "确认要批准这条命令吗？",
      positiveText: "确认批准",
      negativeText: "取消",
      onPositiveClick: () => run(true),
    });
    return;
  }
  void run();
}

function openDetail(id: string) {
  router.push(`/threads/${id}`);
}

const popoverOpen = ref(false);
const providers = ref<Provider[]>([]);
const models = ref<ModelInfo[]>([]);
const provider = ref("");
const model = ref("");
const applying = ref(false);

async function loadProviders() {
  if (providers.value.length) return;
  try {
    providers.value = (await api.providers()).filter((p) => p.id !== "custom");
    if (!provider.value) provider.value = health.value?.llm?.provider || providers.value[0]?.id || "";
    if (provider.value) await loadModels();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

async function loadModels() {
  if (!provider.value) return;
  try {
    models.value = await api.models(provider.value);
    const current = health.value?.llm;
    if (current?.provider === provider.value && current.model) model.value = current.model;
    else if (!models.value.some((m) => m.id === model.value)) model.value = models.value[0]?.id || "";
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}

function stopTask(thread: ThreadSummary) {
  dialog.warning({
    title: "停止这个任务？",
    content: "当前模型调用结束后生效，已完成的步骤会保留。",
    positiveText: "停止",
    negativeText: "继续跑",
    onPositiveClick: async () => {
      stopBusy.value = { ...stopBusy.value, [thread.id]: true };
      try {
        await api.cancel(thread.id);
        message.success("已请求停止");
        await load(true);
      } catch (err) {
        message.error(err instanceof Error ? err.message : String(err));
      } finally {
        stopBusy.value = { ...stopBusy.value, [thread.id]: false };
      }
    },
  });
}

async function applyModel(id = model.value) {
  if (!provider.value || !id) return;
  const current = health.value?.llm;
  if (current?.provider === provider.value && current.model === id) {
    popoverOpen.value = false;
    message.info("当前已经是这个模型");
    return;
  }
  applying.value = true;
  try {
    health.value = await api.useLlm(provider.value, id);
    popoverOpen.value = false;
    message.success("已切换模型（对新任务生效）");
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    applying.value = false;
  }
}

async function pickTier(kind: "fast" | "strong") {
  await loadProviders();
  if (kind === "fast") {
    const free = models.value.find((m) => m.free);
    if (free) {
      await applyModel(free.id);
      return;
    }
  }
  const spec = providers.value.find((p) => p.id === provider.value);
  if (spec) {
    model.value = spec.default_model;
    await applyModel(spec.default_model);
  }
}

let timer: ReturnType<typeof setInterval> | null = null;
onMounted(async () => {
  await load();
  timer = setInterval(() => load(true), 4000);
});
onUnmounted(() => {
  if (timer) clearInterval(timer);
});
</script>

<template>
  <div class="simple-shell" :class="{ dark }">
    <header class="topbar">
      <div class="topbar-brand">
        Lofri <small>为行动而生</small>
      </div>
      <div class="top-actions">
        <NPopover v-model:show="popoverOpen" trigger="click" placement="bottom-end" @update:show="loadProviders">
          <template #trigger>
            <button class="model-btn" type="button">模型 · {{ modelShort }} ▾</button>
          </template>
          <div class="model-panel">
            <div class="model-row">
              <NSelect
                v-model:value="provider"
                :options="providers.map((p) => ({ label: p.label, value: p.id }))"
                placeholder="供应商"
                style="width: 160px"
                @update:value="loadModels"
              />
              <NSelect
                v-model:value="model"
                :options="models.map((m) => ({ label: m.free ? `${m.id}（免费）` : m.id, value: m.id }))"
                placeholder="模型"
                filterable
                style="width: 220px"
              />
            </div>
            <div class="model-tiers">
              <NButton size="tiny" :loading="applying" @click="pickTier('fast')">更快更省</NButton>
              <NButton size="tiny" :loading="applying" @click="pickTier('strong')">更强质量</NButton>
              <NButton size="tiny" type="primary" :loading="applying" @click="applyModel()">应用</NButton>
            </div>
            <div class="model-hint">切换后对新任务生效，正在运行的任务不受影响。</div>
          </div>
        </NPopover>
        <span v-if="approvals.length" class="pill alert">需要你决定 {{ approvals.length }}</span>
        <NButton size="small" quaternary title="切换主题" aria-label="切换主题" @click="toggleTheme">
          <svg v-if="dark" viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
            <circle cx="12" cy="12" r="4" fill="currentColor" />
            <g stroke="currentColor" stroke-width="1.5" stroke-linecap="round">
              <line x1="12" y1="2.8" x2="12" y2="5" />
              <line x1="12" y1="19" x2="12" y2="21.2" />
              <line x1="2.8" y1="12" x2="5" y2="12" />
              <line x1="19" y1="12" x2="21.2" y2="12" />
              <line x1="5.5" y1="5.5" x2="7" y2="7" />
              <line x1="17" y1="17" x2="18.5" y2="18.5" />
              <line x1="5.5" y1="18.5" x2="7" y2="17" />
              <line x1="17" y1="7" x2="18.5" y2="5.5" />
            </g>
          </svg>
          <svg v-else viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
            <path
              d="M20.5 14.8A8.6 8.6 0 1 1 9.2 3.5a6.9 6.9 0 0 0 11.3 11.3Z"
              fill="currentColor"
            />
          </svg>
        </NButton>
        <ModeSwitch />
      </div>
    </header>

    <main class="simple-main">
      <div class="simple-wrap">
        <section class="window">
          <div class="window-head">
            <span class="dot"></span><span class="dot"></span><span class="dot"></span>
            <span class="window-title">Lofri</span>
            <div class="head-right">
              <span v-if="approvals.length" class="pill alert">待你决定 {{ approvals.length }}</span>
            </div>
          </div>

          <div
            class="composer-area"
            :class="{ dragging }"
            @dragover.prevent="dragging = true"
            @dragleave="dragging = false"
            @drop.prevent="onDrop"
          >
            <div class="composer-box">
              <div v-if="selectedProject || pendingFiles.length" class="composer-chips">
                <span v-if="selectedProject" class="proj-chip">
                  项目 · {{ selectedProject }}
                  <button type="button" aria-label="清除项目" @click="selectedProject = ''">×</button>
                </span>
                <span
                  v-for="(file, index) in pendingFiles"
                  :key="file.path + file.size"
                  class="file-chip"
                  :title="`${file.path} · ${fileSize(file.size)}`"
                >
                  <img v-if="file.preview" :src="file.preview" alt="" class="file-thumb" />
                  <span class="file-name">{{ file.path }}</span>
                  <button type="button" aria-label="移除附件" @click="removeFile(index)">×</button>
                </span>
              </div>
              <NInput
                v-model:value="text"
                type="textarea"
                :rows="2"
                :placeholder="placeholder"
                :autosize="false"
                :disabled="sending"
                class="composer-input"
                @paste="onPaste"
                @keydown.ctrl.enter.prevent="submit"
                @keydown.meta.enter.prevent="submit"
              />
              <div class="composer-bottom">
                <NPopover v-model:show="attachOpen" trigger="click" placement="bottom-start">
                  <template #trigger>
                    <button type="button" class="tool-btn" title="上传附件">＋ 附件</button>
                  </template>
                  <div class="attach-menu">
                    <button type="button" @click="pick(fileInput)">文件</button>
                    <button type="button" @click="pick(folderInput)">文件夹</button>
                    <button type="button" @click="pick(imageInput)">图片</button>
                  </div>
                </NPopover>
                <span class="tool-hint">
                  {{ readingFiles ? "正在读取附件…" : "可拖拽或粘贴，最多 40 个 / 25MB" }}
                </span>
                <button
                  type="button"
                  class="icon-btn"
                  title="语音输入（即将上线）"
                  aria-label="语音输入"
                  @click="message.info('语音输入即将上线')"
                >
                  <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                    <rect x="9" y="3" width="6" height="11" rx="3" fill="none" stroke="currentColor" stroke-width="1.8" />
                    <path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
                  </svg>
                </button>
                <button
                  type="button"
                  class="send-btn"
                  :disabled="!text.trim() && !pendingFiles.length"
                  :title="sending ? '发送中…' : '发送（Ctrl+Enter）'"
                  aria-label="发送"
                  @click="submit"
                >
                  <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                    <path d="M12 19V5M6 11l6-6 6 6" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
                  </svg>
                </button>
              </div>
            </div>
            <div class="composer-hint">
              项目、附件都可选；<span class="kbd">Ctrl</span> + <span class="kbd">Enter</span> 发送。
            </div>
          </div>
          <input ref="fileInput" type="file" multiple hidden @change="onPick" />
          <input ref="folderInput" type="file" webkitdirectory multiple hidden @change="onPick" />
          <input ref="imageInput" type="file" accept="image/*" multiple hidden @change="onPick" />

          <div class="stream">
            <div v-if="answer" class="answer-card">
              <div class="answer-tag">一次性回答 · 不建任务 · 不记上下文</div>
              <MarkdownText class="answer-body" :text="answer" />
              <div class="answer-acts">
                <button class="link-btn" type="button" @click="answer = ''">知道了</button>
              </div>
            </div>

            <template v-if="approvals.length">
              <div id="sec-approvals" class="section-title">需要你决定</div>
              <article v-for="item in approvals" :key="item.id" :id="`apv-${item.id}`" class="approval">
                <div class="approval-head">
                  <span class="approval-q">{{ item.thread_title || item.thread_id }}</span>
                  <span class="tagw">{{ item.risk_class === "destructive" ? "破坏性操作" : "需要审批" }}</span>
                </div>
                <div class="cmd">{{ item.request?.tool || item.kind }}<template v-if="item.request?.args?.command"> · {{ item.request.args.command }}</template></div>
                <div class="why">{{ item.request?.reason || "Agent 想继续执行，需要你确认。" }}</div>
                <div class="approval-acts">
                  <NButton size="small" type="primary" @click="decide(item, 'approve')">批准</NButton>
                  <NButton size="small" @click="decide(item, 'reject')">拒绝</NButton>
                  <NButton size="small" text @click="openDetail(item.thread_id)">看详情</NButton>
                </div>
              </article>
            </template>

            <template v-if="active.length">
              <div id="sec-active" class="section-title">进行中</div>
              <article v-for="thread in active" :key="thread.id" class="task-card">
                <div class="task-head">
                  <span class="task-title">{{ thread.title }}</span>
                  <span class="status" :class="statusClass(thread.status)">{{ statusLabel(thread.status) }}</span>
                </div>
                <div class="task-meta">
                  <span>{{ thread.project_name }}</span>
                  <span>{{ timeAgo(thread.updated_at) }}</span>
                  <span v-if="thread.used_tokens">{{ thread.used_tokens }} tokens</span>
                </div>
                <div v-if="thread.summary && thread.status === 'RUNNING'" class="summary-note">上次结果</div>
                <MarkdownText v-if="thread.summary" class="summary" :text="thread.summary" />
                <div class="task-acts">
                  <button
                    v-if="thread.status === 'RUNNING' || thread.status === 'PENDING'"
                    class="link-btn danger"
                    type="button"
                    :disabled="stopBusy[thread.id]"
                    @click="stopTask(thread)"
                  >
                    停止
                  </button>
                  <button class="link-btn" type="button" @click="toggleAppend(thread.id)">追加要求</button>
                  <button class="link-btn" type="button" @click="openDetail(thread.id)">看详情</button>
                </div>
                <div v-if="openAppend[thread.id]" class="append">
                  <NInput
                    v-model:value="appendText[thread.id]"
                    size="small"
                    placeholder="补充一句要求，比如：顺便更新 README"
                    @keydown.enter.prevent="append(thread)"
                  />
                  <NButton size="small" type="primary" :loading="appendBusy[thread.id]" @click="append(thread)">
                    发送
                  </NButton>
                </div>
              </article>
            </template>

            <div v-if="!approvals.length && !active.length && !empty" class="idle-note">
              目前没有进行中的任务。历史任务在下方「任务记录」里，可按状态或关键词筛选。
            </div>

            <div v-if="empty" class="onboard">
              <div class="ob-title">直接说要做什么</div>
              <div class="ob-sub">这里只有任务、结果和要你决定的事；没有对话记录，也不需要你维护上下文。</div>
              <div class="chips">
                <button class="chip" type="button" @click="fillExample('给 README 补一节安装说明')">
                  给 README 补一节安装说明
                </button>
                <button class="chip" type="button" @click="fillExample('跑一下项目的测试')">
                  跑一下项目的测试
                </button>
                <button class="chip" type="button" @click="fillExample('你能做什么？')">
                  你能做什么？
                </button>
              </div>
            </div>
          </div>
        </section>

        <aside class="side">
          <div class="card todo-card">
            <h4>待办 · {{ approvals.length }}</h4>
            <div v-if="approvals.length" class="todo-list">
              <button
                v-for="item in approvals"
                :key="item.id"
                class="todo-row"
                type="button"
                @click="focusApproval(item)"
              >
                <span class="todo-main">
                  <span class="todo-title">{{ item.thread_title || item.thread_id }}</span>
                  <span class="todo-sub">
                    {{ item.request?.tool || item.kind }}<template v-if="item.request?.args?.command"> · {{ item.request.args.command }}</template>
                  </span>
                </span>
                <span class="todo-go">去处理</span>
              </button>
            </div>
            <div v-else class="note">没有待办。需要审批或补充信息的任务会出现在这里。</div>
          </div>

          <div class="card">
            <h4>项目 · {{ projects.length }}</h4>
            <div class="proj-list">
              <div
                v-for="project in projects"
                :key="project.id"
                class="proj-row"
                :class="{ on: selectedProject === project.name }"
              >
                <button class="proj-main" type="button" @click="selectedProject = project.name">
                  <span class="proj-name">{{ project.name }}</span>
                  <span class="proj-count">{{ project.thread_count }}</span>
                </button>
                <button class="proj-detail" type="button" @click="openProjectDetail(project.name)">详情</button>
              </div>
              <div v-if="!projects.length" class="note">还没有项目，直接发任务会自动归入「默认」。</div>
            </div>
            <div v-if="selectedProject" class="proj-selected">
              已选「{{ selectedProject }}」，下一条任务会归入它。
              <button class="link-btn" type="button" @click="selectedProject = ''">清除</button>
            </div>
          </div>
        </aside>
      </div>

      <section id="sec-history" class="history-panel">
        <div class="history-head">
          <h3>任务记录</h3>
          <NInput
            v-model:value="historySearch"
            size="small"
            clearable
            placeholder="搜索标题 / 项目 / 结果"
            class="history-search"
          />
          <div class="history-filters">
            <button type="button" :class="{ on: historyFilter === 'all' }" @click="historyFilter = 'all'">
              全部 {{ historyCounts.all }}
            </button>
            <button type="button" :class="{ on: historyFilter === 'done' }" @click="historyFilter = 'done'">
              已完成 {{ historyCounts.done }}
            </button>
            <button type="button" :class="{ on: historyFilter === 'approval' }" @click="historyFilter = 'approval'">
              需审批 {{ historyCounts.approval }}
            </button>
            <button type="button" :class="{ on: historyFilter === 'stuck' }" @click="historyFilter = 'stuck'">
              卡住了 {{ historyCounts.stuck }}
            </button>
          </div>
          <span class="scroll-hint">滚轮横向浏览 →</span>
        </div>
        <div v-if="filteredHistory.length" class="history-list" @wheel="onHistoryWheel">
          <div v-for="thread in filteredHistory" :key="thread.id" class="h-item">
            <article class="h-card">
              <div class="h-head">
                <span class="h-title" :title="thread.summary || thread.title">{{ thread.title }}</span>
                <span class="status" :class="statusClass(thread.status)">{{ statusLabel(thread.status) }}</span>
              </div>
              <div class="h-meta">
                <span class="h-project">{{ thread.project_name || "默认" }}</span>
                <span>{{ timeAgo(thread.updated_at) }}</span>
                <span>{{ thread.used_tokens.toLocaleString() }} tokens</span>
                <span v-if="thread.used_usd">${{ thread.used_usd.toFixed(4) }}</span>
                <span v-if="thread.attempt > 1">第 {{ thread.attempt }} 轮</span>
              </div>
              <div class="h-body">
                <span class="h-body-label">{{ resultLabel(thread.status) }}</span>
                <p v-if="thread.error" class="h-error" :title="thread.error">
                  <span class="h-text">{{ plainSummary(thread.error) }}</span>
                </p>
                <p v-else-if="thread.summary" class="h-sum" :title="thread.summary">
                  <span class="h-text">{{ plainSummary(thread.summary) }}</span>
                </p>
                <p v-else class="h-sum h-empty"><span class="h-text">{{ emptyText(thread.status) }}</span></p>
              </div>
              <div class="h-acts">
                <button class="link-btn" type="button" @click="openDetail(thread.id)">详情</button>
                <button
                  v-if="thread.status === 'COMPLETED' || thread.status === 'SUSPENDED'"
                  class="link-btn"
                  type="button"
                  @click="toggleAppend(thread.id)"
                >
                  继续追加
                </button>
              </div>
            </article>
            <div v-if="openAppend[thread.id]" class="append h-append">
              <NInput
                v-model:value="appendText[thread.id]"
                size="small"
                placeholder="接着这个任务继续做…"
                @keydown.enter.prevent="append(thread)"
              />
              <NButton size="small" type="primary" :loading="appendBusy[thread.id]" @click="append(thread)">
                发送
              </NButton>
            </div>
          </div>
        </div>
        <div v-else class="history-empty">没有符合条件的任务。</div>
      </section>
    </main>

    <NDrawer v-model:show="projectDetailOpen" :width="400" placement="right">
      <NDrawerContent :title="`项目 · ${projectDetailName}`" closable class="pd-drawer" :class="{ dark }">
        <div v-if="projectDetailData" class="pd">
          <div class="pd-stats">
            <div class="pd-stat"><b>{{ projectDetailData.stats.threads }}</b><span>任务</span></div>
            <div class="pd-stat"><b>{{ projectDetailData.stats.rounds }}</b><span>轮次</span></div>
            <div class="pd-stat"><b>{{ projectDetailData.stats.completed }}</b><span>完成</span></div>
            <div class="pd-stat"><b>{{ projectDetailData.stats.active }}</b><span>进行中</span></div>
            <div class="pd-stat"><b>{{ projectDetailData.stats.tokens.toLocaleString() }}</b><span>tokens</span></div>
            <div class="pd-stat"><b>${{ projectDetailData.stats.usd.toFixed(4) }}</b><span>花费</span></div>
          </div>
          <div class="pd-progress">
            <div class="pd-bar">
              <i :style="{ width: `${Math.round(projectDetailData.stats.progress * 100)}%` }"></i>
            </div>
            <span>{{ Math.round(projectDetailData.stats.progress * 100) }}% 完成</span>
          </div>
          <div class="pd-meta">工作区：{{ projectDetailData.project.workspace_dir }}</div>
          <div class="pd-meta">沙箱：{{ projectDetailData.project.sandbox }} · 信任：{{ projectDetailData.project.trust_level }}</div>
          <div v-if="projectDetailData.project.github_repo" class="pd-meta">
            GitHub：{{ projectDetailData.project.github_repo }}
          </div>
          <h5>文件目录</h5>
          <div
            v-if="projectDetailData.file_source === 'thread' && projectDetailData.file_thread"
            class="pd-note"
          >
            项目基座没有文件；以下是最近任务副本「{{ projectDetailData.file_thread.title }}」的内容。
          </div>
          <div class="pd-files">
            <div
              v-for="node in flatFiles"
              :key="node.key"
              class="pd-file"
              :class="{ dir: node.dir }"
              :style="{ paddingLeft: `${node.depth * 16}px` }"
            >
              <span class="pd-name">{{ node.dir ? `${node.name}/` : node.name }}</span>
              <span v-if="!node.dir" class="pd-size">{{ fileSize(node.size) }}</span>
            </div>
            <div v-if="!flatFiles.length" class="note">工作区还没有文件。</div>
            <div v-if="projectDetailData.truncated" class="note">目录较大，只展示前 200 项。</div>
          </div>
        </div>
        <div v-else class="note">加载中…</div>
        <template #footer>
          <div class="pd-acts">
            <NButton
              size="small"
              type="primary"
              @click="selectedProject = projectDetailName; projectDetailOpen = false"
            >
              用于下一条任务
            </NButton>
            <NButton size="small" @click="openProjectDetail(projectDetailName)">刷新</NButton>
          </div>
        </template>
      </NDrawerContent>
    </NDrawer>
  </div>
</template>

<style scoped>
.simple-shell {
  --bg: #f5f6f8;
  --panel: #ffffff;
  --ink: #1b1f24;
  --muted: #667085;
  --line: #e5e8ee;
  --accent: #2f6feb;
  --accent-soft: #eaf1ff;
  --ok: #12905b;
  --ok-soft: #e7f6ef;
  --warn: #b25e09;
  --warn-soft: #fdf0e2;
  --danger: #c33d3d;
  --danger-soft: #fdeeee;
  --shadow: 0 1px 2px rgba(16, 24, 40, 0.05), 0 8px 24px rgba(16, 24, 40, 0.06);
  min-height: 100vh;
  background: var(--bg);
  color: var(--ink);
  font-family: "Inter", "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
}
.simple-shell.dark {
  --bg: #0f1216;
  --panel: #161b22;
  --ink: #e6e9ef;
  --muted: #98a2b3;
  --line: #262d38;
  --accent: #5b8cff;
  --accent-soft: rgba(91, 140, 255, 0.14);
  --ok: #3ecf8e;
  --ok-soft: rgba(62, 207, 142, 0.14);
  --warn: #f0a04b;
  --warn-soft: rgba(240, 160, 75, 0.14);
  --danger: #f17c7c;
  --danger-soft: rgba(241, 124, 124, 0.14);
  --shadow: 0 1px 2px rgba(0, 0, 0, 0.3), 0 10px 28px rgba(0, 0, 0, 0.35);
}

.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 11px 22px;
  background: color-mix(in srgb, var(--panel) 86%, transparent);
  backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--line);
}
.topbar-brand {
  font-weight: 700;
  font-size: 16px;
  letter-spacing: 0.2px;
}
.topbar-brand small {
  color: var(--muted);
  font-weight: 400;
  margin-left: 8px;
  font-size: 12px;
}
.top-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 10px;
}
.model-btn {
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--ink);
  font: inherit;
  font-size: 12px;
  padding: 5px 11px;
  border-radius: 999px;
  cursor: pointer;
}
.model-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}
.pill {
  font-size: 12px;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--bg);
  color: var(--muted);
  white-space: nowrap;
}
.pill.alert {
  background: var(--warn-soft);
  color: var(--warn);
  font-weight: 600;
}

.simple-main {
  max-width: 1180px;
  margin: 0 auto;
  padding: 24px 22px 80px;
}
.simple-wrap {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr);
  gap: 18px;
}
@media (max-width: 980px) {
  .simple-wrap {
    grid-template-columns: 1fr;
  }
  .side {
    position: static;
    width: auto;
  }
}

.window {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 18px;
  box-shadow: var(--shadow);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 460px;
}
.window-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 13px 18px;
  border-bottom: 1px solid var(--line);
}
.dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--line);
}
.window-title {
  font-weight: 600;
  margin-left: 4px;
}
.head-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 10px;
}

.composer-area {
  background: var(--bg);
  border-bottom: 1px solid var(--line);
  padding: 12px 14px 4px;
}
.composer-area.dragging .composer-box {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.composer-box {
  border: 1px solid var(--line);
  background: var(--panel);
  border-radius: 16px;
  padding: 8px 10px 6px;
  box-shadow: var(--shadow);
}
.composer-box:focus-within {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.composer-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 2px 2px 6px;
}
.proj-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--accent);
  background: var(--accent-soft);
  border: 1px solid transparent;
  border-radius: 999px;
  padding: 4px 10px;
}
.proj-chip button,
.file-chip button {
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  font-size: 14px;
  line-height: 1;
  cursor: pointer;
  opacity: 0.7;
}
.proj-chip button:hover,
.file-chip button:hover {
  opacity: 1;
}
.file-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--ink);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 3px 10px 3px 4px;
  max-width: 260px;
}
.file-thumb {
  width: 20px;
  height: 20px;
  object-fit: cover;
  border-radius: 50%;
}
.file-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 150px;
}
.composer-input {
  width: 100%;
  background: transparent;
  border-radius: 10px;
}
.composer-input :deep(.n-input__border),
.composer-input :deep(.n-input__state-border) {
  display: none;
}
.composer-input :deep(.n-input__textarea) {
  background: transparent;
}
.composer-input :deep(.n-input__textarea-el) {
  background: transparent;
  resize: vertical;
  min-height: 52px;
  max-height: 320px;
  font-size: 14px;
  line-height: 1.55;
  padding: 6px 4px;
}
.composer-bottom {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 2px 2px;
}
.tool-btn {
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--muted);
  font: inherit;
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
}
.tool-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}
.tool-hint {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
  color: var(--muted);
}
.icon-btn,
.send-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--muted);
  cursor: pointer;
  flex: none;
}
.icon-btn:hover {
  color: var(--accent);
  border-color: var(--accent);
}
.send-btn {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}
.send-btn:hover {
  filter: brightness(1.06);
}
.send-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
  filter: none;
}
.attach-menu {
  display: flex;
  flex-direction: column;
  min-width: 120px;
  padding: 4px;
}
.attach-menu button {
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  font-size: 13px;
  text-align: left;
  padding: 7px 10px;
  border-radius: 8px;
  cursor: pointer;
}
.attach-menu button:hover {
  background: rgba(127, 127, 127, 0.14);
}
.composer-hint {
  font-size: 12px;
  color: var(--muted);
  padding: 8px 18px 10px;
}
.kbd {
  font-family: ui-monospace, Consolas, monospace;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 5px;
  padding: 1px 5px;
  font-size: 11px;
}

.stream {
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.section-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--muted);
  letter-spacing: 0.2px;
  margin: 2px 0 -2px;
}

.answer-card {
  border: 1px dashed var(--line);
  border-radius: 14px;
  padding: 12px 14px;
  background: var(--panel);
}
.answer-tag {
  font-size: 11.5px;
  color: var(--muted);
  margin-bottom: 6px;
}
.answer-body {
  white-space: pre-wrap;
  font-size: 13px;
  line-height: 1.6;
}
.answer-acts {
  margin-top: 8px;
}

.approval {
  border: 1px solid #f0d9bd;
  background: #fffdf9;
  border-radius: 14px;
  padding: 13px 14px;
  transition: box-shadow 0.2s ease, border-color 0.2s ease;
}
.approval.flash {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.dark .approval {
  border-color: rgba(240, 160, 75, 0.35);
  background: rgba(240, 160, 75, 0.06);
}
.approval-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.approval-q {
  font-weight: 600;
  font-size: 14px;
}
.tagw {
  font-size: 11px;
  background: var(--warn-soft);
  color: var(--warn);
  padding: 2px 8px;
  border-radius: 999px;
  font-weight: 600;
  white-space: nowrap;
}
.cmd {
  font-family: ui-monospace, Consolas, monospace;
  font-size: 12px;
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 7px 9px;
  margin: 8px 0;
  word-break: break-all;
}
.why {
  font-size: 12.5px;
  color: var(--muted);
}
.approval-acts {
  display: flex;
  gap: 8px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.task-card {
  border: 1px solid var(--line);
  background: var(--panel);
  border-radius: 14px;
  box-shadow: var(--shadow);
  overflow: hidden;
  padding: 12px 14px;
}
.task-head {
  display: flex;
  align-items: center;
  gap: 10px;
}
.task-title {
  font-weight: 600;
  font-size: 14px;
  word-break: break-word;
}
.status {
  margin-left: auto;
  font-size: 12px;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--bg);
  color: var(--muted);
  white-space: nowrap;
}
.status.run {
  background: var(--accent-soft);
  color: var(--accent);
}
.status.wait {
  background: var(--warn-soft);
  color: var(--warn);
}
.status.done {
  background: var(--ok-soft);
  color: var(--ok);
}
.status.fail {
  background: var(--danger-soft);
  color: var(--danger);
}
.task-meta {
  display: flex;
  gap: 14px;
  margin-top: 5px;
  font-size: 11.5px;
  color: var(--muted);
  flex-wrap: wrap;
}
.summary {
  margin: 9px 0 0;
  padding: 9px 11px;
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 10px;
  font-size: 12.5px;
  line-height: 1.55;
  /* Markdown renders block children, so -webkit-line-clamp would cut glyphs;
     use a height cap plus a fade instead. */
  position: relative;
  max-height: calc(4.65em + 20px);
  overflow: hidden;
}
.summary::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 24px;
  background: linear-gradient(to bottom, transparent, var(--bg));
  pointer-events: none;
}
.task-acts {
  display: flex;
  gap: 14px;
  margin-top: 10px;
}
.link-btn {
  border: 0;
  background: none;
  color: var(--accent);
  cursor: pointer;
  font: inherit;
  font-size: 13px;
  padding: 0;
}
.link-btn:hover {
  text-decoration: underline;
}
.link-btn.danger {
  color: var(--danger, #d92d20);
}
.link-btn:disabled {
  opacity: 0.5;
  cursor: default;
}
.summary-note {
  margin-top: 9px;
  font-size: 11px;
  color: var(--muted);
}
.append {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}
.append :deep(.n-input) {
  flex: 1;
}

.onboard {
  padding: 22px 18px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--panel);
  text-align: center;
}
.idle-note {
  border: 1px dashed var(--line);
  border-radius: 12px;
  padding: 14px;
  text-align: center;
  color: var(--muted);
  font-size: 12.5px;
}
.ob-title {
  font-weight: 700;
  font-size: 17px;
}
.ob-sub {
  color: var(--muted);
  font-size: 13px;
  margin: 6px 0 2px;
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
  margin-top: 12px;
}
.chip {
  border: 1px dashed var(--line);
  background: var(--panel);
  color: var(--muted);
  padding: 7px 12px;
  border-radius: 999px;
  cursor: pointer;
  font: inherit;
  font-size: 13px;
}
.chip:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.side {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: calc((100% - 18px) / 2.55);
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-height: 0;
}
.side > .card {
  flex: 0 0 auto;
}
.side > .card:last-child {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 16px;
  box-shadow: var(--shadow);
  padding: 16px;
}
.card h4 {
  margin: 0 0 10px;
  font-size: 13px;
  color: var(--muted);
  font-weight: 600;
  letter-spacing: 0.2px;
}
.todo-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 210px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(127, 127, 127, 0.45) transparent;
}
.todo-list::-webkit-scrollbar {
  width: 8px;
}
.todo-list::-webkit-scrollbar-thumb {
  background: rgba(127, 127, 127, 0.45);
  border-radius: 999px;
}
.todo-list::-webkit-scrollbar-thumb:hover {
  background: rgba(127, 127, 127, 0.7);
}
.todo-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  padding: 7px 8px;
  border-radius: 10px;
  cursor: pointer;
}
.todo-row:hover {
  background: var(--bg);
}
.todo-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.todo-title {
  font-size: 13px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.todo-sub {
  font-size: 11.5px;
  color: var(--muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.todo-go {
  flex: 0 0 auto;
  font-size: 12px;
  color: var(--accent);
}
.todo-card .note {
  margin: 2px;
}
.proj-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: rgba(127, 127, 127, 0.45) transparent;
}
.proj-list::-webkit-scrollbar {
  width: 8px;
}
.proj-list::-webkit-scrollbar-thumb {
  background: rgba(127, 127, 127, 0.45);
  border-radius: 999px;
}
.proj-list::-webkit-scrollbar-thumb:hover {
  background: rgba(127, 127, 127, 0.7);
}
.proj-row {
  display: flex;
  align-items: center;
  gap: 6px;
  border-radius: 10px;
  padding: 0 6px 0 0;
}
.proj-row:hover {
  background: var(--bg);
}
.proj-row.on {
  background: var(--accent-soft);
}
.proj-main {
  flex: 1;
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  font-size: 13px;
  padding: 8px 10px;
  cursor: pointer;
  text-align: left;
}
.proj-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}
.proj-row.on .proj-name {
  color: var(--accent);
}
.proj-count {
  margin-left: auto;
  font-size: 11px;
  color: var(--muted);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 0 7px;
}
.proj-detail {
  border: 0;
  background: none;
  color: var(--accent);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  padding: 4px 6px;
}
.proj-detail:hover {
  text-decoration: underline;
}
.proj-selected {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--line);
  font-size: 12px;
  color: var(--muted);
  line-height: 1.6;
}
.proj-selected .link-btn {
  font-size: 12px;
  margin-left: 4px;
}
.note {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.6;
}

.history-panel {
  margin-top: 18px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 16px;
  box-shadow: var(--shadow);
  padding: 16px;
}
.history-head {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.history-head h3 {
  margin: 0;
  font-size: 15px;
}
.history-search {
  width: 240px;
}
.history-filters {
  display: flex;
  gap: 6px;
  margin-left: auto;
  flex-wrap: wrap;
}
.history-filters button {
  border: 1px solid var(--line);
  background: var(--bg);
  color: var(--muted);
  font: inherit;
  font-size: 12px;
  padding: 4px 11px;
  border-radius: 999px;
  cursor: pointer;
}
.history-filters button:hover {
  color: var(--accent);
  border-color: var(--accent);
}
.history-filters button.on {
  background: var(--accent-soft);
  border-color: transparent;
  color: var(--accent);
  font-weight: 600;
}
.history-list {
  display: flex;
  align-items: stretch;
  gap: 14px;
  overflow-x: auto;
  padding: 4px 4px 12px;
  scrollbar-width: thin;
  scrollbar-color: var(--accent) rgba(127, 127, 127, 0.14);
}
.history-list::-webkit-scrollbar {
  height: 12px;
}
.history-list::-webkit-scrollbar-track {
  background: rgba(127, 127, 127, 0.12);
  border-radius: 999px;
}
.history-list::-webkit-scrollbar-thumb {
  background: var(--accent);
  opacity: 0.45;
  border: 3px solid transparent;
  background-clip: padding-box;
  border-radius: 999px;
}
.history-list::-webkit-scrollbar-thumb:hover {
  opacity: 0.9;
  background-clip: padding-box;
}
.h-item {
  flex: 0 0 356px;
  max-width: 356px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.h-card {
  flex: 1;
  min-width: 0;
  min-height: 250px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--bg);
  padding: 14px 15px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.h-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}
.h-title {
  min-width: 0;
  font-weight: 600;
  font-size: 14px;
  line-height: 1.5;
  max-height: 3em;
  overflow: hidden;
}
.h-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  font-size: 11.5px;
  color: var(--muted);
  min-width: 0;
}
.h-project {
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.h-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
}
.h-body-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--muted);
  letter-spacing: 0.3px;
}
.h-sum,
.h-error {
  flex: none;
  margin: 0;
  padding: 9px 10px;
  border-radius: 9px;
  font-size: 12.5px;
  line-height: 1.55;
}
.h-text {
  display: block;
  max-height: 7.8em;
  overflow: hidden;
  word-break: break-word;
}
.h-sum {
  background: var(--panel);
  border: 1px solid var(--line);
  color: var(--ink);
}
.h-empty {
  color: var(--muted);
}
.h-error {
  background: var(--danger-soft);
  color: var(--danger);
  word-break: break-word;
}
.h-acts {
  margin-top: auto;
  display: flex;
  gap: 12px;
  padding-top: 2px;
}
.h-acts .link-btn {
  font-size: 12px;
}
.h-append {
  display: flex;
  gap: 6px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--bg);
  padding: 8px;
}
.h-append :deep(.n-input) {
  flex: 1;
}
.scroll-hint {
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
}
.history-empty {
  padding: 18px;
  text-align: center;
  color: var(--muted);
  font-size: 13px;
}

.pd-stats {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 10px;
}
/* The drawer teleports to <body>, so it does not inherit .simple-shell vars. */
.pd-drawer {
  --bg: #f5f6f8;
  --panel: #ffffff;
  --ink: #1b1f24;
  --muted: #667085;
  --line: #e5e8ee;
  --accent: #2f6feb;
}
.pd-drawer.dark {
  --bg: #0f1216;
  --panel: #161b22;
  --ink: #e6e9ef;
  --muted: #98a2b3;
  --line: #262d38;
  --accent: #5b8cff;
}
.pd-stat {
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.pd-stat b {
  font-size: 17px;
}
.pd-stat span {
  font-size: 11px;
  color: var(--muted);
}
.pd-progress {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 14px 0;
  font-size: 12px;
  color: var(--muted);
}
.pd-bar {
  flex: 1;
  height: 8px;
  border-radius: 999px;
  background: var(--bg);
  border: 1px solid var(--line);
  overflow: hidden;
}
.pd-bar i {
  display: block;
  height: 100%;
  background: var(--accent);
}
.pd-meta {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.7;
  word-break: break-all;
}
.pd h5 {
  margin: 16px 0 8px;
  font-size: 13px;
}
.pd-files {
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 8px;
  max-height: 320px;
  overflow: auto;
}
.pd-note {
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 8px;
  line-height: 1.6;
}
.pd-file {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 6px;
  border-radius: 8px;
  font-size: 12.5px;
}
.pd-file:hover {
  background: var(--bg);
}
.pd-file.dir .pd-name {
  font-weight: 600;
}
.pd-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pd-size {
  margin-left: auto;
  font-size: 11px;
  color: var(--muted);
}
.pd-acts {
  display: flex;
  gap: 8px;
}

.model-panel {
  width: 420px;
}
.model-row {
  display: flex;
  gap: 8px;
}
.model-tiers {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}
.model-hint {
  margin-top: 8px;
  font-size: 11px;
  color: var(--muted);
}
</style>
