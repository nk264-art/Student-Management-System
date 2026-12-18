(() => {
  const sidebar = document.getElementById("admin-sidebar");
  const toggle = document.getElementById("admin-menu-toggle");
  const backdrop = document.getElementById("admin-sidebar-backdrop");
  if (!sidebar || !toggle || !backdrop) return;

  const setOpen = (open) => {
    sidebar.classList.toggle("is-open", open);
    backdrop.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
    document.body.classList.toggle("admin-navigation-open", open);
  };

  toggle.addEventListener("click", () => setOpen(!sidebar.classList.contains("is-open")));
  backdrop.addEventListener("click", () => setOpen(false));
  sidebar.querySelectorAll("a").forEach((link) => link.addEventListener("click", () => setOpen(false)));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setOpen(false);
  });
})();
