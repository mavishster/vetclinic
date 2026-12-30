<template>
  <q-page padding>
    <div class="row items-center q-mb-md q-gutter-sm">
      <h1 class="text-h5 q-my-none col-grow">Пересмотр цен</h1>
      <q-btn outline no-caps color="primary" icon="tune" label="Правила цен" @click="rulesOpen = true" />
    </div>

    <q-tabs v-model="view" dense align="left" no-caps active-color="primary" indicator-color="primary" class="q-mb-md">
      <q-tab name="review" :label="`Требует внимания${attention ? ` (${attention})` : ''}`" />
      <q-tab name="all" label="Все товары" />
      <q-tab name="receipts" label="Накладные" />
    </q-tabs>

    <q-banner v-if="failed" class="bg-red-1 q-mb-md" rounded>Не удалось загрузить. <q-btn flat dense no-caps label="Повторить" @click="reload" /></q-banner>

    <!-- Накладные: сначала список, потом товары выбранной -->
    <template v-if="view === 'receipts' && !receipt">
      <q-list bordered separator class="rounded-borders">
        <q-item v-for="r in receipts" :key="r.id" clickable @click="openReceipt(r)">
          <q-item-section>
            <q-item-label class="text-weight-medium">{{ title(r) }}</q-item-label>
            <q-item-label caption>от {{ day(r.date) }}</q-item-label>
          </q-item-section>
          <q-item-section side>
            <div class="row items-center q-gutter-sm">
              <q-badge v-if="r.draft" outline color="grey-7" label="приход не выполнен" />
              <span>товаров: {{ r.items }}</span>
              <q-icon name="chevron_right" />
            </div>
          </q-item-section>
        </q-item>
        <q-item v-if="!receipts.length && !loading"><q-item-section class="text-grey-7">Накладных пока нет</q-item-section></q-item>
      </q-list>
      <q-inner-loading :showing="loading" />
    </template>

    <template v-else>
      <div v-if="receipt" class="row items-center q-gutter-sm q-mb-sm">
        <q-btn flat dense no-caps color="primary" icon="arrow_back" label="Все накладные" @click="closeReceipt" />
        <div class="text-weight-medium">{{ title(receipt) }} от {{ day(receipt.date) }}</div>
      </div>
      <div class="row q-col-gutter-sm q-mb-sm items-center">
        <q-input v-model="search" dense outlined clearable debounce="200" placeholder="Название товара" class="col-12 col-sm-5">
          <template #prepend><q-icon name="search" /></template>
        </q-input>
        <div class="col-auto"><q-btn outline no-caps color="primary" icon="done_all" label="Отметить все" :disable="!shown.length" @click="pickAll" /></div>
        <div v-if="picked.length" class="col-auto"><q-btn flat no-caps label="Снять отметки" @click="unpick" /></div>
      </div>
      <q-banner v-if="skipped" dense rounded class="bg-orange-1 text-orange-10 q-mb-sm">
        Пропущено товаров: {{ skipped }}. По правилу они стали бы дешевле, чем сейчас, — они выделены цветом, решите по ним сами.
      </q-banner>

      <q-table :rows="shown" :columns="columns" row-key="item" flat bordered wrap-cells :loading="loading" :pagination="{ rowsPerPage: 50 }"
        :no-data-label="view === 'review' ? 'Всё пересмотрено' : 'Ничего не найдено'" rows-per-page-label="Товаров на странице">
        <template #header="props">
          <q-tr :props="props"><q-th auto-width /><q-th v-for="col in props.cols" :key="col.name" :props="props">{{ col.label }}</q-th></q-tr>
        </template>
        <template #body="props">
          <q-tr v-for="(unit, i) in props.row.units" :key="unit.id" :props="props" no-hover :class="cheaper(props.row) ? 'bg-orange-1' : ''">
            <q-td v-if="i === 0" :rowspan="props.row.units.length" auto-width class="cell-top">
              <q-checkbox v-model="props.row.picked" dense :aria-label="`Поставить цены: ${props.row.name}`" />
            </q-td>
            <q-td v-if="i === 0" :rowspan="props.row.units.length" class="cell-top">
              <div class="text-weight-medium">{{ props.row.name }}</div>
              <div v-if="props.row.purchase" class="text-caption text-grey-7">
                {{ title(props.row.purchase) }} от {{ day(props.row.purchase.date) }}
              </div>
              <div v-for="other in props.row.other_purchases" :key="other.document + other.pack_cost" class="text-caption text-grey-7">
                ещё {{ money(other.pack_cost) }} — {{ title(other) }}
              </div>
              <div class="q-gutter-xs">
                <q-badge v-if="props.row.cost_changed" color="amber-3" text-color="black" :label="props.row.reviewed_cost ? 'закупка изменилась' : 'новая закупка'" />
                <q-badge v-if="props.row.no_price" color="amber-3" text-color="black" label="нет цены" />
              </div>
              <q-btn v-if="props.row.needs_review" flat dense no-caps size="sm" color="primary"
                :label="props.row.no_price ? 'Не продаём отдельно' : 'Цены верные, оставить'" @click="keep(props.row)" />
            </q-td>
            <q-td v-if="i === 0" :rowspan="props.row.units.length" class="cell-top text-right">
              <q-input v-model="props.row.cost_input" dense outlined inputmode="decimal" input-class="text-right" class="price-input" placeholder="нет закупки"
                :suffix="props.row.cost_input ? `/ ${props.row.pack}` : ''" :aria-label="`Закупка для расчёта: ${props.row.name}`" @change="track(recalculate(props.row))">
                <q-tooltip>Поставка была со скидкой? Впишите обычную закупку — цены пересчитаются. Приход не изменится.</q-tooltip>
              </q-input>
              <div v-if="Number(props.row.change_percent)" class="text-caption" :class="Number(props.row.change_percent) > 0 ? 'text-negative' : 'text-positive'">
                было {{ money(props.row.reviewed_cost) }}
              </div>
              <div v-if="props.row.markup !== null" class="text-caption text-grey-7">наценка {{ number(props.row.markup) }} %</div>
            </q-td>
            <q-td>{{ unit.unit }}<span v-if="Number(unit.ratio) !== 1" class="text-caption text-grey-7"> = {{ number(unit.ratio) }} {{ base(props.row) }}</span></q-td>
            <q-td class="text-right" :class="unit.below_cost ? 'text-negative text-weight-medium' : ''">
              {{ unit.price === null ? 'нет цены' : money(unit.price) }}
              <div v-if="unit.below_cost" class="text-caption">ниже закупки</div>
            </q-td>
            <q-td class="text-right">
              <q-input v-model="unit.new_price" dense outlined inputmode="decimal" input-class="text-right" class="price-input" :suffix="unit.new_price ? currency() : ''"
                :placeholder="unit.active ? 'впишите' : 'не продаём'" :aria-label="`Новая цена: ${props.row.name}, ${unit.unit}`"
                @update:model-value="edited(props.row, unit)" @change="i === 0 && track(split(props.row))" />
              <div v-if="lower(unit)" class="text-caption text-orange-10">дешевле, чем сейчас</div>
            </q-td>
          </q-tr>
        </template>
      </q-table>
      <div class="text-caption text-grey-7 q-mt-sm">Пустое поле — цена этой единицы не меняется.</div>
    </template>

    <q-page-sticky v-if="picked.length" position="bottom" :offset="[0, 18]" style="z-index: 2">
      <q-btn unelevated rounded no-caps color="primary" icon="done_all" :loading="saving" :label="`Поставить цены: ${picked.length}`" @click="confirmApply" />
    </q-page-sticky>
    <PricingRulesDialog v-model="rulesOpen" @saved="reload" />
  </q-page>
