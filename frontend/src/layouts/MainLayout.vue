<template>
  <q-layout view="hHh Lpr lFf">
    <q-header class="bg-primary text-white">
      <q-toolbar>
        <q-btn flat round dense icon="menu" aria-label="Меню" @click="drawerOpen = !drawerOpen" />
        <q-toolbar-title class="row items-center no-wrap">
          <!-- Логотип клиники — из «Настроек клиники»; на белой подложке, чтобы был виден на цветной шапке -->
          <img v-if="logo && !logoBroken" :src="logo" alt="" class="header-logo q-mr-sm" @error="logoBroken = true" />
          <span class="ellipsis">{{ clinicTitle }}</span>
        </q-toolbar-title>
        <!-- Стационар: напоминания о назначениях моим пациентам -->
        <TasksBell v-if="can('inpatient.view_hospitalization')" />
        <!-- Отделения: остатки не внесены, давно не было выдачи, ниже нормы -->
        <DepartmentAlertsBell />
        <!-- Цены: закупка изменилась — пора пересмотреть -->
        <PricingBell v-if="can('inventory.manage_prices')" />
        <q-btn flat no-caps icon="account_circle" :label="$q.screen.gt.xs ? session.user?.short_name || session.user?.username : ''">
          <q-menu anchor="bottom right" self="top right">
            <q-list style="min-width: 200px">
              <q-item clickable v-close-popup to="/profile">
                <q-item-section avatar><q-icon name="person" /></q-item-section>
                <q-item-section>Профиль, пароль и ПИН</q-item-section>
              </q-item>
              <q-separator />
              <q-item clickable v-close-popup @click="onLogout">
                <q-item-section avatar><q-icon name="logout" /></q-item-section>
                <q-item-section>Выйти</q-item-section>
              </q-item>
            </q-list>
          </q-menu>
        </q-btn>
      </q-toolbar>
    </q-header>

    <q-drawer v-model="drawerOpen" show-if-above bordered :width="260">
      <q-list padding>
        <template v-for="(section, index) in visibleSections" :key="index">
          <!-- Сворачиваемый раздел (Склад, Справочники): щелчок по заголовку -->
          <q-expansion-item v-if="section.collapsible" :model-value="isOpen(section)" :label="section.title" :icon="section.icon"
            header-class="text-weight-medium" :content-inset-level="0.3" @update:model-value="toggle(section, $event)">
            <template v-for="item in section.items" :key="item.title">
              <!-- Подменю внутри раздела: «Справочники → Склад» -->
              <q-expansion-item v-if="item.items" :model-value="isOpen(item, section)" :label="item.title" :icon="item.icon" dense
                :content-inset-level="0.4" @update:model-value="toggle(item, $event, section)">
                <q-item v-for="child in item.items" :key="child.title" :to="child.to" clickable exact dense
                  active-class="text-primary text-weight-medium">
                  <q-item-section avatar><q-icon :name="child.icon" /></q-item-section>
                  <q-item-section><q-item-label>{{ child.title }}</q-item-label></q-item-section>
                </q-item>
              </q-expansion-item>
              <q-item v-else :to="item.to" clickable exact dense active-class="text-primary text-weight-medium">
                <q-item-section avatar><q-icon :name="item.icon" /></q-item-section>
                <q-item-section><q-item-label>{{ item.title }}</q-item-label></q-item-section>
              </q-item>
            </template>
          </q-expansion-item>
          <template v-else>
          <q-item-label v-if="section.title" header class="q-pb-xs">{{ section.title }}</q-item-label>
          <q-item
            v-for="item in section.items"
            :key="item.title"
            :to="item.to"
            :disable="!item.to"
            clickable
            exact
            active-class="text-primary text-weight-medium"
          >
            <q-item-section avatar>
              <q-icon :name="item.icon" />
            </q-item-section>
            <q-item-section>
              <q-item-label>{{ item.title }}</q-item-label>
              <q-item-label v-if="!item.to" caption>Этап {{ item.stage }}</q-item-label>
            </q-item-section>
          </q-item>
          </template>
        </template>
      </q-list>
    </q-drawer>

    <q-page-container>
      <!-- key: разные экраны на одном компоненте (справочники) пересоздаются при переходе -->
      <router-view :key="$route.path" />
      <!-- Пароль выдал администратор — сначала свой пароль, потом работа. -->
      <q-dialog :model-value="!!session.user?.must_change_password" persistent>
        <q-card style="width: 420px; max-width: 95vw">
          <q-card-section>
            <div class="text-h6">Придумайте свой пароль</div>
            <div class="text-body2 text-grey-8 q-mt-xs">
              Вы вошли с паролем, который вам выдали. Замените его на свой — его будете знать только вы.
            </div>
          </q-card-section>
          <q-card-section class="q-pt-none"><ChangePasswordForm first /></q-card-section>
          <q-card-actions align="right"><q-btn flat no-caps label="Выйти" @click="onLogout" /></q-card-actions>
        </q-card>
      </q-dialog>
    </q-page-container>
  </q-layout>
