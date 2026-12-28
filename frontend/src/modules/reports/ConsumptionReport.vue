<template>
  <div>
    <!-- Что смотрим -->
    <div class="row q-col-gutter-sm items-center q-mb-sm">
      <q-select v-model="year" :options="years" outlined dense label="Год" class="col-4 col-sm-2 col-md-1" style="min-width: 96px" @update:model-value="load" />
      <q-btn-toggle v-model="path" no-caps unelevated dense toggle-color="primary" :options="PATHS" @update:model-value="load" />
      <q-space />
      <q-btn-toggle v-model="mode" no-caps unelevated dense toggle-color="primary"
        :options="[{ label: 'Упаковками', value: 'packs' }, { label: 'В единицах учёта', value: 'base' }]" @update:model-value="saveMode" />
      <q-btn outline color="primary" icon="download" label="Excel" :href="`/api/billing/reports/consumption/?${query}&export=xlsx`" />
    </div>
    <div class="row q-col-gutter-sm items-center q-mb-md">
      <q-input v-model="search" dense outlined clearable debounce="400" label="Часть названия" class="col-12 col-sm-3" @update:model-value="load" />
      <q-select v-model="group" :options="groupOptions" option-value="id" option-label="name" emit-value map-options outlined dense clearable
        label="Группа" class="col-6 col-sm-2" @update:model-value="load" />
      <q-select v-model="substance" :options="substanceOptions" option-value="id" option-label="name" emit-value map-options outlined dense
        clearable use-input input-debounce="0" label="Действующее вещество" class="col-6 col-sm-2" @filter="filterSubstances" @update:model-value="load" />
      <q-select v-model="drugGroup" :options="drugGroupOptions" option-value="id" option-label="name" emit-value map-options outlined dense clearable
        label="Группа препарата" class="col-6 col-sm-2" @update:model-value="load" />
      <q-select v-model="doctor" :options="doctorOptions" option-value="id" option-label="name" emit-value map-options outlined dense clearable
        label="Врач счёта" class="col-6 col-sm-2" @update:model-value="load" />
    </div>

    <!-- Итоги и выручка по месяцам -->
    <div class="row q-col-gutter-md q-mb-md items-stretch">
      <div v-for="t in totalCards" :key="t.label" class="col-6 col-sm-3 col-md-2">
        <q-card flat bordered class="full-height"><q-card-section class="q-py-sm">
          <div class="text-caption text-grey-7">{{ t.label }}</div>
          <div class="text-h6">{{ t.value }}</div>
        </q-card-section></q-card>
      </div>
      <div v-if="monthMax" class="col-12 col-md">
        <q-card flat bordered class="full-height"><q-card-section class="q-py-sm">
          <div class="text-caption text-grey-7 q-mb-xs">Выручка по месяцам (позиции в таблице)</div>
          <div class="row no-wrap items-end" style="height: 64px; gap: 4px">
            <div v-for="(m, i) in monthAmount" :key="i" class="col column items-center justify-end" style="height: 100%">
              <q-tooltip>{{ MONTHS[i] }}: {{ money(m) }}</q-tooltip>
              <div class="bg-primary full-width" :style="{ height: `${Math.max(2, (m / monthMax) * 48)}px`, borderRadius: '2px' }" />
              <div class="text-caption text-grey-7" style="font-size: 10px">{{ MONTHS[i] }}</div>
            </div>
          </div>
        </q-card-section></q-card>
      </div>
    </div>

    <q-table :rows="rows" :columns="columns" row-key="item" flat bordered dense :loading="loading" :pagination="{ rowsPerPage: 100 }"
      no-data-label="За год расхода нет" rows-per-page-label="Строк на странице" class="consumption">
      <template #body-cell-name="props">
        <q-td :props="props">
          <div class="text-weight-medium" :class="{ 'text-grey-6': !props.row.active }">{{ props.row.name }}</div>
          <div class="text-caption text-grey-7">{{ props.row.group }}<template v-if="pathsText(props.row)"> · {{ pathsText(props.row) }}</template></div>
        </q-td>
      </template>
      <template v-for="i in 12" :key="i" #[`body-cell-m${i-1}`]="props">
        <q-td :props="props" :class="{ 'cursor-pointer': Number(props.row.months[i-1]) }" @click="Number(props.row.months[i-1]) && openLines(props.row, i - 1)">
          {{ cell(props.row, props.row.months[i-1]) }}
        </q-td>
      </template>
      <template #body-cell-change="props">
        <q-td :props="props">
          <span v-if="props.row.change !== null" :class="props.row.change > 0 ? 'text-positive' : props.row.change < 0 ? 'text-negative' : ''">
            {{ props.row.change > 0 ? '▲' : props.row.change < 0 ? '▼' : '' }} {{ Math.abs(props.row.change) }}%
          </span>
          <span v-else-if="Number(props.row.total)" class="text-caption text-grey-6">новое</span>
        </q-td>
      </template>
    </q-table>
    <div class="text-caption text-grey-7 q-mt-xs">
      Продажи — по проведённым счетам, включая перенесённые из VetManager. Расход отделений, списания и недостачи появятся с началом
      складского учёта. Нажмите на число в месяце — откроются счета за этот месяц.
    </div>

    <!-- Счета одной ячейки -->
    <q-dialog v-model="linesOpen" full-width>
      <q-card>
        <q-card-section class="row items-center q-gutter-sm">
          <div class="text-h6 col-grow">{{ linesTitle }}</div>
          <q-btn outline color="primary" icon="download" label="Excel" :href="`/api/billing/reports/analysis/lines/?${linesQuery}&export=xlsx`" />
          <q-btn flat round icon="close" v-close-popup />
        </q-card-section>
        <q-card-section class="q-pt-none">
          <q-table :rows="lines" :columns="lineColumns" row-key="key" flat bordered dense :loading="linesLoading"
            :pagination="{ rowsPerPage: 50 }" rows-per-page-label="Строк на странице" no-data-label="Продаж по счетам в этом месяце нет — это расход склада">
            <template #body-cell-number="props">
              <q-td :props="props"><router-link :to="`/invoices/${props.row.invoice}`" class="text-primary">{{ props.row.number }}</router-link></q-td>
            </template>
          </q-table>
        </q-card-section>
      </q-card>
    </q-dialog>
  </div>
