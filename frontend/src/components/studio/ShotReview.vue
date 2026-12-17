<script setup lang="ts">
import { computed } from 'vue'
import { ElButton } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import type { StoryboardReview } from '@/api/storyboards'

const props = defineProps<{ review: StoryboardReview }>()
const emit = defineEmits<{ locate: [id: number] }>()
const { t } = useI18n()
const links = computed(() => {
  const ids = new Map<string, number>()
  for (const [id, messages] of Object.entries(props.review.shot_issues ?? {})) {
    for (const message of messages) ids.set(message, Number(id))
  }
  return ids
})
</script>

<template>
  <div class="review">
    <div v-if="review.blockers.length" class="blockers">
      <b>{{ t('studio.storyboardPanel.previewOnly') }}</b>
      <div v-for="(issue, i) in review.blockers" :key="i">
        {{ issue }}
        <el-button v-if="links.has(issue)" link type="primary" @click="emit('locate', links.get(issue)!)">{{ t('ui.jump') }}</el-button>
      </div>
    </div>
    <details v-if="review.warnings.length">
      <summary>{{ t('studio.storyboardPanel.review', { n: review.warnings.length }) }}</summary>
      <ol><li v-for="(issue, i) in review.warnings" :key="i">
        {{ issue }}
        <el-button v-if="links.has(issue)" link type="primary" @click="emit('locate', links.get(issue)!)">{{ t('ui.jump') }}</el-button>
      </li></ol>
    </details>
    <small>{{ t('studio.storyboardPanel.manualCheck') }}</small>
  </div>
</template>

<style scoped>
.review { color: var(--color-muted); line-height: 1.8; overflow-wrap: anywhere; }
summary { cursor: pointer; color: var(--color-primary); margin: 10px 0; }
ol,.blockers { max-height: 30vh; overflow: auto; }
.blockers { background: #362b20; color: #ffd59d; padding: 14px; border-radius: 8px; margin-bottom: 10px; }
</style>
