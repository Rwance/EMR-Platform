/** 平台启动只加载公共基础样式；三个业务域自行加载其样式。 */
import {createApp} from 'vue';
import App from './App.vue';
import './shared/styles/tokens.css';
import './shared/styles/workspace.css';
import './shared/styles/components.css';
import './shared/styles/maps.css';
import 'leaflet/dist/leaflet.css';
createApp(App).mount('#app');