</template>

<script setup>
// Пересмотр цен (ADR-030): требует внимания / все товары / накладные. Одна отметка на товар —
// меняются все его единицы с заполненной новой ценой. Без подтверждения ничего не меняется.
import { computed, onMounted, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { apiGet, apiPost } from '@/api'
import { currency, money } from '@/modules/catalog/money'
import PricingRulesDialog from './PricingRulesDialog.vue'

const $q = useQuasar()
const view = ref('review')
const rows = ref([])
const receipts = ref([])
const receipt = ref(null)
const attention = ref(0)
const loading = ref(false)
const failed = ref(false)
const saving = ref(false)
const rulesOpen = ref(false)
const search = ref('')
const skipped = ref(0)

const columns = [
  { name: 'name', label: 'Товар', align: 'left' },
  { name: 'cost', label: 'Закупка', align: 'right' },
  { name: 'unit', label: 'Единица', align: 'left' },
  { name: 'price', label: 'Цена сейчас', align: 'right' },
  { name: 'new', label: 'Новая цена', align: 'right' },
]
const number = (v) => Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 3 })
const day = (iso) => (iso ? new Date(iso).toLocaleDateString('ru-RU') : '')
const decimal = (v) => String(v ?? '').replace(/\s/g, '').replace(',', '.')
const plain = (v) => (v === null || v === undefined ? '' : String(Number(v)))
const base = (row) => row.units.find((u) => Number(u.ratio) === 1)?.unit ?? ''
const title = (d) => `${d.supplier ? `${d.supplier}, ` : ''}№ ${d.number ?? d.document}`

