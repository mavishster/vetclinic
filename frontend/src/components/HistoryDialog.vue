<template>
  <!-- История изменений записи (ADR-029): кто, когда, что было и что стало. -->
  <q-dialog ref="dialog" @hide="onDialogHide">
    <q-card style="min-width: 360px; max-width: 760px; width: 90vw">
      <q-card-section class="row items-center">
        <div class="text-h6">История изменений</div>
        <q-space />
        <q-btn flat round dense icon="close" v-close-popup />
      </q-card-section>
      <q-card-section v-if="loading" class="flex flex-center"><q-spinner size="32px" color="primary" /></q-card-section>
      <q-card-section v-else-if="!rows.length" class="text-grey-7">Изменений нет.</q-card-section>
      <q-list v-else separator style="max-height: 70vh; overflow: auto">
        <q-item v-for="(row, i) in rows" :key="i" class="column">
          <div class="text-weight-medium">{{ when(row.at) }} · {{ row.user }}
            <span v-if="row.type === '+'" class="text-grey-7"> — запись создана</span></div>
          <div v-for="change in row.changes" :key="change.field" class="q-mt-xs">
            <div class="text-caption text-grey-7">{{ change.label }}</div>
            <div class="row q-col-gutter-sm">
              <div class="col-12 col-sm-6"><div class="text-caption text-negative">было</div><div class="history-value" v-html="show(change.old)" /></div>
              <div class="col-12 col-sm-6"><div class="text-caption text-positive">стало</div><div class="history-value" v-html="show(change.new)" /></div>
            </div>
            <q-btn v-if="restorable.includes(change.field)" flat dense no-caps size="sm" color="primary" icon="restore"
              label="Вернуть «было»" @click="onDialogOK({ field: change.field, value: change.old })" />
          </div>
        </q-item>
      </q-list>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useDialogPluginComponent } from 'quasar'
import { apiGet } from '@/api'

const props = defineProps({ model: { type: String, required: true }, id: { type: String, required: true },
  restorable: { type: Array, default: () => [] } })
defineEmits([...useDialogPluginComponent.emits])
const { dialogRef: dialog, onDialogHide, onDialogOK } = useDialogPluginComponent()
const loading = ref(true)
const rows = ref([])

const when = (value) => new Date(value).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' })
// Текст медкарты — HTML (очищен на сервере, core.html.clean); остальное — как текст.
const escape = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
const show = (value) => (value === null || value === '' ? '<span class="text-grey-6">—</span>'
  : /^\s*</.test(String(value)) ? String(value) : escape(value))

onMounted(async () => {
  const { data } = await apiGet(`core/history/?model=${props.model}&id=${props.id}`)
  rows.value = data ?? []
  loading.value = false
})
</script>

<style scoped>
.history-value { max-height: 160px; overflow: auto; border-left: 2px solid rgba(128,128,128,.3); padding-left: 8px; }
</style>
