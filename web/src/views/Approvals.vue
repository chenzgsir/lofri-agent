<script setup lang="ts">
import { h, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  NAlert,
  NButton,
  NCard,
  NCheckbox,
  NCode,
  NDataTable,
  NDescriptions,
  NDescriptionsItem,
  NEmpty,
  NModal,
  NSelect,
  NSpace,
  NTag,
  useMessage,
} from "naive-ui";
import { api, type Approval } from "../api";

const router = useRouter();
const message = useMessage();
const rows = ref<Approval[]>([]);
const loading = ref(false);
const status = ref("pending");
const statusOptions = [
  { label: "待审批", value: "pending" },
  { label: "已批准", value: "approved" },
  { label: "已拒绝", value: "rejected" },
  { label: "已过期", value: "expired" },
];
const selected = ref<Approval | null>(null);
const showDetail = ref(false);
const ackDestructive = ref(false);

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
    title: "状态",
    key: "status",
    width: 110,
    render: (row: Approval) =>
      h(
        NTag,
        { size: "small", type: row.status === "pending" ? "warning" : "default" },
        { default: () => row.status },
      ),
  },
  {
    title: "操作",
    key: "actions",
    width: 210,
    render: (row: Approval) =>
      h(NSpace, null, {
        default: () => [
          h(
            NButton,
            { size: "tiny", onClick: () => openDetail(row) },
            { default: () => "查看" },
          ),
          ...(row.status === "pending"
            ? [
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
              ]
            : []),
        ],
      }),
  },
];

onMounted(load);

async function load() {
  loading.value = true;
  try {
    rows.value = await api.approvals(status.value);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

function openDetail(row: Approval) {
  selected.value = row;
  ackDestructive.value = false;
  showDetail.value = true;
}

async function decide(
  row: Approval | null,
  decision: "approve" | "reject",
  explicitAck = false,
) {
  if (!row) return;
  let ack = explicitAck;
  if (decision === "approve" && row.risk_class === "destructive") {
    const command = String(row.request.args?.command ?? "");
    if (!ack) {
      if (
        !window.confirm(
          `这是破坏性命令，确认批准？\n\n${command}\n\n批准后它会在 Executor 中执行。`,
        )
      ) {
        return;
      }
      ack = true;
    }
  }
  try {
    const result = await api.decideApproval(row.id, decision, undefined, true, ack);
    message.success(
      decision === "approve" ? "已批准，Agent 继续执行" : "已拒绝，Agent 继续处理替代方案",
    );
    showDetail.value = false;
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
        <NSelect
          v-model:value="status"
          :options="statusOptions"
          style="width: 140px"
          @update:value="load"
        />
        <NButton @click="load">刷新</NButton>
      </NSpace>
    </div>

    <NCard size="small">
      <NEmpty
        v-if="!rows.length"
        :description="status === 'pending' ? '没有待审批的操作' : '该状态下没有审批记录'"
        class="empty-pad"
      />
      <NDataTable
        v-else
        :columns="columns"
        :data="rows"
        :loading="loading"
        size="small"
        :pagination="false"
      />
    </NCard>

    <NModal
      v-model:show="showDetail"
      preset="card"
      title="审批详情"
      style="width: min(720px, 92vw)"
    >
      <template v-if="selected">
        <NDescriptions :column="1" label-placement="left" bordered size="small">
          <NDescriptionsItem label="审批 ID">
            <span class="mono">{{ selected.id }}</span>
          </NDescriptionsItem>
          <NDescriptionsItem label="Thread">
            <span class="mono">{{ selected.thread_title || selected.thread_id }}</span>
          </NDescriptionsItem>
          <NDescriptionsItem label="工具">
            {{ selected.request.tool || "-" }}
          </NDescriptionsItem>
          <NDescriptionsItem label="风险">
            <NTag
              size="small"
              :type="
                selected.risk_class === 'destructive'
                  ? 'error'
                  : selected.risk_class === 'external'
                    ? 'warning'
                    : 'default'
              "
            >
              {{ selected.risk_class || selected.request.risk || "-" }}
            </NTag>
          </NDescriptionsItem>
          <NDescriptionsItem label="原因">
            {{ selected.request.reason || "-" }}
          </NDescriptionsItem>
        </NDescriptions>

        <div style="margin-top: 14px">
          <div style="font-size: 12px; opacity: 0.65; margin-bottom: 6px">参数</div>
          <NCode
            :code="JSON.stringify(selected.request.args ?? {}, null, 2)"
            language="json"
            word-wrap
            style="max-height: 260px; overflow: auto"
          />
        </div>

        <NAlert
          v-if="selected.risk_class === 'destructive'"
          type="error"
          title="破坏性命令"
          style="margin-top: 14px"
        >
          该命令会删除或重置数据。必须勾选确认后才能批准。
          <NCheckbox v-model:checked="ackDestructive" style="margin-top: 8px">
            我确认这是有意执行的破坏性操作
          </NCheckbox>
        </NAlert>

        <NSpace justify="end" style="margin-top: 16px">
          <NButton @click="showDetail = false">关闭</NButton>
          <NButton type="error" @click="decide(selected, 'reject')">拒绝</NButton>
          <NButton
            type="primary"
            :disabled="
              selected.risk_class === 'destructive' && !ackDestructive
            "
            @click="decide(selected, 'approve', ackDestructive)"
          >
            批准并继续
          </NButton>
        </NSpace>
      </template>
    </NModal>
  </div>
</template>
