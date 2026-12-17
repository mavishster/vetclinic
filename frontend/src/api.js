// Единая точка обращения к API (DRY): адрес, cookies, CSRF и разбор ответа — здесь.
import { Notify } from 'quasar'

function csrfToken() {
  return document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)?.[1] ?? ''
}

// Неудачное сохранение нельзя не заметить (ADR-029): сообщение остаётся на экране, пока его
// не закроют. Сбой связи и сервера — без срока; отказ проверки — 10 секунд (текст ошибки
// обычно ещё и у поля). quiet — экран сам показывает состояние (модуль редактирования).
// 409 и 423 разбирает модуль редактирования: это не ошибка, а «запись изменил другой».
function reportFailure(method, status, data) {
  if (status === 401 || status === 409 || status === 423) return
  const text = data?.detail || Object.values(fieldErrors(data))[0] || ''
  const message = status === 0
    ? 'Нет связи с сервером — изменения не сохранены. Проверьте сеть и повторите.'
    : status >= 500
      ? 'Сервер не смог сохранить изменения. Повторите; если не проходит — сообщите администратору.'
      : `Не сохранено: ${text || 'сервер отклонил изменения'}`
  Notify.create({
    type: 'negative', message, multiLine: true, position: 'top', progress: status > 0 && status < 500,
    timeout: status === 0 || status >= 500 ? 0 : 10000,
    actions: [{ icon: 'close', color: 'white', round: true }],
  })
}

async function request(method, path, body, { quiet = false, keepalive = false } = {}) {
  const options = { method, credentials: 'same-origin', headers: {}, keepalive }
  if (method !== 'GET') options.headers['X-CSRFToken'] = csrfToken()
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json'
    options.body = JSON.stringify(body)
  }
  let response
  try {
    response = await fetch(`/api/${path}`, options)
  } catch {
    // Сеть пропала или сервер перезапускается — это не исключение для экрана, а ответ.
    const data = { detail: 'Нет связи с сервером' }
    if (method !== 'GET' && !quiet) reportFailure(method, 0, data)
    return { ok: false, status: 0, data }
  }
  const data = response.status === 204 ? null : await response.json().catch(() => null)
  if (!response.ok && method !== 'GET' && !quiet && !path.startsWith('core/auth/')) {
    reportFailure(method, response.status, data)
  }
  return { ok: response.ok, status: response.status, data }
}

// Загрузка файла (multipart). FormData собирает вызывающий код.
export async function apiUpload(path, formData) {
  const response = await fetch(`/api/${path}`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'X-CSRFToken': csrfToken() },
    body: formData,
  })
  const data = await response.json().catch(() => null)
  return { ok: response.ok, status: response.status, data }
}

export const apiGet = (path) => request('GET', path)
export const apiPost = (path, body, options) => request('POST', path, body, options)
export const apiPatch = (path, body, options) => request('PATCH', path, body, options)
export const apiPut = (path, body, options) => request('PUT', path, body, options)
export const apiDelete = (path, options) => request('DELETE', path, undefined, options)

// Ошибки проверки от сервера ({поле: [текст]}) → {поле: 'текст'} для форм.
export function fieldErrors(data) {
  const errors = {}
  for (const [field, messages] of Object.entries(data ?? {})) {
    errors[field] = Array.isArray(messages) ? messages.join(' ') : String(messages)
  }
  return errors
}

// Добавление записи справочника «на лету»: если такая уже есть (без учёта регистра),
// берём её, а не пытаемся создать дубль.
export function existingByName(list, name) {
  const needle = name.trim().toLowerCase()
  return list.find((item) => item.name.trim().toLowerCase() === needle)
}

// Запрос, ответ на который — файл (PDF этикеток и т. п.). Открывает его в новой вкладке.
// Вкладка открывается сразу по нажатию, а файл подставляется, когда придёт: иначе браузер
// (особенно Safari) примет её за всплывающее окно и заблокирует.
export async function openPostedFile(path, body) {
  const tab = window.open('', '_blank')
  const response = await fetch(`/api/${path}`, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
    body: JSON.stringify(body),
  })
  if (!response.ok) {
    tab?.close()
    const data = await response.json().catch(() => null)
    return { ok: false, data }
  }
  const url = URL.createObjectURL(await response.blob())
  if (tab) tab.location.href = url
  else window.location.href = url
  return { ok: true }
}