</template>

<script setup>
// Расход препаратов и расходников по месяцам (PROJECT_PLAN 6.14, блок А): позиция × 12 месяцев,
// итог года, прошлый год и изменение в %, выручка; разрезы — путь выбытия, группа, вещество, врач.
import { computed, onMounted, ref } from 'vue'
import { apiGet } from '@/api'
import { can } from '@/session'
import { money } from '@/modules/catalog/money'
import { packsText } from '@/qty'

const showCost = can('catalog.view_cost')
const MONTHS = ['Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн', 'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек']
const PATHS = [
  { label: 'Всё', value: '' }, { label: 'Продажи', value: 'sale' }, { label: 'Отделения', value: 'department' },
  { label: 'Списания', value: 'write_off' }, { label: 'Недостачи', value: 'shortage' },
]
const PATH_SHORT = { sale: 'продажи', department: 'отделения', write_off: 'списания', shortage: 'недостачи' }
const thisYear = new Date().getFullYear()
const years = [thisYear, thisYear - 1, thisYear - 2]
const num = (v) => Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 3 })

const year = ref(thisYear)
const path = ref('')
const search = ref('')
const group = ref(null)
const substance = ref(null)
const drugGroup = ref(null)
const doctor = ref(null)
const mode = ref(localStorage.getItem('consumption-mode') || 'packs')
const saveMode = (v) => { try { localStorage.setItem('consumption-mode', v) } catch { /* без памяти */ } }
const groupOptions = ref([])
const allSubstances = ref([])
const substanceOptions = ref([])
const drugGroupOptions = ref([])
const doctorOptions = ref([])
const result = ref(null)
const loading = ref(false)

function filterSubstances(text, update) {
  const t = text.trim().toLowerCase()
  update(() => (substanceOptions.value = t ? allSubstances.value.filter((s) => s.name.toLowerCase().includes(t)) : allSubstances.value))
}

const query = computed(() => {
  const p = new URLSearchParams({ year: year.value })
  for (const [k, v] of Object.entries({ path: path.value, search: search.value, group: group.value, substance: substance.value,
    drug_group: drugGroup.value, doctor: doctor.value })) if (v) p.set(k, v)
  return p.toString()
})

async function load() {
  loading.value = true
  const { data } = await apiGet(`billing/reports/consumption/?${query.value}`)
  result.value = data
  loading.value = false
}

const rows = computed(() => result.value?.rows ?? [])
const monthAmount = computed(() => (result.value?.month_amount ?? []).map(Number))
const monthMax = computed(() => Math.max(0, ...monthAmount.value))

