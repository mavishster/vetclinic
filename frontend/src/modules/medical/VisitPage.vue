<template>
  <q-page padding>
    <div v-if="!visit" class="flex flex-center q-pa-xl">
      <q-spinner v-if="loading" size="40px" color="primary" />
      <div v-else class="text-grey-7">Запись не найдена.</div>
    </div>

    <template v-else>
      <div class="row items-center q-gutter-sm q-mb-md">
        <q-btn flat round dense icon="arrow_back" @click="$router.back()" />
        <div>
          <div class="text-h5">
            <router-link :to="`/pets/${visit.pet}`" class="text-primary" style="text-decoration: none">{{ visit.pet_name }}</router-link>
          </div>
          <div class="text-caption text-grey-7">
            № для анализатора: <b>{{ visit.lab_code }}</b> ·
            владелец: <router-link :to="`/clients/${visit.client}`" class="text-grey-8">{{ visit.client_name }}</router-link>
          </div>
          <!-- Прибыль приёма по его счетам — только с правом «Видеть себестоимость» -->
          <MarginBlock :margin="visit.margin" dense />
        </div>
        <q-space />
        <q-btn v-if="can('billing.add_invoice')" outline color="primary" icon="receipt_long" label="Счёт" @click="toInvoice">
          <q-tooltip>Счёт с позициями, отмеченными через «@»</q-tooltip>
        </q-btn>
        <q-btn v-if="can('inpatient.add_hospitalization')" flat color="primary" icon="local_hotel" label="В стационар" @click="admitOpen = true" />
        <q-btn outline color="primary" icon="print" label="Печать" @click="print" />
        <q-btn v-if="can('medical.delete_visit')" flat color="negative" icon="delete" label="Удалить" @click="remove" />
        <q-btn v-if="visit.appointment_status === 'in_progress' && canEdit" color="positive" unelevated icon="task_alt"
          label="Завершить приём" @click="complete" />
      </div>
      <!-- ADR-029: приём правит один человек за раз — врач или регистратор под диктовку. -->
      <div v-if="canEdit" class="q-mb-md">
        <EditorStatus :editor="editor" history @history="showHistory" />
      </div>

      <div class="row q-col-gutter-md">
        <div class="col-12 col-md-3 q-gutter-y-sm">
          <q-input v-model="dateText" type="datetime-local" label="Дата и время" stack-label outlined dense :readonly="!editable" />
          <div class="row q-col-gutter-sm">
            <q-input v-model="form.weight" type="number" step="0.001" min="0" label="Вес, кг" outlined dense class="col-6" :readonly="!editable" />
            <q-input v-model="form.temperature" type="number" step="0.1" label="t, °C" outlined dense class="col-6" :readonly="!editable" />
          </div>
          <q-select v-model="form.purpose" :options="purposes" option-value="id" option-label="name" emit-value map-options
            outlined dense label="Цель обращения" :readonly="!editable" />
          <q-select v-model="form.result" :options="results" option-value="id" option-label="name" emit-value map-options
            outlined dense clearable label="Результат посещения" :readonly="!editable" />
          <div class="text-subtitle2 q-pt-sm">Диагнозы</div>
          <div v-for="(d, i) in form.diagnoses" :key="i" class="row items-center no-wrap q-gutter-x-xs">
            <q-select v-model="d.diagnosis" :options="diagnosisOptions" option-value="id" option-label="name" emit-value
              map-options use-input input-debounce="0" outlined dense class="col" :readonly="!editable" @filter="filterDiagnoses" />
            <q-btn flat dense round size="sm" :icon="d.kind === 'final' ? 'verified' : 'help_outline'"
              :color="d.kind === 'final' ? 'positive' : 'grey-7'" :disable="!editable"
              @click="d.kind = d.kind === 'final' ? 'preliminary' : 'final'">
              <q-tooltip>{{ d.kind === 'final' ? 'Окончательный' : 'Предварительный' }} — нажмите, чтобы сменить</q-tooltip>
            </q-btn>
            <q-btn v-if="editable" flat dense round size="sm" icon="close" color="grey-7" @click="form.diagnoses.splice(i, 1)" />
          </div>
          <q-btn v-if="editable" flat dense no-caps color="primary" icon="add" label="Диагноз"
            @click="form.diagnoses.push({ diagnosis: null, kind: 'preliminary' })" />
          <q-input v-model="form.next_visit_date" type="date" label="Повторный приём" stack-label outlined dense clearable :readonly="!editable" />
          <q-select v-model="form.doctor" :options="doctors" option-value="id" option-label="name" emit-value map-options
            outlined dense label="Врач" :readonly="!editable" />
        </div>

        <div class="col-12 col-md-6">
          <q-tabs v-model="tab" dense align="left" no-caps active-color="primary" indicator-color="primary">
            <q-tab name="treatment" label="Описание лечения" />
            <q-tab name="recommendations" label="Рекомендации" />
            <q-tab name="prescriptions" :label="`Назначения${visit.prescriptions.length ? ` (${visit.prescriptions.length})` : ''}`" />
            <q-tab name="prevention" :label="`Профилактика${visit.preventions.length ? ` (${visit.preventions.length})` : ''}`" />
            <q-tab v-if="can('laboratory.view_labresult')" name="lab" label="Анализы" />
            <q-tab name="history" label="История" />
            <q-tab name="files" label="Файлы" />
          </q-tabs>
          <q-separator />
          <q-banner v-if="editable && visit.prevention_suggestions.length" dense class="banner-info q-mt-sm" rounded>
            <template #avatar><q-icon name="health_and_safety" color="primary" /></template>
            В записи отмечено то, что стоит внести в профилактику:
            <q-btn v-for="s in visit.prevention_suggestions" :key="s.type + s.item" flat dense no-caps color="primary"
              :label="`${s.type_name}: ${s.item_name}`" @click="suggest(s)" />
          </q-banner>
          <q-tab-panels v-model="tab" keep-alive animated class="bg-transparent">
            <q-tab-panel name="treatment" class="q-px-none">
              <div v-if="!editable" class="rich-readonly" v-html="form.treatment_html || EMPTY" />
              <RichEditor v-else v-model="form.treatment_html" placeholder="Жалобы, анамнез, осмотр, что сделано на приёме…"
                :visit-id="visit.id" section="treatment" :purpose="form.purpose" />
            </q-tab-panel>
            <q-tab-panel name="recommendations" class="q-px-none">
              <div v-if="!editable" class="rich-readonly" v-html="form.recommendations_html || EMPTY" />
              <RichEditor v-else v-model="form.recommendations_html" placeholder="Рекомендации владельцу, питание, режим…"
                :visit-id="visit.id" section="recommendations" :purpose="form.purpose" />
            </q-tab-panel>
            <q-tab-panel name="prescriptions" class="q-px-none">
              <PrescriptionsPanel :visit="visit" :can-edit="canEdit" @changed="(v) => (visit = v)" />
            </q-tab-panel>
            <q-tab-panel name="prevention" class="q-px-none">
              <PreventionPanel :visit="visit" :can-edit="editable" :prefill="prefill" @changed="(v) => (visit = v)" />
            </q-tab-panel>
            <q-tab-panel name="lab" class="q-px-none">
              <LabTab :visit="visit" />
            </q-tab-panel>
            <q-tab-panel name="history" class="q-px-none">
              <q-list separator bordered class="rounded-borders">
                <q-item v-for="h in history" :key="h.id" clickable :to="`/visits/${h.id}`" :active="h.id === visit.id">
                  <q-item-section>
                    <q-item-label>{{ new Date(h.date).toLocaleDateString('ru-RU') }} · {{ h.purpose_name }}</q-item-label>
                    <q-item-label caption>{{ h.diagnoses.map((d) => d.name).join(', ') || 'без диагноза' }} · {{ h.doctor_name }}</q-item-label>
                  </q-item-section>
                </q-item>
              </q-list>
            </q-tab-panel>
            <q-tab-panel name="files" class="q-px-none">
              <AttachmentsBlock owner-type="medical.visit" :owner-id="visit.id" title="Файлы приёма" />
            </q-tab-panel>
          </q-tab-panels>
        </div>

        <div class="col-12 col-md-3">
          <q-card flat bordered>
            <q-card-section class="text-subtitle2">Позиции для счёта</q-card-section>
            <q-list dense>
              <q-item v-for="(item, i) in visit.items" :key="i">
                <q-item-section>
                  <q-item-label>{{ item.name }}</q-item-label>
                  <q-item-label caption>{{ item.unit }} × {{ Number(item.quantity) }} · {{ item.section === 'treatment' ? 'лечение' : 'рекомендации' }}</q-item-label>
                </q-item-section>
              </q-item>
              <q-item v-if="!visit.items.length">
                <q-item-section class="text-grey-7 text-caption">Отмеченные через «@» позиции появятся здесь после сохранения.</q-item-section>
              </q-item>
            </q-list>
          </q-card>
          <div v-if="error" class="text-negative q-mt-sm">{{ error }}</div>
        </div>
      </div>
      <AdmitDialog v-model="admitOpen" :preset="{ pet: visit.pet, petName: visit.pet_name, visit: visit.id, doctor: visit.doctor }" />
    </template>
  </q-page>
