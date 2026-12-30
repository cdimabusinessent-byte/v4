(() => {
  "use strict";
  const input = document.getElementById("stress-move");
  const output = document.getElementById("stress-result");
  const card = document.getElementById("stress-card");
  if (!input || !output || !card) return;
  const exposure = Number(card.dataset.totalExposure || 0);
  const update = () => {
    const move = Number(input.value || 0) / 100;
    const impact = exposure * move;
    output.textContent = "Estimated impact: " + impact.toFixed(2);
  };
  input.addEventListener("input", update);
  update();
})();
