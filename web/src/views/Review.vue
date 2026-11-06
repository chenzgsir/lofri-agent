<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import {
  NAlert,
  NButton,
  NCard,
  NForm,
  NFormItem,
  NInput,
  NSelect,
  NSpace,
  useMessage,
} from "naive-ui";
import { api, type Project } from "../api";

const router = useRouter();
const message = useMessage();
const projects = ref<Project[]>([]);
const loading = ref(false);
const starting = ref(false);
const error = ref("");
const form = ref({ project: "", base: "main", head: "HEAD", focus: "" });

onMounted(load);

async function load() {
  loading.value = true;
  try {
    projects.value = await api.projects();
    if (!form.value.project && projects.value.length) {
      form.value.project = projects.value[0].name;
    }
  } catch (err) {
    message.error(err instanceof Error ? err.message : String(err));
  } finally {
    loading.value = false;
  }
}

async function startReview() {
  if (!form.value.project) {
    message.warning("请选择项目");
    return;
  }
  error.value = "";
  starting.value = true;
  try {
    const result = await api.review({
      project: form.value.project,
      base: form.value.base.trim() || "main",
      head: form.value.head.trim() || "HEAD",
      focus: form.value.focus.trim(),
    });
    if (result.run_error) {
      message.warning(`任务已创建，但启动失败：${result.run_error}`);
    } else {
      message.success("预评审已启动");
    }
    router.push(`/threads/${result.thread_id}`);
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err);
  } finally {
    starting.value = false;
  }
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h1 class="page-title">PR 预评审</h1>
        <div class="page-sub">
          对分支变更做结构化评审：git diff → 阅读上下文 →（可选）跑测试 → 输出 review.md
        </div>
      </div>
    </div>

    <NAlert v-if="error" type="error" style="margin-bottom: 14px">{{ error }}</NAlert>

    <div style="display: grid; grid-template-columns: 1.3fr 1fr; gap: 16px">
      <NCard size="small" title="发起评审">
        <NForm label-placement="top">
          <NFormItem label="项目">
            <NSelect
              v-model:value="form.project"
              :options="projects.map((p) => ({ label: `${p.name} · ${p.workspace_dir}`, value: p.name }))"
              :loading="loading"
              placeholder="选择项目"
            />
          </NFormItem>
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px">
            <NFormItem label="Base ref">
              <NInput v-model:value="form.base" placeholder="main" />
            </NFormItem>
            <NFormItem label="Head ref">
              <NInput v-model:value="form.head" placeholder="HEAD" />
            </NFormItem>
          </div>
          <NFormItem label="额外关注（可选）">
            <NInput
              v-model:value="form.focus"
              type="textarea"
              :rows="3"
              placeholder="例如：重点看并发安全、错误处理、测试覆盖"
            />
          </NFormItem>
          <NSpace>
            <NButton type="primary" :loading="starting" @click="startReview">
              发起预评审并运行
            </NButton>
          </NSpace>
        </NForm>
      </NCard>

      <NCard size="small" title="Agent 会怎么做">
        <ol style="font-size: 13px; line-height: 1.9; padding-left: 18px; opacity: 0.85">
          <li>`git diff base...head` 获取变更</li>
          <li>读取相关文件，理解上下文</li>
          <li>需要时运行测试/静态检查（触发审批，走沙箱）</li>
          <li>写入 `review.md`：结论 + 摘要 + 分级问题 + 测试建议</li>
          <li>调用 finish 结束，产物可在任务详情下载/预览</li>
        </ol>
        <NAlert type="info" :bordered="false" style="margin-top: 10px">
          只读变更，不会 commit/push；测试命令是否放行由你审批。
        </NAlert>
      </NCard>
    </div>
  </div>
</template>
