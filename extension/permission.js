(() => {
  const statusEl = document.getElementById("status-msg");
  const allowBtn = document.getElementById("allow-mic-btn");

  async function requestMicAccess() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      statusEl.className = "err";
      statusEl.textContent = "Microphone API is unavailable in this browser.";
      return;
    }

    statusEl.className = "";
    statusEl.textContent = "Requesting microphone permission...";

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((track) => track.stop());
      statusEl.className = "ok";
      statusEl.textContent =
        "Microphone enabled! You can close this tab and click Speak in the Side Panel.";
      if (allowBtn) {
        allowBtn.classList.add("hidden");
      }
      window.setTimeout(() => {
        window.close();
      }, 1500);
    } catch (_err) {
      statusEl.className = "err";
      statusEl.textContent =
        "Click the site-settings / lock icon in the address bar and set Microphone to Allow.";
    }
  }

  if (allowBtn) {
    allowBtn.addEventListener("click", () => {
      requestMicAccess();
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    requestMicAccess();
  });
})();
