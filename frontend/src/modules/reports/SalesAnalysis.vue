<template>
  <div>
    <!-- Что смотрим -->
    <div class="row q-col-gutter-sm items-start q-mb-sm">
      <q-select v-model="items" :options="itemOptions" option-value="id" option-label="name" emit-value map-options multiple
        use-chips use-input input-debounce="300" outlined dense clearable label="Позиции (все, если пусто)"
        class="col-12 col-md-5" @filter="searchItems" @update:model-value="load" />
      <q-select v-model="groups" :options="groupOptions" option-value="id" option-label="name" emit-value map-options multiple
        use-chips outlined dense clearable label="Группы" class="col-12 col-sm-6 col-md-3" @update:model-value="load" />
      <q-select v-model="performers" :options="performerOptions" option-value="id" option-label="name" emit-value map-options
        multiple use-chips outlined dense clearable label="Исполнители" class="col-12 col-sm-6 col-md-4" @update:model-value="load" />
    </div>
    <div class="row q-col-gutter-sm items-center q-mb-md">
      <q-input v-model="search" dense outlined clearable debounce="400" label="Часть названия" class="col-12 col-sm-3"
        @update:model-value="load" />
      <q-btn-toggle v-model="kind" no-caps unelevated dense toggle-color="primary" @update:model-value="load"
        :options="[{ label: 'Всё', value: '' }, { label: 'Услуги', value: 'service' }, { label: 'Товары', value: 'goods' }]" />
      <q-select v-model="group1" :options="DIMS" emit-value map-options outlined dense label="Группировать по"
        class="col-6 col-sm-2" @update:model-value="load" />
      <q-select v-model="group2" :options="[{ label: '—', value: '' }, ...DIMS.filter((d) => d.value !== group1)]" emit-value map-options
        outlined dense label="и затем по" class="col-6 col-sm-2" @update:model-value="load" />
      <q-space />
      <q-btn outline color="primary" icon="download" label="Excel" :href="`/api/billing/reports/analysis/?${query}&export=xlsx`" />
    </div>

    <!-- Итоги -->
    <div class="row q-col-gutter-md q-mb-md">
      <div v-for="t in totalCards" :key="t.label" class="col-6 col-sm-4 col-md-2">
        <q-card flat bordered><q-card-section class="q-py-sm">
          <div class="text-caption text-grey-7">{{ t.label }}</div>
          <div class="text-h6">{{ t.value }}</div>
        </q-card-section></q-card>
      </div>
    </div>

    <q-table :rows="rows" :columns="columns" row-key="id" flat bordered dense :loading="loading" :pagination="{ rowsPerPage: 100 }"
      no-data-label="За период ничего не найдено" rows-per-page-label="Строк на странице" @row-click="(e, row) => openLines(row)">
      <template #body-cell-bar="props">
        <q-td :props="props" style="min-width: 110px">
          <q-linear-progress :value="max ? Number(props.row.amount) / max : 0" color="primary" track-color="transparent" rounded size="8px" />
        </q-td>
      </template>
    </q-table>
    <div class="text-caption text-grey-7 q-mt-xs">
      Нажмите на строку — откроются счета, из которых она сложилась. Считаются проведённые счета, включая перенесённые из VetManager.
      Количество показывается, когда в строке одна позиция.
    </div>

    <!-- Строки счетов выбранной строки -->
    <q-dialog v-model="linesOpen" full-width>
      <q-card>
        <q-card-section class="row items-center q-gutter-sm">
          <div class="text-h6 col-grow">{{ linesTitle }}</div>
          <q-btn outline color="primary" icon="download" label="Excel" :href="`/api/billing/reports/analysis/lines/?${linesQuery}&export=xlsx`" />
          <q-btn flat round icon="close" v-close-popup />
        </q-card-section>
        <q-card-section class="q-pt-none">
          <div v-if="detail?.truncated" class="text-warning q-mb-sm">Показаны первые {{ detail.lines.length }} из {{ detail.count }} строк — сузьте период или выгрузите в Excel.</div>
          <q-table :rows="detail?.lines || []" :columns="lineColumns" row-key="key" flat bordered dense :loading="linesLoading"
            :pagination="{ rowsPerPage: 50 }" rows-per-page-label="Строк на странице">
            <template #body-cell-number="props">
              <q-td :props="props"><router-link :to="`/invoices/${props.row.invoice}`" class="text-primary">{{ props.row.number }}</router-link></q-td>
            </template>
            <template #body-cell-client="props">
              <q-td :props="props"><router-link :to="`/clients/${props.row.client}`" class="text-primary">{{ props.row.client_name }}</router-link></q-td>
            </template>
          </q-table>
        </q-card-section>
      </q-card>
    </q-dialog>
  </div>
</template>

<script setup>
// Анализ продаж (ADR-027): строки проведённых счетов за период — сгруппированы по одному-двум
// признакам, с фильтрами; по любой строке — счета, из которых она сложилась.
import { computed, onMounted, ref, watch } from 'vue'
import { apiGet } from '@/api'
import { can } from '@/session'
import { money } from '@/modules/catalog/money'

const props = defineProps({ from: { type: String, default: '' }, to: { type: String, default: '' } })
const showCost = can('catalog.view_cost')
const qty = (v) => Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 3 })
const DIMS = [
  { label: 'Позиция', value: 'item' }, { label: 'Группа', value: 'group' }, { label: 'Вид', value: 'kind' },
  { label: 'Исполнитель', value: 'performer' }, { label: 'Врач счёта', value: 'doctor' }, { label: 'Клиент', value: 'client' },
  { label: 'Месяц', value: 'month' }, { label: 'Неделя', value: 'week' }, { label: 'День', value: 'day' },
]

