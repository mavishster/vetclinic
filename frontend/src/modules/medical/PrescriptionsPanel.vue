<template>
  <div>
    <q-markup-table flat bordered dense wrap-cells>
      <thead>
        <tr>
          <th class="text-left" style="min-width: 220px">Препарат</th><th class="text-left">Доза</th>
          <th class="text-left">Способ</th><th class="text-left">Кратность</th><th>Дней</th>
          <th class="text-left">Примечание</th><th class="text-left">Продать</th><th />
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, i) in rows" :key="row._key">
          <td>
            <q-select v-model="row.item" :options="row.options" option-value="id" option-label="name" emit-value map-options
              use-input fill-input hide-selected input-debounce="300" dense borderless :readonly="!editable"
              :input-value="row.drug_name" placeholder="из прайса или своё название"
              @filter="(text, update, abort) => search(row, text, update, abort)"
              @input-value="(text) => onTyped(row, text)" @update:model-value="(id) => onPicked(row, id)">
              <!-- Разделы: аналоги по действующему веществу и препараты той же группы -->
              <template #option="scope">
                <div>
                  <q-item-label v-if="scope.opt.header" header class="text-caption text-weight-medium q-py-xs">{{ scope.opt.header }}</q-item-label>
                  <q-item v-bind="scope.itemProps">
                    <q-item-section>
                      <q-item-label>{{ scope.opt.name }}</q-item-label>
                      <q-item-label v-if="scope.opt.section_note" caption>{{ scope.opt.section_note }}</q-item-label>
                    </q-item-section>
                  </q-item>
                </div>
              </template>
            </q-select>
          </td>
          <td style="width: 90px"><q-input v-model="row.dose" dense borderless placeholder="1 таб." :readonly="!editable" /></td>
          <td style="width: 140px">
            <q-select v-model="row.route" :options="ROUTES" emit-value map-options dense borderless :readonly="!editable" />
          </td>
          <td style="width: 140px"><q-input v-model="row.frequency" dense borderless placeholder="2 раза в день" :readonly="!editable" /></td>
          <td style="width: 60px"><q-input v-model.number="row.days" type="number" min="1" dense borderless input-class="text-center" :readonly="!editable" /></td>
          <td><q-input v-model="row.comment" dense borderless placeholder="после еды" :readonly="!editable" /></td>
          <td style="width: 150px">
            <div v-if="row.units.length" class="row no-wrap items-center q-gutter-x-xs">
              <q-input v-model="row.sell_qty" type="number" min="0" step="1" dense borderless style="width: 48px"
                input-class="text-right" placeholder="0" :readonly="!editable" />
              <q-select v-model="row.sell_unit" :options="row.units" option-value="id" option-label="unit_name" emit-value
                map-options dense borderless :readonly="!editable" />
            </div>
            <span v-else class="text-caption text-grey-6">—</span>
          </td>
          <td class="text-right">
            <q-btn v-if="editable" flat round dense size="sm" icon="close" @click="rows.splice(i, 1); changed()" />
          </td>
        </tr>
        <tr v-if="!rows.length"><td colspan="8" class="text-grey-7">Назначений нет</td></tr>
      </tbody>
    </q-markup-table>
    <div class="row items-center q-mt-sm q-gutter-sm">
      <q-btn v-if="editable" flat dense no-caps color="primary" icon="add" label="Назначение" @click="add" />
      <q-space />
      <span class="text-caption" :class="['error', 'offline', 'conflict'].includes(editor.status.value) ? 'text-negative' : 'text-grey-7'">
        {{ editor.statusText.value }}</span>
      <q-btn v-if="editable" outline dense color="primary" icon="save" label="Сохранить" :loading="editor.status.value === 'saving'"
        @click="saveNow" />
      <q-btn flat dense icon="print" label="Памятка владельцу" @click="print" />
    </div>
    <div class="text-caption text-grey-7 q-mt-xs">
      «Продать» — сколько препарата отпускаете на руки: он попадёт в счёт по этой записи вместе с отмеченным через «@».
    </div>
    <div v-if="error" class="text-negative q-mt-xs">{{ error }}</div>
  </div>
</template>

<script setup>
// Структурированные назначения: препарат (из прайса или название), доза, способ, кратность,
// сколько дней; «продать» — в счёт. Памятка владельцу печатается одной кнопкой.
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { apiGet, apiPut, fieldErrors } from '@/api'
import { withHeaders } from '@/modules/catalog/sections'
import { tabId, useEditor } from '@/composables/useEditor'

const props = defineProps({ visit: { type: Object, required: true }, canEdit: { type: Boolean, default: false } })
const emit = defineEmits(['changed'])
const ROUTES = [
  { value: 'oral', label: 'внутрь' }, { value: 'sc', label: 'подкожно' }, { value: 'im', label: 'внутримышечно' },
  { value: 'iv', label: 'внутривенно' }, { value: 'topical', label: 'наружно' }, { value: 'eyes', label: 'в глаза' },
  { value: 'ears', label: 'в уши' }, { value: 'rectal', label: 'ректально' }, { value: 'other', label: 'другое' },
]
const rows = ref([])
const error = ref('')
let keySeq = 0
let applying = 0