</template>

<script setup>
// Запись медкарты. Изменения сохраняются сами через пару секунд после ввода —
// ничего не потеряется, даже если врача отвлекли посреди записи.
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useQuasar } from 'quasar'
import { apiDelete, apiGet, apiPatch, apiPost, fieldErrors } from '@/api'
import { can } from '@/session'
import { tabId, useEditor } from '@/composables/useEditor'
import EditorStatus from '@/components/EditorStatus.vue'
import HistoryDialog from '@/components/HistoryDialog.vue'
import MarginBlock from '@/components/MarginBlock.vue'
import AttachmentsBlock from '@/components/AttachmentsBlock.vue'
import RichEditor from './RichEditor.vue'
import PrescriptionsPanel from './PrescriptionsPanel.vue'
// Анализы — модуль «Лаборатория».
import LabTab from '@/modules/laboratory/LabTab.vue'
// Приём в стационар — модуль «Стационар».
import AdmitDialog from '@/modules/inpatient/AdmitDialog.vue'
import PreventionPanel from './PreventionPanel.vue'

const props = defineProps({ id: { type: String, required: true } })
const $q = useQuasar()
const router = useRouter()
const canEdit = can('medical.change_visit')
const visit = ref(null)
const form = ref({})
const loading = ref(true)
const tab = ref('treatment')
const purposes = ref([])
const results = ref([])
const diagnoses = ref([])
const doctors = ref([])
const diagnosisOptions = ref([])
const history = ref([])
const prefill = ref(null)
const admitOpen = ref(false)

