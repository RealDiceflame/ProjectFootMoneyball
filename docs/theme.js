// Apply the saved background before the first paint, independently of page data.
(() => {
  const key = "outlierbaseline.theme";
  const choices = {paper: "Aged paper", white: "White", dark: "Dark mode"};
  let picker;
  const apply = value => {
    const theme = Object.hasOwn(choices, value) ? value : "paper";
    document.documentElement.dataset.theme = theme;
    if (picker) picker.value = theme;
  };
  try { apply(localStorage.getItem(key)); } catch { apply("paper"); }
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) apply(event.newValue);
  });
  document.addEventListener("DOMContentLoaded", () => {
    const header = document.querySelector(".topbar, .account-header");
    if (!header) return;
    const label = document.createElement("label");
    label.className = "theme-picker";
    picker = document.createElement("select");
    picker.setAttribute("aria-label", "Page background");
    picker.title = "Change page background";
    for (const [value, name] of Object.entries(choices)) picker.add(new Option(name, value));
    picker.value = document.documentElement.dataset.theme;
    picker.addEventListener("change", () => {
      apply(picker.value);
      try { localStorage.setItem(key, picker.value); } catch { /* The current page can still switch. */ }
    });
    label.append(picker);
    header.append(label);
  }, {once: true});
})();
