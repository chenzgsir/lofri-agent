<script setup lang="ts">
import { computed } from "vue";
import { marked } from "marked";
import DOMPurify from "dompurify";

const props = defineProps<{ text: string }>();

marked.setOptions({ gfm: true, breaks: true });

DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A") {
    node.setAttribute("target", "_blank");
    node.setAttribute("rel", "noopener noreferrer");
  }
});

const html = computed(() => DOMPurify.sanitize(marked.parse(props.text ?? "") as string));
</script>

<template>
  <div class="md" v-html="html" />
</template>

<style scoped>
.md {
  line-height: 1.65;
  word-break: break-word;
}
.md :deep(p) {
  margin: 0 0 8px;
}
.md :deep(p:last-child) {
  margin-bottom: 0;
}
.md :deep(h1),
.md :deep(h2),
.md :deep(h3),
.md :deep(h4) {
  margin: 12px 0 6px;
  font-size: 14px;
  font-weight: 650;
}
.md :deep(ul),
.md :deep(ol) {
  margin: 6px 0 8px;
  padding-left: 20px;
}
.md :deep(li) {
  margin: 2px 0;
}
.md :deep(code) {
  padding: 1px 5px;
  border-radius: 5px;
  background: rgba(127, 127, 127, 0.16);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12.5px;
}
.md :deep(pre) {
  margin: 8px 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(127, 127, 127, 0.12);
  overflow-x: auto;
}
.md :deep(pre code) {
  padding: 0;
  background: none;
}
.md :deep(table) {
  border-collapse: collapse;
  margin: 8px 0;
  font-size: 12.5px;
}
.md :deep(th),
.md :deep(td) {
  padding: 4px 10px;
  border: 1px solid rgba(127, 127, 127, 0.28);
  text-align: left;
}
.md :deep(th) {
  background: rgba(127, 127, 127, 0.1);
  font-weight: 600;
}
.md :deep(blockquote) {
  margin: 8px 0;
  padding: 2px 12px;
  border-left: 3px solid rgba(127, 127, 127, 0.35);
  color: inherit;
  opacity: 0.85;
}
.md :deep(a) {
  color: var(--accent, #2f6feb);
  text-decoration: none;
}
.md :deep(hr) {
  border: none;
  border-top: 1px solid rgba(127, 127, 127, 0.25);
  margin: 10px 0;
}
</style>
