/* 轻量 i18n 骨架：字典 + data-i18n 标注，后续文案可逐步迁移 */
(function () {
  const STORAGE_KEY = 'bioinsight.locale';
  const FALLBACK = 'zh-CN';

  const DICT = {
    'zh-CN': {
      'settings.title': '设置',
      'settings.back': '← 返回应用',
      'settings.subtitle': '保存后立即生效，配置同步写入本地文件',
      'settings.close': '关闭设置',
      'settings.tab.model': '模型 API',
      'settings.tab.search': '检索',
      'settings.tab.language': '界面语言',
      'settings.group.model': '模型服务',
      'settings.group.search': 'NCBI 检索',
      'settings.group.language': '界面语言',
      'settings.field.baseUrl': '模型地址',
      'settings.field.model': '模型名称',
      'settings.field.apiKey': 'API Key',
      'settings.field.ncbiEmail': 'NCBI 邮箱',
      'settings.field.ncbiKey': 'NCBI API Key（可选）',
      'settings.field.uiLanguage': '界面语言',
      'settings.placeholder.apiKey': '留空表示不修改已保存的 Key',
      'settings.placeholder.ncbiKey': '留空表示不修改，可提高访问速率',
      'settings.note.key': '当前已保存：{masked}',
      'settings.note.noKey': '尚未保存 API Key',
      'settings.note.ncbi': 'NCBI 邮箱用于声明调用来源；附带 API Key 可提高 E-utilities 速率上限。',
      'settings.note.language': '语言只影响界面文案，回答语言将在后续版本单独提供。',
      'settings.save': '保存',
      'settings.skipVerify': '跳过校验并保存',
      'settings.status.loading': '正在读取当前配置…',
      'settings.status.ready': '修改后保存，立即生效。',
      'settings.status.saving': '正在校验并保存…',
      'settings.status.saved': '已保存并立即生效。',
      'settings.status.failed': '保存失败，请检查填写内容。',
      'settings.toast.saved': '设置已保存并立即生效',
      'settings.toast.loadFailed': '读取设置失败',
      'settings.toast.saveFailed': '保存设置失败',
      'settings.toast.network': '无法连接 BioInsight API',
      'settings.confirm.discard': '有未保存的修改，确定要关闭吗？',
    },
    'en-US': {
      'settings.title': 'Settings',
      'settings.back': '← Back to app',
      'settings.subtitle': 'Applied immediately and written to the local config file',
      'settings.close': 'Close settings',
      'settings.tab.model': 'Model API',
      'settings.tab.search': 'Retrieval',
      'settings.tab.language': 'Language',
      'settings.group.model': 'Model service',
      'settings.group.search': 'NCBI retrieval',
      'settings.group.language': 'Interface language',
      'settings.field.baseUrl': 'Base URL',
      'settings.field.model': 'Model',
      'settings.field.apiKey': 'API Key',
      'settings.field.ncbiEmail': 'NCBI email',
      'settings.field.ncbiKey': 'NCBI API key (optional)',
      'settings.field.uiLanguage': 'Interface language',
      'settings.placeholder.apiKey': 'Leave empty to keep the stored key',
      'settings.placeholder.ncbiKey': 'Leave empty to keep, raises rate limit',
      'settings.note.key': 'Stored: {masked}',
      'settings.note.noKey': 'No API key stored yet',
      'settings.note.ncbi': 'The email declares your request origin; an API key raises the E-utilities rate limit.',
      'settings.note.language': 'Only the interface language changes; answer language ships in a later version.',
      'settings.save': 'Save',
      'settings.skipVerify': 'Save without testing',
      'settings.status.loading': 'Loading current settings…',
      'settings.status.ready': 'Save to apply immediately.',
      'settings.status.saving': 'Validating and saving…',
      'settings.status.saved': 'Saved and applied.',
      'settings.status.failed': 'Save failed, please review the fields.',
      'settings.toast.saved': 'Settings saved and applied',
      'settings.toast.loadFailed': 'Failed to load settings',
      'settings.toast.saveFailed': 'Failed to save settings',
      'settings.toast.network': 'Cannot reach the BioInsight API',
      'settings.confirm.discard': 'Discard unsaved changes and close?',
    },
  };

  let locale = localStorage.getItem(STORAGE_KEY) || FALLBACK;
  if (!DICT[locale]) locale = FALLBACK;

  function t(key, vars) {
    const table = DICT[locale] || DICT[FALLBACK];
    let text = table[key] ?? DICT[FALLBACK][key] ?? key;
    if (vars) {
      text = text.replace(/\{(\w+)\}/g, (match, name) => (name in vars ? vars[name] : match));
    }
    return text;
  }

  function apply(root) {
    const scope = root || document;
    scope.querySelectorAll('[data-i18n]').forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    scope.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
      el.placeholder = t(el.dataset.i18nPlaceholder);
    });
    scope.querySelectorAll('[data-i18n-aria-label]').forEach((el) => {
      el.setAttribute('aria-label', t(el.dataset.i18nAriaLabel));
    });
    scope.querySelectorAll('[data-i18n-tooltip]').forEach((el) => {
      el.dataset.tooltip = t(el.dataset.i18nTooltip);
    });
    document.documentElement.lang = locale;
  }

  function setLocale(next) {
    locale = DICT[next] ? next : FALLBACK;
    localStorage.setItem(STORAGE_KEY, locale);
    apply();
    document.dispatchEvent(new CustomEvent('localechange', { detail: { locale } }));
  }

  document.documentElement.lang = locale;
  window.i18n = { t, apply, setLocale, getLocale: () => locale };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => apply());
  } else {
    apply();
  }
})();
