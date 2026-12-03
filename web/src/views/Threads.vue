<script setup lang="ts">
import { h, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  NAlert,
  NButton,
  NDataTable,
  NForm,
  NFormItem,
  NInput,
  NModal,
  NSelect,
  NSpace,
  NTag,
  useMessage,
} from "naive-ui";
import { api, type Project, type ThreadSummary } from "../api";

const router = useRouter();
const message = useMessage();
const threads = ref<ThreadSummary[]>([]);
const projects = ref<Project[]>([]);
const loading = ref(false);
const statusFilter = ref<string | null>(null);
const projectFilter = ref<string | null>(null);

const showCreate = ref(false);
const creating = ref(false);
const form = ref({ project: "", title: "", goal: "" });

const statusOptions = [
  "PENDING",
  "RUNNING",
  "WAITING_APPROVAL",
  "WAITING_INPUT",
  "SUSPENDED",
  "COMPLETED",
  "FAILED",
  "CANCELLED",
].map((status) => ({ label: status, value: status }));

const columns = [
  {
    title: "任务",
    key: "title",
    render: (row: ThreadSummary) =>
      h("div", [
        h("div", { class: "cell-title" }, row.title),
        h(
          "div",
          { class: "mono", style: "opacity:.5" },
          row.id.slice(0, 20) + "…",
        ),
      ]),
  },
  {
    title: "项目",
    key: "project_name",
    width: 130,
    render: (row: ThreadSummary) => row.project_name ?? "-",
  },
  {
    title: "状态",
    key: "status",
    width: 160,
    render: (row: ThreadSummary) =>
      h(
        NTag,
        { size: "small", type: statusType(row.status) },
        { default: () => row.status },
      ),
  },
  { title: "尝试", key: "attempt", width: 70 },
  { title: "Tokens", key: "used_tokens", width: 90 },
  {
    title: "创建时间",
    key: "created_at",
    width: 165,
    render: (row: ThreadSummary) => new Date(row.created_at).toLocaleString(),
  },
];

onMounted(load);

async function load() {
  loading.value = true;
  try {
    const [threadList, projectList] = await Promise.all([
      api.threads({
        status: statusFilter.value ?? undefined,
        project: projectFilter.value ?? undefined,
        limit: 200,
      }),
      api.projects(),
    ]);
    threads.value = threadList;
    projects.value = projectList;
    if (!form.value.project && projectList.length) {
      form.value.project = projectList[0].name;
    }
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

function goCreateProject() {
  showCreate.value = false;
  router.push("/projects");
}

async function createThread() {
  if (!form.value.project || !form.value.title.trim()) {
    message.warning("请选择项目并填写标题");
    return;
  }
  creating.value = true;
  try {
    const thread = await api.createThread(
      form.value.project,
      form.value.title.trim(),
      form.value.goal.trim() || form.value.title.trim(),
    );
    showCreate.value = false;
    form.value = { project: form.value.project, title: "", goal: "" };
    message.success("任务已创建");
    router.push(`/threads/${thread.id}`);
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    creating.value = false;
  }
}

function statusType(status: string) {
  if (status === "COMPLETED") return "success" as const;
  if (status === "FAILED" || status === "CANCELLED") return "error" as const;
  if (status === "RUNNING") return "info" as const;
  if (status === "WAITING_APPROVAL" || status === "WAITING_INPUT") return "warning" as const;
  return "default" as const;
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">任务</h1>
        <div class="page-sub">所有 Thread 的执行状态与结果</div>
      </div>
      <NSpace>
        <NButton @click="load">刷新</NButton>
        <NButton type="primary" @click="showCreate = true">新建任务</NButton>
      </NSpace>
    </div>

    <NSpace style="margin-bottom: 14px">
      <NSelect
        v-model:value="statusFilter"
        :options="statusOptions"
        placeholder="全部状态"
        clearable
        style="width: 180px"
        @update:value="load"
      />
      <NSelect
        v-model:value="projectFilter"
        :options="projects.map((p) => ({ label: p.name, value: p.name }))"
        placeholder="全部项目"
        clearable
        style="width: 180px"
        @update:value="load"
      />
    </NSpace>

    <NDataTable
      :columns="columns"
      :data="threads"
      :loading="loading"
      :row-props="(row: ThreadSummary) => ({ style: 'cursor:pointer', onClick: () => router.push(`/threads/${row.id}`) })"
      :pagination="{ pageSize: 20 }"
      size="small"
    />

    <NModal v-model:show="showCreate" preset="card" title="新建任务" style="width: 560px">
      <NAlert v-if="!projects.length" type="info" :bordered="false" style="margin-bottom: 12px">
        还没有项目：Agent 需要一个工作目录才能干活。
        <NButton text type="primary" @click="goCreateProject">去创建项目</NButton>
      </NAlert>
      <NForm label-placement="top">
        <NFormItem label="项目">
          <NSelect
            v-model:value="form.project"
            :options="projects.map((p) => ({ label: `${p.name} · ${p.workspace_dir}`, value: p.name }))"
            placeholder="选择项目（先在“项目”页创建）"
          />
        </NFormItem>
        <NFormItem label="标题">
          <NInput v-model:value="form.title" placeholder="例如：给 README 补一节使用说明" />
        </NFormItem>
        <NFormItem label="目标（Agent 的输入）">
          <NInput
            v-model:value="form.goal"
            type="textarea"
            :rows="4"
            placeholder="描述希望 Agent 完成的事情，例如：读取 README，补充安装章节，然后调用 finish。"
          />
        </NFormItem>
      </NForm>
      <template #footer>
        <NSpace justify="end">
          <NButton @click="showCreate = false">取消</NButton>
          <NButton type="primary" :loading="creating" @click="createThread">创建</NButton>
        </NSpace>
      </template>
    </NModal>
  </div>
</template>
