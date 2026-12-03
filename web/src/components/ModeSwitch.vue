<script setup lang="ts">
import { useRouter } from "vue-router";
import { setSimpleMode, simpleMode } from "../uiMode";

const router = useRouter();

function go(simple: boolean) {
  if (simple === simpleMode.value) return;
  setSimpleMode(simple);
  router.push(simple ? "/" : "/dashboard");
}
</script>

<template>
  <div class="mode-switch" role="tablist" aria-label="模式切换">
    <button
      type="button"
      role="tab"
      :aria-selected="simpleMode"
      :class="{ on: simpleMode }"
      @click="go(true)"
    >
      简单模式
    </button>
    <button
      type="button"
      role="tab"
      :aria-selected="!simpleMode"
      :class="{ on: !simpleMode }"
      @click="go(false)"
    >
      专家模式
    </button>
  </div>
</template>

<style scoped>
.mode-switch {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  border-radius: 9px;
  background: rgba(127, 127, 127, 0.16);
}
.mode-switch button {
  border: 0;
  background: transparent;
  color: inherit;
  opacity: 0.72;
  font: inherit;
  font-size: 12.5px;
  line-height: 1;
  padding: 6px 12px;
  border-radius: 7px;
  cursor: pointer;
}
.mode-switch button:hover {
  opacity: 1;
}
.mode-switch button.on {
  background: var(--accent, #2f6feb);
  color: #fff;
  opacity: 1;
  font-weight: 600;
  box-shadow: 0 1px 2px rgba(16, 24, 40, 0.18);
}
</style>
