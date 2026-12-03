import { createApp } from "vue";
import { createRouter, createWebHistory } from "vue-router";
import App from "./App.vue";
import Approvals from "./views/Approvals.vue";
import Dashboard from "./views/Dashboard.vue";
import Models from "./views/Models.vue";
import Projects from "./views/Projects.vue";
import Review from "./views/Review.vue";
import SimpleMode from "./views/SimpleMode.vue";
import Superagent from "./views/Superagent.vue";
import ThreadDetail from "./views/ThreadDetail.vue";
import Threads from "./views/Threads.vue";
import { setSimpleMode } from "./uiMode";
import "./styles.css";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", component: SimpleMode },
    { path: "/simple", component: SimpleMode },
    { path: "/dashboard", component: Dashboard },
    { path: "/superagent", component: Superagent },
    { path: "/threads", component: Threads },
    { path: "/threads/:id", component: ThreadDetail },
    { path: "/review", component: Review },
    { path: "/approvals", component: Approvals },
    { path: "/projects", component: Projects },
    { path: "/models", component: Models },
  ],
});

router.beforeEach((to) => {
  setSimpleMode(to.path === "/" || to.path === "/simple");
});

createApp(App).use(router).mount("#app");