// Подсказка из отмеченных позиций: открыть «Профилактику» с заполненной формой.
function suggest(suggestion) {
  prefill.value = { ...suggestion }
  tab.value = 'prevention'
}
const error = ref('')
const EMPTY = '<span class="text-grey-6">—</span>'

const FIELDS = ['date', 'doctor', 'weight', 'temperature', 'purpose', 'result', 'treatment_html', 'recommendations_html', 'next_visit_date']
const pad = (n) => String(n).padStart(2, '0')
const toLocalInput = (iso) => {
  const d = new Date(iso)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
const dateText = computed({
  get: () => (form.value.date ? toLocalInput(form.value.date) : ''),
  set: (value) => (form.value.date = new Date(value).toISOString()),
})

// --- Сохранение (ADR-029) ---------------------------------------------------------
// Уходят только изменённые поля с их прежними значениями и версией записи. Приём правит
// один человек за раз (блокировка правки): врач в кабинете или регистратор под диктовку.
const LABELS = { date: 'Дата и время', doctor: 'Врач', weight: 'Вес', temperature: 'Температура', purpose: 'Цель обращения',
  result: 'Результат', treatment_html: 'Описание лечения', recommendations_html: 'Рекомендации',
  next_visit_date: 'Повторный приём', diagnoses: 'Диагнозы' }
const clean = (v) => (v === '' || v === undefined ? null : v)
const value = (f) => (f === 'diagnoses'
  ? form.value.diagnoses.filter((d) => d.diagnosis).map((d) => ({ diagnosis: d.diagnosis, kind: d.kind }))
  : ['weight', 'temperature', 'next_visit_date'].includes(f) ? clean(form.value[f]) : form.value[f] ?? null)
const sameValue = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)
let original = { version: null, values: {}, server: {} }
let applying = 0

