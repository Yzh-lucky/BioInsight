'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('bioinsightSetup', {
  load: () => ipcRenderer.invoke('setup:load'),
  save: (values) => ipcRenderer.invoke('setup:save', values),
  cancel: () => ipcRenderer.invoke('setup:cancel'),
});
