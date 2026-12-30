<template>
  <q-dialog v-model="open" persistent>
    <q-card style="width: 600px; max-width: 95vw">
      <q-card-section class="text-h6 q-pb-none">Правила цен</q-card-section>
      <q-card-section v-if="form" class="q-gutter-y-md">
        <div>
          <div class="text-subtitle2">Наценка по закупочной цене упаковки</div>
          <div class="text-caption text-grey-7 q-mb-sm">Упаковка — самая крупная единица в карточке: упак., а если её нет — флакон или штука</div>
          <div v-for="(tier, i) in form.tiers" :key="i" class="row items-center q-col-gutter-sm q-mb-xs no-wrap">
            <div class="col-6">
              <q-input v-if="tier.up_to !== null" v-model="tier.up_to" outlined dense inputmode="decimal" prefix="до" :suffix="currency()" />
              <div v-else class="q-pl-sm">{{ i ? `от ${form.tiers[i - 1].up_to || '…'} ${currency()} и выше` : 'любая цена' }}</div>
            </div>
            <div class="col-4"><q-input v-model="tier.percent" outlined dense inputmode="decimal" prefix="+" suffix="%" /></div>
            <div class="col-2">
              <q-btn v-if="tier.up_to !== null" flat round dense icon="close" aria-label="Убрать ступень" @click="form.tiers.splice(i, 1)" />
            </div>
          </div>
          <q-btn flat dense no-caps color="primary" icon="add" label="Ступень" @click="form.tiers.splice(-1, 0, { up_to: '', percent: '' })" />
        </div>
        <div>
          <div class="text-subtitle2">Продажа не целой упаковкой</div>
          <div class="text-caption text-grey-7 q-mb-sm">Цена ампулы, флакона или таблетки — её доля от упаковки с той же наценкой</div>
          <q-input v-model="form.part_percent" outlined dense inputmode="decimal" prefix="+" suffix="%" label="Дополнительная надбавка" style="max-width: 260px" />
        </div>
        <div>
          <div class="text-subtitle2">Не дешевле, чем</div>
          <div class="text-caption text-grey-7 q-mb-sm">Для дешёвых ампул: 5 сом × 2 не окупит шприц и работу</div>
          <div v-for="(row, i) in form.min_prices" :key="i" class="row items-center q-col-gutter-sm q-mb-xs no-wrap">
            <q-select v-model="row.unit" :options="units" outlined dense label="Единица" class="col-6" />
            <div class="col-4"><q-input v-model="row.price" outlined dense inputmode="decimal" :suffix="currency()" /></div>
            <div class="col-2"><q-btn flat round dense icon="close" aria-label="Убрать" @click="form.min_prices.splice(i, 1)" /></div>
          </div>
          <q-btn flat dense no-caps color="primary" icon="add" label="Минимальная цена" @click="form.min_prices.push({ unit: null, price: '' })" />
        </div>
        <div class="row q-col-gutter-sm">
          <q-input v-model="form.rounding" outlined dense inputmode="decimal" :suffix="currency()" label="Округлять вверх до" class="col-12 col-sm-4" />
          <q-input v-model="form.threshold_percent" outlined dense inputmode="decimal" suffix="%" label="Закупка изменилась на" class="col-6 col-sm-4" />
          <q-input v-model="form.remind_days" outlined dense inputmode="numeric" suffix="дн." label="Напоминать раз в" class="col-6 col-sm-4" />
        </div>
        <div v-if="error" class="text-negative">{{ error }}</div>
      </q-card-section>
      <q-card-actions align="right">
        <q-btn v-close-popup flat no-caps label="Отмена" />
        <q-btn unelevated no-caps color="primary" label="Сохранить" :loading="saving" @click="save" />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
// Правила формирования цен (ADR-030). Сами цены от сохранения правил не меняются —
// меняются только предложения на странице «Пересмотр цен».
import { ref, watch } from 'vue'
import { apiGet, apiPut, fieldErrors } from '@/api'
import { currency } from '@/modules/catalog/money'

const open = defineModel({ type: Boolean, default: false })
const emit = defineEmits(['saved'])
const form = ref(null)
const units = ref([])
const error = ref('')
const saving = ref(false)
const plain = (v) => (v === null ? null : String(Number(v)))

watch(open, async (value) => {
  if (!value) return
  form.value = null
  error.value = ''
  const [rules, list] = await Promise.all([apiGet('inventory/pricing/settings/'), apiGet('catalog/units/')])
  units.value = (list.data?.results ?? list.data ?? []).map((u) => u.name)
  if (!rules.ok) return
  const d = rules.data
  form.value = {
    ...d,
    tiers: d.tiers.map((t) => ({ up_to: plain(t.up_to), percent: plain(t.percent) })),
    min_prices: d.min_prices.map((m) => ({ ...m, price: plain(m.price) })),
    rounding: plain(d.rounding), threshold_percent: plain(d.threshold_percent), part_percent: plain(d.part_percent), remind_days: String(d.remind_days),
  }
})

async function save() {
  error.value = ''
  if (form.value.tiers.some((t) => t.up_to === '')) return (error.value = 'Укажите границу каждой ступени или уберите пустую.')
  saving.value = true
  const { ok, data } = await apiPut('inventory/pricing/settings/', form.value, { quiet: true })
  saving.value = false
  if (!ok) return (error.value = Object.values(fieldErrors(data))[0] || 'Не удалось сохранить')
  open.value = false
  emit('saved')
}
</script>
