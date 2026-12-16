document.getElementById("anio").textContent = new Date().getFullYear();

const railToggle = document.querySelector("[data-rail-toggle]");
const mobileRail = window.matchMedia("(max-width: 700px)");

function setRailCollapsed(collapsed) {
  document.body.classList.toggle("rail-collapsed", collapsed);
  railToggle.setAttribute("aria-expanded", String(!collapsed));
  railToggle.setAttribute("aria-label", collapsed ? "Expandir menú" : "Contraer menú");
  railToggle.textContent = collapsed ? "›" : "‹";
}

if (railToggle) {
  setRailCollapsed(mobileRail.matches || localStorage.getItem("obfinder-menu") === "contraido");
  railToggle.addEventListener("click", () => {
    const collapsed = !document.body.classList.contains("rail-collapsed");
    setRailCollapsed(collapsed);
    if (!mobileRail.matches) localStorage.setItem("obfinder-menu", collapsed ? "contraido" : "abierto");
  });
  mobileRail.addEventListener("change", () => {
    setRailCollapsed(mobileRail.matches || localStorage.getItem("obfinder-menu") === "contraido");
  });
}

document.querySelectorAll("[data-tag-editor]").forEach((editor) => {
  const form = editor.closest("form");
  const original = form.elements.namedItem("nuevas_etiquetas");
  const originalWrapper = original?.closest("#div_id_nuevas_etiquetas");
  if (!originalWrapper || original.getAttribute("aria-invalid") === "true"
      || original.classList.contains("is-invalid")) return;
  const draft = editor.querySelector("input");
  const list = editor.querySelector("[data-tag-list]");
  const status = editor.querySelector("[data-tag-status]");
  const normalize = (value) => value.trim().replace(/^#+/, "").trim().toLowerCase();
  const tags = [...new Set(original.value.split(",").map(normalize).filter(Boolean))];

  function renderTags() {
    original.value = tags.join(",");
    list.replaceChildren();
    tags.forEach((tag, index) => {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "object-tag";
      remove.textContent = `#${tag} ×`;
      remove.setAttribute("aria-label", `Quitar etiqueta ${tag}`);
      remove.addEventListener("click", () => {
        tags.splice(index, 1);
        renderTags();
        status.textContent = `Etiqueta ${tag} eliminada.`;
        draft.focus();
      });
      list.append(remove);
    });
  }

  function addDraft() {
    const nuevos = draft.value.split(",").map(normalize).filter(Boolean);
    const resultado = [...new Set([...tags, ...nuevos])];
    if (resultado.length > 10) {
      status.textContent = "Puedes agregar hasta 10 etiquetas.";
      return false;
    }
    if (nuevos.length) status.textContent = `${resultado.length} etiquetas agregadas.`;
    tags.splice(0, tags.length, ...resultado);
    draft.value = "";
    renderTags();
    return true;
  }

  originalWrapper.hidden = true;
  editor.hidden = false;
  renderTags();
  editor.querySelector("[data-add-tag]").addEventListener("click", () => {
    addDraft();
    draft.focus();
  });
  draft.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      addDraft();
    }
  });
  form.addEventListener("submit", (event) => {
    if (!addDraft()) {
      event.preventDefault();
      draft.focus();
    }
  });
});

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
    if (event.defaultPrevented) return;
    form.querySelector("[data-upload-status]").textContent = "Guardando…";
    if (event.submitter) event.submitter.disabled = true;
  });
  window.addEventListener("pageshow", () => {
    form.querySelectorAll('button[type="submit"]').forEach((button) => { button.disabled = false; });
    form.querySelector("[data-upload-status]").textContent = "";
  });
});