const items = ref([])
const itemOptions = ref([])
const known = new Map() // выбранные позиции — чтобы чипы не теряли названия при новом поиске
const groups = ref([])
const groupOptions = ref([])
const performers = ref([])
const performerOptions = ref([])
const search = ref('')
const kind = ref('')
const group1 = ref('item')
const group2 = ref('')
const result = ref(null)
const loading = ref(false)

async function searchItems(text, update, abort) {
  if (text.trim().length < 2) return update(() => (itemOptions.value = [...known.values()]))
  const { ok, data } = await apiGet(`catalog/items/?search=${encodeURIComponent(text)}&page_size=30`)
  if (!ok) return abort()
  const found = (data.results ?? data).map((i) => ({ id: i.id, name: i.name }))
  update(() => (itemOptions.value = [...known.values(), ...found.filter((i) => !known.has(i.id))]))
}
watch(items, (ids) => {
  for (const id of ids) { const o = itemOptions.value.find((i) => i.id === id); if (o) known.set(id, o) }
  for (const id of [...known.keys()]) if (!ids.includes(id)) known.delete(id)
})

const filterParams = computed(() => {
  const p = new URLSearchParams({ from: props.from, to: props.to })
  if (items.value.length) p.set('items', items.value.join(','))
  if (groups.value.length) p.set('groups', groups.value.join(','))
  if (performers.value.length) p.set('performers', performers.value.join(','))
  if (kind.value) p.set('kind', kind.value)
  if (search.value) p.set('search', search.value)
  return p
})
const query = computed(() => {
  const p = new URLSearchParams(filterParams.value)
  p.set('group', [group1.value, group2.value].filter(Boolean).join(','))
  return p
})

async function load() {
  if (!props.from || !props.to) return
  loading.value = true
  const { data } = await apiGet(`billing/reports/analysis/?${query.value}`)
  result.value = data
  loading.value = false
}
watch(() => [props.from, props.to], load)

const dims = computed(() => result.value?.group_by ?? [])
const rows = computed(() => (result.value?.rows ?? []).map((r, i) => ({ ...r, id: i })))
const max = computed(() => Math.max(0, ...rows.value.map((r) => Number(r.amount) || 0)))
const columns = computed(() => [
  ...dims.value.map((d, i) => ({ name: `d_${d.name}`, label: d.title, field: (r) => r.labels[d.name], align: 'left',
    classes: i === 0 ? 'text-weight-medium' : '' })),
  { name: 'quantity', label: 'Количество', field: (r) => r.quantity_text || (r.positions > 1 ? `${r.positions} позиций` : ''), align: 'right' },
  { name: 'invoices', label: 'Счетов', field: 'invoices', align: 'right' },
  { name: 'clients', label: 'Клиентов', field: 'clients', align: 'right' },
  { name: 'discount', label: 'Скидки', field: (r) => (Number(r.discount) ? money(r.discount) : ''), align: 'right' },
  { name: 'amount', label: 'Выручка', field: (r) => money(r.amount), align: 'right', classes: 'text-weight-medium' },
  ...(showCost ? [{ name: 'margin', label: 'Прибыль', field: (r) => money(Number(r.amount) - Number(r.cost)), align: 'right' }] : []),
  { name: 'bar', label: '', field: 'amount' },
])
const totalCards = computed(() => {
  const t = result.value?.totals
  if (!t) return []
  const list = [
    { label: 'Выручка', value: money(t.amount) }, { label: 'Счетов', value: t.invoices },
    { label: 'Клиентов', value: t.clients }, { label: 'Позиций', value: t.positions },
  ]
  if (t.quantity_text) list.unshift({ label: 'Количество', value: t.quantity_text })
  if (Number(t.discount)) list.push({ label: 'Скидки', value: money(t.discount) })
  if (showCost) list.push({ label: 'Прибыль', value: money(Number(t.amount) - Number(t.cost)) })
  return list
})

// Строки счетов одной строки итога.
const linesOpen = ref(false)
const linesLoading = ref(false)
const linesTitle = ref('')
const linesQuery = ref('')
const detail = ref(null)
const lineColumns = [
  { name: 'date', label: 'Дата', field: 'date', align: 'left' },
  { name: 'number', label: 'Счёт', field: 'number', align: 'left' },
  { name: 'client', label: 'Клиент', field: 'client_name', align: 'left' },
  { name: 'pet', label: 'Питомец', field: 'pet_name', align: 'left' },
  { name: 'item', label: 'Позиция', field: 'item', align: 'left' },
  { name: 'quantity', label: 'Кол-во', field: (r) => `${qty(r.quantity)} ${r.unit}`, align: 'right' },
  { name: 'amount', label: 'Сумма', field: (r) => money(r.amount), align: 'right' },
  { name: 'performer', label: 'Исполнитель', field: 'performer', align: 'left' },
]
async function openLines(row) {
  const p = new URLSearchParams(filterParams.value)
  for (const [name, value] of Object.entries(row.key)) p.set(`key_${name}`, value ?? '')
  linesQuery.value = p.toString()
  linesTitle.value = dims.value.map((d) => row.labels[d.name]).join(' · ')
  detail.value = null
  linesOpen.value = true
  linesLoading.value = true
  const { data } = await apiGet(`billing/reports/analysis/lines/?${linesQuery.value}`)
  detail.value = data ? { ...data, lines: data.lines.map((l, i) => ({ ...l, key: i })) } : null
  linesLoading.value = false
}

onMounted(async () => {
  const [g, p] = await Promise.all([apiGet('catalog/groups/?active=true'), apiGet('billing/invoices/performers/')])
  groupOptions.value = g.data ?? []
  performerOptions.value = p.data ?? []
  load()
})
</script>
