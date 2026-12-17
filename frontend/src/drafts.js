// Черновики на этом компьютере (ADR-029): всё, что вводится, сразу копируется в браузер
// (IndexedDB — переживает закрытие вкладки, перезагрузку и выключение компьютера).
// Удаляется после успешного сохранения. Если браузер не даёт хранилище (режим инкогнито,
// запрет), функции молча ничего не делают — работа идёт как раньше.

const DB = 'vetclinic-drafts'
const STORE = 'drafts'
let opening = null

function open() {
  if (!opening) {
    opening = new Promise((resolve) => {
      try {
        const request = indexedDB.open(DB, 1)
        request.onupgradeneeded = () => request.result.createObjectStore(STORE, { keyPath: 'key' })
        request.onsuccess = () => resolve(request.result)
        request.onerror = () => resolve(null)
      } catch {
        resolve(null)
      }
    })
  }
  return opening
}

async function run(mode, action) {
  const db = await open()
  if (!db) return null
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE, mode)
      const request = action(tx.objectStore(STORE))
      tx.oncomplete = () => resolve(request?.result ?? null)
      tx.onerror = () => resolve(null)
    } catch {
      resolve(null)
    }
  })
}

// value — любые данные экрана (копируются как есть); savedAt — когда.
export const saveDraft = (key, value) =>
  run('readwrite', (store) => store.put({ key, value: JSON.parse(JSON.stringify(value)), savedAt: Date.now() }))
export const loadDraft = (key) => run('readonly', (store) => store.get(key))
export const dropDraft = (key) => run('readwrite', (store) => store.delete(key))
