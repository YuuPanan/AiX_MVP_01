import { msg, markup, setLabel } from "./i18n.js";

export function productSpecs(p) {
  const s = p.specification;
  const specs = p.market === 'COMPUTE'
    ? [s.gpu_model, s.gpu_count && msg("unit.gpu_count", { count: s.gpu_count }), s.vram_gb && s.vram_gb + ` ${msg("unit.memory_per_gpu")}`]
    : [s.model, s.model_version];
  return specs.filter(Boolean);
}

export function coverButton(image, label) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'cover-open';
  setLabel(button, 'aria-label', label || msg("cover.view"));
  button.setAttribute('aria-haspopup', 'dialog');
  button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 10V4h6m4 0h6v6M4 14v6h6m4 0h6v-6"/></svg>';
  button.prepend(image);
  button.onclick = () => {
    const dialog = document.createElement('dialog');
    dialog.className = 'cover-viewer';
    setLabel(dialog, 'aria-label', msg("cover.full"));
    markup(dialog, `<button type="button" class="secondary" autofocus>${msg("common.close")}</button><canvas role="img" aria-label="${msg("cover.label")}"></canvas>`);
    const canvas = dialog.querySelector('canvas');
    canvas.width = image.naturalWidth || image.width;
    canvas.height = image.naturalHeight || image.height;
    canvas.getContext('2d').drawImage(image, 0, 0);
    dialog.querySelector('button').onclick = () => dialog.close();
    dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
    dialog.onclose = () => {
      dialog.remove();
      button.focus({ preventScroll: true });
    };
    button.closest('.view').append(dialog);
    dialog.showModal();
  };
  return button;
}

// All cover lists in the view share two slots. Leave connections for navigation and API calls.
const coverQueues = new WeakMap();

function createCoverQueue(ctx) {
  const stamp = Date.now();
  const failed = new Set();
  let pending = [];
  let active = 0;

  function pump() {
    while (active < 2 && pending.length && ctx.current() && !ctx.viewSignal.aborted) {
      const { target, load, id } = pending.shift();
      if (!target.isConnected || failed.has(id)) continue;
      active++;
      load((ok = true) => {
        if (!ok && id) failed.add(id);
        active--;
        pump();
      }, stamp);
    }
  }

  return (target, load, id) => {
    // A redraw can remove a whole list while another (e.g. a comparison) is still open.
    if (pending.length && !pending[pending.length - 1].target.isConnected) {
      pending = pending.filter(job => job.target.isConnected);
    }
    pending.push({ target, load, id });
    pump();
  };
}

export function queueCover(ctx, target, load, id) {
  const signal = ctx.viewSignal;
  if (!coverQueues.has(signal)) coverQueues.set(signal, createCoverQueue(ctx));
  coverQueues.get(signal)(target, load, id);
}

export function showCover(ctx, placeholder, product) {
  if (!product.has_cover) return;
  // Reserve the same space before the image arrives so inquiry controls stay put.
  placeholder.closest('.product-hero, .figma-hero')?.classList.add('cover-slot');
  queueCover(ctx, placeholder, (done, stamp) => {
    const image = new Image();
    image.className = 'cover-image';
    setLabel(image, "alt", placeholder.closest("[data-supplier-page] .vendor-cover") ? msg("vendor.cover") : placeholder.closest(".vendor-cover") ? msg("buyer.supplier_cover") : msg("cover.label"));
    const cancel = () => image.removeAttribute("src");
    ctx.viewSignal.addEventListener("abort", cancel, { once: true });
    image.onerror = () => {
      ctx.viewSignal.removeEventListener("abort", cancel);
      done(false);
    };
    image.onload = () => {
      ctx.viewSignal.removeEventListener("abort", cancel);
      try {
        if (!ctx.current() || !placeholder.isConnected) return;
        // Mobile results already link the whole card to the product.
        const label = placeholder.closest('[data-product-item]') ? msg("cover.for_product", { name: product.name }) : msg("cover.view");
        placeholder.replaceWith(placeholder.closest('a') ? image : coverButton(image, label));
      } finally {
        done();
      }
    };
    // A filter can reuse the decoded image. A new view gets a fresh version.
    image.src = '/api/v1/products/' + encodeURIComponent(product.id) + '/cover?t=' + stamp;
  }, product.id);
}
