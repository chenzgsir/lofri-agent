<script setup lang="ts">
import { h, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  NButton,
  NCard,
  NDataTable,
  NEmpty,
  NSpace,
  NTag,
  useMessage,
} from "naive-ui";
import { api, type Approval } from "../api";

const router = useRouter();
const message = useMessage();
const rows = ref<Approval[]>([]);
const loading = ref(false);

const columns = [
  {
    title: "任务",
    key: "thread",
    render: (row: Approval) =>
      h("div", [
        h("div", { class: "cell-title" }, row.thread_title || row.thread_id),
        h("div", { class: "mono", style: "opacity:.5" }, row.id),
      ]),
  },
  {
    title: "工具",
    key: "tool",
    width: 130,
    render: (row: Approval) =>
      h(NTag, { size: "small", type: "warning" }, { default: () => row.request.tool || "-" }),
  },
  {
    title: "风险",
    key: "risk",
    width: 110,
    render: (row: Approval) =>
      h(
        NTag,
        {
          size: "small",
          type: row.risk_class === "destructive" ? "error" : row.risk_class === "external" ? "warning" : "default",
        },
        { default: () => row.risk_class || row.request.risk || "-" },
      ),
  },
  {
    title: "参数 / 原因",
    key: "args",
    render: (row: Approval) =>
      h(
        "div",
        [
          h(
            "pre",
            { class: "payload", style: "margin:0; max-width:520px; max-height:120px; overflow:auto" },
            JSON.stringify(row.request.args ?? {}, null, 2),
          ),
          h("div", { style: "opacity:.6; font-size:12px; margin-top:4px" }, row.request.reason || ""),
        ],
      ),
  },
  {
    title: "创建",
    key: "created_at",
    width: 165,
    render: (row: Approval) => new Date(row.created_at).toLocaleString(),
  },
  {
    title: "操作",
    key: "actions",
    width: 170,
    render: (row: Approval) =>
      h(NSpace, null, {
        default: () => [
          h(
            NButton,
            { size: "tiny", type: "primary", onClick: () => decide(row, "approve") },
            { default: () => "批准并继续" },
          ),
          h(
            NButton,
            { size: "tiny", type: "error", onClick: () => decide(row, "reject") },
            { default: () => "拒绝" },
          ),
        ],
      }),
  },
];

onMounted(load);

async function load() {
  loading.value = true;
  try {
    rows.value = await api.approvals("pending");
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

async function decide(row: Approval, decision: "approve" | "reject") {
  let ackDestructive = false;
  if (decision === "approve" && row.risk_class === "destructive") {
    const command = String(row.request.args?.command ?? "");
    if (
      !window.confirm(
        `这是破坏性命令，确认批准？\n\n${command}\n\n批准后它会在 Executor 中执行。`,
      )
    ) {
      return;
    }
    ackDestructive = true;
  }
  try {
    const result = await api.decideApproval(
      row.id,
      decision,
      undefined,
      true,
      ackDestructive,
    );
    message.success(
      decision === "approve" ? "已批准，Agent 继续执行" : "已拒绝，Agent 继续处理替代方案",
    );
    await load();
    if (result.thread_id) router.push(`/threads/${result.thread_id}`);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">审批</h1>
        <div class="page-sub">高风险工具调用会暂停在这里；批准后自动续跑，拒绝会作为工具结果返回给模型</div>
      </div>
      <NSpace>
        <NButton @click="load">刷新</NButton>
      </NSpace>
    </div>

    <NCard size="small">
      <NEmpty v-if="!rows.length" description="没有待审批的操作" class="empty-pad" />
      <NDataTable
        v-else
        :columns="columns"
        :data="rows"
        :loading="loading"
        size="small"
        :pagination="false"
      />
    </NCard>
  </div>
</template>