const filled = (unit) => decimal(unit.new_price) !== ''
const differs = (unit) => filled(unit) && (unit.price === null || Number(decimal(unit.new_price)) !== Number(unit.price))
const lower = (unit) => filled(unit) && unit.price !== null && Number(decimal(unit.new_price)) < Number(unit.price)
const cheaper = (row) => row.units.some(lower)

const shown = computed(() => {
  const words = (search.value || '').toLowerCase().split(/\s+/).filter(Boolean)
  return rows.value.filter((r) => (view.value !== 'review' || r.needs_review) && words.every((w) => `${r.name} ${r.group}`.toLowerCase().includes(w)))
})
const picked = computed(() => rows.value.filter((r) => r.picked))

// Предложенная цена подставляется только единицам, которые продаются; остальные остаются пустыми.
const prepared = (unit) => ({ ...unit, new_price: unit.active ? plain(unit.suggested) : '', manual: false })
const prepare = (row) => ({ ...row, cost_input: plain(row.pack_cost), units: row.units.map(prepared), picked: false })

async function load() {
  loading.value = true
  skipped.value = 0
  const { ok, data } = await apiGet(`inventory/pricing/${receipt.value ? `?document=${receipt.value.id}` : ''}`)
  loading.value = false
  failed.value = !ok
  if (!ok) return
  rows.value = data.map(prepare)
  if (!receipt.value) attention.value = data.filter((r) => r.needs_review).length
}
async function loadReceipts() {
  loading.value = true
  const { ok, data } = await apiGet('inventory/pricing/receipts/')
  loading.value = false
  failed.value = !ok
  if (ok) receipts.value = data
}
const reload = () => (view.value === 'receipts' && !receipt.value ? loadReceipts() : load())

function openReceipt(r) {
  receipt.value = r
  rows.value = []
  search.value = ''
  load()
}
function closeReceipt() {
  receipt.value = null
  rows.value = []
  loadReceipts()
}
watch(view, (now, before) => {
  search.value = ''
  skipped.value = 0
  if (now === 'receipts') closeReceipt()
  else if (before === 'receipts') {
    receipt.value = null
    rows.value = []
    load()
  }
})

// Пересчёт идёт на сервере; «Поставить цены» дожидается его, чтобы не записать старые числа.
const pending = new Set()
function track(promise) {
  pending.add(promise)
  promise.finally(() => pending.delete(promise))
}

