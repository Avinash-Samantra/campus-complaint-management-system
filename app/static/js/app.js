document.addEventListener("DOMContentLoaded", function () {
  if (typeof lucide !== "undefined") {
    lucide.createIcons();
  }

  // Mobile sidebar toggle
  const sidebar = document.getElementById("appSidebar");
  const toggleBtn = document.getElementById("sidebarToggleBtn");
  const backdrop = document.getElementById("sidebarBackdrop");

  function closeSidebar() {
    if (sidebar) sidebar.classList.remove("open");
    if (backdrop) backdrop.classList.remove("show");
  }

  if (toggleBtn && sidebar) {
    toggleBtn.addEventListener("click", function () {
      sidebar.classList.toggle("open");
      if (backdrop) backdrop.classList.toggle("show");
    });
  }

  if (backdrop) {
    backdrop.addEventListener("click", closeSidebar);
  }

  // Confirmation modal handler for state-changing actions
  const confirmModalEl = document.getElementById("ccmsConfirmModal");
  if (confirmModalEl && typeof bootstrap !== "undefined") {
    const confirmModal = new bootstrap.Modal(confirmModalEl);
    const modalMessage = document.getElementById("ccmsConfirmMessage");
    const confirmActionBtn = document.getElementById("ccmsConfirmProceed");
    let pendingForm = null;

    document.querySelectorAll("form[data-confirm]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        if (form.dataset.confirmed === "true") {
          return;
        }
        event.preventDefault();
        pendingForm = form;
        modalMessage.textContent =
          form.getAttribute("data-confirm") || "Are you sure you want to proceed?";
        confirmModal.show();
      });
    });

    if (confirmActionBtn) {
      confirmActionBtn.addEventListener("click", function () {
        if (pendingForm) {
          pendingForm.dataset.confirmed = "true";
          confirmModal.hide();
          pendingForm.submit();
        }
      });
    }
  }
});