function remember(data) {
  const all = [...FIELDS, 'diagnoses']
  original = {
    version: data.version,
    // «Было» для сравнения на экране и «было» в том виде, в каком его отдаёт сервер.
    values: Object.fromEntries(all.map((f) => [f, f === 'diagnoses'
      ? data.diagnoses.map((d) => ({ diagnosis: d.diagnosis, kind: d.kind })) : data[f] ?? null])),
    server: Object.fromEntries(all.map((f) => [f, data[f] ?? null])),
  }
}

async function fillForm(data) {
  applying++
  form.value = Object.fromEntries(FIELDS.map((f) => [f, data[f]]))
  form.value.diagnoses = data.diagnoses.map((d) => ({ diagnosis: d.diagnosis, kind: d.kind }))
  remember(data)
  await nextTick()
  applying--
}

async function load() {
  loading.value = true
  const { ok, data } = await apiGet(`medical/visits/${props.id}/`)
  visit.value = ok ? data : null
  if (ok) {
    await fillForm(data)
    editor.loaded()
    history.value = (await apiGet(`medical/visits/?pet=${data.pet}&page_size=100`)).data?.results ?? []
  }
  loading.value = false
}

async function persist() {
  const changes = {}
  const was = {}
  for (const f of [...FIELDS, 'diagnoses']) {
    if (!sameValue(value(f), original.values[f])) {
      changes[f] = value(f)
      was[f] = original.server[f]
    }
  }
  if (!Object.keys(changes).length) return { ok: true, status: 200, data: null }
  const result = await apiPatch(`medical/visits/${props.id}/`,
    { base_version: original.version, changes, original: was, tab: tabId() }, { quiet: true })
  const { ok, status, data } = result
  if (status === 409 && data?.conflicts) {
    await chooseConflicts(data)
    return result
  }
  if (!ok) {
    error.value = data?.detail || Object.values(fieldErrors(data))[0] || 'Не удалось сохранить'
    return result
  }
  error.value = ''
  visit.value = data
  // «Было» — то, что сохранили; введённое за время сохранения остаётся изменением.
  original.version = data.version
  for (const f of Object.keys(changes)) {
    original.values[f] = changes[f]
    original.server[f] = data[f] ?? null
  }
  return result
}

// Поле изменил коллега — по каждому полю выбрать, что оставить.
async function chooseConflicts(data) {
  const text = (v) => {
    if (v === null || v === '') return '—'
    if (Array.isArray(v)) return v.map((d) => d.name || diagnoses.value.find((x) => x.id === d.diagnosis)?.name || '?').join(', ') || '—'
    const plain = String(v).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
    return plain.length > 300 ? `${plain.slice(0, 300)}…` : plain
  }
  for (const [field, c] of Object.entries(data.conflicts)) {
    const mine = await new Promise((resolve) => {
      $q.dialog({
        title: `${LABELS[field] || field}: изменил ${data.updated_by || 'другой сотрудник'}`,
        message: `Ваше: «${text(c.mine)}»\n\nУ коллеги: «${text(c.theirs)}»\n\nЧто оставить?`,
        style: 'white-space: pre-line', persistent: true,
        ok: { label: 'Моё', color: 'primary', unelevated: true },
        cancel: { label: 'Коллеги', color: 'primary', flat: true },
      }).onOk(() => resolve(true)).onCancel(() => resolve(false))
    })
    original.server[field] = c.theirs
    original.values[field] = field === 'diagnoses' ? (c.theirs || []).map((d) => ({ diagnosis: d.diagnosis, kind: d.kind })) : c.theirs
    if (!mine) {
      applying++
      if (field === 'diagnoses') form.value.diagnoses = original.values.diagnoses.map((d) => ({ ...d }))
      else form.value[field] = c.theirs
      await nextTick()
      applying--
    }
  }
  original.version = data.current?.version ?? original.version
  editor.resolved()
}

