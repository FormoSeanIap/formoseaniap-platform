// Records the canvas height on <html> so scripts/render_article_images.py
// can size the screenshot to the content.
document.fonts.ready.then(() => {
  const canvas = document.querySelector(".canvas");
  document.documentElement.dataset.renderHeight = String(Math.ceil(canvas.getBoundingClientRect().height));
});
