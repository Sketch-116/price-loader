// Зона выбора файла: показать имя выбранного файла и подсветку при перетаскивании.
document.querySelectorAll("[data-dropzone]").forEach((zone) => {
  const input = zone.querySelector('input[type="file"]');
  const fileLabel = zone.querySelector("[data-file-name]");

  const show = () => {
    const file = input.files && input.files[0];
    zone.classList.toggle("has-file", Boolean(file));
    fileLabel.textContent = file ? `${file.name} · ${(file.size / 1024).toFixed(0)} КБ` : "";
  };

  input.addEventListener("change", show);
  ["dragenter", "dragover"].forEach((e) => input.addEventListener(e, () => zone.classList.add("is-over")));
  ["dragleave", "drop"].forEach((e) => input.addEventListener(e, () => zone.classList.remove("is-over")));
  show();
});

// Кнопка отправки блокируется, чтобы файл не ушёл дважды при двойном клике.
document.querySelectorAll("form[data-upload]").forEach((form) => {
  form.addEventListener("submit", () => {
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    button.textContent = "Загружаем…";
  });
});
