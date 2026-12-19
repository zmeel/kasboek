// Small page behaviour without inline event handlers, so the Content-Security-Policy can
// forbid inline scripts (see app/web/security.py).

// <form data-confirm="Question?">: ask before submitting; cancel stops the submit.
document.addEventListener("submit", (event) => {
  const question = event.target.dataset.confirm;
  if (question && !window.confirm(question)) {
    event.preventDefault();
    event.stopPropagation();
  }
}, true);

// <input data-sets-period="value">: changing the date selects that period choice.
document.addEventListener("change", (event) => {
  const period = event.target.dataset.setsPeriod;
  if (period !== undefined && event.target.form) {
    event.target.form.elements.periode.value = period;
  }
});

// <a data-history-back>: go back in the history when there is one, else follow the link.
document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-history-back]");
  if (link && window.history.length > 1) {
    event.preventDefault();
    window.history.back();
  }
});
