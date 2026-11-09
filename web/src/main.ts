import { createApp } from "vue";
import { createRouter, createWebHistory } from "vue-router";
import App from "./App.vue";
import Approvals from "./views/Approvals.vue";
import Dashboard from "./views/Dashboard.vue";
import Models from "./views/Models.vue";
import Projects from "./views/Projects.vue";
import Review from "./views/Review.vue";
import Superagent from "./views/Superagent.vue";
import ThreadDetail from "./views/ThreadDetail.vue";
import Threads from "./views/Threads.vue";
import "./styles.css";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", component: Dashboard },
    { path: "/superagent", component: Superagent },
    { path: "/threads", component: Threads },
    { path: "/threads/:id", component: ThreadDetail },
    { path: "/review", component: Review },
    { path: "/approvals", component: Approvals },
    { path: "/projects", component: Projects },
    { path: "/models", component: Models },
  ],
});

createApp(App).use(router).mount("#app");
