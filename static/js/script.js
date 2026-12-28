document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("form[data-date-range]").forEach((form) => {
    const checkIn = form.querySelector('[name="check_in_date"]');
    const checkOut = form.querySelector('[name="check_out_date"]');
    if (!checkIn || !checkOut) return;

    const syncCheckoutMinimum = () => {
      checkOut.min = checkIn.value || checkIn.min;
      if (checkOut.value && checkOut.value <= checkIn.value) {
        checkOut.value = "";
      }
    };

    checkIn.addEventListener("change", syncCheckoutMinimum);
    form.addEventListener("submit", (event) => {
      if (checkIn.value && checkOut.value && checkOut.value <= checkIn.value) {
        event.preventDefault();
        checkOut.setCustomValidity("Check-out must be later than check-in.");
        checkOut.reportValidity();
      }
    });
    checkOut.addEventListener("input", () => checkOut.setCustomValidity(""));
    syncCheckoutMinimum();
  });

  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll("form[data-submit-lock]").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector('[type="submit"]');
      if (button) {
        button.disabled = true;
        button.dataset.originalText = button.textContent;
        button.textContent = "Please wait…";
      }
    });
  });
});
