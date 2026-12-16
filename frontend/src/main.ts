import { createApp } from "vue";
import AdminApp from "./AdminApp.vue";
import App from "./App.vue";
import TgApp from "./TgApp.vue";
import "./style.css";

const path = window.location.pathname;
const app = path.startsWith("/admin") ? AdminApp : path.startsWith("/tg") ? TgApp : App;
createApp(app).mount("#app");
