// Модуль редактирования записи (ADR-029) — один на все формы.
//
// Экран отвечает за то, ЧТО сохранять (save: собрать изменения и отправить), а модуль —
// за то, чтобы введённое не потерялось:
// - автосохранение через 2 секунды после последнего ввода, статус «Сохранено в 14:20»;
// - черновик на этом компьютере при каждом изменении, «Восстановить несохранённое»;
// - блокировка правки для записей, которые правит один человек (приём, инвентаризация):
//   берётся при первом вводе, держится, пока человек вводит, отпускается после сохранения,
//   когда вкладка ушла в фон, или через 2 минуты без ввода;
// - если правит другой — только просмотр, запись сама обновляется, «Попросить правку»;
// - нет связи — повтор каждые 10 секунд, полоса «Данные не сохраняются» через минуту;
// - уйти со страницы с несохранённым нельзя незаметно.
//
//   const editor = useEditor({
//     draftKey: () => `visit:${id}`,          // ключ черновика (null — не вести)
//     lock: () => ({ model: 'medical.visit', id }),  // null — без блокировки
//     save: async () => apiPatch(..., { quiet: true }),  // → { ok, status, data }
//     draft: () => ({ form, original }),      // что положить в черновик
//     reload: async () => {},                 // перечитать запись (просмотр, после передачи)
//   })
//   editor.touch()  — на каждое изменение; await editor.flush() — сохранить сейчас.

import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { Dialog, Notify } from 'quasar'
import { apiPost } from '@/api'
import { session } from '@/session'
import { dropDraft, loadDraft, saveDraft } from '@/drafts'

const AUTOSAVE_MS = 2000
const HEARTBEAT_MS = 20000
const IDLE_MS = 120000
const RETRY_MS = 10000
const WATCH_MS = 5000
const ALARM_MS = 60000

// Открытые редакторы с несохранённым — для предупреждения при закрытии вкладки (MainLayout).
export const pendingEditors = reactive(new Set())

