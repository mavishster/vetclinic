import { DEPARTMENT_PERMS } from './inventory/routes'

// Меню. Пункт виден, если у пользователя есть право perm.
// Пункт без маршрута — модуль в разработке, с номером этапа из docs/PROJECT_PLAN.md (раздел 8).
// Раздел с collapsible сворачивается по щелчку на заголовке; expanded — открыт ли он по умолчанию.
// Выбор сотрудника запоминается в браузере; раздел с открытой сейчас страницей раскрывается сам.
// Пункт с items (без to) — подменю внутри раздела (например, «Справочники → Склад»).
export default [
  {
    items: [{ title: 'Главная', icon: 'home', to: '/' }],
  },
  {
    title: 'Работа',
    items: [
      { title: 'Клиенты', icon: 'people', to: '/clients', perm: 'clients.view_client' },
      { title: 'Питомцы', icon: 'pets', to: '/pets', perm: 'clients.view_pet' },
      { title: 'График работы', icon: 'calendar_view_week', to: '/staff/schedule', perm: 'staff.view_workinterval' },
      { title: 'Приёмы сегодня', icon: 'groups', to: '/appointments/today', perm: 'scheduling.view_appointment' },
      { title: 'Экран очереди', icon: 'tv', to: '/queue', perm: 'scheduling.view_appointment' },
      { title: 'Календарь', icon: 'event', to: '/calendar', perm: 'scheduling.view_appointment' },
      { title: 'Напоминания', icon: 'notifications_active', to: '/reminders', perm: 'reminders.view_reminder' },
      { title: 'Подписанные документы', icon: 'history_edu', to: '/signed-documents', perm: 'clients.view_signaturerequest' },
      { title: 'Медкарта', icon: 'medical_information', to: '/medical', perm: 'medical.view_visit' },
      { title: 'Профилактика', icon: 'health_and_safety', to: '/medical/prevention', perm: 'core.view_preventionreportaccess' },
      { title: 'Счета', icon: 'receipt_long', to: '/invoices', perm: 'billing.view_invoice' },
      { title: 'Касса', icon: 'point_of_sale', to: '/cash', perm: 'cash.view_cashmovement' },
      { title: 'Товары и услуги', icon: 'sell', to: '/catalog', perm: 'catalog.view_item' },
      { title: 'Стационар', icon: 'local_hotel', to: '/inpatient', perm: 'inpatient.view_hospitalization' },
      { title: 'Лаборатория', icon: 'biotech', to: '/laboratory', perm: 'laboratory.view_labresult' },
      { title: 'Выручка по исполнителям', icon: 'bar_chart', to: '/reports/performers', perm: 'core.view_revenueaccess' },
      { title: 'Отчёты', icon: 'insights', to: '/reports', perm: 'core.view_reportsaccess' },
    ],
  },
  {
    title: 'Склад',
    icon: 'warehouse',
    collapsible: true,
    expanded: true,
    items: [
      { title: 'Остатки', icon: 'inventory_2', to: '/inventory/stock', perm: 'inventory.view_stockmovement' },
      { title: 'На оперативный', icon: 'move_down', to: '/inventory/transfer', perm: 'inventory.add_stockdocument' },
      { title: 'Отделения', icon: 'domain', to: '/inventory/departments', perm: DEPARTMENT_PERMS },
      { title: 'Пересмотр цен', icon: 'price_change', to: '/inventory/pricing', perm: 'inventory.manage_prices' },
      { title: 'Документы склада', icon: 'local_shipping', to: '/inventory/documents', perm: 'inventory.view_stockdocument' },
    ],
  },
  {
    title: 'Справочники',
    icon: 'menu_book',
    collapsible: true,
    expanded: false,
    items: [
      { title: 'Виды животных', icon: 'category', to: '/directories/species', perm: 'clients.view_species' },
      { title: 'Породы', icon: 'list', to: '/directories/breeds', perm: 'clients.view_breed' },
      { title: 'Окрасы', icon: 'palette', to: '/directories/colors', perm: 'clients.view_color' },
      { title: 'Города', icon: 'location_city', to: '/directories/cities', perm: 'clients.view_city' },
      { title: 'Улицы', icon: 'signpost', to: '/directories/streets', perm: 'clients.view_street' },
      { title: 'Типы клиентов', icon: 'label', to: '/directories/client-types', perm: 'clients.view_clienttype' },
      { title: 'Группы товаров и услуг', icon: 'workspaces', to: '/directories/item-groups', perm: 'catalog.view_itemgroup' },
      { title: 'Группы препаратов', icon: 'medication', to: '/directories/drug-groups', perm: 'catalog.view_druggroup' },
      { title: 'Действующие вещества', icon: 'science', to: '/directories/substances', perm: 'catalog.view_substance' },
      { title: 'Единицы измерения', icon: 'straighten', to: '/directories/units', perm: 'catalog.view_unit' },
      { title: 'Шаблоны медкарты', icon: 'article', to: '/medical/templates', perm: 'medical.view_texttemplate' },
      { title: 'Диагнозы', icon: 'local_hospital', to: '/directories/diagnoses', perm: 'medical.view_diagnosis' },
      { title: 'Виды профилактики', icon: 'vaccines', to: '/directories/prevention-types', perm: 'medical.view_preventiontype' },
      { title: 'Результаты посещения', icon: 'fact_check', to: '/directories/visit-results', perm: 'medical.view_visitresult' },
      { title: 'Цели обращения', icon: 'flag', to: '/directories/visit-purposes', perm: 'scheduling.view_visitpurpose' },
      { title: 'Кабинеты', icon: 'meeting_room', to: '/directories/rooms', perm: 'scheduling.view_room' },
      { title: 'Должности', icon: 'work', to: '/directories/positions', perm: 'staff.view_position' },
      { title: 'Типы интервалов графика', icon: 'event_note', to: '/directories/interval-types', perm: 'staff.view_intervaltype' },
      { title: 'Шаблоны времени', icon: 'schedule', to: '/directories/interval-templates', perm: 'staff.view_intervaltemplate' },
      { title: 'Кассы', icon: 'point_of_sale', to: '/directories/cash-registers', perm: 'cash.view_cashregister' },
      { title: 'Показатели анализов', icon: 'science', to: '/directories/analytes', perm: 'laboratory.view_analyte' },
      { title: 'Планшеты подписи', icon: 'tablet_mac', to: '/directories/signing-stations', perm: 'clients.view_signingstation' },
      { title: 'Палаты', icon: 'meeting_room', to: '/directories/wards', perm: 'inpatient.view_ward' },
      // Подменю: справочники, с которыми работает склад.
      {
        title: 'Склад',
        icon: 'warehouse',
        items: [
          { title: 'Склады', icon: 'warehouse', to: '/directories/warehouses', perm: 'inventory.view_warehouse' },
          { title: 'Отделения', icon: 'apartment', to: '/directories/departments', perm: 'inventory.view_department' },
          { title: 'Производители', icon: 'factory', to: '/directories/manufacturers', perm: 'inventory.view_manufacturer' },
          { title: 'Контрагенты', icon: 'handshake', to: '/directories/counterparties', perm: 'core.view_counterparty' },
        ],
      },
      { title: 'Категории файлов', icon: 'folder', to: '/directories/file-categories', perm: 'core.view_filecategory' },
      { title: 'Как нашли клинику', icon: 'campaign', to: '/directories/client-sources', perm: 'clients.view_clientsource' },
    ],
  },
  {
    title: 'Администрирование',
    items: [
      { title: 'Роли и права', icon: 'admin_panel_settings', to: '/roles', perm: 'auth.view_group' },
      { title: 'Журнал действий', icon: 'manage_search', to: '/audit', perm: 'core.view_audit_log' },
      { title: 'Настройки клиники', icon: 'tune', to: '/clinic-settings', perm: 'core.view_clinic' },
      { title: 'Печатные формы', icon: 'description', to: '/print-templates', perm: 'core.view_printtemplate' },
      { title: 'Сотрудники', icon: 'badge', to: '/staff/employees', perm: 'staff.view_employee' },
      { title: 'Перенос из VetManager', icon: 'move_to_inbox', to: '/vetmanager-import', perm: 'vetmanager.run_import' },
      { title: 'Порядок в прайсе', icon: 'merge', to: '/vetmanager-tidy', perm: 'vetmanager.run_import' },
    ],
  },
]
