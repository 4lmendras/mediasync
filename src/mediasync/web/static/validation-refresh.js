(() => {
  const list = document.getElementById("validation-list");
  const status = document.getElementById("validation-refresh-status");
  if (!list || !status) return;
  let running = false;
  async function refreshValidations() {
    if (running || document.hidden) return;
    running = true;
    try {
      const response = await fetch("/partials/validations", {cache: "no-store"});
      if (!response.ok) throw new Error("refresh failed");
      const count = response.headers.get("X-Pending-Validations");
      const counter = document.getElementById("pending-validation-count");
      if (counter && count !== null) counter.textContent = count;
      const fragment = document.createElement("template");
      fragment.innerHTML = await response.text();
      const incoming = [...fragment.content.querySelectorAll("[data-validation-id]")];
      const existing = new Map([...list.querySelectorAll("[data-validation-id]")]
        .map(card => [card.dataset.validationId, card]));
      const seen = new Set();
      let previous = null;
      for (const fresh of incoming) {
        const id = fresh.dataset.validationId;
        seen.add(id);
        let card = existing.get(id);
        if (!card) {
          card = fresh;
        } else if (card.dataset.version !== fresh.dataset.version &&
                   !(card.contains(document.activeElement) && document.activeElement.closest("form"))) {
          fresh.open = card.open;
          card.replaceWith(fresh);
          card = fresh;
        }
        const next = previous ? previous.nextElementSibling : list.firstElementChild;
        if (card !== next) list.insertBefore(card, next);
        previous = card;
      }
      for (const [id, card] of existing) {
        if (!seen.has(id) && !card.contains(document.activeElement)) card.remove();
      }
      if (incoming.length) {
        list.querySelectorAll("[data-empty]").forEach(node => node.remove());
      } else if (!list.querySelector("[data-validation-id]") && !list.querySelector("[data-empty]")) {
        const empty = document.createElement("p");
        empty.dataset.empty = "";
        empty.textContent = "Aún no hay prevalidaciones.";
        list.append(empty);
      }
      status.textContent = "Actualización automática activa.";
    } catch (error) {
      status.textContent = "No se pudo actualizar. Se reintentará automáticamente.";
    } finally {
      running = false;
    }
  }
  window.setInterval(refreshValidations, 5000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshValidations(); });
})();
