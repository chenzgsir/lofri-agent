import { ref } from "vue";

export const simpleMode = ref(localStorage.getItem("lofri-mode") !== "expert");
export const dark = ref(localStorage.getItem("lofri-theme") !== "light");

export function setSimpleMode(value: boolean) {
  simpleMode.value = value;
  localStorage.setItem("lofri-mode", value ? "simple" : "expert");
}

export function toggleTheme() {
  dark.value = !dark.value;
  localStorage.setItem("lofri-theme", dark.value ? "dark" : "light");
}
