<script setup lang="ts">
/** 有界滚动面板，负责焦点回收和键盘关闭；不持有业务状态。 */
import { nextTick, onBeforeUnmount, ref, watch } from 'vue';
const props = defineProps<{
    open: boolean;
    title: string;
    wide?: boolean;
}>();
const emit = defineEmits<{
    close: [
    ];
}>();
const panel = ref<HTMLElement | null>(null);
let previousFocus: HTMLElement | null = null;
function keyboard(event: KeyboardEvent) {
    if (!props.open)
        return;
    if (event.key === 'Escape') {
        event.preventDefault();
        emit('close');
    }
    if (event.key !== 'Tab')
        return;
    const elements = Array.from(panel.value?.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),[tabindex="0"]') || []).filter(element => element.getClientRects().length);
    const first = elements[0], last = elements.at(-1);
    if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
    }
    if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
    }
}
watch(() => props.open, async (open) => {
    if (open) {
        previousFocus = document.activeElement as HTMLElement;
        document.addEventListener('keydown', keyboard);
        await nextTick();
        panel.value?.focus();
    }
    else {
        document.removeEventListener('keydown', keyboard);
        previousFocus?.focus();
    }
}, { immediate: true });
onBeforeUnmount(() => document.removeEventListener('keydown', keyboard));
</script>
<template>
  <div v-show="open" class="drawer-backdrop" @mousedown.self="emit('close')">
    <section ref="panel" class="situation-drawer" :class="{wide}" role="dialog" aria-modal="true" :aria-label="title" tabindex="-1">
      <div class="drawer-heading">
        <h2>
          {{title}}
        </h2>
        <button class="icon-button" aria-label="关闭面板" @click="emit('close')">
          ✕
        </button>
      </div>
      <div class="drawer-body">
        <slot/>
      </div>
    </section>
  </div>
</template>