</template>

<script setup>
import TasksBell from '@/modules/inpatient/TasksBell.vue'
import ChangePasswordForm from '@/modules/core/ChangePasswordForm.vue'
import DepartmentAlertsBell from '@/modules/inventory/DepartmentAlertsBell.vue'
import PricingBell from '@/modules/inventory/PricingBell.vue'
import { computed, onBeforeUnmount, ref, watchEffect } from 'vue'
import { pendingEditors } from '@/composables/useEditor'
import { applyFavicon, logoUrl } from '@/modules/core/logo'
import { useRoute, useRouter } from 'vue-router'
import sections from '@/modules/registry'
import { can, logout, session } from '@/session'

const drawerOpen = ref(false)
const router = useRouter()

// Закрыть вкладку или перезагрузить страницу с несохранённым нельзя незаметно (ADR-029):
// браузер спросит «Покинуть сайт?». Введённое при этом всё равно лежит в черновике.
function warnUnsaved(event) {
  if (!pendingEditors.size) return
  event.preventDefault()
  event.returnValue = ''
}
window.addEventListener('beforeunload', warnUnsaved)
onBeforeUnmount(() => window.removeEventListener('beforeunload', warnUnsaved))
const clinicTitle = computed(() => session.user?.clinic || 'Ветклиника')
const logo = computed(() => logoUrl(session.user?.clinic_logo))
// Файл логотипа пропал — шапка просто без него, без битой картинки.
const logoBroken = ref(false)
watchEffect(() => applyFavicon(session.user?.clinic_logo))

// Пункты без права perm скрываются; пустые подменю и разделы — тоже.
const allowed = (items) =>
  items
    .map((i) => (i.items ? { ...i, items: allowed(i.items) } : i))
    .filter((i) => (i.items ? i.items.length : !i.perm || can(i.perm)))
const visibleSections = computed(() =>
  sections.map((section) => ({ ...section, items: allowed(section.items) })).filter((section) => section.items.length),
)

// Свёрнут / развёрнут раздел — запоминается в браузере; раздел текущей страницы открыт всегда.
const OPEN_KEY = 'menu.open'
const saved = ref(readSaved())
function readSaved() {
  try {
    return JSON.parse(localStorage.getItem(OPEN_KEY) || '{}')
  } catch {
    return {}
  }
}
const route = useRoute()
const hasCurrent = (group) => group.items.some((i) => (i.items ? hasCurrent(i) : i.to && route.path.startsWith(i.to)))
const keyOf = (group, parent) => (parent ? `${parent.title}/${group.title}` : group.title)
const isOpen = (group, parent) => saved.value[keyOf(group, parent)] ?? (group.expanded || hasCurrent(group))
function toggle(group, value, parent) {
  saved.value = { ...saved.value, [keyOf(group, parent)]: value }
  try {
    localStorage.setItem(OPEN_KEY, JSON.stringify(saved.value))
  } catch {
    // без хранилища браузера — просто не запоминаем
  }
}

async function onLogout() {
  await logout()
  router.push('/login')
}
</script>

<style scoped>
.header-logo {
  height: 34px;
  max-width: 120px;
  object-fit: contain;
  background: #fff;
  border-radius: 4px;
  padding: 2px;
}
</style>
