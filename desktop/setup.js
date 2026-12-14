'use strict';

const api = window.bioinsightSetup;
const form = document.getElementById('setupForm');
const status = document.getElementById('status');
const saveButton = document.getElementById('saveButton');

const REQUIRED = {
  LLM_BASE_URL: { id: 'llmBaseUrl', label: 'LLM 接口地址' },
  LLM_MODEL: { id: 'llmModel', label: '模型名称' },
  LLM_API_KEY: { id: 'llmApiKey', label: '模型 API Key' },
  NCBI_EMAIL: { id: 'ncbiEmail', label: 'NCBI 联系邮箱' },
};
const OPTIONAL = { NCBI_API_KEY: 'ncbiApiKey' };

function field(key) {
  return document.getElementById(REQUIRED[key] ? REQUIRED[key].id : OPTIONAL[key]);
}

function collect() {
  const values = {};
  for (const key of Object.keys(REQUIRED)) values[key] = field(key).value.trim();
  for (const key of Object.keys(OPTIONAL)) values[key] = field(key).value.trim();
  return values;
}

function markInvalid(key, invalid) {
  const element = field(key);
  if (invalid) element.setAttribute('aria-invalid', 'true');
  else element.removeAttribute('aria-invalid');
}

async function fill() {
  const values = await api.load();
  document.getElementById('llmBaseUrl').value = values.LLM_BASE_URL || 'https://api.deepseek.com';
  document.getElementById('llmModel').value = values.LLM_MODEL || '';
  document.getElementById('llmApiKey').value = values.LLM_API_KEY || '';
  document.getElementById('ncbiEmail').value = values.NCBI_EMAIL || '';
  document.getElementById('ncbiApiKey').value = values.NCBI_API_KEY || '';
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const values = collect();
  const missing = Object.keys(REQUIRED).filter((key) => !values[key]);
  for (const key of Object.keys(REQUIRED)) markInvalid(key, !values[key]);
  if (missing.length > 0) {
    status.textContent = `还需要填写：${missing.map((key) => REQUIRED[key].label).join('、')}`;
    field(missing[0]).focus();
    return;
  }
  status.textContent = '';
  saveButton.disabled = true;
  saveButton.textContent = '正在启动…';
  const result = await api.save(values);
  if (!result || !result.ok) {
    saveButton.disabled = false;
    saveButton.textContent = '保存并启动';
    status.textContent = '保存失败，请检查配置后重试。';
  }
});

for (const key of Object.keys(REQUIRED)) {
  field(key).addEventListener('input', () => markInvalid(key, false));
}

document.getElementById('cancelButton').addEventListener('click', () => api.cancel());

fill().catch(() => {
  status.textContent = '无法读取本机配置，请重新填写。';
});
