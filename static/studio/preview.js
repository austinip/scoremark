(() => {
  const preview = document.querySelector("[data-preview-image-url]");
  if (!preview) return;

  const image = preview.querySelector("[data-preview-image]");
  const status = preview.querySelector("[data-preview-status]");
  const previous = preview.querySelector("[data-preview-previous]");
  const next = preview.querySelector("[data-preview-next]");
  const pageCount = Number(preview.dataset.previewPages);
  const imageBase = preview.dataset.previewImageUrl;
  let page = Number(preview.dataset.previewPage);
  let requestNumber = 0;

  const pageUrl = (number) => {
    const url = new URL(window.location.href);
    url.searchParams.set("page", number);
    url.hash = "score-preview";
    return url;
  };

  const imageUrl = (number) => {
    const url = new URL(imageBase, window.location.href);
    url.searchParams.set("page", number);
    return url.href;
  };

  const updateControls = () => {
    status.textContent = `Page ${page} of ${pageCount}`;
    image.alt = `Rendered page ${page} of the personalized score`;
    if (previous) {
      previous.hidden = page <= 1;
      previous.href = pageUrl(page - 1).href;
    }
    if (next) {
      next.hidden = page >= pageCount;
      next.href = pageUrl(page + 1).href;
    }
  };

  const preloadNeighbors = () => {
    [page - 1, page + 1].filter((number) => number >= 1 && number <= pageCount).forEach((number) => {
      const preload = new Image();
      preload.src = imageUrl(number);
    });
  };

  const showPage = (number, addHistory = true) => {
    if (number < 1 || number > pageCount || number === page) return;
    const currentRequest = ++requestNumber;
    const incoming = new Image();
    preview.classList.add("is-loading");
    incoming.onload = () => {
      if (currentRequest !== requestNumber) return;
      page = number;
      image.src = incoming.src;
      updateControls();
      preview.classList.remove("is-loading");
      if (addHistory) history.pushState({ previewPage: page }, "", pageUrl(page));
      preloadNeighbors();
    };
    incoming.onerror = () => {
      if (currentRequest === requestNumber) preview.classList.remove("is-loading");
    };
    incoming.src = imageUrl(number);
  };

  previous?.addEventListener("click", (event) => {
    event.preventDefault();
    showPage(page - 1);
  });
  next?.addEventListener("click", (event) => {
    event.preventDefault();
    showPage(page + 1);
  });
  window.addEventListener("popstate", () => {
    const requested = Number(new URL(window.location.href).searchParams.get("page") || 1);
    showPage(requested, false);
  });

  updateControls();
  preloadNeighbors();
})();
