import { createApp } from "vue";
import AdminApp from "./AdminApp.vue";
import App from "./App.vue";
import "./style.css";

const isAdmin = window.location.pathname.startsWith("/admin");
createApp(isAdmin ? AdminApp : App).mount("#app");
