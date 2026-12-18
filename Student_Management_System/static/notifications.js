(() => {
  const button = document.querySelector(".nav-push-button");
  if (!button || !("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) return;

  const decodeKey = (value) => {
    const padded = (value + "=".repeat((4 - value.length % 4) % 4)).replace(/-/g, "+").replace(/_/g, "/");
    return Uint8Array.from(atob(padded), (character) => character.charCodeAt(0));
  };

  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") throw new Error("Browser notification permission was not granted.");
      const worker = await navigator.serviceWorker.register("/static/service-worker.js", { scope: "/static/" });
      let subscription = await worker.pushManager.getSubscription();
      if (!subscription) {
        subscription = await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: decodeKey(button.dataset.vapidKey) });
      }
      const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
      const response = await fetch("/notifications/push-subscription", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
        body: JSON.stringify(subscription.toJSON())
      });
      if (!response.ok) throw new Error("Could not save browser alerts. Try again later.");
      button.textContent = "Browser alerts enabled";
    } catch (error) {
      window.alert(error.message || "Could not enable browser alerts.");
      button.disabled = false;
    }
  });
})();
