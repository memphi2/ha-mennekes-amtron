"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");
const {readAsset} = require("./app_page.cjs");

const shared = new vm.Script(readAsset("app_ui.js"), {filename: "app_ui.js"});

test("shared labels follow the page language and appear before the page is revealed", () => {
  const values = ["English", "Deutsch", "Français", "Nederlands", "Italiano"];
  for (const [lang, locale, expected] of [
    ["EN-us", "en", "English"], ["de-AT", "de", "Deutsch"], ["fr", "fr", "Français"],
    ["nl-BE", "nl", "Nederlands"], ["it", "it", "Italiano"], ["xx", "en", "English"],
    ["", "en", "English"], ["constructor", "en", "English"],
  ]) {
    const node = {dataset: {text: "title"}};
    const shown = [];
    const context = vm.createContext({document: {
      documentElement: {lang, classList: {add: name => shown.push([name, node.textContent])}},
      querySelectorAll: selector => selector === "[data-text]" ? [node] : [],
    }});
    shared.runInContext(context);
    const ui = vm.runInContext("appUI", context);
    assert.equal(ui.locale, locale);
    const label = ui.labels({title: values});
    assert.equal(label("missing"), "missing");
    assert.equal(ui.labels({}, () => "unknown")("missing"), "unknown");
    ui.translate(label);
    assert.deepEqual(shown, [["ready", expected]]);
    assert.equal(ui.timestamp("invalid"), null);
  }
});
