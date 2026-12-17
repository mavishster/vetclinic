<template>
  <!-- Состояние сохранения и правки записи (ADR-029): всегда на виду. -->
  <div class="row items-center no-wrap q-gutter-x-sm editor-status">
    <q-icon :name="icon" :color="color" size="20px" />
    <span :class="`text-${color}`" class="text-body2">{{ editor.statusText.value }}</span>
    <q-btn v-if="editor.status.value === 'readonly'" flat dense no-caps color="primary" icon="pan_tool"
      label="Попросить правку" @click="ask" />
    <q-btn v-if="['error', 'offline', 'dirty'].includes(editor.status.value)" flat dense no-caps color="primary"
      icon="refresh" label="Сохранить сейчас" @click="editor.flush()" />
    <q-btn v-if="history" flat dense round icon="history" @click="$emit('history')"><q-tooltip>История изменений</q-tooltip></q-btn>
  </div>

  <q-banner v-if="editor.lock.mine && editor.lock.requested_by" dense class="bg-amber-2 text-black q-mt-sm rounded-borders">
    <template #avatar><q-icon name="pan_tool" /></template>
    {{ editor.lock.requested_by }} просит внести изменения в эту запись.
    <template #action>
      <q-btn flat color="primary" label="Передать правку" @click="editor.handover()" />
    </template>
  </q-banner>

  <q-banner v-if="editor.alarm.value" dense class="bg-negative text-white q-mt-sm rounded-borders">
    <template #avatar><q-icon name="cloud_off" /></template>
    Данные не сохраняются на сервере уже больше минуты. Введённое хранится только на этом компьютере —
    не закрывайте браузер и не переходите за другой компьютер, пока статус не станет «Сохранено».
  </q-banner>
</template>

<script setup>
import { computed } from 'vue'
import { useQuasar } from 'quasar'

const props = defineProps({ editor: { type: Object, required: true }, history: { type: Boolean, default: false } })
defineEmits(['history'])
const $q = useQuasar()

const icon = computed(() => ({
  saved: 'cloud_done', dirty: 'edit', saving: 'cloud_upload', offline: 'cloud_off', error: 'error',
  conflict: 'call_split', readonly: 'lock',
}[props.editor.status.value] || 'edit'))
const color = computed(() => ({
  saved: 'positive', dirty: 'grey-8', saving: 'grey-8', offline: 'negative', error: 'negative',
  conflict: 'warning', readonly: 'primary',
}[props.editor.status.value] || 'grey-8'))

async function ask() {
  await props.editor.requestEdit()
  $q.notify({ type: 'info', message: `Попросили правку у ${props.editor.lock.user}. Как только передаст — можно вносить изменения.` })
}
</script>
