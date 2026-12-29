<template>
  <q-page padding>
    <div class="row items-center q-mb-md">
      <h1 class="text-h5 q-my-none col-grow">Журнал действий</h1>
    </div>
    <div class="row q-col-gutter-sm items-center q-mb-md">
      <q-input v-model="from" type="date" outlined dense label="С" class="col-6 col-sm-2" @update:model-value="reload" />
      <q-input v-model="to" type="date" outlined dense label="По" class="col-6 col-sm-2" @update:model-value="reload" />
      <q-select v-model="user" :options="userOptions" option-value="id" option-label="name" emit-value map-options outlined dense clearable
        use-input input-debounce="0" label="Сотрудник" class="col-12 col-sm-3" @filter="filterUsers" @update:model-value="reload" />
      <q-select v-model="section" :options="sections" emit-value map-options outlined dense clearable label="Раздел"
        class="col-12 col-sm-3" @update:model-value="reload" />
      <q-toggle v-model="peopleOnly" label="Только сотрудники" class="col-auto" @update:model-value="reload">
        <q-tooltip>Скрыть то, что сделала сама система: перенос из Ветменеджера, автоматические правки</q-tooltip>
      </q-toggle>
    </div>

    <q-list bordered separator class="rounded-borders">
      <q-item v-for="(r, i) in rows" :key="i" :clickable="!!r.link" :to="r.link || undefined">
        <q-item-section avatar top>
          <q-icon :name="ICONS[r.type]" :color="COLORS[r.type]" />
        </q-item-section>
        <q-item-section>
          <q-item-label>
            <b>{{ r.user }}</b> {{ r.action }} · <span class="text-grey-8">{{ r.kind }}</span> «{{ r.title }}»
          </q-item-label>
          <q-item-label v-for="(c, j) in r.changes.slice(0, 6)" :key="j" caption>
            {{ c.field }}: <span class="text-strike text-grey-6">{{ c.old }}</span> → <span class="text-dark">{{ c.new }}</span>
          </q-item-label>
          <q-item-label v-if="r.changes.length > 6" caption>… и ещё {{ r.changes.length - 6 }}</q-item-label>
        </q-item-section>
        <q-item-section side top class="text-caption text-grey-7">{{ when(r.at) }}</q-item-section>
      </q-item>
      <q-item v-if="!rows.length && !loading">
        <q-item-section class="text-grey-7">За выбранное время действий нет.</q-item-section>
      </q-item>
    </q-list>
    <div class="row justify-center q-mt-md">
      <q-btn v-if="nextBefore" outline color="primary" label="Показать ещё" :loading="loading" @click="load(true)" />
      <q-spinner v-else-if="loading" size="md" color="primary" />
    </div>
  </q-page>
</template>

<script setup>
// Журнал действий: кто, когда и что менял — по журналам изменений записей.
import { onMounted, ref } from 'vue'
import { apiGet } from '@/api'

const ICONS = { '+': 'add_circle', '~': 'edit', '-': 'delete' }
const COLORS = { '+': 'positive', '~': 'primary', '-': 'negative' }
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const today = new Date()
const from = ref(iso(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 6)))
const to = ref(iso(today))
const user = ref(null)
const section = ref(null)
const peopleOnly = ref(true)
const allUsers = ref([])
const userOptions = ref([])
const sections = ref([])
const rows = ref([])
const nextBefore = ref('')
const loading = ref(false)

const when = (at) => new Date(at).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
function filterUsers(text, update) {
  const t = text.trim().toLowerCase()
  update(() => (userOptions.value = t ? allUsers.value.filter((u) => u.name.toLowerCase().includes(t)) : allUsers.value))
}

async function load(more = false) {
  loading.value = true
  const p = new URLSearchParams()
  if (from.value) p.set('from', from.value)
  if (to.value) p.set('to', to.value)
  if (user.value) p.set('user', user.value)
  if (section.value) p.set('section', section.value)
  if (peopleOnly.value) p.set('people', '1')
  if (more && nextBefore.value) p.set('before', nextBefore.value)
  const { data } = await apiGet(`core/audit/?${p}`)
  if (data) {
    rows.value = more ? [...rows.value, ...data.rows] : data.rows
    nextBefore.value = data.next_before
    if (data.users) { allUsers.value = data.users; userOptions.value = data.users }
    if (data.sections) sections.value = data.sections
  }
  loading.value = false
}
const reload = () => load(false)
onMounted(reload)
</script>