// Вкладка браузера: блокировка принадлежит вкладке, а не только сотруднику.
export function tabId() {
  let id = sessionStorage.getItem('vetclinic-tab')
  if (!id) {
    id = (crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`).slice(0, 36)
    sessionStorage.setItem('vetclinic-tab', id)
  }
  return id
}

const time = (date) => date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })

export function useEditor(opts) {
  const status = ref('saved') // saved | dirty | saving | error | offline | conflict | readonly
  const savedAt = ref(null)
  const errorText = ref('')
  const failingSince = ref(null)
  const lock = reactive({ held: false, mine: false, user: '', requested_by: '', version: null })
  const editorId = Symbol('editor')
  let dirty = false
  let saving = null
  let again = false
  let timer = null
  let retryTimer = null
  let lastInput = 0
  let lastBeat = 0
  let draftTimer = null

  const now = ref(Date.now())
  const readonly = computed(() => status.value === 'readonly')
  // Сохранение не проходит дольше минуты — полоса на весь экран, а не только статус.
  const alarm = computed(() => failingSince.value !== null && now.value - failingSince.value > ALARM_MS)
  const statusText = computed(() => {
    switch (status.value) {
      case 'saved': return savedAt.value ? `Сохранено в ${time(savedAt.value)}` : 'Сохранено'
      case 'dirty': return 'Есть несохранённые изменения'
      case 'saving': return 'Сохраняю…'
      case 'offline': return 'Нет связи — не сохранено, повторяю'
      case 'conflict': return 'Запись изменил другой — выберите, что оставить'
      case 'readonly': return lock.user ? `Сейчас вносит изменения ${lock.user}` : 'Только просмотр'
      default: return errorText.value ? `Не сохранено: ${errorText.value}` : 'Не сохранено'
    }
  })

  function markPending() {
    if (dirty || saving) pendingEditors.add(editorId)
    else pendingEditors.delete(editorId)
  }

  // --- Черновик на компьютере ---------------------------------------------------
  const draftKey = () => {
    const key = opts.draftKey?.()
    return key && session.user ? `${session.user.id}:${key}` : null
  }
  function storeDraft() {
    clearTimeout(draftTimer)
    draftTimer = setTimeout(() => {
      const key = draftKey()
      if (key && opts.draft) saveDraft(key, opts.draft())
    }, 300)
  }
  // Есть ли несохранённое с прошлого раза: вернёт данные черновика, если сотрудник
  // согласился восстановить, иначе null (черновик удаляется).
  async function offerDraft(isDifferent = () => true) {
    const key = draftKey()
    if (!key) return null
    const stored = await loadDraft(key)
    if (!stored || !isDifferent(stored.value)) return null
    const when = new Date(stored.savedAt)
    const restore = await new Promise((resolve) => {
      Dialog.create({
        title: 'Есть несохранённые изменения',
        message: `На этом компьютере остались изменения от ${when.toLocaleDateString('ru-RU')} ${time(when)}, `
          + 'которые не попали на сервер. Восстановить их?',
        persistent: true,
        ok: { label: 'Восстановить', color: 'primary', unelevated: true },
        cancel: { label: 'Не нужно', flat: true },
      }).onOk(() => resolve(true)).onCancel(() => resolve(false))
    })
    if (!restore) {
      await dropDraft(key)
      return null
    }
    dirty = true
    status.value = 'dirty'
    markPending()
    schedule()
    return stored.value
  }

  // --- Блокировка правки ----------------------------------------------------------
  async function lockAction(action, extra = {}) {
    const target = opts.lock?.()
    if (!target?.id) return { ok: true, data: null }
    return apiPost('core/locks/', { ...target, tab: tabId(), action, ...extra },
      { quiet: true, keepalive: action === 'release' })
  }
  function applyLock(data) {
    if (!data) return
    Object.assign(lock, {
      held: data.held, mine: data.mine, user: data.user || data.lock?.user || '',
      requested_by: data.requested_by || '', version: data.version ?? lock.version,
    })
  }
  async function ensureLock() {
    if (!opts.lock?.()) return true
    const now = Date.now()
    if (lock.mine && now - lastBeat < HEARTBEAT_MS) return true
    lastBeat = now
    const { ok, status: code, data } = await lockAction('acquire')
    if (code === 423) {
      applyLock({ ...data, held: true, mine: false })
      await refused()
      return false
    }
    if (ok) applyLock(data)
    return true
  }
  async function release() {
    if (!lock.mine) return
    lock.mine = false
    await lockAction('release')
  }

  // Начали вводить, а запись уже правит другой: введённое не теряется (оно в черновике),
  // но на экран возвращается запись с сервера — поверх чужих изменений ничего не ляжет.
  async function refused() {
    clearTimeout(timer)
    dirty = false
    markPending()
    enterReadonly()
    Notify.create({
      type: 'warning', position: 'top', multiLine: true, timeout: 10000,
      message: `Эту запись сейчас заполняет ${lock.user}. Ваше изменение не внесено, но сохранено на этом компьютере — `
        + 'его предложат восстановить, когда запись освободится. Нажмите «Попросить правку».',
    })
    await opts.reload?.()
  }

  // Запись, которую правит один человек: пока она открыта, раз в 5 секунд видно, кто её
  // правит. Правит другой — только просмотр, и запись обновляется сама; освободилась —
  // снова можно вводить; держу я — не просит ли кто-то правку.
  let watchTimer = null
  function startWatching() {
    if (watchTimer || !opts.lock?.()) return
    watchTimer = setInterval(watchLock, WATCH_MS)
  }
  function enterReadonly() {
    status.value = 'readonly'
    startWatching()
  }
  async function watchLock() {
    if (document.visibilityState === 'hidden') return
    const before = lock.version
    const { ok, data } = await lockAction('status')
    if (!ok) return
    applyLock(data)
    if (data.mine) return
    if (before !== null && data.version !== before && !dirty && !saving) await opts.reload?.()
    // Своя блокировка из другой вкладки (закрытой или забытой) не мешает: первый ввод
    // здесь заберёт её себе. Мешает только чужая.
    const byOther = data.held && data.user_id !== String(session.user?.id)
    if (byOther) status.value = 'readonly'
    else if (status.value === 'readonly') status.value = dirty ? 'dirty' : 'saved'
  }
  async function requestEdit() {
    const { data } = await lockAction('request')
    applyLock(data)
  }
  // Держащий передаёт правку просящему: сохранить и отпустить.
  async function handover() {
    await flush()
    lock.mine = false
    await lockAction('handover')
    lock.requested_by = ''
    enterReadonly()
  }

  // --- Сохранение ---------------------------------------------------------------
  function touch() {
    if (readonly.value) return
    dirty = true
    lastInput = Date.now()
    if (status.value !== 'saving') status.value = 'dirty'
    markPending()
    storeDraft()
    ensureLock()
    schedule()
  }
  function schedule(ms = AUTOSAVE_MS) {
    clearTimeout(timer)
    timer = setTimeout(() => flush(), ms)
  }

  async function flush() {
    clearTimeout(timer)
    if (saving) {
      again = true
      return saving
    }
    if (!dirty) return true
    if (!(await ensureLock())) return false
    saving = (async () => {
      // Новый документ сохраняется впервые — ключ черновика сменится («new-…» → id):
      // старый тоже удалить, иначе при следующем «Создать» предложит восстановить.
      const keyBefore = draftKey()
      dirty = false
      status.value = 'saving'
      markPending()
      const result = await opts.save()
      if (result?.ok) {
        status.value = dirty ? 'dirty' : 'saved'
        savedAt.value = new Date()
        errorText.value = ''
        failingSince.value = null
        clearTimeout(retryTimer)
        if (!dirty) {
          clearTimeout(draftTimer)
          for (const key of new Set([keyBefore, draftKey()])) if (key) await dropDraft(key)
        }
        return true
      }
      dirty = true // введённое не отправлено — остаётся на экране и в черновике
      failingSince.value ??= Date.now()
      const code = result?.status ?? 0
      if (code === 423) {
        applyLock({ ...result.data, held: true, mine: false })
        await refused()
      } else if (code === 409) {
        status.value = 'conflict'
      } else if (code === 0 || code >= 500) {
        status.value = 'offline'
        errorText.value = code === 0 ? 'нет связи с сервером' : 'ошибка сервера'
        clearTimeout(retryTimer)
        retryTimer = setTimeout(() => flush(), RETRY_MS)
      } else {
        status.value = 'error'
        const data = result?.data
        errorText.value = data?.detail || data?.non_field_errors?.[0]
          || Object.values(data || {}).flat().find((v) => typeof v === 'string') || 'сервер отклонил изменения'
      }
      return false
    })()
    try {
      return await saving
    } finally {
      saving = null
      markPending()
      if (again) {
        again = false
        if (dirty) schedule(0)
      }
    }
  }

  // Конфликт решён на экране (выбрано, что оставить) — снова можно сохранять.
  function resolved() {
    if (status.value === 'conflict') status.value = 'dirty'
    dirty = true
    markPending()
    schedule(0)
  }
  // Свежие данные с сервера — несохранённого больше нет (после перезагрузки записи).
  function loaded() {
    dirty = false
    if (status.value !== 'readonly') status.value = 'saved'
    markPending()
    // Открыли запись, которую уже правит другой, — сразу «только просмотр», а не после ввода.
    if (opts.lock?.() && !watchTimer) {
      startWatching()
      watchLock()
    }
  }

  // --- Фон, бездействие, уход со страницы ----------------------------------------
  async function onVisibility() {
    if (document.visibilityState === 'hidden') {
      await flush()
      await release()
    }
  }
  document.addEventListener('visibilitychange', onVisibility)
  const idle = setInterval(async () => {
    now.value = Date.now()
    if (!lock.mine) return
    if (!dirty && !saving && now.value - lastInput > IDLE_MS) return release()
    if (now.value - lastInput < IDLE_MS) await ensureLock() // держим, пока вводят
  }, 15000)

  onBeforeRouteLeave(async () => {
    const saved = await flush()
    if (saved && !dirty) {
      await release()
      return true
    }
    const leave = await new Promise((resolve) => {
      Dialog.create({
        title: 'Изменения не сохранены',
        message: `${statusText.value}. Введённое останется на этом компьютере и восстановится, `
          + 'когда вы снова откроете эту запись. Уйти со страницы?',
        persistent: true,
        ok: { label: 'Уйти', color: 'negative', flat: true },
        cancel: { label: 'Остаться', color: 'primary', unelevated: true },
      }).onOk(() => resolve(true)).onCancel(() => resolve(false))
    })
    if (leave) await release()
    return leave
  })

  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', onVisibility)
    clearInterval(idle)
    clearInterval(watchTimer)
    clearTimeout(timer)
    clearTimeout(retryTimer)
    pendingEditors.delete(editorId)
    release()
  })

  return {
    status, statusText, savedAt, errorText, readonly, alarm, lock,
    touch, flush, schedule, resolved, loaded, offerDraft, requestEdit, handover, release, ensureLock,
  }
}
