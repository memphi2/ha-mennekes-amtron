/* Shared by every Ingress page. The server chooses the language and renders the navigation. */
"use strict";
const appUI = (() => {
  const languages = ["en", "de", "fr", "nl", "it"];
  const tag = (document.documentElement.lang || "").toLowerCase().split("-")[0];
  const column = Math.max(0, languages.indexOf(tag));
  const locale = languages[column];

  function translate(text, field = "text") {
    document.querySelectorAll(`[data-${field}]`).forEach(node => {
      node.textContent = text(node.dataset[field]);
    });
    document.documentElement.classList?.add("ready");
  }

  function timestamp(stamp) {
    const time = new Date(stamp);
    return Number.isFinite(time.getTime()) ? time.toLocaleString(locale, {timeZoneName: "short"}) : null;
  }

  return Object.freeze({
    locale, column, translate, timestamp,
    el: id => document.getElementById(id),
    labels: (table, fallback = key => key) => key => table[key]?.[column] ?? fallback(key),
  });
})();
