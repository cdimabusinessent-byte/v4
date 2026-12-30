/* Desktop UX helpers: slide-over trade ticket and saved layout presets. */
(() => {
  "use strict";

  const PRESET_KEY = "beacon.desktop.layout.presets";

  const loadPresets = () => {
    try {
      const raw = window.localStorage.getItem(PRESET_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch (error) {
      return [];
    }
  };

  const savePresets = (items) => {
    try {
      window.localStorage.setItem(PRESET_KEY, JSON.stringify(items));
    } catch (error) {
      // Ignore storage failures; the UI still works for this session.
    }
  };

  const wireTicket = () => {
    const drawer = document.getElementById("ticket-drawer");
    if (!drawer) return;
    const openButtons = document.querySelectorAll("[data-ticket-open]");
    const closeButtons = drawer.querySelectorAll("[data-ticket-close]");
    const submit = document.getElementById("ticket-submit");
    const confirmBox = document.getElementById("ticket-confirm");
    const result = document.getElementById("ticket-result");

    const open = () => {
      drawer.hidden = false;
      drawer.classList.add("is-open");
    };
    const close = () => {
      drawer.hidden = true;
      drawer.classList.remove("is-open");
    };

    openButtons.forEach((button) => button.addEventListener("click", open));
    closeButtons.forEach((button) => button.addEventListener("click", close));
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !drawer.hidden) close();
    });

    if (confirmBox && submit) {
      confirmBox.addEventListener("change", () => {
        submit.disabled = !confirmBox.checked;
      });
    }
    if (submit && result) {
      submit.addEventListener("click", () => {
        result.textContent = "Paper ticket recorded. Chart context stayed open.";
      });
    }
  };

  const wireLayoutPresets = () => {
    const list = document.getElementById("layout-preset-list");
    const nameInput = document.getElementById("layout-preset-name");
    const saveButton = document.getElementById("layout-preset-save");
    const loadButton = document.getElementById("layout-preset-load");
    const deleteButton = document.getElementById("layout-preset-delete");
    const result = document.getElementById("layout-preset-result");
    const toggles = [...document.querySelectorAll("[data-layout-toggle]")];
    const regions = [...document.querySelectorAll("[data-layout-region]")];

    const currentLayout = () => {
      const layout = {};
      toggles.forEach((toggle) => {
        layout[toggle.dataset.layoutToggle] = Boolean(toggle.checked);
      });
      return layout;
    };

    const applyLayout = (layout) => {
      toggles.forEach((toggle) => {
        const key = toggle.dataset.layoutToggle;
        if (Object.prototype.hasOwnProperty.call(layout, key)) {
          toggle.checked = Boolean(layout[key]);
        }
      });
      regions.forEach((region) => {
        const key = region.dataset.layoutRegion;
        const visible = toggles.find((toggle) => toggle.dataset.layoutToggle === key);
        region.hidden = visible ? !visible.checked : false;
      });
    };

    const refreshList = () => {
      if (!list) return;
      const presets = loadPresets();
      list.replaceChildren();
      if (!presets.length) {
        const option = document.createElement("option");
        option.value = "";
        option.textContent = "No layouts saved";
        list.appendChild(option);
        return;
      }
      presets.forEach((preset) => {
        const option = document.createElement("option");
        option.value = preset.name;
        option.textContent = preset.name;
        list.appendChild(option);
      });
    };

    const setResult = (message) => {
      if (result) result.textContent = message;
    };

    if (saveButton) {
      saveButton.addEventListener("click", () => {
        const name = (nameInput?.value || "").trim();
        if (!name) {
          setResult("Enter a preset name first.");
          return;
        }
        const presets = loadPresets().filter((preset) => preset.name !== name);
        presets.unshift({ name: name, layout: currentLayout() });
        savePresets(presets);
        refreshList();
        if (list) list.value = name;
        setResult("Layout saved.");
      });
    }

    if (loadButton) {
      loadButton.addEventListener("click", () => {
        const name = list?.value || "";
        const preset = loadPresets().find((item) => item.name === name);
        if (!preset) {
          setResult("Select a saved layout first.");
          return;
        }
        applyLayout(preset.layout || {});
        setResult("Layout loaded.");
      });
    }

    if (deleteButton) {
      deleteButton.addEventListener("click", () => {
        const name = list?.value || "";
        const presets = loadPresets().filter((item) => item.name !== name);
        savePresets(presets);
        refreshList();
        setResult("Layout deleted.");
      });
    }

    toggles.forEach((toggle) => {
      toggle.addEventListener("change", () => applyLayout(currentLayout()));
    });

    refreshList();
    applyLayout(currentLayout());
  };

  const start = () => {
    wireTicket();
    wireLayoutPresets();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
