(function () {
  "use strict";

  var statusEl = document.getElementById("demo-status");
  function setStatus(msg) {
    if (statusEl) statusEl.textContent = msg;
  }

  document.getElementById("demo-open-btn")?.addEventListener("click", function () {
    window.DisasterChatbot?.open();
    setStatus("Opened widget via DisasterChatbot.open().");
  });

  document.getElementById("demo-toggle-btn")?.addEventListener("click", function () {
    window.DisasterChatbot?.toggle();
    setStatus("Toggled widget visibility.");
  });

  document.querySelectorAll("[data-api]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var method = btn.getAttribute("data-api");
      if (method && window.DisasterChatbot && typeof window.DisasterChatbot[method] === "function") {
        window.DisasterChatbot[method]();
        setStatus("Called DisasterChatbot." + method + "().");
      }
    });
  });

  document.querySelectorAll("[data-lang]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var lang = btn.getAttribute("data-lang");
      if (lang && window.DisasterChatbot) {
        window.DisasterChatbot.setLanguage(lang);
        setStatus("Switched widget language to '" + lang + "'.");
      }
    });
  });

  document.getElementById("demo-destroy-btn")?.addEventListener("click", function () {
    window.DisasterChatbot?.destroy();
    setStatus("Widget destroyed. Host DOM and listeners cleaned up.");
  });

  document.getElementById("demo-reinit-btn")?.addEventListener("click", function () {
    var theme = document.getElementById("cfg-theme")?.value || "#114A9B";
    var position = document.getElementById("cfg-position")?.value || "bottom-right";
    window.DisasterChatbot?.destroy();
    window.DisasterChatbot?.init({
      theme: theme,
      position: position,
      offsetX: 24,
      offsetY: 24,
    });
    window.DisasterChatbot?.open();
    setStatus("Reinitialized widget (" + position + ", " + theme + ").");
  });

  document.getElementById("host-scroll-top")?.addEventListener("click", function () {
    window.scrollTo({ top: 0, behavior: "smooth" });
  });
})();
