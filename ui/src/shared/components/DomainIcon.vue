<script setup lang="ts">
/** 工作台本地线性图标，不依赖图标CDN。 */
defineProps<{kind:string}>();
</script>
<template><svg viewBox="0 0 24 24" width="25" height="25" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path v-if="kind==='signal'||kind==='occupancy'" d="M2 12h4l2-7 4 14 4-11 2 4h4"/><g v-else-if="kind==='parameters'"><path d="M4 3v18M12 3v18M20 3v18"/><path d="M1 8h6M9 16h6M17 9h6"/></g><g v-else-if="kind==='field'"><path d="m2 7 10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5"/></g><g v-else-if="kind==='trajectory'"><path d="M4 18 9 8l6 5 5-9" stroke-dasharray="3 3"/><circle cx="4" cy="18" r="2"/><circle cx="9" cy="8" r="2"/><circle cx="15" cy="13" r="2"/><circle cx="20" cy="4" r="2"/></g><g v-else><path d="M4 3h14l3 3v15H4Z"/><path d="M8 8h8M8 12h8M8 16h5"/><path d="m14 16 2 2 4-5"/></g></svg></template>