function edited(row, unit) {
  unit.manual = true
  row.picked = row.units.some(filled)
}

// Закупка со скидкой: считаем цену от обычной. Приход и прибыль остаются с фактической закупкой.
async function recalculate(row) {
  if (!decimal(row.cost_input)) return
  const { ok, data } = await apiPost('inventory/pricing/calculate/', { item: row.item, pack_cost: decimal(row.cost_input) })
  if (!ok) return
  row.markup = data.markup
  row.units = data.units.map(prepared)
}

// Вписали цену упаковки — ампула, флакон и мл пересчитываются, кроме вписанных вручную.
async function split(row) {
  const pack = row.units[0]
  if (!filled(pack) || row.units.length === 1) return
  const { ok, data } = await apiPost('inventory/pricing/calculate/', { item: row.item, pack_price: decimal(pack.new_price) })
  if (!ok) return
  row.units.slice(1).forEach((u) => {
    if (!u.manual && (u.active || filled(u))) u.new_price = plain(data[u.id])
  })
}

function pickAll() {
  const ready = shown.value.filter((r) => r.units.some(differs))
  ready.forEach((r) => { r.picked = !cheaper(r) })
  skipped.value = ready.filter(cheaper).length
}
function unpick() {
  rows.value.forEach((r) => { r.picked = false })
  skipped.value = 0
}

async function send(list, message) {
  saving.value = true
  const { ok } = await apiPost('inventory/pricing/apply/', { rows: list })
  saving.value = false
  if (!ok) return
  $q.notify({ type: 'positive', message })
  window.dispatchEvent(new Event('prices-changed'))
  // Остальные отметки и вписанные цены не теряем: меняем только сохранённые товары.
  const done = new Set(list.map((r) => r.item))
  attention.value -= rows.value.filter((r) => done.has(r.item) && r.needs_review).length
  const kept = new Map(rows.value.filter((r) => !done.has(r.item)).map((r) => [r.item, r]))
  await load()
  rows.value = rows.value.map((r) => kept.get(r.item) ?? r)
}

const source = (row) => (row.line ? { line: row.line, pack_cost: decimal(row.cost_input) || row.pack_cost } : { line: null })
const keep = (row) => send(
  [{ item: row.item, ...source(row), not_sold: row.no_price, prices: [] }],
  row.no_price ? `«${row.name}»: больше не напоминаем` : `«${row.name}»: цены оставлены как есть`,
)

async function confirmApply() {
  await Promise.all(pending)
  const list = picked.value
  const units = list.flatMap((row) => row.units.filter(differs))
  if (!units.length) return $q.notify({ type: 'warning', message: 'У отмеченных товаров нет новых цен — впишите их' })
  const cheap = units.filter(lower).length
  const loss = units.filter((u) => u.cost !== null && Number(decimal(u.new_price)) < Number(u.cost)).length
  const fresh = list.filter((row) => row.no_price && row.units.some(differs)).length
  const message = [
    `Товаров: ${list.length}, цен: ${units.length}. Новые цены сразу действуют для новых счетов, выполненные счета не меняются.`,
    cheap && `Станут дешевле, чем сейчас: ${cheap}.`,
    loss && `Ниже закупки: ${loss}.`,
    fresh && `Появятся в продаже товаров: ${fresh}.`,
  ].filter(Boolean).join(' ')
  $q.dialog({ title: 'Поставить цены?', message, cancel: { flat: true, noCaps: true, label: 'Отмена' }, ok: { unelevated: true, noCaps: true, label: 'Поставить' } })
    .onOk(() => send(list.map((row) => ({
      item: row.item, ...source(row),
      prices: row.units.filter(differs).map((u) => ({ item_unit: u.id, price: decimal(u.new_price), was: u.price })),
    })), 'Цены поставлены'))
}

onMounted(load)
</script>

<style scoped>
.cell-top { vertical-align: top; }
.price-input { width: 135px; margin-left: auto; }
</style>
