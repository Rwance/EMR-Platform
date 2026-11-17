<script setup lang="ts">
import {ref} from 'vue';
import LegacyApp from './LegacyApp.vue';
import Workbench from './CalculationWorkbench.vue';
const showLegacy = ref(false);
</script>
<template>
  <template v-if="showLegacy"><button class="return-workbench" @click="showLegacy=false">← 返回三任务工作台</button><LegacyApp /></template>
  <Workbench v-else @legacy="showLegacy=true" />
</template>
<style>.return-workbench{position:fixed;bottom:12px;left:24px;z-index:3000;background:#edf8fa;color:#0c4657;font-size:12px}</style>
