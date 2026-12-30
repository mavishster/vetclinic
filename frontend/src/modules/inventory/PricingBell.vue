<template>
  <q-btn v-if="alert.show" flat round icon="price_change">
    <q-badge floating color="warning" text-color="black" :label="alert.count" />
    <q-tooltip>Пора пересмотреть цены</q-tooltip>
    <q-menu anchor="bottom right" self="top right" style="min-width: 300px; max-width: 95vw">
      <q-card flat>
        <q-card-section>
          <div class="text-weight-medium">Пора пересмотреть цены</div>
          <div class="text-caption text-grey-7">Товаров с новой или изменившейся закупкой: {{ alert.count }}</div>
        </q-card-section>
        <q-card-actions align="right">
          <q-btn v-close-popup flat no-caps :label="`Напомнить через ${alert.remind_days} дн.`" @click="snooze" />
          <q-btn v-close-popup unelevated no-caps color="primary" label="Посмотреть" to="/inventory/pricing" />
        </q-card-actions>
      </q-card>
    </q-menu>
  </q-btn>
</template>

<script setup>
// Напоминание о пересмотре цен (ADR-030): видят сотрудники с особым правом «Цены: пересмотр…».
// Как часто напоминать — в правилах цен. Проверка — раз в 10 минут.
import { onMounted, onUnmounted, ref } from 'vue'
import { apiGet, apiPost } from '@/api'

const alert = ref({ show: false, count: 0 })
let timer = null

async function load() {
  const { ok, data } = await apiGet('inventory/pricing/alert/')
  if (ok) alert.value = data
}
async function snooze() {
  const { ok, data } = await apiPost('inventory/pricing/alert/', {})
  if (ok) alert.value = data
}

onMounted(() => {
  load()
  timer = setInterval(load, 10 * 60000)
  window.addEventListener('prices-changed', load)
})
onUnmounted(() => {
  clearInterval(timer)
  window.removeEventListener('prices-changed', load)
})
</script>
