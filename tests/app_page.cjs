/* Exercise the scripts actually loaded by each offline Ingress page, in HTML order. */
"use strict";
const {readFileSync} = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function readAsset(name) {
  return readFileSync(path.join(__dirname, "../custom_components/mennekes_amtron_rtu/device", name), "utf8");
}

function appPage(name) {
  const html = readAsset(`app_${name}.html`);
  const scripts = [...html.matchAll(/<script src="\.\/(app_\w+\.js)" defer><\/script>/g)]
    .map(([, filename]) => new vm.Script(readAsset(filename), {filename}));
  function run(context) {
    if (!vm.isContext(context)) vm.createContext(context);
    for (const script of scripts) script.runInContext(context);
  }
  return {html, run};
}

module.exports = {appPage, readAsset};