const editor = useEditor({
  draftKey: () => `visit:${props.id}`,
  lock: () => ({ model: 'medical.visit', id: props.id }),
  save: () => persist(),
  draft: () => ({ form: form.value, original }),
  reload: async () => {
    const { ok, data } = await apiGet(`medical/visits/${props.id}/`)
    if (ok) {
      visit.value = data
      await fillForm(data)
      editor.loaded()
    }
  },
})
const editable = computed(() => canEdit && !editor.readonly.value)

watch(form, () => {
  if (!applying && !loading.value && canEdit) editor.touch()
}, { deep: true })

function showHistory() {
  $q.dialog({ component: HistoryDialog, componentProps: { model: 'medical.visit', id: props.id,
    restorable: ['treatment_html', 'recommendations_html', 'weight', 'temperature', 'next_visit_date'] } })
    .onOk(({ field, value: old }) => {
      if (editable.value) form.value[field] = old
    })
}

const save = () => editor.flush()

const filterDiagnoses = (text, update) =>
  update(() => (diagnosisOptions.value = diagnoses.value.filter((d) => d.name.toLowerCase().includes(text.toLowerCase()))))

async function complete() {
  await save()
  const { ok, data } = await apiPost(`medical/visits/${props.id}/complete/`)
  if (ok) {
    visit.value = data
    $q.notify({ type: 'positive', message: 'Приём завершён' })
  }
}

async function toInvoice() {
  await save()
  const { ok, data } = await apiPost('billing/invoices/from-visit/', { visit: props.id })
  if (!ok) return $q.notify({ type: 'negative', message: Object.values(fieldErrors(data))[0] || 'Не удалось создать счёт' })
  router.push(`/invoices/${data.id}`)
}

function remove() {
  $q.dialog({
    title: 'Удалить запись медкарты?',
    message: 'Запись и процедуры профилактики этого приёма исчезнут из медкарты и отчётов. Отметки в карточке питомца (стерилизация, чип) и вес останутся — при необходимости исправьте их в карточке.',
    cancel: { label: 'Отмена', flat: true },
    ok: { label: 'Удалить', color: 'negative', unelevated: true },
    persistent: true,
  }).onOk(async () => {
    editor.loaded() // несохранённое удаляемой записи сохранять не нужно
    const pet = visit.value.pet
    const { ok } = await apiDelete(`medical/visits/${props.id}/`)
    if (!ok) return $q.notify({ type: 'negative', message: 'Не удалось удалить запись' })
    $q.notify({ type: 'positive', message: 'Запись медкарты удалена' })
    router.push(`/pets/${pet}`)
  })
}

async function print() {
  await save()
  window.open(`/api/medical/visits/${props.id}/print/`, '_blank')
}

watch(() => props.id, () => load())
onMounted(async () => {
  const [p, r, d, doc] = await Promise.all([
    apiGet('scheduling/purposes/?active=true'), apiGet('medical/results/?active=true'), apiGet('medical/diagnoses/?active=true'),
    apiGet('medical/visits/doctors/'),
  ])
  doctors.value = doc.data ?? []
  purposes.value = p.data ?? []
  results.value = r.data ?? []
  diagnoses.value = diagnosisOptions.value = d.data ?? []
  await load()
  if (!canEdit || !visit.value) return
  // Несохранённое с прошлого раза (вкладку закрыли, пропала связь) — предложить вернуть.
  const draft = await editor.offerDraft((d) => d?.form && [...FIELDS, 'diagnoses'].some((f) => !sameValue(d.form[f], form.value[f])))
  if (draft) {
    applying++
    form.value = { ...form.value, ...draft.form }
    original = draft.original
    await nextTick()
    applying--
  }
})
</script>

<style scoped>
.rich-readonly { min-height: 220px; padding: 12px; border: 1px dashed rgba(128, 128, 128, 0.4); border-radius: 4px; }
</style>