function cell(row, value) {
  if (!Number(value)) return ''
  if (mode.value === 'packs') return packsText(value, row.units) || `${num(value)} ${row.base_unit}`
  return num(value)
}
function totalCell(row, value) {
  if (!Number(value)) return '—'
  if (mode.value === 'packs') return packsText(value, row.units) || `${num(value)} ${row.base_unit}`
  return `${num(value)} ${row.base_unit}`
}
const pathsText = (row) => {
  const keys = Object.keys(row.paths || {})
  return keys.length > 1 || (keys.length === 1 && keys[0] !== 'sale') ? keys.map((k) => `${PATH_SHORT[k]} ${num(row.paths[k])}`).join(', ') : ''
}

const columns = computed(() => [
  { name: 'name', label: 'Позиция', field: 'name', align: 'left', sortable: true, style: 'min-width: 220px' },
  ...MONTHS.map((m, i) => ({ name: `m${i}`, label: m, field: (r) => Number(r.months[i]), align: 'right', sortable: true })),
  { name: 'total', label: `Итого ${year.value}`, field: (r) => Number(r.total), format: (v, r) => totalCell(r, r.total), align: 'right',
    sortable: true, classes: 'text-weight-medium' },
  { name: 'prev', label: `${year.value - 1}`, field: (r) => Number(r.prev_total), format: (v, r) => totalCell(r, r.prev_total), align: 'right',
    sortable: true, classes: 'text-grey-7' },
  { name: 'change', label: 'Изм.', field: (r) => r.change ?? -1e9, align: 'right', sortable: true },
  { name: 'amount', label: 'Выручка', field: (r) => Number(r.amount), format: (v) => (v ? money(v) : ''), align: 'right', sortable: true },
  ...(showCost ? [{ name: 'margin', label: 'Прибыль', field: (r) => Number(r.amount) - Number(r.cost), format: (v, r) => (Number(r.amount) ? money(v) : ''),
    align: 'right', sortable: true }] : []),
])
const totalCards = computed(() => {
  const t = result.value?.totals
  if (!t) return []
  const list = [{ label: 'Позиций', value: t.positions }, { label: 'Выручка', value: money(t.amount) }]
  if (showCost) list.push({ label: 'Прибыль', value: money(Number(t.amount) - Number(t.cost)) })
  return list
})

// Счета одной ячейки: позиция × месяц — тот же отчёт «Анализ продаж».
const linesOpen = ref(false)
const linesLoading = ref(false)
const linesTitle = ref('')
const linesQuery = ref('')
const lines = ref([])
const lineColumns = [
  { name: 'date', label: 'Дата', field: 'date', align: 'left' },
  { name: 'number', label: 'Счёт', field: 'number', align: 'left' },
  { name: 'client', label: 'Клиент', field: 'client_name', align: 'left' },
  { name: 'pet', label: 'Питомец', field: 'pet_name', align: 'left' },
  { name: 'quantity', label: 'Кол-во', field: (r) => `${num(r.quantity)} ${r.unit}`, align: 'right' },
  { name: 'amount', label: 'Сумма', field: (r) => money(r.amount), align: 'right' },
  { name: 'performer', label: 'Исполнитель', field: 'performer', align: 'left' },
]
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
async function openLines(row, month) {
  const p = new URLSearchParams({ from: iso(new Date(year.value, month, 1)), to: iso(new Date(year.value, month + 1, 0)), items: row.item,
    key_item: row.item })
  if (doctor.value) p.set('doctor', doctor.value)
  linesQuery.value = p.toString()
  linesTitle.value = `${row.name} · ${MONTHS[month]} ${year.value}`
  lines.value = []
  linesOpen.value = true
  linesLoading.value = true
  const { data } = await apiGet(`billing/reports/analysis/lines/?${linesQuery.value}`)
  lines.value = (data?.lines ?? []).map((l, i) => ({ ...l, key: i }))
  linesLoading.value = false
}

onMounted(async () => {
  const [g, s, dg, d] = await Promise.all([
    apiGet('catalog/groups/?active=true'), apiGet('catalog/substances/?active=true&page_size=500'),
    apiGet('catalog/drug-groups/?active=true&page_size=200'), apiGet('billing/invoices/performers/'),
  ])
  groupOptions.value = (g.data ?? []).filter((x) => !x.kind || x.kind === 'goods')
  allSubstances.value = s.data?.results ?? s.data ?? []
  substanceOptions.value = allSubstances.value
  drugGroupOptions.value = dg.data?.results ?? dg.data ?? []
  doctorOptions.value = d.data ?? []
  load()
})
</script>

<style scoped>
.consumption :deep(td), .consumption :deep(th) { padding-left: 6px; padding-right: 6px; }
</style>
