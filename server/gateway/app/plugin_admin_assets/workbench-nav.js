(async () => {
  try {
    const response = await fetch('/v1/personal-cloud/web/navigation', {credentials:'same-origin',cache:'no-store'});
    if (!response.ok) return;
    const {capabilities} = await response.json();
    for (const link of document.querySelectorAll('[data-nav-capability]')) {
      if (capabilities[link.dataset.navCapability] === true) link.hidden = false;
    }
  } catch {}
})();
