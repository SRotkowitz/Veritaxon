'use strict'

// Preload kept minimal: contextIsolation on, no Node APIs exposed to the page.
const { contextBridge } = require('electron')

contextBridge.exposeInMainWorld('veritaxonDesktop', {
  isDesktop: true
})