function toRow(p) {
  return {
    _key: `r${++keySeq}`,
    item: p.item, drug_name: p.drug_name, dose: p.dose, route: p.route, frequency: p.frequency, days: p.days,
    comment: p.comment, sell_unit: p.sell_unit, sell_qty: p.sell_qty ? Number(p.sell_qty) : null,
    options: p.item ? [{ id: p.item, name: p.drug_name }] : [],
    units: p.sell_unit ? [{ id: p.sell_unit, unit_name: p.sell_unit_name }] : [],
  }
}
// Назначения сохраняются сами, как и остальная запись (ADR-029): через 2 секунды после ввода,
// под той же блокировкой правки приёма. Несохранённое — в черновике на этом компьютере.
async function setRows(prescriptions) {
  applying++
  rows.value = (prescriptions || []).map(toRow)
  await nextTick()
  applying--
}
const body = () => rows.value.filter((r) => r.item || r.drug_name.trim()).map((r) => ({
  item: r.item, drug_name: r.drug_name, dose: r.dose, route: r.route, frequency: r.frequency, days: r.days || null,
  comment: r.comment, sell_unit: r.sell_qty ? r.sell_unit : null, sell_qty: r.sell_qty || null,
}))
const editor = useEditor({
  draftKey: () => `visit-rx:${props.visit.id}`,
  lock: () => ({ model: 'medical.visit', id: props.visit.id }),
  draft: () => ({ rows: body() }),
  reload: async () => {
    const { ok, data } = await apiGet(`medical/visits/${props.visit.id}/`)
    if (ok) {
      emit('changed', data)
      await setRows(data.prescriptions)
      editor.loaded()
    }
  },
  save: async () => {
    error.value = ''
    // Всё, что на экране (и строки без препарата, которые ещё заполняют), — чтобы понять,
    // меняли ли что-то за время сохранения.
    const onScreen = () => JSON.stringify(rows.value.map(({ options, units, ...r }) => r))
    const sent = onScreen()
    const result = await apiPut(`medical/visits/${props.visit.id}/prescriptions/`, { rows: body(), tab: tabId() }, { quiet: true })
    if (!result.ok) {
      error.value = result.data?.detail || Object.values(fieldErrors(result.data))[0] || ''
      return result
    }
    emit('changed', result.data)
    // Если за время сохранения ничего не меняли — показать сохранённое (с id препаратов).
    const emptyRows = rows.value.some((r) => !r.item && !r.drug_name.trim())
    if (onScreen() === sent && !emptyRows) await setRows(result.data.prescriptions)
    return result
  },
})
const editable = computed(() => props.canEdit && !editor.readonly.value)
const changed = () => {
  if (!applying && props.canEdit) editor.touch()
}
watch(rows, changed, { deep: true })
watch(() => props.visit.id, async () => {
  await setRows(props.visit.prescriptions)
  editor.loaded()
}, { immediate: true })
onMounted(async () => {
  const draft = await editor.offerDraft((d) => JSON.stringify(d?.rows) !== JSON.stringify(body()))
  if (draft) {
    applying++
    rows.value = draft.rows.map((r) => toRow({ ...r, sell_unit_name: '' }))
    await nextTick()
    applying--
    editor.touch()
  }
})

function add() {
  rows.value.push({ _key: `r${++keySeq}`, item: null, drug_name: '', dose: '', route: 'oral', frequency: '', days: null, comment: '', sell_unit: null, sell_qty: null, options: [], units: [] })
}

async function search(row, text, update, abort) {
  if (text.trim().length < 2) return update(() => (row.options = []))
  // suggest=1: по названию (с опечатками), аналоги по веществу, препараты той же группы.
  const { ok, data } = await apiGet(`catalog/items/?kind=goods&active=true&suggest=1&search=${encodeURIComponent(text)}`)
  if (!ok) return abort()
  update(() => (row.options = withHeaders(data.results || []).map((i) => ({
    id: i.id, name: i.name, units: i.units.filter((u) => u.for_sale), header: i.header, section_note: i.section_note,
  }))))
}

// Набрали своё название, не выбирая из прайса — это просто текст назначения.
function onTyped(row, text) {
  row.drug_name = text
  if (row.item && row.options.find((o) => o.id === row.item)?.name !== text) {
    row.item = null
    row.units = []
    row.sell_unit = null
  }
}

function onPicked(row, id) {
  const option = row.options.find((o) => o.id === id)
  row.drug_name = option?.name || row.drug_name
  row.units = option?.units || []
  row.sell_unit = row.units[0]?.id || null
}

async function saveNow() {
  editor.touch()
  await editor.flush()
}

async function print() {
  if (props.canEdit) await editor.flush()
  window.open(`/api/medical/visits/${props.visit.id}/print-prescriptions/`, '_blank')
}
</script>
