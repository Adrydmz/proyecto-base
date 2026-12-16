document.getElementById("anio").textContent = new Date().getFullYear();

if (window.bootstrap) {
  document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach((trigger) => {
    new window.bootstrap.Tooltip(trigger);
  });
}

document.querySelectorAll("[data-upload-form]").forEach((form) => {
  const photo = form.querySelector('input[name="foto"]');
  const preview = form.querySelector("[data-image-preview]");
  let previewUrl;

  photo?.addEventListener("change", () => {
    const file = photo.files[0];
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    preview.hidden = !file;
    if (file) {
      previewUrl = URL.createObjectURL(file);
      preview.querySelector("img").src = previewUrl;
      preview.querySelector("[data-file-name]").textContent = file.name;
    }
  });
  form.addEventListener("submit", (event) => {
    form.querySelector("[data-upload-status]").textContent = "Guardando…";
    if (event.submitter) event.submitter.disabled = true;
  });
  window.addEventListener("pageshow", () => {
    form.querySelectorAll('button[type="submit"]').forEach((button) => { button.disabled = false; });
    form.querySelector("[data-upload-status]").textContent = "";
  });
});
