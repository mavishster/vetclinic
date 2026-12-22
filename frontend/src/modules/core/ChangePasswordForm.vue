<template>
  <q-form @submit="onSubmit" class="q-gutter-md">
    <q-input v-model="form.password" type="password" :label="first ? 'Пароль, который вам выдали' : 'Текущий пароль'" outlined
      autocomplete="current-password" :error="!!errors.password" :error-message="errors.password" />
    <q-input v-model="form.next" type="password" label="Новый пароль" outlined autocomplete="new-password"
      hint="Не короче 8 знаков, не только цифры, не похож на логин"
      :error="!!errors.new_password" :error-message="errors.new_password" />
    <q-input v-model="form.repeat" type="password" label="Новый пароль ещё раз" outlined autocomplete="new-password"
      :error="!!errors.repeat" :error-message="errors.repeat" />
    <q-btn type="submit" color="primary" unelevated :loading="saving" label="Сменить пароль" />
  </q-form>
</template>

<script setup>
// Смена своего пароля: в «Профиле» и обязательно при первом входе с выданным паролем.
import { reactive, ref } from 'vue'
import { useQuasar } from 'quasar'
import { apiPost, fieldErrors } from '@/api'
import { session } from '@/session'

defineProps({ first: { type: Boolean, default: false } })
const emit = defineEmits(['done'])
const $q = useQuasar()
const form = reactive({ password: '', next: '', repeat: '' })
const errors = ref({})
const saving = ref(false)

async function onSubmit() {
  errors.value = {}
  if (!form.next) return (errors.value = { new_password: 'Введите новый пароль.' })
  if (form.next !== form.repeat) return (errors.value = { repeat: 'Пароли не совпадают.' })
  saving.value = true
  const { ok, data } = await apiPost('core/me/password/', { password: form.password, new_password: form.next })
  saving.value = false
  if (!ok) return (errors.value = fieldErrors(data))
  Object.assign(form, { password: '', next: '', repeat: '' })
  session.user.must_change_password = false
  $q.notify({ type: 'positive', message: 'Пароль изменён' })
  emit('done')
}
</script>
