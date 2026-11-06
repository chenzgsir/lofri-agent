<script setup lang="ts">
import { onMounted, ref } from "vue";
import {
  NButton,
  NCard,
  NDataTable,
  NForm,
  NFormItem,
  NInput,
  NModal,
  NSpace,
  useMessage,
} from "naive-ui";
import { api, type Project } from "../api";

const message = useMessage();
const projects = ref<Project[]>([]);
const loading = ref(false);
const showCreate = ref(false);
const creating = ref(false);
const form = ref({ name: "", path: "" });

const columns = [
  { title: "名称", key: "name", width: 160 },
  {
    title: "工作目录",
    key: "workspace_dir",
    render: (row: Project) => row.workspace_dir,
  },
  { title: "任务数", key: "thread_count", width: 90 },
  { title: "并发上限", key: "max_parallel", width: 100 },
  {
    title: "沙箱",
    key: "sandbox",
    width: 100,
    render: (row: Project) => row.sandbox,
  },
  {
    title: "信任等级",
    key: "trust_level",
    width: 110,
    render: (row: Project) => row.trust_level,
  },
  {
    title: "GitHub",
    key: "github_repo",
    render: (row: Project) => row.github_repo || "—",
  },
];

onMounted(load);

async function load() {
  loading.value = true;
  try {
    projects.value = await api.projects();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

async function createProject() {
  if (!form.value.name.trim() || !form.value.path.trim()) {
    message.warning("请填写名称和工作目录");
    return;
  }
  creating.value = true;
  try {
    await api.createProject(form.value.name.trim(), form.value.path.trim());
    message.success("项目已创建");
    showCreate.value = false;
    form.value = { name: "", path: "" };
    await load();
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    creating.value = false;
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">项目</h1>
        <div class="page-sub">项目 = 工作目录 + 并发配额 + 后续的工具/网络策略</div>
      </div>
      <NSpace>
        <NButton @click="load">刷新</NButton>
        <NButton type="primary" @click="showCreate = true">新建项目</NButton>
      </NSpace>
    </div>

    <NDataTable
      :columns="columns"
      :data="projects"
      :loading="loading"
      size="small"
      :pagination="false"
    />

    <NModal v-model:show="showCreate" preset="card" title="新建项目" style="width: 560px">
      <NForm label-placement="top">
        <NFormItem label="项目名">
          <NInput v-model:value="form.name" placeholder="例如 demo" />
        </NFormItem>
        <NFormItem label="工作目录（服务端绝对路径）">
          <NInput
            v-model:value="form.path"
            placeholder="例如 E:\\project\\SlomwAgent\\workspaces\\demo"
          />
        </NFormItem>
      </NForm>
      <template #footer>
        <NSpace justify="end">
          <NButton @click="showCreate = false">取消</NButton>
          <NButton type="primary" :loading="creating" @click="createProject">创建</NButton>
        </NSpace>
      </template>
    </NModal>
  </div>
</template>
